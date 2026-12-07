# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from pathlib import Path

import pytest
from metric_benchmark.evidence import (
    SOURCE_FILE,
    SOURCE_MOUNT,
    evidence_exists,
    reference_source,
    validate_evidence_sources,
)
from metric_benchmark.io import read_json, write_json
from metric_benchmark.models import resolve_evidence


def test_reference_chain_preserves_history_without_copying_payloads(tmp_path: Path) -> None:
    source = tmp_path / "source"
    (source / "native/trial").mkdir(parents=True)
    payload = source / "native/trial/trace.json"
    payload.write_bytes(b"x" * 65536)
    write_json(source / "results.json", {"round": 0})
    previous = source
    for ordinal in range(1, 4):
        current = tmp_path / f"round-{ordinal}"
        current.mkdir()
        reference_source(current, previous)
        write_json(current / "results.json", {"round": ordinal})
        validate_evidence_sources(current)
        assert resolve_evidence(current, "native/trial") == payload.parent
        assert resolve_evidence(current, "native/trial/trace.json") == payload
        assert read_json(resolve_evidence(current, f"{SOURCE_MOUNT}/results.json")) == {"round": ordinal - 1}
        assert read_json(resolve_evidence(current, "results.json")) == {"round": ordinal}
        assert sorted(p.name for p in current.iterdir()) == [SOURCE_FILE, "results.json"]
        assert sum(p.stat().st_size for p in current.iterdir()) < 1024
        previous = current
    assert payload.read_bytes() == b"x" * 65536
    payload.write_bytes(b"changed")
    with pytest.raises(ValueError, match="source digest differs"):
        validate_evidence_sources(previous)


@pytest.mark.parametrize("mutation", ["changed", "added", "deleted", "missing_root", "symlink"])
def test_source_integrity_is_required(tmp_path: Path, mutation: str) -> None:
    source = tmp_path / "source"
    source.mkdir()
    payload = source / "trace.json"
    payload.write_text("original")
    current = tmp_path / "current"
    current.mkdir()
    reference_source(current, source)
    if mutation == "changed":
        payload.write_text("different")
    elif mutation == "added":
        (source / "extra").write_text("extra")
    elif mutation == "deleted":
        payload.unlink()
    elif mutation == "missing_root":
        source.rename(tmp_path / "moved")
    else:
        payload.unlink()
        payload.symlink_to(tmp_path / "elsewhere")
    with pytest.raises((ValueError, FileNotFoundError)):
        validate_evidence_sources(current)


def test_reference_rejects_cycles_and_unsafe_paths(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    current = tmp_path / "current"
    current.mkdir()
    reference_source(current, source)
    for value in ("../outside", "/absolute", "a/../../outside"):
        with pytest.raises(ValueError, match="relative"):
            resolve_evidence(current, value)
    write_json(source / SOURCE_FILE, {"root": str(current), "sha256": "sha256:" + "a" * 64})
    with pytest.raises(ValueError, match="cyclic"):
        resolve_evidence(current, "absent")
    # Digest failure also rejects cyclic dependency graphs before recursion.
    with pytest.raises(ValueError):
        validate_evidence_sources(current)


def test_missing_evidence_and_local_symlinks_do_not_fall_back(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "trace.json").write_text("original")
    current = tmp_path / "current"
    current.mkdir()
    reference_source(current, source)
    assert evidence_exists(current, "trace.json")
    assert not evidence_exists(current, "absent")
    (current / "trace.json").symlink_to(tmp_path / "missing")
    with pytest.raises(ValueError, match="symlinks"):
        resolve_evidence(current, "trace.json")


def test_reference_validation_preserves_native_outcomes(tmp_path: Path) -> None:
    from metric_benchmark.validation import validate_results
    from test_metric_benchmark_validation import result_example

    loaded, case, raw, source, _ = result_example(tmp_path / "fixture")
    root = tmp_path / "derived"
    root.mkdir()
    reference_source(root, source)
    write_json(root / "results.json", raw)
    original = validate_results(raw, case, source, loaded.case(case.case_id).root)
    derived = validate_results(raw, case, root, loaded.case(case.case_id).root)
    assert {k: v for k, v in original.items() if k != "files"} == {k: v for k, v in derived.items() if k != "files"}
    assert set(derived["files"]) == {SOURCE_FILE}
    assert not list(root.glob("agents/*"))
    raw.execution_results[1].native_results_path = f"{SOURCE_MOUNT}/{raw.execution_results[0].native_results_path}"
    with pytest.raises(ValueError, match="reused by multiple observations"):
        validate_results(raw, case, root, loaded.case(case.case_id).root)


def test_coverage_resolves_referenced_baseline_and_rejects_changed_source(tmp_path: Path) -> None:
    from metric_benchmark.coverage import invoke_coverage
    from test_metric_benchmark_coverage import coverage_example

    raw, subsets, selection, config, description, source, work = coverage_example(tmp_path)
    root = tmp_path / "derived"
    root.mkdir()
    reference_source(root, source)
    scores = invoke_coverage(raw, subsets, selection, config, description, root, work).scores
    assert [score.value for score in scores.values()] == [0.5, 0.5, 0.0]
    trace = resolve_evidence(root, raw.execution_results[0].native_results_path + "/trace.json")
    trace.write_text('{"visited": []}')
    with pytest.raises(ValueError, match="source digest differs"):
        invoke_coverage(raw, subsets, selection, config, description, root, work)


def test_native_reference_command_preserves_scores_and_payloads(tmp_path: Path) -> None:
    import subprocess
    import sys

    from metric_benchmark.io import file_manifest
    from metric_benchmark.models import ExecutionManifest
    from metric_benchmark.validation import validate_experiment_results
    from test_metric_benchmark_validation import LAB, result_example

    loaded, case, raw, source, definition = result_example(tmp_path / "fixture")
    write_json(
        source / "execution.json",
        ExecutionManifest(
            run_id=raw.run_id,
            cases_sha256=loaded.identity,
            execution_sha256="sha256:" + "0" * 64,
            cases={case.case_id: "results.json"},
        ),
    )
    before = file_manifest(source)
    from metric_benchmark.scoring import compute_mutant_scores, load_score_inputs
    from reference_results import reference_results

    def scores(root: Path):
        _, _, results, subsets, selection, _ = load_score_inputs(
            definition.parent / "cases.yml", definition.parent / "analysis.yml", case.case_id, root
        )
        return compute_mutant_scores(results, subsets, selection)

    expected_scores = scores(source)
    previous = source
    for number in range(3):
        output = tmp_path / f"view-{number}"
        subprocess.run(
            [
                sys.executable,
                str(LAB / "reference_results.py"),
                "--cases",
                str(definition.parent / "cases.yml"),
                "--source",
                str(previous),
                "--output",
                str(output),
            ],
            check=True,
        )
        assert sorted(p.name for p in output.iterdir()) == [
            SOURCE_FILE,
            "execution.json",
            "results.json",
            "validation.json",
        ]
        assert read_json(output / "results.json") == read_json(source / "results.json")
        assert (
            resolve_evidence(output, raw.execution_results[0].native_results_path)
            == source / raw.execution_results[0].native_results_path
        )
        report = validate_experiment_results(loaded, output)
        assert report["cases"][case.case_id]["unavailable"] == []
        assert file_manifest(source) == before
        assert scores(output) == expected_scores
        previous = output
    with pytest.raises(ValueError, match="new directory"):
        reference_results(loaded, source, previous)
    with pytest.raises(ValueError, match="outside its source chain"):
        reference_results(loaded, previous, source / "nested")
    assert file_manifest(source) == before
    native = source / raw.execution_results[0].native_results_path / "result.json"
    native.write_text(native.read_text() + "\n")
    with pytest.raises(ValueError, match="source digest differs"):
        scores(previous)
    with pytest.raises(ValueError, match="source digest differs"):
        reference_results(loaded, previous, tmp_path / "invalid-view")
    assert not (tmp_path / "invalid-view").exists()


def test_reference_rejects_output_inside_source_and_reserved_mount(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    with pytest.raises(ValueError, match="outside its source"):
        reference_source(source / "nested", source)
    (source / SOURCE_MOUNT).mkdir()
    current = tmp_path / "current"
    current.mkdir()
    with pytest.raises(ValueError, match="reserved"):
        reference_source(current, source)


def test_reference_rejects_output_inside_any_predecessor(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    previous = tmp_path / "previous"
    previous.mkdir()
    reference_source(previous, source)
    with pytest.raises(ValueError, match="outside its source chain"):
        reference_source(source / "nested", previous)
    assert list(source.iterdir()) == []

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
from metric_benchmark.io import read_object, write_json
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
        assert read_object(resolve_evidence(current, f"{SOURCE_MOUNT}/results.json")) == {"round": ordinal - 1}
        assert read_object(resolve_evidence(current, "results.json")) == {"round": ordinal}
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

# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import shutil
import statistics
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from generation_benchmark.analysis import ANALYSIS_FILE, build_case_analysis
from generation_benchmark.models import (
    CaseAnalysis,
    LoadedExperiment,
    OutcomeCounts,
    StatusCounts,
    SubsetAnalysis,
    load_experiment,
)
from generation_benchmark.signing import sign_experiment
from metric_benchmark.io import digest_file, json_bytes, read_json
from pydantic import ValidationError
from test_generation_benchmark_pipeline import FakeTrialOverrides
from test_generation_benchmark_plus import SUBSET_DIR, Fixture, _task, make_fixture, read_dict

DIGEST = "sha256:" + "0" * 64
MULTI_SUBSETS: list[dict[str, object]] = [
    {"eval_subset_id": "s1", "task_ids": ["alpha", "beta"]},
    {"eval_subset_id": "s2", "task_ids": ["gamma"]},
    {"eval_subset_id": "s3", "task_ids": ["alpha", "beta", "gamma"]},
    {"eval_subset_id": "s4", "task_ids": ["alpha", "beta", "gamma", "delta"]},
    {"eval_subset_id": "s5", "task_ids": ["delta"]},
    {"eval_subset_id": "s6", "task_ids": ["alpha", "delta"]},
    {"eval_subset_id": "s7", "task_ids": ["beta"]},
]
MULTI_SCRIPT: dict[str, Any] = {
    "s1": {"tasks": {"s1-gamma": _task("gamma")}},
    "s2": {"tasks": {"s2-delta": _task("delta")}},
    "s3": {"tasks": {"s3-delta": _task("delta"), "s3-bad": _task("delta", omit=("README.md",))}},
    "s5": {"tasks": {}, "error": "generator gave up"},
    "s6": {"tasks": {}},
    "s7": {"tasks": {"s7-gamma": _task("gamma"), "s7-delta": _task("delta")}, "exit": 1},
}
MULTI_OVERRIDES: FakeTrialOverrides = {
    ("oracle", "s3-delta"): {"reward": 0.0},
    ("nop", "s3-bad"): {"reward": 1.0},
}


@pytest.fixture(scope="module")
def multi(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Fixture, dict[str, Any]]]:
    """One run over seven subsets: included, zero_gap, unavailable, unchanged, and partial."""
    fx = make_fixture(
        tmp_path_factory.mktemp("multi"),
        MULTI_SCRIPT,
        subsets=MULTI_SUBSETS,
        overrides=dict(MULTI_OVERRIDES),
    )
    yield fx, fx.run()


def case_analysis(summary: dict[str, Any], case_id: str = "smoke_case") -> dict[str, Any]:
    analysis: dict[str, Any] = summary["cases"][case_id]["analysis"]
    return analysis


def subsets_by_id(summary: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {s["eval_subset_id"]: s for s in case_analysis(summary)["subsets"]}


def analysis_path(fx: Fixture, case_index: int = 0) -> Path:
    return fx.work / "cases" / f"case-{case_index:04d}" / ANALYSIS_FILE


def build_smoke_case(loaded: LoadedExperiment, work: Path) -> CaseAnalysis:
    return build_case_analysis(loaded, "run-1", loaded.cases["smoke_case"], work / "cases" / "case-0000")


def copied_work_root(fx: Fixture, tmp_path: Path) -> Path:
    copy = tmp_path / "work-copy"
    shutil.copytree(fx.work, copy, symlinks=True)
    return copy


def edit_json(path: Path, edit: Callable[[Any], None]) -> None:
    data = read_dict(path)
    edit(data)
    path.write_bytes(json_bytes(data))


def retarget_plus(work: Path, edit: Callable[[Any], None], subset_dir: str = SUBSET_DIR) -> None:
    """Edit the metric-plus receipt and re-pin it in the stage 4 receipt, so only stage 5's checks can object."""
    case_dir = work / "cases" / "case-0000"
    plus_receipt = case_dir / "metric-plus" / subset_dir / "receipt.json"
    edit_json(plus_receipt, edit)
    edit_json(
        case_dir / "execution-gen" / subset_dir / "receipt.json",
        lambda r: r.__setitem__("metric_plus_receipt_sha256", digest_file(plus_receipt)),
    )


def set_covered(report_path: Path, names: list[str]) -> None:
    def edit(report: Any) -> None:
        report["covered"] = names
        report["coverage_by_evidence_class"]["agent_under_test"]["covered"] = names

    edit_json(report_path, edit)


def repin_output(receipt_path: Path, name: str) -> None:
    edit_json(
        receipt_path,
        lambda r: r["output_files"].__setitem__(name, digest_file(receipt_path.parent / "output" / name)),
    )


def test_r_is_delta_m_over_the_gap_for_each_included_subset(multi: tuple[Fixture, dict[str, Any]]) -> None:
    _, summary = multi
    by_id = subsets_by_id(summary)
    assert case_analysis(summary)["m_full"] == pytest.approx(1.0)
    expected = {
        "s1": (0.5, 0.75, 0.25, 0.5, "measured"),
        "s2": (0.25, 0.5, 0.25, 1 / 3, "measured"),
        "s3": (0.75, 1.0, 0.25, 1.0, "measured"),
        "s6": (0.5, 0.5, 0.0, 0.0, "unchanged"),
        "s7": (0.25, 0.75, 0.5, 2 / 3, "measured"),
    }
    for subset_id, (before, after, delta, r, source) in expected.items():
        row = by_id[subset_id]
        assert row["status"] == "included", subset_id
        assert row["m_before"] == pytest.approx(before), subset_id
        assert row["m_after"] == pytest.approx(after), subset_id
        assert row["delta_m"] == pytest.approx(delta), subset_id
        assert row["r"] == pytest.approx(r), subset_id
        assert row["m_after_source"] == source, subset_id
        assert row["r"] == pytest.approx(row["delta_m"] / (1.0 - row["m_before"]))


def test_zero_gap_subset_has_no_r_and_stays_out_of_the_headline(multi: tuple[Fixture, dict[str, Any]]) -> None:
    _, summary = multi
    row = subsets_by_id(summary)["s4"]
    assert row["status"] == "zero_gap"
    assert row["r"] is None
    assert row["delta_m"] is None
    case = case_analysis(summary)
    assert case["defined_r_count"] == 5
    assert len(case["delta_m_values"]) == 5


def test_headline_is_the_median_of_defined_r_only(multi: tuple[Fixture, dict[str, Any]]) -> None:
    _, summary = multi
    defined = [s["r"] for s in subsets_by_id(summary).values() if s["r"] is not None]
    assert sorted(defined) == pytest.approx(sorted([0.5, 1 / 3, 1.0, 0.0, 2 / 3]))
    analysis = case_analysis(summary)
    assert analysis["defined_r_count"] == 5
    assert analysis["median_r"] == pytest.approx(0.5)
    assert analysis["median_r"] != pytest.approx(statistics.median([*defined, 0.0, 0.0]))


def test_status_counts_and_outcome_counts_on_the_fixture(multi: tuple[Fixture, dict[str, Any]]) -> None:
    _, summary = multi
    by_id = subsets_by_id(summary)
    assert {k: v["status"] for k, v in by_id.items()} == {
        "s1": "included",
        "s2": "included",
        "s3": "included",
        "s4": "zero_gap",
        "s5": "unavailable",
        "s6": "included",
        "s7": "included",
    }
    assert by_id["s5"]["missing_reason"] == "generator gave up"
    assert by_id["s7"]["partial"] is True
    assert by_id["s1"]["partial"] is False
    expected_status = {"included": 5, "partial": 1, "zero_gap": 1, "unavailable": 1}
    assert case_analysis(summary)["status_counts"] == expected_status

    assert by_id["s3"]["task_outcomes"] == {
        "s3-bad": ["structural_failed", "nop_passed"],
        "s3-delta": ["oracle_failed"],
    }
    assert by_id["s3"]["structural_rules"] == {"s3-bad": ["missing_required_file"]}
    assert by_id["s3"]["outcome_counts"] == {
        "structural_failed": 1,
        "oracle_failed": 1,
        "nop_passed": 1,
        "nop_no_reward": 0,
        "agent_error": 0,
        "agent_no_trace": 0,
    }
    total = {"structural_failed": 1, "oracle_failed": 1, "nop_passed": 1, "nop_no_reward": 0}
    counts = case_analysis(summary)["outcome_counts"]
    assert {k: counts[k] for k in total} == total
    assert counts["agent_error"] == counts["agent_no_trace"] == 0
    assert by_id["s6"]["outcome_counts"] == OutcomeCounts().model_dump()


def test_analysis_file_is_the_validated_analysis_model(multi: tuple[Fixture, dict[str, Any]]) -> None:
    fx, summary = multi
    path = analysis_path(fx)
    analysis = CaseAnalysis.model_validate(read_json(path))
    assert analysis.to_payload() == case_analysis(summary)
    assert analysis.benchmark_id == "test-gen"
    assert analysis.run_id == "run-1"
    assert analysis.case_id == "smoke_case"
    assert path.read_bytes() == json_bytes(analysis.to_payload())


def test_each_case_has_its_own_headline_and_analysis_file(tmp_path: Path) -> None:
    script = {
        "a1": {"tasks": {"a1-gamma": _task("gamma")}},
        "b1": {"tasks": {"b1-delta": _task("delta")}},
    }
    fx = make_fixture(
        tmp_path,
        script,
        case_ids=["c1", "c2"],
        subsets_by_case={
            "c1": [{"eval_subset_id": "a1", "task_ids": ["alpha", "beta"]}],
            "c2": [
                {"eval_subset_id": "b1", "task_ids": ["gamma"]},
                {"eval_subset_id": "b2", "task_ids": ["alpha", "beta", "gamma", "delta"]},
            ],
        },
    )
    summary = fx.run()
    c1 = case_analysis(summary, "c1")
    c2 = case_analysis(summary, "c2")
    assert c1["median_r"] == pytest.approx(0.5)
    assert c2["median_r"] == pytest.approx(1 / 3)
    assert c2["defined_r_count"] == 1
    assert c2["status_counts"] == {"included": 1, "partial": 0, "zero_gap": 1, "unavailable": 0}
    assert CaseAnalysis.model_validate(read_json(analysis_path(fx, 0))).case_id == "c1"
    assert CaseAnalysis.model_validate(read_json(analysis_path(fx, 1))).case_id == "c2"
    assert "median_r" not in summary


def test_unavailable_plus_measurement_makes_the_subset_unavailable(
    multi: tuple[Fixture, dict[str, Any]], tmp_path: Path
) -> None:
    fx, _ = multi
    work = copied_work_root(fx, tmp_path)

    def make_unavailable(receipt: Any) -> None:
        receipt.update(status="unavailable", score=None, unavailable_reason="metric.score.command failed (1)")

    retarget_plus(work, make_unavailable)
    row = {s.eval_subset_id: s for s in build_smoke_case(load_experiment(fx.exp), work).subsets}["s1"]
    assert row.status == "unavailable"
    assert row.missing_reason == "metric.score.command failed (1)"
    assert row.r is None
    assert row.m_after is None


def test_receipts_naming_a_different_metric_fail_the_stage(
    multi: tuple[Fixture, dict[str, Any]], tmp_path: Path
) -> None:
    fx, _ = multi
    loaded = load_experiment(fx.exp)
    build_smoke_case(loaded, fx.work)

    for label, edit in (
        ("command", lambda r: r.__setitem__("command", ["python3", "other_metric.py"])),
        ("metric-setup digest", lambda r: r.__setitem__("metric_setup_sha256", DIGEST)),
        ("metric block", lambda r: r.__setitem__("metric_block_sha256", DIGEST)),
    ):
        work = copied_work_root(fx, tmp_path / label.replace(" ", "-"))
        retarget_plus(work, edit)
        with pytest.raises(ValueError, match="different metric command or metric-setup/"):
            build_smoke_case(loaded, work)


def test_a_stage2_receipt_with_a_different_metric_setup_directory_fails_the_stage(
    multi: tuple[Fixture, dict[str, Any]], tmp_path: Path
) -> None:
    fx, _ = multi
    work = copied_work_root(fx, tmp_path)
    subset_dir = work / "cases" / "case-0000" / "metric-subsets" / "subset-000003"
    edit_json(subset_dir / "request.json", lambda r: r.__setitem__("metric_setup_dir", "/elsewhere/metric-setup"))
    edit_json(
        subset_dir / "receipt.json", lambda r: r.__setitem__("request_sha256", digest_file(subset_dir / "request.json"))
    )
    with pytest.raises(ValueError, match="different metric command or metric-setup/"):
        build_smoke_case(load_experiment(fx.exp), work)


def test_covered_set_of_subset_must_lie_inside_the_covered_set_of_the_full_set(
    multi: tuple[Fixture, dict[str, Any]], tmp_path: Path
) -> None:
    fx, _ = multi
    work = copied_work_root(fx, tmp_path)
    full = work / "cases" / "case-0000" / "metric-full"
    set_covered(full / "output" / "audit-coverage-report.json", ["beta", "gamma", "delta"])
    repin_output(full / "receipt.json", "audit-coverage-report.json")
    with pytest.raises(ValueError, match=r"covered set of Bᵢ is not a subset of the covered set of B; missing alpha"):
        build_smoke_case(load_experiment(fx.exp), work)


def test_covered_set_of_subset_must_lie_inside_the_covered_set_of_the_plus_set(
    multi: tuple[Fixture, dict[str, Any]], tmp_path: Path
) -> None:
    fx, _ = multi
    work = copied_work_root(fx, tmp_path)
    plus = work / "cases" / "case-0000" / "metric-plus" / SUBSET_DIR
    set_covered(plus / "output" / "audit-coverage-report.json", ["alpha", "gamma"])
    repin_output(plus / "receipt.json", "audit-coverage-report.json")
    retarget_plus(work, lambda r: None)
    with pytest.raises(ValueError, match=r"covered set of Bᵢ is not a subset of the covered set of Bᵢ⁺; missing beta"):
        build_smoke_case(load_experiment(fx.exp), work)


def test_reference_metric_requires_the_coverage_report(multi: tuple[Fixture, dict[str, Any]], tmp_path: Path) -> None:
    fx, _ = multi
    work = copied_work_root(fx, tmp_path)
    (work / "cases" / "case-0000" / "metric-subsets" / SUBSET_DIR / "output" / "audit-coverage-report.json").unlink()
    with pytest.raises(ValueError, match="missing audit-coverage-report.json for the tool_calls metric"):
        build_smoke_case(load_experiment(fx.exp), work)


def test_coverage_report_that_differs_from_its_receipt_fails_the_stage(
    multi: tuple[Fixture, dict[str, Any]], tmp_path: Path
) -> None:
    fx, _ = multi
    work = copied_work_root(fx, tmp_path)
    set_covered(
        work / "cases" / "case-0000" / "metric-subsets" / SUBSET_DIR / "output" / "audit-coverage-report.json",
        ["alpha"],
    )
    with pytest.raises(ValueError, match="published metric output differs from its receipt"):
        build_smoke_case(load_experiment(fx.exp), work)


def test_a_stage4_receipt_that_does_not_match_the_plus_receipt_fails_the_stage(
    multi: tuple[Fixture, dict[str, Any]], tmp_path: Path
) -> None:
    fx, _ = multi
    work = copied_work_root(fx, tmp_path)
    edit_json(
        work / "cases" / "case-0000" / "metric-plus" / SUBSET_DIR / "receipt.json",
        lambda r: r.update(trial_set=["alpha"]),
    )
    with pytest.raises(ValueError, match="metric-plus receipt differs from stage 4 receipt"):
        build_smoke_case(load_experiment(fx.exp), work)


def test_missing_stage_receipt_fails_the_stage(multi: tuple[Fixture, dict[str, Any]], tmp_path: Path) -> None:
    fx, _ = multi
    work = copied_work_root(fx, tmp_path)
    (work / "cases" / "case-0000" / "execution-gen" / SUBSET_DIR / "receipt.json").unlink()
    with pytest.raises(ValueError, match="missing stage receipt; run stages 0-4 first"):
        build_smoke_case(load_experiment(fx.exp), work)


@pytest.mark.parametrize(
    ("label", "fields", "message"),
    [
        ("zero_gap with r", {"status": "zero_gap", "r": 0.5}, "zero_gap subset has no Rᵢ"),
        (
            "included without r",
            {"status": "included", "m_before": 0.5, "m_after": 0.75, "delta_m": 0.25, "m_after_source": "measured"},
            "an included subset needs",
        ),
        (
            "included without source",
            {"status": "included", "m_before": 0.5, "m_after": 0.75, "delta_m": 0.25, "r": 0.5},
            "an included subset needs",
        ),
        (
            "unavailable with r",
            {"status": "unavailable", "r": 0.5, "missing_reason": "x"},
            "unavailable subset has no Rᵢ",
        ),
        ("unavailable without reason", {"status": "unavailable"}, "needs missing_reason"),
        ("unknown status", {"status": "partial"}, "status"),
    ],
)
def test_subset_analysis_rejects_values_that_contradict_the_status(
    label: str, fields: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        SubsetAnalysis(eval_subset_id="s", outcome_counts=OutcomeCounts(), **fields)


def test_analysis_models_accept_consistent_values_and_reject_duplicates() -> None:
    included = SubsetAnalysis(
        eval_subset_id="s1",
        status="included",
        m_before=0.5,
        m_after=0.75,
        delta_m=0.25,
        r=0.5,
        m_after_source="measured",
        outcome_counts=OutcomeCounts(),
    )
    zero_gap = SubsetAnalysis(eval_subset_id="s2", status="zero_gap", m_before=1.0, outcome_counts=OutcomeCounts())
    case = {
        "benchmark_id": "b",
        "run_id": "r",
        "case_id": "c",
        "inputs_sha256": DIGEST,
        "m_full": 1.0,
        "median_r": 0.5,
        "defined_r_count": 1,
        "status_counts": StatusCounts(included=1, zero_gap=1),
        "outcome_counts": OutcomeCounts(),
        "subsets": [included, zero_gap],
    }
    parsed = CaseAnalysis.model_validate(case)
    assert parsed.schema_id == "nemo.eval_author.generation_analysis.v1"
    assert parsed.to_payload()["schema"] == "nemo.eval_author.generation_analysis.v1"
    with pytest.raises(ValidationError, match="subset IDs in case c"):
        CaseAnalysis.model_validate({**case, "subsets": [included, included]})
    with pytest.raises(ValidationError):
        CaseAnalysis.model_validate({**case, "defined_r_count": -1})
    with pytest.raises(ValidationError):
        CaseAnalysis.model_validate({**case, "inputs_sha256": "not-a-digest"})
    with pytest.raises(ValidationError):
        OutcomeCounts(agent_error=-1)


def single_subset_fixture(tmp_path: Path) -> Fixture:
    return make_fixture(tmp_path, {"default": {"tasks": {"cover-gamma": _task("gamma")}}})


def test_unchanged_inputs_reuse_the_analysis_file(tmp_path: Path) -> None:
    fx = single_subset_fixture(tmp_path)
    first = case_analysis(fx.run())
    path = analysis_path(fx)
    mtime = path.stat().st_mtime_ns
    assert case_analysis(fx.run()) == first
    assert path.stat().st_mtime_ns == mtime


def test_changed_inputs_rewrite_the_analysis_file(tmp_path: Path) -> None:
    fx = single_subset_fixture(tmp_path)
    fx.run()
    first = CaseAnalysis.model_validate(read_json(analysis_path(fx)))
    fx.overrides[("agent", "cover-gamma")] = {"trajectory": False}
    fx.run(invalidate_stages=["measure"])
    second = CaseAnalysis.model_validate(read_json(analysis_path(fx)))
    assert first.inputs_sha256 != second.inputs_sha256
    assert first.subsets[0].r == pytest.approx(0.5)
    assert second.subsets[0].r == pytest.approx(0.0)


def test_changed_or_invalid_analysis_file_is_a_stage_error_naming_invalidate_analysis(tmp_path: Path) -> None:
    fx = single_subset_fixture(tmp_path)
    fx.run()
    path = analysis_path(fx)
    original = path.read_bytes()

    path.write_bytes(original + b"\n")
    with pytest.raises(ValueError, match=r"published analysis changed; use --invalidate-stage analysis"):
        fx.run()
    path.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match=r"published analysis is invalid; use --invalidate-stage analysis"):
        fx.run()
    path.unlink()
    path.symlink_to(fx.exp)
    with pytest.raises(ValueError, match=r"must be a regular file; use --invalidate-stage analysis"):
        fx.run()
    path.unlink()
    fx.run()
    assert path.read_bytes() == original


def test_invalidate_analysis_removes_only_the_analysis_file_warns_and_rewrites_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fx = single_subset_fixture(tmp_path)
    fx.run()
    capsys.readouterr()
    calls = dict(fx.counter)
    path = analysis_path(fx)
    original = path.read_bytes()
    plus_mtime = (fx.plus_dir() / "receipt.json").stat().st_mtime_ns

    fx.run(invalidate_stages=["analysis"])
    err = capsys.readouterr().err
    assert "invalidated stage analysis" in err
    assert "analysis will rerun" in err
    assert fx.counter == calls
    assert (fx.plus_dir() / "receipt.json").stat().st_mtime_ns == plus_mtime
    assert path.read_bytes() == original


def test_deleting_the_analysis_file_by_hand_is_the_same_operation(tmp_path: Path) -> None:
    fx = single_subset_fixture(tmp_path)
    fx.run()
    path = analysis_path(fx)
    original = path.read_bytes()
    calls = dict(fx.counter)
    path.unlink()
    fx.run()
    assert path.read_bytes() == original
    assert fx.counter == calls


def test_case_run_writes_that_case_analysis_without_rerunning_stages(tmp_path: Path) -> None:
    fx = single_subset_fixture(tmp_path)
    fx.run()
    path = analysis_path(fx)
    original = path.read_bytes()
    path.unlink()
    calls = dict(fx.counter)
    summary = fx.run(case_filter="smoke_case")
    assert case_analysis(summary)["schema"] == "nemo.eval_author.generation_analysis.v1"
    assert path.read_bytes() == original
    assert fx.counter == calls


def test_negative_gap_reason_from_stage_3_is_the_stage_5_missing_reason(
    multi: tuple[Fixture, dict[str, Any]], tmp_path: Path
) -> None:
    fx, _ = multi
    work = copied_work_root(fx, tmp_path)
    receipt = work / "cases" / "case-0000" / "generation" / "subset-000000" / "receipt.json"
    edit_json(receipt, lambda r: r.update(status="unavailable", unavailable_reason="negative_gap"))
    row = {s.eval_subset_id: s for s in build_smoke_case(load_experiment(fx.exp), work).subsets}["s1"]
    assert row.status == "unavailable"
    assert row.missing_reason == "negative_gap"
    assert row.r is None


def test_build_case_analysis_marks_negative_gap_unavailable_and_excludes_from_median(
    multi: tuple[Fixture, dict[str, Any]], tmp_path: Path
) -> None:
    fx, _ = multi
    work = copied_work_root(fx, tmp_path)
    subset_receipt = work / "cases" / "case-0000" / "metric-subsets" / "subset-000000" / "receipt.json"
    edit_json(subset_receipt, lambda r: r["score"].__setitem__("value", 1.5))
    analysis = build_smoke_case(load_experiment(fx.exp), work)
    row = {s.eval_subset_id: s for s in analysis.subsets}["s1"]
    assert row.status == "unavailable"
    assert row.missing_reason == "negative_gap"
    assert row.r is None
    assert analysis.defined_r_count == 4


def test_r_above_one_is_included_in_case_median_r(tmp_path: Path) -> None:
    subsets: list[dict[str, object]] = [
        {"eval_subset_id": "s1", "task_ids": ["alpha"]},
        {"eval_subset_id": "s2", "task_ids": ["alpha", "beta"]},
    ]
    script = {
        "s1": {
            "tasks": {
                "s1-beta": _task("beta"),
                "s1-gamma": _task("gamma"),
                "s1-delta": _task("delta"),
            }
        },
        "s2": {"tasks": {"s2-gamma": _task("gamma")}},
    }
    fx = make_fixture(tmp_path, script, subsets=subsets)
    delta_instruction = load_experiment(fx.exp).cases["smoke_case"].task_paths["delta"] / "instruction.md"
    delta_instruction.write_text("TOOL: alpha\n", encoding="utf-8")
    sign_experiment(fx.exp, resign=True)

    summary = fx.run()
    analysis = case_analysis(summary)
    by_id = subsets_by_id(summary)
    assert analysis["m_full"] == pytest.approx(0.75)
    assert by_id["s1"]["m_after"] == pytest.approx(1.0)
    assert by_id["s1"]["r"] == pytest.approx(1.5)
    assert by_id["s2"]["r"] == pytest.approx(1.0)
    assert analysis["defined_r_count"] == 2
    assert analysis["median_r"] == pytest.approx(1.25)

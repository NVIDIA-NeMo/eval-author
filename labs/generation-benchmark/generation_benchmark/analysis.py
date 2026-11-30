# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Stage 5: check that each case used one metric, compute `ΔMᵢ` and `Rᵢ`, and write `generation-analysis.json`."""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from pathlib import Path

from metric_benchmark.io import digest_bytes, digest_file, json_bytes, read_json

from generation_benchmark.models import (
    STAGE4_OUTCOMES,
    Analysis,
    CaseAnalysis,
    LoadedCase,
    LoadedExperiment,
    MetricCommandReceipt,
    OutcomeCounts,
    ScoreRequest,
    Stage3GenerationReceipt,
    Stage4Outcome,
    Stage4SubsetReceipt,
    StatusCounts,
    SubsetAnalysis,
)
from generation_benchmark.reference_metric import covered_tools
from generation_benchmark.staging import atomic_write_bytes, subset_dir_names

ANALYSIS_FILE = "generation-analysis.json"
REFERENCE_SCORE_OUTPUT_TYPE = "generation_benchmark.reference_metric:ToolCallsScoreOutput"
COVERAGE_REPORT = "audit-coverage-report.json"


@dataclass(frozen=True)
class _Measurement:
    directory: Path
    receipt: MetricCommandReceipt
    request: ScoreRequest

    @property
    def value(self) -> float | None:
        if self.receipt.status != "complete" or self.receipt.score is None:
            return None
        return self.receipt.score.value

    def identity(self) -> tuple[object, ...]:
        r = self.receipt
        return (r.command, r.metric_block_sha256, r.metric_digest, r.metric_setup_sha256, self.request.metric_setup_dir)


class _Inputs:
    """The receipts stage 5 reads, keyed by path relative to the case directory, for `inputs_sha256`."""

    def __init__(self) -> None:
        self.digests: dict[str, dict[str, str]] = {}

    def read(self, case_id: str, case_dir: Path, rel: str) -> object:
        path = case_dir / rel
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"case {case_id}, path {path.parent}: missing stage receipt; run stages 0-4 first")
        self.digests.setdefault(case_id, {})[rel] = digest_file(path)
        return read_json(path)


def _measurement(inputs: _Inputs, case_id: str, case_dir: Path, rel_dir: str) -> _Measurement:
    directory = case_dir / rel_dir
    receipt = MetricCommandReceipt.model_validate(inputs.read(case_id, case_dir, f"{rel_dir}/receipt.json"))
    request_path = directory / "request.json"
    if request_path.is_symlink() or not request_path.is_file() or digest_file(request_path) != receipt.request_sha256:
        raise ValueError(f"case {case_id}, path {directory}: request.json differs from its measurement receipt")
    return _Measurement(directory, receipt, ScoreRequest.model_validate(read_json(request_path)))


def _covered(m: _Measurement, *, case_id: str, required: bool) -> set[str] | None:
    report = m.directory / "output" / COVERAGE_REPORT
    if report.is_symlink() or not report.is_file():
        if required:
            raise ValueError(f"case {case_id}, path {report}: missing {COVERAGE_REPORT} for the tool_calls metric")
        return None
    if m.receipt.output_files.get(COVERAGE_REPORT) != digest_file(report):
        raise ValueError(f"case {case_id}, path {report}: published metric output differs from its receipt")
    return set(covered_tools(read_json(report)))


def _check_same_metric(case_id: str, measurements: list[_Measurement]) -> None:
    first = measurements[0]
    for m in measurements[1:]:
        if m.identity() != first.identity():
            raise ValueError(
                f"case {case_id}, path {m.directory}: measurement names a different metric command or "
                f"metric-setup/ than {first.directory}"
            )


def _check_covered_sets(
    *,
    case_id: str,
    subset_id: str,
    full: _Measurement,
    subset: _Measurement,
    plus: _Measurement | None,
    reference: bool,
) -> None:
    """For the `tool_calls` metric: covered(Bᵢ) ⊆ covered(B) and covered(Bᵢ) ⊆ covered(Bᵢ⁺)."""
    if full.receipt.status != "complete" or subset.receipt.status != "complete":
        return
    covered: dict[Path, set[str]] = {}
    for m in (full, subset, plus):
        if m is None or m.receipt.status != "complete":
            continue
        names = _covered(m, case_id=case_id, required=reference)
        if names is None:
            return
        covered[m.directory] = names
    for other, label in ((full, "B"), (plus, "Bᵢ⁺")):
        if other is None or other.directory not in covered:
            continue
        missing = sorted(covered[subset.directory] - covered[other.directory])
        if missing:
            raise ValueError(
                f"case {case_id}, subset {subset_id}, path {other.directory}: covered set of Bᵢ is not a subset "
                f"of the covered set of {label}; missing {', '.join(missing)}"
            )


def _outcome_counts(task_outcomes: dict[str, list[Stage4Outcome]]) -> OutcomeCounts:
    counts = dict.fromkeys(STAGE4_OUTCOMES, 0)
    for outcomes in task_outcomes.values():
        for outcome in outcomes:
            counts[outcome] += 1
    return OutcomeCounts(**counts)


def _sum_outcomes(counts: list[OutcomeCounts]) -> OutcomeCounts:
    return OutcomeCounts(**{name: sum(getattr(c, name) for c in counts) for name in STAGE4_OUTCOMES})


def _status_counts(subsets: list[SubsetAnalysis]) -> StatusCounts:
    return StatusCounts(
        included=sum(s.status == "included" for s in subsets),
        partial=sum(s.status == "included" and s.partial for s in subsets),
        zero_gap=sum(s.status == "zero_gap" for s in subsets),
        unavailable=sum(s.status == "unavailable" for s in subsets),
    )


def _median(values: list[float]) -> float | None:
    return float(statistics.median(values)) if values else None


def _analyze_subset(
    inputs: _Inputs,
    *,
    case_id: str,
    case_dir: Path,
    subset_id: str,
    dir_name: str,
    full: _Measurement,
    reference: bool,
    measurements: list[_Measurement],
) -> SubsetAnalysis:
    subset = _measurement(inputs, case_id, case_dir, f"metric-subsets/{dir_name}")
    measurements.append(subset)
    generation = Stage3GenerationReceipt.model_validate(
        inputs.read(case_id, case_dir, f"generation/{dir_name}/receipt.json")
    )
    m_full = full.value
    m_before = subset.value
    base: dict[str, object] = {
        "eval_subset_id": subset_id,
        "partial": generation.status == "partial",
        "m_before": m_before,
        "outcome_counts": OutcomeCounts(),
    }
    if generation.status in ("zero_gap", "unavailable"):
        _check_covered_sets(
            case_id=case_id, subset_id=subset_id, full=full, subset=subset, plus=None, reference=reference
        )
    if generation.status == "zero_gap":
        return SubsetAnalysis.model_validate({**base, "status": "zero_gap"})
    if generation.status == "unavailable":
        return SubsetAnalysis.model_validate(
            {**base, "status": "unavailable", "missing_reason": generation.unavailable_reason}
        )

    stage4 = Stage4SubsetReceipt.model_validate(
        inputs.read(case_id, case_dir, f"execution-gen/{dir_name}/receipt.json")
    )
    base.update(
        generated_tasks=stage4.generated_tasks,
        outcome_counts=_outcome_counts(stage4.task_outcomes),
        task_outcomes=stage4.task_outcomes,
        structural_rules=stage4.structural_rules,
        m_after_source=stage4.m_after_source,
    )
    plus: _Measurement | None = None
    if stage4.m_after_source == "measured":
        plus = _measurement(inputs, case_id, case_dir, f"metric-plus/{dir_name}")
        if inputs.digests[case_id][f"metric-plus/{dir_name}/receipt.json"] != stage4.metric_plus_receipt_sha256:
            raise ValueError(f"case {case_id}, path {plus.directory}: metric-plus receipt differs from stage 4 receipt")
        measurements.append(plus)
    _check_covered_sets(case_id=case_id, subset_id=subset_id, full=full, subset=subset, plus=plus, reference=reference)

    if m_full is None or m_before is None:
        reason = subset.receipt.unavailable_reason or "stage 2 M(Bᵢ) unavailable"
        return SubsetAnalysis.model_validate({**base, "status": "unavailable", "missing_reason": reason})
    if plus is None:
        m_after = m_before
    else:
        m_after = plus.value
        if m_after is None:
            reason = plus.receipt.unavailable_reason or (
                plus.receipt.score.missing_score_reason if plus.receipt.score is not None else None
            )
            return SubsetAnalysis.model_validate(
                {**base, "status": "unavailable", "missing_reason": reason or "null M(Bᵢ⁺)"}
            )
    gap = m_full - m_before
    if gap == 0:
        return SubsetAnalysis.model_validate({**base, "status": "zero_gap", "m_after": m_after})
    delta_m = m_after - m_before
    return SubsetAnalysis.model_validate(
        {**base, "status": "included", "m_after": m_after, "delta_m": delta_m, "r": delta_m / gap}
    )


def _analyze_case(inputs: _Inputs, loaded: LoadedExperiment, lc: LoadedCase, case_dir: Path) -> CaseAnalysis:
    case_id = lc.definition.case_id
    full = _measurement(inputs, case_id, case_dir, "metric-full")
    if full.value is None:
        raise ValueError(f"case {case_id}, path {full.directory}: M(B) is not numeric")
    score_output = loaded.experiment.metric.score.output
    reference = score_output is not None and score_output.type == REFERENCE_SCORE_OUTPUT_TYPE
    measurements = [full]
    subsets = [
        _analyze_subset(
            inputs,
            case_id=case_id,
            case_dir=case_dir,
            subset_id=subset_id,
            dir_name=dir_name,
            full=full,
            reference=reference,
            measurements=measurements,
        )
        for subset_id, dir_name in subset_dir_names(lc).items()
    ]
    _check_same_metric(case_id, measurements)
    defined_r = [s.r for s in subsets if s.r is not None]
    return CaseAnalysis(
        case_id=case_id,
        m_full=full.value,
        median_r=_median(defined_r),
        defined_r_count=len(defined_r),
        delta_m_values=[s.delta_m for s in subsets if s.status == "included" and s.delta_m is not None],
        status_counts=_status_counts(subsets),
        outcome_counts=_sum_outcomes([s.outcome_counts for s in subsets]),
        subsets=subsets,
    )


def build_analysis(loaded: LoadedExperiment, run_id: str, work_root: Path) -> Analysis:
    """Read every case's saved receipts and scores and compute the analysis; write nothing."""
    inputs = _Inputs()
    cases = [
        _analyze_case(inputs, loaded, lc, work_root / "cases" / f"case-{lc.index:04d}")
        for lc in sorted(loaded.cases.values(), key=lambda c: c.index)
    ]
    benchmark_id = loaded.experiment.benchmark_id
    inputs_sha256 = digest_bytes(
        json_bytes({"benchmark_id": benchmark_id, "run_id": run_id, "receipts": inputs.digests})
    )
    defined_r = [s.r for c in cases for s in c.subsets if s.r is not None]
    all_subsets = [s for c in cases for s in c.subsets]
    return Analysis(
        benchmark_id=benchmark_id,
        run_id=run_id,
        inputs_sha256=inputs_sha256,
        median_r=_median(defined_r),
        defined_r_count=len(defined_r),
        delta_m_values=[v for c in cases for v in c.delta_m_values],
        status_counts=_status_counts(all_subsets),
        outcome_counts=_sum_outcomes([c.outcome_counts for c in cases]),
        cases=cases,
    )


def analyze(loaded: LoadedExperiment, run_id: str, work_root: Path) -> Analysis:
    """Run stage 5: reuse `generation-analysis.json` when its inputs match, else write it."""
    analysis = build_analysis(loaded, run_id, work_root)
    payload = json_bytes(analysis.to_payload())
    path = work_root / ANALYSIS_FILE
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f"path {path}: {ANALYSIS_FILE} must be a regular file; use --invalidate-stage analysis")
    if path.is_file():
        try:
            existing = Analysis.model_validate(read_json(path))
        except (OSError, ValueError) as exc:
            raise ValueError(f"path {path}: published analysis is invalid; use --invalidate-stage analysis") from exc
        if existing.inputs_sha256 == analysis.inputs_sha256:
            if path.read_bytes() != payload:
                raise ValueError(f"path {path}: published analysis changed; use --invalidate-stage analysis")
            return existing
    atomic_write_bytes(path, payload)
    return analysis

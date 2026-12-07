# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Run or reuse `metric.score.command` on one task set; stages 1, 2, and 4 share it."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from metric_benchmark.io import digest_bytes, digest_file, json_bytes, read_json

from generation_benchmark.digests import directory_manifest, is_skipped_path
from generation_benchmark.models import (
    LoadedCase,
    LoadedExperiment,
    LockEntry,
    MetricCommandReceipt,
    Score,
    ScoreRequest,
    ScoreTrialEntry,
    Stage1ExecutionRow,
    Task,
)
from generation_benchmark.signing import ComputedLock
from generation_benchmark.staging import atomic_write_bytes, copy_tree_filtered
from generation_benchmark.validation import invoke_workspace_command, validate_directory_output

MetricScope = Literal["full", "subset", "plus"]
_INVALIDATE_STAGE_BY_SCOPE: dict[MetricScope, str] = {"full": "baseline", "subset": "subsets", "plus": "measure"}


@dataclass(frozen=True)
class MetricTrial:
    """One trial staged for the metric: its source directory and its path under the invocation directory."""

    task: Task
    status: str
    source: Path
    trial_path: str
    skip_non_regular: bool = False


def _copy_tree_skipping_non_regular(src: Path, dst: Path) -> None:
    """Copy *src* to *dst*, skipping skipped names, symlinks, and non-regular entries."""
    if src.is_symlink() or not src.is_dir():
        raise ValueError(f"trial directory must be a real directory: {src}")
    src = src.resolve()
    dst.mkdir(parents=True, exist_ok=True)
    for root, dirs, files in os.walk(src, followlinks=False):
        root_path = Path(root)
        rel_root = PurePosixPath(root_path.relative_to(src).as_posix())
        pruned: list[str] = []
        for dirname in sorted(dirs):
            rel = rel_root / dirname
            full_dir = root_path / dirname
            if is_skipped_path(rel.parts) or full_dir.is_symlink():
                continue
            (dst / rel).mkdir(parents=True, exist_ok=True)
            pruned.append(dirname)
        dirs[:] = pruned
        for filename in sorted(files):
            rel = rel_root / filename
            full_file = root_path / filename
            if is_skipped_path(rel.parts) or full_file.is_symlink() or not full_file.is_file():
                continue
            shutil.copy2(full_file, dst / rel)


def stage1_metric_trials(rows: list[Stage1ExecutionRow], execution_dir: Path) -> list[MetricTrial]:
    return [
        MetricTrial(
            task=row.task,
            status=row.status,
            source=execution_dir / row.native_results_path,
            trial_path=f"workspace/trials/{row.task.task_id}",
        )
        for row in rows
    ]


def case_settings_digests(case_id: str, lc: LoadedCase, verified: dict[str, LockEntry]) -> dict[str, str]:
    return {dotted: verified[f"cases[{case_id}].settings.{dotted}"].sha256 for dotted in sorted(lc.case_settings_refs)}


def run_or_reuse_metric_score(
    *,
    loaded: LoadedExperiment,
    computed: ComputedLock,
    verified: dict[str, LockEntry],
    lc: LoadedCase,
    scope: MetricScope,
    subset_id: str | None,
    inv_dir: Path,
    tasks: list[Task],
    trials: list[MetricTrial],
    execution_receipt_sha256: str,
    metric_setup_dir: Path | None,
    metric_setup_sha256: str | None,
    kill_grace_seconds: float,
) -> tuple[MetricCommandReceipt, str]:
    exp = loaded.experiment
    case_id = lc.definition.case_id
    score_cfg = exp.metric.score
    extra_pp = [loaded.experiment_dir]
    settings_sha = case_settings_digests(case_id, lc, verified)
    invalidate_hint = f"use --invalidate-stage {_INVALIDATE_STAGE_BY_SCOPE[scope]}"

    sorted_trials = sorted(trials, key=lambda t: (t.task.key(), t.trial_path))
    trial_entries = [
        ScoreTrialEntry(
            task_id=trial.task.task_id,
            revision=trial.task.revision,
            status=trial.status,
            trial_path=trial.trial_path,
        )
        for trial in sorted_trials
    ]
    score_req = ScoreRequest(
        case_id=case_id,
        scope=scope,
        subset_id=subset_id,
        metric_setup_dir=str(metric_setup_dir) if metric_setup_dir is not None else None,
        tasks=sorted(tasks, key=lambda t: t.key()),
        trials=trial_entries,
        settings=lc.resolved_settings,
    )
    req_bytes = json_bytes(score_req.to_payload())
    request_sha256 = digest_bytes(req_bytes)
    trial_set = [trial.task.task_id for trial in sorted_trials]

    receipt_path = inv_dir / "receipt.json"
    output_dir = inv_dir / "output"

    if receipt_path.is_file():
        existing = MetricCommandReceipt.model_validate(read_json(receipt_path))
        if output_dir.exists():
            current_output_files = directory_manifest(output_dir)
            if current_output_files != existing.output_files:
                raise ValueError(f"case {case_id}, path {inv_dir}: published metric output changed; {invalidate_hint}")
        elif existing.output_files:
            raise ValueError(
                f"case {case_id}, path {inv_dir}: published metric output directory missing; {invalidate_hint}"
            )

        pins_match = (
            existing.case_id == case_id
            and existing.scope == scope
            and existing.subset_id == subset_id
            and existing.command == score_cfg.command
            and existing.metric_digest == computed.score_digest_sha256
            and existing.metric_block_sha256 == verified["metric"].sha256
            and existing.metric_setup_sha256 == metric_setup_sha256
            and existing.settings_sha256 == settings_sha
            and existing.execution_receipt_sha256 == execution_receipt_sha256
            and existing.request_sha256 == request_sha256
            and existing.trial_set == trial_set
        )
        if pins_match:
            if existing.status == "complete":
                validate_directory_output(
                    score_cfg.output,
                    output_dir,
                    timeout_seconds=score_cfg.timeout_seconds,
                    require_score_output=True,
                    case_id=case_id,
                    subset_id=subset_id,
                    extra_pythonpath=extra_pp,
                    kill_grace_seconds=kill_grace_seconds,
                )
            return existing, digest_file(receipt_path)
        shutil.rmtree(inv_dir)

    inv_dir.mkdir(parents=True, exist_ok=True)
    workspace_dir = inv_dir / "workspace"
    workspace_dir.mkdir(parents=True, exist_ok=True)
    for trial in sorted_trials:
        dst = inv_dir / trial.trial_path
        if trial.skip_non_regular:
            _copy_tree_skipping_non_regular(trial.source, dst)
        else:
            copy_tree_filtered(trial.source, dst)
    output_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(inv_dir / "request.json", req_bytes)

    result = invoke_workspace_command(
        score_cfg.command,
        invocation_dir=inv_dir,
        timeout_seconds=score_cfg.timeout_seconds,
        workspace_dir=workspace_dir,
        output_arg="output",
        extra_pythonpath=extra_pp,
        kill_grace_seconds=kill_grace_seconds,
    )

    unavailable_reason: str | None = None
    parsed_score: Score | None = None
    if result.workspace_modified:
        unavailable_reason = "workspace_modified"
        if output_dir.exists():
            shutil.rmtree(output_dir)
    elif result.timed_out:
        unavailable_reason = result.error or f"metric.score.command timed out after {score_cfg.timeout_seconds}s"
    elif not result.succeeded:
        unavailable_reason = result.error or f"metric.score.command failed ({result.returncode})"
    else:
        try:
            validated = validate_directory_output(
                score_cfg.output,
                output_dir,
                timeout_seconds=score_cfg.timeout_seconds,
                require_score_output=True,
                case_id=case_id,
                subset_id=subset_id,
                extra_pythonpath=extra_pp,
                kill_grace_seconds=kill_grace_seconds,
            )
            score_obj = validated.get("score")
            if not isinstance(score_obj, Score):
                raise ValueError(f"case {case_id}, path {output_dir}: missing validated score")
            parsed_score = score_obj
            if parsed_score.value is None:
                unavailable_reason = parsed_score.missing_score_reason or "null_score"
        except ValueError as exc:
            if scope == "full":
                raise
            unavailable_reason = str(exc)

    if unavailable_reason is not None and scope == "full" and parsed_score is None:
        raise ValueError(f"case {case_id}, path {inv_dir}: {unavailable_reason}")

    status: Literal["complete", "unavailable"] = "unavailable" if unavailable_reason is not None else "complete"
    output_manifest = directory_manifest(output_dir) if output_dir.is_dir() else {}
    receipt = MetricCommandReceipt(
        case_id=case_id,
        scope=scope,
        subset_id=subset_id,
        command=score_cfg.command,
        metric_digest=computed.score_digest_sha256,
        metric_block_sha256=verified["metric"].sha256,
        metric_setup_sha256=metric_setup_sha256,
        settings_sha256=settings_sha,
        execution_receipt_sha256=execution_receipt_sha256,
        request_sha256=request_sha256,
        trial_set=trial_set,
        status=status,
        score=parsed_score,
        unavailable_reason=unavailable_reason,
        output_files=output_manifest,
    )
    atomic_write_bytes(receipt_path, json_bytes(receipt.to_payload()))
    return receipt, digest_file(receipt_path)

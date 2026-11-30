# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Validate matrix accounting, native Harbor observations, and evidence paths."""

import warnings
from pathlib import Path

from harbor.models.task.task import Task as HarborTask
from harbor.models.trial.config import AgentConfig
from harbor.models.trial.result import TrialResult

from metric_benchmark.config import (
    Agent,
    Case,
    LoadedCases,
    ScoringConfig,
    ScoringPolicy,
    file_manifest,
)
from metric_benchmark.io import check_file_tree, read_json
from metric_benchmark.models import ExecutionManifest, RawResults, Score, resolve_evidence, unique


def agent_config(
    agent: Agent, root: Path, *, recorded_root: Path | None = None, allow_unsigned: bool = False
) -> AgentConfig:
    def resolve(value):
        if isinstance(value, str) and value.startswith("{input:") and value.endswith("}"):
            name = value[7:-1]
            if name not in agent.inputs:
                raise ValueError(f"unknown agent input: {name}")
            source = agent.inputs[name]
            local = source.resolve(root, allow_unsigned=allow_unsigned)
            return str(recorded_root / source.path) if recorded_root is not None else str(local)
        if isinstance(value, dict):
            return {k: resolve(v) for k, v in value.items()}
        if isinstance(value, list):
            return [resolve(v) for v in value]
        return value

    values = resolve(agent.harbor)
    if set(values) - AgentConfig.model_fields.keys():
        raise ValueError("unknown Harbor agent configuration field")
    if bool(values.get("name")) == bool(values.get("import_path")):
        raise ValueError("agent must select exactly one Harbor name or import_path")
    return AgentConfig.model_validate(values)


def task_checksum(task: HarborTask) -> str:
    # Compare the legacy checksum carried by native result.json. Lock digests
    # are a different identity and cannot be substituted when validating saved
    # results. This compatibility path is pinned to Harbor 0.24.0.
    with warnings.catch_warnings(action="ignore", category=DeprecationWarning):
        return task.checksum


def native_observation(trial: TrialResult, metric: str) -> tuple[str, Score]:
    if trial.finished_at is None:
        raise ValueError("native trial has not finished")
    if trial.exception_info is not None:
        return "error", Score(
            value=None, missing_score_reason=f"execution error: {trial.exception_info.exception_type}"
        )
    if trial.step_results:
        raise ValueError("multi-step Harbor observations need an explicit aggregation policy")
    rewards = trial.verifier_result.rewards if trial.verifier_result else None
    if not rewards or metric not in rewards or rewards[metric] is None:
        return "succeeded", Score(value=None, missing_score_reason=f"native verifier metric absent: {metric}")
    return "succeeded", Score(value=rewards[metric])


def native_measurements(trial: TrialResult) -> tuple[str, dict[str, Score]]:
    rewards = trial.verifier_result.rewards if trial.verifier_result else None
    measurements = {metric: native_observation(trial, metric)[1] for metric in (rewards or {"reward": None})}
    status, _ = native_observation(trial, next(iter(measurements)))
    return status, measurements


def validate_matrix_run_ids(case: Case, raw: RawResults) -> dict[str, str]:
    if raw.task_inventory != case.task_inventory.tasks:
        raise ValueError("results task inventory differs from benchmark case")
    runs: dict[str, str] = {}
    for row in raw.execution_results:
        if runs.setdefault(row.agent_bundle_id, row.agent_run_id) != row.agent_run_id:
            raise ValueError(f"case {case.case_id}, agent {row.agent_bundle_id}: select one run per agent")
    expected = {agent.agent_bundle_id for agent in case.agents()}
    if set(runs) != expected:
        raise ValueError(
            f"case {case.case_id}: incomplete agent x task matrix; "
            f"missing agents: {sorted(expected - runs.keys())}; unexpected agents: {sorted(runs.keys() - expected)}"
        )
    unique(list(runs.values()), "selected run IDs")
    return runs


def selection_for_results(case: Case, raw: RawResults, scoring: ScoringPolicy) -> ScoringConfig:
    return case.selection(validate_matrix_run_ids(case, raw), scoring)


def recorded_input_root(task_path: Path | None, relative: str) -> Path:
    """Recover the producer's root lexically; never open paths on that machine."""
    parts = Path(relative).parts
    if (
        task_path is None
        or not task_path.is_absolute()
        or ".." in task_path.parts
        or task_path.parts[-len(parts) :] != parts
    ):
        raise ValueError(f"native task path does not match prepared source {relative}")
    return task_path.parents[len(parts) - 1]


def validate_results(
    raw: RawResults, case: Case, root: Path, input_root: Path, *, allow_unsigned: bool = False
) -> dict:
    """Validate an accounted matrix; unavailable observations remain unavailable.

    This validates structural consistency, not whether a mutation actually changed
    behavior, the verifier is correct, or a model judgment is scientifically sound.
    """
    summary = _validate_result_summary(raw, case, root, input_root, allow_unsigned=allow_unsigned)
    manifest = file_manifest(root)
    # The index is hashed separately and may be published after backend validation.
    manifest.pop("results.json", None)
    return {**summary, "files": manifest}


def validate_source_results(
    raw: RawResults, case: Case, root: Path, input_root: Path, *, allow_unsigned: bool = False
) -> None:
    # Native proofs still verify referenced bytes; publication hashes the complete tree.
    _validate_result_summary(raw, case, root, input_root, allow_unsigned=allow_unsigned)
    check_file_tree(root)


def _validate_result_summary(
    raw: RawResults, case: Case, root: Path, input_root: Path, *, allow_unsigned: bool
) -> dict:
    # Revalidate callers' mutable model instances as well as file inputs.
    raw = RawResults.model_validate(raw.model_dump())
    validate_matrix_run_ids(case, raw)
    agents = {a.agent_bundle_id: a for a in case.agents()}
    expected = {
        (a, t.task_id, t.revision, repetition)
        for a in agents
        for t in case.task_inventory.tasks
        for repetition in range(1, case.repetitions + 1)
    }
    tasks = {
        tid: HarborTask(source.resolve(input_root, allow_unsigned=allow_unsigned))
        for tid, source in case.task_sources.items()
    }
    checksums = {tid: task_checksum(task) for tid, task in tasks.items()}
    configs: dict[tuple[str, Path], AgentConfig] = {}
    groups: dict[tuple, list] = {}
    paths = set()
    unavailable = []
    identity_cache = {}
    for row in raw.execution_results:
        try:
            key = (row.agent_bundle_id, *row.evaluation.task.key(), row.evaluation.repetition)
            if key not in expected:
                raise ValueError("unexpected agent or task in results")
            groups.setdefault(key, []).append(row)
            if row.status == "missing":
                if (
                    not row.metrics
                    or any(score.value is not None for score in row.metrics.values())
                    or not row.unavailable_evidence.get("native_results")
                ):
                    raise ValueError("missing execution needs unavailable score and evidence reason")
                if (root / row.native_results_path).exists():
                    raise ValueError("missing execution unexpectedly has native evidence")
                if raw.backend == "scaled_evals":
                    from metric_benchmark.scaled_import import verify_scaled_identity

                    verify_scaled_identity(
                        row, case, root, input_root, None, identity_cache, allow_unsigned=allow_unsigned
                    )
            else:
                if row.native_results_path in paths:
                    raise ValueError("native trial evidence reused by multiple observations")
                paths.add(row.native_results_path)
                native = resolve_evidence(root, row.native_results_path)
                if row.native_results_format != "directory" or not native.is_dir():
                    raise ValueError("native validation currently requires a Harbor trial directory")
                trial = TrialResult.model_validate(read_json(resolve_evidence(native, "result.json")))
                task = row.evaluation.task.task_id
                prepared_task = tasks[task]
                if trial.trial_name != native.name:
                    raise ValueError("native trial identity differs from directory")
                if raw.backend == "scaled_evals":
                    from metric_benchmark.scaled_import import verified_scaled_measurements, verify_scaled_identity

                    verify_scaled_identity(
                        row, case, root, input_root, trial, identity_cache, allow_unsigned=allow_unsigned
                    )
                    status, observed = verified_scaled_measurements(row, root, trial)
                else:
                    if trial.task_name != prepared_task.name or trial.task_checksum != checksums[task]:
                        raise ValueError("native task identity or checksum differs from prepared input")
                    producer_root = recorded_input_root(trial.config.task.path, case.task_sources[task].path)
                    config_key = row.agent_bundle_id, producer_root
                    if config_key not in configs:
                        configs[config_key] = agent_config(
                            agents[row.agent_bundle_id],
                            input_root,
                            recorded_root=producer_root,
                            allow_unsigned=allow_unsigned,
                        )
                    if trial.config.agent != configs[config_key]:
                        raise ValueError("native agent configuration differs from benchmark")
                    status, observed = native_measurements(trial)
                if status != row.status or row.metrics != observed:
                    raise ValueError("native status or measurement differs from index")
            for metric, score in row.metrics.items():
                if score.value is None:
                    unavailable.append(
                        {
                            "agent": row.agent_bundle_id,
                            "task": key[1],
                            "attempt": row.evaluation.execution,
                            "repetition": row.evaluation.repetition,
                            "metric": metric,
                            "missing_score_reason": score.missing_score_reason,
                        }
                    )
        except (OSError, ValueError) as error:
            raise ValueError(
                f"case {case.case_id}, agent {row.agent_bundle_id}, task {row.evaluation.task.task_id}, "
                f"evidence {row.native_results_path}: {error}"
            ) from error
    if set(groups) != expected:
        raise ValueError("results do not account for the complete agent x task matrix")
    for rows in groups.values():
        if len({r.evaluation.evaluation_id for r in rows}) != 1:
            raise ValueError("ambiguous evaluations for agent/task repetition")
    return {
        "case_id": case.case_id,
        "run_id": raw.run_id,
        "expected_pairs": len(expected),
        "observations": len(raw.execution_results),
        "unavailable": unavailable,
    }


def read_case_index(root: Path, manifest: ExecutionManifest, case_id: str) -> tuple[Path, RawResults]:
    try:
        if case_id not in manifest.cases:
            raise ValueError("missing from execution.json")
        index = resolve_evidence(root, manifest.cases[case_id])
        if index.name != "results.json":
            raise ValueError("index must be named results.json")
        raw = RawResults.model_validate(read_json(index))
        if raw.backend != manifest.backend:
            raise ValueError("case backend differs from execution.json")
        if raw.run_id != manifest.run_id:
            raise ValueError("run_id differs from execution.json")
        return index, raw
    except (OSError, ValueError) as error:
        raise ValueError(f"case {case_id}: {error}") from error


def validate_experiment_results(loaded: LoadedCases, root: Path, *, case_id: str | None = None) -> dict:
    return _validate_experiment(loaded, root, case_id=case_id, report=True)


def validate_experiment_source(loaded: LoadedCases, root: Path, *, case_id: str | None = None) -> None:
    _validate_experiment(loaded, root, case_id=case_id, report=False)


def _validate_experiment(loaded: LoadedCases, root: Path, *, case_id: str | None, report: bool) -> dict:
    manifest = ExecutionManifest.model_validate(read_json(resolve_evidence(root, "execution.json")))
    if manifest.cases_sha256 != loaded.identity:
        raise ValueError("execution case definitions differ from supplied cases")
    selected = {case_id: loaded.case(case_id)} if case_id is not None else loaded.cases
    missing = selected.keys() - manifest.cases.keys()
    unexpected = manifest.cases.keys() - loaded.cases.keys()
    if missing or unexpected:
        raise ValueError(
            f"results case inventory differs; missing: {sorted(missing)}; unexpected: {sorted(unexpected)}"
        )
    reports = {}
    directories = set()
    for selected_id, prepared in selected.items():
        index, raw = read_case_index(root, manifest, selected_id)
        try:
            if index.parent in directories:
                raise ValueError("results directory reused by multiple cases")
            directories.add(index.parent)
            validator = validate_results if report else validate_source_results
            result = validator(
                raw,
                prepared.case,
                index.parent,
                prepared.root,
                allow_unsigned=prepared.allow_unsigned,
            )
            if result is not None:
                reports[selected_id] = result
        except (OSError, ValueError) as error:
            raise ValueError(f"case {selected_id}: {error}") from error
    return {"run_id": manifest.run_id, "cases": reports}

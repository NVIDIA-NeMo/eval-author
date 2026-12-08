# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Stage 4: check and run each subset's `Gᵢ` on the host, record the outcomes, and measure `M(Bᵢ⁺)`."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harbor.models.job.config import JobConfig
from harbor.models.task.task import Task as HarborTask
from harbor.models.trial.config import AgentConfig
from harbor.models.trial.result import TrialResult
from metric_benchmark.io import digest_bytes, digest_file, json_bytes, read_json

from generation_benchmark.models import (
    STAGE4_AGENTS,
    STAGE4_OUTCOMES,
    LoadedCase,
    LoadedExperiment,
    LockEntry,
    Score,
    Stage1Results,
    Stage3GenerationReceipt,
    Stage4Agent,
    Stage4ExecutionRow,
    Stage4Outcome,
    Stage4Results,
    Stage4SubsetReceipt,
    Subset,
    Task,
    resolve_evidence,
)
from generation_benchmark.scoring import MetricTrial, run_or_reuse_metric_score, stage1_metric_trials
from generation_benchmark.signing import ComputedLock
from generation_benchmark.staging import atomic_write_bytes, subset_dir_names
from generation_benchmark.validation import (
    check_task_directory,
    extract_trial_rewards,
    harbor_job_config,
    resolve_harbor_agent_config,
    task_checksum,
)

JOB_NAME = "run-0001"
# Per trial, the files stage 4 reads. Harbor writes the verifier reward as reward.txt or reward.json.
JOB_RECEIPT_TRIAL_FILES = ("result.json", "agent/trajectory.json", "verifier/reward.txt", "verifier/reward.json")
_UNRUN_OUTCOMES: tuple[Stage4Outcome, ...] = ("oracle_failed", "nop_no_reward", "agent_error", "agent_no_trace")
SANDBOX_UNSAFE_RULES = frozenset(
    {
        "invalid_directory",
        "unsafe_name",
        "non_ordinary_entry",
        "compose_file",
        "invalid_task_toml",
        "template",
        "mcp_servers",
        "docker_image",
    }
)


@dataclass(frozen=True)
class _SubsetPaths:
    name: str
    generation: Path
    tasks_root: Path
    published: Path
    execution: Path
    metric_plus: Path


def _remove(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def _changed(case_id: str, path: Path) -> ValueError:
    return ValueError(
        f"case {case_id}, path {path}: published measure directory changed; use --invalidate-stage measure"
    )


def _generated_task_ids(paths: _SubsetPaths, receipt: Stage3GenerationReceipt, case_id: str) -> list[str]:
    root = paths.tasks_root
    found = sorted(e.name for e in root.iterdir() if e.is_dir() and not e.is_symlink()) if root.is_dir() else []
    if found != receipt.generated_tasks:
        raise ValueError(
            f"case {case_id}, path {paths.generation}: published generation directory changed; "
            "use --invalidate-stage generate"
        )
    return found


def _agent_configs(lc: LoadedCase) -> dict[Stage4Agent, AgentConfig]:
    return {
        "agent": resolve_harbor_agent_config(lc.agent, lc.cases_root),
        "oracle": AgentConfig.model_validate({"name": "oracle"}),
        "nop": AgentConfig.model_validate({"name": "nop"}),
    }


def _load_harbor_tasks(
    tasks_root: Path, task_ids: list[str], rules: dict[str, list[str]]
) -> tuple[dict[str, HarborTask], dict[str, str]]:
    """Split *task_ids* into safe tasks Harbor loads and the error for each task that must not or cannot run."""
    loaded: dict[str, HarborTask] = {}
    errors: dict[str, str] = {}
    for task_id in task_ids:
        unsafe = [rule for rule in rules.get(task_id, ()) if rule in SANDBOX_UNSAFE_RULES]
        if unsafe:
            errors[task_id] = f"refused to run unsafe bundle on host: {', '.join(unsafe)}"
            continue
        try:
            loaded[task_id] = HarborTask(tasks_root / task_id)
        except (OSError, ValueError) as exc:
            errors[task_id] = f"{type(exc).__name__}: {exc}"
    return loaded, errors


def _trial_rewards(trial: TrialResult) -> tuple[str, dict[str, Score]]:
    if trial.finished_at is None:
        return "error", {"reward": Score(value=None, missing_score_reason="native trial has not finished")}
    if trial.exception_info is None and trial.step_results:
        return "error", {
            "reward": Score(
                value=None,
                missing_score_reason="multi-step Harbor observations need an explicit aggregation policy",
            )
        }
    return extract_trial_rewards(trial)


def _reward(trial: TrialResult) -> float | None:
    """The trial's `reward` value, or None when the trial failed or recorded no reward."""
    _, rewards = _trial_rewards(trial)
    score = rewards.get("reward")
    return score.value if score is not None else None


def _collect_job(
    *,
    case_id: str,
    case_dir: Path,
    execution_dir: Path,
    agent: Stage4Agent,
    agent_config: AgentConfig,
    subset_dir_name: str,
    harbor_tasks: dict[str, HarborTask],
) -> dict[str, tuple[str, TrialResult]]:
    run_dir = execution_dir / "agents" / agent / JOB_NAME
    try:
        job_result = read_json(resolve_evidence(run_dir, "result.json"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"case {case_id}, path {run_dir}: {exc}") from exc
    if not isinstance(job_result, dict) or not job_result.get("finished_at"):
        raise ValueError(f"case {case_id}, path {run_dir}: Harbor job has not finished")

    by_path = {str(task.paths.task_dir): task_id for task_id, task in harbor_tasks.items()}
    by_suffix = {("generation", subset_dir_name, "output", "tasks", task_id): task_id for task_id in harbor_tasks}
    checksums = {task_id: task_checksum(task) for task_id, task in harbor_tasks.items()}
    trials: dict[str, tuple[str, TrialResult]] = {}
    for result_path in sorted(run_dir.glob("*/result.json")):
        trial_dir = result_path.parent
        rel_trial = trial_dir.relative_to(execution_dir).as_posix()
        try:
            native = TrialResult.model_validate(
                read_json(resolve_evidence(run_dir, result_path.relative_to(run_dir).as_posix()))
            )
            native_path = native.config.task.path
            task_id = None
            if native_path is not None:
                task_id = by_path.get(str(native_path)) or by_suffix.get(tuple(native_path.parts[-5:]))
            if task_id is None:
                raise ValueError(f"unexpected task path {native_path}")
            if task_id in trials:
                raise ValueError(f"duplicate trial for task {task_id}")
            if native.trial_name != trial_dir.name:
                raise ValueError(f"task {task_id}: native trial name differs from directory {trial_dir.name}")
            if native.task_name != harbor_tasks[task_id].name or native.task_checksum != checksums[task_id]:
                raise ValueError(f"task {task_id}: native task identity or checksum differs from generated task")
            if native.config.agent != agent_config:
                raise ValueError(f"task {task_id}: native agent configuration differs from the {agent} job")
            if not trial_dir.resolve().is_relative_to(case_dir.resolve()):
                raise ValueError(f"task {task_id}: trial directory resolves outside {case_dir}")
        except (OSError, ValueError) as exc:
            raise ValueError(f"case {case_id}, path {trial_dir}: {exc}") from exc
        trials[task_id] = (rel_trial, native)
    missing = sorted(set(harbor_tasks) - set(trials))
    if missing:
        raise ValueError(f"case {case_id}, path {run_dir}: missing {agent} trials for task(s): {', '.join(missing)}")
    return trials


def _trajectory_path(execution_dir: Path, rel_trial: str) -> str | None:
    try:
        path = resolve_evidence(execution_dir / rel_trial, "agent/trajectory.json")
    except (FileNotFoundError, ValueError):
        return None
    return f"{rel_trial}/agent/trajectory.json" if path.is_file() else None


def _outcomes(
    *,
    rules: list[str],
    agent: TrialResult | None,
    trajectory_path: str | None,
    oracle: TrialResult | None,
    nop: TrialResult | None,
) -> list[Stage4Outcome]:
    recorded: set[Stage4Outcome] = set()
    if rules:
        recorded.add("structural_failed")
    if agent is None or oracle is None or nop is None:
        recorded.update(_UNRUN_OUTCOMES)
    else:
        if oracle.exception_info is not None or _reward(oracle) != 1.0:
            recorded.add("oracle_failed")
        nop_reward = _reward(nop)
        if nop.exception_info is not None or nop_reward is None:
            recorded.add("nop_no_reward")
        elif nop_reward != 0.0:
            recorded.add("nop_passed")
        if agent.finished_at is None or agent.exception_info is not None or bool(agent.step_results):
            recorded.add("agent_error")
        if trajectory_path is None:
            recorded.add("agent_no_trace")
    return [outcome for outcome in STAGE4_OUTCOMES if outcome in recorded]


def _collect_rows(
    *,
    lc: LoadedCase,
    case_dir: Path,
    paths: _SubsetPaths,
    harbor_tasks: dict[str, HarborTask],
    rules: dict[str, list[str]],
) -> list[Stage4ExecutionRow]:
    case_id = lc.definition.case_id
    agents_dir = paths.execution / "agents"
    present = sorted(e.name for e in agents_dir.iterdir()) if agents_dir.is_dir() else []
    expected: list[Stage4Agent] = list(STAGE4_AGENTS) if harbor_tasks else []
    if present != sorted(expected):
        raise ValueError(
            f"case {case_id}, path {agents_dir}: expected Harbor agent directories {sorted(expected)}, found {present}"
        )
    if not harbor_tasks:
        return []
    configs = _agent_configs(lc)
    trials = {
        agent: _collect_job(
            case_id=case_id,
            case_dir=case_dir,
            execution_dir=paths.execution,
            agent=agent,
            agent_config=configs[agent],
            subset_dir_name=paths.name,
            harbor_tasks=harbor_tasks,
        )
        for agent in expected
    }
    rows: list[Stage4ExecutionRow] = []
    for task_id in sorted(harbor_tasks):
        agent_rel, agent_trial = trials["agent"][task_id]
        oracle_rel, oracle_trial = trials["oracle"][task_id]
        nop_rel, nop_trial = trials["nop"][task_id]
        status, rewards = _trial_rewards(agent_trial)
        trajectory = _trajectory_path(paths.execution, agent_rel)
        rows.append(
            Stage4ExecutionRow(
                agent_run_id=f"agent/{JOB_NAME}",
                agent_bundle_id=lc.agent.agent_bundle_id,
                task=Task(task_id=task_id, revision=1),
                status="succeeded" if status == "succeeded" else "error",
                rewards=rewards,
                native_results_path=agent_rel,
                trajectory_path=trajectory,
                oracle_results_path=oracle_rel,
                oracle_rewards=_trial_rewards(oracle_trial)[1],
                nop_results_path=nop_rel,
                nop_rewards=_trial_rewards(nop_trial)[1],
                outcomes=_outcomes(
                    rules=rules[task_id],
                    agent=agent_trial,
                    trajectory_path=trajectory,
                    oracle=oracle_trial,
                    nop=nop_trial,
                ),
                structural_rules=rules[task_id],
            )
        )
    return rows


def _structural_rules(paths: _SubsetPaths, subset: Subset, task_ids: list[str]) -> dict[str, list[str]]:
    return {task_id: check_task_directory(paths.tasks_root / task_id, subset.task_ids) for task_id in task_ids}


def _measured_ids(rules: dict[str, list[str]]) -> list[str]:
    """Generated tasks that stage 4 runs and scores. A directory named like a base task is never run."""
    return [task_id for task_id, found in rules.items() if "id_collision" not in found]


def _task_outcomes(
    rows: list[Stage4ExecutionRow], load_errors: dict[str, str], rules: dict[str, list[str]]
) -> dict[str, list[Stage4Outcome]]:
    outcomes = {row.task.task_id: row.outcomes for row in rows}
    for task_id in load_errors:
        outcomes[task_id] = _outcomes(rules=rules[task_id], agent=None, trajectory_path=None, oracle=None, nop=None)
    for task_id, found in rules.items():
        if found:
            outcomes.setdefault(task_id, ["structural_failed"])
    return dict(sorted(outcomes.items()))


def _plus_trials(
    *,
    case_dir: Path,
    paths: _SubsetPaths,
    subset: Subset,
    stage1: Stage1Results,
    results: Stage4Results,
) -> tuple[list[Task], list[MetricTrial]]:
    """`Bᵢ⁺`'s tasks and trials: stage 1 rows for `Bᵢ` and stage 4 rows for `Gᵢ`."""
    row_by_id = {row.task.task_id: row for row in stage1.execution_results}
    base_rows = [row_by_id[task_id] for task_id in subset.task_ids]
    trials = stage1_metric_trials(base_rows, case_dir / "execution")
    for row in results.execution_results:
        trials.append(
            MetricTrial(
                task=row.task,
                status=row.status,
                source=paths.execution / row.native_results_path,
                trial_path=f"workspace/trials/{row.task.task_id}",
                skip_non_regular=True,
            )
        )
    return [row.task for row in base_rows] + results.generated_tasks, trials


@dataclass(frozen=True)
class _CaseInputs:
    loaded: LoadedExperiment
    computed: ComputedLock
    verified: dict[str, LockEntry]
    lc: LoadedCase
    case_dir: Path
    stage1: Stage1Results
    execution_receipt_sha256: str
    metric_setup_dir: Path | None
    metric_setup_sha256: str | None
    runner: Callable[[JobConfig], None]
    kill_grace_seconds: float


def _measure_plus(
    inputs: _CaseInputs,
    *,
    paths: _SubsetPaths,
    subset: Subset,
    results: Stage4Results,
    results_sha256: str,
) -> str:
    tasks, trials = _plus_trials(
        case_dir=inputs.case_dir, paths=paths, subset=subset, stage1=inputs.stage1, results=results
    )
    _, receipt_sha256 = run_or_reuse_metric_score(
        loaded=inputs.loaded,
        computed=inputs.computed,
        verified=inputs.verified,
        lc=inputs.lc,
        scope="plus",
        subset_id=subset.eval_subset_id,
        inv_dir=paths.metric_plus,
        tasks=tasks,
        trials=trials,
        execution_receipt_sha256=digest_bytes(
            json_bytes(
                {
                    "stage1_execution_receipt_sha256": inputs.execution_receipt_sha256,
                    "stage4_results_sha256": results_sha256,
                }
            )
        ),
        metric_setup_dir=inputs.metric_setup_dir,
        metric_setup_sha256=inputs.metric_setup_sha256,
        kill_grace_seconds=inputs.kill_grace_seconds,
    )
    return receipt_sha256


def _job_receipt(job_dir: Path) -> dict[str, str]:
    """Digests of the files stage 4 reads from a finished Harbor job, keyed by path under *job_dir*."""
    if job_dir.is_symlink() or not job_dir.is_dir():
        raise ValueError(f"job directory must be a real directory: {job_dir}")
    digests: dict[str, str] = {}
    for rel in ("request.json", "native-request.json", f"{JOB_NAME}/result.json"):
        resolved = resolve_evidence(job_dir, rel)
        if not resolved.is_file():
            raise ValueError(f"job file must be a regular file: {resolved}")
        digests[rel] = digest_file(resolved)
    run_dir = resolve_evidence(job_dir, JOB_NAME)
    for result_path in sorted(run_dir.glob("*/result.json")):
        trial_dir = result_path.parent
        if trial_dir.is_symlink():
            raise ValueError(f"trial directory must not be a symlink: {trial_dir}")
        for rel in JOB_RECEIPT_TRIAL_FILES:
            try:
                resolved = resolve_evidence(trial_dir, rel)
            except (FileNotFoundError, ValueError, OSError):
                continue
            if resolved.is_file():
                digests[f"{JOB_NAME}/{trial_dir.name}/{rel}"] = digest_file(resolved)
    return digests


def _job_receipt_changed(job_dir: Path, receipt: dict[str, str]) -> bool:
    try:
        return _job_receipt(job_dir) != receipt
    except (OSError, ValueError):
        return True


def _reuse_measured(
    inputs: _CaseInputs,
    *,
    paths: _SubsetPaths,
    subset: Subset,
    existing: Stage4SubsetReceipt,
) -> Stage4SubsetReceipt:
    case_id = inputs.lc.definition.case_id
    agents_dir = paths.execution / "agents"
    present = sorted(e.name for e in agents_dir.iterdir()) if agents_dir.is_dir() else []
    if present != sorted(existing.job_receipts):
        raise _changed(case_id, agents_dir)
    for agent, receipt in existing.job_receipts.items():
        if _job_receipt_changed(agents_dir / agent, receipt):
            raise _changed(case_id, agents_dir / agent)
    results_path = paths.execution / "results.json"
    if results_path.is_symlink() or not results_path.is_file() or digest_file(results_path) != existing.results_sha256:
        raise _changed(case_id, results_path)
    results = Stage4Results.model_validate(read_json(results_path))

    rules = _structural_rules(paths, subset, existing.generated_tasks)
    harbor_tasks, load_errors = _load_harbor_tasks(paths.tasks_root, _measured_ids(rules), rules)
    rows = _collect_rows(lc=inputs.lc, case_dir=inputs.case_dir, paths=paths, harbor_tasks=harbor_tasks, rules=rules)
    if rows != results.execution_results or sorted(load_errors) != sorted(results.harbor_load_errors):
        raise _changed(case_id, results_path)

    plus_receipt = paths.metric_plus / "receipt.json"
    if paths.metric_plus.is_symlink() or plus_receipt.is_symlink():
        raise _changed(case_id, paths.metric_plus)
    if plus_receipt.exists():
        if digest_file(plus_receipt) != existing.metric_plus_receipt_sha256:
            raise _changed(case_id, paths.metric_plus)
    else:
        # Deleting metric-plus/<subset-dir>/ by hand reruns only the measurement.
        _remove(paths.metric_plus)
    assert existing.results_sha256 is not None
    plus_sha256 = _measure_plus(
        inputs, paths=paths, subset=subset, results=results, results_sha256=existing.results_sha256
    )
    if plus_sha256 == existing.metric_plus_receipt_sha256:
        return existing
    updated = existing.model_copy(update={"metric_plus_receipt_sha256": plus_sha256})
    atomic_write_bytes(paths.published / "receipt.json", json_bytes(updated.to_payload()))
    return updated


def _run_measured(
    inputs: _CaseInputs,
    *,
    paths: _SubsetPaths,
    subset: Subset,
    rules: dict[str, list[str]],
    pins: dict[str, Any],
) -> Stage4SubsetReceipt:
    lc = inputs.lc
    case_id = lc.definition.case_id
    harbor_tasks, load_errors = _load_harbor_tasks(paths.tasks_root, _measured_ids(rules), rules)

    configs = _agent_configs(lc)
    job_receipts: dict[Stage4Agent, dict[str, str]] = {}
    if harbor_tasks:
        task_paths = [harbor_tasks[task_id].paths.task_dir for task_id in sorted(harbor_tasks)]
        for agent in STAGE4_AGENTS:
            jobs_dir = paths.execution / "agents" / agent
            job_config = harbor_job_config(
                inputs.loaded.experiment, jobs_dir=jobs_dir, agent=configs[agent], task_paths=task_paths
            )
            job_request = {**pins, "agent": agent, "tasks": sorted(harbor_tasks)}
            atomic_write_bytes(jobs_dir / "request.json", json_bytes(job_request))
            atomic_write_bytes(jobs_dir / "native-request.json", json_bytes(job_config.model_dump(mode="json")))
            inputs.runner(job_config)

    rows = _collect_rows(lc=lc, case_dir=inputs.case_dir, paths=paths, harbor_tasks=harbor_tasks, rules=rules)
    results = Stage4Results(
        case_id=case_id,
        eval_subset_id=subset.eval_subset_id,
        generated_tasks=[Task(task_id=task_id, revision=1) for task_id in _measured_ids(rules)],
        execution_results=rows,
        harbor_load_errors=load_errors,
    )
    results_path = paths.execution / "results.json"
    atomic_write_bytes(results_path, json_bytes(results.model_dump(mode="json", warnings="error")))
    atomic_write_bytes(
        paths.execution / "execution.json",
        json_bytes(
            {
                "schema": "nemo.eval_author.stage4_execution_manifest.v1",
                "case_id": case_id,
                "eval_subset_id": subset.eval_subset_id,
                "execution_sha256": pins["execution_sha256"],
                "run_ids": {agent: f"{agent}/{JOB_NAME}" for agent in STAGE4_AGENTS} if harbor_tasks else {},
            }
        ),
    )
    if harbor_tasks:
        for agent in STAGE4_AGENTS:
            job_receipts[agent] = _job_receipt(paths.execution / "agents" / agent)
    results_sha256 = digest_file(results_path)
    plus_sha256 = _measure_plus(inputs, paths=paths, subset=subset, results=results, results_sha256=results_sha256)
    return Stage4SubsetReceipt(
        **pins,
        m_after_source="measured",
        task_outcomes=_task_outcomes(rows, load_errors, rules),
        structural_rules={task_id: found for task_id, found in rules.items() if found},
        job_receipts=job_receipts,
        results_sha256=results_sha256,
        metric_plus_receipt_sha256=plus_sha256,
    )


def _measure_subset(
    inputs: _CaseInputs,
    *,
    paths: _SubsetPaths,
    subset: Subset,
    generation: Stage3GenerationReceipt,
) -> Stage4SubsetReceipt:
    lc = inputs.lc
    case_id = lc.definition.case_id
    task_ids = _generated_task_ids(paths, generation, case_id)
    verified = inputs.verified
    pins: dict[str, Any] = {
        "case_id": case_id,
        "eval_subset_id": subset.eval_subset_id,
        "generation_receipt_sha256": digest_file(paths.generation / "receipt.json"),
        "execution_sha256": verified["execution"].sha256,
        "agent_sha256": verified[f"cases[{case_id}].agent"].sha256,
        "agent_inputs_sha256": {
            name: verified[f"cases[{case_id}].agent.inputs.{name}"].sha256 for name in sorted(lc.agent_input_paths)
        },
        "agent_digest_sha256": (
            verified[f"cases[{case_id}].agent.digest"].sha256 if lc.agent.digest is not None else None
        ),
        "generated_tasks": task_ids,
    }
    receipt_path = paths.published / "receipt.json"
    if paths.published.is_symlink():
        raise _changed(case_id, paths.published)
    if receipt_path.exists():
        try:
            existing = Stage4SubsetReceipt.model_validate(read_json(receipt_path))
        except (OSError, ValueError) as exc:
            raise _changed(case_id, paths.published) from exc
        if all(getattr(existing, key) == value for key, value in pins.items()):
            if existing.m_after_source == "measured":
                return _reuse_measured(inputs, paths=paths, subset=subset, existing=existing)
            if paths.metric_plus.exists() or paths.metric_plus.is_symlink() or paths.execution.exists():
                raise _changed(case_id, paths.published)
            return existing
    # Upstream pins changed, or no receipt was published: nothing here is reusable.
    _remove(paths.published)
    _remove(paths.metric_plus)
    paths.published.mkdir(parents=True)

    rules = _structural_rules(paths, subset, task_ids)
    structural_rules = {task_id: found for task_id, found in rules.items() if found}
    if _measured_ids(rules):
        receipt = _run_measured(inputs, paths=paths, subset=subset, rules=rules, pins=pins)
    else:
        receipt = Stage4SubsetReceipt(
            **pins,
            m_after_source="unchanged",
            task_outcomes=_task_outcomes([], {}, rules),
            structural_rules=structural_rules,
        )
    atomic_write_bytes(receipt_path, json_bytes(receipt.to_payload()))
    return receipt


def measure(
    *,
    loaded: LoadedExperiment,
    computed: ComputedLock,
    verified: dict[str, LockEntry],
    lc: LoadedCase,
    case_dir: Path,
    stage1: Stage1Results,
    execution_receipt_sha256: str,
    generation_receipts: dict[str, Stage3GenerationReceipt],
    metric_setup_dir: Path | None,
    metric_setup_sha256: str | None,
    runner: Callable[[JobConfig], None],
    kill_grace_seconds: float = 60.0,
) -> dict[str, Stage4SubsetReceipt]:
    """Run stage 4 for one case in `subset-NNNNNN` order; zero_gap and unavailable subsets have no stage 4 output."""
    inputs = _CaseInputs(
        loaded=loaded,
        computed=computed,
        verified=verified,
        lc=lc,
        case_dir=case_dir,
        stage1=stage1,
        execution_receipt_sha256=execution_receipt_sha256,
        metric_setup_dir=metric_setup_dir,
        metric_setup_sha256=metric_setup_sha256,
        runner=runner,
        kill_grace_seconds=kill_grace_seconds,
    )
    subsets = {s.eval_subset_id: s for s in lc.subsets.eval_subsets}
    receipts: dict[str, Stage4SubsetReceipt] = {}
    for subset_id, name in subset_dir_names(lc).items():
        generation_dir = case_dir / "generation" / name
        paths = _SubsetPaths(
            name=name,
            generation=generation_dir,
            tasks_root=generation_dir / "output" / "tasks",
            published=case_dir / "execution-gen" / name,
            execution=case_dir / "execution-gen" / name / "execution",
            metric_plus=case_dir / "metric-plus" / name,
        )
        generation = generation_receipts[subset_id]
        if generation.status in ("zero_gap", "unavailable"):
            _remove(paths.published)
            _remove(paths.metric_plus)
            continue
        receipts[subset_id] = _measure_subset(inputs, paths=paths, subset=subsets[subset_id], generation=generation)
    return receipts

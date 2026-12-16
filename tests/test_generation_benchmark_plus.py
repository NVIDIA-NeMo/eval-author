# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import generation_benchmark.scoring as scoring
import pytest
import yaml
from generation_benchmark.measure import measure
from generation_benchmark.models import (
    STAGE4_OUTCOMES,
    Stage1Results,
    Stage3GenerationReceipt,
    Stage4ExecutionRow,
    Stage4Results,
    Stage4SubsetReceipt,
    Task,
    load_experiment,
)
from generation_benchmark.pipeline import run_experiment
from generation_benchmark.reference_metric import covered_tools
from generation_benchmark.signing import compute_lock, sign_experiment
from generation_benchmark.validation import REQUIRED_TASK_FILES, TASK_DIRECTORY_RULES, check_task_directory
from harbor.models.job.config import JobConfig
from metric_benchmark.io import digest_file, read_json
from pydantic import ValidationError
from test_generation_benchmark_pipeline import (
    GEN_LAB_ROOT,
    RUN_CLI,
    SMOKE_EXPERIMENT,
    FakeTrialOverrides,
    _make_fake_runner,
    _write_pipeline_experiment,
)
from test_generation_benchmark_staging import ONLY_S1, _configure, _stub_experiment

REFERENCE_EXPERIMENT = GEN_LAB_ROOT / "examples" / "smoke_experiment" / "generation-experiment-reference.yml"
SUBSET_DIR = "subset-000000"

SCRIPTED_TASKS_GENERATOR = """
import argparse, json
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument("--request", required=True)
p.add_argument("--workspace", required=True)
p.add_argument("--output-dir", required=True)
a = p.parse_args()
request = json.loads(Path(a.request).read_text())
scripts = request["settings"]["script"]
script = scripts.get(request["eval_subset_id"], scripts.get("default", {}))
out = Path(a.output_dir)
attempts = []
for slug, spec in script.get("tasks", {}).items():
    files = {
        "instruction.md": f"TOOL: {spec['tool']}\\n",
        "task.toml": (
            'version = "1.0"\\n[task]\\n'
            f'name = "smoke/{spec.get("name", slug)}"\\n'
            "[agent]\\ntimeout_sec = 30\\n[verifier]\\ntimeout_sec = 30\\n"
        ),
        "environment/Dockerfile": "FROM python:3.12-slim\\n",
        "solution/solve.sh": "#!/bin/bash\\n",
        "tests/test.sh": "#!/bin/bash\\n",
        "README.md": f"# {slug}\\n",
    }
    files.update(spec.get("extra", {}))
    for rel, text in files.items():
        if rel not in spec.get("omit", []):
            target = out / "tasks" / slug / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text.replace("__DOLLAR_BRACE__", chr(36) + "{"))
    if ":" not in slug:
        attempts.append({"slug": slug, "tool": spec["tool"], "status": "accepted", "task_path": f"tasks/{slug}"})
response = {
    "schema": "nemo.eval_author.generation_response.v1",
    "attempts": attempts,
    "unattempted": [],
    "error": script.get("error"),
}
(out / "response.json").write_text(json.dumps(response))
raise SystemExit(script.get("exit", 0))
"""


def _task(
    tool: str,
    *,
    omit: tuple[str, ...] = (),
    name: str | None = None,
    extra: dict[str, str] | None = None,
) -> dict[str, Any]:
    spec: dict[str, Any] = {"tool": tool, "omit": list(omit)}
    if name is not None:
        spec["name"] = name
    if extra is not None:
        spec["extra"] = extra
    return spec


@dataclass
class Fixture:
    exp: Path
    work: Path
    counter: dict[str, int]
    jobs: list[JobConfig]
    overrides: FakeTrialOverrides
    runner: Callable[[JobConfig], None]
    case_dir: Path = field(init=False)

    def __post_init__(self) -> None:
        self.case_dir = self.work / "cases" / "case-0000"

    def run(self, **kwargs: Any) -> dict[str, Any]:
        return run_experiment(self.exp, "run-1", self.work, runner=self.runner, **kwargs)

    def stage4_dir(self, subset_dir: str = SUBSET_DIR) -> Path:
        return self.case_dir / "execution-gen" / subset_dir

    def plus_dir(self, subset_dir: str = SUBSET_DIR) -> Path:
        return self.case_dir / "metric-plus" / subset_dir


def make_fixture(
    tmp_path: Path,
    script: dict[str, Any],
    *,
    subsets: list[dict[str, object]] | None = None,
    case_ids: list[str] | None = None,
    subsets_by_case: dict[str, list[dict[str, object]]] | None = None,
    overrides: FakeTrialOverrides | None = None,
) -> Fixture:
    """An experiment whose generator writes the tasks *script* names for each subset (`default` otherwise)."""
    generator = tmp_path / "scripted_tasks_generator.py"
    generator.write_text(SCRIPTED_TASKS_GENERATOR, encoding="utf-8")
    command = [sys.executable, str(generator)]
    if case_ids is None:
        exp = _stub_experiment(
            tmp_path / "exp",
            subsets=subsets if subsets is not None else ONLY_S1,
            command=command,
            settings={"script": script},
        )
    else:
        exp = _write_pipeline_experiment(tmp_path / "exp", case_ids=case_ids, subsets_by_case=subsets_by_case)
        _configure(
            exp,
            generation={
                "command": command,
                "timeout_seconds": 60,
                "settings": {"prompt": {"path": "gen_prompt.txt"}, "script": script},
            },
            excludes=["items.yaml"],
        )
    counter = {"calls": 0, "stage4_calls": 0}
    jobs: list[JobConfig] = []
    shared_overrides: FakeTrialOverrides = overrides if overrides is not None else {}
    runner = _make_fake_runner(counter=counter, loaded_exp_path=exp, overrides=shared_overrides, jobs=jobs)
    return Fixture(exp, tmp_path / "work", counter, jobs, shared_overrides, runner)


@pytest.fixture
def metric_runs(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the invocation directory of each `metric.score.command` run; the command still runs."""
    calls: list[str] = []
    real = scoring.invoke_workspace_command

    def counting(command: list[str], **kwargs: Any) -> Any:
        calls.append(str(kwargs["invocation_dir"]))
        return real(command, **kwargs)

    monkeypatch.setattr(scoring, "invoke_workspace_command", counting)
    return calls


def read_dict(path: Path) -> dict[str, Any]:
    data = read_json(path)
    assert isinstance(data, dict)
    return data


def plus_runs(metric_runs: list[str]) -> int:
    return sum("/metric-plus/" in call for call in metric_runs)


def stage4_receipt(fx: Fixture, subset_dir: str = SUBSET_DIR) -> Stage4SubsetReceipt:
    return Stage4SubsetReceipt.model_validate(read_json(fx.stage4_dir(subset_dir) / "receipt.json"))


def stage4_results(fx: Fixture, subset_dir: str = SUBSET_DIR) -> Stage4Results:
    return Stage4Results.model_validate(read_json(fx.stage4_dir(subset_dir) / "execution" / "results.json"))


def plus_score(fx: Fixture, subset_dir: str = SUBSET_DIR) -> float | None:
    return read_dict(fx.plus_dir(subset_dir) / "output" / "score.json")["value"]


def make_task_dir(root: Path, name: str = "cover-x") -> Path:
    task = root / name
    contents = {
        "instruction.md": "TOOL: x\n",
        "task.toml": f'version = "1.0"\n[task]\nname = "smoke/{name}"\n',
        "environment/Dockerfile": "FROM python:3.12-slim\n",
        "solution/solve.sh": "#!/bin/bash\n",
        "tests/test.sh": "#!/bin/bash\n",
        "README.md": "# task\n",
    }
    for rel, text in contents.items():
        (task / rel).parent.mkdir(parents=True, exist_ok=True)
        (task / rel).write_text(text, encoding="utf-8")
    return task


def test_check_task_directory_accepts_a_valid_directory(tmp_path: Path) -> None:
    assert check_task_directory(make_task_dir(tmp_path), ["alpha", "beta"]) == []


def _write_toml(task: Path, text: str) -> None:
    (task / "task.toml").write_text(text, encoding="utf-8")


def _remove_required(rel: str) -> Callable[[Path], None]:
    return lambda task: (task / rel).unlink()


def _add_symlink(task: Path) -> None:
    (task / "link").symlink_to(task / "README.md")


def _symlink_required(task: Path) -> None:
    (task / "README.md").unlink()
    (task / "README.md").symlink_to(task / "instruction.md")


BREAKERS: list[tuple[str, Callable[[Path], object], list[str]]] = [
    *((f"missing {rel}", _remove_required(rel), ["missing_required_file"]) for rel in REQUIRED_TASK_FILES),
    ("symlinked required file", _symlink_required, ["missing_required_file", "non_ordinary_entry"]),
    ("mismatched name", lambda t: _write_toml(t, '[task]\nname = "smoke/other"\n'), ["task_name_mismatch"]),
    ("no task name", lambda t: _write_toml(t, 'version = "1.0"\n'), ["task_name_mismatch"]),
    ("symlink entry", _add_symlink, ["non_ordinary_entry"]),
    ("compose file", lambda t: (t / "environment" / "docker-compose.yaml").write_text("x: 1\n"), ["compose_file"]),
    ("unparseable task.toml", lambda t: _write_toml(t, "not = [toml"), ["invalid_task_toml"]),
    (
        "template in verifier",
        lambda t: _write_toml(t, '[task]\nname = "smoke/cover-x"\n[verifier]\nenv = { K = "${SECRET}" }\n'),
        ["template"],
    ),
    (
        "mcp server entry",
        lambda t: _write_toml(t, '[task]\nname = "smoke/cover-x"\n[[environment.mcp_servers]]\nname = "s"\n'),
        ["mcp_servers"],
    ),
    (
        "prebuilt image",
        lambda t: _write_toml(t, '[task]\nname = "smoke/cover-x"\n[environment]\ndocker_image = "img:1"\n'),
        ["docker_image"],
    ),
    (
        "falsy environment",
        lambda t: _write_toml(t, 'environment = false\n[task]\nname = "smoke/cover-x"\n'),
        ["invalid_task_toml"],
    ),
    ("falsy steps", lambda t: _write_toml(t, 'steps = ""\n[task]\nname = "smoke/cover-x"\n'), ["invalid_task_toml"]),
]


@pytest.mark.parametrize(("label", "break_it", "rules"), BREAKERS, ids=[b[0] for b in BREAKERS])
def test_check_task_directory_returns_each_rule_on_a_broken_directory(
    tmp_path: Path, label: str, break_it: Callable[[Path], object], rules: list[str]
) -> None:
    task = make_task_dir(tmp_path)
    break_it(task)
    assert check_task_directory(task, ["alpha"]) == rules, label


def test_check_task_directory_allows_a_template_in_a_shell_script(tmp_path: Path) -> None:
    task = make_task_dir(tmp_path)
    (task / "tests" / "test.sh").write_text('echo "${HOME}"\n', encoding="utf-8")
    assert check_task_directory(task, ["alpha"]) == []


def test_check_task_directory_names_id_collision_and_unsafe_name(tmp_path: Path) -> None:
    assert check_task_directory(make_task_dir(tmp_path, "alpha"), ["alpha", "beta"]) == ["id_collision"]
    unsafe = make_task_dir(tmp_path, "-bad name")
    assert check_task_directory(unsafe, ["alpha"]) == ["unsafe_name"]


def test_check_task_directory_invalid_directory_skips_reading_inside(tmp_path: Path) -> None:
    assert check_task_directory(tmp_path / "absent", []) == ["invalid_directory"]
    plain_file = tmp_path / "file"
    plain_file.write_text("x", encoding="utf-8")
    assert check_task_directory(plain_file, []) == ["invalid_directory"]
    linked = tmp_path / "linked"
    linked.symlink_to(make_task_dir(tmp_path / "real"))
    assert check_task_directory(linked, []) == ["invalid_directory"]
    assert check_task_directory(tmp_path / "bad name", ["bad name"]) == [
        "invalid_directory",
        "unsafe_name",
        "id_collision",
    ]


def test_check_task_directory_collects_every_failing_rule_in_documented_order(tmp_path: Path) -> None:
    task = make_task_dir(tmp_path, "alpha")
    (task / "README.md").unlink()
    _write_toml(task, '[task]\nname = "smoke/other"\n[environment]\ndocker_image = "img:1"\n')
    (task / "environment" / "compose.yml").write_text("x: 1\n", encoding="utf-8")
    found = check_task_directory(task, ["alpha"])
    assert found == ["id_collision", "missing_required_file", "task_name_mismatch", "compose_file", "docker_image"]
    assert found == [rule for rule in TASK_DIRECTORY_RULES if rule in found]


def test_stage4_row_and_receipt_models_reject_inconsistent_values() -> None:
    row = {
        "agent_run_id": "agent/run-0001",
        "agent_bundle_id": "bundle",
        "task": Task(task_id="t", revision=1),
        "status": "succeeded",
        "rewards": {},
        "native_results_path": "agents/agent/run-0001/t",
        "oracle_results_path": "agents/oracle/run-0001/t",
        "oracle_rewards": {},
        "nop_results_path": "agents/nop/run-0001/t",
        "nop_rewards": {},
    }
    Stage4ExecutionRow.model_validate(row)
    with pytest.raises(ValidationError, match="relative"):
        Stage4ExecutionRow.model_validate({**row, "native_results_path": "/abs/path"})
    with pytest.raises(ValidationError, match="structural_failed"):
        Stage4ExecutionRow.model_validate({**row, "structural_rules": ["compose_file"]})
    with pytest.raises(ValidationError, match="structural_failed"):
        Stage4ExecutionRow.model_validate({**row, "outcomes": ["structural_failed"]})
    with pytest.raises(ValidationError):
        Stage4ExecutionRow.model_validate({**row, "outcomes": ["nop_passed", "oracle_failed"]})
    assert STAGE4_OUTCOMES == (
        "structural_failed",
        "oracle_failed",
        "nop_passed",
        "nop_no_reward",
        "agent_error",
        "agent_no_trace",
    )

    digest = "sha256:" + "0" * 64
    pins: dict[str, Any] = {
        "case_id": "c",
        "eval_subset_id": "s",
        "generation_receipt_sha256": digest,
        "execution_sha256": digest,
        "agent_sha256": digest,
    }
    Stage4SubsetReceipt(**pins, m_after_source="unchanged")
    Stage4SubsetReceipt(
        **pins,
        m_after_source="unchanged",
        generated_tasks=["t"],
        task_outcomes={"t": ["structural_failed"]},
        structural_rules={"t": ["id_collision"]},
    )
    with pytest.raises(ValidationError, match="must name every generated task"):
        Stage4SubsetReceipt(**pins, m_after_source="unchanged", generated_tasks=["t"])
    with pytest.raises(ValidationError, match="needs generated tasks"):
        Stage4SubsetReceipt(**pins, m_after_source="measured")
    with pytest.raises(ValidationError, match="results_sha256"):
        Stage4SubsetReceipt(**pins, m_after_source="measured", generated_tasks=["t"], task_outcomes={"t": []})


def test_stage4_writes_three_jobs_with_run_ids_and_measures_the_plus_set(
    tmp_path: Path, metric_runs: list[str]
) -> None:
    fx = make_fixture(tmp_path, {"default": {"tasks": {"cover-gamma": _task("gamma")}}})
    summary = fx.run()

    assert [job.agents[0].name or "agent" for job in fx.jobs[-3:]] == ["agent", "oracle", "nop"]
    assert fx.counter == {"calls": 1, "stage4_calls": 3}
    execution = fx.stage4_dir() / "execution"
    for agent in ("agent", "oracle", "nop"):
        job_dir = execution / "agents" / agent / "run-0001"
        assert (job_dir / "result.json").is_file()
        assert (execution / "agents" / agent / "native-request.json").is_file()
    for job in fx.jobs[-3:]:
        assert job.job_name == "run-0001"
        assert job.n_attempts == 1
        assert job.retry.max_retries == 0
        assert [Path(str(t.path)).name for t in job.tasks] == ["cover-gamma"]
    manifest = read_dict(execution / "execution.json")
    assert manifest["run_ids"] == {"agent": "agent/run-0001", "oracle": "oracle/run-0001", "nop": "nop/run-0001"}

    receipt = stage4_receipt(fx)
    assert receipt.m_after_source == "measured"
    assert receipt.generated_tasks == ["cover-gamma"]
    assert receipt.task_outcomes == {"cover-gamma": []}
    assert sorted(receipt.job_receipts) == ["agent", "nop", "oracle"]
    assert plus_runs(metric_runs) == 1
    assert plus_score(fx) == pytest.approx(0.75)
    assert summary["cases"]["smoke_case"]["analysis"]["subsets"][0]["r"] == pytest.approx(0.5)
    assert "measure" in summary["cases"]["smoke_case"]


def test_plus_measurement_uses_stage1_rows_for_base_and_stage4_rows_for_generated(tmp_path: Path) -> None:
    fx = make_fixture(tmp_path, {"default": {"tasks": {"cover-gamma": _task("gamma")}}})
    fx.run()

    results = stage4_results(fx)
    execution = fx.stage4_dir() / "execution"
    case_root = fx.case_dir.resolve()
    for row in results.execution_results:
        for rel in (row.native_results_path, row.oracle_results_path, row.nop_results_path):
            assert (execution / rel).resolve().is_relative_to(case_root)
        assert row.trajectory_path is not None
        assert (execution / row.trajectory_path).resolve().is_relative_to(case_root)

    request = read_dict(fx.plus_dir() / "request.json")
    assert request["scope"] == "plus"
    assert [t["task_id"] for t in request["trials"]] == ["alpha", "beta", "cover-gamma"]
    workspace = fx.plus_dir() / "workspace" / "trials"
    for task_id in ("alpha", "beta"):
        stage1_trial = next((fx.case_dir / "execution" / "agents" / "agent" / "run-0001").glob(f"{task_id}__*"))
        assert (workspace / task_id / "result.json").read_bytes() == (stage1_trial / "result.json").read_bytes()
    generated_trial = execution / results.execution_results[0].native_results_path
    assert (workspace / "cover-gamma" / "result.json").read_bytes() == (generated_trial / "result.json").read_bytes()
    covered = covered_tools(read_json(fx.plus_dir() / "output" / "audit-coverage-report.json"))
    assert covered == ["alpha", "beta", "gamma"]
    receipt = read_dict(fx.plus_dir() / "receipt.json")
    assert receipt["command"] == [sys.executable, str(GEN_LAB_ROOT / "reference_metric.py")]


@pytest.mark.parametrize(
    ("label", "spec", "overrides", "expected"),
    [
        ("structural_failed", _task("gamma", omit=("README.md",)), {}, ["structural_failed"]),
        ("oracle_failed", _task("gamma"), {("oracle", "t"): {"reward": 0.0}}, ["oracle_failed"]),
        ("oracle_error", _task("gamma"), {("oracle", "t"): {"exception": True}}, ["oracle_failed"]),
        ("nop_passed", _task("gamma"), {("nop", "t"): {"reward": 1.0}}, ["nop_passed"]),
        ("nop_no_reward", _task("gamma"), {("nop", "t"): {"reward": None}}, ["nop_no_reward"]),
        ("agent_error", _task("gamma"), {("agent", "t"): {"exception": True}}, ["agent_error"]),
        ("agent_unfinished", _task("gamma"), {("agent", "t"): {"unfinished": True}}, ["agent_error"]),
        ("agent_no_trace", _task("gamma"), {("agent", "t"): {"trajectory": False}}, ["agent_no_trace"]),
        (
            "combined",
            _task("gamma", omit=("README.md",)),
            {("oracle", "t"): {"reward": 0.0}, ("nop", "t"): {"reward": 1.0}},
            ["structural_failed", "oracle_failed", "nop_passed"],
        ),
    ],
)
def test_each_outcome_is_recorded_and_the_task_stays_in_generated_set_and_plus_measurement(
    tmp_path: Path,
    label: str,
    spec: dict[str, Any],
    overrides: FakeTrialOverrides,
    expected: list[str],
) -> None:
    slug = "cover-t"
    keyed = {(agent, slug): behavior for (agent, _), behavior in overrides.items()}
    fx = make_fixture(tmp_path, {"default": {"tasks": {slug: spec}}}, overrides=keyed)
    fx.run()

    assert stage4_receipt(fx).generated_tasks == [slug], label
    assert stage4_receipt(fx).task_outcomes == {slug: expected}, label
    (row,) = stage4_results(fx).execution_results
    assert row.outcomes == expected
    request = read_dict(fx.plus_dir() / "request.json")
    assert slug in [t["task_id"] for t in request["trials"]]
    assert slug in [t["task_id"] for t in request["tasks"]]


def test_structural_failure_records_the_rules_and_still_runs_the_task(tmp_path: Path) -> None:
    fx = make_fixture(tmp_path, {"default": {"tasks": {"cover-t": _task("gamma", omit=("README.md",))}}})
    fx.run()
    assert stage4_receipt(fx).structural_rules == {"cover-t": ["missing_required_file"]}
    assert fx.counter["stage4_calls"] == 3


def test_task_harbor_cannot_load_is_recorded_without_starting_a_job(tmp_path: Path, metric_runs: list[str]) -> None:
    fx = make_fixture(tmp_path, {"default": {"tasks": {"cover-t": _task("gamma", omit=("task.toml",))}}})
    summary = fx.run()

    assert fx.counter["stage4_calls"] == 0
    assert not (fx.stage4_dir() / "execution" / "agents").exists()
    results = stage4_results(fx)
    assert results.execution_results == []
    assert sorted(results.harbor_load_errors) == ["cover-t"]
    receipt = stage4_receipt(fx)
    assert receipt.task_outcomes == {
        "cover-t": ["structural_failed", "oracle_failed", "nop_no_reward", "agent_error", "agent_no_trace"]
    }
    assert receipt.structural_rules == {"cover-t": ["missing_required_file"]}
    assert plus_runs(metric_runs) == 1
    request = read_dict(fx.plus_dir() / "request.json")
    assert [t["task_id"] for t in request["tasks"]] == ["alpha", "beta", "cover-t"]
    assert [t["task_id"] for t in request["trials"]] == ["alpha", "beta"]
    assert summary["cases"]["smoke_case"]["analysis"]["subsets"][0]["status"] == "included"


@pytest.mark.parametrize(
    ("slug", "extra", "rule"),
    [
        ("cover-t", {"environment/docker-compose.yaml": "services:\n  app:\n    image: alpine\n"}, "compose_file"),
        (
            "cover-t",
            {
                "task.toml": (
                    'version = "1.0"\n[task]\nname = "smoke/cover-t"\n'
                    '[agent]\ntimeout_sec = 30\n[verifier]\ntimeout_sec = 30\nenvironment_mode = "separate"\n'
                ),
                "tests/docker-compose.yaml": "services:\n  main:\n    image: alpine\n",
            },
            "compose_file",
        ),
        (
            "cover-t",
            {
                "task.toml": (
                    'version = "1.0"\n[task]\nname = "smoke/cover-t"\n'
                    '[environment.env]\nKEY = "__DOLLAR_BRACE__HOST_SECRET}"\n'
                    "[agent]\ntimeout_sec = 30\n[verifier]\ntimeout_sec = 30\n"
                )
            },
            "template",
        ),
        (
            "cover-t",
            {
                "task.toml": (
                    'version = "1.0"\n[task]\nname = "smoke/cover-t"\n'
                    '[environment]\ndocker_image = "alpine:latest"\n'
                    "[agent]\ntimeout_sec = 30\n[verifier]\ntimeout_sec = 30\n"
                )
            },
            "docker_image",
        ),
        (
            "cover-t",
            {
                "task.toml": (
                    'version = "1.0"\n[task]\nname = "smoke/cover-t"\n'
                    "[agent]\ntimeout_sec = 30\n[verifier]\ntimeout_sec = 30\n"
                    '[[environment.mcp_servers]]\nname = "s"\ntransport = "sse"\nurl = "http://127.0.0.1:9999"\n'
                )
            },
            "mcp_servers",
        ),
        ("cover-t", {"task.toml": "not = [toml"}, "invalid_task_toml"),
        ("task:1", {}, "unsafe_name"),
        ("-evil", {}, "unsafe_name"),
        (".git", {}, "unsafe_name"),
    ],
)
def test_sandbox_unsafe_bundle_is_never_run_on_host_and_reuses_cleanly(
    tmp_path: Path, slug: str, extra: dict[str, str], rule: str
) -> None:
    fx = make_fixture(tmp_path, {"default": {"tasks": {slug: _task("gamma", extra=extra)}}})
    fx.run()

    assert fx.counter["stage4_calls"] == 0
    results = stage4_results(fx)
    assert results.execution_results == []
    assert sorted(results.harbor_load_errors) == [slug]
    assert rule in results.harbor_load_errors[slug]
    receipt = stage4_receipt(fx)
    assert receipt.generated_tasks == [slug]
    assert receipt.structural_rules == {slug: [rule]}
    assert receipt.task_outcomes == {
        slug: ["structural_failed", "oracle_failed", "nop_no_reward", "agent_error", "agent_no_trace"]
    }
    request = read_dict(fx.plus_dir() / "request.json")
    assert slug not in [t["task_id"] for t in request["trials"]]
    assert not (fx.plus_dir() / "workspace" / "trials" / slug).exists()
    fx.run()
    assert fx.counter["stage4_calls"] == 0


def test_non_ordinary_entry_bundle_is_never_run_on_host_and_reuses_cleanly(tmp_path: Path) -> None:
    fx = make_fixture(tmp_path, {"default": {"tasks": {"cover-t": _task("gamma")}}})
    fx.run()
    shutil.rmtree(fx.stage4_dir())
    shutil.rmtree(fx.plus_dir())
    gen_dir = fx.case_dir / "generation" / SUBSET_DIR
    (gen_dir / "output" / "tasks" / "cover-t" / "link").symlink_to(
        gen_dir / "output" / "tasks" / "cover-t" / "README.md"
    )

    loaded = load_experiment(fx.exp)
    computed = compute_lock(fx.exp)
    verified = computed.lock.entries
    lc = loaded.cases["smoke_case"]
    stage1 = Stage1Results.model_validate(read_json(fx.case_dir / "execution" / "results.json"))
    exec_sha = digest_file(fx.case_dir / "execution" / "receipt.json")
    gen_receipt = Stage3GenerationReceipt.model_validate(read_json(gen_dir / "receipt.json"))
    setup_dir = fx.case_dir / "metric-setup" / "output"
    setup_sha = digest_file(fx.case_dir / "metric-setup" / "receipt.json")

    fx.counter["stage4_calls"] = 0
    measure(
        loaded=loaded,
        computed=computed,
        verified=verified,
        lc=lc,
        case_dir=fx.case_dir,
        stage1=stage1,
        execution_receipt_sha256=exec_sha,
        generation_receipts={"s1": gen_receipt},
        metric_setup_dir=setup_dir,
        metric_setup_sha256=setup_sha,
        runner=fx.runner,
    )
    assert fx.counter["stage4_calls"] == 0
    results = stage4_results(fx)
    assert results.execution_results == []
    assert "non_ordinary_entry" in results.harbor_load_errors["cover-t"]
    receipt = stage4_receipt(fx)
    assert receipt.structural_rules == {"cover-t": ["non_ordinary_entry"]}
    assert receipt.task_outcomes == {
        "cover-t": ["structural_failed", "oracle_failed", "nop_no_reward", "agent_error", "agent_no_trace"]
    }
    measure(
        loaded=loaded,
        computed=computed,
        verified=verified,
        lc=lc,
        case_dir=fx.case_dir,
        stage1=stage1,
        execution_receipt_sha256=exec_sha,
        generation_receipts={"s1": gen_receipt},
        metric_setup_dir=setup_dir,
        metric_setup_sha256=setup_sha,
        runner=fx.runner,
    )
    assert fx.counter["stage4_calls"] == 0


def test_mixed_safe_and_unsafe_generated_tasks_runs_only_safe_task(tmp_path: Path) -> None:
    fx = make_fixture(
        tmp_path,
        {
            "default": {
                "tasks": {
                    "cover-good": _task("gamma"),
                    "cover-evil": _task("delta", extra={"environment/docker-compose.yaml": "services: {}\n"}),
                }
            }
        },
    )
    fx.run()

    assert fx.counter["stage4_calls"] == 3
    for job in fx.jobs[-3:]:
        assert [Path(str(t.path)).name for t in job.tasks] == ["cover-good"]
    results = stage4_results(fx)
    assert [row.task.task_id for row in results.execution_results] == ["cover-good"]
    assert sorted(results.harbor_load_errors) == ["cover-evil"]
    receipt = stage4_receipt(fx)
    assert receipt.task_outcomes["cover-evil"] == [
        "structural_failed",
        "oracle_failed",
        "nop_no_reward",
        "agent_error",
        "agent_no_trace",
    ]


def test_generated_task_named_like_a_base_task_is_recorded_but_never_run_or_measured(
    tmp_path: Path, metric_runs: list[str]
) -> None:
    fx = make_fixture(tmp_path, {"default": {"tasks": {"alpha": _task("gamma"), "delta": _task("delta")}}})
    fx.run()

    receipt = stage4_receipt(fx)
    assert receipt.generated_tasks == ["alpha", "delta"]
    assert receipt.structural_rules == {"alpha": ["id_collision"]}
    assert receipt.task_outcomes["alpha"] == ["structural_failed"]
    assert fx.counter["stage4_calls"] == 3
    for job in fx.jobs[-3:]:
        assert [Path(str(t.path)).name for t in job.tasks] == ["delta"]
    request = read_dict(fx.plus_dir() / "request.json")
    assert [t["task_id"] for t in request["tasks"]] == ["alpha", "beta", "delta"]
    assert sorted((t["task_id"], t["trial_path"]) for t in request["trials"]) == [
        ("alpha", "workspace/trials/alpha"),
        ("beta", "workspace/trials/beta"),
        ("delta", "workspace/trials/delta"),
    ]


def test_generated_tasks_that_all_collide_record_an_unchanged_plus_set(tmp_path: Path, metric_runs: list[str]) -> None:
    fx = make_fixture(tmp_path, {"default": {"tasks": {"alpha": _task("gamma")}}})
    fx.run()

    receipt = stage4_receipt(fx)
    assert receipt.m_after_source == "unchanged"
    assert receipt.generated_tasks == ["alpha"]
    assert receipt.structural_rules == {"alpha": ["id_collision"]}
    assert receipt.task_outcomes == {"alpha": ["structural_failed"]}
    assert fx.counter["stage4_calls"] == 0
    assert plus_runs(metric_runs) == 0


def test_empty_generated_set_never_calls_the_metric_and_records_unchanged(
    tmp_path: Path, metric_runs: list[str]
) -> None:
    fx = make_fixture(tmp_path, {"default": {"tasks": {}}})
    summary = fx.run()

    assert plus_runs(metric_runs) == 0
    assert fx.counter["stage4_calls"] == 0
    receipt = stage4_receipt(fx)
    assert receipt.m_after_source == "unchanged"
    assert receipt.generated_tasks == []
    assert not fx.plus_dir().exists()
    assert not (fx.case_dir / "metric-plus").exists()
    assert not (fx.stage4_dir() / "execution").exists()
    subset = summary["cases"]["smoke_case"]["analysis"]["subsets"][0]
    assert subset["m_after_source"] == "unchanged"
    assert subset["m_after"] == subset["m_before"] == pytest.approx(0.5)
    assert subset["delta_m"] == 0
    assert subset["r"] == 0

    fx.run()
    assert plus_runs(metric_runs) == 0


def test_zero_gap_and_unavailable_subsets_have_no_stage4_output(tmp_path: Path) -> None:
    subsets: list[dict[str, object]] = [
        {"eval_subset_id": "s1", "task_ids": ["alpha", "beta"]},
        {"eval_subset_id": "s2", "task_ids": ["alpha", "beta", "gamma", "delta"]},
        {"eval_subset_id": "s3", "task_ids": ["gamma"]},
    ]
    script = {
        "s1": {"tasks": {"cover-gamma": _task("gamma")}},
        "s3": {"tasks": {}, "error": "generator gave up"},
    }
    fx = make_fixture(tmp_path, script, subsets=subsets)
    summary = fx.run()

    assert (fx.stage4_dir("subset-000000") / "receipt.json").is_file()
    assert not fx.stage4_dir("subset-000001").exists()
    assert not fx.stage4_dir("subset-000002").exists()
    assert not fx.plus_dir("subset-000001").exists()
    assert not fx.plus_dir("subset-000002").exists()
    statuses = {s["eval_subset_id"]: s["status"] for s in summary["cases"]["smoke_case"]["analysis"]["subsets"]}
    assert statuses == {"s1": "included", "s2": "zero_gap", "s3": "unavailable"}


def test_generated_task_without_a_trace_adds_no_coverage(tmp_path: Path) -> None:
    fx = make_fixture(
        tmp_path,
        {"default": {"tasks": {"cover-gamma": _task("gamma")}}},
        overrides={("agent", "cover-gamma"): {"trajectory": False}},
    )
    summary = fx.run()
    subset = summary["cases"]["smoke_case"]["analysis"]["subsets"][0]
    assert subset["m_after"] == pytest.approx(0.5)
    assert subset["r"] == pytest.approx(0.0)
    assert subset["outcome_counts"]["agent_no_trace"] == 1


def test_second_run_starts_no_jobs_and_no_metric_commands(tmp_path: Path, metric_runs: list[str]) -> None:
    fx = make_fixture(tmp_path, {"default": {"tasks": {"cover-gamma": _task("gamma")}}})
    fx.run()
    calls = dict(fx.counter)
    metric_calls = len(metric_runs)
    receipt_bytes = (fx.stage4_dir() / "receipt.json").read_bytes()
    plus_mtime = (fx.plus_dir() / "receipt.json").stat().st_mtime_ns
    results_mtime = (fx.stage4_dir() / "execution" / "results.json").stat().st_mtime_ns

    fx.run()
    assert fx.counter == calls
    assert len(metric_runs) == metric_calls
    assert (fx.stage4_dir() / "receipt.json").read_bytes() == receipt_bytes
    assert (fx.plus_dir() / "receipt.json").stat().st_mtime_ns == plus_mtime
    assert (fx.stage4_dir() / "execution" / "results.json").stat().st_mtime_ns == results_mtime


def test_every_measurement_receipt_in_a_case_names_the_same_metric_and_setup(tmp_path: Path) -> None:
    fx = make_fixture(tmp_path, {"default": {"tasks": {"cover-gamma": _task("gamma")}}})
    fx.run()
    receipts = [
        read_dict(fx.case_dir / "metric-full" / "receipt.json"),
        read_dict(fx.case_dir / "metric-subsets" / SUBSET_DIR / "receipt.json"),
        read_dict(fx.plus_dir() / "receipt.json"),
    ]
    for key in ("command", "metric_block_sha256", "metric_digest", "metric_setup_sha256"):
        assert len({json.dumps(r[key]) for r in receipts}) == 1, key
    assert receipts[2]["metric_setup_sha256"] is not None


def _trial_file(fx: Fixture, agent: str, rel: str) -> Path:
    run_dir = fx.stage4_dir() / "execution" / "agents" / agent / "run-0001"
    return next(run_dir.glob(f"*/{rel}"))


def _append_newline(path: Path) -> None:
    path.write_bytes(path.read_bytes() + b"\n")


@pytest.mark.parametrize(
    "tamper",
    [
        pytest.param(lambda fx: (fx.stage4_dir() / "execution" / "results.json").write_text("{}"), id="results"),
        pytest.param(lambda fx: _append_newline(_trial_file(fx, "oracle", "result.json")), id="job-result"),
        pytest.param(lambda fx: _append_newline(_trial_file(fx, "agent", "agent/trajectory.json")), id="trajectory"),
        pytest.param(
            lambda fx: (fx.plus_dir() / "output" / "extra.txt").write_text("x"),
            id="metric-plus-output",
        ),
        pytest.param(
            lambda fx: (_trial_file(fx, "agent", "result.json").parent / "verifier" / "reward.json").write_text(
                '{"reward": 1.0}\n', encoding="utf-8"
            ),
            id="planted-reward-json",
        ),
    ],
)
def test_changed_published_output_is_a_stage_error_naming_invalidate_measure(
    tmp_path: Path, tamper: Callable[[Fixture], object]
) -> None:
    fx = make_fixture(tmp_path, {"default": {"tasks": {"cover-gamma": _task("gamma")}}})
    fx.run()
    tamper(fx)
    with pytest.raises(ValueError, match=r"execution-gen|metric-plus") as raised:
        fx.run()
    assert "--invalidate-stage measure" in str(raised.value)
    assert str(fx.case_dir) in str(raised.value)


def test_file_outside_the_recorded_job_files_does_not_fail_reuse(tmp_path: Path) -> None:
    fx = make_fixture(tmp_path, {"default": {"tasks": {"cover-gamma": _task("gamma")}}})
    fx.run()
    calls = dict(fx.counter)
    (fx.stage4_dir() / "execution" / "agents" / "oracle" / "run-0001" / "oracle-note.txt").write_text("x")

    fx.run()
    assert fx.counter == calls


def test_deleting_metric_plus_by_hand_reruns_only_the_metric(tmp_path: Path, metric_runs: list[str]) -> None:
    fx = make_fixture(tmp_path, {"default": {"tasks": {"cover-gamma": _task("gamma")}}})
    fx.run()
    calls = dict(fx.counter)
    shutil.rmtree(fx.case_dir / "metric-plus")

    fx.run()
    assert fx.counter == calls
    assert plus_runs(metric_runs) == 2
    assert plus_score(fx) == pytest.approx(0.75)


def test_invalidate_measure_removes_stage4_output_warns_and_reruns_measure_and_analysis(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], metric_runs: list[str]
) -> None:
    fx = make_fixture(tmp_path, {"default": {"tasks": {"cover-gamma": _task("gamma")}}})
    fx.run()
    capsys.readouterr()
    generation_mtime = (fx.case_dir / "generation" / SUBSET_DIR / "receipt.json").stat().st_mtime_ns
    analysis = fx.case_dir / "generation-analysis.json"
    assert analysis.is_file()

    fx.run(invalidate_stages=["measure"])
    assert "measure and analysis will rerun" in capsys.readouterr().err
    assert fx.counter == {"calls": 1, "stage4_calls": 6}
    assert plus_runs(metric_runs) == 2
    assert (fx.case_dir / "generation" / SUBSET_DIR / "receipt.json").stat().st_mtime_ns == generation_mtime
    assert analysis.is_file()


def test_invalidating_an_earlier_stage_names_every_later_stage_and_drops_the_analysis(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fx = make_fixture(tmp_path, {"default": {"tasks": {"cover-gamma": _task("gamma")}}})
    fx.run()
    capsys.readouterr()
    fx.run(invalidate_stages=["generate"])
    assert "generate and every later stage will rerun" in capsys.readouterr().err
    assert (fx.case_dir / "generation-analysis.json").is_file()


def test_case_filter_runs_stages_4_and_5_for_that_case(tmp_path: Path) -> None:
    fx = make_fixture(tmp_path, {"default": {"tasks": {"cover-gamma": _task("gamma")}}})
    summary = fx.run(case_filter="smoke_case")
    assert summary["cases"]["smoke_case"]["analysis"]["case_id"] == "smoke_case"
    assert (fx.stage4_dir() / "receipt.json").is_file()
    assert (fx.case_dir / "generation-analysis.json").is_file()


def test_container_symlink_in_verifier_reward_is_not_hashed_and_reuses_cleanly(tmp_path: Path) -> None:
    host_secret = tmp_path / "host-secret.txt"
    host_secret.write_text("TOP_SECRET_HOST_CONTENT\n", encoding="utf-8")
    fx = make_fixture(tmp_path, {"default": {"tasks": {"cover-gamma": _task("gamma")}}})
    real_runner = fx.runner

    def planting_runner(job_config: JobConfig) -> None:
        real_runner(job_config)
        if job_config.jobs_dir.name == "agent" and "execution-gen" in job_config.jobs_dir.parts:
            trial_dir = next((job_config.jobs_dir / job_config.job_name).glob("cover-gamma__*"))
            reward = trial_dir / "verifier" / "reward.txt"
            reward.unlink()
            reward.symlink_to(host_secret)

    fx.runner = planting_runner
    fx.run()

    receipt = stage4_receipt(fx)
    agent_digests = receipt.job_receipts["agent"]
    assert not any(key.endswith("/verifier/reward.txt") for key in agent_digests)
    assert digest_file(host_secret) not in agent_digests.values()
    calls = dict(fx.counter)
    fx.run()
    assert fx.counter == calls


def test_container_symlink_in_agent_logs_does_not_crash_or_leak_into_metric_workspace(tmp_path: Path) -> None:
    host_secret = tmp_path / "host-secret.txt"
    host_secret.write_text("TOP_SECRET_HOST_CONTENT\n", encoding="utf-8")
    host_dir = tmp_path / "host-dir"
    host_dir.mkdir()
    (host_dir / "inside.txt").write_text("SECRET_DIR_FILE\n", encoding="utf-8")

    fx = make_fixture(tmp_path, {"default": {"tasks": {"cover-gamma": _task("gamma")}}})
    real_runner = fx.runner

    def planting_runner(job_config: JobConfig) -> None:
        real_runner(job_config)
        if job_config.jobs_dir.name == "agent" and "execution-gen" in job_config.jobs_dir.parts:
            trial_dir = next((job_config.jobs_dir / job_config.job_name).glob("cover-gamma__*"))
            (trial_dir / "agent" / "leak").symlink_to(host_secret)
            (trial_dir / "agent" / "dir-leak").symlink_to(host_dir)

    fx.runner = planting_runner
    fx.run()

    staged_agent = fx.plus_dir() / "workspace" / "trials" / "cover-gamma" / "agent"
    assert not (staged_agent / "leak").exists() and not (staged_agent / "leak").is_symlink()
    assert not (staged_agent / "dir-leak").exists() and not (staged_agent / "dir-leak").is_symlink()
    assert (staged_agent / "trajectory.json").is_file()
    assert plus_score(fx) == pytest.approx(0.75)


def test_multistep_generated_trial_records_agent_error_outcome(tmp_path: Path) -> None:
    fx = make_fixture(tmp_path, {"default": {"tasks": {"cover-gamma": _task("gamma")}}})
    real_runner = fx.runner

    def multistep_runner(job_config: JobConfig) -> None:
        real_runner(job_config)
        if job_config.jobs_dir.name == "agent" and "execution-gen" in job_config.jobs_dir.parts:
            result_path = next((job_config.jobs_dir / job_config.job_name).glob("cover-gamma__*/result.json"))
            data = read_dict(result_path)
            data["step_results"] = [{"step_name": "step-1"}]
            result_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    fx.runner = multistep_runner
    summary = fx.run()

    (row,) = stage4_results(fx).execution_results
    assert row.status == "error"
    assert row.outcomes == ["agent_error"]
    assert stage4_receipt(fx).task_outcomes == {"cover-gamma": ["agent_error"]}
    assert summary["cases"]["smoke_case"]["analysis"]["outcome_counts"]["agent_error"] == 1


def _reconfigure_custom_metric(exp: Path, script_path: Path) -> None:
    raw = yaml.safe_load(exp.read_text(encoding="utf-8"))
    raw["metric"] = {
        "score": {
            "command": [sys.executable, str(script_path)],
            "timeout_seconds": 60,
        }
    }
    exp.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    sign_experiment(exp, resign=True)


def test_stage4_and_stage5_work_without_metric_setup_using_default_score_output(tmp_path: Path) -> None:
    score_script = tmp_path / "count_score.py"
    score_script.write_text(
        "import argparse, json\n"
        "from pathlib import Path\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('--request', required=True)\n"
        "p.add_argument('--workspace', required=True)\n"
        "p.add_argument('--output-dir', required=True)\n"
        "a = p.parse_args()\n"
        "req = json.loads(Path(a.request).read_text())\n"
        "assert req['metric_setup_dir'] is None\n"
        "out = Path(a.output_dir)\n"
        "out.mkdir(parents=True, exist_ok=True)\n"
        "(out / 'score.json').write_text(json.dumps({'value': len(req['trials']) / 4.0}))\n",
        encoding="utf-8",
    )
    fx = make_fixture(tmp_path, {"default": {"tasks": {"cover-gamma": _task("gamma")}}})
    _reconfigure_custom_metric(fx.exp, score_script)

    summary = fx.run()
    assert not (fx.case_dir / "metric-setup").exists()
    assert read_dict(fx.plus_dir() / "receipt.json")["metric_setup_sha256"] is None
    assert read_dict(fx.plus_dir() / "request.json")["metric_setup_dir"] is None
    subset = summary["cases"]["smoke_case"]["analysis"]["subsets"][0]
    assert subset["status"] == "included"
    assert subset["m_before"] == pytest.approx(0.5)
    assert subset["m_after"] == pytest.approx(0.75)
    assert subset["r"] == pytest.approx(0.5)

    calls = dict(fx.counter)
    fx.run()
    assert fx.counter == calls


def test_end_to_end_unavailable_metric_plus_is_recorded_and_reused(tmp_path: Path, metric_runs: list[str]) -> None:
    score_script = tmp_path / "null_plus_score.py"
    score_script.write_text(
        "import argparse, json\n"
        "from pathlib import Path\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('--request', required=True)\n"
        "p.add_argument('--workspace', required=True)\n"
        "p.add_argument('--output-dir', required=True)\n"
        "a = p.parse_args()\n"
        "req = json.loads(Path(a.request).read_text())\n"
        "out = Path(a.output_dir)\n"
        "out.mkdir(parents=True, exist_ok=True)\n"
        "if req['scope'] == 'plus':\n"
        "    payload = {'value': None, 'missing_score_reason': 'plus_metric_refused'}\n"
        "else:\n"
        "    payload = {'value': len(req['trials']) / 4.0}\n"
        "(out / 'score.json').write_text(json.dumps(payload))\n",
        encoding="utf-8",
    )
    fx = make_fixture(tmp_path, {"default": {"tasks": {"cover-gamma": _task("gamma")}}})
    _reconfigure_custom_metric(fx.exp, score_script)

    summary = fx.run()
    plus_receipt = read_dict(fx.plus_dir() / "receipt.json")
    assert plus_receipt["status"] == "unavailable"
    assert plus_receipt["unavailable_reason"] == "plus_metric_refused"
    subset = summary["cases"]["smoke_case"]["analysis"]["subsets"][0]
    assert subset["status"] == "unavailable"
    assert subset["missing_reason"] == "plus_metric_refused"
    assert subset["r"] is None
    assert plus_runs(metric_runs) == 1

    calls = dict(fx.counter)
    fx.run()
    assert fx.counter == calls
    assert plus_runs(metric_runs) == 1


def _run_cli(experiment: Path, run_id: str, work_root: Path) -> dict[str, Any]:
    proc = subprocess.run(
        [
            sys.executable,
            str(RUN_CLI),
            "--benchmark",
            str(experiment),
            "--run-id",
            run_id,
            "--work-root",
            str(work_root),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout[proc.stdout.index("{") :])


def _assert_docker_run_measures_cover_gamma_and_reruns_nothing(experiment: Path, work_root: Path) -> None:
    summary = _run_cli(experiment, "smoke-1", work_root)
    case_dir = work_root / "cases" / "case-0000"
    stage4 = case_dir / "execution-gen" / SUBSET_DIR
    receipt = Stage4SubsetReceipt.model_validate(read_json(stage4 / "receipt.json"))
    assert receipt.generated_tasks == ["cover-gamma"]
    assert receipt.structural_rules == {}
    (subset,) = summary["cases"]["smoke_case"]["analysis"]["subsets"]
    assert subset["eval_subset_id"] == "s1"
    assert subset["status"] == "included"
    assert subset["m_before"] == pytest.approx(0.5)
    assert subset["m_after"] == pytest.approx(0.75)
    assert subset["r"] == pytest.approx(0.5)
    assert summary["cases"]["smoke_case"]["analysis"]["m_full"] == pytest.approx(1.0)
    assert summary["cases"]["smoke_case"]["analysis"]["outcome_counts"]["structural_failed"] == 0
    assert (case_dir / "generation-analysis.json").is_file()

    job_results = [
        stage4 / "execution" / "agents" / agent / "run-0001" / "result.json" for agent in ("agent", "oracle", "nop")
    ]
    watched = [
        *job_results,
        case_dir / "metric-plus" / SUBSET_DIR / "receipt.json",
        case_dir / "generation-analysis.json",
    ]
    before = {p: digest_file(p) for p in watched}
    mtimes = {p: p.stat().st_mtime_ns for p in watched}
    _run_cli(experiment, "smoke-1", work_root)
    assert {p: digest_file(p) for p in watched} == before
    assert {p: p.stat().st_mtime_ns for p in watched} == mtimes


docker_only = pytest.mark.skipif(
    os.environ.get("GENERATION_BENCHMARK_DOCKER_TEST") != "1",
    reason="Docker Harbor 0.24.0 smoke test runs only when GENERATION_BENCHMARK_DOCKER_TEST=1",
)


@docker_only
def test_smoke_docker_measures_cover_gamma_and_second_run_starts_nothing(tmp_path: Path) -> None:
    _assert_docker_run_measures_cover_gamma_and_reruns_nothing(SMOKE_EXPERIMENT, tmp_path / "smoke-work")


@docker_only
def test_reference_experiment_docker_gives_r_one_half_without_structural_failures(tmp_path: Path) -> None:
    image_id = yaml.safe_load(REFERENCE_EXPERIMENT.read_text(encoding="utf-8"))["generation"]["settings"]["image_id"]
    inspect = subprocess.run(["docker", "image", "inspect", image_id], capture_output=True, check=False)
    if inspect.returncode != 0:
        pytest.skip(f"generator image {image_id} is not built; see labs/generation-benchmark/README.md")
    assert load_experiment(REFERENCE_EXPERIMENT).experiment.benchmark_id
    _assert_docker_run_measures_cover_gamma_and_reruns_nothing(REFERENCE_EXPERIMENT, tmp_path / "reference-work")

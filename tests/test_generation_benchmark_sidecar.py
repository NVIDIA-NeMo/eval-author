# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import asyncio
import io
import json
import shutil
import signal
import subprocess
import sys
import tarfile
import threading
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from generation_benchmark.models import GenerationAgent, read_yaml
from generation_benchmark.validation import check_bundle, resolve_harbor_agent_config, task_checksum
from generation_controls import LOG_NAME, SCRIPT_CONTROL_IMPORT_PATH, ScriptControl
from generator import sidecar as sidecar_module
from generator.harbor_shim import CONTROL_SCRIPT_MEMBER, METADATA_HEADER, extract_tar, pack_tree
from generator.sidecar import (
    HarborCliRunner,
    HarborRun,
    HarborSidecar,
    build_job_config,
    build_trial_config,
    default_bind_host,
)
from harbor.environments.base import BaseEnvironment, ExecResult
from harbor.models.agent.context import AgentContext
from harbor.models.task.task import Task as HarborTask
from harbor.models.trial.config import AgentConfig

GEN_LAB_ROOT = Path(__file__).resolve().parents[1] / "labs" / "generation-benchmark"
SMOKE_EXPERIMENT_DIR = GEN_LAB_ROOT / "examples" / "smoke_experiment"
SMOKE_TASK = SMOKE_EXPERIMENT_DIR / "tasks" / "smoke_case" / "alpha"
HARBOR_CLI = Path(sys.executable).with_name("harbor")
SECRET = "sk-sidecar-test-secret-value"


def smoke_agent() -> tuple[GenerationAgent, AgentConfig]:
    agent = GenerationAgent.model_validate(read_yaml(SMOKE_EXPERIMENT_DIR / "agents" / "smoke_case" / "agent.yml"))
    return agent, resolve_harbor_agent_config(agent, SMOKE_EXPERIMENT_DIR)


def make_task(root: Path, name: str = "alpha") -> Path:
    task = root / name
    shutil.copytree(SMOKE_TASK, task)
    (task / ".eval-author-lineage.json").write_text('{"lineage": true}\n', encoding="utf-8")
    return task


CONTROL_SCRIPT = b"mkdir -p /app && printf wrong > /app/answer\n"


def control_script_for(agent: str) -> bytes | None:
    """The wrong-answer script that a ScriptControl job carries and no other job does."""
    return CONTROL_SCRIPT if agent == SCRIPT_CONTROL_IMPORT_PATH else None


class FakeHarbor:
    """Records each run and writes a Harbor-shaped trial directory, optionally blocking until released."""

    def __init__(self, *, exit_code: int = 0, block: bool = False) -> None:
        self.runs: list[HarborRun] = []
        self.exit_code = exit_code
        self.release = threading.Event()
        self.started = threading.Event()
        self.active = 0
        self.max_active = 0
        self.seen_files: list[set[str]] = []
        self._lock = threading.Lock()
        if not block:
            self.release.set()

    def __call__(self, run: HarborRun) -> int:
        with self._lock:
            self.runs.append(run)
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        self.seen_files.append({p.relative_to(run.task_dir).as_posix() for p in run.task_dir.rglob("*")})
        self.started.set()
        self.release.wait(10)
        trial = run.output_dir / run.name
        (trial / "agent").mkdir(parents=True)
        agent = run.agent_config.model_dump(mode="json")
        agent["env"] = {"API_KEY": SECRET}
        agent["kwargs"] = {"secret_kwarg": SECRET}
        result = {
            "id": f"uuid-{run.name}",
            "task_name": "smoke/alpha",
            "trial_name": run.name,
            "trial_uri": f"file://{trial}",
            "task_id": {"path": str(run.task_dir)},
            "source": None,
            "task_checksum": task_checksum(HarborTask(run.task_dir)),
            "config": {"job_id": "job-1", "agent": agent, "task": {"path": str(run.task_dir)}},
            "agent_info": {"name": agent.get("name"), "version": "1"},
            "agent_result": {"metadata": {"env": SECRET}},
            "verifier_result": {"rewards": {"reward": 1.0}},
            "verifier_environment_mode": "shared",
            "exception_info": None,
            "started_at": "2026-01-01T00:00:00",
            "finished_at": "2026-01-01T00:01:00",
            "step_results": [],
        }
        (trial / "result.json").write_text(json.dumps(result), encoding="utf-8")
        (trial / "config.json").write_text(json.dumps({"agent": agent}), encoding="utf-8")
        (trial / "trial.log").write_text(f"agent env API_KEY={SECRET}\n", encoding="utf-8")
        with self._lock:
            self.active -= 1
        return self.exit_code


def call(
    sidecar: HarborSidecar,
    method: str,
    path: str,
    *,
    token: str | None = "default",
    body: bytes | None = None,
    metadata: dict[str, Any] | None = None,
    timeout: float = 10,
) -> tuple[int, bytes]:
    headers = {}
    if token is not None:
        headers["Authorization"] = f"Bearer {sidecar.token if token == 'default' else token}"
    if metadata is not None:
        headers[METADATA_HEADER] = json.dumps(metadata)
    request = urllib.request.Request(sidecar.url + path, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def metadata_for(task: Path, name: str, agent: str = "oracle", **extra: Any) -> dict[str, Any]:
    return {
        "name": name,
        "agent": agent,
        "client_task_path": str(task),
        "client_trials_dir": str(task.parent / "trials"),
        **extra,
    }


def submit_bundle(
    sidecar: HarborSidecar,
    task: Path,
    name: str,
    agent: str = "oracle",
    control_script: bytes | None = None,
    metadata_extra: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    extra_files = None if control_script is None else {CONTROL_SCRIPT_MEMBER: control_script}
    status, body = call(
        sidecar,
        "POST",
        "/jobs",
        body=pack_tree(task, task.name, extra_files=extra_files),
        metadata=metadata_for(task, name, agent, **(metadata_extra or {})),
    )
    return status, json.loads(body)


def submit(
    sidecar: HarborSidecar, task: Path, name: str, agent: str = "oracle", **extra: Any
) -> tuple[int, dict[str, Any]]:
    return submit_bundle(sidecar, task, name, agent, metadata_extra=extra)


def wait_finished(sidecar: HarborSidecar, name: str) -> dict[str, Any]:
    for _ in range(500):
        state = sidecar.job(name)
        if state is not None and state["status"] in ("completed", "failed"):
            return state
        threading.Event().wait(0.02)
    raise AssertionError(f"job {name} did not finish")


@pytest.fixture
def make_sidecar(tmp_path: Path) -> Iterator[Callable[..., HarborSidecar]]:
    started: list[HarborSidecar] = []

    def factory(runner: FakeHarbor | None = None, agent_config: AgentConfig | None = None) -> HarborSidecar:
        agent, config = smoke_agent()
        sidecar = HarborSidecar(
            agent,
            agent_config or config,
            host="127.0.0.1",
            harbor_runner=runner or FakeHarbor(),
            work_root=tmp_path,
        )
        started.append(sidecar.start())
        return sidecar

    yield factory
    for sidecar in started:
        sidecar.stop(timeout=5)


@pytest.mark.parametrize(
    ("method", "path"), [("POST", "/jobs"), ("GET", "/jobs/x"), ("GET", "/jobs/x/artifacts"), ("GET", "/nope")]
)
def test_every_endpoint_requires_the_session_token(make_sidecar, method: str, path: str) -> None:
    sidecar = make_sidecar()
    body = b"x" * 10 if method == "POST" else None
    assert call(sidecar, method, path, token=None, body=body)[0] == 401
    assert call(sidecar, method, path, token="wrong-token", body=body)[0] == 401
    assert call(sidecar, method, path, token="", body=body)[0] == 401
    assert call(sidecar, "GET", "/jobs/x")[0] == 404
    sidecar.revoke()
    assert call(sidecar, method, path, body=body)[0] == 401


def test_token_is_rejected_after_stop_and_each_run_gets_a_fresh_token(make_sidecar) -> None:
    first, second = make_sidecar(), make_sidecar()
    assert first.token != second.token and len(first.token) >= 43
    assert first.host == "127.0.0.1" and first.port > 0
    first.stop(timeout=5)
    assert not first.authorized(f"Bearer {first.token}")
    with pytest.raises(urllib.error.URLError):
        call(first, "GET", "/jobs/x")
    with pytest.raises(RuntimeError, match="starts once"):
        first.start()


def test_jobs_run_one_at_a_time_in_submission_order(make_sidecar, tmp_path: Path) -> None:
    runner = FakeHarbor(block=True)
    sidecar = make_sidecar(runner)
    task = make_task(tmp_path)
    for name in ("first", "second", "third"):
        assert submit(sidecar, task, name)[0] == 202
    assert runner.started.wait(5)
    assert sidecar.job("first")["status"] == "running"
    assert sidecar.job("second")["status"] == "queued"
    assert sidecar.job("third")["status"] == "queued"
    assert [run.name for run in runner.runs] == ["first"]
    runner.release.set()
    for name in ("first", "second", "third"):
        assert wait_finished(sidecar, name)["status"] == "completed"
    assert [run.name for run in runner.runs] == ["first", "second", "third"]
    assert runner.max_active == 1


def test_resubmission_is_idempotent_and_a_conflicting_one_is_rejected(make_sidecar, tmp_path: Path) -> None:
    runner = FakeHarbor()
    sidecar = make_sidecar(runner)
    task = make_task(tmp_path)
    status, accepted = submit(sidecar, task, "ref-1")
    assert status == 202 and accepted["status"] == "queued"
    wait_finished(sidecar, "ref-1")
    status, again = submit(sidecar, task, "ref-1")
    assert status == 200 and again["status"] == "completed"
    assert again["bundle_sha256"] == accepted["bundle_sha256"]
    assert len(runner.runs) == 1

    assert submit(sidecar, task, "ref-1", agent="nop")[0] == 409
    (task / "instruction.md").write_text("changed\n", encoding="utf-8")
    status, rejected = submit(sidecar, task, "ref-1")
    assert status == 409 and "different bundle" in rejected["error"]
    assert len(runner.runs) == 1


def test_status_poll_does_not_block_on_bundle_validation(
    make_sidecar, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = FakeHarbor()
    sidecar = make_sidecar(runner)
    task = make_task(tmp_path)
    assert submit(sidecar, task, "ready")[0] == 202
    wait_finished(sidecar, "ready")

    entered = threading.Event()
    release = threading.Event()

    def slow_check(path: Path, *, session_token: str | None = None) -> None:
        entered.set()
        assert release.wait(5)
        check_bundle(path, session_token=session_token)

    monkeypatch.setattr(sidecar_module, "check_bundle", slow_check)
    result: list[tuple[int, dict[str, Any]]] = []
    worker = threading.Thread(target=lambda: result.append(submit(sidecar, task, "slow")))
    worker.start()
    try:
        assert entered.wait(5)
        status, payload = call(sidecar, "GET", "/jobs/ready", timeout=0.5)
        assert status == 200 and json.loads(payload)["status"] == "completed"
        assert call(sidecar, "GET", "/jobs/slow", timeout=0.5)[0] == 404
    finally:
        release.set()
        worker.join(timeout=5)
    assert len(result) == 1 and result[0][0] == 202


def test_concurrent_same_name_submissions_reserve_before_check_bundle(
    make_sidecar, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = FakeHarbor()
    sidecar = make_sidecar(runner)
    task = make_task(tmp_path)
    other_task = make_task(tmp_path, "beta")
    (other_task / "instruction.md").write_text("different\n", encoding="utf-8")

    entered = threading.Event()
    release = threading.Event()
    calls = 0
    calls_lock = threading.Lock()

    def gated_check(path: Path, *, session_token: str | None = None) -> None:
        nonlocal calls
        with calls_lock:
            calls += 1
            first = calls == 1
        if first:
            entered.set()
            assert release.wait(5)
        check_bundle(path, session_token=session_token)

    monkeypatch.setattr(sidecar_module, "check_bundle", gated_check)
    outcomes: dict[str, tuple[int, dict[str, Any]]] = {}
    t1 = threading.Thread(target=lambda: outcomes.__setitem__("a", submit(sidecar, task, "dup")))
    t2 = threading.Thread(target=lambda: outcomes.__setitem__("b", submit(sidecar, task, "dup")))
    t3 = threading.Thread(target=lambda: outcomes.__setitem__("c", submit(sidecar, other_task, "dup")))
    t1.start()
    try:
        assert entered.wait(5)
        t2.start()
        t3.start()
        threading.Event().wait(0.1)
        with calls_lock:
            assert calls == 1
    finally:
        release.set()
        for thread in (t1, t2, t3):
            thread.join(timeout=5)

    assert sorted([outcomes["a"][0], outcomes["b"][0]]) == [200, 202]
    assert outcomes["c"][0] == 409
    assert calls == 1
    wait_finished(sidecar, "dup")
    assert len(runner.runs) == 1

    bad_task = make_task(tmp_path, "bad")
    (bad_task / "environment" / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
    bad_entered = threading.Event()
    bad_release = threading.Event()

    def slow_then_fast(path: Path, *, session_token: str | None = None) -> None:
        if not bad_entered.is_set():
            bad_entered.set()
            assert bad_release.wait(5)
        check_bundle(path, session_token=session_token)

    monkeypatch.setattr(sidecar_module, "check_bundle", slow_then_fast)
    retry_outcomes: dict[str, tuple[int, dict[str, Any]]] = {}
    first = threading.Thread(target=lambda: retry_outcomes.__setitem__("bad", submit(sidecar, bad_task, "reuse")))
    second = threading.Thread(target=lambda: retry_outcomes.__setitem__("good", submit(sidecar, task, "reuse")))
    first.start()
    try:
        assert bad_entered.wait(5)
        second.start()
        threading.Event().wait(0.1)
    finally:
        bad_release.set()
        first.join(timeout=5)
        second.join(timeout=5)
    assert retry_outcomes["bad"][0] == 400
    assert retry_outcomes["good"][0] == 202


def test_stop_waits_for_in_flight_submit_before_removing_work_root(
    make_sidecar, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sidecar = make_sidecar(FakeHarbor())
    task = make_task(tmp_path)
    work_root = sidecar._work_root
    assert work_root is not None

    entered = threading.Event()

    def slow_check(path: Path, *, session_token: str | None = None) -> None:
        entered.set()
        threading.Event().wait(0.6)
        check_bundle(path, session_token=session_token)

    monkeypatch.setattr(sidecar_module, "check_bundle", slow_check)
    outcome: list[tuple[int, dict[str, Any]]] = []
    worker = threading.Thread(target=lambda: outcome.append(submit(sidecar, task, "inflight")))
    worker.start()
    assert entered.wait(5)
    sidecar.stop(timeout=5)
    worker.join(timeout=5)

    assert len(outcome) == 1
    assert outcome[0][0] == 503 and "not running" in outcome[0][1]["error"]
    assert not work_root.exists()


@pytest.mark.parametrize(
    "agent", ["claude-code", "terminus-2", "examples.smoke_experiment.agents.smoke_case.smoke_agent:SmokeAgent"]
)
def test_an_agent_outside_the_allowlist_is_rejected_before_harbor(make_sidecar, tmp_path: Path, agent: str) -> None:
    runner = FakeHarbor()
    sidecar = make_sidecar(runner)
    status, body = submit(sidecar, make_task(tmp_path), "bad-agent", agent=agent)
    assert status == 400 and "not allowed" in body["error"]
    assert sidecar.job("bad-agent") is None
    assert runner.runs == []


def test_model_or_config_that_differs_from_agent_yml_is_rejected(make_sidecar, tmp_path: Path) -> None:
    runner = FakeHarbor()
    sidecar = make_sidecar(runner)
    task = make_task(tmp_path)
    own = "smoke-agent"
    import_path = "examples.smoke_experiment.agents.smoke_case.smoke_agent:SmokeAgent"
    rejected = [
        {"model": "openai/gpt-other"},
        {"config": {"agent": {"import_path": "other.module:Agent"}}},
        {"config": {"agent": {"kwargs": {"max_turns": 99}}}},
        {"config": {"agent": {"import_path": import_path}, "environment": {"type": "docker"}}},
    ]
    for index, extra in enumerate(rejected):
        status, body = submit(sidecar, task, f"own-{index}", agent=own, **extra)
        assert status == 400, body
    for builtin in ("oracle", "nop", SCRIPT_CONTROL_IMPORT_PATH):
        name = f"{builtin.split(':')[0]}-model"
        assert (
            submit_bundle(sidecar, task, name, builtin, control_script_for(builtin), {"model": "openai/gpt-x"})[0]
            == 400
        )
    assert runner.runs == []
    status, body = submit(sidecar, task, "own-ok", agent=own, config={"agent": {"import_path": import_path}})
    assert status == 400 and "not supported" in body["error"]


@pytest.mark.parametrize(
    "field", ["host_path", "command", "mounts", "env", "agent_kwargs", "extra_docker_compose", "agent_env"]
)
def test_job_fields_that_reach_the_host_are_rejected(make_sidecar, tmp_path: Path, field: str) -> None:
    runner = FakeHarbor()
    sidecar = make_sidecar(runner)
    status, body = submit(sidecar, make_task(tmp_path), "escape", **{field: "/etc"})
    assert status == 400 and field in body["error"]
    assert runner.runs == []


def test_bundle_rule_violations_are_rejected_before_harbor(make_sidecar, tmp_path: Path) -> None:
    runner = FakeHarbor()
    sidecar = make_sidecar(runner)
    task = make_task(tmp_path)
    (task / "environment" / "docker-compose.yaml").write_text("services: {}\n", encoding="utf-8")
    status, body = submit(sidecar, task, "compose")
    assert status == 400 and "docker-compose" in body["error"]

    task = make_task(tmp_path, "beta")
    (task / "notes.txt").write_text(f"token {sidecar.token}\n", encoding="utf-8")
    status, body = submit(sidecar, task, "token")
    assert status == 400 and "session token" in body["error"]
    assert runner.runs == []
    assert not list(tmp_path.glob("harbor-sidecar-*/job-*"))


def _bundle(tmp_path: Path, task_toml: str = "") -> Path:
    task = make_task(tmp_path)
    if task_toml:
        (task / "task.toml").write_text(task_toml, encoding="utf-8")
    return task


def _snapshot(task: Path) -> list[tuple[str, int, bytes]]:
    return [
        (
            path.as_posix(),
            path.lstat().st_mode,
            str(path.readlink()).encode() if path.is_symlink() else path.read_bytes(),
        )
        for path in sorted(task.rglob("*"))
        if path.is_symlink() or path.is_file()
    ]


def _assert_rejected(task: Path, match: str, token: str | None = None) -> None:
    before = _snapshot(task)
    with pytest.raises(ValueError, match=match):
        check_bundle(task, session_token=token)
    assert _snapshot(task) == before


@pytest.mark.parametrize(
    "relative",
    [
        "environment/docker-compose.yaml",
        "environment/Docker-Compose.override.yml",
        "environment/COMPOSE.YML",
        "environment/compose.yaml",
        "Environment/docker-compose.yaml",
        "tests/docker-compose.yaml",
        "tests/compose.yaml",
        "Tests/docker-compose.yaml",
        "steps/s1/tests/docker-compose.yaml",
        "steps/s1/Tests/docker-compose.yaml",
        "Steps/s1/Tests/docker-compose.yaml",
    ],
)
def test_check_bundle_rejects_a_docker_compose_file(tmp_path: Path, relative: str) -> None:
    task = _bundle(tmp_path)
    first = Path(relative).parts[0]
    existing = task / first.lower()
    if first != first.lower() and existing.exists():
        # Rename via a temp name so case-insensitive macOS filesystems store the mixed-case directory entry.
        temp = task / f".rename-{first.lower()}"
        existing.rename(temp)
        temp.rename(task / first)
    target = task / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("services: {}\n", encoding="utf-8")
    _assert_rejected(task, "docker-compose")


@pytest.mark.parametrize("relative", ["solution/docker-compose.yaml", "tests/fixtures/compose.yaml"])
def test_check_bundle_accepts_compose_names_outside_environment_dirs(tmp_path: Path, relative: str) -> None:
    task = _bundle(tmp_path)
    (task / relative).parent.mkdir(parents=True, exist_ok=True)
    (task / relative).write_text("services: {}\n", encoding="utf-8")
    check_bundle(task)


@pytest.mark.parametrize(
    "toml",
    [
        '[environment.env]\nTOKEN = "${HOST_TOKEN}"\n',
        '[verifier]\ntimeout_sec = 30\n[verifier.env]\nKEY = "${OPENAI_API_KEY}"\n',
        '[solution.env]\nKEY = "${HOME}"\n',
        '[[steps]]\nname = "s1"\n[steps.verifier.env]\nLEAK = "${OPENAI_API_KEY}"\n',
        '[[steps]]\nname = "s1"\n[steps.agent]\ntimeout_sec = 30\n[[steps]]\nname = "s2"\n[steps.healthcheck]\ncommand = "echo ${HOME}"\n',
    ],
)
def test_check_bundle_rejects_a_template(tmp_path: Path, toml: str) -> None:
    _assert_rejected(_bundle(tmp_path, f'version = "1.0"\n[task]\nname = "smoke/alpha"\n{toml}'), "template")


_MCP_SERVER = 'name = "host"\ntransport = "sse"\nurl = "http://x"\n'


@pytest.mark.parametrize(
    ("toml", "match"),
    [
        (f"[environment]\n[[environment.mcp_servers]]\n{_MCP_SERVER}", r"\[environment\]\.mcp_servers"),
        (f"[verifier.environment]\n[[verifier.environment.mcp_servers]]\n{_MCP_SERVER}", r"\[verifier\]\.environment"),
        (
            f'[[steps]]\nname = "s1"\n[steps.verifier.environment]\n[[steps.verifier.environment.mcp_servers]]\n{_MCP_SERVER}',
            r"\[\[steps\]\]\[0\]\.verifier\.environment",
        ),
    ],
)
def test_check_bundle_rejects_an_mcp_servers_entry(tmp_path: Path, toml: str, match: str) -> None:
    _assert_rejected(_bundle(tmp_path, f'version = "1.0"\n{toml}'), match)


@pytest.mark.parametrize(
    ("toml", "match"),
    [
        ('[environment]\ndocker_image = "ubuntu:24.04"\n', r"\[environment\]\.docker_image"),
        ('[verifier.environment]\ndocker_image = "ubuntu:24.04"\n', r"\[verifier\]\.environment\.docker_image"),
        (
            '[[steps]]\nname = "s1"\n[steps.verifier.environment]\ndocker_image = "ubuntu:24.04"\n',
            r"\[\[steps\]\]\[0\]\.verifier\.environment\.docker_image",
        ),
    ],
)
def test_check_bundle_rejects_a_prebuilt_docker_image(tmp_path: Path, toml: str, match: str) -> None:
    _assert_rejected(_bundle(tmp_path, f'version = "1.0"\n{toml}'), match)


def test_check_bundle_rejects_malformed_steps(tmp_path: Path) -> None:
    _assert_rejected(_bundle(tmp_path, 'version = "1.0"\nsteps = ["s1"]\n'), r"\[\[steps\]\]")


def test_check_bundle_rejects_the_session_token_in_names_and_bytes(tmp_path: Path) -> None:
    token = "tok-0123456789abcdef"
    task = _bundle(tmp_path)
    (task / "tests" / f"{token}.txt").write_text("x\n", encoding="utf-8")
    _assert_rejected(task, "session token", token)
    shutil.rmtree(task)
    task = _bundle(tmp_path)
    (task / "instruction.md").write_text(f"Use {token}.\n", encoding="utf-8")
    _assert_rejected(task, "session token", token)
    check_bundle(task)


def test_check_bundle_rejects_symlinks_and_missing_task_toml(tmp_path: Path) -> None:
    task = _bundle(tmp_path)
    (task / "link").symlink_to("/etc/passwd")
    _assert_rejected(task, "symlinks")
    (task / "link").unlink()
    (task / "task.toml").unlink()
    _assert_rejected(task, "task.toml")


def test_check_bundle_accepts_a_harbor_task_init_bundle(tmp_path: Path) -> None:
    subprocess.run([str(HARBOR_CLI), "task", "init", "demo/fresh"], cwd=tmp_path, check=True, capture_output=True)
    task = tmp_path / "fresh"
    assert "mcp_servers = []" in (task / "task.toml").read_text(encoding="utf-8")
    check_bundle(task, session_token="tok-0123456789abcdef")
    check_bundle(make_task(tmp_path), session_token="tok-0123456789abcdef")


def test_dotfiles_reach_harbor_and_the_checksum_matches_the_client_task(make_sidecar, tmp_path: Path) -> None:
    runner = FakeHarbor()
    sidecar = make_sidecar(runner)
    task = make_task(tmp_path)
    status, accepted = submit(sidecar, task, "dotfile")
    assert status == 202
    assert accepted["task_checksum"] == task_checksum(HarborTask(task))
    wait_finished(sidecar, "dotfile")
    assert ".eval-author-lineage.json" in runner.seen_files[0]
    assert runner.runs[0].task_dir.name == "alpha"


def test_returned_result_keeps_identity_fields_and_no_agent_environment(
    make_sidecar, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SIDECAR_TEST_API_KEY", SECRET)
    _agent, config = smoke_agent()
    config = config.model_copy(update={"env": {"API_KEY": "${SIDECAR_TEST_API_KEY}"}})
    runner = FakeHarbor()
    sidecar = make_sidecar(runner, agent_config=config)
    task = make_task(tmp_path)
    assert submit(sidecar, task, "agent-1", agent="smoke-agent")[0] == 202
    assert wait_finished(sidecar, "agent-1")["status"] == "completed"
    assert runner.runs[0].env.get("SIDECAR_TEST_API_KEY") == SECRET
    status, archive = call(sidecar, "GET", "/jobs/agent-1/artifacts")
    assert status == 200
    out = tmp_path / "client-trial"
    extract_tar(archive, out)
    result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    assert result["config"]["job_id"] == "job-1"
    assert result["config"]["task"]["path"] == str(task)
    assert result["config"]["agent"]["name"] is None
    assert (
        result["config"]["agent"]["import_path"] == "examples.smoke_experiment.agents.smoke_case.smoke_agent:SmokeAgent"
    )
    assert "env" not in result["config"]["agent"]
    assert "kwargs" not in result["config"]["agent"]
    assert result["verifier_environment_mode"] == "shared"
    assert result["started_at"] == "2026-01-01T00:00:00"
    assert result["finished_at"] == "2026-01-01T00:01:00"
    assert result["agent_info"] == {"name": None, "version": "1"}
    assert result["step_results"] == []
    assert result["verifier_result"] == {"rewards": {"reward": 1.0}}
    assert result["exception_info"] is None and result["id"] == "uuid-agent-1"
    for path in out.rglob("*"):
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            assert SECRET not in text and "SIDECAR_TEST_API_KEY" not in text, path
    config_agent = json.loads((out / "config.json").read_text(encoding="utf-8"))["agent"]
    assert "env" not in config_agent and "kwargs" not in config_agent


class BinaryArtifactHarbor(FakeHarbor):
    """Writes non-UTF-8 and NUL-byte artifact files containing a secret and a host path."""

    def __call__(self, run: HarborRun) -> int:
        exit_code = super().__call__(run)
        trial = run.output_dir / run.name
        (trial / "latin1.log").write_bytes(b"OPENAI_API_KEY=" + SECRET.encode() + b"\ncaf\xe9")
        (trial / "binary.dat").write_bytes(b"key=" + SECRET.encode() + b"\x00" + str(run.task_dir).encode())
        return exit_code


def test_scrub_artifacts_redacts_secrets_and_paths_in_non_utf8_and_nul_files(
    make_sidecar, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SIDECAR_TEST_API_KEY", SECRET)
    _agent, config = smoke_agent()
    config = config.model_copy(update={"env": {"API_KEY": "${SIDECAR_TEST_API_KEY}"}})
    sidecar = make_sidecar(BinaryArtifactHarbor(), agent_config=config)
    task = make_task(tmp_path)
    assert submit(sidecar, task, "bin-1", agent="smoke-agent")[0] == 202
    assert wait_finished(sidecar, "bin-1")["status"] == "completed"
    status, archive = call(sidecar, "GET", "/jobs/bin-1/artifacts")
    assert status == 200
    out = tmp_path / "client-bin"
    extract_tar(archive, out)
    assert (out / "latin1.log").read_bytes() == b"OPENAI_API_KEY=[REDACTED]\ncaf\xe9"
    assert (out / "binary.dat").read_bytes() == b"key=[REDACTED]\x00" + str(task).encode()


def test_harbor_runs_without_unrelated_host_secrets(make_sidecar, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("UNRELATED_HOST_SECRET", SECRET)
    runner = FakeHarbor()
    sidecar = make_sidecar(runner)
    submit(sidecar, make_task(tmp_path), "env-check")
    wait_finished(sidecar, "env-check")
    env = runner.runs[0].env
    assert "UNRELATED_HOST_SECRET" not in env
    assert str(GEN_LAB_ROOT) in env["PYTHONPATH"].split(":")


def test_each_allowed_agent_gets_its_own_harbor_agent_config(make_sidecar, tmp_path: Path) -> None:
    runner = FakeHarbor()
    sidecar = make_sidecar(runner)
    task = make_task(tmp_path)
    for name, agent in (("o", "oracle"), ("n", "nop"), ("s", SCRIPT_CONTROL_IMPORT_PATH), ("a", "smoke-agent")):
        assert submit_bundle(sidecar, task, name, agent, control_script_for(agent))[0] == 202
        wait_finished(sidecar, name)
    oracle, nop, script, own = (run.agent_config for run in runner.runs)
    assert (oracle.name, oracle.import_path, oracle.kwargs) == ("oracle", None, {})
    assert (nop.name, nop.import_path) == ("nop", None)
    assert script.name is None and script.import_path == SCRIPT_CONTROL_IMPORT_PATH
    assert set(script.kwargs) == {"script_path"}
    assert Path(script.kwargs["script_path"]).name == "incorrect.sh"
    assert own == smoke_agent()[1]

    run = runner.runs[0]
    trial = build_trial_config(run)
    assert (trial.trial_name, trial.trials_dir, trial.task.path) == (run.name, run.output_dir, run.task_dir)
    assert trial.agent == run.agent_config
    job = build_job_config(run)
    assert (job.job_name, job.jobs_dir, job.n_attempts, job.n_concurrent_trials) == (run.name, run.output_dir, 1, 1)
    assert [t.path for t in job.tasks] == [run.task_dir] and job.agents == [run.agent_config]


class FailingWithLogHarbor(FakeHarbor):
    """Exits 3 and leaves a harbor.log that names a secret and the job's host work directory."""

    def __init__(self) -> None:
        super().__init__(exit_code=3)
        self.workdir: Path | None = None

    def __call__(self, run: HarborRun) -> int:
        exit_code = super().__call__(run)
        self.workdir = run.output_dir.parent
        (self.workdir / "harbor.log").write_text(f"agent key {SECRET} at {self.workdir}\n", encoding="utf-8")
        return exit_code


def test_the_error_from_a_failed_run_is_scrubbed_like_the_artifacts(
    make_sidecar, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SIDECAR_TEST_API_KEY", SECRET)
    _agent, config = smoke_agent()
    config = config.model_copy(update={"env": {"API_KEY": "${SIDECAR_TEST_API_KEY}"}})
    runner = FailingWithLogHarbor()
    sidecar = make_sidecar(runner, agent_config=config)
    assert submit(sidecar, make_task(tmp_path), "fails", agent="smoke-agent")[0] == 202
    state = wait_finished(sidecar, "fails")
    assert state["status"] == "failed" and state["error"].startswith("Harbor exited 3: agent key")
    assert SECRET not in state["error"] and str(runner.workdir) not in state["error"]
    assert "[REDACTED]" in state["error"] and "/tmp/sidecar-job" in state["error"]


def test_a_failed_harbor_run_reports_failure_and_keeps_artifacts(make_sidecar, tmp_path: Path) -> None:
    sidecar = make_sidecar(FakeHarbor(exit_code=3))
    submit(sidecar, make_task(tmp_path), "fails")
    state = wait_finished(sidecar, "fails")
    assert state["status"] == "failed" and state["exit_code"] == 3 and "Harbor exited 3" in state["error"]
    assert call(sidecar, "GET", "/jobs/fails/artifacts")[0] == 200


class RaisingHarbor(FakeHarbor):
    def __call__(self, run: HarborRun) -> int:
        raise RuntimeError("runner broke")


class NoResultHarbor(FakeHarbor):
    """Exits 0 but leaves no result.json, as a Harbor run that stops early would."""

    def __call__(self, run: HarborRun) -> int:
        exit_code = super().__call__(run)
        (run.output_dir / run.name / "result.json").unlink()
        return exit_code


@pytest.mark.parametrize(
    ("runner_class", "exit_code", "error"),
    [
        (RaisingHarbor, None, "Harbor runner failed: RuntimeError: runner broke"),
        (NoResultHarbor, 0, "Harbor wrote no result.json"),
    ],
)
def test_a_runner_that_raises_or_writes_no_result_fails_its_job(
    make_sidecar, tmp_path: Path, runner_class: type[FakeHarbor], exit_code: int | None, error: str
) -> None:
    sidecar = make_sidecar(runner_class())
    assert submit(sidecar, make_task(tmp_path), "broken")[0] == 202
    state = wait_finished(sidecar, "broken")
    assert state["status"] == "failed" and state["exit_code"] == exit_code and state["error"] == error
    assert call(sidecar, "GET", "/jobs/broken/artifacts")[0] == 200


class MalformedResultHarbor(FakeHarbor):
    """Rewrites the `config` of the result for the job named `bad`, as a broken Harbor run might."""

    def __init__(self, config: object) -> None:
        super().__init__()
        self.config = config

    def __call__(self, run: HarborRun) -> int:
        exit_code = super().__call__(run)
        if run.name == "bad":
            path = run.output_dir / run.name / "result.json"
            result = json.loads(path.read_text(encoding="utf-8"))
            result["config"] = self.config
            path.write_text(json.dumps(result), encoding="utf-8")
        return exit_code


@pytest.mark.parametrize("config", ["not-a-mapping", {"agent": "not-a-mapping"}])
def test_a_malformed_result_fails_its_job_and_the_worker_keeps_running(make_sidecar, tmp_path: Path, config) -> None:
    sidecar = make_sidecar(MalformedResultHarbor(config))
    task = make_task(tmp_path)
    assert submit(sidecar, task, "bad")[0] == 202
    state = wait_finished(sidecar, "bad")
    assert state["status"] == "failed" and "result.json" in state["error"]
    assert call(sidecar, "GET", "/jobs/bad/artifacts")[0] == 404
    assert submit(sidecar, task, "good")[0] == 202
    assert wait_finished(sidecar, "good")["status"] == "completed"


class CancellableHarbor(FakeHarbor):
    """A blocking run that returns as soon as the sidecar cancels it."""

    def __init__(self) -> None:
        super().__init__(block=True)

    def cancel(self) -> None:
        self.release.set()


def test_stop_fails_the_queued_jobs_instead_of_running_them(make_sidecar, tmp_path: Path) -> None:
    runner = CancellableHarbor()
    sidecar = make_sidecar(runner)
    task = make_task(tmp_path)
    for name in ("first", "second", "third"):
        assert submit(sidecar, task, name)[0] == 202
    assert runner.started.wait(5)
    sidecar.stop(timeout=5)
    assert [run.name for run in runner.runs] == ["first"]
    for name in ("second", "third"):
        state = sidecar.job(name)
        assert state is not None and state["status"] == "failed"
        assert "stopped before the job ran" in state["error"]


def test_cancel_kills_a_harbor_child_that_ignores_sigint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sidecar_module, "CANCEL_GRACE_SECONDS", 0.2)
    code = (
        "import signal, time; signal.signal(signal.SIGINT, signal.SIG_IGN); print('ready', flush=True); time.sleep(60)"
    )
    child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, start_new_session=True)
    try:
        assert child.stdout is not None and child.stdout.readline() == b"ready\n"
        runner = HarborCliRunner()
        runner._process = child
        runner.cancel()
        assert child.wait(timeout=5) == -signal.SIGKILL
    finally:
        child.kill()


def test_cancel_sends_sigint_so_asyncio_child_runs_finally_cleanup(tmp_path: Path) -> None:
    marker = tmp_path / "cleaned.txt"
    code = (
        "import asyncio, pathlib, sys\n"
        "async def main():\n"
        "    try:\n"
        "        print('ready', flush=True)\n"
        "        await asyncio.sleep(60)\n"
        "    finally:\n"
        f"        pathlib.Path({str(marker)!r}).write_text('cleaned', encoding='utf-8')\n"
        "try:\n"
        "    asyncio.run(main())\n"
        "except KeyboardInterrupt:\n"
        "    sys.exit(130)\n"
    )
    child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, start_new_session=True)
    try:
        assert child.stdout is not None and child.stdout.readline() == b"ready\n"
        runner = HarborCliRunner()
        runner._process = child
        runner.cancel()
        assert child.wait(timeout=5) == 130
        assert marker.read_text(encoding="utf-8") == "cleaned"
    finally:
        child.kill()


def test_a_run_cancelled_before_harbor_starts_does_not_launch_it(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    run = HarborRun(
        name="never",
        kind="trial",
        task_dir=make_task(tmp_path),
        output_dir=work / "out",
        agent_config=smoke_agent()[1],
        env={},
    )
    runner = HarborCliRunner()
    runner.cancel()
    with pytest.raises(RuntimeError, match="stopped before Harbor started"):
        runner(run)
    assert runner._process is None


def test_sidecar_refuses_a_harbor_version_other_than_0_24_0(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sidecar_module, "installed_harbor_version", lambda: "0.25.0")
    agent, config = smoke_agent()
    with pytest.raises(RuntimeError, match="requires Harbor 0.24.0"):
        HarborSidecar(agent, config, host="127.0.0.1")


def test_default_bind_host_is_loopback_on_macos_and_the_bridge_gateway_on_linux(tmp_path: Path) -> None:
    assert default_bind_host("Darwin") == "127.0.0.1"
    docker = tmp_path / "docker"
    docker.write_text("#!/bin/sh\necho '172.17.0.1 '\n", encoding="utf-8")
    docker.chmod(0o755)
    assert default_bind_host("Linux", docker=str(docker)) == "172.17.0.1"


class FakeEnvironment:
    """Stands in for the trial container: records uploads and runs commands against a fake filesystem."""

    def __init__(self, return_code: int = 0) -> None:
        self.files: dict[str, bytes] = {}
        self.commands: list[str] = []
        self.return_code = return_code

    async def upload_file(self, source_path: Path | str, target_path: str) -> None:
        self.files[target_path] = Path(source_path).read_bytes()

    async def exec(self, command: str, cwd=None, env=None, timeout_sec=None, user=None) -> ExecResult:
        self.commands.append(command)
        if command.startswith("bash "):
            return ExecResult(stdout="wrote wrong\n", stderr="", return_code=self.return_code)
        return ExecResult(stdout="", stderr="", return_code=0)


def test_script_control_runs_the_script_in_the_trial_container(tmp_path: Path) -> None:
    script = tmp_path / "incorrect.sh"
    script.write_bytes(CONTROL_SCRIPT)
    logs = tmp_path / "logs"
    agent = ScriptControl(logs_dir=logs, script_path=str(script))
    assert agent.name() == "script-control"
    environment = FakeEnvironment()
    asyncio.run(agent.run("instruction", cast(BaseEnvironment, environment), AgentContext()))
    assert environment.files == {"/tmp/incorrect.sh": CONTROL_SCRIPT}
    assert environment.commands == ["chmod +x /tmp/incorrect.sh", "bash /tmp/incorrect.sh 2>&1"]
    assert (logs / LOG_NAME).read_text(encoding="utf-8").endswith("exit_code=0\n")

    failing = cast(BaseEnvironment, FakeEnvironment(return_code=1))
    with pytest.raises(RuntimeError, match="exited 1"):
        asyncio.run(agent.run("instruction", failing, AgentContext()))


def test_script_control_requires_a_nonempty_regular_script(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="script_path"):
        ScriptControl(logs_dir=tmp_path / "logs")
    empty = tmp_path / "empty.sh"
    empty.write_bytes(b"")
    with pytest.raises(ValueError, match="nonempty"):
        ScriptControl(logs_dir=tmp_path / "logs", script_path=str(empty))
    with pytest.raises(ValueError, match="nonempty"):
        ScriptControl(logs_dir=tmp_path / "logs", script_path=str(tmp_path / "absent.sh"))


def test_script_control_jobs_must_carry_a_nonempty_control_script_member(make_sidecar, tmp_path: Path) -> None:
    runner = FakeHarbor()
    sidecar = make_sidecar(runner)
    task = make_task(tmp_path)
    status, body = submit_bundle(sidecar, task, "missing-script", SCRIPT_CONTROL_IMPORT_PATH)
    assert status == 400 and "needs a nonempty" in body["error"], body
    status, body = submit_bundle(sidecar, task, "empty-script", SCRIPT_CONTROL_IMPORT_PATH, b"")
    assert status == 400 and "needs a nonempty" in body["error"], body
    status, body = submit_bundle(sidecar, task, "oracle-script", "oracle", CONTROL_SCRIPT)
    assert status == 400 and "only for" in body["error"], body
    status, raw = call(
        sidecar,
        "POST",
        "/jobs",
        body=pack_tree(task, task.name),
        metadata=metadata_for(task, "json-field", SCRIPT_CONTROL_IMPORT_PATH, control_script="YWJj"),
    )
    assert status == 400 and "control_script" in json.loads(raw)["error"]

    # Reject non-regular and duplicate .control_script tar members.
    base_tar = pack_tree(task, task.name)
    for name, extra_members, match in (
        ("dir-script", [(tarfile.DIRTYPE, b"")], "regular file"),
        ("dup-script", [(tarfile.REGTYPE, CONTROL_SCRIPT), (tarfile.REGTYPE, CONTROL_SCRIPT)], "duplicate"),
    ):
        buf = io.BytesIO()
        with (
            tarfile.open(fileobj=io.BytesIO(base_tar), mode="r:") as src,
            tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as dst,
        ):
            for member in src:
                dst.addfile(member, src.extractfile(member) if member.isreg() else None)
            for kind, payload in extra_members:
                info = tarfile.TarInfo(CONTROL_SCRIPT_MEMBER)
                info.type = kind
                info.size = len(payload)
                dst.addfile(info, io.BytesIO(payload) if kind == tarfile.REGTYPE else None)
        status, raw = call(
            sidecar,
            "POST",
            "/jobs",
            body=buf.getvalue(),
            metadata=metadata_for(task, name, SCRIPT_CONTROL_IMPORT_PATH),
        )
        assert status == 400 and match in json.loads(raw)["error"]
    assert runner.runs == []


def test_large_control_script_succeeds_over_http_and_covers_idempotency(make_sidecar, tmp_path: Path) -> None:
    runner = FakeHarbor()
    sidecar = make_sidecar(runner)
    task = make_task(tmp_path)
    large_script = b"#!/bin/sh\n" + b"#" * 70_000 + b"\n"
    status, accepted = submit_bundle(sidecar, task, "big-script", SCRIPT_CONTROL_IMPORT_PATH, large_script)
    assert status == 202, accepted
    assert wait_finished(sidecar, "big-script")["status"] == "completed"
    assert Path(runner.runs[0].agent_config.kwargs["script_path"]).read_bytes() == large_script
    # Idempotent resubmission with same script returns 200; changed script conflicts with 409.
    assert submit_bundle(sidecar, task, "big-script", SCRIPT_CONTROL_IMPORT_PATH, large_script)[0] == 200
    assert submit_bundle(sidecar, task, "big-script", SCRIPT_CONTROL_IMPORT_PATH, large_script + b"x")[0] == 409
    assert len(runner.runs) == 1


def test_corrupt_bundle_tar_returns_http_400(make_sidecar, tmp_path: Path) -> None:
    sidecar = make_sidecar(FakeHarbor())
    task = make_task(tmp_path)
    status, raw = call(
        sidecar,
        "POST",
        "/jobs",
        body=b"not a tar" * 100,
        metadata=metadata_for(task, "corrupt"),
    )
    assert status == 400 and "invalid task bundle" in json.loads(raw)["error"]

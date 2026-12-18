# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import importlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills/eval-author/scripts"
ENV_SCRIPTS = ROOT / "skills/eval-author-environment/scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import check_harbor_tasks  # noqa: E402
from eval_author_shared.verifier_lint import lint_harbor_task  # noqa: E402


def _make_task(
    task_dir: Path,
    *,
    toml: str = 'schema_version = "1.1"\n[metadata]\nname = "demo"\n',
    instruction: str | None = "Do the thing.\n",
    test_sh: str | None = "#!/usr/bin/env bash\nexit 0\n",
) -> Path:
    task_dir.mkdir(parents=True, exist_ok=True)
    (task_dir / "task.toml").write_text(toml, encoding="utf-8")
    if instruction is not None:
        (task_dir / "instruction.md").write_text(instruction, encoding="utf-8")
    if test_sh is not None:
        (task_dir / "tests").mkdir(exist_ok=True)
        (task_dir / "tests" / "test.sh").write_text(test_sh, encoding="utf-8")
    return task_dir


def test_lint_harbor_task_passes_for_valid_task(tmp_path: Path) -> None:
    task_dir = _make_task(tmp_path / "valid-task")
    issues, advisories = lint_harbor_task(task_dir, require_harbor=True)
    assert issues == []
    assert advisories == []


def test_lint_harbor_task_rejects_unknown_toml_key_and_bad_package_name(tmp_path: Path) -> None:
    extra_dir = _make_task(
        tmp_path / "extra-key",
        toml='schema_version = "1.1"\nunknown_top_level = true\n',
    )
    issues, _ = lint_harbor_task(extra_dir, require_harbor=True)
    assert any(issue["code"] == "harbor_task_schema" and "unknown_top_level" in issue["hint"] for issue in issues)

    bad_name_dir = _make_task(
        tmp_path / "bad-name",
        toml='[task]\nname = "missing-org-prefix"\n',
    )
    name_issues, _ = lint_harbor_task(bad_name_dir, require_harbor=True)
    assert any(issue["code"] == "harbor_task_schema" and "task.name" in issue["hint"] for issue in name_issues)


def test_lint_harbor_task_catches_missing_runtime_files_and_bad_trajectory(tmp_path: Path) -> None:
    missing_tests = _make_task(tmp_path / "missing-tests", test_sh=None)
    issues, _ = lint_harbor_task(missing_tests, require_harbor=True)
    assert any(issue["code"] == "harbor_task_error" for issue in issues)

    issues_disabled, _ = lint_harbor_task(missing_tests, disable_verification=True, require_harbor=True)
    assert issues_disabled == []

    bad_traj = _make_task(tmp_path / "bad-traj")
    (bad_traj / "trajectory.json").write_text(json.dumps({"not_atif": True}), encoding="utf-8")
    traj_issues, _ = lint_harbor_task(bad_traj, require_harbor=True)
    assert any(
        issue["code"] == "harbor_trajectory_schema" and issue["path"] == "trajectory.json" for issue in traj_issues
    )

    non_utf8 = _make_task(tmp_path / "non-utf8-traj")
    (non_utf8 / "trajectory.json").write_bytes(b"\xff\xfe")
    decode_issues, _ = lint_harbor_task(non_utf8, require_harbor=True)
    assert any(
        issue["code"] == "harbor_trajectory_schema" and issue["path"] == "trajectory.json" for issue in decode_issues
    )


def test_lint_harbor_task_confines_step_trajectory_paths(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "trajectory.json").write_text(json.dumps({"bad": True}), encoding="utf-8")

    task_dir = _make_task(
        tmp_path / "bad-steps",
        toml=(f'schema_version = "1.1"\n[[steps]]\nname = "{outside.as_posix()}"\n[[steps]]\nname = "../../outside"\n'),
    )
    issues, _ = lint_harbor_task(task_dir, require_harbor=True)
    assert not any(issue["code"] == "harbor_trajectory_schema" for issue in issues)


def test_lint_harbor_task_handles_missing_harbor_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    task_dir = _make_task(tmp_path / "no-harbor")
    real_import = importlib.import_module

    def fake_import(name: str, package: str | None = None):
        if name.startswith("harbor."):
            raise ImportError("harbor missing")
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", fake_import)

    issues, advisories = lint_harbor_task(task_dir, require_harbor=False)
    assert issues == []
    assert [item["code"] for item in advisories] == ["harbor_runtime_unavailable"]

    req_issues, req_advisories = lint_harbor_task(task_dir, require_harbor=True)
    assert [item["code"] for item in req_issues] == ["harbor_runtime_unavailable"]
    assert req_advisories == []


def test_harbor_lint_cli_and_discovery(tmp_path: Path) -> None:
    good = _make_task(tmp_path / "suite" / "good")
    bad = _make_task(tmp_path / "suite" / "bad", toml='schema_version = "1.1"\nbogus = 1\n')
    assert check_harbor_tasks.discover_harbor_tasks([tmp_path / "suite"]) == sorted([good.resolve(), bad.resolve()])

    for script in (ROOT / "tools/check_harbor_tasks.py", ENV_SCRIPTS / "harbor_lint.py"):
        ok_proc = subprocess.run(
            [sys.executable, str(script), str(good), "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert ok_proc.returncode == 0, ok_proc.stderr
        assert json.loads(ok_proc.stdout)["ok"] is True

        fail_proc = subprocess.run(
            [sys.executable, str(script), str(tmp_path / "suite"), "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert fail_proc.returncode == 1
        payload = json.loads(fail_proc.stdout)
        assert payload["ok"] is False
        assert payload["checked"] == 2
        assert payload["failed"] == 1


def test_lint_harbor_task_delegates_to_native_harbor_lint_when_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_dir = _make_task(tmp_path / "native-lint")
    real_import = importlib.import_module

    class FakeRule:
        INVALID_TASK_FILES = "invalid-task-files"
        SHARED_VERIFIER = "shared-verifier"

    class FakeLintConfig:
        @staticmethod
        def model_validate(data):
            class _Cfg:
                def apply(self, rules):
                    return set(rules)

            return _Cfg()

    class FakeFinding:
        def __init__(self, rule: str, path: str, message: str, line: int | None = None) -> None:
            self.rule = rule
            self.path = path
            self.message = message
            self.line = line

    class FakeLintModule:
        @staticmethod
        def lint_task(root: Path, *, selected_rules=None):
            return [FakeFinding("shared-verifier", str(root / "task.toml"), "Use separate verifier.", line=4)]

    class FakeBuiltinModule:
        DEFAULT_RULES = {FakeRule.INVALID_TASK_FILES, FakeRule.SHARED_VERIFIER}

    class FakeModelsModule:
        # Matches Harbor 0.28/0.29 layout where DEFAULT_RULES lives in harbor.lint.builtin, not models.
        LintRule = FakeRule
        LintConfig = FakeLintConfig

    def fake_import(name: str, package: str | None = None):
        if name == "harbor.lint":
            return FakeLintModule
        if name == "harbor.lint.builtin":
            return FakeBuiltinModule
        if name == "harbor.lint.models":
            return FakeModelsModule
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", fake_import)
    issues, advisories = lint_harbor_task(task_dir, require_harbor=True)
    assert advisories == []
    assert issues == [
        {
            "code": "harbor_lint:shared-verifier",
            "path": "task.toml",
            "hint": "Use separate verifier. (line 4)",
        }
    ]


def test_repo_harbor_tasks_pass_check_and_explicit_paths() -> None:
    checked, failures = check_harbor_tasks.check(ROOT)
    assert checked >= 14
    assert failures == []

    explicit = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools/check_harbor_tasks.py"),
            str(ROOT / "skills/eval-author-audit/examples/report-sources/tasks/source-answer"),
            str(ROOT / "skills/eval-author-trace-environment/examples/workplace/task"),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert explicit.returncode == 0, explicit.stderr
    payload = json.loads(explicit.stdout)
    assert payload["ok"] is True
    assert payload["checked"] == 2

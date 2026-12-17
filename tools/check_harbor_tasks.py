#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Lint all Harbor task directories in this repository."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/eval-author/scripts"))
from eval_author_shared.verifier_lint import discover_harbor_tasks, lint_harbor_task  # noqa: E402

# Audit example intentionally omits tests/test.sh and environment/ to demonstrate partial artifact access.
_PARTIAL_TASK_FIXTURES = frozenset(
    {
        "skills/eval-author-audit/examples/report-sources/tasks/source-answer",
    }
)

# Template rendered by its sibling build.py (@NETWORK_MODE@ / @WORKPLACE_URL@ placeholders).
_WORKPLACE_TEMPLATE = "skills/eval-author-trace-environment/examples/workplace/task"


def _lint_workplace_template(root: Path) -> list[str]:
    build_path = root / _WORKPLACE_TEMPLATE / "build.py"
    spec = importlib.util.spec_from_file_location("_workplace_task_build", build_path)
    if spec is None or spec.loader is None:
        return [f"{_WORKPLACE_TEMPLATE}: unable to load build.py"]
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    failures: list[str] = []
    for network_mode in ("no-network", "public"):
        with tempfile.TemporaryDirectory(prefix=f"workplace-lint-{network_mode}-") as tmp:
            rendered = module.build(Path(tmp) / "task", control="reference", network_mode=network_mode)
            issues, _ = lint_harbor_task(rendered, require_harbor=True)
            for issue in issues:
                failures.append(
                    f"{_WORKPLACE_TEMPLATE} (rendered {network_mode}) [{issue['code']}] "
                    f"{issue['path']}: {issue['hint']}"
                )
    return failures


def check(root: Path = ROOT) -> tuple[int, list[str]]:
    task_dirs = discover_harbor_tasks([root])
    if not task_dirs:
        return 0, ["No Harbor tasks (task.toml) discovered in repository."]
    failures: list[str] = []
    checked = 0
    for task_dir in task_dirs:
        rel = task_dir.relative_to(root).as_posix()
        checked += 1
        if rel == _WORKPLACE_TEMPLATE:
            failures.extend(_lint_workplace_template(root))
            continue
        disable_verification = rel in _PARTIAL_TASK_FIXTURES
        issues, _ = lint_harbor_task(
            task_dir,
            disable_verification=disable_verification,
            require_harbor=True,
        )
        for issue in issues:
            failures.append(f"{rel} [{issue['code']}] {issue['path']}: {issue['hint']}")
    return checked, failures


def main() -> int:
    checked, failures = check()
    if failures:
        for line in failures:
            print(f"FAIL: {line}", file=sys.stderr)
        print(f"Harbor task lint failed ({len(failures)} issue(s) across {checked} task(s)).", file=sys.stderr)
        return 1
    print(f"Harbor task lint passed ({checked} task(s) checked).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

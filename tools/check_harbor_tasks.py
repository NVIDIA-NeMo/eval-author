#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Lint Harbor task directories (repo-wide by default, or explicit paths)."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/eval-author/scripts"))
from eval_author_shared.verifier_lint import lint_harbor_task  # noqa: E402

_SKIP_DIRS = frozenset({".git", ".venv", "__pycache__", "node_modules", ".pytest_cache", ".ruff_cache"})

# Audit example intentionally omits tests/test.sh and environment/ to demonstrate partial artifact access.
_PARTIAL_TASK_FIXTURES = frozenset(
    {
        "skills/eval-author-audit/examples/report-sources/tasks/source-answer",
    }
)

# Template rendered by its sibling build.py (@NETWORK_MODE@ / @WORKPLACE_URL@ placeholders).
_WORKPLACE_TEMPLATE = "skills/eval-author-trace-environment/examples/workplace/task"


def discover_harbor_tasks(paths: Iterable[Path]) -> list[Path]:
    """Find Harbor task directories under each path without following symlinks."""
    discovered: set[Path] = set()
    for raw in paths:
        target = raw.resolve()
        if target.is_file() and target.name == "task.toml":
            discovered.add(target.parent)
            continue
        if not target.is_dir():
            continue
        if (target / "task.toml").is_file() and not (target / "task.toml").is_symlink():
            discovered.add(target)
            continue
        for current, dirs, files in os.walk(target, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
            if "task.toml" in files:
                discovered.add(Path(current))
    return sorted(discovered)


def _discover_repo_tasks(root: Path) -> list[Path]:
    """Discover non-ignored task.toml files via git ls-files when inside a git checkout."""
    proc = subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
            "--",
            "task.toml",
            "**/task.toml",
        ],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        return discover_harbor_tasks([root])
    resolved_root = root.resolve()
    dirs: set[Path] = set()
    for raw in proc.stdout.split(b"\0"):
        if not raw:
            continue
        path = (resolved_root / raw.decode("utf-8")).resolve()
        if path.is_file() and not path.is_symlink():
            dirs.add(path.parent)
    return sorted(dirs)


def _lint_workplace_template(root: Path) -> list[dict[str, str]]:
    build_path = root / _WORKPLACE_TEMPLATE / "build.py"
    spec = importlib.util.spec_from_file_location("_workplace_task_build", build_path)
    if spec is None or spec.loader is None:
        return [
            {"code": "harbor_task_error", "path": "build.py", "hint": f"{_WORKPLACE_TEMPLATE}: unable to load build.py"}
        ]
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    issues: list[dict[str, str]] = []
    for network_mode in ("no-network", "public"):
        with tempfile.TemporaryDirectory(prefix=f"workplace-lint-{network_mode}-") as tmp:
            rendered = module.build(Path(tmp) / "task", control="reference", network_mode=network_mode)
            mode_issues, _ = lint_harbor_task(rendered, require_harbor=True)
            for issue in mode_issues:
                issues.append(
                    {
                        "code": issue["code"],
                        "path": f"(rendered {network_mode}) {issue['path']}",
                        "hint": issue["hint"],
                    }
                )
    return issues


def _lint_one(
    task_dir: Path,
    *,
    root: Path = ROOT,
    disable_verification: bool = False,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Lint one task directory, applying repo fixture/template handling uniformly."""
    resolved_root = root.resolve()
    resolved_task = task_dir.resolve()
    rel = resolved_task.relative_to(resolved_root).as_posix() if resolved_task.is_relative_to(resolved_root) else None
    if rel == _WORKPLACE_TEMPLATE:
        return _lint_workplace_template(resolved_root), []
    effective_disable = disable_verification or (rel in _PARTIAL_TASK_FIXTURES)
    return lint_harbor_task(resolved_task, disable_verification=effective_disable, require_harbor=True)


def check(root: Path = ROOT) -> tuple[int, list[str]]:
    task_dirs = _discover_repo_tasks(root)
    if not task_dirs:
        return 0, ["No Harbor tasks (task.toml) discovered in repository."]
    resolved_root = root.resolve()
    failures: list[str] = []
    checked = 0
    for task_dir in task_dirs:
        rel = task_dir.relative_to(resolved_root).as_posix()
        checked += 1
        issues, _ = _lint_one(task_dir, root=resolved_root)
        for issue in issues:
            failures.append(f"{rel} [{issue['code']}] {issue['path']}: {issue['hint']}")
    return checked, failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Static Harbor task linter: delegates to harbor.lint.lint_task when installed, "
            "or falls back to strict TaskConfig + Task checks on Harbor 0.24.0, plus ATIF trajectory checks."
        )
    )
    parser.add_argument("paths", nargs="*", type=Path, help="Optional task directories or parent paths to lint.")
    parser.add_argument("--disable-verification", action="store_true", help="Skip host-side test-script checks.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output (for explicit paths).")
    args = parser.parse_args(argv)
    if not args.paths:
        checked, failures = check()
        if failures:
            for line in failures:
                print(f"FAIL: {line}", file=sys.stderr)
            print(f"Harbor task lint failed ({len(failures)} issue(s) across {checked} task(s)).", file=sys.stderr)
            return 1
        print(f"Harbor task lint passed ({checked} task(s) checked).")
        return 0

    missing = [str(path) for path in args.paths if not path.exists()]
    if missing:
        msg = f"Path not found: {', '.join(missing)}"
        print(
            json.dumps({"ok": False, "error": msg}, sort_keys=True) if args.as_json else msg,
            file=sys.stdout if args.as_json else sys.stderr,
        )
        return 2
    task_dirs = discover_harbor_tasks(args.paths)
    if not task_dirs:
        msg = "No Harbor tasks (task.toml) found under the supplied path(s)."
        print(
            json.dumps({"ok": False, "error": msg}, sort_keys=True) if args.as_json else msg,
            file=sys.stdout if args.as_json else sys.stderr,
        )
        return 1
    results: list[dict[str, Any]] = []
    failed = 0
    for task_dir in task_dirs:
        issues, advisories = _lint_one(task_dir, disable_verification=args.disable_verification)
        ok = not issues
        failed += 0 if ok else 1
        results.append({"task_dir": str(task_dir), "ok": ok, "issues": issues, "advisories": advisories})
    report = {"ok": failed == 0, "checked": len(results), "failed": failed, "results": results}
    if args.as_json:
        print(json.dumps(report, sort_keys=True))
    else:
        for entry in results:
            print(f"{'PASS' if entry['ok'] else 'FAIL'} {entry['task_dir']}")
            for issue in entry["issues"]:
                print(f"  [{issue['code']}] {issue['path']}: {issue['hint']}")
            for advisory in entry["advisories"]:
                print(f"  (advisory:{advisory['code']}) {advisory['path']}: {advisory['hint']}")
        print(f"Checked {report['checked']} Harbor task(s); {report['failed']} failed.")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

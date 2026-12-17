#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Static Harbor task linter: delegates to ``harbor.lint.lint_task`` when available,
falling back to strict ``TaskConfig`` + ``Task`` validation on Harbor 0.24.0, plus ATIF
``trajectory.json`` validation.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
import tomllib
from collections.abc import Iterable
from pathlib import Path
from typing import Any

_SKIP_DIRS = frozenset({".git", ".venv", "__pycache__", "node_modules", ".pytest_cache", ".ruff_cache"})


def lint_harbor_task(
    task_dir: Path,
    *,
    disable_verification: bool = False,
    require_harbor: bool = False,
    path_prefix: str = "",
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Lint a Harbor task directory, using ``harbor.lint`` when installed or 0.24.0 fallback."""
    issues: list[dict[str, str]] = []
    advisories: list[dict[str, str]] = []
    prefix = path_prefix.rstrip("/")

    def label(rel: str) -> str:
        return f"{prefix}/{rel}" if prefix and rel else (prefix or rel or ".")

    if task_dir.is_symlink() or not task_dir.is_dir():
        issues.append(
            {
                "code": "harbor_task_error",
                "path": label(""),
                "hint": f"Task path is not a regular directory: {task_dir}",
            }
        )
        return issues, advisories

    toml_path = task_dir / "task.toml"
    toml_label = label("task.toml")
    if toml_path.is_symlink() or not toml_path.is_file():
        issues.append(
            {
                "code": "harbor_task_error",
                "path": toml_label,
                "hint": "Missing regular task.toml file in Harbor task directory.",
            }
        )
        return issues, advisories

    try:
        config_data = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        issues.append(
            {"code": "harbor_task_schema", "path": toml_label, "hint": f"task.toml must be valid UTF-8 TOML: {error}"}
        )
        return issues, advisories

    try:
        task_config_model = importlib.import_module("harbor.models.task.config").TaskConfig
        task_model = importlib.import_module("harbor.models.task.task").Task
        trajectory_validator_cls = importlib.import_module("harbor.utils.trajectory_validator").TrajectoryValidator
    except ImportError as error:
        finding = {
            "code": "harbor_runtime_unavailable",
            "path": toml_label,
            "hint": f"Harbor Python package is not installed in this environment ({error}); "
            "run with the Harbor Python environment to enforce Harbor schema validation.",
        }
        (issues if require_harbor else advisories).append(finding)
        return issues, advisories

    native_lint = None
    try:
        native_lint = importlib.import_module("harbor.lint")
        lint_models = importlib.import_module("harbor.lint.models")
    except ImportError:
        lint_models = None

    if native_lint is not None and lint_models is not None:
        selected = set(lint_models.DEFAULT_RULES)
        if disable_verification:
            selected.discard(lint_models.LintRule.INVALID_TASK_FILES)
        try:
            task_lint_cfg = config_data.get("metadata", {}).get("harbor", {}).get("lint", {})
            if isinstance(task_lint_cfg, dict) and task_lint_cfg:
                selected = lint_models.LintConfig.model_validate(task_lint_cfg).apply(selected)
        except Exception as error:
            issues.append(
                {
                    "code": "harbor_task_schema",
                    "path": toml_label,
                    "hint": f"Invalid metadata.harbor.lint config: {error}",
                }
            )
        resolved = task_dir.resolve()
        for finding in native_lint.lint_task(resolved, selected_rules=selected):
            finding_path = Path(finding.path)
            rel = (
                finding_path.relative_to(resolved).as_posix() if finding_path.is_relative_to(resolved) else finding.path
            )
            loc = f" (line {finding.line})" if finding.line else ""
            issues.append(
                {"code": f"harbor_lint:{finding.rule}", "path": label(rel), "hint": f"{finding.message}{loc}"}
            )
    else:
        schema_ok = True
        try:
            task_config_model.model_validate(config_data, extra="forbid")
        except Exception as error:
            schema_ok = False
            errors_fn = getattr(error, "errors", None)
            raw_errors = errors_fn(include_url=False, include_input=False) if callable(errors_fn) else None
            details = (
                [
                    f"{'.'.join(str(p) for p in item.get('loc', ())) or 'task.toml'}: {item.get('msg', 'validation error')}"
                    if isinstance(item, dict)
                    else str(item)
                    for item in raw_errors
                ]
                if isinstance(raw_errors, list) and raw_errors
                else [str(error)]
            )
            for detail in details:
                issues.append(
                    {
                        "code": "harbor_task_schema",
                        "path": toml_label,
                        "hint": f"Harbor TaskConfig validation failed: {detail}",
                    }
                )
        if schema_ok:
            try:
                task_model(task_dir, disable_verification=disable_verification)
            except Exception as error:
                issues.append(
                    {"code": "harbor_task_error", "path": label(""), "hint": f"Harbor Task validation failed: {error}"}
                )

    traj_candidates = [task_dir / "trajectory.json"]
    steps = config_data.get("steps")
    if isinstance(steps, list):
        for step in steps:
            if isinstance(step, dict) and isinstance(step.get("name"), str) and step["name"]:
                traj_candidates.append(task_dir / "steps" / step["name"] / "trajectory.json")
    for traj_path in traj_candidates:
        if not (traj_path.exists() or traj_path.is_symlink()):
            continue
        traj_label = label(traj_path.relative_to(task_dir).as_posix())
        if traj_path.is_symlink() or not traj_path.is_file():
            issues.append(
                {
                    "code": "harbor_trajectory_schema",
                    "path": traj_label,
                    "hint": "trajectory.json must be a regular file, not a symlink or directory.",
                }
            )
            continue
        validator = trajectory_validator_cls()
        if not validator.validate(traj_path):
            for detail in validator.errors:
                issues.append(
                    {
                        "code": "harbor_trajectory_schema",
                        "path": traj_label,
                        "hint": f"ATIF trajectory validation failed: {detail}",
                    }
                )

    return issues, advisories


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Static Harbor task linter: delegates to harbor.lint.lint_task when installed, "
            "or falls back to strict TaskConfig + Task checks on Harbor 0.24.0, plus ATIF trajectory checks."
        )
    )
    parser.add_argument("paths", nargs="+", type=Path, help="Task directory, task.toml file, or parent directory.")
    parser.add_argument("--disable-verification", action="store_true", help="Skip host-side test-script checks.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    args = parser.parse_args(argv)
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
        issues, advisories = lint_harbor_task(
            task_dir, disable_verification=args.disable_verification, require_harbor=True
        )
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

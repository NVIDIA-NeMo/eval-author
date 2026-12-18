#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Static Harbor task linter and bundled CLI for installed skills.

Delegates to ``harbor.lint.lint_task`` (reading ``DEFAULT_RULES`` from ``harbor.lint.builtin``)
when installed, falling back to strict ``TaskConfig`` + ``Task`` checks on Harbor 0.24.0,
plus ATIF ``trajectory.json`` validation.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
import tomllib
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
    found: list[tuple[str, str, str]] = []
    prefix = path_prefix.rstrip("/")
    root_label = prefix or "."
    toml_label = f"{prefix}/task.toml" if prefix else "task.toml"

    if task_dir.is_symlink() or not task_dir.is_dir():
        return [{"code": "harbor_task_error", "path": root_label, "hint": f"Not a directory: {task_dir}"}], []

    toml_path = task_dir / "task.toml"
    if toml_path.is_symlink() or not toml_path.is_file():
        return [{"code": "harbor_task_error", "path": toml_label, "hint": "Missing regular task.toml."}], []

    try:
        config_data = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        return [{"code": "harbor_task_schema", "path": toml_label, "hint": f"Invalid UTF-8 TOML: {error}"}], []

    try:
        task_config_model = importlib.import_module("harbor.models.task.config").TaskConfig
        task_model = importlib.import_module("harbor.models.task.task").Task
        trajectory_validator_cls = importlib.import_module("harbor.utils.trajectory_validator").TrajectoryValidator
    except ImportError as error:
        item = {
            "code": "harbor_runtime_unavailable",
            "path": toml_label,
            "hint": f"Harbor Python package is not installed ({error}); run with the Harbor Python environment.",
        }
        return ([item], []) if require_harbor else ([], [item])

    native_lint = lint_models = default_rules = None
    try:
        native_lint = importlib.import_module("harbor.lint")
        lint_models = importlib.import_module("harbor.lint.models")
        try:
            default_rules = importlib.import_module("harbor.lint.builtin").DEFAULT_RULES
        except (ImportError, AttributeError):
            default_rules = getattr(lint_models, "DEFAULT_RULES", None)
    except ImportError:
        lint_models = None

    resolved_root = task_dir.resolve()
    if native_lint is not None and lint_models is not None:
        selected = set(default_rules if default_rules is not None else lint_models.LintRule)
        if disable_verification:
            selected.discard(lint_models.LintRule.INVALID_TASK_FILES)
        try:
            meta = config_data.get("metadata")
            harbor_meta = meta.get("harbor") if isinstance(meta, dict) else None
            task_lint_cfg = harbor_meta.get("lint") if isinstance(harbor_meta, dict) else None
            if isinstance(task_lint_cfg, dict) and task_lint_cfg:
                selected = lint_models.LintConfig.model_validate(task_lint_cfg).apply(selected)
        except Exception as error:
            found.append(("harbor_task_schema", toml_label, f"Invalid metadata.harbor.lint config: {error}"))
        for finding in native_lint.lint_task(resolved_root, selected_rules=selected):
            fp = Path(finding.path)
            rel = fp.relative_to(resolved_root).as_posix() if fp.is_relative_to(resolved_root) else finding.path
            path_label = f"{prefix}/{rel}" if prefix and rel else (prefix or rel or ".")
            loc = f" (line {finding.line})" if finding.line else ""
            found.append((f"harbor_lint:{finding.rule}", path_label, f"{finding.message}{loc}"))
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
                    f"{'.'.join(str(p) for p in item.get('loc', ())) or 'task.toml'}: "
                    f"{item.get('msg', 'validation error')}"
                    if isinstance(item, dict)
                    else str(item)
                    for item in raw_errors
                ]
                if isinstance(raw_errors, list) and raw_errors
                else [str(error)]
            )
            for detail in details:
                found.append(("harbor_task_schema", toml_label, f"Harbor TaskConfig validation failed: {detail}"))
        if schema_ok:
            try:
                task_model(task_dir, disable_verification=disable_verification)
            except Exception as error:
                found.append(("harbor_task_error", root_label, f"Harbor Task validation failed: {error}"))

    traj_candidates = [task_dir / "trajectory.json"]
    steps = config_data.get("steps")
    for step in steps if isinstance(steps, list) else ():
        name = step.get("name") if isinstance(step, dict) else None
        if isinstance(name, str) and name and "/" not in name and "\\" not in name and name not in {".", ".."}:
            traj_candidates.append(task_dir / "steps" / name / "trajectory.json")
    for traj_path in traj_candidates:
        if not (traj_path.exists() or traj_path.is_symlink()) or not traj_path.is_relative_to(task_dir):
            continue
        rel = traj_path.relative_to(task_dir).as_posix()
        traj_label = f"{prefix}/{rel}" if prefix else rel
        if traj_path.is_symlink() or not traj_path.is_file() or not traj_path.resolve().is_relative_to(resolved_root):
            found.append(
                ("harbor_trajectory_schema", traj_label, "trajectory.json must be a regular file in task dir.")
            )
            continue
        validator = trajectory_validator_cls()
        try:
            valid = validator.validate(traj_path)
        except (OSError, UnicodeDecodeError) as error:
            found.append(("harbor_trajectory_schema", traj_label, f"ATIF trajectory could not be read: {error}"))
            continue
        if not valid:
            for detail in validator.errors:
                found.append(("harbor_trajectory_schema", traj_label, f"ATIF trajectory validation failed: {detail}"))

    return [{"code": code, "path": path, "hint": hint} for code, path, hint in found], []


def _discover(paths: list[Path]) -> list[Path]:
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
    task_dirs = _discover(args.paths)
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

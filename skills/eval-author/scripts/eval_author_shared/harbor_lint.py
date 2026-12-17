# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Deterministic static linting for Harbor task directories."""

from __future__ import annotations

import importlib
import os
import tomllib
from collections.abc import Iterable
from pathlib import Path
from typing import Any

_SKIP_DIRS = frozenset({".git", ".venv", "__pycache__", "node_modules", ".pytest_cache", ".ruff_cache"})


def _prefixed(prefix: str, relative: str) -> str:
    if not prefix:
        return relative
    return f"{prefix.rstrip('/')}/{relative}" if relative else prefix.rstrip("/")


def _format_pydantic_errors(error: Exception) -> list[str]:
    errors_fn = getattr(error, "errors", None)
    if not callable(errors_fn):
        return [str(error)]
    raw_errors = errors_fn(include_url=False, include_input=False)
    if not isinstance(raw_errors, list):
        return [str(error)]
    formatted: list[str] = []
    for item in raw_errors:
        if not isinstance(item, dict):
            formatted.append(str(item))
            continue
        loc = ".".join(str(part) for part in item.get("loc", ())) or "task.toml"
        msg = str(item.get("msg", "validation error"))
        formatted.append(f"{loc}: {msg}")
    return formatted or [str(error)]


def _trajectory_paths(task_dir: Path, config_data: dict[str, Any]) -> list[Path]:
    candidates: list[Path] = [task_dir / "trajectory.json"]
    steps = config_data.get("steps")
    if isinstance(steps, list):
        for step in steps:
            if isinstance(step, dict) and isinstance(step.get("name"), str) and step["name"]:
                candidates.append(task_dir / "steps" / step["name"] / "trajectory.json")
    return [path for path in candidates if path.exists() or path.is_symlink()]


def lint_harbor_task(
    task_dir: Path,
    *,
    disable_verification: bool = False,
    require_harbor: bool = False,
    path_prefix: str = "",
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Validate a Harbor task directory against Harbor's TaskConfig, Task, and ATIF schemas.

    Returns ``(issues, advisories)`` using the same ``{code, path, hint}`` shape as ``validate-task``.
    """
    issues: list[dict[str, str]] = []
    advisories: list[dict[str, str]] = []

    if task_dir.is_symlink() or not task_dir.is_dir():
        issues.append(
            {
                "code": "harbor_task_error",
                "path": _prefixed(path_prefix, "") or ".",
                "hint": f"Task path is not a regular directory: {task_dir}",
            }
        )
        return issues, advisories

    toml_path = task_dir / "task.toml"
    toml_label = _prefixed(path_prefix, "task.toml")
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
            {
                "code": "harbor_task_schema",
                "path": toml_label,
                "hint": f"task.toml must be valid UTF-8 TOML: {error}",
            }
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
        if require_harbor:
            issues.append(finding)
        else:
            advisories.append(finding)
        return issues, advisories

    schema_ok = True
    try:
        task_config_model.model_validate(config_data, extra="forbid")
    except Exception as error:
        schema_ok = False
        for detail in _format_pydantic_errors(error):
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
                {
                    "code": "harbor_task_error",
                    "path": _prefixed(path_prefix, "") or ".",
                    "hint": f"Harbor Task validation failed: {error}",
                }
            )

    for traj_path in _trajectory_paths(task_dir, config_data):
        rel = traj_path.relative_to(task_dir).as_posix()
        traj_label = _prefixed(path_prefix, rel)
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
    discovered: list[Path] = []
    seen: set[Path] = set()
    for raw in paths:
        target = raw.resolve()
        if target.is_file() and target.name == "task.toml":
            parent = target.parent
            if parent not in seen:
                seen.add(parent)
                discovered.append(parent)
            continue
        if not target.is_dir():
            continue
        if (target / "task.toml").is_file() and not (target / "task.toml").is_symlink():
            if target not in seen:
                seen.add(target)
                discovered.append(target)
            continue
        for current, dirs, files in os.walk(target, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
            if "task.toml" in files:
                task_dir = Path(current)
                if task_dir not in seen:
                    seen.add(task_dir)
                    discovered.append(task_dir)
    return sorted(discovered)


def lint_harbor_tasks(
    task_dirs: Iterable[Path],
    *,
    disable_verification: bool = False,
    require_harbor: bool = True,
) -> dict[str, Any]:
    """Lint multiple Harbor task directories and return a structured report."""
    results: list[dict[str, Any]] = []
    failed = 0
    for task_dir in task_dirs:
        issues, advisories = lint_harbor_task(
            task_dir,
            disable_verification=disable_verification,
            require_harbor=require_harbor,
        )
        ok = not issues
        if not ok:
            failed += 1
        results.append(
            {
                "task_dir": str(task_dir),
                "ok": ok,
                "issues": issues,
                "advisories": advisories,
            }
        )
    return {
        "ok": failed == 0,
        "checked": len(results),
        "failed": failed,
        "results": results,
    }

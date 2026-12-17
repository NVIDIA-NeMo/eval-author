#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Static linting for Python verifiers and Harbor task directories.

Harbor linting delegates to ``harbor.lint.lint_task`` when installed, falling back to
strict ``TaskConfig`` + ``Task`` checks on Harbor 0.24.0, plus ATIF ``trajectory.json`` validation.
"""

from __future__ import annotations

import argparse
import ast
import importlib
import json
import os
import sys
import tomllib
from collections.abc import Iterable
from pathlib import Path
from typing import Any

_SKIP_DIRS = frozenset({".git", ".venv", "__pycache__", "node_modules", ".pytest_cache", ".ruff_cache"})

MAX_ENTRIES = 2048
MAX_FILES = 128
MAX_FILE_BYTES = 256 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024
MAX_FINDINGS = 64


def uses_submission_capture(task_dir: Path) -> bool:
    """Recognize direct bundled capture calls; not a proof of dynamic wiring."""
    # Accept aliases above the workspace (e.g. /tmp on macOS), but never
    # follow links inside the authored bundle. A present uninspectable helper
    # or incomplete scan is an error, not evidence that capture is unused.
    task_dir = task_dir.resolve()
    root = task_dir / "task/tests"
    helper = root / "review_runtime.py"

    def unsafe(path: Path) -> bool:
        return any(
            (task_dir / part).is_symlink() for part in (path.relative_to(task_dir), *path.relative_to(task_dir).parents)
        )

    if unsafe(helper):
        raise ValueError("submission capture helper uses an internal symlink")
    if not helper.exists():
        return False
    try:
        from .runtime_assets import ASSETS

        if not helper.is_file() or helper.stat().st_size > MAX_FILE_BYTES:
            raise ValueError("submission capture helper is not a bounded regular file")
        if helper.read_bytes() != (ASSETS / "review_runtime.py").read_bytes():
            return False
        total = 0
        found = False
        for index, path in enumerate(root.rglob("*")):
            if index >= MAX_ENTRIES:
                raise ValueError("submission capture scan exceeds entry limit")
            if unsafe(path):
                raise ValueError("submission capture scan encounters an internal symlink")
            if path.suffix != ".py":
                continue
            if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
                raise ValueError("submission capture scan requires bounded regular Python files")
            source = path.read_bytes()
            total += len(source)
            if total > MAX_TOTAL_BYTES:
                raise ValueError("submission capture scan exceeds byte limit")
            tree = ast.parse(source)
            functions, modules = set(), set()
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module == "review_runtime":
                    functions.update(i.asname or i.name for i in node.names if i.name == "grade_submission")
                elif isinstance(node, ast.Import):
                    modules.update(i.asname or i.name for i in node.names if i.name == "review_runtime")
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                f = node.func
                if (isinstance(f, ast.Name) and f.id in functions) or (
                    isinstance(f, ast.Attribute)
                    and f.attr == "grade_submission"
                    and isinstance(f.value, ast.Name)
                    and f.value.id in modules
                ):
                    found = True
        return found
    except (OSError, SyntaxError, RecursionError, MemoryError) as error:
        raise ValueError("submission capture scan incomplete") from error


def _module_file(node: ast.AST) -> bool:
    if isinstance(node, ast.Attribute) and node.attr == "__file__":
        return True
    if isinstance(node, ast.Call) and len(node.args) == 1 and not node.keywords:
        name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
        return name in {"Path", "PurePath", "str", "fspath"} and _module_file(node.args[0])
    return False


def _source_read_lines(tree: ast.AST) -> list[int]:
    modules, functions = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(item.asname or item.name for item in node.names if item.name == "inspect")
        elif isinstance(node, ast.ImportFrom) and node.module == "inspect":
            functions.update(
                item.asname or item.name for item in node.names if item.name in {"getsource", "getsourcelines"}
            )
    lines = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        inspection = (isinstance(function, ast.Name) and function.id in functions) or (
            isinstance(function, ast.Attribute)
            and function.attr in {"getsource", "getsourcelines"}
            and isinstance(function.value, ast.Name)
            and function.value.id in modules
        )
        reads_file = (isinstance(function, ast.Name) and function.id == "open") or (
            isinstance(function, ast.Attribute) and function.attr in {"open", "read_text", "read_bytes"}
        )
        operands = [*node.args, *(item.value for item in node.keywords if item.arg == "file")]
        if isinstance(function, ast.Attribute):
            operands.append(function.value)
        if inspection or (reads_file and any(_module_file(operand) for operand in operands)):
            lines.add(node.lineno)
    return sorted(lines)


def verifier_advisories(task_dir: Path) -> list[dict[str, str]]:
    """Scan tests/*.py recursively; findings neither block nor establish proof."""
    root = task_dir / "task" / "tests"
    findings: list[dict[str, str]] = []

    def incomplete(path: Path, reason: str) -> None:
        findings.append(
            {
                "code": "verifier_scan_incomplete",
                "path": path.relative_to(task_dir).as_posix(),
                "hint": f"Python verifier scan incomplete: {reason}. Review this scope separately.",
            }
        )

    if any(path.is_symlink() for path in (root, *root.parents)):
        incomplete(root, "symlink path was not followed")
        return findings
    if not root.is_dir():
        return findings
    pending = [root]
    entries = files = total_bytes = 0
    while pending:
        if len(findings) >= MAX_FINDINGS:
            incomplete(root, "finding limit reached")
            return findings
        directory = pending.pop()
        try:
            with os.scandir(directory) as listing:
                children = []
                for entry in listing:
                    entries += 1
                    if entries > MAX_ENTRIES:
                        incomplete(root, "directory entry limit reached")
                        return findings
                    children.append(entry)
            for entry in sorted(children, key=lambda item: item.name):
                path = Path(entry.path)
                if len(findings) >= MAX_FINDINGS:
                    incomplete(root, "finding limit reached")
                    return findings
                if entry.is_symlink():
                    incomplete(path, "symlink was not followed")
                elif entry.is_dir(follow_symlinks=False):
                    pending.append(path)
                elif path.suffix == ".py":
                    if not entry.is_file(follow_symlinks=False):
                        incomplete(path, "not a regular file")
                        continue
                    files += 1
                    if files > MAX_FILES:
                        incomplete(root, "Python file limit reached")
                        return findings
                    with path.open("rb") as stream:
                        data = stream.read(min(MAX_FILE_BYTES, MAX_TOTAL_BYTES - total_bytes) + 1)
                    total_bytes += len(data)
                    if total_bytes > MAX_TOTAL_BYTES:
                        incomplete(root, "total byte limit reached")
                        return findings
                    if len(data) > MAX_FILE_BYTES:
                        incomplete(path, "file byte limit reached")
                        continue
                    try:
                        tree = ast.parse(data)
                        lines = _source_read_lines(tree)
                    except (SyntaxError, ValueError, RecursionError, MemoryError):
                        incomplete(path, "source could not be parsed")
                        continue
                    for line in lines:
                        if len(findings) >= MAX_FINDINGS:
                            incomplete(root, "finding limit reached")
                            return findings
                        findings.append(
                            {
                                "code": "verifier_source_inspection",
                                "path": path.relative_to(task_dir).as_posix(),
                                "hint": f"Line {line} reads Python implementation source. Check whether grading depends on "
                                "internal text rather than required behavior. Legitimate source-analysis tasks may keep it; "
                                "record the public requirement and review in private construction notes.",
                            }
                        )
        except OSError:
            incomplete(directory, "directory or file could not be read")
    return findings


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

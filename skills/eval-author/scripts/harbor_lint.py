#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Lint one or more Harbor task directories against Harbor's schemas."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from eval_author_shared.harbor_lint import discover_harbor_tasks, lint_harbor_tasks  # noqa: E402


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Static linter for Harbor task directories (strict TaskConfig, Task layout/tests, ATIF trajectories)."
    )
    parser.add_argument(
        "paths",
        nargs="+",
        type=Path,
        help="Task directory, task.toml file, or parent directory to scan for Harbor tasks.",
    )
    parser.add_argument(
        "--disable-verification",
        action="store_true",
        help="Skip Harbor host-side test-script existence checks (still validates task.toml and input containment).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON output.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    missing = [str(path) for path in args.paths if not path.exists()]
    if missing:
        payload = {"ok": False, "error": f"Path not found: {', '.join(missing)}"}
        if args.as_json:
            print(json.dumps(payload, sort_keys=True))
        else:
            print(payload["error"], file=sys.stderr)
        return 2

    task_dirs = discover_harbor_tasks(args.paths)
    if not task_dirs:
        payload = {"ok": False, "error": "No Harbor tasks (task.toml) found under the supplied path(s)."}
        if args.as_json:
            print(json.dumps(payload, sort_keys=True))
        else:
            print(payload["error"], file=sys.stderr)
        return 1

    report = lint_harbor_tasks(
        task_dirs,
        disable_verification=args.disable_verification,
        require_harbor=True,
    )
    if args.as_json:
        print(json.dumps(report, sort_keys=True))
    else:
        for entry in report["results"]:
            status = "PASS" if entry["ok"] else "FAIL"
            print(f"{status} {entry['task_dir']}")
            for issue in entry["issues"]:
                print(f"  [{issue['code']}] {issue['path']}: {issue['hint']}")
            for advisory in entry["advisories"]:
                print(f"  (advisory:{advisory['code']}) {advisory['path']}: {advisory['hint']}")
        print(f"Checked {report['checked']} Harbor task(s); {report['failed']} failed.")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

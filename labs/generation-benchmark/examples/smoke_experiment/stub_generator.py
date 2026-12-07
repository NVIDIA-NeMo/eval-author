# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Stub generation command: copies one prepared task for the first uncovered tool in the gap report.

`settings.mode` makes it misbehave on purpose: `timeout` and `ignore_sigterm` write `response.json` and
then hang, `timeout_no_response` hangs before it writes one, `error` writes an error response and exits 2,
`modify_input` edits the workspace, and `no_response` writes nothing. It reads the staged gap report and
does not write `baseline-report.json`.
"""

from __future__ import annotations

import argparse
import json
import shutil
import signal
import time
from pathlib import Path
from typing import Any

STUB_TASKS = Path(__file__).resolve().parent / "stub_tasks"
MODES = ("normal", "timeout", "timeout_no_response", "error", "ignore_sigterm", "modify_input", "no_response")
SIGTERM_MARKER = "logs/sigterm-received"
_RESPONSE_SCHEMA = "nemo.eval_author.generation_response.v1"


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_response(
    output_dir: Path,
    *,
    attempts: list[dict[str, Any]] | None = None,
    unattempted: list[str] | None = None,
    error: str | None = None,
) -> None:
    payload = {
        "schema": _RESPONSE_SCHEMA,
        "attempts": attempts or [],
        "unattempted": unattempted or [],
        "error": error,
    }
    (output_dir / "response.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _uncovered(metric_output_dir: Path) -> list[str]:
    report = _read_json(metric_output_dir / "audit-coverage-report.json")
    if not isinstance(report, dict) or not isinstance(report.get("uncovered"), list):
        raise ValueError(f"gap report in {metric_output_dir} has no uncovered list")
    return [str(name) for name in report["uncovered"]]


def _ignore_sigterm_forever(output_dir: Path) -> None:
    marker = output_dir / SIGTERM_MARKER

    def record(_signum: int, _frame: object) -> None:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(f"{time.time()}\n", encoding="utf-8")

    signal.signal(signal.SIGTERM, record)
    while True:
        time.sleep(0.1)


def run(request_path: Path, workspace_dir: Path, output_dir: Path) -> None:
    request = _read_json(request_path)
    if not isinstance(request, dict):
        raise ValueError(f"invalid request in {request_path}")
    settings = request.get("settings") or {}
    workspace = request.get("workspace") or {}
    mode = settings.get("mode") or "normal"
    if mode not in MODES:
        raise ValueError(f"unknown stub mode {mode!r}; expected one of {', '.join(MODES)}")
    output_dir.mkdir(parents=True, exist_ok=True)

    if mode == "timeout_no_response":
        time.sleep(3600)
    if mode == "no_response":
        return
    if mode == "error":
        _write_response(output_dir, error="simulated stub error")
        raise SystemExit(2)
    if mode == "modify_input":
        ethos = workspace_dir / workspace.get("ethos", "ETHOS.md")
        ethos.write_text(ethos.read_text(encoding="utf-8") + "\nmodified by stub\n", encoding="utf-8")

    uncovered = _uncovered(workspace_dir / workspace.get("metric_output", "metric-output"))
    max_gaps = request.get("max_gaps")
    budget = uncovered[:max_gaps] if max_gaps is not None else uncovered
    attempts: list[dict[str, Any]] = []
    if budget:
        tool = budget[0]
        slug = f"cover-{tool}"
        source = STUB_TASKS / slug
        if source.is_dir():
            shutil.copytree(source, output_dir / "tasks" / slug)
            attempts.append({"slug": slug, "tool": tool, "status": "accepted", "task_path": f"tasks/{slug}"})
        else:
            attempts.append({"slug": slug, "tool": tool, "status": "failed", "reason": "no prepared stub task"})

    attempted = {attempt["tool"] for attempt in attempts}
    _write_response(
        output_dir,
        attempts=attempts,
        unattempted=[name for name in uncovered if name not in attempted],
    )
    if mode == "timeout":
        time.sleep(3600)
    if mode == "ignore_sigterm":
        _ignore_sigterm_forever(output_dir)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="stub_generator", description=__doc__)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    run(args.request, args.workspace, args.output_dir)


if __name__ == "__main__":
    main()

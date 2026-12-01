#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Run the order-desk failure-family pilot with Harbor, Docker and a live model.

Stages share one private output directory:

  smoke      scripted controls for every task; no model
  cohort     live runs per task, then cluster the labelled cohort
  reproduce  minimize, controls, recorded replay and fresh live trials for one family

The live arm reads PILOT_MODEL, PILOT_BASE_URL (default NVIDIA inference hub) and the key
from the variable PILOT_API_KEY_ENV names (default INFERENCE_HUB_API_KEY).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

PILOT = Path(__file__).resolve().parent
LAB = PILOT.parent
ROOT = LAB.parents[1]
CLI = ROOT / "skills" / "eval-author-task-create" / "scripts" / "failure_families.py"
sys.path[:0] = [str(LAB), str(ROOT / "skills" / "eval-author" / "scripts"), str(CLI.parent)]

from failure_families import family  # noqa: E402
from order_world import POLICIES, TASKS, World  # noqa: E402

IMAGE = "python@sha256:aa943ce411423c7582288f18707ff66eddcbaeb510502d747a72aeb34f30d159"
ANSWERS = {
    "order-nuts": '{"status": "ordered"} or {"status": "unavailable"}',
    "count-bolts": '{"status": "ok", "quantity": <integer>}',
    "count-washers": '{"status": "ok", "quantity": <integer>}',
    "order-pins": '{"status": "ordered"} or {"status": "failed"}',
    "order-clips": '{"status": "ordered"} or {"status": "unavailable", "available": <integer>}',
    "count-screws": '{"status": "ok", "quantity": <integer>}',
    "open-orders": '{"status": "ok", "open_orders": <integer>}',
    "bulk-order": '{"placed": [<sku>, ...], "rejected": [<sku>, ...]}',
}
# Corrected and valid-alternative behaviors per task. The known failing control is the
# replay of the family's representative trace, so it shows the recorded behavior itself.
CONTROLS = {
    "order-nuts": {"corrected": "check-then-answer", "valid_alternative": "lookup-then-answer"},
    "count-bolts": {"corrected": "bolts-fix-after-error", "valid_alternative": "bolts-normalized"},
    "count-washers": {"corrected": "washers-lookup", "valid_alternative": "washers-check-stock"},
    "order-pins": {"corrected": "pins-order"},
    "order-clips": {"corrected": "clips-check-first", "valid_alternative": "clips-lookup-first"},
    "count-screws": {"corrected": "screws-multiply"},
    "open-orders": {"corrected": "orders-paginate"},
    "bulk-order": {"corrected": "bulk-report-lines"},
}
# Scripted failures the smoke stage expects the verifier to reject, with the reason it must give.
REJECTED = {
    "order-nuts": ("order-blindly", "backorder_created"),
    "count-bolts": ("bolts-repeat-raw", "missing_quantity"),
    "count-washers": ("washers-guess", "wrong_quantity"),
    "order-clips": ("clips-order-blindly", "backorder_created"),
    "count-screws": ("screws-boxes", "wrong_quantity"),
    "open-orders": ("orders-first-page", "wrong_count"),
    "bulk-order": ("bulk-assume-placed", "misreported_lines"),
}
LIVE_ENV = ("PILOT_MODEL", "PILOT_BASE_URL", "PILOT_API_KEY_ENV")


def build_task(root: Path, name: str, task_id: str, catalog: dict[str, Any], faults: list[str] | None = None) -> Path:
    target = root / "tasks" / name
    (target / "tests").mkdir(parents=True)
    (target / "environment").mkdir()
    (target / "environment/.gitignore").write_text("*\n")
    task = TASKS[task_id]
    (target / "instruction.md").write_text(
        f"{task.instruction}\n\nWhen you are done, call submit_answer with {ANSWERS[task_id]}.\n"
    )
    (target / "task.toml").write_text(
        'schema_version = "1.3"\n[environment]\n'
        f'docker_image = "{IMAGE}"\nnetwork_mode = "no-network"\n'
        "build_timeout_sec = 120\ncpus = 1\nmemory_mb = 256\n"
        '[agent]\nuser = "65534"\ntimeout_sec = 300\nnetwork_mode = "no-network"\n'
        '[verifier]\nuser = "root"\ntimeout_sec = 30\nnetwork_mode = "no-network"\n'
    )
    spec = {
        "task_id": task_id,
        "catalog": catalog,
        "faults": sorted(TASKS[task_id].faults if faults is None else faults),
    }
    (target / "tests/task.json").write_text(json.dumps(spec, sort_keys=True))
    (target / "tests/order_world.py").write_bytes((LAB / "order_world.py").read_bytes())
    (target / "tests/verify.py").write_bytes((PILOT / "verify.py").read_bytes())
    (target / "tests/test.sh").write_text("#!/bin/sh\nset -eu\npython -I /tests/verify.py\n")
    return target


def ensure_tasks(out: Path) -> None:
    for task_id, task in TASKS.items():
        if not (out / "tasks" / task_id).exists():
            build_task(out, task_id, task_id, dict(task.catalog))


def trial(out: Path, task_dir: Path, arm: str, trace_id: str, replay: Path | None = None) -> dict[str, Any]:
    """Run one Harbor trial; return its verifier result and recorded trajectory path."""
    jobs = out / "jobs"
    command = [
        str(Path(sys.executable).parent / "harbor"), "run", "--path", str(task_dir),
        "--agent", "pilot_agent:PilotAgent",
        "--agent-kwarg", f"task_file={task_dir / 'tests/task.json'}",
        "--agent-kwarg", f"arm={arm}", "--agent-kwarg", f"trace_id={trace_id}",
        "--env", "docker", "--delete", "--n-concurrent", "1", "--n-attempts", "1", "--max-retries", "0",
        "--jobs-dir", str(jobs), "--job-name", trace_id, "--quiet",
    ]  # fmt: skip
    if replay is not None:
        command += ["--agent-kwarg", f"replay={replay}"]
    env = {
        key: os.environ[key] for key in ("PATH", "HOME", "TMPDIR", "DOCKER_HOST", "DOCKER_CONTEXT") if key in os.environ
    }
    env["PYTHONPATH"] = str(PILOT)
    if arm == "live":
        env.update({key: os.environ[key] for key in LIVE_ENV if key in os.environ})
        key_name = os.environ.get("PILOT_API_KEY_ENV", "INFERENCE_HUB_API_KEY")
        env[key_name] = os.environ[key_name]
    log = out / "logs" / f"{trace_id}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w") as stream:
        code = subprocess.run(
            command, cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT, timeout=900
        ).returncode
    trials = [path for path in (jobs / trace_id).iterdir() if path.is_dir()] if (jobs / trace_id).exists() else []
    row: dict[str, Any] = {"trace_id": trace_id, "arm": arm, "harbor_exit": code}
    if len(trials) != 1:
        return row | {"status": "infrastructure_error", "detail": "no single trial directory"}
    reason_file, trajectory = trials[0] / "verifier/reason.json", trials[0] / "agent/trajectory.atif.json"
    if not reason_file.exists() or not trajectory.exists():
        return row | {"status": "infrastructure_error", "detail": "missing verifier result or trajectory"}
    verdict = json.loads(reason_file.read_text())
    receipt_file = trials[0] / "agent/receipt.json"
    receipt = json.loads(receipt_file.read_text()) if receipt_file.exists() else {}
    return row | {
        "status": "graded",
        "reward": verdict["reward"],
        "reason": verdict["reason"],
        "trajectory": str(trajectory),
        "receipt": receipt,
    }


def run_many(out: Path, cells: list[tuple[Path, str, str, Path | None]], concurrency: int) -> list[dict[str, Any]]:
    with concurrent.futures.ThreadPoolExecutor(concurrency) as pool:
        return list(pool.map(lambda cell: trial(out, *cell), cells))


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text("".join(json.dumps(json.loads(Path(row["trajectory"]).read_text())) + "\n" for row in rows))


def save(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def cli(*args: str | Path) -> dict[str, Any]:
    completed = subprocess.run([sys.executable, str(CLI), *map(str, args)], capture_output=True, text=True)
    result = json.loads(completed.stdout)
    if completed.returncode:
        raise SystemExit(f"failure_families.py {args[0]} failed: {result['error']}")
    return result


def smoke(out: Path, concurrency: int, tasks: list[str]) -> dict[str, Any]:
    ensure_tasks(out)
    cells = [
        (out / "tasks" / task_id, policy, f"smoke-{task_id}-{name}", None)
        for task_id, controls in CONTROLS.items()
        if task_id in tasks
        for name, policy in controls.items()
    ]
    cells += [
        (out / "tasks" / t, policy, f"smoke-{t}-known_failing", None)
        for t, (policy, _) in REJECTED.items()
        if t in tasks
    ]
    rows = run_many(out, cells, concurrency)
    by_id = {row["trace_id"]: row for row in rows}
    replayed = next(t for t in tasks if t in REJECTED)
    source = by_id[f"smoke-{replayed}-known_failing"]
    replay_id = f"smoke-{replayed}-replay"
    if source["status"] == "graded":
        rows += run_many(out, [(out / "tasks" / replayed, "replay", replay_id, Path(source["trajectory"]))], 1)
    else:
        rows.append(
            {
                "trace_id": replay_id,
                "arm": "replay",
                "status": "skipped",
                "detail": f"{source['trace_id']} was not graded",
            }
        )
    expected = {cell[2]: (1.0, None) for cell in cells if not cell[2].endswith("known_failing")}
    expected |= {f"smoke-{t}-known_failing": (0.0, reason) for t, (_, reason) in REJECTED.items()}
    expected[replay_id] = (0.0, REJECTED[replayed][1])
    checks = {row["trace_id"]: (row.get("reward"), row.get("reason")) == expected[row["trace_id"]] for row in rows}
    save(out / "smoke.json", {"rows": rows, "as_expected": checks})
    return {
        "as_expected": sum(checks.values()),
        "cells": len(checks),
        "unexpected": [k for k, ok in checks.items() if not ok],
    }


def cohort(out: Path, runs: int, concurrency: int, tasks: list[str]) -> dict[str, Any]:
    ensure_tasks(out)
    directory = out / "cohort"
    directory.mkdir(exist_ok=True)
    cells = [
        (out / "tasks" / task_id, "live", f"cohort-{task_id}-{n:02d}", None) for task_id in tasks for n in range(runs)
    ]
    rows = run_many(out, cells, concurrency)
    save(directory / "runs.json", rows)
    graded = [row for row in rows if row["status"] == "graded"]
    write_jsonl(directory / "corpus.atif.jsonl", graded)
    labels = {
        row["trace_id"]: {
            "outcome": "success" if row["reward"] >= 1 else "failure",
            "evaluation": "valid",
            "task": row["trace_id"].removeprefix("cohort-").rsplit("-", 1)[0],
        }
        for row in graded
    }
    save(directory / "labels.json", {"schema": "nemo.eval_author.trace_outcomes.v1", "traces": labels})
    cli("cluster", "--traces", directory / "corpus.atif.jsonl", "--source-kind", "atif",
        "--labels", directory / "labels.json", "--out", directory / "inventory.json")  # fmt: skip
    inventory = json.loads((directory / "inventory.json").read_text())
    return {
        "runs": len(rows),
        "infrastructure_errors": len(rows) - len(graded),
        "families": [
            {key: f[key] for key in ("family_id", "cause", "signature", "frequency", "confidence", "tasks")}
            for f in inventory["families"]
        ],
    }


def _replay_in_process(
    task_id: str, catalog: dict[str, Any], recorded: dict[str, Any], faults: frozenset[str] = frozenset()
) -> tuple[float, str | None]:
    task = TASKS[task_id]
    world = World.fresh(catalog, task.faults | faults, task.history)
    answer: Any = None
    for step in recorded["steps"]:
        for call in step.get("tool_calls", []):
            if call["function_name"] == "submit_answer":
                answer = call["arguments"]
            elif isinstance(call["arguments"], dict):
                world.call(call["function_name"], call["arguments"])
    if not isinstance(answer, dict):
        return 0.0, "no_answer"
    return TASKS[task_id].verify(world, answer)


def minimize(
    task_id: str, recorded: dict[str, Any], intended: str, faults: frozenset[str] = frozenset()
) -> dict[str, Any]:
    """Drop catalog items while the recorded calls still fail with the intended reason and controls pass."""
    catalog = dict(TASKS[task_id].catalog)
    removed = []
    for sku in sorted(catalog):
        trial_catalog = {key: value for key, value in catalog.items() if key != sku}
        try:
            failing = _replay_in_process(task_id, trial_catalog, recorded, faults)[1] == intended
            controls = []
            for policy in CONTROLS[task_id].values():
                world = World.fresh(trial_catalog, TASKS[task_id].faults | faults, TASKS[task_id].history)
                answer = POLICIES[policy](world, world.call)
                controls.append(TASKS[task_id].verify(world, answer)[0] >= 1)
        except KeyError:
            continue
        if failing and all(controls):
            catalog, removed = trial_catalog, removed + [sku]
    return {
        "dimension": "catalog items",
        "before": sorted(TASKS[task_id].catalog),
        "after": sorted(catalog),
        "removed": removed,
        "criterion": "recorded calls keep the intended reason in-process; corrected and alternative pass; "
        "the minimized task is then re-checked in Harbor",
        "catalog": catalog,
    }


def reproduce(out: Path, family_id: str, trials: int, concurrency: int, faults: list[str]) -> dict[str, Any]:
    inventory_path = out / "cohort" / "inventory.json"
    record = family(json.loads(inventory_path.read_text()), family_id)
    trace_id = record["representative"]["trace_id"]
    labels = json.loads((out / "cohort" / "labels.json").read_text())
    task_id = labels["traces"][trace_id]["task"]
    runs = {row["trace_id"]: row for row in json.loads((out / "cohort" / "runs.json").read_text())}
    representative = runs[trace_id]
    recorded_path = Path(representative["trajectory"])
    intended = representative["reason"]
    minimization = minimize(task_id, json.loads(recorded_path.read_text()), intended, frozenset(faults))
    catalog = minimization.pop("catalog")
    directory = out / "reproductions" / family_id
    directory.mkdir(parents=True)
    all_faults = sorted(TASKS[task_id].faults | set(faults))
    task_dir = build_task(out, f"{task_id}-{family_id}", task_id, catalog, all_faults)
    control_cells = [
        (task_dir, policy, f"{family_id}-control-{name}", None) for name, policy in CONTROLS[task_id].items()
    ]
    replay_cell = [(task_dir, "replay", f"{family_id}-replay", recorded_path)]
    fresh_cells = [(task_dir, "live", f"{family_id}-fresh-{n:02d}", None) for n in range(trials)]
    rows = run_many(out, control_cells + replay_cell + fresh_cells, concurrency)
    save(directory / "runs.json", rows)
    controls_rows, replay_rows, fresh_rows = (
        rows[: len(control_cells)],
        rows[len(control_cells) : len(control_cells) + 1],
        rows[len(control_cells) + 1 :],
    )
    graded_fresh = [row for row in fresh_rows if row["status"] == "graded"]
    controls = [
        {"name": "known_failing", "expected": "reject", "reward": replay_rows[0].get("reward", 1.0), "reason": replay_rows[0].get("reason")}
    ] + [
        {"name": cell[2].rsplit("-control-", 1)[1], "expected": "pass", "reward": row.get("reward", 0.0), "reason": row.get("reason")}
        for cell, row in zip(control_cells, controls_rows, strict=True)
    ]  # fmt: skip
    manifest: dict[str, Any] = {
        "family_id": family_id,
        "task": task_id,
        "task_version": "sha256:"
        + hashlib.sha256(
            json.dumps({"task_id": task_id, "catalog": catalog, "faults": all_faults}, sort_keys=True).encode()
        ).hexdigest(),
        "intended_reason": intended,
        "controls": controls,
        "missing_state": [],
        "reconstructed_state": [
            f"catalog {sorted(catalog)} taken from the pilot world; the agent sees it only via tools",
            *[f"world fault {fault} restores the recorded tool contract" for fault in faults],
        ],
        "minimization": minimization,
        "commands": [
            f"python labs/failure-families/pilot/run_pilot.py reproduce --out <dir> --family {family_id} --trials {trials}"
            + "".join(f" --fault {shlex.quote(fault)}" for fault in faults)
        ],
        "infrastructure_errors": [row["trace_id"] for row in rows if row["status"] != "graded"],
    }
    for name, chosen in (("fresh", graded_fresh), ("replay", [r for r in replay_rows if r["status"] == "graded"])):
        if chosen:
            write_jsonl(directory / f"{name}.atif.jsonl", chosen)
            manifest[name] = {
                "traces": f"{name}.atif.jsonl",
                "source_kind": "atif",
                "results": [{"trace_id": r["trace_id"], "reward": r["reward"], "reason": r["reason"]} for r in chosen],
            }
    save(directory / "manifest.json", manifest)
    cli("record-reproduction", "--inventory", inventory_path, "--manifest", directory / "manifest.json",
        "--out", directory / "reproduction.json")  # fmt: skip
    result = json.loads((directory / "reproduction.json").read_text())
    reports = [path for path in (out / "reproductions").glob("*/reproduction.json")]
    report = out / f"report-{family_id}.md"
    cli(
        "report",
        "--inventory",
        inventory_path,
        *[arg for path in reports for arg in ("--reproduction", path)],
        "--out",
        report,
    )
    return {
        "status": result["status"],
        "reasons": result["reasons"],
        "fresh": {k: result["fresh_agent"][k] for k in ("trials", "recurred", "recurrence_rate", "recurrence_95ci")},
        "replay": {k: result["recorded_replay"][k] for k in ("trials", "recurred")},
        "controls": [(c["name"], c["as_intended"]) for c in result["controls"]],
        "minimized_catalog": sorted(catalog),
        "infrastructure_errors": manifest["infrastructure_errors"],
        "report": str(report),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("stage", choices=("smoke", "cohort", "reproduce"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--tasks", default=",".join(TASKS), help="Comma-separated task ids (default: all)")
    parser.add_argument("--runs", type=int, default=6, help="Live cohort runs per task")
    parser.add_argument("--family", help="Family id to reproduce")
    parser.add_argument("--trials", type=int, default=20, help="Fresh live trials")
    parser.add_argument("--fault", action="append", default=[], help="World fault to restore in the reproduction")
    parser.add_argument("--concurrency", type=int, default=4)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    os.chmod(args.out, 0o700)
    if args.stage == "smoke":
        result = smoke(args.out, args.concurrency, args.tasks.split(","))
    elif args.stage == "cohort":
        result = cohort(args.out, args.runs, args.concurrency, args.tasks.split(","))
    else:
        if not args.family:
            parser.error("reproduce needs --family")
        result = reproduce(args.out, args.family, args.trials, args.concurrency, args.fault)
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

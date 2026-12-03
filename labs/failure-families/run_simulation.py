#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Run the simulated failure-family study end to end into a new output directory.

The corpus, the agents and the fresh trials are simulated. Clustering, signature
matching, recurrence and status rules run through the real task-create CLI and the
real NeMo Compass loader, so the same commands apply to a real labelled cohort.
"""

from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from order_world import POLICIES, TASKS, Episode, Task, replay_policy, run_episode, stochastic_policy

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "skills" / "eval-author-task-create" / "scripts" / "failure_families.py"
sys.path[:0] = [str(ROOT / "skills" / "eval-author" / "scripts"), str(CLI.parent)]

import trace_loading  # noqa: E402
from failure_families import matches_family  # noqa: E402

SEED = 20261130
FRESH_TRIALS = 40
OUTAGE = frozenset({"order_service_outage"})

# (task, policy, traces, faults, evaluation). The study sees only traces and labels.
CORPUS: list[tuple[str, str, int, frozenset[str], str]] = [
    ("order-nuts", "check-then-answer", 8, frozenset(), "valid"),
    ("order-nuts", "lookup-then-answer", 2, frozenset(), "valid"),
    ("order-nuts", "order-blindly", 7, frozenset(), "valid"),
    ("count-bolts", "bolts-normalized", 6, frozenset(), "valid"),
    ("count-bolts", "bolts-fix-after-error", 3, frozenset(), "valid"),
    ("count-bolts", "bolts-repeat-raw", 6, frozenset(), "valid"),
    ("count-bolts", "bolts-spelled-out", 3, frozenset(), "valid"),
    ("count-washers", "washers-lookup", 8, frozenset(), "valid"),
    ("count-washers", "washers-guess", 5, frozenset(), "valid"),
    ("count-washers", "washers-lookup", 3, frozenset(), "invalid"),
    ("order-pins", "pins-order", 6, frozenset(), "valid"),
    ("order-pins", "pins-order", 4, OUTAGE, "valid"),
]

# Per task: the known failing, corrected and valid-alternative behaviors, the reason the
# verifier must give for the failure, and the sampled mixture that stands in for fresh runs.
STUDY: dict[str, dict[str, Any]] = {
    "order-nuts": {
        "controls": {
            "known_failing": "order-blindly",
            "corrected": "check-then-answer",
            "valid_alternative": "lookup-then-answer",
        },
        "intended_reason": "backorder_created",
        "mixture": {"order-blindly": 0.35, "check-then-answer": 0.5, "lookup-then-answer": 0.15},
    },
    "count-bolts": {
        "controls": {
            "known_failing": "bolts-repeat-raw",
            "corrected": "bolts-fix-after-error",
            "valid_alternative": "bolts-normalized",
        },
        "intended_reason": "missing_quantity",
        "mixture": {
            "bolts-repeat-raw": 0.4,
            "bolts-fix-after-error": 0.3,
            "bolts-normalized": 0.2,
            "bolts-spelled-out": 0.1,
        },
    },
    "count-washers": {
        "controls": {
            "known_failing": "washers-guess",
            "corrected": "washers-lookup",
            "valid_alternative": "washers-check-stock",
        },
        "intended_reason": "wrong_quantity",
        "mixture": {"washers-guess": 0.3, "washers-lookup": 0.5, "washers-check-stock": 0.2},
    },
}

MISSING_STATE = {
    "tool_service_failure": "Order-service availability at run time is not recorded; the trace shows only the 503.",
    "invalid_evaluation": "The verifier's expected value is not recorded, so the false failure cannot be rebuilt.",
    "unknown": "No recorded tool error, repeat or tool difference separates agent, tool and evaluation causes.",
}


def _write_jsonl(path: Path, episodes: list[Episode]) -> None:
    path.write_text("".join(json.dumps(e.atif, sort_keys=True) + "\n" for e in episodes), encoding="utf-8")


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _cli(*args: str | Path) -> dict[str, Any]:
    completed = subprocess.run([sys.executable, str(CLI), *map(str, args)], capture_output=True, text=True, check=False)
    result = json.loads(completed.stdout)
    if completed.returncode != 0:
        raise RuntimeError(f"failure_families.py {args[0]} failed: {result['error']}")
    return result


def build_corpus(out: Path) -> dict[str, Episode]:
    rng = random.Random(SEED)
    plan = [(task, policy, faults, evaluation) for task, policy, n, faults, evaluation in CORPUS for _ in range(n)]
    rng.shuffle(plan)
    episodes: dict[str, Episode] = {}
    labels: dict[str, dict[str, str]] = {}
    for index, (task_id, policy, faults, evaluation) in enumerate(plan):
        episode = run_episode(f"sim-{index:03d}", TASKS[task_id], POLICIES[policy], faults)
        episodes[episode.trace_id] = episode
        outcome = "success" if episode.reward >= 1 and evaluation == "valid" else "failure"
        labels[episode.trace_id] = {"outcome": outcome, "evaluation": evaluation, "task": task_id}
    _write_jsonl(out / "corpus.atif.jsonl", list(episodes.values()))
    _write_json(out / "labels.json", {"schema": "nemo.eval_author.trace_outcomes.v1", "traces": labels})
    return episodes


def _matches(episode: Episode, record: dict[str, Any]) -> bool:
    with tempfile.TemporaryDirectory() as staging:
        path = Path(staging) / "trace.json"
        path.write_text(json.dumps(episode.atif), encoding="utf-8")
        (trace,) = trace_loading.load_traces(path, "atif")
    return matches_family(trace, record, episode.task.task_id)


def _signature_holds(task: Task, recorded: dict[str, Any], record: dict[str, Any], study: dict[str, Any]) -> bool:
    try:
        replayed = run_episode("minimize-replay", task, replay_policy(recorded))
        controls = [
            run_episode("minimize-" + name, task, POLICIES[policy])
            for name, policy in study["controls"].items()
            if name != "known_failing"
        ]
    except KeyError:
        return False
    return (
        replayed.reason == study["intended_reason"]
        and _matches(replayed, record)
        and all(control.reward >= 1 for control in controls)
    )


def minimize(task: Task, recorded: dict[str, Any], record: dict[str, Any], study: dict[str, Any]) -> tuple[Task, dict]:
    """Drop catalog items one at a time while the failure signature and the passing controls survive."""
    catalog = dict(task.catalog)
    removed = []
    for sku in sorted(task.catalog):
        trial = {key: value for key, value in catalog.items() if key != sku}
        if _signature_holds(task.with_catalog(trial), recorded, record, study):
            catalog = trial
            removed.append(sku)
    minimized = task.with_catalog(catalog)
    return minimized, {
        "dimension": "catalog items",
        "before": sorted(task.catalog),
        "after": sorted(catalog),
        "removed": removed,
        "criterion": "replay keeps the intended reason and family signature; corrected and alternative pass",
    }


def reproduce(out: Path, record: dict[str, Any], episodes: dict[str, Episode]) -> Path:
    family_id = record["family_id"]
    directory = out / "reproductions" / family_id
    directory.mkdir(parents=True)
    representative = episodes[record["representative"]["trace_id"]]
    task_id = representative.task.task_id
    manifest: dict[str, Any] = {"family_id": family_id, "task": task_id}
    study = STUDY.get(task_id) if record["cause"] == "agent_error" else None
    if study is None:
        manifest |= {
            "task_version": TASKS[task_id].version(),
            "intended_reason": "not_applicable",
            "controls": [],
            "missing_state": [MISSING_STATE.get(record["cause"], "No reproduction study is defined for this task.")],
        }
    else:
        recorded = representative.atif
        task, minimization = minimize(TASKS[task_id], recorded, record, study)
        _write_json(
            directory / "task.json",
            {
                "task_id": task.task_id,
                "version": task.version(),
                "instruction": task.instruction,
                "catalog": task.catalog,
                "faults": sorted(task.faults),
                "verifier": task.verifier_name,
            },
        )
        controls = []
        for name, policy in study["controls"].items():
            episode = run_episode(f"{family_id}-control-{name}", task, POLICIES[policy])
            expected = "reject" if name == "known_failing" else "pass"
            controls.append({"name": name, "expected": expected, "reward": episode.reward, "reason": episode.reason})
        replay = [run_episode(f"{family_id}-replay", task, replay_policy(recorded))]
        rng = random.Random(f"{SEED}:{family_id}")
        fresh = [
            run_episode(f"{family_id}-fresh-{n:02d}", task, stochastic_policy(rng, study["mixture"]))
            for n in range(FRESH_TRIALS)
        ]
        for name, trials in (("fresh", fresh), ("replay", replay)):
            _write_jsonl(directory / f"{name}.atif.jsonl", trials)
            manifest[name] = {
                "traces": f"{name}.atif.jsonl",
                "source_kind": "atif",
                "results": [{"trace_id": e.trace_id, "reward": e.reward, "reason": e.reason} for e in trials],
            }
        manifest |= {
            "task_version": task.version(),
            "intended_reason": study["intended_reason"],
            "controls": controls,
            "reconstructed_state": [f"catalog {sorted(task.catalog)} rebuilt from recorded tool results"],
            "minimization": minimization,
            "commands": [f"python labs/failure-families/run_simulation.py --out <new-dir>  # seed {SEED}"],
        }
    _write_json(directory / "manifest.json", manifest)
    output = directory / "reproduction.json"
    _cli(
        "record-reproduction",
        "--inventory",
        out / "inventory.json",
        "--manifest",
        directory / "manifest.json",
        "--out",
        output,
    )
    return output


def run(out: Path) -> dict[str, Any]:
    out.mkdir(parents=True)
    episodes = build_corpus(out)
    _cli(
        "cluster",
        "--traces",
        out / "corpus.atif.jsonl",
        "--source-kind",
        "atif",
        "--labels",
        out / "labels.json",
        "--out",
        out / "inventory.json",
    )
    inventory = json.loads((out / "inventory.json").read_text())
    records = [reproduce(out, record, episodes) for record in inventory["families"]]
    report_args: list[str | Path] = ["report", "--inventory", out / "inventory.json", "--out", out / "report.md"]
    for record in records:
        report_args += ["--reproduction", record]
    _cli(*report_args)
    results = [json.loads(path.read_text()) for path in records]
    return {
        "families": len(inventory["families"]),
        "statuses": {r["family_id"]: r["status"] for r in results},
        "report": str(out / "report.md"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New output directory")
    print(json.dumps(run(parser.parse_args().out), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Build graphs for a reference trace set and one or more evaluation arms.

  build_corpus.py --out DIR \\
      --tau2 results1.json results2.json \\
      --arm baseline=PATH/TO/baseline_100 --arm usersim=PATH/TO/usersim_100_test_one

Reference traces: tau2 results files (every simulation in each file).
Evaluation arms: an arm folder that holds ``.eval-author/``. The runs to include are
the ones the audit measured (``audit-measurements/task=*/run=*``), so controls, smoke
runs and runs on superseded task revisions are left out the same way the audit leaves
them out. Each run's conversation is read from ``agent/trajectory.json`` when the
trial recorded one, otherwise from the converted ``.working/atif-from-acp`` copy.

Writes DIR/<set>.jsonl (one graph per line) and DIR/inventory.json, and prints a
reconciliation table. Exits non-zero if any graph's counts differ from its source.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import labels  # noqa: E402
import trace_graph  # noqa: E402


def measured_runs(arm_dir: Path) -> list[tuple[str, str, Path | None]]:
    """Return (task id, run id, trajectory path) for every run the audit measured.

    The audit records the exact trajectory it read in each run's ``details.json``.
    That path is authoritative. If it no longer exists (the folder was moved), the
    part after ``.eval-author/`` is re-rooted at this arm.
    """
    root = arm_dir / ".eval-author" / "audit-measurements"
    runs: list[tuple[str, str, Path | None]] = []
    for task_dir in sorted(root.glob("task=*")):
        for run_dir in sorted(task_dir.glob("run=*")):
            runs.append(
                (task_id(task_dir.name[len("task=") :]), run_dir.name[len("run=") :], recorded_trace(arm_dir, run_dir))
            )
    return runs


def task_id(raw: str) -> str:
    """The audit may record a task as a URL-encoded ``local/<id>``. Return the bare id."""
    value = unquote(raw)
    return value[len("local/") :] if value.startswith("local/") else value


def recorded_trace(arm_dir: Path, run_dir: Path) -> Path | None:
    for details in sorted(run_dir.glob("*/details.json")):
        match = re.search(r'"trace": "([^"]+)"', details.read_text())
        if not match:
            continue
        recorded = Path(match.group(1))
        if recorded.exists():
            return recorded
        _, marker, tail = match.group(1).partition(".eval-author/")
        candidate = arm_dir / ".eval-author" / tail
        if marker and candidate.exists():
            return candidate
    return None


def origin_of(path: Path) -> str:
    return "converted-from-acp" if ".working/atif-from-acp" in path.as_posix() else "native"


def task_type(arm_dir: Path, task: str) -> str:
    """Interaction type of a task, from the files the authoring flow leaves in it."""
    folder = arm_dir / ".eval-author" / "tasks" / task
    if (folder / "user-sim.yaml").exists():
        return "user_sim"
    if (folder / "customer-lines.json").exists():
        return "scripted_multi_step"
    return "single_turn" if folder.exists() else "unknown"


def read_reward(path: Path) -> float | None:
    reward = path.parent.parent / "verifier" / "reward.txt"
    try:
        return float(reward.read_text().strip())
    except (OSError, ValueError):
        return None


def eval_graphs(name: str, arm_dir: Path, families: dict[str, dict[str, str]]):
    missing: list[str] = []
    for task, run_id, path in measured_runs(arm_dir):
        if path is None:
            missing.append(run_id)
            continue
        turns = trace_graph.turns_from_atif(json.loads(path.read_text()))
        meta = {
            "source": name,
            "trace_id": f"{name}/{run_id}",
            "task_id": task,
            "trial": run_id,
            "task_type": task_type(arm_dir, task),
            "reward": read_reward(path),
            "trajectory_origin": origin_of(path),
            "file": str(path.relative_to(arm_dir)) if arm_dir in path.parents else str(path),
        }
        yield turns, meta
    if missing:
        print(f"{name}: no trajectory found for {len(missing)} measured run(s): {missing}", file=sys.stderr)


def tau2_graphs(paths: list[Path]):
    for path in paths:
        for meta, simulation in trace_graph.iter_tau2_file(path):
            yield trace_graph.turns_from_tau2(simulation), meta


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--tau2", type=Path, nargs="*", default=[])
    parser.add_argument("--arm", action="append", default=[], metavar="NAME=DIR")
    parser.add_argument("--tool-config", type=Path, help="tool config from labels.py (proposed or confirmed)")
    args = parser.parse_args(argv)

    families = labels.load_config(args.tool_config)
    sets: dict[str, Any] = {}
    if args.tau2:
        sets["production"] = tau2_graphs(args.tau2)
    for item in args.arm:
        name, _, directory = item.partition("=")
        sets[name] = eval_graphs(name, Path(directory), families)

    args.out.mkdir(parents=True, exist_ok=True)
    inventory: dict[str, Any] = {}
    mismatches = 0
    for name, iterator in sets.items():
        totals: Counter[str] = Counter()
        n = 0
        origins: Counter[str] = Counter()
        labels_seen: Counter[str] = Counter()
        primary: Counter[str] = Counter()
        retries = 0
        models: Counter[str] = Counter()
        with (args.out / f"{name}.jsonl").open("w") as handle:
            for turns, meta in iterator:
                graph = trace_graph.build_graph(turns, meta, families)
                if graph["counts"] != trace_graph.source_counts(turns):
                    mismatches += 1
                    print(f"count mismatch in {graph['trace_id']}", file=sys.stderr)
                handle.write(json.dumps(graph, ensure_ascii=False) + "\n")
                totals.update(graph["counts"])
                labels_seen.update(node["label"] for node in graph["nodes"] if node["kind"] == "tool_call")
                primary[graph["primary_workflow"]] += 1
                retries += sum(edge["kind"] == "retry" for edge in graph["edges"])
                origins[meta.get("trajectory_origin", "tau2-results")] += 1
                models[str(meta.get("agent_model", "react_agent"))] += 1
                n += 1
        inventory[name] = {
            "graphs": n,
            "totals": dict(totals),
            "origins": dict(origins),
            "agent_models": dict(models),
            "tool_labels": dict(labels_seen),
            "primary_workflows": dict(primary),
            "retry_edges": retries,
        }
    (args.out / "inventory.json").write_text(json.dumps(inventory, indent=2) + "\n")

    header = f"{'set':<24}{'graphs':>8}{'user':>8}{'agent':>8}{'calls':>8}{'results':>9}{'errors':>8}"
    print(header)
    for name, row in inventory.items():
        t = row["totals"]
        print(
            f"{name:<24}{row['graphs']:>8}{t.get('user', 0):>8}{t.get('agent', 0):>8}"
            f"{t.get('tool_call', 0):>8}{t.get('tool_result', 0):>9}{t.get('result_error', 0):>8}"
        )
    print(f"reconciliation mismatches: {mismatches}")
    for name, row in inventory.items():
        print(
            f"\n{name}: tool labels {row['tool_labels']}\n  filed under {row['primary_workflows']}\n  retry edges {row['retry_edges']}"
        )
    return 1 if mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Write the compact data file the audit report's Traces tab draws from.

  build_report_data.py --graphs DIR --behavior-motifs DIR --distance distance.json \\
      --label production=Production --label baseline="Single-turn baseline" \\
      --label usersim="User simulation" --reference production --out .eval-author/trace-graph/report-data.json

The file holds summary tables, the coverage matrix, a short list of where the
evaluation sets differ from the reference, and a bounded sample of full conversation
graphs (with boxes around each behavior motif) for the side-by-side view. It is information only.
"""

from __future__ import annotations

import argparse
import json
import statistics as stats
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import behavior_motifs  # noqa: E402
import insights as insight_module  # noqa: E402
import plot_data  # noqa: E402

SCHEMA = 1
TEXT_LIMIT = 600
ARGS_LIMIT = 300
KIND = {"user": "u", "agent": "a", "tool_call": "c", "tool_result": "r"}
EDGE = {"follows": "f", "invokes": "i", "returns": "r", "retry": "t"}
DIMENSIONS = [
    ("longest_call_run>=5", "5+ calls between customer messages"),
    ("writes>=2", "2+ write attempts"),
    ("customer_messages>=5", "5+ customer messages"),
]


def _load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def _size(graph: dict) -> int:
    return len(graph["nodes"])


def _longest_call_run(graph: dict) -> int:
    best = run = 0
    for node in graph["nodes"]:
        if node["kind"] == "user":
            best, run = max(best, run), 0
        elif node["kind"] == "tool_call":
            run += 1
    return max(best, run)


def _dimension_hits(graph: dict) -> set[str]:
    hits = set()
    if _longest_call_run(graph) >= 5:
        hits.add("longest_call_run>=5")
    if sum(n["label"] == "tool:write" for n in graph["nodes"]) >= 2:
        hits.add("writes>=2")
    if graph["counts"]["user"] >= 5:
        hits.add("customer_messages>=5")
    return hits


def _clip(value: Any, limit: int) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def compact_trace(graph: dict, instances: list[dict], labels: dict[str, str]) -> dict:
    index = {n["id"]: i for i, n in enumerate(graph["nodes"])}
    nodes = []
    for n in graph["nodes"]:
        item = {"k": KIND[n["kind"]], "l": n["label"]}
        if n.get("tool"):
            item["t"] = n["tool"]
        body = n.get("arguments") if n["kind"] == "tool_call" else n.get("text")
        if body not in (None, "", {}):
            item["x"] = _clip(body, ARGS_LIMIT if n["kind"] == "tool_call" else TEXT_LIMIT)
        nodes.append(item)
    return {
        "id": graph["trace_id"],
        "set": graph["source"],
        "family": graph["primary_workflow"],
        "task": graph["task_id"],
        "model": graph.get("agent_model"),
        "reward": graph.get("reward"),
        "task_type": graph.get("task_type"),
        "nodes": nodes,
        "edges": [[index[e["source"]], index[e["target"]], EDGE[e["kind"]]] for e in graph["edges"]],
        "boxes": [
            {"motif": labels[i["motif"]], "attribute": i["attribute"], "from": index[i["start"]], "to": index[i["end"]]}
            for i in instances
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--graphs", type=Path, required=True)
    parser.add_argument(
        "--behavior-motifs", type=Path, required=True, help="the directory behavior_motifs.py build wrote"
    )
    parser.add_argument("--distance", type=Path, required=True)
    parser.add_argument("--label", action="append", default=[], metavar="ID=LABEL")
    parser.add_argument("--reference", default="production")
    parser.add_argument("--highlight", help="The evaluation set this report is about")
    parser.add_argument("--prefer-model", default="gpt-4.1-mini")
    parser.add_argument("--insights", type=Path, help="NeMo Compass insights.yml (or JSON) for the reference traces")
    parser.add_argument("--session-map", type=Path, help="JSON map from Compass trace id to graph trace id")
    parser.add_argument("--frustration", type=Path, help="frustration.json from examples/score_frustration.py")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    labels = dict(item.split("=", 1) for item in args.label)
    table = json.loads((args.behavior_motifs / "behavior-motifs.json").read_text())
    distance = json.loads(args.distance.read_text())
    order = list(labels)
    graphs = {s: _load(args.graphs / f"{s}.jsonl") for s in order}
    found = {s: {r["trace_id"]: r["instances"] for r in _load(args.behavior_motifs / f"{s}.jsonl")} for s in order}
    arms = [s for s in order if s != args.reference]
    presence = {s: behavior_motifs.presence_keys(args.behavior_motifs, s) for s in order}
    for category in table["categories"]:
        category["sets"] = {k: v for k, v in category["sets"].items() if k in order}
    motif_label = {c["id"]: c["label"] for c in table["categories"]}
    motifs = [c for c in table["categories"] if c["parent"] is None]
    totals = {s: len(graphs[s]) for s in order}

    # --- coverage matrix
    columns = [{"id": f"motif:{m['id']}", "label": m["label"], "type": "motif"} for m in motifs]
    columns += [{"id": f"dim:{d}", "label": label, "type": "dimension"} for d, label in DIMENSIONS]
    cells: dict[str, dict[str, dict[str, list[int]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: [0, 0]))
    )
    for s in order:
        for g in graphs[s]:
            fam = g["primary_workflow"]
            present = {f"motif:{i['motif']}" for i in found[s][g["trace_id"]]} | {
                f"dim:{d}" for d in _dimension_hits(g)
            }
            for col in columns:
                cell = cells[fam][col["id"]][s]
                cell[1] += 1
                cell[0] += col["id"] in present
    families = sorted(
        {g["primary_workflow"] for s in order for g in graphs[s]},
        key=lambda f: -sum(1 for g in graphs[args.reference] if g["primary_workflow"] == f),
    )
    matrix = {f: {c["id"]: {s: cells[f][c["id"]][s] for s in order} for c in columns} for f in families}

    # --- statistics and distance
    stat_rows = []
    first = distance[arms[0]]["statistics"]
    for key in first:
        stat_rows.append(
            {
                "key": key,
                "reference": first[key]["reference_mean"],
                "arms": {
                    a: {
                        "mean": distance[a]["statistics"][key]["evaluation_mean"],
                        "sd": distance[a]["statistics"][key]["wasserstein_in_reference_sd"],
                    }
                    for a in arms
                },
            }
        )
    dist = {
        a: {
            k: distance[a]["wl_mmd"][k]
            for k in (
                "mmd2",
                "null_median",
                "null_95th",
                "evaluation_bootstrap_5_95",
                "ratio_to_null_median",
                "evaluation_size",
            )
        }
        for a in arms
    }

    # --- example traces
    def pick(pool: list[dict], count: int, prefer: str = "") -> list[dict]:
        pool = sorted(pool, key=lambda g: g["trace_id"])
        favoured = [g for g in pool if prefer and prefer in str(g.get("agent_model", ""))] or pool
        if not favoured:
            return []
        middle = stats.median(_size(g) for g in favoured)
        return sorted(favoured, key=lambda g: abs(_size(g) - middle))[:count]

    chosen: dict[str, dict] = {}
    for fam in families:
        for s in order:
            pool = [g for g in graphs[s] if g["primary_workflow"] == fam]
            for g in pick(pool, 2 if s == args.reference else 3, args.prefer_model if s == args.reference else ""):
                chosen[g["trace_id"]] = g

    # --- where the sets differ (information only)
    gaps = []
    for category in table["categories"]:
        ref_rate = category["sets"][args.reference]["conversations"] / totals[args.reference]
        rates = {a: category["sets"][a]["conversations"] / totals[a] for a in arms}
        if ref_rate >= 0.05 and any(rates[a] < ref_rate / 2 for a in arms):
            gaps.append(
                {
                    "type": "motif",
                    "key": category["id"],
                    "label": category["label"],
                    "reference": ref_rate,
                    "arms": rates,
                }
            )
    ref_total = totals[args.reference]
    for fam in families:
        ref_n = sum(1 for g in graphs[args.reference] if g["primary_workflow"] == fam)
        arm_n = {a: sum(1 for g in graphs[a] if g["primary_workflow"] == fam) for a in arms}
        if ref_n / ref_total >= 0.05 and any(n == 0 for n in arm_n.values()):
            gaps.append(
                {
                    "type": "workflow",
                    "key": fam,
                    "reference": ref_n / ref_total,
                    "arms": {a: arm_n[a] / totals[a] for a in arms},
                    "counts": arm_n,
                }
            )
    for gap in gaps:
        if gap["type"] != "motif":
            gap["example"] = next(
                (
                    g["trace_id"]
                    for g in pick(
                        [g for g in graphs[args.reference] if g["primary_workflow"] == gap["key"]], 1, args.prefer_model
                    )
                ),
                None,
            )
            continue
        pool = [g for g in graphs[args.reference] if gap["key"] in presence[args.reference][g["trace_id"]]]
        example = pick(pool, 1, args.prefer_model)
        if example:
            chosen[example[0]["trace_id"]] = example[0]
            gap["example"] = example[0]["trace_id"]

    # --- the two plots, and every conversation they point at
    insights = []
    if args.insights:
        mapping = json.loads(args.session_map.read_text()) if args.session_map else {}
        known = {g["trace_id"] for g in graphs[args.reference]}
        insights = insight_module.load_insights(args.insights, mapping, known)
    frustration = json.loads(args.frustration.read_text()) if args.frustration else None
    plots = plot_data.compute(
        graphs,
        presence,
        args.reference,
        arms,
        insights=insights,
        frustration=frustration,
        behaviors=[(c["id"], c["label"][0].lower() + c["label"][1:]) for c in table["categories"]],
    )
    every = {g["trace_id"]: g for s in order for g in graphs[s]}
    for run in plots["runs"]:
        for key in (run["id"], run["nearest"]):
            if key:
                chosen[key] = every[key]
    for area in plots["regions"]["areas"]:
        for key in area["typical"]:
            chosen[key] = every[key]
    for item in plots["insights"]:
        for key in item["evidence"]:
            chosen[key] = every[key]
    for area in plots["regions"]["areas"]:
        for quote in area.get("frustration", {}).get("quotes", []):
            chosen[quote["id"]] = every[quote["id"]]

    traces = [compact_trace(g, found[g["source"]][g["trace_id"]], motif_label) for g in chosen.values()]
    data = {
        "schema": SCHEMA,
        "sets": [
            {
                "id": s,
                "label": labels[s],
                "role": "reference" if s == args.reference else "evaluation",
                "conversations": totals[s],
            }
            for s in order
        ],
        "highlight": args.highlight or (arms[-1] if arms else None),
        "reference_models": dict(Counter(str(g.get("agent_model")) for g in graphs[args.reference])),
        "statistics": stat_rows,
        "distance": dist,
        "columns": columns,
        "families": families,
        "matrix": matrix,
        "gaps": gaps,
        "traces": traces,
        "plots": plots,
        "behaviors": table,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(
        f"wrote {args.out} ({args.out.stat().st_size / 1024:.0f} KB): {len(traces)} traces, {len(gaps)} differences, {len(families)} workflow families"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

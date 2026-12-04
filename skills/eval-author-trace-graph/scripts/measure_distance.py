#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Measure how far each evaluation arm is from the reference set.

  measure_distance.py --graphs DIR --behavior-motifs DIR --reference production \\
      --arm baseline --arm usersim --out DIR [--reference-model SUBSTRING]

Needs the outputs of build_corpus.py and behavior_motifs.py build. Prints the tables and
writes distance.json. --reference-model keeps only reference conversations whose
agent model contains the text (for example the agent under test).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import behavior_motifs  # noqa: E402
import distance  # noqa: E402


def load(directory: Path, name: str) -> tuple[list[dict], dict[str, set[str]]]:
    graphs = [json.loads(line) for line in (directory / f"{name}.jsonl").read_text().splitlines()]
    return graphs, {}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--graphs", type=Path, required=True)
    parser.add_argument(
        "--behavior-motifs", type=Path, required=True, help="the directory behavior_motifs.py build wrote"
    )
    parser.add_argument("--reference", default="production")
    parser.add_argument("--arm", action="append", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--reference-model", default="")
    args = parser.parse_args(argv)

    reference, _ = load(args.graphs, args.reference)
    if args.reference_model:
        reference = [g for g in reference if args.reference_model in str(g.get("agent_model", ""))]
    presence = {args.reference: behavior_motifs.presence_keys(args.behavior_motifs, args.reference)}
    arms = {}
    for arm in args.arm:
        arms[arm], _ = load(args.graphs, arm)
        presence[arm] = behavior_motifs.presence_keys(args.behavior_motifs, arm)

    featurizer = distance.WLFeatures()
    ref_vec = [featurizer.vector(g) for g in reference]
    arm_vec = {a: [featurizer.vector(g) for g in gs] for a, gs in arms.items()}
    motif_index: dict[str, int] = {}
    for table in presence.values():
        for keys in table.values():
            for k in keys:
                motif_index.setdefault(k, len(motif_index))

    def points(graphs, vectors, who):
        return [(v, distance._motif_vector(presence[who][g["trace_id"]], motif_index)) for g, v in zip(graphs, vectors)]

    ref_pts = points(reference, ref_vec, args.reference)
    result: dict = {"reference": {"conversations": len(reference), "model_filter": args.reference_model or "all"}}
    for arm, graphs in arms.items():
        row: dict = {"conversations": len(graphs)}
        row["statistics"] = distance.compare_statistics(reference, graphs)
        row["wl_mmd"] = distance.wl_mmd(ref_vec, arm_vec[arm])
        row["thrash"] = distance.thrash(graphs)
        arm_pts = points(graphs, arm_vec[arm], arm)
        families = distance.by_key(reference, lambda g: g["primary_workflow"])
        by_family = {}
        for family, members in sorted(families.items(), key=lambda kv: -len(kv[1])):
            idx_ref = [i for i, g in enumerate(reference) if g["primary_workflow"] == family]
            idx_arm = [i for i, g in enumerate(graphs) if g["primary_workflow"] == family]
            entry = {"reference": len(idx_ref), "evaluation": len(idx_arm)}
            if idx_arm and len(idx_ref) > 6:
                entry.update(distance.coverage_precision([ref_pts[i] for i in idx_ref], [arm_pts[i] for i in idx_arm]))
            else:
                entry.update({"coverage": 0.0 if not idx_arm else float("nan"), "precision": float("nan")})
            by_family[family] = entry
        row["by_workflow"] = by_family
        result[arm] = row
    result["reference_thrash"] = distance.thrash(reference)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "distance.json").write_text(json.dumps(result, indent=2, default=lambda x: None) + "\n")

    print(f"reference: {len(reference)} conversations (model filter: {args.reference_model or 'all'})")
    stats = list(next(iter(arms)) and result[next(iter(arms))]["statistics"])
    print(f"\n{'statistic':<20}{'ref mean':>10}" + "".join(f"{a + ' mean':>16}{'W1 (ref sd)':>13}" for a in arms))
    for s in stats:
        line = f"{s:<20}{result[next(iter(arms))]['statistics'][s]['reference_mean']:>10.2f}"
        for a in arms:
            e = result[a]["statistics"][s]
            line += f"{e['evaluation_mean']:>16.2f}{e['wasserstein_in_reference_sd']:>13.2f}"
        print(line)
    print("\nWL graph kernel, MMD squared (smaller is closer). Null = reference samples of the same size.")
    for a in arms:
        m = result[a]["wl_mmd"]
        print(
            f"  {a:<10} {m['mmd2']:.4f}  bootstrap 5-95% [{m['evaluation_bootstrap_5_95'][0]:.4f}, {m['evaluation_bootstrap_5_95'][1]:.4f}]  "
            f"null median {m['null_median']:.4f}, 95th {m['null_95th']:.4f}  ({m['ratio_to_null_median']:.1f}x null)"
        )
    print("\nCoverage (reference regions with an eval nearby) and precision (evals inside the reference), by workflow:")
    print(f"{'workflow':<34}{'ref':>5}" + "".join(f"{a + ' n':>11}{'cover':>8}{'prec':>7}" for a in arms))
    names = [f for f in result[next(iter(arms))]["by_workflow"]]
    for f in names:
        line = f"{f:<34}{result[next(iter(arms))]['by_workflow'][f]['reference']:>5}"
        for a in arms:
            e = result[a]["by_workflow"][f]
            c = "--" if e["coverage"] != e["coverage"] else f"{100 * e['coverage']:.0f}%"
            p = "--" if e["precision"] != e["precision"] else f"{100 * e['precision']:.0f}%"
            line += f"{e['evaluation']:>11}{c:>8}{p:>7}"
        print(line)
    print("\nWork beyond what was needed (calls >= 2x distinct successful calls, at least 4):")
    print(
        f"  reference {100 * result['reference_thrash']['thrash_share']:.0f}%  "
        + "  ".join(f"{a} {100 * result[a]['thrash']['thrash_share']:.0f}%" for a in arms)
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

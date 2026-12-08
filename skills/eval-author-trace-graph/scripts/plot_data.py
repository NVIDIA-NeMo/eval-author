# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Numbers behind the two plots in the Traces tab. Standard library only.

* The map: every conversation as a point in 2-D. The projection is fitted on the
  reference set only (principal components of the same embedding the coverage
  numbers use), and evaluation runs are placed into it afterwards.
* The quadrant plot: for every evaluation run, how near its nearest reference
  conversations are (same workflow family) and how much work it needed, against the
  reference's own spread per workflow family.

Embedding: ``e = 0.5 * concat(WL features, behavior motif presence)``. Squared Euclidean
distance between two embeddings equals the combined distance used for coverage.
"""

from __future__ import annotations

import math
import random
import statistics
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

import distance

Graph = Mapping[str, Any]
Vector = dict[int, float]
MOTIF_OFFSET = 1_000_000
NEAREST = 5
REGION_COLUMNS, REGION_ROWS = 12, 8
REPRESENTATIVES = 3


def embed(
    graphs_by_set: Mapping[str, Sequence[Graph]], presence: Mapping[str, Mapping[str, set[str]]]
) -> dict[str, list[Vector]]:
    features = distance.WLFeatures()
    index: dict[str, int] = {}
    for table in presence.values():
        for keys in table.values():
            for key in keys:
                index.setdefault(key, len(index))
    out: dict[str, list[Vector]] = {}
    for name, graphs in graphs_by_set.items():
        vectors = []
        for g in graphs:
            vec = {k: 0.5 * v for k, v in features.vector(g).items()}
            for k, v in distance._motif_vector(presence[name][g["trace_id"]], index).items():
                vec[MOTIF_OFFSET + k] = 0.5 * v
            vectors.append(vec)
        out[name] = vectors
    return out


def _norm2(v: Vector) -> float:
    return sum(x * x for x in v.values())


def _sqdist(a: Vector, na: float, b: Vector, nb: float) -> float:
    if len(a) > len(b):
        a, b = b, a
    dot = 0.0
    get = b.get
    for k, x in a.items():
        y = get(k)
        if y is not None:
            dot += x * y
    return max(0.0, na + nb - 2.0 * dot)


# ------------------------------------------------------------------ projection


def _dot(a: Vector, b: Mapping[int, float]) -> float:
    if len(a) > len(b):
        return sum(v * a.get(k, 0.0) for k, v in b.items())
    return sum(v * b.get(k, 0.0) for k, v in a.items())


def _unit(v: Mapping[int, float]) -> Vector:
    n = math.sqrt(sum(x * x for x in v.values())) or 1.0
    return {k: x / n for k, x in v.items()}


def pca(vectors: Sequence[Vector], components: int = 2, iterations: int = 60, seed: int = 11) -> dict[str, Any]:
    """Top principal components of sparse vectors by power iteration."""
    n = len(vectors)
    mean: Vector = {}
    for v in vectors:
        for k, x in v.items():
            mean[k] = mean.get(k, 0.0) + x / n
    total_variance = sum(_norm2(v) for v in vectors) / n - _norm2(mean)
    rng = random.Random(seed)
    keys = sorted({k for v in vectors for k in v})
    axes: list[Vector] = []
    eigenvalues: list[float] = []
    for _ in range(components):
        axis = _unit({k: rng.random() - 0.5 for k in keys})
        value = 0.0
        for _ in range(iterations):
            mean_dot = _dot(mean, axis)
            accumulated: Vector = {}
            weight_sum = 0.0
            for v in vectors:
                c = _dot(v, axis) - mean_dot
                weight_sum += c
                for k, x in v.items():
                    accumulated[k] = accumulated.get(k, 0.0) + c * x
            for k, x in mean.items():
                accumulated[k] = accumulated.get(k, 0.0) - weight_sum * x
            accumulated = {k: x / n for k, x in accumulated.items()}
            for previous in axes:
                overlap = _dot(accumulated, previous)
                for k, x in previous.items():
                    accumulated[k] = accumulated.get(k, 0.0) - overlap * x
            value = math.sqrt(sum(x * x for x in accumulated.values()))
            if value == 0:
                break
            axis = _unit(accumulated)
        axes.append(axis)
        eigenvalues.append(value)
    return {
        "mean": mean,
        "axes": axes,
        "explained": [e / total_variance for e in eigenvalues] if total_variance else [0, 0],
    }


def project(model: Mapping[str, Any], v: Vector) -> list[float]:
    mean = model["mean"]
    return [_dot(v, axis) - _dot(mean, axis) for axis in model["axes"]]


# --------------------------------------------------------------------- nearness


def _median_nearest(distances: list[float]) -> float | None:
    if len(distances) < 3:
        return None
    return statistics.median(sorted(distances)[:NEAREST])


def _quartiles(values: Sequence[float]) -> list[float]:
    ordered = sorted(values)

    def at(q: float) -> float:
        position = q * (len(ordered) - 1)
        low = math.floor(position)
        high = min(low + 1, len(ordered) - 1)
        return ordered[low] + (ordered[high] - ordered[low]) * (position - low)

    return [at(0.25), at(0.5), at(0.75)]


def compute(
    graphs: Mapping[str, Sequence[Graph]],
    presence: Mapping[str, Mapping[str, set[str]]],
    reference: str,
    arms: Sequence[str],
    *,
    seed: int = 5,
    insights: Sequence[Mapping[str, Any]] = (),
    frustration: Mapping[str, Any] | None = None,
    behaviors: Sequence[tuple[str, str]] = (),
) -> dict[str, Any]:
    """``behaviors`` is (presence key, label) for every behavior motif, used to describe the map's areas."""
    ref = list(graphs[reference])
    emb = embed(graphs, presence)
    ref_vecs = emb[reference]
    norms = [_norm2(v) for v in ref_vecs]
    families = sorted(
        {g["primary_workflow"] for g in ref}, key=lambda f: -sum(1 for g in ref if g["primary_workflow"] == f)
    )
    models = sorted({str(g.get("agent_model")) for g in ref})
    by_family: dict[str, list[int]] = defaultdict(list)
    for i, g in enumerate(ref):
        by_family[g["primary_workflow"]].append(i)

    # Projection fitted on the reference only.
    model = pca(ref_vecs)
    ref_xy = [project(model, v) for v in ref_vecs]

    # Leave-one-out nearness inside each workflow family: the scale for "near".
    loo: dict[int, float] = {}
    for members in by_family.values():
        for i in members:
            near = _median_nearest([_sqdist(ref_vecs[i], norms[i], ref_vecs[j], norms[j]) for j in members if j != i])
            if near is not None:
                loo[i] = near

    family_info: dict[str, Any] = {}
    for fam, members in by_family.items():
        values = [loo[i] for i in members if i in loo]
        required = [distance.required_calls(ref[i]) for i in members]
        observed = [ref[i]["counts"]["tool_call"] for i in members]
        family_info[fam] = {
            "n": len(members),
            "required": _quartiles(required),
            "observed": _quartiles(observed),
            "loo": [*_quartiles(values), sorted(values)[int(0.9 * (len(values) - 1))]] if values else None,
        }

    # Evaluation runs.
    points = []
    for arm in arms:
        for g, vec in zip(graphs[arm], emb[arm]):
            n_vec = _norm2(vec)
            members = by_family.get(g["primary_workflow"], [])
            dists = [(_sqdist(vec, n_vec, ref_vecs[j], norms[j]), j) for j in members]
            dists.sort()
            near = _median_nearest([d for d, _ in dists])
            x, y = project(model, vec)
            points.append(
                {
                    "id": g["trace_id"],
                    "set": arm,
                    "family": g["primary_workflow"],
                    "task": g["task_id"],
                    "task_type": g.get("task_type"),
                    "x": round(x, 4),
                    "y": round(y, 4),
                    "near": None if near is None else round(near, 4),
                    "nearest": ref[dists[0][1]]["trace_id"] if dists else None,
                    "required": distance.required_calls(g),
                    "observed": g["counts"]["tool_call"],
                }
            )

    # How well does the 2-D map keep neighbours? Sample reference points.
    rng = random.Random(seed)
    sample = rng.sample(range(len(ref)), min(120, len(ref)))
    k = 10
    overlap = []
    for i in sample:
        true = sorted(
            range(len(ref)), key=lambda j: _sqdist(ref_vecs[i], norms[i], ref_vecs[j], norms[j]) if j != i else 9
        )[:k]
        flat = sorted(
            range(len(ref)),
            key=lambda j: (ref_xy[i][0] - ref_xy[j][0]) ** 2 + (ref_xy[i][1] - ref_xy[j][1]) ** 2 if j != i else 9,
        )[:k]
        overlap.append(len(set(true) & set(flat)) / k)

    # Axis meaning: what each axis correlates with across the reference.
    stats_by_axis = {
        name: [distance.statistics(g)[name] for g in ref]
        for name in ("turns", "tool_calls", "writes", "customer_messages", "errors")
    }
    notes = []
    for axis in (0, 1):
        coords = [xy[axis] for xy in ref_xy]
        best = max(stats_by_axis, key=lambda s: abs(_corr(coords, stats_by_axis[s])))
        notes.append({"statistic": best, "r": round(_corr(coords, stats_by_axis[best]), 2)})

    # Control: pretend a random slice of the reference is an evaluation set.
    validation = _pretend_evaluations(loo, family_info, ref, points, arms, seed)

    area_grid = regions(ref, ref_xy, [(p["x"], p["y"]) for p in points], presence[reference], frustration, behaviors)
    if frustration:
        by_trace = frustration["traces"]
        for point in points:
            entry = by_trace.get(point["id"], {})
            point["frustrated"] = int(entry.get("flagged", 0) > 0)
            point["frustration_max"] = entry.get("max", 0)
    placed = _place_insights(insights, ref, ref_xy, area_grid)
    return {
        "projection": {
            "explained": [round(e, 3) for e in model["explained"]],
            "neighbor_overlap": round(statistics.mean(overlap), 3),
            "neighbors": k,
            "axes": notes,
        },
        "reference": {
            "x": [round(p[0], 3) for p in ref_xy],
            "y": [round(p[1], 3) for p in ref_xy],
            "family": [families.index(g["primary_workflow"]) for g in ref],
            "model": [models.index(str(g.get("agent_model"))) for g in ref],
            "frustrated": [int(frustration["traces"].get(g["trace_id"], {}).get("flagged", 0) > 0) for g in ref]
            if frustration
            else [],
            "families": families,
            "models": models,
        },
        "regions": area_grid,
        "insights": placed,
        "frustration": _frustration_summary(ref, frustration),
        "families": family_info,
        "runs": points,
        "validation": validation,
    }


SHAPE = [
    ("customer_messages", "customer messages"),
    ("tool_calls", "tool calls"),
    ("writes", "write attempts"),
    ("turns", "turns"),
]


def _rates(
    graphs: Sequence[Graph], presence: Mapping[str, set[str]], behaviors: Sequence[tuple[str, str]]
) -> dict[str, float]:
    """Share of conversations with each behavior motif (keys from behavior_motifs.presence_keys)."""
    return {
        key: sum(key in presence[g["trace_id"]] for g in graphs) / len(graphs) if graphs else 0.0
        for key, _ in behaviors
    }


def _words(name: str) -> str:
    return name.replace("_", " ")


def _count(n: float, word: str) -> str:
    return f"{n:g} {word}" if n == 1 else f"{n:g} {word}s"


MIN_FOR_COMPARISON = 8


def describe(members: Sequence[Graph], presence: Mapping[str, set[str]], overall: Mapping[str, Any]) -> dict[str, Any]:
    """Say in plain words what is in an area, compared with the whole reference."""
    n = len(members)
    counts: dict[str, int] = defaultdict(int)
    for g in members:
        counts[g["primary_workflow"]] += 1
    top = sorted(counts.items(), key=lambda kv: -kv[1])
    mixture = ", ".join(f"{_words(f)} ({c})" for f, c in top[:3])
    median = {key: statistics.median(distance.statistics(g)[key] for g in members) for key, _ in SHAPE}
    rates = _rates(members, presence, overall["behaviors"])
    notes = []
    for key, label in overall["behaviors"] if n >= MIN_FOR_COMPARISON else []:
        here, there = rates[key], overall["rates"][key]
        if here - there >= 0.15 and here >= 1.5 * there:
            notes.append(
                (
                    here - there,
                    f"more often than the reference: {label} ({round(100 * here)}% against {round(100 * there)}%)",
                )
            )
        elif there - here >= 0.15 and here <= there / 1.5:
            notes.append(
                (
                    there - here,
                    f"less often than the reference: {label} ({round(100 * here)}% against {round(100 * there)}%)",
                )
            )
    notes = [text for _, text in sorted(notes, reverse=True)[:4]]
    shape = ", ".join(
        _count(median[k], word)
        for k, word in (
            ("customer_messages", "customer message"),
            ("tool_calls", "tool call"),
            ("writes", "write attempt"),
        )
    )
    length = overall["median"]["customer_messages"]
    if median["customer_messages"] >= 1.4 * length:
        pace = "Longer than most reference conversations."
    elif median["customer_messages"] <= length / 1.4:
        pace = "Shorter than most reference conversations."
    else:
        pace = "About the length of a typical reference conversation."
    share = "all" if len(top) == 1 else f"{round(100 * top[0][1] / n)}%"
    total = _count(n, "conversation")
    lead = (
        f"{total}, all of them {_words(top[0][0])}."
        if len(top) == 1
        else f"{total}. The biggest group is {_words(top[0][0])} ({share})."
    )
    if n < MIN_FOR_COMPARISON:
        notes = [f"too few conversations to compare behaviors with the reference ({n})"]
    return {
        "mixture": mixture,
        "median": median,
        "rates": {k: round(v, 3) for k, v in rates.items()},
        "notes": notes,
        "description": f"{lead} A typical one has {shape}. {pace}",
    }


def regions(
    ref: Sequence[Graph],
    ref_xy: Sequence[Sequence[float]],
    run_xy: Sequence[Sequence[float]],
    presence: Mapping[str, set[str]],
    frustration: Mapping[str, Any] | None = None,
    behaviors: Sequence[tuple[str, str]] = (),
) -> dict[str, Any]:
    """Split the map into a coarse grid and pick typical reference conversations for each area.

    A typical conversation is one close to the middle of the area. Within an area the
    picks differ by workflow and agent model where possible, so a reviewer sees variety.
    """
    xs = [p[0] for p in ref_xy] + [p[0] for p in run_xy]
    ys = [p[1] for p in ref_xy] + [p[1] for p in run_xy]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)

    def cell(x: float, y: float) -> tuple[int, int]:
        return (
            min(REGION_COLUMNS - 1, int((x - x0) / ((x1 - x0) or 1) * REGION_COLUMNS)),
            min(REGION_ROWS - 1, int((y - y0) / ((y1 - y0) or 1) * REGION_ROWS)),
        )

    members: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, (x, y) in enumerate(ref_xy):
        members[cell(x, y)].append(i)
    overall = {
        "behaviors": list(behaviors),
        "rates": _rates(ref, presence, behaviors),
        "median": {key: statistics.median(distance.statistics(g)[key] for g in ref) for key, _ in SHAPE},
    }
    areas = []
    for (cx, cy), idx in sorted(members.items()):
        mx = statistics.median(ref_xy[i][0] for i in idx)
        my = statistics.median(ref_xy[i][1] for i in idx)
        ranked = sorted(idx, key=lambda i: (ref_xy[i][0] - mx) ** 2 + (ref_xy[i][1] - my) ** 2)
        picked: list[int] = []
        seen: set[tuple[str, str]] = set()
        for i in ranked:
            key = (ref[i]["primary_workflow"], str(ref[i].get("agent_model")))
            if key not in seen:
                picked.append(i)
                seen.add(key)
            if len(picked) == REPRESENTATIVES:
                break
        for i in ranked:
            if len(picked) == REPRESENTATIVES:
                break
            if i not in picked:
                picked.append(i)
        counts: dict[str, int] = defaultdict(int)
        for i in idx:
            counts[ref[i]["primary_workflow"]] += 1
        extra: dict[str, Any] = {}
        if frustration:
            flagged = [
                (frustration["traces"][ref[i]["trace_id"]], ref[i]["trace_id"])
                for i in idx
                if frustration["traces"].get(ref[i]["trace_id"], {}).get("flagged", 0) > 0
            ]
            quotes = [
                {
                    "id": trace,
                    "message": entry["top"][0]["message"],
                    "score": entry["top"][0]["score"],
                    "text": entry["top"][0]["text"],
                }
                for entry, trace in sorted(flagged, key=lambda pair: -pair[0]["max"])[:3]
                if entry["top"]
            ]
            extra["frustration"] = {
                "flagged": len(flagged),
                "rate": round(len(flagged) / len(idx), 3),
                "quotes": quotes,
            }
        areas.append(
            {
                "cx": cx,
                "cy": cy,
                "n": len(idx),
                **extra,
                "families": dict(sorted(counts.items(), key=lambda kv: -kv[1])[:3]),
                "typical": [ref[i]["trace_id"] for i in picked],
                **describe([ref[i] for i in idx], presence, overall),
            }
        )
    return {"columns": REGION_COLUMNS, "rows": REGION_ROWS, "x": [x0, x1], "y": [y0, y1], "areas": areas}


def _frustration_summary(ref: Sequence[Graph], frustration: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not frustration:
        return None
    flagged = sum(1 for g in ref if frustration["traces"].get(g["trace_id"], {}).get("flagged", 0) > 0)
    return {
        "overall_rate": round(flagged / len(ref), 3) if ref else 0,
        "flagged_conversations": flagged,
        "threshold": frustration.get("threshold"),
        "encoder": frustration.get("encoder"),
        "messages": frustration.get("messages"),
        "scored": frustration.get("scored"),
    }


def _place_insights(
    insights: Sequence[Mapping[str, Any]],
    ref: Sequence[Graph],
    ref_xy: Sequence[Sequence[float]],
    area_grid: dict[str, Any],
) -> list[dict[str, Any]]:
    """Put each insight's evidence conversations on the map and list insights per area."""
    if not insights:
        return []
    position = {g["trace_id"]: ref_xy[i] for i, g in enumerate(ref)}
    (x0, x1), (y0, y1) = area_grid["x"], area_grid["y"]

    def area_of(x: float, y: float) -> tuple[int, int]:
        return (
            min(REGION_COLUMNS - 1, max(0, int((x - x0) / ((x1 - x0) or 1) * REGION_COLUMNS))),
            min(REGION_ROWS - 1, max(0, int((y - y0) / ((y1 - y0) or 1) * REGION_ROWS))),
        )

    import insights as insight_module  # local import keeps the module optional

    placed = insight_module.place(insights, position, area_of)
    per_area: dict[tuple[int, int], list[str]] = defaultdict(list)
    for item in placed:
        for point in item["points"]:
            key = (point["cx"], point["cy"])
            if item["id"] not in per_area[key]:
                per_area[key].append(item["id"])
    index = {(a["cx"], a["cy"]): a for a in area_grid["areas"]}
    for key, ids in per_area.items():
        if key in index:
            index[key]["insights"] = ids
    return placed


def _corr(a: Sequence[float], b: Sequence[float]) -> float:
    ma, mb = statistics.mean(a), statistics.mean(b)
    num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    den = math.sqrt(sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b))
    return num / den if den else 0.0


def _pretend_evaluations(loo, family_info, ref, points, arms, seed) -> dict[str, Any]:
    """If reference conversations are treated as an evaluation set they should look near."""
    rng = random.Random(seed)
    pool = [(i, v) for i, v in loo.items()]
    out: dict[str, Any] = {"pretend": {}, "arms": {}}
    for size in sorted({sum(1 for p in points if p["set"] == a) for a in arms}):
        if size > len(pool) or size == 0:
            continue
        medians, beyond = [], []
        for _ in range(300):
            draw = rng.sample(pool, size)
            medians.append(statistics.median(v for _, v in draw))
            beyond.append(sum(v > family_info[ref[i]["primary_workflow"]]["loo"][3] for i, v in draw) / size)
        medians.sort()
        beyond.sort()
        out["pretend"][str(size)] = {
            "median_near_5_50_95": [medians[15], medians[150], medians[285]],
            "share_beyond_p90_5_50_95": [beyond[15], beyond[150], beyond[285]],
        }
    for arm in arms:
        runs = [p for p in points if p["set"] == arm and p["near"] is not None]
        judged = [p for p in runs if family_info.get(p["family"], {}).get("loo")]
        out["arms"][arm] = {
            "runs": len([p for p in points if p["set"] == arm]),
            "with_reference": len(runs),
            "median_near": statistics.median(p["near"] for p in runs) if runs else None,
            "share_beyond_p90": sum(p["near"] > family_info[p["family"]]["loo"][3] for p in judged) / len(judged)
            if judged
            else None,
        }
    return out

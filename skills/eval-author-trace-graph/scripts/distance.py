# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Distances between a reference set of conversation graphs and an evaluation set.

Standard library only. Four measurements, each answering a different question:

* ``statistics``  How do simple shape measures differ (turns, calls, longest run of
  calls between customer messages, writes)? 1-D Wasserstein distance, also expressed
  in reference standard deviations so different statistics can be compared.
* ``wl_mmd``      One headline number: the Weisfeiler-Lehman graph kernel's maximum
  mean discrepancy, with a size-matched null from the reference set itself.
* ``coverage``    Missing and fake. For each workflow family: the share of reference
  conversations that have an evaluation conversation nearby (coverage), and the
  share of evaluation conversations that sit inside the reference (precision).
* ``thrash``      Observed work against the work the conversation needed.
"""

from __future__ import annotations

import math
import random
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

Graph = Mapping[str, Any]
Vector = dict[int, float]


# ------------------------------------------------------------------ statistics


def statistics(graph: Graph) -> dict[str, float]:
    nodes = graph["nodes"]
    calls_between_users, run = [], 0
    for node in nodes:
        if node["kind"] == "user":
            calls_between_users.append(run)
            run = 0
        elif node["kind"] == "tool_call":
            run += 1
    calls_between_users.append(run)
    counts = graph["counts"]
    return {
        "turns": float(graph["turns"]),
        "customer_messages": float(counts["user"]),
        "agent_turns": float(counts["agent"]),
        "tool_calls": float(counts["tool_call"]),
        "writes": float(sum(n["label"] == "tool:write" for n in nodes)),
        "distinct_tools": float(len({n.get("tool") for n in nodes if n["kind"] == "tool_call"})),
        "errors": float(counts["result_error"]),
        "longest_call_run": float(max(calls_between_users)),
    }


def wasserstein1(a: Sequence[float], b: Sequence[float]) -> float:
    """Area between the two empirical distribution functions."""
    if not a or not b:
        return float("nan")
    xs, ys = sorted(a), sorted(b)
    points = sorted(set(xs) | set(ys))
    total, i, j = 0.0, 0, 0
    for left, right in zip(points, points[1:]):
        while i < len(xs) and xs[i] <= left:
            i += 1
        while j < len(ys) and ys[j] <= left:
            j += 1
        total += abs(i / len(xs) - j / len(ys)) * (right - left)
    return total


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else float("nan")


def _std(values: Sequence[float]) -> float:
    m = _mean(values)
    return math.sqrt(sum((v - m) ** 2 for v in values) / len(values)) if values else float("nan")


def compare_statistics(reference: Sequence[Graph], evaluation: Sequence[Graph]) -> dict[str, dict[str, float]]:
    ref = [statistics(g) for g in reference]
    ev = [statistics(g) for g in evaluation]
    out: dict[str, dict[str, float]] = {}
    for key in ref[0]:
        r, e = [s[key] for s in ref], [s[key] for s in ev]
        spread = _std(r) or 1.0
        w = wasserstein1(r, e)
        out[key] = {
            "reference_mean": _mean(r),
            "evaluation_mean": _mean(e),
            "wasserstein": w,
            "wasserstein_in_reference_sd": w / spread,
        }
    return out


# --------------------------------------------------------------- WL graph kernel


class WLFeatures:
    """Weisfeiler-Lehman subtree features over labelled, directed, typed edges.

    Label ids are shared across every graph this object featurizes so vectors are
    comparable. Vectors are scaled to unit length, so the kernel is cosine
    similarity and does not simply reward longer conversations.
    """

    def __init__(self, iterations: int = 3) -> None:
        self.iterations = iterations
        self.ids: dict[str, int] = {}

    def _id(self, signature: str) -> int:
        return self.ids.setdefault(signature, len(self.ids))

    def vector(self, graph: Graph) -> Vector:
        labels = {n["id"]: n["label"] for n in graph["nodes"]}
        incoming: dict[str, list[tuple[str, str]]] = defaultdict(list)
        outgoing: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for e in graph["edges"]:
            outgoing[e["source"]].append((e["kind"], e["target"]))
            incoming[e["target"]].append((e["kind"], e["source"]))
        counts: Counter[int] = Counter(self._id(f"0|{label}") for label in labels.values())
        for step in range(1, self.iterations + 1):
            updated = {}
            for node_id, label in labels.items():
                around = sorted(
                    [f">{k}:{labels[t]}" for k, t in outgoing[node_id]]
                    + [f"<{k}:{labels[s]}" for k, s in incoming[node_id]]
                )
                updated[node_id] = f"{step}|{label}|{','.join(around)}"
            labels = updated
            counts.update(self._id(signature) for signature in labels.values())
        norm = math.sqrt(sum(v * v for v in counts.values())) or 1.0
        return {k: v / norm for k, v in counts.items()}


def _add(into: Vector, vector: Vector, sign: float = 1.0) -> None:
    for key, value in vector.items():
        into[key] = into.get(key, 0.0) + sign * value


def _sq_distance(a: Vector, b: Vector) -> float:
    keys = set(a) | set(b)
    return sum((a.get(k, 0.0) - b.get(k, 0.0)) ** 2 for k in keys)


def _scaled(vector: Vector, factor: float) -> Vector:
    return {k: v * factor for k, v in vector.items()}


def wl_mmd(
    reference: Sequence[Vector], evaluation: Sequence[Vector], *, repeats: int = 300, seed: int = 7
) -> dict[str, Any]:
    """MMD squared with a linear kernel on unit vectors, plus a size-matched null.

    The null draws evaluation-sized samples from the reference and compares each with
    the rest of the reference. A real evaluation set whose MMD sits inside that range
    is no farther from the reference than another reference sample would be.
    """
    rng = random.Random(seed)
    total: Vector = {}
    for v in reference:
        _add(total, v)
    n, m = len(reference), len(evaluation)
    ref_mean = _scaled(total, 1 / n)
    eval_sum: Vector = {}
    for v in evaluation:
        _add(eval_sum, v)
    observed = _sq_distance(ref_mean, _scaled(eval_sum, 1 / m))

    null = []
    for _ in range(repeats):
        picked = rng.sample(range(n), m)
        subset: Vector = {}
        for i in picked:
            _add(subset, reference[i])
        rest = dict(total)
        _add(rest, subset, -1.0)
        null.append(_sq_distance(_scaled(rest, 1 / (n - m)), _scaled(subset, 1 / m)))
    null.sort()

    boot = []
    for _ in range(repeats):
        subset = {}
        for _ in range(m):
            _add(subset, evaluation[rng.randrange(m)])
        boot.append(_sq_distance(ref_mean, _scaled(subset, 1 / m)))
    boot.sort()

    def pct(values: list[float], q: float) -> float:
        return values[min(len(values) - 1, int(q * len(values)))]

    return {
        "mmd2": observed,
        "evaluation_bootstrap_5_95": [pct(boot, 0.05), pct(boot, 0.95)],
        "null_median": pct(null, 0.5),
        "null_95th": pct(null, 0.95),
        "ratio_to_null_median": observed / pct(null, 0.5) if pct(null, 0.5) else float("nan"),
        "reference_size": n,
        "evaluation_size": m,
    }


# ------------------------------------------------------------- missing and fake


def _motif_vector(presence: Iterable[str], index: dict[str, int]) -> Vector:
    keys = {index[k] for k in presence if k in index}
    norm = math.sqrt(len(keys)) or 1.0
    return {k: 1.0 / norm for k in keys}


def _cosine_distance(a: Vector, b: Vector) -> float:
    if not a and not b:
        return 0.0
    if len(a) > len(b):
        a, b = b, a
    return 1.0 - sum(v * b.get(k, 0.0) for k, v in a.items())


def combined_distance(a: tuple[Vector, Vector], b: tuple[Vector, Vector]) -> float:
    """Half graph-shape distance, half motif-presence distance."""
    return 0.5 * _cosine_distance(a[0], b[0]) + 0.5 * _cosine_distance(a[1], b[1])


def coverage_precision(
    reference: Sequence[tuple[Vector, Vector]], evaluation: Sequence[tuple[Vector, Vector]], k: int = 5
) -> dict[str, float]:
    """Density-and-coverage style measures (Naeem et al.).

    Each reference point gets a ball whose radius is the distance to its k-th nearest
    reference neighbour. Coverage is the share of reference points whose ball holds at
    least one evaluation point (a reference region with an evaluation nearby).
    Precision is the share of evaluation points that fall inside any reference ball
    (an evaluation conversation production also does).
    """
    if len(reference) <= k or not evaluation:
        return {"coverage": float("nan"), "precision": float("nan")}
    radii = []
    for i, point in enumerate(reference):
        ds = sorted(combined_distance(point, other) for j, other in enumerate(reference) if j != i)
        radii.append(ds[k - 1])
    covered = sum(any(combined_distance(r, e) <= radii[i] for e in evaluation) for i, r in enumerate(reference))
    inside = sum(any(combined_distance(r, e) <= radii[i] for i, r in enumerate(reference)) for e in evaluation)
    return {"coverage": covered / len(reference), "precision": inside / len(evaluation)}


# ----------------------------------------------------------------------- thrash


def required_calls(graph: Graph) -> int:
    """Distinct successful tool calls: a rough measure of the work the conversation needed.

    Errored calls and repeats of an identical call do not count, so retries and
    re-reads do not raise the bar.
    """
    results = {e["source"]: e["target"] for e in graph["edges"] if e["kind"] == "returns"}
    label = {n["id"]: n["label"] for n in graph["nodes"]}
    seen = set()
    for node in graph["nodes"]:
        if node["kind"] != "tool_call":
            continue
        result = results.get(node["id"])
        if result and label[result] == "result:error":
            continue
        seen.add(
            (
                node.get("tool"),
                repr(sorted((node.get("arguments") or {}).items()))
                if isinstance(node.get("arguments"), dict)
                else repr(node.get("arguments")),
            )
        )
    return len(seen)


def thrash(graphs: Sequence[Graph], ratio: float = 2.0, minimum: int = 4) -> dict[str, Any]:
    rows = []
    for g in graphs:
        observed, needed = g["counts"]["tool_call"], required_calls(g)
        rows.append((g["trace_id"], observed, needed))
    over = [r for r in rows if r[1] >= minimum and r[1] >= ratio * max(r[2], 1)]
    return {
        "conversations": len(rows),
        "mean_observed_calls": _mean([r[1] for r in rows]),
        "mean_required_calls": _mean([r[2] for r in rows]),
        "thrash_share": len(over) / len(rows) if rows else float("nan"),
        "examples": sorted(over, key=lambda r: r[2] - r[1])[:5],
    }


def by_key(graphs: Iterable[Graph], key: Callable[[Graph], str]) -> dict[str, list[Graph]]:
    out: dict[str, list[Graph]] = defaultdict(list)
    for g in graphs:
        out[key(g)].append(g)
    return out

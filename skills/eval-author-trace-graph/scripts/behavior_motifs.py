#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Behavior motifs: what the agent does in conversations, found by clustering the reference traces.

  behavior_motifs.py types --graphs OUT --out OUT/behavior-types.json
  (the agent running the skill names the types in OUT/behavior-names.json; see references/behavior-motifs.md)
  behavior_motifs.py build --graphs OUT --names OUT/behavior-names.json [--audit AUDIT.md] --out OUT/behavior-motifs

1. An *exchange* is one customer turn with the agent's response and tool calls that follow it, up to the next
   customer turn. Exchanges are clustered by what the customer and the agent said (opening and closing sentences,
   with ids, amounts, numbers, emails and links masked), on the reference set only.
2. ``types`` writes the clusters with example exchanges. The LLM groups them under names, each with a kind,
   a description and the audit items that already cover it. A named group is a *behavior motif*.
3. ``build`` labels every exchange of every set with its motif (exchanges of evaluation sets take the nearest
   reference cluster) and measures tool mechanics on each exchange: write error, lookup error, repeated write,
   long tool chain. A motif and attribute pair becomes its own row when it is in at least MIN_SUPPORT of
   reference conversations and those conversations end in a transfer to a human at a different rate. Benchmark
   scores and golden answers are never read: the reference traces stand in for production, which has neither.

``build`` writes ``behavior-motifs.json`` (the table the Traces tab shows) and ``<set>.jsonl`` (which motifs each
conversation contains, and where), which the distance and plot steps read. Standard library only. Information
only: nothing here is a check.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

Graph = dict[str, Any]
Vector = dict[str, float]

SCHEMA = 1
THRESHOLD = 0.12
REACH = 0.1
MIN_DF = 8
MAX_DF_SHARE = 0.4
MIN_TYPE_SHARE = 0.003
CENTER_TERMS = 80
PASSES = 3
EXAMPLES = 3
TEXT_CHARS = 200
LONG_CHAIN = 5
MIN_SUPPORT = 0.02
TRANSFER_CHANGE = 0.05
OTHER = "other"
ATTRIBUTES = ("write error", "lookup error", "repeated write", "long tool chain")
KINDS = ("expected", "complexity", "error", "violation", "failure")

_URL = re.compile(r"https?://\S+")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
_MONEY = re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?")
_ID = re.compile(r"#?\b(?=[\w-]*\d)[\w-]{5,}\b")
_NUMBER = re.compile(r"\b\d[\d,.:/-]*\b")
_WORD = re.compile(r"[a-z][a-z']*")
_SENTENCE = re.compile(r"(?<=[.!?:])\s+|\n+")


class MotifError(ValueError):
    """The graphs, names or audit file are not usable."""


# ------------------------------------------------------------------ text


def clean(text: str) -> str:
    """Placeholders for the parts of a message that differ between conversations but not in meaning."""
    text = _URL.sub(" linkval ", text)
    text = _EMAIL.sub(" emailaddr ", text)
    text = _MONEY.sub(" moneyamt ", text)
    text = _ID.sub(" idval ", text)
    return _NUMBER.sub(" numval ", text.replace("’", "'")).lower()


def key_text(text: str) -> str:
    """The opening and closing sentences, which say what a message does; the middle is mostly detail."""
    parts = [p.strip(" -*•\t") for p in _SENTENCE.split(text) if p.strip(" -*•\t")]
    if not parts:
        return ""
    chosen = [parts[0]] + ([parts[-1]] if len(parts) > 1 else [])
    return " ".join(chosen) + (" questionmark" if "?" in text else "")


def terms(text: str) -> list[str]:
    words = _WORD.findall(clean(key_text(text)))
    return words + [f"{a} {b}" for a, b in zip(words, words[1:])]


def vectorize(documents: Sequence[Sequence[str]], weights: Sequence[int]) -> tuple[list[Vector], dict[str, float]]:
    n = sum(weights)
    df: Counter[str] = Counter()
    for doc, w in zip(documents, weights):
        for term in set(doc):
            df[term] += w
    idf = {t: math.log(n / c) for t, c in df.items() if MIN_DF <= c <= MAX_DF_SHARE * n}
    return [vector(doc, idf) for doc in documents], idf


def vector(doc: Sequence[str], idf: Mapping[str, float]) -> Vector:
    counts = Counter(t for t in doc if t in idf)
    raw = {t: (1 + math.log(c)) * idf[t] for t, c in counts.items()}
    norm = math.sqrt(sum(v * v for v in raw.values())) or 1.0
    return {t: v / norm for t, v in raw.items()}


def centroid(members: Iterable[Vector]) -> Vector:
    total: dict[str, float] = defaultdict(float)
    for item in members:
        for term, weight in item.items():
            total[term] += weight
    top = sorted(total.items(), key=lambda kv: -kv[1])[:CENTER_TERMS]
    norm = math.sqrt(sum(v * v for _, v in top)) or 1.0
    return {t: v / norm for t, v in top}


def assign(vectors: Sequence[Vector], centers: Sequence[Vector]) -> list[tuple[int, float]]:
    """Best center and its cosine for every vector, through an index from term to centers."""
    index: dict[str, list[tuple[int, float]]] = defaultdict(list)
    for c, center in enumerate(centers):
        for term, weight in center.items():
            index[term].append((c, weight))
    result = []
    for item in vectors:
        scores: dict[int, float] = defaultdict(float)
        for term, weight in item.items():
            for c, cw in index.get(term, ()):
                scores[c] += weight * cw
        result.append(max(scores.items(), key=lambda kv: kv[1]) if scores else (-1, 0.0))
    return result


def cluster(vectors: Sequence[Vector], weights: Sequence[int], threshold: float) -> list[list[int]]:
    """Leader clustering, most common first, then recenter on the cluster centers and reassign.
    Returns member positions, biggest (by weight) first."""
    leaders: list[Vector] = []
    members: list[list[int]] = []
    index: dict[str, list[int]] = defaultdict(list)
    for i in sorted(range(len(vectors)), key=lambda k: -weights[k]):
        scores: dict[int, float] = defaultdict(float)
        for term, weight in vectors[i].items():
            for c in index.get(term, ()):
                scores[c] += weight * leaders[c].get(term, 0.0)
        best = max(scores.items(), key=lambda kv: kv[1]) if scores else (-1, 0.0)
        if best[1] >= threshold:
            members[best[0]].append(i)
        else:
            leaders.append(vectors[i])
            members.append([i])
            for term in vectors[i]:
                index[term].append(len(leaders) - 1)
    for _ in range(PASSES):
        centers = [centroid(vectors[i] for i in group) for group in members]
        grouped: dict[int, list[int]] = defaultdict(list)
        for i, (c, score) in enumerate(assign(vectors, centers)):
            grouped[c if score >= threshold else -1 - i].append(i)
        members = list(grouped.values())
    return sorted(members, key=lambda group: -sum(weights[i] for i in group))


# ------------------------------------------------------------------ exchanges


def exchanges(graph: Graph) -> list[dict[str, Any]]:
    """Customer turns with what the agent said and did before the customer spoke again."""
    out: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for node in graph["nodes"]:
        if node["kind"] == "user" or current is None:
            current = {
                "customer": (node.get("text") or "") if node["kind"] == "user" else "",
                "agent": [],
                "calls": [],
                "errors": [],
                "start": node["id"],
            }
            out.append(current)
        current["end"] = node["id"]
        if node["kind"] == "agent" and (node.get("text") or "").strip():
            current["agent"].append(node["text"])
        elif node["kind"] == "tool_call":
            current["calls"].append((node.get("tool") or "", node["label"].removeprefix("tool:")))
        elif node["kind"] == "tool_result" and node["label"] == "result:error":
            current["errors"].append(node.get("tool") or "")
    return out


def exchange_terms(exchange: Mapping[str, Any]) -> list[str]:
    """What the customer and the agent said. Tool calls are left out: they are attributes, measured afterwards."""
    said = [f"c:{t}" for t in terms(exchange["customer"])] if exchange["customer"] else ["c:none"]
    said += [f"a:{t}" for t in terms(" ".join(exchange["agent"]))] if exchange["agent"] else ["a:none"]
    return said


def attributes(exchange: Mapping[str, Any]) -> list[str]:
    """Tool mechanics of one exchange: failed calls, a write tool called twice, a long run of calls."""
    family = dict(exchange["calls"])
    writes = [tool for tool, fam in exchange["calls"] if fam == "write"]
    out = []
    if any(family.get(tool) == "write" for tool in exchange["errors"]):
        out.append("write error")
    if any(family.get(tool) != "write" for tool in exchange["errors"]):
        out.append("lookup error")
    if len(writes) != len(set(writes)):
        out.append("repeated write")
    if len(exchange["calls"]) >= LONG_CHAIN:
        out.append("long tool chain")
    return out


# ------------------------------------------------------------------ fitting and labeling


def fit(reference: Sequence[Graph], threshold: float = THRESHOLD) -> dict[str, Any]:
    """Cluster the reference exchanges. Returns the term weights, one center per type, and each type's examples."""
    flat = [(g, ex) for g, graph in enumerate(reference) for ex in exchanges(graph)]
    if not flat:
        raise MotifError("the reference set has no exchanges")
    keyed: dict[tuple[str, ...], list[int]] = defaultdict(list)
    for i, (_, ex) in enumerate(flat):
        keyed[tuple(exchange_terms(ex))].append(i)
    distinct = list(keyed.values())
    weights = [len(rows) for rows in distinct]
    unique, idf = vectorize([list(k) for k in keyed], weights)
    groups = [[i for u in group for i in distinct[u]] for group in cluster(unique, weights, threshold)]
    vectors: list[Vector] = [{}] * len(flat)
    for u, rows in enumerate(distinct):
        for i in rows:
            vectors[i] = unique[u]
    kept = [group for group in groups if len(group) >= MIN_TYPE_SHARE * len(flat)]
    centers = [centroid(vectors[i] for i in group) for group in kept]
    types = []
    for k, group in enumerate(kept):
        near = sorted(group, key=lambda i: -sum(centers[k].get(t, 0.0) * w for t, w in vectors[i].items()))
        types.append(
            {
                "id": f"x{k + 1}",
                "exchanges": len(group),
                "share_of_exchanges": round(len(group) / len(flat), 4),
                "examples": [
                    {
                        "trace_id": reference[flat[i][0]]["trace_id"],
                        "customer": " ".join(flat[i][1]["customer"].split())[:TEXT_CHARS],
                        "agent": " ".join(" ".join(flat[i][1]["agent"]).split())[:TEXT_CHARS],
                        "tools": [t for t, _ in flat[i][1]["calls"]],
                    }
                    for i in near[:EXAMPLES]
                ],
            }
        )
    return {"threshold": threshold, "idf": idf, "centers": centers, "types": types, "exchanges": len(flat)}


def label(graphs: Sequence[Graph], model: Mapping[str, Any]) -> list[list[tuple[str, dict[str, Any]]]]:
    """Every exchange of every graph with the type whose center is nearest, or 'other' below REACH."""
    out = []
    for graph in graphs:
        items = exchanges(graph)
        placed = assign([vector(exchange_terms(ex), model["idf"]) for ex in items], model["centers"])
        out.append([(f"x{c + 1}" if c >= 0 and score >= REACH else OTHER, ex) for (c, score), ex in zip(placed, items)])
    return out


# ------------------------------------------------------------------ names, audit, outcomes


def read_names(path: Path, types: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """{motif label: {"description", "kind", "types", "audit"}}, validated against the types that exist."""
    names = json.loads(path.read_text()).get("motifs", {})
    known = {t["id"] for t in types}
    seen: set[str] = set()
    for motif, entry in names.items():
        if entry.get("kind") not in KINDS:
            raise MotifError(f"{motif!r} needs a kind: one of {', '.join(KINDS)}")
        for ident in entry.get("types", []):
            if ident not in known:
                raise MotifError(f"{motif!r} names {ident!r}, which is not a type")
            if ident in seen:
                raise MotifError(f"{ident!r} is named twice")
            seen.add(ident)
    return names


def audit_items(path: Path) -> set[str]:
    """Names of the audit's declared items."""
    return set(re.findall(r"^\s*- kind: \w+\n\s+name: (\S+)", path.read_text(), re.MULTILINE))


def overlap(declared: set[str] | None, spec: Mapping[str, Any]) -> dict[str, Any] | None:
    """Whether the audit names the behavior, by the item names the naming step listed for it."""
    if declared is None:
        return None
    named = [n for n in spec.get("named", []) if n in declared]
    partial = [n for n in spec.get("partial", []) if n in declared]
    return {"level": "named" if named else "partial" if partial else "none", "items": named + partial}


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def transferred(graph: Graph) -> bool:
    return any(n["kind"] == "tool_call" and n["label"] == "tool:handoff" for n in graph["nodes"])


def transfer_rate(graphs: Sequence[Graph], ids: Iterable[int]) -> float | None:
    """Share of the conversations that ended with a hand-off to a human."""
    ids = list(ids)
    return sum(transferred(graphs[i]) for i in ids) / len(ids) if ids else None


def promoted_pairs(
    labeled: Sequence[Sequence[tuple[str, list[str]]]], graphs: Sequence[Graph]
) -> dict[tuple[str, str], dict[str, Any]]:
    """Motif and attribute pairs, with how often conversations end in a transfer with and without the attribute.

    A pair is promoted when it is in at least MIN_SUPPORT of conversations and its transfer rate differs from the
    motif's without the attribute by at least TRANSFER_CHANGE."""
    with_attr: dict[tuple[str, str], set[int]] = defaultdict(set)
    has_motif: dict[str, set[int]] = defaultdict(set)
    for c, sequence in enumerate(labeled):
        for motif, attrs in sequence:
            if motif == OTHER:
                continue
            has_motif[motif].add(c)
            for attr in attrs:
                with_attr[(motif, attr)].add(c)
    out = {}
    for (motif, attr), convs in with_attr.items():
        tw = transfer_rate(graphs, convs)
        two = transfer_rate(graphs, has_motif[motif] - convs)
        changes = tw is not None and two is not None and abs(tw - two) >= TRANSFER_CHANGE
        out[(motif, attr)] = {
            "conversations": convs,
            "promoted": len(convs) >= MIN_SUPPORT * len(graphs) and changes,
            "transferred_with": tw,
            "transferred_without": two,
        }
    return out


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 3)


# ------------------------------------------------------------------ build


def build(
    sets: Mapping[str, Sequence[Graph]],
    reference: str,
    names: Mapping[str, Mapping[str, Any]],
    model: Mapping[str, Any],
    declared: set[str] | None = None,
) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
    """The motif table and, per set, which motifs each conversation contains and where."""
    motif_of = {ident: slug(name) for name, entry in names.items() for ident in entry.get("types", [])}
    entry_of = {slug(name): (name, entry) for name, entry in names.items()}
    labeled = {
        s: [[(motif_of.get(t, OTHER), ex) for t, ex in sequence] for sequence in label(graphs, model)]
        for s, graphs in sets.items()
    }
    ref_graphs = sets[reference]
    pairs = promoted_pairs([[(m, attributes(ex)) for m, ex in sequence] for sequence in labeled[reference]], ref_graphs)
    promoted = {key for key, value in pairs.items() if value["promoted"]}
    base_transfer = transfer_rate(ref_graphs, range(len(ref_graphs)))

    def conversations_with(s: str, motif: str, attr: str | None = None) -> list[int]:
        return [
            c
            for c, sequence in enumerate(labeled[s])
            if any(m == motif and (attr is None or attr in attributes(ex)) for m, ex in sequence)
        ]

    rows = []
    for motif_id, (name, entry) in entry_of.items():
        for attr in (None, *[a for a in ATTRIBUTES if (motif_id, a) in promoted]):
            ids = {s: conversations_with(s, motif_id, attr) for s in sets}
            rows.append(
                {
                    "id": motif_id if attr is None else f"{motif_id}:{slug(attr)}",
                    "label": name if attr is None else f"{name}, with a {attr}",
                    "parent": None if attr is None else motif_id,
                    "attribute": attr,
                    "kind": entry["kind"] if attr is None else ("error" if "error" in attr else "complexity"),
                    "description": entry.get("description", ""),
                    "sets": {s: {"conversations": len(ids[s]), "total": len(sets[s])} for s in sets},
                    "audit": overlap(declared, entry.get("audit", {})),
                    "examples": [ref_graphs[c]["trace_id"] for c in ids[reference][:EXAMPLES]],
                    "transferred": _round(transfer_rate(ref_graphs, ids[reference])),
                }
            )
    attributes_table = [
        {
            "motif": motif,
            "attribute": attr,
            "conversations": len(value["conversations"]),
            "promoted": value["promoted"],
            **{k: _round(value[k]) for k in ("transferred_with", "transferred_without")},
        }
        for (motif, attr), value in sorted(pairs.items())
    ]
    ref_exchanges = sum(len(seq) for seq in labeled[reference])
    unlabeled = sum(m == OTHER for seq in labeled[reference] for m, _ in seq)
    table = {
        "schema": SCHEMA,
        "reference": reference,
        "threshold": model["threshold"],
        "transferred": _round(base_transfer),
        "unlabeled_share": round(unlabeled / ref_exchanges, 4) if ref_exchanges else 0.0,
        "categories": sorted(rows, key=lambda r: (-r["sets"][reference]["conversations"], r["parent"] or "")),
        "attributes": attributes_table,
    }
    presence = {
        s: [
            {
                "trace_id": graph["trace_id"],
                "instances": [
                    {
                        "motif": m,
                        "attribute": next((a for a in attributes(ex) if (m, a) in promoted), None),
                        "start": ex["start"],
                        "end": ex["end"],
                    }
                    for m, ex in sequence
                    if m != OTHER
                ],
            }
            for graph, sequence in zip(sets[s], labeled[s])
        ]
        for s in sets
    }
    return table, presence


# ------------------------------------------------------------------ files


def read_graphs(path: Path) -> list[Graph]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def load_sets(directory: Path, reference: str) -> dict[str, list[Graph]]:
    sets = {p.stem: read_graphs(p) for p in sorted(directory.glob("*.jsonl"))}
    if reference not in sets:
        raise MotifError(f"reference set {reference!r} not found in {directory}")
    if not sets[reference]:
        raise MotifError(f"the reference set {reference!r} has no conversations")
    return sets


def presence_keys(directory: Path, name: str) -> dict[str, set[str]]:
    """For the distance and plot steps: each conversation's motifs, and promoted motif and attribute pairs."""
    out: dict[str, set[str]] = {}
    for line in (directory / f"{name}.jsonl").read_text().splitlines():
        row = json.loads(line)
        keys = set()
        for item in row["instances"]:
            keys.add(item["motif"])
            if item["attribute"]:
                keys.add(f"{item['motif']}:{slug(item['attribute'])}")
        out[row["trace_id"]] = keys
    return out


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("types", "build"):
        p = sub.add_parser(command)
        p.add_argument("--graphs", type=Path, required=True, help="the directory build_corpus.py wrote")
        p.add_argument("--reference", default="production")
        p.add_argument("--threshold", type=float, default=THRESHOLD)
        p.add_argument("--out", type=Path, required=True)
        if command == "build":
            p.add_argument("--names", type=Path, required=True, help="behavior-names.json from the naming step")
            p.add_argument("--audit", type=Path, help="audit.md; adds whether an audit item names each motif")
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        sets = load_sets(args.graphs, args.reference)
        model = fit(sets[args.reference], args.threshold)
        if args.command == "types":
            args.out.parent.mkdir(parents=True, exist_ok=True)
            payload = {k: model[k] for k in ("threshold", "exchanges", "types")}
            args.out.write_text(json.dumps({"schema": SCHEMA, **payload}, ensure_ascii=False, indent=1) + "\n")
            print(f"{len(model['types'])} exchange types from {model['exchanges']} reference exchanges")
            return 0
        names = read_names(args.names, model["types"])
        named = {ident for entry in names.values() for ident in entry.get("types", [])}
        unnamed = [t["id"] for t in model["types"] if t["id"] not in named]
        if unnamed:
            print(f"behavior_motifs: no motif names these types: {', '.join(unnamed)}", file=sys.stderr)
        declared = audit_items(args.audit) if args.audit else None
        table, presence = build(sets, args.reference, names, model, declared)
    except (MotifError, OSError, json.JSONDecodeError) as exc:
        print(f"behavior_motifs: {exc}", file=sys.stderr)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "behavior-motifs.json").write_text(json.dumps(table, ensure_ascii=False, indent=1) + "\n")
    for s, rows in presence.items():
        (args.out / f"{s}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    for row in table["categories"]:
        share = row["sets"][args.reference]
        print(f"{share['conversations'] / share['total']:5.1%}  {row['kind']:10s} {row['label']}")
    print(f"{table['unlabeled_share']:.1%} of reference exchanges match no motif")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

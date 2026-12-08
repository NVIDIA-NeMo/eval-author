# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Read NeMo Compass insights and tie them to the conversations in the graph files.

Compass writes ``insights.yml``: a list of insights, each with a name, a severity, a
description and at least two supporting traces. This module reads that file (YAML or
JSON) and maps each supporting trace to the graph id the rest of the skill uses.

An insight lists a few example traces, not every conversation it affects, so
everything built on it says where an insight was *seen*, not how common it is.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

SEVERITY_WEIGHT = {"low": 1, "med": 2, "high": 3}


def load_insights(path: Path, trace_to_graph: Mapping[str, str], known: set[str] | None = None) -> list[dict[str, Any]]:
    """Return insights with their evidence mapped to graph ids.

    ``trace_to_graph`` maps a Compass trace id to a graph trace id. Evidence that cannot
    be mapped (or is not in ``known``) is dropped and counted, never guessed.
    """
    text = Path(path).read_text()
    if Path(path).suffix.lower() in {".yml", ".yaml"}:
        import yaml  # permitted third-party dependency

        raw = yaml.safe_load(text)
    else:
        raw = json.loads(text)
    if isinstance(raw, dict):
        raw = raw.get("insights", [])
    out: list[dict[str, Any]] = []
    for index, item in enumerate(raw or []):
        evidence: list[str] = []
        spans: dict[str, list[str]] = {}
        dropped = 0
        for ev in item.get("evidence", []):
            graph_id = trace_to_graph.get(str(ev.get("trace_id")))
            if graph_id is None or (known is not None and graph_id not in known):
                dropped += 1
                continue
            if graph_id not in evidence:
                evidence.append(graph_id)
            spans[graph_id] = [s.get("span_id") for s in ev.get("spans", []) if s.get("span_id")]
        if not evidence:
            continue
        out.append(
            {
                "id": f"I{index + 1}",
                "name": str(item.get("name", "")),
                "severity": item.get("severity"),
                "severity_reason": item.get("severity_reason"),
                "description": str(item.get("description", "")),
                "evidence": evidence,
                "spans": spans,
                "unmapped_evidence": dropped,
            }
        )
    return out


def weight(insight: Mapping[str, Any]) -> int:
    return SEVERITY_WEIGHT.get(str(insight.get("severity")), 1)


def place(
    insights: Sequence[Mapping[str, Any]], coordinates: Mapping[str, Sequence[float]], area_of
) -> list[dict[str, Any]]:
    """Add the map position and area of each evidence trace."""
    placed = []
    for insight in insights:
        points = []
        for graph_id in insight["evidence"]:
            if graph_id in coordinates:
                x, y = coordinates[graph_id][:2]
                cx, cy = area_of(x, y)
                points.append({"id": graph_id, "x": round(x, 4), "y": round(y, 4), "cx": cx, "cy": cy})
        placed.append({**insight, "points": points})
    return placed

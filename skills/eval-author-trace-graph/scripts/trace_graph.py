# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Turn conversations from any supported source into one typed event graph.

Standard library only. Two steps:

1. A loader reads a source (ATIF trajectory or a tau2 results file) into a list of
   turns. A turn is one user message or one agent step. An agent step carries its
   optional text and its tool calls, each with the result that came back.
2. ``build_graph`` turns the turns into nodes and edges.

Node kinds: ``user``, ``agent``, ``tool_call``, ``tool_result``.
Edge kinds:
  follows   previous turn's last node -> next turn's node (conversation order)
  invokes   agent node -> each tool_call node it issued
  returns   tool_call node -> its tool_result node
  retry     tool_call node -> the next call to the same tool, when the earlier
            call's result was an error

Nothing here is specific to one agent. Tool families and workflow families come
from a caller-supplied mapping, never from this file.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any

SCHEMA = "trace-graph/1"
ERROR_PREFIXES = ("error",)


def _text(value: Any) -> str:
    return "" if value is None or value == "None" else str(value)


def _looks_like_error(text: str) -> bool:
    return text.strip().lower().startswith(ERROR_PREFIXES)


def _turn(role: str, text: str = "", calls: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"role": role, "text": text, "calls": calls or []}


# --------------------------------------------------------------------------- loaders


def turns_from_atif(trajectory: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Read ATIF v1.x steps. System steps are not conversation turns."""
    turns: list[dict[str, Any]] = []
    for step in trajectory.get("steps", []):
        source = step.get("source")
        if source == "user":
            turns.append(_turn("user", _text(step.get("message"))))
        elif source == "agent":
            results = {}
            for item in (step.get("observation") or {}).get("results", []):
                results[item.get("source_call_id")] = _text(item.get("content"))
            calls = []
            for call in step.get("tool_calls") or []:
                call_id = call.get("tool_call_id")
                has_result = call_id in results
                content = results.get(call_id, "")
                calls.append(
                    {
                        "call_id": call_id,
                        "name": call.get("function_name"),
                        "arguments": call.get("arguments"),
                        "result": content if has_result else None,
                        "error": _looks_like_error(content) if has_result else None,
                    }
                )
            turns.append(_turn("agent", _text(step.get("message")), calls))
    return turns


def turns_from_tau2(simulation: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Read one tau2 simulation. Tool messages attach to the call that made them."""
    turns: list[dict[str, Any]] = []
    pending: dict[str, dict[str, Any]] = {}
    for message in simulation.get("messages", []):
        role = message.get("role")
        if role == "user":
            turns.append(_turn("user", _text(message.get("content"))))
        elif role == "assistant":
            calls = []
            for call in message.get("tool_calls") or []:
                entry = {
                    "call_id": call.get("id"),
                    "name": call.get("name"),
                    "arguments": call.get("arguments"),
                    "result": None,
                    "error": None,
                }
                calls.append(entry)
                pending[call.get("id")] = entry
            turns.append(_turn("agent", _text(message.get("content")), calls))
        elif role == "tool":
            entry = pending.get(message.get("id"))
            if entry is not None:
                entry["result"] = _text(message.get("content"))
                entry["error"] = bool(message.get("error"))
    return turns


def iter_tau2_file(path: Path) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    """Yield (metadata, simulation) for every simulation in a tau2 results file."""
    data = json.loads(Path(path).read_text())
    info = data.get("info", {})
    agent = (info.get("agent_info") or {}).get("llm")
    user = (info.get("user_info") or {}).get("llm")
    for simulation in data.get("simulations", []):
        reward = (simulation.get("reward_info") or {}).get("reward")
        meta = {
            "source": "production",
            "trace_id": f"{agent}/{simulation.get('task_id')}/{simulation.get('trial')}",
            "task_id": str(simulation.get("task_id")),
            "trial": simulation.get("trial"),
            "agent_model": agent,
            "user_model": user,
            "reward": reward,
            "termination": simulation.get("termination_reason"),
            "file": Path(path).name,
        }
        yield meta, simulation


# --------------------------------------------------------------------------- graph


def build_graph(
    turns: Iterable[Mapping[str, Any]],
    meta: Mapping[str, Any],
    tool_config: Mapping[str, Mapping[str, str] | str] | None = None,
) -> dict[str, Any]:
    """Build the node and edge lists for one conversation.

    ``tool_config`` maps a tool name to ``{"family": ..., "workflow": ...}`` (or just a
    family string). Unmapped tools get family ``other`` and no workflow.
    """
    config = {k: ({"family": v} if isinstance(v, str) else dict(v)) for k, v in (tool_config or {}).items()}
    workflows: list[str] = []
    last_call: dict[str, tuple[str, bool]] = {}  # tool -> (call node id, its result was an error)
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, str]] = []
    previous: str | None = None

    def add(kind: str, label: str, turn_index: int, **extra: Any) -> str:
        node_id = f"n{len(nodes)}"
        nodes.append({"id": node_id, "kind": kind, "label": label, "turn": turn_index, **extra})
        return node_id

    for index, turn in enumerate(turns):
        if turn["role"] == "user":
            here = add("user", "user", index, text=turn["text"])
            if previous:
                edges.append({"source": previous, "target": here, "kind": "follows"})
            previous = here
            continue
        label = "agent_call" if turn["calls"] else "agent_text"
        here = add("agent", label, index, text=turn["text"])
        if previous:
            edges.append({"source": previous, "target": here, "kind": "follows"})
        last = here
        for call in turn["calls"]:
            name = call["name"]
            entry = config.get(name, {})
            call_node = add(
                "tool_call",
                f"tool:{entry.get('family', 'other')}",
                index,
                tool=name,
                arguments=call["arguments"],
            )
            edges.append({"source": here, "target": call_node, "kind": "invokes"})
            if name in last_call and last_call[name][1]:
                edges.append({"source": last_call[name][0], "target": call_node, "kind": "retry"})
            if entry.get("workflow") and entry["workflow"] not in workflows:
                workflows.append(entry["workflow"])
            last = call_node
            if call["result"] is not None:
                state = "error" if call["error"] else "ok"
                result_node = add("tool_result", f"result:{state}", index, tool=name, text=call["result"])
                edges.append({"source": call_node, "target": result_node, "kind": "returns"})
                last = result_node
                last_call[name] = (call_node, bool(call["error"]))
            else:
                last_call[name] = (call_node, False)
        previous = last

    attributes = {
        "turns": len(nodes) and max(n["turn"] for n in nodes) + 1,
        "workflows": workflows,
        # The workflow a conversation is filed under: the first state-changing tool it used.
        "primary_workflow": workflows[0] if workflows else "lookup",
    }
    return {
        "schema": SCHEMA,
        **dict(meta),
        **attributes,
        "nodes": nodes,
        "edges": edges,
        "counts": counts(nodes),
    }


def counts(nodes: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    """Counts used to reconcile a graph against its source."""
    totals = {"user": 0, "agent": 0, "tool_call": 0, "tool_result": 0, "result_error": 0}
    for node in nodes:
        totals[node["kind"]] += 1
        if node["label"] == "result:error":
            totals["result_error"] += 1
    return totals


def source_counts(turns: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    """Independent count taken from the turns, to compare with graph counts."""
    totals = {"user": 0, "agent": 0, "tool_call": 0, "tool_result": 0, "result_error": 0}
    for turn in turns:
        if turn["role"] == "user":
            totals["user"] += 1
            continue
        totals["agent"] += 1
        for call in turn["calls"]:
            totals["tool_call"] += 1
            if call["result"] is not None:
                totals["tool_result"] += 1
                totals["result_error"] += bool(call["error"])
    return totals

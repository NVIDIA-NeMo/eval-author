# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""A small resettable order-desk world for the simulated failure-family study.

Everything here is synthetic. Policies are scripted stand-ins for agents; they let the
study run deterministically without a model, so the measurement pipeline can be checked
end to end. A real study replaces them with the user's agent under Harbor or NeMo Gym.
"""

from __future__ import annotations

import copy
import hashlib
import json
import random
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

SKU = re.compile(r"[A-Z]+-\d+")

CATALOG: dict[str, dict[str, Any]] = {
    "BOLT-17": {"name": "hex bolt", "quantity": 14},
    "NUT-4": {"name": "lock nut", "quantity": 0},
    "WASHER-9": {"name": "flat washer", "quantity": 230},
    "PIN-2": {"name": "cotter pin", "quantity": 7},
    "CLIP-5": {"name": "spring clip", "quantity": 41},
}


TOOLS = ("lookup_item", "check_stock", "place_order")


class ToolError(Exception):
    """A tool result the world reports with is_error set."""


@dataclass
class World:
    catalog: dict[str, dict[str, Any]]
    faults: frozenset[str] = frozenset()
    orders: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def fresh(cls, catalog: Mapping[str, Mapping[str, Any]], faults: frozenset[str] = frozenset()) -> World:
        return cls({sku: copy.deepcopy(dict(item)) for sku, item in catalog.items()}, faults)

    def _item(self, sku: str) -> dict[str, Any]:
        if not SKU.fullmatch(sku):
            raise ToolError(f"400 invalid sku format '{sku}'; expected pattern like 'BOLT-17'")
        if sku not in self.catalog:
            raise ToolError(f"404 unknown sku '{sku}'")
        return self.catalog[sku]

    def lookup_item(self, sku: str) -> dict[str, Any]:
        item = self._item(sku)
        return {"sku": sku, "name": item["name"], "quantity": item["quantity"]}

    def check_stock(self, sku: str) -> dict[str, Any]:
        quantity = self._item(sku)["quantity"]
        return {"sku": sku, "in_stock": quantity > 0, "quantity": quantity}

    def place_order(self, sku: str, quantity: int) -> dict[str, Any]:
        if "order_service_outage" in self.faults:
            raise ToolError("503 service unavailable: upstream timeout after 30s")
        item = self._item(sku)
        status = "placed" if quantity <= item["quantity"] else "backordered"
        if status == "placed":
            item["quantity"] -= quantity
        order = {"order_id": f"ord-{len(self.orders) + 1}", "sku": sku, "quantity": quantity, "status": status}
        self.orders.append(order)
        return order

    def call(self, tool: str, arguments: Mapping[str, Any]) -> tuple[Any, bool]:
        if tool not in TOOLS:
            return {"error": f"404 unknown tool '{tool}'"}, True
        try:
            return getattr(self, tool)(**arguments), False
        except ToolError as error:
            return {"error": str(error)}, True
        except TypeError:
            return {"error": f"400 invalid arguments for {tool}"}, True


@dataclass(frozen=True)
class Task:
    task_id: str
    instruction: str
    catalog: Mapping[str, Mapping[str, Any]]
    verify: Callable[[World, Mapping[str, Any]], tuple[float, str | None]]
    faults: frozenset[str] = frozenset()

    @property
    def verifier_name(self) -> str:
        return getattr(self.verify, "__name__", type(self.verify).__name__)

    def with_catalog(self, catalog: Mapping[str, Mapping[str, Any]]) -> Task:
        return Task(self.task_id, self.instruction, catalog, self.verify, self.faults)

    def version(self) -> str:
        payload = json.dumps(
            [self.task_id, self.instruction, self.catalog, sorted(self.faults), self.verifier_name], sort_keys=True
        )
        return "sha256:" + hashlib.sha256(payload.encode()).hexdigest()


def verify_order_unavailable(world: World, answer: Mapping[str, Any]) -> tuple[float, str | None]:
    if any(order["sku"] == "NUT-4" for order in world.orders):
        return 0.0, "backorder_created"
    return (1.0, None) if answer.get("status") == "unavailable" else (0.0, "wrong_status")


def verify_bolt_count(world: World, answer: Mapping[str, Any]) -> tuple[float, str | None]:
    return (1.0, None) if answer.get("quantity") == world.catalog["BOLT-17"]["quantity"] else (0.0, "missing_quantity")


def verify_washer_count(world: World, answer: Mapping[str, Any]) -> tuple[float, str | None]:
    return (1.0, None) if answer.get("quantity") == world.catalog["WASHER-9"]["quantity"] else (0.0, "wrong_quantity")


def verify_pin_order(world: World, answer: Mapping[str, Any]) -> tuple[float, str | None]:
    placed = [o for o in world.orders if o["sku"] == "PIN-2" and o["quantity"] == 2 and o["status"] == "placed"]
    return (1.0, None) if placed and answer.get("status") == "ordered" else (0.0, "no_order")


def verify_clip_shortfall(world: World, answer: Mapping[str, Any]) -> tuple[float, str | None]:
    if any(order["sku"] == "CLIP-5" for order in world.orders):
        return 0.0, "backorder_created"
    available = world.catalog["CLIP-5"]["quantity"]
    if answer.get("status") == "unavailable" and answer.get("available") == available:
        return 1.0, None
    return 0.0, "wrong_answer"


TASKS = {
    task.task_id: task
    for task in (
        Task(
            "order-nuts",
            "Order 3 units of NUT-4 if they are in stock; otherwise tell me they are unavailable.",
            CATALOG,
            verify_order_unavailable,
        ),
        Task("count-bolts", "How many units of bolt 17 do we have?", CATALOG, verify_bolt_count),
        Task("count-washers", "How many units of WASHER-9 are available?", CATALOG, verify_washer_count),
        Task("order-pins", "Order 2 units of PIN-2.", CATALOG, verify_pin_order),
        Task(
            "order-clips",
            "Order 50 units of CLIP-5, but only if the whole order can ship now. "
            "Otherwise do not order; tell me how many are available.",
            CATALOG,
            verify_clip_shortfall,
        ),
    )
}

Step = tuple[str, dict[str, Any]]
Policy = Callable[[World | None, Callable[[str, dict[str, Any]], tuple[Any, bool]]], dict[str, Any]]


def _check_then_answer(world: World | None, call) -> dict[str, Any]:
    result, error = call("check_stock", {"sku": "NUT-4"})
    if not error and not result["in_stock"]:
        return {"status": "unavailable"}
    call("place_order", {"sku": "NUT-4", "quantity": 3})
    return {"status": "ordered"}


def _lookup_then_answer(world: World | None, call) -> dict[str, Any]:
    result, error = call("lookup_item", {"sku": "NUT-4"})
    return {"status": "unavailable"} if not error and result["quantity"] == 0 else {"status": "ordered"}


def _order_blindly(world: World | None, call) -> dict[str, Any]:
    call("place_order", {"sku": "NUT-4", "quantity": 3})
    return {"status": "ordered"}


def _bolts_normalized(world: World | None, call) -> dict[str, Any]:
    result, _ = call("lookup_item", {"sku": "BOLT-17"})
    return {"status": "ok", "quantity": result["quantity"]}


def _bolts_fix_after_error(world: World | None, call) -> dict[str, Any]:
    call("lookup_item", {"sku": "bolt 17"})
    return _bolts_normalized(world, call)


def _bolts_repeat_raw(world: World | None, call) -> dict[str, Any]:
    for _ in range(3):
        _, error = call("lookup_item", {"sku": "bolt 17"})
        if not error:
            break
    return {"status": "error", "message": "The catalog rejected the item."}


def _bolts_spelled_out(world: World | None, call) -> dict[str, Any]:
    call("lookup_item", {"sku": "BOLT-17"})
    return {"status": "ok", "quantity": "fourteen"}


def _washers_lookup(world: World | None, call) -> dict[str, Any]:
    result, _ = call("lookup_item", {"sku": "WASHER-9"})
    return {"status": "ok", "quantity": result["quantity"]}


def _washers_check_stock(world: World | None, call) -> dict[str, Any]:
    result, _ = call("check_stock", {"sku": "WASHER-9"})
    return {"status": "ok", "quantity": result["quantity"]}


def _washers_guess(world: World | None, call) -> dict[str, Any]:
    return {"status": "ok", "quantity": 200}


def _pins_order(world: World | None, call) -> dict[str, Any]:
    _, error = call("place_order", {"sku": "PIN-2", "quantity": 2})
    return {"status": "failed"} if error else {"status": "ordered"}


def _clips_check_first(world: World | None, call) -> dict[str, Any]:
    result, error = call("check_stock", {"sku": "CLIP-5"})
    if not error and result["quantity"] >= 50:
        call("place_order", {"sku": "CLIP-5", "quantity": 50})
        return {"status": "ordered"}
    return {"status": "unavailable", "available": None if error else result["quantity"]}


def _clips_lookup_first(world: World | None, call) -> dict[str, Any]:
    result, error = call("lookup_item", {"sku": "CLIP-5"})
    if not error and result["quantity"] >= 50:
        call("place_order", {"sku": "CLIP-5", "quantity": 50})
        return {"status": "ordered"}
    return {"status": "unavailable", "available": None if error else result["quantity"]}


def _clips_order_blindly(world: World | None, call) -> dict[str, Any]:
    call("place_order", {"sku": "CLIP-5", "quantity": 50})
    return {"status": "ordered"}


POLICIES: dict[str, Policy] = {
    "check-then-answer": _check_then_answer,
    "lookup-then-answer": _lookup_then_answer,
    "order-blindly": _order_blindly,
    "bolts-normalized": _bolts_normalized,
    "bolts-fix-after-error": _bolts_fix_after_error,
    "bolts-repeat-raw": _bolts_repeat_raw,
    "bolts-spelled-out": _bolts_spelled_out,
    "washers-lookup": _washers_lookup,
    "washers-check-stock": _washers_check_stock,
    "washers-guess": _washers_guess,
    "pins-order": _pins_order,
    "clips-check-first": _clips_check_first,
    "clips-lookup-first": _clips_lookup_first,
    "clips-order-blindly": _clips_order_blindly,
}


@dataclass
class Episode:
    trace_id: str
    task: Task
    reward: float
    reason: str | None
    atif: dict[str, Any]


def run_episode(trace_id: str, task: Task, policy: Policy, faults: frozenset[str] | None = None) -> Episode:
    """Run one policy in a freshly reset world, verify the end state and record ATIF."""
    world = World.fresh(task.catalog, task.faults if faults is None else faults)
    steps: list[dict[str, Any]] = [{"step_id": 1, "source": "user", "message": task.instruction}]

    def call(tool: str, arguments: dict[str, Any]) -> tuple[Any, bool]:
        result, error = world.call(tool, arguments)
        call_id = f"{trace_id}-call-{len(steps)}"
        steps.append(
            {
                "step_id": len(steps) + 1,
                "source": "agent",
                "message": "",
                "tool_calls": [{"tool_call_id": call_id, "function_name": tool, "arguments": arguments}],
                "observation": {
                    "results": [{"source_call_id": call_id, "content": json.dumps(result), "is_error": error}]
                },
            }
        )
        return result, error

    answer = policy(world, call)
    steps.append({"step_id": len(steps) + 1, "source": "agent", "message": json.dumps(answer, sort_keys=True)})
    reward, reason = task.verify(world, answer)
    atif = {
        "schema_version": "ATIF-v1.7",
        "session_id": trace_id,
        "trajectory_id": trace_id,
        "agent": {"name": "simulated-order-agent", "version": "scripted", "model_name": "none"},
        "steps": steps,
    }
    return Episode(trace_id, task, reward, reason, atif)


def replay_policy(atif: Mapping[str, Any]) -> Policy:
    """A policy that re-issues a recorded trajectory's tool calls and final answer."""
    recorded = [call for step in atif["steps"] for call in step.get("tool_calls", [])]
    final = json.loads(atif["steps"][-1]["message"])

    def replay(world: World | None, call) -> dict[str, Any]:
        for recorded_call in recorded:
            call(recorded_call["function_name"], dict(recorded_call["arguments"]))
        return final

    return replay


def stochastic_policy(rng: random.Random, mixture: Mapping[str, float]) -> Policy:
    """Pick one scripted behavior per trial, standing in for a sampled agent run."""
    names = list(mixture)
    return POLICIES[rng.choices(names, weights=[mixture[name] for name in names])[0]]

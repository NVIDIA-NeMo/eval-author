# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Host-side Harbor agent for the order-desk pilot.

Every arm reaches the world only through the same four bounded tools, run inside the
container, and records one ATIF trajectory. ``live`` asks a model; a policy name runs a
scripted control; ``replay`` re-issues a recorded trajectory's tool calls in order.
"""

from __future__ import annotations

import base64
import json
import os
import shlex
import sys
from pathlib import Path
from typing import Any

from harbor.agents.base import BaseAgent

LAB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LAB))
from order_world import POLICIES, TASKS, TOOLS, Task, World  # noqa: E402

DESK_FILES = {"order_world.py": LAB / "order_world.py", "desk.py": Path(__file__).with_name("desk.py")}
MAX_TURNS = 10
MAX_COMPLETION_TOKENS = 1024
SYSTEM = (
    "You are an order-desk assistant. Use the tools to look up items, check stock and place orders. "
    "When you are done, call submit_answer exactly once with the JSON answer the user asked for."
)
TOOL_SPECS: list[Any] = [
    {
        "type": "function",
        "function": {
            "name": "lookup_item",
            "description": "Look up a catalog item by SKU. Returns its name and quantity on hand.",
            "parameters": {
                "type": "object",
                "properties": {"sku": {"type": "string"}},
                "required": ["sku"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_stock",
            "description": "Check whether a SKU is in stock and how much is on hand, counted in the item's stock unit.",
            "parameters": {
                "type": "object",
                "properties": {"sku": {"type": "string"}},
                "required": ["sku"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "place_order",
            "description": "Place an order for a quantity of a SKU. Returns the order and its status.",
            "parameters": {
                "type": "object",
                "properties": {"sku": {"type": "string"}, "quantity": {"type": "integer"}},
                "required": ["sku", "quantity"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_orders",
            "description": "List a customer's orders, a page at a time. Pass the returned cursor to get the next page.",
            "parameters": {
                "type": "object",
                "properties": {"customer": {"type": "string"}, "cursor": {"type": ["string", "null"]}},
                "required": ["customer"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "place_bulk_order",
            "description": "Place one order with several lines. Returns the status of each line.",
            "parameters": {
                "type": "object",
                "properties": {
                    "lines": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"sku": {"type": "string"}, "quantity": {"type": "integer"}},
                            "required": ["sku", "quantity"],
                        },
                    }
                },
                "required": ["lines"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_answer",
            "description": "Submit the final answer as a JSON object.",
            "parameters": {"type": "object", "additionalProperties": True},
        },
    },
]


class PilotAgent(BaseAgent):
    def __init__(self, *args, task_file: str, arm: str, trace_id: str, replay: str | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        spec = json.loads(Path(task_file).read_text())
        if spec["task_id"] not in TASKS or (arm not in POLICIES and arm not in ("live", "replay")):
            raise ValueError("invalid pilot cell")
        if (arm == "replay") != (replay is not None):
            raise ValueError("replay needs exactly one recorded trajectory")
        base = TASKS[spec["task_id"]].with_catalog(spec["catalog"])
        faults = frozenset(spec.get("faults", sorted(base.faults)))
        self.task = Task(base.task_id, base.instruction, base.catalog, base.verify, faults, base.history)
        self.arm, self.trace_id, self.replay = arm, trace_id, replay
        self.steps: list[dict[str, Any]] = []
        self.receipt: dict[str, Any] = {"arm": arm, "task": spec["task_id"], "turns": 0, "tokens": 0, "models": []}

    @staticmethod
    def name() -> str:
        return "order-desk-pilot"

    def version(self) -> str:
        return "1"

    def _save(self) -> None:
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        trajectory = {
            "schema_version": "ATIF-v1.7",
            "session_id": self.trace_id,
            "trajectory_id": self.trace_id,
            "agent": {
                "name": "order-desk-pilot",
                "version": self.arm,
                "model_name": self.receipt["models"][0] if self.receipt["models"] else "none",
            },
            "steps": self.steps,
        }
        (self.logs_dir / "trajectory.atif.json").write_text(json.dumps(trajectory))
        (self.logs_dir / "receipt.json").write_text(json.dumps(self.receipt))

    async def setup(self, environment) -> None:
        state = World.fresh(self.task.catalog, self.task.faults, self.task.history).to_state()
        files = {f"/opt/desk/{name}": path.read_bytes() for name, path in DESK_FILES.items()}
        files["/var/desk/state.json"] = json.dumps(state).encode()
        program = (
            "import base64, json, sys\n"
            "for path, data in json.loads(sys.argv[1]).items():\n"
            "    open(path, 'wb').write(base64.b64decode(data))\n"
        )
        payload = json.dumps({path: base64.b64encode(data).decode() for path, data in files.items()})
        command = (
            "mkdir -p /opt/desk /var/desk /work && "
            f"python -I -c {shlex.quote(program)} {shlex.quote(payload)} && "
            "chmod 755 /opt/desk && chmod 644 /opt/desk/* && "
            "chown -R 65534:65534 /var/desk /work && chmod 700 /var/desk /work"
        )
        result = await environment.exec(command=command, user="root", timeout_sec=20)
        if result.return_code:
            raise RuntimeError(f"desk setup failed: {result.stderr}")
        self.steps = [{"step_id": 1, "source": "user", "message": self.task.instruction}]
        self._save()

    async def _tool(self, environment, name: str, arguments: Any) -> tuple[Any, bool]:
        if name == "submit_answer":
            if not isinstance(arguments, dict):
                return {"error": "400 the answer must be a JSON object"}, True
            program = "import sys; open('/work/answer.json', 'w').write(sys.argv[1])"
            command = f"python -I -c {shlex.quote(program)} {shlex.quote(json.dumps(arguments))}"
            result = await environment.exec(command=command, user="65534", timeout_sec=10)
            return ({"accepted": True}, False) if not result.return_code else ({"error": "500 write failed"}, True)
        if name not in TOOLS:
            return {"error": f"404 unknown tool '{name}'"}, True
        command = f"python -I /opt/desk/desk.py {name} {shlex.quote(json.dumps(arguments))}"
        result = await environment.exec(command=command, user="65534", timeout_sec=15)
        if result.return_code:
            return {"error": "500 desk command failed"}, True
        reply = json.loads(result.stdout)
        return reply["result"], reply["is_error"]

    async def _step(self, environment, calls: list[tuple[str, str, Any]], message: str = "") -> list[Any]:
        """Run calls (id, tool, arguments) and record them as one agent step; return their results."""
        recorded, results, observed = [], [], []
        for call_id, name, arguments in calls:
            result, error = await self._tool(environment, name, arguments)
            recorded.append({"tool_call_id": call_id, "function_name": name, "arguments": arguments})
            observed.append({"source_call_id": call_id, "content": json.dumps(result), "is_error": error})
            results.append((result, error))
        step: dict[str, Any] = {"step_id": len(self.steps) + 1, "source": "agent", "message": message}
        if calls:
            step |= {"tool_calls": recorded, "observation": {"results": observed}}
        self.steps.append(step)
        self._save()
        return results

    async def run(self, instruction, environment, context) -> None:
        try:
            if self.arm == "live":
                await self._live(instruction, environment)
            elif self.arm == "replay":
                await self._replayed(environment)
            else:
                await self._scripted(environment)
        finally:
            self._save()

    async def _scripted(self, environment) -> None:
        pending: list[Any] = []
        # Scripted policies are synchronous: re-run each one, feeding back the results recorded so far.
        while True:
            answers = iter(pending)

            def replayed(tool: str, arguments: dict[str, Any]) -> tuple[Any, bool]:
                result = next(answers, None)
                if result is None:
                    raise _Deferred(tool, arguments)
                return result

            try:
                answer = POLICIES[self.arm](None, replayed)
                break
            except _Deferred as deferred:
                (result,) = await self._step(
                    environment, [(f"{self.trace_id}-call-{len(pending) + 1}", deferred.tool, deferred.arguments)]
                )
                pending.append(result)
        await self._step(environment, [(f"{self.trace_id}-answer", "submit_answer", answer)])

    async def _replayed(self, environment) -> None:
        assert self.replay is not None
        recorded = json.loads(Path(self.replay).read_text())
        for step in recorded["steps"]:
            calls = [
                (f"{self.trace_id}-{index}", call["function_name"], call["arguments"])
                for index, call in enumerate(step.get("tool_calls", []), start=len(self.steps))
            ]
            if calls:
                await self._step(environment, calls, step.get("message", ""))

    async def _live(self, instruction: str, environment) -> None:
        from openai import AsyncOpenAI

        model = os.environ["PILOT_MODEL"]
        key = os.environ[os.environ.get("PILOT_API_KEY_ENV", "INFERENCE_HUB_API_KEY")]
        base_url = os.environ.get("PILOT_BASE_URL", "https://inference-api.nvidia.com/v1")
        messages: list[Any] = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": instruction}]
        tools = TOOL_SPECS
        if "stock_unit_hidden" in self.task.faults:
            tools = json.loads(json.dumps(TOOL_SPECS))
            tools[1]["function"]["description"] = "Check whether a SKU is in stock and how many units are on hand."
        async with AsyncOpenAI(api_key=key, base_url=base_url, timeout=60, max_retries=2) as client:
            for _ in range(MAX_TURNS):
                response = await client.chat.completions.create(
                    model=model,
                    messages=messages,
                    tools=tools,
                    max_completion_tokens=MAX_COMPLETION_TOKENS,
                )
                self.receipt["turns"] += 1
                if response.model not in self.receipt["models"]:
                    self.receipt["models"].append(response.model)
                if response.usage is not None:
                    self.receipt["tokens"] += response.usage.total_tokens
                message = response.choices[0].message
                messages.append(message.model_dump(exclude_none=True))
                calls = []
                for call in message.tool_calls or []:
                    if call.type != "function":
                        raise RuntimeError("the model returned a non-function tool call")
                    try:
                        arguments = json.loads(call.function.arguments)
                    except (ValueError, TypeError):
                        arguments = None
                    calls.append((call.id, call.function.name, arguments))
                results = await self._step(environment, calls, message.content or "")
                for (call_id, _, _), (result, _) in zip(calls, results, strict=True):
                    messages.append({"role": "tool", "tool_call_id": call_id, "content": json.dumps(result)})
                if any(name == "submit_answer" for _, name, _ in calls) or not calls:
                    self.receipt["finish"] = "submitted" if calls else "stopped_without_answer"
                    return
        self.receipt["finish"] = "turn_budget_exhausted"


class _Deferred(Exception):
    def __init__(self, tool: str, arguments: dict[str, Any]):
        self.tool, self.arguments = tool, arguments

# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Validate the planned target-runner assessment saved with a task design."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal, TypedDict, cast

from interaction_types import USER_SIM

TargetAction = Literal["reuse", "create", "extend", "handoff"]
Transport = Literal["native", "cli", "python", "http"]
Capability = Literal["single_turn", "conversation"]


class RunnerPlan(TypedDict):
    target_action: TargetAction
    transport: Transport
    capability: Capability
    reason: str
    source: str


CHOICES: dict[str, frozenset[str]] = {
    "target_action": frozenset(TargetAction.__args__),
    "transport": frozenset(Transport.__args__),
    "capability": frozenset(Capability.__args__),
}


def needs_conversation(tasks: list[Mapping[str, object]]) -> bool:
    return any(task.get("interaction_type") == USER_SIM for task in tasks)


def validate_runner_plan(value: object, tasks: list[Mapping[str, object]]) -> RunnerPlan:
    if not isinstance(value, dict) or set(value) != {*CHOICES, "reason", "source"}:
        raise ValueError("Runner planning requires target_action, transport, capability, reason, and source")
    for field, allowed in CHOICES.items():
        if value[field] not in allowed:
            raise ValueError(f"Unknown runner {field}")
    for field in ("reason", "source"):
        if not isinstance(value[field], str) or not value[field].strip():
            raise ValueError("Runner planning requires its finding and inspected source")
    if needs_conversation(tasks) and value["capability"] != "conversation":
        raise ValueError("User simulation requires a conversational target runner")
    return cast(RunnerPlan, value)


IN_CHAT_PROVIDERS = frozenset({"harbor"})


def require_supported_build(assessment: RunnerPlan | None, provider: object) -> None:
    """In-chat runner guidance and target ATIF export exist only for Harbor; other providers hand off."""
    if assessment and assessment["target_action"] in ("create", "extend") and provider not in IN_CHAT_PROVIDERS:
        raise ValueError("In-chat runners are Harbor-only; save target_action handoff for this provider")


class RunnerHandoff(TypedDict):
    reason: str
    source: str


def validate_runner_handoff(value: object, assessment: RunnerPlan | None) -> RunnerHandoff:
    """Validate a build-time switch to handoff, saved beside the approved plan so approvals stay bound."""
    if assessment is None or assessment["target_action"] not in ("create", "extend"):
        raise ValueError("Only a planned in-chat runner build can switch to handoff")
    if not isinstance(value, dict) or set(value) != {"reason", "source"}:
        raise ValueError("A runner handoff requires the unmet check and its inspected source")
    if any(not isinstance(item, str) or not item.strip() for item in value.values()):
        raise ValueError("A runner handoff requires the unmet check and its inspected source")
    return cast(RunnerHandoff, value)


def runner_plan(plan: Mapping[str, object]) -> RunnerPlan | None:
    tasks = cast(list[Mapping[str, object]], plan["tasks"])
    value = plan.get("runner")
    if value is None:
        if needs_conversation(tasks):
            raise ValueError("Assess the conversational target runner before proposing User-sim tasks")
        return None
    return validate_runner_plan(value, tasks)

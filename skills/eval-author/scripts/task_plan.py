# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Shared task designs, separate from authoring and execution lifecycle records."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Literal, NotRequired, TypedDict, cast

from interaction_types import InteractionPlan, validate_interaction_plan

TASK_PLAN_TEXT_FIELDS = ("id", "behavior", "expected_result", "grading")


class TaskPlan(InteractionPlan):
    id: str
    behavior: str
    expected_result: str
    grading: str
    title: NotRequired[str]
    input: NotRequired[str]
    example_ids: NotRequired[list[str]]
    verifier_type: NotRequired[str]
    scoring_rule: NotRequired[str]


def validate_task_plan(value: object) -> TaskPlan:
    if not isinstance(value, dict) or set(value) - TaskPlan.__annotations__.keys():
        raise ValueError("Task plans require the shared task design fields")
    for field in (*TASK_PLAN_TEXT_FIELDS, "interaction_type"):
        text = value.get(field)
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise ValueError(f"Task plan {field} requires bounded nonempty text")
    validate_interaction_plan(value)
    for field in ("title", "input", "scoring_rule", "verifier_type"):
        if field in value and (not isinstance(value[field], str) or not value[field].strip()):
            raise ValueError(f"Task plan {field} requires nonempty text")
    if value.get("verifier_type") not in {None, "Custom code", "LLMaJ", "Custom code + LLMaJ"}:
        raise ValueError("Unknown proposed verifier type")
    if "example_ids" in value:
        examples = value["example_ids"]
        if (
            not isinstance(examples, list)
            or not examples
            or any(not isinstance(item, str) or not item.strip() for item in examples)
            or len(set(examples)) != len(examples)
        ):
            raise ValueError("Task example identities must be nonempty and unique")
    return cast(TaskPlan, value)


class AuthoredTask(TypedDict):
    path: str
    workload_path: NotRequired[str]


class PlannedTask(TypedDict):
    owner: Literal["first_eval", "expansion"]
    design: TaskPlan
    provider: str
    authored: AuthoredTask | None
    approved: bool
    validated: bool
    executed: bool


def planned_tasks(repo: Path, state: dict) -> Iterator[PlannedTask]:
    import expansion_state
    import first_eval_state

    first = first_eval_state.record(state)
    if first is not None:
        progress = first_eval_state.progress(repo, state)
        assert progress is not None
        for task in first["plan"]["tasks"]:
            saved = first["tasks"].get(task["id"])
            authored: AuthoredTask | None = {"path": saved["path"]} if saved else None
            if authored and saved and "workload_path" in saved:
                authored["workload_path"] = saved["workload_path"]
            yield {
                "owner": "first_eval",
                "design": validate_task_plan(task),
                "provider": first["provider"],
                "authored": authored,
                "approved": progress["plan_approved"],
                "validated": progress["tasks"][task["id"]]["validated"],
                "executed": progress["tasks"][task["id"]]["executed"],
            }
    expansion = expansion_state.record(state)
    if expansion is not None and expansion["checkpoint"] == "scope":
        observed = expansion_state.observe(repo, state)
        progress = expansion_state.derive(state, observed)
        assert progress is not None
        creation = expansion.get("creation")
        approved = progress["stage"] == "scope_approved" or progress["scope_approved"]
        execution = progress["execution"]
        saved_execution = expansion.get("execution")
        selection = saved_execution["selection"] if saved_execution else None
        selected = {case["task_id"] for case in selection["cases"]} if selection else set()
        for task in expansion["plan"]["tasks"]:
            key = expansion_state.task_key(task)
            draft = creation["tasks"].get(key) if creation else None
            authored = {"path": draft["path"]} if draft else None
            if progress["stage"] == "scope_declined" and authored is None:
                continue
            yield {
                "owner": "expansion",
                "design": validate_task_plan(task),
                "provider": expansion["setup"],
                "authored": authored,
                "approved": approved,
                "validated": bool(
                    approved
                    and progress["creation"]
                    and any(
                        row["task"] == task["id"] and row["status"] == "passed" for row in progress["creation"]["rows"]
                    )
                ),
                "executed": bool(
                    execution
                    and execution["results_reviewed"]
                    and key in selected
                    and observed.get("acceptance", {}).get(key, {}).get("status") == "accepted"
                ),
            }

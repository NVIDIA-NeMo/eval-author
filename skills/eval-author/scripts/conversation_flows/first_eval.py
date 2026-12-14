# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Present creation decisions from supplied state and caller-observed artifacts."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import PurePosixPath

import conversation_templates as shared
import first_eval_state
import journey_state
from conversation_formatting import checklist, json_context, link, literal, mapping, text
from interaction_types import USER_SIM_SCENARIO_FILENAME
from runner_plan import needs_conversation, runner_plan

from . import first_eval_templates as copy

JOURNEYS = ("create",)
PREVIEWS: set[str] = set()
STAGES = {
    "first_eval_" + stage
    for stage in (
        "traces",
        "saved_design",
        "proposal",
        "validation_setup",
        "trajectory_settings",
        "execution_settings",
        "build_complete",
        "prepare_first",
        "build_progress",
        "review_first",
        "prepare_remaining",
        "remaining_progress",
        "review_suite",
        "ready_to_run",
        "run_progress",
        "results",
        "resume",
        "blockers",
        "simulation_disabled",
    )
}
CONTENT_FIELDS = {
    "input",
    "expected_result",
    "grading",
    "grading_limitation",
    "observed",
    "grade_explanation",
    "quality_failures",
    "identity_limitations",
    "reconciliation",
    "missing_execution_question",
    "task_rows",
}
LINK_FIELDS = {*copy.LINK_LABELS, "run_evidence", "attempt_evidence"}


def target_link(value: object, label: str, *, fragment: bool = False) -> str:
    value = mapping(value, "verified link", {"target", "fragment"})
    anchor = value.get("fragment")
    if fragment and not anchor:
        raise ValueError("Navigation requires a caller-verified fragment")
    return link(value.get("target"), label, fragment=anchor)


def named_link(facts: dict, key: str, *, fragment: bool = False, label: str | None = None) -> str:
    links = mapping(facts.get("links", {}), "links", LINK_FIELDS)
    return target_link(links.get(key), label or copy.LINK_LABELS[key], fragment=fragment)


def bound_links(state: dict, facts: dict) -> None:
    links = mapping(facts.get("links", {}), "links", LINK_FIELDS)
    paths = {
        "report": ".eval-author/report.html",
        "readme": ".eval-author/README.md",
        "tasks_markdown": ".eval-author/report_markdown/tasks.md",
        "runs_markdown": ".eval-author/report_markdown/runs.md",
        "rerun": ".eval-author/README.md",
        "tasks_view": ".eval-author/report.html",
    }
    record = first_eval_state.record(state)
    if record and record["first_task"] in record["tasks"]:
        paths["task_readme"] = record["tasks"][record["first_task"]]["path"] + "/README.md"
    if record and record["run_review"]:
        reviewed = record["run_review"]
        run = next((item for item in record["runs"] if item["id"] == reviewed["run_id"]), None)
        attempt = (
            next((item for item in run["attempts"] if item["id"] == reviewed["attempt_id"]), None) if run else None
        )
        if attempt and attempt["task_id"] in record["tasks"]:
            paths["task_rerun"] = record["tasks"][attempt["task_id"]]["path"] + "/README.md"
    for key, path in paths.items():
        if key in links:
            target = mapping(links[key], "verified link", {"target", "fragment"})
            if target.get("target") != str(PurePosixPath(state["repository"]) / path):
                raise ValueError("Artifact navigation must target the actual saved repository artifact")
    if "tasks_view" in links and links["tasks_view"].get("fragment") != "cases":
        raise ValueError("Tasks view requires the actual report navigation fragment")
    for key in ("run_evidence", "attempt_evidence"):
        if key not in links:
            continue
        if not isinstance(links[key], dict):
            raise ValueError("Evidence links must map exact retained paths to destinations")
        for path, target in links[key].items():
            target = mapping(target, "verified evidence link", {"target", "fragment"})
            if target.get("target") != str(PurePosixPath(state["repository"]) / path):
                raise ValueError("Evidence navigation must target its exact retained repository file")


def applicable_blockers(state: dict) -> dict:
    return {item["id"]: item for item in state["blockers"] if item["phase"] in {"setup", "ethos", state["journey"]}}


def adapter_task(record: dict, task: dict) -> dict:
    context = {
        "id": task["id"],
        "example_ids": task["example_ids"],
        "path": record["tasks"].get(task["id"], {}).get("path"),
    }
    for field in (
        "interaction_type",
        "state_requirements",
        "prerequisite_checks",
        "conversation_scenario",
    ):
        if field in task:
            context[field] = task[field]
    if task.get("interaction_type") == "user_sim" and context["path"]:
        context["expected_scenario_path"] = str(PurePosixPath(context["path"]) / USER_SIM_SCENARIO_FILENAME)
    return context


# Only a planned Harbor create or extend builds here. A reused integration that
# proves unusable, a planned handoff, or a failed build eligibility check hands off.
def external_handoff(record: dict | None) -> bool:
    assessment = runner_plan(record["plan"]) if record else None
    building = assessment is not None and assessment["target_action"] in ("create", "extend")
    return not building or bool(record and record.get("runner_handoff"))


def design_progress(state: dict) -> dict | None:
    record = first_eval_state.record(state)
    return first_eval_state.derive(state, {"tasks": {}, "files": {}}) if record else None


def adapter_handoff(state: dict, reason: str) -> str:
    record = first_eval_state.record(state)
    capture = first_eval_state.trajectory_capture(record) if record else None
    provider = state["setup"]
    if provider not in {"harbor", "gym"}:
        raise ValueError("Select the evaluation provider before an agent-integration handoff")
    progress = design_progress(state)
    approved = bool(progress and progress["scope_approved"])
    if record and approved and record["plan"].get("execution_path") == "gym_harbor":
        provider = "gym_harbor"
    context = {
        "repository": state["repository"],
        "agent": text(state.get("agent"), "actual agent"),
        "provider": provider,
        "ethos_path": state["ethos"]["path"],
        "design_approved": approved,
        "tasks": [adapter_task(record, task) for task in record["plan"]["tasks"]] if record and approved else [],
        "missing_connection": reason,
        "trajectory_capture": {
            "enabled": False,
            "pending": True,
        }
        if capture is None or (capture["mode"] == "optional" and capture["choice"] is None)
        else {
            "enabled": capture["mode"] == "automatic" or capture["choice"] is True,
            "directory": str(PurePosixPath(state["repository"]) / capture["directory"]),
            **(
                {"limitations": [capture["contents"], capture["implications"]]}
                if capture["mode"] == "unsupported"
                else {}
            ),
        },
    }
    if record and approved and any(task.get("interaction_type") == "user_sim" for task in record["plan"]["tasks"]):
        settings = first_eval_state.execution_settings(record)
        if "user_sim" in settings:
            context["simulator_settings"] = settings["user_sim"]
        selection = record.get("selection")
        if selection and progress and selection.get("settings_digest") == progress["settings_digest"]:
            context["execution_inputs"] = {
                "config": selection["config"],
                "inputs": selection.get("inputs", []),
            }
    if external_handoff(record):
        return copy.ADAPTER_HANDOFF.format(context=json_context(context))
    return copy.RUNNER_SETUP.format(opening=copy.RUNNER_SETUP_OPENING[approved], context=json_context(context))


def blocker_section(state: dict, facts: dict, stage: str) -> str | None:
    entries = facts.get("blockers", [])
    if not isinstance(entries, list):
        raise ValueError("Blockers must be a list")
    saved = applicable_blockers(state)
    explained = {}
    for entry in entries:
        entry = mapping(entry, "blocker", {"id", "step", "reason", "needed"})
        key = text(entry.get("id"), "blocker id")
        if key in explained or key not in saved:
            raise ValueError("Each blocker must explain a unique saved blocker")
        explained[key] = entry
    full_blockers = stage in {"execution_settings", "ready_to_run", "run_progress", "results", "blockers"}
    adapter = saved.get(copy.ADAPTER_BLOCKER_ID)
    if adapter and adapter["phase"] == "create" and (full_blockers or copy.ADAPTER_BLOCKER_ID in explained):
        entry = explained.get(copy.ADAPTER_BLOCKER_ID, {})
        explained[copy.ADAPTER_BLOCKER_ID] = {
            "step": copy.ADAPTER_BLOCKER_STEP,
            "reason": text(entry.get("reason") or adapter["message"], "missing agent integration"),
            "needed": (
                copy.ADAPTER_BLOCKER_NEEDED
                if external_handoff(first_eval_state.record(state))
                else copy.RUNNER_SETUP_NEEDED
                if (design_progress(state) or {}).get("scope_approved")
                else copy.RUNNER_SETUP_AFTER_APPROVAL_NEEDED
            ),
        }
    if full_blockers and set(explained) != set(saved):
        raise ValueError("Saved blockers must be explained with a specific needed action")
    if not explained:
        if stage == "blockers":
            raise ValueError("Save at least one blocker before rendering Blockers")
        return None
    lines = [shared.HANDOFF_BLOCKERS, ""]
    lines.extend(
        copy.BLOCKER.format(**{key: literal(entry.get(key), key) for key in ("step", "reason", "needed")})
        for _, entry in sorted(explained.items())
    )
    if adapter and adapter["phase"] == "create" and copy.ADAPTER_BLOCKER_ID in explained:
        lines.extend(["", adapter_handoff(state, explained[copy.ADAPTER_BLOCKER_ID]["reason"])])
    return "\n".join(lines)


def planning_progress(state: dict) -> str:
    rows = journey_state.checklist(state)
    # Pending source/design choices remain current even when later execution is blocked.
    rows[-1].update(complete=False, current=True)
    return shared.NEXT_STEPS + "\n\n" + checklist(rows)


def source_prompt(state: dict) -> str:
    result = copy.TRACE_INTRO
    if not first_eval_state.trace_choice(state):
        result += "\n\n" + copy.TRACE_QUESTION + "\n\n" + "\n".join(f"- {label}" for label in copy.TRACE_CHOICES)
    return result


def interaction_details(title: str, task: dict) -> str | None:
    details = []
    for field, label in copy.INTERACTION_FIELDS.items():
        value = task.get(field)
        if value:
            value = ", ".join(value) if isinstance(value, list) else value
            details.append(f"- **{label}:** {literal(value, field)}")
    if not details:
        return None
    return copy.INTERACTION_TITLE.format(task_id=literal(title, "task ID")) + "\n\n" + "\n".join(details)


def runner_connection(plan: dict) -> list[str]:
    lines = []
    assessment = runner_plan(plan)
    if assessment:
        lines.append(
            copy.RUNNER_PLAN[assessment["target_action"]].format(
                capability=copy.RUNNER_CAPABILITIES[assessment["capability"]],
                reason=literal(assessment["reason"], "runner reason"),
            )
        )
    if needs_conversation(plan["tasks"]):
        lines.append(copy.CUSTOMER_RUNNER)
    return lines


def task_table(tasks: list[dict]) -> str:
    from interaction_types import interaction_type_label

    rows = [copy.TASK_TABLE]
    for task in tasks:
        task_id = literal(task.get("task_id") or copy.NOT_DOCUMENTED, "task_id", table=True)
        behavior = literal(task.get("behavior_tested") or copy.NOT_DOCUMENTED, "behavior_tested", table=True)
        expected = literal(task.get("expected_outcome") or copy.NOT_DOCUMENTED, "expected_outcome", table=True)
        verifier_type = literal(task.get("verifier_type") or copy.NOT_DOCUMENTED, "verifier_type", table=True)
        scoring = literal(task.get("scoring_rule") or copy.NOT_DOCUMENTED, "scoring_rule", table=True)
        interaction = ""
        if task.get("interaction_type") is not None:
            label = interaction_type_label(task["interaction_type"])
            interaction = copy.INTERACTION_TYPE.format(label=label)
        scenario = ""
        if task.get("user_sim_scenario") is not None:
            identity = task["user_sim_scenario"]
            scenario = copy.NEUTRAL_SCENARIO.format(
                task_id=literal(identity["task_id"], "scenario task ID", table=True),
                path=literal(identity["path"], "scenario path", table=True),
            )
        rows.append(
            f"| {interaction}**{task_id}** - {behavior}{scenario} | {expected} | **{verifier_type}** {scoring} |"
        )
    return "\n".join(rows)


def authored_rows(record: dict, facts: dict, observed: dict, task_ids: list[str]) -> list[dict]:
    supplied = facts.get("task_rows")
    if not isinstance(supplied, list) or len(supplied) != len(task_ids):
        raise ValueError("Supply one current authored task row per reviewed task from the saved report snapshot")
    rows = []
    planned = {task["id"]: task for task in record["plan"]["tasks"]}
    for task_id, row in zip(task_ids, supplied, strict=True):
        row = mapping(
            row,
            "authored task row",
            {
                "task_id",
                "task_sha256",
                "behavior_tested",
                "expected_outcome",
                "verifier_type",
                "scoring_rule",
                "interaction_type",
                "user_sim_scenario",
            },
        )
        if row.get("task_id") != task_id or row.get("task_sha256") != observed["tasks"].get(task_id):
            raise ValueError("Authored task rows must match the saved task order and fresh task digests")
        if row["task_sha256"] != record["tasks"][task_id]["sha256"]:
            raise ValueError("Authored task rows must describe current task files")
        design = planned[task_id]
        if row.get("interaction_type") != design.get("interaction_type"):
            raise ValueError("Authored interaction types must match the saved design")
        scenario = row.get("user_sim_scenario")
        if design.get("interaction_type") == "user_sim":
            scenario = mapping(scenario, "neutral scenario identity", {"task_id", "user_type", "path", "digest"})
            if (
                scenario.get("task_id") != task_id
                or scenario.get("user_type") != "neutral"
                or scenario.get("path") != record["tasks"][task_id]["path"] + "/" + USER_SIM_SCENARIO_FILENAME
                or not scenario.get("digest")
                or observed["files"].get(scenario["path"]) != scenario["digest"]
            ):
                raise ValueError("Authored user-sim rows require the current neutral scenario identity")
        elif scenario is not None:
            raise ValueError("Only User-sim tasks have a neutral scenario identity")
        rows.append(row)
    return rows


def proposal(record: dict) -> str:
    plan = record["plan"]
    tasks = plan["tasks"]
    breadth_request = plan.get("breadth_request")
    if breadth_request is not None:
        breadth_request = mapping(breadth_request, "broader proposal request", {"source"})
        text(breadth_request.get("source"), "explicit broader proposal request source")
    elif not 1 <= len(tasks) <= 3 or any(len(task["example_ids"]) != 1 for task in tasks):
        raise ValueError(
            "Propose 1–3 tasks with one distinct input example per task unless the user explicitly requested "
            "a broader scope; retain that request in plan.breadth_request.source"
        )
    presentation = plan.get("presentation", {})
    if not isinstance(presentation, dict):
        raise ValueError("Proposal presentation must be an object")
    rows = [
        {
            "task_id": task["id"],
            "behavior_tested": task.get("behavior"),
            "expected_outcome": task.get("expected_result"),
            "verifier_type": task.get("verifier_type"),
            "scoring_rule": task.get("scoring_rule"),
            "interaction_type": task.get("interaction_type"),
        }
        for task in tasks
    ]
    examples = len({example for task in tasks for example in task["example_ids"]})
    interactions = [details for task in tasks if (details := interaction_details(task["id"], task))]
    return "\n\n".join(
        [
            copy.PROPOSAL_INTRO,
            task_table(rows),
            *interactions,
            *runner_connection(plan),
            literal(presentation.get("coverage_note"), "coverage_note"),
            copy.FIRST_CHOICE.format(task_id=literal(record["first_task"], "first task ID")),
            copy.PROPOSAL_PROCESS.format(tasks=len(tasks), examples=examples),
            copy.BUILD_CHOICES,
            copy.PROPOSAL_QUESTION,
        ]
    )


def saved_design(state: dict, record: dict, observed: dict) -> str:
    historical = deepcopy(state)
    prior_record = first_eval_state.record(historical)
    assert prior_record is not None
    prior_record.pop("saved_design_review", None)
    prior = first_eval_state.derive(historical, observed)
    assert prior is not None
    tasks = record["plan"]["tasks"]
    rows = [copy.SAVED_DESIGN_TABLE]
    rows.extend(
        "| "
        + literal(task["id"], "saved task ID", table=True)
        + " | "
        + literal(task.get("behavior") or copy.SAVED_BEHAVIOR_UNKNOWN, "saved task behavior", table=True)
        + " |"
        for task in tasks
    )
    choice = first_eval_state.trace_choice(state)
    source = (
        copy.SAVED_SOURCE_ETHOS
        if choice == "none"
        else copy.SAVED_SOURCE_TRACES
        if choice
        else copy.SAVED_SOURCE_UNKNOWN
    )
    approval = record["plan_approval"]
    approval_status = (
        copy.SAVED_APPROVAL_CURRENT
        if approval and approval["digest"] == prior["plan_digest"]
        else copy.SAVED_APPROVAL_STALE
        if approval
        else copy.SAVED_APPROVAL_UNKNOWN
    )
    return "\n\n".join(
        [
            copy.SAVED_DESIGN_INTRO,
            copy.SAVED_DESIGN_COUNTS.format(
                tasks=len(tasks), examples=len({example for task in tasks for example in task["example_ids"]})
            ),
            "\n".join(rows),
            copy.SAVED_DESIGN_SOURCE.format(source=source),
            copy.SAVED_DESIGN_APPROVAL.format(approval=approval_status),
            copy.SAVED_DESIGN_PROGRESS.format(
                tasks=len(tasks),
                **{
                    key: sum(task[key] for task in prior["tasks"].values())
                    for key in ("created", "validated", "executed")
                },
            ),
            "\n".join("- " + choice for choice in copy.SAVED_DESIGN_CHOICES),
            copy.SAVED_DESIGN_QUESTION,
        ]
    )


def trajectory_choices() -> str:
    return "\n".join(f"- **{choice}**" for choice in copy.TRAJECTORY_CHOICES)


def trajectory_settings(record: dict) -> str:
    capture = first_eval_state.trajectory_capture(record)
    if capture is None:
        return ""
    parts = []
    if capture["mode"] == "unsupported":
        parts.append(
            " ".join(
                [
                    copy.TRAJECTORY_UNSUPPORTED,
                    copy.TRAJECTORY_RETAINED.format(
                        contents=literal(capture["contents"], "trajectory capture limitation").rstrip(".")
                    ),
                    copy.TRAJECTORY_INTRO,
                    literal(capture["implications"], "trajectory capture implications").rstrip(".") + ".",
                ]
            )
        )
    else:
        if capture["mode"] == "optional" and capture["choice"] is None:
            parts.append(copy.TRAJECTORY_QUESTION)
        parts.append(
            copy.TRAJECTORY_CONTENTS.format(contents=literal(capture["contents"], "trajectory contents").rstrip("."))
            + " "
            + copy.TRAJECTORY_INTRO
        )
        if capture["choice"] is not False:
            parts.append(
                copy.TRAJECTORY_DETAILS.format(
                    directory=literal(capture["directory"], "trajectory directory"),
                    implications=literal(capture["implications"], "trajectory implications").rstrip("."),
                    location_choice=copy.TRAJECTORY_LOCATION_CHOICE if capture["mode"] == "optional" else "",
                )
            )
        if capture["mode"] == "automatic":
            parts.append(copy.TRAJECTORY_AUTOMATIC)
        elif capture["choice"] is not None:
            parts.append(copy.TRAJECTORY_ENABLED if capture["choice"] else copy.TRAJECTORY_DECLINED)
    return "\n\n".join(parts)


def execution_settings(record: dict, progress: dict) -> str:
    settings = first_eval_state.execution_settings(record)
    questions = settings.get("open_questions")
    if not isinstance(questions, list):
        raise ValueError("Execution settings need open_questions, including an empty list when resolved")
    values = (
        literal(settings.get("attempts"), "attempts"),
        literal(settings.get("validation"), "validation"),
        literal(settings.get("limits"), "limits"),
        "; ".join(literal(item, "open question") for item in questions) or copy.NO_OPEN_QUESTIONS,
    )
    bullets = "\n".join(f"- **{label}:** {value}" for label, value in zip(copy.SETTINGS_LABELS, values, strict=True))
    capture = first_eval_state.trajectory_capture(record)
    summary = ""
    if capture:
        status = (
            capture["mode"]
            if capture["mode"] != "optional"
            else "pending"
            if capture["choice"] is None
            else "enabled"
            if capture["choice"]
            else "declined"
        )
        summary = copy.TRAJECTORY_SUMMARY.format(status=copy.TRAJECTORY_SUMMARY_STATUS[status])
        if status in {"automatic", "enabled"}:
            summary += " " + copy.TRAJECTORY_SUMMARY_DIRECTORY.format(
                directory=literal(capture["directory"], "trajectory directory")
            )
    if first_eval_state.user_sim_tasks(record):
        simulation = settings.get("user_sim")
        if simulation is None:
            bullets += "\n" + copy.SIMULATOR_SETTINGS_PENDING
        else:
            bullets += "\n" + copy.SIMULATOR_SETTINGS.format(
                agent_model=literal(simulation["agent_model"], "simulator agent and model"),
                limits=literal(simulation["conversation_limits"], "conversation limits"),
            )
    plan = record.get("execution_plan")
    building_started = progress["first_task_build"]["current"] or any(
        task["id"] in record["tasks"] for task in record["plan"]["tasks"]
    )
    early = progress["build_and_run"] and not building_started
    introduction = (
        copy.EARLY_SETTINGS_INTRO
        if early and progress["execution_build_setup_needed"]
        else copy.UPDATED_SETTINGS_INTRO
        if progress["build_and_run"] and not progress["suite_approved"]
        else copy.SETTINGS_INTRO
    )
    parts = [introduction]
    if plan:
        parts.append(
            copy.EXECUTION_PLAN.format(agent=literal(plan["agent"], "agent"), model=literal(plan["model"], "model"))
        )
        parts.append(
            "\n".join(
                copy.EXECUTION_CASE.format(
                    task=literal(case["task_id"], "task ID"),
                    examples=len(case["example_ids"]),
                    example_noun="input example" if len(case["example_ids"]) == 1 else "input examples",
                    attempts=case["attempts"],
                    attempt_noun="attempt" if case["attempts"] == 1 else "attempts",
                    unit="example" if record["provider"] == "gym" else "task",
                )
                for case in plan["cases"]
            )
        )
    parts.append(bullets)
    if summary:
        parts.append(summary)
    if progress["build_and_run"]:
        resolved = progress["execution_settings_resolved"] and progress["execution_plan_current"]
        if resolved and progress["execution_permission_revoked"]:
            parts.extend([copy.SIMULATION_RUN_REVOKED, copy.RUN_QUESTION])
        else:
            parts.append(
                (copy.EARLY_SETTINGS_READY if early else copy.UPDATED_SETTINGS_READY)
                if resolved
                else (
                    copy.EARLY_SETTINGS_QUESTION
                    if progress["execution_build_setup_needed"]
                    else copy.UPDATED_SETTINGS_QUESTION
                )
            )
    return "\n\n".join(parts)


def validation_setup(record: dict, progress: dict) -> str:
    if not progress["scope_approved"]:
        raise ValueError("Save scope approval before asking for verifier validation setup")
    if not progress["validation_setup_current"]:
        raise ValueError("Save current verifier validation setup and missing inputs before asking for them")
    if progress["validation_setup_ready"]:
        raise ValueError(
            "Verifier validation setup is already resolved; continue the saved build without another pause"
        )
    setup = record["validation_setup"]
    return "\n\n".join(
        [
            copy.VALIDATION_SETUP_INTRO,
            "\n".join("- " + literal(item, "verifier requirement") for item in setup["requirements"]),
            copy.VALIDATION_SETUP_QUESTIONS,
            "\n".join("- " + literal(item, "missing verifier input") for item in setup["open_questions"]),
        ]
    )


def build_rows(
    labels: dict,
    steps: dict,
    facts: dict,
    *,
    counts: dict | None = None,
    blocked_steps: set | None = None,
    show_skills: bool = True,
) -> str:
    blocked = None
    if blocked_steps is None and facts.get("blockers"):
        blocked = next((step for step in labels if steps[step] == "in_progress"), None)
        blocked = blocked or next((step for step in labels if steps[step] != "complete"), None)
    rows = []
    for key, label in labels.items():
        status = "blocked" if key == blocked or key in (blocked_steps or ()) else steps[key]
        if counts and key in counts:
            label = copy.BUILD_TASK_COUNTS.format(label=label, **counts[key])
        rows.append(
            (copy.BUILD_ROW if show_skills else copy.RUN_ROW).format(
                checked="x" if status == "complete" else " ",
                label=label,
                skill=copy.BUILD_SKILLS[key],
                status=copy.BUILD_STATUSES[status],
            )
        )
    return "\n".join(rows)


def build_checklist(record: dict, progress: dict, facts: dict) -> str:
    labels = dict(copy.BUILD_STEPS)
    if record["provider"] == "gym":
        labels["grading"] = copy.GYM_BUILD_GRADING
    return (
        copy.BUILD_HEADING.format(task_id=literal(record["first_task"], "first task ID"))
        + "\n\n"
        + build_rows(labels, progress["first_task_build"]["steps"], facts)
    )


def remaining_checklist(progress: dict, facts: dict) -> str:
    build = progress["remaining_build"]
    parts = [copy.REMAINING_HEADING]
    if not build["task_ids"]:
        parts.append(copy.NO_REMAINING_TASKS)
    parts.append(build_rows(copy.REMAINING_STEPS, build["steps"], facts, counts=build["counts"]))
    return "\n\n".join(parts)


def run_checklist(record: dict, progress: dict, facts: dict) -> str:
    activity = progress["run_progress"]
    if not activity["current"] or progress["suite"]["complete"]:
        raise ValueError("Run progress requires current authorized runtime evidence for unfinished executions")
    reviewed = (
        progress["reviewed_run_current"] and record["run_review"]["run_id"] in progress["suite"]["selected_run_ids"]
    )
    steps = {
        "validation": "complete",
        "execution": "in_progress" if activity["status"] == "running" else "waiting",
        "review": "complete" if reviewed else "pending",
        "artifacts": "pending",
    }
    infrastructure = ungraded = 0
    unavailable = False
    seen = set()
    job_errors = []
    for run in record["runs"]:
        if run["id"] not in progress["suite"]["selected_run_ids"]:
            continue
        status = progress["runs"][run["id"]]
        if run["role"] == "agent" and run["status"] == "infrastructure_error" and status["reviewable"]:
            job_errors.append(literal(run["id"], "failed native job identity"))
        for attempt in run["attempts"]:
            if attempt["native_id"] in seen:
                continue
            seen.add(attempt["native_id"])
            if run["role"] != "agent":
                continue
            if not status["attempts"][attempt["id"]]["reviewable"]:
                unavailable = True
                continue
            infrastructure += attempt["status"] == "infrastructure_error"
            ungraded += attempt["status"] == "completed" and not attempt["rewards"]
    blocked_steps = {
        key
        for key, label in copy.RUN_STEPS.items()
        if any(isinstance(entry, dict) and entry.get("step") == label for entry in (facts.get("blockers") or []))
    }
    parts = [
        copy.RUN_HEADING,
        build_rows(copy.RUN_STEPS, steps, facts, blocked_steps=blocked_steps, show_skills=False),
        copy.RUN_ATTEMPTS.format(
            completed=progress["suite"]["completed_attempts"],
            planned=progress["suite"]["planned_attempts"],
            infrastructure=infrastructure,
            ungraded=ungraded,
        ),
        copy.RUN_IDENTITY.format(run=literal(activity["run_id"], "native run identity")),
    ]
    parts.append(
        copy.RUN_CURRENT_TASKS.format(
            tasks=", ".join(literal(key, "current task ID") for key in activity["active_task_ids"])
        )
        if activity["active_task_ids"]
        else copy.RUN_TASK_UNKNOWN
    )
    if unavailable:
        parts.append(copy.RUN_EVIDENCE_PENDING)
    if job_errors:
        parts.append(copy.RUN_JOB_ERRORS.format(runs=", ".join(job_errors)))
    return "\n\n".join(parts)


def first_review(record: dict, progress: dict, facts: dict) -> str:
    status = progress["tasks"][record["first_task"]]
    if not progress["scope_approved"] or not status["created"] or not status["environment_proven"]:
        raise ValueError("First-task review requires saved scope approval, current task files, and environment proof")
    if not status["validated"]:
        raise ValueError(
            "First-task review requires current passed verifier validation, including model-based checks when used"
        )
    if (
        record.get("first_task_build")
        and not progress["first_task_approved"]
        and not (progress["first_task_build"]["current"] and progress["first_task_build"]["complete"])
    ):
        raise ValueError("Complete the current first-task build checklist before requesting first-task review")
    rows = authored_rows(record, facts, facts["observations"], [record["first_task"]])
    return "\n\n".join(
        [
            copy.FIRST_REVIEW_INTRO.format(task_id=literal(record["first_task"], "first task ID")),
            copy.FIRST_REVIEW_ACTION.format(
                report=named_link(facts, "tasks_view", fragment=True, label=copy.FIRST_REVIEW_REPORT_LABEL),
                markdown=named_link(facts, "tasks_markdown", label=copy.FIRST_REVIEW_MARKDOWN_LABEL),
            ),
            task_table(rows),
            copy.FIRST_REVIEW_STATUS.format(
                validation=copy.VALIDATION_PASSED,
                execution=copy.EXECUTION_COMPLETED if status["executed"] else copy.EXECUTION_PENDING,
            ),
            copy.VERIFIER_LIMITATION.format(limitation=literal(facts["grading_limitation"], "verifier limitation"))
            if facts.get("grading_limitation")
            else copy.NOT_DOCUMENTED_LIMITATION,
            named_link(facts, "task_readme"),
            copy.FIRST_QUESTION,
        ]
    )


def suite_review(record: dict, progress: dict, facts: dict) -> str:
    if not progress["suite_review_ready"]:
        raise ValueError(
            "Suite review requires the approved first task, current task files and environments, passed verifier validation, "
            "and report artifacts"
        )
    if facts.get("blockers"):
        raise ValueError("Resolve task-review blockers before presenting the suite for approval")
    tasks = record["plan"]["tasks"]
    rows = authored_rows(record, facts, facts["observations"], [task["id"] for task in tasks])
    statuses = progress["tasks"].values()
    parts = [
        copy.SUITE_REVIEW_INTRO.format(
            tasks=len(tasks), examples=len({example for task in tasks for example in task["example_ids"]})
        ),
        copy.SUITE_REVIEW_ACTION.format(
            report=named_link(facts, "tasks_view", fragment=True, label=copy.FIRST_REVIEW_REPORT_LABEL),
            markdown=named_link(facts, "tasks_markdown", label=copy.FIRST_REVIEW_MARKDOWN_LABEL),
        ),
        task_table(rows),
        copy.SUITE_REVIEW_STATUS.format(
            tasks=len(tasks),
            environments=sum(status["environment_proven"] for status in statuses),
            validated=sum(status["validated"] for status in statuses),
            executed=sum(status["executed"] for status in statuses),
        ),
    ]
    limitations = list(
        dict.fromkeys(item for task in tasks for item in record["tasks"][task["id"]].get("limitations", []))
    )
    if limitations:
        parts.append(
            copy.LIMITATIONS.format(limitations="; ".join(literal(item, "task limitation") for item in limitations))
        )
    parts.append(copy.BUILD_SUITE_QUESTION if record.get("build_choice") else copy.SUITE_QUESTION)
    return "\n\n".join(parts)


def evidence_links(facts: dict, key: str, references: list[dict], identity: str) -> str:
    links = mapping(facts.get("links", {}), "links", LINK_FIELDS)
    targets = links.get(key)
    if not isinstance(targets, dict) or set(targets) != {ref["path"] for ref in references}:
        raise ValueError("Evidence navigation must identify the exact retained run or attempt files")
    return " · ".join(
        target_link(targets[ref["path"]], identity + ": " + PurePosixPath(ref["path"]).name) for ref in references
    )


def pending_suite_review(progress: dict) -> bool:
    return bool(
        not progress["suite_approved"]
        and progress["first_task_approved"]
        and progress["suite"]["complete"]
        and progress["reviewed_run_current"]
        and all(
            all(status[field] for field in ("created", "validated", "executed"))
            for status in progress["tasks"].values()
        )
    )


def incomplete_inventory(progress: dict) -> list[str]:
    pending = [
        key
        for key, status in progress["tasks"].items()
        if not all(status[field] for field in ("created", "validated", "executed"))
    ]
    return [
        copy.SUITE_APPROVAL_PENDING
        if pending_suite_review(progress)
        else copy.INCOMPLETE.format(tasks=literal(", ".join(pending) or copy.PENDING_RUN, "unfinished tasks")),
        "\n".join(
            copy.TASK_STATUS.format(
                task=literal(task_id, "task id"),
                **{key: copy.YES if status[key] else copy.NO for key in ("created", "validated", "executed")},
            )
            for task_id, status in progress["tasks"].items()
        ),
    ]


def suite_summary(progress: dict) -> str:
    suite = progress["suite"]
    parts = [
        copy.SUITE_COUNTS.format(
            completed=suite["completed_attempts"],
            planned=suite["planned_attempts"],
            runs=len(suite["selected_run_ids"]),
            observed=suite["observed_attempts"],
            run_ids=literal(", ".join(suite["selected_run_ids"]) or copy.NO_RUNS, "run ids"),
        )
    ]
    if suite.get("job_errors"):
        parts.append(
            copy.JOB_ERRORS.format(
                runs=literal(", ".join(suite["job_errors"]), "failed jobs"),
                recovery=copy.RECOVERY_COMPLETE if suite["complete"] else copy.RECOVERY_PENDING,
            )
        )
    return "\n\n".join(parts)


def attempt_counts(progress: dict, run: dict) -> dict:
    attempts = progress["runs"][run["id"]]["attempts"]
    # Task revisions identify inputs, not this native job's repetition quota.
    return {
        "run": literal(run["id"], "run id"),
        "retained": len(run["attempts"]),
        "completed": sum(item["completed"] for item in attempts.values()),
        "infrastructure": sum(
            item["status"] == "infrastructure_error" and attempts[item["id"]]["reviewable"] for item in run["attempts"]
        ),
        "ungraded": sum(
            item["status"] == "completed" and not item["rewards"] and attempts[item["id"]]["reviewable"]
            for item in run["attempts"]
        ),
        "unavailable": sum(not item["reviewable"] for item in attempts.values()),
    }


def results_navigation(record: dict, facts: dict) -> str:
    if record["provider"] == "gym":
        return copy.GYM_RESULTS_REVIEW.format(
            report=named_link(facts, "report", label=copy.RESULTS_REPORT_LABEL),
            readme=named_link(facts, "readme", label=copy.FIRST_REVIEW_README_LABEL),
        )
    return copy.RESULTS_REVIEW.format(
        report=named_link(facts, "report", label=copy.RESULTS_REPORT_LABEL),
        markdown=named_link(facts, "runs_markdown", label=copy.RESULTS_MARKDOWN_LABEL),
    )


def unavailable_results(record: dict, progress: dict, facts: dict) -> str:
    parts = [
        results_navigation(record, facts),
        *incomplete_inventory(progress),
        suite_summary(progress),
        copy.REVIEW_UNAVAILABLE,
    ]
    if record["run_review"]:
        parts.append(
            copy.HISTORICAL_REVIEW.format(
                run=literal(record["run_review"]["run_id"], "saved run id"),
                attempt=literal(record["run_review"]["attempt_id"], "saved attempt id"),
            )
        )
    for run in record["runs"]:
        if run["id"] in progress["suite"]["selected_run_ids"]:
            parts.append(
                copy.RUN_INVENTORY.format(role=literal(run["role"], "run role"), **attempt_counts(progress, run))
            )
            repository = PurePosixPath(facts["links"]["report"]["target"]).parent.parent
            current = [
                link(str(repository / ref["path"]), run["id"] + ": " + PurePosixPath(ref["path"]).name)
                for ref in run["evidence"]
                if facts["observations"]["files"].get(ref["path"]) == ref["digest"]
            ]
            parts.append(copy.RUN_EVIDENCE.format(links=" · ".join(current)) if current else copy.RUN_LINK_UNAVAILABLE)
    if facts.get("links", {}).get("rerun"):
        parts.append(copy.RERUN.format(instructions=named_link(facts, "rerun", fragment=True)))
    parts.append(literal(facts.get("reconciliation"), "agreed versus delivered reconciliation"))
    if not facts.get("blockers"):
        parts.extend([shared.HANDOFF_BLOCKERS, copy.MISSING_REVIEW_BLOCKER])
    return "\n\n".join(parts)


def results(record: dict, progress: dict, facts: dict, journey: str) -> str:
    review = record["run_review"]
    if (
        not review
        or not progress["reviewed_run_current"]
        or review["run_id"] not in progress["suite"]["selected_run_ids"]
    ):
        return unavailable_results(record, progress, facts)
    run = next(item for item in record["runs"] if item["id"] == review["run_id"])
    attempt = next(item for item in run["attempts"] if item["id"] == review["attempt_id"])
    selected = record["selection"]
    parts = [results_navigation(record, facts)]
    if not progress["complete"]:
        parts.extend(incomplete_inventory(progress))
    parts.append(suite_summary(progress))
    parts.append(
        copy.RUN_COUNTS.format(
            quality=literal(facts.get("quality_failures"), "quality_failures"), **attempt_counts(progress, run)
        )
    )
    design = next(task for task in record["plan"]["tasks"] if task["id"] == attempt["task_id"])
    if design.get("interaction_type") is not None:
        from interaction_types import interaction_type_label

        parts.append(copy.RESULT_INTERACTION_TYPE.format(label=interaction_type_label(design["interaction_type"])))
    if design.get("interaction_type") == "user_sim":
        simulation = selected["user_sim"]
        settings = first_eval_state.execution_settings(record)["user_sim"]
        parts.append(
            copy.RESULT_USER_SIM.format(
                task_id=literal(attempt["task_id"], "scenario task ID"),
                path=literal(simulation["scenarios"][attempt["task_id"]]["path"], "scenario path"),
                agent_model=literal(settings["agent_model"], "simulator agent and model"),
                limits=literal(settings["conversation_limits"], "conversation limits"),
            )
        )
    parts.append(
        copy.ATTEMPT_REVIEW.format(
            run=literal(run["id"], "run id"),
            attempt=literal(attempt["id"], "attempt id"),
            native=literal(attempt["native_id"], "native identity"),
            rewards=literal(json.dumps(attempt["rewards"], sort_keys=True, ensure_ascii=False), "grades"),
            agent=literal(selected["agent"], "agent"),
            model=literal(selected["model"], "model"),
            **{
                key: literal(facts.get(key), key)
                for key in ("input", "observed", "grade_explanation", "identity_limitations")
            },
        )
    )
    parts.extend(
        [
            copy.RUN_EVIDENCE.format(links=evidence_links(facts, "run_evidence", run["evidence"], run["id"])),
            copy.ATTEMPT_EVIDENCE.format(
                links=evidence_links(facts, "attempt_evidence", attempt["evidence"], attempt["id"])
            ),
        ]
    )
    if not review["limitations"]:
        raise ValueError("Run review must state material evidence limitations, including unknown model health")
    parts.append(
        copy.LIMITATIONS.format(limitations="; ".join(literal(item, "limitation") for item in review["limitations"]))
    )
    parts.append(copy.RERUN.format(instructions=named_link(facts, "rerun", fragment=True)))
    if facts.get("links", {}).get("task_rerun"):
        parts.append(named_link(facts, "task_rerun", fragment=True))
    parts.append(literal(facts.get("reconciliation"), "agreed versus delivered reconciliation"))
    if progress["complete"]:
        if progress["audit_decision"] is None:
            raise ValueError("Save the pending audit invitation before presenting the completed evaluation handoff")
        parts.append("\n".join(f"- [x] {label}" for label in (*shared.CHECKLIST_LABELS, shared.JOURNEYS[journey])))
        if progress["audit_decision"] == "pending":
            parts.append(copy.AUDIT_QUESTION)
    elif not facts.get("blockers"):
        parts.extend(
            [
                shared.HANDOFF_BLOCKERS,
                copy.SUITE_REVIEW_BLOCKER if pending_suite_review(progress) else copy.INCOMPLETE_EXECUTION_BLOCKER,
            ]
        )
    return "\n\n".join(parts)


def render(payload: dict) -> str:
    stage = payload["stage"]
    if stage not in STAGES or "journey" in payload or "ready" in payload:
        raise ValueError("Creation stages require saved state without journey or readiness overrides")
    state = payload.get("state")
    if not isinstance(state, dict):
        raise ValueError("Supply reconciled journey state")
    journey_state.validate(state)
    if type(payload.get("revision")) is not int or payload["revision"] != state["revision"]:
        raise ValueError("State revision differs; reload state and rebuild the presentation input")
    if state["journey"] not in JOURNEYS:
        raise ValueError("Creation conversations require the saved create flow")
    if stage != "first_eval_blockers" and state["ethos"]["stage"] != "complete":
        raise ValueError("Confirm ETHOS.md before creating evaluation tasks")
    if stage != "first_eval_blockers" and not all(row["complete"] for row in journey_state.checklist(state)[:2]):
        raise ValueError("Resolve shared prerequisites and confirm ETHOS.md before creating evaluation tasks")
    facts = mapping(
        payload.get("facts", {}),
        "creation facts",
        CONTENT_FIELDS
        | {"observations", "links", "blockers", "access_ready"}
        | ({"previous_progress"} if stage in {"first_eval_build_progress", "first_eval_remaining_progress"} else set()),
    )
    previous_progress = text(facts["previous_progress"], "previous_progress") if "previous_progress" in facts else None
    bound_links(state, facts)
    if "access_ready" in facts and type(facts["access_ready"]) is not bool:
        raise ValueError("access_ready must be an observed boolean")
    stage = stage.removeprefix("first_eval_")
    record = first_eval_state.record(state)
    progress = None
    completed_results = False
    if record and (record.get("saved_design_review") or stage == "saved_design") and stage != "blockers":
        observed = facts.get("observations")
        if not isinstance(observed, dict):
            raise ValueError("Supply freshly observed task and evidence digests")
        progress = first_eval_state.derive(state, observed)
        assert progress is not None
        if progress["saved_design_review_needed"]:
            if stage == "resume":
                stage = "saved_design"
            elif stage != "saved_design":
                raise ValueError("Confirm how to proceed with the saved design before continuing")
    if stage == "saved_design":
        if record is None:
            raise ValueError("Save the discovered task design before asking whether to resume it")
        observed = facts.get("observations")
        if not isinstance(observed, dict):
            raise ValueError("Supply freshly observed task and evidence digests")
        return planning_progress(state) + "\n\n" + saved_design(state, record, observed) + "\n"
    choice = first_eval_state.trace_choice(state)
    if stage == "resume" and not choice:
        stage = "traces"
    if stage == "traces":
        result = planning_progress(state) + "\n\n" + source_prompt(state)
    elif stage == "blockers":
        return (blocker_section(state, facts, stage) or "") + "\n"
    else:
        if stage == "proposal" and not choice:
            raise ValueError(
                "Save the user’s choice of whether to include existing traces before presenting a proposal"
            )
        if stage == "resume" and first_eval_state.record(state) is None:
            raise ValueError("Save a small, concrete first-evaluation proposal before resuming the selected source")
        observed = facts.get("observations")
        if not isinstance(observed, dict):
            raise ValueError("Supply freshly observed task and evidence digests")
        progress = progress or first_eval_state.derive(state, observed)
        if progress is None:
            raise ValueError("Save a first-evaluation proposal record before rendering")
        record = first_eval_state.record(state)
        assert record is not None
        if stage == "resume":
            stage = progress["next_stage"]
        if progress["user_simulation_blocked"] and stage != "results":
            return copy.SIMULATION_DISABLED + "\n"
        if stage == "simulation_disabled":
            raise ValueError("The selected suite has no disabled simulation work")
        if stage == "proposal":
            if progress["scope_approved"]:
                raise ValueError("Scope is already approved; resume the saved next stage")
            if not record["plan"].get("trace_choice"):
                raise ValueError("Copy the saved source choice into the proposal before presenting its design")
            return planning_progress(state) + "\n\n" + proposal(record) + "\n"
        if stage == "validation_setup":
            result = planning_progress(state) + "\n\n" + validation_setup(record, progress)
        elif (
            stage in {"prepare_first", "build_progress", "prepare_remaining", "remaining_progress"}
            and progress["execution_build_setup_needed"]
        ):
            raise ValueError("Resolve build-and-run settings before task construction")
        elif (
            stage in {"prepare_first", "build_progress", "prepare_remaining", "remaining_progress"}
            and progress["validation_setup_needed"]
        ):
            if stage in {"prepare_remaining", "remaining_progress"} and not progress["first_task_approved"]:
                raise ValueError("Save first-task approval before preparing remaining tasks")
            if not progress["scope_approved"]:
                raise ValueError("Save scope approval before preparing tasks")
            raise ValueError("Resolve and save verifier validation setup before task construction")
        elif stage in {"trajectory_settings", "execution_settings"}:
            if not progress["scope_approved"]:
                raise ValueError("Save scope approval before displaying execution settings")
            if progress["build_only"]:
                raise ValueError("Build-only does not require agent-run settings")
            if not progress["build_and_run"]:
                if not progress["first_task_approved"]:
                    raise ValueError("Review and approve the first task before displaying execution settings")
                if not progress["suite_approved"]:
                    raise ValueError("Review and approve the suite before choosing how to run it")
            if stage == "trajectory_settings":
                if not progress["suite_approved"]:
                    raise ValueError("Review and approve the suite before choosing trajectory saving")
                if first_eval_state.trajectory_capture(record) is None:
                    raise ValueError(
                        "Inspect and save trajectory capture settings before preparing new agent execution"
                    )
                result = trajectory_settings(record)
            else:
                if progress["suite_approved"] and first_eval_state.trajectory_capture(record) is None:
                    raise ValueError(
                        "Inspect and save trajectory capture settings before preparing new agent execution"
                    )
                if progress["suite_approved"] and not first_eval_state.trajectory_capture_resolved(record):
                    raise ValueError(
                        "Resolve trajectory saving in its separate check-in before displaying execution settings"
                    )
                result = execution_settings(record, progress)
        elif stage == "build_complete":
            if not progress["build_complete"]:
                raise ValueError(
                    "Build-only completion requires current suite approval, validation, and report artifacts"
                )
            navigation = shared.REPORTS.format(report=named_link(facts, "report"), readme=named_link(facts, "readme"))
            return copy.BUILD_COMPLETE + "\n\n" + navigation + "\n"
        elif stage == "prepare_first":
            if not progress["scope_approved"]:
                raise ValueError("Save scope approval before preparing the first task")
            result = copy.FIRST_PROGRESS if record["provider"] == "harbor" else copy.GYM_PROGRESS
            result += "\n\n" + build_checklist(record, progress, facts)
        elif stage == "build_progress":
            if not progress["scope_approved"]:
                raise ValueError("Save scope approval before reporting first-task build progress")
            if not record.get("first_task_build") or not progress["first_task_build"]["current"]:
                raise ValueError("Save build progress for the current first task and approved design")
            result = build_checklist(record, progress, facts)
        elif stage == "review_first":
            result = first_review(record, progress, facts)
        elif stage == "prepare_remaining":
            if not progress["first_task_approved"]:
                raise ValueError("Save first-task approval before preparing remaining tasks")
            result = copy.REMAINDER_PROGRESS if progress["remaining_build"]["task_ids"] else copy.NO_REMAINDER_PROGRESS
            result += "\n\n" + remaining_checklist(progress, facts)
        elif stage == "remaining_progress":
            if not progress["first_task_approved"]:
                raise ValueError("Save first-task approval before reporting remaining-task build progress")
            if not record.get("remaining_build") or not progress["remaining_build"]["current"]:
                raise ValueError("Save build progress for the current remaining tasks and approved first task")
            result = remaining_checklist(progress, facts)
        elif stage == "review_suite":
            return suite_review(record, progress, facts) + "\n"
        elif stage == "run_progress":
            result = run_checklist(record, progress, facts)
        elif stage == "ready_to_run":
            if progress["build_only"]:
                raise ValueError("Build-only stops before agent execution")
            if not progress["suite_approved"]:
                raise ValueError("Review and approve the suite before choosing how to run it")
            if first_eval_state.trajectory_capture(record) is None:
                raise ValueError("Inspect and save trajectory capture settings before preparing new agent execution")
            if not first_eval_state.trajectory_capture_resolved(record):
                raise ValueError("Resolve trajectory saving in its separate check-in before preparing execution")
            if progress["next_stage"] == "execution_settings":
                raise ValueError("Display and save execution settings before announcing execution")
            if not progress["first_task_approved"] or not all(
                item["validated"] and item["environment_proven"] for item in progress["tasks"].values()
            ):
                raise ValueError(
                    "All selected tasks need current environment proof and verifier validation before announcing reference checks"
                )
            result = copy.CHECKS_PASSED
            if (
                facts.get("access_ready")
                and not applicable_blockers(state)
                and not facts.get("blockers")
                and progress["execution_authorized"]
            ):
                result += "\n\n" + copy.RUN_PROGRESS
            elif (
                facts.get("access_ready")
                and not applicable_blockers(state)
                and not facts.get("blockers")
                and progress["selection_current"]
                and progress["execution_settings_resolved"]
                and not progress["build_and_run"]
            ):
                result += "\n\n" + copy.RUN_QUESTION
            elif not any(
                item["id"] == copy.ADAPTER_BLOCKER_ID and item["phase"] == "create" for item in state["blockers"]
            ):
                questions = first_eval_state.execution_settings(record).get("open_questions", [])
                result += "\n\n" + literal(
                    facts.get("missing_execution_question") or (questions[0] if questions else None),
                    "one focused missing execution question",
                )
        else:
            blocked = bool(applicable_blockers(state))
            completed_results = bool(progress["complete"] and not blocked)
            result = results(record, {**progress, "complete": completed_results}, facts, state["journey"])
    if stage != "trajectory_settings":
        if blocked := blocker_section(state, facts, stage):
            result += "\n\n" + blocked
    if stage == "trajectory_settings" and record and not first_eval_state.trajectory_capture_resolved(record):
        result += "\n\n" + trajectory_choices()
    if stage == "validation_setup":
        result += "\n\n" + copy.VALIDATION_SETUP_QUESTION
    if previous_progress is not None:
        introductions = (
            (copy.FIRST_PROGRESS, copy.GYM_PROGRESS)
            if stage == "build_progress"
            else (copy.REMAINDER_PROGRESS, copy.NO_REMAINDER_PROGRESS)
        )
        if previous_progress in {result, *(intro + "\n\n" + result for intro in introductions)}:
            return ""
    return result + "\n"

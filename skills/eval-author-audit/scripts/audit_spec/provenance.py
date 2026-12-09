# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import tomllib
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, TypedDict

from rubric_evidence_scoring import (
    canonical_definitions,
    score_criterion,
)
from rubric_identity import (
    MAX_RECORDS,
    read_selected,
    text,
)

if TYPE_CHECKING:
    from report_content import Content

ARTIFACT_ACCESS = "provenance.task-artifact-access"
CRITERIA = (ARTIFACT_ACCESS,)

ACCESS_FAILURES = {
    "artifact_missing": "missing",
    "access_denied": "denied",
}


class Observation(TypedDict):
    fact: str
    rows: list[dict[str, Any]]
    reason: str
    sources: list[str]
    next_action: str


class Assessment(TypedDict):
    criterion: str
    title: str
    score: int | None
    strength: str | None
    reason: str
    sources: list[str]
    next_action: str


def _observe_access(root: Path, path: str) -> dict[str, Any]:
    data, problem = read_selected(root, path)
    return _access_fact(path, data, problem)


def _access_fact(path: str, data: bytes | None, problem: str | None) -> dict[str, Any]:
    if problem:
        access = ACCESS_FAILURES.get(problem, "unresolved")
        revision = None
    else:
        assert data is not None
        revision = sha256(data).hexdigest()
        access = "accessible"
    return {
        "id": path,
        "access": access,
        "revision": revision if access == "accessible" else None,
        "inspection_effect": {"missing": "blocks", "denied": "blocks", "accessible": "none"}.get(access, "unknown"),
    }


def _access_observation(fact: str, rows: list[dict[str, Any]], sources: list[str], *, complete: bool) -> Observation:
    blocked = [f"{row['id']} ({row['access']})" for row in rows if row["inspection_effect"] == "blocks"]
    inaccessible = [row["id"] for row in rows if row["access"] == "unresolved"]
    if blocked:
        reason = "Required files block inspection: " + ", ".join(blocked) + "."
        action = "Restore reviewer access to the required revision and reassess."
    elif not complete or inaccessible:
        reason = "The material file inventory or its revisions could only be verified in part."
        if inaccessible:
            reason += " Unresolved files include " + ", ".join(inaccessible) + "."
        elif not rows:
            reason = "The selected evidence does not establish a material file inventory."
        action = "Identify the remaining required files and select revision-bound sources."
    else:
        reason = "The required files were readable and bound to their inspected revisions."
        action = "Retain an independent reconstruction of the required files and access checks."
    return Observation(fact=fact, rows=rows, reason=reason, sources=sources, next_action=action)


def _task_inventory(model: Content, task: dict[str, Any]) -> Observation:
    source = model.sources[task["source"]]["path"]
    path = f"{source}/task.toml"
    raw, problem = read_selected(model.repo, path)
    config = _access_fact(path, raw, problem)
    if raw is None:
        required = []
    else:
        try:
            parsed = tomllib.loads(raw.decode())
        except (UnicodeError, tomllib.TOMLDecodeError):
            parsed = None
        required = [config]
        if parsed is not None:
            required.extend(_native_task_files(model.repo, source, parsed))
        else:
            required.append(_access_fact(f"{path} (configuration)", None, "unresolved"))
    sources = [source, *(row["id"] for row in required if row["access"] == "accessible")]
    return _access_observation(
        "task_artifacts",
        required,
        sources,
        complete=bool(required) and all(row["access"] == "accessible" for row in required),
    )


def _native_task_files(root: Path, task: str, config: dict[str, Any]) -> list[dict[str, Any]]:
    steps = config.get("steps")
    if steps is None or steps == []:
        parameterization = [
            _observe_access(root, f"{task}/{name}") for name in ("tasks.jsonl", "instruction.template.md")
        ]
        instructions = (
            parameterization
            if all(row["access"] != "missing" for row in parameterization)
            else [_observe_access(root, f"{task}/instruction.md")]
        )
        return [*instructions, *_native_entries(root, task, config)]
    names = [step.get("name") for step in steps if isinstance(step, dict)] if isinstance(steps, list) else []
    if (
        not names
        or len(names) >= MAX_RECORDS
        or len(names) != len(steps)
        or not all(text(name) and PurePosixPath(name).parts == (name,) and name not in {".", ".."} for name in names)
        or len(set(names)) != len(names)
    ):
        return [_access_fact(f"{task}/steps", None, "unresolved")]
    return list(
        {
            row["id"]: row
            for step in steps
            for row in (
                _observe_access(root, f"{task}/steps/{step['name']}/instruction.md"),
                *_native_entries(root, task, config, step=step),
            )
        }.values()
    )


def _config_table(config: dict[str, Any], name: str) -> dict[str, Any]:
    table = config.get(name)
    return table if isinstance(table, dict) else {}


def _native_entries(
    root: Path, task: str, config: dict[str, Any], *, step: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    directory = f"{task}/steps/{step['name']}" if step else task
    verifier = _config_table(config, "verifier")
    verifier_env = _config_table(verifier, "environment")
    step_verifier = _config_table(step, "verifier") if step else {}
    step_env = _config_table(step_verifier, "environment")
    mode = step_verifier.get("environment_mode") or (
        "separate" if "environment" in step_verifier else verifier.get("environment_mode")
    )
    mode = mode or ("separate" if "environment" in verifier else "shared")
    os = _config_table(config, "environment").get("os", "linux")
    directories = [(directory, step_env), (task, verifier_env)] if step else [(task, verifier_env)]
    if mode == "separate":
        if any(
            env.get("docker_image")
            or any(
                _observe_access(root, f"{path}/tests/{name}")["access"] != "missing"
                for name in ("Dockerfile", "docker-compose.yaml")
            )
            for path, env in directories
        ):
            return [_access_fact(f"{directory}/tests (bundled verifier)", None, "unresolved")]
        override = step_env if "environment" in step_verifier else verifier_env
        os = override.get("os", os)

    name = "test.bat" if os == "windows" else "test.sh"
    inspected = [
        row for path, _ in directories if (row := _observe_access(root, f"{path}/tests/{name}"))["access"] != "missing"
    ]
    extension = _observe_access(root, f"{directory}/tests/verifier.py")
    if extension["access"] != "missing":
        inspected.append(extension)
    return inspected or [_access_fact(f"{directory}/tests/{name}", None, "unresolved")]


def assess_task(model: Content, task: dict[str, Any]) -> list[Assessment]:
    inventory = _task_inventory(model, task)
    observations = (inventory,)
    definitions = canonical_definitions()
    results = []
    for ident, observation in zip(CRITERIA, observations, strict=True):
        score, strength = score_criterion(ident, {observation["fact"]: observation["rows"] or None})
        reason, action = observation["reason"], observation["next_action"]
        results.append(
            Assessment(
                criterion=ident,
                title=definitions[ident]["title"],
                score=score,
                strength=strength,
                reason=reason,
                sources=list(dict.fromkeys(observation["sources"])),
                next_action=action,
            )
        )
    return results

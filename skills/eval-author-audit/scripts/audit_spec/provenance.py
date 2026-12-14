# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import os
import tomllib
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, TypedDict

import yaml
from eval_author_shared.gym_manifest import gym_dataset_references, has_native_gym_identity
from eval_author_shared.retained_runs import SAFE_DIRECTORY_READS, DirectoryChain, open_directory, validate_chain
from harbor_inputs import declared_inputs
from rubric_evidence_scoring import (
    MAX_FACT_ROWS,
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
    if raw is None:
        required = _gym_task_files(model, source) if problem == "artifact_missing" else []
    else:
        try:
            parsed = tomllib.loads(raw.decode())
        except (UnicodeError, tomllib.TOMLDecodeError, RecursionError):
            parsed = None
        required = [_access_fact(path, raw, problem)]
        if parsed is not None:
            required.extend(_native_task_files(model.repo, source, parsed))
            required.extend(_harbor_task_inputs(model.repo, source, parsed))
        else:
            required.append(_access_fact(f"{path} (configuration)", None, "unresolved"))
    required = list({row["id"]: row for row in required}.values())
    if len(required) > MAX_FACT_ROWS:
        required.sort(key=lambda row: row["inspection_effect"] != "blocks")
        required = [
            *required[: MAX_FACT_ROWS - 1],
            _access_fact(f"{source} (additional artifact references)", None, "unresolved"),
        ]
    sources = [source, *(row["id"] for row in required if row["access"] == "accessible")]
    return _access_observation(
        "task_artifacts",
        required,
        sources,
        complete=bool(required) and all(row["access"] == "accessible" for row in required),
    )


def _harbor_task_inputs(root: Path, task: str, config: dict[str, Any]) -> list[dict[str, Any]]:
    context = f"{task}/environment"
    compose = _observe_access(root, f"{context}/docker-compose.yaml")
    if compose["access"] != "missing":
        return [compose, _access_fact(f"{context}/docker-compose.yaml (build inputs)", None, "unresolved")]
    if _config_table(config, "environment").get("docker_image"):
        return []
    path = f"{context}/Dockerfile"
    raw, problem = read_selected(root, path)
    if problem == "artifact_missing":
        return [_access_fact(f"{context} (build definition)", None, "unresolved")]
    if raw is None:
        return [_access_fact(path, raw, problem)]

    declarations, incomplete = declared_inputs(raw)
    rows = [_access_fact(path, raw, None)]
    rows.extend(_observe_access(root, f"{context}/{name}") for name in declarations[:MAX_RECORDS])
    if declarations:
        for name in (".dockerignore", "Dockerfile.dockerignore"):
            ignore = _observe_access(root, f"{context}/{name}")
            if ignore["access"] != "missing":
                rows.append(ignore)
                incomplete = True
    if incomplete or len(declarations) > MAX_RECORDS:
        rows.append(_access_fact(f"{path} (build inputs)", None, "unresolved"))
    return rows


_GYM_CATALOGS = {"environments": "environment", "benchmarks": "benchmark"}


def _scaffold_gym_manifests(repo: Path, task: str) -> tuple[list[str], bool]:
    if not SAFE_DIRECTORY_READS:
        return [], False
    manifests = []
    try:
        with ExitStack() as stack:
            chain: DirectoryChain = []
            selected = open_directory(stack, None, repo.anchor, chain)
            for part in (*repo.parts[1:], *PurePosixPath(task).parts):
                selected = open_directory(stack, selected, part, chain)
            for catalog in _GYM_CATALOGS:
                try:
                    directory = open_directory(stack, selected, catalog, chain)
                except FileNotFoundError:
                    continue
                with os.scandir(directory) as entries:
                    for index, entry in enumerate(entries):
                        if index >= MAX_RECORDS or entry.is_symlink():
                            return manifests, False
                        if not entry.is_dir(follow_symlinks=False):
                            continue
                        if not text(entry.name) or any(char in entry.name for char in "\\:\r\n\x00"):
                            return manifests, False
                        with ExitStack() as child_stack:
                            child = open_directory(child_stack, directory, entry.name, [])
                            try:
                                os.stat("manifest.yaml", dir_fd=child, follow_symlinks=False)
                            except FileNotFoundError:
                                continue
                            manifests.append(f"{task}/{catalog}/{entry.name}/manifest.yaml")
            validate_chain(chain)
    except (OSError, ValueError):
        return manifests, False
    return manifests, True


def _gym_task_files(model: Content, task: str) -> list[dict[str, Any]]:
    task_path = PurePosixPath(task)
    catalog = next((parent for parent in task_path.parents if parent.name in _GYM_CATALOGS), None)
    manifest_path = task_path / "manifest.yaml"
    raw, problem = read_selected(model.repo, manifest_path.as_posix())
    if catalog is None or problem == "artifact_missing":
        candidates, complete = _scaffold_gym_manifests(model.repo, task)
        if not complete or len(candidates) > 1 or (candidates and problem != "artifact_missing"):
            return [_access_fact(f"{task} (Gym manifest selection)", None, "unresolved")]
        if candidates:
            manifest_path = PurePosixPath(candidates[0])
            catalog = manifest_path.parent.parent
            raw, problem = read_selected(model.repo, candidates[0])
        elif problem == "artifact_missing":
            return []
    path = manifest_path.as_posix()
    manifest = _access_fact(path, raw, problem)
    if raw is None:
        return [manifest]
    try:
        data = yaml.safe_load(raw)
    except (yaml.YAMLError, UnicodeError, RecursionError, ValueError):
        data = None
    if not isinstance(data, dict):
        return [manifest, _access_fact(f"{path} (configuration)", None, "unresolved")]
    kind = data.get("kind")
    if not has_native_gym_identity(data.get("name"), kind) or (catalog and _GYM_CATALOGS[catalog.name] != kind):
        return [manifest, _access_fact(f"{path} (Gym identity)", None, "unresolved")]

    datasets = gym_dataset_references(data)
    documents = {row["path"]: row["sha256"] for row in model.sources.values() if row["kind"] == "document"}
    config_path = manifest_path.with_name("config.yaml").as_posix()
    config = _observe_access(model.repo, config_path)
    if config["access"] == "missing":
        rows = [manifest, _access_fact(f"{config_path} (component configuration)", None, "unresolved")]
    else:
        rows = [manifest, config, _access_fact(f"{path} (component inputs)", None, "unresolved")]
    incomplete = not datasets.complete or len(datasets.paths) > MAX_RECORDS
    for value in dict.fromkeys(datasets.paths[:MAX_RECORDS]):
        relative = PurePosixPath(value)
        if (
            not value.strip()
            or relative.is_absolute()
            or not relative.parts
            or ".." in relative.parts
            or any(char in value for char in "\\:\r\n\x00")
        ):
            incomplete = True
            continue
        actual = catalog.parent / relative if catalog else relative
        reference = actual.as_posix()
        if actual.is_relative_to(task):
            rows.append(_observe_access(model.repo, reference))
        elif reference in documents:
            data_bytes, reason = read_selected(model.repo, reference)
            if data_bytes is not None and sha256(data_bytes).hexdigest() != documents[reference]:
                data_bytes, reason = None, "source_changed"
            rows.append(_access_fact(reference, data_bytes, reason))
        else:
            rows.append(_access_fact(reference, None, "unresolved"))
    if incomplete:
        rows.append(_access_fact(f"{path} (dataset references)", None, "unresolved"))
    return rows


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
        for path, env in directories:
            if env.get("docker_image") or any(
                _observe_access(root, f"{path}/tests/{name}")["access"] != "missing"
                for name in ("Dockerfile", "docker-compose.yaml")
            ):
                return [_access_fact(f"{path}/tests (bundled verifier)", None, "unresolved")]
        override = step_env if "environment" in step_verifier else verifier_env
        os = override.get("os", os)

    name = "test.bat" if isinstance(os, str) and os.lower() == "windows" else "test.sh"
    inspected = []
    for path, _ in directories:
        row = _observe_access(root, f"{path}/tests/{name}")
        if row["access"] != "missing":
            inspected.append(row)
            break
    if step is None:
        extension = _observe_access(root, f"{task}/tests/verifier.py")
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

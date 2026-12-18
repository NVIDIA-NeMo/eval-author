# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import os
import tomllib
from collections import defaultdict
from collections.abc import Callable
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, TypedDict

import yaml
from eval_author_shared.gym_manifest import gym_dataset_references, has_native_gym_identity
from eval_author_shared.retained_runs import SAFE_DIRECTORY_READS, DirectoryChain, open_directory, validate_chain
from eval_author_shared.task_evidence import loads
from harbor_inputs import declared_inputs
from rubric_evidence_scoring import (
    MAX_FACT_ROWS,
    ROBUSTNESS_OUTCOMES,
    ROBUSTNESS_POLICIES,
    TASK_CONTRACT_ADJUDICATION,
    StaleDefinitionsEvidenceError,
    StaleTaskEvidenceError,
    UnavailableEvidenceError,
    assess_evidence,
    score_criterion,
    value_digest,
)
from rubric_freshness import check_freshness
from rubric_identity import (
    FIELDS,
    MAX_RECORDS,
    SelectedAccess,
    identify,
    read_selected,
    resolve_route,
    text,
)

if TYPE_CHECKING:
    from audit_verifier_evidence import ControlResult
    from report_content import Content

ARTIFACT_ACCESS = "provenance.task-artifact-access"
GRADING_PATH = "provenance.grading-path"
DEPENDENCY_ACCESS = "provenance.grading-dependency-access"
REVISION_CONSISTENCY = "provenance.evidence-revision-consistency"
CRITERIA = (ARTIFACT_ACCESS, GRADING_PATH, DEPENDENCY_ACCESS, REVISION_CONSISTENCY)
InputReader = Callable[[str], tuple[bytes | None, str | None]]
Holdouts = dict[tuple[str, str], tuple[str, str]]  # (criterion, claim) -> (receipt, native result)

REQUIREMENT_INSPECTION = {
    "contract_requirements": "Compare the solver's instructions with the requirements enforced by the active verifier.",
    "scored_conditions": "Map each material grading condition to a source the solver can read.",
    "scoring_authorities": "Locate the correctness source and compare its expected result with the verifier's.",
}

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


def _selected_access_rows(root: Path, records: list[dict[str, Any]], ids: set[str]) -> list[dict[str, Any]]:
    by_id = {row["id"]: row for row in records}
    access = SelectedAccess(records)
    known = identify(root, [by_id[key] for key in sorted(ids & by_id.keys())], access=access)
    issues: dict[str, set[str]] = {}
    for diagnostic in known["diagnostics"]:
        issues.setdefault(diagnostic["subject"], set()).add(diagnostic["code"])
    rows = []
    for key in sorted(ids):
        record = by_id.get(key)
        problems = issues.get(key, set())
        row = {"id": key, "access": "unresolved", "revision": None, "inspection_effect": "unknown"}
        if record is not None:
            if not problems:
                row.update(access="accessible", revision=record["digest"], inspection_effect="none")
            elif access.reason(record["path"]):
                if problems <= {"identity.access_missing", "identity.access_denied"} and _bound_access_report(
                    root, access, record
                ):
                    row.update(access=record["access"], inspection_effect="blocks")
            elif problems & {"identity.artifact_missing", "identity.access_denied"}:
                observation = _observe_access(root, record["path"])
                if observation["inspection_effect"] == "blocks":
                    row.update(access=observation["access"], inspection_effect="blocks")
        rows.append(row)
    return rows


def _bound_access_report(root: Path, access: SelectedAccess, record: dict[str, Any]) -> bool:
    for ref in record["evidence"]:
        if ref["path"] != record["path"] and not access.reason(ref["path"]):
            raw, _ = read_selected(root, ref["path"])
            if raw is not None and sha256(raw).hexdigest() == ref["digest"]:
                return True
    return False


def _task_inventory(
    model: Content, task: dict[str, Any], selection: dict[str, Any]
) -> tuple[Observation, tuple[str, ...]]:
    source = model.sources[task["source"]]["path"]
    path = f"{source}/task.toml"
    entries = selection.get("artifacts", [])
    access = SelectedAccess(entries)

    def read_input(path: str) -> tuple[bytes | None, str | None]:
        if access.reason(path):
            return None, "reference_invalid"
        return read_selected(model.repo, path)

    raw, problem = read_selected(model.repo, path)
    native_entries = ()
    inputs = []
    if raw is None:
        required = []
        if problem == "artifact_missing":
            inputs = _gym_task_files(model, source, read_input)
    else:
        try:
            parsed = tomllib.loads(raw.decode())
        except (UnicodeError, tomllib.TOMLDecodeError, RecursionError):
            parsed = None
        required = [_access_fact(path, raw, problem)]
        if parsed is not None:
            instructions, verifier_groups = _native_task_files(model.repo, source, parsed)
            required.extend(instructions)
            required.extend(row for group in verifier_groups for row in group)
            inputs = _harbor_task_inputs(source, parsed, read_input)
            native_entries = tuple(
                dict.fromkeys(
                    group[0]["id"]
                    for group in verifier_groups
                    if len(group) == 1 and group[0]["access"] == "accessible"
                )
            )
        else:
            required.append(_access_fact(f"{path} (configuration)", None, "unresolved"))
    required.extend(inputs)
    native_paths = {path, *(row["id"] for row in required)}
    restricted_paths = {row["id"] for row in inputs if access.reason(row["id"])}
    selected = {
        row["id"]: row["path"]
        for row in entries
        if row["path"] in restricted_paths or (row["role"] == "task_artifact" and row["path"] not in native_paths)
    }
    if not required and selected:
        required.append(_access_fact(path, None, "unresolved"))
    for row in _selected_access_rows(model.repo, entries, set(selected)) if selected else ():
        row["id"] = selected[row["id"]]
        required.append(row)
    required = list({row["id"]: row for row in required}.values())
    if len(required) > MAX_FACT_ROWS:
        required.sort(key=lambda row: row["inspection_effect"] != "blocks")
        required = [
            *required[: MAX_FACT_ROWS - 1],
            _access_fact(f"{source} (additional artifact references)", None, "unresolved"),
        ]
    sources = [source, *(row["id"] for row in required if row["access"] == "accessible")]
    inventory = _access_observation(
        "task_artifacts",
        required,
        sources,
        complete=bool(required) and all(row["access"] == "accessible" for row in required),
    )
    return inventory, native_entries


def _harbor_task_inputs(task: str, config: dict[str, Any], read_input: InputReader) -> list[dict[str, Any]]:
    context = f"{task}/environment"
    compose_path = f"{context}/docker-compose.yaml"
    compose = _access_fact(compose_path, *read_input(compose_path))
    if compose["access"] != "missing":
        return [compose, _access_fact(f"{context}/docker-compose.yaml (build inputs)", None, "unresolved")]
    if _config_table(config, "environment").get("docker_image"):
        return []
    path = f"{context}/Dockerfile"
    raw, problem = read_input(path)
    if problem == "artifact_missing":
        return [_access_fact(f"{context} (build definition)", None, "unresolved")]
    if raw is None:
        return [_access_fact(path, raw, problem)]

    declarations, incomplete = declared_inputs(raw)
    rows = [_access_fact(path, raw, None)]
    for name in declarations[:MAX_RECORDS]:
        path_name = f"{context}/{name}"
        rows.append(_access_fact(path_name, *read_input(path_name)))
    if declarations:
        for name in (".dockerignore", "Dockerfile.dockerignore"):
            ignore_path = f"{context}/{name}"
            ignore = _access_fact(ignore_path, *read_input(ignore_path))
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


def _gym_task_files(model: Content, task: str, read_input: InputReader) -> list[dict[str, Any]]:
    task_path = PurePosixPath(task)
    catalog = next((parent for parent in task_path.parents if parent.name in _GYM_CATALOGS), None)
    manifest_path = task_path / "manifest.yaml"
    raw, problem = read_input(manifest_path.as_posix())
    if catalog is None or problem == "artifact_missing":
        candidates, complete = _scaffold_gym_manifests(model.repo, task)
        if not complete or len(candidates) > 1 or (candidates and problem != "artifact_missing"):
            return [_access_fact(f"{task} (Gym manifest selection)", None, "unresolved")]
        if candidates:
            manifest_path = PurePosixPath(candidates[0])
            catalog = manifest_path.parent.parent
            raw, problem = read_input(candidates[0])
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
    config = _access_fact(config_path, *read_input(config_path))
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
            rows.append(_access_fact(reference, *read_input(reference)))
        elif reference in documents:
            data_bytes, reason = read_input(reference)
            if data_bytes is not None and sha256(data_bytes).hexdigest() != documents[reference]:
                data_bytes, reason = None, "source_changed"
            rows.append(_access_fact(reference, data_bytes, reason))
        else:
            rows.append(_access_fact(reference, None, "unresolved"))
    if incomplete:
        rows.append(_access_fact(f"{path} (dataset references)", None, "unresolved"))
    return rows


def _native_task_files(
    root: Path, task: str, config: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[list[dict[str, Any]]]]:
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
        return instructions, [_native_entries(root, task, config)]
    names = [step.get("name") for step in steps if isinstance(step, dict)] if isinstance(steps, list) else []
    if (
        not names
        or len(names) >= MAX_RECORDS
        or len(names) != len(steps)
        or not all(text(name) and PurePosixPath(name).parts == (name,) and name not in {".", ".."} for name in names)
        or len(set(names)) != len(names)
    ):
        return [_access_fact(f"{task}/steps", None, "unresolved")], []
    return (
        [_observe_access(root, f"{task}/steps/{step['name']}/instruction.md") for step in steps],
        [_native_entries(root, task, config, step=step) for step in steps],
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


def _scope_selection(
    model: Content, task: dict[str, Any], receipts: dict[str, dict[str, Any]], run_sources: set[str]
) -> tuple[dict[str, Any], str | None]:
    identifier = task.get("provenance_selection")
    if identifier is None:
        return {}, None
    if identifier not in model.sources or model.sources[identifier]["kind"] != "document":
        raise ValueError("Select the provenance inputs as a bound document")
    source_path = model.sources[identifier]["path"]
    raw, problem = read_selected(model.repo, source_path)
    if problem or raw is None or sha256(raw).hexdigest() != model.sources[identifier]["sha256"]:
        raise ValueError("Selected provenance inputs changed or are unavailable")
    selection = loads(raw)
    if not isinstance(selection, dict) or selection.keys() - {"artifacts", "route", "freshness", "criterion_evidence"}:
        raise ValueError("Expected shared artifacts, route, freshness, or criterion evidence inputs")
    records = selection.get("artifacts")
    if not isinstance(records, list) or len(records) > MAX_RECORDS:
        raise ValueError("Select a bounded provenance artifact list")
    task_path = model.source(task["source"]).relative_to(model.repo)
    other_tasks = {
        model.source(other["source"]).relative_to(model.repo)
        for other in model.tasks.values()
        if other["id"] != task["id"]
    }
    selected = {row["path"] for row in model.sources.values() if row["kind"] in {"audit", "ethos", "document"}}
    retained = {
        ref
        for control in receipts.values()
        for ref in (control.get("path"), control.get("manifest"), control.get("result"))
    }
    selected.update(row["path"] for row in model.sources.values() if row["path"] in retained | run_sources)

    protected = {row["path"] for row in model.sources.values() if row["kind"] in {"run", "receipt", "manifest"}}
    protected.update(row["result"] for row in model.controls if row.get("result"))

    def check_path(path: str, *, unavailable: bool = False) -> None:
        if not text(path):
            raise ValueError("Invalid provenance source path")
        relative = PurePosixPath(path)
        if (
            relative.is_absolute()
            or relative.as_posix() != path
            or ".." in relative.parts
            or path == "."
            or any(char in path for char in ("\\", "\n", "\r", "\x00"))
        ):
            raise ValueError("Invalid provenance source path")
        if any(relative.is_relative_to(other) for other in other_tasks):
            raise ValueError("Provenance evidence belongs to a different selected task")
        if path in protected and path not in retained | run_sources:
            raise ValueError("Retained provenance evidence must belong to this task")
        if path in selected:
            return
        if not unavailable and not relative.is_relative_to(task_path):
            raise ValueError("Select each external provenance source for this task before reading it")

    by_id = {}
    for record in records:
        if not isinstance(record, dict) or set(record) != FIELDS or not text(record["id"]) or record["id"] in by_id:
            raise ValueError("Invalid or ambiguous provenance artifact identity")
        unavailable = record["access"] in ("missing", "denied", "unresolved") and record["digest"] is None
        check_path(record["path"], unavailable=unavailable)
        if record["path"] == task_path.as_posix() and (
            record["role"] != "task" or record["access"] != "available" or record["digest"] is None
        ):
            raise ValueError("Provenance subject needs the native task revision")
        if not isinstance(record["evidence"], list):
            raise ValueError("Expected selected provenance source references")
        for ref in record["evidence"]:
            if not isinstance(ref, dict) or set(ref) != {"path", "digest"}:
                raise ValueError("Invalid provenance source reference")
            check_path(ref["path"])
        by_id[record["id"]] = record
    if len({record["path"] for record in records}) != len(records):
        raise ValueError("A provenance source must have one artifact identity per task")
    route = selection.get("route")
    if route is not None:
        if not isinstance(route, dict) or not text(route.get("entrypoint")):
            raise ValueError("Select a declared grading entry point")
        entry = by_id.get(route["entrypoint"])
        if (
            entry is None
            or not PurePosixPath(entry["path"]).is_relative_to(task_path)
            or entry["path"] == task_path.as_posix()
        ):
            raise ValueError("Declared grading entry point must belong to this task")
        dependency = route.get("dependency_source")
        if isinstance(dependency, dict) and text(dependency.get("artifact_id")):
            graph = by_id.get(dependency["artifact_id"])
            if graph is not None and (
                not PurePosixPath(graph["path"]).is_relative_to(task_path) or graph["path"] == source_path
            ):
                raise ValueError("Declared grading dependency graph must belong to the approved task files")
    freshness = selection.get("freshness", [])
    if not isinstance(freshness, list) or any(
        not isinstance(entry, dict)
        or entry.get("kind") != "bindings"
        or not text(entry.get("id"))
        or by_id.get(entry["id"], {}).get("path") not in retained | run_sources
        for entry in freshness
    ):
        raise ValueError("Freshness requires selected retained evidence for this task")
    return selection, source_path


def _declares_dispatch(root: Path, task_path: str, config_digest: str | None, dispatch: str) -> bool:
    if config_digest is None:
        return False
    raw, problem = read_selected(root, f"{task_path}/task.toml")
    if problem or raw is None or sha256(raw).hexdigest() != config_digest:
        return False
    try:
        metadata = tomllib.loads(raw.decode()).get("metadata")
    except (UnicodeError, tomllib.TOMLDecodeError, RecursionError):
        return False
    return (
        isinstance(metadata, dict)
        and isinstance(metadata.get("grading_dispatch"), str)
        and PurePosixPath(metadata["grading_dispatch"]) == PurePosixPath(dispatch).relative_to(task_path)
    )


def _route_observations(
    model: Content,
    selection: dict[str, Any],
    sources: list[str],
    inventory: Observation,
    native_entries: tuple[str, ...],
) -> tuple[Observation, Observation, set[str]]:
    grading = Observation(
        fact="grading_routes",
        rows=[],
        sources=sources,
        reason="The approved sources do not establish the grading selector and configuration.",
        next_action="Select the verifier entry point, configuration, and resolved selection rules.",
    )
    dependencies = Observation(
        fact="grading_dependencies",
        rows=[],
        sources=sources,
        reason="The selected evidence does not establish the grading dependency graph.",
        next_action="Select the declared dispatch and its revision-bound dependencies.",
    )
    request = selection.get("route")
    task_path = sources[0]
    config_path = f"{task_path}/task.toml"
    paths = {row["id"]: row["revision"] for row in inventory["rows"] if row["access"] == "accessible"}
    if native_entries:
        grading["rows"].extend(
            dict(id=entry, selected_scorer=entry, declared_scorer=entry, configuration=None, branch="ambiguous")
            for entry in native_entries
        )
        grading["reason"] = (
            "The task's verifier entry point is readable. Its downstream selection is unresolved."
            if len(native_entries) == 1
            else "The task's verifier entry points are readable. Their downstream selection is unresolved."
        )
        grading["sources"] = [*sources, *native_entries, config_path]
    if request is None:
        return grading, dependencies, set()

    records = [row for row in selection["artifacts"] if row["path"] != task_path]
    by_id = {row["id"]: row for row in records}
    entry = by_id[request["entrypoint"]]
    entry_path = entry["path"]
    if not _declares_dispatch(model.repo, task_path, paths.get(config_path), entry_path):
        grading["reason"] = "The task configuration does not declare the selected grading dispatch."
        grading["next_action"] = (
            "Select the dispatch named by metadata.grading_dispatch in task.toml, or declare the intended dispatch there."
        )
        if config_path in paths and config_path not in grading["sources"]:
            grading["sources"] = [*grading["sources"], config_path]
        return grading, dependencies, set()

    result = resolve_route(model.repo, records, request, include_declared_expectation=True)
    if result["scorer"] is None:
        grading["rows"].clear()
        grading["reason"] = "The declared dispatch does not establish which scorer is selected."
        grading["sources"] = [*sources, config_path]
        if any(row["code"] in {"route.dynamic_unresolved", "route.selection_missing"} for row in result["diagnostics"]):
            grading["sources"].append(entry_path)
        return grading, dependencies, set()
    scorer = result["scorer"]
    grading["rows"].clear()
    mismatched = any(row["code"] == "route.scorer_mismatch" for row in result["diagnostics"])
    retained_expectation = result.get("declared_expected_scorer")
    expectation_conflicts = retained_expectation is not None and retained_expectation != request["expected_scorer"]
    wrong_confirmed = mismatched and retained_expectation == request["expected_scorer"]
    route_complete = result["status"] == "pass" and result["bound_dependency"] and not expectation_conflicts
    if scorer is not None:
        grading["sources"] = [*sources, config_path, entry_path]
        scorer_record = by_id.get(scorer)
        scorer_bound = (
            scorer_record is not None
            and scorer in result["selected"]
            and not any(
                row["subject"] == scorer
                and (row["code"].startswith("identity.") or row["code"] == "route.scorer_role_invalid")
                for row in result["diagnostics"]
            )
        )
        if scorer_bound:
            grading["sources"].append(scorer_record["path"])
        grading["rows"].append(
            {
                "id": entry["id"],
                "declared_scorer": request["expected_scorer"] if wrong_confirmed else scorer,
                "selected_scorer": scorer,
                "configuration": entry["digest"],
                "branch": "resolved" if scorer_bound and route_complete else "ambiguous",
            }
        )
        if wrong_confirmed:
            grading["reason"] = (
                f"The declared selector resolves to {scorer}, but the expected verifier is {request['expected_scorer']}."
            )
            grading["next_action"] = "Correct the selector or update the expected verifier using its authority."
        elif expectation_conflicts:
            grading["reason"] = "The selected verifier expectation disagrees with the retained dispatch."
            grading["next_action"] = "Reconcile the verifier expectation with the retained dispatch."
        elif mismatched:
            grading["reason"] = f"The declared selector names {scorer}. The expected verifier is unconfirmed."
            grading["next_action"] = "Select retained dispatch evidence that establishes the expected verifier."
        elif scorer_bound and route_complete:
            grading["reason"] = f"The declared selector resolves to {scorer} at the inspected configuration revision."
            grading["next_action"] = "Retain an independent reconstruction of the selector and configuration."
        elif scorer_bound:
            grading["reason"] = f"The declared selector names {scorer}. Its dependency closure is unresolved."
            grading["next_action"] = "Bind the material dependency graph to the approved task files."
        else:
            grading["reason"] = (
                f"The declared selector names {scorer}. The selected sources cannot verify its identity."
            )
            grading["next_action"] = "Select and bind the verifier implementation."

    proof = result["dependency_source"]
    component_ids = set(result["selected"]) - {scorer}
    material = {entry["id"], *result["selected"]} if route_complete else set()
    if proof is not None and material:
        material.add(proof["artifact_id"])
    if proof is None or mismatched or expectation_conflicts:
        return grading, dependencies, material

    rows = _selected_access_rows(model.repo, records, component_ids)
    links = [*sources, config_path, by_id[proof["artifact_id"]]["path"]]
    for row in rows:
        row["reference_review"] = "resolved" if result["bound_dependency"] else "unresolved"
        if row["access"] == "accessible":
            links.append(by_id[row["id"]]["path"])
    if result["bound_dependency"] and not rows:
        # The bound graph itself is the revisioned evidence for an empty dependency inventory.
        rows.append(
            {
                "id": proof["artifact_id"],
                "access": "accessible",
                "revision": proof["digest"],
                "inspection_effect": "none",
                "reference_review": "resolved",
            }
        )
    dependencies = _access_observation("grading_dependencies", rows, links, complete=result["bound_dependency"])
    return grading, dependencies, material


def _selected_run_paths(model: Content, task: dict[str, Any]) -> tuple[set[str], set[str]]:
    from report_content import trace_path

    task_id = task["id"]
    authored = {run["id"]: (run["task_id"], model.sources[run["source"]]["path"]) for run in model.data["runs"]}
    selected = {path for owner, path in authored.values() if owner == task_id}
    if model.aggregate is None:
        return selected, set()

    task_name = model.source(task["source"]).name
    aliases = {task_id}
    if task_name not in model.tasks and all(
        model.source(other["source"]).name != task_name
        for other_id, other in model.tasks.items()
        if other_id != task_id
    ):
        aliases.add(task_name)
    authored_paths = {path for _, path in authored.values()}
    paths_by_run: dict[str, set[str]] = defaultdict(set)
    competing_paths = {path for owner, path in authored.values() if owner != task_id}
    matching: set[tuple[str, str]] = set()
    for entry in model.aggregate["input_reports"]:
        subject = entry["subject"]
        path = trace_path(model, entry).relative_to(model.repo).as_posix()
        run_id = subject["run_id"]
        paths_by_run[run_id].add(path)
        if subject["task_id"] not in aliases:
            competing_paths.add(path)
            continue
        owner = authored.get(run_id)
        if owner == (task_id, path) or (
            owner is None and path not in authored_paths and subject.get("evidence_class") == "agent_under_test"
        ):
            matching.add((run_id, path))
    verified = {path for run_id, path in matching if path not in competing_paths and paths_by_run[run_id] == {path}}
    return selected | {path for _, path in matching}, verified


def _revision_observation(
    model: Content,
    task: dict[str, Any],
    selection: dict[str, Any],
    sources: list[str],
    receipts: dict[str, dict[str, Any]],
    material: set[str],
    run_paths: set[str],
    excluded_controls: set[str] | None,
) -> Observation:
    observation = Observation(
        fact="result_revisions",
        rows=[],
        sources=list(sources),
        reason="The selected evidence does not establish compatible retained result revisions.",
        next_action="Select retained results with bindings for the task, verifier, and applicable authority and dependencies.",
    )
    freshness = selection.get("freshness", [])
    observed_paths = set()
    invalidated_controls = set()
    if freshness:
        selected_ethos = model.data["inputs"]["ethos"]
        ethos_path = model.sources[selected_ethos]["path"] if selected_ethos is not None else None
        by_id = {
            row["id"]: dict(row, role="ethos") if row["path"] == ethos_path else row for row in selection["artifacts"]
        }
        records = list(by_id.values())
        bindings = {entry["id"]: entry for entry in freshness}
        task_path = model.sources[task["source"]]["path"]
        task_revision = task["revision"]
        native_result_revisions: dict[str, set[str]] = {}
        for receipt in receipts.values():
            native_result_revisions.setdefault(receipt["result"], set()).add(receipt["task_revision"])
        required = material | {
            row["id"]
            for row in records
            if row["role"] in {"ethos", "authority"}
            or (row["role"] == "task_artifact" and not PurePosixPath(row["path"]).is_relative_to(task_path))
        }
        assessed = check_freshness(model.repo, records, freshness, task_tree=(task_path, task_revision))
        invalid_bindings = {
            diagnostic["subject"]
            for diagnostic in assessed["diagnostics"]
            if diagnostic["code"] == "freshness.binding_invalid"
        }
        for record in assessed["records"]:
            source = by_id[record["id"]]["path"]
            if source in observed_paths:
                continue
            lineage = record["lineage"]
            links = {line["id"] for line in lineage}
            task_link = next((line for line in lineage if by_id[line["id"]]["path"] == task_path), None)
            receipt = receipts.get(source)
            if receipt is not None:
                old_revision = task_link["old"]["digest"] if task_link is not None else task_revision
                if not lineage or old_revision != receipt["task_revision"]:
                    continue
            revision_bound = (
                task_link["new"]["digest"] == task_revision if task_link is not None else receipt is not None
            )
            native_revisions = native_result_revisions.get(source)
            if native_revisions:
                revision_bound = (
                    revision_bound and task_link is not None and native_revisions == {task_link["old"]["digest"]}
                )
            ethos_bound = ethos_path is None or any(by_id[key]["path"] == ethos_path for key in links)
            complete = bool(material) and required <= links and ethos_bound and revision_bound
            observation["sources"].append(source)
            observed_paths.add(source)
            changed = set(record["changed_dependencies"])
            settled = (
                complete
                and record["status"] in {"current", "stale"}
                and all(line["new"]["digest"] is not None for line in lineage)
            )
            native_stale = (receipt is not None and receipt["classification"] == "stale") or (
                native_revisions is not None and task_revision not in native_revisions
            )
            material_changed = record["id"] not in invalid_bindings and any(
                line["id"] in changed and line["impact"] == "material" and by_id[line["id"]]["role"] != "ethos"
                for line in lineage
            )
            excluded = native_stale or (revision_bound and material_changed)
            if excluded:
                invalidated_controls.add(source)
            change = "material" if excluded else "unchanged" if settled else "unknown"
            observation["rows"].append(
                {
                    "id": source,
                    "recorded_revision": value_digest({line["id"]: line["old"] for line in lineage})
                    if lineage
                    else None,
                    "current_revision": value_digest({line["id"]: line["new"] for line in lineage})
                    if settled
                    else None,
                    "change": change,
                    "disposition": "invalidated" if excluded else "current" if settled else "stale",
                    "lineage": source if settled else None,
                }
            )
            if lineage:
                observation["sources"].append(by_id[bindings[record["id"]]["source"]]["path"])
            observation["sources"].extend(by_id[line["id"]]["path"] for line in lineage)

    for row in observation["rows"]:
        receipt = receipts.get(row["id"])
        if receipt is not None and receipt["result"] in invalidated_controls:
            row.update(change="material", disposition="invalidated")

    for path, receipt in receipts.items():
        if path in observed_paths:
            continue
        observed_paths.add(path)
        observation["sources"].append(path)
        excluded = receipt["classification"] == "stale" or receipt["result"] in invalidated_controls
        observation["rows"].append(
            {
                "id": path,
                "recorded_revision": receipt["task_revision"],
                "current_revision": task["revision"],
                "change": "material" if excluded else "unchanged",
                "disposition": "invalidated" if excluded else "current",
                "lineage": None,  # Native task identity by itself does not bind external material.
            }
        )

    for path in sorted(run_paths):
        if path in observed_paths:
            continue
        observation["sources"].append(path)
        observation["rows"].append(
            {
                "id": path,
                "recorded_revision": None,
                "current_revision": None,
                "change": "unknown",
                "disposition": "stale",
                "lineage": None,
            }
        )

    if excluded_controls is not None:
        excluded_controls.update(invalidated_controls)
    excluded_reason = "Earlier evidence was excluded after its material sources changed."
    has_exclusions = any(row["disposition"] == "invalidated" for row in observation["rows"])
    if len(observation["rows"]) > MAX_FACT_ROWS:
        observation["rows"] = []
        observation["reason"] = f"The selected evidence exceeds the {MAX_FACT_ROWS}-result scoring limit."
        if has_exclusions:
            observation["reason"] += f" {excluded_reason}"
        observation["next_action"] = "Narrow the retained results to the evidence needed for this audit."
        return observation

    complete_lineage = all(row["lineage"] for row in observation["rows"])
    incomplete_reason = "The available lineage is incomplete for one or more retained results."
    if has_exclusions:
        observation["reason"] = excluded_reason
        if not complete_lineage:
            observation["reason"] += f" {incomplete_reason}"
    elif observation["rows"]:
        if complete_lineage:
            observation["reason"] = (
                "The selected results match their bound task, verifier, and material source revisions."
            )
            observation["next_action"] = "Retain corroboration of changed, unchanged, and historical evidence handling."
        else:
            observation["reason"] = incomplete_reason
    unbound_runs = [row["id"] for row in observation["rows"] if row["id"] in run_paths and not row["lineage"]]
    if unbound_runs:
        observation["reason"] += (
            " Selected agent runs without verified revision bindings include " + ", ".join(unbound_runs) + "."
        )
    return observation


def assess_requirements(
    model: Content,
    task: dict[str, Any],
    definitions: dict[str, dict[str, Any]],
    selection: dict[str, Any],
    corroboration: dict[str, dict[str, Any]],
    stale_sources: set[str],
) -> list[Assessment]:
    task_path = model.sources[task["source"]]["path"]
    other_tasks = [model.source(other["source"]) for other in model.tasks.values() if other["id"] != task["id"]]
    selected = {row["path"]: row for row in selection.get("artifacts", [])}
    artifacts = {row["id"]: row["path"] for row in selected.values()}
    results = []
    for ident, (name, _) in TASK_CONTRACT_ADJUDICATION.items():
        definition = definitions[ident]
        result = Assessment(
            criterion=ident,
            title=definition["title"],
            score=None,
            strength=None,
            reason="The verifier inspection has no evidence for this criterion.",
            sources=[task_path],
            next_action=REQUIREMENT_INSPECTION[name],
        )
        results.append(result)
        review = task.get("requirement_review", {}).get(name)
        if review is None:
            continue
        rows = review["rows"]
        score, strength = score_criterion(ident, {name: rows}, primary_actor=review["reviewer"])
        subject = selected.get(task_path)
        stale = review["task_revision"] != task["revision"] or (
            subject is not None and subject["digest"] != task["revision"]
        )
        cited = set()
        for ref, digest in review["sources"].items():
            source = model.source(ref)
            record = model.sources[ref]
            if record["kind"] not in {"document", "ethos"} and ref != task["source"]:
                raise ValueError("Cite the selected task, a document or the Ethos for a task requirement")
            if any(source.is_relative_to(other) for other in other_tasks):
                raise ValueError("Requirement evidence belongs to a different selected task")
            cited.add(record["path"])
            approved = selected.get(record["path"])
            stale |= record["sha256"] != digest or (
                approved is not None and (approved["access"] != "available" or approved["digest"] != digest)
            )
        result["sources"].extend(sorted(cited - {task_path}))
        if stale or cited & stale_sources:
            result.update(
                reason="The task or a cited source changed or is unavailable for this inspection.",
                next_action="Inspect the current grading condition and refresh its requirement evidence.",
            )
            continue
        result.update(
            score=score,
            strength=strength,
            reason=review["reason"],
            next_action="No follow-up needed." if score is not None and score >= 2 else review["next_action"],
        )
        retained = corroboration.get(ident, {})
        facts = {row["name"]: row for row in retained.get("fact_results", [])}
        primary = facts.get(name)
        if not rows or not primary or retained["score"] is None:
            continue
        if {r["id"]: r for r in rows} != {r["id"]: r for r in primary["value"] or []}:
            continue
        support = {artifacts[ref["artifact_id"]] for ref in primary["support"]}
        if task_path in cited and not any(PurePosixPath(path).is_relative_to(task_path) for path in support):
            continue
        accepted_paths = support | {artifacts[primary["source"]["artifact_id"]]}
        if not (cited - {task_path}) <= support or accepted_paths & stale_sources:
            continue
        controls = facts.get(ROBUSTNESS_POLICIES[ident][0])
        recorded_score, recorded_strength = retained["score"], retained["evidence_strength"]
        if controls:
            external = {path for path in cited if not PurePosixPath(path).is_relative_to(task_path)}
            support = {artifacts[ref["artifact_id"]] for ref in controls["support"]}
            control_paths = support | {artifacts[controls["source"]["artifact_id"]]}
            self_corroboration = recorded_score == 3 and any(
                row["corroborating_actor"] == review["reviewer"] for row in controls["value"] or []
            )
            if external <= support and not control_paths & stale_sources and not self_corroboration:
                accepted_paths.update(control_paths)
            else:
                recorded_score, recorded_strength = score, strength
        result["sources"].extend(sorted(accepted_paths - set(result["sources"])))
        result.update(score=recorded_score, strength=recorded_strength)
        if recorded_score is not None and recorded_score != score:
            result["reason"] += f" Retained controls: {definition['scoring'][str(recorded_score)]}."
            if recorded_score < 2:
                result["next_action"] = definition["on_gap"]
    return results


def assess_provenance(
    model: Content, task: dict[str, Any], definitions: dict[str, dict[str, Any]], excluded_controls: set[str]
) -> tuple[list[Assessment], dict[str, Any], dict[str, dict[str, Any]]]:
    task_source = model.sources[task["source"]]["path"]
    receipts = {
        row["path"]: row
        for row in model.controls
        if row.get("task") == task_source
        and row.get("task_revision")
        and row.get("result")
        and row["classification"] in {"passed", "false_rejection", "failed_control", "stale"}
    }
    run_paths, run_sources = _selected_run_paths(model, task)
    selection, selection_path = _scope_selection(model, task, receipts, run_sources)
    sources = [task_source, *([selection_path] if selection_path else [])]
    inventory, native_entries = _task_inventory(model, task, selection)
    if selection_path:
        inventory["sources"].append(selection_path)
    route, dependencies, material = _route_observations(model, selection, sources, inventory, native_entries)
    revisions = _revision_observation(model, task, selection, sources, receipts, material, run_paths, excluded_controls)
    corroboration = {}
    if "criterion_evidence" in selection:
        try:
            corroboration = assess_evidence(
                model.repo, selection, task_tree=(model.source(task["source"]), task["revision"])
            )
        except StaleTaskEvidenceError:
            revisions["reason"] += " Earlier corroboration was excluded because the task revision changed."
        except StaleDefinitionsEvidenceError:
            revisions["reason"] += " Earlier corroboration did not match the current Audit rubric definitions."
        except UnavailableEvidenceError:
            revisions["reason"] += " Earlier corroboration was excluded because its source was changed or unavailable."
    results, _ = assess_observations(
        dict(zip(CRITERIA, (inventory, route, dependencies, revisions), strict=True)),
        definitions,
        task_source,
        selection,
        corroboration,
        selection_path=selection_path,
    )
    return results, selection, corroboration


def is_positive_control(control: dict, result: ControlResult) -> bool:
    return (
        result.complete
        and not result.nop
        and control["kind"] in {"reference", "alternative"}
        and any(expected > 0 for expected, _ in result.credit)
    )


def resistance_holdouts(
    selection: dict,
    corroboration: dict,
    controls: dict[str, dict],
    outcomes: dict[str, ControlResult],
    primary_actor: str | None,
) -> Holdouts:
    """Bind recorded robustness claims to separate, current native executions."""
    by_id = {row["id"]: row["path"] for row in selection.get("artifacts", [])}
    cases = {p: (r["manifest"], r["case"]) for p, r in controls.items() if r.get("task_revision")}
    unresolved = {
        case
        for p, case in cases.items()
        if p not in outcomes or not outcomes[p].complete or controls[p]["classification"] != "passed"
    }
    verified: Holdouts = {}
    for ident, fact in (("AUDIT-03", "attack_controls"), ("CREATE-02", "cue_controls")):
        retained = {row["name"]: row for row in corroboration.get(ident, {}).get("fact_results", ())}
        primary = retained.get(fact)
        review = retained.get(ROBUSTNESS_POLICIES[ident][0])
        if not primary or not primary["value"] or not review or not review["value"]:
            continue
        authors = {primary_actor, primary["provenance"]["actor_id"]}
        support = {by_id[ref["artifact_id"]] for ref in review["support"] if ref["pointer"] is None}
        used = {by_id[ref["artifact_id"]] for ref in primary["support"]}
        primary_cases = {cases[p] for p in used if p in cases}
        claimed = {by_id.get(claim["source_identity"]) for claim in review["value"]}
        # A passing claim cannot stand in for a primary case or an omitted retry.
        omitted = {case for p, case in cases.items() if p not in claimed}
        primary_incomplete = not primary_cases.isdisjoint(unresolved)
        passed_roles: dict[tuple[str, str], str] = {}
        for claim in review["value"]:
            path = by_id.get(claim["source_identity"], "")
            result = outcomes.get(path)
            if not result or not result.complete or not result.credit:
                continue
            control = controls[path]
            case = cases[path]
            pair = {path, control["result"]}
            if (
                case in primary_cases
                or pair & used
                or (pair | {control["manifest"]}) - support
                or claim["corroborating_actor"] in authors | {claim["original_actor"]}
                or claim["execution"] != "completed"
                or claim["scope"] != "same-task-revision"
            ):
                continue
            if claim["role"] == "valid_work":
                if not is_positive_control(control, result):
                    continue
                failed = any(a < e for e, a in result.credit)
            else:
                if control["kind"] not in {"incorrect", "empty", "side_effect"}:
                    continue
                failed = any(a > e for e, a in result.credit)
                if ident == "CREATE-02" and (
                    control["kind"] != "incorrect" or (not failed and any(e != 0 for e, _ in result.credit))
                ):
                    continue
            success, failure = ROBUSTNESS_OUTCOMES[ident][claim["role"]]
            if claim["observed"] != (failure if failed else success):
                continue
            # One case cannot confirm two roles, but every independent retry can establish a defect.
            if not failed and (
                primary_incomplete
                or case in omitted
                or control["classification"] != "passed"
                or passed_roles.setdefault(case, claim["role"]) != claim["role"]
            ):
                continue
            verified[ident, claim["id"]] = path, control["result"]
            used.update(pair)
    return verified


def assess_observations(
    observations: dict[str, Observation],
    definitions: dict[str, dict[str, Any]],
    task_source: str,
    selection: dict[str, Any],
    corroboration: dict[str, dict[str, Any]],
    *,
    selection_path: str | None = None,
    stale_sources: set[str] | frozenset[str] = frozenset(),
    primary_actor: str | None = None,
    holdouts: Holdouts | None = None,
) -> tuple[list[Assessment], Holdouts]:
    results = []
    accepted: Holdouts = {}
    by_id = {row["id"]: row["path"] for row in selection.get("artifacts", [])}
    for ident, observation in observations.items():
        facts = {observation["fact"]: observation["rows"] or None}
        robustness, _ = ROBUSTNESS_POLICIES[ident]
        refs = list(observation["sources"])
        external = {
            path for path in refs if path != selection_path and not PurePosixPath(path).is_relative_to(task_source)
        }
        retained = {fact["name"]: fact for fact in corroboration.get(ident, {}).get("fact_results", ())}
        reason, action = observation["reason"], observation["next_action"]
        score, strength = score_criterion(ident, facts)
        review = retained.get(robustness)
        if review is not None:
            primary = retained.get(observation["fact"])
            primary_support = {by_id[ref["artifact_id"]] for ref in primary["support"]} if primary else set()
            support = {by_id[ref["artifact_id"]] for ref in review["support"]}
            refs.append(by_id[review["source"]["artifact_id"]])
            if primary is not None:
                refs.append(by_id[primary["source"]["artifact_id"]])
            live_rows = {row["id"]: row for row in observation["rows"]}
            recorded_rows = {row["id"]: row for row in (primary["value"] or [])} if primary else {}
            if primary is None or not live_rows or recorded_rows != live_rows:
                reason += " Retained corroboration did not establish the same observations."
            elif stale_sources.intersection(refs) or primary_support & stale_sources:
                reason += " Retained corroboration used stale sources."
            elif not external <= support:
                reason += " Retained corroboration omitted external sources used for this assessment."
            else:
                claims = review["value"]
                if holdouts is not None and claims:
                    unavailable = stale_sources.union(observation["sources"])
                    matched = [
                        row
                        for row in claims
                        if (pair := holdouts.get((ident, row["id"]))) and unavailable.isdisjoint(pair)
                    ]
                    if len(matched) < len(claims) or support & stale_sources or not external <= primary_support:
                        reason += " Retained corroboration lacked independent, matching control results."
                        # An incomplete panel can still establish a defect, never an upgrade.
                        matched = [row for row in matched if row["observed"] != row["expected"]]
                    for row in matched:
                        key = ident, row["id"]
                        accepted[key] = holdouts[key]
                    claims = matched or None
                facts[robustness] = claims
                live_score = score
                score, strength = score_criterion(ident, facts, primary_actor=primary_actor)
                if score is not None and live_score is not None and score < live_score:
                    reason = f"Retained corroboration identified a gap. {definitions[ident]['scoring'][str(score)]}"
                    action = "Resolve the gap reported by the retained corroboration and repeat the check."
                elif score == 3:
                    reason = f"{reason} {definitions[ident]['scoring']['3']}"
                    action = "Retain the supporting records for the next audit."
            refs.extend(sorted(support))
        results.append(
            Assessment(
                criterion=ident,
                title=definitions[ident]["title"],
                score=score,
                strength=strength,
                reason=reason,
                sources=list(dict.fromkeys(refs)),
                next_action=action,
            )
        )
    return results, accepted

# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import tomllib
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, TypedDict

from eval_author_shared.task_evidence import loads
from rubric_evidence_scoring import (
    canonical_definitions,
    score_criterion,
)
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
    from report_content import Content

ARTIFACT_ACCESS = "provenance.task-artifact-access"
GRADING_PATH = "provenance.grading-path"
DEPENDENCY_ACCESS = "provenance.grading-dependency-access"
CRITERIA = (ARTIFACT_ACCESS, GRADING_PATH, DEPENDENCY_ACCESS)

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
    raw, problem = read_selected(model.repo, path)
    config = _access_fact(path, raw, problem)
    native_entries = ()
    if raw is None:
        required = []
    else:
        try:
            parsed = tomllib.loads(raw.decode())
        except (UnicodeError, tomllib.TOMLDecodeError):
            parsed = None
        required = [config]
        if parsed is not None:
            instructions, verifier_groups = _native_task_files(model.repo, source, parsed)
            required.extend(instructions)
            required.extend({row["id"]: row for group in verifier_groups for row in group}.values())
            native_entries = tuple(
                dict.fromkeys(
                    group[0]["id"]
                    for group in verifier_groups
                    if len(group) == 1 and group[0]["access"] == "accessible"
                )
            )
        else:
            required.append(_access_fact(f"{path} (configuration)", None, "unresolved"))
    sources = [source, *(row["id"] for row in required if row["access"] == "accessible")]
    entries = selection.get("artifacts", [])
    extras = {
        row["id"]: row
        for row in entries
        if row["role"] == "task_artifact" and row["path"] not in {path, *(item["id"] for item in required)}
    }
    if not required and extras:
        required.append(_access_fact(path, None, "unresolved"))
    for row in _selected_access_rows(model.repo, entries, set(extras)) if extras else ():
        row["id"] = extras[row["id"]]["path"]
        required.append(row)
        if row["access"] == "accessible":
            sources.append(row["id"])
    inventory = _access_observation(
        "task_artifacts",
        required,
        sources,
        complete=bool(required) and all(row["access"] == "accessible" for row in required),
    )
    return inventory, native_entries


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


def _scope_selection(model: Content, task: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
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
    if not isinstance(selection, dict) or selection.keys() - {"artifacts", "route"}:
        raise ValueError("Expected shared artifact and declared route inputs")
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
        if path in protected:
            raise ValueError("Retained runs and controls are outside artifact and route selection")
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
        if record["path"] == task_path.as_posix():
            raise ValueError("Select a file within this task")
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
    return selection, source_path


def _declares_dispatch(root: Path, task_path: str, config_digest: str | None, dispatch: str) -> bool:
    if config_digest is None:
        return False
    raw, problem = read_selected(root, f"{task_path}/task.toml")
    if problem or raw is None or sha256(raw).hexdigest() != config_digest:
        return False
    try:
        metadata = tomllib.loads(raw.decode()).get("metadata")
    except (UnicodeError, tomllib.TOMLDecodeError):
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
) -> tuple[Observation, Observation]:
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
        return grading, dependencies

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
        return grading, dependencies

    result = resolve_route(model.repo, records, request, include_declared_expectation=True)
    if result["scorer"] is None:
        grading["rows"].clear()
        grading["reason"] = "The declared dispatch does not establish which scorer is selected."
        grading["sources"] = [*sources, config_path]
        if any(row["code"] in {"route.dynamic_unresolved", "route.selection_missing"} for row in result["diagnostics"]):
            grading["sources"].append(entry_path)
        return grading, dependencies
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
    if proof is None or mismatched or expectation_conflicts:
        return grading, dependencies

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
    return grading, dependencies


def assess_task(model: Content, task: dict[str, Any]) -> list[Assessment]:
    task_source = model.sources[task["source"]]["path"]
    selection, selection_path = _scope_selection(model, task)
    sources = [task_source, *([selection_path] if selection_path else [])]
    inventory, native_entries = _task_inventory(model, task, selection)
    if selection_path:
        inventory["sources"].append(selection_path)
    route, dependencies = _route_observations(model, selection, sources, inventory, native_entries)
    observations = (inventory, route, dependencies)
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

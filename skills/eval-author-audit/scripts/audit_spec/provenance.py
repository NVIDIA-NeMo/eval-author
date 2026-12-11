# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import tomllib
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, TypedDict

from eval_author_shared.task_evidence import loads
from rubric_evidence_scoring import (
    MAX_FACT_ROWS,
    ROBUSTNESS_POLICIES,
    TASK_CONTRACT_ADJUDICATION,
    StaleDefinitionsEvidenceError,
    StaleTaskEvidenceError,
    UnavailableEvidenceError,
    assess_evidence,
    canonical_definitions,
    score_criterion,
    score_recorded_primary,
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
    from report_content import Content

ARTIFACT_ACCESS = "provenance.task-artifact-access"
GRADING_PATH = "provenance.grading-path"
DEPENDENCY_ACCESS = "provenance.grading-dependency-access"
REVISION_CONSISTENCY = "provenance.evidence-revision-consistency"
CRITERIA = (ARTIFACT_ACCESS, GRADING_PATH, DEPENDENCY_ACCESS, REVISION_CONSISTENCY)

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


def _scope_selection(
    model: Content, task: dict[str, Any], receipts: dict[str, dict[str, Any]]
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
    from report_content import trace_path

    run_sources = {
        model.sources[run["source"]]["path"]
        for run in model.data["runs"]
        if run["task_id"] == task["id"]
        and all(other.name != task_path.name for other in other_tasks)
        and model.aggregate is not None
        and any(
            item["subject"]["run_id"] == run["id"]
            and item["subject"]["task_id"] == task_path.name
            and trace_path(model, item) == model.source(run["source"])
            for item in model.aggregate["input_reports"]
        )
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


def _revision_observation(
    model: Content,
    task: dict[str, Any],
    selection: dict[str, Any],
    sources: list[str],
    receipts: dict[str, dict[str, Any]],
    material: set[str],
) -> Observation:
    observation = Observation(
        fact="result_revisions",
        rows=[],
        sources=list(sources),
        reason="The selected evidence does not establish compatible retained result revisions.",
        next_action="Select retained results with bindings for the task, verifier, and applicable authority and dependencies.",
    )
    by_id = {row["id"]: row for row in selection.get("artifacts", [])}
    freshness = selection.get("freshness", [])
    current_keys = set()
    if freshness:
        records = list(by_id.values())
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
        selected_ethos = model.data["inputs"]["ethos"]
        assessed = check_freshness(model.repo, records, freshness, task_tree=(task_path, task_revision))
        for record in assessed["records"]:
            source = by_id[record["id"]]["path"]
            if source in current_keys:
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
            ethos_bound = selected_ethos is None or any(
                by_id[key]["path"] == model.sources[selected_ethos]["path"] for key in links
            )
            complete = bool(material) and required <= links and ethos_bound and revision_bound
            observation["sources"].append(source)
            current_keys.add(source)
            changed = bool(record["changed_dependencies"])
            settled = (
                complete
                and record["status"] in {"current", "stale"}
                and all(line["new"]["digest"] is not None for line in lineage)
            )
            excluded = changed and record["status"] == "stale"
            if native_revisions and task_revision not in native_revisions:
                excluded = True
            observation["rows"].append(
                {
                    "id": source,
                    "recorded_revision": value_digest({line["id"]: line["old"] for line in lineage})
                    if lineage
                    else None,
                    "current_revision": value_digest({line["id"]: line["new"] for line in lineage})
                    if settled
                    else None,
                    "change": "material" if changed and settled else "unchanged" if settled else "unknown",
                    "disposition": "invalidated" if excluded else "current" if settled else "stale",
                    "lineage": source if settled else None,
                }
            )
            observation["sources"].extend(by_id[line["id"]]["path"] for line in lineage)

    for path, receipt in receipts.items():
        if path in current_keys:
            continue
        observation["sources"].append(path)
        observation["rows"].append(
            {
                "id": path,
                "recorded_revision": receipt["task_revision"],
                "current_revision": task["revision"],
                "change": "material" if receipt["classification"] == "stale" else "unchanged",
                "disposition": "invalidated" if receipt["classification"] == "stale" else "current",
                "lineage": None,  # Native task identity by itself does not bind external material.
            }
        )

    if len(observation["rows"]) > MAX_FACT_ROWS:
        observation["rows"] = []
        observation["reason"] = f"The selected evidence exceeds the {MAX_FACT_ROWS}-result scoring limit."
        observation["next_action"] = "Narrow the retained results to the evidence needed for this audit."
        return observation

    if any(row["disposition"] == "invalidated" for row in observation["rows"]):
        observation["reason"] = "Earlier evidence was excluded after its material sources changed."
    elif observation["rows"] and all(row["lineage"] for row in observation["rows"]):
        observation["reason"] = "The selected results match their bound task, verifier, and material source revisions."
        observation["next_action"] = "Retain corroboration of changed, unchanged, and historical evidence handling."
    elif observation["rows"]:
        observation["reason"] = "The available lineage is incomplete for one or more retained results."
    return observation


def assess_requirements(
    model: Content,
    task: dict[str, Any],
    definitions: dict[str, dict[str, Any]],
    selection: dict[str, Any],
    corroboration: dict[str, dict[str, Any]],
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
        score, strength = score_criterion(ident, {name: rows})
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
        if stale:
            result.update(
                reason="The task or a cited source changed or is unavailable for this inspection.",
                next_action="Inspect the current grading condition and refresh its requirement evidence.",
            )
            continue
        result.update(score=score, strength=strength, reason=review["reason"], next_action=review["next_action"])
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
        if not (cited - {task_path}) <= support:
            continue
        controls = facts.get(ROBUSTNESS_POLICIES[ident][0])
        external = {path for path in cited if not PurePosixPath(path).is_relative_to(task_path)}
        accepted_facts = list(facts.values())
        decision_score, decision_strength = retained["score"], retained["evidence_strength"]
        if controls and (
            not external <= {artifacts[ref["artifact_id"]] for ref in controls["support"]}
            or (
                decision_score == 3
                and any(row["corroborating_actor"] == review["reviewer"] for row in controls["value"] or [])
            )
        ):
            decision_score, decision_strength = score_recorded_primary(ident, primary, retained["check_results"])
            accepted_facts = [primary]
        if decision_score is None:
            continue
        result["sources"].extend(
            path
            for path in sorted(
                {artifacts[ref["artifact_id"]] for fact in accepted_facts for ref in [fact["source"], *fact["support"]]}
            )
            if path not in result["sources"]
        )
        result.update(score=decision_score, strength=decision_strength)
        if decision_score >= 2:
            result.update(
                reason=f"The recorded owner decision supports this assessment. {definition['scoring'][str(decision_score)]}",
                next_action="Retain the owner's decision with the cited evidence.",
            )
        elif score != decision_score:
            result.update(reason=definition["scoring"][str(decision_score)], next_action=definition["on_gap"])
    return results


def assess_task(model: Content, task: dict[str, Any]) -> list[Assessment]:
    task_source = model.sources[task["source"]]["path"]
    receipts = {
        row["path"]: row
        for row in model.controls
        if row.get("task") == task_source
        and row.get("task_revision")
        and row.get("result")
        and row["classification"] in {"passed", "false_rejection", "failed_control", "stale"}
    }
    selection, selection_path = _scope_selection(model, task, receipts)
    sources = [task_source, *([selection_path] if selection_path else [])]
    inventory, native_entries = _task_inventory(model, task, selection)
    if selection_path:
        inventory["sources"].append(selection_path)
    route, dependencies, material = _route_observations(model, selection, sources, inventory, native_entries)
    revisions = _revision_observation(model, task, selection, sources, receipts, material)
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
    definitions = canonical_definitions()
    results = []
    by_id = {row["id"]: row["path"] for row in selection.get("artifacts", [])}
    for ident, observation in zip(CRITERIA, (inventory, route, dependencies, revisions), strict=True):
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
            support = {by_id[ref["artifact_id"]] for ref in review["support"]}
            refs.extend([by_id[review["source"]["artifact_id"]], *sorted(support)])
            if primary is not None:
                refs.append(by_id[primary["source"]["artifact_id"]])
            live_rows = {row["id"]: row for row in observation["rows"]}
            recorded_rows = {row["id"]: row for row in (primary["value"] or [])} if primary else {}
            if not live_rows or recorded_rows != live_rows:
                reason += " Retained corroboration did not establish the same observations."
            elif not external <= support:
                reason += " Retained corroboration omitted external sources used for this assessment."
            else:
                facts[robustness] = review["value"]
                live_score = score
                score, strength = score_criterion(ident, facts)
                if score is not None and live_score is not None and score < live_score:
                    reason = f"Retained corroboration identified a gap. {definitions[ident]['scoring'][str(score)]}"
                    action = "Resolve the gap reported by the retained corroboration and repeat the check."
                elif score == 3:
                    reason = f"{reason} {definitions[ident]['scoring']['3']}"
                    action = "Retain the supporting records for the next audit."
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
    model.requirements[task["id"]] = assess_requirements(model, task, definitions, selection, corroboration)
    return results

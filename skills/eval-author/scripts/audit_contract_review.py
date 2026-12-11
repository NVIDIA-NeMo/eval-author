# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Turn Audit’s recorded verifier inspection into source-bound task-contract facts.

Select the review JSON document outside the native task with artifact role
'review'. Pass its artifact ID as review_id. The document
records task (repository-relative directory), task_revision (task_digest), reviewer
(agent identity) and conditions. Each condition has an id, verifier, requirement
and authority citations, plus the reviewer's clarity, mapping and semantics
dispositions. A citation is null or {path, digest, fragment, meaning}. The
meaning is the reviewer's normalized obligation or result at the cited span.
Use the same value for equivalent outcomes, including valid alternatives.
When retaining the review, add the path-to-digest maps returned by
scope.review_bindings() for that inspection. These bind the condition meanings
to any external grader or permission settings. Empty maps may be omitted.

Select the active verifier with role 'scorer' or 'dependency'. Requirement
citations can use any artifact role within the verified solver-visible scope.
Select the correctness source with role 'task_artifact', 'instruction',
'specification', 'authority', 'fixture' or 'decision'.
To cite an Ethos as owner intent, select it with role 'ethos' and select the
repository's saved journey state. Pass the installed ethos-write validator,
outside the reviewed repository, as ethos_validator.
The dispositions use the shared rubric vocabulary:
  clarity: resolved, ambiguous, prevents_grading
  mapping: supported, disputed, unmapped, hidden
  semantics: resolved, disputed, contradicted
Use JSON null for a disposition the review could not establish.

For an absence finding, visible_inventory lists each {path, digest} or
{path, digest, fragment} the reviewer searched under solver permissions.
Omit it when the search was incomplete.

Call assess_verifier_review with the task's approved artifact selection. The
optional construction authority selector uses rubric_authority.check_authority.
Its reference and emission measurements accompany the review independently of
the agent's semantic judgments. This entry point reads evidence without
running a verifier, control or model.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import Any, TypedDict

import journey_state
from eval_author_shared.task_evidence import bounded_task_digest as task_digest
from rubric_authority import check_authority, fragment_found, reviewer_citation
from rubric_ethos import check_ethos
from rubric_evidence_scoring import (
    FACT_POLICIES,
    MAX_FACT_ROWS,
    TASK_CONTRACT_ADJUDICATION,
    TASK_CONTRACT_ADJUDICATION_GAP,
    EvidenceReader,
    UnavailableEvidenceError,
    score_criterion,
)
from rubric_identity import DIGEST, MAX_FILES, _relative_path, local_file, text

CLEAR, DISCOVERABLE, AUTHORITY = (
    "task-contract.clear-contract",
    "task-contract.discoverable-requirements",
    "task-contract.scoring-authority",
)
CORRECTNESS = {"task_artifact", "instruction", "specification", "authority", "fixture", "decision", "ethos"}
CITATIONS = {"verifier": {"scorer", "dependency"}, "requirement": None, "authority": CORRECTNESS}
DISPOSITIONS = {
    "clarity": (CLEAR, "resolution"),
    "mapping": (DISCOVERABLE, "mapping"),
    "semantics": (AUTHORITY, "semantics"),
}


@dataclass(frozen=True)
class TaskReviewScope:
    """Audit's current, independently inspected scope for one native task revision.

    verifier_paths names the active entry point and its inspected dependencies.
    solver_visible_paths names entire files known to be solver-visible.
    For mixed files, solver_visible_spans names verified fragments, including
    L2#/responses_create_params/input for a field on the second JSONL line.
    solver_visible_complete records whether Audit established the full inventory. Paths
    are repository-relative and may include approved shared files outside the
    task directory. Supply the scope from the task/environment and grading path
    inspection, independently of the review being assessed.

    Bind each shared verifier file and mixed visibility source to its digest
    at inspection in external_revisions (path, digest). Add external dispatch
    and permission inputs that established the scope to verifier_inputs or
    visibility_inputs respectively, and bind their inspected revisions too.
    Ordinary whole-file public sources are checked when cited or searched.
    """

    task: str
    revision: str
    verifier_paths: frozenset[str]
    solver_visible_paths: frozenset[str]
    solver_visible_complete: bool
    solver_visible_spans: frozenset[tuple[str, str]] = frozenset()

    external_revisions: frozenset[tuple[str, str]] = frozenset()
    verifier_inputs: frozenset[str] = frozenset()
    visibility_inputs: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        _relative_path(self.task)
        if not isinstance(self.revision, str) or not DIGEST.fullmatch(self.revision):
            raise ValueError("Bind the scope to the inspected native task revision")
        if type(self.solver_visible_complete) is not bool:
            raise ValueError("Establish whether the solver-visible inventory is complete")
        if not all(
            isinstance(paths, frozenset)
            for paths in (
                self.verifier_paths,
                self.solver_visible_paths,
                self.solver_visible_spans,
                self.verifier_inputs,
                self.visibility_inputs,
                self.external_revisions,
            )
        ):
            raise ValueError("Expected frozen sets of verified paths and spans")
        for path in self.verifier_paths | self.solver_visible_paths:
            _relative_path(path)
        for path, fragment in self.solver_visible_spans:
            _relative_path(path)
            if not text(fragment) or path in self.solver_visible_paths:
                raise ValueError("Select either whole-file visibility or specific visible spans")
        bindings = dict(self.external_revisions)
        if len(bindings) != len(self.external_revisions) or len(bindings) > MAX_FILES:
            raise ValueError("Select one inspected revision per external scope source")
        for path, digest in bindings.items():
            if (
                _relative_path(path).is_relative_to(self.task)
                or not isinstance(digest, str)
                or not DIGEST.fullmatch(digest)
            ):
                raise ValueError("Bind external scope inputs to their inspected paths and digests")
        external = {p for p in self.verifier_paths if not Path(p).is_relative_to(self.task)}
        external.update(p for p, _ in self.solver_visible_spans if not Path(p).is_relative_to(self.task))
        if not (external | self.verifier_inputs | self.visibility_inputs) <= bindings.keys():
            raise ValueError("Bind each external grading path, mixed visibility source, and scope input")

    def review_bindings(self) -> dict[str, dict[str, str]]:
        """Capture the external inputs that determine how to interpret the reviewed sources."""
        revisions = sorted(self.external_revisions)
        return {
            "verifier_revisions": {
                path: digest
                for path, digest in revisions
                if path in self.verifier_inputs or path in self.verifier_paths
            },
            "visibility_revisions": {path: digest for path, digest in revisions if path in self.visibility_inputs},
        }

    def current(self, reader: EvidenceReader, review: dict) -> TaskReviewScope | None:
        bindings = dict(self.external_revisions)
        retained_inputs = self.review_bindings()

        def verified(field: str) -> bool:
            expected = retained_inputs[field]
            if review.get(field, {}) != expected:
                return False
            for path, digest in expected.items():
                record = reader.records_by_path.get(path)
                if not record or record.get("digest") != digest or reader.read_source(record["id"])[0] is None:
                    return False
            return True

        if not verified("verifier_revisions"):
            return None
        if not verified("visibility_revisions"):
            return replace(
                self, solver_visible_paths=frozenset(), solver_visible_spans=frozenset(), solver_visible_complete=False
            )
        # Cited or searched spans still need to pass the reader's current-byte check.
        spans = frozenset(
            (path, span)
            for path, span in self.solver_visible_spans
            if path not in bindings or (reader.records_by_path.get(path) or {}).get("digest") == bindings[path]
        )
        if spans != self.solver_visible_spans:
            return replace(self, solver_visible_spans=spans, solver_visible_complete=False)
        return self


class Assessment(TypedDict):
    score: int | None
    evidence_strength: str | None
    facts: dict[str, Any]
    remaining_gaps: list[str]


class ContractReview(TypedDict):
    task: str
    review_source: dict[str, Any]
    visible_inventory: list[dict[str, str]]
    reviewer: str | None
    task_revision: str | None
    conditions: list[dict[str, Any]]
    authority: dict[str, Any] | None
    assessments: dict[str, Assessment]


def _assess(facts: dict[str, list[dict[str, Any]]], gaps: dict[str, list[str]]) -> dict[str, Assessment]:
    assessments = {}
    for ident, (name, _) in TASK_CONTRACT_ADJUDICATION.items():
        evidence = {name: facts[ident]} if facts[ident] else {}
        score, strength = score_criterion(ident, evidence)
        remaining = list(dict.fromkeys(gaps[ident]))
        if score is None and not remaining:
            remaining.append(TASK_CONTRACT_ADJUDICATION_GAP if evidence else "Review the material grading conditions.")
        assessments[ident] = Assessment(
            score=score, evidence_strength=strength, facts=evidence, remaining_gaps=remaining
        )
    return assessments


def _inventory_checked(reader: EvidenceReader, inventory: Any, scope: TaskReviewScope) -> bool:
    if inventory is None:
        return False
    if not isinstance(inventory, list) or len(inventory) > MAX_FACT_ROWS:
        raise ValueError("Invalid solver-visible inventory")
    searched: dict[tuple[str, str | None], str] = {}
    for ref in inventory:
        if not isinstance(ref, dict) or set(ref) not in ({"path", "digest"}, {"path", "digest", "fragment"}):
            raise ValueError("Invalid solver-visible inventory reference")
        _relative_path(ref["path"])
        if (
            not isinstance(ref["digest"], str)
            or not DIGEST.fullmatch(ref["digest"])
            or ("fragment" in ref and not text(ref["fragment"]))
        ):
            raise ValueError("Invalid solver-visible inventory binding")
        key = (ref["path"], ref.get("fragment"))
        if key in searched:
            raise ValueError("Duplicate solver-visible inventory reference")
        searched[key] = ref["digest"]
    expected = {(path, None) for path in scope.solver_visible_paths} | set(scope.solver_visible_spans)
    if not scope.solver_visible_complete or searched.keys() != expected:
        return False
    for (path, fragment), digest in searched.items():
        record = reader.records_by_path.get(path)
        if not record or record.get("digest") != digest:
            return False
        data, _ = reader.read_source(record["id"])
        if data is None or (fragment is not None and not fragment_found(data, fragment)):
            return False
    return True


def _condition(
    reader: EvidenceReader,
    row: dict,
    scope: TaskReviewScope,
    searched: bool,
    facts: dict[str, list[dict]],
    gaps: dict[str, list[str]],
    confirmed_ethos: Callable[[str], bool],
) -> dict[str, Any]:
    if not isinstance(row, dict) or set(row) != {"id", *CITATIONS, *DISPOSITIONS} or not text(row["id"]):
        raise ValueError("Expected one identified verifier condition with citations and dispositions")
    for field, (criterion, axis) in DISPOSITIONS.items():
        name = TASK_CONTRACT_ADJUDICATION[criterion][0]
        choices = FACT_POLICIES[criterion][name]["fields"][axis]
        if row[field] is not None and row[field] not in choices:
            raise ValueError(f"Expected {field} to be null or one of {', '.join(choices)}")
    allowed_paths = {"verifier": scope.verifier_paths, "requirement": scope.solver_visible_paths}
    problems = {
        key: reviewer_citation(
            reader,
            row[key],
            roles,
            allowed_paths=allowed_paths.get(key),
            allowed_spans=scope.solver_visible_spans if key == "requirement" else None,
        )
        if row[key] is not None
        else "missing"
        for key, roles in CITATIONS.items()
    }
    if not problems["authority"]:
        path = row["authority"]["path"]
        record = reader.records_by_path[path]
        if record is not None and (record["role"] == "ethos" or Path(path).name.casefold() == "ethos.md"):
            if record["role"] != "ethos" or not confirmed_ethos(path):
                problems["authority"] = "Select a validated, owner-confirmed Ethos with role 'ethos'."
    ident = row["id"]
    expected = row["verifier"]["meaning"] if not problems["verifier"] else None
    public = row["requirement"]["meaning"] if not problems["requirement"] else None
    source = row["authority"]["meaning"] if not problems["authority"] else None
    clarity, mapping, semantics = row["clarity"], row["mapping"], row["semantics"]

    if expected and public and clarity:
        if clarity == "prevents_grading" and public == expected:
            raise ValueError("A grading contradiction needs distinct reviewed obligations")
        facts[CLEAR].append(
            dict(
                id=ident,
                public_requirement=public,
                scorer_requirement=expected,
                interpretation="public",
                resolution=clarity,
            )
        )
    else:
        gaps[CLEAR].append(f"{ident}: cite and compare the verifier and solver-visible requirement.")
    absent = row["requirement"] is None and searched and mapping in ("hidden", "unmapped")
    if expected and ((public and mapping in ("supported", "disputed")) or absent):
        facts[DISCOVERABLE].append(
            dict(
                id=ident,
                condition=expected,
                authority=public,
                solver_access="accessible" if public else "denied",
                mapping=mapping,
            )
        )
    else:
        gaps[DISCOVERABLE].append(
            f"{ident}: verify the requirement mapping or inspect the full solver-visible inventory."
        )
    missing_authority = row["authority"] is None and semantics == "disputed"
    if expected and semantics and (source or missing_authority):
        if semantics == "contradicted" and expected == source:
            raise ValueError("A scoring contradiction needs distinct reviewed results")
        facts[AUTHORITY].append(
            dict(id=ident, expected=expected, authoritative=source, obligation=expected, semantics=semantics)
        )
        if semantics == "disputed":
            gaps[AUTHORITY].append(f"{ident}: resolve the disputed correctness interpretation.")
    else:
        gaps[AUTHORITY].append(f"{ident}: cite the correctness source and compare its result with the verifier.")
    return {**row, "citation_status": {key: problem or "resolved" for key, problem in problems.items()}}


def assess_verifier_review(
    root: Path,
    task: Path,
    artifacts: list[dict],
    review_id: str,
    *,
    scope: TaskReviewScope,
    authority: dict | None = None,
    ethos_validator: Path | None = None,
) -> ContractReview:
    """Assess one selected native task using an agent's retained, cited condition review."""
    supplied_root = root.absolute()
    root = supplied_root.resolve()
    if task.is_absolute():
        task = task.relative_to(supplied_root) if task.is_relative_to(supplied_root) else task.relative_to(root)
    relative = task.as_posix()
    if scope.task != relative:
        raise ValueError("Verifier scope belongs to a different task")
    reader = EvidenceReader(root, {"artifacts": artifacts})
    if len(reader.records_by_path) != len(reader.records):
        raise ValueError("Select each artifact path once")
    record = reader.records.get(review_id)
    if record is None or record.get("role") != "review" or Path(record["path"]).is_relative_to(relative):
        raise ValueError("Select a document with role 'review' outside the native task")
    facts: dict[str, list[dict]] = {ident: [] for ident in TASK_CONTRACT_ADJUDICATION}
    gaps: dict[str, list[str]] = {ident: [] for ident in facts}
    result = ContractReview(
        task=relative,
        review_source={"path": record["path"], "digest": record.get("digest")},
        visible_inventory=[],
        reviewer=None,
        task_revision=None,
        conditions=[],
        authority=None,
        assessments={},
    )

    def unavailable(reason: str) -> ContractReview:
        result.update(conditions=[], visible_inventory=[], authority=None)
        result["assessments"] = _assess({ident: [] for ident in facts}, {ident: [reason] for ident in facts})
        return result

    try:
        review = reader.document(review_id)
    except UnavailableEvidenceError:
        return unavailable("Select a current, readable verifier review for this task.")
    required = {"task", "task_revision", "reviewer", "conditions"}
    if (
        not isinstance(review, dict)
        or set(review) - {"visible_inventory", "verifier_revisions", "visibility_revisions"} != required
        or review["task"] != relative
        or not text(review["reviewer"])
        or not isinstance(review["task_revision"], str)
        or not DIGEST.fullmatch(review["task_revision"])
        or not isinstance(review["conditions"], list)
        or len(review["conditions"]) > MAX_FACT_ROWS
    ):
        raise ValueError("Invalid verifier review for the selected task")
    result.update(reviewer=review["reviewer"], task_revision=review["task_revision"])
    if any(r.get("access") != "available" and Path(r["path"]).is_relative_to(relative) for r in artifacts):
        return unavailable("Restore access to the native task files and refresh the verifier review.")
    try:
        revision = task_digest(local_file(root, relative))
    except (OSError, ValueError):
        return unavailable("A current native task revision is unavailable. Restore its files and refresh the review.")
    subject = reader.records_by_path.get(relative)
    if subject is not None and (subject.get("role") != "task" or subject.get("digest") != revision):
        return unavailable("Select the current native task revision as the task subject and refresh the review.")
    if review["task_revision"] != revision or scope.revision != revision:
        return unavailable("The task revision changed. Review its current grading conditions.")
    current_scope = scope.current(reader, review)
    if current_scope is None:
        return unavailable("Restore the inspected external grading path or refresh its scope and verifier review.")
    scope = current_scope
    searched = _inventory_checked(reader, review.get("visible_inventory"), scope)
    result["visible_inventory"] = review.get("visible_inventory") or []

    @cache
    def confirmed_ethos(path: str) -> bool:
        if ethos_validator is None:
            return False
        try:
            validator = ethos_validator.resolve(strict=True)
            if validator.is_relative_to(root):
                return False
            state_path = journey_state.state_path(root).relative_to(root).as_posix()
            state_source = reader.records_by_path.get(state_path)
            if state_source is None:
                return False
            state = reader.document(state_source["id"])
            journey_state.validate(state)
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            return False
        ethos = state["ethos"]
        source = reader.records_by_path[path]
        if (
            source is None
            or state["repository"] != str(root)
            or ethos["stage"] != "complete"
            or ethos["path"] != path
            or ethos["confirmed_digest"] != source["digest"]
        ):
            return False
        structure = check_ethos(root, [source], {"artifact_id": source["id"]}, validator)
        return structure["status"] == "pass" and structure["digest"] == source["digest"]

    seen: set[str] = set()
    for condition in review["conditions"]:
        checked = _condition(reader, condition, scope, searched, facts, gaps, confirmed_ethos)
        if checked["id"] in seen:
            raise ValueError("Duplicate verifier condition")
        seen.add(checked["id"])
        result["conditions"].append(checked)
    if authority is not None:
        plan = check_authority(root, artifacts, authority, reader=reader)
        result["authority"] = plan
        missing = sorted({check["id"] for check in plan["checks"]} - seen)
        if missing:
            for pending in gaps.values():
                pending.append("Review the declared grading checks: " + ", ".join(missing))
    try:
        reader.revalidate()
        if task_digest(local_file(root, relative)) != revision:
            return unavailable("The task changed during assessment. Refresh the verifier review.")
    except (OSError, ValueError):
        return unavailable("Selected evidence changed during assessment. Refresh the verifier review.")
    result["assessments"] = _assess(facts, gaps)
    return result

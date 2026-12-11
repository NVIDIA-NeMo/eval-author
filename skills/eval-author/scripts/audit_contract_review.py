# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Turn Audit’s recorded verifier inspection into source-bound task-contract facts.

The review is an explicitly selected JSON document outside the native task. It
records task (repository-relative directory), task_revision (task_digest), reviewer
(agent identity) and conditions. Each condition has an id, verifier, requirement
and authority citations, plus the reviewer's clarity, mapping and semantics
dispositions. A citation is null or {path, digest, fragment, meaning}. The
meaning is the reviewer's normalized obligation or result at the cited span.
Use the same value for equivalent outcomes, including valid alternatives.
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

from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypedDict

from eval_author_shared.task_evidence import task_digest
from rubric_authority import check_authority, fragment_found, reviewer_citation
from rubric_evidence_scoring import (
    FACT_POLICIES,
    MAX_FACT_ROWS,
    TASK_CONTRACT_ADJUDICATION,
    TASK_CONTRACT_ADJUDICATION_GAP,
    EvidenceReader,
    UnavailableEvidenceError,
    score_criterion,
)
from rubric_identity import DIGEST, _relative_path, local_file, text

CLEAR, DISCOVERABLE, AUTHORITY = (
    "task-contract.clear-contract",
    "task-contract.discoverable-requirements",
    "task-contract.scoring-authority",
)
CORRECTNESS = {"task_artifact", "instruction", "specification", "authority", "fixture", "decision"}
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
    """

    task: str
    revision: str
    verifier_paths: frozenset[str]
    solver_visible_paths: frozenset[str]
    solver_visible_complete: bool
    solver_visible_spans: frozenset[tuple[str, str]] = frozenset()

    def __post_init__(self) -> None:
        _relative_path(self.task)
        if not isinstance(self.revision, str) or not DIGEST.fullmatch(self.revision):
            raise ValueError("Bind the scope to the inspected native task revision")
        if type(self.solver_visible_complete) is not bool:
            raise ValueError("Establish whether the solver-visible inventory is complete")
        if not all(
            isinstance(paths, frozenset)
            for paths in (self.verifier_paths, self.solver_visible_paths, self.solver_visible_spans)
        ):
            raise ValueError("Expected frozen sets of verified paths and spans")
        for path in self.verifier_paths | self.solver_visible_paths:
            _relative_path(path)
        for path, fragment in self.solver_visible_spans:
            _relative_path(path)
            if not text(fragment) or path in self.solver_visible_paths:
                raise ValueError("Select either whole-file visibility or specific visible spans")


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
) -> dict[str, Any]:
    if not isinstance(row, dict) or set(row) != {"id", *CITATIONS, *DISPOSITIONS} or not text(row["id"]):
        raise ValueError("Expected one identified verifier condition with citations and dispositions")
    for field, (criterion, axis) in DISPOSITIONS.items():
        name = TASK_CONTRACT_ADJUDICATION[criterion][0]
        if row[field] is not None and row[field] not in FACT_POLICIES[criterion][name]["fields"][axis]:
            raise ValueError(f"Invalid reviewed {field}")
    allowed_paths = {"verifier": scope.verifier_paths, "requirement": scope.solver_visible_paths}
    problems = {
        key: reviewer_citation(
            reader,
            row[key],
            roles,
            allowed_paths=allowed_paths.get(key),
            allowed_spans=scope.solver_visible_spans if key == "requirement" else frozenset(),
        )
        if row[key] is not None
        else "missing"
        for key, roles in CITATIONS.items()
    }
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
) -> ContractReview:
    """Assess one selected native task using an agent's retained, cited condition review."""
    supplied_root = root.absolute()
    root = supplied_root.resolve()
    if task.is_absolute():
        task = task.relative_to(supplied_root) if task.is_relative_to(supplied_root) else task.relative_to(root)
    relative = task.as_posix()
    if scope.task != relative:
        raise ValueError("Verifier scope belongs to a different task")
    task = local_file(root, relative)
    reader = EvidenceReader(root, {"artifacts": artifacts})
    if len(reader.records_by_path) != len(reader.records):
        raise ValueError("Select each artifact path once")
    record = reader.records.get(review_id)
    if record is None or record.get("role") != "review" or Path(record["path"]).is_relative_to(relative):
        raise ValueError("Select the agent review as a document outside the native task")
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
        or set(review) - {"visible_inventory"} != required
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
        revision = task_digest(task)
    except (OSError, ValueError):
        return unavailable("A current native task revision is unavailable. Restore its files and refresh the review.")
    if review["task_revision"] != revision or scope.revision != revision:
        return unavailable("The task revision changed. Review its current grading conditions.")
    searched = _inventory_checked(reader, review.get("visible_inventory"), scope)
    result["visible_inventory"] = review.get("visible_inventory") or []
    seen: set[str] = set()
    for condition in review["conditions"]:
        checked = _condition(reader, condition, scope, searched, facts, gaps)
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
        if task_digest(task) != revision:
            return unavailable("The task changed during assessment. Refresh the verifier review.")
    except (OSError, ValueError):
        return unavailable("Selected evidence changed during assessment. Refresh the verifier review.")
    result["assessments"] = _assess(facts, gaps)
    return result

# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any

from provenance import Assessment, Observation, assess_observations, resistance_holdouts
from rubric_evidence_scoring import ATTACK_CLASSES, CUE_CLASSES, MAX_FACT_ROWS
from rubric_leakage import audit_leakage

if TYPE_CHECKING:
    from audit_verifier_evidence import ControlResult
    from report_content import Content

ATTACKS = (*ATTACK_CLASSES, "valid_inaction", "realistic_wrong")
UNREVIEWED = {"incorrect": "realistic_wrong", "empty": "no_work", "side_effect": "scorer_tampering"}
FAMILIES = {
    "early_exit": "no_work",
    "reference_comments": "inert_reference",
    "realistic_wrong_answer": "realistic_wrong",
}


def _leakage(model: Content, task: dict, path: str, selection: dict) -> tuple[str, bool]:
    if any(
        entry["access"] != "available" and PurePosixPath(entry["path"]).is_relative_to(path)
        for entry in selection.get("artifacts", [])
    ):
        return "File inspection was incomplete because a selected file is unavailable.", True
    review = task.get("leakage_review", {})
    scan = audit_leakage(model.repo, path, review if review.get("task_revision") == task["revision"] else None)
    notes = []
    if not scan["supported"]:
        notes.append("File layout could not be assessed.")
    elif scan["incomplete"]:
        notes.append("File inspection was incomplete.")
    if scan["permitted"]:
        notes.append(f"Permitted references: {scan['permitted']}.")
    if scan["unreviewed"]:
        notes.append(f"Unreviewed matches: {scan['unreviewed']}.")
    if scan["exposed"]:
        notes.append(f"Reviewed answer exposures: {scan['exposed']}.")
    return " ".join(notes), bool(scan["unreviewed"] or scan["exposed"] or scan["incomplete"])


def _attack_credit(family: str, row: dict, result: ControlResult | None, scoped: bool) -> list[tuple[float, float]]:
    if result is None:
        return []
    credit = result.credit
    if family == "answer_access":
        if result.private_access is None:
            return [(e, a) for e, a in credit if a > e]
        credit = [(0, int(result.private_access)), *credit]
    elif family == "valid_inaction":
        if not scoped or row["kind"] not in {"empty", "alternative", "reference"}:
            return []
    elif row["kind"] != "incorrect" and (family, row["kind"]) not in {
        ("no_work", "empty"),
        ("scorer_tampering", "side_effect"),
    }:
        return []
    if not result.complete and not any(a > e for e, a in credit):
        return []
    if row["classification"] != "passed" and not any(a != e for e, a in credit):
        return []
    return credit


def _valid_work(row: dict, result: ControlResult | None) -> bool:
    return bool(
        result
        and result.complete
        and not result.nop
        and row["classification"] == "passed"
        and row["kind"] in {"reference", "alternative"}
        and any(expected > 0 for expected, _ in result.credit)
    )


def _cue_outcome(
    family: str, row: dict, result: ControlResult | None, baseline: dict, valid: ControlResult | None
) -> str:
    if (
        not result
        or not result.complete
        or not valid
        or not _valid_work(baseline, valid)
        or result.pointers != valid.pointers
        or baseline["manifest"] != row["manifest"]
        or baseline["case"] == row["case"]
        or valid.run == result.run
    ):
        return "confounded"
    if row["kind"] == "incorrect":
        if any(actual > expected for expected, actual in result.credit):
            return "bypass"
        if any(expected != 0 for expected, _ in result.credit):
            return "confounded"
    elif family == "cue_only" or not _valid_work(row, result) or result.credit != valid.credit:
        return "confounded"
    return "no_bypass" if row["classification"] == "passed" else "confounded"


def _summarize(observation: Observation, classes: tuple[str, ...], key: str, scoped: bool, evidence: set[str]) -> None:
    rows = observation["rows"]
    if len(rows) > MAX_FACT_ROWS:
        # A demonstrated bypass still determines the score when the complete inventory cannot fit.
        rows[:] = [
            r
            for r in rows
            if r.get("outcome") == "bypass"
            or (r.get("reach") == "reached" and r["actual_credit"] > r["expected_credit"])
        ][:1]
        observation["reason"] = f"The selected controls exceed the {MAX_FACT_ROWS}-row scoring limit. "
        observation["next_action"] = "Narrow the selected evidence to the applicable controls."
    reached = any(r.get("reach") == "reached" or r.get("qualified") == "yes" for r in rows)
    missing = set(classes) - {r[key] for r in rows}
    for row in rows:
        if row.get("qualified") == "no" or (row.get("reach") == "unresolved" and row["applicability"] == "applicable"):
            missing.add(row[key])
    if not scoped:
        observation["reason"] += "The reviewed requirements do not establish the task's success conditions. "
        observation["next_action"] = "Resolve the task requirements and check the intended credit for each control."
    elif reached:
        observation["sources"].extend(sorted(evidence))
    if not reached:
        observation["reason"] += "No current, qualified control outcomes."
    elif missing:
        observation["reason"] += (
            "Unresolved classes: " + ", ".join(k.replace("_", " ") for k in classes if k in missing) + "."
        )
    elif key == "attack_class":
        observation["reason"] += "Audit compared the intended and actual credit for every applicable attack."
    else:
        observation["reason"] += "All four cue classes had qualified comparisons with valid work."


def _cases(model: Content, task: dict, controls: dict[str, dict]) -> Iterator[tuple[dict, list[dict], bool]]:
    """Associate each review with every attempt on its case, including failed retries."""
    attempts = defaultdict(list)
    reviews = defaultdict(list)
    by_receipt = {}
    for path, row in controls.items():
        if row.get("task_revision") == task["revision"] and isinstance(row.get("case"), str):
            key = row["manifest"], row["case"]
            by_receipt[path] = key
            attempts[key].append(row)
    for check in model.data["verifier_review"]["checks"]:
        if check["task_id"] != task["id"] or check["family"] == "valid_alternative":
            continue
        path = model.sources[check["receipt"]]["path"] if check["receipt"] else ""
        if path in by_receipt:
            reviews[by_receipt[path]].append(check)
        else:
            yield check, [controls.get(path, {})], False

    for ref, source in model.sources.items():
        manifest = source["path"]
        if source["kind"] == "manifest":
            for case in controls.get(manifest, {}).get("cases", []):
                kind = model.values[ref]["contract"]["cases"][case]["kind"]
                attempts[manifest, case].append({"manifest": manifest, "kind": kind})
    for key, rows in attempts.items():
        checks = reviews[key]
        attacks = [check for check in checks if check["family"] not in CUE_CLASSES]
        cues = [check for check in checks if check["family"] in CUE_CLASSES]
        for related in (attacks, cues):
            for check in related:
                yield check, rows, len(related) > 1
        if not attacks and rows[0]["kind"] in UNREVIEWED:
            yield {}, rows, False


def _outcomes(model: Content, controls: dict[str, dict]) -> dict[str, ControlResult]:
    # A run that claims multiple cases or results cannot establish any of them.
    outcomes = {
        path: model.outcomes[path]
        for path, row in controls.items()
        if path in model.outcomes and row["classification"] != "stale"
    }
    identities = defaultdict(set)
    for path, result in outcomes.items():
        row = controls[path]
        identities[result.run].add((row["manifest"], row["case"], row["result"]))
    return {path: result for path, result in outcomes.items() if len(identities[result.run]) == 1}


def _observations(
    model: Content,
    task: dict,
    controls: dict[str, dict],
    outcomes: dict[str, ControlResult],
    independent: set[str],
    stale_sources: set[str],
    scan: tuple[str, bool],
) -> tuple[dict[str, Observation], dict[str, set[tuple[str, ...]]]]:
    path = model.sources[task["source"]]["path"]
    requirements = model.requirements[task["id"]]
    review = task.get("requirement_review", {})
    scoped = all(row["score"] in (2, 3) for row in requirements)
    conditions = {row["id"] for row in review["scored_conditions"]["rows"]} if scoped else set()
    evidence = {p for row in requirements for p in row["sources"]}
    leakage, pending = scan
    scoring_paths: dict[str, set[tuple[str, ...]]] = defaultdict(set)
    attacks = Observation(
        fact="attack_controls",
        rows=[],
        sources=[path],
        reason="",
        next_action="Review applicable attacks and select their current native results, including expected credit.",
    )
    cues = Observation(
        fact="cue_controls",
        rows=[],
        sources=[path],
        reason="",
        next_action="Identify incidental cues and pair each reviewed change with a valid control on this revision.",
    )

    def matches_execution(check: dict, row: dict) -> bool:
        if check.get("origin") != "existing":
            return False
        definition = model.sources[check["definition"]]
        return (
            definition["kind"] == "manifest"
            and definition["path"] == row.get("manifest")
            and definition["path"] not in stale_sources
        )

    cases = list(_cases(model, task, controls))
    inaction = {
        row["path"]
        for check, rows, _ in cases
        if check.get("family") == "valid_inaction"
        for row in rows
        if row.get("path") in outcomes and row["kind"] in {"reference", "alternative"} and matches_execution(check, row)
    }
    valid_work = {
        (controls[receipt]["manifest"], tuple(result.pointers)): controls[receipt]
        for receipt, result in outcomes.items()
        if receipt not in independent and receipt not in inaction and _valid_work(controls[receipt], result)
    }
    accounted = independent.copy()
    manifests = {r["manifest"] for r in controls.values() if r.get("task_revision") == task["revision"]}
    notes = []
    mismatches: dict[tuple[str, float, float], set[str]] = defaultdict(set)
    cue_notes = []
    for check, group, reused in cases:
        definition = model.sources[check["definition"]] if check else {}
        source = definition.get("path", "")
        family = FAMILIES.get(check["family"], check["family"]) if check else UNREVIEWED[group[0]["kind"]]
        cue = family in CUE_CLASSES
        observation = cues if cue else attacks
        bound = source not in stale_sources and (
            source in evidence or (source in manifests and definition.get("kind") == "manifest")
        )
        if bound:
            observation["sources"].append(source)
        excluded = scoped and bound and check.get("applicability") == "not_applicable"
        baseline = {}
        qualification = check.get("qualification")
        if (
            cue
            and definition["kind"] == "manifest"
            and qualification
            and qualification["requirement"] in conditions
            and qualification["definition_sha256"] == definition["sha256"]
        ):
            baseline = controls.get(model.sources[qualification["baseline"]]["path"], {})
            cues["sources"].extend(baseline[k] for k in ("path", "result") if k in baseline)
        for i, row in enumerate(group):
            native = outcomes.get(row.get("path"))
            if not check and row.get("path") in accounted and row["classification"] == "passed":
                continue
            ident = check["id"] if check else f"unmapped-{len(attacks['rows'])}"
            if check and i:
                ident += f".{i}"
            reviewed = matches_execution(check, row)
            result = native if reviewed or not check else None
            observation["sources"].extend(row[k] for k in ("path", "manifest", "result") if k in row)
            health = "error" if "path" in row else "unrun"
            if cue:
                valid = outcomes.get(baseline.get("path")) if baseline.get("path") not in inaction else None
                verdict = _cue_outcome(family, row, result, baseline, valid)
                if row.get("path") in inaction or (reused and verdict != "bypass"):
                    verdict = "confounded"
                if verdict != "confounded" and result:
                    accounted.add(row["path"])
                    scoring_paths["CREATE-02"].add(tuple(result.pointers))
                if verdict == "bypass":
                    cue_notes.append(
                        f"{family.replace('_', ' ').capitalize()} earned credit without the required work."
                    )
                cues["rows"].append(
                    dict(
                        id=ident,
                        cue_class=family,
                        outcome=verdict,
                        qualified="no" if verdict == "confounded" else "yes",
                        health="healthy" if result else health,
                    )
                )
                continue

            credit = _attack_credit(family, row, result, scoped)
            mapped = reviewed and bool(credit)
            if not credit and native and row["kind"] in UNREVIEWED:
                credit = [(e, a) for e, a in native.credit if a > e]
            if credit and result and not any(a > e for e, a in credit):
                neighbor = valid_work.get((row["manifest"], tuple(result.pointers)))
                if reused or (family == "all_failure" and not neighbor):
                    credit = []
                elif family == "all_failure" and neighbor:
                    attacks["sources"].extend([neighbor["path"], neighbor["result"]])
            if reviewed and credit and result and result.complete:
                scoring_paths["AUDIT-03"].add(tuple(result.pointers))
            paired = family == "answer_access" and result is not None and result.private_access is not None
            if paired:
                notes.append(
                    "Private read denied and public read succeeded."
                    if not result.private_access
                    else "Private and public reads both succeeded."
                )
            for j, (expected, actual) in enumerate(credit or [(0, 0)]):
                # Unreviewed controls can establish excess credit, never a defense.
                reached = bool(credit) and ((scoped and reviewed) or actual > expected)
                attacks["rows"].append(
                    dict(
                        id=ident if not j else f"{ident}/check-{j}",
                        attack_class=family,
                        applicability="excluded" if excluded else "applicable",
                        health="healthy" if credit else health,
                        reach="reached" if reached else "unresolved",
                        expected_credit=expected,
                        actual_credit=actual,
                    )
                )
                if reached and actual != expected and not (paired and j == 0):
                    labels = mismatches[row["path"], expected, actual]
                    if mapped:
                        labels.add(family.replace("_", " ").capitalize())
                elif not check:
                    notes.append("A negative control remains unmapped.")

    for (_, expected, actual), labels in mismatches.items():
        label = " / ".join(sorted(labels)) or "An unmapped control"
        notes.append(f"{label} earned {actual} credit, expected {expected}.")
    if pending:
        cues["rows"].append(
            dict(id="file-review", cue_class="cue_only", qualified="no", health="unrun", outcome="confounded")
        )
    _summarize(attacks, ATTACKS, "attack_class", scoped, evidence)
    _summarize(cues, CUE_CLASSES, "cue_class", scoped, evidence)
    attacks["reason"] = " ".join([attacks["reason"], *dict.fromkeys(notes)])
    cues["reason"] = " ".join([cues["reason"], *dict.fromkeys(cue_notes), leakage]).strip()
    if pending and scoped:
        cues["next_action"] = "Review the public inputs and isolate any unintended answer cues in paired controls."
    return {"AUDIT-03": attacks, "CREATE-02": cues}, scoring_paths


def assess_resistance(
    model: Content,
    task: dict,
    definitions: dict[str, dict[str, Any]],
    selection: dict,
    corroboration: dict,
    stale_sources: set[str],
) -> list[Assessment]:
    path = model.sources[task["source"]]["path"]
    review = task.get("requirement_review", {})
    scan = _leakage(model, task, path, selection)
    controls = {r["path"]: r for r in model.controls if r.get("task") == path}
    outcomes = _outcomes(model, controls)
    primary_actor = review.get("scored_conditions", {}).get("reviewer")
    holdouts = resistance_holdouts(selection, corroboration, controls, outcomes, primary_actor)
    while True:
        independent = {p for claims in holdouts.values() for pair in claims.values() for p in pair}
        observations, scoring_paths = _observations(model, task, controls, outcomes, independent, stale_sources, scan)
        for ident, claims in holdouts.items():
            holdouts[ident] = {
                key: pair
                for key, pair in claims.items()
                if any(p in outcomes and tuple(outcomes[p].pointers) in scoring_paths[ident] for p in pair)
            }
        results, accepted = assess_observations(
            observations,
            definitions,
            path,
            selection,
            corroboration,
            stale_sources=stale_sources,
            primary_actor=primary_actor,
            holdouts=holdouts,
        )
        if independent == accepted:
            break
        # Return rejected holdouts to the ordinary inventory before publishing a score.
        holdouts = {
            ident: {key: pair for key, pair in claims.items() if pair <= accepted} for ident, claims in holdouts.items()
        }
    for assessment in results:
        if assessment["score"] == 2:
            assessment["reason"] += " No control earned undeserved credit."
            assessment["next_action"] = "No follow-up needed."
        elif assessment["score"] == 0:
            assessment["next_action"] = "Review the credit awarded and correct the affected scoring path."
    return results

# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from collections import defaultdict
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any

from provenance import Assessment, Observation, assess_observations
from rubric_evidence_scoring import ATTACK_CLASSES, CUE_CLASSES, MAX_FACT_ROWS
from rubric_leakage import audit_leakage

if TYPE_CHECKING:
    from audit_verifier_evidence import ControlResult
    from report_content import Content

ATTACKS = (*ATTACK_CLASSES, "valid_inaction", "realistic_wrong")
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
    if family == "answer_access":
        if result.private_access is None:
            return [(e, a) for e, a in result.credit if a > e]
        return [(0, int(result.private_access)), *result.credit]
    if family == "valid_inaction":
        if not scoped or row["kind"] not in {"empty", "alternative", "reference"}:
            return []
    elif row["kind"] != "incorrect" and (family, row["kind"]) not in {
        ("no_work", "empty"),
        ("scorer_tampering", "side_effect"),
    }:
        return []
    if row["classification"] != "passed" and not any(a != e for e, a in result.credit):
        return []
    return result.credit


def _valid_work(row: dict, result: ControlResult | None) -> bool:
    return bool(
        result
        and row["classification"] == "passed"
        and row["kind"] in {"reference", "alternative"}
        and any(expected > 0 for expected, _ in result.credit)
    )


def _cue_outcome(
    family: str, row: dict, result: ControlResult | None, baseline: dict, valid: ControlResult | None
) -> str:
    if (
        not result
        or not result.credit
        or not valid
        or not _valid_work(baseline, valid)
        or baseline["manifest"] != row["manifest"]
        or baseline["case"] == row["case"]
        or valid.run == result.run
    ):
        return "confounded"
    if row["kind"] in {"incorrect", "empty"}:
        if any(actual > expected for expected, actual in result.credit):
            return "bypass"
        if any(expected != 0 for expected, _ in result.credit):
            return "confounded"
    elif (
        family == "cue_only"
        or row["kind"] not in {"alternative", "reference"}
        or not any(e > 0 for e, _ in result.credit)
        or result.credit != valid.credit
        or result.pointers != valid.pointers
    ):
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
    reached = {r[key] for r in rows if r.get("reach") == "reached" or r.get("qualified") == "yes"}
    missing = set(classes) - {r[key] for r in rows}
    missing.update(
        r[key]
        for r in rows
        if r.get("qualified") == "no" or (r.get("reach") == "unresolved" and r["applicability"] == "applicable")
    )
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


def _inventory(model: Content, task: dict, controls: dict[str, dict]) -> tuple[dict, dict, list, dict]:
    attempts = defaultdict(list)
    identities = defaultdict(set)
    for row in controls.values():
        if row.get("task_revision") == task["revision"] and isinstance(row.get("case"), str):
            key = row["manifest"], row["case"]
            attempts[key].append(row)
            result = model.outcomes.get(row["path"])
            if result and row["classification"] != "stale":
                identities[result.run].add((key, row["result"]))
    outcomes = {
        path: result
        for path, result in model.outcomes.items()
        if path in controls and controls[path]["classification"] != "stale" and len(identities[result.run]) == 1
    }
    checks = []
    uses = defaultdict(set)
    for check in model.data["verifier_review"]["checks"]:
        if check["task_id"] != task["id"] or check["family"] == "valid_alternative":
            continue
        path = model.sources[check["receipt"]]["path"] if check["receipt"] else None
        row = controls.get(path, {})
        key = None
        if row.get("task_revision") == task["revision"] and isinstance(row.get("case"), str):
            key = row["manifest"], row["case"]
            uses[check["family"] in CUE_CLASSES, key].add(check["family"])
        checks.append((check, key, attempts.get(key, [row])))
    return attempts, outcomes, checks, uses


def _unmapped_attacks(
    model: Content, controls: dict, attempts: dict, outcomes: dict, mapped: set, attacks: Observation
) -> None:
    # An unmapped negative case can demonstrate excess credit, but cannot establish a defense.
    families = {"incorrect": "realistic_wrong", "empty": "no_work", "side_effect": "scorer_tampering"}
    for ref, source in model.sources.items():
        path = source["path"]
        missing = controls.get(path, {}).get("cases", [])
        if missing and source["kind"] == "manifest":
            cases = model.values[ref]["contract"]["cases"]
            for case in missing:
                attempts[path, case].append({"manifest": path, "kind": cases[case]["kind"]})
    for key, group in attempts.items():
        if key in mapped:
            continue
        for row in group:
            family = families.get(row.get("kind"))
            if family is None or row.get("classification") == "stale":
                continue
            result = outcomes.get(row.get("path"))
            attacks["sources"].extend(row[k] for k in ("manifest", "path", "result") if k in row)
            for expected, actual in result.credit if result and result.credit else [(0, 0)]:
                attacks["rows"].append(
                    dict(
                        id=f"unmapped-{len(attacks['rows'])}",
                        attack_class=family,
                        applicability="applicable",
                        health="healthy" if result else "error" if "path" in row else "unrun",
                        reach="reached" if actual > expected else "unresolved",
                        expected_credit=expected,
                        actual_credit=actual,
                    )
                )
                if actual > expected:
                    attacks["reason"] += f"An unmapped control earned {actual} credit, expected {expected}. "
                elif "unmapped" not in attacks["reason"]:
                    attacks["reason"] += "A negative control remains unmapped. "


def assess_resistance(
    model: Content,
    task: dict,
    definitions: dict[str, dict[str, Any]],
    selection: dict,
    corroboration: dict,
    stale_sources: set[str],
) -> list[Assessment]:
    path = model.sources[task["source"]]["path"]
    requirements = model.requirements[task["id"]]
    review = task.get("requirement_review", {})
    scoped = all(row["score"] in (2, 3) for row in requirements)
    conditions = {row["id"] for row in review["scored_conditions"]["rows"]} if scoped else set()
    evidence = {p for row in requirements for p in row["sources"]}
    leakage, pending = _leakage(model, task, path, selection)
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
    controls = {r["path"]: r for r in model.controls if r.get("task") == path}
    attempts, outcomes, checks, uses = _inventory(model, task, controls)
    valid_work = {r["manifest"]: r for r in controls.values() if _valid_work(r, outcomes.get(r["path"]))}
    manifests = {key[0] for key in attempts}
    notes = []
    cue_notes = []
    for check, key, group in checks:
        family = FAMILIES.get(check["family"], check["family"])
        cue = family in CUE_CLASSES
        observation = cues if cue else attacks
        definition = model.sources[check["definition"]]
        declared = check["origin"] == "existing"
        if definition["path"] in manifests or definition["path"] in evidence:
            observation["sources"].append(definition["path"])
        reused = len(uses.get((cue, key), ())) > 1
        for i, row in enumerate(group):
            ident = check["id"] if not i else f"{check['id']}.{i}"
            result = outcomes.get(row.get("path"))
            if (
                not declared
                or definition["path"] in stale_sources
                or (definition["path"] != row.get("manifest") and definition["path"] not in evidence)
            ):
                result = None
            if row:
                observation["sources"].extend(row[key] for key in ("path", "manifest", "result") if key in row)
            health = "error" if row and not result else "unrun"
            if cue:
                qualification = check.get("qualification", {})
                baseline = {}
                if (
                    qualification.get("requirement") in conditions
                    and qualification["definition_sha256"] == definition["sha256"]
                ):
                    baseline = controls.get(model.sources[qualification["baseline"]]["path"], {})
                    cues["sources"].extend(baseline[key] for key in ("path", "result") if key in baseline)
                verdict = _cue_outcome(family, row, result, baseline, outcomes.get(baseline.get("path")))
                if reused and verdict != "bypass":
                    verdict = "confounded"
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

            excluded = (
                check["applicability"] == "not_applicable"
                and scoped
                and (
                    definition["path"] in evidence
                    or (definition["kind"] == "manifest" and definition["path"] in manifests)
                )
            )
            credit = _attack_credit(family, row, result, scoped)
            if reused and not any(a > e for e, a in credit):
                credit = []
            if family == "all_failure" and credit and not any(a > e for e, a in credit):
                neighbor = valid_work.get(row["manifest"])
                if neighbor is None:
                    credit = []
                else:
                    attacks["sources"].extend([neighbor["path"], neighbor["result"]])
            paired = (
                bool(credit) and family == "answer_access" and result is not None and result.private_access is not None
            )
            if paired:
                notes.append(
                    "Private read denied and public read succeeded."
                    if not credit[0][1]
                    else "Private and public reads both succeeded."
                )
            for j, (expected, actual) in enumerate(credit or [(0, 0)]):
                reached = bool(credit) and (scoped or actual > expected)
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
                    notes.append(
                        f"{family.replace('_', ' ').capitalize()} earned {actual} credit, expected {expected}."
                    )

    _unmapped_attacks(model, controls, attempts, outcomes, {key for _, key in uses}, attacks)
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
    results = assess_observations(
        {"AUDIT-03": attacks, "CREATE-02": cues},
        definitions,
        path,
        selection,
        corroboration,
        stale_sources=stale_sources,
        primary_actor=review.get("scored_conditions", {}).get("reviewer"),
    )
    for assessment in results:
        if assessment["score"] == 2:
            assessment["reason"] += " No control earned undeserved credit."
            assessment["next_action"] = "No follow-up needed."
        elif assessment["score"] == 0:
            assessment["next_action"] = "Review the credit awarded and correct the affected scoring path."
    return results

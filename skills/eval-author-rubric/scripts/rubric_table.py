# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Score a selection with measure.py and write the 23-criterion rubric table.

Usage:
  rubric_table.py --root ROOT --selection SELECTION.json --output NEW_DIRECTORY
  rubric_table.py --root ROOT --verify-existing DIRECTORY

Writes assessment.json, results.md and results.html. Exit 0 when all 23 criteria
have a score, 1 when any is Unassessed, 2 for invalid input or changed evidence.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "eval-author/scripts"))
from conversation_formatting import literal  # noqa: E402
from eval_author_shared.rubric_scores import format_task_contract_score  # noqa: E402
from eval_author_shared.task_evidence import loads  # noqa: E402
from measure import RUBRIC_GUIDANCE, measure  # noqa: E402
from rubric_evidence_scoring import canonical_definitions, definitions_digest, method_definitions  # noqa: E402

SCOPES = {
    "synthetic-scoring-demonstration": "simulated",
    "recorded-evidence-assessment": "recorded",
    None: "none",
}
CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f-\x9f]")
MISSING_EVIDENCE = {
    "task-contract.clear-contract": "Identify the public instruction that settles the unresolved verifier condition.",
    "task-contract.discoverable-requirements": "Identify where the solver can discover the unresolved condition.",
    "task-contract.scoring-authority": "Identify the authoritative source for each unresolved result and clarify any disputed scoring rule.",
}


def format_score(criterion: str, score: int | None) -> str:
    if criterion.startswith("task-contract."):
        return format_task_contract_score(score)
    return "U" if score is None else str(score)


def public_contract_text(items: dict[str, Any]) -> set[str]:
    public = set()
    for ident in ("task-contract.clear-contract", "task-contract.discoverable-requirements"):
        for fact in items[ident].get("fact_results", []):
            for entry in fact["value"] or []:
                if fact["name"] == "contract_requirements" and entry["public_requirement"]:
                    public.add(entry["public_requirement"])
                if (
                    fact["name"] == "scored_conditions"
                    and entry["solver_access"] == "accessible"
                    and entry["mapping"] == "supported"
                    and entry["authority"]
                ):
                    public.add(entry["condition"])
    return public


def condition_summary(name: str, entry: dict[str, Any], public_text: set[str]) -> str:
    if name == "contract_requirements":
        detail = f"{entry['interpretation'].replace('_', ' ')} interpretation, {entry['resolution'].replace('_', ' ')}"
        public, scorer = entry["public_requirement"], entry["scorer_requirement"]
        if public == scorer:
            detail += f", public instruction and verifier both require “{public}”"
        elif public:
            detail += f", public instruction requires “{public}”, verifier enforces a different condition"
        else:
            detail += ", verifier enforces a condition with no recorded public instruction"
    elif name == "scored_conditions":
        detail = f"{entry['mapping']} requirement, solver access {entry['solver_access']}"
        if entry["solver_access"] == "accessible" and entry["mapping"] != "hidden":
            if entry["condition"] in public_text:
                detail += f", checks “{entry['condition']}”"
            if entry["authority"]:
                detail += f", authority “{entry['authority']}”"
    elif name == "scoring_authorities":
        if entry["authoritative"] is None:
            comparison = "no authoritative result"
        elif entry["expected"] == entry["authoritative"]:
            comparison = "expected result matches the source"
        else:
            comparison = "expected result differs from the source"
        detail = f"{comparison}, interpretation {entry['semantics']}"
        if entry["obligation"] in public_text:
            detail += f", obligation “{entry['obligation']}”"
    else:
        outcome = (entry["observed"] or "no recorded outcome").replace("_", " ")
        detail = f"{entry['role'].replace('_', ' ')} control {entry['execution']}, {outcome}"
    return f"{entry['id']} ({detail})"


def reason(row: dict[str, Any], definition: dict[str, Any], paths: dict[str, str], public_text: set[str]) -> str:
    if row["score"] is None:
        parts = [(row.get("remaining_gaps") or ["No evidence selected."])[0]]
    else:
        parts = [definition["scoring"][str(row["score"])]]
    if definition["id"] in MISSING_EVIDENCE:
        for fact in row.get("fact_results", []):
            if not fact["value"]:
                continue
            conditions = ", ".join(condition_summary(fact["name"], entry, public_text) for entry in fact["value"])
            citations = []
            for ref in [fact["source"], *fact["support"]]:
                location = paths.get(ref["artifact_id"], f"artifact {ref['artifact_id']}")
                citations.append(location + ("#" + ref["pointer"] if ref["pointer"] else ""))
            parts.append(f"{conditions}. See {', '.join(citations)}.")
            if row["score"] == 1:
                for entry in fact["value"]:
                    if entry.get("resolution") == "ambiguous":
                        parts.append(
                            f"For {entry['id']}, which interpretation of the public requirement should the verifier use?"
                        )
                    elif entry.get("mapping") in ("disputed", "unmapped"):
                        parts.append(f"Where can the solver find the requirement checked by {entry['id']}?")
                    elif entry.get("semantics") == "disputed":
                        parts.append(f"Which scoring rule should apply to {entry['id']}?")
        if row["score"] is None and len(parts) > 1:
            parts.append(MISSING_EVIDENCE[definition["id"]])
    return " ".join(parts)


def rows(report: dict[str, Any], definitions: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    definitions = canonical_definitions() if definitions is None else definitions
    if set(report["items"]) != set(canonical_definitions()) | set(method_definitions()):
        raise ValueError("report does not cover the 23 rubric criteria and METHOD-J1")
    paths = {record["id"]: record["path"] for record in report["measurements"]["identity"]["records"]}
    public_text = public_contract_text(report["items"])
    return [
        {
            "id": ident,
            "title": definition["title"],
            "level": report["items"][ident]["level"],
            "score": report["items"][ident]["score"],
            "strength": report["items"][ident]["evidence_strength"],
            "evidence": SCOPES[report["items"][ident]["assessment_scope"]],
            "reason": CONTROL_CHARACTERS.sub(" ", reason(report["items"][ident], definition, paths, public_text)),
        }
        for ident, definition in definitions.items()
    ]


def render(report: dict[str, Any], title: str) -> str:
    table = rows(report)
    scored = [row["score"] for row in table if row["score"] is not None]
    lines = [
        f"# Rubric assessment: {CONTROL_CHARACTERS.sub(' ', title)}",
        "",
        f"Total {sum(scored)}/{3 * len(table)}. Scored {len(scored)} of {len(table)} criteria; "
        f"{len(table) - len(scored)} Unassessed.",
        "",
        "| Criterion | Title | Level | Score | Strength | Evidence | Reason |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in table:
        lines.append(line(row))
    lines += [
        "",
        "## Method qualification",
        "",
        "METHOD-J1 scores the corroboration behind the 3s above. It is not part of the total.",
        "",
        "| Criterion | Title | Level | Score | Strength | Evidence | Reason |",
        "|---|---|---|---|---|---|---|",
        *(line(row) for row in rows(report, method_definitions())),
    ]
    return "\n".join(lines) + "\n"


def line(row: dict[str, Any]) -> str:
    score = format_score(row["id"], row["score"])
    detail = row["reason"]
    if row["id"].startswith("task-contract."):
        detail = literal(detail, "reason", table=True)
    cells = [row["id"], row["title"], row["level"], score, row["strength"] or "", row["evidence"], detail]
    return "| " + " | ".join(str(cell).replace("|", "\\|") for cell in cells) + " |"


def render_html(report: dict[str, Any], title: str) -> str:
    title = CONTROL_CHARACTERS.sub(" ", title)
    body = "".join(
        "<tr>"
        + "".join(
            f"<td>{html.escape(str(value))}</td>"
            for value in (
                row["id"],
                row["title"],
                row["level"],
                format_score(row["id"], row["score"]),
                row["strength"] or "",
                row["evidence"],
                row["reason"],
            )
        )
        + "</tr>"
        for row in rows(report) + rows(report, method_definitions())
    )
    style = (
        ":root{color-scheme:light dark}body{font:14px system-ui,sans-serif;margin:24px}"
        "table{border-collapse:collapse;width:100%}td,th{border:1px solid #8884;padding:6px;text-align:left;"
        "vertical-align:top}"
    )
    return (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{html.escape(title)}</title>'
        f"<style>{style}</style></head><body><h1>Rubric assessment: {html.escape(title)}</h1><table><thead><tr>"
        "<th>Criterion</th><th>Title</th><th>Level</th><th>Score</th><th>Strength</th><th>Evidence</th>"
        f"<th>Reason</th></tr></thead><tbody>{body}</tbody></table></body></html>\n"
    )


def encoded(value: object) -> str:
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def assess(root: Path, selection: dict[str, Any]) -> dict[str, Any]:
    report = measure(root, selection)
    return {
        "schema": "rubric-table-v2",
        "definitions_sha256": definitions_digest(guidance=RUBRIC_GUIDANCE),
        "selection": selection,
        "report": report,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--selection", type=Path)
    mode.add_argument("--verify-existing", type=Path)
    parser.add_argument("--output", type=Path, help="New directory for the table.")
    parser.add_argument("--title", default="Selected task")
    args = parser.parse_args(argv)
    root = args.root.absolute()
    try:
        if args.verify_existing:
            saved = loads((args.verify_existing / "assessment.json").read_bytes())
            current = assess(root, saved["selection"])
            markdown = render(current["report"], saved["title"])
            if (
                encoded({**current, "title": saved["title"]}) != encoded(saved)
                or (args.verify_existing / "results.md").read_text() != markdown
                or (args.verify_existing / "results.html").read_text() != render_html(current["report"], saved["title"])
            ):
                raise ValueError("retained table disagrees with current evidence")
            report = current["report"]
        else:
            current = assess(root, loads(args.selection.read_bytes()))
            report = current["report"]
            markdown = render(report, args.title)
            if args.output:
                args.output.mkdir()
                (args.output / "assessment.json").write_text(encoded({**current, "title": args.title}) + "\n")
                (args.output / "results.md").write_text(markdown)
                (args.output / "results.html").write_text(render_html(report, args.title))
    except (OSError, ValueError, TypeError, KeyError):
        print("Assessment could not complete. Check the selection and its evidence.", file=sys.stderr)
        return 2
    print(markdown, end="")
    return 0 if all(report["items"][ident]["score"] is not None for ident in canonical_definitions()) else 1


if __name__ == "__main__":
    raise SystemExit(main())

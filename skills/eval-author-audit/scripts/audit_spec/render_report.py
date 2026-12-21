# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import posixpath
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote, unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import history  # noqa: E402
import report_content as content  # noqa: E402
import report_layout as layout  # noqa: E402

sys.path.insert(0, str(content.core_scripts()))
from eval_author_shared.audit_priorities import AUDIT_PRIORITY_RANK  # noqa: E402

# The core skill's suite report owns the report locations and publishes the audit in report.html.
suite_report = content.suite_report_module()

VERSION = 1
OUTPUT = suite_report.AUDIT_MARKDOWN
LEGACY_OUTPUT = suite_report.LEGACY_AUDIT_MARKDOWN
HEADER = suite_report.AUDIT_HEADER


def literal(value: str) -> str:
    return re.sub(r"([\\`*_{}\[\]()#!|~<>&])", r"\\\1", value)


def cell(value: str) -> str:
    return " ".join(literal(value).splitlines())


def md_link(label: str, target: str) -> str:
    """Every report link: escaped label and a percent-encoded target, never a title."""
    return f"[{literal(label)}]({target})"


def path_target(path: str) -> str:
    return quote(posixpath.relpath(path, posixpath.dirname(OUTPUT)), safe="/.")


def anchor_target(heading: str) -> str:
    return "#" + suite_report.heading_slug(heading)


def task_identifier(model: content.Content, identifier: str) -> str:
    task = model.tasks[identifier]
    name = model.source(task["source"]).name
    if name == identifier or name.startswith(identifier + "-"):
        return name
    return identifier if identifier.endswith("-" + name) else identifier + "-" + name


TASK_ENTRY_FILES = ("README.md", "instruction.md", "task.toml")


def task_link(model: content.Content, identifier: str) -> str:
    task = model.tasks[identifier]
    path = model.sources[task["source"]]["path"]
    entry = next((name for name in TASK_ENTRY_FILES if (model.source(task["source"]) / name).is_file()), None)
    return md_link(task_identifier(model, identifier), path_target(posixpath.join(path, entry) if entry else path))


def task_aliases(model: content.Content) -> dict[str, str]:
    return {name: identifier for identifier in model.tasks for name in (identifier, task_identifier(model, identifier))}


def plain_task_references(model: content.Content, value: str) -> str:
    identifiers = task_aliases(model)
    if not identifiers:
        return value
    names = "|".join(re.escape(name) for name in sorted(identifiers, key=len, reverse=True))
    pattern = r"\\?\[(" + names + r')\\?\]\\?\((?:\\.|[^()\n"\\]|"(?:\\.|[^"\\])*")*\)'
    return re.sub(pattern, lambda match: match[1], value)


def task_mentions(model: content.Content, value: str):
    identifiers = task_aliases(model)
    if not identifiers:
        return
    pattern = (
        r"(?<![\w./:-])("
        + "|".join(re.escape(name) for name in sorted(identifiers, key=len, reverse=True))
        + r")(?![\w/-])"
    )
    for match in re.finditer(pattern, value):
        yield match, identifiers[match[0]]


FINDING_ID = content.FINDING_REFERENCE
GAP = "coverage-gaps"
PRIORITY_LABELS = {rank: layout.PRIORITIES[priority] for priority, rank in AUDIT_PRIORITY_RANK.items()}


def is_advisory(row: dict) -> bool:
    return row["category"] == "verifier_cheating" and row["status"] != "unproven"


def has_coverage_gaps(model: content.Content) -> bool:
    """A coverage-gaps finding exists only when an item lacks demonstrated coverage or a mapped task."""
    if "_has_gaps" not in model.__dict__:
        covered, measured, _ = measurements(model)
        items = model.spec["items"]
        mapped = {row["item"] for row in model.data["task_mappings"] if row["tasks"]}
        model.__dict__["_has_gaps"] = (
            any(row["category"] == "missing_task" for row in model.data["findings"])
            or any(item["name"] not in mapped for item in items)
            or any(item["name"] not in covered for item in items if item["kind"] in measured)
        )
    return model.__dict__["_has_gaps"]


def finding_rank(model: content.Content, identifier: str) -> int:
    identifiers = (
        {row["id"] for row in model.data["findings"] if row["category"] == "missing_task"}
        if identifier == GAP
        else {identifier}
    )
    return min(
        (
            AUDIT_PRIORITY_RANK[row["priority"]]
            for row in model.data["recommendations"]
            if row["finding_id"] in identifiers
        ),
        default=len(AUDIT_PRIORITY_RANK),
    )


def finding_row(model: content.Content, identifier: str) -> dict | None:
    return next((row for row in model.data["findings"] if row["id"] == identifier), None)


def relabel(model: content.Content, value: str) -> str:
    def caption(match: re.Match[str]) -> str:
        row = finding_row(model, match[1])
        return finding_title(model, row) if row is not None else match[0]

    return FINDING_ID.sub(caption, value)


def display_text(model: content.Content, value: str) -> str:
    value = plain_task_references(model, relabel(model, value))
    parts, start = [], 0
    for match, identifier in task_mentions(model, value):
        parts.extend([value[start : match.start()], task_identifier(model, identifier)])
        start = match.end()
    return "".join([*parts, value[start:]])


def prose(model: content.Content, value: str) -> str:
    value = plain_task_references(model, relabel(model, value))
    parts, start = [], 0
    for match, identifier in task_mentions(model, value):
        parts.extend([literal(value[start : match.start()]), task_link(model, identifier)])
        start = match.end()
    return " ".join("".join([*parts, literal(value[start:])]).splitlines())


def superseded_controls(model: content.Content, row: dict, task_id: str | None = None) -> tuple[set[str], bool]:
    if row["basis"] != "executed_control" or row["category"] not in layout.VERIFIER_CATEGORIES:
        return set(), False
    controls = content.finding_controls(model, row)
    if task_id is not None:
        task_path = model.sources[model.tasks[task_id]["source"]]["path"]
        controls = [control for control in controls if control.get("task") == task_path]
    superseded = [control for control in controls if control.get("provenance_excluded")]
    if not superseded:
        return set(), False
    qualifying = {
        "verifier_cheating": {"failed_control"},
        "false_rejection": {"false_rejection"},
    }.get(row["category"], {"passed", "failed_control", "false_rejection"})
    current = [control for control in controls if control["classification"] in qualifying]
    current_results = {control.get("result") for control in current}
    receipts = {control["path"] for control in superseded}
    results = {control["result"] for control in superseded if control.get("result")}
    return receipts | (results - current_results), not current


def advisory_status(model: content.Content, row: dict) -> str:
    if row["status"] == "resolved":
        return " (resolved)"
    if superseded_controls(model, row)[1] or any(
        ref["revision"] != model.tasks[ref["task_id"]]["revision"] for ref in row["tasks"]
    ):
        return " (historical, unresolved)"
    return ""


def finding_anchor(identifier: str) -> str:
    return f'<a name="{suite_report.audit_finding_anchor_id(identifier)}"></a>'


def finding_heading_text(model: content.Content, identifier: str, title: str) -> str:
    title = literal(title)
    priority = PRIORITY_LABELS.get(finding_rank(model, identifier))
    return f"{title} ({priority})" if priority else title


def finding_title(model: content.Content, row: dict) -> str:
    value = plain_task_references(model, row["title"])
    parts, start = [], 0
    for match, _ in task_mentions(model, value):
        parts.append(value[start : match.start()])
        start = match.end()
    title = " ".join("".join([*parts, value[start:]]).split()).strip(" ,:&/-")
    title = re.sub(r"^(?:and|or)\s+", "", title, flags=re.I)
    title = title or layout.FINDING_CATEGORIES[row["category"]]
    return title[0].upper() + title[1:]


def task_list(model: content.Content, identifiers: list[str]) -> str:
    names = [task_link(model, identifier) for identifier in dict.fromkeys(identifiers)]
    return ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else "".join(names)


def finding_explanation(model: content.Content, row: dict) -> str:
    value = plain_task_references(model, row["explanation"])
    named = {identifier for _, identifier in task_mentions(model, value)}
    unnamed = [ref["task_id"] for ref in row["tasks"] if ref["task_id"] not in named]
    prefix = task_list(model, unnamed) + ": " if unnamed else ""
    return prefix + prose(model, value)


def reference(model: content.Content, identifier: str) -> str:
    if identifier in model.tasks:
        return task_link(model, identifier)
    row = finding_row(model, identifier)
    if row is None:
        raise ValueError(f"No report anchor for {identifier!r}")
    title = finding_title(model, row)
    return md_link(title, "#" + suite_report.audit_finding_anchor_id(identifier))


def link(model: content.Content, identifier: str, label: str | None = None) -> str:
    source = model.sources[identifier]
    if label is None and source["kind"] == "task":
        task_id = next((row["id"] for row in model.data["tasks"] if row["source"] == identifier), None)
        if task_id is not None:
            return task_link(model, task_id)
    return md_link(label or posixpath.basename(source["path"].rstrip("/")), path_target(source["path"]))


def common_dir(paths: list[str]) -> str:
    return posixpath.commonpath([posixpath.dirname(path.rstrip("/")) or "." for path in paths]) or "."


def run_roots(model: content.Content) -> str:
    """Selected runs: run records plus bound measured traces, one entry per run ID."""
    paths = {row["id"]: model.sources[row["source"]]["path"].rstrip("/") for row in model.data["runs"]}
    for entry in measurements(model)[2]:
        trace = content.trace_path(model, entry).relative_to(model.repo).as_posix()
        paths.setdefault(entry["subject"]["run_id"], trace)
    return run_roots_text(list(paths.values()))


def run_roots_text(paths: list[str]) -> str:
    """Where the selected runs live: their deepest shared directory, split by top-level tree when that is too broad."""
    if not paths:
        return layout.COPY["no_runs"]
    report_dir = posixpath.dirname(OUTPUT)
    root = common_dir(paths)
    if root in {".", ""} or report_dir == root or report_dir.startswith(root + "/"):
        groups: dict[str, list[str]] = {}
        for path in paths:
            relative = posixpath.relpath(path, root).split("/")
            groups.setdefault(relative[0] if len(relative) > 1 else "", []).append(path)
        roots = [(common_dir(group), len(group)) for _, group in sorted(groups.items())]
    else:
        roots = [(root, len(paths))]
    word = layout.COPY["run_word"]
    parts = [
        f"{count} in " + md_link(path + "/", path_target(path))
        if len(roots) > 1
        else md_link(path + "/", path_target(path))
        for path, count in roots
    ]
    total = len(paths)
    return (
        f"{total} selected {word if total == 1 else word + 's'}"
        + (": " if len(roots) > 1 else " in ")
        + ", ".join(parts)
    )


SCOPE_SOURCES = {"audit", "ethos"}


def evidence(model: content.Content, references: list[str]) -> str:
    """Cite each source once; files sharing a name are cited once, linked to the first."""
    labels: dict[str, str] = {}
    for identifier in dict.fromkeys(references):
        source = model.sources[identifier]
        key = posixpath.basename(source["path"].rstrip("/")) if source["kind"] != "task" else identifier
        labels.setdefault(key, link(model, identifier))
    return ", ".join(labels.values())


def intended_check(model: content.Content, item: dict) -> str:
    parts = []
    for key, label in layout.INTENDED_FIELDS:
        value = item.get(key)
        if value:
            parts.append(label + ": " + prose(model, ", ".join(value) if isinstance(value, list) else value))
    for evidence_item in item["evidence_required"]:
        description = "Required evidence: " + prose(model, evidence_item["description"])
        if evidence_item["kind"] == "tool_call":
            description += " Tool: " + literal(evidence_item["tool"])
        parts.append(description)
    return " ".join(part if part.endswith((".", "!", "?")) else part + "." for part in parts)


def table(kind: str, rows: list[list[str]]) -> list[str]:
    headings = layout.TABLES[kind]
    return [
        "| " + " | ".join(headings) + " |",
        "| " + " | ".join("---" for _ in headings) + " |",
        *("| " + " | ".join(row) + " |" for row in rows),
        "",
    ]


def measurements(model: content.Content) -> tuple[set[str], set[str], list[dict]]:
    inputs = content.agent_measurement_inputs(model)
    covered = {name for row in inputs for name in row["covered"]}
    return covered, {row["item_kind"] for row in inputs}, inputs


def coverage_summary(model: content.Content) -> str:
    """The coverage measurement state; the definition follows in its own paragraph."""
    _, measured, _ = measurements(model)
    declared = {row["kind"] for row in model.spec["items"]}
    labels = {kind: title.lower() for kind, title in layout.KINDS}

    def names(kinds):
        values = [labels[kind] for kind, _ in layout.KINDS if kind in kinds]
        return ", ".join(values[:-1]) + " and " + values[-1] if len(values) > 1 else "".join(values)

    assessed = declared & measured
    remaining = declared - measured
    if not declared:
        key = "summary_coverage_empty"
    elif not assessed:
        key = "summary_coverage_unmeasured"
    elif remaining:
        key = "summary_coverage_partial"
    else:
        key = "summary_coverage_measured"
    return layout.COPY[key].format(measured=names(assessed), unmeasured=names(remaining))


def capability_coverage(model: content.Content, covered: set[str], measured: set[str]) -> tuple[int, int, str, bool]:
    """Covered count, total, ratio, and basis: demonstrated in runs once measured, otherwise mapped to a task."""
    capabilities = [row["name"] for row in model.spec["items"] if row["kind"] == "capability"]
    demonstrated = "capability" in measured
    hits = covered if demonstrated else {row["item"] for row in model.data["task_mappings"] if row["tasks"]}
    count = sum(name in hits for name in capabilities)
    ratio = f"{count / len(capabilities):.0%}" if capabilities else layout.COPY["no_items"]
    return count, len(capabilities), ratio, demonstrated


def capability_ratio(model: content.Content, covered: set[str], measured: set[str]) -> str | None:
    count, total, ratio, demonstrated = capability_coverage(model, covered, measured)
    if not total:
        return None
    key = "summary_ratio_measured" if demonstrated else "summary_ratio_mapped"
    return layout.COPY[key].format(covered=count, count=total, ratio=ratio)


def signed(value: int) -> str:
    return f"{value:+d}"


def relative(value: float | None) -> str:
    return "" if value is None else f" ({value:+.1%})"


def history_lines(model: content.Content, covered: set[str], measured: set[str], inputs: list[dict]) -> list[str]:
    """Compare capability coverage with the previous reviewed audit of the same agent."""
    mapped = {row["item"] for row in model.data["task_mappings"] if row["tasks"]}
    now = history.summarize(model.spec["items"], covered, measured, mapped)["capability"]
    # Snapshots of this same reviewed content describe this audit, not a baseline.
    earlier = history.previous(history.load(model.repo), model.spec["agent"], model.digest)
    if earlier is None:
        # The one Evaluation coverage table keeps its Current, Previous, and Change columns even for a first audit.
        count_covered, count, ratio, demonstrated = capability_coverage(model, covered, measured)
        previous, change = layout.COPY["no_baseline_previous"], layout.COPY["no_baseline_change"]
        first = [
            ["Capabilities", str(count)],
            ["Capabilities covered", str(count_covered)],
            ["Coverage ratio", ratio],
            ["Coverage basis", layout.COPY["basis_demonstrated" if demonstrated else "basis_mapped"]],
        ]
        return [layout.COPY["no_baseline"], "", *table("history", [[*row, previous, change] for row in first])]
    then = earlier["kinds"]["capability"]
    result = history.compare(now, then)
    status = result["status"]
    total, was_total = len(now["items"]), len(then["items"])
    none = layout.COPY["no_items"]
    now_ratio, was_ratio = history.ratio(now["covered"], total), history.ratio(then["covered"], was_total)

    def percent(value: float | None) -> str:
        return none if value is None else f"{value:.0%}"

    if status == "method":
        changes = [layout.COPY["not_comparable_method"]] * 4
    elif status == "scope":
        changes = [
            signed(result["total_change"]) + relative(result["total_relative"]),
            *[layout.COPY["not_compared_scope"]] * 3,
        ]
    else:
        points = result["points"]
        changes = [
            "No change",
            signed(result["covered_change"]) + relative(result["covered_relative"]),
            none if points is None else f"{points:+.1f} percentage points",
            "No change",
        ]
    basis = {"demonstrated": "basis_demonstrated", "mapped": "basis_mapped"}
    rows = [
        ["Capabilities", str(total), str(was_total), changes[0]],
        ["Capabilities covered", str(now["covered"]), str(then["covered"]), changes[1]],
        ["Coverage ratio", percent(now_ratio), percent(was_ratio), changes[2]],
        ["Coverage basis", layout.COPY[basis[now["basis"]]], layout.COPY[basis[then["basis"]]], changes[3]],
    ]
    lines = [
        layout.COPY["compared_with" if earlier["commit"] else "compared_with_undated_commit"].format(
            date=earlier["recorded_at"][:10], commit=(earlier["commit"] or "")[:7]
        ),
        "",
        *table("history", rows),
    ]
    if status == "scope":
        names = [
            f"{label} {', '.join(literal(name) for name in result[key])}."
            for key, label in (("added", "Added:"), ("removed", "Removed:"))
            if result[key]
        ]
        lines += [layout.COPY["scope_changed"].format(changes=" ".join(names)), ""]
    runs = sorted({row["subject"]["run_id"] for row in inputs})
    if status != "method" and earlier["runs"] != runs:
        lines += [layout.COPY["runs_changed"].format(before=len(earlier["runs"]), after=len(runs)), ""]
    return lines


def verifier_summary(model: content.Content) -> str:
    findings = [row for row in model.data["findings"] if row["category"] in layout.VERIFIER_CATEGORIES]
    current = [row for row in findings if not superseded_controls(model, row)[1]]
    if any(row["category"] == "verifier_cheating" and row["status"] == "confirmed" for row in current):
        return layout.COPY["summary_cheating"]
    if any(row["status"] == "confirmed" for row in current):
        return layout.COPY["summary_verifier_issues"]
    if any(row["status"] == "unproven" for row in current):
        return layout.COPY["summary_verifier_unproven"]
    if current:
        return layout.COPY["summary_verifier_resolved"]
    if findings:
        return layout.COPY["summary_verifier_historical"]
    if any(
        row["classification"] in {"failed_control", "false_rejection"}
        or row.get("historical_classification") in {"failed_control", "false_rejection"}
        for row in model.controls
    ):
        return layout.COPY["summary_verifier_issues"]
    if model.tasks and model.data["verifier_review"]["checks"]:
        return layout.COPY["summary_no_tampering"]
    return layout.COPY["not_assessed"]


def finding_paragraph(model: content.Content, row: dict) -> str:
    basis = "code inspection" if row["basis"] == "inspection" else "executed controls"
    named = {model.tasks[ref["task_id"]]["source"] for ref in row["tasks"]}
    cited = [
        identifier
        for identifier in dict.fromkeys(row["evidence"])
        if identifier not in named and model.sources[identifier]["kind"] not in SCOPE_SOURCES
    ]
    superseded, historical_only = superseded_controls(model, row)
    earlier = [identifier for identifier in cited if model.sources[identifier]["path"] in superseded]
    history = (
        layout.COPY["historical_verifier_evidence"].format(
            evidence=", ".join(link(model, identifier) for identifier in earlier)
        )
        if earlier
        else ""
    )
    explanation = finding_explanation(model, row)
    if historical_only and row["status"] != "resolved":
        return explanation + " " + history
    cited = [identifier for identifier in cited if identifier not in earlier]
    own_task_cited = any(identifier in named for identifier in row["evidence"])
    sentences = layout.FINDING_SENTENCES if cited or own_task_cited else layout.FINDING_SENTENCES_UNCITED
    citation = sentences[row["status"]].format(
        basis=basis,
        basis_subject=basis.capitalize(),
        category=layout.FINDING_CATEGORIES[row["category"]],
        evidence=evidence(model, cited) if cited else layout.COPY["task_files"],
    )
    return " ".join(filter(None, (explanation, citation, history)))


def detail_parts(model: content.Content, row: dict) -> list[str]:
    """Table-cell sentences for a proposal the user selected: its details, and the Verifier section links that exist."""
    details = row.get("details")
    if not details:
        return []
    parts = [
        "**Verification:** " + prose(model, details["verification"]),
        "**Breadth:** " + prose(model, details["breadth"]),
        "**Next step:** " + layout.NEXT_STEPS[details["next_step"]],
    ]
    finding = next(item for item in model.data["findings"] if item["id"] == row["finding_id"])
    links = []
    for task_id in dict.fromkeys(ref["task_id"] for ref in finding["tasks"]):
        task = model.tasks[task_id]
        readme = model.source(task["source"]) / "README.md"
        if readme.is_file() and re.search(r"^#{1,6}\s+Verifier\b", readme.read_text(errors="replace"), re.M):
            target = path_target(posixpath.join(model.sources[task["source"]]["path"], "README.md")) + "#verifier"
            links.append(md_link(task_identifier(model, task_id) + " Verifier section", target))
    if links:
        parts.append("**Verifier controls:** " + ", ".join(links))
    return [part if part.endswith((".", "!", "?")) else part + "." for part in parts]


def follow_through_parts(model: content.Content, row: dict) -> list[str]:
    follow = row.get("follow_through")
    if not follow:
        return []
    parts = ["**Follow-through: " + layout.FOLLOW_THROUGH[follow["status"]] + ".** " + prose(model, follow["summary"])]
    if follow["evidence"]:
        parts.append("**Follow-through evidence:** " + evidence(model, follow["evidence"]))
    return parts


def action_text(model: content.Content, row: dict) -> str:
    """The action, the revised task's link, which the proposal text cannot repeat, and the proposal."""
    text = layout.ACTIONS[row["action"]]
    if row["action"] == "revise_task":
        finding = next(item for item in model.data["findings"] if item["id"] == row["finding_id"])
        task_ids = list(dict.fromkeys(ref["task_id"] for ref in finding["tasks"]))
        if task_ids:
            text += " (" + ", ".join(task_link(model, task_id) for task_id in task_ids) + ")"
    text += "."
    return text + (" " + prose(model, row["proposed_task"]) if row["proposed_task"] is not None else "")


def involved_items(model: content.Content, row: dict) -> str:
    kinds = {item["name"]: item["kind"] for item in model.spec["items"]}
    names = [f"{literal(name)} ({layout.KIND_NAMES[kinds[name]]})" for name in row["items"]]
    return ", ".join(names) if names else layout.COPY["no_involved_items"]


def proposed_tasks(model: content.Content, finding_ids: set[str]) -> list[str]:
    lines = []
    for row in model.data["recommendations"]:
        if row["finding_id"] in finding_ids and row["proposed_task"] is not None:
            lines.extend([layout.COPY["proposed_task"] + " " + prose(model, row["proposed_task"]), ""])
    return lines


def _finding(model: content.Content, row: dict, level: int = 3) -> list[str]:
    advisory = is_advisory(row)
    title = finding_heading_text(model, row["id"], finding_title(model, row))
    if advisory:
        title += advisory_status(model, row)
    lines = ["#" * level + " " + finding_anchor(row["id"]) + title, "", finding_paragraph(model, row), ""]
    if advisory:
        consequence = (
            row["advisory"]
            if row["advisory"] is not None
            else layout.COPY["resolved_advisory"]
            if row["status"] == "resolved"
            else layout.COPY["unresolved_advisory"]
        )
        lines.extend([prose(model, consequence), ""])
    return lines + proposed_tasks(model, {row["id"]})


def count_phrase(counts: list[tuple[int, int, str]]) -> str:
    values = [f"{missing} of {total} {label}" for missing, total, label in counts]
    return ", ".join(values[:-1]) + " and " + values[-1] if len(values) > 1 else "".join(values)


def coverage_gap_finding(model: content.Content, covered: set[str], measured: set[str]) -> list[str]:
    items = model.spec["items"]
    mapped = {row["item"] for row in model.data["task_mappings"] if row["tasks"]}
    labels = {kind: title.lower() for kind, title in layout.KINDS}
    declared = [kind for kind, _ in layout.KINDS if any(item["kind"] == kind for item in items)]

    def counts(kinds, missing):
        rows = []
        for kind in kinds:
            kind_items = [item for item in items if item["kind"] == kind]
            rows.append((sum(missing(item) for item in kind_items), len(kind_items), labels[kind]))
        return rows

    sentences = []
    if not declared:
        sentences.append(layout.COPY["summary_coverage_empty"])
    else:
        assessed = [kind for kind in declared if kind in measured]
        if assessed:
            phrase = count_phrase(counts(assessed, lambda item: item["name"] not in covered))
            sentences.append(layout.COPY["gap_undemonstrated"].format(counts=phrase[0].upper() + phrase[1:]))
        unmapped = counts(declared, lambda item: item["name"] not in mapped)
        if any(missing for missing, _, _ in unmapped):
            phrase = count_phrase(unmapped)
            sentences.append(layout.COPY["gap_unmapped"].format(counts=phrase[0].upper() + phrase[1:]))
        else:
            sentences.append(layout.COPY["gap_all_mapped"])
        sentences.append(
            layout.COPY["gap_reference"].format(
                coverage_report=md_link(layout.SECTIONS[5][1], anchor_target(layout.SECTIONS[5][1]))
            )
        )
    gaps = [row for row in model.data["findings"] if row["category"] == "missing_task"]
    title = finding_heading_text(model, GAP, layout.COPY["coverage_gap_title"])
    lines = ["### " + finding_anchor(GAP) + title, "", " ".join(sentences), ""]
    for row in sorted(gaps, key=lambda row: finding_rank(model, row["id"])):
        title = finding_heading_text(model, row["id"], finding_title(model, row).rstrip("."))
        lead = "**" + title + ".** "
        lines.append("- " + finding_anchor(row["id"]) + lead + finding_explanation(model, row))
        lines.extend("  - " + line for line in proposed_tasks(model, {row["id"]}) if line)
    return lines + ([""] if gaps else [])


def build(model: content.Content) -> tuple[str, dict[int, str]]:
    data = model.data
    identity = data["identity"]
    covered, measured, inputs = measurements(model)
    items = model.spec["items"]
    mappings = {row["item"]: row for row in data["task_mappings"]}
    task_for_run = {row["id"]: row["task_id"] for row in data["runs"]}
    declared_kinds = {row["kind"] for row in items}

    def jump(identifier: str) -> str:
        return reference(model, identifier)

    lines: list[str] = []
    owners: dict[int, str] = {}

    def add(parts: list[str], field: str):
        for part in parts:
            owners[len(lines)] = field
            lines.append(part)

    def section(index: int, field: str):
        level, title = layout.SECTIONS[index]
        add(["#" * level + " " + title, ""], field)

    add(
        [
            f"# Audit coverage report: {literal(model.spec['agent'])}",
            "",
            f"- **Date:** {identity['date']}",
            "- **Prepared by:** " + md_link("Eval Author", layout.EVAL_AUTHOR_URL),
            f"- **Repository:** {cell(identity['repository'])}",
            *(
                [
                    f"- **Audited commit:** {identity['commit']}"
                    + (" (dirty working tree)" if identity.get("dirty") else "")
                ]
                if "commit" in identity
                else []
            ),
            "- **Suite reports:** "
            + ", ".join(
                md_link(label, path_target(path) + fragment)
                for label, path, fragment in (
                    ("HTML report", suite_report.REPORT_HTML, "#audit"),
                    ("Tasks", suite_report.TASKS_MARKDOWN, ""),
                    ("Runs", suite_report.RUNS_MARKDOWN, ""),
                    ("Suite README", suite_report.SUITE_README, ""),
                )
            ),
            "",
        ],
        "identity",
    )
    section(0, "summary")
    cheats = [row for row in data["findings"] if is_advisory(row)]
    key_findings = [row for row in data["findings"] if not is_advisory(row) and row["category"] != "missing_task"]
    gaps_present = has_coverage_gaps(model)
    finding_count = len(key_findings) + (1 if gaps_present else 0)
    task_proposals = [row for row in data["recommendations"] if row["proposed_task"] is not None]
    counts = layout.SUMMARY_COUNTS.format(
        advisories=len(cheats),
        advisory_word="advisory" if len(cheats) == 1 else "advisories",
        findings=finding_count,
        finding_word="finding" if finding_count == 1 else "findings",
        tasks=len(task_proposals),
        task_word="task" if len(task_proposals) == 1 else "tasks",
    )
    found, limits = data["summary"]
    ratio = capability_ratio(model, covered, measured)
    add([" ".join(filter(None, [counts, ratio, verifier_summary(model), prose(model, found)])), ""], "summary[0]")
    add([coverage_summary(model) + " " + prose(model, limits), ""], "summary[1]")
    section(1, "inputs.measurement")
    add(history_lines(model, covered, measured, inputs), "inputs.measurement")
    if cheats:
        add(["### " + layout.SUBHEADINGS["advisory"], ""], "findings")
        for row in sorted(cheats, key=lambda row: finding_rank(model, row["id"])):
            add(_finding(model, row, level=4), f"findings[{data['findings'].index(row)}]")
    section(2, "findings")
    finding_ids = ([GAP] if gaps_present else []) + [row["id"] for row in key_findings]
    if not finding_ids:
        add([layout.COPY["no_findings"], ""], "findings")
    for identifier in sorted(finding_ids, key=lambda identifier: finding_rank(model, identifier)):
        if identifier == GAP:
            add(coverage_gap_finding(model, covered, measured), "findings")
        else:
            row = next(row for row in key_findings if row["id"] == identifier)
            add(_finding(model, row), f"findings[{data['findings'].index(row)}]")
    section(3, "recommendations")
    if not data["recommendations"]:
        add([layout.COPY["no_recommendations"], ""], "recommendations")
    else:
        add(
            [layout.COPY["recommended_with_ethos" if data["inputs"]["ethos"] else "recommended"], ""], "recommendations"
        )
    ranked = sorted(data["recommendations"], key=lambda row: (AUDIT_PRIORITY_RANK[row["priority"]], row["order"]))
    if ranked:
        add(
            table(
                "recommendations",
                [
                    [
                        layout.PRIORITIES[row["priority"]],
                        jump(row["finding_id"]),
                        involved_items(model, row),
                        " ".join(
                            [action_text(model, row), *detail_parts(model, row), *follow_through_parts(model, row)]
                        ),
                    ]
                    for row in ranked
                ],
            ),
            "recommendations",
        )
    if any(row.get("follow_through") for row in ranked):
        add([layout.FOLLOW_THROUGH_NOTE, ""], "recommendations")
    section(4, "tasks")
    add([layout.COPY["catalog"], ""], "tasks")
    task_rows = []
    for index, task in enumerate(data["tasks"]):
        capabilities = []
        for mapping in data["task_mappings"]:
            if next(item["kind"] for item in items if item["name"] == mapping["item"]) != "capability":
                continue
            for ref in mapping["tasks"]:
                if ref["task_id"] == task["id"]:
                    capabilities.append(
                        literal(mapping["item"]) + (" (boundary only)" if ref["relationship"] == "boundary" else "")
                    )
        observed = sorted(
            {
                name
                for entry in inputs
                if entry["subject"]["run_id"] in task["run_ids"] and entry["item_kind"] == "tool"
                for name in entry["covered"]
            }
        )
        relevant = [row for row in data["findings"] if any(ref["task_id"] == task["id"] for ref in row["tasks"])]
        issues = "; ".join(
            jump(row["id"])
            + " ("
            + row["status"]
            + (
                ", historical"
                if superseded_controls(model, row, task["id"])[1]
                or any(ref["task_id"] == task["id"] and ref["revision"] != task["revision"] for ref in row["tasks"])
                else ""
            )
            + ")"
            for row in relevant
        )
        assessed = any(row["task_id"] == task["id"] for row in data["verifier_review"]["checks"])
        tools = (
            ", ".join(literal(name) for name in observed) or layout.COPY["none_observed"]
            if "tool" in measured
            else layout.COPY["unmeasured"]
        )
        task_rows.append(
            [
                task_link(model, task["id"]) + ": " + cell(display_text(model, task["title"])),
                prose(model, task["behavior"]),
                "Capabilities: "
                + (", ".join(capabilities) or "No intended mappings")
                + ". Tools: "
                + tools
                + (". " + " ".join(prose(model, note) for note in task["notes"]) if task["notes"] else ""),
                issues or (layout.COPY["no_issues"] if assessed else "Not assessed"),
            ]
        )
    add(table("tasks", task_rows) if task_rows else [layout.COPY["no_tasks"], ""], "tasks")
    if model.provenance:
        add(["## " + layout.PROVENANCE_HEADING, "", layout.PROVENANCE_SCOPE, ""], "provenance")
        for task_id, assessments in model.provenance.items():
            add(["### " + task_link(model, task_id), ""], "provenance")
            rows = []
            for assessment in assessments:
                score = assessment["score"]
                refs = ", ".join(md_link(posixpath.basename(path), path_target(path)) for path in assessment["sources"])
                rows.append(
                    [
                        cell(assessment["title"]),
                        "Unassessed" if score is None else f"{score} / 3",
                        layout.PROVENANCE_STRENGTH[assessment["strength"]],
                        f"{cell(assessment['reason'])} **Sources** {refs}. **Next** {cell(assessment['next_action'])}",
                    ]
                )
            add(table("provenance", rows), "provenance")
    section(5, "task_mappings")
    add([layout.COPY["coverage"], "", layout.COPY["coverage_evidence"], ""], "task_mappings")
    for kind, _ in layout.KINDS:
        add(["### " + layout.COVERAGE_HEADINGS[kind], ""], "task_mappings")
        rows = []
        for item in items:
            if item["kind"] != kind:
                continue
            mapping = mappings[item["name"]]
            matches = [entry for entry in inputs if item["name"] in entry["covered"]]
            task_ids = sorted(
                {
                    task_for_run[entry["subject"]["run_id"]]
                    for entry in matches
                    if entry["subject"]["run_id"] in task_for_run
                }
            )
            if item["name"] in covered:
                runs = len({entry["subject"]["run_id"] for entry in matches})
                status = layout.COPY["demonstrated"].format(runs=runs, run_word="run" if runs == 1 else "runs")
                if task_ids:
                    status += ": " + ", ".join(jump(task_id) for task_id in task_ids)
            else:
                status = layout.COPY["not_demonstrated"] if kind in measured else layout.COPY["unmeasured"]
            intended = ", ".join(
                jump(ref["task_id"]) + (" (boundary only)" if ref["relationship"] == "boundary" else "")
                for ref in mapping["tasks"]
            )
            rows.append(
                [
                    literal(item["name"]) + " - " + prose(model, item["description"]),
                    intended_check(model, item),
                    intended or layout.COPY["no_coverage"],
                    status,
                ]
            )
        add(table("coverage", rows) if rows else [layout.COPY["empty_kind"], ""], "task_mappings")
    if model.code_provenance is not None:
        prov_summary = model.code_provenance["summary"]
        trace_count = prov_summary["trace_count"]
        trial_word = "trial" if trace_count == 1 else "trials"
        non_trivial_total = prov_summary["non_trivial_lines"]
        matched_total = prov_summary["matched_lines"]
        share_total = prov_summary["copied_line_share"]
        by_source_entries = prov_summary["by_source"]
        if non_trivial_total == 0 or share_total is None:
            headline = layout.COPY["code_provenance_headline_no_code"].format(trials=trace_count, trial_word=trial_word)
        elif matched_total == 0 or not by_source_entries:
            headline = layout.COPY["code_provenance_headline_no_matches"].format(
                trials=trace_count, trial_word=trial_word, non_trivial=non_trivial_total
            )
        else:
            headline = layout.COPY["code_provenance_headline"].format(
                trials=trace_count,
                trial_word=trial_word,
                matched=matched_total,
                non_trivial=non_trivial_total,
                share=share_total,
                top_source=literal(by_source_entries[0]["source"]),
            )
        add(
            [
                "### " + layout.COPY["code_provenance_heading"],
                "",
                headline,
                "",
                "**" + layout.COPY["code_provenance_reading_guide_heading"] + "**",
                "",
                *("- " + item for item in layout.CODE_PROVENANCE_READING_GUIDE),
                "",
                layout.COPY["code_provenance_definitions_link"],
                "",
            ],
            "inputs.code_provenance",
        )
        matched_by_label = {item["source"]: item for item in by_source_entries}
        by_source_rows = [
            [
                cell(item["source"]),
                str(item["matched_lines"]),
                f"{item['matched_line_share']:.0%}",
                str(item["traces_matched"]),
            ]
            for item in by_source_entries
        ]
        declared_sources = model.code_provenance["sources"]
        if len(declared_sources) <= 20:
            zero_share = "0%" if non_trivial_total > 0 else "-"
            for source_item in sorted(declared_sources, key=lambda item: item["label"]):
                label = source_item["label"]
                if label not in matched_by_label:
                    by_source_rows.append([cell(label), "0", zero_share, "0"])
        if by_source_rows:
            add(
                [
                    "#### " + layout.COPY["code_provenance_by_source_heading"],
                    "",
                    layout.COPY["code_provenance_by_source_note"],
                    "",
                ],
                "inputs.code_provenance",
            )
            add(table("code_provenance_by_source", by_source_rows), "inputs.code_provenance")
        aliases = task_aliases(model)
        sorted_traces = sorted(
            model.code_provenance["traces"],
            key=lambda entry: (
                entry["summary"]["copied_line_share"] is None,
                -(entry["summary"]["copied_line_share"] or 0.0),
                entry["subject"]["run_id"],
                entry["subject"]["task_id"],
            ),
        )
        prov_rows = []
        for entry in sorted_traces:
            subject = entry["subject"]
            summary = entry["summary"]
            task_id = subject["task_id"]
            resolved_task = aliases.get(task_id) or task_for_run.get(subject["run_id"])
            task_cell = task_link(model, resolved_task) if resolved_task is not None else cell(task_id)
            non_trivial = summary["non_trivial_lines"]
            matched = summary["matched_lines"]
            share = summary["copied_line_share"]
            copied_cell = f"{matched} / {non_trivial} ({share:.0%})" if share is not None else "-"
            block_cell = str(summary["longest_matched_block_lines"]) if non_trivial > 0 else "-"
            sources_cell = (
                ", ".join(f"{cell(item['source'])} ({item['matched_line_share']:.0%})" for item in summary["by_source"])
                or layout.COPY["code_provenance_no_matches"]
            )
            prov_rows.append(
                [cell(subject["run_id"]), task_cell, str(non_trivial), copied_cell, block_cell, sources_cell]
            )
        add(["#### " + layout.COPY["code_provenance_per_run_heading"], ""], "inputs.code_provenance")
        add(table("code_provenance", prov_rows), "inputs.code_provenance")
    section(6, "verifier_review")
    add([layout.COPY["screening_overview"], ""], "verifier_review")
    for family, description in layout.SCREENING_CHECKS.items():
        add(["- **" + layout.FAMILIES[family] + ":** " + description], "verifier_review")
    add([""], "verifier_review")
    if not data["verifier_review"]["checks"]:
        add([layout.COPY["not_assessed"], ""], "verifier_review")
    section(7, "scope_notes")
    add(
        [
            "- **Audit specification:** "
            + link(model, data["inputs"]["audit"])
            + ". Specification status: "
            + model.spec["status"]
            + ". Workflow state owns review decisions.",
            "- **Ethos:** "
            + (link(model, data["inputs"]["ethos"]) if data["inputs"]["ethos"] else "Not selected")
            + ".",
            "- **Run Evidence JSON:** "
            + (
                link(model, data["inputs"]["measurement"])
                if data["inputs"]["measurement"]
                else "Unavailable. Coverage is unmeasured"
            )
            + "."
            + (" " + layout.COPY["measure_coverage"] if declared_kinds - measured else ""),
            *(
                ["- **Code provenance JSON:** " + link(model, data["inputs"]["code_provenance"]) + "."]
                if data["inputs"].get("code_provenance")
                else []
            ),
            "- **Evaluations inspected:** " + (", ".join(jump(task["id"]) for task in data["tasks"]) or "None") + ".",
            "- **Run Evidence:** " + run_roots(model) + ".",
            "",
        ],
        "inputs",
    )
    historical: dict[tuple[str, str], list[str]] = {}
    for row in data["findings"]:
        for ref in row["tasks"]:
            if ref["revision"] != model.tasks[ref["task_id"]]["revision"]:
                historical.setdefault((ref["task_id"], ref["revision"]), []).append(row["id"])
    for (task_id, _), finding_ids in historical.items():
        add(
            [
                "- **Earlier task revision:** "
                + jump(task_id)
                + " changed after the evidence for "
                + ", ".join(jump(identifier) for identifier in finding_ids)
                + ".",
                "",
            ],
            "findings",
        )
    for index, note in enumerate(data["verifier_review"]["notes"]):
        add(["- **Verifier review:** " + prose(model, note), ""], f"verifier_review.notes[{index}]")
    for index, note in enumerate(data["scope_notes"]):
        add(
            [
                "- **"
                + prose(model, note["title"])
                + ":** "
                + prose(model, note["explanation"])
                + " "
                + evidence(model, note["evidence"]),
                "",
            ],
            f"scope_notes[{index}]",
        )
    for warning in model.warnings:
        if warning["rule"] == "measurement_warning":
            add(["- **Evidence warning:** " + literal(warning["fix"]), ""], "inputs.measurement")
        elif warning["rule"] == "code_provenance_warning":
            add(["- **Code provenance warning:** " + literal(warning["fix"]), ""], "inputs.code_provenance")
    section(8, "definitions")
    add([f"- **{name}:** {description}" for name, description in layout.DEFINITIONS.items()] + [""], "definitions")
    if model.code_provenance is not None:
        prov_defs = layout.code_provenance_definitions(model.code_provenance["config"])
        add(
            [
                "### " + layout.CODE_PROVENANCE_DEFINITIONS_HEADING,
                "",
                *(f"- **{name}:** {description}" for name, description in prov_defs.items()),
                "",
            ],
            "definitions",
        )
    return "\n".join(lines).rstrip() + "\n", owners


def task_mention_errors(model: content.Content) -> list[dict]:
    """Each task is named once per finding, across its explanation, advisory, and proposed tasks."""
    errors = []
    for index, row in enumerate(model.data["findings"]):
        fields = [(f"content.findings[{index}].explanation", row["explanation"])]
        if row["advisory"] is not None:
            fields.append((f"content.findings[{index}].advisory", row["advisory"]))
        fields.extend(
            (f"content.recommendations[{position}].proposed_task", recommendation["proposed_task"])
            for position, recommendation in enumerate(model.data["recommendations"])
            if recommendation["finding_id"] == row["id"] and recommendation["proposed_task"] is not None
        )
        mentions: dict[str, list[str]] = {}
        for field, value in fields:
            for _, identifier in task_mentions(model, plain_task_references(model, value)):
                mentions.setdefault(identifier, []).append(field)
        explanation = f"content.findings[{index}].explanation"
        for ref in row["tasks"]:
            if explanation not in mentions.get(ref["task_id"], []):
                # The renderer opens the explanation with the task when the explanation does not name it.
                mentions.setdefault(ref["task_id"], []).insert(0, explanation)
        for identifier, places in mentions.items():
            if len(places) > 1:
                errors.extend(
                    content.issue(
                        field,
                        "repeated_task_reference",
                        layout.COPY["repeated_task_fix"].format(task=identifier),
                    )
                    for field in dict.fromkeys(places[1:])
                )
    return errors


def render(model: content.Content) -> tuple[bytes, dict[int, str]]:
    errors = task_mention_errors(model)
    if errors:
        raise content.ContentError(errors)
    body, owners = build(model)
    metadata = {
        "renderer_version": VERSION,
        "validator_version": content.VERSION,
        "content_sha256": model.digest,
        "body_sha256": content.sha(body.encode()),
        "sources_sha256": content.sha(json.dumps(model.data["sources"], sort_keys=True).encode()),
    }
    return (HEADER + quote(json.dumps(metadata, sort_keys=True), safe="") + "\n\n" + body).encode(), owners


def refresh(model: content.Content, *, convert_legacy: str | None = None, discard_edits: str | None = None) -> dict:
    output = content.local(model.repo, OUTPUT)
    if output == model.path or any(
        output == path or path.is_dir() and output.is_relative_to(path) for path in model.paths.values()
    ):
        raise content.ContentError(
            [
                content.issue(
                    "content.sources",
                    "output_is_input",
                    "Store content and retained evidence separately from the generated report",
                )
            ]
        )
    rendered, owners = render(model)
    previous = content.read_bytes(output) if output.exists() else None
    backup_kind = None
    # The suite report holds the place of a missing audit; replacing that placeholder loses nothing.
    placeholder = previous is not None and previous.startswith(suite_report.AUDIT_PLACEHOLDER.encode())
    if previous is not None and not placeholder:
        first, _, body = previous.partition(b"\n\n")
        if not first.startswith(HEADER.encode()):
            backup_kind = "legacy-report"
            if convert_legacy != content.sha(previous):
                raise content.ContentError(
                    [
                        content.issue(
                            "content",
                            "legacy_report",
                            "Keep the legacy report. After explicit conversion is requested, author validated report-content.json and pass --convert-legacy "
                            + content.sha(previous),
                        )
                    ]
                )
        else:
            try:
                header = json.loads(unquote(first.decode()[len(HEADER) :]))
                modified = header["body_sha256"] != content.sha(body)
            except (ValueError, KeyError):
                modified = True
            if modified and discard_edits == content.sha(previous):
                backup_kind = "edited-report"
            elif modified:
                diff = list(
                    difflib.unified_diff(
                        rendered.decode().splitlines(),
                        previous.decode().splitlines(),
                        fromfile="generated",
                        tofile="edited",
                        lineterm="",
                    )
                )
                positions = [
                    i
                    for tag, i, _, _, _ in difflib.SequenceMatcher(
                        None, rendered.decode().splitlines()[2:], body.decode().splitlines()
                    ).get_opcodes()
                    if tag != "equal"
                ]
                fields = sorted({owners.get(position, "summary") for position in positions}) or ["summary"]
                raise content.ContentError(
                    [
                        {
                            **content.issue(
                                "report.provenance" if field == "provenance" else "content." + field,
                                "generated_output_modified",
                                (
                                    "Artifact provenance is generated from the selected evidence. "
                                    if field == "provenance"
                                    else "Edit report-content.json at this field and preserve the generated output. "
                                )
                                + "To discard the edits, rerun with --discard-edits "
                                + content.sha(previous),
                            ),
                            "diff": "\n".join(diff),
                        }
                        for field in fields
                    ]
                )
    if previous == rendered:
        current = content.load(model.path, model.repo)
        if (
            current.digest != model.digest
            or current.provenance != model.provenance
            or current.code_provenance != model.code_provenance
        ):
            raise content.ContentError(
                [content.issue("content", "concurrent_change", "Reload content before rendering")]
            )
        return {
            **model.result(),
            "written": False,
            "report": OUTPUT,
            "report_sha256": content.sha(rendered),
            **publish_suite_report(model.repo),
        }
    # Revalidate input bytes immediately before publication, including source bindings.
    current = content.load(model.path, model.repo)
    if (
        current.digest != model.digest
        or current.provenance != model.provenance
        or current.code_provenance != model.code_provenance
    ):
        raise content.ContentError([content.issue("content", "concurrent_change", "Reload content before rendering")])
    output.parent.mkdir(parents=True, exist_ok=True)
    if backup_kind:
        assert previous is not None
        backup = content.local(model.repo, f".eval-author/.working/audit/{backup_kind}-{content.sha(previous)}.md")
        if backup.exists() and content.read_bytes(backup) != previous:
            raise ValueError("Backup changed. Preserve it before replacing the report")
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(previous)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=output.parent, prefix=".audit-report-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(rendered)
            stream.flush()
            os.fsync(stream.fileno())
        actual = content.read_bytes(output) if output.exists() else None
        if actual != previous:
            raise ValueError("Report changed during refresh. Reload before retrying")
        os.replace(temporary, output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {
        **model.result(),
        "written": True,
        "report": OUTPUT,
        "report_sha256": hashlib.sha256(rendered).hexdigest(),
        **retire_legacy_report(model.repo),
        **publish_suite_report(model.repo),
    }


def retire_legacy_report(repo: Path) -> dict:
    """Remove the report from its former location once it has been regenerated, unless someone edited it."""
    legacy = content.local(repo, LEGACY_OUTPUT)
    if not legacy.is_file():
        return {}
    previous = content.read_bytes(legacy)
    first, _, body = previous.partition(b"\n\n")
    try:
        header = json.loads(unquote(first.decode()[len(HEADER) :])) if first.startswith(HEADER.encode()) else None
    except ValueError:
        header = None
    if header is None or header.get("body_sha256") != content.sha(body):
        return {"legacy_report_retained": LEGACY_OUTPUT}
    legacy.unlink()
    return {"legacy_report_removed": LEGACY_OUTPUT}


def publish_suite_report(repo: Path) -> dict:
    """Refresh report.html, the Markdown reports, and the README so the Audit tab shows this report."""
    try:
        data = suite_report.refresh(repo)
    except (suite_report.ReportError, OSError, UnicodeError, RecursionError) as exc:
        # The audit report is already published; a suite report failure is reported, never hidden.
        return {"suite_report": None, "suite_report_error": str(exc)}
    return {
        "suite_report": suite_report.REPORT_HTML,
        "suite_report_complete": data["inventory"]["complete"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--content", type=Path, default=Path(content.CONTENT_PATH))
    parser.add_argument("--lint-prose", action="store_true")
    parser.add_argument("--convert-legacy", metavar="SHA256")
    parser.add_argument(
        "--discard-edits", metavar="SHA256", help="Replace a hand-edited report; the edited copy is kept"
    )
    args = parser.parse_args(argv)
    try:
        result = refresh(
            content.load(args.content, args.repo, lint=args.lint_prose),
            convert_legacy=args.convert_legacy,
            discard_edits=args.discard_edits,
        )
    except content.ContentError as exc:
        print(json.dumps({"valid": False, "written": False, "errors": exc.errors}, indent=2))
        return 1
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        print(
            json.dumps(
                {"valid": False, "written": False, "errors": [content.issue("content", "render", str(exc))]}, indent=2
            )
        )
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

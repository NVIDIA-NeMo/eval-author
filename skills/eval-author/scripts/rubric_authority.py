# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Resolve a construction plan's grading-authority references against selected artifacts."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, TypedDict

from eval_author_shared.task_evidence import loads
from rubric_identity import DIGEST, _relative_path, diagnostic, finish, local_file, read_selected, resolve_pointer, text

if TYPE_CHECKING:
    from rubric_evidence_scoring import EvidenceReader

BASES = {"specification", "user_decision", "independent_reference", "unresolved"}
AUTHORITY_DECISION_NEEDED = {
    "prose": "Decision needed: replace the prose reference with a checkable authority locator.",
    "unresolved": "Decision needed: identify the authority that establishes this requirement.",
    "unselected": "Decision needed: select the cited authority artifact or correct the reference.",
}
# A locator is a whitespace-free path, optionally followed by `#fragment`.
LOCATOR = re.compile(r"(?P<path>[^\s#]+)(?:#(?P<fragment>\S.*))?")
LINES = re.compile(r"L(?P<first>[1-9][0-9]*)(?:-L(?P<last>[1-9][0-9]*)|#(?P<pointer>/.*))?")
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
ATX = re.compile(r" {0,3}#{1,6}(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*")
SETEXT = re.compile(r" {0,3}(?:=+|-+)[ \t]*")
STATUS = {
    "resolved": None,
    "implementation": ("authority.reference_implementation", "fail"),
    "prose": ("authority.reference_prose", "unknown"),
    "unresolved": ("authority.unresolved", "unknown"),
    "unselected": ("authority.reference_unselected", "unknown"),
    "unreadable": ("authority.reference_unreadable", "unknown"),
    "invalid": ("authority.reference_invalid", "fail"),
    "changed": ("authority.reference_changed", "fail"),
    "broken": ("authority.reference_broken", "fail"),
}


class AuthorityCounts(TypedDict):
    requirements: int
    checks: int
    mapped: int
    by_basis: dict[str, int]
    by_status: dict[str, int]


def _visible(heading):
    """Heading text as rendered: links, code spans, emphasis, and HTML reduced to their text."""
    heading = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", heading)
    heading = re.sub(r"(`+)(.+?)\1", r"\2", heading)
    heading = re.sub(r"<[^>]+>", "", heading)
    heading = re.sub(r"(\*{1,3})(\S(?:.*?\S)?)\1", r"\2", heading)
    heading = re.sub(r"(?<!\w)(_{1,3})(\S(?:.*?\S)?)\1(?!\w)", r"\2", heading)
    return heading.strip()


def _headings(content):
    """ATX and setext heading texts outside front matter and fenced code."""
    lines = content.split("\n")
    start = 0
    if lines[0] == "---":
        start = next((index + 1 for index, line in enumerate(lines[1:], 1) if line == "---"), 0)
    headings, fence, paragraph = [], None, None
    for line in lines[start:]:
        opened = FENCE.match(line)
        if fence:
            if (
                opened
                and opened[1][0] == fence[0]
                and len(opened[1]) >= len(fence)
                and not line[opened.end() :].strip()
            ):
                fence = None
            continue
        if opened:
            fence, paragraph = opened[1], None
            continue
        atx = ATX.fullmatch(line)
        if atx:
            headings.append(atx[1] or "")
            paragraph = None
        elif paragraph is not None and SETEXT.fullmatch(line):
            headings.append(paragraph)
            paragraph = None
        else:
            paragraph = line.strip() if line.strip() and not line.startswith("    ") else None
    return [heading.strip() for heading in headings if heading.strip()]


def _slug(heading):
    """GitHub heading anchor, before duplicate suffixes."""
    kept = re.sub(r"[^\w\- ]", "", heading.lower())
    return kept.replace(" ", "-")


def _anchors(headings):
    """GitHub heading anchors, with `-1`, `-2` suffixes for repeated headings."""
    seen, anchors = {}, set()
    for heading in headings:
        base = _slug(_visible(heading))
        count = seen.get(base, 0)
        anchors.add(base if count == 0 else f"{base}-{count}")
        seen[base] = count + 1
    return anchors


def _locator(reference, selected):
    """Return (path, fragment) for a locator, or None for prose.

    A whitespace-free path is a locator when it names a selected artifact or looks
    like a file path (contains `/` or `.`).
    """
    match = LOCATOR.fullmatch(reference.strip())
    if match is None:
        return None
    path = PurePosixPath(match["path"]).as_posix()
    if path not in selected and (not re.search(r"[/.]", path) or path.endswith(".")):
        return None
    return path, match["fragment"]


def _line_range(match: re.Match[str], count: int) -> tuple[int, int] | None:
    first, last = match["first"], match["last"] or match["first"]
    if max(len(first), len(last)) > len(str(count)):
        return None
    start, end = int(first), int(last)
    return (start, end) if start <= end <= count else None


def fragment_found(data: bytes, fragment: str) -> bool:
    """Check a heading, line span, JSON pointer, or line-specific JSONL pointer in the supplied bytes."""
    try:
        if fragment.startswith("/"):
            return resolve_pointer(loads(data), fragment)[1]
        # Match editors and the Ethos validator: ignore a BOM and accept any newline style.
        content = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
        match = LINES.fullmatch(fragment)
        if match:
            lines = content.split("\n")
            count = len(lines) - content.endswith("\n") if content else 0
            span = _line_range(match, count)
            if span is None:
                return False
            if match["pointer"] is not None:
                return resolve_pointer(loads(lines[span[0] - 1]), match["pointer"])[1]
            return True
    except (ValueError, UnicodeDecodeError, RecursionError):
        return False
    headings = _headings(content)
    return (
        fragment in headings
        or fragment in {_visible(heading) for heading in headings}
        or fragment in _anchors(headings)
    )


def _visible_fragment(data: bytes, fragment: str, visible: set[str]) -> bool:
    if fragment in visible or any(
        re.match(r"^(?:L[1-9][0-9]*#)?/", parent) and fragment.startswith(parent + "/") for parent in visible
    ):
        return True
    requested = LINES.fullmatch(fragment)
    if requested is None:
        return False
    # The requested locator already resolved, so its line numbers fit the file.
    start = int(requested["first"])
    end = int(requested["last"] or requested["first"])
    count = len(data.splitlines())
    intervals = []
    for parent in visible:
        lines = LINES.fullmatch(parent)
        if lines and lines["pointer"] is None:
            span = _line_range(lines, count)
            if span is not None:
                intervals.append(span)
    for first, last in sorted(intervals):
        if first > start:
            break
        start = max(start, last + 1)
        if start > end:
            return True
    return False


def reviewer_citation(
    reader: EvidenceReader,
    citation: dict[str, Any],
    roles: set[str] | None,
    *,
    allowed_paths: frozenset[str] | None = None,
    allowed_spans: frozenset[tuple[str, str]] | None = None,
) -> str | None:
    """Resolve a reviewer's cited span against the selected source and its recorded digest."""
    if not isinstance(citation, dict) or set(citation) != {"path", "digest", "fragment", "meaning"}:
        raise ValueError("Expected a citation with path, digest, fragment, and meaning")
    path, digest, fragment = citation["path"], citation["digest"], citation["fragment"]
    _relative_path(path)
    if (
        any(char in path for char in "\\\r\n")
        or not isinstance(digest, str)
        or not DIGEST.fullmatch(digest)
        or not text(fragment)
        or any(char in fragment for char in "\r\n\x00")
        or not text(citation["meaning"])
    ):
        raise ValueError("Invalid review citation")
    restricted = (allowed_paths is not None or allowed_spans is not None) and path not in (allowed_paths or ())
    visible = {span for source, span in allowed_spans or () if source == path} if restricted else set()
    if restricted and not visible:
        return "The cited source is outside the verified scope for this evidence."
    record = reader.records_by_path.get(path)
    if record is None:
        return "The cited path does not identify one selected source."
    if roles is not None and record.get("role") not in roles:
        return "The cited source has the wrong role for this evidence."
    if record.get("digest") != digest:
        return "The citation does not match the selected source revision."
    data, reason = reader.read_source(record["id"])
    if data is None:
        return "The cited source has changed." if reason == "source_changed" else "The cited source is unavailable."
    if not fragment_found(data, fragment):
        return "The cited span does not resolve in the selected source."
    if restricted and not _visible_fragment(data, fragment, visible):
        return "The cited span is outside the verified scope for this evidence."
    return None


class _Sources:
    """Read each selected path once, checking its selected digest."""

    def __init__(self, root: Path, artifacts: list, reader: EvidenceReader | None = None):
        self.root = root
        self.reader = reader
        records = [row for row in artifacts if isinstance(row, dict) and text(row.get("path"))]
        self.records = {row["path"]: row for row in records}
        if len(self.records) != len(records) or (
            reader is not None and any(reader.records.get(record.get("id")) != record for record in records)
        ):
            raise ValueError("invalid authority selection")
        self.cache = {}

    def data(self, path):
        if path not in self.cache:
            data, reason = None, None
            if self.reader is not None:
                if self.reader.records_by_path.get(path) is not None:
                    data, reason = self.reader.read_source(self.records[path]["id"])
            elif self.records[path].get("access") == "available":
                data, reason = read_selected(self.root, path)
            self.cache[path] = data, reason
        return self.cache[path]

    def status(self, path, fragment):
        record = self.records.get(path)
        if record is None:
            if self.reader is not None:
                return "unselected"
            try:
                missing = not os.path.lexists(local_file(self.root, path))
            except ValueError:  # Absolute, escaping, or symlinked paths can't be checked without a selection.
                missing = False
            return "broken" if missing else "unselected"
        data, reason = self.data(path)
        if data is None:
            if reason == "source_changed":
                return "changed"
            return "invalid" if reason == "reference_invalid" else "unreadable"
        if (
            self.reader is None
            and record.get("digest") is not None
            and record["digest"] != hashlib.sha256(data).hexdigest()
        ):
            return "changed"
        return "resolved" if fragment is None or fragment_found(data, fragment) else "broken"


def _plan(data):
    """Return (requirements, checks) or None; full validation belongs to construction_contract.py."""
    try:
        plan = loads(data)
    except (ValueError, RecursionError):
        return None
    if not isinstance(plan, dict) or not isinstance(plan.get("requirements"), list):
        return None
    requirements, checks = plan["requirements"], plan.get("checks", [])
    if not isinstance(checks, list):
        return None
    for row in requirements:
        authority = row.get("authority") if isinstance(row, dict) else None
        if (
            not text(row.get("id") if isinstance(row, dict) else None)
            or not isinstance(authority, dict)
            or authority.get("basis") not in BASES
            or not text(authority.get("reference"))
        ):
            return None
    for row in checks:
        if (
            not isinstance(row, dict)
            or not text(row.get("id"))
            or not isinstance(row.get("requirements"), list)
            or not all(text(ref) for ref in row["requirements"])
        ):
            return None
    return requirements, checks


def check_authority(
    root: Path, artifacts: list[dict[str, Any]], selected: dict[str, Any], *, reader: EvidenceReader | None = None
) -> dict[str, Any]:
    """Resolve each requirement's authority reference in one selected construction plan.

    A reference written as a locator (`path`, `path#Heading`, `path#L3-L5`,
    `path#/json/pointer`, or `path#L2#/json/pointer`) must name a selected artifact whose current bytes contain
    it. Prose references are reported as not checkable, never as broken; the
    checker does not infer what they mean. Resolution shows the cited source
    exists, not that it supports the requirement.
    """
    if (
        not isinstance(selected, dict)
        or "plan_artifact_id" not in selected
        or set(selected) - {"plan_artifact_id", "result_artifact_id"}
        or not text(selected["plan_artifact_id"])
        or "result_artifact_id" in selected
        and not text(selected["result_artifact_id"])
    ):
        raise ValueError("invalid authority selection")
    ident = selected["plan_artifact_id"]
    matches = [row for row in artifacts if isinstance(row, dict) and row.get("id") == ident]
    if len(matches) != 1 or matches[0].get("role") != "construction" or not text(matches[0].get("path")):
        raise ValueError("invalid authority selection")
    result_ident = selected.get("result_artifact_id")
    result_matches = [row for row in artifacts if isinstance(row, dict) and row.get("id") == result_ident]
    if result_ident is not None and (
        len(result_matches) != 1 or result_matches[0].get("role") != "result" or not text(result_matches[0].get("path"))
    ):
        raise ValueError("invalid authority selection")
    root = Path(root).resolve()
    if reader is not None and reader.root != root:
        raise ValueError("Authority selection must share the evidence root")
    sources = _Sources(root, artifacts, reader)
    result = {
        "plan_artifact_id": ident,
        "result_artifact_id": result_ident,
        "check_observation_scope": "emission_only",
        "requirements": [],
        "checks": [],
        "counts": None,
    }
    path = matches[0]["path"]
    status = sources.status(path, None)
    found = STATUS[status]
    if found:
        return _done(result, [diagnostic(found[0].replace("reference", "plan"), ident, found[1])])
    plan = _plan(sources.data(path)[0])
    if plan is None:
        return _done(result, [diagnostic("authority.plan_malformed", ident)])
    requirements, checks = plan
    declared = {row["id"] for row in requirements}
    diagnostics = [
        diagnostic("authority.check_dangling", row["id"]) for row in checks if not set(row["requirements"]) <= declared
    ]
    result_data, result_ready = None, False
    if result_ident is not None:
        result_path = result_matches[0]["path"]
        found = STATUS[sources.status(result_path, None)]
        if found:
            diagnostics.append(diagnostic(found[0].replace("reference", "result"), result_ident, found[1]))
        else:
            try:
                result_data = loads(sources.data(result_path)[0])
                result_ready = True
            except (ValueError, RecursionError):
                diagnostics.append(diagnostic("authority.result_malformed", result_ident))
    for check in checks:
        success = check.get("success")
        pointer = success.get("pointer") if isinstance(success, dict) else None
        state = "unknown"
        invalid = False
        if result_ident is not None and "success" in check:
            try:
                _, observed = resolve_pointer(result_data, pointer)
                if result_ready:
                    state = "observed" if observed else "unobserved"
            except ValueError:
                invalid = True
                diagnostics.append(diagnostic("authority.check_pointer_invalid", check["id"]))
        result["checks"].append(
            {"id": check["id"], "pointer": pointer if isinstance(pointer, str) else None, "status": state}
        )
        if state != "observed" and not invalid:
            diagnostics.append(
                diagnostic("authority.check_" + state, check["id"], "fail" if state == "unobserved" else "unknown")
            )
    for row in requirements:
        basis, reference = row["authority"]["basis"], row["authority"]["reference"]
        locator = _locator(reference, sources.records)
        if basis == "unresolved":
            state = "unresolved"
        elif locator is None:
            state = "prose"
        else:
            state = sources.status(*locator)
            if state == "resolved" and sources.records[locator[0]].get("role") == "scorer":
                state = "implementation"
        mapped = [check["id"] for check in checks if row["id"] in check["requirements"]]
        result["requirements"].append(
            {"id": row["id"], "basis": basis, "reference": reference, "status": state, "checks": mapped}
        )
        if state in {"prose", "unresolved", "unselected"}:
            result["requirements"][-1]["question"] = {
                "requirement_id": row["id"],
                "reference": reference,
                "decision_needed": AUTHORITY_DECISION_NEEDED[state],
            }
        found = STATUS[state]
        if found:
            diagnostics.append(diagnostic(found[0], row["id"], found[1]))
        if not mapped:
            diagnostics.append(diagnostic("authority.requirement_unmapped", row["id"], "unknown"))
    rows = result["requirements"]
    counts: AuthorityCounts = {
        "requirements": len(rows),
        "checks": len(checks),
        "mapped": sum(bool(row["checks"]) for row in rows),
        "by_basis": {basis: sum(row["basis"] == basis for row in rows) for basis in sorted(BASES)},
        "by_status": {state: sum(row["status"] == state for row in rows) for state in STATUS},
    }
    result["counts"] = counts
    return _done(result, diagnostics)


def _done(result, diagnostics):
    summary = finish([], diagnostics)
    return {**result, "status": summary["status"], "diagnostics": summary["diagnostics"]}

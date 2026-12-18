# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import copy
import importlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from markdown_it import MarkdownIt

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/eval-author-audit"
SCRIPTS = SKILL / "scripts/audit_spec"
EXAMPLE = SKILL / "examples"
FINDING_ANCHOR = re.compile(r'<a name="(finding-(?:f[1-9][0-9]*|coverage-gaps))"></a>')
RUBRIC_ANCHOR = re.compile(r'<a name="(rubric-[0-9a-f]+)"></a>')


@pytest.fixture
def audit_report(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    content = importlib.import_module("report_content")
    renderer = content.load_module("audit_markdown_renderer", SCRIPTS / "render_report.py")
    shutil.copytree(EXAMPLE / "report-sources", tmp_path / "report-sources")
    shutil.copy2(EXAMPLE / "report-content.json", tmp_path / "report-content.json")
    return content, renderer, tmp_path


def save(root, data):
    (root / "report-content.json").write_text(json.dumps(data, indent=2) + "\n")


def example_data(root):
    return json.loads((root / "report-content.json").read_text())


def load(fixture, data=None):
    content, _, root = fixture
    if data is not None:
        save(root, data)
    return content.load(Path("report-content.json"), root)


def finding_body(report: str, identifier: str) -> str:
    section = report.split(f'<a name="finding-{identifier}"></a>', 1)[1]
    return section.split("\n\n", 2)[1]


def test_example_schema_layout_and_authored_values_are_consistent(audit_report):
    content, renderer, _ = audit_report
    model = load(audit_report)
    rendered, _ = renderer.render(model)
    text = rendered.decode()
    golden = ROOT / "tests/fixtures/audit-report/example.md"
    assert text == golden.read_text().split("\n\n", 1)[1]
    assert not re.search(r"\b[0-9a-f]{64}\b", text.split("\n\n", 1)[1]), "revision digests stay out of the report body"
    for path, value in content.prose_fields(model.data, visible_only=True):
        assert renderer.prose(model, value) in text, path
    headings = re.findall(r"^## (.+)$", text, re.M)
    assert headings == [
        "Summary",
        "Key findings",
        "Recommended next actions",
        "Task catalog",
        "Coverage report",
        "Verifier cheat screening",
        "Scope and Execution Evidence",
        "Definitions",
    ]
    for header in [
        ("Functionality", "Intended check and required evidence"),
        ("Task", "Behavior", "Capabilities and tools", "Findings", "Rubric"),
        ("Functionality", "Intended check and required evidence", "Tasks", "Run evidence"),
    ]:
        assert "| " + " | ".join(header) + " |" in text
    assert "|  | Current audit | Previous audit | Change |" in text
    assert "| Coverage ratio | 100% | - | Not compared |" in text
    assert "| Coverage basis | Mapped tasks (runs not measured) | - | Not compared |" in text
    assert "[verify.py](../../report-sources/tasks/source-answer/verify.py)" in text
    assert_markdown_links(text, renderer)


def test_catalog_distinguishes_forbidden_credit_from_an_unassessed_shortcut(audit_report):
    content, renderer, _ = audit_report
    model = load(audit_report)
    credit, shortcut = model.resistance["T1"]
    credit.update(
        score=0,
        strength="E2",
        reason="The verifier awarded credit for an empty submission.",
        sources=["report-sources/tasks/source-answer/verify.py"],
        next_action="Check the submitted answer and rerun the empty submission.",
    )
    assert shortcut["score"] is None
    text = renderer.render(model)[0].decode()
    assert "Forbidden-credit resistance 0/3 · Shortcut resistance Unassessed" in text
    details = text.split("#### Verifier cheating and task shortcuts\n", 1)[1].split("#### Artifact provenance", 1)[0]
    assert "| Forbidden-credit resistance | 0 / 3 | E2 · Recorded | The verifier awarded credit" in details
    assert "**Sources** [verify.py](../../report-sources/tasks/source-answer/verify.py)" in details
    assert "**Next** Check the submitted answer and rerun the empty submission." in details
    assert "| Task-irrelevant shortcuts | Unassessed |" in details
    with pytest.raises(content.ContentError, match="concurrent_change"):
        renderer.refresh(model)


def markdown_tokens(text):
    pending = MarkdownIt("commonmark").enable("table").parse(text)
    while pending:
        token = pending.pop(0)
        yield token
        pending[0:0] = token.children or []


def assert_markdown_links(text, renderer):
    authored_anchors = FINDING_ANCHOR.findall(text) + RUBRIC_ANCHOR.findall(text)
    assert len(authored_anchors) == len(set(authored_anchors))
    tokens = list(markdown_tokens(RUBRIC_ANCHOR.sub("", FINDING_ANCHOR.sub("", text))))
    assert not any(token.type in {"html_block", "html_inline"} for token in tokens)
    unlinked_task_ids = []
    task_id = re.compile(r"\bT\d+-[a-z0-9]+(?:-[a-z0-9]+)*\b")
    for token in tokens:
        if token.type != "inline" or not token.children:
            continue
        in_link = False
        for child in token.children:
            if child.type == "link_open":
                assert child.attrGet("title") is None, child.attrGet("href")
                assert " " not in child.attrGet("href"), child.attrGet("href")
                in_link = True
            elif child.type == "link_close":
                in_link = False
            elif child.type in {"text", "code_inline"} and not in_link:
                unlinked_task_ids.extend(task_id.findall(child.content))
    assert not unlinked_task_ids, f"task identifiers do not render as Markdown links: {unlinked_task_ids}"
    anchors = set(authored_anchors)
    for index, token in enumerate(tokens):
        if token.type != "heading_open":
            continue
        inline = tokens[index + 1]
        title = "".join(child.content for child in inline.children if child.type in {"text", "code_inline"})
        slug = renderer.suite_report.heading_slug(title)
        candidate, suffix = slug, 0
        while candidate in anchors:
            suffix += 1
            candidate = f"{slug}-{suffix}"
        anchors.add(candidate)
    fragments = {
        token.attrGet("href")[1:]
        for token in tokens
        if token.type == "link_open" and token.attrGet("href").startswith("#")
    }
    assert fragments <= anchors


def test_escaped_task_link_in_summary_renders_as_a_markdown_link(audit_report):
    _, renderer, _ = audit_report
    data = example_data(audit_report[2])
    data["summary"][1] = r"No retained run exists for \[T1-source-answer\]\(tasks/source-answer \"Source answer\"\)."
    model = load(audit_report, data)
    rendered, _ = renderer.render(model)
    text = rendered.decode()
    assert_markdown_links(text, renderer)
    assert renderer.task_link(model, "T1") in text
    assert (
        renderer.task_link(model, "T1") == "[T1-source-answer](../../report-sources/tasks/source-answer/instruction.md)"
    )


@pytest.mark.parametrize(
    "title,slug",
    [
        (
            "Audit coverage report: research-agent",
            "audit-coverage-report-research-agent",
        ),
        ("Capabilities audited", "capabilities-audited"),
        ("Key findings", "key-findings"),
    ],
)
def test_heading_links_follow_native_markdown_slugs(audit_report, title, slug):
    _, renderer, _ = audit_report
    assert renderer.anchor_target(title) == "#" + slug


def test_authored_html_and_multiline_cells_remain_markdown(audit_report):
    _, renderer, root = audit_report
    data = example_data(root)
    data["summary"][0] = 'T1 exposes <script> text and <a id="example">markup</a> as literal text.'
    data["tasks"][0]["behavior"] = "Inspect <details> text.\nRequire A | B without a <br> tag."
    text = renderer.render(load(audit_report, data))[0].decode()
    assert_markdown_links(text, renderer)
    assert "A \\| B" in text
    assert "\\<br\\>" in text
    assert next(markdown_tokens(text)).type == "heading_open"


def test_summary_holds_coverage_history_then_advisories_before_key_findings(audit_report):
    _, renderer, _ = audit_report
    report = renderer.render(load(audit_report))[0].decode()
    summary, key = report.split("## Summary\n\n", 1)[1].split("## Key findings\n\n", 1)
    key = key.split("## Recommended next actions", 1)[0]
    paragraphs = summary.split("### Evaluation coverage", 1)[0].strip().split("\n\n")
    assert len(paragraphs) == 3
    required = next(paragraph for paragraph in paragraphs if "Unassessed requirements" in paragraph)
    found, limits = [paragraph for paragraph in paragraphs if paragraph != required]
    assert "1 of 1" in required and "(#rubric-" in required
    assert "Compare the solver's instructions" in required
    assert found.startswith("This audit includes ")
    assert "have at least one mapped task." in found
    assert found.index("The audit uncovered evidence of verifier cheating.") < found.index("The suite's only verifier")
    assert limits.startswith("Coverage was not measured for this audit because the audit measurement step was not run.")
    assert limits.endswith("All findings come from inspecting the verifier code and the task files.")
    assert "To measure coverage" not in summary
    assert "unmeasured" not in key.split("\n- ", 1)[0]
    assert "To measure coverage" not in key
    scope = report.split("## Scope and Execution Evidence\n\n", 1)[1].split("## Definitions", 1)[0]
    assert "Coverage is unmeasured. To measure coverage, agree on the audit checks" in scope
    assert summary.index("### Evaluation coverage") < summary.index("### ADVISORY")
    assert key.startswith('### <a name="finding-coverage-gaps"></a>Coverage gaps (Medium)\n')
    assert '\n- <a name="finding-f2"></a>**The suite lacks a missing-evidence task (Medium).** ' in key
    assert "\n  - Proposed task: Supply a source without an answer" in key


def test_summary_counts_task_sources_consistently_with_the_findings_handoff(audit_report):
    _, renderer, root = audit_report
    data = example_data(root)
    data["tasks"].append(dict(data["tasks"][0], id="TAlias", run_ids=[]))
    model = load(audit_report, data)
    assert len({row["task"] for row in model.result()["unassessed_requirements"]}) == 1
    assert "1 of 1 task has Unassessed requirements" in renderer.build(model)[0]


def test_coverage_task_column_retains_intended_mappings_before_measurement(audit_report):
    _, renderer, _ = audit_report
    report = renderer.render(load(audit_report))[0].decode()
    capabilities = report.split("### Capabilities audited\n\n", 1)[1].split("### Tools", 1)[0]
    row = next(line for line in capabilities.splitlines() if "cited\\_answers" in line)
    cells = row.split(" | ")
    assert cells[2].startswith("[T1-source-answer](../../report-sources/tasks/source-answer")
    assert "Unmeasured" in cells[3]
    failure_cases = report.split("### Failure cases\n\n")[-1].split("## Verifier cheat screening", 1)[0]
    assert "No evaluation coverage" in failure_cases


@pytest.mark.parametrize(
    "task_text",
    [
        "T1-source-answer",
        '[T1-source-answer](tasks/wrong-path "Old title")',
        '[T1-source-answer]\\(tasks/wrong-path "Old title")',
    ],
)
def test_findings_have_plain_headings_and_canonical_task_links(audit_report, task_text):
    _, renderer, root = audit_report
    data = example_data(root)
    task_path = root / ".eval-author/tasks/source-answer"
    task_path.parent.mkdir(parents=True)
    (root / data["sources"][2]["path"]).rename(task_path)
    data["sources"][2]["path"] = ".eval-author/tasks/source-answer"
    data["sources"][3]["path"] = ".eval-author/tasks/source-answer/verify.py"
    data["findings"][0]["title"] = task_text + " accepts an agent-written reward file"
    data["findings"][0]["explanation"] = "The grading script for " + task_text + " accepts a submitted reward."
    report = renderer.render(load(audit_report, data))[0].decode()
    advisory = report.split("### ADVISORY\n\n", 1)[1].split("## Key findings", 1)[0]
    heading, paragraph = advisory.split("\n\n", 2)[:2]
    assert heading == '#### <a name="finding-f1"></a>Accepts an agent-written reward file (High)'
    assert paragraph.startswith(
        "The grading script for [T1-source-answer](../tasks/source-answer/instruction.md) accepts"
    )
    key = report.split("## Key findings\n\n", 1)[1].split("## Recommended next actions", 1)[0]
    assert "agent-written reward file" not in key
    tokens = list(markdown_tokens(advisory))
    assert not any("](" in token.content for token in tokens if token.type == "text")
    task_links = [
        token.attrGet("href")
        for token in tokens
        if token.type == "link_open" and token.attrGet("href").startswith("../tasks/source-answer/instruction")
    ]
    assert task_links == ["../tasks/source-answer/instruction.md"]
    assert all((root / ".eval-author" / target.removeprefix("../")).is_file() for target in task_links)
    assert_markdown_links(report, renderer)


def test_multiple_affected_tasks_lead_the_finding_paragraph(audit_report):
    _, renderer, _ = audit_report
    model = load(audit_report)
    model.tasks["T2"] = {**model.tasks["T1"], "id": "T2"}
    row = model.data["findings"][0]
    row["tasks"].append({**row["tasks"][0], "task_id": "T2"})
    row["title"] = "T1 and T2 accept unchecked success responses"
    row["explanation"] = "Both verifiers accept an empty submission."
    assert renderer.finding_title(model, row) == "Accept unchecked success responses"
    expected = renderer.task_link(model, "T1") + " and " + renderer.task_link(model, "T2")
    assert renderer.finding_explanation(model, row).startswith(expected + ": ")
    row["explanation"] = "T1 and T2 accept an empty submission."
    assert renderer.finding_explanation(model, row) == expected + " accept an empty submission."


def test_screening_describes_each_check_once_without_per_task_runs(audit_report):
    content, renderer, root = audit_report
    data = example_data(root)
    checks = data["verifier_review"]["checks"]
    checks.extend(
        {**row, "id": f"V{index}", "explanation": "Per-task rationale stays in the validation input."}
        for index, row in enumerate(copy.deepcopy(checks), 7)
    )
    checks.append({**checks[-1], "id": "V13", "family": "cue_only"})
    model = load(audit_report, data)
    report = renderer.render(model)[0].decode()
    screening = report.split("## Verifier cheat screening\n\n", 1)[1].split("## Scope and Execution Evidence", 1)[0]
    assert "T1-source-answer" not in screening
    assert "Per-task rationale stays in the validation input." not in report
    schema = json.loads(content.SCHEMA_PATH.read_text())
    families = set(schema["$defs"]["review_check"]["properties"]["family"]["enum"])
    assert families == set(renderer.layout.SCREENING_CHECKS)
    selected = {check["family"] for check in checks}
    for family, (name, _) in renderer.layout.SCREENING_CHECKS.items():
        assert screening.count(f"- **{name}:**") == int(family in selected)
    assert len(model.data["verifier_review"]["checks"]) == 13


@pytest.mark.parametrize(
    "count,expected",
    [
        (0, "0 advisories, 1 finding, and 0 recommended tasks"),
        (1, "1 advisory, 1 finding, and 1 recommended task"),
        (4, "1 advisory, 3 findings, and 3 recommended tasks"),
        (5, "2 advisories, 3 findings, and 3 recommended tasks"),
    ],
)
def test_summary_counts_records_once_and_handles_plural_forms(audit_report, count, expected):
    _, renderer, root = audit_report
    data = example_data(root)
    if count < 4:
        data["findings"] = data["findings"][:count]
        data["recommendations"] = data["recommendations"][:count]
        for check in data["verifier_review"]["checks"]:
            check["finding_ids"] = [row["id"] for row in data["findings"]]
    if count == 5:
        data["findings"].append({**copy.deepcopy(data["findings"][0]), "id": "F5"})
    if data["recommendations"]:
        data["recommendations"][0]["items"] = [row["item"] for row in data["task_mappings"]]
    text = renderer.render(load(audit_report, data))[0].decode()
    assert f"This audit includes {expected}." in text


@pytest.mark.parametrize(
    "category,status,reviewed,expected",
    [
        (None, None, True, "The audit uncovered no evidence of verifier tampering in the reviewed tasks."),
        (None, None, False, "Verifier cheat screening has not been assessed because no review is available."),
        ("verifier_cheating", "confirmed", True, "The audit uncovered evidence of verifier cheating."),
        ("verifier_cheating", "unproven", True, "The audit recorded verifier concerns that remain unproven."),
        ("verifier_cheating", "resolved", True, "The audit retains resolved verifier findings for reference."),
        ("weak_verifier", "confirmed", True, "The audit identified verifier issues in the reviewed tasks."),
    ],
)
def test_summary_derives_verifier_conclusion_from_reviewed_findings(audit_report, category, status, reviewed, expected):
    _, renderer, root = audit_report
    data = example_data(root)
    data["summary"] = ["The audit inspected the selected task definitions.", "No runs were measured."]
    data["recommendations"] = []
    data["findings"] = data["findings"][:1] if category else []
    for finding in data["findings"]:
        finding.update(category=category, status=status)
        if category != "verifier_cheating" or status == "unproven":
            finding["advisory"] = None
    for check in data["verifier_review"]["checks"]:
        check["finding_ids"] = [row["id"] for row in data["findings"]]
    if not reviewed:
        data["verifier_review"] = {"checks": [], "notes": []}
    model = load(audit_report, data)
    report = renderer.render(model)[0].decode()
    summary = report.split("## Summary\n\n", 1)[1].split("### Evaluation coverage", 1)[0]
    assert expected in summary
    assert ("no evidence of verifier tampering" in summary) is (reviewed and category is None)
    if reviewed and category is None:
        assert all(check["receipt"] is None for check in data["verifier_review"]["checks"])
        assert any(row["classification"] == "unproven" for row in model.controls)


def test_task_references_link_the_entire_full_identifier_in_every_section(audit_report):
    _, renderer, _ = audit_report
    model = load(audit_report)
    text = renderer.render(model)[0].decode()
    links = []
    current_link = None
    for token in markdown_tokens(text):
        if token.type == "link_open":
            current_link = [token.attrGet("href"), ""]
        elif token.type == "link_close":
            assert current_link is not None
            links.append(current_link)
            current_link = None
        elif token.type in {"text", "code_inline"}:
            if current_link is not None:
                current_link[1] += token.content
            else:
                assert not re.search(r"\bT1(?:\b|-source-answer)", token.content)
    task_links = [(target, label) for target, label in links if label.startswith("T1")]
    assert len(task_links) >= 5
    assert all(label == "T1-source-answer" for _, label in task_links)
    assert all(target == "../../report-sources/tasks/source-answer/instruction.md" for target, _ in task_links)


def test_task_mentions_preserve_identifier_boundaries_and_existing_full_names(audit_report):
    _, renderer, _ = audit_report
    model = load(audit_report)
    model.tasks["T10"] = {**model.tasks["T1"], "id": "T10"}
    value = "T1, T10 and T1-source-answer are tasks. Keep T100, T1-other, /T1/path and file.T1 unchanged."
    result = renderer.prose(model, value)
    assert result == (
        renderer.task_link(model, "T1")
        + ", "
        + renderer.task_link(model, "T10")
        + " and "
        + renderer.task_link(model, "T1")
        + " are tasks. Keep T100, T1-other, /T1/path and file.T1 unchanged."
    )
    model.paths["S3"] = model.repo / "tasks/T1-source-answer"
    assert renderer.task_identifier(model, "T1") == "T1-source-answer"
    model.tasks["T1-source-answer"] = {**model.tasks["T1"], "id": "T1-source-answer"}
    model.paths["S3"] = model.repo / "tasks/source-answer"
    assert renderer.task_identifier(model, "T1-source-answer") == "T1-source-answer"


def test_key_findings_are_paragraphs_without_revision_or_recommendation_boilerplate(audit_report):
    _, renderer, _ = audit_report
    model = load(audit_report)
    report = renderer.render(model)[0].decode()
    key_findings, recommendations = report.split("## Key findings\n\n", 1)[1].split(
        "## Recommended next actions\n\n", 1
    )
    recommendations = recommendations.split("## Task catalog\n\n", 1)[0]
    summary = report.split("## Summary\n\n", 1)[1].split("## Key findings", 1)[0]
    tokens = list(markdown_tokens(FINDING_ANCHOR.sub("", key_findings)))
    headings = [tokens[index + 1].content for index, token in enumerate(tokens) if token.type == "heading_open"]
    assert headings == [
        "Coverage gaps (Medium)",
        "Quotation accuracy is unchecked (Medium)",
        "Retained controls are unavailable (Low)",
    ]
    for task in model.tasks.values():
        assert task["revision"] not in report
    for row in model.data["recommendations"]:
        if row["proposed_task"]:
            proposal = "Proposed task: " + renderer.prose(model, row["proposed_task"])
            assert (summary + key_findings).count(proposal) == 1
            assert recommendations.count(renderer.prose(model, row["proposed_task"])) == 1


@pytest.mark.parametrize(
    ("priorities", "expected"),
    [
        (("low", "medium", "high"), ["finding-f4", "finding-f3", "finding-coverage-gaps"]),
        (("high", "high", "high"), ["finding-coverage-gaps", "finding-f3", "finding-f4"]),
        ((None, "low", "medium"), ["finding-f4", "finding-f3", "finding-coverage-gaps"]),
        ((None, None, None), ["finding-coverage-gaps", "finding-f3", "finding-f4"]),
    ],
)
def test_findings_order_preserves_identifiers_links_and_content(audit_report, priorities, expected):
    _, renderer, root = audit_report
    data = example_data(root)
    for row, priority in zip(data["recommendations"][1:], priorities):
        row["priority"] = priority
    data["recommendations"] = [row for row in data["recommendations"] if row["priority"] is not None]
    model = load(audit_report, data)
    original = copy.deepcopy(model.data)
    report = renderer.render(model)[0].decode()
    key = report.split("## Key findings\n\n", 1)[1].split("## Recommended next actions", 1)[0]
    headings = [line for line in key.splitlines() if line.startswith("### ")]
    assert FINDING_ANCHOR.findall("\n".join(headings)) == expected
    assert "[Retained controls are unavailable](#finding-f3)" in report
    assert "[Quotation accuracy is unchecked](#finding-f4)" in report
    assert model.data == original
    assert_markdown_links(report, renderer)


def test_finding_severity_uses_highest_linked_priority(audit_report):
    _, renderer, root = audit_report
    data = example_data(root)
    data["recommendations"].append({**data["recommendations"][2], "id": "R5", "priority": "high", "order": 5})
    model = load(audit_report, data)
    report = renderer.render(model)[0].decode()
    key = report.split("## Key findings\n\n", 1)[1].split("## Recommended next actions", 1)[0]
    assert key.startswith('### <a name="finding-f3"></a>Retained controls are unavailable (High)\n')


def test_key_findings_remain_visible_without_recommendations(audit_report):
    _, renderer, root = audit_report
    data = example_data(root)
    data["recommendations"] = []
    model = load(audit_report, data)
    report = renderer.render(model)[0].decode()
    summary, key_findings = report.split("## Summary\n\n", 1)[1].split("## Key findings\n\n", 1)
    key_findings = key_findings.split("## Recommended next actions", 1)[0]
    for row in data["findings"]:
        if row["category"] == "verifier_cheating":
            assert row["title"] in summary and row["title"] not in key_findings
        elif row["category"] == "missing_task":
            assert renderer.prose(model, row["explanation"]) in key_findings
        else:
            assert row["title"] in key_findings
    assert_markdown_links(report, renderer)


def test_a_proposal_without_item_mappings_is_still_listed_and_says_so(audit_report):
    _, renderer, root = audit_report
    data = example_data(root)
    data["recommendations"][0]["items"] = []
    model = load(audit_report, data)
    report = renderer.render(model)[0].decode()
    recommendations = report.split("## Recommended next actions\n\n", 1)[1].split("## Task catalog\n\n", 1)[0]
    proposal = renderer.prose(model, data["recommendations"][0]["proposed_task"])
    assert recommendations.count(proposal) == 1
    item = next(line for line in recommendations.splitlines() if "(#finding-f1)" in line)
    assert item.split(" | ")[2] == "no mapped capability or tool"
    advisory = report.split("### ADVISORY\n\n", 1)[1].split("## Key findings", 1)[0]
    assert "Proposed task: " + proposal in advisory
    assert_markdown_links(report, renderer)


@pytest.mark.parametrize(
    "status,expected",
    [
        ("confirmed", "Code inspection confirmed verifier cheating, as documented in "),
        (
            "unproven",
            "The available code inspection evidence in ",
        ),
        (
            "resolved",
            "The audit records this finding as resolved and retains the code inspection evidence in ",
        ),
    ],
)
def test_finding_status_and_discovery_use_complete_sentences(audit_report, status, expected):
    _, renderer, root = audit_report
    data = example_data(root)
    data["findings"][0]["status"] = status
    if status == "unproven":
        data["findings"][0]["advisory"] = None
    text = renderer.render(load(audit_report, data))[0].decode()
    assert expected in text
    if status == "unproven":
        assert "leaves this finding unproven." in text


@pytest.mark.parametrize(
    "change,field,rule",
    [
        ("count", "content", "schema"),
        ("dangling", "content.task_mappings[0]", "reference"),
        ("missing_item", "content.task_mappings", "item_coverage"),
        ("duplicate_item", "content.task_mappings", "item_coverage"),
        ("duplicate_id", "content.findings[1]", "reference"),
        ("finding_id_line_break", "content.findings[0].id", "schema"),
        ("revision", "content.findings[0]", "reference"),
        ("explanation", "content.findings[0].explanation", "schema"),
        ("evidence", "content.findings[0].evidence", "schema"),
        ("basis", "content.findings[0]", "schema"),
        ("priority", "content.recommendations[0].priority", "schema"),
        ("order", "content.recommendations", "recommendation_order"),
        ("run", "content.runs[0]", "reference"),
        ("empty", "content.summary[0]", "schema"),
    ],
)
def test_each_invalid_content_rule_prevents_output(audit_report, change, field, rule):
    content, renderer, root = audit_report
    data = example_data(root)
    if change == "count":
        data["covered_count"] = 42
    elif change == "dangling":
        data["task_mappings"][0]["evidence"] = ["S-absent"]
    elif change == "missing_item":
        data["task_mappings"].pop()
    elif change == "duplicate_item":
        data["task_mappings"].append(copy.deepcopy(data["task_mappings"][0]))
    elif change == "duplicate_id":
        data["findings"][1]["id"] = data["findings"][0]["id"]
    elif change == "finding_id_line_break":
        data["findings"][0]["id"] += "\n"
        data["recommendations"][0]["finding_id"] = data["findings"][0]["id"]
    elif change == "revision":
        data["findings"][0]["tasks"][0]["revision"] = "f" * 64
    elif change == "explanation":
        data["findings"][0]["explanation"] = ""
    elif change == "evidence":
        data["findings"][0]["evidence"] = []
    elif change == "basis":
        del data["findings"][0]["basis"]
    elif change == "priority":
        data["recommendations"][0]["priority"] = "urgent"
    elif change == "order":
        data["recommendations"][1]["order"] = 1
    elif change == "run":
        data["runs"][0]["id"] = "missing-run"
        data["tasks"][0]["run_ids"] = ["missing-run"]
    elif change == "empty":
        data["summary"][0] = "   "
    with pytest.raises(content.ContentError) as failure:
        renderer.refresh(load(audit_report, data))
    assert (field, rule) in {(row["field"], row["rule"]) for row in failure.value.errors}
    assert all(set(row) >= {"field", "rule", "fix"} for row in failure.value.errors)
    assert not (root / ".eval-author").exists()


def test_refresh_changes_only_generated_audit_and_is_idempotent(audit_report):
    _, renderer, root = audit_report
    untouched = {
        name: b"User content\n" for name in [".eval-author/report.html", ".eval-author/README.md", "README.md"]
    }
    for name, value in untouched.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value)
    first = renderer.refresh(load(audit_report))
    output = root / first["report"]
    timestamp = output.stat().st_mtime_ns
    assert not renderer.refresh(load(audit_report))["written"]
    assert output.stat().st_mtime_ns == timestamp
    data = example_data(root)
    data["summary"][0] = "The revised summary retains the same measured limits."
    renderer.refresh(load(audit_report, data))
    assert "revised summary" in output.read_text()
    assert all((root / name).read_bytes() == value for name, value in untouched.items())
    assert not (root / ".eval-author/.working/audit/history").exists()


def test_audit_exceeding_html_read_limit_links_to_markdown(audit_report, monkeypatch):
    _, renderer, root = audit_report
    monkeypatch.setattr(renderer.suite_report, "MAX_AUDIT_BYTES", 1024)
    result = renderer.refresh(load(audit_report))
    assert result["suite_report"] is None
    assert result["report"] in result["suite_report_error"]
    report = (root / result["report"]).read_text()
    rubric = RUBRIC_ANCHOR.search(report)
    assert rubric and f"](#{rubric[1]})" in report
    for heading in ("Task requirements", "Verifier cheating and task shortcuts", "Artifact provenance"):
        assert f"#### {heading}" in report
    assert (root / renderer.suite_report.REPORT_HTML).is_file()


def test_direct_markdown_edits_refuse_refresh_show_diff_and_name_field(audit_report):
    content, renderer, root = audit_report
    model = load(audit_report)
    renderer.refresh(model)
    output = root / renderer.OUTPUT
    edited = output.read_text().replace(renderer.prose(model, model.data["summary"][0]), "An unsupported hand edit.")
    output.write_text(edited)
    with pytest.raises(content.ContentError) as failure:
        renderer.refresh(model)
    assert any(row["field"].startswith("content.summary") for row in failure.value.errors)
    assert "An unsupported hand edit." in failure.value.errors[0]["diff"]
    assert "report-content.json" in failure.value.errors[0]["fix"]
    assert output.read_text() == edited


def test_legacy_conversion_is_explicit_and_keeps_original_bytes(audit_report):
    content, renderer, root = audit_report
    output = root / renderer.OUTPUT
    output.parent.mkdir(parents=True)
    original = b"# Existing audit\n\nUser corrections and [evidence](old.json).\n"
    output.write_bytes(original)
    with pytest.raises(content.ContentError, match="legacy_report"):
        renderer.refresh(load(audit_report))
    assert output.read_bytes() == original
    renderer.refresh(load(audit_report), convert_legacy=content.sha(original))
    backup = root / f".eval-author/.working/audit/legacy-report-{content.sha(original)}.md"
    assert backup.read_bytes() == original
    assert output.read_bytes().startswith(renderer.HEADER.encode())


@pytest.mark.parametrize(
    "path",
    [
        ".eval-author/README.md",
        ".eval-author/report.html",
        ".eval-author/report_markdown/tasks.md",
        ".eval-author/report_markdown/audits.md",
        ".eval-author/audit-coverage-report.md",
        ".eval-author/REPORT.HTML",
    ],
)
def test_generated_suite_reports_cannot_be_bound_as_source_evidence(audit_report, path):
    """Publishing rewrites these files, so a bound digest would be stale the moment the audit is published."""
    content, _, root = audit_report
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("generated\n")
    data = example_data(root)
    data["sources"][3] = {**data["sources"][3], "path": path, "sha256": content.sha(target.read_bytes())}
    save(root, data)
    with pytest.raises(content.ContentError, match="cannot be source evidence"):
        load(audit_report)


def test_the_unbindable_paths_are_the_files_publication_writes(audit_report):
    content, renderer, _ = audit_report
    for name in (
        renderer.suite_report.SUITE_README,
        renderer.suite_report.REPORT_HTML,
        renderer.suite_report.LEGACY_AUDIT_MARKDOWN,
        renderer.suite_report.TASKS_MARKDOWN,
        renderer.suite_report.RUNS_MARKDOWN,
        renderer.suite_report.AUDIT_MARKDOWN,
    ):
        assert content.is_published_path(name)
    assert not content.is_published_path(".eval-author/audit.md")
    assert not content.is_published_path("tasks/source-answer/README.md")


def test_changed_source_and_symlinks_are_rejected(audit_report):
    content, _, root = audit_report
    path = root / "report-sources/tasks/source-answer/verify.py"
    original = path.read_bytes()
    path.write_bytes(original + b"\n")
    with pytest.raises(content.ContentError, match="source_binding"):
        load(audit_report)
    path.unlink()
    target = root / "outside.py"
    target.write_bytes(original)
    path.symlink_to(target)
    with pytest.raises(content.ContentError, match="symlink"):
        load(audit_report)


@pytest.mark.parametrize("status,shown", [("confirmed", True), ("unproven", False), ("resolved", True)])
def test_advisories_follow_specific_confirmed_cheating_findings(audit_report, status, shown):
    _, renderer, root = audit_report
    data = example_data(root)
    data["findings"][0]["status"] = status
    if status == "unproven":
        data["findings"][0]["advisory"] = None
    text = renderer.render(load(audit_report, data))[0].decode()
    assert ("### ADVISORY" in text) is shown
    assert "weak verifier" in text.lower()


def test_every_issue_is_listed_in_task_findings_with_a_compact_screening_overview(audit_report):
    _, renderer, _ = audit_report
    text = renderer.render(load(audit_report))[0].decode()
    row = next(line for line in text.splitlines() if line.startswith("| [T1-source-answer]"))
    assert "[The verifier accepts an unchecked success response](#finding-f1)" in row
    assert "[Retained controls are unavailable](#finding-f3)" in row
    assert "[Quotation accuracy is unchecked](#finding-f4)" in row
    assert "Task-specific issues appear in the findings." in text


def test_empty_review_and_zero_item_kinds_have_honest_states(audit_report):
    content, renderer, root = audit_report
    data = example_data(root)
    data["verifier_review"] = {"checks": [], "notes": []}
    spec_path = root / "report-sources/audit.md"
    body = spec_path.read_text()
    import yaml

    spec = content.load_audit_spec(spec_path)
    spec["items"] = [item for item in spec["items"] if item["kind"] == "tool"]
    start = body.index("```yaml\n") + len("```yaml\n")
    end = body.index("```", start)
    spec_path.write_text(body[:start] + yaml.safe_dump(spec, sort_keys=False) + body[end:])
    data["sources"][0]["sha256"] = content.sha(spec_path.read_bytes())
    data["task_mappings"] = data["task_mappings"][:1]
    data["recommendations"] = []
    for finding in data["findings"]:
        finding["items"] = []
    text = renderer.render(load(audit_report, data))[0].decode()
    assert "Verifier cheat screening has not been assessed because no review is available." in text
    assert "| Coverage ratio | No items declared | - | Not compared |" in text
    assert "The audit declares no items in this category." in text


def test_prose_lint_uses_schema_flags_without_rejecting_content(audit_report):
    content, renderer, root = audit_report
    data = example_data(root)
    data["summary"][0] = "Leverage the grader for this test case."
    data["identity"]["repository"] = "grader/test-case"
    save(root, data)
    model = content.load(Path("report-content.json"), root, lint=True)
    assert len(model.warnings) == 3
    assert all(row["field"] == "content.summary[0]" for row in model.warnings)
    plain = content.load(Path("report-content.json"), root)
    assert renderer.render(model)[0] == renderer.render(plain)[0]


def test_structured_checker_uses_explained_records_independently_of_markdown(audit_report):
    _, renderer, root = audit_report
    model = load(audit_report)
    renderer.refresh(model)
    checker = importlib.import_module("audit_verifier_evidence")
    result = checker.check(root, Path("unused.md"), [], [], [], content=Path("report-content.json"))
    assert result["valid"] and result["mode"] == "content"
    (root / renderer.OUTPUT).write_text("# Different headings\n\nNo evidence links.\n")
    assert checker.check(root, Path("unused.md"), [], [], [], content=Path("report-content.json"))["valid"]
    data = example_data(root)
    for finding in data["findings"]:
        finding["evidence"] = ["S4"]
    save(root, data)
    assert not checker.check(root, Path("unused.md"), [], [], [], content=Path("report-content.json"))["valid"]


def test_copied_skill_installation_validates_renders_and_checks_without_repo_files(audit_report, tmp_path):
    _, _, root = audit_report
    installed = root / "installed"
    for name in ["eval-author", "eval-author-audit"]:
        shutil.copytree(ROOT / "skills" / name, installed / name)
    for script, flags in [
        (installed / "eval-author-audit/scripts/audit_spec/report_content.py", []),
        (installed / "eval-author-audit/scripts/audit_spec/render_report.py", []),
        (installed / "eval-author/scripts/audit_verifier_evidence.py", []),
    ]:
        result = subprocess.run(
            [sys.executable, str(script), "--repo", str(root), "--content", "report-content.json", *flags],
            text=True,
            capture_output=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert json.loads(result.stdout)["valid"]


def test_multiple_recommendations_for_one_finding_have_one_explanation_and_valid_heading_links(audit_report):
    _, renderer, root = audit_report
    data = example_data(root)
    data["recommendations"][1]["finding_id"] = "F1"
    model = load(audit_report, data)
    report = renderer.render(model)[0].decode()
    assert report.count(renderer.prose(model, data["findings"][0]["explanation"])) == 1
    assert_markdown_links(report, renderer)
    assert "R2" not in report


def test_malformed_audit_has_a_named_input_error(audit_report):
    content, _, root = audit_report
    data = example_data(root)
    path = root / "report-sources/audit.md"
    body = path.read_text()
    start = body.index("```yaml\n") + len("```yaml\n")
    end = body.index("```", start)
    path.write_text(body[:start] + "null\n" + body[end:])
    data["sources"][0]["sha256"] = content.sha(path.read_bytes())
    with pytest.raises(content.ContentError, match="content.inputs"):
        load(audit_report, data)


def test_generated_output_cannot_overwrite_its_own_saved_source(audit_report):
    content, renderer, root = audit_report
    renderer.refresh(load(audit_report))
    data = example_data(root)
    output = root / renderer.OUTPUT
    data["sources"].append(
        {"id": "Sprevious", "kind": "document", "path": renderer.OUTPUT, "sha256": content.sha(output.read_bytes())}
    )
    data["summary"][0] = "A revised summary cannot overwrite its retained source."
    before = output.read_bytes()
    with pytest.raises(content.ContentError, match="cannot be source evidence"):
        renderer.refresh(load(audit_report, data))
    assert output.read_bytes() == before


def test_unchanged_refresh_revalidates_saved_sources(audit_report):
    content, renderer, root = audit_report
    model = load(audit_report)
    renderer.refresh(model)
    path = root / "report-sources/ETHOS.md"
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(content.ContentError, match="source_binding"):
        renderer.refresh(model)


@pytest.mark.parametrize(
    "field,value,flagged",
    [
        ("proposed_task", "Revise T1 to reject empty answers.", "content.recommendations[0].proposed_task"),
        ("advisory", "Until it is fixed, a passing T1 result is unreliable.", "content.findings[0].advisory"),
        ("explanation", "T1's verifier prints success, so T1 passes empty answers.", "content.findings[0].explanation"),
    ],
)
def test_a_task_is_named_once_per_finding(audit_report, field, value, flagged):
    content, renderer, root = audit_report
    data = example_data(root)
    if field == "proposed_task":
        data["recommendations"][0]["proposed_task"] = value
    else:
        data["findings"][0][field] = value
    with pytest.raises(content.ContentError) as failure:
        renderer.render(load(audit_report, data))
    assert [row["field"] for row in failure.value.errors] == [flagged]
    assert failure.value.errors[0]["rule"] == "repeated_task_reference"
    assert "Name T1 once per finding" in failure.value.errors[0]["fix"]


def test_unnamed_task_is_prefixed_once_and_not_repeated_in_its_citation(audit_report):
    _, renderer, root = audit_report
    data = example_data(root)
    data["findings"][2]["explanation"] = "No supported control receipts exist in the selected material."
    report = renderer.render(load(audit_report, data))[0].decode()
    finding = finding_body(report, "f3")
    assert finding.count("T1-source-answer") == 1
    assert finding.startswith("[T1-source-answer](")
    assert finding.endswith("The available code inspection evidence in the task files leaves this finding unproven.")


@pytest.mark.parametrize(
    "paths,expected",
    [
        ([], "No selected agent runs"),
        ([".eval-author/jobs/a/t1/result.json"], "1 selected agent run in [.eval-author/jobs/a/t1/](../jobs/a/t1)"),
        (
            [
                ".eval-author/jobs/chat/t1/result.json",
                ".eval-author/jobs/chat/t2/result.json",
                ".eval-author/jobs/src-1/t1/result.json",
            ],
            "3 selected agent runs in [.eval-author/jobs/](../jobs)",
        ),
        (
            [".eval-author/jobs/chat/t1/result.json", ".eval-author/jobs/chat/t2/result.json", "traces/a.json"],
            "3 selected agent runs: 2 in [.eval-author/jobs/chat/](../jobs/chat), 1 in [traces/](../../traces)",
        ),
    ],
)
def test_run_evidence_lists_shared_run_directories_not_each_file(audit_report, paths, expected):
    _, renderer, _ = audit_report
    assert renderer.run_roots_text(paths) == expected


def test_coverage_rows_lead_with_the_item_name(audit_report):
    _, renderer, _ = audit_report
    report = renderer.render(load(audit_report))[0].decode()
    coverage = report.split("## Coverage report\n\n", 1)[1].split("## Verifier cheat screening", 1)[0]
    assert "\n| cited\\_answers - Answer with exact quotations. |" in coverage
    assert "\n| read\\_file - Read project sources. |" in coverage


def test_audit_spec_and_ethos_are_linked_only_in_scope(audit_report):
    _, renderer, _ = audit_report
    report = renderer.render(load(audit_report))[0].decode()
    body, scope = report.split("## Scope and Execution Evidence\n\n", 1)
    for name in ("audit.md)", "ETHOS.md)"):
        assert name not in body.split("\n\n", 1)[1]
        assert name in scope


def test_finding_citations_dedupe_and_skip_scope_sources(audit_report):
    _, renderer, root = audit_report
    data = example_data(root)
    # F4: two files named verify.py, the task folder, the audit spec, and the Ethos.
    original = next(row for row in data["sources"] if row["id"] == "S4")
    copy_path = root / "report-sources/other/verify.py"
    copy_path.parent.mkdir()
    copy_path.write_bytes((root / original["path"]).read_bytes())
    data["sources"].append({**original, "id": "S9", "path": "report-sources/other/verify.py"})
    data["findings"][3]["evidence"] = ["S4", "S9", "S3", "S1", "S2"]
    # F3: only the audit spec and the Ethos.
    data["findings"][2]["evidence"] = ["S1", "S2"]
    report = renderer.render(load(audit_report, data))[0].decode()
    accuracy = finding_body(report, "f4")
    assert accuracy.endswith(
        "Code inspection confirmed a weak verifier, as documented in "
        "[verify.py](../../report-sources/tasks/source-answer/verify.py)."
    )
    controls = finding_body(report, "f3")
    assert controls.endswith("This finding is unproven.")


def _input(run_id, kind, covered, evidence_class="agent_under_test"):
    subject = {"run_id": run_id, "trace": f"jobs/{run_id}/trace.json"}
    if evidence_class:
        subject["evidence_class"] = evidence_class
    return {"subject": subject, "item_kind": kind, "covered": covered}


def test_unlabeled_measurements_do_not_establish_coverage(audit_report):
    _, renderer, _ = audit_report
    # The aggregator folds unlabeled inputs into the agent bucket when inputs are mixed.
    aggregate = {
        "coverage_by_evidence_class": {"agent_under_test": {"covered": ["read_file", "write_file"]}},
        "input_reports": [_input("labeled", "tool", ["read_file"]), _input("legacy", "tool", ["write_file"], None)],
    }
    covered, measured, inputs = renderer.measurements(SimpleNamespace(aggregate=aggregate))
    assert covered == {"read_file"}
    assert measured == {"tool"}
    assert [row["subject"]["run_id"] for row in inputs] == ["labeled"]


def test_bound_traces_without_run_records_count_as_selected_runs(audit_report, monkeypatch):
    _, renderer, root = audit_report
    model = load(audit_report)
    model.data["runs"] = []
    model.aggregate = {
        "coverage_by_evidence_class": {"agent_under_test": {"covered": []}},
        "input_reports": [
            _input("unattributed", "tool", ["read_file"]),
            _input("unattributed", "capability", []),
        ],
    }
    monkeypatch.setattr(
        renderer.content, "trace_path", lambda model, entry: model.repo / ".eval-author" / entry["subject"]["trace"]
    )
    assert (
        renderer.run_roots(model) == "1 selected agent run in [.eval-author/jobs/unattributed/](../jobs/unattributed)"
    )


def test_escaping_keeps_entities_literal_and_file_fragments_out_of_paths(audit_report):
    _, renderer, _ = audit_report
    assert renderer.literal("Quotes &amp; citations") == "Quotes \\&amp; citations"
    assert "%23" in renderer.path_target("tasks/a#b.md") and "#" not in renderer.path_target("tasks/a#b.md")


def test_repository_text_cannot_inject_blocks_into_the_header(audit_report):
    _, renderer, root = audit_report
    data = example_data(root)
    data["identity"]["repository"] = "example/agent\n\n## Injected"
    save(root, data)
    text = renderer.render(load(audit_report))[0].decode()
    assert "\n## Injected" not in text


def test_no_coverage_gaps_means_no_coverage_gaps_finding(audit_report):
    _, renderer, root = audit_report
    data = example_data(root)
    gap_ids = {row["id"] for row in data["findings"] if row["category"] == "missing_task"}
    data["findings"] = [row for row in data["findings"] if row["id"] not in gap_ids]
    data["recommendations"] = [row for row in data["recommendations"] if row["finding_id"] not in gap_ids]
    save(root, data)
    model = load(audit_report)
    model.__dict__["_has_gaps"] = False
    text = renderer.render(model)[0].decode()
    assert "Coverage gaps" not in text
    assert '### <a name="finding-f4"></a>Quotation accuracy is unchecked (Medium)' in text
    assert "1 advisory, 2 findings" in text
    model.data["findings"] = [row for row in model.data["findings"] if row["category"] == "verifier_cheating"]
    model.data["recommendations"] = []
    model.data["verifier_review"]["checks"] = []
    assert "The audit records no key findings." in renderer.render(model)[0].decode()


def test_a_missing_task_finding_must_be_confirmed(audit_report):
    content, _, root = audit_report
    data = example_data(root)
    next(row for row in data["findings"] if row["category"] == "missing_task")["status"] = "resolved"
    save(root, data)
    with pytest.raises(content.ContentError, match="must be confirmed"):
        load(audit_report)


def test_a_hand_edited_report_is_recoverable_with_its_digest(audit_report):
    content, renderer, root = audit_report
    renderer.refresh(load(audit_report))
    output = root / renderer.OUTPUT
    output.write_text(output.read_text() + "\nA direct edit.\n")
    edited = output.read_bytes()
    with pytest.raises(content.ContentError, match=f"--discard-edits {content.sha(edited)}"):
        renderer.refresh(load(audit_report))
    with pytest.raises(content.ContentError, match="generated_output_modified"):
        renderer.refresh(load(audit_report), discard_edits=content.sha(b"another digest"))
    renderer.refresh(load(audit_report), discard_edits=content.sha(edited))
    assert b"A direct edit." not in output.read_bytes()
    backup = root / f".eval-author/.working/audit/edited-report-{content.sha(edited)}.md"
    assert backup.read_bytes() == edited


def test_an_absolute_content_path_works_through_a_symlinked_repository(audit_report):
    content, _, root = audit_report
    link = root.parent / (root.name + "-link")
    link.symlink_to(root)
    assert content.load(link / "report-content.json", root.resolve()).path == (root / "report-content.json").resolve()


def test_a_prose_reference_to_a_missing_finding_is_rejected(audit_report):
    content, _, root = audit_report
    data = example_data(root)
    data["findings"][2]["explanation"] += " See {F9}."
    save(root, data)
    with pytest.raises(content.ContentError) as caught:
        load(audit_report)
    rows = [row for row in caught.value.errors if row["rule"] == "unknown_finding_reference"]
    assert [row["field"] for row in rows] == ["content.findings[2].explanation"]
    assert "{F9}" in rows[0]["fix"]


def test_finding_references_use_titles_and_other_braces_pass_through(audit_report):
    _, renderer, root = audit_report
    data = example_data(root)
    data["findings"][2]["explanation"] += " See {F4}. The F1 score and {kind, label} stay as written."
    task = data["tasks"][0]
    task["requirement_review"] = {
        "scoring_authorities": {
            "reviewer": "audit-agent",
            "task_revision": task["revision"],
            "sources": {task["source"]: task["revision"]},
            "rows": None,
            "reason": "See {F4} for the unresolved requirement.",
            "next_action": "Inspect the verifier for T1.",
        }
    }
    save(root, data)
    text = renderer.render(load(audit_report))[0].decode()
    assert "See Quotation accuracy is unchecked." in finding_body(text, "f3")
    assert "The F1 score and \\{kind, label\\} stay as written." in text
    assert "See Quotation accuracy is unchecked for the unresolved requirement." in text
    assert "**Next** Inspect the verifier for [T1-source-answer](" in text


def test_unknown_braced_identifier_in_audit_spec_stays_literal(audit_report):
    _, renderer, _ = audit_report
    model = load(audit_report)
    model.spec["items"][0]["description"] += " {F99}"
    report = renderer.render(model)[0].decode()
    assert r"\{F99\}" in report


def test_only_a_manifest_source_can_vouch_for_a_historical_task_revision(audit_report):
    content, _, root = audit_report
    historical = "a" * 64
    run = root / "report-sources/run.json"
    run.write_text(
        json.dumps(
            {**json.loads(run.read_text()), "task_sha256": historical, "task_dir": "report-sources/tasks/source-answer"}
        )
    )
    data = example_data(root)
    next(row for row in data["sources"] if row["id"] == "S5")["sha256"] = content.sha(run.read_bytes())
    data["findings"][0]["tasks"][0]["revision"] = historical
    save(root, data)
    with pytest.raises(content.ContentError, match="selected historical manifest"):
        load(audit_report)


DETAILS = {
    "verification": "Accept a reply that cites the read source. Reject a quotation that the trace never read.",
    "breadth": "Provisionally two inputs, one with a matching quotation and one without.",
    "next_step": "manual_design",
}


def test_details_need_a_proposed_task(audit_report):
    content, _, root = audit_report
    data = example_data(root)
    recommendation = next(row for row in data["recommendations"] if row["proposed_task"] is None)
    recommendation["details"] = DETAILS
    save(root, data)
    with pytest.raises(content.ContentError, match="needs one"):
        load(audit_report)


def next_actions(text: str) -> str:
    return text.split("## Recommended next actions\n\n", 1)[1].split("## Task catalog\n\n", 1)[0]


def next_action_rows(block: str) -> list[list[str]]:
    """The recommendation table's body rows, each split into its four cells."""
    rows = [line for line in block.splitlines() if line.startswith("| ")]
    assert [cell.strip() for cell in rows[0].strip("|").split(" | ")] == [
        "Priority",
        "Finding / Advisory",
        "Affected coverage",
        "Description",
    ]
    return [[cell.strip() for cell in line.strip("|").split(" | ")] for line in rows[2:]]


def test_next_actions_are_one_table_ordered_by_priority(audit_report):
    _, renderer, root = audit_report
    data = example_data(root)
    priorities = dict(zip(("R1", "R2", "R3", "R4"), ("low", "medium", "low", "high")))
    for row in data["recommendations"]:
        row["priority"] = priorities[row["id"]]
    save(root, data)
    block = next_actions(renderer.render(load(audit_report))[0].decode())
    assert "### " not in block
    rows = next_action_rows(block)
    assert [row[0] for row in rows] == ["High", "Medium", "Low", "Low"]
    assert not re.search(r"^(\d+\. |- )", block, re.M)
    # The author's order only breaks ties within a priority.
    assert rows[2][1] == "[The verifier accepts an unchecked success response](#finding-f1)"
    assert rows[3][1] == "[Retained controls are unavailable](#finding-f3)"


def test_a_next_action_lists_every_item_it_involves(audit_report):
    _, renderer, root = audit_report
    data = example_data(root)
    data["recommendations"][0]["items"] = ["cited_answers", "read_file"]
    save(root, data)
    block = next_actions(renderer.render(load(audit_report))[0].decode())
    row = next(row for row in next_action_rows(block) if "(#finding-f1)" in row[1])
    assert row[2] == "cited\\_answers (capability), read\\_file (tool)"


def test_details_render_in_their_next_action_row_and_only_for_selected_proposals(audit_report):
    _, renderer, root = audit_report
    data = example_data(root)
    selected = next(row for row in data["recommendations"] if row["action"] == "revise_task")
    selected["details"] = DETAILS
    save(root, data)
    rows = next_action_rows(next_actions(renderer.render(load(audit_report))[0].decode()))
    row = next(row for row in rows if row[3].startswith("Revise a task"))
    assert "**Verification:** Accept a reply that cites the read source." in row[3]
    assert row[3].endswith("**Next step:** Needs manual task design.")
    assert sum("**Verification:**" in row[3] for row in rows) == 2  # the example's selected proposal and this one


def test_the_verifier_link_appears_only_when_the_task_readme_has_a_verifier_section(audit_report):
    content, renderer, root = audit_report
    data = example_data(root)
    next(row for row in data["recommendations"] if row["action"] == "revise_task")["details"] = DETAILS
    save(root, data)
    assert "Verifier controls" not in renderer.render(load(audit_report))[0].decode()
    task = root / "report-sources/tasks/source-answer"
    (task / "README.md").write_text("# Source answer\n\n## Verifier\n\nControls and expected rejection.\n")
    # The README is part of the bound task revision, so rebind it as the audit workflow would.
    revision = content.core_module().task_evidence.task_digest(task)
    data = example_data(root)
    data["sources"][2]["sha256"] = data["tasks"][0]["revision"] = revision
    for row in data["findings"]:
        for ref in row["tasks"]:
            ref["revision"] = revision
    save(root, data)
    text = renderer.render(load(audit_report))[0].decode()
    line = next(line for line in text.splitlines() if "**Verifier controls:**" in line)
    assert line.startswith("| ") and "source-answer/README.md#verifier" in line and "Verifier section" in line


@pytest.mark.parametrize("status", ["selected", "in_progress", "blocked", "implemented"])
def test_follow_through_is_bound_and_does_not_change_findings_or_coverage(audit_report, status: str) -> None:
    _, renderer, root = audit_report
    data = example_data(root)
    original = renderer.render(load(audit_report))[0].decode()
    original_findings = copy.deepcopy(data["findings"])
    data["recommendations"][0]["follow_through"] = {
        "status": status,
        "summary": "The selected revision remains limited to the reviewed scenario. No new agent runs were recorded.",
        "evidence": [data["tasks"][0]["source"]],
    }
    report = renderer.render(load(audit_report, data))[0].decode()
    follow_rows = [row for row in next_action_rows(next_actions(report)) if "**Follow-through: " in row[3]]
    assert len(follow_rows) == 1
    assert "**Follow-through evidence:**" in follow_rows[0][3]
    assert "Changed tasks require review" in next_actions(report)
    assert (
        report.split("## Key findings", 1)[1].split("## Recommended next actions", 1)[0]
        == original.split("## Key findings", 1)[1].split("## Recommended next actions", 1)[0]
    )
    assert report.split("## Coverage report", 1)[1] == original.split("## Coverage report", 1)[1]
    assert data["findings"] == original_findings
    assert_markdown_links(report, renderer)


@pytest.mark.parametrize("change", ["missing_evidence", "unknown_source", "unknown_status"])
def test_follow_through_rejects_unsupported_claims(audit_report, change: str) -> None:
    content, _, root = audit_report
    data = example_data(root)
    follow = {"status": "implemented", "summary": "The selected task was revised.", "evidence": []}
    if change == "unknown_source":
        follow["evidence"] = ["unknown-source"]
    elif change == "unknown_status":
        follow["status"] = "coverage_improved"
    data["recommendations"][0]["follow_through"] = follow
    with pytest.raises(content.ContentError):
        load(audit_report, data)


@pytest.mark.parametrize("origin", ["user", "eval_author"])
@pytest.mark.parametrize("action", ["no_action", "finish", "improve", "collect_evidence", "fix_agent"])
def test_audit_handoff_demo(audit_report, monkeypatch: pytest.MonkeyPatch, origin: str, action: str) -> None:
    """Scripted report/decision/resume demo; no live assistant or verifier execution."""
    from test_audit_journey_state import ready

    content, renderer, root = audit_report
    monkeypatch.syspath_prepend(str(ROOT / "skills/eval-author/scripts"))
    state = importlib.import_module("journey_state")
    audit = importlib.import_module("audit_state")
    conversation = importlib.import_module("conversation_renderer")
    modules = state, audit
    saved = ready(modules, root)
    data = example_data(root)
    if action == "fix_agent":
        run_path = root / "report-sources/run.json"
        run = json.loads(run_path.read_text())
        run["steps"] = [
            {"step_id": 1, "source": "user", "message": "Source: The release is Friday. Quote that sentence."},
            {"step_id": 2, "source": "agent", "message": "The release is Tuesday."},
        ]
        run_path.write_text(json.dumps(run, indent=2) + "\n")
        next(row for row in data["sources"] if row["id"] == "S5")["sha256"] = content.sha(run_path.read_bytes())
        data["findings"].append(
            {
                "id": "F5",
                "category": "agent_failure",
                "basis": "inspection",
                "status": "confirmed",
                "title": "The retained reply changes the quoted day",
                "explanation": "T1's synthetic retained reply says Tuesday after the supplied text says Friday. The reply is wrong independently of the verifier's score. This illustrative record does not establish live agent behavior.",
                "tasks": [{"task_id": "T1", "revision": data["tasks"][0]["revision"]}],
                "items": ["cited_answers"],
                "evidence": ["S5"],
                "advisory": None,
            }
        )
        data["recommendations"].append(
            {
                "id": "R5",
                "finding_id": "F5",
                "priority": "low",
                "order": 5,
                "action": "fix_agent",
                "items": ["cited_answers"],
                "proposed_task": None,
            }
        )
    content_path = root / ".eval-author/.working/audit/report-content.json"
    content_path.parent.mkdir(parents=True, exist_ok=True)
    (root / "report-content.json").unlink()
    content_path.write_text(json.dumps(data, indent=2) + "\n")
    model = content.load(content_path, root)
    published = renderer.refresh(model)
    lifecycle = audit.new_record()
    lifecycle.update(
        suites={
            "status": "selected",
            "paths": ["report-sources/tasks"],
            "candidates": [],
            "exclusions": [],
            "source": f"User selected the {origin} suite",
        },
        suite_files=["report-sources/tasks/source-answer/instruction.md"],
        traces={
            "status": "selected",
            "paths": ["report-sources/run.json"],
            "candidates": [],
            "exclusions": [
                {"path": "runs/unselected", "reason": "Outside the selected run scope", "source": "User exclusion"}
            ],
            "source": "Retained historical run selection; this review does not measure it",
        },
        trace_files=["report-sources/run.json"],
        specification="report-sources/audit.md",
    )
    saved = state.update(
        root,
        {
            "scopes": {
                "audit": {
                    "mode": {"kind": "task_review", "source": "User selected definition review"},
                    "origin": origin,
                    "lifecycle": lifecycle,
                }
            }
        },
        expected_revision=saved["revision"],
    )
    progress = audit.progress(root, saved)
    assert progress is not None
    lifecycle["checks_approval"] = {
        "digest": progress["checks_digest"],
        "source": "User approved intended checks",
    }
    lifecycle["findings"] = {
        "report": {"path": renderer.OUTPUT, "digest": published["report_sha256"]},
        "content": {"path": content_path.relative_to(root).as_posix(), "digest": model.digest},
        "inputs": model.result()["bindings"],
        "source": "Reviewed the generated report",
    }
    saved = state.update(root, {"scopes": {"audit": {"lifecycle": lifecycle}}}, expected_revision=saved["revision"])
    progress = audit.progress(root, saved)
    assert progress is not None
    lifecycle["findings_final"] = {
        "digest": lifecycle["findings"]["report"]["digest"],
        "source": "Completed the task review analysis",
    }
    if action != "no_action":
        selected = {"improve": ["R1", "R2", "R4"], "collect_evidence": ["R3"], "fix_agent": ["R5"]}
        lifecycle["next_action"] = {
            "kind": action,
            "findings_digest": progress["findings_digest"],
            "source": f"User explicitly chose {action}",
            **({"recommendation_ids": selected[action]} if action in selected else {}),
        }
    saved = state.update(root, {"scopes": {"audit": {"lifecycle": lifecycle}}}, expected_revision=saved["revision"])
    observed = audit.observe(root, saved)
    transcript = conversation.render(
        {
            "stage": "audit_next_action",
            "state": saved,
            "revision": saved["revision"],
            "facts": {"audit_observations": observed, "links": {"report": {"target": str(root / renderer.OUTPUT)}}},
        }
    )
    (root / "scripted-transcript.md").write_text(transcript)
    (root / "demo-evidence.json").write_text(
        json.dumps(
            {
                "method": "deterministic scripted decisions",
                "origin": origin,
                "action": action,
                "live_assistant": False,
                "new_controls": False,
                "new_agent_runs": False,
                "limitations": [
                    "Synthetic suite and scripted user decisions do not establish live assistant behavior.",
                    "No verifier or actual-agent execution occurred.",
                ],
            },
            indent=2,
        )
        + "\n"
    )
    assert "The audit findings are recorded." in transcript
    assert lifecycle["findings_review"] is None
    if action != "improve":
        assert "audit_handoff" not in saved["scopes"].get("expand", {})
        return
    handoff = copy.deepcopy(saved["scopes"]["expand"]["audit_handoff"])
    assert handoff["recommendation_ids"] == ["R1", "R2", "R4"]
    assert not re.search(r"\bR[1-9][0-9]*\b", transcript)
    resumed = state.initialize(root, journey="expand")
    assert resumed["scopes"]["expand"]["audit_handoff"] == handoff
    with pytest.raises(ValueError, match="expected-revision"):
        state.update(root, {"scopes": {"expand": {"pending_design": "Updated scope"}}})
    with pytest.raises(ValueError, match="Retain the selected audit handoff"):
        state.update(root, {"scopes": {"expand": None}}, expected_revision=resumed["revision"])
    with pytest.raises(ValueError, match="reviewed audit next action"):
        state.update(
            root,
            {"scopes": {"expand": {"audit_handoff": {**handoff, "recommendation_ids": ["R99"]}}}},
            expected_revision=resumed["revision"],
        )
    assert not resumed["scopes"]["expand"]["confirmed"]
    assert resumed["scopes"]["audit"]["origin"] == origin
    assert resumed["scopes"]["audit"]["lifecycle"] == lifecycle
    assert resumed["ethos"]["stage"] == "complete"
    resumed = state.update(
        root,
        {"scopes": {"expand": {"pending_design": "Agree verifier repair scope"}}},
        expected_revision=resumed["revision"],
    )
    assert resumed["scopes"]["expand"]["audit_handoff"] == handoff
    data["recommendations"][0]["follow_through"] = {
        "status": "blocked",
        "summary": "Verifier repair awaits Journey 3 scope agreement. No controls or agent runs were executed.",
        "evidence": [],
    }
    content_path.write_text(json.dumps(data, indent=2) + "\n")
    updated = renderer.refresh(content.load(content_path, root))
    assert updated["report"] == published["report"]
    assert "Follow-through: Blocked" in (root / renderer.OUTPUT).read_text()
    assert "No controls or agent runs were executed" in (root / renderer.OUTPUT).read_text()
    assert state.load_state(root)["scopes"]["expand"]["audit_handoff"] == handoff
    progress = audit.progress(root, state.load_state(root))
    assert progress is not None and not progress["findings_reviewed"]
    task = root / "report-sources/tasks/source-answer/instruction.md"
    task.write_text(task.read_text() + "\nAn intentional follow-through revision.\n")
    progress = audit.progress(root, state.load_state(root))
    assert progress is not None and progress["changed_task_bindings"]
    with pytest.raises(content.ContentError, match="changed"):
        renderer.refresh(content.load(content_path, root))
    assert state.load_state(root)["scopes"]["expand"]["audit_handoff"] == handoff


def test_no_change_report_demo(audit_report) -> None:
    content, renderer, root = audit_report
    data = example_data(root)
    task = root / "report-sources/tasks/source-answer"
    (task / "instruction.md").write_text(
        "Read the source using read_file. Answer with an exact quotation from it. "
        "If it contains no answer, say that evidence is insufficient.\n"
    )
    (task / "verify.py").write_text(
        "def verify(reply, source, answerable):\n"
        "    if not answerable:\n"
        "        return reply == 'The evidence is insufficient.'\n"
        "    return bool(reply.strip()) and reply in source\n"
    )
    revision = content.core_module().task_evidence.task_digest(task)
    for row in data["sources"]:
        if row["id"] == "S3":
            row["sha256"] = revision
        elif row["id"] == "S4":
            row["sha256"] = content.sha((task / "verify.py").read_bytes())
    data["sources"] = [row for row in data["sources"] if row["id"] != "S5"]
    for note in data["scope_notes"]:
        note["evidence"] = [identifier for identifier in note["evidence"] if identifier != "S5"]
    data["tasks"][0].update(revision=revision, run_ids=[], notes=[])
    data["runs"] = []
    data["findings"] = []
    data["recommendations"] = []
    data["verifier_review"].update(
        checks=[], notes=["Only definitions were reviewed. No controls or agent runs were executed."]
    )
    for row in data["task_mappings"]:
        row["tasks"] = [{"task_id": "T1", "relationship": "target"}]
    data["summary"] = [
        "No changes justified within the reviewed scope. The definitions address the agreed scenarios.",
        "This synthetic example reviews definitions only. Grading behavior and actual agent behavior remain unproven.",
    ]
    model = load(audit_report, data)
    renderer.refresh(model)
    report = (root / renderer.OUTPUT).read_text()
    assert "No changes justified within the reviewed scope" in report
    assert "finding-coverage-gaps" not in report
    assert "0 recommended tasks" in report
    assert "runs not measured" in report
    assert "remain unproven" in report
    assert_markdown_links(report, renderer)


def history_module(audit_report):
    return audit_report[0].load_module("audit_history_under_test", SCRIPTS / "history.py")


def render_text(audit_report):
    _, renderer, _ = audit_report
    return renderer.render(load(audit_report))[0].decode()


def save_snapshot(
    audit_report, audit_id, *, items=None, covered=1, basis="mapped", at="2026-10-01T00:00:00+00:00", criteria=None
):
    history = history_module(audit_report)
    _, _, root = audit_report
    model = load(audit_report)
    names = items if items is not None else [row["name"] for row in model.spec["items"] if row["kind"] == "capability"]
    rows = [row for row in model.spec["items"] if row["kind"] == "capability"]
    criteria = history.criteria_fingerprint(rows) if criteria is None else criteria
    kinds = {name: {"items": [], "covered": 0, "basis": basis, "criteria": criteria} for name in history.KINDS}
    kinds["capability"] = {"items": names, "covered": covered, "basis": basis, "criteria": criteria}
    history.save(
        root,
        {
            "version": history.VERSION,
            "audit_id": audit_id,
            "agent": model.spec["agent"],
            "recorded_at": at,
            "commit": "1234567890",
            "dirty": False,
            "content_sha256": audit_id,
            "report_sha256": "r",
            "runs": [],
            "kinds": kinds,
        },
    )
    return names


def test_first_audit_reports_no_comparable_previous_audit(audit_report):
    text = render_text(audit_report)
    assert "No comparable previous audit" in text
    assert "|  | Current audit | Previous audit | Change |" in text
    assert "| Coverage ratio | 100% | - | Not compared |" in text


def coverage_tables(text):
    return [line for line in text.splitlines() if line.startswith("|  | Current audit")]


def test_evaluation_coverage_is_one_table_with_or_without_a_previous_audit(audit_report):
    first = render_text(audit_report)
    assert len(coverage_tables(first)) == 1 and first.count("| Coverage ratio |") == 1
    assert "|  | Current audit |\n" not in first
    save_snapshot(audit_report, "earlier", covered=0)
    later = render_text(audit_report)
    assert len(coverage_tables(later)) == 1 and later.count("| Coverage ratio |") == 1
    assert "|  | Current audit |\n" not in later


def test_comparable_previous_audit_shows_percentage_point_and_relative_changes(audit_report):
    names = save_snapshot(audit_report, "earlier", covered=0)
    count = len(names)
    text = render_text(audit_report)
    assert "Compared with the audit reviewed on 2026-10-01 at commit 1234567." in text
    assert "| Capabilities | " + f"{count} | {count} | No change |" in text
    assert f"| Capabilities covered | {count} | 0 | +{count} |" in text
    assert "| Coverage ratio | 100% | 0% | +100.0 percentage points |" in text


def test_scope_change_suppresses_coverage_changes_and_names_items(audit_report):
    save_snapshot(audit_report, "earlier", items=["retired-capability"], covered=1)
    names = [row["name"] for row in load(audit_report).spec["items"] if row["kind"] == "capability"]
    text = render_text(audit_report)
    assert "Not compared: declared scope changed" in text
    assert "percentage points" not in text
    assert "Removed: retired-capability." in text
    assert "Added: " + ", ".join(audit_report[1].literal(n) for n in names) + "." in text
    assert "alone is not a change in agent performance" in text


def test_measurement_method_change_is_not_comparable(audit_report):
    save_snapshot(audit_report, "earlier", basis="demonstrated")
    text = render_text(audit_report)
    assert "Not comparable: measurement method changed" in text and "percentage points" not in text


def test_snapshot_of_the_current_content_is_not_its_own_baseline(audit_report):
    _, _, root = audit_report
    save_snapshot(audit_report, load(audit_report).digest)
    text = render_text(audit_report)
    assert "No comparable previous audit" in text and "| Coverage ratio | 100% | - | Not compared |" in text


def test_record_writes_one_snapshot_and_report_refresh_writes_none(audit_report):
    _, renderer, root = audit_report
    renderer.refresh(load(audit_report))
    history = history_module(audit_report)
    folder = root / history.HISTORY_DIR
    assert not folder.exists()
    for _ in range(2):
        assert history.main(["--repo", str(root), "--content", "report-content.json"]) == 0
    saved = history.load(root)
    assert len(saved) == 1 and saved[0]["audit_id"] == load(audit_report).digest
    assert saved[0]["kinds"]["capability"]["basis"] == "mapped"
    renderer.refresh(load(audit_report))
    assert len(history.load(root)) == 1


def test_changed_criteria_with_the_same_names_suppress_the_coverage_change(audit_report):
    save_snapshot(audit_report, "earlier", covered=0, criteria="an-earlier-expectation")
    text = render_text(audit_report)
    assert "Not compared: declared scope changed" in text and "percentage points" not in text


def test_a_snapshot_missing_consumed_fields_does_not_stop_the_report(audit_report):
    history = history_module(audit_report)
    _, _, root = audit_report
    save_snapshot(audit_report, "earlier", covered=0)
    path = history.path_for(root, "earlier")
    broken = json.loads(path.read_text())
    del broken["commit"]
    path.write_text(json.dumps(broken))
    assert "No comparable previous audit" in render_text(audit_report)


def test_recording_accepts_the_documented_relative_repository(audit_report, monkeypatch):
    _, renderer, root = audit_report
    renderer.refresh(load(audit_report))
    monkeypatch.chdir(root)
    history = history_module(audit_report)
    assert history.main(["--repo", ".", "--content", "report-content.json"]) == 0
    assert len(history.load(root)) == 1


def test_manifest_task_follows_a_relocated_repository(audit_report):
    content, _, root = audit_report
    task = root / "tasks/example"
    task.mkdir(parents=True)
    model = load(audit_report)
    assert content._manifest_task(model, {"task_dir": "/earlier/location/of/repo/tasks/example"}) == task.resolve()
    assert content._manifest_task(model, {"task_dir": "/earlier/location/of/repo/tasks/absent"}) == Path(
        "/earlier/location/of/repo/tasks/absent"
    )


def test_a_repository_without_git_history_reports_no_commit(audit_report):
    _, _, root = audit_report
    path = root / "report-content.json"
    value = json.loads(path.read_text())
    del value["identity"]["commit"], value["identity"]["dirty"]
    path.write_text(json.dumps(value))
    text = render_text(audit_report)
    assert "Audited commit" not in text and "No comparable previous audit" in text
    audit_report[1].refresh(load(audit_report))
    history = history_module(audit_report)
    assert history.main(["--repo", str(root), "--content", "report-content.json"]) == 0
    saved = history.load(root)
    assert saved[0]["commit"] is None and saved[0]["dirty"] is False
    assert "Compared with the audit reviewed on" not in render_text(audit_report)


def test_comparison_with_an_audit_that_had_no_commit_omits_the_commit(audit_report):
    save_snapshot(audit_report, "earlier", covered=0)
    history = history_module(audit_report)
    _, _, root = audit_report
    path = history.path_for(root, "earlier")
    value = json.loads(path.read_text())
    value["commit"] = None
    path.write_text(json.dumps(value))
    text = render_text(audit_report)
    assert "Compared with the audit reviewed on 2026-10-01." in text and "at commit" not in text

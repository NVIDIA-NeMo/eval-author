# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import pytest
from test_audit_report_content import audit_report as audit_report
from test_audit_report_content import example_data, load, save

ACCESS = "provenance.task-artifact-access"
ROUTE = "provenance.grading-path"
DEPENDENCIES = "provenance.grading-dependency-access"


def _assessment(model):
    return {entry["criterion"]: entry for entry in model.provenance["T1"]}


def _bind_task(content, root, data):
    task_source = next(row for row in data["sources"] if row["kind"] == "task")
    task_path = root / task_source["path"]
    revision = content.core_module().task_evidence.task_digest(task_path)
    task_source["sha256"] = revision
    data["tasks"][0]["revision"] = revision
    for finding in data["findings"]:
        for task in finding["tasks"]:
            task["revision"] = revision
    return task_path


@pytest.fixture
def task_review(audit_report):
    content, _, root = audit_report
    data = example_data(root)
    data["runs"] = []
    data["tasks"][0]["run_ids"] = []
    data["scope_notes"][0]["evidence"].remove("S5")
    data["sources"] = [row for row in data["sources"] if row["kind"] != "run"]
    task = root / next(row["path"] for row in data["sources"] if row["kind"] == "task")
    (task / "tests").mkdir()
    (task / "tests/test.sh").write_text("# verifier fixture\n")
    _bind_task(content, root, data)
    save(root, data)
    return audit_report, data, task


def test_ordinary_task_review_publishes_provenance_and_resumes(task_review):
    fixture, _, _ = task_review
    content, renderer, root = fixture
    model = load(fixture)
    result = renderer.refresh(model)
    markdown = (root / result["report"]).read_text()
    html = (root / ".eval-author/report.html").read_text()
    assert "suite_report_error" not in result
    assert (
        markdown.index("## Task catalog")
        < markdown.index("## Artifact provenance")
        < markdown.index("## Coverage report")
    )
    assert [row["score"] for row in _assessment(model).values()] == [2]
    assert "| Task artifact access | 2 / 3 | E2 · Recorded |" in markdown
    assert "Coverage was not measured" in markdown
    assert "audit-artifact-provenance" in html
    assert "Task artifact access" in html
    assert "2 / 3" in html
    assert set(binding["path"] for binding in result["bindings"]) == {row["path"] for row in model.sources.values()}
    resumed = content.load(model.path, root)
    assert resumed.provenance == model.provenance
    assert renderer.refresh(resumed)["written"] is False


def test_missing_required_instruction_and_multistep_inventory(task_review):
    fixture, data, task = task_review
    content, _, root = fixture
    (task / "instruction.md").unlink()
    _bind_task(content, root, data)
    row = _assessment(load(fixture, data))[ACCESS]
    assert row["score"] == 0 and "instruction.md (missing)" in row["reason"]

    (task / "task.toml").write_text('[[steps]]\nname = "start"\n\n[[steps]]\nname = "finish"\n')
    for name in ("start", "finish"):
        directory = task / "steps" / name
        directory.mkdir(parents=True)
        (directory / "instruction.md").write_text(f"Instructions for {name}.")
    _bind_task(content, root, data)
    row = _assessment(load(fixture, data))[ACCESS]
    assert row["score"] == 2
    assert len([path for path in row["sources"] if path.endswith("/tests/test.sh")]) == 1
    assert len([path for path in row["sources"] if path.endswith("/instruction.md")]) == 2

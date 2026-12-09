# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import pytest
from test_audit_report_content import audit_report as audit_report
from test_audit_report_content import example_data, load, save

ACCESS = "provenance.task-artifact-access"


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


@pytest.mark.parametrize(
    "entry",
    [
        "parameterized-gym",
        "parameterized-gym-with-plain",
        "windows",
        "windows-with-shell",
        "windows-mixed-case",
        "windows-shared-step",
        "default-linux",
        "windows-separate-verifier",
        "windows-separate-verifier-uppercase",
        "bundled-verifier",
        "bundled-verifier-shared-step",
    ],
)
def test_supported_native_task_files_are_inventoried(task_review, entry):
    fixture, data, task = task_review
    content, _, root = fixture
    incidental = None
    if entry.startswith("parameterized-gym"):
        if entry == "parameterized-gym":
            (task / "instruction.md").unlink()
        incidental = "instruction.md"
        (task / "instruction.template.md").write_text("Read the task input.")
        (task / "tasks.jsonl").write_text('{"task_id": "sample"}\n')
        expected = ("instruction.template.md", "tasks.jsonl")
    else:
        os_config = '[environment]\nos = "windows"\n'
        if entry == "default-linux":
            os_config = ""
        elif entry == "windows-mixed-case":
            os_config = '[environment]\nos = "Windows"\n'
        elif entry.startswith("windows-separate-verifier"):
            os = "WINDOWS" if entry.endswith("uppercase") else "windows"
            os_config = f'[environment]\nos = "linux"\n[verifier.environment]\nos = "{os}"\n'
        elif entry == "bundled-verifier":
            os_config = '[verifier.environment]\ndocker_image = "verifier:latest"\n'
        elif entry == "bundled-verifier-shared-step":
            os_config = '[verifier]\nenvironment_mode = "separate"\n'
            (task / "tests/Dockerfile").write_text("FROM scratch\n")
        (task / "task.toml").write_text(os_config)
        if entry != "windows" and entry != "default-linux" and entry != "windows-shared-step":
            incidental = "tests/test.sh"
        else:
            (task / "tests/test.sh").unlink()
        (task / "tests/test.bat").write_text("@echo off\n")
        expected = ("tests/test.bat",)
        if entry.endswith("shared-step"):
            with (task / "task.toml").open("a") as config:
                for name in ("start", "finish"):
                    config.write(f'[[steps]]\nname = "{name}"\n')
                    step = task / "steps" / name
                    step.mkdir(parents=True)
                    (step / "instruction.md").write_text("Run the step.")
    _bind_task(content, root, data)
    row = _assessment(load(fixture, data))[ACCESS]
    if entry == "default-linux" or entry.startswith("bundled-verifier"):
        assert row["score"] == 1
        missing = "tests/test.sh" if entry == "default-linux" else "tests (bundled verifier)"
        expected_gap = f"{task.relative_to(root).as_posix()}/{missing}"
        assert row["reason"].count(expected_gap) == 1
        assert "/steps/" not in row["reason"]
        assert not any(path.endswith(("tests/test.sh", "tests/test.bat")) for path in row["sources"])
    else:
        assert row["score"] == 2, row["reason"]
        assert all(any(path.endswith(name) for path in row["sources"]) for name in expected)
    if incidental is not None:
        assert not any(path.endswith(incidental) for path in row["sources"])


def test_edited_derived_provenance_points_to_evidence(task_review):
    fixture, _, _ = task_review
    content, renderer, root = fixture
    model = load(fixture)
    published = renderer.refresh(model)
    report = root / published["report"]
    report.write_text(report.read_text().replace("The required files were readable", "I edited this row"))
    with pytest.raises(content.ContentError) as exc:
        renderer.refresh(model)
    issue = next(row for row in exc.value.errors if row["field"] == "report.provenance")
    assert issue["rule"] == "generated_output_modified"
    assert "selected evidence" in issue["fix"]
    assert "--discard-edits" in issue["fix"]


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

# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import importlib
import json
from pathlib import Path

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


def _bind_source(content, root, data, path, identifier):
    data["sources"].append(
        {
            "id": identifier,
            "kind": "document",
            "path": path,
            "sha256": content.sha((root / path).read_bytes()),
        }
    )


def _save_selection(content, root, data, selection):
    (root / "provenance.json").write_text(json.dumps(selection))
    _bind_source(content, root, data, "provenance.json", "S99")
    data["tasks"][0]["provenance_selection"] = "S99"
    save(root, data)


def _record(content, root, path, ident, role, *, access="available", ref=None):
    revision = content.sha((root / path).read_bytes()) if access == "available" else None
    evidence = ref or {"path": path, "digest": revision}
    return dict(
        id=ident,
        role=role,
        path=path,
        digest=revision,
        revision=revision,
        access=access,
        source="test audit",
        selection_origin="selected task",
        evidence=[evidence],
    )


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
    assert [row["score"] for row in _assessment(model).values()] == [2, 1, None]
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
    ("variant", "scores"),
    [
        ("resolved", (2, 2)),
        ("ambiguous", (None, None)),
        ("wrong", (0, None)),
        ("missing", (2, 0)),
        ("denied", (2, 0)),
        ("incomplete", (2, 1)),
        ("unselected", (2, None)),
    ],
)
def test_audit_scores_declared_routes_using_approved_inputs(task_review, monkeypatch, variant, scores):
    fixture, data, task = task_review
    content, _, root = fixture
    directory = task.relative_to(root).as_posix()
    dependency = f"{directory}/rules.json"
    if variant not in {"missing", "denied", "unselected"}:
        (root / dependency).write_text("{}")
    graph = {"verifier": ["rules"], "rules": []}
    if variant == "incomplete":
        graph["verifier"].append("unknown")
    dispatch = {"selector": "undocumented" if variant == "ambiguous" else "main", "routes": {"main": "verifier"}}
    (task / "dispatch.json").write_text(json.dumps({**dispatch, "dependencies": graph}))
    _bind_task(content, root, data)
    entry = _record(content, root, f"{directory}/dispatch.json", "dispatch", "config")
    verifier = _record(content, root, f"{directory}/verify.py", "verifier", "scorer")
    selected = [entry, verifier]
    if variant != "unselected":
        selected.append(
            _record(
                content,
                root,
                dependency,
                "rules",
                "dependency",
                access=variant if variant in {"missing", "denied"} else "available",
                ref=entry["evidence"][0] if variant in {"missing", "denied"} else None,
            )
        )
    _save_selection(
        content,
        root,
        data,
        {
            "artifacts": selected,
            "route": {
                "entrypoint": "dispatch",
                "expected_scorer": "other" if variant == "wrong" else "verifier",
                "dependencies": graph,
            },
        },
    )
    identity = importlib.import_module("rubric_identity")
    read = identity.read_selected

    def selected_read(repo, name, *args):
        if variant in {"unselected", "denied"}:
            assert name != dependency, "unselected or denied dependency was read"
        return read(repo, name, *args)

    monkeypatch.setattr(identity, "read_selected", selected_read)
    rows = _assessment(load(fixture))
    assert (rows[ROUTE]["score"], rows[DEPENDENCIES]["score"]) == scores
    assert rows[ROUTE]["strength"] in (None, "E2")
    assert rows[DEPENDENCIES]["strength"] in (None, "E2")
    if variant in {"missing", "denied"}:
        assert f"rules ({variant})" in rows[DEPENDENCIES]["reason"]


def test_audit_preserves_denied_task_artifact_without_opening_it(task_review, monkeypatch):
    fixture, data, task = task_review
    content, _, root = fixture
    denied = "private/required.json"
    instruction = _record(
        content, root, (task / "instruction.md").relative_to(root).as_posix(), "instructions", "document"
    )
    unavailable = _record(
        content,
        root,
        denied,
        "required",
        "task_artifact",
        access="denied",
        ref=instruction["evidence"][0],
    )
    _save_selection(content, root, data, {"artifacts": [instruction, unavailable]})
    identity = importlib.import_module("rubric_identity")
    read = identity.read_selected

    def selected_read(repo, name, *args):
        assert name != denied
        return read(repo, name, *args)

    monkeypatch.setattr(identity, "read_selected", selected_read)
    row = _assessment(load(fixture))[ACCESS]
    assert row["score"] == 0 and row["strength"] == "E2"
    assert f"{denied} (denied)" in row["reason"]


def test_audit_rejects_unselected_external_artifact_before_reading(task_review, monkeypatch):
    fixture, data, _ = task_review
    content, _, root = fixture
    path = "unselected.json"
    (root / path).write_text("{}")
    record = _record(content, root, path, "foreign-run", "trace")
    _save_selection(content, root, data, {"artifacts": [record]})
    provenance = content.load_module("provenance", Path(content.__file__).with_name("provenance.py"))
    read = provenance.read_selected

    def selected_read(repo, name, *args):
        assert name != path
        return read(repo, name, *args)

    monkeypatch.setattr(provenance, "read_selected", selected_read)
    with pytest.raises(content.ContentError, match="Select each external provenance source"):
        load(fixture)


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


def test_audit_rejects_provenance_from_a_different_selected_task(task_review):
    fixture, data, _ = task_review
    content, _, root = fixture
    foreign = root / "report-sources/tasks/foreign"
    foreign.mkdir()
    (foreign / "dispatch.json").write_text('{"selector":"main","routes":{"main":"verifier"}}')
    path = foreign.relative_to(root).as_posix()
    revision = content.core_module().task_evidence.task_digest(foreign)
    data["sources"].append({"id": "S98", "kind": "task", "path": path, "sha256": revision})
    data["tasks"].append(
        {
            **data["tasks"][0],
            "id": "T2",
            "source": "S98",
            "title": "Foreign task",
            "revision": revision,
        }
    )
    record = _record(content, root, f"{path}/dispatch.json", "dispatch", "config")
    _save_selection(
        content,
        root,
        data,
        {
            "artifacts": [record],
            "route": {"entrypoint": "dispatch", "expected_scorer": "verifier", "dependencies": {}},
        },
    )
    with pytest.raises(content.ContentError, match="Provenance evidence belongs to a different selected task"):
        load(fixture)

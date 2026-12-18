# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest
from rubric_vectors import robustness_for
from test_audit_report_content import audit_report as audit_report
from test_audit_report_content import example_data, load, save
from test_rubric_evidence_scoring import add_artifact, facts_for, packet, rewrite

ACCESS = "provenance.task-artifact-access"
ROUTE = "provenance.grading-path"
DEPENDENCIES = "provenance.grading-dependency-access"
REVISION = "provenance.evidence-revision-consistency"


def _assessment(model):
    return {entry["criterion"]: entry for entry in model.provenance["T1"]}


@pytest.mark.parametrize(
    ("second_task", "second_trace", "verified"),
    [
        ("source-answer", "report-sources/run.json", True),
        ("T2", "report-sources/run.json", False),
        ("T1", "other-run.json", False),
    ],
)
def test_measured_run_revision_identity_must_agree_across_methods(
    audit_report, monkeypatch, second_task, second_trace, verified
):
    content, _, root = audit_report
    model = load(audit_report)
    original = model.sources[model.data["runs"][0]["source"]]["path"]
    model.data["runs"] = []
    model.aggregate = {
        "input_reports": [
            {
                "subject": {
                    "task_id": task,
                    "run_id": "example-run",
                    "trace": trace,
                    "evidence_class": "agent_under_test",
                }
            }
            for task, trace in (("T1", original), (second_task, second_trace))
        ]
    }
    monkeypatch.setattr(content, "trace_path", lambda _model, entry: root / entry["subject"]["trace"])

    provenance = importlib.import_module("provenance")
    selected, bindings = provenance._selected_run_paths(model, model.tasks["T1"])
    expected = {original, second_trace} if second_task == "T1" else {original}
    assert selected == expected
    assert bindings == ({original} if verified else set())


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


def _native_subject(selection, root, task, revision):
    subject = next(row for row in selection["artifacts"] if row["role"] == "task")
    subject.update(path=task.relative_to(root).as_posix(), digest=revision, revision=revision, evidence=[])
    return subject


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
    (task / "environment").mkdir()
    (task / "environment/Dockerfile").write_text("FROM scratch\n")
    (task / "tests").mkdir()
    (task / "tests/test.sh").write_text("# verifier fixture\n")
    _bind_task(content, root, data)
    save(root, data)
    return audit_report, data, task


def test_ordinary_task_review_publishes_four_assessments_and_resumes(task_review):
    fixture, _, _ = task_review
    content, renderer, root = fixture
    model = load(fixture)
    result = renderer.refresh(model)
    markdown = (root / result["report"]).read_text()
    assert "suite_report_error" not in result
    suite, _ = renderer.suite_report.previous_report(root / result["suite_report"])
    html = suite["audit"]["html"]
    assert (
        markdown.index("\n## Task catalog\n")
        < markdown.index("\n#### Task requirements\n")
        < markdown.index("\n#### Artifact provenance\n")
        < markdown.index("\n## Coverage report\n")
    )
    assert [row["score"] for row in _assessment(model).values()] == [2, 1, None, None]
    assert "grading dependency graph" in _assessment(model)[DEPENDENCIES]["reason"]
    assert "| Task artifact access | 2 / 3 | E2 · Recorded |" in markdown
    assert "| Evidence revision consistency | Unassessed | Unavailable |" in markdown
    assert "Coverage was not measured" in markdown
    assert "Artifact provenance</h4>" in html
    assert "Task artifact access" in html
    assert "Evidence revision consistency" in html
    assert "2 / 3" in html
    assert set(binding["path"] for binding in result["bindings"]) == {row["path"] for row in model.sources.values()}
    resumed = content.load(model.path, root)
    assert resumed.provenance == model.provenance
    assert renderer.refresh(resumed)["written"] is False


@pytest.mark.parametrize(
    ("case", "summary"),
    [
        ("unreviewed", "Unreviewed matches: 1."),
        ("permitted", "Permitted references: 1."),
        ("exposed", "Reviewed answer exposures: 1."),
        ("stale", "Unreviewed matches: 1."),
    ],
)
def test_audit_reports_reviewed_overlap_without_publishing_answers_or_claiming_a_bypass(task_review, case, summary):
    fixture, data, task = task_review
    content, renderer, root = fixture
    private = "tests/private-quotation.txt"
    public = "environment/project.txt" if case == "permitted" else "environment/cached-output.txt"
    answer = "WITHHELD-QUOTATION-791"
    for path in (private, public):
        (task / path).write_text(answer)
    _bind_task(content, root, data)
    subject = data["tasks"][0]
    reason = "The task asks for this source text." if case == "permitted" else "The cache contains the exact answer."
    pair = {"private": private, "public": public, "reason": reason}
    if case != "unreviewed":
        review = subject["leakage_review"] = {"task_revision": subject["revision"]}
        if case == "permitted":
            review["allowed_overlap"] = [pair]
        else:
            review["answer_exposures"] = [{**pair, "kind": "full", "method": "exact", "lines": [1, 1]}]
    if case == "stale":
        (task / "tests/test.sh").write_text("# revised verifier\n")
        _bind_task(content, root, data)

    model = load(fixture, data)
    shortcut = model.resistance["T1"][1]
    assert shortcut["score"] is None
    assert summary in shortcut["reason"]
    result = renderer.refresh(model)
    suite, _ = renderer.suite_report.previous_report(root / result["suite_report"])
    for report in ((root / result["report"]).read_text(), suite["audit"]["html"]):
        assert summary in report
        for secret in (answer, private, reason):
            assert secret not in report


@pytest.mark.parametrize(
    ("variant", "scores"),
    [
        ("resolved", (2, 2)),
        ("relative-dispatch", (2, 2)),
        ("ambiguous", (None, None)),
        ("wrong", (0, None)),
        ("caller-mismatch", (1, None)),
        ("retained-mismatch", (1, None)),
        ("unbound", (1, None)),
        ("mismatched-graph", (1, None)),
        ("undeclared", (1, None)),
        ("undeclared-without-native-entry", (None, None)),
        ("missing", (1, 0)),
        ("denied", (1, 0)),
        ("incomplete", (1, 1)),
        ("unselected", (1, None)),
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
    if variant != "unbound":
        dispatch["dependencies"] = graph
    if variant in {"wrong", "retained-mismatch"}:
        dispatch["expected_scorer"] = "other"
    (task / "dispatch.json").write_text(json.dumps(dispatch))
    if variant == "undeclared-without-native-entry":
        (task / "tests/test.sh").unlink()
    if not variant.startswith("undeclared"):
        dispatch_path = "./dispatch.json" if variant == "relative-dispatch" else "dispatch.json"
        with (task / "task.toml").open("a") as config:
            config.write(f'\n[metadata]\ngrading_dispatch = "{dispatch_path}"\n')
    _bind_task(content, root, data)
    entry = _record(content, root, f"{directory}/dispatch.json", "dispatch", "config")
    verifier = _record(content, root, f"{directory}/verify.py", "verifier", "scorer")
    if variant == "mismatched-graph":
        verifier["digest"] = "0" * 64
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
                "expected_scorer": "other" if variant in {"wrong", "caller-mismatch"} else "verifier",
                "dependencies": {"verifier": []} if variant == "mismatched-graph" else graph,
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
    monkeypatch.setattr(importlib.import_module("provenance"), "read_selected", selected_read)
    rows = _assessment(load(fixture))
    assert (rows[ROUTE]["score"], rows[DEPENDENCIES]["score"]) == scores
    assert rows[ROUTE]["strength"] in (None, "E2")
    assert rows[DEPENDENCIES]["strength"] in (None, "E2")
    if variant.startswith("undeclared"):
        assert "does not declare" in rows[ROUTE]["reason"]
        assert not any(path.endswith("/dispatch.json") for path in rows[ROUTE]["sources"])
        assert "metadata.grading_dispatch" in rows[ROUTE]["next_action"]
        assert f"{directory}/task.toml" in rows[ROUTE]["sources"]
        assert f"{directory}/task.toml" not in rows[DEPENDENCIES]["sources"]
    if variant == "ambiguous":
        assert f"{directory}/dispatch.json" in rows[ROUTE]["sources"]
        assert f"{directory}/tests/test.sh" not in rows[ROUTE]["sources"]
    if variant == "mismatched-graph":
        assert f"{directory}/verify.py" not in rows[ROUTE]["sources"]
        assert "cannot verify its identity" in rows[ROUTE]["reason"]
    if variant in {"missing", "denied"}:
        assert f"rules ({variant})" in rows[DEPENDENCIES]["reason"]


@pytest.mark.parametrize("layout", ["external", "harbor-build", "gym-dataset"])
def test_audit_preserves_denied_task_artifact_without_opening_it(task_review, monkeypatch, layout):
    fixture, data, task = task_review
    content, _, root = fixture
    denied = "private/required.jsonl"
    if layout != "external":
        required = task / "environment/required.jsonl"
        required.write_text('{"input":"example"}\n')
        denied = required.relative_to(root).as_posix()
        if layout == "harbor-build":
            (task / "environment/Dockerfile").write_text("FROM scratch\nCOPY required.jsonl /inputs/required.jsonl\n")
        else:
            (task / "task.toml").unlink()
            (task / "manifest.yaml").write_text(
                f"name: example\nkind: environment\ndatasets:\n  - jsonl_fpath: {denied}\n"
            )
        _bind_task(content, root, data)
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

    for module in ("rubric_identity", "provenance", "rubric_layout", "rubric_leakage"):
        monkeypatch.setattr(importlib.import_module(module), "read_selected", selected_read)
    model = load(fixture)
    assert ("selected file is unavailable" in model.resistance["T1"][1]["reason"]) == (layout != "external")
    row = _assessment(model)[ACCESS]
    assert row["score"] == 0 and row["strength"] == "E2"
    assert f"{denied} (denied)" in row["reason"]
    assert denied not in row["sources"]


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
    with pytest.raises(content.ContentError, match="Select each external provenance source") as caught:
        load(fixture)
    assert caught.value.errors[0]["field"] == "content.tasks[0].provenance_selection"


@pytest.mark.parametrize(
    ("same_actor", "change"),
    [
        (False, "old-selection"),
        (False, "refreshed-selection"),
        (False, "support"),
        (True, "old-selection"),
        (True, "refreshed-selection"),
        (True, "support"),
        (False, "conflict"),
        (False, "missing-primary"),
        (False, "stale-definitions"),
        (False, "standalone-definitions"),
        (False, "malformed-definitions"),
        (False, "failed-review"),
        (False, "uncovered-external"),
        (False, "bound-external"),
    ],
)
def test_audit_corroboration_requires_matching_current_facts(task_review, same_actor, change):
    fixture, data, task = task_review
    content, _, root = fixture
    scorer = importlib.import_module("rubric_evidence_scoring")
    paths = [
        (task / name).relative_to(root).as_posix()
        for name in ("task.toml", "instruction.md", "tests/test.sh", "environment/Dockerfile")
    ]
    inventory = [
        {
            "id": path,
            "access": "accessible",
            "revision": content.sha((root / path).read_bytes()),
            "inspection_effect": "none",
        }
        for path in paths
    ]
    external = None
    if change in {"uncovered-external", "bound-external"}:
        external = root / "extra-input.md"
        external.write_text("# Required input\n")
        inventory.append(
            {
                "id": external.name,
                "access": "accessible",
                "revision": content.sha(external.read_bytes()),
                "inspection_effect": "none",
            }
        )
    facts = robustness_for(ACCESS)
    if change == "failed-review":
        facts["inventory_reconstruction"][0]["observed"] = "inventory_incomplete"
    if change != "missing-primary":
        facts["task_artifacts"] = facts_for(ACCESS, 0)["task_artifacts"] if change == "conflict" else inventory
    if same_actor:
        for row in facts["inventory_reconstruction"]:
            row["corroborating_actor"] = row["original_actor"]
    selection = packet(root, scorer, ACCESS, facts, synthetic=False)
    native_revision = data["tasks"][0]["revision"]
    subject = _native_subject(selection, root, task, native_revision)
    if external is not None:
        selection["artifacts"].append(_record(content, root, external.name, "extra-input", "task_artifact"))
    add_artifact(root, selection, "review-support", {"inventory": inventory})

    def bind_subject(document):
        document["subject"]["digest"] = native_revision
        if change == "stale-definitions":
            document["definitions_digest"] = "0" * 64
        elif change == "standalone-definitions":
            guidance = Path(scorer.__file__).resolve().parents[2] / "eval-author-rubric/references"
            document["definitions_digest"] = scorer.definitions_digest(guidance=guidance)
        elif change == "malformed-definitions":
            document["definitions_digest"] = "malformed"

    rewrite(root, selection, "facts", bind_subject)

    def rebind_packet(document):
        bind_subject(document)
        for fact in document["items"][0]["facts"].values():
            fact["support"][0] = {
                "artifact_id": "review-support",
                "pointer": "/inventory",
                "digest": scorer.value_digest(inventory),
            }
            if change == "bound-external":
                assert external is not None
                fact["support"].append(
                    {"artifact_id": "extra-input", "pointer": None, "digest": content.sha(external.read_bytes())}
                )

    rewrite(root, selection, "packet", rebind_packet)
    for index, record in enumerate(row for row in selection["artifacts"] if row is not subject):
        _bind_source(content, root, data, record["path"], f"S{50 + index}")
    _save_selection(content, root, data, selection)
    if change == "malformed-definitions":
        with pytest.raises(content.ContentError, match="invalid definitions digest"):
            load(fixture)
        return
    report = _assessment(load(fixture))
    result = report[ACCESS]
    if change in {"stale-definitions", "standalone-definitions"}:
        assert (result["score"], result["strength"]) == (2, "E2")
        assert "did not match the current Audit rubric definitions" in report[REVISION]["reason"]
        return
    if change == "failed-review":
        assert (result["score"], result["strength"]) == (1, "E2")
        assert result["reason"].startswith("Retained corroboration identified a gap.")
        assert "Resolve the gap" in result["next_action"]
        return
    if change in {"uncovered-external", "bound-external"}:
        if change == "uncovered-external":
            assert (result["score"], result["strength"]) == (2, "E2")
            assert "omitted external sources" in result["reason"]
        else:
            assert (result["score"], result["strength"]) == (3, "E3")
        assert {"facts.json", "review-support.json", "extra-input.md"} <= set(result["sources"])
        return
    if change in {"conflict", "missing-primary"}:
        assert (result["score"], result["strength"]) == (2, "E2")
        assert "did not establish the same observations" in result["reason"]
        return
    assert (result["score"], result["strength"]) == ((2, "E2") if same_actor else (3, "E3"))

    original = (root / "packet.json").read_bytes()
    if change == "support":
        support = root / "review-support.json"
        support.write_text('{"inventory":["updated"]}')
        next(row for row in data["sources"] if row["path"] == support.name)["sha256"] = content.sha(
            support.read_bytes()
        )
    else:
        (task / "instruction.md").write_text("New instruction\n")
        _bind_task(content, root, data)
        if change == "refreshed-selection":
            revision = data["tasks"][0]["revision"]
            subject.update(digest=revision, revision=revision)
            data["sources"] = [row for row in data["sources"] if row["id"] != "S99"]
            _save_selection(content, root, data, selection)
    model = load(fixture, data)
    assert _assessment(model)[ACCESS]["score"] == 2
    reason = _assessment(model)[REVISION]["reason"]
    assert "Earlier corroboration was excluded" in reason
    assert ("changed or unavailable" if change == "support" else "task revision changed") in reason
    assert (root / "packet.json").read_bytes() == original


@pytest.fixture
def ambiguous_requirement(task_review):
    _, data, _ = task_review
    source = next(row for row in data["sources"] if row["id"] == "S4")
    review = dict(
        task_revision=data["tasks"][0]["revision"],
        reviewer="audit-agent",
        rows=facts_for("task-contract.clear-contract", 1)["contract_requirements"],
        sources={"S4": source["sha256"]},
        reason="The verifier leaves the accepted format ambiguous.",
        next_action="Identify the accepted format.",
    )
    data["tasks"][0]["requirement_review"] = {"contract_requirements": review}
    return review, source


@pytest.mark.parametrize("access,score", [("available", 1), ("denied", None)])
def test_ambiguous_contract_respects_task_source_access(task_review, ambiguous_requirement, access, score):
    fixture, data, _ = task_review
    content, _, root = fixture
    _, source = ambiguous_requirement
    record = _record(
        content,
        root,
        source["path"],
        "grader",
        "scorer",
        access=access,
        ref={"path": source["path"], "digest": source["sha256"]},
    )
    _save_selection(content, root, data, {"artifacts": [record]})
    assert load(fixture).requirements["T1"][0]["score"] == score


@pytest.mark.parametrize(
    "source_id,rows,rule",
    [
        ("SUnknown", None, "reference"),
        ("S1", None, "reference"),
        ("S4", [{}], "reference"),
        ("S4", [], "schema"),
        ("S4", [{}] * 257, "schema"),
    ],
    ids=["unknown-source", "wrong-source-kind", "invalid-fact", "empty-inventory", "oversized-inventory"],
)
def test_invalid_requirement_review_points_to_its_field(task_review, ambiguous_requirement, source_id, rows, rule):
    fixture, data, _ = task_review
    content, _, _ = fixture
    review, _ = ambiguous_requirement
    digest = next((row["sha256"] for row in data["sources"] if row["id"] == source_id), "0" * 64)
    review.update(rows=rows, sources={source_id: digest})
    with pytest.raises(content.ContentError) as caught:
        load(fixture, data)
    error = caught.value.errors[0]
    field = "content.tasks[0].requirement_review"
    assert error["rule"] == rule
    assert error["field"] == (field + ".contract_requirements.rows" if rule == "schema" else field)


@pytest.mark.parametrize("case", ["missing-source", "missing-support", "invalid-rows-with-missing-support"])
def test_missing_requirement_evidence_preserves_other_owner_decisions(task_review, case):
    fixture, data, task = task_review
    content, _, root = fixture
    scorer = importlib.import_module("rubric_evidence_scoring")
    clear = "task-contract.clear-contract"
    discoverable = "task-contract.discoverable-requirements"
    facts = {**facts_for(clear, 2), **facts_for(discoverable, 2)}
    if case == "invalid-rows-with-missing-support":
        facts["scored_conditions"] = [{}]
    selection = packet(root, scorer, clear, facts, synthetic=False, kind="human", role="decision")
    revision = data["tasks"][0]["revision"]
    _native_subject(selection, root, task, revision)
    rule = add_artifact(root, selection, "rule", {"format": "JSON"}, "specification")
    support = {"artifact_id": "rule", "pointer": None, "digest": rule["digest"]}
    missing = _record(content, root, "missing.json", "missing", "evidence", access="missing")
    missing["evidence"] = []
    selection["artifacts"].append(missing)

    def bind_decision(document):
        document["subject"]["digest"] = revision
        for name in facts:
            document["bindings"][name] = {"rule": {"path": rule["path"], "digest": rule["digest"]}}

    def bind_packet(document):
        document["subject"]["digest"] = revision
        selected = document["items"][0]["facts"]
        for fact in selected.values():
            fact["support"] = [support.copy()]
        mapping = selected.pop("scored_conditions")
        ref = mapping["source"] if case == "missing-source" else mapping["support"][0]
        ref["artifact_id"] = "missing"
        document["items"].append({"item_id": discoverable, "facts": {"scored_conditions": mapping}})

    rewrite(root, selection, "facts", bind_decision)
    rewrite(root, selection, "packet", bind_packet)
    if case == "invalid-rows-with-missing-support":
        with pytest.raises(ValueError, match="malformed criterion evidence object"):
            scorer.assess_evidence(root, selection, task_tree=(task, revision))
        return
    assessed = scorer.assess_evidence(root, selection, task_tree=(task, revision))
    assert (assessed[clear]["score"], assessed[clear]["evidence_strength"]) == (2, "E2")
    assert assessed[discoverable]["score"] is None


@pytest.mark.parametrize(
    "case,expected",
    [
        ("owner", 2),
        ("corroborated", 3),
        ("agent-corroborated", 3),
        ("same-reviewer", 2),
        ("unbound-control", 2),
        ("unbound-missing-control", 2),
        ("unbound-failed-control", 2),
        ("unbound-ambiguous", 1),
        ("unbound-agent-failure", 2),
        ("different-facts", 2),
        ("missing-support", 2),
    ],
)
def test_task_requirement_corroboration_applies_to_matching_inspection(task_review, case, expected):
    fixture, data, task = task_review
    content, _, root = fixture
    scorer = importlib.import_module("rubric_evidence_scoring")
    criterion, name = "task-contract.clear-contract", "contract_requirements"
    facts = facts_for(criterion, 1 if case == "unbound-ambiguous" else 2)
    unbound_control = case.startswith("unbound-")
    if case in {"corroborated", "agent-corroborated", "same-reviewer"} or unbound_control:
        facts.update(robustness_for(criterion))
    if case in {"unbound-failed-control", "unbound-ambiguous", "unbound-agent-failure"}:
        control = facts["boundary_solutions"][0]
        control["observed"] = scorer.ROBUSTNESS_OUTCOMES[criterion][control["role"]][1]
    agent = case in {"agent-corroborated", "unbound-agent-failure"}
    selection = packet(
        root,
        scorer,
        criterion,
        facts,
        synthetic=False,
        kind="agent" if agent else "human",
        role="evidence" if agent else "decision",
    )
    revision = data["tasks"][0]["revision"]
    _native_subject(selection, root, task, revision)
    rule = add_artifact(root, selection, "grading-rule", {"required_format": "JSON"}, "specification")
    _bind_source(content, root, data, rule["path"], "S50")
    control_support = rule
    if unbound_control:
        control_support = add_artifact(root, selection, "control-output", {"run": "finished"})
        if case == "unbound-missing-control":
            (root / control_support["path"]).unlink()
        else:
            _bind_source(content, root, data, control_support["path"], "S53")
    action = "Ask the task owner whether the specified JSON format is required."
    review = {
        "task_revision": revision,
        "reviewer": "reviewer-b" if case == "same-reviewer" else "audit-agent",
        "sources": {"S50": rule["digest"]},
        "rows": [dict(row) for row in facts[name]],
        "reason": "The inspected format rule requires JSON.",
        "next_action": action,
    }
    data["tasks"][0]["requirement_review"] = {name: review}
    if case == "owner":
        agent_only = next(row for row in load(fixture, data).requirements["T1"] if row["criterion"] == criterion)
        assert (agent_only["score"], agent_only["strength"]) == (2, "E2")
        assert agent_only["next_action"] != action
    elif case == "different-facts":
        review["rows"][0]["id"] = "a-different-condition"
    elif case == "missing-support":
        ethos = next(row for row in data["sources"] if row["kind"] == "ethos")
        review["sources"][ethos["id"]] = ethos["sha256"]

    def bind_decision(document):
        document["subject"]["digest"] = revision
        for key in facts:
            source = rule if key == name else control_support
            document.setdefault("bindings", {})[key] = {
                source["id"]: {"path": source["path"], "digest": source["digest"]}
            }

    def bind_packet(document):
        document["subject"]["digest"] = revision
        for key, fact in document["items"][0]["facts"].items():
            source = rule if key == name else control_support
            fact["support"] = [{"artifact_id": source["id"], "pointer": None, "digest": source["digest"]}]

    rewrite(root, selection, "facts", bind_decision)
    rewrite(root, selection, "packet", bind_packet)
    if case == "unbound-missing-control":
        control_support.update(access="missing", digest=None, revision=None, evidence=[])
    _bind_source(content, root, data, "facts.json", "S51")
    _bind_source(content, root, data, "packet.json", "S52")
    _save_selection(content, root, data, selection)
    assessed = next(row for row in load(fixture).requirements["T1"] if row["criterion"] == criterion)
    assert (assessed["score"], assessed["strength"]) == (expected, {1: "E1", 2: "E2", 3: "E3", None: None}[expected])
    assert review["reason"] in assessed["reason"]
    if expected >= 2:
        assert assessed["next_action"] != action
    else:
        assert assessed["next_action"] == action
    assert rule["path"] in assessed["sources"]
    assert ("facts.json" in assessed["sources"]) == (case not in {"different-facts", "missing-support"})
    assert "control-output.json" not in assessed["sources"]


@pytest.mark.parametrize(
    ("layout", "score"),
    [
        ("local", 2),
        ("missing", 0),
        ("dynamic", 1),
        ("compose", 1),
        ("filtered", 1),
        ("unused-stage", 1),
        ("prebuilt", 2),
        ("missing-definition", 1),
    ],
)
def test_harbor_environment_inputs_affect_artifact_score(task_review, layout, score):
    fixture, data, task = task_review
    content, _, root = fixture
    environment = task / "environment"
    (task / "instruction.md").write_text("Sum the values in /workspace/orders.csv.\n")
    source = "${DATA}" if layout == "dynamic" else "orders.csv"
    dockerfile = environment / "Dockerfile"
    unused_stage = "FROM scratch AS unused\nCOPY absent.csv /absent.csv\n" if layout == "unused-stage" else ""
    dockerfile.write_text(f"{unused_stage}FROM scratch\nCOPY {source} /workspace/orders.csv\n")
    orders = environment / "orders.csv"
    if layout in {"local", "filtered", "unused-stage", "missing-definition"}:
        orders.write_text("amount\n12.30\n")
        if layout == "filtered":
            (environment / ".dockerignore").write_text("orders.csv\n")
        elif layout == "missing-definition":
            dockerfile.unlink()
    elif layout == "compose":
        (environment / "docker-compose.yaml").write_text("services: {}\n")
    elif layout == "prebuilt":
        (task / "task.toml").write_text('[environment]\ndocker_image = "task-image:latest"\n')
    _bind_task(content, root, data)
    report = _assessment(load(fixture, data))[ACCESS]
    relative_orders = orders.relative_to(root).as_posix()
    assert report["score"] == score
    assert (relative_orders in report["sources"]) == (layout in {"local", "filtered", "unused-stage"})
    if layout == "missing":
        assert f"{relative_orders} (missing)" in report["reason"]
    elif layout in {"compose", "dynamic", "filtered", "unused-stage"}:
        assert "(build inputs)" in report["reason"]
        assert "absent.csv (missing)" not in report["reason"]
    elif layout == "prebuilt":
        assert dockerfile.relative_to(root).as_posix() not in report["sources"]
    elif layout == "missing-definition":
        assert f"{environment.relative_to(root).as_posix()} (build definition)" in report["reason"]


@pytest.mark.parametrize("missing", [False, True], ids=["complete", "missing"])
def test_inventory_limit_keeps_confirmed_blockers(task_review, monkeypatch, missing):
    fixture, data, task = task_review
    content, _, root = fixture
    environment = task / "environment"
    (environment / "Dockerfile").write_text("FROM scratch\nCOPY first.csv last.csv /inputs/\n")
    (environment / "first.csv").write_text("value\n1\n")
    last = environment / "last.csv"
    if not missing:
        last.write_text("value\n2\n")
    _bind_task(content, root, data)
    monkeypatch.setattr(importlib.import_module("provenance"), "MAX_FACT_ROWS", 5)

    row = _assessment(load(fixture, data))[ACCESS]
    assert row["score"] == (0 if missing else 1)
    gap = f"{last.relative_to(root).as_posix()} (missing)" if missing else "(additional artifact references)"
    assert gap in row["reason"]


@pytest.mark.parametrize(
    ("layout", "score"),
    [
        ("local", 1),
        ("missing", 0),
        ("external-unselected", 1),
        ("external-bound", 1),
        ("invalid", 1),
        ("config-scope", 1),
        ("unknown-kind", 1),
    ],
)
def test_native_gym_manifest_inventories_declared_datasets(task_review, monkeypatch, layout, score):
    fixture, data, task = task_review
    content, _, root = fixture
    (task / "task.toml").unlink()
    (task / "instruction.md").unlink()
    (task / "tests/test.sh").unlink()
    dataset = (root if layout.startswith("external") else task) / "data/examples.jsonl"
    reference = dataset.relative_to(root).as_posix()
    if layout != "missing":
        dataset.parent.mkdir()
        dataset.write_text('{"input":"example"}\n')
    dataset_path = "../data/examples.jsonl" if layout == "invalid" else reference
    manifest = task / "manifest.yaml"
    kind = "dataset-index" if layout == "unknown-kind" else "environment"
    manifest.write_text(f"name: example\nkind: {kind}\ndatasets:\n  - jsonl_fpath: {dataset_path}\n")
    config = task / "config.yaml"
    if layout == "config-scope":
        config.write_text("resources_servers:\n  example: {}\n")
    if layout == "external-bound":
        data["sources"].append(
            {"id": "S99", "path": reference, "kind": "document", "sha256": content.sha(dataset.read_bytes())}
        )
    if layout in {"external-unselected", "invalid", "unknown-kind"}:
        provenance = importlib.import_module("provenance")
        read = provenance.read_selected

        def selected_read(repo, path, *args):
            assert path not in {dataset_path, reference}
            return read(repo, path, *args)

        monkeypatch.setattr(provenance, "read_selected", selected_read)
    _bind_task(content, root, data)
    report = _assessment(load(fixture, data))[ACCESS]
    assert report["score"] == score
    assert manifest.relative_to(root).as_posix() in report["sources"]
    assert (reference in report["sources"]) == (layout in {"local", "external-bound", "config-scope"})
    if layout == "missing":
        assert f"{reference} (missing)" in report["reason"]
    if layout == "external-unselected":
        assert reference in report["reason"]
    if layout == "local":
        assert f"{config.relative_to(root).as_posix()} (component configuration)" in report["reason"]
    elif layout == "config-scope":
        assert config.relative_to(root).as_posix() in report["sources"]
        assert "(component inputs)" in report["reason"]


@pytest.mark.parametrize(
    ("layout", "score"),
    [
        ("scaffold", 1),
        ("catalog-entry", 1),
        ("benchmark", 1),
        ("bound-sibling", 1),
        ("missing", 0),
        ("ambiguous", None),
        ("root-and-catalog", None),
    ],
)
def test_native_gym_catalog_uses_the_selected_provider_root(task_review, monkeypatch, layout, score):
    fixture, data, task = task_review
    content, _, root = fixture
    (task / "task.toml").unlink()
    (task / "tests/test.sh").unlink()
    catalog, kind = ("benchmarks", "benchmark") if layout == "benchmark" else ("environments", "environment")
    environment = task / catalog / "example"
    environment.mkdir(parents=True)
    manifest = environment / "manifest.yaml"
    dataset = (task if layout == "bound-sibling" else environment) / "data" / "examples.jsonl"
    provider_path = dataset.relative_to(task).as_posix()
    reference = dataset.relative_to(root).as_posix()
    manifest.write_text(f"name: example\nkind: {kind}\ndatasets:\n  - jsonl_fpath: {provider_path}\n")
    if layout not in {"missing", "root-and-catalog"}:
        dataset.parent.mkdir()
        dataset.write_text('{"input":"example"}\n')
    if layout in {"scaffold", "catalog-entry"}:
        (environment / "config.yaml").write_text("resources_servers:\n  example: {}\n")
    if layout in {"catalog-entry", "bound-sibling"}:
        source = next(row for row in data["sources"] if row["kind"] == "task")
        source["path"] = environment.relative_to(root).as_posix()
    if layout == "bound-sibling":
        data["sources"].append(
            {"id": "S99", "path": reference, "kind": "document", "sha256": content.sha(dataset.read_bytes())}
        )
    if layout == "ambiguous":
        other = task / "environments" / "other"
        other.mkdir()
        (other / "manifest.yaml").write_text("name: other\nkind: environment\ndatasets: []\n")
    elif layout == "root-and-catalog":
        root_dataset = task / "root.jsonl"
        root_dataset.write_text('{"input":"a different example"}\n')
        (task / "manifest.yaml").write_text(
            f"name: root\nkind: environment\ndatasets:\n  - jsonl_fpath: {root_dataset.relative_to(root).as_posix()}\n"
        )
    provenance = importlib.import_module("provenance")
    read = provenance.read_selected

    def selected_read(repo, path, *args):
        assert path != provider_path
        if layout in {"ambiguous", "root-and-catalog"}:
            assert not path.endswith("/manifest.yaml") or path == f"{task.relative_to(root)}/manifest.yaml"
        return read(repo, path, *args)

    monkeypatch.setattr(provenance, "read_selected", selected_read)
    _bind_task(content, root, data)
    report = _assessment(load(fixture, data))[ACCESS]
    assert report["score"] == score
    if layout in {"ambiguous", "root-and-catalog"}:
        assert "(Gym manifest selection)" in report["reason"]
        assert len(report["sources"]) == 1
    else:
        assert manifest.relative_to(root).as_posix() in report["sources"]
        if layout == "missing":
            assert f"{reference} (missing)" in report["reason"]
        else:
            assert reference in report["sources"]


@pytest.mark.parametrize(
    "config",
    ["invalid = TOML", "nested = " + "[" * 1500 + "0" + "]" * 1500],
    ids=["invalid", "too-deep"],
)
@pytest.mark.parametrize("selected_route", [False, True], ids=["native", "selected-route"])
def test_unparseable_harbor_config_leaves_provenance_unresolved(task_review, config, selected_route):
    fixture, data, task = task_review
    content, _, root = fixture
    (task / "task.toml").write_text(config)
    dispatch = task / "dispatch.json"
    if selected_route:
        dispatch.write_text("{}")
    _bind_task(content, root, data)
    if selected_route:
        dispatch_path = dispatch.relative_to(root).as_posix()
        _save_selection(
            content,
            root,
            data,
            {
                "artifacts": [_record(content, root, dispatch_path, "dispatch", "config")],
                "route": {"entrypoint": "dispatch", "expected_scorer": "verifier"},
            },
        )
    else:
        save(root, data)
    rows = _assessment(load(fixture))
    assert rows[ACCESS]["score"] == 1
    assert "task.toml (configuration)" in rows[ACCESS]["reason"]
    assert rows[ROUTE]["score"] is None
    assert rows[DEPENDENCIES]["score"] is None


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


@pytest.mark.parametrize(
    ("os", "missing_native", "native", "extra"),
    [
        ("Windows", False, "tests/test.bat", "tests/test.sh"),
        ("linux", True, "tests/test.sh", "tests/test.bat"),
    ],
)
def test_native_route_is_independent_of_selected_extras(task_review, os, missing_native, native, extra):
    fixture, data, task = task_review
    content, _, root = fixture
    (task / "task.toml").write_text(f'[environment]\nos = "{os}"\n')
    (task / "tests/test.bat").write_text("@echo off\n")
    if missing_native:
        (task / native).unlink()
    _bind_task(content, root, data)
    before = _assessment(load(fixture, data))[ROUTE]
    extra_path = (task / extra).relative_to(root).as_posix()
    _save_selection(content, root, data, {"artifacts": [_record(content, root, extra_path, "extra", "task_artifact")]})
    rows = _assessment(load(fixture))
    assert extra_path in rows[ACCESS]["sources"]
    assert extra_path not in rows[ROUTE]["sources"]
    assert rows[ROUTE]["score"] == before["score"] == (None if missing_native else 1)
    if not missing_native:
        assert (task / native).relative_to(root).as_posix() in rows[ROUTE]["sources"]


@pytest.mark.parametrize(
    ("step_launchers", "shared_launcher", "expected"),
    [
        (True, True, {"steps/start/tests/test.sh", "steps/finish/tests/test.sh"}),
        (False, True, {"tests/test.sh"}),
        (False, False, set()),
    ],
)
def test_multistep_provenance_uses_step_launchers_before_shared_fallback(
    task_review, step_launchers, shared_launcher, expected
):
    fixture, data, task = task_review
    content, _, root = fixture
    (task / "task.toml").write_text('[[steps]]\nname = "start"\n\n[[steps]]\nname = "finish"\n')
    if not shared_launcher:
        (task / "tests/test.sh").unlink()
    for name in ("start", "finish"):
        directory = task / "steps" / name
        (directory / "tests").mkdir(parents=True)
        (directory / "instruction.md").write_text(f"Instructions for {name}.")
        (directory / "tests/verifier.py").write_text("# helper file\n")
        if step_launchers:
            (directory / "tests/test.sh").write_text("# step verifier fixture\n")
    _bind_task(content, root, data)
    rows = _assessment(load(fixture, data))
    assert rows[ROUTE]["score"] == (1 if expected else None)
    assert rows[ACCESS]["score"] == (2 if expected else 1)
    launcher_paths = {(task / path).relative_to(root).as_posix() for path in expected}
    for criterion in (ROUTE, ACCESS):
        assert {path for path in rows[criterion]["sources"] if "/tests/" in path} == launcher_paths
    if not expected:
        for name in ("start", "finish"):
            assert f"steps/{name}/tests/test.sh" in rows[ACCESS]["reason"]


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


def test_selected_extra_cannot_supply_missing_native_inventory(task_review):
    fixture, data, task = task_review
    content, _, root = fixture
    (task / "task.toml").unlink()
    (task / "extra.json").write_text("{}")
    _bind_task(content, root, data)
    assert _assessment(load(fixture, data))[ACCESS]["score"] is None
    name = (task / "extra.json").relative_to(root).as_posix()
    _save_selection(content, root, data, {"artifacts": [_record(content, root, name, "extra", "task_artifact")]})
    row = _assessment(load(fixture))[ACCESS]
    assert row["score"] == 1
    assert "task.toml" in row["reason"]


def test_route_dependency_graph_must_be_in_approved_task_files(task_review):
    fixture, data, task = task_review
    content, _, root = fixture
    dispatch = (task / "dispatch.json").relative_to(root).as_posix()
    (root / dispatch).write_text('{"selector":"main","routes":{"main":"verifier"}}')
    graph = {"verifier": []}
    (root / "external-graph.json").write_text(json.dumps(graph))
    _bind_task(content, root, data)
    _bind_source(content, root, data, "external-graph.json", "S98")
    _save_selection(
        content,
        root,
        data,
        {
            "artifacts": [
                _record(content, root, dispatch, "dispatch", "config"),
                _record(content, root, "external-graph.json", "graph", "config"),
            ],
            "route": {
                "entrypoint": "dispatch",
                "expected_scorer": "verifier",
                "dependencies": graph,
                "dependency_source": {"artifact_id": "graph", "pointer": ""},
            },
        },
    )
    with pytest.raises(content.ContentError, match="dependency graph must belong to the approved task files"):
        load(fixture)

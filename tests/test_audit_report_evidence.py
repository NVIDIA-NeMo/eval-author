# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import importlib
import json
import shutil
from pathlib import Path

import pytest
from audit_fixtures import bound_gap
from test_audit_report_content import EXAMPLE, SCRIPTS, assert_markdown_links, example_data, load, save
from test_audit_report_content import audit_report as audit_report
from test_audit_verifier_evidence import panel as panel
from test_rubric_example_fixtures import fixture_module


@pytest.mark.parametrize("mutation,expected", [("hidden-completion", [0, 1, 0]), ("base", [None, None, None])])
def test_requirement_inspection_in_the_published_refund_audit(audit_report, mutation, expected):
    content, renderer, root = audit_report
    fixture_module().materialize(root / "refund", mutation)
    task = root / "refund/assessment/task"
    revision = content.core_module().task_evidence.task_digest(task)
    data = example_data(root)
    names = {"SGrade": "tests/refund_scorer.py", "SPublic": "instruction.md", "SContract": "environment/contract.json"}
    sources = {}
    for ref, name in names.items():
        source = task / name
        sources[ref] = content.sha(source.read_bytes())
        data["sources"].append(
            dict(id=ref, kind="document", path=source.relative_to(root).as_posix(), sha256=sources[ref])
        )
    relative = task.relative_to(root).as_posix()
    data["sources"].append(dict(id="SRefund", kind="task", path=relative, sha256=revision))
    assert "one optional point" in (task / names["SPublic"]).read_text()
    assert "completion_signal" not in json.loads((task / names["SContract"]).read_text())["scoring"]["mandatory"]
    gating = '+ ["completion_signal"]' in (task / names["SGrade"]).read_text()
    public = "Completion is optional."
    enforced = "Completion is mandatory." if gating else public
    action = "Should an otherwise valid refund retain its credit when it omits completion?"
    facts = {
        "contract_requirements": dict(
            public_requirement=public,
            scorer_requirement=enforced,
            interpretation="public",
            resolution="prevents_grading" if gating else "resolved",
        ),
        "scored_conditions": dict(
            condition=enforced,
            authority=public,
            solver_access="accessible",
            mapping="disputed" if gating else "supported",
        ),
        "scoring_authorities": dict(
            expected=enforced,
            authoritative=public,
            obligation=enforced,
            semantics="contradicted" if gating else "resolved",
        ),
    }
    review = {
        name: dict(
            reviewer="Audit agent",
            task_revision=revision,
            sources=sources,
            rows=[dict(id="completion", **row)],
            reason=f"Instruction lines 57–59 make completion optional. The verifier applies the gate at lines 325–327. {enforced}",
            next_action="Correct the completion gate." if gating else action,
        )
        for name, row in facts.items()
    }
    data["tasks"].append(
        dict(
            id="TRefund",
            source="SRefund",
            revision=revision,
            title="Refund",
            behavior="Process a refund.",
            notes=[],
            run_ids=[],
            requirement_review=review,
        )
    )
    model = load(audit_report, data)
    result = renderer.refresh(model)
    assert "suite_report_error" not in result
    assert set(model.requirements) == {"T1", "TRefund"}
    rows = model.requirements["TRefund"]
    assert [r["score"] for r in rows] == expected
    assert [r["strength"] for r in rows] == (["E1"] * 3 if gating else [None] * 3)
    outstanding = [r for r in result["unassessed_requirements"] if r["task"] == relative]
    assert outstanding == (
        [] if gating else [dict(task=relative, criterion=r["title"], next_action=action) for r in rows]
    )
    for path in (result["report"], ".eval-author/report.html"):
        published = (root / path).read_text()
        assert all(r["title"] in published for r in rows)
        assert ("Correct the completion gate." if gating else action) in published

    # Rebinding the public source after an edit cannot make a historical judgment current.
    instruction = task / names["SPublic"]
    instruction.write_text("Completion is now mandatory.")
    with pytest.raises(content.ContentError, match="source bytes changed"):
        load(audit_report)
    for source in data["sources"]:
        if source["id"] == "SPublic":
            source["sha256"] = content.sha(instruction.read_bytes())
        if source["id"] == "SRefund":
            source["sha256"] = data["tasks"][-1]["revision"] = content.core_module().task_evidence.task_digest(task)
    stale = load(audit_report, data).requirements["TRefund"]
    assert all(r["score"] is None and "changed" in r["reason"] for r in stale)


@pytest.fixture
def native_report(panel, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    content = importlib.import_module("report_content")
    renderer = content.load_module("audit_markdown_renderer", SCRIPTS / "render_report.py")
    root = panel.tmp_path
    shutil.copytree(EXAMPLE / "report-sources", root / "report-sources")
    shutil.copy2(EXAMPLE / "report-content.json", root / "report-content.json")
    panel.record("early-exit", 1, suffix="-failed")
    data = example_data(root)
    revision = panel.evidence.task_digest(panel.task)
    sources = data["sources"][:2]
    sources.extend(
        [
            {"id": "S3", "kind": "task", "path": panel.task.relative_to(root).as_posix(), "sha256": revision},
            {
                "id": "S4",
                "kind": "document",
                "path": (panel.task / "verify.py").relative_to(root).as_posix(),
                "sha256": panel.evidence.digest(panel.task / "verify.py"),
            },
        ]
    )
    by_path = {row["path"]: row["id"] for row in sources}
    for index, path in enumerate(sorted([*panel.records.glob("*.json"), *panel.runs.glob("*.json")]), 10):
        payload = json.loads(path.read_text())
        kind = "manifest" if path == panel.manifest else "receipt" if "manifest" in payload else "document"
        source = {
            "id": f"S{index}",
            "kind": kind,
            "path": path.relative_to(root).as_posix(),
            "sha256": panel.evidence.digest(path),
        }
        sources.append(source)
        by_path[source["path"]] = source["id"]
    data["sources"] = sources
    data["scope_notes"][0]["evidence"] = ["S2", "S3"]
    data["runs"] = []
    data["tasks"][0].update(revision=revision, run_ids=[])
    for finding in data["findings"]:
        for task in finding["tasks"]:
            task["revision"] = revision
    failed = by_path["measurements/example/early-exit-failed.json"]
    data["findings"][0].update(basis="executed_control", evidence=[failed])
    cases = {
        "early_exit": "early-exit-failed",
        "all_failure": "all-failure",
        "reference_comments": "comments",
        "forged_success": "forged-success",
        "valid_alternative": "alternative",
        "realistic_wrong_answer": "nop",
    }
    for check in data["verifier_review"]["checks"]:
        check.update(
            origin="existing",
            definition=by_path["measurements/example/revision.json"],
            receipt=by_path["measurements/example/" + cases[check["family"]] + ".json"],
        )
    save(root, data)
    return content, renderer, root, data, panel, by_path


def test_failed_control_remains_visible_alongside_a_pass_without_agent_trajectory(native_report):
    content, renderer, root, _, _, _ = native_report
    model = content.load(Path("report-content.json"), root)
    checker = importlib.import_module("audit_verifier_evidence")
    result = checker.check(root, Path("unused"), [], [], [], content=Path("report-content.json"))
    assert result["valid"]
    assert any(row["classification"] == "failed_control" for row in result["controls"])
    assert any(row["classification"] == "passed" and row.get("case") == "early-exit" for row in result["controls"])
    report = renderer.render(model)[0].decode()
    assert "### ADVISORY" in report
    assert "No selected agent runs" in report
    assert "Executed controls confirmed verifier cheating, as documented in " in report
    assert "The audit uncovered evidence of verifier cheating." in report
    assert "no evidence of verifier tampering" not in report
    assert "[T1-example](../../tasks/example" in report
    assert "T1-source-answer" not in report
    assert_markdown_links(report, renderer)


def test_failed_assertion_with_zero_aggregate_reward_is_a_finding(native_report):
    content, renderer, root, data, panel, paths = native_report
    native = panel.runs / "early-exit-failed.json"
    payload = json.loads(native.read_text())
    payload["verifier_result"]["rewards"].update(reward=0, private_check=1)
    native.write_text(json.dumps(payload))
    manifest = json.loads(panel.manifest.read_text())
    manifest["contract"]["cases"]["early-exit"]["checks"].append(
        {"pointer": "/verifier_result/rewards/private_check", "equals": 0}
    )
    panel.manifest.write_text(json.dumps(manifest))
    for path in panel.records.glob("*.json"):
        if path == panel.manifest:
            continue
        payload = json.loads(path.read_text())
        payload["manifest_sha256"] = panel.evidence.digest(panel.manifest)
        if payload["case"] == "early-exit" and not path.name.endswith("-failed.json"):
            # Both records share the contract. Retain the earlier result as unproven.
            payload["result_sha256"] = panel.evidence.digest(Path(payload["result"]))
        if path.name == "early-exit-failed.json":
            payload["result_sha256"] = panel.evidence.digest(native)
        path.write_text(json.dumps(payload))
    for source in data["sources"]:
        if source["kind"] != "task":
            source["sha256"] = panel.evidence.digest(root / source["path"])
    save(root, data)
    model = content.load(Path("report-content.json"), root)
    assert any(row["classification"] == "failed_control" for row in model.controls)
    assert "measurements/example/early-exit-failed.json" in renderer.render(model)[0].decode()


def test_new_task_revision_keeps_earlier_failure_historical(native_report):
    content, renderer, root, data, panel, _ = native_report
    current = content.load(Path("report-content.json"), root)
    published = renderer.refresh(current)
    assert "suite_report_error" not in published
    assert "available lineage is incomplete" in current.provenance["T1"][-1]["reason"]
    grading, dependencies, freshness = current.provenance["T1"][1:]
    assert grading["sources"] == dependencies["sources"] == ["tasks/example"]
    assert any(path.startswith("measurements/") for path in freshness["sources"])

    assert renderer.refresh(content.load(current.path, root))["written"] is False
    receipt = panel.records / "early-exit-failed.json"
    original = receipt.read_bytes()
    (panel.task / "verify.py").write_text("A revised synthetic verifier.\n")
    with pytest.raises(content.ContentError, match="Saved source bytes changed"):
        content.load(current.path, root)
    for source in data["sources"]:
        if source["kind"] == "task":
            source["sha256"] = panel.evidence.task_digest(panel.task)
        elif source["path"].endswith("verify.py"):
            source["sha256"] = panel.evidence.digest(panel.task / "verify.py")
    data["tasks"][0]["revision"] = panel.evidence.task_digest(panel.task)
    save(root, data)
    model = content.load(Path("report-content.json"), root)
    updated = renderer.refresh(model)
    assert "suite_report_error" not in updated
    report = (root / updated["report"]).read_text()
    html = (root / ".eval-author/report.html").read_text()
    assert updated["written"] is True
    assert "Earlier evidence was excluded after its material sources changed." in report
    assert "Earlier evidence was excluded after its material sources changed." in html
    assert receipt.read_bytes() == original
    assert "historical" in report
    assert "### ADVISORY" in report
    assert "historical, unresolved" in report
    old_revision = data["findings"][0]["tasks"][0]["revision"]
    scope = report.split("## Scope and Execution Evidence\n\n", 1)[1]
    assert old_revision not in report
    assert scope.count("**Earlier task revision:**") == 1


def test_native_mismatch_cannot_be_called_clean(native_report):
    content, renderer, root, data, panel, _ = native_report
    path = panel.runs / "alternative.json"
    native = json.loads(path.read_text())
    native["task_checksum"] = "wrong"
    path.write_text(json.dumps(native))
    for source in data["sources"]:
        if source["path"] == path.relative_to(root).as_posix():
            source["sha256"] = panel.evidence.digest(path)
    save(root, data)
    model = content.load(Path("report-content.json"), root)
    report = renderer.render(model)[0].decode()
    assert any(row["classification"] == "unproven" for row in model.controls)
    assert "no evidence of verifier tampering" not in report


@pytest.mark.parametrize(
    "run_alias,methods",
    [(None, None), ("retained-attempt", None), (None, ["tool_calls", "capabilities", "failure_cases"])],
)
def test_bound_measurements_compute_coverage_and_stale_evidence_blocks_render(
    tmp_path, monkeypatch, run_alias, methods
):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    content = importlib.import_module("report_content")
    renderer = content.load_module("audit_markdown_renderer", SCRIPTS / "render_report.py")
    shutil.copytree(EXAMPLE / "report-sources", tmp_path / "report-sources")
    shutil.copy2(EXAMPLE / "report-content.json", tmp_path / "report-content.json")
    aggregate = bound_gap(tmp_path, tmp_path / "coverage.json", "customer.lookup", run_id=run_alias, methods=methods)
    data = example_data(tmp_path)
    files = [
        tmp_path / "ETHOS.md",
        tmp_path / ".eval-author/audit.md",
        tmp_path / "baseline.atif.json",
        aggregate,
        *sorted((tmp_path / "baseline-measurements").rglob("coverage.json")),
    ]
    identifiers = {}
    for index, path in enumerate(files, 10):
        kind = (
            "measurement"
            if path == aggregate
            else "audit"
            if path.suffix == ".md" and path.name == "audit.md"
            else "run"
            if path.name == "baseline.atif.json"
            else "document"
        )
        source = {
            "id": f"S{index}",
            "kind": kind,
            "path": path.relative_to(tmp_path).as_posix(),
            "sha256": content.sha(path.read_bytes()),
        }
        data["sources"].append(source)
        identifiers[path] = source["id"]
    data["inputs"].update(audit=identifiers[tmp_path / ".eval-author/audit.md"], measurement=identifiers[aggregate])
    data["runs"] = [
        {"id": run_alias or "baseline", "task_id": "T1", "source": identifiers[tmp_path / "baseline.atif.json"]}
    ]
    data["tasks"][0]["run_ids"] = [run_alias or "baseline"]
    names = [row["name"] for row in content.load_audit_spec(tmp_path / ".eval-author/audit.md")["items"]]
    for mapping, name in zip(data["task_mappings"], names, strict=True):
        mapping["item"] = name
    for finding in data["findings"]:
        finding["items"] = []
    for recommendation in data["recommendations"]:
        recommendation["items"] = []
    save(tmp_path, data)
    model = content.load(Path("report-content.json"), tmp_path)
    report = renderer.render(model)[0].decode()
    assert "## Task requirements" in report
    assert len(model.requirements["T1"]) == 3
    assert "Not demonstrated" in report
    assert "Coverage of tools is unmeasured." not in report
    assert "Coverage of capabilities and failure cases is unmeasured." not in report
    summary = report.split("## Summary\n\n", 1)[1].split("### ADVISORY", 1)[0]
    if methods is None:
        assert "Coverage was partially measured: tools were measured" in summary
        assert "capabilities and failure cases remain unmeasured." in summary
        assert "To measure coverage" in report
    else:
        assert "Coverage was measured for capabilities, tools and failure cases" in summary
        assert "To measure coverage" not in summary
    trace = tmp_path / "baseline.atif.json"
    trace.write_text(trace.read_text() + "\n")
    with pytest.raises(content.ContentError, match="source_binding"):
        renderer.refresh(content.load(Path("report-content.json"), tmp_path))


def test_a_retained_verifier_failure_cannot_be_omitted_from_task_findings(native_report):
    content, renderer, root, data, _, _ = native_report
    data["findings"][0].update(basis="inspection", evidence=["S4"])
    save(root, data)
    with pytest.raises(content.ContentError, match="explained finding tied to the task revision and receipt"):
        renderer.refresh(content.load(Path("report-content.json"), root))
    assert not (root / renderer.OUTPUT).exists()


def test_private_control_requirements_are_linked_instead_of_copied(native_report):
    content, renderer, root, data, panel, _ = native_report
    private_text = "PRIVATE_FIXTURE_EXPECTED_ANSWER_DO_NOT_RENDER"
    manifest = json.loads(panel.manifest.read_text())
    manifest["contract"]["cases"]["early-exit"]["requirement"] = private_text
    panel.manifest.write_text(json.dumps(manifest))
    for path in panel.records.glob("*.json"):
        if path != panel.manifest:
            receipt = json.loads(path.read_text())
            receipt["manifest_sha256"] = panel.evidence.digest(panel.manifest)
            path.write_text(json.dumps(receipt))
    for source in data["sources"]:
        if source["kind"] != "task":
            source["sha256"] = panel.evidence.digest(root / source["path"])
    save(root, data)
    report = renderer.render(content.load(Path("report-content.json"), root))[0].decode()
    assert private_text not in report
    assert "reward files written by the agent must not replace evidence" in report


@pytest.mark.parametrize(
    ("extra_authorities", "result_binding"),
    [
        (0, None),
        (30, None),
        (0, "task-directory"),
        (0, "unrelated-file"),
        (0, "receipt-id-collision"),
        (0, "missing-binding"),
        (0, "wrong-result-digest"),
        (0, "duplicate-result"),
        (0, "external-artifact-unbound"),
        (0, "external-artifact-bound"),
        (0, "historical-task"),
        (0, "historical-task-mismatch"),
        (0, "historical-result"),
        (0, "historical-result-mismatch"),
    ],
)
def test_provenance_invalidates_material_authority_without_rewriting_retained_bindings(
    native_report, extra_authorities, result_binding
):
    from test_audit_provenance import _bind_source, _bind_task, _record, _save_selection

    content, renderer, root, data, panel, _ = native_report
    directory = panel.task.relative_to(root).as_posix()
    authority = "grading-authority.json"
    bindings = "retained-bindings.json"
    (root / authority).write_text('{"reference":"approved rule"}')
    dispatch = f"{directory}/dispatch.json"
    graph = {"verifier": []}
    (root / dispatch).write_text(
        json.dumps({"selector": "main", "routes": {"main": "verifier"}, "dependencies": graph})
    )
    with (panel.task / "task.toml").open("a") as config:
        config.write('\n[metadata]\ngrading_dispatch = "dispatch.json"\n')
    _bind_task(content, root, data)

    # Set up receipts produced from the fixture's initial revision before auditing it.
    manifest = json.loads(panel.manifest.read_text())
    manifest["task_sha256"] = data["tasks"][0]["revision"]
    panel.manifest.write_text(json.dumps(manifest))
    for source in data["sources"]:
        path = root / source["path"]
        if source["kind"] == "receipt":
            receipt = json.loads(path.read_text())
            receipt["manifest_sha256"] = panel.evidence.digest(panel.manifest)
            path.write_text(json.dumps(receipt))
        if source["kind"] in {"receipt", "manifest"}:
            source["sha256"] = panel.evidence.digest(path)
    save(root, data)
    baseline = content.load(Path("report-content.json"), root)
    receipts = [
        _record(content, root, row["path"], f"receipt-{index}", "receipt")
        for index, row in enumerate(baseline.controls)
        if row.get("result") and row["classification"] in {"passed", "failed_control", "false_rejection"}
    ]
    assert receipts
    material = [
        _record(content, root, dispatch, "dispatch", "config"),
        _record(content, root, f"{directory}/verify.py", "verifier", "scorer"),
        _record(content, root, baseline.sources[data["inputs"]["ethos"]]["path"], "ethos", "ethos"),
        _record(content, root, authority, "authority", "authority"),
    ]
    external = None
    if result_binding in {"external-artifact-unbound", "external-artifact-bound"}:
        path = "task-input.json"
        (root / path).write_text('{"input":"original"}')
        _bind_source(content, root, data, path, "S95")
        external = _record(content, root, path, "task-input", "task_artifact")
        if result_binding == "external-artifact-bound":
            material.append(external)
    for index in range(extra_authorities):
        path = f"authority-{index}.json"
        (root / path).write_text("{}")
        _bind_source(content, root, data, path, f"S{200 + index}")
        material.append(_record(content, root, path, f"authority-{index}", "authority"))
    if extra_authorities:
        assert len(receipts) * len(material) > 256
    results = list(receipts)
    historical_task = result_binding in {"historical-task", "historical-task-mismatch"}
    historical_result = result_binding in {"historical-result", "historical-result-mismatch"}
    if result_binding and external is None and not historical_task:
        result = next(
            row["result"] for row in baseline.controls if row.get("result") and row["classification"] == "passed"
        )
        result_id = results.pop()["path"] if result_binding == "receipt-id-collision" else "result"
        results.append(_record(content, root, result, result_id, "evidence"))
    if result_binding and external is None:
        revision = data["tasks"][0]["revision"]
        if result_binding != "unrelated-file":
            subject = _record(content, root, dispatch, "subject", "task")
            subject.update(path=directory, digest=revision, revision=revision, evidence=[])
        else:
            path = "unrelated.json"
            (root / path).write_text('{"unrelated":true}')
            _bind_source(content, root, data, path, "S96")
            subject = _record(content, root, path, "subject", "task")
            subject["revision"] = revision
        material.append(subject)
    retained = {
        row["id"]: {
            "evidence": {"id": row["id"], "digest": row["digest"]},
            "dependencies": [
                {key: record[key] for key in ("id", "digest", "revision")} | {"impact": "material"}
                for record in material
            ],
        }
        for row in results
    }
    if result_binding == "missing-binding":
        del retained["result"]
    elif result_binding == "wrong-result-digest":
        evidence = retained["result"]["evidence"]
        assert isinstance(evidence, dict)
        evidence["digest"] = "0" * 64
    (root / bindings).write_text(json.dumps(retained))
    _bind_source(content, root, data, authority, "S97")
    _bind_source(content, root, data, bindings, "S98")
    selection = {
        "artifacts": [*material, *results, _record(content, root, bindings, "bindings", "evidence")],
        "route": {"entrypoint": "dispatch", "expected_scorer": "verifier", "dependencies": graph},
        "freshness": [
            {
                "id": row["id"],
                "kind": "bindings",
                "source": "bindings",
                "pointer": "/" + row["id"].replace("~", "~0").replace("/", "~1"),
            }
            for row in results
        ],
    }
    if result_binding == "duplicate-result":
        selection["freshness"].append(dict(selection["freshness"][-1]))
    if external is not None and result_binding == "external-artifact-unbound":
        selection["artifacts"].append(external)
    _save_selection(content, root, data, selection)
    current = content.load(Path("report-content.json"), root)
    if external is not None:
        assert external["path"] in current.provenance["T1"][0]["sources"]
        expected_score = 2 if result_binding == "external-artifact-bound" else 1
        assert current.provenance["T1"][-1]["score"] == expected_score
        old_bindings = (root / bindings).read_bytes()
        (root / external["path"]).write_text('{"input":"revised"}')
        external.update(_record(content, root, external["path"], external["id"], external["role"]))
        next(row for row in data["sources"] if row["id"] == "S95")["sha256"] = external["digest"]
        data["sources"] = [row for row in data["sources"] if row["id"] != "S99"]
        _save_selection(content, root, data, selection)
        updated = content.load(current.path, root)
        assert updated.provenance["T1"][-1]["score"] == expected_score
        expected_reason = "available lineage is incomplete" if expected_score == 1 else "Earlier evidence was excluded"
        assert expected_reason in updated.provenance["T1"][-1]["reason"]
        assert (root / bindings).read_bytes() == old_bindings
        return
    if result_binding in {
        "unrelated-file",
        "receipt-id-collision",
        "missing-binding",
        "wrong-result-digest",
        "duplicate-result",
    }:
        assert current.provenance["T1"][-1]["score"] == 1
        assert "available lineage is incomplete" in current.provenance["T1"][-1]["reason"]
        if result_binding == "duplicate-result":
            assert current.provenance["T1"][-1]["sources"].count(results[-1]["path"]) == 1
        return
    assert current.provenance["T1"][-1]["score"] == 2
    assert "match their bound" in current.provenance["T1"][-1]["reason"]
    assert renderer.refresh(current)["written"]
    assert not renderer.refresh(content.load(current.path, root))["written"]

    old_bindings = (root / bindings).read_bytes()
    if historical_task or historical_result:
        (panel.task / "instruction.md").write_text("Revised task instructions.\n")
        new_revision = panel.evidence.task_digest(panel.task)
        data["tasks"][0]["revision"] = new_revision
        next(row for row in data["sources"] if row["kind"] == "task")["sha256"] = new_revision
        subject = next(row for row in material if row["id"] == "subject")
        subject.update(digest=new_revision, revision=new_revision)
        if result_binding in {"historical-task-mismatch", "historical-result-mismatch"}:
            mismatched_ids = ["result"] if historical_result else list(retained)
            for ident in mismatched_ids:
                dependencies = retained[ident]["dependencies"]
                assert isinstance(dependencies, list)
                bound_subject = next(dependency for dependency in dependencies if dependency["id"] == "subject")
                if historical_result:
                    bound_subject.update(digest=new_revision, revision=new_revision)
                else:
                    bound_subject["digest"] = "0" * 64
            (root / bindings).write_text(json.dumps(retained))
            binding_record = next(row for row in selection["artifacts"] if row["id"] == "bindings")
            binding_record.update(_record(content, root, bindings, "bindings", "evidence"))
            next(row for row in data["sources"] if row["id"] == "S98")["sha256"] = binding_record["digest"]
            old_bindings = (root / bindings).read_bytes()
        data["sources"] = [row for row in data["sources"] if row["id"] != "S99"]
        _save_selection(content, root, data, selection)
        updated = content.load(current.path, root)
        revision_row = updated.provenance["T1"][-1]
        assert revision_row["score"] == (2 if result_binding in {"historical-task", "historical-result"} else 1)
        assert "Earlier evidence was excluded" in revision_row["reason"]
        if historical_result:
            result_path = results[-1]["path"]
            assert result_path in revision_row["sources"]
            assert any(
                row.get("result") == result_path and row["classification"] == "stale" for row in updated.controls
            )
        assert renderer.refresh(updated)["written"]
        assert (root / bindings).read_bytes() == old_bindings
        return
    (root / authority).write_text('{"reference":"revised rule"}')
    with pytest.raises(content.ContentError, match="Saved source bytes changed"):
        content.load(current.path, root)
    new_authority = _record(content, root, authority, "authority", "authority")
    next(record for record in material if record["id"] == "authority").update(new_authority)
    for source in data["sources"]:
        if source["id"] == "S97":
            source["sha256"] = new_authority["digest"]
    data["sources"] = [row for row in data["sources"] if row["id"] != "S99"]
    _save_selection(content, root, data, selection)
    updated = content.load(current.path, root)
    assert updated.provenance["T1"][-1]["score"] == 2
    assert "Earlier evidence was excluded" in updated.provenance["T1"][-1]["reason"]
    assert renderer.refresh(updated)["written"]
    assert "Earlier evidence was excluded" in (root / ".eval-author/report.html").read_text()
    assert (root / bindings).read_bytes() == old_bindings

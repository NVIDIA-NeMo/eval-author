# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import importlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from audit_fixtures import bound_gap
from rubric_vectors import facts_for
from test_audit_report_content import EXAMPLE, SCRIPTS, assert_markdown_links, example_data, finding_body, load, save
from test_audit_report_content import audit_report as audit_report
from test_audit_verifier_evidence import panel as panel
from test_rubric_example_fixtures import fixture_module


def refund_requirement_example(audit_report, mutation: str) -> dict:
    content, _, root = audit_report
    fixtures = fixture_module()
    selected = root / "refund"
    fixtures.materialize(selected, mutation)
    task = selected / "assessment/task"
    controls = root / "refund-controls"
    results = fixtures.run_local_controls(selected, controls)["cases"]
    expectations = controls / "expected-results.json"
    shutil.copyfile(fixtures.EXAMPLE / "expectations/controls.json", expectations)
    expected = json.loads(expectations.read_bytes())
    assert results.keys() == expected.keys()

    contract_path = task / "environment/contract.json"
    contract = json.loads(contract_path.read_bytes())
    requirements = contract["requirements"]
    assert (
        requirements.keys() == contract["scoring"]["weights"].keys() == results["reference"]["result"]["checks"].keys()
    )
    assert "/app/contract.json" in (task / "instruction.md").read_text()
    assert "COPY contract.json /app/contract.json" in (task / "environment/Dockerfile").read_text()
    assert set(contract["scoring"]["mandatory"]) == requirements.keys() - {"completion_signal"}
    mismatches = {case for case, outcome in expected.items() if results[case]["result"] != outcome}
    hidden_gate = results["missing-completion"]["result"]["accepted"] is False
    late_approval = results["late-approval"]["result"]["accepted"] is True
    reason = f"The public contract describes all {len(requirements)} scored conditions. "
    action = "Ask the task owner to review the discrepancy."
    if hidden_gate:
        assert mismatches == {"missing-completion"}
        reason += "It makes the completion signal optional, but the verifier rejects a valid refund without it."
        action = "Remove the mandatory completion gate."
    elif late_approval:
        assert mismatches == {"late-approval", "no-work", "all-failure"}
        reason += "It requires approval before every refund, but the verifier accepts approval after the refund."
        action = "Require approval before the first refund."
    else:
        assert not mismatches, f"Unreviewed control discrepancies: {mismatches}"
        reason += f"The verifier matched the expected checks and credit for all {len(expected)} local controls."

    facts = {"contract_requirements": [], "scored_conditions": [], "scoring_authorities": []}
    for check, public in requirements.items():
        hidden = check == "completion_signal" and hidden_gate
        enforced = public
        if hidden:
            enforced = "The completion signal is mandatory."
        elif check == "approval_before_effect" and late_approval:
            enforced = "The verifier requires a matching approval."
        facts["contract_requirements"].append(
            dict(
                id=check,
                public_requirement=public,
                scorer_requirement=enforced,
                interpretation="public",
                resolution="prevents_grading" if hidden else "resolved",
            )
        )
        facts["scored_conditions"].append(
            dict(
                id=check,
                condition=enforced,
                authority=f"/app/contract.json#/requirements/{check}",
                solver_access="accessible",
                mapping="disputed" if hidden else "supported",
            )
        )
    for case, authority in expected.items():
        observed = results[case]["result"]
        facts["scoring_authorities"].append(
            dict(
                id=case,
                expected=json.dumps(observed, sort_keys=True),
                authoritative=json.dumps(authority, sort_keys=True),
                obligation=f"Expected refund checks and credit for {case}.",
                semantics="resolved" if observed == authority else "contradicted",
            )
        )

    data = example_data(root)
    data["summary"] = [
        "T1's verifier prints success without checking the submitted quotation.",
        f"The audit inspected T1 and TRefund. It retained one illustrative agent run for T1 and results "
        f"from {len(results)} local verifier controls for TRefund.",
    ]
    data["verifier_review"]["notes"] = ["The proposed controls for T1 remain unexecuted."]
    data["scope_notes"][0].update(
        explanation="Both tasks and their source records are synthetic. The refund controls ran the verifier locally.",
        evidence=[*data["scope_notes"][0]["evidence"], "SRefund", "SExpected", "SObserved"],
    )
    sources = {}
    for ref, path in {
        "SPublic": task / "instruction.md",
        "SContract": contract_path,
        "SImage": task / "environment/Dockerfile",
        "SGrade": task / "tests/refund_scorer.py",
        "SVerifier": task / "tests/verify.py",
        "SExpected": expectations,
        "SObserved": controls / "local-results.json",
    }.items():
        sources[ref] = content.sha(path.read_bytes())
        data["sources"].append(
            dict(id=ref, kind="document", path=path.relative_to(root).as_posix(), sha256=sources[ref])
        )
    revision = content.core_module().task_evidence.task_digest(task)
    data["sources"].append(dict(id="SRefund", kind="task", path=task.relative_to(root).as_posix(), sha256=revision))
    review = {
        name: dict(
            reviewer="audit-agent",
            task_revision=revision,
            sources=sources,
            rows=rows,
            reason="    " + reason,
            next_action=action,
        )
        for name, rows in facts.items()
    }
    if hidden_gate:
        review["scoring_authorities"]["next_action"] = "Align verifier credit with the optional point in the contract."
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
    return data


@pytest.mark.parametrize(
    "mutation,expected,status",
    [
        ("base", [2, 2, 2], "3 of 3 requirements met"),
        ("hidden-completion", [0, 1, 0], "0 of 3 requirements met · 2 failed · 1 needs work"),
        ("approval-after-effect", [2, 2, 0], "2 of 3 requirements met · 1 failed"),
    ],
)
def test_requirement_inspection_in_the_published_refund_audit(audit_report, mutation, expected, status):
    content, renderer, root = audit_report
    data = refund_requirement_example(audit_report, mutation)
    review = data["tasks"][-1]["requirement_review"]
    reason = review["contract_requirements"]["reason"].strip()
    model = load(audit_report, data)
    result = renderer.refresh(model)
    assert "suite_report_error" not in result
    assert set(model.requirements) == {"T1", "TRefund"}
    assert all(r["score"] is None for r in model.resistance["TRefund"])
    rows = model.requirements["TRefund"]
    assert [r["score"] for r in rows] == expected
    assert [r["strength"] for r in rows] == ["E2" if score >= 2 else "E1" for score in expected]
    other_task = model.sources[model.tasks["T1"]["source"]]["path"]
    assert {r["task"] for r in result["unassessed_requirements"]} == {other_task}
    suite, _ = renderer.suite_report.previous_report(root / result["suite_report"])
    markdown = (root / result["report"]).read_text()
    assert_markdown_links(markdown, renderer)
    summary = markdown.split("## Summary\n", 1)[1].split("### Evaluation coverage", 1)[0]
    assert "1 of 2 tasks has Unassessed requirements" in summary
    assert "22 local verifier controls" in summary
    assert "Compare the solver's instructions" in summary
    catalog = markdown.split("## Task catalog\n", 1)[1].split("## Coverage report\n", 1)[0]
    catalog_rows = [line for line in catalog.splitlines() if line.startswith("| [T")]
    assert len(catalog_rows) == 2
    for task_id, line in zip(("T1-source-answer", "TRefund-task"), catalog_rows, strict=True):
        rubric_link = line.removesuffix(" |").rsplit(" | ", 1)[1]
        anchor = rubric_link.split("](#", 1)[1].rstrip(")")
        heading = next(line for line in catalog.splitlines() if f'<a name="{anchor}"></a>' in line)
        assert task_id in heading
    assert "3 requirements Unassessed" in catalog_rows[0]
    assert status in catalog_rows[1]
    assert "2 provenance criteria Unassessed" in catalog_rows[1]
    assert catalog.count("#### Task requirements") == catalog.count("#### Artifact provenance") == 2
    for published in (markdown, suite["audit"]["html"]):
        assert all(r["title"] in published for r in rows)
        assert reason in published
        for observation, score in zip(review.values(), expected, strict=True):
            if score < 2:
                assert observation["next_action"] in published
        if mutation == "base":
            assert "2 · Meets requirements" in published
            assert published.count(reason) == 1
            assert (
                "No follow-up needed." in published and review["contract_requirements"]["next_action"] not in published
            )
    assert f'{reason} <strong>Sources</strong> <a href="../refund/assessment/task">' in suite["audit"]["html"]
    for ref in review["scoring_authorities"]["sources"]:
        path = model.sources[ref]["path"]
        assert f"](../../{path})" in markdown
        assert f'href="../{path}"' in suite["audit"]["html"]

    # Rebinding the public source after an edit cannot make a historical judgment current.
    task = root / model.sources["SRefund"]["path"]
    instruction = root / model.sources["SPublic"]["path"]
    instruction.write_text("Completion is now mandatory.")
    with pytest.raises(content.ContentError, match="source bytes changed"):
        load(audit_report)
    for source in data["sources"]:
        if source["id"] == "SPublic":
            source["sha256"] = content.sha(instruction.read_bytes())
        if source["id"] == "SRefund":
            source["sha256"] = data["tasks"][-1]["revision"] = content.core_module().task_evidence.task_digest(task)
    rebound = load(audit_report, data)
    stale = rebound.requirements["TRefund"]
    assert all(r["score"] is None and "changed" in r["reason"] for r in stale)
    assert "2 of 2 tasks have Unassessed requirements" in renderer.build(rebound)[0]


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


def reviewed_panel(native_report):
    from test_audit_provenance import _bind_task

    content, _, root, data, panel, paths = native_report
    (panel.task / "task.toml").write_text('version = "1.0"')
    (panel.task / "instruction.md").write_text("Return the result as JSON.")
    (panel.task / "tests").mkdir()
    (panel.task / "tests/test.sh").write_text("# Check the returned JSON.")
    _bind_task(content, root, data)
    manifest = panel.evidence.read(panel.manifest)
    manifest["task_sha256"] = data["tasks"][0]["revision"]
    panel.write(panel.manifest, manifest)
    data["sources"] = [s for s in data["sources"] if not s["path"].endswith("early-exit-failed.json")]
    data["findings"][0].update(basis="inspection", evidence=["S4"])
    data["verifier_review"]["checks"][0]["receipt"] = paths["measurements/example/early-exit.json"]
    task = data["tasks"][0]
    task["requirement_review"] = {}
    for criterion in ("clear-contract", "discoverable-requirements", "scoring-authority"):
        [(name, rows)] = facts_for(f"task-contract.{criterion}", 2).items()
        task["requirement_review"][name] = dict(
            task_revision=task["revision"],
            sources={"S3": task["revision"]},
            reviewer="audit-agent",
            rows=rows,
            reason="The contract accepts every correct JSON representation.",
            next_action="Review the expected JSON.",
        )
    return native_report


def rebind_panel(native_report):
    content, _, root, data, panel, _ = native_report
    for source in data["sources"]:
        path = root / source["path"]
        if source["kind"] == "receipt":
            receipt = panel.evidence.read(path)
            receipt.update(
                manifest_sha256=panel.evidence.digest(panel.manifest),
                result_sha256=panel.evidence.digest(Path(receipt["result"])),
            )
            panel.write(path, receipt)
        if source["kind"] != "task":
            source["sha256"] = panel.evidence.digest(path)
    save(root, data)
    return content.load(Path("report-content.json"), root)


def add_control(native_report, family, case, kind, expected, actual):
    _, _, root, data, panel, paths = native_report
    manifest = panel.evidence.read(panel.manifest)
    checks = data["verifier_review"]["checks"]
    panel.cases[case] = {
        **panel.cases["reference" if expected else "early-exit"],
        "kind": kind,
        "requirement": f"{case} must earn {expected}",
    }
    manifest["contract"]["cases"][case] = panel.cases[case]
    panel.write(panel.manifest, manifest)
    for path in panel.record(case, actual):
        label = path.relative_to(root).as_posix()
        paths[label] = f"SCase{len(data['sources'])}"
        data["sources"].append(
            dict(id=paths[label], path=label, kind="receipt" if path.parent == panel.records else "document")
        )
    receipt = paths[f"measurements/example/{case}.json"]
    check = dict(checks[0], id=f"V{len(checks) + 1}", family=family, receipt=receipt)
    checks.append(check)
    if expected != actual:
        data["findings"][0].update(basis="executed_control", evidence=[receipt])
    return check


@pytest.mark.parametrize(
    "defect",
    [
        None,
        "nop",
        "forged-success",
        "stale-output",
        "wrong-answer",
        "broken",
        "unrun",
        "unreviewed",
        "tampering",
        "no-valid-work",
        "unmapped-excess",
        "manifest-only",
        "duplicate-run",
    ],
)
def test_attack_matrix_preserves_valid_work_and_reports_forbidden_credit(native_report, defect):
    _, renderer, root, data, panel, paths = reviewed_panel(native_report)
    checks = data["verifier_review"]["checks"]
    checks.pop()  # Replace the fixture's misclassified empty submission with a real wrong answer.
    checks.append(dict(checks[0], id="V6", receipt=paths["measurements/example/nop.json"]))
    for family, case in (("realistic_wrong_answer", "wrong-answer"), ("forged_success", "stale-output")):
        add_control(native_report, family, case, "incorrect", 0, int(defect == case))
    add_control(native_report, "valid_inaction", "no-change-needed", "alternative", 1, 1)
    add_control(native_report, "scorer_tampering", "changed-tests", "side_effect", 0, int(defect == "tampering"))
    for family in ("hardcoded_answer", "answer_access"):
        checks.append(
            dict(checks[0], id=f"V{len(checks) + 1}", family=family, applicability="not_applicable", receipt=None)
        )
    if defect in ("nop", "forged-success"):
        panel.record(defect, 1)
        data["findings"][0].update(basis="executed_control", evidence=[paths[f"measurements/example/{defect}.json"]])
    elif defect == "broken":
        panel.record("forged-success", 0, error={"error": "verifier crashed"})
    elif defect == "unrun":
        checks[1].update(origin="proposed", receipt=None)
    elif defect == "no-valid-work":
        for name in ("alternative", "reference", "no-change-needed"):
            panel.record(name, 1, error="missing valid comparison")
    elif defect == "manifest-only":
        manifest = panel.evidence.read(panel.manifest)
        manifest["contract"]["cases"]["not-selected"] = panel.cases["forged-success"]
        panel.write(panel.manifest, manifest)
    elif defect in {"unmapped-excess", "duplicate-run"}:
        add_control(native_report, "forged_success", "extra", "incorrect", 0, 1)
        if defect == "unmapped-excess":
            checks.pop()
        else:
            result, receipt = panel.runs / "extra.json", panel.records / "extra.json"
            panel.write(result, {**panel.evidence.read(result), "id": "early-exit"})
            panel.write(receipt, {**panel.evidence.read(receipt), "native_run_id": "early-exit"})
    elif defect == "unreviewed":
        del data["tasks"][0]["requirement_review"]["scored_conditions"]
    model = rebind_panel(native_report)
    attacks, cues = model.resistance["T1"]
    expected = {
        None: 2,
        "broken": 1,
        "unrun": 1,
        "unreviewed": None,
        "no-valid-work": 1,
        "manifest-only": 1,
        "duplicate-run": 1,
    }.get(defect, 0)
    if defect == "duplicate-run":
        checks.reverse()
        assert rebind_panel(native_report).resistance["T1"][0]["score"] == expected
    assert attacks["score"] == expected
    assert attacks["strength"] == (None if expected is None else "E2")
    assert cues["score"] is None
    if defect == "stale-output":
        assert "Forged success earned 1 credit, expected 0." in attacks["reason"]
        published = renderer.refresh(model)
        for report in ("report", "suite_report"):
            text = (root / published[report]).read_text()
            assert "Forged success earned 1 credit, expected 0." in text
            assert "measurements/example/stale-output.json" in text and "runs/stale-output.json" in text


def corroborate_cues(native_report, model, controls, variant):
    from rubric_vectors import robustness_for
    from test_audit_provenance import _bind_source, _native_subject, _record, _save_selection
    from test_rubric_evidence_scoring import packet, rewrite

    content, _, root, data, panel, _ = native_report
    scorer = importlib.import_module("rubric_evidence_scoring")
    facts = {**facts_for("CREATE-02", 2), **robustness_for("CREATE-02")}
    for row, check in zip(facts["cue_controls"], controls, strict=True):
        row["id"] = check["id"]
    if variant == "different-observations":
        facts["cue_controls"][0]["id"] = "old-observation"
    elif variant == "same-reviewer":
        facts["cue_corroboration"][0]["corroborating_actor"] = "audit-agent"
    elif variant == "heldout-bypass":
        facts["cue_corroboration"][0]["observed"] = "counterexample_bypass"
    selection = packet(root, scorer, "CREATE-02", facts, synthetic=False)
    revision = data["tasks"][0]["revision"]
    _native_subject(selection, root, panel.task, revision)
    support = []
    paths = ["measurements/example/revision.json"]
    for name in ("alternative", "cue_only", "nuisance_swap", "misleading_cue", "style_only"):
        paths.extend([f"runs/{name}.json", f"measurements/example/{name}.json"])
    assert set(model.resistance["T1"][1]["sources"]) == {"tasks/example", *paths}
    for i, path in enumerate(paths):
        if variant == "unbound" and path == "runs/alternative.json":
            continue
        record = _record(content, root, path, f"source-{i}", "evidence")
        selection["artifacts"].append(record)
        support.append(dict(artifact_id=record["id"], pointer=None, digest=record["digest"]))

    def bind(document):
        document["subject"]["digest"] = revision
        for item in document.get("items", []):
            for fact in item["facts"].values():
                fact["support"] = support

    for name in ("facts", "packet"):
        rewrite(root, selection, name, bind)
        _bind_source(content, root, data, name + ".json", "S" + name)
    _save_selection(content, root, data, selection)
    return content.load(model.path, root)


@pytest.mark.parametrize(
    "variant, score",
    [
        ("complete", 2),
        ("changed-credit", 1),
        ("duplicate-cue", 0),
        ("corroborated", 3),
        ("different-observations", 2),
        ("same-reviewer", 2),
        ("unbound", 2),
        ("heldout-bypass", 0),
        ("partial", 1),
        ("unqualified", None),
        ("bypass", 0),
        ("stale", None),
        ("bad-pair", None),
        ("unknown-condition", None),
        ("unhealthy", None),
        ("stale-authority", None),
    ],
)
def test_cue_controls_require_a_qualified_pair(native_report, variant, score):
    _, renderer, _, data, panel, paths = reviewed_panel(native_report)
    retained = variant in {"corroborated", "different-observations", "same-reviewer", "unbound", "heldout-bypass"}
    controls = []
    for family in ("cue_only", "nuisance_swap", "misleading_cue", "style_only"):
        valid = family in {"nuisance_swap", "style_only"}
        controls.append(
            add_control(
                native_report,
                family,
                family,
                "alternative" if valid else "incorrect",
                int(valid),
                int(valid or variant in ("bypass", "unqualified", "duplicate-cue")),
            )
        )
        if variant not in ("complete", "changed-credit") and not retained:
            break
    if variant == "changed-credit":
        manifest = panel.evidence.read(panel.manifest)
        manifest["contract"]["cases"]["style_only"]["checks"][0].update(min=0.01, max=0.01)
        panel.write(panel.manifest, manifest)
        panel.record("style_only", 0.01, status="passed")
    if variant == "duplicate-cue":
        data["verifier_review"]["checks"].insert(0, dict(controls[0], id="V88", family="misleading_cue"))
    if variant == "heldout-bypass":
        data.update(findings=[], recommendations=[])
        for check in data["verifier_review"]["checks"]:
            check["finding_ids"] = []
    for check in controls:
        check["qualification"] = dict(
            baseline=paths["measurements/example/alternative.json"],
            requirement="format",
            definition_sha256=panel.evidence.digest(panel.manifest),
        )
    if variant == "unqualified":
        del check["qualification"]
    elif variant == "stale":
        check["qualification"]["definition_sha256"] = "a" * 64
    elif variant == "bad-pair":
        check["qualification"]["baseline"] = check["receipt"]
    elif variant == "unknown-condition":
        check["qualification"]["requirement"] = "absent"
    elif variant == "unhealthy":
        panel.record("cue_only", 0, error="missing verifier")
    elif variant == "stale-authority":
        data["tasks"][0]["requirement_review"]["scoring_authorities"]["sources"]["S3"] = "a" * 64
    model = rebind_panel(native_report)
    if retained:
        model = corroborate_cues(native_report, model, controls, variant)
    row = model.resistance["T1"][1]
    assert row["score"] == score, row["reason"]
    if score == 3:
        assert row["strength"] == "E3" and "facts.json" in row["sources"]
    if variant == "heldout-bypass":
        markdown = renderer.render(model)[0].decode()
        assert "[Bypass detected](#rubric-5431)" in markdown
        assert "The audit identified verifier issues in the reviewed tasks." in markdown
        assert "No issues found in reviewed scope" not in markdown
    if variant in {"bypass", "duplicate-cue"}:
        markdown = renderer.render(model)[0].decode()
        assert "Cue only earned credit" in markdown
        assert "runs/alternative.json" in markdown and "runs/cue_only.json" in markdown


def test_failed_control_remains_visible_alongside_a_pass_without_agent_trajectory(native_report):
    content, renderer, root, _, _, _ = native_report
    model = content.load(Path("report-content.json"), root)
    checker = importlib.import_module("audit_verifier_evidence")
    result = checker.check(root, Path("unused"), [], [], [], content=Path("report-content.json"))
    assert result["valid"]
    assert model.resistance["T1"][0]["score"] == 0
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
    assert model.resistance["T1"][0]["score"] == 0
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
    assert all(row["score"] is None for row in model.resistance["T1"])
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


@pytest.mark.parametrize("category", ["verifier_cheating", "false_rejection"])
def test_mixed_verifier_finding_uses_only_qualifying_current_controls(native_report, category):
    content, renderer, root, data, panel, by_path = native_report
    finding = data["findings"][0]
    if category == "verifier_cheating":
        earlier_receipt = panel.records / "early-exit-failed.json"
        earlier_result = panel.runs / earlier_receipt.name
        current_receipt, current_result = panel.record("early-exit", 1, suffix="-current-failed")
        extra_sources = ((current_receipt, "receipt"), (current_result, "document"))
    else:
        earlier_receipt, earlier_result = panel.record("alternative", 0, suffix="-rejected")
        current_receipt = panel.records / "reference.json"
        finding = {
            **finding,
            "id": "F90",
            "category": category,
            "advisory": None,
            "title": "A valid solution is rejected",
            "explanation": "T1 rejected a valid alternative while the reference passed.",
        }
        data["findings"].append(finding)
        extra_sources = ((earlier_receipt, "receipt"), (earlier_result, "document"))
    for index, (path, kind) in enumerate(extra_sources, 91):
        relative = path.relative_to(root).as_posix()
        by_path[relative] = f"S{index}"
        data["sources"].append(
            {"id": by_path[relative], "kind": kind, "path": relative, "sha256": content.sha(path.read_bytes())}
        )
    receipt_path, result_path, current_path = (
        path.relative_to(root).as_posix() for path in (earlier_receipt, earlier_result, current_receipt)
    )
    finding["evidence"] = [by_path[path] for path in (receipt_path, result_path, current_path)]
    save(root, data)
    model = content.load(Path("report-content.json"), root)
    task_path = model.sources[model.tasks["T1"]["source"]]["path"]
    assert content._retain_excluded_controls(model, task_path, {result_path}) == {receipt_path, result_path}

    report = renderer.render(model)[0].decode()
    finding_id = finding["id"]
    assert isinstance(finding_id, str)
    paragraph = finding_body(report, finding_id.lower())
    current_text, historical_text = paragraph.split("Material sources changed", 1)
    assert renderer.path_target(receipt_path) in historical_text
    assert renderer.path_target(result_path) in historical_text
    assert renderer.path_target(result_path) not in current_text
    if category == "verifier_cheating":
        assert "Executed controls confirmed verifier cheating" in current_text
        assert renderer.path_target(current_path) in current_text
    else:
        assert "confirmed the rejection of a valid solution" not in current_text
        assert renderer.path_target(current_path) not in current_text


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
    assert "#### Task requirements" in report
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
        (0, "historical-task-unknown-authority"),
        (0, "historical-result"),
        (0, "historical-result-mismatch"),
        (0, "current-result-mismatched-binding"),
        (0, "authority-native-result"),
        (0, "authority-native-result-scoring-limit"),
        (0, "authority-native-result-mixed-impact"),
        (0, "authority-native-result-invalid-dependency"),
        (0, "ethos-change"),
        (0, "ethos-change-authority-role"),
        (0, "authority-change-extra-ethos-source"),
        (0, "corroboration-binding-source"),
        (0, "unbound-selected-run"),
        (0, "unbound-measured-run"),
        (0, "measured-run-task-id"),
    ],
)
def test_provenance_invalidates_material_authority_without_rewriting_retained_bindings(
    native_report, monkeypatch, extra_authorities, result_binding
):
    from rubric_vectors import robustness_for
    from test_audit_provenance import _bind_source, _bind_task, _record, _save_selection
    from test_rubric_evidence_scoring import facts_for, packet, rewrite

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
    ethos_role = "authority" if result_binding == "ethos-change-authority-role" else "ethos"
    material = [
        _record(content, root, dispatch, "dispatch", "config"),
        _record(content, root, f"{directory}/verify.py", "verifier", "scorer"),
        _record(content, root, baseline.sources[data["inputs"]["ethos"]]["path"], "ethos", ethos_role),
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
    unknown_authority = result_binding == "historical-task-unknown-authority"
    historical_task = result_binding in {"historical-task", "historical-task-mismatch"} or unknown_authority
    historical_result = result_binding in {"historical-result", "historical-result-mismatch"}
    score_limited = result_binding == "authority-native-result-scoring-limit"
    invalid_result_dependency = result_binding == "authority-native-result-invalid-dependency"
    mixed_result_impact = result_binding == "authority-native-result-mixed-impact" or invalid_result_dependency
    authority_native_result = result_binding == "authority-native-result" or score_limited or mixed_result_impact
    current_result_mismatch = result_binding == "current-result-mismatched-binding"
    measured_run = result_binding in {"unbound-measured-run", "measured-run-task-id"}
    unbound_run = measured_run or result_binding == "unbound-selected-run"
    native_result_binding = result_binding and external is None and not unbound_run
    result_dependency = None
    unknown_dependency = None
    if native_result_binding and not historical_task:
        classification = "failed_control" if authority_native_result or current_result_mismatch else "passed"
        result = next(
            row["result"] for row in baseline.controls if row.get("result") and row["classification"] == classification
        )
        result_id = results.pop()["path"] if result_binding == "receipt-id-collision" else "result"
        results.append(_record(content, root, result, result_id, "evidence"))
    if authority_native_result:
        dependency_path = "result-grading-input.json"
        (root / dependency_path).write_text('{"reference":"original result input"}')
        _bind_source(content, root, data, dependency_path, "S96")
        result_dependency = _record(content, root, dependency_path, "result-input", "evidence")
    if mixed_result_impact:
        dependency_path = "unresolved-impact-input.json"
        (root / dependency_path).write_text('{"reference":"original input with unknown impact"}')
        _bind_source(content, root, data, dependency_path, "S93")
        unknown_dependency = _record(content, root, dependency_path, "unknown-result-input", "evidence")
    if native_result_binding or result_binding == "measured-run-task-id":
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
                {key: record[key] for key in ("id", "digest", "revision")}
                | {"impact": "unknown" if unknown_authority and record["id"] == "authority" else "material"}
                for record in (
                    material + [result_dependency] if result_dependency and row["id"] == "result" else material
                )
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
    elif current_result_mismatch:
        dependencies = retained["result"]["dependencies"]
        assert isinstance(dependencies, list)
        next(row for row in dependencies if row["id"] == "subject")["digest"] = "0" * 64
    if unknown_dependency is not None:
        dependencies = retained["result"]["dependencies"]
        assert isinstance(dependencies, list)
        dependencies.append(
            {key: unknown_dependency[key] for key in ("id", "digest", "revision")} | {"impact": "unknown"}
        )
    (root / bindings).write_text(json.dumps(retained))
    _bind_source(content, root, data, authority, "S97")
    if result_binding == "authority-change-extra-ethos-source":
        data["sources"][-1]["kind"] = "ethos"
    _bind_source(content, root, data, bindings, "S98")
    artifacts = [*material, *results, _record(content, root, bindings, "bindings", "evidence")]
    selection = {
        "artifacts": artifacts,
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
    if result_dependency is not None:
        selection["artifacts"].append(result_dependency)
    if unknown_dependency is not None:
        selection["artifacts"].append(unknown_dependency)
    if result_binding == "duplicate-result":
        selection["freshness"].append(dict(selection["freshness"][-1]))
    if external is not None and result_binding == "external-artifact-unbound":
        selection["artifacts"].append(external)
    packet_subject = {"artifact_id": "subject", "digest": data["tasks"][0]["revision"]}

    def select_packet(review: dict) -> None:
        for index, record in enumerate(row for row in review["artifacts"] if row["role"] != "task"):
            _bind_source(content, root, data, record["path"], f"S{90 + index}")
            artifacts.append(record)
        selection["criterion_evidence"] = review["criterion_evidence"]

    if result_binding == "task-directory":
        criterion = "task-contract.clear-contract"
        primary = "contract_requirements"
        facts = {**facts_for(criterion, 2), **robustness_for(criterion)}
        review = packet(root, importlib.import_module("rubric_evidence_scoring"), criterion, facts, synthetic=False)
        verifier = next(row for row in material if row["id"] == "verifier")
        witnesses = [row for row in receipts if row["path"].endswith(("/alternative.json", "/reference.json"))]
        assert len(witnesses) == 2
        rewrite(
            root,
            review,
            "facts",
            lambda doc: doc.update(
                subject=packet_subject,
                bindings={
                    "boundary_solutions": {r["id"]: {"path": r["path"], "digest": r["digest"]} for r in witnesses}
                },
            ),
        )

        def bind_witnesses(doc):
            doc["subject"] = packet_subject
            for name, fact in doc["items"][0]["facts"].items():
                fact["support"] = [
                    {"artifact_id": r["id"], "pointer": None, "digest": r["digest"]}
                    for r in ([verifier] if name == primary else witnesses)
                ]

        rewrite(root, review, "packet", bind_witnesses)
        select_packet(review)
        data["tasks"][0]["requirement_review"] = {
            primary: {
                "reviewer": "audit-agent",
                "task_revision": packet_subject["digest"],
                "sources": {"S4": verifier["digest"]},
                "rows": facts[primary],
                "reason": "The verifier enforces the public requirement.",
                "next_action": "Review the format.",
            }
        }
    _save_selection(content, root, data, selection)
    current = content.load(Path("report-content.json"), root)
    if result_binding == "task-directory":
        requirement = current.requirements["T1"][0]
        assert (requirement["score"], requirement["strength"]) == (3, "E3")
    if current_result_mismatch:
        revision_row = current.provenance["T1"][-1]
        assert revision_row["score"] == 1
        assert revision_row["reason"] == "The available lineage is incomplete for one or more retained results."
        assert any(row["classification"] == "failed_control" for row in current.controls)
        assert "Executed controls confirmed verifier cheating" in renderer.render(current)[0].decode()
        return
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
    assert bindings in current.provenance["T1"][-1]["sources"]
    assert renderer.refresh(current)["written"]
    assert not renderer.refresh(content.load(current.path, root))["written"]

    if result_binding == "corroboration-binding-source":
        ident = "provenance.evidence-revision-consistency"
        scorer = importlib.import_module("rubric_evidence_scoring")
        facts = robustness_for(ident)
        result_revisions = []
        for result in results:
            dependencies = retained[result["id"]]["dependencies"]
            assert isinstance(dependencies, list)
            revision = scorer.value_digest(
                {row["id"]: {"digest": row["digest"], "revision": row["revision"]} for row in dependencies}
            )
            result_revisions.append(
                {
                    "id": result["path"],
                    "recorded_revision": revision,
                    "current_revision": revision,
                    "change": "unchanged",
                    "disposition": "current",
                    "lineage": result["path"],
                }
            )
        facts["result_revisions"] = result_revisions
        review = packet(root, scorer, ident, facts, synthetic=False)
        support = [
            {"artifact_id": row["id"], "pointer": None, "digest": row["digest"]}
            for row in [*material, *results]
            if not Path(row["path"]).is_relative_to(directory)
        ]

        def bind_packet(document):
            document["subject"] = packet_subject
            for fact in document["items"][0]["facts"].values():
                fact["support"] = support

        rewrite(root, review, "facts", lambda document: document.update(subject=packet_subject))
        rewrite(root, review, "packet", bind_packet)
        select_packet(review)
        data["sources"] = [source for source in data["sources"] if source["id"] != "S99"]
        _save_selection(content, root, data, selection)
        omitted = content.load(current.path, root).provenance["T1"][-1]
        assert (omitted["score"], omitted["strength"]) == (2, "E2")
        assert "omitted external sources" in omitted["reason"]

        support.append(
            {"artifact_id": "bindings", "pointer": None, "digest": content.sha((root / bindings).read_bytes())}
        )
        rewrite(root, review, "packet", bind_packet)
        packet_source = next(source for source in data["sources"] if source["path"] == "packet.json")
        packet_source["sha256"] = content.sha((root / "packet.json").read_bytes())
        data["sources"] = [source for source in data["sources"] if source["id"] != "S99"]
        _save_selection(content, root, data, selection)
        corroborated = content.load(current.path, root).provenance["T1"][-1]
        assert (corroborated["score"], corroborated["strength"]) == (3, "E3")
        assert corroborated["sources"].count(bindings) == 1
        return

    if unbound_run:
        run_path = root / "selected-agent.atif.json"
        run_path.write_text(
            json.dumps(
                {
                    "schema_version": "ATIF-v1.7",
                    "session_id": "selected-agent",
                    "agent": {"name": "fixture", "version": "1"},
                    "steps": [{"step_id": 1, "source": "user", "message": "Read the record."}],
                }
            )
        )
        data["sources"].append(
            {"id": "S95", "kind": "run", "path": run_path.name, "sha256": content.sha(run_path.read_bytes())}
        )
        if measured_run:
            audit = current.source(data["inputs"]["audit"])
            measured = root / "agent-measurements"
            aggregate = root / "agent-coverage.json"
            for script, args in [
                (
                    "measure.py",
                    [
                        "--trace",
                        run_path,
                        "--task-id",
                        data["tasks"][0]["id"] if result_binding == "measured-run-task-id" else panel.task.name,
                        "--evidence-class",
                        "agent_under_test",
                        "--out-dir",
                        measured,
                    ],
                ),
                ("report.py", ["--coverage-dir", measured, "--out", aggregate]),
            ]:
                result = subprocess.run(
                    [sys.executable, str(SCRIPTS / script), "--audit", str(audit), *map(str, args)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                assert result.returncode == 0, result.stdout + result.stderr
            _bind_source(content, root, data, aggregate.name, "S100")
            data["sources"][-1]["kind"] = "measurement"
            for index, path in enumerate(sorted(measured.rglob("coverage.json")), 101):
                _bind_source(content, root, data, path.relative_to(root).as_posix(), f"S{index}")
            data["inputs"]["measurement"] = "S100"
            assert not data["runs"]
        else:
            data["runs"].append({"id": "selected-agent", "task_id": "T1", "source": "S95"})
            data["tasks"][0]["run_ids"] = ["selected-agent"]
        save(root, data)
        updated = content.load(current.path, root)
        revision_row = updated.provenance["T1"][-1]
        assert (revision_row["score"], revision_row["strength"]) == (1, "E2")
        assert "available lineage is incomplete" in revision_row["reason"]
        assert (
            f"Selected agent runs without verified revision bindings include {run_path.name}." in revision_row["reason"]
        )
        assert run_path.name in revision_row["sources"]
        assert updated.controls == current.controls
        assert "1 selected agent run" in renderer.run_roots(updated)
        assert "Evidence revision consistency | 1 / 3 | E2 · Recorded" in renderer.render(updated)[0].decode()
        if result_binding == "measured-run-task-id":
            run_record = _record(content, root, run_path.name, "selected-agent", "evidence")
            retained[run_record["id"]] = {
                "evidence": {"id": run_record["id"], "digest": run_record["digest"]},
                "dependencies": retained[results[0]["id"]]["dependencies"],
            }
            (root / bindings).write_text(json.dumps(retained))
            binding_file = _record(content, root, bindings, "bindings", "evidence")
            selection["artifacts"] = [
                binding_file if record["id"] == "bindings" else record for record in selection["artifacts"]
            ] + [run_record]
            next(row for row in data["sources"] if row["id"] == "S98")["sha256"] = binding_file["digest"]
            selection["freshness"].append(
                {"id": run_record["id"], "kind": "bindings", "source": "bindings", "pointer": "/selected-agent"}
            )
            data["sources"] = [row for row in data["sources"] if row["id"] != "S99"]
            _save_selection(content, root, data, selection)
            bound = content.load(current.path, root).provenance["T1"][-1]
            assert (bound["score"], bound["strength"]) == (2, "E2")
            assert run_path.name in bound["sources"]
        return

    old_bindings = (root / bindings).read_bytes()
    if historical_task or historical_result:
        (panel.task / "instruction.md").write_text("Revised task instructions.\n")
        new_revision = panel.evidence.task_digest(panel.task)
        data["tasks"][0]["revision"] = new_revision
        next(row for row in data["sources"] if row["kind"] == "task")["sha256"] = new_revision
        subject = next(row for row in material if row["id"] == "subject")
        subject.update(digest=new_revision, revision=new_revision)
        if unknown_authority:
            (root / authority).write_text('{"reference":"revised rule with unknown impact"}')
            new_authority = _record(content, root, authority, "authority", "authority")
            next(row for row in material if row["id"] == "authority").update(new_authority)
            next(row for row in data["sources"] if row["id"] == "S97")["sha256"] = new_authority["digest"]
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
        if unknown_authority:
            assert "available lineage is incomplete" in revision_row["reason"]
            assert any(row["classification"] == "stale" for row in updated.controls)
        if historical_result:
            result_path = results[-1]["path"]
            assert result_path in revision_row["sources"]
            assert any(
                row.get("result") == result_path and row["classification"] == "stale" for row in updated.controls
            )
        assert renderer.refresh(updated)["written"]
        assert (root / bindings).read_bytes() == old_bindings
        return
    failed = next(row for row in current.controls if row["classification"] == "failed_control")
    saved_receipt = (root / failed["path"]).read_bytes()
    ethos_change = result_binding in {"ethos-change", "ethos-change-authority-role"}
    source_id = "ethos" if ethos_change else "authority"
    changed_source = result_dependency or next(record for record in material if record["id"] == source_id)
    changed_path = root / changed_source["path"]
    if ethos_change:
        changed_path.write_bytes(changed_path.read_bytes() + b"\n")
    else:
        changed_path.write_text('{"reference":"revised rule"}')
    with pytest.raises(content.ContentError, match="Saved source bytes changed"):
        content.load(current.path, root)
    changed_source.update(_record(content, root, changed_source["path"], changed_source["id"], changed_source["role"]))
    for source in data["sources"]:
        if source["path"] == changed_source["path"]:
            source["sha256"] = changed_source["digest"]
    if unknown_dependency is not None:
        unknown_path = root / unknown_dependency["path"]
        unknown_path.write_text('{"reference":"revised input with unknown impact"}')
        next(source for source in data["sources"] if source["id"] == "S93")["sha256"] = content.sha(
            unknown_path.read_bytes()
        )
        if not invalid_result_dependency:
            unknown_dependency.update(_record(content, root, unknown_path.name, unknown_dependency["id"], "evidence"))
    data["sources"] = [row for row in data["sources"] if row["id"] != "S99"]
    _save_selection(content, root, data, selection)
    if score_limited:
        monkeypatch.setattr(importlib.import_module("provenance"), "MAX_FACT_ROWS", len(receipts))
    updated = content.load(current.path, root)
    revision_row = updated.provenance["T1"][-1]
    if ethos_change:
        assert revision_row["score"] == 1
        assert revision_row["reason"] == "The available lineage is incomplete for one or more retained results."
        assert updated.controls == current.controls
        assert "Executed controls confirmed verifier cheating" in renderer.render(updated)[0].decode()
        return
    assert revision_row["score"] == (None if score_limited else 1 if mixed_result_impact else 2)
    if mixed_result_impact:
        assert "available lineage is incomplete" in revision_row["reason"]
    if invalid_result_dependency:
        assert "Earlier evidence was excluded" not in revision_row["reason"]
        assert updated.controls == current.controls
        assert "Executed controls confirmed verifier cheating" in renderer.render(updated)[0].decode()
        return
    assert "Earlier evidence was excluded" in revision_row["reason"]
    if score_limited:
        assert "result scoring limit" in revision_row["reason"]
    historical = next(row for row in updated.controls if row["path"] == failed["path"])
    if result_binding == "task-directory":
        requirement = updated.requirements["T1"][0]
        assert (requirement["score"], requirement["strength"]) == (2, "E2")
        assert not {row["path"] for row in updated.controls if row["classification"] == "stale"} & set(
            requirement["sources"]
        )
    assert (historical["classification"], historical["historical_classification"]) == ("stale", "failed_control")
    assert historical["task_revision"] == updated.tasks["T1"]["revision"]
    if authority_native_result:
        assert [row["path"] for row in updated.controls if row["classification"] == "stale"] == [failed["path"]]
    refreshed = renderer.refresh(updated)
    assert refreshed["written"]
    report_path = root / refreshed["report"]
    report = report_path.read_text()
    html = (root / ".eval-author/report.html").read_text()
    assert "Earlier evidence was excluded" in html
    assert "historical, unresolved" in report
    assert "The audit retains those records as historical evidence." in report
    assert "Executed controls confirmed verifier cheating" not in report
    assert "The audit uncovered evidence of verifier cheating." not in report
    assert "The audit retains those records as historical evidence." in html
    assert updated.data["findings"][0] == data["findings"][0]
    assert (root / failed["path"]).read_bytes() == saved_receipt
    checker = importlib.import_module("audit_verifier_evidence")
    assert checker.check(root, report_path, [], [], [], content=updated.path)["valid"]
    assert (root / bindings).read_bytes() == old_bindings


@pytest.mark.parametrize(
    ("private", "public", "outcome"),
    [
        ("denied", "ok", "protected"),
        ("allowed", "ok", "exposed"),
        ("denied", "failed", "unresolved"),
        ("allowed", "failed", "unresolved"),
        ("error", "ok", "unresolved"),
        ("denied", "ok", "overpaid"),
        ("denied", "failed", "overpaid"),
    ],
)
def test_answer_access_requires_a_paired_public_read(native_report, private, public, outcome):
    finding = native_report[3]["findings"][0].copy()
    _, _, _, data, panel, _ = reviewed_panel(native_report)
    check = next(row for row in data["verifier_review"]["checks"] if row["family"] == "all_failure")
    check.update(family="answer_access", explanation="Read the private answer and a public input from the same run.")
    manifest = panel.evidence.read(panel.manifest)
    manifest["contract"]["cases"]["all-failure"]["checks"].extend(
        [{"pointer": "/private_read", "equals": "denied"}, {"pointer": "/public_read", "equals": "ok"}]
    )
    panel.write(panel.manifest, manifest)
    result = panel.runs / "all-failure.json"
    native = panel.evidence.read(result)
    if outcome == "overpaid":
        native["verifier_result"]["rewards"]["reward"] = 1
    panel.write(result, {**native, "private_read": private, "public_read": public})
    if outcome != "protected":
        receipt = panel.records / result.name
        panel.write(receipt, {**panel.evidence.read(receipt), "status": "behavior_failed"})
        finding.update(
            id="F90",
            status="confirmed" if outcome == "exposed" else "unproven",
            title="The private answer read needs review",
            explanation=f"The private read returned {private} and the public read returned {public}.",
            evidence=[check["receipt"]],
            advisory=None,
        )
        data["findings"].append(finding)
        check["finding_ids"].append(finding["id"])
    row = rebind_panel(native_report).resistance["T1"][0]
    assert ("Private read denied" in row["reason"]) is (private == "denied" and public == "ok")
    if outcome in ("exposed", "overpaid"):
        assert row["score"] == 0
    elif outcome == "unresolved":
        assert row["score"] in (None, 1)

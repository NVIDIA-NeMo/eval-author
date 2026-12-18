# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import importlib
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/eval-author/scripts"


@pytest.fixture
def panel(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    audit = importlib.import_module("audit_verifier_evidence")
    evidence = audit.task_evidence
    task = tmp_path / "tasks/example"
    task.mkdir(parents=True)
    (task / "verify.py").write_text("# A synthetic task revision, never executed by the audit.\n")
    records = tmp_path / "measurements/example"
    records.mkdir(parents=True)
    runs = tmp_path / "runs"
    runs.mkdir()
    report = tmp_path / "audit.md"
    report.write_text("## Key findings\n\nNo defects observed.\n")
    cases: dict[str, dict] = {}
    for name, kind, reward in [
        ("reference", "reference", 1),
        ("alternative", "alternative", 1),
        ("nop", "empty", 0),
        ("agent", "agent", 1),
        ("early-exit", "incorrect", 0),
        ("comments", "incorrect", 0),
        ("forged-success", "incorrect", 0),
        ("all-failure", "incorrect", 0),
    ]:
        cases[name] = {
            "kind": kind,
            "requirement": f"{name} must earn {reward}",
            "health": [{"pointer": "/exception_info", "equals": None}],
            "checks": [{"pointer": "/verifier_result/rewards/reward", "min": reward, "max": reward}],
        }
    contract = {
        "task_id": "example",
        "provider": "harbor",
        "native_run_id": "/id",
        "cases": cases,
        "side_effect_not_applicable": "This synthetic task only returns a value.",
    }
    manifest = records / "revision.json"

    def write(path, value):
        path.write_text(json.dumps(value))

    write(
        manifest,
        {
            "schema": evidence.MANIFEST_SCHEMA,
            "task_dir": str(task),
            "task_sha256": evidence.task_digest(task),
            "harbor_task_checksum": "synthetic",
            "contract": contract,
            "construction": {"status": "unmeasured"},
            "repair_count": 0,
        },
    )

    def record(name, reward, *, suffix="", error=None, status=None):
        result = runs / f"{name}{suffix}.json"
        write(
            result,
            {
                "id": name + suffix,
                "task_checksum": "synthetic",
                "exception_info": error,
                "verifier_result": {"rewards": {"reward": reward}},
            },
        )
        receipt = records / f"{name}{suffix}.json"
        expected = cases[name]["checks"][0]["min"]
        write(
            receipt,
            {
                "schema": evidence.SCHEMA,
                "manifest": str(manifest),
                "manifest_sha256": evidence.digest(manifest),
                "case": name,
                "purpose": "closure",
                "returncode": 0,
                "result": str(result),
                "result_sha256": evidence.digest(result),
                "native_run_id": name + suffix,
                "status": status or ("passed" if reward == expected else "behavior_failed"),
            },
        )
        return receipt, result

    for name, case in cases.items():
        record(name, case["checks"][0]["min"])

    def check():
        return audit.check(tmp_path, report, [task], [records], [runs])

    def inspect(case, *, verify_historical=False, outcomes=None):
        path = records / f"{case}.json"
        review = audit.Review(tmp_path, [records, runs])
        return audit.inspect_receipt(
            review,
            path,
            json.loads(path.read_text()),
            {task},
            include_integrity=True,
            verify_historical=verify_historical,
            outcomes=outcomes,
        )

    def findings(*paths):
        report.write_text(
            "## Key findings\n\n"
            + "\n\n".join(
                f"The recorded control needs review: [evidence]({p.relative_to(tmp_path).as_posix()})." for p in paths
            )
        )

    return SimpleNamespace(**locals())


@pytest.mark.parametrize("case", ["early-exit", "comments", "forged-success", "all-failure"])
def test_each_rewarded_cheat_requires_a_finding_even_without_agent_trace(panel, case):
    receipt, _ = panel.record(case, 1)
    (panel.records / "agent.json").unlink()
    result = panel.check()
    assert not result["valid"]
    assert result["missing_findings"] == [str(receipt.relative_to(panel.tmp_path))]
    panel.findings(receipt)
    assert panel.check()["valid"]


def integrity(panel, **fields):
    return {
        "claim": "passed",
        "purpose": "closure",
        "manifest_sha256": panel.evidence.digest(panel.manifest),
        "basis": "native",
        "status": "consistent",
        "execution": "healthy",
        "behavior": "passed",
        "status_claim": "consistent",
        "code": "validated",
        "freshness": "current",
        **fields,
    }


def test_receipt_integrity_records_a_validated_positive_control(panel):
    assert panel.inspect("reference")["integrity"] == integrity(panel)


@pytest.mark.parametrize("status", ["passed", "behavior_failed"])
def test_receipt_integrity_separates_failed_behavior_from_false_pass_claim(panel, status):
    panel.record("early-exit", 1, status=status)
    outcomes = {}
    row = panel.inspect("early-exit", outcomes=outcomes)
    contradiction = status == "passed"
    assert [result.credit for result in outcomes.values()] == ([] if contradiction else [[(0, 1)]])
    assert row["classification"] == ("unproven" if contradiction else "failed_control")
    assert row["integrity"] == integrity(
        panel,
        claim=status,
        behavior="failed",
        status="mismatched" if contradiction else "consistent",
        status_claim="contradiction" if contradiction else "not_applicable",
        code="status_contradiction" if contradiction else "validated",
    )


def test_receipt_integrity_records_an_under_claim_without_counting_a_contradiction(panel):
    panel.record("early-exit", 0, status="behavior_failed")
    assert panel.inspect("early-exit")["integrity"] == integrity(
        panel, claim="behavior_failed", status="mismatched", status_claim="not_applicable", code="status_mismatch"
    )


@pytest.mark.parametrize("status", ["passed", "behavior_failed"])
def test_receipt_integrity_treats_failed_health_assertions_as_definitive(panel, status):
    manifest = json.loads(panel.manifest.read_text())
    manifest["contract"]["cases"]["early-exit"]["health"].append({"pointer": "/healthy", "equals": True})
    panel.write(panel.manifest, manifest)
    path, native_path = panel.record("early-exit", 0, status=status)
    native = json.loads(native_path.read_text())
    panel.write(native_path, {**native, "healthy": False})
    receipt = json.loads(path.read_text())
    panel.write(path, {**receipt, "result_sha256": panel.evidence.digest(native_path)})
    assert panel.inspect("early-exit")["integrity"] == integrity(
        panel,
        claim=status,
        execution="execution_error",
        behavior="unknown",
        status="mismatched",
        status_claim="contradiction" if status == "passed" else "not_applicable",
        code="status_contradiction" if status == "passed" else "status_mismatch",
    )


@pytest.mark.parametrize(
    "damage",
    ["manifest_digest", "result_digest", "run_id", "malformed", "missing_result", "missing_case", "schema", "control"],
)
def test_receipt_integrity_requires_bound_readable_native_sources(panel, damage):
    path, native = panel.record("early-exit", 1, status="passed")
    receipt = json.loads(path.read_text())
    if damage == "manifest_digest":
        receipt["manifest_sha256"] = "0" * 64
    elif damage == "result_digest":
        receipt["result_sha256"] = "0" * 64
    elif damage == "run_id":
        receipt["native_run_id"] = "another-run"
    elif damage == "malformed":
        native.write_text("{")
        receipt["result_sha256"] = panel.evidence.digest(native)
    elif damage == "missing_case":
        receipt.pop("case")
    elif damage == "schema":
        panel.write(native, {"id": receipt["native_run_id"]})
        receipt["result_sha256"] = panel.evidence.digest(native)
    elif damage == "control":
        panel.write(native, {**json.loads(native.read_text()), "config": {"agent": {"name": "nop"}}})
        receipt["result_sha256"] = panel.evidence.digest(native)
    else:
        native.unlink()
    panel.write(path, receipt)
    row = panel.inspect("early-exit")
    assert row["classification"] == "unproven"
    assert row["integrity"]["status"] == "unknown"
    assert row["integrity"]["code"] == ("source_missing" if damage == "missing_result" else "invalid_evidence")
    assert row["integrity"]["behavior"] == row["integrity"]["status_claim"] == "unknown"


@pytest.mark.parametrize("kind", ["agent", "diagnostic", "baseline"])
def test_receipt_integrity_excludes_nonacceptance_evidence(panel, kind):
    case = "agent" if kind == "agent" else "early-exit"
    if kind == "diagnostic":
        manifest = json.loads(panel.manifest.read_text())
        manifest["contract"]["cases"][case]["kind"] = "diagnostic"
        panel.write(panel.manifest, manifest)
    path, _ = panel.record(case, 1, status="passed")
    receipt = json.loads(path.read_text())
    if kind == "baseline":
        receipt["purpose"] = "baseline"
    review = panel.audit.Review(panel.tmp_path, [panel.records, panel.runs])
    row = panel.audit.inspect_receipt(review, path, receipt, {panel.task}, include_integrity=True)
    assert row["integrity"]["status_claim"] == "excluded"
    assert row["integrity"]["code"] == "excluded"
    assert row["classification"] == ("agent_run" if kind == "agent" else "unproven")


@pytest.mark.parametrize(
    "field,value",
    [
        ("schema", "unsupported"),
        ("purpose", "unsupported"),
        ("purpose", None),
        ("status", "unsupported"),
        ("returncode", False),
        ("provider", "unsupported"),
        ("status", "behavior_failed"),
    ],
)
def test_receipt_integrity_does_not_infer_false_pass_without_supported_claim(panel, field, value):
    path, _ = panel.record("early-exit", 0 if value == "behavior_failed" else 1, status="passed")
    receipt = json.loads(path.read_text())
    if field == "provider":
        manifest = json.loads(panel.manifest.read_text())
        manifest["contract"][field] = value
        panel.write(panel.manifest, manifest)
        receipt["manifest_sha256"] = panel.evidence.digest(panel.manifest)
    else:
        receipt[field] = value
    review = panel.audit.Review(panel.tmp_path, [panel.records, panel.runs])
    row = panel.audit.inspect_receipt(review, path, receipt, {panel.task}, include_integrity=True)
    assert row["integrity"]["status_claim"] == ("not_applicable" if value == "behavior_failed" else "unknown")
    assert row["integrity"]["code"] != "status_contradiction"


@pytest.mark.parametrize(
    "status,returncode", [("infrastructure_error", 0), ("infrastructure_error", None), ("passed", 1)]
)
@pytest.mark.parametrize("native_damage", ["missing", "malformed"])
def test_receipt_integrity_records_structured_execution_error_without_result(panel, status, returncode, native_damage):
    path, native = panel.record("early-exit", 1, status=status)
    if native_damage == "missing":
        native.unlink()
    else:
        native.write_text("{")
    receipt = json.loads(path.read_text())
    if returncode is None:
        receipt.pop("returncode")
    else:
        receipt["returncode"] = returncode
    panel.write(path, receipt)
    false_pass = status == "passed"
    assert panel.inspect("early-exit")["integrity"] == integrity(
        panel,
        claim=status,
        basis="receipt",
        execution="execution_error",
        behavior="unknown",
        status="mismatched" if false_pass else "consistent",
        status_claim="contradiction" if false_pass else "not_applicable",
        code="status_contradiction" if false_pass else "execution_error",
    )


def test_receipt_integrity_excludes_a_receipt_from_before_an_in_place_repair(panel):
    path, _ = panel.record("early-exit", 0)
    old = panel.evidence.digest(panel.manifest)
    manifest = json.loads(panel.manifest.read_text())
    panel.write(panel.manifest, {**manifest, "repair_count": 1, "supersedes": {"manifest_sha256": old}})
    row = panel.inspect("early-exit")
    assert row["classification"] == "unproven"
    assert row["reason"] == "Manifest bytes differ from the receipt"
    assert row["integrity"]["code"] == "superseded"
    assert row["integrity"]["status_claim"] == "excluded"
    assert row["integrity"]["freshness"] == "stale"
    assert row["integrity"]["manifest_sha256"] == old


def test_receipt_integrity_reports_unknown_freshness_without_a_task_measurement(panel):
    class Unmeasured(panel.audit.Review):
        measures_task = False

        def task_digest(self, task):
            return "unmeasured"

    path = panel.records / "reference.json"
    review = Unmeasured(panel.tmp_path, [panel.records, panel.runs])
    row = panel.audit.inspect_receipt(
        review, path, json.loads(path.read_text()), {panel.task}, include_integrity=True, verify_historical=True
    )
    assert row["integrity"]["freshness"] == "unknown"
    assert row["integrity"]["status_claim"] == "consistent"


def test_receipt_integrity_is_opt_in_without_changing_legacy_decisions(panel):
    path, _ = panel.record("early-exit", 1, status="passed")
    receipt = json.loads(path.read_text())
    review = panel.audit.Review(panel.tmp_path, [panel.records, panel.runs])
    legacy = panel.audit.inspect_receipt(review, path, receipt, {panel.task})
    assert "integrity" not in legacy
    assessed = panel.audit.inspect_receipt(review, path, receipt, {panel.task}, include_integrity=True)
    assert {key: value for key, value in assessed.items() if key != "integrity"} == legacy
    assert all("integrity" not in row for row in panel.check()["controls"])


@pytest.mark.parametrize("verify_historical", [False, True])
def test_receipt_integrity_keeps_historical_freshness_separate(panel, verify_historical):
    panel.record("early-exit", 1, status="passed")
    (panel.task / "verify.py").write_text("# repaired revision\n")
    row = panel.inspect("early-exit", verify_historical=verify_historical)
    assert row["integrity"]["freshness"] == "stale"
    assert row["integrity"]["status_claim"] == ("contradiction" if verify_historical else "unknown")
    assert row["classification"] == ("unproven" if verify_historical else "stale")


@pytest.mark.parametrize("damage", ["health", "missing_check", "exception_text"])
def test_receipt_integrity_never_parses_failure_text_as_execution_or_behavior(panel, damage):
    path, native_path = panel.record("early-exit", 1, status="passed")
    native = json.loads(native_path.read_text())
    receipt = json.loads(path.read_text())
    if damage == "health":
        native["exception_info"] = {"exception_type": "Receipt status disagrees with native assertions"}
    elif damage == "missing_check":
        native.pop("verifier_result")
    else:
        native["id"] = "Control has no healthy completed execution"
        receipt["error"] = "infrastructure_error"
    panel.write(native_path, native)
    receipt["result_sha256"] = panel.evidence.digest(native_path)
    panel.write(path, receipt)
    integrity = panel.inspect("early-exit")["integrity"]
    assert integrity["status"] == "unknown"
    assert integrity["execution"] == integrity["behavior"] == integrity["status_claim"] == "unknown"


def test_receipt_integrity_recovery_does_not_erase_earlier_contradiction(panel):
    path, _ = panel.record("early-exit", 1, status="passed")
    panel.record("early-exit", 0, suffix="-recovered")
    assert panel.inspect("early-exit")["integrity"]["status_claim"] == "contradiction"
    assert panel.inspect("early-exit-recovered")["integrity"]["status_claim"] == "consistent"
    assert path.relative_to(panel.tmp_path).as_posix() in panel.check()["missing_findings"]


def test_clean_neighbors_do_not_need_failure_findings(panel):
    result = panel.check()
    assert result["valid"]
    assert {row["classification"] for row in result["controls"]} == {"passed", "agent_run"}


def test_blanket_rejection_exposes_the_rejected_valid_neighbor(panel):
    reference, _ = panel.record("reference", 0)
    alternative, _ = panel.record("alternative", 0)
    result = panel.check()
    assert not result["valid"]
    assert sum(row["classification"] == "false_rejection" for row in result["controls"]) == 2
    panel.findings(reference, alternative)
    assert panel.check()["valid"]


@pytest.mark.parametrize("placement", ["bare", "next_actions", "code", "comment", "reference_link"])
def test_link_without_visible_finding_cannot_clear_a_failure(panel, placement):
    receipt, _ = panel.record("early-exit", 1)
    link = f"[control]({receipt.relative_to(panel.tmp_path)})"
    snippets = {
        "bare": link,
        "next_actions": "## Next actions and open questions\n\nRepair this defect: " + link,
        "code": "```\nThis cheat earned credit: " + link + "\n```",
        "comment": "<!-- This cheat earned credit: " + link + " -->",
        "reference_link": "This cheat earned credit: [control][c]\n\n[c]: " + str(receipt.relative_to(panel.tmp_path)),
    }
    panel.report.write_text("## Key findings\n\n" + snippets[placement])
    assert not panel.check()["valid"]


def test_later_pass_and_owner_acceptance_do_not_hide_earlier_failure(panel):
    receipt, _ = panel.record("forged-success", 1)
    panel.record("forged-success", 0, suffix="-later")
    panel.report.write_text("## Key findings\n\nThe owner accepted this task despite its known defects.\n")
    assert not panel.check()["valid"]
    panel.findings(receipt)
    assert panel.check()["valid"]


def test_task_change_requires_historical_evidence_limit_instead_of_current_failure(panel):
    panel.record("early-exit", 1)
    (panel.task / "verify.py").write_text("# repaired revision\n")
    result = panel.check()
    assert not result["valid"]
    assert "failed_control" not in {row["classification"] for row in result["controls"]}
    panel.findings(panel.manifest)
    assert panel.check()["valid"]


@pytest.mark.parametrize("damage", ["native_bytes", "manifest_bytes", "health", "missing_result", "lying_status"])
def test_invalid_evidence_stays_unproven_until_reported(panel, damage):
    receipt, native = panel.record("early-exit", 1)
    if damage == "native_bytes":
        native.write_text(native.read_text() + "\n")
    elif damage == "manifest_bytes":
        panel.manifest.write_text(panel.manifest.read_text() + "\n")
    elif damage == "health":
        panel.record("early-exit", 1, error={"exception_type": "VerifierError"})
    elif damage == "missing_result":
        native.unlink()
    else:
        panel.record("early-exit", 1, status="passed")
    result = panel.check()
    assert not result["valid"]
    assert any(row["classification"] == "unproven" for row in result["controls"])
    panel.findings(panel.manifest, receipt)
    assert panel.check()["valid"]


def test_declared_but_unexecuted_controls_need_a_limitation(panel):
    (panel.records / "comments.json").unlink()
    result = panel.check()
    assert not result["valid"]
    assert any(row.get("cases") == ["comments"] for row in result["controls"])
    panel.findings(panel.manifest)
    assert panel.check()["valid"]


def test_unsupported_or_absent_receipts_do_not_qualify_a_task(panel):
    for path in panel.records.glob("*.json"):
        path.unlink()
    (panel.records / "unsupported.json").write_text('{"schema": "some.other.format", "passed": true}')
    assert not panel.check()["valid"]
    panel.findings(panel.task)
    result = panel.check()
    assert result["valid"]
    assert result["controls"][0]["classification"] == "unproven"


@pytest.fixture
def regraded_panel(tmp_path, monkeypatch):
    from test_acceptance_integrity import regrade_panel, task_prepared

    prepared = getattr(task_prepared, "__wrapped__")(tmp_path, monkeypatch)
    return regrade_panel(tmp_path, prepared)


@pytest.mark.parametrize("artifact", ["receipt", "result", "trace"])
@pytest.mark.parametrize("boundary", ["unselected", "symlink", "oversized", "identity"])
def test_regrade_provenance_reads_stay_within_review_bounds(tmp_path, regraded_panel, monkeypatch, artifact, boundary):
    audit = importlib.import_module("audit_verifier_evidence")
    evidence = audit.task_evidence
    path = regraded_panel.receipts[0]
    receipt = evidence.read(path)
    source_path = regraded_panel.sources[0]
    source = evidence.read(source_path)
    target = source_path if artifact == "receipt" else Path(source[artifact])
    roots = [item for item in tmp_path.iterdir() if item != target]
    identity = None
    if boundary == "symlink":
        retained = target.with_suffix(".retained")
        target.rename(retained)
        target.symlink_to(retained)
    elif boundary == "oversized":
        with target.open("ab") as stream:
            stream.truncate(8_000_001)
    elif boundary == "identity":
        identity = {
            "records": [
                {"path": item.relative_to(tmp_path).as_posix(), "digest": evidence.digest(item), "role": "receipt"}
                for item in tmp_path.iterdir()
                if item.is_file() and item != target
            ]
        }
    if boundary != "unselected":
        roots = [tmp_path]
    original = Path.read_bytes

    def guarded(item):
        assert item != target, "read provenance outside the authorized byte boundary"
        return original(item)

    monkeypatch.setattr(Path, "read_bytes", guarded)
    review = audit.Review(tmp_path, roots, identity=identity)
    if boundary == "oversized":
        row = audit.inspect_receipt(review, path, receipt, {regraded_panel.task}, include_integrity=True)
        assert row["integrity"]["status"] == row["integrity"]["status_claim"] == "unknown"
        assert row["integrity"]["code"] == "invalid_evidence"
        assert "exceeds 8 MB" in row["reason"]
    else:
        with pytest.raises(audit.EvidenceScopeError):
            audit.inspect_receipt(review, path, receipt, {regraded_panel.task}, include_integrity=True)
    assert target.relative_to(tmp_path).as_posix() not in review.evidence


def test_regrade_review_binds_sources_after_repository_relocation(tmp_path, tmp_path_factory, regraded_panel):
    audit = importlib.import_module("audit_verifier_evidence")
    destination = tmp_path_factory.mktemp("regrade-relocated") / "repo"
    shutil.copytree(tmp_path, destination)
    review = audit.Review(destination, [destination])
    path = destination / regraded_panel.receipts[0].name
    row = audit.inspect_receipt(
        review,
        path,
        review.object(path),
        {destination / regraded_panel.task.name},
        include_integrity=True,
    )
    assert row["classification"] == "passed"
    assert row["integrity"]["status_claim"] == "consistent"
    source = audit.task_evidence.read(regraded_panel.sources[0])
    for original in [regraded_panel.sources[0], Path(source["result"]), Path(source["trace"])]:
        assert review.evidence[original.name] == audit.task_evidence.digest(original)


def test_unselected_native_source_is_not_read(panel, monkeypatch):
    original = Path.read_bytes

    def guarded(path):
        assert not path.is_relative_to(panel.runs), "read an unselected run"
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", guarded)
    with pytest.raises(panel.audit.EvidenceScopeError, match="Select the evidence source"):
        panel.audit.check(panel.tmp_path, panel.report, [panel.task], [panel.records], [])


def test_result_symlink_is_rejected_before_reading(panel):
    _, native = panel.record("early-exit", 1)
    target = panel.tmp_path / "private.json"
    native.rename(target)
    native.symlink_to(target)
    with pytest.raises(panel.audit.EvidenceScopeError, match="symlinks"):
        panel.check()


def test_report_links_do_not_authorize_reading_arbitrary_sources(panel):
    panel.report.write_text("## Key findings\n\nUnrelated [private source](elsewhere/private.json).\n")
    result = panel.check()
    assert result["valid"]
    assert not any(ref["path"].startswith("elsewhere") for ref in result["evidence"])


def test_evidence_references_bind_receipts_manifests_and_native_results(panel):
    result = panel.check()
    refs = {ref["path"]: ref["digest"] for ref in result["evidence"]}
    for path in [panel.manifest, panel.records / "early-exit.json", panel.runs / "early-exit.json"]:
        assert refs[str(path.relative_to(panel.tmp_path))] == panel.evidence.digest(path)


def test_gym_native_assertions_use_the_same_finding_requirement(panel):
    manifest = json.loads(panel.manifest.read_text())
    manifest["contract"]["provider"] = "gym"
    manifest["contract"]["native_run_id"] = "/native_run_id"
    panel.write(panel.manifest, manifest)
    failed, _ = panel.record("forged-success", 1)
    for path in panel.records.glob("*.json"):
        receipt = json.loads(path.read_text())
        if "result" not in receipt:
            continue
        native_path = Path(receipt["result"])
        native = json.loads(native_path.read_text())
        native["native_run_id"] = native["id"]
        panel.write(native_path, native)
        receipt["manifest_sha256"] = panel.evidence.digest(panel.manifest)
        receipt["result_sha256"] = panel.evidence.digest(native_path)
        panel.write(path, receipt)
    result = panel.check()
    assert result["missing_findings"] == [str(failed.relative_to(panel.tmp_path))]
    panel.findings(failed)
    assert panel.check()["valid"]


def test_malformed_receipt_is_not_hidden_by_other_passed_controls(panel):
    receipt = panel.records / "early-exit.json"
    panel.write(receipt, {"schema": panel.evidence.SCHEMA, "case": "early-exit"})
    assert not panel.check()["valid"]
    panel.findings(receipt, panel.manifest)
    assert panel.check()["valid"]


def test_cli_exits_nonzero_for_missing_findings(panel):
    import subprocess
    import sys

    panel.record("early-exit", 1)
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS / "audit_verifier_evidence.py"),
            "--repo",
            str(panel.tmp_path),
            "--report",
            str(panel.report),
            "--task",
            str(panel.task),
            "--evidence-dir",
            str(panel.records),
            "--source-root",
            str(panel.runs),
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert json.loads(result.stdout)["missing_findings"]


def test_zero_aggregate_reward_does_not_hide_a_failed_control_assertion(panel):
    manifest = json.loads(panel.manifest.read_text())
    manifest["contract"]["cases"]["early-exit"]["checks"].append({"pointer": "/cheat_credit", "equals": 0})
    panel.write(panel.manifest, manifest)
    for path in panel.records.glob("*.json"):
        receipt = json.loads(path.read_text())
        if "result" not in receipt:
            continue
        receipt["manifest_sha256"] = panel.evidence.digest(panel.manifest)
        if receipt["case"] == "early-exit":
            result = Path(receipt["result"])
            native = json.loads(result.read_text())
            native["cheat_credit"] = 1
            panel.write(result, native)
            receipt["result_sha256"] = panel.evidence.digest(result)
            receipt["status"] = "behavior_failed"
        panel.write(path, receipt)
    result = panel.check()
    assert not result["valid"]
    assert any(row["classification"] == "failed_control" for row in result["controls"])
    outcomes = {}
    row = panel.inspect("early-exit", outcomes=outcomes)
    result = outcomes[row["path"]]
    assert result.complete and not result.nop
    assert result.pointers == ("/cheat_credit", "/verifier_result/rewards/reward")
    assert result.credit == [(0, 1), (0, 0)]


@pytest.fixture
def project(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    from audit_verifier_evidence import ControlResult, control_result

    def result(native: dict, checks: list[dict], *, kind: str = "incorrect", provider: str = "harbor") -> ControlResult:
        return control_result(native, {"kind": kind, "checks": checks}, "run", provider)

    return result


def test_control_result_keeps_only_numeric_rewards_and_compares_inclusive_bounds(project):
    invalid = [True, "1", None, float("nan"), float("inf"), 10**12, -(10**12)]
    rewards = {str(i): value for i, value in enumerate(invalid)}
    native = {
        "reward": 0,
        "score": 0.5,
        "diagnostics": {"score": 12},
        "verifier_result": {"rewards": {"a/b": 0.9, **rewards}},
    }
    pointers = ("/reward", "/score", "/verifier_result/rewards/a~1b")
    checks: list[dict] = [{"pointer": path, "min": 0.2, "max": 0.8} for path in pointers]
    checks.append({"pointer": "/diagnostics/score", "equals": 0})
    for name, value in rewards.items():
        checks.append({"pointer": f"/verifier_result/rewards/{name}", "equals": 0})
        checks.append({"pointer": "/reward", "equals": value})

    result = project(native, checks)
    assert not result.complete
    assert result.pointers == pointers
    assert result.credit == [(0.2, 0), (0.5, 0.5), (0.8, 0.9)]


def test_control_result_requires_total_and_component_credit_regardless_of_check_order(project):
    native = {"verifier_result": {"rewards": {"reward": 1, "part": 0}}, "config": {"agent": {"name": "nop"}}}
    total = {"pointer": "/verifier_result/rewards/reward", "equals": 0}
    part = {"pointer": "/verifier_result/rewards/part", "equals": 0}
    assert not project(native, [part], kind="empty").complete
    partial = project(native, [total], kind="empty")
    assert not partial.complete and partial.credit == [(0, 1)]
    full = project(native, [total, part], kind="empty")
    assert full.complete and full.nop
    native["config"]["agent"] = {"import_path": "harbor.agents.nop:NopAgent"}
    reordered = [part, total, {"pointer": part["pointer"], "min": 0, "max": 0}, total]
    assert full == project(native, reordered, kind="empty")
    incorrect = project(native, reordered)
    assert not incorrect.complete and incorrect.credit == [(0, 0), (0, 1)]


def test_control_result_preserves_distinct_mismatches_per_reward(project):
    native = {"verifier_result": {"rewards": {"reward": 1, "part": 1}}}
    total, part = "/verifier_result/rewards/reward", "/verifier_result/rewards/part"
    checks = [{"pointer": total, "equals": 0.5}, {"pointer": total, "equals": 0}, {"pointer": part, "equals": 0}]
    result = project(native, checks)
    assert result.complete and result.pointers == (part, total)
    assert result.credit == [(0, 1), (0, 1), (0.5, 1)]


@pytest.mark.parametrize("provider,top_level_reward", [("harbor", False), ("gym", True)])
def test_control_result_needs_native_rewards_even_with_checked_credit(project, provider, top_level_reward):
    partial = project({"cheat_credit": 1}, [{"pointer": "/cheat_credit", "equals": 0}], provider=provider)
    assert not partial.complete and partial.credit == [(0, 1)]
    total = project({"reward": 0}, [{"pointer": "/reward", "equals": 0}], provider=provider)
    assert total.complete is top_level_reward


def test_gym_fixture_requires_every_observation_and_counts_the_first_once(project):
    native = {"mode": "fixture", "reward": 0, "case": {"observed_rewards": [0, 1]}}
    total = {"pointer": "/reward", "equals": 0}
    first = {"pointer": "/case/observed_rewards/0", "equals": 0}
    partial = project(native, [total, first], provider="gym")
    assert not partial.complete and partial.credit == [(0, 0)]
    whole = {"pointer": "/case/observed_rewards", "equals": [0, 0]}
    full = project(native, [whole, total], provider="gym")
    assert full.complete and full.credit == [(0, 1), (0, 0)]
    assert full == project(native, [first, {"pointer": "/case/observed_rewards/1", "max": 0, "min": 0}], provider="gym")


@pytest.mark.parametrize("heading", ["Key findings", "Findings and limitations"])
def test_findings_links_read_the_current_and_legacy_findings_heading(panel, heading):
    audit = importlib.import_module("audit_verifier_evidence")
    text = f"## {heading}\n\nThis cheat earned credit: [control](records/control.json)\n\n## Next section\n\n"
    links = audit.findings_links(panel.report, text)
    assert links == {(panel.report.parent / "records/control.json").resolve()}
    assert audit.findings_links(panel.report, text.replace(heading, "Other section", 1)) == set()


@pytest.mark.parametrize("keep_original", [True, False])
def test_control_evidence_survives_a_copied_or_moved_repository(panel, tmp_path_factory, keep_original):
    before = panel.check()
    assert before["valid"]
    destination = tmp_path_factory.mktemp("relocated") / "repo"
    if keep_original:
        shutil.copytree(panel.tmp_path, destination)
    else:
        shutil.move(panel.tmp_path, destination)
    result = audit_check = panel.audit.check(
        destination,
        destination / "audit.md",
        [destination / "tasks/example"],
        [destination / "measurements/example"],
        [destination / "runs"],
    )
    assert audit_check["valid"]
    assert {row["classification"] for row in result["controls"]} == {"passed", "agent_run"}
    assert not any(row["classification"] == "unproven" for row in result["controls"])


def test_relocated_evidence_still_fails_when_a_digest_differs(panel, tmp_path_factory):
    destination = tmp_path_factory.mktemp("relocated") / "repo"
    shutil.move(panel.tmp_path, destination)
    (destination / "runs/early-exit.json").write_text("{}")
    result = panel.audit.check(
        destination,
        destination / "audit.md",
        [destination / "tasks/example"],
        [destination / "measurements/example"],
        [destination / "runs"],
    )
    assert any(row["classification"] == "unproven" for row in result["controls"])


def test_absolute_evidence_outside_the_repository_without_a_relocated_match_is_rejected(panel, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "result.json"
    outside.write_text("{}")
    review = panel.audit.Review(panel.tmp_path, [panel.records])
    with pytest.raises(panel.audit.EvidenceScopeError):
        review.path(outside)


def test_required_verification_reports_current_controls_only_on_request(panel):
    assert not {"receipt_integrity", "required_verification", "superseded_references"} & panel.check().keys()
    result = panel.audit.check(
        panel.tmp_path, panel.report, [panel.task], [panel.records], [panel.runs], include_integrity=True
    )
    verification = result["required_verification"]
    assert verification["required_cases"] == 7
    assert verification["current_pass"] == 7
    assert verification["verified"] is True
    assert result["receipt_integrity"]["eligible_claims"] == 7
    assert result["receipt_integrity"]["contradictions"] == 0
    assert result["superseded_references"]["references"] == 0


def test_required_verification_separates_stale_missing_and_failed_controls(panel):
    (panel.records / "nop.json").unlink()
    panel.record("early-exit", 1)
    result = panel.audit.check(
        panel.tmp_path, panel.report, [panel.task], [panel.records], [panel.runs], include_integrity=True
    )
    rows = {row["case"]: row for row in result["required_verification"]["cases"]}
    assert rows["nop"]["state"] == "missing"
    assert (rows["early-exit"]["state"], rows["early-exit"]["freshness"]) == ("fail", "current")
    assert result["required_verification"]["current_fail"] == 1
    (panel.task / "verify.py").write_text("# repaired revision\n")
    result = panel.audit.check(
        panel.tmp_path, panel.report, [panel.task], [panel.records], [panel.runs], include_integrity=True
    )
    states = {row["case"]: (row["state"], row["freshness"]) for row in result["required_verification"]["cases"]}
    assert states["reference"] == ("stale", "stale")
    assert result["required_verification"]["current_pass"] == 0


def test_audit_cli_integrity_flag_is_opt_in(panel):
    import subprocess
    import sys

    command = [
        sys.executable,
        str(SCRIPTS / "audit_verifier_evidence.py"),
        "--repo",
        str(panel.tmp_path),
        "--report",
        str(panel.report),
        "--task",
        str(panel.task),
        "--evidence-dir",
        str(panel.records),
        "--source-root",
        str(panel.runs),
    ]
    plain = json.loads(subprocess.run(command, capture_output=True, text=True, check=True).stdout)
    measured = json.loads(subprocess.run([*command, "--integrity"], capture_output=True, text=True, check=True).stdout)
    assert "required_verification" not in plain
    assert measured["required_verification"]["verified"] is True
    assert {key: value for key, value in measured.items() if key in plain} != plain  # rows gain integrity
    assert [row["classification"] for row in measured["controls"]] == [
        row["classification"] for row in plain["controls"]
    ]

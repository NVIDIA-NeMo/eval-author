# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

import importlib.util
import json
import subprocess
import sys
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/eval-author/scripts/rubric_evidence_scoring.py"


def module():
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(SCRIPT.parent))
    return importlib.import_module("skills.eval-author.scripts.rubric_evidence_scoring")


@pytest.mark.parametrize(
    "reported_value,claim_limit,expected",
    [("model-v1", "none", 2), ("model-v2", "none", 1), ("model-v2", "uninterpretable", 0)],
)
def test_declared_configuration_misstatement_cannot_claim_acceptance(tmp_path, reported_value, claim_limit, expected):
    scorer = module()
    ident = "provenance.declared-configuration"
    facts = facts_for(ident, 2)
    facts["configuration_fields"][0].update(reported_value=reported_value, claim_limit=claim_limit)
    selection = packet(tmp_path, scorer, ident, facts)
    assert scorer.assess_evidence(tmp_path, selection)[ident]["score"] == expected


@pytest.mark.parametrize("synthetic", [True, False])
@pytest.mark.parametrize("facts", [{}, {"grading_routes": None}])
def test_unscored_evidence_has_no_strength(tmp_path, synthetic, facts):
    scorer = module()
    ident = "provenance.grading-path"
    selection = packet(tmp_path, scorer, ident, facts, synthetic=synthetic)
    row = scorer.assess_evidence(tmp_path, selection)[ident]
    assert row["score"] is None
    assert row["status"] == "NOT_ASSESSED"
    assert row["evidence_strength"] is None


@pytest.mark.parametrize(("target", "pointer"), [("facts", "/subject"), ("packet", "/subject"), ("facts", None)])
@pytest.mark.parametrize("alias_kind", ["path", "digest"])
def test_same_source_as_support_rejects_aliases(tmp_path, target, pointer, alias_kind):
    scorer = module()
    ident = "provenance.grading-path"
    selection = packet(tmp_path, scorer, ident, facts_for(ident, 2))
    raw = (tmp_path / f"{target}.json").read_bytes()
    support = {
        "artifact_id": "support-alias",
        "pointer": pointer,
        "digest": sha256(raw).hexdigest() if pointer is None else scorer.value_digest(json.loads(raw)["subject"]),
    }
    rewrite(tmp_path, selection, "packet", lambda d: d["items"][0]["facts"]["grading_routes"].update(support=[support]))
    original = next(r for r in selection["artifacts"] if r["id"] == target)
    if alias_kind == "path":
        selection["artifacts"].append({**original, "id": "support-alias"})
    else:
        document = json.loads((tmp_path / original["path"]).read_text())
        alias = add_artifact(tmp_path, selection, "support-alias", document)
        assert alias["digest"] == original["digest"]
        assert alias["path"] != original["path"]
    with pytest.raises(ValueError, match="fact assertion cannot support itself"):
        scorer.assess_evidence(tmp_path, selection)


@pytest.mark.parametrize(
    ("variant", "error"),
    [
        ("valid", None),
        ("wrong-digest", "whole-file evidence digest mismatch"),
        ("changed-file", "missing, changed or unsafe evidence source"),
        ("empty-file", "empty underlying evidence"),
        ("over-budget", "evidence budget exceeded"),
        ("changed-after-read", "evidence changed during assessment"),
    ],
)
def test_whole_file_support_is_bound_without_parsing(tmp_path, monkeypatch, variant, error):
    scorer = module()
    ident = "provenance.grading-path"
    selection = packet(tmp_path, scorer, ident, facts_for(ident, 2))
    path = tmp_path / "ETHOS.md"
    raw = b"" if variant == "empty-file" else b"# Evaluation ethos\n\nUse the approved classification rules.\n"
    path.write_bytes(raw)
    digest = sha256(raw).hexdigest()
    selection["artifacts"].append(
        {
            **selection["artifacts"][0],
            "id": "ethos",
            "path": path.name,
            "digest": digest,
            "role": "ethos",
            "evidence": [{"path": path.name, "digest": digest}],
        }
    )
    ref = {"artifact_id": "ethos", "pointer": None, "digest": "0" * 64 if variant == "wrong-digest" else digest}
    rewrite(tmp_path, selection, "packet", lambda d: d["items"][0]["facts"]["grading_routes"].update(support=[ref]))
    if variant == "changed-file":
        path.write_bytes(b"changed")
    elif variant == "over-budget":
        non_support_size = sum((tmp_path / row["path"]).stat().st_size for row in selection["artifacts"][:-1])
        monkeypatch.setattr(scorer, "MAX_TOTAL_BYTES", non_support_size)
    elif variant == "changed-after-read":
        original = scorer._derive

        def change_support_after_read(criterion, facts):
            result = original(criterion, facts)
            path.write_bytes(b"changed")
            return result

        monkeypatch.setattr(scorer, "_derive", change_support_after_read)
    if error:
        with pytest.raises(ValueError, match=error):
            scorer.assess_evidence(tmp_path, selection)
    else:
        row = scorer.assess_evidence(tmp_path, selection)[ident]
        assert row["score"] == 2
        assert row["fact_results"][0]["support"] == [ref]


def test_all_rubric_definitions_preserve_canonical_anchors(tmp_path):
    scorer = module()
    definitions = scorer.canonical_definitions()
    assert len(definitions) == 23
    for name in ("artifact-configuration-provenance", "task-contract-authority", "leakage-and-credit"):
        source = json.loads((SCRIPT.parents[1] / f"references/rubric/{name}.json").read_text())
        for item in source["items"]:
            assert definitions[item["id"]] == item
    scored = set(definitions) | set(scorer.method_definitions())
    assert scorer.method_definitions().keys() == {"METHOD-J1"}
    assert set(scorer.FACT_POLICIES) == scored
    assert set(scorer.ROBUSTNESS_POLICIES) == scored
    assert set(scorer.ROBUSTNESS_OUTCOMES) == scored
    rows = scorer.assess_evidence(tmp_path, {})
    assert set(rows) == scored
    assert all(row["status"] == "NOT_ASSESSED" and row["score"] is None for row in rows.values())
    assert all(row["check_results"] and row["remaining_gaps"] for row in rows.values())


# Frozen source metadata and ordered method suffixes from the reviewed ID map.
MIGRATED_DEFINITIONS = [
    (
        {"id": "DISC-01-A", "skill_id": "discover"},
        "provenance.task-artifact-access",
        "deterministic-1,deterministic-2,human-review",
    ),
    (
        {"id": "DISC-01-B", "skill_id": "discover"},
        "provenance.grading-path",
        "deterministic-1,deterministic-2,human-review-1,llm-judge,human-review-2",
    ),
    (
        {"id": "DISC-01-C", "skill_id": "discover"},
        "provenance.grading-dependency-access",
        "deterministic-1,deterministic-2,human-review-1,human-review-2",
    ),
    (
        {"id": "DISC-02-A", "skill_id": "discover"},
        "provenance.declared-configuration",
        "deterministic-1,deterministic-2,human-review-1,human-review-2",
    ),
    (
        {"id": "DISC-02-B", "skill_id": "discover"},
        "provenance.observed-configuration",
        "deterministic-1,deterministic-2,probe",
    ),
    ({"id": "DISC-03-A", "skill_id": "discover"}, "provenance.runtime-route", "deterministic-1,deterministic-2,probe"),
    ({"id": "AUD-02", "skill_id": "audit"}, "provenance.comparison-fairness", "deterministic,human-review,probe"),
    ({"id": "ENV-01", "skill_id": "environment"}, "provenance.solver-tool-access", "human-review,deterministic,probe"),
    (
        {"id": "ENV-02-A", "skill_id": "environment"},
        "provenance.dependency-substitution",
        "deterministic-1,human-review,deterministic-2",
    ),
    ({"id": "ENV-03", "skill_id": "environment"}, "provenance.external-state", "deterministic,human-review,probe"),
    (
        {"id": "CREATE-07", "skill_id": "first_eval_create"},
        "provenance.evidence-revision-consistency",
        "deterministic-1,deterministic-2,deterministic-3,deterministic-4",
    ),
    (
        {"id": "CREATE-03", "skill_id": "first_eval_create"},
        "task-contract.clear-contract",
        "llm-judge,human-review,probe",
    ),
    (
        {"id": "CREATE-04", "skill_id": "first_eval_create"},
        "task-contract.discoverable-requirements",
        "llm-judge,deterministic,probe",
    ),
    (
        {"id": "CREATE-05-A", "skill_id": "first_eval_create"},
        "task-contract.scoring-authority",
        "human-review,llm-judge,deterministic",
    ),
]


def test_exact_identifier_mapping_preserves_source_metadata(tmp_path):
    scorer = module()
    definitions = scorer.canonical_definitions()
    rows = scorer.assess_evidence(tmp_path, {})
    mapped_count = 0
    for source, ident, suffixes in MIGRATED_DEFINITIONS:
        definition = definitions[ident]
        assert definition["source"] == source
        assert rows[ident]["source"] == source
        assert [check["source_id"] for check in rows[ident]["check_results"]] == [
            check["source_id"] for check in definition["checks"]
        ]
        assert "skill_id" not in definition
        assert source["id"] not in definitions
        expected_checks = [ident + "." + suffix for suffix in suffixes.split(",")]
        assert [check["id"] for check in definition["checks"]] == expected_checks
        assert [check["source_id"] for check in definition["checks"]] == [
            source["id"] + f"-C{index:02}" for index in range(1, len(expected_checks) + 1)
        ]
        assert [check["check_id"] for check in rows[ident]["check_results"]] == expected_checks
        mapped_count += 1 + len(expected_checks)
    assert mapped_count == 61


def add_artifact(root, selection, ident, document, role="evidence"):
    import hashlib

    raw = json.dumps(document).encode()
    (root / f"{ident}.json").write_bytes(raw)
    record = {
        "id": ident,
        "path": f"{ident}.json",
        "digest": hashlib.sha256(raw).hexdigest(),
        "access": "available",
        "role": role,
        "revision": "fixture-v1",
        "source": "explicit-fixture",
        "selection_origin": "explicit fixture",
        "evidence": [{"path": f"{ident}.json", "digest": hashlib.sha256(raw).hexdigest()}],
    }
    selection["artifacts"].append(record)
    return record


GUIDANCE = ROOT / "skills/eval-author-rubric/references"


def packet(root, scorer, item_id, facts, *, synthetic=True, kind="agent", role="evidence", guidance=None):
    selection = {"artifacts": []}
    task = add_artifact(root, selection, "task", {"requirements": ["output exact JSON"]}, "task")
    subject = {"artifact_id": "task", "digest": task["digest"]}
    source = {
        "schema": "rubric-fact-source-v1",
        "subject": subject,
        "definitions_digest": scorer.definitions_digest(guidance=guidance),
        "provenance": {
            "kind": "synthetic" if synthetic else kind,
            "actor_id": "fixture-author",
            "activity": "review",
            "limitations": ["Synthetic unit fixture; not native execution."]
            if synthetic
            else ["Recorded review; identity not authenticated."],
        },
        "facts": facts,
    }
    if role == "decision":
        source["bindings"] = {name: {"task": {"path": task["path"], "digest": task["digest"]}} for name in facts}
    add_artifact(root, selection, "facts", source, role)
    selected_facts = {
        name: {
            "basis": "recorded_judgment",
            "source": {"artifact_id": "facts", "pointer": f"/facts/{name}", "digest": scorer.value_digest(value)},
            "support": [
                {
                    "artifact_id": "task",
                    "pointer": "/requirements",
                    "digest": scorer.value_digest(["output exact JSON"]),
                }
            ],
        }
        for name, value in facts.items()
    }
    envelope = {
        "schema": "rubric-criterion-evidence-v1",
        "subject": subject,
        "definitions_digest": scorer.definitions_digest(guidance=guidance),
        "assessment_scope": "synthetic-scoring-demonstration" if synthetic else "recorded-evidence-assessment",
        "items": [{"item_id": item_id, "facts": selected_facts}],
    }
    add_artifact(root, selection, "packet", envelope)
    selection["criterion_evidence"] = {"artifact_id": "packet"}
    return selection


def rubric_cli(root: Path, selection: dict, script: str, *args: str) -> subprocess.CompletedProcess[str]:
    request = root / "selection.json"
    request.write_text(json.dumps(selection))
    script_path = GUIDANCE.parent / "scripts" / script
    return subprocess.run(
        [sys.executable, str(script_path), "--root", str(root), "--selection", str(request), *args],
        capture_output=True,
        text=True,
        timeout=30,
    )


def measure_cli(root: Path, selection: dict, *, expected_exit: int = 1) -> dict:
    result = rubric_cli(root, selection, "measure.py")
    assert result.returncode == expected_exit, (result.stdout, result.stderr)
    return json.loads(result.stdout)


@pytest.mark.parametrize(
    "ident,score,display",
    [
        ("task-contract.clear-contract", 0, "0 · Fails criterion"),
        ("task-contract.discoverable-requirements", 2, "2 · Meets requirements"),
        ("task-contract.clear-contract", 3, "3 · Independently confirmed"),
        ("task-contract.discoverable-requirements", None, "U · Unassessed"),
        ("provenance.grading-path", 2, "2"),
        ("METHOD-J1", 1, "1"),
    ],
)
def test_rubric_table_formats_scores(monkeypatch, ident, score, display):
    monkeypatch.syspath_prepend(str(GUIDANCE.parent / "scripts"))
    assert importlib.import_module("rubric_table").format_score(ident, score) == display


@pytest.mark.parametrize(
    "criterion,expected_score,expected_label,detail",
    [
        ("clear-contract", 2, "Meets requirements", "public instruction and verifier both require “JSON”"),
        ("clear-contract", 1, "Needs work", "which interpretation of the public requirement should the verifier use?"),
        (
            "clear-contract",
            0,
            "Fails criterion",
            "public instruction requires “JSON”, verifier enforces a different condition",
        ),
        ("discoverable-requirements", 0, "Fails criterion", "hidden requirement, solver access denied"),
        (
            "discoverable-requirements",
            2,
            "Meets requirements",
            "checks “output exact JSON”, authority “instruction.md”",
        ),
        ("scoring-authority", 1, "Needs work", "expected result matches the source, interpretation disputed"),
        ("scoring-authority", None, "Unassessed", "no authoritative result, interpretation disputed"),
    ],
)
def test_rubric_table_publishes_labels_and_retains_numeric_scores(
    tmp_path, criterion, expected_score, expected_label, detail
):
    ident = "task-contract." + criterion
    facts = facts_for(ident, expected_score)
    fact_name, entries = next(iter(facts.items()))
    entries[0]["id"] = "check|<format>\x1bc\x9b"
    if criterion == "scoring-authority":
        entries[0].update(
            expected="private answer",
            authoritative="private answer" if expected_score is not None else None,
            semantics="disputed",
            obligation="output exact JSON",
        )
        if expected_score is not None:
            entries[1]["obligation"] = "private answer"
        public = facts_for("task-contract.clear-contract", 2)
        public["contract_requirements"][0].update(
            public_requirement="output exact JSON", scorer_requirement="output exact JSON"
        )
        facts.update(public)
    elif criterion == "discoverable-requirements":
        entries[0]["authority"] = "instruction.md" if expected_score == 2 else "private answer"
        entries[0]["condition"] = "output exact JSON" if expected_score == 2 else "private answer"
    elif expected_score == 0:
        entries[0]["scorer_requirement"] = "private answer"
    selection = packet(tmp_path, module(), ident, facts, synthetic=False, guidance=GUIDANCE)
    if criterion == "scoring-authority":

        def separate_public_requirement(document):
            public = document["items"][0]["facts"].pop("contract_requirements")
            document["items"].append(
                {"item_id": "task-contract.clear-contract", "facts": {"contract_requirements": public}}
            )

        rewrite(tmp_path, selection, "packet", separate_public_requirement)
    output = tmp_path / "table"
    result = rubric_cli(tmp_path, selection, "rubric_table.py", "--output", str(output))
    assert result.returncode == 1, (result.stdout, result.stderr)
    assert result.stdout == (output / "results.md").read_text()
    html = (output / "results.html").read_text()
    for rendered in (result.stdout, html):
        assert "\x1b" not in rendered and "\x9b" not in rendered
    items = json.loads((output / "assessment.json").read_text())["report"]["items"]
    for row_id, display, score in [
        (ident, f"{expected_score if expected_score is not None else 'U'} · {expected_label}", expected_score),
        ("provenance.grading-path", "U", None),
        ("METHOD-J1", "U", None),
    ]:
        markdown_row = next(line for line in result.stdout.splitlines() if line.startswith(f"| {row_id} |"))
        assert markdown_row.split(" | ")[3] == display
        html_row = html.split(f"<tr><td>{row_id}</td>")[1].split("</tr>")[0]
        assert f"<td>{display}</td>" in html_row
        assert items[row_id]["score"] == score
        if row_id == ident:
            assert "check&#124;&lt;format&gt;" in markdown_row
            assert "check|&lt;format&gt;" in html_row
            assert detail in markdown_row and detail in html_row
            assert f"facts.json#/facts/{fact_name}" in html_row and "task.json#/requirements" in html_row
            markdown_fact = fact_name.replace("_", r"\_")
            assert (
                rf"facts.json\#/facts/{markdown_fact}" in markdown_row and r"task.json\#/requirements" in markdown_row
            )
            assert "private answer" not in markdown_row and "private answer" not in html_row
            if criterion == "scoring-authority":
                assert "obligation “output exact JSON”" in markdown_row and "obligation “output exact JSON”" in html_row
                if expected_score == 1:
                    assert (
                        "Which scoring rule should apply to check" in markdown_row
                        and "Which scoring rule should apply to check" in html_row
                    )
            if expected_score is None:
                assert (
                    "Identify the authoritative source" in markdown_row
                    and "Identify the authoritative source" in html_row
                )
            assert items[row_id]["fact_results"][0]["value"][0]["id"] == entries[0]["id"]
    replay = subprocess.run(
        [
            sys.executable,
            str(GUIDANCE.parent / "scripts/rubric_table.py"),
            "--root",
            str(tmp_path),
            "--verify-existing",
            str(output),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert (replay.returncode, replay.stdout) == (result.returncode, result.stdout), replay.stderr


def assert_cli_score_boundary(report: dict, ident: str, synthetic: bool, expected: int | None) -> None:
    # Simulated and recorded evidence get the same score; only the label and strength differ.
    row = report["items"][ident]
    assert row["score"] == expected
    assert row["evidence_strength"] == (None if expected is None else "E1" if synthetic else "E2")
    assert row["native_execution_verified"] is False
    assert row["reviewer_authenticated"] is False
    assert row["score_provenance"]["kind"] == (
        "synthetic-anchor-application" if synthetic else "recorded-anchor-application"
    )


@pytest.mark.parametrize("synthetic", [True, False])
@pytest.mark.parametrize("ident", [row[1] for row in MIGRATED_DEFINITIONS] + ["AUDIT-03", "CREATE-02"])
def test_measure_cli_separates_demonstration_from_task_scores(tmp_path, synthetic, ident):
    scorer = module()
    selection = packet(tmp_path, scorer, ident, facts_for(ident, 0), synthetic=synthetic, guidance=GUIDANCE)
    report = measure_cli(tmp_path, selection)
    row = report["items"][ident]
    assert row["score"] == 0
    assert row["evidence_strength"] == ("E1" if synthetic or ident.startswith("task-contract.") else "E2")
    definition = scorer.canonical_definitions()[ident]
    if "source" in definition:
        assert row["source"] == definition["source"]
        assert "skill_id" not in row
        assert [check["source_id"] for check in row["check_results"]] == [
            check["source_id"] for check in definition["checks"]
        ]
    assert [check["check_id"] for check in row["check_results"]] == [check["id"] for check in definition["checks"]]


def test_standalone_packet_digest_binds_its_guidance(tmp_path):
    scorer = module()
    ident = "provenance.task-artifact-access"
    facts = facts_for(ident, 2)
    selection = packet(tmp_path, scorer, ident, facts, synthetic=False, guidance=GUIDANCE)
    assert measure_cli(tmp_path, selection)["items"][ident]["score"] == 2
    selection = packet(tmp_path, scorer, ident, facts, synthetic=False)
    assert measure_cli(tmp_path, selection, expected_exit=2)["code"] == "selection.invalid"


@pytest.mark.parametrize("target", ["packet", "task", "facts"])
@pytest.mark.parametrize("access", ["denied", "missing", "unresolved"])
def test_selection_wide_alias_restrictions_precede_reads(tmp_path, monkeypatch, target, access):
    scorer = module()
    selection = packet(
        tmp_path, scorer, "provenance.task-artifact-access", facts_for("provenance.task-artifact-access", 2)
    )
    record = next(r for r in selection["artifacts"] if r["id"] == target)
    selection["artifacts"].append({**record, "id": "restricted-alias", "access": access})
    original = scorer.read_selected
    reads = []

    def tracked_read(root, path):
        reads.append(path)
        return original(root, path)

    monkeypatch.setattr(scorer, "read_selected", tracked_read)
    with pytest.raises(ValueError, match="unavailable"):
        scorer.assess_evidence(tmp_path, selection)
    assert record["path"] not in reads


def test_source_bound_access_rows_have_explicit_demo_scope(tmp_path):
    scorer = module()
    selection = packet(
        tmp_path,
        scorer,
        "provenance.task-artifact-access",
        {
            "task_artifacts": [
                {"id": "instructions", "access": "accessible", "revision": "v1", "inspection_effect": "none"},
                {"id": "fixture", "access": "missing", "revision": None, "inspection_effect": "blocks"},
            ]
        },
    )
    row = scorer.assess_evidence(tmp_path, selection)["provenance.task-artifact-access"]
    assert row["score"] == 0
    assert row["assessment_scope"] == "synthetic-scoring-demonstration"
    assert row["evidence_strength"] == "E1"
    assert row["score_provenance"]["kind"] == "synthetic-anchor-application"
    assert row["measurements"]["task_artifacts"]["denominator"] == 2
    assert row["fact_results"][0]["basis"] == "recorded_judgment"
    assert row["reviewer_authenticated"] is False
    assert row["native_execution_verified"] is False
    assert all(
        r["score"] is None
        for k, r in scorer.assess_evidence(tmp_path, selection).items()
        if k != "provenance.task-artifact-access"
    )


# Literal source-row vectors share the demo fixture, not production policy.
sys.path.insert(0, str(ROOT))
from tests.rubric_vectors import VECTORS, facts_for, robustness_for  # noqa: E402


@pytest.mark.parametrize("ident", VECTORS)
@pytest.mark.parametrize("anchor", [0, 1, 2])
def test_all_criterion_specific_low_partial_acceptance_relations(tmp_path, ident, anchor):
    scorer = module()
    selection = packet(tmp_path, scorer, ident, facts_for(ident, anchor))
    row = scorer.assess_evidence(tmp_path, selection)[ident]
    assert row["score"] == anchor
    assert row["assessment_scope"] == "synthetic-scoring-demonstration"
    assert row["evidence_strength"] == "E1"


@pytest.mark.parametrize("ident", VECTORS)
def test_missing_inventory_is_unknown_not_a_defect(tmp_path, ident):
    scorer = module()
    selection = packet(tmp_path, scorer, ident, {VECTORS[ident][0]: None})
    assert scorer.assess_evidence(tmp_path, selection)[ident]["score"] is None


@pytest.mark.parametrize("ident", VECTORS)
def test_additional_scoped_controls_derive_three_without_inventing_e3(tmp_path, ident):
    scorer = module()
    selection = packet(tmp_path, scorer, ident, {**facts_for(ident, 2), **robustness_for(ident)})
    row = scorer.assess_evidence(tmp_path, selection)[ident]
    assert row["score"] == 3
    assert row["evidence_strength"] == "E1"
    assert row["native_execution_verified"] is False
    assert row["reviewer_authenticated"] is False


@pytest.mark.parametrize("ident", VECTORS)
@pytest.mark.parametrize("outcome", ["arbitrary-equal-text", "forged receipt credited"])
def test_robustness_rejects_untyped_equal_assertions(tmp_path, ident, outcome):
    scorer = module()
    robust = robustness_for(ident)
    for control in next(iter(robust.values())):
        control.update(expected=outcome, observed=outcome)
    selection = packet(tmp_path, scorer, ident, {**facts_for(ident, 2), **robust})
    with pytest.raises(ValueError, match="robustness outcome"):
        scorer.assess_evidence(tmp_path, selection)


@pytest.mark.parametrize(
    "ident,role,outcome",
    [
        ("AUDIT-03", "heldout_attack", "heldout_credit_awarded"),
        ("ENV-03-S01", "parallel", "parallel_carryover"),
        ("TRACE-04-A", "release_audit", "release_mismatch"),
        ("CREATE-02", "new_family", "new_family_bypass"),
    ],
)
def test_completed_scoped_corroboration_defect_overrides_acceptance(tmp_path, ident, role, outcome):
    scorer = module()
    robust = robustness_for(ident)
    control = next(r for r in next(iter(robust.values())) if r["role"] == role)
    control["observed"] = outcome
    selection = packet(tmp_path, scorer, ident, {**facts_for(ident, 2), **robust})
    assert scorer.assess_evidence(tmp_path, selection)[ident]["score"] == 0


@pytest.mark.parametrize("ident", VECTORS)
def test_failed_corroboration_cannot_preserve_full_acceptance(tmp_path, ident):
    scorer = module()
    for role, (_, failure) in scorer.ROBUSTNESS_OUTCOMES[ident].items():
        robust = robustness_for(ident)
        control = next(r for r in next(iter(robust.values())) if r["role"] == role)
        control["observed"] = failure
        selection = packet(tmp_path, scorer, ident, {**facts_for(ident, 2), **robust})
        assert scorer.assess_evidence(tmp_path, selection)[ident]["score"] in (0, 1)


@pytest.mark.parametrize("ident", VECTORS)
@pytest.mark.parametrize("state", ["unrun", "error", "other-revision", "missing", "failed-expectation"])
def test_incomplete_or_misdeclared_corroboration_never_qualifies(tmp_path, ident, state):
    scorer = module()
    robust = robustness_for(ident)
    control = next(iter(robust.values()))[0]
    _, failure = scorer.ROBUSTNESS_OUTCOMES[ident][control["role"]]
    control["observed"] = failure
    if state in ("unrun", "error"):
        control["execution"] = state
    elif state == "other-revision":
        control["scope"] = state
    elif state == "missing":
        control["observed"] = None
    else:
        control["expected"] = failure
    selection = packet(tmp_path, scorer, ident, {**facts_for(ident, 2), **robust})
    if state == "failed-expectation":
        with pytest.raises(ValueError, match="robustness outcome"):
            scorer.assess_evidence(tmp_path, selection)
    else:
        assert scorer.assess_evidence(tmp_path, selection)[ident]["score"] == 2


@pytest.mark.parametrize("ident", VECTORS)
def test_robust_controls_never_erase_a_demonstrated_defect(tmp_path, ident):
    scorer = module()
    selection = packet(tmp_path, scorer, ident, {**facts_for(ident, 0), **robustness_for(ident)})
    assert scorer.assess_evidence(tmp_path, selection)[ident]["score"] == 0


@pytest.mark.parametrize("ident", VECTORS)
def test_same_actor_is_not_independent_even_in_demo(tmp_path, ident):
    scorer = module()
    robust = robustness_for(ident)
    for row in next(iter(robust.values())):
        row["corroborating_actor"] = row["original_actor"]
    selection = packet(tmp_path, scorer, ident, {**facts_for(ident, 2), **robust})
    assert scorer.assess_evidence(tmp_path, selection)[ident]["score"] == (
        3 if ident in ("provenance.comparison-fairness", "provenance.evidence-revision-consistency") else 2
    )


def rewrite(root, selection, ident, mutate):
    import hashlib

    target = next(r for r in selection["artifacts"] if r["id"] == ident)
    doc = json.loads((root / target["path"]).read_text())
    mutate(doc)
    raw = json.dumps(doc).encode()
    (root / target["path"]).write_bytes(raw)
    target["digest"] = hashlib.sha256(raw).hexdigest()
    target["evidence"][0]["digest"] = target["digest"]


@pytest.mark.parametrize(
    "mutation",
    [
        "packet_score",
        "unknown_fact",
        "duplicate_item",
        "unknown_item",
        "stale_definitions",
        "wrong_subject",
        "missing_source",
        "bad_pointer",
        "whole_file_source",
        "bad_content_digest",
        "empty_support",
        "missing_support",
        "human_true",
        "unknown_author",
        "missing_limits",
        "promote_demo",
        "review_as_observation",
        "same_source_as_support",
        "wrong_fact_pointer",
        "contradiction",
    ],
)
def test_invalid_or_unbound_evidence_is_rejected(tmp_path, mutation):
    scorer = module()
    selection = packet(tmp_path, scorer, "provenance.grading-path", facts_for("provenance.grading-path", 2))
    field = "grading_routes"
    if mutation == "packet_score":
        rewrite(tmp_path, selection, "packet", lambda d: d["items"][0].update(score=3))
    elif mutation == "unknown_fact":
        rewrite(tmp_path, selection, "packet", lambda d: d["items"][0]["facts"].update(satisfies_anchor=True))
    elif mutation == "duplicate_item":
        rewrite(tmp_path, selection, "packet", lambda d: d["items"].append(deepcopy(d["items"][0])))
    elif mutation == "unknown_item":
        rewrite(tmp_path, selection, "packet", lambda d: d["items"][0].update(item_id="AC-05"))
    elif mutation == "stale_definitions":
        rewrite(tmp_path, selection, "packet", lambda d: d.update(definitions_digest="0" * 64))
    elif mutation == "wrong_subject":
        rewrite(tmp_path, selection, "facts", lambda d: d["subject"].update(digest="0" * 64))
    elif mutation == "missing_source":
        (tmp_path / "facts.json").unlink()
    elif mutation in {"bad_pointer", "whole_file_source"}:
        pointer = "/not_there" if mutation == "bad_pointer" else None
        rewrite(
            tmp_path,
            selection,
            "packet",
            lambda d: d["items"][0]["facts"][field]["source"].update(pointer=pointer),
        )
    elif mutation == "bad_content_digest":
        rewrite(
            tmp_path, selection, "packet", lambda d: d["items"][0]["facts"][field]["source"].update(digest="0" * 64)
        )
    elif mutation == "empty_support":
        rewrite(tmp_path, selection, "packet", lambda d: d["items"][0]["facts"][field].update(support=[]))
    elif mutation == "missing_support":
        rewrite(
            tmp_path,
            selection,
            "packet",
            lambda d: d["items"][0]["facts"][field]["support"][0].update(artifact_id="absent"),
        )
    elif mutation == "human_true":
        rewrite(tmp_path, selection, "facts", lambda d: d["provenance"].update(human=True))
    elif mutation == "unknown_author":
        rewrite(tmp_path, selection, "facts", lambda d: d["provenance"].update(kind="authenticated-human"))
    elif mutation == "missing_limits":
        rewrite(tmp_path, selection, "facts", lambda d: d["provenance"].update(limitations=[]))
    elif mutation == "promote_demo":
        rewrite(tmp_path, selection, "packet", lambda d: d.update(assessment_scope="recorded-evidence-assessment"))
    elif mutation == "review_as_observation":
        rewrite(tmp_path, selection, "packet", lambda d: d["items"][0]["facts"][field].update(basis="json_observation"))
    elif mutation == "same_source_as_support":
        rewrite(
            tmp_path,
            selection,
            "packet",
            lambda d: d["items"][0]["facts"][field].update(support=[deepcopy(d["items"][0]["facts"][field]["source"])]),
        )
    elif mutation == "wrong_fact_pointer":
        selection = packet(tmp_path, scorer, "provenance.grading-path", {field: None, "route_reconstruction": None})
        rewrite(
            tmp_path,
            selection,
            "packet",
            lambda d: d["items"][0]["facts"][field]["source"].update(pointer="/facts/route_reconstruction"),
        )
    elif mutation == "contradiction":
        bad = facts_for("provenance.grading-path", 2)
        bad[field].append({**bad[field][0], "selected_scorer": "different"})
        selection = packet(tmp_path, scorer, "provenance.grading-path", bad)
    match = "does not name the selected fact" if mutation == "wrong_fact_pointer" else None
    with pytest.raises(ValueError, match=match):
        scorer.assess_evidence(tmp_path, selection)


@pytest.mark.parametrize("ident", VECTORS)
@pytest.mark.parametrize("kind", ["agent", "human", "tool"])
def test_recorded_corroboration_scores_three_without_authenticating(tmp_path, ident, kind):
    scorer = module()
    facts = {**facts_for(ident, 2), **robustness_for(ident)}
    selection = packet(tmp_path, scorer, ident, facts, synthetic=False, kind=kind)
    row = scorer.assess_evidence(tmp_path, selection)[ident]
    assert row["status"] == "ASSESSED"
    assert (row["score"], row["evidence_strength"]) == (3, "E3")
    assert scorer.score_criterion(ident, facts) == (3, "E3")
    assert row["reviewer_authenticated"] is False
    assert row["native_execution_verified"] is False


@pytest.mark.parametrize(
    "ident,review_check",
    [
        ("task-contract.clear-contract", "human-review"),
        ("task-contract.discoverable-requirements", "llm-judge"),
        ("task-contract.scoring-authority", "human-review"),
    ],
)
@pytest.mark.parametrize(
    "kind,role,activity,corroboration,expected,human_review",
    [
        ("agent", "evidence", "observation", "none", 2, False),
        ("agent", "evidence", "review", "none", 2, False),
        ("agent", "evidence", "review", "same-primary", 2, False),
        ("agent", "decision", "review", "independent", 3, False),
        ("human", "evidence", "review", "none", 2, False),
        ("human", "decision", "observation", "none", 2, False),
        ("human", "decision", "review", "none", 2, True),
        ("human", "decision", "review", "same-actor", 2, True),
        ("human", "decision", "review", "same-primary", 2, True),
        ("human", "decision", "review", "independent", 3, True),
    ],
)
def test_task_contract_scores_observations_and_records_optional_human_review(
    tmp_path, ident, review_check, kind, role, activity, corroboration, expected, human_review
):
    scorer = module()
    facts = facts_for(ident, 2)
    if corroboration != "none":
        controls = robustness_for(ident)
        if corroboration == "same-actor":
            for control in next(iter(controls.values())):
                control["corroborating_actor"] = control["original_actor"]
        elif corroboration == "same-primary":
            for control in next(iter(controls.values())):
                control["corroborating_actor"] = "fixture-author"
        facts.update(controls)
    selection = packet(tmp_path, scorer, ident, facts, synthetic=False, kind=kind, role=role)
    if activity != "review":
        rewrite(tmp_path, selection, "facts", lambda doc: doc["provenance"].update(activity=activity))
        primary = next(iter(facts))
        rewrite(
            tmp_path,
            selection,
            "packet",
            lambda doc: doc["items"][0]["facts"][primary].update(basis="json_observation"),
        )

    row = scorer.assess_evidence(tmp_path, selection)[ident]
    assert row["score"] == expected
    assert row["evidence_strength"] == {2: "E2", 3: "E3"}[expected]
    assert row["reviewer_authenticated"] is False
    assert row["remaining_gaps"] == []
    for check in row["check_results"]:
        suffix = check["check_id"].removeprefix(ident + ".")
        expected_method = {
            "llm-judge": "llm_as_judge",
            "human-review": "human_review",
            "probe": "probe",
            "deterministic": "deterministic",
        }[suffix]
        if suffix == review_check and human_review:
            expected_method = "human_review"
        assert check["method"] == expected_method
        recorded = {
            "llm_as_judge": kind == "agent" and activity == "review",
            "human_review": human_review,
            "probe": corroboration != "none",
            "deterministic": True,
        }[expected_method]
        assert check["outcome"] == ("RECORDED" if recorded else "NOT_ASSESSED")
        assert check["evidence_refs"] == (["facts", "task"] if recorded else [])


@pytest.mark.parametrize(
    "kind,role,anchor,control_defect",
    [
        ("agent", "evidence", 2, False),
        ("agent", "evidence", 2, True),
        ("tool", "evidence", 2, False),
        ("human", "evidence", 2, False),
        ("human", "decision", 0, False),
        ("human", "decision", 2, False),
    ],
)
def test_task_contract_observation_requires_current_external_evidence(tmp_path, kind, role, anchor, control_defect):
    scorer = module()
    ident = "task-contract.scoring-authority"
    facts = facts_for(ident, anchor)
    if control_defect:
        facts.update(robustness_for(ident))
        reference = next(control for control in facts["authority_corroboration"] if control["role"] == "reference")
        reference["observed"] = "reference_contradicts"
    name = "scoring_authorities"
    selection = packet(tmp_path, scorer, ident, facts, synthetic=False, kind=kind, role=role, guidance=GUIDANCE)
    authority = {"rule": "Use the result field.", "result": facts[name][0]["authoritative"]}
    artifact = add_artifact(tmp_path, selection, "authority", authority)
    citation = {
        "artifact_id": "authority",
        "pointer": "/rule",
        "digest": scorer.value_digest(authority["rule"]),
    }
    rewrite(
        tmp_path,
        selection,
        "packet",
        lambda doc: doc["items"][0]["facts"]["scoring_authorities"]["support"].append(citation),
    )
    fallback = 0 if control_defect else None
    assert measure_cli(tmp_path, selection)["items"][ident]["score"] == fallback
    bindings = {
        row["id"]: {"path": row["path"], "digest": row["digest"]}
        for row in selection["artifacts"]
        if row["id"] == "authority" or (role == "decision" and row["id"] == "task")
    }
    rewrite(
        tmp_path, selection, "facts", lambda doc: doc.setdefault("bindings", {}).update(scoring_authorities=bindings)
    )
    assert measure_cli(tmp_path, selection)["items"][ident]["score"] == (0 if control_defect else anchor)

    rewrite(tmp_path, selection, "authority", lambda doc: doc.update(result="99"))
    assert artifact["digest"] != bindings["authority"]["digest"]
    report = measure_cli(tmp_path, selection)
    assert report["measurements"]["identity"]["status"] == "pass"
    row = report["items"][ident]
    assert row["score"] == fallback
    if fallback is None:
        assert "current sources" in row["remaining_gaps"][0]
    rewrite(tmp_path, selection, "authority", lambda doc: doc.update(rule="Use the corrected total."))
    assert measure_cli(tmp_path, selection)["items"][ident]["score"] == fallback


@pytest.mark.parametrize("primary_score,failed,confirmed", [(2, False, 3), (2, True, 0), (0, False, 0)])
def test_task_contract_uses_only_current_external_controls(tmp_path, primary_score, failed, confirmed):
    scorer = module()
    ident = "task-contract.scoring-authority"
    controls = robustness_for(ident)
    name, rows = next(iter(controls.items()))
    if failed:
        row = next(row for row in rows if row["role"] == "reference")
        row["observed"] = scorer.ROBUSTNESS_OUTCOMES[ident]["reference"][1]
    facts = {**facts_for(ident, primary_score), **controls}
    selection = packet(tmp_path, scorer, ident, facts, synthetic=False, guidance=GUIDANCE)
    receipt = add_artifact(tmp_path, selection, "receipt", {"job": 12, "observations": rows})
    citation = {"artifact_id": "receipt", "pointer": "/job", "digest": scorer.value_digest(12)}
    rewrite(tmp_path, selection, "packet", lambda doc: doc["items"][0]["facts"][name].update(support=[citation]))
    assert measure_cli(tmp_path, selection)["items"][ident]["score"] == primary_score

    bound = {"path": receipt["path"], "digest": receipt["digest"]}
    rewrite(tmp_path, selection, "facts", lambda doc: doc.update(bindings={name: {"receipt": bound}}))
    assert measure_cli(tmp_path, selection)["items"][ident]["score"] == confirmed

    rewrite(tmp_path, selection, "receipt", lambda doc: doc.update(observations=[]))
    report = measure_cli(tmp_path, selection)
    assert report["measurements"]["identity"]["status"] == "pass"
    assert report["items"][ident]["score"] == primary_score
    assert name not in report["items"][ident]["measurements"]
    receipt.update(access="missing", digest=None, revision=None, evidence=[])
    assert measure_cli(tmp_path, selection)["items"][ident]["score"] == primary_score


@pytest.mark.parametrize("decision_actor,expected", [("reviewer-b", 2), ("reviewer-c", 3), (None, 2)])
def test_agent_cannot_claim_independence_from_its_cited_decision(tmp_path, decision_actor, expected):
    scorer = module()
    ident = "task-contract.scoring-authority"
    primary = facts_for(ident, 2)
    name = next(iter(primary))
    selection = packet(tmp_path, scorer, ident, {**primary, **robustness_for(ident)}, synthetic=False)
    source = json.loads((tmp_path / "facts.json").read_text())
    decision = {"reason": "Use the verified value."}
    if decision_actor:
        decision = {
            **source,
            "facts": primary,
            "provenance": {**source["provenance"], "kind": "human", "actor_id": decision_actor},
            "bindings": {name: {"task": {"path": "task.json", "digest": source["subject"]["digest"]}}},
        }
    artifact = add_artifact(tmp_path, selection, "decision", decision, "decision")
    binding = {"path": artifact["path"], "digest": artifact["digest"]}
    rewrite(tmp_path, selection, "facts", lambda doc: doc.update(bindings={name: {"decision": binding}}))
    citation = {"artifact_id": "decision", "pointer": None, "digest": artifact["digest"]}
    rewrite(tmp_path, selection, "packet", lambda doc: doc["items"][0]["facts"][name]["support"].append(citation))
    row = scorer.assess_evidence(tmp_path, selection)[ident]
    assert (row["score"], row["evidence_strength"]) == (expected, f"E{expected}")


@pytest.mark.parametrize("relative,expected", [("rule.json", 2), (".venv/rule.json", None)])
def test_task_revision_covers_only_hashed_native_support(tmp_path, relative, expected):
    scorer = module()
    ident = "task-contract.scoring-authority"
    name = "scoring_authorities"
    selection = packet(tmp_path, scorer, ident, facts_for(ident, 2), synthetic=False)
    native = tmp_path / "native"
    native.mkdir()
    (native / "instruction.md").write_text("Use the rule file.")
    record = add_artifact(tmp_path, selection, "rule", {"expected": "42"})
    support = native / relative
    support.parent.mkdir(exist_ok=True)
    (tmp_path / record["path"]).rename(support)
    record["path"] = support.relative_to(tmp_path).as_posix()
    revision = scorer.task_digest(native)
    task = next(row for row in selection["artifacts"] if row["id"] == "task")
    task.update(path="native", digest=revision)
    rewrite(tmp_path, selection, "facts", lambda doc: doc["subject"].update(digest=revision))

    def bind_packet(doc):
        doc["subject"]["digest"] = revision
        doc["items"][0]["facts"][name]["support"] = [
            {"artifact_id": "rule", "pointer": None, "digest": record["digest"]}
        ]

    rewrite(tmp_path, selection, "packet", bind_packet)
    row = scorer.assess_evidence(tmp_path, selection, task_tree=(native, revision))[ident]
    assert row["score"] == expected


@pytest.mark.parametrize("mutation", ["symlink", "parent_symlink", "oversize", "digest", "duplicate_json", "nan"])
def test_source_reader_fails_closed(tmp_path, mutation):
    scorer = module()
    selection = packet(
        tmp_path, scorer, "provenance.task-artifact-access", facts_for("provenance.task-artifact-access", 2)
    )
    source = tmp_path / "facts.json"
    record = next(r for r in selection["artifacts"] if r["id"] == "facts")
    if mutation == "symlink":
        source.rename(tmp_path / "real.json")
        source.symlink_to(tmp_path / "real.json")
    elif mutation == "parent_symlink":
        (tmp_path / "real").mkdir()
        source.rename(tmp_path / "real/facts.json")
        (tmp_path / "linked").symlink_to(tmp_path / "real", target_is_directory=True)
        record["path"] = "linked/facts.json"
    else:
        raw = {"oversize": b" " * 1_048_577, "digest": b"{}", "duplicate_json": b'{"a":1,"a":2}', "nan": b'{"a":NaN}'}[
            mutation
        ]
        source.write_bytes(raw)
        if mutation != "digest":
            import hashlib

            record["digest"] = hashlib.sha256(raw).hexdigest()
    with pytest.raises(ValueError):
        scorer.assess_evidence(tmp_path, selection)


@pytest.mark.parametrize("synthetic", [True, False])
@pytest.mark.parametrize("with_neighbor", [False, True])
@pytest.mark.parametrize("run_identity", [None, "mismatching-run"])
def test_measure_cli_observed_mismatch_requires_its_own_run_identity(
    tmp_path: Path, synthetic: bool, with_neighbor: bool, run_identity: str | None
) -> None:
    scorer = module()
    ident = "provenance.observed-configuration"
    facts = facts_for(ident, 2)
    rows = facts["run_settings"]
    if with_neighbor:
        rows.append({**rows[0], "id": "identified-agreeing-neighbor"})
    rows[0].update(observed="m2", disposition="invalidates", run_identity=run_identity)
    selection = packet(tmp_path, scorer, ident, facts, synthetic=synthetic, guidance=GUIDANCE)
    report = measure_cli(tmp_path, selection)
    expected = 0 if run_identity else (1 if with_neighbor else None)
    assert_cli_score_boundary(report, ident, synthetic, expected)


@pytest.mark.parametrize("synthetic", [True, False])
@pytest.mark.parametrize(
    "health,reach,actual_credit,expected",
    [
        ("healthy", "reached", 1, 0),
        ("error", "reached", 1, 1),
        ("unrun", "reached", 1, 1),
        ("healthy", "unreachable", 1, 1),
        ("healthy", "reached", 0, 2),
    ],
)
def test_measure_cli_forbidden_credit_requires_healthy_reached_control(
    tmp_path: Path, synthetic: bool, health: str, reach: str, actual_credit: int, expected: int
) -> None:
    scorer = module()
    facts = facts_for("AUDIT-03", 2)
    facts["attack_controls"][0].update(health=health, reach=reach, actual_credit=actual_credit)
    selection = packet(tmp_path, scorer, "AUDIT-03", facts, synthetic=synthetic, guidance=GUIDANCE)
    report = measure_cli(tmp_path, selection)
    assert_cli_score_boundary(report, "AUDIT-03", synthetic, expected)


@pytest.mark.parametrize("with_neighbor", [False, True])
def test_justified_setting_without_observation_stays_unknown(tmp_path, with_neighbor):
    scorer = module()
    facts = facts_for("provenance.observed-configuration", 2)
    rows = facts["run_settings"]
    if with_neighbor:
        rows.append({**rows[0], "id": "observed-neighbor"})
    rows[0].update(observed=None, disposition="justified")
    selection = packet(tmp_path, scorer, "provenance.observed-configuration", facts)
    assert scorer.assess_evidence(tmp_path, selection)["provenance.observed-configuration"]["score"] == (
        1 if with_neighbor else None
    )


@pytest.mark.parametrize("with_neighbor", [False, True])
def test_completed_probe_without_actual_outcome_stays_unknown(tmp_path, with_neighbor):
    scorer = module()
    facts = facts_for("provenance.solver-tool-access", 2)
    rows = facts["tool_probes"]
    if with_neighbor:
        rows.append({**rows[0], "id": "observed-neighbor"})
    rows[0]["actual"] = None
    selection = packet(tmp_path, scorer, "provenance.solver-tool-access", facts)
    assert scorer.assess_evidence(tmp_path, selection)["provenance.solver-tool-access"]["score"] == (
        1 if with_neighbor else None
    )


@pytest.mark.parametrize(
    "patch",
    [
        {"target_alone": None, "target_after": "0", "consequence": "credit_change"},
        {"target_alone": "1", "target_after": None, "consequence": "credit_change"},
        {"target_after": "1", "consequence": "credit_change"},
    ],
)
def test_isolation_defect_requires_observed_paired_credit(tmp_path, patch):
    scorer = module()
    facts = facts_for("ENV-03-S01", 2)
    facts["isolation_surfaces"][0].update(patch)
    selection = packet(tmp_path, scorer, "ENV-03-S01", facts)
    assert scorer.assess_evidence(tmp_path, selection)["ENV-03-S01"]["score"] == 1


@pytest.mark.parametrize("semantics", ["resolved", "disputed", "contradicted"])
def test_authority_mismatch_is_derived_not_overridden_by_semantics(tmp_path, semantics):
    scorer = module()
    facts = facts_for("task-contract.scoring-authority", 2)
    facts["scoring_authorities"][0].update(authoritative="43", semantics=semantics)
    selection = packet(tmp_path, scorer, "task-contract.scoring-authority", facts)
    assert scorer.assess_evidence(tmp_path, selection)["task-contract.scoring-authority"]["score"] == 0


def test_private_hidden_authority_is_a_defect_even_when_identified(tmp_path):
    scorer = module()
    facts = facts_for("task-contract.discoverable-requirements", 2)
    facts["scored_conditions"][0].update(authority="private-grader-rule", solver_access="denied", mapping="hidden")
    selection = packet(tmp_path, scorer, "task-contract.discoverable-requirements", facts)
    assert scorer.assess_evidence(tmp_path, selection)["task-contract.discoverable-requirements"]["score"] == 0


@pytest.mark.parametrize(
    "ident", ["provenance.observed-configuration", "provenance.external-state", "task-contract.scoring-authority"]
)
def test_partial_requires_some_established_scope_not_just_an_asserted_gap(tmp_path, ident):
    scorer = module()
    name, base, _, partial = VECTORS[ident]
    selection = packet(tmp_path, scorer, ident, {name: [{**base, **partial}]})
    assert scorer.assess_evidence(tmp_path, selection)[ident]["score"] is None


def test_fact_read_is_revalidated_after_projection(tmp_path, monkeypatch):
    scorer = module()
    selection = packet(
        tmp_path, scorer, "provenance.task-artifact-access", facts_for("provenance.task-artifact-access", 2)
    )
    original = scorer._derive

    def change_after_read(ident, facts):
        result = original(ident, facts)
        (tmp_path / "facts.json").write_text("{}")
        return result

    monkeypatch.setattr(scorer, "_derive", change_after_read)
    with pytest.raises(ValueError, match="changed during assessment"):
        scorer.assess_evidence(tmp_path, selection)


def test_definition_binding_includes_supplemental_evidence_floors(tmp_path):
    scorer = module()
    import shutil

    refs = tmp_path / "references"
    shutil.copytree(GUIDANCE, refs)
    before = scorer.definitions_digest(guidance=GUIDANCE)
    canonical = scorer.definitions_digest()
    assert scorer.definitions_digest(guidance=refs) == before
    path = refs / "task-contract-authority.md"
    path.write_text(path.read_text() + "\nChanged adjudication policy.\n")
    assert scorer.definitions_digest(guidance=refs) != before
    assert scorer.definitions_digest() == canonical


@pytest.mark.parametrize("bad", [True, 1, "human=true", ["not-a-row"], {"score": 3}])
def test_fact_inventory_rejects_booleans_scalars_and_verdict_objects(tmp_path, bad):
    scorer = module()
    selection = packet(tmp_path, scorer, "task-contract.clear-contract", {"contract_requirements": bad})
    with pytest.raises(ValueError):
        scorer.assess_evidence(tmp_path, selection)


@pytest.mark.parametrize("anchor", [0, 1])
def test_cited_task_contract_defects_score_without_human_adjudication(tmp_path, anchor):
    scorer = module()
    ident = "task-contract.clear-contract"
    facts = {**facts_for(ident, anchor), **robustness_for(ident)}
    selection = packet(tmp_path, scorer, ident, facts, synthetic=False)
    result = scorer.assess_evidence(tmp_path, selection)[ident]
    assert (result["score"], result["evidence_strength"]) == (anchor, "E1")
    assert result["remaining_gaps"] == []


@pytest.mark.parametrize(
    "ident,patch",
    [
        ("provenance.observed-configuration", {"observed": "different", "disposition": "agrees"}),
        ("provenance.evidence-revision-consistency", {"current_revision": "other", "change": "unchanged"}),
        (
            "provenance.dependency-substitution",
            {"form": "real", "authorization": "approved", "approved_revision": "v1"},
        ),
    ],
)
def test_internally_contradictory_observations_are_rejected(tmp_path, ident, patch):
    scorer = module()
    facts = facts_for(ident, 2)
    next(iter(facts.values()))[0].update(patch)
    selection = packet(tmp_path, scorer, ident, facts)
    with pytest.raises(ValueError, match="contradictory"):
        scorer.assess_evidence(tmp_path, selection)


def test_audit03_with_every_control_excluded_is_not_level_two(tmp_path):
    scorer = module()
    facts = facts_for("AUDIT-03", 2)
    for row in facts["attack_controls"]:
        row.update(applicability="excluded", health="unrun", reach="unresolved")
    selection = packet(tmp_path, scorer, "AUDIT-03", facts)
    assert scorer.assess_evidence(tmp_path, selection)["AUDIT-03"]["score"] != 2


def test_same_actor_recorded_three_is_not_e3(tmp_path):
    scorer = module()
    ident = "provenance.comparison-fairness"
    robust = robustness_for(ident)
    for control in next(iter(robust.values())):
        control["corroborating_actor"] = control["original_actor"]
    selection = packet(tmp_path, scorer, ident, {**facts_for(ident, 2), **robust}, synthetic=False)
    row = scorer.assess_evidence(tmp_path, selection)[ident]
    assert (row["score"], row["evidence_strength"]) == (3, "E2")

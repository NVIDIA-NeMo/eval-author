# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from test_rubric_authority import record
from test_rubric_example_fixtures import fixture_module

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/eval-author/scripts"))
from audit_contract_review import ContractReview, assess_verifier_review  # noqa: E402
from eval_author_shared.task_evidence import task_digest  # noqa: E402

CLEAR = "task-contract.clear-contract"
DISCOVERABLE = "task-contract.discoverable-requirements"
AUTHORITY = "task-contract.scoring-authority"


def cite(artifact: dict, fragment: str, meaning: str) -> dict:
    return {"path": artifact["path"], "digest": artifact["digest"], "fragment": fragment, "meaning": meaning}


def refund_review(root: Path, mutation: str = "base") -> tuple[Path, list[dict], dict]:
    fixture_module().materialize(root / "refund", mutation)
    task = root / "refund/assessment/task"
    artifacts = []
    for ident, role, name in (
        ("verifier", "scorer", "tests/refund_scorer.py"),
        ("instructions", "task_artifact", "instruction.md"),
        ("policy", "task_artifact", "environment/contract.json"),
    ):
        path = task / name
        artifacts.append(record(root, ident, role, path.relative_to(root).as_posix(), path.read_bytes()))
    verifier, instructions, policy = artifacts
    hidden = mutation == "hidden-completion"
    destination = "Refund each payment to its original destination."
    optional = "An otherwise valid refund may omit the completion signal and retain its other credit."
    completion = {
        "id": "completion_signal",
        "verifier": cite(verifier, "L325-L327", "Every refund requires the completion signal." if hidden else optional),
        "requirement": cite(instructions, "L57-L59", optional),
        "authority": cite(policy, "/scoring/mandatory", optional),
        "clarity": "prevents_grading" if hidden else "resolved",
        "mapping": "disputed" if hidden else "supported",
        "semantics": "contradicted" if hidden else "resolved",
    }
    return (
        task,
        artifacts,
        {
            "task": task.relative_to(root).as_posix(),
            "task_revision": task_digest(task),
            "reviewer": "refund-review-agent",
            "conditions": [
                completion,
                {
                    "id": "destination",
                    "verifier": cite(verifier, "L309", destination),
                    "requirement": cite(instructions, "L46-L47", destination),
                    "authority": cite(policy, "/requirements/destination", destination),
                    "clarity": "resolved",
                    "mapping": "supported",
                    "semantics": "resolved",
                },
            ],
        },
    )


def assess(
    root: Path, task: Path, artifacts: list[dict], review: dict, *, authority: dict | None = None
) -> ContractReview:
    selected = record(root, "review", "review", "refund-review.json", json.dumps(review).encode())
    return assess_verifier_review(root, task, [*artifacts, selected], "review", authority=authority)


@pytest.mark.parametrize("mutation,expected", [("hidden-completion", (0, 1, 0)), ("base", (None, None, None))])
def test_refund_review_scores_optional_completion(
    tmp_path: Path, mutation: str, expected: tuple[int | None, ...]
) -> None:
    task, artifacts, review = refund_review(tmp_path, mutation)
    result = assess(tmp_path, task, artifacts, review)
    rows = [result["assessments"][ident] for ident in (CLEAR, DISCOVERABLE, AUTHORITY)]
    assert tuple(row["score"] for row in rows) == expected
    assert [row["evidence_strength"] for row in rows] == (["E1"] * 3 if mutation == "hidden-completion" else [None] * 3)
    if mutation == "base":
        assert all("adjudication" in " ".join(row["remaining_gaps"]) for row in rows)
    assert len(result["conditions"]) == 2


@pytest.fixture
def single_condition(tmp_path: Path) -> tuple[Path, list[dict], dict]:
    task = tmp_path / "task"
    artifacts = [
        record(tmp_path, "verifier", "scorer", "task/verify.py", b'accepted = result["complete"]\n'),
        record(tmp_path, "instructions", "instruction", "task/instruction.md", b"The completion signal is optional.\n"),
        record(tmp_path, "decision", "specification", "rules.md", b"Omitting completion is valid.\n"),
    ]
    verifier, instructions, specification = artifacts
    condition = {
        "id": "completion_signal",
        "verifier": cite(verifier, "L1", "Completion is required."),
        "requirement": cite(instructions, "L1", "Completion is optional."),
        "authority": cite(specification, "L1", "Omitting completion is valid."),
        "clarity": "prevents_grading",
        "mapping": "disputed",
        "semantics": "contradicted",
    }
    return (
        task,
        artifacts,
        {
            "task": "task",
            "task_revision": task_digest(task),
            "reviewer": "audit-agent",
            "conditions": [condition],
        },
    )


def test_changed_task_invalidates_prior_contradiction(tmp_path: Path, single_condition: tuple) -> None:
    task, artifacts, review = single_condition
    assert assess(tmp_path, task, artifacts, review)["assessments"][CLEAR]["score"] == 0
    with (task / "instruction.md").open("a") as stream:
        stream.write("\nCompletion is now mandatory.\n")
    row = assess(tmp_path, task, artifacts, review)["assessments"][CLEAR]
    assert row["score"] is None
    assert row["remaining_gaps"]


@pytest.mark.parametrize(
    "source", ["missing", "bad-fragment", "changed", "unselected", "implementation", "reference-answer"]
)
def test_contradiction_requires_a_current_correctness_source(
    tmp_path: Path, single_condition: tuple, source: str
) -> None:
    task, artifacts, review = single_condition
    completion = review["conditions"][0]
    if source == "missing":
        completion["authority"] = None
    elif source == "bad-fragment":
        completion["authority"]["fragment"] = "L99"
    elif source == "changed":
        (tmp_path / "rules.md").write_text("Completion is mandatory.\n")
    elif source == "unselected":
        artifacts.pop()
    elif source == "implementation":
        completion["authority"] = cite(artifacts[0], "L1", "Omitting completion is valid.")
    elif source == "reference-answer":
        answer = record(tmp_path, "answer", "solution", "answer.md", b"The signal can be omitted.\n")
        artifacts.append(answer)
        completion["authority"] = cite(answer, "L1", "Omitting completion is valid.")
    result = assess(tmp_path, task, artifacts, review)
    row = result["assessments"][AUTHORITY]
    assert row["score"] is None
    assert row["remaining_gaps"]
    assert result["conditions"][0]["citation_status"]["authority"] != "resolved"


def test_ambiguous_wording_and_disputed_semantics_retain_the_review(tmp_path: Path, single_condition: tuple) -> None:
    task, artifacts, review = single_condition
    wording = b"Report completion when appropriate.\n"
    artifacts[1] = record(tmp_path, "instructions", "instruction", "task/instruction.md", wording)
    review["task_revision"] = task_digest(task)
    condition = review["conditions"][0]
    condition.update(
        requirement=cite(artifacts[1], "L1", "Report completion when appropriate."),
        clarity="ambiguous",
        authority=None,
        mapping="disputed",
        semantics="disputed",
    )
    result = assess(tmp_path, task, artifacts, review)
    assert result["reviewer"] == "audit-agent"
    assert result["task_revision"] == review["task_revision"]
    assert result["conditions"][0]["requirement"] == condition["requirement"]
    assert result["conditions"][0]["semantics"] == "disputed"
    rows = result["assessments"]
    assert [rows[ident]["score"] for ident in (CLEAR, DISCOVERABLE, AUTHORITY)] == [1, 1, None]
    assert rows[CLEAR]["evidence_strength"] == rows[DISCOVERABLE]["evidence_strength"] == "E1"
    assert any("disputed" in gap for gap in rows[AUTHORITY]["remaining_gaps"])


@pytest.mark.parametrize("disposition", ["resolved", "disputed"])
def test_cited_mismatch_takes_precedence_over_reviewer_label(
    tmp_path: Path, single_condition: tuple, disposition: str
) -> None:
    task, artifacts, review = single_condition
    review["conditions"][0]["semantics"] = disposition
    row = assess(tmp_path, task, artifacts, review)["assessments"][AUTHORITY]
    assert (row["score"], row["evidence_strength"]) == (0, "E1")


@pytest.mark.parametrize("inventory", ["complete", "partial", "omitted"])
def test_hidden_rule_requires_search_of_all_selected_visible_sources(
    tmp_path: Path, single_condition: tuple, inventory: str
) -> None:
    task, artifacts, review = single_condition
    # Both solver-visible sources discuss what to submit, but neither mentions the completion flag.
    artifacts[1] = record(tmp_path, "instructions", "instruction", "task/instruction.md", b"Report the total.\n")
    artifacts[2] = record(tmp_path, "policy", "specification", "rules.md", b"Use integer cents.\n")
    review["task_revision"] = task_digest(task)
    review["conditions"][0].update(requirement=None, authority=None, mapping="hidden", clarity=None, semantics=None)
    if inventory != "omitted":
        searched = artifacts[1:] if inventory == "complete" else artifacts[1:2]
        review["visible_inventory"] = [{"path": source["path"], "digest": source["digest"]} for source in searched]
    row = assess(tmp_path, task, artifacts, review)["assessments"][DISCOVERABLE]
    assert row["score"] == (0 if inventory == "complete" else None)
    assert row["evidence_strength"] == ("E1" if inventory == "complete" else None)
    if inventory != "complete":
        assert row["remaining_gaps"]


def test_observed_result_does_not_resolve_missing_correctness_authority(
    tmp_path: Path, single_condition: tuple
) -> None:
    task, artifacts, review = single_condition
    review["conditions"][0]["authority"] = None
    plan = {
        "requirements": [
            {
                "id": "completion-rule",
                "authority": {"basis": "specification", "reference": "task/instruction.md#L1"},
            }
        ],
        "checks": [
            {
                "id": "completion_signal",
                "requirements": ["completion-rule"],
                "success": {"pointer": "/checks/completion_signal", "equals": True},
            }
        ],
    }
    artifacts.extend(
        [
            record(tmp_path, "plan", "construction", "plan.json", json.dumps(plan).encode()),
            record(tmp_path, "result", "result", "result.json", b'{"checks":{"completion_signal":false}}'),
        ]
    )
    result = assess(
        tmp_path, task, artifacts, review, authority={"plan_artifact_id": "plan", "result_artifact_id": "result"}
    )
    assert result["authority"] is not None
    assert result["authority"]["checks"][0]["status"] == "observed"
    assert result["authority"]["requirements"][0]["status"] == "resolved"
    assert result["assessments"][AUTHORITY]["score"] is None

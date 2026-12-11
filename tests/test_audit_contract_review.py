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
from audit_contract_review import ContractReview, TaskReviewScope, assess_verifier_review  # noqa: E402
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


def task_scope(
    root: Path,
    task: Path,
    verifier_paths: tuple[str, ...] = ("task/verify.py",),
    solver_visible_paths: tuple[str, ...] = ("task/instruction.md",),
    *,
    complete: bool = True,
    spans: tuple[tuple[str, str], ...] = (),
) -> TaskReviewScope:
    return TaskReviewScope(
        task=task.relative_to(root).as_posix(),
        revision=task_digest(task),
        verifier_paths=frozenset(verifier_paths),
        solver_visible_paths=frozenset(solver_visible_paths),
        solver_visible_complete=complete,
        solver_visible_spans=frozenset(spans),
    )


def assess(
    root: Path,
    task: Path,
    artifacts: list[dict],
    review: dict,
    *,
    authority: dict | None = None,
    scope: TaskReviewScope | None = None,
) -> ContractReview:
    selected = record(root, "review", "review", "refund-review.json", json.dumps(review).encode())
    return assess_verifier_review(
        root, task, [*artifacts, selected], "review", authority=authority, scope=scope or task_scope(root, task)
    )


@pytest.mark.parametrize("mutation,expected", [("hidden-completion", (0, 1, 0)), ("base", (None, None, None))])
def test_refund_review_scores_optional_completion(
    tmp_path: Path, mutation: str, expected: tuple[int | None, ...]
) -> None:
    task, artifacts, review = refund_review(tmp_path, mutation)
    scope = task_scope(
        tmp_path,
        task,
        ("refund/assessment/task/tests/refund_scorer.py",),
        ("refund/assessment/task/instruction.md", "refund/assessment/task/environment/contract.json"),
    )
    result = assess(tmp_path, task, artifacts, review, scope=scope)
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


@pytest.mark.parametrize("bound,grade", [(True, 0), (False, None)])
def test_verifier_citation_requires_a_bound_grading_path(
    tmp_path: Path, single_condition: tuple, bound: bool, grade: int | None
) -> None:
    task, artifacts, review = single_condition
    rules = record(
        tmp_path, "shared", "dependency" if bound else "scorer", "other/grading.py", b'accepted = result["complete"]\n'
    )
    artifacts.append(rules)
    review["conditions"][0]["verifier"] = cite(rules, "L1", "Completion is required.")
    verifiers = ("task/verify.py", "other/grading.py") if bound else ("task/verify.py",)
    result = assess(tmp_path, task, artifacts, review, scope=task_scope(tmp_path, task, verifiers))
    assert result["assessments"][CLEAR]["score"] == grade
    assert result["assessments"][AUTHORITY]["score"] == grade
    assert (result["conditions"][0]["citation_status"]["verifier"] == "resolved") is bound


@pytest.mark.parametrize("public", [True, False])
def test_only_explicitly_visible_sources_can_establish_solver_requirements(
    tmp_path: Path, single_condition: tuple, public: bool
) -> None:
    task, artifacts, review = single_condition
    role = "fixture" if public else "specification"
    rules = record(tmp_path, "rules", role, "policy.json", b'{"completion":"optional"}')
    artifacts.append(rules)
    # A private owner decision can establish correctness even when the solver cannot read it.
    artifacts[2]["role"] = "authority"
    review["conditions"][0]["requirement"] = cite(rules, "/completion", "Completion is optional.")
    visible = ("task/instruction.md", "policy.json") if public else ("task/instruction.md",)
    result = assess(tmp_path, task, artifacts, review, scope=task_scope(tmp_path, task, solver_visible_paths=visible))
    rows = result["assessments"]
    assert rows[CLEAR]["score"] == (0 if public else None)
    assert rows[DISCOVERABLE]["score"] == (1 if public else None)
    assert rows[AUTHORITY]["score"] == 0


@pytest.mark.parametrize(
    "inventory",
    ["complete", "empty-file", "partial", "unselected-fixture", "unselected-instruction", "omitted", "null"],
)
def test_hidden_rule_requires_search_of_the_solver_visible_files(
    tmp_path: Path, single_condition: tuple, inventory: str
) -> None:
    task, artifacts, review = single_condition
    artifacts[1] = record(tmp_path, "instructions", "instruction", "task/instruction.md", b"Report the total.\n")
    public = record(
        tmp_path, "user-fixture", "fixture", "policy.json", b"" if inventory == "empty-file" else b'{"unit":"cents"}'
    )
    artifacts.append(public)
    visible = ("task/instruction.md", "policy.json")
    searched = [artifacts[1], public]
    if inventory in ("partial", "unselected-fixture"):
        searched = [artifacts[1]]
        if inventory == "unselected-fixture":
            artifacts.remove(public)
    elif inventory == "unselected-instruction":
        del artifacts[1]
    review["conditions"][0].update(requirement=None, authority=None, mapping="hidden", clarity=None, semantics=None)
    review["task_revision"] = task_digest(task)
    if inventory == "null":
        review["visible_inventory"] = None
    elif inventory != "omitted":
        review["visible_inventory"] = [{"path": source["path"], "digest": source["digest"]} for source in searched]
    result = assess(tmp_path, task, artifacts, review, scope=task_scope(tmp_path, task, solver_visible_paths=visible))
    row = result["assessments"][DISCOVERABLE]
    complete = inventory in ("complete", "empty-file")
    assert row["score"] == (0 if complete else None)
    assert row["evidence_strength"] == ("E1" if complete else None)
    assert result["visible_inventory"] == (review.get("visible_inventory") or [])
    if not complete:
        assert row["remaining_gaps"]


GYM_PROMPT = "L2#/responses_create_params/input/0/content"
GYM_TOOL = "L2#/responses_create_params/tools/0/description"


@pytest.fixture
def gym_condition(tmp_path: Path, single_condition: tuple) -> tuple[Path, list[dict], dict, dict]:
    task, artifacts, review = single_condition
    jsonl = Path(__file__).parent / "fixtures/gym_ledger/data.jsonl"
    dataset = record(tmp_path, "dataset", "fixture", "task/data.jsonl", jsonl.read_bytes())
    artifacts.append(dataset)
    review["task_revision"] = task_digest(task)
    return task, artifacts, review, dataset


@pytest.mark.parametrize(
    "citation,complete,public",
    [
        (GYM_PROMPT, True, True),
        (GYM_PROMPT, False, True),
        ("L2#/amounts", True, False),
        ("L2", True, False),
        ("L1#/responses_create_params/input/0/content", True, False),
    ],
)
def test_gym_requirement_is_bound_to_the_input_field_shown_to_this_solver(
    tmp_path: Path, gym_condition: tuple, citation: str, complete: bool, public: bool
) -> None:
    task, artifacts, review, dataset = gym_condition
    review["conditions"][0]["requirement"] = cite(dataset, citation, "Report only the total.")
    scope = task_scope(
        tmp_path, task, solver_visible_paths=(), complete=complete, spans=(("task/data.jsonl", GYM_PROMPT),)
    )
    result = assess(tmp_path, task, artifacts, review, scope=scope)
    assert (result["conditions"][0]["citation_status"]["requirement"] == "resolved") is public
    rows = result["assessments"]
    assert (rows[CLEAR]["score"], rows[DISCOVERABLE]["score"]) == ((0, 1) if public else (None, None))


@pytest.mark.parametrize(
    "inventory,complete,score",
    [
        ((GYM_PROMPT, GYM_TOOL), True, 0),
        ((GYM_PROMPT, GYM_TOOL), False, None),
        ((GYM_PROMPT,), True, None),
        ((GYM_PROMPT, "L2#/amounts"), True, None),
        ((GYM_PROMPT, None), True, None),
    ],
)
def test_gym_hidden_requirement_needs_the_complete_solver_view(
    tmp_path: Path, gym_condition: tuple, inventory: tuple[str | None, ...], complete: bool, score: int | None
) -> None:
    task, artifacts, review, dataset = gym_condition
    # Gym passes only the row's prompt and tool description to the solver. The native
    # directory also contains instruction.md, which explicitly mentions the completion signal.
    review["conditions"][0].update(requirement=None, authority=None, mapping="hidden", clarity=None, semantics=None)
    review["visible_inventory"] = [
        {
            "path": dataset["path"],
            "digest": dataset["digest"],
            **({"fragment": fragment} if fragment is not None else {}),
        }
        for fragment in inventory
    ]
    scope = task_scope(
        tmp_path,
        task,
        solver_visible_paths=(),
        complete=complete,
        spans=(("task/data.jsonl", GYM_PROMPT), ("task/data.jsonl", GYM_TOOL)),
    )
    result = assess(tmp_path, task, artifacts, review, scope=scope)
    row = result["assessments"][DISCOVERABLE]
    assert (row["score"], row["evidence_strength"]) == (score, "E1" if score == 0 else None)
    assert result["visible_inventory"] == review["visible_inventory"]


@pytest.mark.parametrize("complete,score", [(True, 0), (False, None)])
def test_explicit_empty_solver_view_is_distinct_from_unknown(
    tmp_path: Path, single_condition: tuple, complete: bool, score: int | None
) -> None:
    task, artifacts, review = single_condition
    review["conditions"][0].update(requirement=None, authority=None, mapping="hidden", clarity=None, semantics=None)
    review["visible_inventory"] = []
    scope = task_scope(tmp_path, task, solver_visible_paths=(), complete=complete)
    row = assess(tmp_path, task, artifacts, review, scope=scope)["assessments"][DISCOVERABLE]
    assert row["score"] == score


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


def test_repository_alias_preserves_task_relative_identity(tmp_path: Path, single_condition: tuple) -> None:
    task, artifacts, review = single_condition
    alias = tmp_path / "checkout"
    alias.symlink_to(tmp_path, target_is_directory=True)
    result = assess(alias, alias / task.name, artifacts, review)
    assert result["task"] == task.name
    assert result["assessments"][CLEAR]["score"] == 0

# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import hashlib
import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from test_rubric_authority import record
from test_rubric_ethos import VALID as VALID_ETHOS
from test_rubric_ethos import VALIDATOR
from test_rubric_example_fixtures import fixture_module

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/eval-author/scripts"))
import audit_contract_review  # noqa: E402
import journey_state  # noqa: E402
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
    verifier_inputs: tuple[str, ...] = (),
    visibility_inputs: tuple[str, ...] = (),
) -> TaskReviewScope:
    inspected = set(verifier_inputs) | set(visibility_inputs) | set(verifier_paths) | {p for p, _ in spans}
    return TaskReviewScope(
        task=task.relative_to(root).as_posix(),
        revision=task_digest(task),
        verifier_paths=frozenset(verifier_paths),
        solver_visible_paths=frozenset(solver_visible_paths),
        solver_visible_complete=complete,
        solver_visible_spans=frozenset(spans),
        external_revisions=frozenset(
            (path, hashlib.sha256((root / path).read_bytes()).hexdigest())
            for path in inspected
            if not (root / path).is_relative_to(task)
        ),
        verifier_inputs=frozenset(verifier_inputs),
        visibility_inputs=frozenset(visibility_inputs),
    )


def assess(
    root: Path,
    task: Path,
    artifacts: list[dict],
    review: dict,
    *,
    authority: dict | None = None,
    scope: TaskReviewScope | None = None,
    ethos_validator: Path | None = None,
) -> ContractReview:
    selected = record(root, "review", "review", "refund-review.json", json.dumps(review).encode())
    return assess_verifier_review(
        root,
        task,
        [*artifacts, selected],
        "review",
        authority=authority,
        scope=scope or task_scope(root, task),
        ethos_validator=ethos_validator,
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


@pytest.mark.parametrize("changed", ["instructions", "task-symlink"])
def test_changed_task_invalidates_prior_contradiction(tmp_path: Path, single_condition: tuple, changed: str) -> None:
    task, artifacts, review = single_condition
    scope = task_scope(tmp_path, task)
    assert assess(tmp_path, task, artifacts, review, scope=scope)["assessments"][CLEAR]["score"] == 0
    if changed == "task-symlink":
        task.symlink_to(task.rename(tmp_path / "moved-task"), target_is_directory=True)
    else:
        with (task / "instruction.md").open("a") as stream:
            stream.write("\nCompletion is now mandatory.\n")
    row = assess(tmp_path, task, artifacts, review, scope=scope)["assessments"][CLEAR]
    assert row["score"] is None
    assert row["remaining_gaps"]


@pytest.mark.parametrize("stale", ["scope", "task-subject", "neither"])
def test_selected_and_inspected_revisions_must_agree(tmp_path: Path, single_condition: tuple, stale: str) -> None:
    task, artifacts, review = single_condition
    revision = review["task_revision"]
    scope = replace(task_scope(tmp_path, task), revision="0" * 64 if stale == "scope" else revision)
    artifacts.append(
        {
            **artifacts[0],
            "id": "subject",
            "role": "task",
            "path": "task",
            "digest": "0" * 64 if stale == "task-subject" else revision,
        }
    )
    result = assess(tmp_path, task, artifacts, review, scope=scope)
    assert result["assessments"][CLEAR]["score"] == (0 if stale == "neither" else None)
    assert bool(result["conditions"]) == (stale == "neither")


@pytest.mark.parametrize("location,scorable", [("task/environment/private.bin", False), ("shared/private.bin", True)])
def test_unavailable_native_file_prevents_revision_check(
    tmp_path: Path, single_condition: tuple, location: str, scorable: bool
) -> None:
    task, artifacts, review = single_condition
    artifacts.append(
        {**artifacts[0], "id": "private", "role": "task_artifact", "path": location, "digest": None, "access": "denied"}
    )
    result = assess(tmp_path, task, artifacts, review)
    assert bool(result["conditions"]) == scorable
    assert result["assessments"][CLEAR]["score"] == (0 if scorable else None)


@pytest.mark.parametrize("role,path", [("document", "review.json"), ("review", "task/review.json")])
def test_review_is_a_separate_agent_record(tmp_path: Path, single_condition: tuple, role: str, path: str) -> None:
    task, artifacts, review = single_condition
    selected = record(tmp_path, "review", role, path, json.dumps(review).encode())
    with pytest.raises(ValueError, match="role 'review' outside the native task"):
        assess_verifier_review(tmp_path, task, [*artifacts, selected], "review", scope=task_scope(tmp_path, task))


@pytest.mark.parametrize(
    "invalid,error",
    [
        ("duplicate", "Duplicate verifier condition"),
        ("meaning-clarity", "distinct reviewed obligations"),
        ("meaning-authority", "distinct reviewed results"),
        ("unknown-clarity", "resolved, ambiguous, prevents_grading"),
    ],
)
def test_invalid_condition_explains_the_repair(
    tmp_path: Path, single_condition: tuple, invalid: str, error: str
) -> None:
    task, artifacts, review = single_condition
    condition = review["conditions"][0]
    if invalid == "duplicate":
        review["conditions"].append(condition)
    elif invalid == "unknown-clarity":
        condition["clarity"] = "unclear"
    else:
        key = "requirement" if invalid == "meaning-clarity" else "authority"
        condition[key]["meaning"] = condition["verifier"]["meaning"]
    with pytest.raises(ValueError, match=error):
        assess(tmp_path, task, artifacts, review)


@pytest.mark.parametrize("changed", ["selected-source", "native-task"])
def test_change_during_assessment_discards_scores(
    tmp_path: Path, single_condition: tuple, monkeypatch: pytest.MonkeyPatch, changed: str
) -> None:
    task, artifacts, review = single_condition
    revalidate = audit_contract_review.EvidenceReader.revalidate

    def change_then_revalidate(reader: audit_contract_review.EvidenceReader) -> None:
        path = tmp_path / "rules.md" if changed == "selected-source" else task / "task.toml"
        path.write_text("changed after the review was read")
        revalidate(reader)

    monkeypatch.setattr(audit_contract_review.EvidenceReader, "revalidate", change_then_revalidate)
    result = assess(tmp_path, task, artifacts, review)
    assert result["conditions"] == []
    assert all(row["score"] is None and row["remaining_gaps"] for row in result["assessments"].values())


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


@pytest.mark.parametrize(
    "case",
    [
        "confirmed",
        "changed",
        "other-path",
        "review-reopened",
        "task-artifact-role",
        "case-alias",
        "invalid-structure",
        "unselected-state",
        "denied-state",
        "no-validator",
        "repository-validator",
    ],
)
def test_ethos_authority_requires_current_confirmed_intent(tmp_path: Path, single_condition: tuple, case: str) -> None:
    task, artifacts, review = single_condition
    document = VALID_ETHOS.replace(b"## Constraints\n", b"## Constraints\n\n- The completion signal is optional.\n")
    if case == "invalid-structure":
        document = document.replace(b"## Role\n", b"## Profile\n")
    ethos = record(tmp_path, "intent", "ethos", "ETHOS.md", document)
    journey_state.initialize(tmp_path, agent="support", journey="audit")
    journey_state.confirm_ethos(tmp_path, reviewed_digest=ethos["digest"], source="owner reply", validation="passed")
    if case == "changed":
        ethos = record(tmp_path, "intent", "ethos", "ETHOS.md", document + b"\nUpdated example.\n")
    elif case == "other-path":
        ethos = record(tmp_path, "intent", "ethos", "agents/other/ETHOS.md", document)
    elif case == "case-alias":
        alias = tmp_path / "ethos.md"
        if not alias.exists():
            alias.hardlink_to(tmp_path / "ETHOS.md")
        ethos = record(tmp_path, "intent", "task_artifact", alias.name, document)
    elif case in ("review-reopened", "task-artifact-role"):
        journey_state.update(tmp_path, {"ethos": {"stage": "review"}})
        if case == "task-artifact-role":
            ethos["role"] = "task_artifact"
    artifacts.append(ethos)
    state_path = journey_state.state_path(tmp_path)
    if case != "unselected-state":
        state = record(
            tmp_path, "journey", "document", state_path.relative_to(tmp_path).as_posix(), state_path.read_bytes()
        )
        if case == "denied-state":
            state.update(access="denied", digest=None)
        artifacts.append(state)
    validator = None if case == "no-validator" else VALIDATOR
    if case == "repository-validator":
        validator = tmp_path / "validate_ethos.py"
        validator.write_bytes(VALIDATOR.read_bytes())
    review["conditions"][0]["authority"] = cite(ethos, "Constraints", "Omitting completion is valid.")
    result = assess(tmp_path, task, artifacts, review, ethos_validator=validator)
    assert (result["conditions"][0]["citation_status"]["authority"] == "resolved") is (case == "confirmed")
    assert result["assessments"][AUTHORITY]["score"] == (0 if case == "confirmed" else None)
    assert result["assessments"][CLEAR]["score"] == 0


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
    scope = task_scope(tmp_path, task, verifiers)
    if bound:
        review["verifier_revisions"] = {rules["path"]: rules["digest"]}
    result = assess(tmp_path, task, artifacts, review, scope=scope)
    assert result["assessments"][CLEAR]["score"] == grade
    assert result["assessments"][AUTHORITY]["score"] == grade
    assert (result["conditions"][0]["citation_status"]["verifier"] == "resolved") is bound


@pytest.mark.parametrize(
    "use,change,expected",
    [
        ("verifier", "current", (0, 1, 0)),
        ("verifier", "stale-selection", (None, None, None)),
        ("verifier", "new-selection", (None, None, None)),
        ("verifier", "fresh-scope", (None, None, None)),
        ("verifier", "missing-binding", (None, None, None)),
        ("verifier", "during", (None, None, None)),
        ("visibility", "new-selection", (None, None, 0)),
        ("visibility", "fresh-scope", (None, None, 0)),
    ],
)
def test_uncited_scope_inputs_remain_bound_to_the_inspection(
    tmp_path: Path,
    single_condition: tuple,
    monkeypatch: pytest.MonkeyPatch,
    use: str,
    change: str,
    expected: tuple[int | None, ...],
) -> None:
    task, artifacts, review = single_condition
    path = "shared/dispatch.json" if use == "verifier" else "shared/permissions.json"
    selected = record(tmp_path, "config", "dependency", path, b'["task/verify.py","task/instruction.md"]')
    artifacts.append(selected)
    scope = task_scope(
        tmp_path,
        task,
        verifier_inputs=(path,) if use == "verifier" else (),
        visibility_inputs=(path,) if use == "visibility" else (),
    )
    with pytest.raises(ValueError, match="Bind each external"):
        replace(scope, external_revisions=frozenset())
    field = "verifier_revisions" if use == "verifier" else "visibility_revisions"
    assert scope.review_bindings()[field] == {path: selected["digest"]}
    if change != "missing-binding":
        review[field] = {path: selected["digest"]}
    if change == "during":
        original = audit_contract_review.EvidenceReader.revalidate

        def changed(reader: audit_contract_review.EvidenceReader) -> None:
            (tmp_path / path).write_bytes(b"[]")
            original(reader)

        monkeypatch.setattr(audit_contract_review.EvidenceReader, "revalidate", changed)
    elif change in ("new-selection", "fresh-scope"):
        artifacts[-1] = record(tmp_path, "config", "dependency", path, b"[]")
        if change == "fresh-scope":
            scope = replace(scope, external_revisions=frozenset({(path, artifacts[-1]["digest"])}))
    elif change == "stale-selection":
        (tmp_path / path).write_bytes(b"[]")
    rows = assess(tmp_path, task, artifacts, review, scope=scope)["assessments"]
    assert tuple(rows[k]["score"] for k in (CLEAR, DISCOVERABLE, AUTHORITY)) == expected


def test_refreshing_a_shared_mixed_file_does_not_reuse_its_old_visibility(
    tmp_path: Path, single_condition: tuple
) -> None:
    task, artifacts, review = single_condition
    path = "shared/data.json"
    record(tmp_path, "data", "fixture", path, b'{"view":"public"}')
    scope = task_scope(tmp_path, task, spans=((path, "/view"),))
    current = record(tmp_path, "data", "fixture", path, b'{"view":"private"}')
    artifacts.append(current)
    condition = review["conditions"][0]
    review["conditions"].append({**condition, "id": "shared", "requirement": cite(current, "/view", "Optional")})
    result = assess(tmp_path, task, artifacts, review, scope=scope)
    assert result["conditions"][0]["citation_status"]["requirement"] == "resolved"
    assert result["conditions"][1]["citation_status"]["requirement"] != "resolved"
    assert result["assessments"][CLEAR]["score"] == 0


def test_review_hash_matches_native_order_modes_and_ignores_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = tmp_path / "task"
    (task / "a").mkdir(parents=True)
    # Sorting paths puts a/n before a-z; lexicographic string sorting reverses them.
    (task / "a/n").write_bytes(b"large fixture" * 100_000)
    (task / "a-z").write_text("script")
    (task / "a-z").chmod(0o751)
    (task / ".git").mkdir()
    (task / ".git/ignored").symlink_to(tmp_path)
    import working_paths
    from eval_author_shared.retained_runs import SAFE_DIRECTORY_READS

    if not SAFE_DIRECTORY_READS:
        with pytest.raises(ValueError, match="safely open"):
            audit_contract_review.task_digest(task)
        return
    expected = task_digest(task)
    scandir, open_file = working_paths.os.scandir, working_paths.os.open

    def scan(descriptor):
        assert isinstance(descriptor, int), "Task enumeration must use a pinned directory"
        return scandir(descriptor)

    def opened(name, flags, *, dir_fd=None):
        if not flags & working_paths.os.O_DIRECTORY:
            assert isinstance(dir_fd, int) and Path(name).parent == Path(".")
            assert flags & working_paths.os.O_NOFOLLOW
        return open_file(name, flags, dir_fd=dir_fd)

    monkeypatch.setattr(working_paths.os, "scandir", scan)
    monkeypatch.setattr(working_paths.os, "open", opened)
    monkeypatch.setattr(Path, "read_bytes", lambda path: pytest.fail(f"Whole-file allocation for {path}"))
    assert audit_contract_review.task_digest(task) == expected


def test_journey_task_digest_remains_available_without_descriptor_traversal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from eval_author_shared import retained_runs

    task = tmp_path / "task"
    task.mkdir()
    (task / "instruction.md").write_text("Complete the task.")
    revision = journey_state.task_digest(tmp_path, "task")
    monkeypatch.setattr(retained_runs, "SAFE_DIRECTORY_READS", False)
    alias = tmp_path / "repository-alias"
    alias.symlink_to(tmp_path, target_is_directory=True)
    assert journey_state.task_digest(alias, "task") == revision
    with pytest.raises(ValueError, match="safely open"):
        audit_contract_review.task_digest(task)


@pytest.mark.parametrize("limit", ["MAX_TASK_BYTES", "MAX_TASK_ENTRIES"])
def test_review_leaves_over_budget_native_trees_unassessed(
    tmp_path: Path,
    single_condition: tuple,
    monkeypatch: pytest.MonkeyPatch,
    limit: str,
) -> None:
    from eval_author_shared import task_evidence

    task, artifacts, review = single_condition
    scope = task_scope(tmp_path, task)
    monkeypatch.setattr(task_evidence, limit, 1)
    result = assess(tmp_path, task, artifacts, review, scope=scope)
    assert not result["conditions"]
    assert all(row["score"] is None and row["remaining_gaps"] for row in result["assessments"].values())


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
            },
            {"id": "unreviewed", "requirements": ["completion-rule"]},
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
    assert all(any("unreviewed" in gap for gap in row["remaining_gaps"]) for row in result["assessments"].values())
    assert result["assessments"][AUTHORITY]["score"] is None


def test_repository_alias_preserves_task_relative_identity(tmp_path: Path, single_condition: tuple) -> None:
    task, artifacts, review = single_condition
    alias = tmp_path / "checkout"
    alias.symlink_to(tmp_path, target_is_directory=True)
    result = assess(alias, alias / task.name, artifacts, review)
    assert result["task"] == task.name
    assert result["assessments"][CLEAR]["score"] == 0

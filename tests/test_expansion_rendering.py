# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

import copy
from pathlib import Path

import pytest
from journey_state_support import ethos_ready, expansion_payload, setup_ready
from journey_state_support import expansion_scope_decide as decide
from journey_state_support import expansion_scope_save as save_scope
from test_expansion_scope import modules as modules
from test_expansion_scope import start

FIXTURES = Path(__file__).parent / "fixtures/expansion-conversations"


def payload(modules, saved):
    return {**expansion_payload(modules, saved), "stage": "expansion_scope"}


@pytest.mark.parametrize("variant", ["pending", "approved", "declined", "revision"])
def test_existing_plan_matches_fixture_and_is_unchanged_after_resume(modules, tmp_path, variant):
    state, _, renderer = modules
    saved = start(modules, tmp_path, "audit_tool_gap")
    if variant != "pending":
        saved = decide(modules, tmp_path, saved, "revise" if variant == "revision" else variant)
    expected = (FIXTURES / f"scope-{variant}.md").read_text().split("\n\n", 1)[1]
    data = payload(modules, saved)
    original = copy.deepcopy(data)
    before = state.state_path(tmp_path).read_bytes()
    assert renderer.render(data) == renderer.render(data) == expected
    assert data == original
    assert state.state_path(tmp_path).read_bytes() == before
    resumed = state.initialize(tmp_path, journey="expand")
    assert renderer.render(payload(modules, resumed)) == expected
    assert resumed["pending_question"] == saved["pending_question"]


@pytest.mark.parametrize(
    "change", ["context", "provider_round_trip", "provider_recovery", "later_question", "recovery"]
)
def test_scope_continuation_leaves_other_questions_with_their_owner(modules, tmp_path, change):
    state, _, renderer = modules
    saved = decide(modules, tmp_path, start(modules, tmp_path), "approved")
    if change == "context":
        (tmp_path / "ETHOS.md").write_text("# Changed agent intent\n")
        saved = state.load_state(tmp_path)
        message = "shared onboarding"
    elif change in ("provider_round_trip", "provider_recovery"):
        saved = state.initialize(tmp_path, setup="harbor")
        if change == "provider_round_trip":
            saved = setup_ready(state, tmp_path, journey="expand")
            assert modules[1].derive(saved, modules[1].observe(tmp_path, saved))["context_current"]
            assert saved["scopes"]["expand"]["needs_review"]
            message = "reconcile.*authoring workflow"
        else:
            assert not modules[1].checkpoint_ready(saved)
            message = "shared onboarding"
    else:
        patch = {"pending_question": "Which account should this task use?"}
        if change == "recovery":
            patch.update(
                prerequisites={"runtime": {"status": "missing", "source": "Runtime probe failed"}},
                blockers=[{"id": "runtime", "phase": "setup", "message": "Runtime unavailable"}],
            )
        saved = state.update(tmp_path, patch, expected_revision=saved["revision"])
        message = "shared onboarding"
    before = state.state_path(tmp_path).read_bytes()
    with pytest.raises(ValueError, match=message):
        renderer.render(payload(modules, saved))
    if change == "later_question":
        output = renderer.render({**expansion_payload(modules, saved), "stage": "resume"})
        assert "Which account should this task use?" in output
        assert "Create this partial-refund task?" not in output
    assert state.state_path(tmp_path).read_bytes() == before


def test_recorded_interaction_and_incomplete_plan_preserve_existing_workflow(modules, tmp_path):
    _, expansion, renderer = modules
    saved = start(modules, tmp_path, "recorded_interaction")
    text = renderer.render(payload(modules, saved))
    assert "ETHOS.md" not in text
    assert "Create this partial-refund task?" in text
    value = copy.deepcopy(expansion.record(saved))
    value["plan"]["tasks"] = []
    value["plan"]["deferred"] = []
    value["pending"] = {"question": "Which interaction should this task use?", "source": "Missing interaction"}
    saved = save_scope(modules, tmp_path, saved, value)
    text = renderer.render(payload(modules, saved))
    assert "No tasks are proposed yet." in text
    assert "**Deferred work:**" not in text
    assert text.endswith(value["pending"]["question"] + "\n")


@pytest.mark.parametrize("stage", ["expansion_scope", "expansion_progress", "expansion_review"])
def test_existing_lifecycle_without_observations_requests_current_evidence(modules, tmp_path, stage):
    from test_expansion_review import ready

    saved, _ = ready(modules, tmp_path) if stage == "expansion_review" else (start(modules, tmp_path), None)
    data = {**expansion_payload(modules, saved), "stage": stage}
    data["facts"].pop("expansion_observations")
    before = modules[0].state_path(tmp_path).read_bytes()
    with pytest.raises(ValueError, match="Supply expansion observations from the current repository and revision"):
        modules[2].render(data)
    assert modules[0].state_path(tmp_path).read_bytes() == before


@pytest.mark.parametrize("blocker_id", ["environment", "services", "data", "agent_connection", "model_credentials"])
def test_later_dependencies_remain_deferred_before_expansion_execution(modules, tmp_path, blocker_id):
    state, _, renderer = modules
    saved = start(modules, tmp_path)
    saved = state.update(
        tmp_path,
        {"blockers": [{"id": blocker_id, "phase": "expand", "message": "Needed for later execution"}]},
        expected_revision=saved["revision"],
    )
    assert not state.downstream_started(saved)
    assert not state.active_blockers(saved)
    assert "Create this partial-refund task?" in renderer.render(payload(modules, saved))


@pytest.mark.parametrize("path", [None, "starter_suite", "audit_tool_gap"])
@pytest.mark.parametrize("blocker_id", ["runtime", "verifier"])
@pytest.mark.parametrize("state_only", [False, True])
def test_saved_intent_questions_do_not_hide_blockers_after_shared_completion(
    modules, tmp_path, path, blocker_id, state_only
):
    state, _, renderer = modules
    if path is None:
        setup_ready(state, tmp_path, journey="expand")
        saved = ethos_ready(state, tmp_path)
    else:
        saved = start(modules, tmp_path, path)
    question = "Should refunds above $500 require approval?"
    saved = state.update(
        tmp_path,
        {
            "ethos": {"remaining_questions": [question]},
            "pending_question": question,
        },
        expected_revision=saved["revision"],
    )
    saved = state.update(
        tmp_path,
        {"blockers": [{"id": blocker_id, "phase": "expand", "message": "Dependency unavailable"}]},
        expected_revision=saved["revision"],
        state_only=state_only,
    )
    saved = state.initialize(tmp_path, journey="expand")
    assert all(row["complete"] for row in state.checklist(saved)[:2])
    assert {item["id"] for item in state.active_blockers(saved)} == {blocker_id}
    data = expansion_payload(modules, saved)
    data["stage"] = "resume"
    data["facts"]["blockers"] = [
        {"id": blocker_id, "step": "Dependency", "reason": "Unavailable", "needed": "Restore access"}
    ]
    before = state.state_path(tmp_path).read_bytes()
    output = renderer.render(data)
    assert "Restore access" in output and question in output
    assert "Next Steps" not in output
    assert state.state_path(tmp_path).read_bytes() == before


def test_supplied_plan_prose_stays_inside_its_paragraph_or_table_cell(modules, tmp_path):
    _, expansion, renderer = modules
    saved = start(modules, tmp_path)
    value = copy.deepcopy(expansion.record(saved))
    value["plan"]["summary"] = "# Heading\n- [x] approve | <tag>"
    value["plan"]["tasks"][0]["scenario"] = "First | second\n# Escaped"
    value["plan"]["deferred"] = ["[click](https://example.com) <tag>"]
    saved = save_scope(modules, tmp_path, saved, value)
    text = renderer.render(payload(modules, saved))
    assert "**Improvement:** \\# Heading - \\[x\\] approve &#124; &lt;tag&gt;" in text
    assert "First &#124; second \\# Escaped" in text
    assert "\\[click\\](https://example.com) &lt;tag&gt;" in text


CONVERSATION_RUNNER = {
    "target_action": "create",
    "transport": "cli",
    "capability": "conversation",
    "reason": "`ura chat send` keeps history per project.",
    "source": "src/cli.py:88",
}


USER_SIM_DETAILS = {
    "interaction_type": "user_sim",
    "state_requirements": "The order and refund persist across turns",
    "conversation_scenario": "The customer asks for part of the price back, then confirms the amount",
}


@pytest.mark.parametrize(
    ("runner", "change", "error"),
    [
        (None, None, "Assess the conversational target runner"),
        ({**CONVERSATION_RUNNER, "capability": "single_turn"}, None, "requires a conversational target runner"),
        (CONVERSATION_RUNNER, "conversation_scenario", "conversation_scenario must describe"),
        (CONVERSATION_RUNNER, "state_requirements", "state_requirements must describe"),
        (CONVERSATION_RUNNER, None, None),
        (CONVERSATION_RUNNER, "gym", "Harbor-only"),
    ],
)
def test_user_sim_scope_explains_the_interaction_and_runner_plan_before_agreement(
    modules, tmp_path, runner, change, error
):
    _, expansion, renderer = modules
    saved = start(modules, tmp_path, setup="gym" if change == "gym" else "harbor")
    value = copy.deepcopy(expansion.record(saved))
    value["plan"]["tasks"][0].update(USER_SIM_DETAILS)
    if change in USER_SIM_DETAILS:
        del value["plan"]["tasks"][0][change]
    if runner is not None:
        value["plan"]["runner"] = runner
    if error:
        before = modules[0].state_path(tmp_path).read_bytes()
        with pytest.raises(ValueError, match=error):
            save_scope(modules, tmp_path, saved, value)
        assert modules[0].state_path(tmp_path).read_bytes() == before
        return
    text = renderer.render(payload(modules, save_scope(modules, tmp_path, saved, value)))
    assert "| **User Simulation:** Partial refund |" in text
    assert "**Partial refund: interaction details**" in text
    assert "- **Conversation scenario:** The customer asks for part of the price back" in text
    assert "I’ll build a small conversational runner here. It saves your agent’s trajectory for review. " in text
    assert "\\`ura chat send\\` keeps history per project." in text
    assert "**User simulation:** I’ll add a customer runner alongside your agent’s runner." in text
    assert text.index("**User simulation:**") < text.index("**Limits:**")


HANDOFF = {"reason": "No turn completion signal", "source": "src/chat.py:40"}


@pytest.mark.parametrize(
    ("action", "handoff", "error"),
    [
        ("create", HANDOFF, None),
        ("handoff", HANDOFF, "Only a planned in-chat runner build"),
        ("create", {**HANDOFF, "reason": " "}, "requires the unmet check"),
    ],
)
def test_approved_scope_records_a_build_time_runner_handoff_without_reapproval(
    modules, tmp_path, action, handoff, error
):
    _, expansion, _ = modules
    saved = start(modules, tmp_path, setup="harbor")
    value = copy.deepcopy(expansion.record(saved))
    value["plan"]["tasks"][0].update(USER_SIM_DETAILS)
    value["plan"]["runner"] = {**CONVERSATION_RUNNER, "target_action": action}
    saved = decide(modules, tmp_path, save_scope(modules, tmp_path, saved, value), "approved")
    approved = copy.deepcopy(expansion.record(saved))
    value = {**copy.deepcopy(approved), "runner_handoff": handoff}
    if error:
        with pytest.raises(ValueError, match=error):
            save_scope(modules, tmp_path, saved, value)
        return
    recorded = expansion.record(save_scope(modules, tmp_path, saved, value))
    assert recorded["runner_handoff"] == HANDOFF
    assert (recorded["plan"], recorded["decision"]) == (approved["plan"], approved["decision"])
    assert recorded["decision"]["kind"] == "approved"


@pytest.mark.parametrize(("count", "all_unsupported"), [(1, True), (2, False), (2, True), (3, False)])
def test_audit_selection_opening_precedes_planning_without_changing_saved_decisions(
    modules, tmp_path, count, all_unsupported
):
    state, _, renderer = modules
    from conversation_flows.expansion_templates import UNSUPPORTED_GRADER_REPAIR

    saved = start(modules, tmp_path, "audit_tool_gap")
    saved["scopes"]["expand"].pop("lifecycle")
    selected = ["R3"] if count == 1 else ["R1", "R3", "R4"][:count]
    saved["scopes"]["expand"]["audit_handoff"]["recommendation_ids"] = selected
    saved["prerequisites"]["runtime"] = {"status": "missing", "source": "Runtime needs recovery"}
    state.save(tmp_path, saved)
    labels = {
        "R1": "Add a linked-issue inspection case",
        "R3": "Repair the existing verifier",
        "R4": "Add a read-only question case",
    }
    data = {
        "stage": "expansion_audit_opening",
        "state": saved,
        "revision": saved["revision"],
        "facts": {
            "selected_improvements": {key: labels[key] for key in reversed(selected)},
            "limits": (
                "Neither selected change has a supported authoring path inside Eval Author."
                if all_unsupported and count > 1
                else UNSUPPORTED_GRADER_REPAIR
            ),
            "all_selected_unsupported": all_unsupported,
        },
    }
    before = copy.deepcopy(data)
    saved_bytes = state.state_path(tmp_path).read_bytes()
    text = renderer.render(data)
    if count == 1 or (count == 2 and not all_unsupported):
        fixture = "audit-opening-unsupported.md" if all_unsupported else "audit-opening.md"
        expected = (FIXTURES / fixture).read_text().split("\n\n", 1)[1]
        assert text == expected
    else:
        assert text.startswith(
            "Both of your improvement selections are saved." if count == 2 else "Your improvement selections are saved."
        )
    assert "; ".join(labels[key] for key in selected) in text
    if all_unsupported:
        assert "I’ll check" not in text
        assert "task plan" not in text
        assert "running your agent" not in text
    assert data == before
    assert state.state_path(tmp_path).read_bytes() == saved_bytes
    resumed = state.initialize(tmp_path, journey="expand")
    assert renderer.render({**data, "state": resumed, "revision": resumed["revision"]}) == text
    assert resumed["scopes"] == saved["scopes"]
    assert resumed["tasks"] == saved["tasks"]


@pytest.mark.parametrize(
    "change",
    [
        "no_handoff",
        "missing_selection",
        "extra_selection",
        "revision",
        "unsupported_without_limits",
        "unsupported_not_bool",
        "unsupported_number",
    ],
)
def test_audit_opening_requires_the_retained_selection_and_current_state(modules, tmp_path, change):
    _, _, renderer = modules
    saved = start(modules, tmp_path, "audit_tool_gap")
    labels = {"R1": "New case", "R3": "Repair verifier"}
    facts: dict[str, object] = {"selected_improvements": labels}
    data = {
        "stage": "expansion_audit_opening",
        "state": saved,
        "revision": saved["revision"],
        "facts": facts,
    }
    if change == "no_handoff":
        saved["scopes"]["expand"].pop("audit_handoff")
    elif change == "missing_selection":
        labels.pop("R3")
    elif change == "extra_selection":
        labels["R4"] = "Unselected case"
    elif change.startswith("unsupported_"):
        facts["all_selected_unsupported"] = {
            "unsupported_without_limits": True,
            "unsupported_not_bool": "true",
            "unsupported_number": 1,
        }[change]
    else:
        data["revision"] -= 1
    with pytest.raises(ValueError):
        renderer.render(data)


def test_audit_opening_treats_labels_and_known_limits_as_literal_prose(modules, tmp_path):
    _, _, renderer = modules
    saved = start(modules, tmp_path, "audit_tool_gap")
    text = renderer.render(
        {
            "stage": "expansion_audit_opening",
            "state": saved,
            "revision": saved["revision"],
            "facts": {
                "selected_improvements": {"R1": "# Approve\n- [x] create", "R3": "<script>repair</script>"},
                "limits": "[link](https://example.com)\n# New heading",
            },
        }
    )
    assert "\\# Approve - \\[x\\] create; &lt;script&gt;repair&lt;/script&gt;" in text
    assert "\\[link\\](https://example.com) \\# New heading" in text

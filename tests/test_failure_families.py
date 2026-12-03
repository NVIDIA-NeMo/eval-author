# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

import hashlib
import importlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / "labs" / "failure-families"
CLI = ROOT / "skills" / "eval-author-task-create" / "scripts" / "failure_families.py"
sys.path[:0] = [
    str(ROOT / "skills" / "eval-author" / "scripts"),
    str(ROOT / "skills" / "eval-author-task-create" / "scripts"),
    str(LAB),
]

import failure_families as ff  # noqa: E402
import order_world  # noqa: E402
import trace_loading  # noqa: E402


def _load(tmp_path: Path, episodes: list) -> list:
    source = tmp_path / f"traces-{len(list(tmp_path.iterdir()))}.atif.jsonl"
    source.write_text("".join(json.dumps(e.atif) + "\n" for e in episodes))
    return trace_loading.load_traces(source, "atif")


def _traces(tmp_path: Path, runs: list[tuple[str, str, str]]) -> list:
    """Run (trace id, task, policy) episodes and load them through Compass."""
    return _load(
        tmp_path, [order_world.run_episode(i, order_world.TASKS[t], order_world.POLICIES[p]) for i, t, p in runs]
    )


def _labels(rows: dict[str, tuple[str, str, str]]) -> dict[str, ff.TraceLabel]:
    return {
        trace_id: ff.TraceLabel(outcome, evaluation, task) for trace_id, (outcome, evaluation, task) in rows.items()
    }


def test_error_class_keeps_status_codes_and_drops_volatile_values():
    assert ff.error_class("400 invalid sku format 'bolt 17'; expected pattern like 'BOLT-17'") == (
        "400 invalid sku format #; expected pattern like #"
    )
    assert ff.error_class("503 unavailable after 30s\ntrace 0xdeadbeef") == "503 unavailable after #s"
    assert ff.error_class("") == "unrecorded"


@pytest.fixture
def cohort(tmp_path):
    traces = _traces(
        tmp_path,
        [
            ("ok-check", "order-nuts", "check-then-answer"),
            ("ok-lookup", "order-nuts", "lookup-then-answer"),
            ("blind-1", "order-nuts", "order-blindly"),
            ("blind-2", "order-nuts", "order-blindly"),
            ("bolts-ok", "count-bolts", "bolts-fix-after-error"),
            ("bolts-repeat", "count-bolts", "bolts-repeat-raw"),
            ("bolts-words", "count-bolts", "bolts-spelled-out"),
            ("washers-bad-grade", "count-washers", "washers-lookup"),
        ],
    )
    labels = _labels(
        {
            "ok-check": ("success", "valid", "order-nuts"),
            "ok-lookup": ("success", "valid", "order-nuts"),
            "blind-1": ("failure", "valid", "order-nuts"),
            "blind-2": ("failure", "valid", "order-nuts"),
            "bolts-ok": ("success", "valid", "count-bolts"),
            "bolts-repeat": ("failure", "valid", "count-bolts"),
            "bolts-words": ("failure", "valid", "count-bolts"),
            "washers-bad-grade": ("failure", "invalid", "count-washers"),
        }
    )
    return traces, labels


def test_cluster_separates_causes_and_keeps_every_failure(cohort):
    traces, labels = cohort
    inventory = ff.cluster(traces, labels)
    by_signature = {(f["cause"], tuple(f["signature"])): f for f in inventory["families"]}

    assert inventory["cohort"] == {
        "traces": 8,
        "outcomes": {"success": 3, "failure": 5, "unknown": 0},
        "invalid_evaluations": 1,
        "clustered": 5,
    }
    # A valid alternative (lookup) keeps check_stock out of the required set; placing an order is still unexpected.
    blind = by_signature[("agent_error", ("unexpected_tool:place_order",))]
    assert blind["trace_ids"] == ["blind-1", "blind-2"]
    assert blind["comparable_success_trace_ids"] == ["ok-check", "ok-lookup"]
    assert blind["confidence"] == "medium"
    repeat = by_signature[
        (
            "agent_error",
            (
                "repeat_after_error:lookup_item",
                "unrecovered_error:lookup_item:400 invalid sku format #; expected pattern like #",
            ),
        )
    ]
    assert repeat["trace_ids"] == ["bolts-repeat"] and repeat["confidence"] == "low"
    unknown = by_signature[("unknown", ())]
    assert unknown["trace_ids"] == ["bolts-words"]
    assert unknown["competing_causes"] == ["agent_error", "invalid_evaluation", "tool_service_failure"]
    assert by_signature[("invalid_evaluation", ())]["trace_ids"] == ["washers-bad-grade"]


def test_recovered_error_is_context_not_signature(tmp_path):
    (trace,) = _traces(tmp_path, [("fixed", "count-bolts", "bolts-fix-after-error")])
    signals = ff.trace_signals(trace, ff.TraceLabel("success", task="count-bolts"))
    assert signals.key == []
    assert signals.context == ["recovered_error:lookup_item:400 invalid sku format #; expected pattern like #"]


def test_service_outage_is_a_tool_failure_with_agent_error_competing(tmp_path):
    episode = order_world.run_episode(
        "outage",
        order_world.TASKS["order-pins"],
        order_world.POLICIES["pins-order"],
        frozenset({"order_service_outage"}),
    )
    inventory = ff.cluster(_load(tmp_path, [episode]), _labels({"outage": ("failure", "valid", "t")}))
    (family,) = inventory["families"]
    assert family["cause"] == "tool_service_failure"
    assert family["competing_causes"] == ["agent_error"]


def _order_attempts(tmp_path, results):
    def policy(world, call):
        for _ in results:
            call("place_order", {"sku": "PIN-2", "quantity": 2})
        return {}

    episode = order_world.run_episode("orders", order_world.TASKS["order-pins"], policy)
    for step, (content, failed) in zip(episode.atif["steps"][1:-1], results, strict=True):
        if isinstance(content, dict):
            content = json.dumps(content)
        step["observation"]["results"][0].update(content=content, is_error=failed)
    (family,) = ff.cluster(_load(tmp_path, [episode]), {"orders": ff.TraceLabel("failure")})["families"]
    return family


@pytest.mark.parametrize(
    "first_error, cause", [("503 service unavailable", "tool_service_failure"), ("400 invalid sku", "unknown")]
)
def test_retried_outage_uses_the_errors_of_the_repeated_calls(tmp_path, first_error, cause):
    outage = ({"error": "503 service unavailable"}, True)
    family = _order_attempts(tmp_path, [({"error": first_error}, True), outage, outage])
    assert family["cause"] == cause
    assert family["signature"] == [
        "repeat_after_error:place_order",
        "unrecovered_error:place_order:503 service unavailable",
    ]


def test_recovered_retry_is_context_even_before_a_new_failure(tmp_path):
    outage = ({"error": "503 service unavailable"}, True)
    family = _order_attempts(tmp_path, [outage, outage, ("ok", False), ("400 invalid sku", True)])
    assert family["signature"] == ["unrecovered_error:place_order:400 invalid sku"]
    assert family["context_signals"] == {"recovered_error:place_order:503 service unavailable": 1}


def test_signatureless_families_are_task_specific(tmp_path):
    runs = [
        ("a", "count-bolts", "bolts-spelled-out"),
        ("b", "count-bolts", "bolts-spelled-out"),
        ("c", "count-screws", "screws-multiply"),
    ]
    traces = _traces(tmp_path, runs)
    families = ff.cluster(traces, {i: ff.TraceLabel("failure", task=task) for i, task, _ in runs})["families"]
    assert [(f["tasks"], f["trace_ids"], f["signature"]) for f in families] == [
        (["count-bolts"], ["a", "b"], []),
        (["count-screws"], ["c"], []),
    ]
    assert len({f["family_id"] for f in families}) == 2


@pytest.mark.parametrize(
    "message, cause", [("503 service unavailable", "tool_service_failure"), ("400 invalid sku", "agent_error")]
)
@pytest.mark.parametrize("shape", ["parts", "nested"])
def test_structured_error_preserves_the_reported_message(tmp_path, message, cause, shape):
    content = [{"type": "text", "text": message}] if shape == "parts" else {"error": {"message": message}}
    family = _order_attempts(tmp_path, [(content, True)])
    assert family["signature"] == [f"unrecovered_error:place_order:{message}"]
    assert family["cause"] == cause


@pytest.mark.parametrize(
    "message, expected_class, cause",
    [
        ("quantity exceeds max order size 500", "quantity exceeds max order size #", "agent_error"),
        ("item 429 is invalid", "item # is invalid", "agent_error"),
        ("HTTP 502", "http 502", "tool_service_failure"),
        ("upstream status code: 429", "upstream status code: 429", "tool_service_failure"),
    ],
)
def test_only_status_code_positions_preserve_http_codes(tmp_path, message, expected_class, cause):
    family = _order_attempts(tmp_path, [({"error": message}, True)])
    assert family["cause"] == cause
    assert family["signature"] == [f"unrecovered_error:place_order:{expected_class}"]


def test_labels_must_cover_the_cohort_exactly(cohort):
    traces, labels = cohort
    with pytest.raises(ff.FamilyError, match="missing"):
        ff.cluster(traces, {key: value for key, value in labels.items() if key != "blind-1"})
    with pytest.raises(ff.FamilyError, match="unsupported"):
        ff.load_labels({"schema": ff.OUTCOMES_SCHEMA, "traces": {"x": {"outcome": "passed"}}})


def test_wilson_interval_matches_reference_values():
    assert ff.wilson_interval(0, 0) is None
    assert ff.wilson_interval(8, 40) == [0.105, 0.3476]
    assert ff.wilson_interval(0, 10) == [0.0, 0.2775]


def _trial(tmp_path, trace_id, policy, reward=None, reason=None):
    episode = order_world.run_episode(trace_id, order_world.TASKS["order-nuts"], order_world.POLICIES[policy])
    (trace,) = _load(tmp_path, [episode])
    return ff.TrialResult(trace_id, episode.reward if reward is None else reward, reason or episode.reason), trace


CONTROLS = [
    ff.ControlResult("known_failing", "reject", 0.0, "backorder_created"),
    ff.ControlResult("corrected", "pass", 1.0, None),
]


@pytest.fixture
def blind_inventory(cohort):
    traces, labels = cohort
    inventory = ff.cluster(traces, labels)
    family_id = next(f["family_id"] for f in inventory["families"] if f["signature"] == ["unexpected_tool:place_order"])
    return inventory, family_id


def _record(inventory, family_id, **overrides):
    values: dict[str, Any] = dict(
        task="order-nuts",
        task_version="v1",
        intended_reason="backorder_created",
        controls=CONTROLS,
        fresh=[],
        replay=[],
        missing_state=[],
        reconstructed_state=[],
        commands=[],
    )
    return ff.record_reproduction(inventory, family_id, **(values | overrides))


@pytest.mark.parametrize("reward", [float("nan"), float("inf"), float("-inf"), True, "1", None])
def test_invalid_rewards_rejected_for_trials_and_controls(tmp_path, blind_inventory, reward):
    inventory, family_id = blind_inventory
    with pytest.raises(ff.FamilyError, match="reward"):
        _record(inventory, family_id, controls=[CONTROLS[0], ff.ControlResult("corrected", "pass", reward, None)])
    _, trace = _trial(tmp_path, "trial", "order-blindly")
    with pytest.raises(ff.FamilyError, match="reward"):
        _record(inventory, family_id, fresh=[(ff.TrialResult(trace.id, reward, "backorder_created"), trace)])


def test_manifest_does_not_coerce_reward(tmp_path, monkeypatch):
    _, trace = _trial(tmp_path, "trial", "order-blindly")
    monkeypatch.setattr(ff, "_load", lambda *_: [trace])
    with pytest.raises(ff.FamilyError, match="reward"):
        ff._trials({"traces": "input", "results": [{"trace_id": trace.id, "reward": "0"}]}, tmp_path)


def test_fresh_recurrence_counts_only_matching_failures_with_the_intended_reason(tmp_path, blind_inventory):
    inventory, family_id = blind_inventory
    fresh = [
        _trial(tmp_path, "f-blind", "order-blindly"),
        _trial(tmp_path, "f-check", "check-then-answer"),
        _trial(tmp_path, "f-blind-other", "order-blindly", reason="wrong_status"),
    ]
    record = _record(inventory, family_id, fresh=fresh, replay=[_trial(tmp_path, "r", "order-blindly")])
    assert record["status"] == "reproduced"
    assert [(row["signature_matched"], row["recurred"]) for row in record["fresh_agent"]["results"]] == [
        (True, True),
        (False, False),
        (True, False),
    ]
    assert (record["fresh_agent"]["recurred"], record["fresh_agent"]["failed_other_reason"]) == (1, 1)
    assert record["recorded_replay"]["recurred"] == 1


@pytest.mark.parametrize("overlap", ["source", "replay"])
def test_manifest_cannot_count_a_recorded_trace_as_fresh(simulation, tmp_path, overlap):
    directory = next((simulation / "reproductions").glob("*/replay.atif.jsonl")).parent
    inventory = json.loads((simulation / "inventory.json").read_text())
    manifest = json.loads((directory / "manifest.json").read_text())
    replay = manifest["replay"]
    replay["traces"] = str(directory / replay["traces"])
    if overlap == "replay":
        manifest["fresh"] = replay
    else:
        family = next(f for f in inventory["families"] if f["family_id"] == manifest["family_id"])
        trace_id = family["trace_ids"][0]
        source = next(
            row
            for row in (simulation / "corpus.atif.jsonl").read_text().splitlines()
            if json.loads(row)["trajectory_id"] == trace_id
        )
        (tmp_path / "source.atif.jsonl").write_text(source + "\n")
        manifest["fresh"] = {
            **replay,
            "traces": "source.atif.jsonl",
            "results": [replay["results"][0] | {"trace_id": trace_id}],
        }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest))
    with pytest.raises(ff.FamilyError, match="reuses a source or replay trace ID"):
        ff._reproduction_from_manifest(inventory, path)


def test_replay_alone_never_reproduces(tmp_path, blind_inventory):
    inventory, family_id = blind_inventory
    record = _record(inventory, family_id, replay=[_trial(tmp_path, "r", "order-blindly")])
    assert record["status"] == "missing_evidence"
    assert "no fresh-agent trials were run" in record["reasons"]


@pytest.mark.parametrize(
    ("controls", "fresh_policy", "reason"),
    [
        (
            [ff.ControlResult("known_failing", "reject", 0.0, "wrong_status"), CONTROLS[1]],
            "order-blindly",
            "verifier controls did not behave as intended",
        ),
        (CONTROLS, "check-then-answer", "the failure did not recur in fresh-agent trials"),
    ],
)
def test_failed_controls_or_no_recurrence_is_not_reproduced(tmp_path, blind_inventory, controls, fresh_policy, reason):
    inventory, family_id = blind_inventory
    record = _record(inventory, family_id, controls=controls, fresh=[_trial(tmp_path, "f", fresh_policy)])
    assert record["status"] == "not_reproduced"
    assert record["reasons"] == [reason]


@pytest.mark.parametrize(
    "controls",
    [
        [CONTROLS[1]],
        [ff.ControlResult("known_failing", "pass", 1.0, None)],
        [ff.ControlResult("known_failing", "pass", 1.0, None), CONTROLS[1]],
        [CONTROLS[0], ff.ControlResult("unrelated", "pass", 1.0, None)],
    ],
    ids=["no-known-failure", "single-passing-known-failure", "known-failure-expects-pass", "unrelated-pass"],
)
def test_controls_need_a_rejected_failure_and_a_named_pass(blind_inventory, controls):
    inventory, family_id = blind_inventory
    with pytest.raises(ff.FamilyError, match="known_failing|corrected"):
        _record(inventory, family_id, controls=controls)


def test_valid_alternative_pass_qualifies_without_corrected(tmp_path, blind_inventory):
    record = _record(
        *blind_inventory,
        controls=[CONTROLS[0], ff.ControlResult("valid_alternative", "pass", 1.0, None)],
        fresh=[_trial(tmp_path, "f", "order-blindly")],
    )
    assert record["status"] == "reproduced"


@pytest.fixture(scope="module")
def simulation(tmp_path_factory):
    out = tmp_path_factory.mktemp("simulation") / "run"
    completed = subprocess.run(
        [sys.executable, str(LAB / "run_simulation.py"), "--out", str(out)], capture_output=True, text=True, cwd=LAB
    )
    assert completed.returncode == 0, completed.stderr
    return out


def test_simulation_reproduces_three_agent_families_and_keeps_the_rest_visible(simulation):
    inventory = json.loads((simulation / "inventory.json").read_text())
    records = {
        path.parent.name: json.loads(path.read_text())
        for path in (simulation / "reproductions").glob("*/reproduction.json")
    }
    by_cause: dict[str, list[dict]] = {}
    for record in records.values():
        by_cause.setdefault(record["cause"], []).append(record)

    assert inventory["cohort"]["traces"] == 61 and inventory["cohort"]["clustered"] == 28
    assert sorted(r["status"] for r in by_cause["agent_error"]) == ["reproduced"] * 3
    for cause in ("tool_service_failure", "invalid_evaluation", "unknown"):
        (record,) = by_cause[cause]
        assert record["status"] == "missing_evidence" and record["state"]["missing"]
    recurrence = {
        tuple(r["signature"])[0].split(":")[0]: (r["fresh_agent"]["recurred"], r["fresh_agent"]["trials"])
        for r in by_cause["agent_error"]
    }
    assert recurrence == {"unexpected_tool": (19, 40), "repeat_after_error": (16, 40), "omitted_tool": (8, 40)}
    for record in by_cause["agent_error"]:
        assert all(control["as_intended"] for control in record["controls"])
        assert record["recorded_replay"] == record["recorded_replay"] | {"trials": 1, "recurred": 1}
        assert len(record["minimization"]["after"]) == 1
    report = (simulation / "report.md").read_text()
    assert report.count("missing_evidence") == 6 and "## Not reproduced" in report


def test_simulation_is_deterministic_across_fresh_processes(simulation, tmp_path):
    again = tmp_path / "again"
    subprocess.run(
        [sys.executable, str(LAB / "run_simulation.py"), "--out", str(again)], check=True, cwd=LAB, capture_output=True
    )
    for name in ("inventory.json", "report.md", "corpus.atif.jsonl"):
        assert (again / name).read_bytes() == (simulation / name).read_bytes()


def test_cli_refuses_to_overwrite_and_reports_contract_errors(simulation):
    def cli(*args):
        completed = subprocess.run([sys.executable, str(CLI), *map(str, args)], capture_output=True, text=True)
        return completed.returncode, json.loads(completed.stdout)

    code, result = cli(
        "cluster",
        "--traces",
        simulation / "corpus.atif.jsonl",
        "--source-kind",
        "atif",
        "--labels",
        simulation / "labels.json",
        "--out",
        simulation / "inventory.json",
    )
    assert code == 1 and not result["ok"]
    assert (simulation / "inventory.json").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    ("document", "diagnostic"),
    [
        ({"controls": [], "family_id": "private-id", "task": "private-task", "task_version": "1"}, "intended_reason"),
        ({"controls": [{"name": "private-name", "expected": "pass", "reward": "private-value"}]}, "reward"),
    ],
)
def test_cli_reports_manifest_field_without_values(document, diagnostic, tmp_path, capsys):
    inventory = tmp_path / "inventory.json"
    inventory.write_text("{}")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(document))
    args = ["record-reproduction", "--manifest", str(manifest), "--inventory", str(inventory)]
    assert ff.main([*args, "--out", str(tmp_path / "out")]) == 1
    captured = capsys.readouterr()
    assert not captured.err and "private-" not in captured.out
    assert diagnostic in json.loads(captured.out)["error"]


@pytest.mark.parametrize("error", [KeyError("private-key"), ValueError("private-value")])
def test_cli_does_not_publish_unclassified_exception_text(error, tmp_path, capsys, monkeypatch):
    def fail(*args):
        raise error

    monkeypatch.setattr(ff, "render_markdown", fail)
    inventory = tmp_path / "inventory.json"
    inventory.write_text("{}")
    assert ff.main(["report", "--inventory", str(inventory), "--out", str(tmp_path / "out")]) == 1
    captured = capsys.readouterr()
    assert not captured.err
    assert json.loads(captured.out) == {"ok": False, "error": "invalid input or output"}


@pytest.mark.parametrize("outcome", ["private-outcome", "failure"])
def test_cli_label_errors_do_not_echo_source_ids(outcome, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(ff, "_load", lambda *_: [])
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({"schema": ff.OUTCOMES_SCHEMA, "traces": {"private-id": {"outcome": outcome}}}))
    assert ff.main(["cluster", "--traces", "input", "--labels", str(labels), "--out", str(tmp_path / "out")]) == 1
    captured = capsys.readouterr()
    assert not captured.err and "private-" not in captured.out
    assert ("outcome" if outcome != "failure" else "cohort") in json.loads(captured.out)["error"]


def test_manifest_trials_must_match_traces_one_to_one(simulation, tmp_path):
    directory = next((simulation / "reproductions").glob("*/fresh.atif.jsonl")).parent
    manifest = json.loads((directory / "manifest.json").read_text())
    results = manifest["fresh"]["results"]
    manifest["fresh"]["results"] = [results[0], *results[:-1]]
    for name in ("fresh.atif.jsonl", "replay.atif.jsonl"):
        (tmp_path / name).write_bytes((directory / name).read_bytes())
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ff.FamilyError, match="one-to-one"):
        ff._reproduction_from_manifest(
            json.loads((simulation / "inventory.json").read_text()), tmp_path / "manifest.json"
        )


@pytest.mark.parametrize("reason", [None, "", " \t", 1])
def test_manifest_requires_nonblank_intended_reason(tmp_path, blind_inventory, reason):
    inventory, family_id = blind_inventory
    path = tmp_path / "manifest.json"
    manifest = dict(family_id=family_id, task="order-nuts", task_version="1", controls=[], intended_reason=reason)
    path.write_text(json.dumps(manifest))
    with pytest.raises(ff.FamilyError, match="intended_reason"):
        ff._reproduction_from_manifest(inventory, path)


def test_cli_suppresses_loader_output_and_diagnostic(tmp_path, capsys, monkeypatch):
    def noisy_loader(*args, **kwargs):
        print("private content")
        print("private content", file=sys.stderr)
        raise ValueError("invalid ATIF: input_value=private content")

    monkeypatch.setattr(trace_loading, "load_traces", noisy_loader)
    assert ff.main(["cluster", "--traces", "input", "--labels", "labels", "--out", str(tmp_path / "out")]) == 1
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {"ok": False, "error": "trace loading failed"}


@pytest.mark.parametrize("case", ["missing-traces", "missing-fresh", "labels", "inventory", "manifest"])
def test_cli_input_failures_are_structured(case, tmp_path, capsys, simulation):
    out = tmp_path / "out"
    doc = tmp_path / "input.json"
    doc.write_text("[]")
    if case in ("labels", "missing-traces"):
        source = tmp_path / "missing" if case == "missing-traces" else simulation / "corpus.atif.jsonl"
        args = ["cluster", "--traces", str(source), "--source-kind", "atif", "--labels", str(doc)]
    else:
        inventory = tmp_path / "inventory.json"
        inventory.write_text("[]" if case == "inventory" else "{}")
        if case == "missing-fresh":
            manifest = dict(family_id="f", task="t", task_version="1", intended_reason="reason", controls=[])
            doc.write_text(json.dumps(manifest | {"fresh": {"traces": "missing"}}))
        args = ["record-reproduction", "--inventory", str(inventory), "--manifest", str(doc)]
    assert ff.main([*args, "--out", str(out)]) == 1
    captured = capsys.readouterr()
    assert not captured.err and not out.exists()
    expected = "trace loading failed" if case.startswith("missing") else "expected a JSON object"
    assert json.loads(captured.out) == {"ok": False, "error": expected}


def test_report_distinguishes_unrecorded_infrastructure_errors_from_empty_list(simulation):
    inventory = json.loads((simulation / "inventory.json").read_text())
    path = next((simulation / "reproductions").glob("*/reproduction.json"))
    record = json.loads(path.read_text())
    del record["infrastructure_error_id_sha256"]
    note = f"`{record['family_id']}`: infrastructure errors not recorded."
    assert note in ff.render_markdown(inventory, [record])
    record["infrastructure_error_id_sha256"] = []
    assert note not in ff.render_markdown(inventory, [record])


def test_manifest_keeps_ungraded_attempts_out_of_recurrence(simulation, tmp_path):
    directory = next((simulation / "reproductions").glob("*/fresh.atif.jsonl")).parent
    manifest = json.loads((directory / "manifest.json").read_text())
    for section in ("fresh", "replay"):
        manifest[section]["traces"] = str(directory / manifest[section]["traces"])
    inventory = json.loads((simulation / "inventory.json").read_text())
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest))
    baseline = ff._reproduction_from_manifest(inventory, path)
    manifest["infrastructure_errors"] = ["private attempt one", "private attempt two"]
    path.write_text(json.dumps(manifest))
    record = ff._reproduction_from_manifest(inventory, path)
    assert record["fresh_agent"] == baseline["fresh_agent"] and record["status"] == baseline["status"]
    assert record["infrastructure_error_id_sha256"] == [
        hashlib.sha256(value.encode()).hexdigest() for value in manifest["infrastructure_errors"]
    ]
    report = ff.render_markdown(inventory, [record])
    assert "2 infrastructure errors" in report
    assert "private attempt" not in json.dumps(record) + report
    for invalid in (None, [""], ["duplicate"] * 2, [manifest["fresh"]["results"][0]["trace_id"]]):
        path.write_text(json.dumps(manifest | {"infrastructure_errors": invalid}))
        with pytest.raises(ff.FamilyError, match="infrastructure_errors"):
            ff._reproduction_from_manifest(inventory, path)
    del manifest["fresh"]
    path.write_text(json.dumps(manifest))
    record = ff._reproduction_from_manifest(inventory, path)
    assert record["status"] == "missing_evidence" and record["fresh_agent"]["recurrence_rate"] is None
    assert "2 infrastructure errors" in ff.render_markdown(inventory, [record])


def test_pilot_minimization_keeps_the_failure_and_the_passing_controls():
    sys.path.insert(0, str(LAB / "pilot"))
    run_pilot = importlib.import_module("run_pilot")

    recorded = order_world.run_episode(
        "blind", order_world.TASKS["order-clips"], order_world.POLICIES["clips-order-blindly"]
    ).atif
    recorded["steps"][-1] = {
        "step_id": len(recorded["steps"]),
        "source": "agent",
        "message": "",
        "tool_calls": [{"tool_call_id": "a", "function_name": "submit_answer", "arguments": {"status": "ordered"}}],
    }
    assert run_pilot._replay_in_process("order-clips", order_world.CATALOG, recorded) == (0.0, "backorder_created")
    result = run_pilot.minimize("order-clips", recorded, "backorder_created")
    assert result["after"] == ["CLIP-5"]
    assert result["removed"] == ["BOLT-17", "NUT-4", "PIN-2", "WASHER-9"]


def test_stopping_pagination_early_is_a_fewer_calls_signature(tmp_path):
    runs = [
        ("page-all-1", "open-orders", "orders-paginate"),
        ("page-all-2", "open-orders", "orders-paginate"),
        ("page-one", "open-orders", "orders-first-page"),
    ]
    labels = {trace_id: ("success", "valid", "open-orders") for trace_id, _, _ in runs[:2]}
    inventory = ff.cluster(_traces(tmp_path, runs), _labels(labels | {"page-one": ("failure", "valid", "open-orders")}))
    (family,) = inventory["families"]
    assert (family["cause"], family["signature"]) == ("agent_error", ["fewer_calls:list_orders"])
    # 13 ACME orders at 5 per page take 3 calls.
    assert family["tool_baselines"]["open-orders"]["min_calls"] == {"list_orders": 3}


@pytest.mark.parametrize("evidence", ["result", "atif_extra", "atif_task_id", "instruction_key"])
def test_signatureless_trial_rejects_contradictory_task(tmp_path, evidence):
    (source,) = _traces(tmp_path, [("source", "count-bolts", "bolts-spelled-out")])
    label = ff.TraceLabel("failure", task=None if evidence == "instruction_key" else "count-bolts")
    inventory = ff.cluster([source], {source.id: label})
    (family,) = inventory["families"]
    episode = order_world.run_episode(
        "trial", order_world.TASKS["count-screws"], order_world.POLICIES["screws-multiply"]
    )
    if evidence in ("atif_extra", "atif_task_id"):
        episode.atif["extra"] = {"task" if evidence == "atif_extra" else "task_id": "count-screws"}
    path = tmp_path / "trial.jsonl"
    path.write_text(json.dumps(episode.atif) + "\n")
    row = {"trace_id": "trial", "reward": 0, "reason": "wrong_quantity"}
    if evidence == "result":
        row["task"] = "count-screws"
    trials = ff._trials({"traces": path.name, "results": [row]}, tmp_path)
    with pytest.raises(ff.FamilyError, match="task"):
        _record(inventory, family["family_id"], task=family["tasks"][0], intended_reason="wrong_quantity", fresh=trials)


def test_signatureless_family_counts_verifier_reason_but_never_reproduces(tmp_path):
    runs = [("words-1", "count-bolts", "bolts-spelled-out"), ("words-2", "count-bolts", "bolts-spelled-out")]
    labels = {trace_id: ("failure", "valid", "count-bolts") for trace_id, _, _ in runs}
    inventory = ff.cluster(_traces(tmp_path, runs), _labels(labels))
    (record,) = inventory["families"]
    assert record["signature"] == []
    fresh = []
    for trace_id, policy in (("f-words", "bolts-spelled-out"), ("f-ok", "bolts-normalized")):
        episode = order_world.run_episode(trace_id, order_world.TASKS["count-bolts"], order_world.POLICIES[policy])
        (trace,) = _load(tmp_path, [episode])
        fresh.append((ff.TrialResult(trace_id, episode.reward, episode.reason), trace))
    result = ff.record_reproduction(
        inventory,
        record["family_id"],
        task="count-bolts",
        task_version="v1",
        intended_reason="missing_quantity",
        controls=[
            ff.ControlResult("known_failing", "reject", 0.0, "missing_quantity"),
            ff.ControlResult("corrected", "pass", 1.0, None),
        ],
        fresh=fresh,
        replay=[],
        missing_state=[],
        reconstructed_state=[],
        commands=[],
    )
    assert result["fresh_agent"]["matching"] == "verifier_reason_only"
    assert all(r["task_match"] == "unverified" for r in result["fresh_agent"]["results"])
    assert [(r["signature_matched"], r["recurred"]) for r in result["fresh_agent"]["results"]] == [
        (None, True),
        (None, False),
    ]
    assert result["status"] == "not_reproduced"
    assert "the family has no behavioral signature, so recurrence counts the verifier reason only" in result["reasons"]

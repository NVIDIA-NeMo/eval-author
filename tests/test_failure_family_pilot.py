# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

import json
import shlex
import sys
from pathlib import Path

import pytest

LAB = Path(__file__).resolve().parents[1] / "labs" / "failure-families"
sys.path.insert(0, str(LAB))

import order_world  # noqa: E402
import run_simulation  # noqa: E402
from pilot import run_pilot  # noqa: E402


def test_smoke_retains_infrastructure_error_and_marks_replay_skipped(tmp_path, monkeypatch):
    def trial(out, task_dir, arm, trace_id, replay):
        assert arm != "replay"
        row = {"trace_id": trace_id, "arm": arm}
        if arm == "screws-boxes":
            return row | {"status": "infrastructure_error", "detail": "missing verifier result or trajectory"}
        return row | {"status": "graded", "reward": 1.0, "reason": None}

    monkeypatch.setattr(run_pilot, "trial", trial)
    summary = run_pilot.smoke(tmp_path, 1, ["count-screws"])
    source = "smoke-count-screws-known_failing"
    replay = "smoke-count-screws-replay"
    assert summary == {"as_expected": 1, "cells": 3, "unexpected": [source, replay]}
    report = json.loads((tmp_path / "smoke.json").read_text())
    rows = {row["trace_id"]: row for row in report["rows"]}
    assert rows[source]["status"] == "infrastructure_error"
    assert rows[replay]["status"] == "skipped" and source in rows[replay]["detail"]
    assert report["as_expected"] == {"smoke-count-screws-corrected": True, source: False, replay: False}


@pytest.fixture
def multi_task_family(tmp_path):
    cohort = tmp_path / "cohort"
    cohort.mkdir()
    episodes = {}
    labels = {}
    runs = []
    for trace_id, task in [("a", "count-bolts"), ("b", "bulk-order")]:
        episode = order_world.run_episode(trace_id, order_world.TASKS[task], order_world.POLICIES["bolts-repeat-raw"])
        episodes[trace_id] = episode
        path = cohort / f"{trace_id}.json"
        path.write_text(json.dumps(episode.atif))
        runs.append({"trace_id": trace_id, "trajectory": str(path), "reason": episode.reason})
        labels[trace_id] = {"outcome": "failure", "evaluation": "valid", "task": task}
    run_pilot.save(cohort / "runs.json", runs)
    run_pilot.save(cohort / "labels.json", {"schema": "nemo.eval_author.trace_outcomes.v1", "traces": labels})
    run_pilot.write_jsonl(cohort / "corpus.atif.jsonl", runs)
    run_pilot.cli(
        "cluster",
        "--traces",
        cohort / "corpus.atif.jsonl",
        "--source-kind",
        "atif",
        "--labels",
        cohort / "labels.json",
        "--out",
        cohort / "inventory.json",
    )
    (record,) = json.loads((cohort / "inventory.json").read_text())["families"]
    assert record["tasks"] == ["bulk-order", "count-bolts"] and record["representative"]["trace_id"] == "a"
    return record, episodes


def test_pilot_records_representative_task_and_each_fault(tmp_path, monkeypatch, multi_task_family):
    record, _ = multi_task_family
    family_id = record["family_id"]
    monkeypatch.setattr(
        run_pilot,
        "trial",
        lambda out, task_dir, arm, trace_id, replay: {"trace_id": trace_id, "status": "infrastructure_error"},
    )
    run_pilot.reproduce(tmp_path, family_id, 2, 1, ["stock_unit_hidden", "order_service_outage", "stock_unit_hidden"])
    manifest = json.loads((tmp_path / "reproductions" / family_id / "manifest.json").read_text())
    assert manifest["task"] == "count-bolts"
    assert shlex.split(manifest["commands"][0]) == [
        "python",
        "labs/failure-families/pilot/run_pilot.py",
        "reproduce",
        "--out",
        "<dir>",
        "--family",
        family_id,
        "--trials",
        "2",
        "--fault",
        "stock_unit_hidden",
        "--fault",
        "order_service_outage",
        "--fault",
        "stock_unit_hidden",
    ]


def test_simulation_replays_on_representative_task(tmp_path, multi_task_family):
    record, episodes = multi_task_family
    cohort = tmp_path / "cohort"
    output = run_simulation.reproduce(cohort, record, episodes)
    result = json.loads(output.read_text())
    assert result["task"]["id"] == "count-bolts"
    assert result["recorded_replay"]["recurred"] == 1

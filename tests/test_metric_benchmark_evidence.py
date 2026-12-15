# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

import shutil
import sys
from uuid import uuid4

import pytest
from harbor.models.trial.result import TrialResult
from metric_benchmark.evidence import Evidence, load_selection, verified_attempts
from metric_benchmark.io import input_digest, read_json, write_json
from metric_benchmark.models import ExecutionManifest, RawResults, resolve_evidence
from metric_benchmark.validation import native_measurements, validate_experiment_results
from repair_results import Addition, Rejection, RepairPlan, repair_results
from test_metric_benchmark_validation import result_example


def campaign(tmp_path):
    loaded, case, raw, root, _ = result_example(tmp_path)
    row = raw.execution_results[0]
    path = root / row.native_results_path / "result.json"
    trial = TrialResult.model_validate(read_json(path))
    trial.verifier_result = None
    path.unlink()
    write_json(path, trial)
    row.status, row.metrics = native_measurements(trial)
    (root / "results.json").unlink()
    write_json(root / "results.json", raw)
    write_json(
        root / "execution.json",
        ExecutionManifest(
            cases_sha256=loaded.identity,
            execution_sha256="sha256:" + "0" * 64,
            run_id=raw.run_id,
            cases={case.case_id: "results.json"},
        ),
    )
    cohort = tmp_path / "cohort-1"
    repair_results(loaded, root, cohort, store=tmp_path / "store")
    return loaded, case, raw, root, cohort


def replacement(tmp_path, root, row, reward, *, drift=False):
    native = tmp_path / str(uuid4())
    native.mkdir()
    trial = TrialResult.model_validate(read_json(root / row.native_results_path / "result.json"))
    trial.id = uuid4()
    trial.trial_name = native.name
    trial.config.trial_name = native.name
    trial.trial_uri = native.as_uri()
    trial.config.trials_dir = native.parent
    if reward is not None:
        from harbor.models.verifier.result import VerifierResult

        trial.verifier_result = VerifierResult(rewards={"reward": reward})
    if drift:
        trial.config.timeout_multiplier = 2.0
    write_json(native / "result.json", trial)
    return native


def add(case, row, native):
    return Addition(case_id=case.case_id, evaluation_id=row.evaluation.evaluation_id, native_path=str(native))


@pytest.mark.parametrize("reward", [0.0, -0.5])
def test_repair_keeps_attempts_and_valid_reward_without_predecessor(tmp_path, reward):
    loaded, case, raw, root, first = campaign(tmp_path)
    row = raw.execution_results[0]
    failed = replacement(tmp_path, root, row, None)
    zero = replacement(tmp_path, root, row, reward)
    second = tmp_path / "cohort-2"
    repair_results(loaded, first, second, plan=RepairPlan(additions=[add(case, row, failed), add(case, row, zero)]))
    checked = verified_attempts(second)
    assert checked is not None
    selection, attempts = checked
    selected_id = selection.selected[row.evaluation.evaluation_id]
    assert selected_id is not None
    chosen = attempts[selected_id]
    assert chosen.observation.evaluation.execution == 3
    assert chosen.observation.metrics["reward"].value == reward
    assert len(attempts) == len(raw.execution_results) + 2
    shutil.rmtree(first)
    report = validate_experiment_results(loaded, second)["cases"][case.case_id]
    assert report["observations"] == len(raw.execution_results)
    assert report["unavailable"] == []
    third = tmp_path / "cohort-3"
    passing = replacement(tmp_path, root, row, 1.0)
    repair_results(loaded, second, third, plan=RepairPlan(additions=[add(case, row, passing)]))
    checked = verified_attempts(third)
    assert checked is not None
    current, _ = checked
    assert current.selected == selection.selected
    result = RawResults.model_validate(read_json(third / "results.json"))
    selected = next(r for r in result.execution_results if r.evaluation.evaluation_id == row.evaluation.evaluation_id)
    assert resolve_evidence(third, selected.native_results_path) == zero
    assert {p.name for p in third.iterdir()} == {
        "execution.json",
        "results.json",
        "selection.json",
        ".attempt-store.json",
    }
    proof = tmp_path / "diagnosis.txt"
    proof.write_text("Verifier prerequisite was absent; observation is invalid.")
    fourth = tmp_path / "cohort-4"
    repair_results(
        loaded,
        third,
        fourth,
        plan=RepairPlan(
            invalidations=[
                Rejection(
                    case_id=case.case_id,
                    attempt_id=selected_id,
                    reason="verifier prerequisite missing",
                    evidence=Evidence(path=str(proof), sha256=input_digest(proof)),
                )
            ]
        ),
    )
    checked = verified_attempts(fourth)
    assert checked is not None
    final, history = checked
    final_id = final.selected[row.evaluation.evaluation_id]
    assert final_id is not None
    assert history[final_id].observation.evaluation.execution == 4
    shutil.rmtree(second)
    shutil.rmtree(third)
    validate_experiment_results(loaded, fourth)
    from metric_benchmark.scoring import compute_mutant_scores, load_score_inputs

    _, _, selected_raw, subsets, scoring, _ = load_score_inputs(
        tmp_path / "inputs" / "cases.yml", tmp_path / "inputs" / "analysis.yml", case.case_id, fourth
    )
    assert len(selected_raw.execution_results) == len(raw.execution_results)
    compute_mutant_scores(selected_raw, subsets, scoring)
    from metric_benchmark.coverage import CoverageConfig, invoke_coverage

    adapter = tmp_path / "coverage.py"
    adapter.write_text(
        "import argparse, json\n"
        "from pathlib import Path\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('--request'); p.add_argument('--output')\n"
        "a = p.parse_args(); request = json.loads(Path(a.request).read_text())\n"
        "for evidence in request['baseline_evidence']:\n"
        "    trial = json.loads((Path(evidence['path']) / 'result.json').read_text())\n"
        "    if evidence['task']['task_id'] == request['case_description']['task']:\n"
        "        assert trial['id'] == request['case_description']['trial_id']\n"
        "Path(a.output).write_text(json.dumps({'value': 1.0}))\n"
    )
    coverage = invoke_coverage(
        selected_raw,
        subsets,
        scoring,
        CoverageConfig(system_id="synthetic", system_revision="v1", command=[sys.executable, str(adapter)]),
        {
            "task": row.evaluation.task.task_id,
            "trial_id": str(TrialResult.model_validate(read_json(passing / "result.json")).id),
        },
        fourth,
        tmp_path / "coverage-work",
    )
    assert coverage.scores and all(score.value == 1.0 for score in coverage.scores.values())
    proof.write_text("changed")
    with pytest.raises(ValueError, match="digest differs"):
        validate_experiment_results(loaded, fourth)


def test_invalidation_without_replacement_reports_missing_selected_reward(tmp_path):
    loaded, case, raw, _, first = campaign(tmp_path)
    row = raw.execution_results[1]
    checked = verified_attempts(first)
    assert checked is not None
    selection, _ = checked
    identity = selection.selected[row.evaluation.evaluation_id]
    assert identity is not None
    proof = tmp_path / "diagnosis.txt"
    proof.write_text("The verifier did not check its required prerequisite.")
    second = tmp_path / "cohort-2"
    repair_results(
        loaded,
        first,
        second,
        plan=RepairPlan(
            invalidations=[
                Rejection(
                    case_id=case.case_id,
                    attempt_id=identity,
                    reason="invalid verifier setup",
                    evidence=Evidence(path=str(proof), sha256=input_digest(proof)),
                )
            ]
        ),
    )
    report = validate_experiment_results(loaded, second)["cases"][case.case_id]
    assert report["observations"] == len(raw.execution_results)
    assert len(report["unavailable"]) == 2
    assert any(item["missing_score_reason"] == "no admissible attempt" for item in report["unavailable"])


def test_source_validation_checks_unselected_attempts(tmp_path):
    from metric_benchmark.validation import validate_source_results

    loaded, case, raw, root, first = campaign(tmp_path)
    row = raw.execution_results[0]
    native = replacement(tmp_path, root, row, 0.0)
    second = tmp_path / "cohort-2"
    repair_results(loaded, first, second, plan=RepairPlan(additions=[add(case, row, native)]))
    selected = RawResults.model_validate(read_json(second / "results.json"))
    validate_source_results(selected, case, second, loaded.case(case.case_id).root)
    (root / row.native_results_path / "extra.txt").write_text("changed failed attempt")
    with pytest.raises(ValueError, match="digest differs"):
        validate_source_results(selected, case, second, loaded.case(case.case_id).root)


@pytest.mark.parametrize("problem", ["settings", "duplicate", "task", "agent"])
def test_rejects_invalid_replacements_without_publishing(tmp_path, problem):
    loaded, case, raw, root, first = campaign(tmp_path)
    row = raw.execution_results[0]
    native = replacement(tmp_path, root, row, 0.0, drift=problem == "settings")
    path = native / "result.json"
    trial = TrialResult.model_validate(read_json(path))
    if problem == "duplicate":
        trial.id = TrialResult.model_validate(read_json(root / row.native_results_path / "result.json")).id
    elif problem == "task":
        trial.task_checksum = "incorrect"
    elif problem == "agent":
        trial.config.agent.model_name = "different/model"
    path.unlink()
    write_json(path, trial)
    output = tmp_path / "rejected"
    with pytest.raises(ValueError):
        repair_results(loaded, first, output, plan=RepairPlan(additions=[add(case, row, native)]))
    assert not output.exists()
    validate_experiment_results(loaded, first)


def test_tampering_is_detected(tmp_path):
    loaded, _, raw, root, cohort = campaign(tmp_path)
    native = root / raw.execution_results[0].native_results_path
    (native / "new-file.txt").write_text("modified evidence")
    with pytest.raises(ValueError, match="digest differs"):
        validate_experiment_results(loaded, cohort)


def test_selection_cannot_choose_later_reward(tmp_path):
    loaded, case, raw, root, first = campaign(tmp_path)
    row = raw.execution_results[1]
    second = tmp_path / "cohort-2"
    native = replacement(tmp_path, root, row, 0.0)
    repair_results(loaded, first, second, plan=RepairPlan(additions=[add(case, row, native)]))
    stored = load_selection(second)
    assert stored is not None
    _, selection = stored
    selection.selected[row.evaluation.evaluation_id] = selection.attempts[-1]
    (second / "selection.json").unlink()
    write_json(second / "selection.json", selection)
    with pytest.raises(ValueError, match="earliest admissible"):
        validate_experiment_results(loaded, second)


def test_cli_publishes_repair_and_rejects_removed_selection(tmp_path):
    import subprocess
    import sys

    from test_metric_benchmark_validation import LAB

    loaded, case, raw, root, first = campaign(tmp_path)
    native = replacement(tmp_path, root, raw.execution_results[0], 0.0)
    plan = tmp_path / "plan.json"
    write_json(plan, RepairPlan(additions=[add(case, raw.execution_results[0], native)]))
    second = tmp_path / "cli-repaired"
    result = subprocess.run(
        [
            sys.executable,
            str(LAB / "repair_results.py"),
            "--cases",
            str(tmp_path / "inputs" / "cases.yml"),
            "--source",
            str(first),
            "--plan",
            str(plan),
            "--output",
            str(second),
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    validate_experiment_results(loaded, second)
    (second / "selection.json").unlink()
    with pytest.raises(ValueError, match="requires a selection"):
        validate_experiment_results(loaded, second)

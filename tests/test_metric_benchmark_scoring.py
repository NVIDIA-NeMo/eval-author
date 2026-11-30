# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

import copy

import pytest
from metric_benchmark.models import RawResults, Subset, Tasks
from metric_benchmark.scoring import ScoringConfig, compute_mutant_scores
from test_metric_benchmark_config import fixed_subsets, inventory


def example():
    tasks = inventory(3)
    rows = []
    for agent, rewards in {"baseline": [1.0, 0.5, 0.0], "mutant": [0.0, 0.5, 1.0]}.items():
        for task, reward in zip(tasks.tasks, rewards, strict=True):
            rows.append(
                {
                    "agent_run_id": f"run-{agent}",
                    "agent_bundle_id": agent,
                    "evaluation": {
                        "evaluation_id": f"{agent}-{task.task_id}",
                        "execution": 1,
                        "task": task.model_dump(),
                    },
                    "status": "succeeded",
                    "metrics": {"reward": {"value": reward}},
                    "native_results_path": f"evidence/{agent}/{task.task_id}",
                    "native_results_format": "directory",
                }
            )
    raw = RawResults.model_validate(
        {"run_id": "test", "task_inventory": [task.model_dump() for task in tasks.tasks], "execution_results": rows}
    )
    subsets = fixed_subsets(tasks)
    config = ScoringConfig(
        case_id="rho-agent",
        baseline_bundle_id="baseline",
        mutant_bundle_ids=["mutant"],
        run_ids={"baseline": "run-baseline", "mutant": "run-mutant"},
        attempt_policy="only",
        completed_statuses=["succeeded"],
    )
    return raw, subsets, config


def test_signed_effects_include_improvement_and_explicit_direction():
    raw, subsets, config = example()
    scores = compute_mutant_scores(raw, subsets, config)
    assert [s.value for s in scores.scores.values()] == [1.0, 0.0, -1.0]
    config.direction = "lower_is_better"
    assert [s.value for s in compute_mutant_scores(raw, subsets, config).scores.values()] == [-1.0, 0.0, 1.0]


def test_equal_weight_paired_mean():
    raw, _, config = example()
    subsets = fixed_subsets(Tasks(tasks=raw.task_inventory))
    subsets.eval_subsets = [Subset(eval_subset_id="all", task_ids=[t.task_id for t in raw.task_inventory])]
    raw.execution_results[1].metrics["reward"].value = 1.0
    raw.execution_results[4].metrics["reward"].value = 0.0
    raw.execution_results[5].metrics["reward"].value = 0.0
    assert next(iter(compute_mutant_scores(raw, subsets, config).scores.values())).value == pytest.approx(2 / 3)


def test_equal_weight_mean_over_multiple_mutants_and_tasks():
    raw, subsets, config = example()
    subsets.eval_subsets = [Subset(eval_subset_id="all", task_ids=[t.task_id for t in raw.task_inventory])]
    for row in raw.execution_results[3:]:
        row.metrics["reward"].value = 0.0
    other = copy.deepcopy(raw.execution_results[3:])
    for row, reward in zip(other, [0.5, 1.0, 1.0], strict=True):
        row.agent_bundle_id = "other"
        row.agent_run_id = "run-other"
        row.evaluation.evaluation_id = f"other-{row.evaluation.task.task_id}"
        row.metrics["reward"].value = reward
    raw.execution_results.extend(other)
    config.mutant_bundle_ids.append("other")
    config.run_ids["other"] = "run-other"

    result = compute_mutant_scores(raw, subsets, config)

    # Three task means: baseline = 1/2, mutant = 0, other = 5/6.
    assert result.mutant_effects["all"]["mutant"].value == pytest.approx(1 / 2)
    assert result.mutant_effects["all"]["other"].value == pytest.approx(-1 / 3)
    assert result.scores["all"].value == pytest.approx(1 / 12)


@pytest.mark.parametrize("failure", ["missing", "failed", "metric"])
def test_incomplete_pairs_are_not_zero_or_dropped(failure):
    raw, subsets, config = example()
    if failure == "missing":
        raw.execution_results.pop(3)
    elif failure == "failed":
        raw.execution_results[3].status = "error"
    else:
        raw.execution_results[3].metrics.clear()
    scores = compute_mutant_scores(raw, subsets, config)
    assert scores.scores["subset-000001"].value is None
    assert scores.mutant_effects["subset-000001"]["mutant"].missing_score_reason
    assert scores.scores["subset-000002"].value == 0


def test_retry_policy_selects_latest_even_if_failed():
    raw, subsets, config = example()
    retry = copy.deepcopy(raw.execution_results[0])
    retry.evaluation.execution = 2
    retry.status = "error"
    raw.execution_results.append(retry)
    with pytest.raises(ValueError, match="multiple attempts"):
        compute_mutant_scores(raw, subsets, config)
    config.attempt_policy = "latest"
    assert compute_mutant_scores(raw, subsets, config).scores["subset-000001"].value is None


def test_repetitions_and_incompatible_sources_rejected():
    raw, subsets, config = example()
    extra = copy.deepcopy(raw.execution_results[0])
    extra.evaluation.evaluation_id = "replica"
    raw.execution_results.append(extra)
    with pytest.raises(ValueError, match="repetition"):
        compute_mutant_scores(raw, subsets, config)
    raw.execution_results.pop()
    subsets.eval_subsets[0].task_ids = ["unknown-task"]
    with pytest.raises(ValueError, match="unknown task IDs"):
        compute_mutant_scores(raw, subsets, config)


def test_run_mapping_is_verified():
    raw, subsets, config = example()
    config.run_ids = {"baseline": "run-mutant", "mutant": "run-baseline"}
    with pytest.raises(ValueError, match="different agent"):
        compute_mutant_scores(raw, subsets, config)


def test_scoring_subsets_are_run_independent():
    raw, subsets, config = example()
    first = compute_mutant_scores(raw, subsets, config)
    raw.run_id = "a-new-run"
    assert compute_mutant_scores(raw, subsets, config).scores == first.scores


def test_negative_diagnostics_preserve_scores_and_follow_metric_direction():
    raw, subsets, config = example()
    for direction, subset_id in [("higher_is_better", "subset-000003"), ("lower_is_better", "subset-000001")]:
        config.direction = direction
        result = compute_mutant_scores(raw, subsets, config)
        assert [(d.eval_subset_id, d.mutant_bundle_id, d.value) for d in result.diagnostics] == [
            (subset_id, None, -1.0),
            (subset_id, "mutant", -1.0),
        ]
        assert result.scores[subset_id].value == -1.0
        assert result.scores[subset_id].missing_score_reason is None


def test_negative_effect_flag_survives_positive_or_unavailable_aggregate():
    raw, subsets, config = example()
    raw.execution_results[0].metrics["reward"].value = 0.5
    raw.execution_results[3].metrics["reward"].value = 0.75
    other = copy.deepcopy(raw.execution_results[3:])
    for row in other:
        row.agent_bundle_id = "other"
        row.agent_run_id = "run-other"
        row.evaluation.evaluation_id = f"other-{row.evaluation.task.task_id}"
        row.metrics["reward"].value = 0.0
    raw.execution_results.extend(other)
    config.mutant_bundle_ids.append("other")
    config.run_ids["other"] = "run-other"
    result = compute_mutant_scores(raw, subsets, config)
    assert result.scores["subset-000001"].value == 0.125
    flags = [d for d in result.diagnostics if d.eval_subset_id == "subset-000001"]
    assert [(d.mutant_bundle_id, d.value) for d in flags] == [("mutant", -0.25)]
    other[0].status = "error"
    result = compute_mutant_scores(raw, subsets, config)
    assert result.scores["subset-000001"].value is None
    assert [d for d in result.diagnostics if d.eval_subset_id == "subset-000001"] == flags


def test_mutated_library_input_rejects_duplicate_attempts():
    raw, subsets, config = example()
    raw.execution_results.append(raw.execution_results[0].model_copy(deep=True))
    with pytest.raises(ValueError, match="duplicate execution"):
        compute_mutant_scores(raw, subsets, config)


def test_configured_scoring_cli_needs_no_generated_selection(tmp_path):
    import subprocess
    import sys

    from metric_benchmark.io import read_json, write_json
    from metric_benchmark.validation import selection_for_results
    from test_metric_benchmark_config import LAB
    from test_metric_benchmark_validation import result_example

    loaded, case, raw, root, path = result_example(tmp_path)
    import shutil

    from metric_benchmark.config import load_analysis

    analysis = load_analysis(path.parent / "cases.yml", path.parent / "analysis.yml")
    expected = compute_mutant_scores(
        raw, analysis.load_subsets(case.case_id), selection_for_results(case, raw, analysis.settings.scoring)
    )
    write_json(
        tmp_path / "execution.json",
        {
            "execution_sha256": loaded.identity,
            "cases_sha256": loaded.identity,
            "run_id": raw.run_id,
            "cases": {case.case_id: (root.relative_to(tmp_path) / "results.json").as_posix()},
        },
    )
    # Scoring needs only the definition, fixed subsets and execution indexes.
    for source in case.task_sources.values():
        shutil.rmtree(loaded.root / source.path)
    (loaded.root / analysis.settings.case_settings[case.case_id].description.path).unlink()
    shutil.rmtree(root / "agents")
    out = tmp_path / "scores.json"
    subprocess.run(
        [
            sys.executable,
            str(LAB / "compute_mutant_scores.py"),
            "--cases",
            str(path.parent / "cases.yml"),
            "--analysis",
            str(path.parent / "analysis.yml"),
            "--case",
            case.case_id,
            "--results-root",
            str(tmp_path),
            "--output",
            str(out),
        ],
        check=True,
    )
    assert read_json(out) == expected.model_dump(mode="json")


@pytest.mark.parametrize("change, message", [("subset", "duplicate subset IDs"), ("selection", "run_ids must select")])
def test_mutable_scoring_inputs_are_validated_before_computation(change, message):
    raw, subsets, config = example()
    if change == "subset":
        subsets.eval_subsets.append(subsets.eval_subsets[0].model_copy(deep=True))
    else:
        config.run_ids.pop("mutant")
    with pytest.raises(ValueError, match=message):
        compute_mutant_scores(raw, subsets, config)


@pytest.mark.parametrize("change", ["cases-sha", "missing-case", "run-id", "traversal", "wrong-name"])
def test_analysis_index_rejects_mismatched_or_unsafe_case_paths(tmp_path, change):
    from metric_benchmark.io import write_json
    from metric_benchmark.scoring import load_score_inputs
    from test_metric_benchmark_validation import result_example

    loaded, case, raw, root, path = result_example(tmp_path)
    manifest = {
        "execution_sha256": loaded.identity,
        "cases_sha256": loaded.identity,
        "run_id": raw.run_id,
        "cases": {case.case_id: (root.relative_to(tmp_path) / "results.json").as_posix()},
    }
    if change == "cases-sha":
        manifest["cases_sha256"] = "sha256:" + "0" * 64
    elif change == "missing-case":
        manifest["cases"] = {"another-case": "results/results.json"}
    elif change == "run-id":
        manifest["run_id"] = "another-run"
    elif change == "traversal":
        manifest["cases"][case.case_id] = "../results.json"
    else:
        (root / "results.json").rename(root / "other.json")
        manifest["cases"][case.case_id] = "results/other.json"
    write_json(tmp_path / "execution.json", manifest)
    message = "execution case definitions differ from supplied cases" if change == "cases-sha" else None
    with pytest.raises(ValueError, match=message):
        load_score_inputs(path.parent / "cases.yml", path.parent / "analysis.yml", case.case_id, tmp_path)


def repeated_example(repetitions=5):
    raw, subsets, config = example()
    originals = raw.execution_results
    raw.execution_results = []
    config.repetitions = repetitions
    for repetition in range(1, repetitions + 1):
        for original in originals:
            row = original.model_copy(deep=True)
            row.evaluation.repetition = repetition
            row.evaluation.evaluation_id += f"/rep-{repetition}"
            row.native_results_path += f"/rep-{repetition}"
            raw.execution_results.append(row)
    return raw, subsets, config


def test_repetition_means_and_counts_preserve_fractional_rewards_and_negative_effects():
    raw, subsets, config = repeated_example()
    for row in raw.execution_results:
        if row.evaluation.task.task_id != raw.task_inventory[0].task_id:
            continue
        rewards = [1, 1, 0, 1, 1] if row.agent_bundle_id == "baseline" else [0, 1, 0, 0, 1]
        row.metrics["reward"].value = float(rewards[row.evaluation.repetition - 1])
    result = compute_mutant_scores(raw, subsets, config)
    assert [score.value for score in result.scores.values()] == pytest.approx([0.4, 0, -1])
    baseline = result.task_scores["baseline"][raw.task_inventory[0].task_id]
    assert (baseline.requested, baseline.valid, baseline.mean.value) == (5, 5, 0.8)
    assert [s.value for s in baseline.rewards] == [1, 1, 0, 1, 1]
    assert result.task_scores["baseline"][raw.task_inventory[1].task_id].mean.value == 0.5
    raw.execution_results.reverse()
    reordered = compute_mutant_scores(raw, subsets, config)
    assert reordered.scores == result.scores
    assert reordered.task_scores == result.task_scores


@pytest.mark.parametrize("direction", ["higher_is_better", "lower_is_better"])
@pytest.mark.parametrize("scope", ["tasks", "mutants"])
def test_repeated_binary_rewards_preserve_exact_zero_effects(direction: str, scope: str) -> None:
    raw, subsets, config = repeated_example()
    config.direction = direction
    tasks = [task.task_id for task in raw.task_inventory]
    subsets.eval_subsets = [Subset(eval_subset_id="all", task_ids=tasks)]
    counts = {"baseline": [3, 0, 0], "mutant": [1, 1, 1] if scope == "tasks" else [0, 0, 0]}
    if scope == "mutants":
        originals = [row for row in raw.execution_results if row.agent_bundle_id == "mutant"]
        for name, passes in {"mutant-b": [5, 0, 0], "mutant-c": [4, 0, 0]}.items():
            config.mutant_bundle_ids.append(name)
            config.run_ids[name] = "run-" + name
            counts[name] = passes
            for original in originals:
                row = original.model_copy(deep=True)
                row.agent_bundle_id = name
                row.agent_run_id = config.run_ids[name]
                row.evaluation.evaluation_id = name + "/" + row.evaluation.evaluation_id
                row.native_results_path = name + "/" + row.native_results_path
                raw.execution_results.append(row)
    for row in raw.execution_results:
        passes = counts[row.agent_bundle_id][tasks.index(row.evaluation.task.task_id)]
        row.metrics["reward"].value = float(row.evaluation.repetition <= passes)
    result = compute_mutant_scores(raw, subsets, config)
    assert result.scores["all"].value == 0.0
    assert not any(diagnostic.mutant_bundle_id is None for diagnostic in result.diagnostics)
    if scope == "tasks":
        assert result.mutant_effects["all"]["mutant"].value == 0.0
        assert result.diagnostics == []
    else:
        sign = 1 if direction == "higher_is_better" else -1
        assert {name: score.value for name, score in result.mutant_effects["all"].items()} == {
            "mutant": sign * (3 / 15),
            "mutant-b": sign * (-2 / 15),
            "mutant-c": sign * (-1 / 15),
        }


@pytest.mark.parametrize("reward", [-1e-15, 1e-15])
def test_repetition_scoring_retains_small_nonzero_effects(reward: float) -> None:
    raw, subsets, config = repeated_example()
    subsets.eval_subsets = [Subset(eval_subset_id="all", task_ids=[task.task_id for task in raw.task_inventory])]
    for row in raw.execution_results:
        row.metrics["reward"].value = 0.0
    next(row for row in raw.execution_results if row.agent_bundle_id == "mutant").metrics["reward"].value = reward
    result = compute_mutant_scores(raw, subsets, config)
    assert result.scores["all"].value == -reward / 15
    assert bool(result.diagnostics) == (reward > 0)


def test_repetition_missing_and_retry_do_not_shrink_denominator_or_replace_other_repetitions():
    raw, subsets, config = repeated_example()
    raw.execution_results.pop(0)
    result = compute_mutant_scores(raw, subsets, config)
    summary = result.task_scores["baseline"][raw.task_inventory[0].task_id]
    assert (summary.requested, summary.valid, summary.provisional_mean) == (5, 4, 1)
    assert summary.mean.value is None
    assert result.scores["subset-000001"].value is None
    retry = raw.execution_results[0].model_copy(deep=True)
    retry.evaluation.execution = 2
    retry.status = "error"
    raw.execution_results.append(retry)
    with pytest.raises(ValueError, match="multiple attempts"):
        compute_mutant_scores(raw, subsets, config)
    config.attempt_policy = "latest"
    summary = compute_mutant_scores(raw, subsets, config).task_scores["baseline"][retry.evaluation.task.task_id]
    assert summary.valid == 4 and summary.mean.value is None
    assert summary.rewards[0].missing_score_reason == "execution status error"


def test_repetition_count_and_retry_identity_are_validated():
    raw, subsets, config = repeated_example()
    config.repetitions = 4
    with pytest.raises(ValueError, match="repetition exceeds"):
        compute_mutant_scores(raw, subsets, config)
    config.repetitions = 5
    retry = raw.execution_results[0].model_copy(deep=True)
    retry.evaluation.execution = 2
    retry.evaluation.repetition = 2
    raw.execution_results.append(retry)
    with pytest.raises(ValueError, match="same run, task and repetition"):
        compute_mutant_scores(raw, subsets, config)

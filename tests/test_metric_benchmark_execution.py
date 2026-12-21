# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

import json
from pathlib import Path

import pytest
from metric_benchmark.config import load_execution
from metric_benchmark.execution import case_root, execute_benchmark, execution_identity
from metric_benchmark.io import json_bytes, read_json, write_json
from test_metric_benchmark_config import case_definition, prepared_benchmark, write_case, write_definition
from test_metric_benchmark_validation import native_trial


def fake_harbor(config):
    directory = config.jobs_dir / config.job_name
    directory.mkdir(parents=True)
    write_json(directory / "result.json", {"finished_at": "2026-01-01T00:00:00"})
    for task in config.tasks:
        for repetition in range(1, config.n_attempts + 1):
            native = directory / (task.path.name + f"__arbitrary-{repetition:06d}")
            native.mkdir()
            result = native_trial(task.path, native, config.agents[0], float(config.agents[0].name == "oracle"))
            write_json(native / "result.json", result)


@pytest.mark.parametrize("installed_version", ["0.19.0", "0.23.0", "0.24.1"])
def test_runtime_version_mismatch_fails_before_execution(tmp_path, monkeypatch, installed_version):
    path, _ = prepared_benchmark(tmp_path / "inputs")
    loaded = load_execution(path.parent / "cases.yml", path.parent / "execution.yml")
    monkeypatch.setattr("metric_benchmark.execution.version", lambda package: installed_version)
    output = tmp_path / "out"

    def forbidden(config):
        raise AssertionError("mismatched runtime must not start a job")

    with pytest.raises(ValueError, match="installed Harbor version differs"):
        execute_benchmark(loaded, "run", output, runner=forbidden)
    assert not output.exists()


def test_order_full_matrix_and_verified_resume(tmp_path):
    path, _ = prepared_benchmark(tmp_path / "inputs")
    loaded = load_execution(path.parent / "cases.yml", path.parent / "execution.yml")
    calls = []

    def runner(config):
        calls.append(config.agents[0].name)
        assert config.n_attempts == 1 and config.retry.max_retries == 0
        fake_harbor(config)

    output = tmp_path / "out"
    first = execute_benchmark(loaded, "run", output, runner=runner)
    assert calls == ["oracle", "nop", "nop"]
    assert execute_benchmark(loaded, "run", output, runner=runner) == first
    assert calls == ["oracle", "nop", "nop"]
    raw = read_json(case_root(output, 0) / "results.json")
    assert isinstance(raw, dict)
    assert len(raw["execution_results"]) == 9
    with pytest.raises(ValueError, match="changed; use a new output directory"):
        execute_benchmark(loaded, "other-run", output, runner=runner)
    evidence = case_root(output, 0) / raw["execution_results"][0]["native_results_path"] / "result.json"
    evidence.write_text("{}")
    with pytest.raises(ValueError, match="job changed"):
        execute_benchmark(loaded, "run", output, runner=runner)


def test_user_agent_reaches_every_agent_job_and_joins_the_execution_identity(tmp_path):
    import yaml

    path, _ = prepared_benchmark(tmp_path / "inputs")
    execution = path.parent / "execution.yml"
    without = execution_identity(load_execution(path.parent / "cases.yml", execution))
    block = {
        "import_path": "customer:Customer",
        "model_name": "provider/customer",
        "kwargs": {"max_messages": 12},
        "bridge": {"kind": "acp"},
    }
    execution.write_text(yaml.safe_dump({**yaml.safe_load(execution.read_text()), "user_agent": block}))
    loaded = load_execution(path.parent / "cases.yml", execution)
    assert execution_identity(loaded) != without
    seen = []

    def runner(config):
        seen.append((config.agents[0].name, config.user_agent.model_dump(mode="json", exclude_unset=True)))
        fake_harbor(config)

    output = tmp_path / "out"
    execute_benchmark(loaded, "run", output, runner=runner)
    assert seen == [("oracle", block), ("nop", block), ("nop", block)]
    request = read_json(case_root(output, 0) / "agents/agent-0000/request.json")
    assert isinstance(request, dict)
    assert request["execution"]["user_agent"] == block
    # A saved run keeps the user agent it started with.
    block["model_name"] = "provider/other-customer"
    execution.write_text(yaml.safe_dump({**yaml.safe_load(execution.read_text()), "user_agent": block}))
    with pytest.raises(ValueError, match="changed; use a new output directory"):
        execute_benchmark(load_execution(path.parent / "cases.yml", execution), "run", output, runner=runner)
    execution.write_text(yaml.safe_dump({"user_agent": {"unknown_setting": True}}))
    with pytest.raises(ValueError, match="unknown Harbor user agent setting"):
        execute_benchmark(
            load_execution(path.parent / "cases.yml", execution), "run", tmp_path / "other", runner=runner
        )


def test_two_cases_produce_distinct_results_and_resume(tmp_path):
    import yaml
    from metric_benchmark.io import input_digest
    from metric_benchmark.validation import validate_experiment_results

    path, definition = prepared_benchmark(tmp_path / "inputs")
    cases = yaml.safe_load((path.parent / "cases.yml").read_text())
    first = cases[0]
    agent_path = path.parent / "second-agent.yml"
    agents = yaml.safe_load((path.parent / first["agent"]["path"]).read_text())
    agents["baseline"]["agent_bundle_id"] = "second-baseline"
    agents["baseline"]["harbor"] = {"name": "nop"}
    agents["mutants"] = [{**agents["mutants"][0], "agent_bundle_id": "second-mutant", "harbor": {"name": "oracle"}}]
    agent_path.write_text(yaml.safe_dump(agents))
    cases.append(
        {**first, "case_id": "second-case", "agent": {"path": agent_path.name, "sha256": input_digest(agent_path)}}
    )
    write_definition(path, "cases.yml", cases)
    loaded = load_execution(path.parent / "cases.yml", path.parent / "execution.yml")
    output = tmp_path / "out"
    calls = []

    def runner(config):
        calls.append((config.jobs_dir.relative_to(output).parts[1], config.agents[0].name))
        fake_harbor(config)

    manifest = execute_benchmark(loaded, "run", output, runner=runner)
    assert calls == [
        ("case-0000", "oracle"),
        ("case-0000", "nop"),
        ("case-0000", "nop"),
        ("case-0001", "nop"),
        ("case-0001", "oracle"),
    ]
    assert manifest["cases"] == {
        first["case_id"]: "cases/case-0000/execution-results/results.json",
        "second-case": "cases/case-0001/execution-results/results.json",
    }
    for ordinal, prepared in enumerate(loaded.inputs.cases.values()):
        raw = read_json(case_root(output, ordinal) / "results.json")
        assert isinstance(raw, dict)
        rows = raw["execution_results"]
        assert {(row["agent_bundle_id"], row["evaluation"]["task"]["task_id"]) for row in rows} == {
            (agent.agent_bundle_id, task.task_id)
            for agent in prepared.case.agents()
            for task in prepared.case.task_inventory.tasks
        }
        assert [row["metrics"]["reward"]["value"] for row in rows] == (
            [1.0] * 3 + [0.0] * 6 if ordinal == 0 else [0.0] * 3 + [1.0] * 3
        )
    validate_experiment_results(loaded.inputs, output)
    before = {p.relative_to(output): p.read_bytes() for p in output.rglob("*") if p.is_file()}
    assert execute_benchmark(loaded, "run", output, runner=lambda _: pytest.fail("must not replay")) == manifest
    assert {p.relative_to(output): p.read_bytes() for p in output.rglob("*") if p.is_file()} == before


def test_failure_between_agents_reuses_completed_job(tmp_path):
    path, _ = prepared_benchmark(tmp_path / "inputs")
    loaded = load_execution(path.parent / "cases.yml", path.parent / "execution.yml")
    output = tmp_path / "out"

    def failing(config):
        if config.agents[0].name == "nop":
            raise ValueError("worker unavailable")
        fake_harbor(config)

    with pytest.raises(ValueError, match="worker unavailable"):
        execute_benchmark(loaded, "run", output, runner=failing)
    calls = []

    def resume(config):
        calls.append(config.agents[0].name)
        fake_harbor(config)

    execute_benchmark(loaded, "run", output, runner=resume)
    assert calls == ["nop", "nop"]


def test_sealed_jobs_are_revalidated_after_validation_failure(tmp_path):
    path, _ = prepared_benchmark(tmp_path / "inputs")
    loaded = load_execution(path.parent / "cases.yml", path.parent / "execution.yml")
    output = tmp_path / "out"

    def invalid_harbor(config):
        fake_harbor(config)
        # Collection accepts this trial, but full validation must reject it after sealing.
        trial_path = next((config.jobs_dir / config.job_name).glob("*/result.json"))
        trial = read_json(trial_path)
        assert isinstance(trial, dict)
        trial["task_checksum"] = "0" * 64
        trial_path.write_bytes(json_bytes(trial))

    with pytest.raises(ValueError, match="native task identity or checksum differs from prepared input"):
        execute_benchmark(loaded, "run", output, runner=invalid_harbor)
    root = case_root(output, 0)
    assert len(list(root.glob("agents/*/receipt.json"))) == 3
    assert not (root / "results.json").exists()
    assert not (output / "execution.json").exists()
    before = {p.relative_to(output): p.read_bytes() for p in output.rglob("*") if p.is_file()}

    with pytest.raises(ValueError, match="native task identity or checksum differs from prepared input"):
        execute_benchmark(loaded, "run", output, runner=lambda _: pytest.fail("sealed jobs must not rerun"))
    assert {p.relative_to(output): p.read_bytes() for p in output.rglob("*") if p.is_file()} == before


def test_partial_native_job_is_not_rerun(tmp_path):
    path, _ = prepared_benchmark(tmp_path / "inputs")
    loaded = load_execution(path.parent / "cases.yml", path.parent / "execution.yml")
    output = tmp_path / "out"

    def partial(config):
        folder = config.jobs_dir / config.job_name
        folder.mkdir(parents=True)
        write_json(folder / "result.json", {"finished_at": None})

    with pytest.raises(ValueError, match="not finished"):
        execute_benchmark(loaded, "run", output, runner=partial)

    def forbidden(config):
        raise AssertionError("must not replay")

    with pytest.raises(ValueError, match="not finished"):
        execute_benchmark(loaded, "run", output, runner=forbidden)


def test_native_harbor_cli_smoke(tmp_path):
    """Opt-in: nine Docker trials, no model calls or remote benchmark service."""
    import os
    import subprocess
    import sys

    from metric_benchmark.config import input_digest
    from test_metric_benchmark_config import LAB

    if os.environ.get("METRIC_BENCHMARK_DOCKER_TEST") != "1":
        pytest.skip("set METRIC_BENCHMARK_DOCKER_TEST=1 for local Docker smoke")
    path, definition = prepared_benchmark(tmp_path / "inputs")
    case_data = case_definition(path)
    for task_id, source in case_data["task_sources"].items():
        task = path.parent / source["path"]
        (task / "environment").mkdir(exist_ok=True)
        (task / "environment/Dockerfile").write_text("FROM python:3.12-slim\nWORKDIR /app\n")
        (task / "solution").mkdir()
        (task / "solution/solve.sh").write_text("#!/bin/bash\nprintf ready > /app/answer\n")
        (task / "tests").mkdir(exist_ok=True)
        (task / "tests/test.sh").write_text(
            "#!/bin/bash\nmkdir -p /logs/verifier\n"
            "if test -f /app/answer; then echo 1; else echo 0; fi > /logs/verifier/reward.txt\n"
        )
        (task / "task.toml").write_text('version = "1.0"\n[agent]\ntimeout_sec = 30\n[verifier]\ntimeout_sec = 30\n')
        source["sha256"] = input_digest(task)
    write_case(path, case_data)
    output = tmp_path / "native-run"
    subprocess.run(
        [
            sys.executable,
            str(LAB / "run_evals.py"),
            "--cases",
            str(path.parent / "cases.yml"),
            "--execution",
            str(path.parent / "execution.yml"),
            "--run-id",
            "docker-smoke",
            "--output",
            str(output),
        ],
        check=True,
        timeout=300,
    )
    loaded = load_execution(path.parent / "cases.yml", path.parent / "execution.yml")
    before = (case_root(output, 0) / "results.json").read_bytes()

    def forbidden(config):
        raise AssertionError("native jobs must be reused")

    execute_benchmark(loaded, "docker-smoke", output, runner=forbidden)
    assert (case_root(output, 0) / "results.json").read_bytes() == before
    raw = read_json(case_root(output, 0) / "results.json")
    assert isinstance(raw, dict)
    assert [r["metrics"]["reward"]["value"] for r in raw["execution_results"]] == [1.0] * 3 + [0.0] * 6
    import shutil

    relocated_inputs = tmp_path / "relocated-inputs"
    relocated_output = tmp_path / "relocated-output"
    shutil.move(path.parent, relocated_inputs)
    shutil.move(output, relocated_output)
    execute_benchmark(
        load_execution(relocated_inputs / "cases.yml", relocated_inputs / "execution.yml"),
        "docker-smoke",
        relocated_output,
        runner=forbidden,
    )
    assert (case_root(relocated_output, 0) / "results.json").read_bytes() == before


@pytest.mark.parametrize("unsigned", [False, True])
@pytest.mark.parametrize("move_inputs,move_output", [(False, False), (True, False), (False, True), (True, True)])
def test_move_completed_jobs_and_prepared_bundles_without_reexecution(tmp_path, move_inputs, move_output, unsigned):
    import shutil

    from metric_benchmark.config import input_digest

    original = tmp_path / "producer"
    path, definition = prepared_benchmark(original / "inputs")
    bundle = path.parent / "bundle.txt"
    bundle.write_text("prepared dependency")
    case_data = case_definition(path)
    for agent in [case_data["baseline"], *case_data["mutants"]]:
        agent["inputs"] = {"bundle": {"path": bundle.name, "sha256": input_digest(bundle)}}
        agent["harbor"]["kwargs"] = {"bundle": "{input:bundle}"}
    write_case(path, case_data)
    if unsigned:
        from test_metric_benchmark_signing import remove_pins

        remove_pins(path.parent)
    loaded = load_execution(path.parent / "cases.yml", path.parent / "execution.yml", allow_unsigned=unsigned)
    output = original / "out"
    execute_benchmark(loaded, "run", output, runner=fake_harbor)
    before = {p.relative_to(output): p.read_bytes() for p in output.rglob("*") if p.is_file()}
    moved = tmp_path / "consumer"
    moved.mkdir()
    inputs = path.parent
    if move_inputs:
        inputs = Path(shutil.move(inputs, moved / "inputs"))
    if move_output:
        output = Path(shutil.move(output, moved / "out"))

    def forbidden(config):
        raise AssertionError("relocation must reuse completed native jobs")

    execute_benchmark(
        load_execution(inputs / "cases.yml", inputs / "execution.yml", allow_unsigned=unsigned),
        "run",
        output,
        runner=forbidden,
    )
    assert {p.relative_to(output): p.read_bytes() for p in output.rglob("*") if p.is_file()} == before
    evidence = next(output.glob("cases/*/execution-results/agents/agent-0000/run-0001/*/result.json"))
    evidence.write_text("{}")
    with pytest.raises(ValueError, match="case rho-agent, agent baseline: completed Harbor job changed"):
        execute_benchmark(
            load_execution(inputs / "cases.yml", inputs / "execution.yml", allow_unsigned=unsigned),
            "run",
            output,
            runner=forbidden,
        )


def test_duplicate_task_sources_rejected_before_execution(tmp_path):

    path, definition = prepared_benchmark(tmp_path / "inputs")
    case_data = case_definition(path)
    sources = case_data["task_sources"]
    sources["read-config"] = sources["inspect-files"]
    write_case(path, case_data)
    with pytest.raises(ValueError, match="distinct paths"):
        execute_benchmark(
            load_execution(path.parent / "cases.yml", path.parent / "execution.yml"),
            "run",
            tmp_path / "out",
            runner=lambda _: pytest.fail("must not execute"),
        )


def test_logical_request_and_exact_nested_task_bindings(tmp_path):
    import shutil

    path, definition = prepared_benchmark(tmp_path / "inputs")
    case_data = case_definition(path)
    sources = case_data["task_sources"]
    # One source suffix is another's suffix; collection must use the exact saved binding.
    for task_id, relative in [("inspect-files", "tasks/a"), ("read-config", "x/tasks/a")]:
        destination = path.parent / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(path.parent / sources[task_id]["path"], destination)
        sources[task_id]["path"] = relative
    write_case(path, case_data)
    loaded = load_execution(path.parent / "cases.yml", path.parent / "execution.yml")
    output = tmp_path / "out"

    def runner(config):
        directory = config.jobs_dir / config.job_name
        directory.mkdir(parents=True)
        write_json(directory / "result.json", {"finished_at": "2026-01-01T00:00:00"})
        for i, task in enumerate(config.tasks):
            native = directory / f"trial-{i}"
            native.mkdir()
            write_json(native / "result.json", native_trial(task.path, native, config.agents[0], float(i)))

    execute_benchmark(loaded, "run", output, runner=runner)
    parent = case_root(output, 0) / "agents/agent-0000"
    request = read_json(parent / "request.json")
    assert request == {
        "execution_sha256": execution_identity(loaded),
        "case_id": "rho-agent",
        "agent_bundle_id": "baseline",
        "execution": loaded.settings.model_dump(mode="json"),
    }
    assert str(tmp_path) not in (parent / "request.json").read_text()
    assert str(path.parent) in (parent / "native-request.json").read_text()
    raw = read_json(case_root(output, 0) / "results.json")
    assert isinstance(raw, dict)
    assert [
        (row["evaluation"]["task"]["task_id"], row["metrics"]["reward"]["value"])
        for row in raw["execution_results"][:3]
    ] == [("inspect-files", 0.0), ("read-config", 1.0), ("search-workspace", 2.0)]
    (parent / "native-request.json").write_text("{}")
    with pytest.raises(ValueError):
        execute_benchmark(loaded, "run", output, runner=lambda _: pytest.fail("must not execute"))


@pytest.mark.parametrize(
    "changed",
    [
        "agents/rho-agent/agent.yml",
        "tasks/workspace/tasks.yml",
        "tasks/workspace/inspect-files/instruction.md",
        "bundle.txt",
    ],
)
def test_unsigned_input_changes_refuse_completed_job_reuse(tmp_path, changed):
    from test_metric_benchmark_signing import remove_pins

    path, _ = prepared_benchmark(tmp_path / "inputs")
    bundle = path.parent / "bundle.txt"
    bundle.write_text("original agent dependency")
    case = case_definition(path)
    case["baseline"]["inputs"] = {"bundle": {"path": bundle.name}}
    case["baseline"]["harbor"]["kwargs"] = {"bundle": "{input:bundle}"}
    write_case(path, case)
    remove_pins(path.parent)
    output = tmp_path / "out"
    execute_benchmark(
        load_execution(path.parent / "cases.yml", path.parent / "execution.yml", allow_unsigned=True),
        "run",
        output,
        runner=fake_harbor,
    )
    if changed.endswith(".yml"):
        import yaml

        target = path.parent / changed
        data = yaml.safe_load(target.read_text())
        if "baseline" in data:
            data["baseline"]["revision"] = "changed"
        else:
            data["tasks"][0]["revision"] += 1
        target.write_text(yaml.safe_dump(data))
    else:
        with (path.parent / changed).open("a") as stream:
            stream.write("\n")
    with pytest.raises(ValueError, match="changed; use a new output directory"):
        execute_benchmark(
            load_execution(path.parent / "cases.yml", path.parent / "execution.yml", allow_unsigned=True),
            "run",
            output,
            runner=lambda _: pytest.fail("changed inputs must not resume old work"),
        )


def test_analysis_changes_reuse_execution_and_preserve_all_rewards(tmp_path):
    import yaml
    from metric_benchmark.config import load_benchmark
    from metric_benchmark.signing import sign_benchmark

    path, _ = prepared_benchmark(tmp_path / "inputs")
    output = tmp_path / "out"

    def runner(config):
        fake_harbor(config)
        for result in (config.jobs_dir / config.job_name).glob("*/result.json"):
            data = read_json(result)
            assert isinstance(data, dict)
            data["verifier_result"]["rewards"]["cost"] = 7.0
            result.write_text(json.dumps(data))

    loaded = load_benchmark(path)
    first = execute_benchmark(loaded.execution, "run", output, runner=runner)
    before = {p.relative_to(output): p.read_bytes() for p in output.rglob("*") if p.is_file()}
    analysis = yaml.safe_load((path.parent / "analysis.yml").read_text())
    analysis["scoring"] = {"metric": "cost", "direction": "lower_is_better"}
    analysis["coverage"]["system_id"] = "another-system"
    write_definition(path, "analysis.yml", analysis)
    (path.parent / "agents/rho-agent/description.json").write_text('{"new": "hypothesis"}')
    subsets = path.parent / "tasks/workspace/subsets.json"
    data = read_json(subsets)
    assert isinstance(data, dict)
    data["eval_subsets"] = data["eval_subsets"][:1]
    subsets.write_text(json.dumps(data))
    definition = yaml.safe_load(path.read_text())
    definition["revision"] += 1
    path.write_text(yaml.safe_dump(definition))
    sign_benchmark(path, resign=True)
    changed = load_benchmark(path)
    assert execute_benchmark(changed.execution, "run", output, runner=lambda _: pytest.fail("must reuse")) == first
    assert {p.relative_to(output): p.read_bytes() for p in output.rglob("*") if p.is_file()} == before
    raw = read_json(case_root(output, 0) / "results.json")
    assert isinstance(raw, dict)
    assert all(set(row["metrics"]) == {"reward", "cost"} for row in raw["execution_results"])
    assert changed.analysis.settings.scoring.metric == "cost"


@pytest.mark.parametrize("changed", [None, "bundle.txt", "tasks/workspace/inspect-files/instruction.md"])
def test_signing_unsigned_execution_preserves_resume_and_validation(tmp_path, changed):
    from metric_benchmark.io import file_manifest
    from metric_benchmark.signing import sign_benchmark
    from metric_benchmark.validation import validate_experiment_results
    from test_metric_benchmark_signing import remove_pins

    path, _ = prepared_benchmark(tmp_path / "inputs")
    bundle = path.parent / "bundle.txt"
    bundle.write_text("prepared agent dependency")
    case = case_definition(path)
    case["baseline"]["inputs"] = {"bundle": {"path": bundle.name}}
    case["baseline"]["harbor"]["kwargs"] = {"bundle": "{input:bundle}"}
    write_case(path, case)
    remove_pins(path.parent)
    unsigned = load_execution(path.parent / "cases.yml", path.parent / "execution.yml", allow_unsigned=True)
    output = tmp_path / "out"
    first = execute_benchmark(unsigned, "run", output, runner=fake_harbor)
    report = validate_experiment_results(unsigned.inputs, output)
    before = file_manifest(output)
    assert unsigned.inputs.case("rho-agent").case.baseline.inputs["bundle"].sha256 is None
    if changed:
        with (path.parent / changed).open("a") as stream:
            stream.write("\nchanged contents\n")
    sign_benchmark(path)
    signed = load_execution(path.parent / "cases.yml", path.parent / "execution.yml")
    assert signed.inputs.case("rho-agent").case.baseline.inputs["bundle"].sha256 is not None

    def forbidden(_):
        pytest.fail("saved jobs must not execute again")

    if changed:
        assert signed.inputs.identity != first["cases_sha256"]
        with pytest.raises(ValueError, match="changed; use a new output directory"):
            execute_benchmark(signed, "run", output, runner=forbidden)
        with pytest.raises(ValueError, match="execution case definitions differ"):
            validate_experiment_results(signed.inputs, output)
    else:
        assert signed.inputs.identity == first["cases_sha256"]
        assert execute_benchmark(signed, "run", output, runner=forbidden) == first
        assert validate_experiment_results(signed.inputs, output) == report
    assert file_manifest(output) == before


def test_baseline_only_preparation_execution_and_analysis_boundaries(tmp_path: Path) -> None:
    from harbor.models.job.config import JobConfig
    from metric_benchmark.pipeline import run_experiment
    from metric_benchmark.preparation import download_harbor_tasks
    from metric_benchmark.scoring import load_score_inputs
    from metric_benchmark.validation import validate_experiment_results

    path, _ = prepared_benchmark(tmp_path / "inputs")
    case = case_definition(path)
    case["mutants"] = []
    write_case(path, case)
    prepared = tmp_path / "prepared"
    download_harbor_tasks(path, prepared, benchmark=True)
    path = prepared / path.name
    loaded = load_execution(path.parent / "cases.yml", path.parent / "execution.yml")
    output = tmp_path / "out"
    calls = []

    def runner(config: JobConfig) -> None:
        calls.append(config.agents[0].name)
        fake_harbor(config)

    first = execute_benchmark(loaded, "baseline", output, runner=runner)
    assert calls == ["oracle"]
    assert execute_benchmark(loaded, "baseline", output, runner=runner) == first
    assert calls == ["oracle"]
    raw = read_json(case_root(output, 0) / "results.json")
    assert isinstance(raw, dict)
    assert len(raw["execution_results"]) == 3
    assert {row["agent_bundle_id"] for row in raw["execution_results"]} == {case["baseline"]["agent_bundle_id"]}
    assert (case_root(output, 0) / "agents/agent-0000/receipt.json").is_file()
    validate_experiment_results(loaded.inputs, output)
    with pytest.raises(ValueError, match="experiments require at least one mutant; use run_evals.py"):
        run_experiment(path, "baseline", tmp_path / "experiment", runner=runner)
    assert calls == ["oracle"]
    assert not (tmp_path / "experiment").exists()
    with pytest.raises(ValueError, match="analysis requires at least one mutant"):
        load_score_inputs(
            path.parent / "cases.yml", path.parent / "analysis.yml", case["case_id"], tmp_path / "absent-results"
        )


@pytest.mark.parametrize(
    "change, message",
    [
        ("missing", "results do not account for the complete agent x task x repetition matrix"),
        ("out-of-range", "unexpected agent or task in results"),
        ("duplicate", "ambiguous evaluations for agent/task repetition"),
        ("reused-evidence", "native trial evidence reused by multiple observations"),
    ],
)
def test_repetition_matrix_requires_distinct_complete_evidence(tmp_path: Path, change: str, message: str) -> None:
    import yaml
    from harbor.models.trial.result import TrialResult
    from metric_benchmark.models import RawResults
    from metric_benchmark.validation import validate_results

    path, _ = prepared_benchmark(tmp_path / "inputs")
    cases = yaml.safe_load((path.parent / "cases.yml").read_text())
    cases[0]["repetitions"] = 2
    write_definition(path, "cases.yml", cases)
    loaded = load_execution(path.parent / "cases.yml", path.parent / "execution.yml")
    output = tmp_path / "out"
    execute_benchmark(loaded, "run", output, runner=fake_harbor)
    root = case_root(output, 0)
    raw = RawResults.model_validate(read_json(root / "results.json"))
    if change == "missing":
        raw.execution_results.pop()
    elif change == "out-of-range":
        raw.execution_results[0].evaluation.repetition = 3
    elif change == "duplicate":
        extra = raw.execution_results[0].model_copy(deep=True)
        original = TrialResult.model_validate(read_json(root / extra.native_results_path / "result.json"))
        extra.evaluation.evaluation_id += "/duplicate"
        extra.native_results_path += "-duplicate"
        directory = root / extra.native_results_path
        directory.mkdir()
        write_json(
            directory / "result.json",
            native_trial(original.config.task.path, directory, original.config.agent, 1.0),
        )
        raw.execution_results.append(extra)
    else:
        raw.execution_results[1].native_results_path = raw.execution_results[0].native_results_path
    with pytest.raises(ValueError, match=message):
        validate_results(raw, loaded.inputs.case("rho-agent").case, root, loaded.inputs.root)


def test_execution_skips_unused_case_manifest_for_fresh_and_saved_jobs(tmp_path, monkeypatch):
    path, _ = prepared_benchmark(tmp_path / "inputs")
    loaded = load_execution(path.parent / "cases.yml", path.parent / "execution.yml")
    output = tmp_path / "out"

    def forbidden(_):
        raise AssertionError("execution must not build an unused validation report")

    monkeypatch.setattr("metric_benchmark.validation.file_manifest", forbidden)
    execute_benchmark(loaded, "run", output, runner=fake_harbor)
    assert (output / "execution.json").is_file()
    execute_benchmark(
        loaded, "run", output, runner=lambda _: pytest.fail("existing job directories must not invoke the runner")
    )

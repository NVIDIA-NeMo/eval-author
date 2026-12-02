# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

import copy
import io
import tarfile
from pathlib import Path

import pytest
from metric_benchmark.models import Evaluation, Execution, RawResults, Score, Task
from metric_benchmark.scaled_import import AgentBinding, TaskBinding, archive_files, verify_observation


def observation():
    digest = "sha256:" + "a" * 64
    task = TaskBinding(
        task_id="task_remote",
        revision=1,
        image_digest=digest,
        pack_sha256=digest,
        pack_path="pack.tar.gz",
        source_sha256=digest,
        profile_id="cfg_member",
        profile_sha256=digest,
    )
    agent = AgentBinding(
        bundle_id="ab_agent",
        run_id="bmr_run",
        fingerprint=digest,
        image_digest="repo@" + digest,
        source_lock_digest=digest,
        context_sha256=digest,
        context_path="context.tar.gz",
    )
    row = Execution(
        agent_run_id="bmr_run",
        agent_bundle_id="local-agent",
        evaluation=Evaluation(
            evaluation_id="ev_test/repetition-000001", execution=2, task=Task(task_id="local-task", revision=1)
        ),
        status="succeeded",
        metrics={"reward": Score(value=0.0)},
        native_results_path="trial",
        native_results_format="directory",
        identity_scheme="scaled-evals-atom-v1",
        identity_proof_path="proof.json",
    )
    metadata = {
        "id": "ev_test",
        "benchmark_run_id": "bmr_run",
        "task_id": "task_remote",
        "task_revision": 1,
        "current_execution": 2,
        "framework_profile_id": "cfg_member",
        "status": "succeeded",
    }
    provenance = {
        "schema_version": "scaled-evals-run-provenance-v2",
        "evaluation_id": "ev_test",
        "status": "succeeded",
        "task": {"id": "task_remote", "revision": 1, "image_digest": digest, "tarball_sha256": "a" * 64},
        "config": {
            "framework_version": "0.25.0",
            "framework_profile_id": "cfg_member",
            "config_hashes": {"framework_config": digest},
            "agent_bundle": {
                "bundle_id": "ab_agent",
                "image_digest": "repo@" + digest,
                "fingerprint": digest,
                "source_lock_digest": digest,
            },
        },
        "runtime": {"handle": "ev_test-x2"},
    }
    return row, task, agent, metadata, provenance


def test_exact_attempt_and_per_member_profile_are_verified():
    verify_observation(*observation())


@pytest.mark.parametrize(
    "section,field,value",
    [
        ("runtime", "handle", "ev_test-x1"),
        ("task", "id", "task_other"),
        ("task", "revision", 2),
        ("task", "tarball_sha256", "b" * 64),
        ("config", "framework_profile_id", "cfg_default"),
        ("config", "framework_version", "0.24.0"),
    ],
)
def test_rejects_wrong_source_profile_framework_and_stale_attempt(section, field, value):
    row, task, agent, metadata, provenance = observation()
    provenance[section][field] = value
    with pytest.raises(ValueError):
        verify_observation(row, task, agent, metadata, provenance)


def test_remote_backend_cannot_be_relabelled_local_or_helix():
    row, *_ = observation()
    payload = {
        "backend": "scaled_evals",
        "run_id": "run",
        "task_inventory": [row.evaluation.task.model_dump()],
        "execution_results": [row.model_dump()],
    }
    RawResults.model_validate(payload)
    for backend in ["local", "helix"]:
        changed = copy.deepcopy(payload)
        changed["backend"] = backend
        with pytest.raises(ValueError):
            RawResults.model_validate(changed)


@pytest.mark.parametrize("name,kind", [("../escape", "file"), ("/absolute", "file"), ("safe", "symlink")])
def test_archive_rejects_traversal_and_links(tmp_path: Path, name: str, kind: str):
    path = tmp_path / "archive.tar.gz"
    with tarfile.open(path, "w:gz") as archive:
        member = tarfile.TarInfo(name)
        if kind == "symlink":
            member.type = tarfile.SYMTYPE
            member.linkname = "/outside"
        else:
            member.size = 1
        archive.addfile(member, io.BytesIO(b"x") if kind == "file" else None)
    with pytest.raises(ValueError):
        archive_files(path)


def test_missing_success_evidence_is_unavailable_even_with_a_reward():
    from metric_benchmark.scaled_import import missing_success_evidence

    assert "agent/source-identity.json" in missing_success_evidence(True, {"result.json": "digest"})
    assert missing_success_evidence(False, {"result.json": "digest"}) == []
    assert (
        missing_success_evidence(
            True,
            dict.fromkeys(
                [
                    "agent/source-identity.json",
                    "agent/bundle-identity.json",
                    "agent/model-context.json",
                    "agent/trajectory.json",
                ],
                "digest",
            ),
        )
        == []
    )


@pytest.mark.parametrize("repetitions", [1, 5])
@pytest.mark.parametrize("prior_round", [False, True])
def test_standalone_repair_requires_distinct_group_and_submission_receipts(
    tmp_path, repetitions, prior_round, monkeypatch
):
    from metric_benchmark.config import PinnedInput
    from metric_benchmark.io import digest_file, write_json
    from metric_benchmark.scaled_import import Bindings, Proof, RepairEvidence
    from metric_benchmark.scaled_repair import verify_repair_selection

    record_root = tmp_path
    source_root = tmp_path / "previous" if prior_round else tmp_path
    source_root.mkdir(exist_ok=True)
    source_name = "results.json" if prior_round else "source.json"
    source_pin = "previous/results.json" if prior_round else "source.json"
    validations = []

    def validate_parent(raw, case, root, input_root):
        assert root == source_root and input_root == record_root
        assert raw.execution_results[0].identity_scheme == "scaled-evals-atom-repair-v1"
        validations.append(raw)

    if prior_round:
        monkeypatch.setattr("metric_benchmark.validation.validate_results", validate_parent)
    context = {"case": object(), "input_root": record_root} if prior_round else {}
    row, task, agent, metadata, _ = observation()
    if prior_round:
        row.identity_scheme = "scaled-evals-atom-repair-v1"
    row.metrics = {"reward": Score(value=None, missing_score_reason="missing")}
    row.status = "missing"
    proof = Proof(
        binding_path="bindings.json",
        metadata_path="metadata.json",
        metadata_sha256="sha256:" + "a" * 64,
        native_files={},
    )
    write_json(
        source_root / "metadata.json",
        {**metadata, "credentials": {}, "network_policy": None, "network_policy_config": None, "parallelism": 1},
    )
    proof.metadata_sha256 = digest_file(source_root / "metadata.json")
    write_json(source_root / "proof.json", proof)
    write_json(
        source_root / source_name,
        RawResults(backend="scaled_evals", run_id="old", task_inventory=[row.evaluation.task], execution_results=[row]),
    )
    agent.original_run_id = agent.run_id
    agent.run_id = "derived-run"
    bindings = Bindings(
        case_id="case",
        repetitions=repetitions,
        benchmark_id="b",
        benchmark_revision=1,
        tasks={"local-task": task},
        agents={"local-agent": agent},
        repair_source=PinnedInput(path=source_pin, sha256=digest_file(source_root / source_name)),
        repair_source_root="previous" if prior_round else None,
    )
    row.agent_run_id = agent.run_id
    row.identity_scheme = "scaled-evals-atom-repair-v1"
    row.identity_proof_path = "derived-proof.json"
    source_reads: list[Path] = []

    def record_digest(path: Path) -> str:
        if path == source_root / source_name:
            source_reads.append(path)
        return digest_file(path)

    monkeypatch.setattr("metric_benchmark.io.digest_file", record_digest)
    cache = {}
    for _ in range(2):
        assert verify_repair_selection(row, proof, bindings, tmp_path, metadata, cache, **context) == "bmr_run"
    assert len(source_reads) == 1
    assert verify_repair_selection(row, proof, bindings, tmp_path, metadata, {}, **context) == "bmr_run"
    assert len(source_reads) == 2
    assert bindings.repair_source is not None
    expected_pin = bindings.repair_source.sha256
    bindings.repair_source.sha256 = "sha256:" + "0" * 64
    with pytest.raises(ValueError, match="input digest differs"):
        verify_repair_selection(row, proof, bindings, tmp_path, metadata, cache, **context)
    bindings.repair_source.sha256 = expected_pin
    bindings.repair_source.kind = "directory"
    with pytest.raises(ValueError, match="wrong input kind"):
        verify_repair_selection(row, proof, bindings, tmp_path, metadata, cache, **context)
    bindings.repair_source.kind = "file"
    source_bytes = (source_root / source_name).read_bytes()
    (source_root / source_name).write_bytes(source_bytes + b"\n")
    with pytest.raises(ValueError, match="input digest differs"):
        verify_repair_selection(row, proof, bindings, tmp_path, metadata, {}, **context)
    (source_root / source_name).write_bytes(source_bytes)
    if prior_round:
        (tmp_path / "other").mkdir()
        bindings.repair_source_root = "other"
        with pytest.raises(ValueError, match="snapshot results.json"):
            verify_repair_selection(row, proof, bindings, tmp_path, metadata, cache, **context)
        bindings.repair_source_root = "previous"
    request = {
        "task_id": task.task_id,
        "task_revision": 1,
        "framework_profile_id": task.profile_id,
        "framework": "harbor",
        "framework_version": "0.25.0",
        "runtime": "sandbox_k8s",
        "n_attempts": repetitions,
        "agent_bundle_id": agent.bundle_id,
        "name": "repair",
        "credentials": {},
        "network_policy": None,
        "network_policy_config": None,
        "parallelism": 1,
    }
    new = {**request, "id": "ev_new", "benchmark_run_id": None}
    write_json(tmp_path / "request.json", {"evaluation_id": "ev_test/repetition-000001", "request": request})
    write_json(tmp_path / "created.json", new)
    proof.repair = RepairEvidence(
        original_evaluation_id="ev_test/repetition-000001",
        request=PinnedInput(path="request.json", sha256=digest_file(tmp_path / "request.json")),
        creation=PinnedInput(path="created.json", sha256=digest_file(tmp_path / "created.json")),
    )
    row.evaluation.evaluation_id = "ev_new/repetition-000001"
    assert verify_repair_selection(row, proof, bindings, tmp_path, new, {}, **context) is None
    with pytest.raises(ValueError, match="pinned execution"):
        verify_repair_selection(row, proof, bindings, tmp_path, {**new, "framework_version": "0.24.0"}, {}, **context)
    with pytest.raises(ValueError, match="original credentials"):
        verify_repair_selection(
            row, proof, bindings, tmp_path, {**new, "credentials": {"openai": "different"}}, {}, **context
        )
    from metric_benchmark.io import read_object

    original = read_object(source_root / source_name)
    original["execution_results"][0]["metrics"]["reward"] = {"value": 0.0}
    (source_root / source_name).unlink()
    write_json(source_root / source_name, original)
    bindings.repair_source.sha256 = digest_file(source_root / source_name)
    with pytest.raises(ValueError, match="available original"):
        verify_repair_selection(row, proof, bindings, tmp_path, new, {}, **context)

    if prior_round:
        assert validations

        def reject_parent(*args, **kwargs):
            raise ValueError("invalid previous-round evidence")

        monkeypatch.setattr("metric_benchmark.validation.validate_results", reject_parent)
        with pytest.raises(ValueError, match="invalid previous-round evidence"):
            verify_repair_selection(row, proof, bindings, tmp_path, new, {}, **context)
        with pytest.raises(ValueError, match="requires the pinned case"):
            verify_repair_selection(row, proof, bindings, tmp_path, new, {})
        bindings.repair_source_root = "."
        with pytest.raises(ValueError, match="relative to the record root"):
            verify_repair_selection(row, proof, bindings, tmp_path, new, {}, **context)


def test_native_extraction_requires_unique_trial_and_provenance(tmp_path):
    from metric_benchmark.scaled_import import extract_native_trial
    from test_metric_benchmark_validation import result_example

    _, _, raw, root, _ = result_example(tmp_path / "fixture")
    result = (root / raw.execution_results[0].native_results_path / "result.json").read_bytes()
    files = {"job/trial/result.json": result, "job/trial/agent/trace.json": b"{}"}
    assert extract_native_trial(files, tmp_path / "output") is None
    files["artifacts/scaled-evals-provenance.json"] = b"{}"
    extracted = extract_native_trial(files, tmp_path / "output")
    assert extracted is not None
    trial, native = extracted
    assert native.name == trial.trial_name
    assert (native / "result.json").read_bytes() == result
    assert (native / "agent/trace.json").read_bytes() == b"{}"
    files["another/trial/result.json"] = result
    with pytest.raises(ValueError, match="ambiguous"):
        extract_native_trial(files, tmp_path / "ambiguous")


def test_extracts_five_distinct_samples_and_marks_absent_tail(tmp_path):
    import json

    from metric_benchmark.scaled_import import extract_native_trial
    from test_metric_benchmark_validation import result_example

    _, _, raw, root, _ = result_example(tmp_path / "fixture")
    original = json.loads((root / raw.execution_results[0].native_results_path / "result.json").read_text())
    files = {"artifacts/scaled-evals-provenance.json": b"{}"}
    for index in range(1, 6):
        native = {**original, "trial_name": f"sample-{index}", "verifier_result": {"rewards": {"reward": index / 5}}}
        files[f"job/sample-{index}/result.json"] = json.dumps(native).encode()
    for index in range(1, 6):
        extracted = extract_native_trial(files, tmp_path / "output", repetition=index, repetitions=5)
        assert extracted is not None
        trial, directory = extracted
        assert trial.trial_name == directory.name == f"sample-{index}"
        assert trial.verifier_result is not None
        assert trial.verifier_result.rewards is not None
        assert trial.verifier_result.rewards["reward"] == index / 5
    del files["job/sample-5/result.json"]
    assert extract_native_trial(files, tmp_path / "missing", repetition=5, repetitions=5) is None
    with pytest.raises(ValueError, match="more native trials"):
        extract_native_trial(files, tmp_path / "excess", repetitions=1)


def test_repeated_evaluation_checks_budget_and_uses_each_native_outcome(tmp_path):
    from harbor.models.trial.result import TrialResult
    from metric_benchmark.io import read_object
    from metric_benchmark.scaled_import import scaled_measurements
    from test_metric_benchmark_validation import result_example

    row, task, agent, metadata, provenance = observation()
    row.evaluation.repetition = 3
    row.evaluation.evaluation_id = "ev_test/repetition-000003"
    metadata["n_attempts"] = 5
    provenance["execution_inputs"] = {"evaluation": {"n_attempts": 5}}
    verify_observation(row, task, agent, metadata, provenance)
    provenance["execution_inputs"]["evaluation"]["n_attempts"] = 1
    with pytest.raises(ValueError, match="framework/profile"):
        verify_observation(row, task, agent, metadata, provenance)
    _, _, raw, root, _ = result_example(tmp_path / "fixture")
    trial = TrialResult.model_validate(read_object(root / raw.execution_results[0].native_results_path / "result.json"))
    status, metrics = scaled_measurements(trial, {"status": "failed", "n_attempts": 5})
    assert status == "succeeded" and metrics["reward"].value == 1
    with pytest.raises(ValueError, match="not terminal"):
        scaled_measurements(trial, {"status": "running", "n_attempts": 5})


def test_standalone_preflight_does_not_claim_benchmark_membership():
    row, task, agent, metadata, provenance = observation()
    agent.run_id = row.agent_run_id = metadata["id"]
    metadata["benchmark_run_id"] = None
    verify_observation(row, task, agent, metadata, provenance)
    metadata["benchmark_run_id"] = "unrelated-run"
    with pytest.raises(ValueError, match="identity differs"):
        verify_observation(row, task, agent, metadata, provenance)


def test_missing_publication_digest_requires_explicit_unavailable_binding():
    row, task, agent, metadata, provenance = observation()
    del provenance["task"]["tarball_sha256"]
    with pytest.raises(ValueError, match="publication differs"):
        verify_observation(row, task, agent, metadata, provenance)
    task.provenance_pack_digest = "unavailable"
    verify_observation(row, task, agent, metadata, provenance)
    provenance["task"]["tarball_sha256"] = "b" * 64
    with pytest.raises(ValueError, match="publication differs"):
        verify_observation(row, task, agent, metadata, provenance)


@pytest.mark.parametrize("prefix", ["artifacts", "ev_test"])
def test_results_and_harbor_viewer_exports_retain_exact_provenance(prefix):
    from metric_benchmark.scaled_import import archive_provenance

    content = b'{"evaluation_id":"ev_test","status":"succeeded"}'
    files = {prefix + "/scaled-evals-provenance.json": content}
    assert archive_provenance(files) == {"evaluation_id": "ev_test", "status": "succeeded"}
    files["another/scaled-evals-provenance.json"] = content
    with pytest.raises(ValueError, match="ambiguous"):
        archive_provenance(files)


def test_repair_groups_share_one_replacement_only_within_original_evaluation():
    from metric_benchmark.scaled_repair import validate_repair_groups

    original_ids = {"old/rep1": "old", "old/rep2": "old", "other/rep1": "other"}
    state = {"old/rep1": {"id": "new"}, "old/rep2": {"id": "new"}}
    validate_repair_groups(state, original_ids)
    with pytest.raises(ValueError, match="only one replacement"):
        validate_repair_groups({**state, "old/rep2": {"id": "another"}}, original_ids)
    with pytest.raises(ValueError, match="different original"):
        validate_repair_groups({**state, "other/rep1": {"id": "new"}}, original_ids)


def native_job_witness():
    from uuid import UUID

    from harbor.models.trial.config import TrialConfig
    from harbor.models.trial.result import TrialResult

    job_id = UUID("11111111-1111-4111-8111-111111111111")
    config = {"job_name": "ev_test-x2", "n_attempts": 1}
    result = {"id": str(job_id), "n_total_trials": 1}
    trial = TrialResult.model_construct(
        trial_name="trial",
        trial_uri="file:///var/lib/scaled-evals/harbor-jobs/astra/ev_test-x2/trial",
        config=TrialConfig.model_construct(job_id=job_id, trials_dir=Path("jobs/astra/ev_test-x2")),
    )
    return config, result, trial


def test_missing_runtime_handle_requires_explicit_native_job_witness():
    row, task, agent, metadata, provenance = observation()
    provenance["runtime"] = {}
    with pytest.raises(ValueError, match="execution attempt"):
        verify_observation(row, task, agent, metadata, provenance)
    config, result, trial = native_job_witness()
    verify_observation(row, task, agent, metadata, provenance, native_job=(config, result), trial=trial)
    provenance["runtime"]["handle"] = "ev_test-x1"
    with pytest.raises(ValueError, match="execution attempt"):
        verify_observation(row, task, agent, metadata, provenance, native_job=(config, result), trial=trial)


@pytest.mark.parametrize("mutation", ["job_name", "attempts", "job_id", "budget", "uri", "directory", "trial_name"])
def test_native_job_witness_rejects_mixed_epochs(mutation):
    from uuid import UUID

    from metric_benchmark.scaled_import import verify_native_job_identity

    _, _, _, metadata, _ = observation()
    config, result, trial = native_job_witness()
    if mutation == "job_name":
        config["job_name"] = "ev_test-x1"
    elif mutation == "attempts":
        config["n_attempts"] = 5
    elif mutation == "job_id":
        trial.config.job_id = UUID("22222222-2222-4222-8222-222222222222")
    elif mutation == "budget":
        result["n_total_trials"] = 5
    elif mutation == "uri":
        trial.trial_uri = trial.trial_uri.replace("-x2/", "-x1/")
    elif mutation == "directory":
        trial.config.trials_dir = Path("jobs/astra/ev_test-x1")
    else:
        trial.trial_name = "different"
    with pytest.raises(ValueError):
        verify_native_job_identity(metadata, config, result, trial)


def test_native_job_evidence_is_hash_pinned(tmp_path):
    import json

    from metric_benchmark.scaled_import import store_native_job_identity

    config, result, _ = native_job_witness()
    files = {
        "job/scaled-evals-provenance.json": b"{}",
        "job/config.json": json.dumps(config).encode(),
        "job/result.json": json.dumps(result).encode(),
    }
    witness = store_native_job_identity(files, tmp_path, "ev_test")
    path = witness.config.resolve(tmp_path)
    path.write_text("{}")
    with pytest.raises(ValueError):
        witness.config.resolve(tmp_path)


@pytest.mark.parametrize("replacement_reward", [None, 0.0, 1.0])
def test_additional_round_assembly_keeps_prior_receipts_and_requires_opt_in(tmp_path, monkeypatch, replacement_reward):
    from metric_benchmark.config import LoadedCases, PinnedInput
    from metric_benchmark.io import digest_file, file_manifest, read_object, write_json
    from metric_benchmark.models import ExecutionManifest
    from metric_benchmark.scaled_import import Bindings, Proof, RepairEvidence
    from metric_benchmark.scaled_repair import assemble

    source = tmp_path / "source"
    root = source / "cases/case-0000/execution-results"
    root.mkdir(parents=True)
    row, task, agent, metadata, _ = observation()
    row.identity_scheme = "scaled-evals-atom-repair-v1"
    row.status = "missing"
    row.metrics = {
        key: Score(value=None, missing_score_reason="missing") for key in ("reward", "verified_grader_reward")
    }
    row.unavailable_evidence = {"native_results": "missing"}
    write_json(root / "metadata.json", metadata)
    write_json(root / "prior-request.json", {"prior": "request"})
    write_json(root / "prior-creation.json", {"prior": "creation"})
    write_json(root / "first-source.json", {"prior": "source"})
    proof = Proof(
        binding_path="scaled/bindings.json",
        metadata_path="metadata.json",
        metadata_sha256=digest_file(root / "metadata.json"),
        native_files={},
        repair=RepairEvidence(
            original_evaluation_id="earlier/repetition-000001",
            request=PinnedInput(path="prior-request.json", sha256=digest_file(root / "prior-request.json")),
            creation=PinnedInput(path="prior-creation.json", sha256=digest_file(root / "prior-creation.json")),
        ),
    )
    write_json(root / row.identity_proof_path, proof)
    bindings = Bindings(
        case_id="case",
        benchmark_id="b",
        benchmark_revision=1,
        agents={"local-agent": agent},
        tasks={"local-task": task},
        repair_source=PinnedInput(path="first-source.json", sha256=digest_file(root / "first-source.json")),
    )
    write_json(root / "scaled/bindings.json", bindings)
    write_json(
        root / "results.json",
        RawResults(
            backend="scaled_evals", run_id="first-repair", task_inventory=[row.evaluation.task], execution_results=[row]
        ),
    )
    digest = "sha256:" + "a" * 64
    write_json(
        source / "execution.json",
        ExecutionManifest(
            backend="scaled_evals",
            cases_sha256=digest,
            execution_sha256=digest,
            run_id="first-repair",
            cases={"case": "cases/case-0000/execution-results/results.json"},
        ),
    )
    write_json(source / "validation.json", {"previous": True})
    write_json(source / "repair-selection.json", {"previous": "selection"})
    repairs = tmp_path / "receipts"
    write_json(repairs / "repair-state.json", {"members": {}})
    write_json(repairs / "plan.json", {"maximum_new_evaluations_per_member": 1, "members": []})
    if replacement_reward is not None:
        from metric_benchmark.io import json_bytes
        from test_metric_benchmark_validation import result_example

        _, _, native_raw, native_root, _ = result_example(tmp_path / "native-fixture")
        native = native_root / native_raw.execution_results[0].native_results_path
        result = read_object(native / "result.json")
        result["verifier_result"]["rewards"]["reward"] = replacement_reward
        files = {"result.json": json_bytes(result)}
        for name in ("source-identity", "bundle-identity", "model-context", "trajectory"):
            files[f"agent/{name}.json"] = b"{}"
        outcome = "passed" if replacement_reward else "failed"
        files["verifier/reward.txt"] = str(replacement_reward).encode()
        files["verifier/test-stdout.txt"] = (
            f"=== test session starts ===\ncollected 1 item\n=== 1 {outcome} in 0.01s ===\n"
        ).encode()
        old_id = row.evaluation.evaluation_id
        archive = repairs / "archives" / f"{old_id}.tar.gz"
        archive.parent.mkdir(parents=True)
        with tarfile.open(archive, "w:gz") as stream:
            entries = {f"job/{result['trial_name']}/{name}": content for name, content in files.items()}
            entries["job/scaled-evals-provenance.json"] = b"{}"
            for name, content in entries.items():
                info = tarfile.TarInfo(name)
                info.size = len(content)
                stream.addfile(info, io.BytesIO(content))
        (repairs / "repair-state.json").unlink()
        (repairs / "plan.json").unlink()
        write_json(
            repairs / "repair-state.json",
            {"members": {old_id: {"id": "replacement", "collected": True, "archive_sha256": digest_file(archive)}}},
        )
        write_json(
            repairs / "plan.json",
            {"maximum_new_evaluations_per_member": 1, "members": [{"original_evaluation_id": old_id}]},
        )
        write_json(repairs / "status" / f"{old_id}.json", {**metadata, "id": "replacement"})
        for folder in ("requests", "created"):
            write_json(repairs / folder / f"{old_id}.json", {"receipt": folder})
    before = file_manifest(source)
    validated = []
    loaded_cases = LoadedCases(cases={}, root=tmp_path)

    def validate_cohort(loaded: LoadedCases, path: Path) -> dict[str, bool]:
        assert loaded is loaded_cases
        validated.append(path)
        return {"validated": True}

    monkeypatch.setattr("metric_benchmark.validation.validate_experiment_results", validate_cohort)
    output = tmp_path / "output"
    with pytest.raises(ValueError, match="outside the original"):
        assemble(loaded_cases, source, repairs, source / "nested")
    assert file_manifest(source) == before
    with pytest.raises(ValueError, match="--allow-repaired-source"):
        assemble(loaded_cases, source, repairs, output)
    assert not validated and not output.exists()
    assemble(loaded_cases, source, repairs, output, allow_repaired_source=True)
    assert len(validated) == 2 and file_manifest(source) == before
    derived_root = output / "cases/case-0000/execution-results"
    derived_bindings = Bindings.model_validate(read_object(derived_root / "scaled/bindings.json"))
    assert derived_bindings.repair_source_root is not None
    assert derived_bindings.repair_source is not None
    from metric_benchmark.models import resolve_evidence

    snapshot = resolve_evidence(derived_root, derived_bindings.repair_source_root)
    assert snapshot == root.resolve()
    assert not (derived_root / derived_bindings.repair_source_root).exists()
    assert file_manifest(snapshot) == file_manifest(root)
    derived = RawResults.model_validate(read_object(derived_root / "results.json")).execution_results[0]
    assert derived.agent_run_id != row.agent_run_id
    if replacement_reward is None:
        assert derived.metrics == row.metrics
        assert Proof.model_validate(read_object(derived_root / derived.identity_proof_path)).repair is None
    else:
        assert derived.metrics["verified_grader_reward"].value == replacement_reward
        assert Proof.model_validate(read_object(derived_root / derived.identity_proof_path)).repair is not None
        (repairs / "repair-state.json").unlink()
        (repairs / "plan.json").unlink()
        write_json(repairs / "repair-state.json", {"members": {}})
        write_json(repairs / "plan.json", {"maximum_new_evaluations_per_member": 1, "members": []})
    assert Proof.model_validate(read_object(snapshot / row.identity_proof_path)).repair == proof.repair
    assert derived_bindings.repair_source.resolve(derived_root) == snapshot / "results.json"
    assert read_object(output / "repair-selection.json")["source"] == derived_bindings.repair_source.model_dump()

    from metric_benchmark.evidence import SOURCE_FILE, validate_evidence_sources

    first_files = file_manifest(derived_root)
    assert "metadata.json" not in first_files and SOURCE_FILE in first_files
    previous = output
    for ordinal in range(2, 4):
        next_output = tmp_path / f"round-{ordinal}"
        assemble(loaded_cases, previous, repairs, next_output, allow_repaired_source=True)
        next_root = next_output / "cases/case-0000/execution-results"
        validate_evidence_sources(next_root)
        if ordinal == 2:
            following_files = set(file_manifest(next_root))
        else:
            assert set(file_manifest(next_root)) == following_files
        assert resolve_evidence(next_root, "metadata.json") == root.resolve() / "metadata.json"
        assert not (next_root / "native").exists()
        next_raw = RawResults.model_validate(read_object(next_root / "results.json"))
        assert next_raw.execution_results[0].metrics == derived.metrics
        assert next_raw.run_id != read_object(previous / "cases/case-0000/execution-results/results.json")["run_id"]
        previous = next_output
    assert file_manifest(source) == before

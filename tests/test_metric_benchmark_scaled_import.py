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

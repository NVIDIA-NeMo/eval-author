# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import importlib

import pytest
from test_audit_report_content import audit_report as audit_report
from test_audit_report_content import example_data, load, save

ACCESS = "provenance.task-artifact-access"


def _assessment(model):
    return {entry["criterion"]: entry for entry in model.provenance["T1"]}


def _bind_task(content, root, data):
    task_source = next(row for row in data["sources"] if row["kind"] == "task")
    task_path = root / task_source["path"]
    revision = content.core_module().task_evidence.task_digest(task_path)
    task_source["sha256"] = revision
    data["tasks"][0]["revision"] = revision
    for finding in data["findings"]:
        for task in finding["tasks"]:
            task["revision"] = revision
    return task_path


@pytest.fixture
def task_review(audit_report):
    content, _, root = audit_report
    data = example_data(root)
    data["runs"] = []
    data["tasks"][0]["run_ids"] = []
    data["scope_notes"][0]["evidence"].remove("S5")
    data["sources"] = [row for row in data["sources"] if row["kind"] != "run"]
    task = root / next(row["path"] for row in data["sources"] if row["kind"] == "task")
    (task / "environment").mkdir()
    (task / "environment/Dockerfile").write_text("FROM scratch\n")
    (task / "tests").mkdir()
    (task / "tests/test.sh").write_text("# verifier fixture\n")
    _bind_task(content, root, data)
    save(root, data)
    return audit_report, data, task


def test_ordinary_task_review_publishes_provenance_and_resumes(task_review):
    fixture, _, _ = task_review
    content, renderer, root = fixture
    model = load(fixture)
    result = renderer.refresh(model)
    markdown = (root / result["report"]).read_text()
    html = (root / ".eval-author/report.html").read_text()
    assert "suite_report_error" not in result
    assert (
        markdown.index("## Task catalog")
        < markdown.index("## Artifact provenance")
        < markdown.index("## Coverage report")
    )
    assert [row["score"] for row in _assessment(model).values()] == [2]
    assert "| Task artifact access | 2 / 3 | E2 · Recorded |" in markdown
    assert "Coverage was not measured" in markdown
    assert "audit-artifact-provenance" in html
    assert "Task artifact access" in html
    assert "2 / 3" in html
    assert set(binding["path"] for binding in result["bindings"]) == {row["path"] for row in model.sources.values()}
    resumed = content.load(model.path, root)
    assert resumed.provenance == model.provenance
    assert renderer.refresh(resumed)["written"] is False


@pytest.mark.parametrize(
    ("layout", "score"),
    [
        ("local", 2),
        ("missing", 0),
        ("dynamic", 1),
        ("compose", 1),
        ("filtered", 1),
        ("unused-stage", 1),
        ("prebuilt", 2),
        ("missing-definition", 1),
    ],
)
def test_harbor_environment_inputs_affect_artifact_score(task_review, layout, score):
    fixture, data, task = task_review
    content, _, root = fixture
    environment = task / "environment"
    (task / "instruction.md").write_text("Sum the values in /workspace/orders.csv.\n")
    source = "${DATA}" if layout == "dynamic" else "orders.csv"
    dockerfile = environment / "Dockerfile"
    unused_stage = "FROM scratch AS unused\nCOPY absent.csv /absent.csv\n" if layout == "unused-stage" else ""
    dockerfile.write_text(f"{unused_stage}FROM scratch\nCOPY {source} /workspace/orders.csv\n")
    orders = environment / "orders.csv"
    if layout in {"local", "filtered", "unused-stage", "missing-definition"}:
        orders.write_text("amount\n12.30\n")
        if layout == "filtered":
            (environment / ".dockerignore").write_text("orders.csv\n")
        elif layout == "missing-definition":
            dockerfile.unlink()
    elif layout == "compose":
        (environment / "docker-compose.yaml").write_text("services: {}\n")
    elif layout == "prebuilt":
        (task / "task.toml").write_text('[environment]\ndocker_image = "task-image:latest"\n')
    _bind_task(content, root, data)
    report = _assessment(load(fixture, data))[ACCESS]
    relative_orders = orders.relative_to(root).as_posix()
    assert report["score"] == score
    assert (relative_orders in report["sources"]) == (layout in {"local", "filtered", "unused-stage"})
    if layout == "missing":
        assert f"{relative_orders} (missing)" in report["reason"]
    elif layout in {"compose", "dynamic", "filtered", "unused-stage"}:
        assert "(build inputs)" in report["reason"]
        assert "absent.csv (missing)" not in report["reason"]
    elif layout == "prebuilt":
        assert dockerfile.relative_to(root).as_posix() not in report["sources"]
    elif layout == "missing-definition":
        assert f"{environment.relative_to(root).as_posix()} (build definition)" in report["reason"]


@pytest.mark.parametrize("missing", [False, True], ids=["complete", "missing"])
def test_inventory_limit_keeps_confirmed_blockers(task_review, monkeypatch, missing):
    fixture, data, task = task_review
    content, _, root = fixture
    environment = task / "environment"
    (environment / "Dockerfile").write_text("FROM scratch\nCOPY first.csv last.csv /inputs/\n")
    (environment / "first.csv").write_text("value\n1\n")
    last = environment / "last.csv"
    if not missing:
        last.write_text("value\n2\n")
    _bind_task(content, root, data)
    monkeypatch.setattr(importlib.import_module("provenance"), "MAX_FACT_ROWS", 5)

    row = _assessment(load(fixture, data))[ACCESS]
    assert row["score"] == (0 if missing else 1)
    gap = f"{last.relative_to(root).as_posix()} (missing)" if missing else "(additional artifact references)"
    assert gap in row["reason"]


@pytest.mark.parametrize(
    ("layout", "score"),
    [
        ("local", 1),
        ("missing", 0),
        ("external-unselected", 1),
        ("external-bound", 1),
        ("invalid", 1),
        ("config-scope", 1),
        ("unknown-kind", 1),
    ],
)
def test_native_gym_manifest_inventories_declared_datasets(task_review, monkeypatch, layout, score):
    fixture, data, task = task_review
    content, _, root = fixture
    (task / "task.toml").unlink()
    (task / "instruction.md").unlink()
    (task / "tests/test.sh").unlink()
    dataset = (root if layout.startswith("external") else task) / "data/examples.jsonl"
    reference = dataset.relative_to(root).as_posix()
    if layout != "missing":
        dataset.parent.mkdir()
        dataset.write_text('{"input":"example"}\n')
    dataset_path = "../data/examples.jsonl" if layout == "invalid" else reference
    manifest = task / "manifest.yaml"
    kind = "dataset-index" if layout == "unknown-kind" else "environment"
    manifest.write_text(f"name: example\nkind: {kind}\ndatasets:\n  - jsonl_fpath: {dataset_path}\n")
    config = task / "config.yaml"
    if layout == "config-scope":
        config.write_text("resources_servers:\n  example: {}\n")
    if layout == "external-bound":
        data["sources"].append(
            {"id": "S99", "path": reference, "kind": "document", "sha256": content.sha(dataset.read_bytes())}
        )
    if layout in {"external-unselected", "invalid", "unknown-kind"}:
        provenance = importlib.import_module("provenance")
        read = provenance.read_selected

        def selected_read(repo, path, *args):
            assert path not in {dataset_path, reference}
            return read(repo, path, *args)

        monkeypatch.setattr(provenance, "read_selected", selected_read)
    _bind_task(content, root, data)
    report = _assessment(load(fixture, data))[ACCESS]
    assert report["score"] == score
    assert manifest.relative_to(root).as_posix() in report["sources"]
    assert (reference in report["sources"]) == (layout in {"local", "external-bound", "config-scope"})
    if layout == "missing":
        assert f"{reference} (missing)" in report["reason"]
    if layout == "external-unselected":
        assert reference in report["reason"]
    if layout == "local":
        assert f"{config.relative_to(root).as_posix()} (component configuration)" in report["reason"]
    elif layout == "config-scope":
        assert config.relative_to(root).as_posix() in report["sources"]
        assert "(component inputs)" in report["reason"]


@pytest.mark.parametrize(
    ("layout", "score"),
    [
        ("scaffold", 1),
        ("catalog-entry", 1),
        ("benchmark", 1),
        ("bound-sibling", 1),
        ("missing", 0),
        ("ambiguous", None),
        ("root-and-catalog", None),
    ],
)
def test_native_gym_catalog_uses_the_selected_provider_root(task_review, monkeypatch, layout, score):
    fixture, data, task = task_review
    content, _, root = fixture
    (task / "task.toml").unlink()
    (task / "tests/test.sh").unlink()
    catalog, kind = ("benchmarks", "benchmark") if layout == "benchmark" else ("environments", "environment")
    environment = task / catalog / "example"
    environment.mkdir(parents=True)
    manifest = environment / "manifest.yaml"
    dataset = (task if layout == "bound-sibling" else environment) / "data" / "examples.jsonl"
    provider_path = dataset.relative_to(task).as_posix()
    reference = dataset.relative_to(root).as_posix()
    manifest.write_text(f"name: example\nkind: {kind}\ndatasets:\n  - jsonl_fpath: {provider_path}\n")
    if layout not in {"missing", "root-and-catalog"}:
        dataset.parent.mkdir()
        dataset.write_text('{"input":"example"}\n')
    if layout in {"scaffold", "catalog-entry"}:
        (environment / "config.yaml").write_text("resources_servers:\n  example: {}\n")
    if layout in {"catalog-entry", "bound-sibling"}:
        source = next(row for row in data["sources"] if row["kind"] == "task")
        source["path"] = environment.relative_to(root).as_posix()
    if layout == "bound-sibling":
        data["sources"].append(
            {"id": "S99", "path": reference, "kind": "document", "sha256": content.sha(dataset.read_bytes())}
        )
    if layout == "ambiguous":
        other = task / "environments" / "other"
        other.mkdir()
        (other / "manifest.yaml").write_text("name: other\nkind: environment\ndatasets: []\n")
    elif layout == "root-and-catalog":
        root_dataset = task / "root.jsonl"
        root_dataset.write_text('{"input":"a different example"}\n')
        (task / "manifest.yaml").write_text(
            f"name: root\nkind: environment\ndatasets:\n  - jsonl_fpath: {root_dataset.relative_to(root).as_posix()}\n"
        )
    provenance = importlib.import_module("provenance")
    read = provenance.read_selected

    def selected_read(repo, path, *args):
        assert path != provider_path
        if layout in {"ambiguous", "root-and-catalog"}:
            assert not path.endswith("/manifest.yaml") or path == f"{task.relative_to(root)}/manifest.yaml"
        return read(repo, path, *args)

    monkeypatch.setattr(provenance, "read_selected", selected_read)
    _bind_task(content, root, data)
    report = _assessment(load(fixture, data))[ACCESS]
    assert report["score"] == score
    if layout in {"ambiguous", "root-and-catalog"}:
        assert "(Gym manifest selection)" in report["reason"]
        assert len(report["sources"]) == 1
    else:
        assert manifest.relative_to(root).as_posix() in report["sources"]
        if layout == "missing":
            assert f"{reference} (missing)" in report["reason"]
        else:
            assert reference in report["sources"]


@pytest.mark.parametrize(
    "config",
    ["invalid = TOML", "nested = " + "[" * 1500 + "0" + "]" * 1500],
    ids=["invalid", "too-deep"],
)
def test_unparseable_harbor_config_leaves_inventory_partial(task_review, config):
    fixture, data, task = task_review
    content, _, root = fixture
    (task / "task.toml").write_text(config)
    _bind_task(content, root, data)
    row = _assessment(load(fixture, data))[ACCESS]
    assert row["score"] == 1
    assert "task.toml (configuration)" in row["reason"]


@pytest.mark.parametrize(
    "entry",
    [
        "parameterized-gym",
        "parameterized-gym-with-plain",
        "windows",
        "windows-with-shell",
        "windows-mixed-case",
        "windows-shared-step",
        "default-linux",
        "windows-separate-verifier",
        "windows-separate-verifier-uppercase",
        "bundled-verifier",
        "bundled-verifier-shared-step",
    ],
)
def test_supported_native_task_files_are_inventoried(task_review, entry):
    fixture, data, task = task_review
    content, _, root = fixture
    incidental = None
    if entry.startswith("parameterized-gym"):
        if entry == "parameterized-gym":
            (task / "instruction.md").unlink()
        incidental = "instruction.md"
        (task / "instruction.template.md").write_text("Read the task input.")
        (task / "tasks.jsonl").write_text('{"task_id": "sample"}\n')
        expected = ("instruction.template.md", "tasks.jsonl")
    else:
        os_config = '[environment]\nos = "windows"\n'
        if entry == "default-linux":
            os_config = ""
        elif entry == "windows-mixed-case":
            os_config = '[environment]\nos = "Windows"\n'
        elif entry.startswith("windows-separate-verifier"):
            os = "WINDOWS" if entry.endswith("uppercase") else "windows"
            os_config = f'[environment]\nos = "linux"\n[verifier.environment]\nos = "{os}"\n'
        elif entry == "bundled-verifier":
            os_config = '[verifier.environment]\ndocker_image = "verifier:latest"\n'
        elif entry == "bundled-verifier-shared-step":
            os_config = '[verifier]\nenvironment_mode = "separate"\n'
            (task / "tests/Dockerfile").write_text("FROM scratch\n")
        (task / "task.toml").write_text(os_config)
        if entry != "windows" and entry != "default-linux" and entry != "windows-shared-step":
            incidental = "tests/test.sh"
        else:
            (task / "tests/test.sh").unlink()
        (task / "tests/test.bat").write_text("@echo off\n")
        expected = ("tests/test.bat",)
        if entry.endswith("shared-step"):
            with (task / "task.toml").open("a") as config:
                for name in ("start", "finish"):
                    config.write(f'[[steps]]\nname = "{name}"\n')
                    step = task / "steps" / name
                    step.mkdir(parents=True)
                    (step / "instruction.md").write_text("Run the step.")
    _bind_task(content, root, data)
    row = _assessment(load(fixture, data))[ACCESS]
    if entry == "default-linux" or entry.startswith("bundled-verifier"):
        assert row["score"] == 1
        missing = "tests/test.sh" if entry == "default-linux" else "tests (bundled verifier)"
        expected_gap = f"{task.relative_to(root).as_posix()}/{missing}"
        assert row["reason"].count(expected_gap) == 1
        assert "/steps/" not in row["reason"]
        assert not any(path.endswith(("tests/test.sh", "tests/test.bat")) for path in row["sources"])
    else:
        assert row["score"] == 2, row["reason"]
        assert all(any(path.endswith(name) for path in row["sources"]) for name in expected)
    if incidental is not None:
        assert not any(path.endswith(incidental) for path in row["sources"])


def test_edited_derived_provenance_points_to_evidence(task_review):
    fixture, _, _ = task_review
    content, renderer, root = fixture
    model = load(fixture)
    published = renderer.refresh(model)
    report = root / published["report"]
    report.write_text(report.read_text().replace("The required files were readable", "I edited this row"))
    with pytest.raises(content.ContentError) as exc:
        renderer.refresh(model)
    issue = next(row for row in exc.value.errors if row["field"] == "report.provenance")
    assert issue["rule"] == "generated_output_modified"
    assert "selected evidence" in issue["fix"]
    assert "--discard-edits" in issue["fix"]


def test_missing_required_instruction_and_multistep_inventory(task_review):
    fixture, data, task = task_review
    content, _, root = fixture
    (task / "instruction.md").unlink()
    _bind_task(content, root, data)
    row = _assessment(load(fixture, data))[ACCESS]
    assert row["score"] == 0 and "instruction.md (missing)" in row["reason"]

    (task / "task.toml").write_text('[[steps]]\nname = "start"\n\n[[steps]]\nname = "finish"\n')
    for name in ("start", "finish"):
        directory = task / "steps" / name
        directory.mkdir(parents=True)
        (directory / "instruction.md").write_text(f"Instructions for {name}.")
    _bind_task(content, root, data)
    row = _assessment(load(fixture, data))[ACCESS]
    assert row["score"] == 2
    assert len([path for path in row["sources"] if path.endswith("/tests/test.sh")]) == 1
    assert len([path for path in row["sources"] if path.endswith("/instruction.md")]) == 2


@pytest.mark.parametrize("launcher", ["missing", "shared", "step-and-shared"])
def test_harbor_step_requires_a_native_launcher(task_review, launcher):
    fixture, data, task = task_review
    content, _, root = fixture
    (task / "task.toml").write_text('[[steps]]\nname = "score"\n')
    directory = task / "steps/score"
    (directory / "tests").mkdir(parents=True)
    (directory / "instruction.md").write_text("Score the task.")
    helper = directory / "tests/verifier.py"
    helper.write_text("# This file is not a Harbor launcher.\n")
    shared = task / "tests/test.sh"
    if launcher == "missing":
        shared.unlink()
    elif launcher == "step-and-shared":
        (directory / "tests/test.sh").write_text("# step launcher\n")
    _bind_task(content, root, data)

    row = _assessment(load(fixture, data))[ACCESS]
    assert row["score"] == (1 if launcher == "missing" else 2)
    assert helper.relative_to(root).as_posix() not in row["sources"]
    assert (shared.relative_to(root).as_posix() in row["sources"]) == (launcher == "shared")
    if launcher == "missing":
        assert "steps/score/tests/test.sh" in row["reason"]
    elif launcher == "step-and-shared":
        assert (directory / "tests/test.sh").relative_to(root).as_posix() in row["sources"]

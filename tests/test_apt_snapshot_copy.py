# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

import http.client
import re
import sys
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import apt_snapshot_copy as copier  # noqa: E402

SNAPSHOT = "20261105T000000Z"
APT_PATH = "pool/main/a/apt/apt_2.8.4ubuntu0.1_amd64.deb"


def test_recipe_inputs_match_the_live_shard_recipe():
    inputs = copier.RecipeInputs(copier.RECIPE.read_text())
    assert inputs.snapshot == SNAPSHOT
    assert inputs.apt_version == "2.8.4ubuntu0.1"
    assert inputs.packages == [
        "python3",
        "python3-venv",
        "git",
        "curl",
        "ca-certificates",
        "bash",
        "iptables",
        "iproute2",
        "xz-utils",
    ]
    assert inputs.indexes == {
        "noble": {"main", "universe"},
        "noble-updates": {"main", "universe"},
        "noble-security": {"main", "universe"},
    }


@pytest.mark.parametrize(
    "change",
    [
        ("ARG APT_SNAPSHOT=20261105T000000Z", "ARG APT_SNAPSHOT=latest"),
        ("libapt-pkg6.0t64=2.8.4ubuntu0.1", "libapt-pkg6.0t64=2.8.4ubuntu0.2"),
        ("bash /opt/live_shard_apt.sh", "bash /opt/other.sh"),
    ],
)
def test_unrecognized_recipe_is_rejected(change):
    recipe = copier.RECIPE.read_text()
    assert change[0] in recipe
    with pytest.raises(ValueError, match="unrecognized live shard recipe"):
        copier.RecipeInputs(recipe.replace(*change))


def test_fetch_retries_an_incomplete_response(tmp_path, monkeypatch):
    response = MagicMock()
    response.__enter__.return_value.read.side_effect = [http.client.IncompleteRead(b"pa", 5), b"payload"]
    open_url = Mock(return_value=response)
    monkeypatch.setattr(copier.urllib.request, "urlopen", open_url)
    monkeypatch.setattr(copier.time, "sleep", lambda seconds: None)
    destination = tmp_path / "index"
    copier.fetch("https://example.invalid/index", destination, size=7)
    assert open_url.call_count == 2
    assert destination.read_bytes() == b"payload"


def test_release_hashes_reads_only_the_sha256_section():
    text = (
        "Origin: Ubuntu\nMD5Sum:\n 00000000000000000000000000000000 9 main/binary-amd64/Packages.xz\n"
        f"SHA256:\n {'a' * 64}      12 main/binary-amd64/Packages.xz\n {'b' * 64} 34 universe/binary-amd64/Packages.xz\n"
        "Acquire-By-Hash: yes\n"
    )
    assert copier.release_hashes(text) == {
        "main/binary-amd64/Packages.xz": ("a" * 64, 12),
        "universe/binary-amd64/Packages.xz": ("b" * 64, 34),
    }


@pytest.fixture
def fake_docker(tmp_path):
    docker = tmp_path / "docker"
    record = tmp_path / "argv"
    docker.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{record}"\nprintf "%s" "$FAKE_PLAN"\n')
    docker.chmod(0o755)
    return docker, record


def plan_line(path=APT_PATH, size="1396574", digest="c" * 64):
    return f"'file:/srv/apt-snapshot/{SNAPSHOT}/{path}' {Path(path).name} {size} SHA256:{digest}\n"


def test_plan_resolves_offline_from_the_copy(tmp_path, fake_docker, monkeypatch):
    docker, record = fake_docker
    monkeypatch.setenv("FAKE_PLAN", plan_line())
    inputs = copier.RecipeInputs(copier.RECIPE.read_text())
    assert copier.plan_archives(tmp_path, inputs, str(docker)) == [(APT_PATH, "c" * 64, 1396574)]
    argv = record.read_text().splitlines()
    assert argv[argv.index("--network") + 1] == "none"
    assert f"{tmp_path}:/srv/apt-snapshot:ro" in argv
    assert copier.BASE_IMAGES["BASE_IMAGE"] in argv
    assert argv[-12:] == [SNAPSHOT, "apt=2.8.4ubuntu0.1", "libapt-pkg6.0t64=2.8.4ubuntu0.1", *inputs.packages]


@pytest.mark.parametrize(
    "plan",
    [
        "",
        plan_line().replace("file:/srv/apt-snapshot/", "https://snapshot.ubuntu.com/ubuntu/"),
        plan_line(digest="c" * 63),
        plan_line(size="0"),
        plan_line() + "unexpected output\n",
    ],
)
def test_unexpected_plan_is_rejected(tmp_path, fake_docker, monkeypatch, plan):
    docker, _ = fake_docker
    monkeypatch.setenv("FAKE_PLAN", plan)
    with pytest.raises(ValueError):
        copier.plan_archives(tmp_path, copier.RecipeInputs(copier.RECIPE.read_text()), str(docker))


@pytest.fixture
def offline_fill(monkeypatch):
    fetched = []
    release = "SHA256:\n" + "".join(
        f" {'d' * 64} 7 {component}/binary-amd64/Packages.xz\n" for component in ("main", "universe")
    )

    def fetch(url, destination, digest=None, size=None):
        fetched.append((url, digest, size))
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(release.encode() if url.endswith("/InRelease") else b"payload")

    monkeypatch.setattr(copier, "fetch", fetch)
    return fetched


def test_fill_keeps_snapshot_paths_and_by_hash_copies(tmp_path, offline_fill, monkeypatch):
    monkeypatch.setattr(copier, "plan_archives", lambda destination, inputs, docker: [(APT_PATH, "e" * 64, 7)])
    destination = tmp_path / "copy"
    summary = copier.fill(destination)
    assert summary["snapshot"] == SNAPSHOT and summary["archives"] == 1
    root = destination / SNAPSHOT
    for suite in ("noble", "noble-updates", "noble-security"):
        assert (root / "dists" / suite / "InRelease").is_file()
        for component in ("main", "universe"):
            index = root / "dists" / suite / component / "binary-amd64"
            assert (index / "Packages.xz").read_bytes() == b"payload"
            assert (index / "by-hash/SHA256" / ("d" * 64)).read_bytes() == b"payload"
    assert (root / APT_PATH).read_bytes() == b"payload"
    base = f"https://snapshot.ubuntu.com/ubuntu/{SNAPSHOT}"
    assert (f"{base}/dists/noble/main/binary-amd64/Packages.xz", "d" * 64, 7) in offline_fill
    assert offline_fill[-1] == (f"{base}/{APT_PATH}", "e" * 64, 7)


def test_fill_rejects_archive_paths_outside_the_copy(tmp_path, offline_fill, monkeypatch):
    monkeypatch.setattr(
        copier, "plan_archives", lambda destination, inputs, docker: [("pool/../../../x.deb", "e" * 64, 7)]
    )
    with pytest.raises(ValueError, match="unsafe archive path"):
        copier.fill(tmp_path / "copy")
    assert not (tmp_path / "x.deb").exists()


def test_fill_requires_a_new_absolute_destination(tmp_path):
    (tmp_path / "copy").mkdir()
    with pytest.raises(FileExistsError):
        copier.fill(tmp_path / "copy")
    with pytest.raises(ValueError):
        copier.fill(Path("relative"))


def load(path):
    return yaml.safe_load((ROOT / path).read_text())


RESTORE = "./.github/actions/apt-snapshot-copy"


def test_ci_restores_the_copy_before_the_native_bootstrap():
    steps = load(".github/workflows/ci.yml")["jobs"]["test"]["steps"]
    restore = next(i for i, step in enumerate(steps) if step.get("uses") == RESTORE)
    bootstrap = next(i for i, step in enumerate(steps) if "bootstrap_native_apt.sh" in step.get("run", ""))
    assert restore < bootstrap
    copy_path = "${{ steps." + steps[restore]["id"] + ".outputs.path }}"
    assert steps[bootstrap]["env"]["EA_APT_SNAPSHOT_COPY"] == copy_path
    assert all("EA_APT_SNAPSHOT_COPY" not in step.get("env", {}) for step in steps if step != steps[bootstrap])


@pytest.mark.parametrize("job", ["preparation-timing", "evaluate"])
def test_live_jobs_restore_the_copy_and_pass_it_to_the_image_build(job):
    steps = load(".github/workflows/skill-evaluation-live.yml")["jobs"][job]["steps"]
    restore = next(i for i, step in enumerate(steps) if step.get("uses") == RESTORE)
    create = next(i for i, step in enumerate(steps) if "live_shard.py create" in step.get("run", ""))
    assert restore < create
    assert steps[create]["env"]["EA_APT_SNAPSHOT_COPY"] == "${{ steps." + steps[restore]["id"] + ".outputs.path }}"
    assert "EA_APT_SNAPSHOT_COPY" in steps[create]["run"].split("--preserve-env=")[1].split()[0].split(",")
    assert "secrets." not in str(steps[restore])


def test_only_main_saves_the_copy_and_only_after_both_offline_checks():
    workflow = load(".github/workflows/apt-snapshot-cache.yml")
    assert workflow["permissions"] == {"contents": "read"}
    assert (
        workflow["concurrency"]["group"]
        == "${{ github.workflow }}-${{ github.event.pull_request.number || github.ref }}"
    )
    job = workflow["jobs"]["refresh"]
    assert workflow[True]["pull_request"]["paths"] == workflow[True]["push"]["paths"]
    steps = job["steps"]
    names = [step.get("name") or step.get("uses") for step in steps]
    save = next(i for i, step in enumerate(steps) if step.get("uses", "").startswith("actions/cache/save@"))
    fill = names.index("Fill the copy from snapshot.ubuntu.com")
    native = names.index("Check the native APT bootstrap from the copy")
    image = names.index("Check the live shard image build from the copy")
    assert names.index(RESTORE) < fill < native < image < save
    for step in steps[fill:save]:
        assert step["if"] == "steps.copy.outputs.cache-hit != 'true'"
    assert steps[save]["if"] == "steps.copy.outputs.cache-hit != 'true' && github.ref == 'refs/heads/main'"
    for step in (steps[native], steps[image]):
        assert step["env"]["EA_APT_SNAPSHOT_COPY"] == "${{ runner.temp }}/apt-snapshot"
    assert steps[save]["with"] == {"path": "${{ runner.temp }}/apt-snapshot", "key": "${{ steps.copy.outputs.key }}"}


def test_restore_key_covers_every_input_to_the_copy():
    action = load(".github/actions/apt-snapshot-copy/action.yml")
    restore = action["runs"]["steps"][0]
    assert restore["uses"].startswith("actions/cache/restore@")
    assert restore["with"]["path"] == "${{ runner.temp }}/apt-snapshot"
    assert "GITHUB_ENV" not in str(action["runs"])
    paths = load(".github/workflows/apt-snapshot-cache.yml")[True]["push"]["paths"]
    assert set(re.findall(r"'([^']+)'", restore["with"]["key"])) == set(paths)
    for path in paths:
        assert (ROOT / path).is_file()

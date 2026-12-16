# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from generator.build import SHIM_SOURCE_PATH, SKILL_TREES, generator_source_digest, stage_build_context


def _write_source_tree(root: Path) -> None:
    for name in SKILL_TREES:
        (root / "skills" / name).mkdir(parents=True)
        (root / "skills" / name / "SKILL.md").write_text(f"# {name}\n", encoding="utf-8")
    shim = root / SHIM_SOURCE_PATH
    shim.parent.mkdir(parents=True)
    shim.write_text("print('shim v1')\n", encoding="utf-8")


@pytest.mark.parametrize("changed", [SHIM_SOURCE_PATH, "skills/eval-author/SKILL.md"])
def test_generator_source_digest_changes_when_the_shim_or_a_skill_tree_changes(tmp_path: Path, changed: str) -> None:
    _write_source_tree(tmp_path)
    before = generator_source_digest(tmp_path)
    (tmp_path / changed).write_text("changed\n", encoding="utf-8")
    assert generator_source_digest(tmp_path) != before


def test_stage_build_context_copies_shim_from_repo_root(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _write_source_tree(repo)
    (repo / SHIM_SOURCE_PATH).write_text("print('custom shim')\n", encoding="utf-8")
    context = tmp_path / "context"
    stage_build_context(repo, context)
    assert (context / "harbor_shim.py").read_text(encoding="utf-8") == "print('custom shim')\n"


def test_build_script_runs_directly_from_repo_root() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    proc = subprocess.run(
        [sys.executable, "labs/generation-benchmark/generator/build.py", "--help"],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "--base-image" in proc.stdout

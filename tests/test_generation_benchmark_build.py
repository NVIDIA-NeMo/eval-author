# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from pathlib import Path

import pytest
from generator.build import SHIM_SOURCE_PATH, SKILL_TREES, generator_source_digest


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

# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Install the evaluator and its pinned dependencies in an isolated Python 3.12 environment."""

from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path

from patched_opencode_runtime import EVALUATOR_REVISION

LOCKS = Path(__file__).resolve().parent / "evaluator-locks"
EXTRAS = ("security", "tier2", "tier3")
# Repins must review the version/provenance below together with
# patched_opencode_runtime.EVALUATOR_REVISION and all profile .in files;
# then regenerate locks and exercise every installed extra.
# Retain active-extra dependency validation across upgrades.


def validate_environment(extra: str, distributions=None) -> None:
    """Check dependencies for the selected extras recursively without exceptions."""
    import importlib.metadata
    import json

    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name

    if extra not in EXTRAS:
        raise ValueError("unsupported evaluator extra")
    installed = {}
    for distribution in distributions if distributions is not None else importlib.metadata.distributions():
        name = canonicalize_name(distribution.metadata["Name"])
        if name in installed:
            raise RuntimeError(f"duplicate installed distribution: {name}")
        installed[name] = distribution
    evaluator = installed.get("skillevaluator")
    if evaluator is None:
        raise RuntimeError("missing evaluator")
    provenance = json.loads(evaluator.read_text("direct_url.json") or "{}")
    if (
        evaluator.version != "1.5.0"
        or provenance.get("url") != "https://github.com/NVIDIA/SkillEvaluator.git"
        or provenance.get("vcs_info", {}).get("vcs") != "git"
        or provenance.get("vcs_info", {}).get("commit_id") != EVALUATOR_REVISION
    ):
        raise RuntimeError("unreviewed evaluator provenance")
    pending = [(name, "") for name in installed] + [(canonicalize_name("skillevaluator"), extra)]
    visited = set()
    while pending:
        name, active_extra = pending.pop()
        if active_extra:
            active_extra = canonicalize_name(active_extra)
            declared = {canonicalize_name(value) for value in installed[name].metadata.get_all("Provides-Extra", [])}
            if active_extra not in declared:
                raise RuntimeError(f"undeclared extra: {name}[{active_extra}]")
        if (name, active_extra) in visited:
            continue
        visited.add((name, active_extra))
        for raw in installed[name].requires or ():
            requirement = Requirement(raw)
            if requirement.marker and not requirement.marker.evaluate({"extra": active_extra}):
                continue
            dependency = canonicalize_name(requirement.name)
            target = installed.get(dependency)
            if target is None:
                raise RuntimeError(f"missing active dependency: {name} -> {requirement}")
            if requirement.url or target.version not in requirement.specifier:
                raise RuntimeError(f"incompatible active dependency: {name} -> {requirement}")
            pending.extend((dependency, selected) for selected in requirement.extras)


def installation_environment() -> dict[str, str]:
    # Intentionally exclude proxy/CA/TLS settings as well as provider credentials
    # and uv overrides: proxy URLs can contain credentials and CA settings change trust.
    env = {
        name: os.environ[name]
        for name in ("PATH", "HOME", "TMPDIR", "UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR")
        if name in os.environ
    }
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
    return env


def install(python: str, extra: str) -> None:
    if extra not in EXTRAS:
        raise ValueError("unsupported evaluator extra")
    env = installation_environment()
    common = ["uv", "pip", "install", "--python", python, "--no-config"]
    subprocess.run(
        [*common, "--require-hashes", "--only-binary", ":all:", "--requirements", str(LOCKS / f"{extra}.txt")],
        env=env,
        check=True,
    )
    # Build only the evaluator at the pinned revision. Its build backend and
    # dependencies are already installed. Neither dependency resolver may run here.
    subprocess.run(
        [
            *common,
            "--no-deps",
            "--no-build-isolation",
            f"skillevaluator[{extra}] @ git+https://github.com/NVIDIA/SkillEvaluator.git@{EVALUATOR_REVISION}",
        ],
        env=env,
        check=True,
    )
    subprocess.run(["uv", "pip", "check", "--python", python, "--no-config"], env=env, check=True)
    # uv pip check does not activate optional dependencies. Check the selected
    # extras recursively in the target interpreter without rewriting metadata.
    subprocess.run(
        [python, "-s", "-B", str(Path(__file__).resolve()), "--check-environment", "--extra", extra],
        env=env,
        check=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python")
    parser.add_argument("--check-environment", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--extra", choices=EXTRAS, required=True)
    args = parser.parse_args()
    if args.check_environment:
        validate_environment(args.extra)
    elif args.python:
        install(args.python, args.extra)
    else:
        parser.error("--python is required for installation")

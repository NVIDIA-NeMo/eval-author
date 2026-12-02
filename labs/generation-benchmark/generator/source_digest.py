# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""`generation.digest` command for the reference generator.

`sign-generation` runs this command. It checks that the G image named in `generation.settings.image_id`
was built from the current skill trees and shim, then prints their digest. It fails when the image is missing or
its source label differs.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from generation_benchmark.models import load_experiment
from generation_benchmark.reference_generator import (
    ImageInspector,
    ReferenceSettings,
    docker_image_inspect,
    image_matches,
    image_mismatch_message,
)

from generator.build import generator_source_digest


def source_digest_for(experiment_path: Path, inspect: ImageInspector = docker_image_inspect) -> str:
    """Return the skill-tree and shim digest after checking the G image named in the experiment's settings."""
    settings = ReferenceSettings.model_validate(load_experiment(experiment_path).experiment.generation.settings)
    digest = generator_source_digest()
    if not image_matches(settings.image_id, digest, inspect):
        raise ValueError(image_mismatch_message(settings.image_id))
    return digest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiment", type=Path)
    args = parser.parse_args(argv)
    try:
        print(source_digest_for(args.experiment))
    except ValueError as exc:
        print(f"generation.digest: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

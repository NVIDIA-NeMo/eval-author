# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Create a validated native-results view without copying retained trace trees."""

import argparse
import shutil
import tempfile
from pathlib import Path

from metric_benchmark.config import LoadedCases, load_cases
from metric_benchmark.evidence import reference_source, validate_evidence_sources
from metric_benchmark.io import cli, read_json, write_json
from metric_benchmark.models import ExecutionManifest, resolve_evidence
from metric_benchmark.validation import read_case_index, validate_experiment_results


def reference_results(loaded: LoadedCases, source: Path, output: Path) -> None:
    source = source.resolve(strict=True)
    if output.exists() or output.is_symlink():
        raise ValueError("reference output must be a new directory")
    output = output.resolve()
    if output.is_relative_to(source):
        raise ValueError("reference output must be outside its source")
    validate_experiment_results(loaded, source)
    manifest = ExecutionManifest.model_validate(read_json(resolve_evidence(source, "execution.json")))
    indexes = {case_id: read_case_index(source, manifest, case_id)[0] for case_id in manifest.cases}
    for index in indexes.values():
        if any(output.is_relative_to(parent) for parent in validate_evidence_sources(index.parent)):
            raise ValueError("reference output must be outside its source chain")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".reference-results-", dir=output.parent) as temporary:
        staged = Path(temporary) / "results"
        staged.mkdir()
        write_json(staged / "execution.json", manifest)
        for case_id, relative in manifest.cases.items():
            index = indexes[case_id]
            target = staged / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            reference_source(target.parent, index.parent)
            shutil.copyfile(index, target)
        report = validate_experiment_results(loaded, staged)
        write_json(staged / "validation.json", report)
        if output.exists() or output.is_symlink():
            raise ValueError("reference output appeared during preparation")
        staged.rename(output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)

    def run(args: argparse.Namespace) -> None:
        reference_results(load_cases(args.cases), args.source, args.output)

    cli(parser, run)


if __name__ == "__main__":
    main()

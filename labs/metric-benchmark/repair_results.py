# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Publish a flat cohort selection over append-only native attempt records."""

import argparse
import tempfile
from collections import Counter
from pathlib import Path

from harbor.models.trial.result import TrialResult
from metric_benchmark.config import LoadedCases, load_cases
from metric_benchmark.evidence import (
    SELECTION_FILE,
    STORE_FILE,
    Attempt,
    Evidence,
    Invalidation,
    Selection,
    Store,
    choose,
    load_selection,
    materialize,
    save_attempt,
    settings_digest,
    verified_attempts,
)
from metric_benchmark.io import cli, input_digest, read_json, write_json
from metric_benchmark.models import Execution, ExecutionManifest, Model, Text, resolve_evidence
from metric_benchmark.validation import native_measurements, read_case_index, validate_experiment_results
from pydantic import Field


class Addition(Model):
    case_id: Text
    evaluation_id: Text
    native_path: Text


class Rejection(Invalidation):
    case_id: Text


class RepairPlan(Model):
    additions: list[Addition] = Field(default_factory=list)
    invalidations: list[Rejection] = Field(default_factory=list)


def record(case_id: str, run_id: str, row: Execution, native: Path | None) -> Attempt:
    evidence = None
    settings = None
    if native is not None:
        native = native.resolve(strict=True)
        trial = TrialResult.model_validate(read_json(native / "result.json"))
        row.status, row.metrics = native_measurements(trial)
        row.native_results_format = "directory"
        row.unavailable_evidence = {}
        evidence = Evidence(path=str(native), sha256=input_digest(native))
        settings = settings_digest(trial)
    return Attempt(case_id=case_id, run_id=run_id, observation=row, native=evidence, settings_sha256=settings)


def repair_results(
    loaded: LoadedCases, source: Path, output: Path, *, store: Path | None = None, plan: RepairPlan | None = None
) -> None:
    source = source.resolve(strict=True)
    output = output.absolute()
    if output.exists() or output.is_symlink():
        raise ValueError("output must be a new directory")
    output = output.resolve()
    if output.is_relative_to(source):
        raise ValueError("output must be outside source")
    validate_experiment_results(loaded, source)
    manifest = ExecutionManifest.model_validate(read_json(source / "execution.json"))
    plan = plan or RepairPlan()
    if any(item.case_id not in manifest.cases for item in [*plan.additions, *plan.invalidations]):
        raise ValueError("repair plan names an unknown case")
    if store is not None:
        store = store.resolve()
        if store.is_relative_to(source) or output.is_relative_to(store) or store.is_relative_to(output):
            raise ValueError("store must be separate from source and output")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".repair-", dir=output.parent) as temporary:
        staged = Path(temporary) / "cohort"
        staged.mkdir()
        write_json(staged / "execution.json", manifest)
        for case_id, relative in manifest.cases.items():
            index, raw = read_case_index(source, manifest, case_id)
            previous = load_selection(index.parent)
            if previous is None:
                if store is None:
                    raise ValueError("initial import requires --store")
                case_store = store
                attempts = {}
                ordinals: Counter[str] = Counter()
                for row in sorted(raw.execution_results, key=lambda r: r.evaluation.execution):
                    native = (
                        None if row.status == "missing" else resolve_evidence(index.parent, row.native_results_path)
                    )
                    attempt = record(case_id, raw.run_id, row.model_copy(deep=True), native)
                    # Number attempts within each observation independently of producer numbering.
                    ordinals[row.evaluation.evaluation_id] += 1
                    attempt.observation.evaluation.execution = ordinals[row.evaluation.evaluation_id]
                    identity = save_attempt(case_store, attempt)
                    attempts[identity] = attempt
                invalidations = []
            else:
                case_store, _ = previous
                if store is not None and store != case_store:
                    raise ValueError("repair must retain the existing attempt store")
                checked = verified_attempts(index.parent)
                assert checked is not None
                selection, attempts = checked
                invalidations = list(selection.invalidations)
            for addition in plan.additions:
                if addition.case_id != case_id:
                    continue
                history = [
                    a for a in attempts.values() if a.observation.evaluation.evaluation_id == addition.evaluation_id
                ]
                if not history:
                    raise ValueError("repair must address an existing observation")
                row = max(history, key=lambda a: a.observation.evaluation.execution).observation.model_copy(deep=True)
                row.evaluation.execution += 1
                attempt = record(case_id, raw.run_id, row, Path(addition.native_path))
                assert attempt.native is not None
                if case_store.is_relative_to(attempt.native.resolve()):
                    raise ValueError("store must be outside native evidence")
                identity = save_attempt(case_store, attempt)
                attempts[identity] = attempt
            for rejection in plan.invalidations:
                if rejection.case_id == case_id:
                    invalidations.append(Invalidation.model_validate(rejection.model_dump(exclude={"case_id"})))
            for attempt in attempts.values():
                if attempt.native and (
                    output.is_relative_to(attempt.native.resolve())
                    or case_store.is_relative_to(attempt.native.resolve())
                ):
                    raise ValueError("output and store must be outside native evidence")
            if case_store.is_relative_to(output) or output.is_relative_to(case_store):
                raise ValueError("store must be separate from output")
            selection = Selection(
                attempts=list(attempts), invalidations=invalidations, selected=choose(attempts, invalidations)
            )
            target = staged / relative
            write_json(target.parent / STORE_FILE, Store(root=str(case_store)))
            write_json(target.parent / SELECTION_FILE, selection)
            write_json(target, materialize(raw, selection, attempts))
        validate_experiment_results(loaded, staged)
        if output.exists() or output.is_symlink():
            raise ValueError("output appeared during repair")
        staged.rename(output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--store", type=Path, help="required for initial import")
    parser.add_argument("--plan", type=Path, help="collected attempts and evidence-backed invalidations")

    def run(args: argparse.Namespace) -> None:
        plan = RepairPlan.model_validate(read_json(args.plan)) if args.plan else None
        repair_results(load_cases(args.cases), args.source, args.output, store=args.store, plan=plan)

    cli(parser, run)


if __name__ == "__main__":
    main()

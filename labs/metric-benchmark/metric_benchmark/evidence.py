# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Immutable attempt records and flat cohort selections over native evidence."""

from collections import defaultdict
from pathlib import Path
from typing import Self

from harbor.models.trial.result import TrialResult
from pydantic import Field, model_validator

from metric_benchmark.io import digest_bytes, digest_file, input_digest, json_bytes, read_json, write_json
from metric_benchmark.models import Digest, Execution, Model, RawResults, Text, relative_path, resolve_local_evidence

STORE_FILE = ".attempt-store.json"
SELECTION_FILE = "selection.json"
MOUNT = "attempts"


class Evidence(Model):
    path: Text
    sha256: Digest

    def resolve(self) -> Path:
        path = Path(self.path)
        if not path.is_absolute() or path.resolve(strict=True) != path:
            raise ValueError("evidence must use canonical absolute paths without symlinks")
        return path

    def verify(self) -> Path:
        path = self.resolve()
        if input_digest(path) != self.sha256:
            raise ValueError("attempt evidence digest differs")
        return path


class Store(Model):
    root: Text

    def directory(self) -> Path:
        path = Path(self.root)
        if not path.is_absolute() or path.resolve(strict=True) != path or not path.is_dir():
            raise ValueError("attempt store must be a canonical directory")
        return path


class Attempt(Model):
    case_id: Text
    run_id: Text
    observation: Execution
    native: Evidence | None
    settings_sha256: Digest | None

    @model_validator(mode="after")
    def has_evidence(self) -> Self:
        if (self.observation.status == "missing") != (self.native is None):
            raise ValueError("only a missing attempt can lack native evidence")
        return self


class Invalidation(Model):
    attempt_id: Digest
    reason: Text
    evidence: Evidence


class Selection(Model):
    attempts: list[Digest] = Field(min_length=1)
    invalidations: list[Invalidation] = Field(default_factory=list)
    selected: dict[Text, Digest | None]


def settings_digest(trial: TrialResult) -> str:
    values = trial.config.model_dump(mode="json")
    # Task bytes and agent configuration are checked by native validation.
    for key in ("task", "agent", "trial_name", "trials_dir", "job_id", "source_trial"):
        values.pop(key, None)
    return digest_bytes(json_bytes(values))


def save_attempt(store: Path, attempt: Attempt) -> str:
    identity = digest_bytes(json_bytes(attempt))
    write_json(store / (identity.removeprefix("sha256:") + ".json"), attempt)
    return identity


def read_attempt(store: Path, identity: str) -> Attempt:
    filename = identity.removeprefix("sha256:") + ".json"
    path = resolve_local_evidence(store, filename)
    if digest_file(path) != identity:
        raise ValueError("attempt record digest differs")
    return Attempt.model_validate(read_json(path))


def load_selection(root: Path) -> tuple[Path, Selection] | None:
    try:
        path = resolve_local_evidence(root, SELECTION_FILE)
    except FileNotFoundError:
        if (root / STORE_FILE).exists():
            raise ValueError("attempt store descriptor requires a selection manifest")
        return None
    store = Store.model_validate(read_json(resolve_local_evidence(root, STORE_FILE))).directory()
    if (root / MOUNT).exists() or (root / MOUNT).is_symlink():
        raise ValueError("attempt mount conflicts with local evidence")
    return store, Selection.model_validate(read_json(path))


def choose(attempts: dict[str, Attempt], invalidations: list[Invalidation]) -> dict[str, str | None]:
    rejected = set()
    for assessment in invalidations:
        if assessment.attempt_id not in attempts or assessment.attempt_id in rejected:
            raise ValueError("unknown or duplicate invalidated attempt")
        assessment.evidence.verify()
        rejected.add(assessment.attempt_id)
    groups: dict[str, list[tuple[str, Attempt]]] = defaultdict(list)
    for identity, attempt in attempts.items():
        groups[attempt.observation.evaluation.evaluation_id].append((identity, attempt))
    selected = {}
    for slot, entries in groups.items():
        entries.sort(key=lambda entry: entry[1].observation.evaluation.execution)
        if [a.observation.evaluation.execution for _, a in entries] != list(range(1, len(entries) + 1)):
            raise ValueError("attempt numbers must be contiguous from one within each observation")
        selected[slot] = next(
            (
                identity
                for identity, attempt in entries
                if identity not in rejected
                and attempt.observation.status == "succeeded"
                and (reward := attempt.observation.metrics.get("reward")) is not None
                and reward.value is not None
            ),
            None,
        )
    return selected


def materialize(raw: RawResults, selection: Selection, attempts: dict[str, Attempt]) -> RawResults:
    chosen = choose(attempts, selection.invalidations)
    if chosen != selection.selected:
        raise ValueError("selection must retain the earliest admissible attempt, including valid zeros")
    rows = []
    groups: dict[str, list[tuple[str, Attempt]]] = defaultdict(list)
    for key, attempt in attempts.items():
        groups[attempt.observation.evaluation.evaluation_id].append((key, attempt))
    for slot, identity in chosen.items():
        entries = groups[slot]
        key, attempt = (
            next((key, a) for key, a in entries if key == identity)
            if identity
            else max(entries, key=lambda item: item[1].observation.evaluation.execution)
        )
        row = attempt.observation.model_copy(deep=True)
        row.native_results_path = f"{MOUNT}/{key.removeprefix('sha256:')}"
        if identity is None and row.status == "succeeded":
            # Explicitly invalidated finite rewards remain in the attempt record.
            from metric_benchmark.models import Score

            row.status = "invalid"
            row.metrics = {
                name: Score(value=None, missing_score_reason="no admissible attempt") for name in row.metrics
            }
        rows.append(row)
    return RawResults(run_id=raw.run_id, task_inventory=raw.task_inventory, execution_results=rows)


def verified_attempts(root: Path) -> tuple[Selection, dict[str, Attempt]] | None:
    from metric_benchmark.validation import native_measurements

    loaded = load_selection(root)
    if loaded is None:
        return None
    store, selection = loaded
    attempts = {identity: read_attempt(store, identity) for identity in selection.attempts}
    if len(attempts) != len(selection.attempts):
        raise ValueError("duplicate attempt records")
    native_ids = set()
    settings: dict[str, str] = {}
    for attempt in attempts.values():
        if attempt.native is not None:
            path = attempt.native.verify()
            trial = TrialResult.model_validate(read_json(resolve_local_evidence(path, "result.json")))
            if str(trial.id) in native_ids:
                raise ValueError("native trial reused by multiple attempts")
            native_ids.add(str(trial.id))
            if native_measurements(trial) != (attempt.observation.status, attempt.observation.metrics):
                raise ValueError("native outcome differs from attempt record")
            slot = attempt.observation.evaluation.evaluation_id
            digest = settings_digest(trial)
            if digest != attempt.settings_sha256 or settings.setdefault(slot, digest) != digest:
                raise ValueError("execution conditions differ across attempts")
    if choose(attempts, selection.invalidations) != selection.selected:
        raise ValueError("selection must retain the earliest admissible attempt, including valid zeros")
    return selection, attempts


def validate_evidence_sources(root: Path) -> None:
    loaded = verified_attempts(root)
    if loaded is None:
        return
    selection, attempts = loaded
    raw = RawResults.model_validate(read_json(resolve_local_evidence(root, "results.json")))
    if materialize(raw, selection, attempts) != raw:
        raise ValueError("results index differs from selected attempts")
    if any(a.run_id != raw.run_id for a in attempts.values()):
        raise ValueError("attempt belongs to a different campaign")


def resolve_reference(root: Path, value: str) -> Path:
    relative_path(value)
    parts = Path(value).parts
    if parts[0] != MOUNT or not (root / STORE_FILE).exists():
        return resolve_local_evidence(root, value)
    if len(parts) < 2 or len(parts[1]) != 64 or any(c not in "0123456789abcdef" for c in parts[1]):
        raise ValueError("invalid attempt reference")
    store = Store.model_validate(read_json(resolve_local_evidence(root, STORE_FILE))).directory()
    attempt = read_attempt(store, "sha256:" + parts[1])
    if attempt.native is None:
        raise FileNotFoundError("attempt has no native evidence")
    path = attempt.native.resolve()
    return path if len(parts) == 2 else resolve_local_evidence(path, Path(*parts[2:]).as_posix())


def evidence_exists(root: Path, value: str) -> bool:
    try:
        resolve_reference(root, value)
    except FileNotFoundError:
        return False
    return True


def validation_results(root: Path, raw: RawResults, case_id: str) -> RawResults:
    loaded = verified_attempts(root)
    if loaded is None:
        return raw
    selection, attempts = loaded
    if materialize(raw, selection, attempts) != raw:
        raise ValueError("results index differs from selected attempts")
    rows = []
    for identity, attempt in attempts.items():
        if attempt.case_id != case_id or attempt.run_id != raw.run_id:
            raise ValueError("attempt belongs to a different case or campaign")
        row = attempt.observation.model_copy(deep=True)
        row.native_results_path = f"{MOUNT}/{identity.removeprefix('sha256:')}"
        rows.append(row)
    return RawResults(run_id=raw.run_id, task_inventory=raw.task_inventory, execution_results=rows)

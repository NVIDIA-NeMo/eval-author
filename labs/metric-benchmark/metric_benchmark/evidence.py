# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Pinned predecessor references for incrementally assembled result directories."""

from pathlib import Path
from typing import Self

from pydantic import model_validator

from metric_benchmark.io import input_digest, read_json, write_json
from metric_benchmark.models import Digest, Model, Text, relative_path, resolve_local_evidence

SOURCE_FILE = ".evidence-source.json"
SOURCE_MOUNT = "_source"


class EvidenceSource(Model):
    root: Text
    sha256: Digest

    @model_validator(mode="after")
    def absolute_root(self) -> Self:
        path = Path(self.root)
        if not path.is_absolute() or ".." in path.parts:
            raise ValueError("evidence source must be an absolute path without traversal")
        return self

    def directory(self) -> Path:
        path = Path(self.root)
        if path.resolve(strict=True) != path or not path.is_dir():
            raise ValueError("evidence source must be a canonical directory without symlinks")
        return path


def source_record(root: Path) -> EvidenceSource | None:
    try:
        path = resolve_local_evidence(root, SOURCE_FILE)
    except FileNotFoundError:
        return None
    if (root / SOURCE_MOUNT).exists() or (root / SOURCE_MOUNT).is_symlink():
        raise ValueError("reserved evidence source mount conflicts with local evidence")
    return EvidenceSource.model_validate(read_json(path))


def reference_source(root: Path, source: Path) -> None:
    source = source.resolve(strict=True)
    sources = validate_evidence_sources(source)
    if any(root.resolve().is_relative_to(parent) for parent in sources):
        raise ValueError("evidence output must be outside its source chain")
    if (source / SOURCE_MOUNT).exists() or (root / SOURCE_MOUNT).exists():
        raise ValueError("reserved evidence source mount conflicts with local evidence")
    write_json(root / SOURCE_FILE, EvidenceSource(root=str(source), sha256=input_digest(source)))


def validate_evidence_sources(root: Path) -> set[Path]:
    seen: set[Path] = set()
    current = root.resolve(strict=True)
    while True:
        if current in seen:
            raise ValueError("cyclic evidence source")
        seen.add(current)
        record = source_record(current)
        if record is None:
            return seen
        current = record.directory()
        if input_digest(current) != record.sha256:
            raise ValueError("evidence source digest differs")


def resolve_reference(root: Path, value: str) -> Path:
    relative_path(value)
    current = root.resolve(strict=True)
    seen: set[Path] = set()
    while True:
        if current in seen:
            raise ValueError("cyclic evidence source")
        seen.add(current)
        record = source_record(current)
        parts = Path(value).parts
        if record is not None and parts[0] == SOURCE_MOUNT:
            current = record.directory()
            if len(parts) == 1:
                if current in seen:
                    raise ValueError("cyclic evidence source")
                return current
            value = Path(*parts[1:]).as_posix()
            continue
        try:
            return resolve_local_evidence(current, value)
        except FileNotFoundError:
            if record is None:
                raise
            current = record.directory()


def evidence_exists(root: Path, value: str) -> bool:
    try:
        resolve_reference(root, value)
    except FileNotFoundError:
        return False
    return True

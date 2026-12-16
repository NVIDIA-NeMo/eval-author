# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class GymDatasetReferences:
    paths: tuple[str, ...]
    dataset_count: int
    complete: bool


def has_native_gym_identity(name: object, kind: object) -> bool:
    return isinstance(name, str) and bool(name.strip()) and kind in ("environment", "benchmark")


def gym_dataset_references(data: Mapping[str, object]) -> GymDatasetReferences:
    datasets = data.get("datasets")
    if not isinstance(datasets, list):
        return GymDatasetReferences((), 0, False)
    paths = tuple(
        item["jsonl_fpath"] for item in datasets if isinstance(item, dict) and isinstance(item.get("jsonl_fpath"), str)
    )
    return GymDatasetReferences(
        paths,
        len(datasets),
        bool(datasets) and len(paths) == len(datasets) and all(path.strip() for path in paths),
    )

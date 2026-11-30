# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Strict JSON, content identities, and write-once artifact output."""

import argparse
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path

from pydantic import BaseModel

from metric_benchmark.models import Model


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _invalid_number(value: str) -> None:
    raise ValueError(f"non-finite JSON number: {value}")


def read_json(path: Path) -> object:
    """Read JSON without silently dropping duplicate keys or accepting NaN."""
    return json.loads(
        path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object, parse_constant=_invalid_number
    )


def read_object(path: Path) -> dict:
    value = read_json(path)
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object: {path.name}")
    return value


def copy_file(source: str | Path, destination: str | Path) -> str | Path:
    # APFS clones keep repeated coverage inputs independent without duplicating data blocks.
    if sys.platform == "darwin" and not Path(destination).exists():
        clone = ctypes.CDLL(None, use_errno=True).clonefile
        clone.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
        clone.restype = ctypes.c_int
        if clone(os.fsencode(source), os.fsencode(destination), 0) == 0:
            return destination
    return shutil.copyfile(source, destination)


def json_bytes(value: BaseModel | dict | list) -> bytes:
    """Canonical UTF-8 JSON; benchmark models must contain JSON values."""
    if isinstance(value, BaseModel):
        # Native Harbor models need JSON conversion for paths and timestamps.
        value = value.model_dump(mode="python" if isinstance(value, Model) else "json", warnings="error")
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")


def digest_bytes(value: bytes) -> str:
    return "sha256:" + hashlib.sha256(value).hexdigest()


def digest_file(path: Path) -> str:
    with path.open("rb") as stream:
        return "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()


def _regular_files(root: Path) -> Iterator[Path]:
    if root.is_symlink() or not root.is_dir():
        raise ValueError("evidence root must be an ordinary directory")
    pending = [root]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                path = Path(entry.path)
                if entry.is_symlink():
                    raise ValueError("evidence must contain only ordinary files and directories")
                if entry.is_file(follow_symlinks=False):
                    yield path
                elif entry.is_dir(follow_symlinks=False):
                    pending.append(path)
                else:
                    raise ValueError("evidence must contain only ordinary files and directories")


def check_file_tree(root: Path) -> None:
    for _ in _regular_files(root):
        pass


def file_manifest(root: Path) -> dict[str, str]:
    """Hash ordinary files only; reject symlinks and special entries."""
    result = {path.relative_to(root).as_posix(): digest_file(path) for path in _regular_files(root)}
    return dict(sorted(result.items(), key=lambda item: Path(item[0])))


def input_digest(path: Path) -> str:
    return digest_bytes(json_bytes(file_manifest(path))) if path.is_dir() else digest_file(path)


def _ignored_input_files(path: Path, names: dict[str, str]) -> str:
    if not names:
        return "; no files in directory"
    try:
        result = subprocess.run(
            ["git", "-C", str(path.resolve()), "check-ignore", "--stdin", "-z"],
            input=b"\0".join(os.fsencode(name) for name in names) + b"\0",
            capture_output=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        result = None
    if result is None or result.returncode not in (0, 1):
        return "; Git ignore information unavailable; all ordinary files are hashed"
    ignored = sorted(os.fsdecode(name) for name in result.stdout.split(b"\0") if name)
    return "; files ignored by Git (still hashed): " + json.dumps(ignored)


def verify_input(path: Path, expected: str | None, *, allow_unsigned: bool = False, label: str | None = None) -> None:
    """Require a content pin by default and always verify any supplied pin."""
    if expected is None and not allow_unsigned:
        raise ValueError(f"missing SHA for input: {label if label is not None else path}")
    if expected is not None:
        manifest = file_manifest(path) if path.is_dir() else None
        actual = digest_bytes(json_bytes(manifest)) if manifest is not None else digest_file(path)
        if actual != expected:
            raise ValueError(
                f"input digest differs: {label if label is not None else path}; "
                f"expected {expected}, actual {actual}"
                + (_ignored_input_files(path, manifest) if manifest is not None else "")
            )


def write_json(path: Path, value: BaseModel | dict | list) -> None:
    """Publish a complete artifact; identical retries succeed, different bytes fail."""
    data = json_bytes(value)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        try:
            os.link(temporary, path)
        except FileExistsError:
            if path.is_symlink() or not path.is_file() or path.read_bytes() != data:
                raise ValueError(f"output already exists with different contents: {path}") from None
    finally:
        temporary.unlink(missing_ok=True)


def cli(parser: argparse.ArgumentParser, operation: Callable[[argparse.Namespace], None]) -> None:
    """Run a stage with machine-readable files and a nonzero exit on failure."""
    args = parser.parse_args()
    try:
        operation(args)
    except (ValueError, OSError) as error:
        parser.exit(2, f"{parser.prog}: {error}\n")

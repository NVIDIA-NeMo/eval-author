# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Paths and atomic storage for Eval Author-owned work, without runtime imports."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path

MAX_TASK_ENTRIES = 10_000
MAX_TASK_BYTES = 64 * 1024 * 1024


def file_digest(path: Path, remaining: int | None) -> tuple[str, int]:
    """Hash a regular file in chunks, enforcing the byte limit even if the file grows."""
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Task content or evidence must be a regular file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or (remaining is not None and info.st_size > remaining):
            raise ValueError("Task content or evidence is not a bounded regular file")
        if remaining is None:
            return hashlib.file_digest(stream, "sha256").hexdigest(), info.st_size
        checksum = hashlib.sha256()
        size = 0
        while chunk := stream.read(min(256 * 1024, remaining - size + 1)):
            size += len(chunk)
            if size > remaining:
                raise ValueError("Task content or evidence exceeds the byte limit")
            checksum.update(chunk)
        return checksum.hexdigest(), size


def bounded_task_entries(
    root: Path, ignored: set[str], *, max_entries: int, max_bytes: int
) -> list[tuple[str, int, str | None]]:
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Task content must be an existing regular directory")
    entries = []
    pending = [root]
    remaining = max_bytes
    while pending:
        directory = pending.pop()
        if directory.is_symlink():
            raise ValueError("Task content must not traverse symlinks")
        with os.scandir(directory) as children:
            for child in children:
                if child.name in ignored:
                    continue
                if len(entries) >= max_entries:
                    raise ValueError("Task content exceeds the entry limit")
                info = child.stat(follow_symlinks=False)
                path = Path(child.path)
                if stat.S_ISDIR(info.st_mode):
                    pending.append(path)
                    checksum = None
                elif stat.S_ISREG(info.st_mode):
                    checksum, size = file_digest(path, remaining)
                    remaining -= size
                else:
                    raise ValueError("Task content must contain only regular files and directories, no symlinks")
                entries.append((path.relative_to(root).as_posix(), info.st_mode & 0o777, checksum))
    return entries


def repository_root(repo: Path | str | None = None) -> Path:
    if repo is not None:
        root = Path(repo).expanduser().resolve()
        if not root.is_dir():
            raise ValueError(f"Repository directory does not exist: {root}")
        return root
    current = Path.cwd().resolve()
    for root in (current, *current.parents):
        if (root / ".git").exists() or (root / ".eval-author").is_dir():
            return root
    return current


def _directory(path: Path) -> None:
    if path.is_symlink():
        raise ValueError(f"Working storage must not traverse a symlink: {path}")
    path.mkdir(mode=0o700, exist_ok=True)
    if not path.is_dir():
        raise ValueError(f"Working storage is not a directory: {path}")


def working_root(repo: Path | str | None = None) -> Path:
    root = repository_root(repo)
    _directory(root / ".eval-author")
    _directory(root / ".eval-author" / ".working")
    return root / ".eval-author" / ".working"


def working_path(repo: Path | str | None, *parts: str) -> Path:
    relative = Path(*parts)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("Working paths must stay beneath .eval-author/.working")
    root = working_root(repo)
    parent = root
    for part in relative.parts[:-1]:
        parent /= part
        _directory(parent)
    path = root / relative
    if path.is_symlink():
        raise ValueError(f"Working file must not be a symlink: {path}")
    return path


def atomic_write(path: Path, payload: bytes) -> None:
    """Keep the prior file intact until a complete, flushed replacement is ready."""
    if path.is_symlink():
        raise ValueError(f"Refusing to replace a symlink: {path}")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(prefix=f".{path.name}-", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def json_bytes(value: object) -> bytes:
    """Use the same exact UTF-8 representation for size checks and persisted JSON."""
    return (json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")


def atomic_write_json(path: Path, value: object) -> None:
    atomic_write(path, json_bytes(value))


@contextmanager
def scratch_directory(repo: Path | str | None = None, *, prefix: str = "eval-author-"):
    """Yield private temporary storage inside the selected repository's working area."""
    if Path(prefix).name != prefix or "/" in prefix or "\\" in prefix:
        raise ValueError("Scratch prefix must be a filename prefix")
    parent = working_path(repo, "tmp", "placeholder").parent
    with tempfile.TemporaryDirectory(prefix=prefix, dir=parent) as directory:
        yield Path(directory)


@contextmanager
def working_lock(path: Path):
    """Nonblocking process lock; the persistent inode prevents replacement races."""
    if path.is_symlink():
        raise ValueError(f"Refusing a symlink lock: {path}")
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        if os.name == "nt":
            import msvcrt

            if os.fstat(descriptor).st_size == 0:
                os.write(descriptor, b"\0")
            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)

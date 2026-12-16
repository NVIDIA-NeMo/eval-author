# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

import json
import re
from pathlib import PurePosixPath

_DIRECTIVE = re.compile(r"^#\s*(syntax|escape|check)\s*=\s*(.*?)\s*$", re.IGNORECASE)
_DOCKER_FRONTEND = re.compile(r"(?:docker\.io/)?docker/dockerfile(?::[^\s@]+)?(?:@sha256:[0-9a-f]{64})?")
_FROM = re.compile(r"(?:--platform=\S+\s+)?[\w$][\w$./:{@}-]*(?:\s+AS\s+[\w.-]+)?", re.IGNORECASE)
_INSTRUCTIONS = frozenset(
    "ADD ARG CMD COPY ENTRYPOINT ENV EXPOSE FROM HEALTHCHECK LABEL MAINTAINER ONBUILD RUN SHELL STOPSIGNAL USER VOLUME WORKDIR".split()
)


def _operands(arguments: str) -> list[str] | None:
    if arguments.startswith("["):
        try:
            values = json.loads(arguments)
        except (ValueError, RecursionError):
            return None
        if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
            return None
    else:
        if arguments.startswith("--") or any(char in arguments for char in "'\"\\#"):
            return None
        values = arguments.split()
    return values if len(values) >= 2 and all(values) else None


def _context_path(value: str) -> str | None:
    if any(char in value for char in "*$?[]:\\") or any(ord(char) < 32 or ord(char) == 127 for char in value):
        return None
    path = PurePosixPath(value.lstrip("/"))
    if path == PurePosixPath(".") or ".." in path.parts:
        return None
    return path.as_posix()


def declared_inputs(dockerfile: bytes) -> tuple[tuple[str, ...], bool]:
    """Return literal sources in the default final stage and flag unresolved inputs."""
    try:
        content = dockerfile.decode("utf-8-sig")
    except UnicodeDecodeError:
        return (), True

    inputs: dict[str, None] = {}
    pending: list[str] = []
    directives: set[str] = set()
    directives_open = True
    seen_stage = False
    unresolved = False
    for physical in content.split("\n"):
        line = physical.lstrip(" \t").rstrip(" \t\r")
        directive = _DIRECTIVE.fullmatch(line) if directives_open else None
        if directive:
            key, value = directive.groups()
            key = key.lower()
            if key in directives or (key == "escape" and value != "\\"):
                return (), True
            if key == "syntax" and not _DOCKER_FRONTEND.fullmatch(value):
                return (), True
            directives.add(key)
            continue
        directives_open = False
        if not line or line.startswith("#"):
            continue
        if line.endswith("\\") and not line.endswith("\\\\"):
            pending.append(physical.rstrip(" \t\r")[:-1])
            continue
        fields = ("".join(pending) + physical.rstrip("\r")).split(None, 1)
        pending.clear()
        if not fields:
            continue
        instruction = fields[0].upper()
        if len(fields) != 2 or instruction not in _INSTRUCTIONS:
            return (), True
        arguments = fields[1].strip()
        if instruction == "FROM":
            if not _FROM.fullmatch(arguments):
                return (), True
            # An earlier stage might not be in the final target's build graph.
            unresolved |= bool(inputs)
            inputs.clear()
            seen_stage = True
            continue
        if not seen_stage:
            if instruction != "ARG":
                return (), True
            continue
        if instruction in {"COPY", "ADD", "RUN", "ONBUILD"} and "<<" in arguments:
            # The opaque body and any later stage make the final target unknown.
            return (), True
        if instruction == "ONBUILD" or (instruction == "RUN" and arguments.startswith("--") and "--mount" in arguments):
            unresolved = True
        if instruction not in {"COPY", "ADD"}:
            continue
        operands = _operands(arguments)
        if operands is None:
            unresolved = True
            continue
        for value in operands[:-1]:
            path = _context_path(value)
            if path is None:
                unresolved = True
            else:
                inputs[path] = None
    return (tuple(inputs), unresolved) if seen_stage and not pending else ((), True)

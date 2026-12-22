# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Shared https:// endpoint resolver and validator for live CI runners."""

from __future__ import annotations

import os
import urllib.parse
from collections.abc import Mapping


def resolve_https_url(
    env_name: str,
    default: str,
    environ: Mapping[str, str] | None = None,
    *,
    error_message: str | None = None,
) -> str:
    """Resolve and validate an https:// URL from env_name, falling back to default when unset or empty."""
    source = os.environ if environ is None else environ
    raw = (source.get(env_name) or default).strip()
    parsed = urllib.parse.urlsplit(raw)
    clean_path = parsed.path.rstrip("/")
    if (
        any(ord(char) <= 32 or ord(char) == 127 for char in raw)
        or parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or any(part == ".." for part in clean_path.split("/"))
    ):
        raise ValueError(
            error_message or f"{env_name} must be an https base URL without query, fragment, or credentials"
        )
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, clean_path, "", ""))

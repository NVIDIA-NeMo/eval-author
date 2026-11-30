# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Fill a local copy of the pinned Ubuntu snapshot for the CI APT steps.

The copy holds Ubuntu's signed files unchanged, under their snapshot paths. APT
checks every file against the signed InRelease when it reads the copy, so the
copy cannot change what gets installed. It only removes the dependency on
snapshot.ubuntu.com being up.
"""

import argparse
import hashlib
import http.client
import json
import re
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path

from build_live_shard_image import BASE_IMAGES, RECIPE

SNAPSHOT_URL = "https://snapshot.ubuntu.com/ubuntu"
# snapshot.ubuntu.com/ubuntu serves amd64 and i386 only; CI runs on amd64.
ARCHITECTURE = "amd64"
PLATFORM = "linux/amd64"
MOUNT = "/srv/apt-snapshot"
FETCH_ATTEMPTS = 5
FETCH_TIMEOUT_SECONDS = 60
PATH_PATTERN = r"[a-zA-Z0-9/%+._~-]+"


class RecipeInputs:
    def __init__(self, recipe: str) -> None:
        text = recipe.replace("\\\n", " ")
        snapshot = re.search(r"^ARG APT_SNAPSHOT=([0-9]{8}T[0-9]{6}Z)$", text, re.M)
        versions = re.search(r"apt=(\S+) libapt-pkg6\.0t64=(\S+)", text)
        packages = re.search(
            r'bash /opt/live_shard_apt\.sh /var/cache/apt/archives "\$APT_SNAPSHOT"\s+([a-z0-9.+ -]+?)\s*&&', text
        )
        sources = re.findall(r"Suites: ([a-z -]+)\\nComponents: ([a-z ]+)\\n", text)
        if not (snapshot and versions and packages and sources) or versions[1] != versions[2]:
            raise ValueError("unrecognized live shard recipe")
        self.snapshot: str = snapshot[1]
        self.apt_version: str = versions[1]
        self.packages: list[str] = packages[1].split()
        self.indexes: dict[str, set[str]] = {}
        for suites, components in sources:
            for suite in suites.split():
                self.indexes.setdefault(suite, set()).update(components.split())


def release_hashes(text: str) -> dict[str, tuple[str, int]]:
    """Map each index path in an InRelease SHA256 section to its digest and size."""
    hashes: dict[str, tuple[str, int]] = {}
    section = False
    for line in text.splitlines():
        if not line.startswith(" "):
            section = line == "SHA256:"
            continue
        if section:
            digest, size, name = line.split()
            hashes[name] = (digest, int(size))
    return hashes


def fetch(url: str, destination: Path, digest: str | None = None, size: int | None = None) -> None:
    """Download one file with retries, verifying size and SHA256 when known."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(destination.name + ".partial")
    for attempt in range(1, FETCH_ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(url, timeout=FETCH_TIMEOUT_SECONDS) as response:
                payload = response.read()
            if size is not None and len(payload) != size:
                raise ValueError(f"size mismatch for {url}")
            if digest is not None and hashlib.sha256(payload).hexdigest() != digest:
                raise ValueError(f"SHA256 mismatch for {url}")
            partial.write_bytes(payload)
            partial.rename(destination)
            return
        except (OSError, ValueError, http.client.HTTPException) as error:
            if attempt == FETCH_ATTEMPTS:
                raise
            print(f"fetch attempt {attempt} failed for {url}: {error}; retrying", flush=True)
            time.sleep(5 * 2 ** (attempt - 1))


def fill_indexes(root: Path, inputs: RecipeInputs) -> None:
    base = f"{SNAPSHOT_URL}/{inputs.snapshot}"
    for suite, components in sorted(inputs.indexes.items()):
        release = root / "dists" / suite / "InRelease"
        fetch(f"{base}/dists/{suite}/InRelease", release)
        hashes = release_hashes(release.read_text())
        for component in sorted(components):
            name = f"{component}/binary-{ARCHITECTURE}/Packages.xz"
            digest, size = hashes[name]
            target = root / "dists" / suite / name
            fetch(f"{base}/dists/{suite}/{name}", target, digest, size)
            # APT requests indexes by hash when the Release sets Acquire-By-Hash.
            by_hash = target.parent / "by-hash/SHA256" / digest
            by_hash.parent.mkdir(parents=True, exist_ok=True)
            by_hash.write_bytes(target.read_bytes())


def plan_archives(destination: Path, inputs: RecipeInputs, docker: str) -> list[tuple[str, str, int]]:
    """List the archives the recipe installs, resolved offline from the copy's signed indexes."""
    suites = " ".join(sorted(inputs.indexes))
    components = " ".join(sorted(set().union(*inputs.indexes.values())))
    script = (
        "set -e; rm -f /etc/apt/sources.list /etc/apt/sources.list.d/*; "
        f"printf 'Types: deb\\nURIs: file:{MOUNT}/%s/\\nSuites: {suites}\\nComponents: {components}\\n"
        'Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg\\n\' "$1" > /etc/apt/sources.list.d/ubuntu.sources; '
        "apt-get update -qq -o APT::Update::Error-Mode=any -o Acquire::CompressionTypes::Order=xz; "
        'shift; apt-get -qq -y --no-install-recommends --print-uris -o Acquire::ForceHash=SHA256 install "$@"'
    )
    argv = [docker, "run", "--rm", "--network", "none", "--platform", PLATFORM]
    argv += ["--volume", f"{destination}:{MOUNT}:ro", BASE_IMAGES["BASE_IMAGE"], "sh", "-c", script, "plan"]
    argv += [inputs.snapshot, f"apt={inputs.apt_version}", f"libapt-pkg6.0t64={inputs.apt_version}", *inputs.packages]
    output = subprocess.run(argv, check=True, capture_output=True, text=True, timeout=600).stdout
    entry = re.compile(
        rf"'file:{re.escape(MOUNT)}/{inputs.snapshot}/(pool/{PATH_PATTERN})' \S+\.deb ([1-9][0-9]*) SHA256:([a-f0-9]{{64}})"
    )
    archives = []
    for line in output.splitlines():
        match = entry.fullmatch(line)
        if not match:
            raise ValueError(f"unexpected APT plan line: {line!r}")
        archives.append((match[1], match[3], int(match[2])))
    if not archives:
        raise ValueError("empty APT plan")
    return archives


def fill(destination: Path, docker: str = "docker") -> dict[str, object]:
    inputs = RecipeInputs(RECIPE.read_text())
    if not destination.is_absolute():
        raise ValueError("destination must be absolute")
    destination.mkdir(mode=0o755)
    root = destination / inputs.snapshot
    fill_indexes(root, inputs)
    archives = plan_archives(destination, inputs, docker)
    for path, digest, size in archives:
        local = root / urllib.parse.unquote(path)
        if not local.resolve().is_relative_to(root.resolve()):
            raise ValueError(f"unsafe archive path: {path}")
        fetch(f"{SNAPSHOT_URL}/{inputs.snapshot}/{path}", local, digest, size)
    total = sum(path.stat().st_size for path in destination.rglob("*") if path.is_file())
    return {"snapshot": inputs.snapshot, "archives": len(archives), "bytes": total}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, required=True, help="new directory to fill")
    args = parser.parse_args()
    print(json.dumps(fill(args.dest.absolute()), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

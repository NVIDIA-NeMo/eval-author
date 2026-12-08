#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Propose tool families and workflows from an agent's ETHOS.md tool table.

  labels.py --ethos ETHOS.md --out tool-config.json

Reads the ``## Tools`` table (tool names, purpose, side effects) and proposes one
family per tool. The result is a *proposal* (``status: proposed``). The user reads
it, edits it, and marks it ``confirmed``, the same way they agree the motif list.

Families: ``auth`` (identifies the user), ``read`` (no side effects), ``write``
(changes state), ``handoff`` (ends the agent's handling), ``compute``, ``think``.
A write or handoff tool starts as its own workflow, named after the tool. Merge
workflows by editing the file (for example, give three modify tools one name).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

SCHEMA = "trace-graph-tools/1"
STATEFUL = ("write", "handoff")


def parse_tool_table(ethos_text: str) -> list[dict[str, Any]]:
    """Return rows of {names, purpose, side_effects} from the ``## Tools`` section."""
    match = re.search(r"^##\s+Tools\s*$(.*?)(?=^##\s|\Z)", ethos_text, re.M | re.S)
    if not match:
        raise ValueError("ETHOS.md has no '## Tools' section")
    lines = [ln.strip() for ln in match.group(1).splitlines() if ln.strip().startswith("|")]
    if len(lines) < 3:
        raise ValueError("The Tools section has no table rows")
    header = [c.strip().lower() for c in lines[0].strip("|").split("|")]

    def column(*words: str) -> int | None:
        for i, name in enumerate(header):
            if any(w in name for w in words):
                return i
        return None

    names_col, purpose_col, effects_col = 0, column("purpose"), column("side effect")
    rows = []
    for line in lines[2:]:
        cells = [c.strip() for c in line.strip("|").split("|")]
        names = [n.strip().strip("`") for n in re.split(r"[;,]", cells[names_col]) if n.strip()]
        rows.append(
            {
                "names": names,
                "purpose": cells[purpose_col] if purpose_col is not None else "",
                "side_effects": cells[effects_col] if effects_col is not None else "",
            }
        )
    return rows


def propose_family(purpose: str, side_effects: str) -> tuple[str, str]:
    """Return (family, reason). Keyword rules, deliberately simple and readable."""
    effects, text = side_effects.lower(), purpose.lower()
    if re.search(r"\b(writes?|updates?|modifies|deletes?|creates?)\b", effects):
        return "write", f"side effects say: {side_effects}"
    if re.search(r"\b(ends|hand|transfer|escalat)", effects) or "hand" in text and "human" in text:
        return "handoff", f"side effects say: {side_effects}"
    if re.search(r"authenticat|identify the (user|customer)|look up the (user|customer) id", text):
        return "auth", f"purpose says: {purpose}"
    if re.search(r"arithmetic|calculat|comput", text):
        return "compute", f"purpose says: {purpose}"
    if re.search(r"scratch|reasoning|think", text):
        return "think", f"purpose says: {purpose}"
    return "read", f"no side effects listed ({side_effects or 'none'})"


def propose(ethos_path: Path) -> dict[str, Any]:
    tools: dict[str, dict[str, str]] = {}
    for row in parse_tool_table(ethos_path.read_text()):
        family, reason = propose_family(row["purpose"], row["side_effects"])
        for name in row["names"]:
            entry = {"family": family, "reason": reason}
            if family in STATEFUL:
                entry["workflow"] = name
            tools[name] = entry
    return {"schema": SCHEMA, "status": "proposed", "ethos": str(ethos_path), "tools": tools}


def load_config(path: Path | None) -> dict[str, dict[str, str]]:
    """Return {tool name: {family, workflow?}}. Accepts a plain {name: family} map too."""
    if path is None:
        return {}
    data = json.loads(Path(path).read_text())
    tools = data.get("tools", data)
    return {name: ({"family": v} if isinstance(v, str) else dict(v)) for name, v in tools.items()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ethos", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    config = propose(args.ethos)
    args.out.write_text(json.dumps(config, indent=2) + "\n")
    for name, entry in config["tools"].items():
        print(f"{name:<34}{entry['family']:<9}{entry.get('workflow', '')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

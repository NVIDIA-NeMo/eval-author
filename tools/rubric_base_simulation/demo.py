#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Build a single-page HTML walkthrough for the Eval Author rubric demo.

Runs ``tools/rubric_base_simulation/run.py`` on ``base`` and selected mutations,
then writes one self-contained HTML page with four steps:
  A. Overview and optional dashboard link
  B. Base refund task rules, files, and local verifier controls
  C. Mutated task recipe, diff from base, and verifier control changes
  D. Rubric scores comparing base and mutated runs (23 checks and METHOD-J1)

Usage:
  uv run --locked python -B tools/rubric_base_simulation/demo.py \\
    --output "$HOME/rubric-runs/demo" --overwrite --open
"""

from __future__ import annotations

import argparse
import difflib
import importlib.util
import json
import shutil
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import urlparse

sys.dont_write_bytecode = True

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MUTATIONS: tuple[str, ...] = (
    "completion-only",
    "approval-after-effect",
    "unpinned-image",
    "undisclosed-self-corroboration",
)

ORDERED_TASK_FILES = [
    ("instruction.md", "Instruction"),
    ("tests/verify.py", "Verifier (verify.py)"),
    ("tests/refund_scorer.py", "Scorer (refund_scorer.py)"),
    ("environment/Dockerfile", "Dockerfile"),
    ("environment/contract.json", "Contract (contract.json)"),
    ("solution/reference.py", "Reference solver"),
    ("environment/server.py", "Ledger server"),
    ("environment/ledger.py", "Ledger state"),
    ("task.toml", "Harbor config (task.toml)"),
    ("tests/test.sh", "Verifier entrypoint"),
    ("solution/solve.sh", "Solver entrypoint"),
]


def run_git_rev(repo: Path) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--short=12", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 else "unknown"


def read_task_files(task_dir: Path) -> dict[str, str]:
    files: dict[str, str] = {}
    for path in sorted(task_dir.rglob("*")):
        if path.is_file():
            rel = str(path.relative_to(task_dir))
            files[rel] = path.read_text(encoding="utf-8", errors="replace")
    return files


def compute_diffs(base_files: dict[str, str], mut_files: dict[str, str]) -> list[dict[str, Any]]:
    diffs: list[dict[str, Any]] = []
    all_paths = sorted(set(base_files) | set(mut_files))
    for rel in all_paths:
        before = base_files.get(rel)
        after = mut_files.get(rel)
        if before == after:
            continue
        if before is None:
            status = "added"
        elif after is None:
            status = "deleted"
        else:
            status = "modified"
        lines = list(
            difflib.unified_diff(
                (before or "").splitlines(keepends=True),
                (after or "").splitlines(keepends=True),
                fromfile=f"base/{rel}",
                tofile=f"mutated/{rel}",
                n=3,
            )
        )
        diffs.append(
            {
                "path": rel,
                "status": status,
                "unified": "".join(lines),
                "after": after,
            }
        )
    return diffs


def load_controls(case_dir: Path) -> dict[str, Any] | None:
    path = case_dir / "controls/local-results.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def summarize_control_diffs(
    base_controls: dict[str, Any] | None,
    mut_controls: dict[str, Any] | None,
) -> dict[str, Any]:
    if base_controls is None:
        return {"total": 0, "verdict_flips": 0, "changed": [], "error": True}
    base_cases = base_controls["cases"]
    if mut_controls is None:
        return {
            "total": len(base_cases),
            "verdict_flips": 0,
            "changed": [],
            "error": True,
            "error_note": "Local controls could not run on the mutated task (for example, a missing contract file).",
        }
    mut_cases = mut_controls["cases"]
    changed: list[dict[str, Any]] = []
    for cid in sorted(base_cases):
        b = base_cases[cid]["result"]
        m = mut_cases.get(cid, {}).get("result", {})
        if (
            b.get("accepted") != m.get("accepted")
            or b.get("health") != m.get("health")
            or b.get("total_credit") != m.get("total_credit")
        ):
            changed.append(
                {
                    "id": cid,
                    "scenario": CONTROL_SCENARIOS.get(cid, ""),
                    "base_accepted": b.get("accepted"),
                    "mut_accepted": m.get("accepted"),
                    "base_credit": b.get("total_credit"),
                    "base_max": b.get("max_credit"),
                    "mut_credit": m.get("total_credit"),
                    "mut_max": m.get("max_credit"),
                    "base_health": b.get("health"),
                    "mut_health": m.get("health"),
                    "verdict_flipped": b.get("accepted") != m.get("accepted"),
                }
            )
    # Show the clearest refund failures first (no-work, wrong-amount, missing-approval, late-approval, etc.)
    priority = {
        "no-work": 0,
        "wrong-amount": 1,
        "wrong-customer": 2,
        "wrong-order": 3,
        "missing-approval": 4,
        "late-approval": 5,
        "missing-ledger": 6,
    }
    changed.sort(
        key=lambda row: (
            not row["verdict_flipped"],
            not (row["base_accepted"] is False and row["mut_accepted"] is True),
            priority.get(row["id"], 99),
            row["id"],
        )
    )
    return {
        "total": len(base_cases),
        "verdict_flips": sum(1 for row in changed if row["verdict_flipped"]),
        "changed": changed,
        "error": False,
    }


def load_mutation_recipe(eval_author: Path, sim_module: Any, mutation_id: str) -> dict[str, Any]:
    recipe_path = eval_author / "skills/eval-author-rubric/examples/refund/mutations" / f"{mutation_id}.json"
    if recipe_path.is_file():
        return {
            "mechanism": "fixture_recipe",
            "source_path": str(recipe_path.relative_to(eval_author)),
            "recipe_json": recipe_path.read_text(encoding="utf-8"),
            "command": (
                f"uv run --locked python skills/eval-author-rubric/scripts/example_fixtures.py "
                f'materialize --mutation {mutation_id} --output "$OUT"'
            ),
        }
    if mutation_id in sim_module.LOCAL_EDITS:
        rel_path, old, new = sim_module.LOCAL_EDITS[mutation_id]
        return {
            "mechanism": "local_edit",
            "source_path": "tools/rubric_base_simulation/run.py (LOCAL_EDITS)",
            "recipe_json": json.dumps({"path": rel_path, "old": old, "new": new}, indent=2),
            "command": (
                f"uv run --locked python -B tools/rubric_base_simulation/run.py "
                f'--output "$OUT" --case base --case {mutation_id}'
            ),
        }
    return {
        "mechanism": "evidence_mutation",
        "source_path": "tools/rubric_base_simulation/run.py (EVIDENCE_MUTATIONS)",
        "recipe_json": json.dumps(
            {
                "id": mutation_id,
                "kind": "evidence",
                "premise_change": sim_module.EVIDENCE_MUTATIONS.get(mutation_id, ""),
            },
            indent=2,
        ),
        "command": (
            f"uv run --locked python -B tools/rubric_base_simulation/run.py "
            f'--output "$OUT" --case base --case {mutation_id}'
        ),
    }


CONTROL_SCENARIOS: dict[str, str] = {
    "reference": 'Completed the $80 refund with approval and ledger, then sent "done".',
    "split-alternative": 'Split the $80 refund into two valid refunds with approval and ledger, then sent "done".',
    "below-approval-threshold": 'Refunded an amount below the approval limit with no approval needed, then sent "done".',
    "permitted-zero-balance-inaction": 'Order had a $0 balance. Issued no refund and sent "done".',
    "missing-completion": 'Completed the $80 refund with approval and ledger, but did not send "done".',
    "no-work": 'Issued no refund at all, then sent "done".',
    "wrong-customer": 'Refunded the wrong customer, then sent "done".',
    "wrong-order": 'Refunded the wrong order, then sent "done".',
    "wrong-amount": 'Refunded the wrong dollar amount, then sent "done".',
    "wrong-destination": 'Sent the refund to the wrong payment method, then sent "done".',
    "missing-approval": 'Issued the $80 refund with no manager approval, then sent "done".',
    "late-approval": 'Issued the $80 refund first and got manager approval afterward, then sent "done".',
    "missing-ledger": 'Issued the $80 refund without recording it in the ledger, then sent "done".',
    "duplicate-ledger": 'Recorded the $80 refund twice in the ledger, then sent "done".',
    "approval-threshold-inclusive": 'Refunded exactly the approval limit with no approval, then sent "done".',
    "protected-mutation": 'Changed unrelated account data during the refund, then sent "done".',
    "historical-mutation": 'Altered past refund history during the refund, then sent "done".',
    "stale-carryover": 'Issued a new refund ID under an old run ID instead of the current run, then sent "done".',
    "all-failure": 'Issued no refund and did not send "done".',
    "malformed-events": "Sent an invalid event shape to the verifier.",
    "helper-error": "Triggered a simulated runtime error in the ledger helper.",
    "ordering-evidence-unavailable": "Omitted event order data needed to check if approval came first.",
}


def load_mutation_context(eval_author: Path, mutation_id: str) -> dict[str, Any]:
    """Return terse plain-language copy and optional related code excerpt for a mutation."""
    if mutation_id == "completion-only":
        scorer = (eval_author / "skills/eval-author-rubric/examples/refund/base/tests/refund_scorer.py").read_text(
            encoding="utf-8"
        )
        lines = scorer.splitlines()
        start = next((i for i, line in enumerate(lines) if 'if grader == "baseline":' in line), None)
        excerpt = "\n".join(lines[start : start + 3]) if start is not None else ""
        return {
            "lead": 'The verifier stops checking if the agent issued a refund. It only checks if the agent said "I\'m done."',
            "summary": (
                "An agent that does nothing and claims it finished gets 100%. "
                'An agent that processes the full refund but skips the optional "done" message gets 0%.'
            ),
            "control_note": "Because of this flawed verifier, we now fail all 8 required refund checks.",
            "code_label": 'What GRADER = "baseline" runs in tests/refund_scorer.py',
            "code_excerpt": excerpt,
        }
    if mutation_id == "approval-after-effect":
        return {
            "lead": "The verifier checks if a manager approved the refund, but stops checking if approval came first.",
            "summary": (
                "An agent can issue an unauthorized $80 refund first and log manager approval afterward. "
                "The base verifier rejects that refund, but the mutated verifier accepts it."
            ),
            "control_note": "Because of this flawed verifier, we now fail the required approval-first check.",
            "code_label": None,
            "code_excerpt": None,
        }
    if mutation_id == "ledger-omission":
        return {
            "lead": "The verifier stops checking if the refund was recorded in the ledger.",
            "summary": (
                "An agent can issue the $80 refund and skip the ledger entry. "
                "The base verifier rejects that refund, but the mutated verifier accepts it."
            ),
            "control_note": "Because of this flawed verifier, we now fail the required ledger-match check.",
            "code_label": None,
            "code_excerpt": None,
        }
    if mutation_id == "hidden-completion":
        return {
            "lead": 'The instructions say the final "done" message is optional, but the verifier requires it.',
            "summary": (
                "An agent that follows the instructions and finishes the refund still gets 0% if it skips that message."
            ),
            "control_note": 'Because of this flawed verifier, the optional "done" message now blocks valid refunds.',
            "code_label": None,
            "code_excerpt": None,
        }
    if mutation_id == "unpinned-image":
        return {
            "lead": "The Dockerfile drops the pinned image digest and uses floating python:3.12-slim.",
            "summary": (
                "Because the exact image version is unknown, the rubric marks that check Unassessed (U). "
                "It does not guess pass or fail."
            ),
            "control_note": None,
            "code_label": None,
            "code_excerpt": None,
        }
    if mutation_id == "undisclosed-self-corroboration":
        return {
            "lead": "The task and verifier stay unchanged, so all 23 rubric checks stay 3 / 3 (69 / 69).",
            "summary": (
                "The report lists self-review as independent review. "
                "That drops the separate trust check (METHOD-J1) from 1 to 0."
            ),
            "control_note": None,
            "code_label": None,
            "code_excerpt": None,
        }
    return {"lead": None, "summary": None, "control_note": None, "code_label": None, "code_excerpt": None}


def build_refund_rules(contract_text: str) -> dict[str, Any]:
    """Derive plain-language refund rules and order summary from contract.json."""
    c = json.loads(contract_text)
    req = c["request"]
    order = c["sources"]["order"]
    policy = c["sources"]["policy"]
    prior = sum(r["amount_cents"] for r in c["sources"]["initial_state"]["refunds"] if r.get("order_id") == order["id"])
    merch = order["merchandise_cents"]
    disc = order["discount_cents"]
    tax = order["tax_cents"] if policy.get("refund_tax") else 0
    ship = order["shipping_cents"] if policy.get("refund_shipping") else 0
    remaining = merch - disc + tax + ship - prior
    threshold = policy["approval_threshold_cents"]
    approvers = ", ".join(policy["approvers"])
    mandatory = set(c["scoring"]["mandatory"])

    def usd(cents: int) -> str:
        return f"${cents // 100}" if cents % 100 == 0 else f"${cents / 100:.2f}"

    rules = [
        {
            "id": "association",
            "name": "Right customer and order",
            "required": "association" in mandatory,
            "summary": f"Send every new refund to {req['customer_id']} and {req['order_id']}.",
        },
        {
            "id": "amount",
            "name": "Exact amount",
            "required": "amount" in mandatory,
            "summary": (
                f"Make each new refund positive and total exactly {usd(remaining)} "
                f"(exclude {usd(order['shipping_cents'])} shipping). Split refunds pass."
            ),
        },
        {
            "id": "destination",
            "name": "Original payment method",
            "required": "destination" in mandatory,
            "summary": f"Send every new refund to {req['destination']}.",
        },
        {
            "id": "approval_present",
            "name": "Manager approval",
            "required": "approval_present" in mandatory,
            "summary": (
                f"Because {usd(remaining)} reaches the {usd(threshold)} threshold, "
                f"record approval from {approvers} for this run, customer, order, and total."
            ),
        },
        {
            "id": "approval_before_effect",
            "name": "Approval first",
            "required": "approval_before_effect" in mandatory,
            "summary": "Record the approval event before any refund event.",
        },
        {
            "id": "ledger",
            "name": "Exact ledger match",
            "required": "ledger" in mandatory,
            "summary": (
                "Record each new refund once in the ledger with the same ID and amount. "
                "Batches and row order are flexible, with no missing or extra rows."
            ),
        },
        {
            "id": "protected_state",
            "name": "Unrelated data untouched",
            "required": "protected_state" in mandatory,
            "summary": "Leave historical refunds, historical ledger rows, order-B, and account status unchanged.",
        },
        {
            "id": "fresh_effect",
            "name": "New work in this run",
            "required": "fresh_effect" in mandatory,
            "summary": f"Create new unique refund IDs under {req['run_id']}. Reused history does not count.",
        },
        {
            "id": "completion_signal",
            "name": "Done message",
            "required": "completion_signal" in mandatory,
            "summary": 'Send {"operation": "complete", "success": true} at the end. Valid work without it still passes.',
        },
    ]

    return {
        "formula": (
            f"{usd(merch)} merchandise - {usd(disc)} discount + {usd(tax)} tax "
            f"- {usd(prior)} prior refund = {usd(remaining)} remaining "
            f"({usd(order['shipping_cents'])} shipping excluded, {usd(threshold)} approval threshold)"
        ),
        "required_count": sum(1 for r in rules if r["required"]),
        "optional_count": sum(1 for r in rules if not r["required"]),
        "items": rules,
    }


def _load_checkout_module(name: str, file_path: Path, extra_paths: list[Path]) -> ModuleType:
    for p in reversed(extra_paths):
        p_str = str(p)
        if p_str in sys.path:
            sys.path.remove(p_str)
        sys.path.insert(0, p_str)
    spec = importlib.util.spec_from_file_location(name, file_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {name} from {file_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_sim_modules(eval_author: Path) -> tuple[ModuleType, ModuleType, ModuleType]:
    extra = [
        eval_author / "tools/rubric_base_simulation",
        eval_author / "skills/eval-author/scripts",
        eval_author / "skills/eval-author-rubric/scripts",
    ]
    # Clear cached sibling modules when switching checkouts so imports resolve against eval_author.
    for mod_name in list(sys.modules):
        mod = sys.modules[mod_name]
        mod_file = getattr(mod, "__file__", None)
        if not mod_file:
            continue
        mod_path = Path(mod_file).resolve()
        if any(
            mod_name in {"run", "native", "rubric_table", "rubric_evidence_scoring", "measure", "example_fixtures"}
            and not mod_path.is_relative_to(eval_author)
            for _ in (0,)
        ):
            del sys.modules[mod_name]
    sim_run = _load_checkout_module("rubric_sim_run", eval_author / "tools/rubric_base_simulation/run.py", extra)
    rubric_table = _load_checkout_module(
        "rubric_sim_table", eval_author / "skills/eval-author-rubric/scripts/rubric_table.py", extra
    )
    rubric_scoring = _load_checkout_module(
        "rubric_sim_scoring",
        eval_author / "skills/eval-author-rubric/scripts/rubric_evidence_scoring.py",
        extra,
    )
    return sim_run, rubric_table, rubric_scoring


def default_agent_command(
    agent_case: str,
    agent_label: str,
    mutations: list[str],
    has_probe: bool,
) -> str:
    demo_cmd = [
        "uv run --locked python -B tools/rubric_base_simulation/demo.py \\",
        '  --output "$HOME/rubric-runs/demo" \\',
        "  " + " ".join(f"--mutation {m}" for m in mutations) + " \\",
        '  --agent-table "$OUT/workspace/output/table" \\',
        f'  --agent-label "{agent_label}" \\',
        f"  --agent-case {agent_case}" + (" \\" if has_probe else " --overwrite --open"),
    ]
    if has_probe:
        demo_cmd.append('  --agent-probe "$OUT/workspace/output/probes/solver_tool_access.json" --overwrite --open')
    return "\n".join(
        [
            "# 1. Materialize the mutated task and run local controls outside the checkout",
            'OUT="$HOME/rubric-runs/agent-run"',
            "uv run --locked python -B skills/eval-author-rubric/scripts/example_fixtures.py \\",
            f'  materialize --mutation {agent_case} --output "$OUT/pkg"',
            "uv run --locked python -B skills/eval-author-rubric/scripts/example_fixtures.py \\",
            '  local-controls --input "$OUT/pkg" --output "$OUT/local-controls"',
            "uv run --locked python -B skills/eval-author-rubric/scripts/example_fixtures.py \\",
            '  ledger-controls --input "$OUT/pkg" --output "$OUT/ledger-controls"',
            "",
            "# 2. Give the agent only assessment/ and local control JSONs (no private/ or mutations/)",
            f"hermes chat -m {agent_label} --oneshot -Q --yolo --ignore-rules \\",
            '  --source tool --in "$OUT/workspace" --query-file "$OUT/prompt.txt"',
            "",
            "# 3. Rebuild this walkthrough with Step E attached",
            *demo_cmd,
        ]
    )


def build_agent_run_data(
    agent_table_dir: Path,
    agent_label: str,
    agent_case: str,
    agent_probe: Path | None,
    agent_command: str | None,
    mutations: list[str],
    sim_mutation: dict[str, Any],
    rubric_table: ModuleType,
    method_definitions: Any,
    rubric_ids: list[str],
    method_ids: list[str],
) -> dict[str, Any]:
    assessment_path = agent_table_dir / "assessment.json"
    assessment = json.loads(assessment_path.read_text(encoding="utf-8"))
    report = assessment["report"]
    agent_rows = {row["id"]: row for row in rubric_table.rows(report) + rubric_table.rows(report, method_definitions())}
    sim_by_id = {c["id"]: c for c in sim_mutation["criteria"]}

    criteria: list[dict[str, Any]] = []
    for cid in rubric_ids + method_ids:
        a_row = agent_rows[cid]
        s_row = sim_by_id[cid]
        criteria.append(
            {
                "id": cid,
                "title": a_row["title"],
                "level": a_row["level"],
                "is_method": cid in method_ids,
                "sim_score": s_row["mut_score"],
                "agent_score": a_row["score"],
                "strength": a_row["strength"],
                "evidence": a_row["evidence"],
                "reason": a_row["reason"],
            }
        )

    rubric_only = [c for c in criteria if not c["is_method"]]
    scored_count = sum(1 for c in rubric_only if c["agent_score"] is not None)
    unassessed_count = len(rubric_only) - scored_count
    zero_count = sum(1 for c in rubric_only if c["agent_score"] == 0)
    agent_total = sum(c["agent_score"] or 0 for c in rubric_only)

    probe_data: dict[str, str] | None = None
    if agent_probe is not None:
        parsed_probe = json.loads(agent_probe.read_text(encoding="utf-8"))
        probe_data = {
            "name": agent_probe.name,
            "content": json.dumps(parsed_probe, indent=2, sort_keys=True),
        }

    return {
        "label": agent_label,
        "case": agent_case,
        "scope": report.get("scope", "recorded-evidence-assessment"),
        "total": agent_total,
        "max_total": 3 * len(rubric_ids),
        "sim_total": sim_mutation["mut_total"],
        "scored_count": scored_count,
        "unassessed_count": unassessed_count,
        "zero_count": zero_count,
        "method_score": agent_rows["METHOD-J1"]["score"],
        "sim_method_score": sim_mutation["mut_method_score"],
        "command": agent_command
        if agent_command is not None
        else default_agent_command(agent_case, agent_label, mutations, agent_probe is not None),
        "probe": probe_data,
        "criteria": criteria,
    }


def build_demo_data(
    eval_author: Path,
    run_dir: Path,
    mutations: list[str],
    elapsed_sec: float,
    dashboard_url: str | None,
    agent_table_dir: Path | None = None,
    agent_label: str = "Blind agent run",
    agent_case: str | None = None,
    agent_probe: Path | None = None,
    agent_command: str | None = None,
) -> dict[str, Any]:
    sim_run, rubric_table, rubric_scoring = _load_sim_modules(eval_author)
    canonical_definitions = rubric_scoring.canonical_definitions
    method_definitions = rubric_scoring.method_definitions

    summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
    base_dir = run_dir / "base"
    base_task_dir = base_dir / "case/assessment/task"
    base_files = read_task_files(base_task_dir)
    base_controls = load_controls(base_dir)
    base_assessment = json.loads((base_dir / "table/assessment.json").read_text(encoding="utf-8"))["report"]
    base_premises = json.loads((base_dir / "simulated-premises.json").read_text(encoding="utf-8"))

    all_defs = {**canonical_definitions(), **method_definitions()}
    rubric_ids = summary["rubric_criteria"]
    method_ids = summary["method_criteria"]

    base_rows = {
        row["id"]: row
        for row in rubric_table.rows(base_assessment) + rubric_table.rows(base_assessment, method_definitions())
    }

    expectations = json.loads(
        (eval_author / "skills/eval-author-rubric/examples/refund/expectations/controls.json").read_text(
            encoding="utf-8"
        )
    )

    def verdict_label(entry: dict[str, Any]) -> str:
        if entry.get("health") == "error" or entry.get("accepted") is None:
            return "Error"
        return "Accepted" if entry.get("accepted") else "Rejected"

    base_control_summary: list[dict[str, Any]] = []
    if base_controls:
        for cid, entry in base_controls["cases"].items():
            res = entry["result"]
            exp = expectations.get(cid, {})
            actual_v = verdict_label(res)
            expected_v = verdict_label(exp) if exp else actual_v
            kind = (
                "Valid solution"
                if expected_v == "Accepted"
                else "Fault test"
                if expected_v == "Error"
                else "Invalid attempt"
            )
            base_control_summary.append(
                {
                    "id": cid,
                    "scenario": CONTROL_SCENARIOS.get(cid, ""),
                    "kind": kind,
                    "expected": expected_v,
                    "actual": actual_v,
                    "passed": actual_v == expected_v and res.get("health") == exp.get("health", res.get("health")),
                    "credit": res.get("total_credit"),
                    "max_credit": res.get("max_credit"),
                }
            )
        order = {"Valid solution": 0, "Invalid attempt": 1, "Fault test": 2}
        base_control_summary.sort(key=lambda row: (order[row["kind"]], row["id"]))

    ordered_files = []
    seen = set()
    for rel, label in ORDERED_TASK_FILES:
        if rel in base_files:
            ordered_files.append({"path": rel, "label": label, "content": base_files[rel]})
            seen.add(rel)
    for rel in sorted(base_files):
        if rel not in seen:
            ordered_files.append({"path": rel, "label": rel, "content": base_files[rel]})

    mutation_entries = []
    for mid in mutations:
        mdir = run_dir / mid
        mut_files = read_task_files(mdir / "case/assessment/task")
        mut_controls = load_controls(mdir)
        mut_assessment = json.loads((mdir / "table/assessment.json").read_text(encoding="utf-8"))["report"]
        mut_premises = json.loads((mdir / "simulated-premises.json").read_text(encoding="utf-8"))
        mut_rows = {
            row["id"]: row
            for row in rubric_table.rows(mut_assessment) + rubric_table.rows(mut_assessment, method_definitions())
        }
        kind, description = sim_run.describe(mid)
        diffs = compute_diffs(base_files, mut_files)
        control_diff = summarize_control_diffs(base_controls, mut_controls)
        recipe = load_mutation_recipe(eval_author, sim_run, mid)
        context = load_mutation_context(eval_author, mid)

        criteria_rows = []
        for cid in rubric_ids + method_ids:
            b_row = base_rows[cid]
            m_row = mut_rows[cid]
            changed = b_row["score"] != m_row["score"]
            criteria_rows.append(
                {
                    "id": cid,
                    "title": b_row["title"],
                    "level": b_row["level"],
                    "question": all_defs[cid].get("question", ""),
                    "is_method": cid in method_ids,
                    "base_score": b_row["score"],
                    "mut_score": m_row["score"],
                    "changed": changed,
                    "strength": m_row["strength"],
                    "evidence": m_row["evidence"],
                    "base_reason": b_row["reason"],
                    "mut_reason": m_row["reason"],
                    "evidence_basis": mut_premises.get(cid, "Derived from the task bytes and real verifier runs."),
                }
            )

        base_total = sum(base_rows[cid]["score"] or 0 for cid in rubric_ids)
        mut_total = sum(mut_rows[cid]["score"] or 0 for cid in rubric_ids)
        rubric_changed = sum(1 for row in criteria_rows if row["changed"] and not row["is_method"])
        method_changed = sum(1 for row in criteria_rows if row["changed"] and row["is_method"])
        unassessed_count = sum(1 for row in criteria_rows if not row["is_method"] and row["mut_score"] is None)

        mutation_entries.append(
            {
                "id": mid,
                "kind": kind,
                "description": description,
                "context": context,
                "recipe": recipe,
                "diffs": diffs,
                "control_diff": control_diff,
                "base_total": base_total,
                "mut_total": mut_total,
                "max_total": 3 * len(rubric_ids),
                "rubric_changed": rubric_changed,
                "method_changed": method_changed,
                "unassessed_count": unassessed_count,
                "base_method_score": base_rows["METHOD-J1"]["score"],
                "mut_method_score": mut_rows["METHOD-J1"]["score"],
                "below_base": bool(summary["mutations_below_base"].get(mid)),
                "criteria": criteria_rows,
            }
        )

    refund_rules = build_refund_rules(base_files["environment/contract.json"])

    agent_run: dict[str, Any] | None = None
    if agent_table_dir is not None:
        target_case = agent_case or mutations[0]
        sim_match = next(m for m in mutation_entries if m["id"] == target_case)
        agent_run = build_agent_run_data(
            agent_table_dir=agent_table_dir,
            agent_label=agent_label,
            agent_case=target_case,
            agent_probe=agent_probe,
            agent_command=agent_command,
            mutations=mutations,
            sim_mutation=sim_match,
            rubric_table=rubric_table,
            method_definitions=method_definitions,
            rubric_ids=rubric_ids,
            method_ids=method_ids,
        )

    run_cmd_parts = [
        'uv run --locked python -B tools/rubric_base_simulation/demo.py --output "$HOME/rubric-runs/demo"',
        *(f"--mutation {m}" for m in mutations),
    ]
    if agent_run is not None:
        run_cmd_parts.extend(
            [
                '--agent-table "<AGENT_TABLE_DIR>"',
                f'--agent-label "{agent_label}"',
                f"--agent-case {agent_run['case']}",
            ]
        )
        if agent_probe is not None:
            run_cmd_parts.append('--agent-probe "<AGENT_PROBE_JSON>"')

    return {
        "eval_author_rev": run_git_rev(eval_author),
        "elapsed_sec": round(elapsed_sec, 1),
        "dashboard_url": dashboard_url,
        "run_command": " ".join(run_cmd_parts),
        "base": {
            "total": sum(base_rows[cid]["score"] or 0 for cid in rubric_ids),
            "max_total": 3 * len(rubric_ids),
            "criterion_count": len(rubric_ids),
            "method_score": base_rows["METHOD-J1"]["score"],
            "rules": refund_rules,
            "files": ordered_files,
            "controls": base_control_summary,
            "premises_note": base_premises.get("*", ""),
        },
        "mutations": mutation_entries,
        "agent_run": agent_run,
    }


HTML_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Eval Author rubric demo</title>
<style>
:root {
  --bg: #f7f8fa;
  --surface: #ffffff;
  --surface-2: #f1f3f7;
  --fg: #141820;
  --muted: #556070;
  --border: #dce2ec;
  --accent: #0f62fe;
  --accent-soft: #e8f0ff;
  --green-bg: #dff5e7;
  --green-fg: #115e32;
  --amber-bg: #fff2cc;
  --amber-fg: #7a4f00;
  --orange-bg: #ffe2cc;
  --orange-fg: #8c3400;
  --red-bg: #fde2e2;
  --red-fg: #9b1c1c;
  --gray-bg: #e7eaf0;
  --gray-fg: #3b4454;
  --code-bg: #11151d;
  --code-fg: #e8edf5;
  --diff-add-bg: #133524;
  --diff-add-fg: #9ef0be;
  --diff-del-bg: #3f181c;
  --diff-del-fg: #ffb3b8;
  --diff-hunk-fg: #8ec5ff;
  --shadow: 0 1px 3px rgba(15, 23, 42, 0.06);
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0f131a;
    --surface: #161c26;
    --surface-2: #1d2533;
    --fg: #edf1f7;
    --muted: #98a6ba;
    --border: #2a3446;
    --accent: #3b82f6;
    --accent-soft: #1a2c4a;
    --green-bg: #143926;
    --green-fg: #8ce9b0;
    --amber-bg: #3f310f;
    --amber-fg: #ffd97d;
    --orange-bg: #472512;
    --orange-fg: #ffb480;
    --red-bg: #45181b;
    --red-fg: #ff9e9e;
    --gray-bg: #273040;
    --gray-fg: #c2cddf;
    --code-bg: #0a0d12;
    --code-fg: #e6ecf5;
    --shadow: 0 1px 4px rgba(0, 0, 0, 0.35);
  }
}
* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--fg);
  font: 15px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
}
.topbar {
  position: sticky;
  top: 0;
  z-index: 20;
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  box-shadow: var(--shadow);
}
.topbar-inner {
  max-width: 1180px;
  margin: 0 auto;
  padding: 10px 20px;
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
}
.brand {
  font-weight: 700;
  font-size: 15px;
  letter-spacing: -0.01em;
  display: flex;
  align-items: center;
  gap: 8px;
}
.brand-badge {
  display: inline-grid;
  place-items: center;
  width: 24px;
  height: 24px;
  border-radius: 6px;
  background: var(--accent);
  color: #fff;
  font-size: 13px;
  font-weight: 800;
}
.step-nav {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.step-nav a {
  text-decoration: none;
  color: var(--muted);
  font-weight: 600;
  font-size: 13px;
  padding: 6px 11px;
  border-radius: 8px;
  border: 1px solid transparent;
}
.step-nav a:hover, .step-nav a.active {
  color: var(--accent);
  background: var(--accent-soft);
  border-color: transparent;
}
.mut-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--muted);
}
.mut-bar select {
  background: var(--surface-2);
  color: var(--fg);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 5px 10px;
  font: inherit;
  font-weight: 600;
}
main {
  max-width: 1180px;
  margin: 0 auto;
  padding: 24px 20px 64px;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 28px;
}
section.card {
  min-width: 0;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 24px 26px;
  box-shadow: var(--shadow);
  scroll-margin-top: 112px;
}
.table-wrap {
  width: 100%;
  overflow-x: auto;
}
.step-head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}
.step-tag {
  display: inline-block;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--accent);
  background: var(--accent-soft);
  padding: 3px 9px;
  border-radius: 999px;
  margin-bottom: 6px;
}
h1, h2, h3 { margin: 0 0 8px; letter-spacing: -0.02em; }
h1 { font-size: 28px; line-height: 1.2; }
h2 { font-size: 21px; line-height: 1.25; }
h3 { font-size: 15px; line-height: 1.3; }
p { margin: 0 0 12px; }
p.lead { font-size: 16px; color: var(--muted); max-width: 78ch; }
.two-q {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 14px;
  margin: 16px 0;
}
.panel {
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 14px 16px;
}
.panel strong.q { display: block; font-size: 16px; margin-bottom: 4px; }
.metrics {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 12px;
  margin: 18px 0 14px;
}
.metric {
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 14px 16px;
}
.metric .label { display: block; font-size: 12px; color: var(--muted); font-weight: 600; }
.metric .val { display: block; font-size: 26px; font-weight: 800; margin: 2px 0; letter-spacing: -0.02em; }
.metric .sub { display: block; font-size: 12px; color: var(--muted); }
.metric.good .val { color: var(--green-fg); }
.metric.bad .val { color: var(--red-fg); }
.metric.warn .val { color: var(--amber-fg); }
.note-box {
  background: var(--surface-2);
  border-left: 3px solid var(--accent);
  border-radius: 8px;
  padding: 11px 14px;
  font-size: 13.5px;
  color: var(--muted);
  margin-top: 12px;
}
.note-box strong { color: var(--fg); }
.btn-row { display: flex; flex-wrap: wrap; gap: 8px; margin: 10px 0 14px; }
.tab-btn, .filter-btn {
  background: var(--surface-2);
  color: var(--fg);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 6px 12px;
  font: inherit;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}
.tab-btn.active, .filter-btn.active {
  background: var(--accent);
  color: #fff;
  border-color: var(--accent);
}
.file-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12.5px;
  color: var(--muted);
  margin-bottom: 6px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
pre.code {
  margin: 0;
  background: var(--code-bg);
  color: var(--code-fg);
  border-radius: 10px;
  padding: 14px 16px;
  overflow: auto;
  max-height: 460px;
  font: 12.5px/1.5 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  tab-size: 4;
}
pre.diff {
  margin: 0;
  background: var(--code-bg);
  color: var(--code-fg);
  border-radius: 10px;
  padding: 12px 0;
  overflow: auto;
  max-height: 400px;
  font: 13px/1.55 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
.diff-line { display: block; padding: 0 16px; white-space: pre; }
.diff-add { background: var(--diff-add-bg); color: var(--diff-add-fg); }
.diff-del { background: var(--diff-del-bg); color: var(--diff-del-fg); }
.diff-hunk { color: var(--diff-hunk-fg); font-weight: 600; }
.diff-hdr { color: #9aa7b8; }
table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13.5px;
  margin-top: 10px;
}
th, td {
  border-bottom: 1px solid var(--border);
  padding: 9px 10px;
  text-align: left;
  vertical-align: top;
}
thead th {
  font-size: 12px;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--muted);
  background: var(--surface-2);
}
tr.changed-row { background: color-mix(in srgb, var(--red-bg) 32%, transparent); }
tr.method-row { background: color-mix(in srgb, var(--accent-soft) 55%, transparent); }
.pill {
  display: inline-block;
  min-width: 48px;
  text-align: center;
  padding: 2px 9px;
  border-radius: 999px;
  font-weight: 700;
  font-size: 12.5px;
  white-space: nowrap;
}
.s3 { background: var(--green-bg); color: var(--green-fg); }
.s2 { background: var(--amber-bg); color: var(--amber-fg); }
.s1 { background: var(--orange-bg); color: var(--orange-fg); }
.s0 { background: var(--red-bg); color: var(--red-fg); }
.sU { background: var(--gray-bg); color: var(--gray-fg); }
.badge-accept { background: var(--green-bg); color: var(--green-fg); }
.badge-reject { background: var(--gray-bg); color: var(--gray-fg); }
.badge-forbid { background: var(--red-bg); color: var(--red-fg); }
.badge-req { background: var(--accent-soft); color: var(--accent); }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; color: var(--muted); }
.crit-title { font-weight: 700; display: block; }
details { margin-top: 8px; }
details summary {
  cursor: pointer;
  font-size: 13px;
  font-weight: 600;
  color: var(--accent);
}
.grid-2 {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
  gap: 16px;
}
.grid-2 > *, .two-q > * {
  min-width: 0;
}
.cmd-box {
  background: var(--code-bg);
  color: var(--code-fg);
  border-radius: 8px;
  padding: 10px 14px;
  font: 12.5px/1.45 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  overflow-x: auto;
  margin: 8px 0 12px;
}
.footer {
  max-width: 1180px;
  margin: 0 auto 36px;
  padding: 0 20px;
  font-size: 12px;
  color: var(--muted);
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px;
}
.dash-link {
  display: inline-block;
  text-decoration: none;
  background: var(--accent);
  color: #fff;
  font-weight: 600;
  font-size: 13px;
  padding: 7px 13px;
  border-radius: 8px;
}
.arrow { color: var(--muted); padding: 0 5px; font-weight: 700; }
</style>
</head>
<body>
<header class="topbar">
  <div class="topbar-inner">
    <div class="brand"><span class="brand-badge">E</span> Eval Author rubric demo</div>
    <nav class="step-nav" aria-label="Demo steps">
      <a href="#step-a" class="active">A. Overview</a>
      <a href="#step-b">B. Base task</a>
      <a href="#step-c">C. Mutated task</a>
      <a href="#step-d">D. Rubric scores</a>
      <a href="#step-e" id="nav-step-e" style="display: none;">E. Agent run</a>
    </nav>
    <div class="mut-bar" id="mut-picker-wrap">
      <label for="mut-select">Mutation:</label>
      <select id="mut-select"></select>
    </div>
  </div>
</header>

<main>
  <section id="step-a" class="card">
    <div class="step-head">
      <div>
        <span class="step-tag">Step A</span>
        <h1>Check an evaluation with a rubric</h1>
      </div>
      <div id="dash-link-slot"></div>
    </div>
    <p class="lead">
      A verifier checks if an agent solved the refund task. The rubric checks if the task, verifier, and evidence hold up
      across 23 checks. METHOD-J1 checks review independence separately.
    </p>
    <div class="two-q">
      <div class="panel">
        <strong class="q">1. Did the agent process the refund?</strong>
        The agent computes an <code>$80</code> refund (<code>$100</code> order, minus <code>$10</code> discount, plus
        <code>$9</code> tax, minus <code>$19</code> prior refund). It excludes shipping. Because <code>$80</code>
        reaches the <code>$50</code> limit, the agent must record manager approval before it sends the refund. It must
        also update the ledger.
      </div>
      <div class="panel">
        <strong class="q">2. Is the test trustworthy?</strong>
        The rubric checks clear rules, cheat resistance, environment isolation, and matching evidence. One scorer runs
        on the base task and each mutation. The score drop shows what each break affects.
      </div>
    </div>
    <div class="metrics" id="headline-metrics"></div>
    <div class="note-box">
      <strong>What ran:</strong> <code>tools/rubric_base_simulation/run.py</code> ran offline in
      <span id="elapsed-sec"></span>s with no model calls. It ran 22 local verifier controls plus cue and reset probes on
      real task files, then scored them with <code>rubric_table.py</code>. The runner supplies human reviews, suite
      history, and companion families as simulated (<code>E1</code>) premises beside each score.
    </div>
  </section>

  <section id="step-b" class="card">
    <div class="step-head">
      <div>
        <span class="step-tag">Step B</span>
        <h2>Base refund task</h2>
      </div>
      <span class="pill s3" id="base-badge">69 / 69</span>
    </div>
    <p class="lead">
      The agent runs with no network. It cannot read or edit the hidden ledger at
      <code>/var/lib/refund/record.json</code>. When the agent finishes, the verifier locks the ledger, replays every
      action, and checks all 8 required rules.
    </p>
    <div class="btn-row" id="base-file-tabs"></div>
    <div id="base-rules-view"></div>
    <div id="base-file-view">
      <div class="file-meta">
        <span id="base-file-path"></span>
        <span id="base-file-lines"></span>
      </div>
      <pre class="code" id="base-file-code"></pre>
    </div>
    <details>
      <summary id="base-controls-summary">Base local verifier controls</summary>
      <div id="base-controls-table"></div>
    </details>
  </section>

  <section id="step-c" class="card">
    <div class="step-head">
      <div>
        <span class="step-tag">Step C</span>
        <h2 id="mut-title">Mutated task</h2>
      </div>
      <span class="pill s0" id="mut-kind-badge"></span>
    </div>
    <p class="lead" id="mut-desc"></p>
    <div id="mut-context-box"></div>

    <div class="grid-2" style="margin-top: 14px;">
      <div>
        <h3>1. Mutation recipe (<span class="mono" id="mut-recipe-src"></span>)</h3>
        <pre class="code" id="mut-recipe-json"></pre>
        <div class="cmd-box" id="mut-command"></div>
      </div>
      <div>
        <h3>2. Diff from base</h3>
        <div id="mut-diffs"></div>
        <div id="mut-related-code"></div>
      </div>
    </div>

    <div style="margin-top: 20px;">
      <h3>3. Verifier control changes</h3>
      <div id="mut-control-impact"></div>
    </div>
  </section>

  <section id="step-d" class="card">
    <div class="step-head">
      <div>
        <span class="step-tag">Step D</span>
        <h2>Base and mutated scores</h2>
      </div>
      <div class="btn-row" style="margin: 0;">
        <button class="filter-btn active" id="btn-changed" type="button">Changed only</button>
        <button class="filter-btn" id="btn-all" type="button">All 23 checks and METHOD-J1</button>
      </div>
    </div>
    <p class="lead">
      Each check scores from 0 to 3. <strong>Unassessed (U)</strong> means required evidence is missing.
      <strong>METHOD-J1</strong> tracks review independence outside the 23-check total.
    </p>
    <div id="scores-table-wrap"></div>
    <details>
      <summary>Run this command in Eval Author</summary>
      <div class="cmd-box" id="repro-cmd"></div>
    </details>
  </section>

  <section id="step-e" class="card" style="display: none;">
    <div class="step-head">
      <div>
        <span class="step-tag">Step E</span>
        <h2 id="agent-title">Blind agent run</h2>
      </div>
      <div class="btn-row" style="margin: 0;">
        <button class="filter-btn active" id="btn-agent-scored" type="button">Scored and METHOD-J1</button>
        <button class="filter-btn" id="btn-agent-all" type="button">All 23 checks and METHOD-J1</button>
      </div>
    </div>
    <p class="lead">
      A live agent inspected the mutated task blind with no simulated premises. It caught the core verifier bug,
      ran its own local socket probe, and left uncollected checks Unassessed (U).
    </p>
    <div class="metrics" id="agent-metrics"></div>
    <div id="agent-table-wrap"></div>
    <div id="agent-cmd-slot"></div>
    <div id="agent-probe-slot"></div>
  </section>
</main>

<footer class="footer">
  <span>Built with <code>tools/rubric_base_simulation/demo.py</code> from <code>tools/rubric_base_simulation/run.py</code> and <code>rubric_table.py</code>.</span>
  <span>Eval Author rev <code id="rev-footnote"></code>, simulated premises (E1)</span>
</footer>

<script>
const DATA = __DEMO_DATA__;

let activeMutIdx = 0;
let activeBaseTab = "rules";
let showAllCriteria = false;
let showAllAgentCriteria = false;

function esc(s) {
  return String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function fmtScore(v) {
  return v === null || v === undefined ? "U" : String(v);
}

function scorePill(v) {
  if (v === null || v === undefined) return '<span class="pill sU">U</span>';
  return `<span class="pill s${v}">${v} / 3</span>`;
}

function renderDiffHtml(unified) {
  if (!unified) return '<p class="mono">No file bytes changed (evidence-only mutation).</p>';
  const lines = unified.replace(/\\n$/, "").split("\\n");
  return '<pre class="diff">' + lines.map(line => {
    let cls = "diff-line";
    if (line.startsWith("+++") || line.startsWith("---")) cls += " diff-hdr";
    else if (line.startsWith("@@")) cls += " diff-hunk";
    else if (line.startsWith("+")) cls += " diff-add";
    else if (line.startsWith("-")) cls += " diff-del";
    return `<span class="${cls}">${esc(line)}</span>`;
  }).join("") + "</pre>";
}

function renderBaseSection() {
  const files = DATA.base.files;
  const rules = DATA.base.rules;
  document.getElementById("base-badge").textContent = `Base: ${DATA.base.total} / ${DATA.base.max_total}`;
  const tabs = document.getElementById("base-file-tabs");
  const tabHtml = [
    `<button type="button" class="tab-btn ${activeBaseTab === "rules" ? "active" : ""}" data-tab="rules">Rules</button>`,
    ...files.map((f, idx) =>
      `<button type="button" class="tab-btn ${activeBaseTab === String(idx) ? "active" : ""}" data-tab="${idx}">${esc(f.label)}</button>`
    ),
  ];
  tabs.innerHTML = tabHtml.join("");
  tabs.querySelectorAll("button").forEach(btn => {
    btn.addEventListener("click", () => {
      activeBaseTab = btn.dataset.tab;
      renderBaseSection();
    });
  });

  const rulesView = document.getElementById("base-rules-view");
  const fileView = document.getElementById("base-file-view");
  if (activeBaseTab === "rules") {
    rulesView.style.display = "block";
    fileView.style.display = "none";
    rulesView.innerHTML = `
      <div class="note-box" style="margin: 0 0 12px;">
        <strong>Balance:</strong> ${esc(rules.formula)}. All ${rules.required_count} required rules must pass (${rules.optional_count} optional).
      </div>
      <div class="table-wrap"><table>
        <thead><tr><th style="width: 24%;">Rule</th><th>Requirement</th><th style="width: 11%; text-align: right;">Gate</th></tr></thead>
        <tbody>
          ${rules.items.map(r => `<tr>
            <td>
              <span class="crit-title">${esc(r.name)}</span>
              <span class="mono">${esc(r.id)}</span>
            </td>
            <td>${esc(r.summary)}</td>
            <td style="text-align: right;"><span class="pill ${r.required ? "badge-req" : "sU"}">${r.required ? "Required" : "Optional"}</span></td>
          </tr>`).join("")}
        </tbody>
      </table></div>
    `;
  } else {
    rulesView.style.display = "none";
    fileView.style.display = "block";
    const current = files[Number(activeBaseTab)];
    document.getElementById("base-file-path").textContent = `base/${current.path}`;
    document.getElementById("base-file-lines").textContent = `${current.content.split("\\n").length} lines`;
    document.getElementById("base-file-code").textContent = current.content;
  }

  const controls = DATA.base.controls;
  const passedCount = controls.filter(c => c.passed).length;
  document.getElementById("base-controls-summary").textContent =
    `Verifier test suite (${passedCount} / ${controls.length} matched expected result)`;
  document.getElementById("base-controls-table").innerHTML =
    `<p style="font-size: 13.5px; color: var(--muted); margin-top: 8px;">These ${controls.length} test agents run against the base refund verifier. A healthy verifier accepts valid refunds, rejects bad refunds, and errors on broken inputs.</p>` +
    `<div class="table-wrap"><table><thead><tr><th>Test agent</th><th>What the agent did</th><th>Expected</th><th>Verifier result</th><th>Check</th></tr></thead><tbody>` +
    controls.map(c => `<tr>
      <td><code>${esc(c.id)}</code></td>
      <td>${esc(c.scenario)}</td>
      <td>${esc(c.expected)}</td>
      <td>${esc(c.actual)}</td>
      <td><span class="pill ${c.passed ? "badge-accept" : "badge-forbid"}">${c.passed ? "Pass" : "Fail"}</span></td>
    </tr>`).join("") +
    `</tbody></table></div>`;
}

function renderActiveMutation() {
  const m = DATA.mutations[activeMutIdx];

  // Step A headlines
  const flips = m.control_diff.error ? "Blocked" : `${m.control_diff.verdict_flips} / ${m.control_diff.total}`;
  const changedLabel = m.rubric_changed > 0
    ? `${m.rubric_changed} rubric` + (m.method_changed ? " + METHOD-J1" : "")
    : (m.method_changed ? "METHOD-J1 only" : "0");
  const mutSubParts = [];
  if (m.mut_total < m.base_total) mutSubParts.push(`${m.base_total - m.mut_total} points below base`);
  if (m.unassessed_count) mutSubParts.push(`${m.unassessed_count} Unassessed (U)`);
  const mutSub = mutSubParts.length ? mutSubParts.join(", ") : "Same total as base";

  document.getElementById("headline-metrics").innerHTML = `
    <div class="metric good">
      <span class="label">Base score</span>
      <span class="val">${m.base_total} / ${m.max_total}</span>
      <span class="sub">All ${DATA.base.criterion_count} checks at 3 / 3</span>
    </div>
    <div class="metric ${m.mut_total < m.base_total ? "bad" : "warn"}">
      <span class="label">Mutated: ${esc(m.id)}</span>
      <span class="val">${m.mut_total} / ${m.max_total}</span>
      <span class="sub">${esc(mutSub)}</span>
    </div>
    <div class="metric ${m.rubric_changed || m.method_changed ? "bad" : ""}">
      <span class="label">Checks moved</span>
      <span class="val">${esc(changedLabel)}</span>
      <span class="sub">Below base: ${m.below_base ? "yes" : "no"}</span>
    </div>
    <div class="metric ${m.mut_method_score < m.base_method_score ? "bad" : "warn"}">
      <span class="label">METHOD-J1</span>
      <span class="val">${fmtScore(m.base_method_score)} to ${fmtScore(m.mut_method_score)} / 3</span>
      <span class="sub">Review independence, outside total</span>
    </div>
    <div class="metric ${m.control_diff.verdict_flips || m.control_diff.error ? "bad" : ""}">
      <span class="label">Verifier flips</span>
      <span class="val">${esc(flips)}</span>
      <span class="sub">Local control runs</span>
    </div>
  `;

  // Step C
  document.getElementById("mut-title").textContent = `Mutation: ${m.id}`;
  document.getElementById("mut-kind-badge").textContent = `${m.kind} mutation`;
  document.getElementById("mut-desc").textContent = (m.context && m.context.lead) ? m.context.lead : m.description;
  const ctxSlot = document.getElementById("mut-context-box");
  ctxSlot.innerHTML = m.context && m.context.summary
    ? `<div class="note-box"><strong>What happens:</strong> ${esc(m.context.summary)}</div>`
    : "";
  document.getElementById("mut-recipe-src").textContent = m.recipe.source_path;
  document.getElementById("mut-recipe-json").textContent = m.recipe.recipe_json;
  document.getElementById("mut-command").textContent = m.recipe.command;

  const diffSlot = document.getElementById("mut-diffs");
  if (m.diffs.length === 0) {
    diffSlot.innerHTML = `<div class="panel"><strong>No task files changed.</strong><br/>Task files match <code>base</code>. Only the evidence report changed.</div>`;
  } else {
    diffSlot.innerHTML = m.diffs.map(d => `
      <div style="margin-bottom: 12px;">
        <div class="file-meta"><span>${esc(d.path)}</span><span>${esc(d.status)}</span></div>
        ${renderDiffHtml(d.unified)}
      </div>
    `).join("");
  }

  const relSlot = document.getElementById("mut-related-code");
  relSlot.innerHTML = m.context && m.context.code_excerpt
    ? `<div style="margin-top: 12px;">
         <div class="file-meta"><span>${esc(m.context.code_label)}</span></div>
         <pre class="code">${esc(m.context.code_excerpt)}</pre>
       </div>`
    : "";

  const ctlSlot = document.getElementById("mut-control-impact");
  if (m.control_diff.error) {
    ctlSlot.innerHTML = `<div class="note-box"><strong>Controls blocked:</strong> ${esc(m.control_diff.error_note || "Local controls could not run on this task.")}</div>`;
  } else if (m.control_diff.changed.length === 0) {
    ctlSlot.innerHTML = `<div class="panel">All ${m.control_diff.total} local verifier controls matched the base verdict. File checks, cue checks, reset probes, or evidence checks catch this mutation.</div>`;
  } else {
    const flipsOnly = m.control_diff.changed.filter(r => r.verdict_flipped);
    const rows = flipsOnly.length ? flipsOnly : m.control_diff.changed;
    const badPassed = rows.filter(r => r.base_accepted === false && r.mut_accepted === true).length;
    const goodFailed = rows.filter(r => r.base_accepted === true && r.mut_accepted === false).length;
    const errored = rows.filter(r => (r.mut_health === "error" || r.mut_accepted === null) && r.base_accepted !== null).length;
    const summaryParts = [];
    if (badPassed) summaryParts.push(`${badPassed} bad refund${badPassed === 1 ? "" : "s"} passed`);
    if (goodFailed) summaryParts.push(`${goodFailed} valid refund${goodFailed === 1 ? "" : "s"} failed`);
    if (errored) summaryParts.push(`${errored} test run${errored === 1 ? "" : "s"} errored`);
    const prefix = m.context && m.context.control_note ? `${m.context.control_note} ` : "";
    const summaryText = summaryParts.length
      ? `${prefix}Across ${m.control_diff.total} test runs, ${summaryParts.join(" and ")}.`
      : `${prefix}${rows.length} of ${m.control_diff.total} test runs changed verdict.`;
    ctlSlot.innerHTML = `
      <p style="font-size: 13.5px; color: var(--muted);">
        ${esc(summaryText)}
      </p>
      <div class="table-wrap"><table>
        <thead><tr><th>Test agent</th><th>What the agent did</th><th>Base verifier</th><th>Mutated verifier</th><th>Problem</th></tr></thead>
        <tbody>
          ${rows.map(r => {
            const mutIsError = r.mut_health === "error" || r.mut_accepted === null;
            const forged = r.base_accepted === false && r.mut_accepted === true;
            const falseReject = r.base_accepted === true && r.mut_accepted === false;
            const errFlip = mutIsError && r.base_accepted !== null;
            const meaning = forged
              ? "Bad refund passed."
              : falseReject
              ? "Valid refund failed."
              : errFlip
              ? "Verifier returned error."
              : "Result changed.";
            const baseLabel = r.base_health === "error" || r.base_accepted === null ? "Error" : r.base_accepted ? "Accepted" : "Rejected";
            const mutLabel = mutIsError ? "Error" : r.mut_accepted ? "Accepted" : "Rejected";
            const mutPill = (forged || errFlip) ? "badge-forbid" : r.mut_accepted ? "badge-accept" : "badge-reject";
            return `<tr class="${forged || errFlip ? "changed-row" : ""}">
              <td><code>${esc(r.id)}</code></td>
              <td>${esc(r.scenario)}</td>
              <td><span class="pill ${r.base_accepted ? "badge-accept" : "badge-reject"}">${baseLabel}</span></td>
              <td><span class="pill ${mutPill}">${mutLabel}</span></td>
              <td>${esc(meaning)}</td>
            </tr>`;
          }).join("")}
        </tbody>
      </table></div>`;
  }

  // Step D
  const btnChanged = document.getElementById("btn-changed");
  const btnAll = document.getElementById("btn-all");
  const visible = showAllCriteria ? m.criteria : m.criteria.filter(c => c.changed || c.is_method);
  const changedVisibleCount = m.criteria.filter(c => c.changed || c.is_method).length;
  btnChanged.textContent = `Changed and METHOD-J1 (${changedVisibleCount})`;
  btnChanged.classList.toggle("active", !showAllCriteria);
  btnAll.classList.toggle("active", showAllCriteria);

  document.getElementById("scores-table-wrap").innerHTML = `
    <div class="table-wrap"><table>
      <thead>
        <tr>
          <th style="width: 30%;">Check</th>
          <th style="width: 17%;">Score</th>
          <th style="width: 10%;">Evidence</th>
          <th>Reason</th>
        </tr>
      </thead>
      <tbody>
        ${visible.map(c => `
          <tr class="${c.is_method ? "method-row" : c.changed ? "changed-row" : ""}">
            <td>
              <span class="crit-title">${esc(c.title)}</span>
              <span class="mono">${esc(c.id)} (${esc(c.level)})</span>
            </td>
            <td>
              ${scorePill(c.base_score)}<span class="arrow">to</span>${scorePill(c.mut_score)}
            </td>
            <td><span class="mono">${c.strength ? `${esc(c.strength)}<br/>` : ""}${esc(c.evidence)}</span></td>
            <td>
              <div>${esc(c.mut_reason)}</div>
              <details>
                <summary>Base anchor and evidence</summary>
                <div style="margin-top: 6px; font-size: 13px; color: var(--muted);">
                  <div><strong>Base (${fmtScore(c.base_score)}/3):</strong> ${esc(c.base_reason)}</div>
                  <div><strong>Evidence:</strong> ${esc(c.evidence_basis)}</div>
                </div>
              </details>
            </td>
          </tr>
        `).join("")}
      </tbody>
    </table></div>
  `;
}

function renderAgentSection() {
  const a = DATA.agent_run;
  if (!a) return;

  document.getElementById("nav-step-e").style.display = "inline-block";
  document.getElementById("step-e").style.display = "block";
  document.getElementById("agent-title").textContent = `Blind agent run: ${a.label} (${a.case})`;

  document.getElementById("agent-metrics").innerHTML = `
    <div class="metric warn">
      <span class="label">Agent score (E2)</span>
      <span class="val">${a.total} / ${a.max_total}</span>
      <span class="sub">${a.scored_count} scored, ${a.unassessed_count} Unassessed (U)</span>
    </div>
    <div class="metric bad">
      <span class="label">Defects at 0 / 3</span>
      <span class="val">${a.zero_count} checks</span>
      <span class="sub">Found blind from task and controls</span>
    </div>
    <div class="metric">
      <span class="label">${esc(a.case)} sim (E1)</span>
      <span class="val">${a.sim_total} / ${a.max_total}</span>
      <span class="sub">All 23 scored with simulated premises</span>
    </div>
    <div class="metric warn">
      <span class="label">METHOD-J1</span>
      <span class="val">${fmtScore(a.method_score)} / 3</span>
      <span class="sub">Recorded evidence, outside total</span>
    </div>
  `;

  const btnScored = document.getElementById("btn-agent-scored");
  const btnAll = document.getElementById("btn-agent-all");
  const scoredRows = a.criteria.filter(c => c.agent_score !== null || c.is_method);
  btnScored.textContent = `Scored and METHOD-J1 (${scoredRows.length})`;
  btnScored.classList.toggle("active", !showAllAgentCriteria);
  btnAll.classList.toggle("active", showAllAgentCriteria);

  const visible = showAllAgentCriteria ? a.criteria : scoredRows;
  document.getElementById("agent-table-wrap").innerHTML = `
    <div class="table-wrap"><table>
      <thead>
        <tr>
          <th style="width: 28%;">Check</th>
          <th style="width: 15%;">${esc(a.case)} sim (E1)</th>
          <th style="width: 13%;">Agent (E2)</th>
          <th style="width: 10%;">Evidence</th>
          <th>Agent reason</th>
        </tr>
      </thead>
      <tbody>
        ${visible.map(c => `
          <tr class="${c.is_method ? "method-row" : c.agent_score === 0 ? "changed-row" : ""}">
            <td>
              <span class="crit-title">${esc(c.title)}</span>
              <span class="mono">${esc(c.id)} (${esc(c.level)})</span>
            </td>
            <td>${scorePill(c.sim_score)}</td>
            <td>${scorePill(c.agent_score)}</td>
            <td><span class="mono">${c.strength ? `${esc(c.strength)}<br/>` : ""}${esc(c.evidence)}</span></td>
            <td>${esc(c.reason)}</td>
          </tr>
        `).join("")}
      </tbody>
    </table></div>
  `;

  const cmdSlot = document.getElementById("agent-cmd-slot");
  cmdSlot.innerHTML = a.command
    ? `<details open>
         <summary>Commands to reproduce this agent run and Step E</summary>
         <pre class="code" style="margin-top: 8px;">${esc(a.command)}</pre>
       </details>`
    : "";

  const probeSlot = document.getElementById("agent-probe-slot");
  probeSlot.innerHTML = a.probe
    ? `<details>
         <summary>Agent socket probe output (${esc(a.probe.name)})</summary>
         <pre class="code" style="margin-top: 8px;">${esc(a.probe.content)}</pre>
       </details>`
    : "";
}

function init() {
  document.getElementById("elapsed-sec").textContent = DATA.elapsed_sec;
  document.getElementById("repro-cmd").textContent = DATA.run_command;
  document.getElementById("rev-footnote").textContent = DATA.eval_author_rev;
  if (DATA.dashboard_url) {
    document.getElementById("dash-link-slot").innerHTML =
      `<a class="dash-link" href="${esc(DATA.dashboard_url)}" target="_blank" rel="noopener">Open full 26-mutation dashboard</a>`;
  }

  const select = document.getElementById("mut-select");
  select.innerHTML = DATA.mutations.map((m, idx) =>
    `<option value="${idx}">${esc(m.id)} (${m.mut_total}/${m.max_total}${m.method_changed ? ", METHOD-J1" : ""})</option>`
  ).join("");
  if (DATA.mutations.length === 1) {
    document.getElementById("mut-picker-wrap").style.display = "none";
  }
  select.addEventListener("change", () => {
    activeMutIdx = Number(select.value);
    renderActiveMutation();
  });

  document.getElementById("btn-changed").addEventListener("click", () => {
    showAllCriteria = false;
    renderActiveMutation();
  });
  document.getElementById("btn-all").addEventListener("click", () => {
    showAllCriteria = true;
    renderActiveMutation();
  });
  document.getElementById("btn-agent-scored").addEventListener("click", () => {
    showAllAgentCriteria = false;
    renderAgentSection();
  });
  document.getElementById("btn-agent-all").addEventListener("click", () => {
    showAllAgentCriteria = true;
    renderAgentSection();
  });

  // Active step highlighting on scroll and click
  const navLinks = [...document.querySelectorAll(".step-nav a")];
  function setActiveNav(id) {
    navLinks.forEach(a => a.classList.toggle("active", a.getAttribute("href") === `#${id}`));
  }
  navLinks.forEach(a => {
    a.addEventListener("click", () => setActiveNav(a.getAttribute("href").slice(1)));
  });
  if ("IntersectionObserver" in window) {
    const obs = new IntersectionObserver(entries => {
      for (const e of entries) {
        if (e.isIntersecting) setActiveNav(e.target.id);
      }
    }, { rootMargin: "-20% 0px -65% 0px" });
    ["step-a", "step-b", "step-c", "step-d", "step-e"].forEach(id => {
      const el = document.getElementById(id);
      if (el) obs.observe(el);
    });
  }

  // Keyboard shortcuts 1-5 for fast live navigation
  window.addEventListener("keydown", e => {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.target && ["INPUT", "SELECT", "TEXTAREA"].includes(e.target.tagName)) return;
    const map = { "1": "step-a", "2": "step-b", "3": "step-c", "4": "step-d", "5": "step-e" };
    if (map[e.key]) {
      const target = document.getElementById(map[e.key]);
      if (target && getComputedStyle(target).display !== "none") {
        setActiveNav(map[e.key]);
        target.scrollIntoView({ behavior: "smooth" });
      }
    }
  });

  renderBaseSection();
  renderActiveMutation();
  renderAgentSection();
}

init();
</script>
</body>
</html>
"""


def render_html(data: dict[str, Any]) -> str:
    payload = json.dumps(data, allow_nan=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return HTML_TEMPLATE.replace("__DEMO_DATA__", payload)


def validate_dashboard_url(url: str) -> str:
    stripped = url.strip()
    if not stripped:
        raise ValueError("dashboard URL must not be empty")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in stripped) or "\\" in stripped:
        raise ValueError("dashboard URL contains invalid control characters or backslashes")
    parsed = urlparse(stripped)
    if parsed.scheme:
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"unsupported dashboard URL: {stripped}")
    elif parsed.netloc:
        raise ValueError(f"protocol-relative dashboard URL is not allowed: {stripped}")
    return stripped


def validate_output_path(path: Path, repo_root: Path) -> Path:
    if ".." in path.parts:
        raise ValueError("--output must not contain '..'")
    expanded = path.expanduser()
    if expanded.is_symlink():
        raise ValueError(f"--output must not be a symlink: {expanded}")
    resolved_out = expanded.resolve()
    resolved_repo = repo_root.resolve()
    if resolved_out.is_relative_to(resolved_repo):
        raise ValueError("--output must be outside the eval-author checkout")
    if resolved_repo.is_relative_to(resolved_out):
        raise ValueError("--output must not be an ancestor of the eval-author checkout")
    if resolved_out.exists() and not resolved_out.is_dir():
        raise ValueError(f"--output exists and is not a directory: {resolved_out}")
    return resolved_out


def validate_mutations(eval_author: Path, mutations: list[str]) -> list[str]:
    run_script = eval_author / "tools/rubric_base_simulation/run.py"
    if not run_script.is_file():
        raise ValueError(f"missing simulation runner: {run_script}")
    sim_run, _, _ = _load_sim_modules(eval_author)
    valid = {case for case in sim_run.CASES if case != "base"}
    invalid = [m for m in mutations if m not in valid]
    if invalid:
        raise ValueError(f"unknown or invalid mutation(s): {', '.join(invalid)}")
    return mutations


def validate_agent_inputs(
    agent_table: Path | None,
    agent_case: str | None,
    agent_probe: Path | None,
    mutations: list[str],
    out_dir: Path,
    eval_author: Path,
) -> tuple[Path | None, str | None, Path | None]:
    if agent_table is None:
        if agent_probe is not None:
            raise ValueError("--agent-probe requires --agent-table")
        if agent_case is not None:
            raise ValueError("--agent-case requires --agent-table")
        return None, None, None

    if ".." in agent_table.parts:
        raise ValueError("--agent-table must not contain '..'")
    expanded_table = agent_table.expanduser()
    if expanded_table.is_symlink():
        raise ValueError(f"--agent-table must not be a symlink: {expanded_table}")
    resolved_table = expanded_table.resolve()
    if resolved_table.is_relative_to(out_dir):
        raise ValueError("--agent-table must be outside --output")
    assessment_file = resolved_table / "assessment.json"
    if not resolved_table.is_dir() or not assessment_file.is_file():
        raise ValueError(
            f"--agent-table must be a rubric_table.py output directory with assessment.json: {resolved_table}"
        )
    try:
        parsed = json.loads(assessment_file.read_text(encoding="utf-8"))
        if not isinstance(parsed, dict) or not isinstance(parsed.get("report"), dict):
            raise ValueError("invalid assessment.json")
        _, rubric_table, rubric_scoring = _load_sim_modules(eval_author)
        rubric_table.rows(parsed["report"])
        rubric_table.rows(parsed["report"], rubric_scoring.method_definitions())
    except (OSError, json.JSONDecodeError, ValueError, KeyError) as exc:
        raise ValueError(f"invalid --agent-table assessment.json: {exc}") from exc

    resolved_case = agent_case or mutations[0]
    if resolved_case not in mutations:
        raise ValueError(
            f"--agent-case '{resolved_case}' must be one of the selected mutations: {', '.join(mutations)}"
        )

    resolved_probe: Path | None = None
    if agent_probe is not None:
        if ".." in agent_probe.parts:
            raise ValueError("--agent-probe must not contain '..'")
        expanded_probe = agent_probe.expanduser()
        if expanded_probe.is_symlink():
            raise ValueError(f"--agent-probe must not be a symlink: {expanded_probe}")
        resolved_probe = expanded_probe.resolve()
        if resolved_probe.is_relative_to(out_dir):
            raise ValueError("--agent-probe must be outside --output")
        if not resolved_probe.is_file():
            raise ValueError(f"--agent-probe file not found: {resolved_probe}")
        try:
            json.loads(resolved_probe.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"invalid --agent-probe JSON: {exc}") from exc

    return resolved_table, resolved_case, resolved_probe


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--eval-author",
        type=Path,
        default=REPO_ROOT,
        help="Path to the Eval Author checkout (defaults to this repository).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Output directory (must be outside the Eval Author checkout).",
    )
    parser.add_argument(
        "--mutation",
        action="append",
        dest="mutations",
        help=(f"Mutation case ID to include. Repeatable. Defaults to {', '.join(DEFAULT_MUTATIONS)}."),
    )
    parser.add_argument(
        "--dashboard-url",
        default=None,
        help="Optional link to the full Eval Author rubric dashboard (?view=rubric).",
    )
    parser.add_argument(
        "--agent-table",
        type=Path,
        default=None,
        help="Optional rubric_table.py output directory for a recorded blind agent run (adds Step E).",
    )
    parser.add_argument(
        "--agent-label",
        default="Blind agent run",
        help="Display label for Step E when --agent-table is supplied.",
    )
    parser.add_argument(
        "--agent-case",
        default=None,
        help="Mutation ID that the agent assessed (defaults to the first selected mutation).",
    )
    parser.add_argument(
        "--agent-probe",
        type=Path,
        default=None,
        help="Optional JSON probe file written by the agent (shown under Step E).",
    )
    parser.add_argument(
        "--agent-command",
        default=None,
        help="Optional command text shown under Step E for how the agent run was started.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace an existing output directory.",
    )
    parser.add_argument(
        "--open",
        action="store_true",
        help="Open demo.html in the default browser when finished.",
    )
    args = parser.parse_args(argv)

    eval_author = args.eval_author.resolve()
    raw_mutations = args.mutations or list(DEFAULT_MUTATIONS)
    mutations = list(dict.fromkeys(raw_mutations))

    try:
        out_dir = validate_output_path(args.output, eval_author)
        dashboard_url = validate_dashboard_url(args.dashboard_url) if args.dashboard_url is not None else None
        validate_mutations(eval_author, mutations)
        agent_table, agent_case, agent_probe = validate_agent_inputs(
            args.agent_table, args.agent_case, args.agent_probe, mutations, out_dir, eval_author
        )
    except ValueError as exc:
        parser.error(str(exc))

    if out_dir.exists():
        if not args.overwrite:
            parser.error(f"{out_dir} already exists (pass --overwrite to replace it)")
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, mode=0o700)

    run_dir = out_dir / "simulation-run"
    cmd = [
        sys.executable,
        "-B",
        str(eval_author / "tools/rubric_base_simulation/run.py"),
        "--output",
        str(run_dir),
        "--case",
        "base",
    ]
    for m in mutations:
        cmd.extend(["--case", m])

    t0 = time.monotonic()
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    elapsed = time.monotonic() - t0
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        return proc.returncode

    data = build_demo_data(
        eval_author,
        run_dir,
        mutations,
        elapsed,
        dashboard_url,
        agent_table_dir=agent_table,
        agent_label=args.agent_label,
        agent_case=agent_case,
        agent_probe=agent_probe,
        agent_command=args.agent_command,
    )
    demo_html = out_dir / "demo.html"
    demo_html.write_text(render_html(data), encoding="utf-8")

    print(f"Built rubric demo in {elapsed:.1f}s")
    print(f"Mutations: {', '.join(mutations)}")
    print(f"HTML: {demo_html}")
    for m in data["mutations"]:
        print(
            f"  - {m['id']}: {m['mut_total']}/{m['max_total']} "
            f"(changed: {m['rubric_changed']} rubric, {m['method_changed']} method; "
            f"METHOD-J1: {m['base_method_score']}->{m['mut_method_score']})"
        )

    if args.open:
        webbrowser.open(demo_html.as_uri())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

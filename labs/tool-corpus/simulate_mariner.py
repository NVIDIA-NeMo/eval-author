#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Score the tool corpus against synthetic Mariner v4 traces whose true tool behavior is known.

The experiment builds a corpus incrementally from a generated Mariner corpus plus the
reviewed ATIF edge-case fixture, then scores the corpus against the generator's hidden
per-call audit. It checks call accounting, argument and outcome fidelity, ordering,
split isolation of controlled pairs, incremental import and repeatability.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "skills" / "eval-author-trace-environment" / "scripts" / "tool_corpus.py"
EDGE = ROOT / "tests" / "fixtures" / "tool-corpus" / "edge.atif.json"
sys.path.insert(0, str(ROOT / "skills" / "eval-author" / "scripts"))

sys.path.insert(0, str(CLI.parent))

import tool_corpus  # noqa: E402
from eval_author_shared import safe_trace  # noqa: E402

SPLIT = {"heldout_fraction": 0.2, "salt": "ase-1472-sim"}


def _run(*args: str) -> dict[str, Any]:
    result = subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True, check=False)
    if not result.stdout:
        raise SystemExit(result.stderr)
    return json.loads(result.stdout.strip().splitlines()[-1])


def _generate(compass_evals: Path, output: Path, count: int, seed: int) -> None:
    if (output / "public" / "traces.jsonl").exists():
        return
    command = ["uv", "run", "python", "-m", "synthetic.mariner_v4", "generate"]
    command += ["--output-dir", str(output), "--count", str(count), "--seed", str(seed), "--workers", "8"]
    subprocess.run(command, cwd=compass_evals, check=True, stdout=subprocess.DEVNULL)


def _cohort(
    path: Path, cohort_id: str, sources: list[dict[str, Any]], tools: list[dict[str, Any]], link: list[str]
) -> Path:
    payload = {
        "schema": tool_corpus.COHORT_SCHEMA,
        "cohort_id": cohort_id,
        "description": "Synthetic Mariner v4 traces and the reviewed ATIF edge cases",
        "access": "synthetic-internal",
        "tool_set": None,
        "declared_tools": tools,
        "ignore_result_keys": ["request_id"],
        "split": {**SPLIT, "link_argument_keys": link},
        "sources": sources,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def _digests(corpus: Path) -> dict[str, str]:
    return {
        str(path.relative_to(corpus)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(corpus.rglob("*"))
        if path.is_file()
    }


def _build(work: Path, name: str, cohorts: list[Path]) -> tuple[Path, list[dict[str, Any]]]:
    corpus = work / name
    steps = []
    for cohort in cohorts:
        imported = _run("import", "--cohort", str(cohort), "--corpus-dir", str(corpus))
        checked = _run("validate", "--corpus-dir", str(corpus))
        steps.append({"cohort": cohort.name, "import": imported, "validate": checked})
    return corpus, steps


def _jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _redacted(value: Any) -> Any:
    if isinstance(value, str):
        return safe_trace.redact_text(value, {})
    if isinstance(value, dict):
        return {key: _redacted(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_redacted(item) for item in value]
    return value


def _rate(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def score(corpus: Path, hidden: Path) -> dict[str, Any]:
    """Match Mariner calls to the hidden audit by span ID, then compare their records."""
    calls = [call for call in _jsonl(corpus / "calls.jsonl") if call["family"] == "mariner-v4"]
    by_span = {call["span_id"]: call for call in calls}
    traces = {trace["trace_id"]: trace for trace in _jsonl(corpus / "traces.jsonl")}
    audit: list[dict[str, Any]] = []
    cases: dict[str, dict[str, Any]] = {}
    for path in sorted((hidden / "accepted").glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        case = record["case"]
        cases[safe_trace.pseudonym(case["trace_id"])] = case
        for position, entry in enumerate(record["audit"]):
            audit.append({**entry, "trace": safe_trace.pseudonym(case["trace_id"]), "position": position})

    counts: Counter[str] = Counter()
    confusion: Counter[tuple[str, str]] = Counter()
    order_ok = 0
    expected_retries = found_retries = matched_retries = 0
    previous: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    per_trace_ordinals: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for entry in audit:
        call = by_span.get(safe_trace.safe_id(entry["span_id"]))
        counts["audit_calls"] += 1
        if call is None:
            counts["missing_from_corpus"] += 1
            continue
        counts["joined"] += 1
        counts["tool_name_match"] += call["tool_name"] == entry["tool"]
        if call["arguments"] == entry["arguments"]:
            counts["arguments_exact"] += 1
        elif call["arguments"] == _redacted(entry["arguments"]):
            counts["arguments_differ_only_by_redaction"] += 1
        else:
            counts["arguments_other_difference"] += 1
        result = entry["result"]
        truth = "failure" if result.get("success") is False else "success"
        confusion[(truth, "failure" if call["outcome"] == "failure" else call["outcome"])] += 1
        error = result.get("error")
        if isinstance(error, dict) and error.get("class"):
            counts["failure_class_expected"] += 1
            counts["failure_class_match"] += call["inferred"]["failure_class"] == error["class"]
        per_trace_ordinals[entry["trace"]].append((entry["position"], call["execution_order"]))
        key = (entry["trace"], entry["actor"], entry["tool"], json.dumps(entry["arguments"], sort_keys=True))
        prior = previous.get(key)
        is_retry = prior is not None and prior["result"].get("success") is False
        expected_retries += is_retry
        found = call["inferred"]["retry_of"] is not None
        found_retries += found
        matched_retries += is_retry and found
        previous[key] = entry
    for pairs in per_trace_ordinals.values():
        order_ok += [ordinal for _, ordinal in sorted(pairs)] == sorted(ordinal for _, ordinal in pairs)

    # Both traces in a controlled pair share one sampled world and must stay in the same partition.
    worlds: dict[str, set[str]] = defaultdict(set)
    for trace_id, case in cases.items():
        worlds[json.dumps(sorted(case["world"]["customers"]))].add(trace_id)
    shared = [members for members in worlds.values() if len(members) > 1]
    crossing = sum(
        1 for members in shared if len({traces[item]["partition"] for item in members if item in traces}) > 1
    )
    families = Counter(
        (cases[trace_id]["family"], trace["partition"]) for trace_id, trace in traces.items() if trace_id in cases
    )

    # A conflict is one stimulus with different responses. Classify each by its hidden cause.
    revision = {
        safe_trace.safe_id(entry["span_id"]): (entry["epoch"], entry["revision"], entry["trace"]) for entry in audit
    }
    observations = _jsonl(corpus / "observations.jsonl")
    record_span = {call["record_id"]: call["span_id"] for call in calls}
    by_stimulus: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in observations:
        if item["conflicts_with"] and item["conflict_kind"] == "same_input_different_result":
            by_stimulus[item["stimulus_id"]].append(item)
    faulted = {safe_trace.safe_id(entry["span_id"]) for entry in audit if any(f.get("fired") for f in entry["faults"])}
    kinds: Counter[str] = Counter()
    for items in by_stimulus.values():
        contexts = [
            {revision[record_span[record]] for record in item["record_ids"] if record in record_span} for item in items
        ]
        if all(not (left & right) for index, left in enumerate(contexts) for right in contexts[index + 1 :]):
            kinds["distinct_hidden_state"] += 1
        elif any(record_span.get(record) in faulted for item in items for record in item["record_ids"]):
            kinds["injected_fault"] += 1
        else:
            kinds["unexplained"] += 1

    return {
        "calls": dict(counts),
        "outcome_confusion": {f"{truth}->{found}": count for (truth, found), count in sorted(confusion.items())},
        "failure_recall": _rate(
            confusion[("failure", "failure")], sum(v for (t, _), v in confusion.items() if t == "failure")
        ),
        "failure_precision": _rate(
            confusion[("failure", "failure")], sum(v for (_, f), v in confusion.items() if f == "failure")
        ),
        "order_preserved_traces": order_ok,
        "traces_scored": len(per_trace_ordinals),
        "retries": {"expected": expected_retries, "labelled": found_retries, "matched": matched_retries},
        "split": {"multi_trace_worlds": len(shared), "worlds_crossing_split": crossing},
        "family_by_partition": {
            f"{family}:{partition}": count for (family, partition), count in sorted(families.items())
        },
        "conflicts": {
            "same_input_stimuli": len(by_stimulus),
            **{kind: kinds.get(kind, 0) for kind in ("distinct_hidden_state", "injected_fault", "unexplained")},
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compass-evals", type=Path, help="compass-evals checkout used to generate Mariner v4")
    parser.add_argument("--mariner", type=Path, help="an existing generated Mariner v4 run directory")
    parser.add_argument("--count", type=int, default=300)
    parser.add_argument("--seed", type=int, default=20261130)
    parser.add_argument("--first-batch", type=float, default=0.6, help="fraction of traces in the first import")
    parser.add_argument("--work-dir", required=True, type=Path)
    args = parser.parse_args()
    work: Path = args.work_dir.resolve()
    if work.exists():
        raise SystemExit("--work-dir must not exist")
    work.mkdir(parents=True)
    mariner = args.mariner
    if mariner is None:
        if args.compass_evals is None:
            raise SystemExit("pass --mariner or --compass-evals")
        mariner = work / "mariner"
        _generate(args.compass_evals.resolve(), mariner, args.count, args.seed)
    mariner = mariner.resolve()
    lines = (mariner / "public" / "traces.jsonl").read_text(encoding="utf-8").splitlines(keepends=True)
    cut = int(len(lines) * args.first_batch)
    sources = work / "sources"
    sources.mkdir()
    (sources / "batch-1.jsonl").write_text("".join(lines[:cut]), encoding="utf-8")
    (sources / "batch-2.jsonl").write_text("".join(lines[cut:]), encoding="utf-8")
    # The first batch exported again in another order: new bytes, same traces.
    (sources / "reexport-1.jsonl").write_text("".join(reversed(lines[:cut])), encoding="utf-8")
    (sources / "edge.atif.json").write_bytes(EDGE.read_bytes())
    catalog = json.loads(lines[0])["attributes"]["tool_catalog"]
    tools = [{"name": name, "input_schema": schema} for name, schema in sorted(catalog.items())]

    def source(name: str, kind: str = "trace", family: str = "mariner-v4") -> dict[str, Any]:
        return {"path": f"../sources/{name}", "source_kind": kind, "family": family}

    def cohorts(link: list[str], prefix: str) -> list[Path]:
        directory = work / f"cohorts-{prefix}"
        return [
            _cohort(directory / "1-first-batch.json", "mariner-sim-1", [source("batch-1.jsonl")], tools, link),
            _cohort(
                directory / "2-second-batch.json",
                "mariner-sim-2",
                [source("batch-2.jsonl"), source("batch-1.jsonl"), source("edge.atif.json", "atif", "atif-edge")],
                tools,
                link,
            ),
            _cohort(directory / "3-reexport.json", "mariner-sim-3", [source("reexport-1.jsonl")], tools, link),
        ]

    linked = cohorts(["customer_id", "order_id"], "linked")
    corpus, steps = _build(work, "corpus", linked)
    first = work / "corpus-first-import"
    _run("import", "--cohort", str(linked[0]), "--corpus-dir", str(first))
    prefix_ok = all(
        (corpus / name).read_bytes().startswith((first / name).read_bytes()) for name in tool_corpus.APPEND_ONLY
    )
    repeat, _ = _build(work, "corpus-repeat", linked)
    session_only, session_steps = _build(work, "corpus-session-split", cohorts([], "session"))
    sample = work / "review-sheet.json"
    _run("sample", "--corpus-dir", str(corpus), "--per-case", "2", "--output", str(sample))

    results = {
        "mariner": str(mariner),
        "traces_in_source": len(lines),
        "first_batch": cut,
        "steps": steps,
        "incremental": {
            "first_import_lines_unchanged": prefix_ok,
            "reexport_added_calls": steps[2]["import"]["selected_calls"],
            "calls_after_second_import": steps[1]["validate"]["calls"],
            "calls_after_reexport": steps[2]["validate"]["calls"],
        },
        "repeatable": _digests(corpus) == _digests(repeat),
        "score_linked_split": score(corpus, mariner / "hidden"),
        "score_session_split": score(session_only, mariner / "hidden"),
        "session_split_valid": all(step["validate"]["status"] == "valid" for step in session_steps),
        "coverage": json.loads((corpus / "coverage.json").read_text(encoding="utf-8"))["totals"],
        "review_sheet": str(sample),
    }
    (work / "results.json").write_text(json.dumps(results, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

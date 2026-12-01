# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Tool corpus extraction, accounting, split, incremental import and validation.

We reviewed the expected values for the ATIF edge-case fixture
(``tests/fixtures/tool-corpus/edge.atif.json``) by hand. The code under test does not compute them.
"""

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from trace_ingest import AgentInfo, Span, SpanKind, ToolCall, Trace, TraceAggregate

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "skills/eval-author-trace-environment/scripts/tool_corpus.py"
sys.path.insert(0, str(CLI.parent))

import tool_corpus  # noqa: E402

EDGE = ROOT / "tests/fixtures/tool-corpus/edge.atif.json"


def _run(*args: str) -> tuple[int, dict[str, Any]]:
    result = subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True, check=False)
    assert result.stdout, result.stderr
    return result.returncode, json.loads(result.stdout)


def _cohort(directory: Path, sources: list[dict[str, Any]], **fields: Any) -> Path:
    payload = {
        "schema": tool_corpus.COHORT_SCHEMA,
        "cohort_id": fields.pop("cohort_id", "test"),
        "access": "restricted",
        "split": fields.pop("split", {"heldout_fraction": 0.5, "salt": "test"}),
        "sources": sources,
        **fields,
    }
    path = directory / f"{payload['cohort_id']}.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.fixture(scope="module")
def edge_corpus(tmp_path_factory: pytest.TempPathFactory) -> Path:
    directory = tmp_path_factory.mktemp("edge")
    shutil.copy(EDGE, directory / "edge.atif.json")
    sources = [
        {"path": "edge.atif.json", "source_kind": "atif", "family": "edge"},
        {"path": "absent.atif.json", "source_kind": "atif", "family": "edge"},
    ]
    code, result = _run("import", "--cohort", str(_cohort(directory, sources)), "--corpus-dir", str(directory / "c"))
    assert code == 0, result
    assert result["balanced"] is True
    return directory / "c"


def test_edge_cases_are_extracted_with_reviewed_values(edge_corpus: Path) -> None:
    calls = {call["span_id"]: call for call in _jsonl(edge_corpus / "calls.jsonl")}
    assert list(calls) == [
        "trajectory/step/2/tool/0",
        "trajectory/step/2/tool/1",
        "trajectory/step/3/tool/0",
        "trajectory/step/3/tool/1",
        "trajectory/step/4/tool/0",
    ]
    first, failed, retried, unpaired, delegated = calls.values()
    # Parallel calls share their issuing turn. ATIF records no call index, so order comes from turns.
    assert (first["parallel_group"], first["parallel_size"]) == ("trajectory/turn/2", 2)
    assert {call["order_basis"] for call in calls.values()} == {"turns"}
    assert first["inferred"]["pagination_response"] == "more_available"
    assert (first["schema_status"], first["outcome"], first["outcome_basis"]) == ("declared", "unknown", "none")
    # The source flagged the error. The retry uses the same arguments and refers to the failed call.
    assert (failed["error_status"], failed["outcome"], failed["outcome_basis"]) == ("error", "failure", "observed")
    assert retried["inferred"]["retry_of"] == failed["record_id"]
    assert retried["arguments"] == {"path": "/home/<redacted:user>/README.md"}
    assert retried["replay_exact_arguments"] is False
    # A call with no result stays in the corpus as an unpaired record.
    assert (unpaired["pairing"], unpaired["outcome"]) == ("unpaired_call", "unpaired")
    assert unpaired["inferred"]["pagination_request"] == "continuation"
    assert "results" in unpaired["missing"]
    # A delegated call records a result with no content, which does not count as empty.
    assert delegated["schema_status"] == "undeclared"
    assert delegated["results"][0]["content_recorded"] is False
    assert delegated["results"][0]["subagent_refs"] == 1
    assert (delegated["outcome"], delegated["inferred"]["boundary"]) == ("unknown", ["empty_arguments"])
    assert all({"start_time", "end_time"} <= set(call["missing"]) for call in calls.values())


def test_edge_case_accounting_names_every_exclusion(edge_corpus: Path) -> None:
    reasons = sorted((row["level"], row["status"], row["reason"]) for row in _jsonl(edge_corpus / "accounting.jsonl"))
    assert reasons == [
        ("call", "unsupported", "subagent_not_loaded"),
        ("result", "unpaired", "result_names_no_call"),
        ("source", "excluded", "load_failed"),
    ]
    receipt = json.loads((edge_corpus / "imports/import-0001.json").read_text(encoding="utf-8"))
    assert [source["status"] for source in receipt["sources"]] == ["loaded", "excluded"]
    assert receipt["loader"] == {"distribution": "nemo-compass", "version": "0.2.1"}
    accounting = receipt["accounting"]
    assert (accounting["tool_spans"], accounting["paired_calls"], accounting["unpaired_calls"]) == (5, 4, 1)
    coverage = json.loads((edge_corpus / "coverage.json").read_text(encoding="utf-8"))
    assert coverage["loader_losses"] == {"unresolved_subagent_ref": 1}
    assert coverage["redactions"]["email"] >= 1


def test_redaction_that_merges_inputs_is_labelled_as_such(edge_corpus: Path) -> None:
    observations = _jsonl(edge_corpus / "observations.jsonl")
    read_file = [item for item in observations if item["tool_name"] == "read_file"]
    assert len(read_file) == 2
    assert {item["conflict_kind"] for item in read_file} == {"redacted_input"}
    assert sum(item["frequency"] for item in observations) == 5


def test_validate_detects_edited_history(edge_corpus: Path, tmp_path: Path) -> None:
    copy = tmp_path / "c"
    shutil.copytree(edge_corpus, copy)
    assert _run("validate", "--corpus-dir", str(copy)) == (
        0,
        {"accounting": 3, "calls": 5, "observations": 5, "problems": [], "status": "valid", "traces": 1},
    )
    calls = copy / "calls.jsonl"
    calls.write_text(calls.read_text(encoding="utf-8").replace("read_file", "read_files", 1), encoding="utf-8")
    code, result = _run("validate", "--corpus-dir", str(copy))
    assert code == 1
    assert "calls.jsonl does not match its manifest digest" in result["problems"]
    assert "calls.jsonl lines from import-0001 changed after import" in result["problems"]


def _mariner_like_trace(path: Path) -> None:
    """Results only in span output, a nested agent, and execution order only in ``ToolCall.index``."""

    def tool(span_id: str, index: int, arguments: dict[str, Any], output: Any, error: str | None = None) -> Span:
        return Span(
            id=span_id,
            kind=SpanKind.TOOL,
            tool_name="get_order",
            input=arguments,
            output=output,
            error=error,
            tool_call=ToolCall(call_id=span_id, index=index),
        )

    order = {"customer_id": "cust-0001", "order_id": "order-0001"}
    specialist = Span(
        id="specialist",
        kind=SpanKind.AGENT,
        agent=AgentInfo(name="billing"),
        children=[tool("specialist/tool", 2, order, {"success": True, "error": None, "payments": []})],
    )
    root = Span(
        id="root",
        kind=SpanKind.AGENT,
        agent=AgentInfo(name="support"),
        children=[
            specialist,
            tool("root/tool/1", 0, order, {"success": False, "error": {"class": "auth_expired"}}, "auth expired"),
            tool("root/tool/2", 1, order, {"success": True, "error": None, "version": 3}),
        ],
    )
    trace = Trace(id="mariner-like", root_spans=[root], aggregate=TraceAggregate())
    path.write_text(trace.model_dump_json() + "\n", encoding="utf-8")


def test_span_output_results_and_call_index_order(tmp_path: Path) -> None:
    _mariner_like_trace(tmp_path / "traces.jsonl")
    tools = [{"name": "get_order", "input_schema": {"type": "object", "required": ["customer_id", "order_id"]}}]
    cohort = _cohort(
        tmp_path,
        [{"path": "traces.jsonl", "source_kind": "trace", "family": "retail"}],
        declared_tools=tools,
    )
    code, result = _run("import", "--cohort", str(cohort), "--corpus-dir", str(tmp_path / "c"))
    assert code == 0, result
    calls = sorted(_jsonl(tmp_path / "c/calls.jsonl"), key=lambda call: call["execution_order"])
    assert [call["ordinal"] for call in calls] == [1, 2, 0]
    assert {call["order_basis"] for call in calls} == {"call_index"}
    failed, retried, specialist = calls
    assert failed["results"][0]["source"] == "span.output"
    assert (failed["outcome"], failed["outcome_basis"], failed["inferred"]["failure_class"]) == (
        "failure",
        "observed",
        "auth_expired",
    )
    assert retried["inferred"]["retry_of"] == failed["record_id"]
    assert (retried["outcome"], retried["outcome_basis"]) == ("success", "inferred")
    assert retried["observed_state"] == {"results.0.version": 3}
    # The specialist's identical call is the first call of its own agent, so it has no retry link.
    assert (specialist["agent_name"], specialist["inferred"]["retry_of"]) == ("billing", None)
    assert (specialist["outcome"], specialist["schema_status"]) == ("empty", "cohort_declared")


def test_incremental_import_skips_known_sources_and_traces(tmp_path: Path) -> None:
    shutil.copy(EDGE, tmp_path / "edge.atif.json")
    shutil.copy(EDGE, tmp_path / "copy.atif.json")
    edge = {"path": "edge.atif.json", "source_kind": "atif", "family": "edge"}
    first = _cohort(tmp_path, [edge], cohort_id="first")
    again = _cohort(tmp_path, [edge, {**edge, "path": "copy.atif.json"}], cohort_id="again")
    corpus = tmp_path / "c"
    assert _run("import", "--cohort", str(first), "--corpus-dir", str(corpus))[0] == 0
    before = {name: (corpus / name).read_bytes() for name in tool_corpus.APPEND_ONLY}
    code, result = _run("import", "--cohort", str(again), "--corpus-dir", str(corpus))
    assert (code, result["selected_calls"], result["traces_imported"]) == (0, 0, 0)
    receipt = json.loads((corpus / "imports/import-0002.json").read_text(encoding="utf-8"))
    # The same bytes under another name count as already imported, so nothing counts twice.
    assert [source["status"] for source in receipt["sources"]] == ["already_imported", "already_imported"]
    for name, data in before.items():
        assert (corpus / name).read_bytes() == data
    assert _run("validate", "--corpus-dir", str(corpus))[1]["status"] == "valid"
    changed = _cohort(tmp_path, [edge], cohort_id="changed", split={"heldout_fraction": 0.1, "salt": "other"})
    code, result = _run("import", "--cohort", str(changed), "--corpus-dir", str(corpus))
    assert (code, result["message"]) == (2, "the cohort split policy differs from the frozen corpus split")


def test_reexported_trace_with_new_bytes_is_a_duplicate(tmp_path: Path) -> None:
    trace = json.loads(EDGE.read_text(encoding="utf-8"))
    (tmp_path / "a.atif.json").write_text(json.dumps(trace), encoding="utf-8")
    (tmp_path / "b.atif.json").write_text(json.dumps(trace, indent=4), encoding="utf-8")
    cohort = _cohort(
        tmp_path,
        [
            {"path": "a.atif.json", "source_kind": "atif", "family": "edge"},
            {"path": "b.atif.json", "source_kind": "atif", "family": "edge"},
        ],
    )
    code, result = _run("import", "--cohort", str(cohort), "--corpus-dir", str(tmp_path / "c"))
    assert (code, result["traces_imported"], result["selected_calls"]) == (0, 1, 5)
    reasons = [row["reason"] for row in _jsonl(tmp_path / "c/accounting.jsonl") if row["level"] == "trace"]
    assert reasons == ["duplicate_trace"]


def test_repeated_builds_are_byte_identical(tmp_path: Path) -> None:
    shutil.copy(EDGE, tmp_path / "edge.atif.json")
    cohort = _cohort(tmp_path, [{"path": "edge.atif.json", "source_kind": "atif", "family": "edge"}])
    for name in ("one", "two"):
        assert _run("import", "--cohort", str(cohort), "--corpus-dir", str(tmp_path / name))[0] == 0
    files = sorted(path.relative_to(tmp_path / "one") for path in (tmp_path / "one").rglob("*") if path.is_file())
    assert files
    for name in files:
        assert (tmp_path / "one" / name).read_bytes() == (tmp_path / "two" / name).read_bytes()


def _trace(digest: str, *keys: str) -> dict[str, Any]:
    return {"trace_digest": digest, "link_keys": list(keys)}


def test_split_keeps_linked_traces_together_and_never_moves_frozen_keys() -> None:
    policy = tool_corpus.SplitPolicy(heldout_fraction=0.5, salt="s")
    added, placed, conflicts = tool_corpus.assign_split(
        [_trace("a", "s:1", "c:x"), _trace("b", "s:2", "c:x")], policy, {}
    )
    assert placed["a"] == placed["b"] and not conflicts
    side = placed["a"][1]
    other = "development" if side == "heldout" else "heldout"
    # A later trace that shares a frozen key inherits its partition regardless of its own hash.
    _, later, _ = tool_corpus.assign_split([_trace("c", "s:3", "c:x")], policy, added)
    assert later["c"][1] == side
    # The split refuses a trace that joins keys frozen on both sides, so history stays fixed.
    frozen = {"c:x": side, "c:y": other}
    _, placed, conflicts = tool_corpus.assign_split([_trace("d", "s:4", "c:x", "c:y")], policy, frozen)
    assert (conflicts, placed) == (["d"], {})


@pytest.mark.parametrize(
    ("content", "failure", "failure_class", "empty"),
    [
        ({"success": False, "error": {"class": "validation"}}, True, "validation", False),
        ('{"exit_code": 2, "stdout": ""}', True, None, False),
        ({"success": True, "error": None, "items": []}, False, None, True),
        (
            {"eligible": False, "error": None, "eligible_item_ids": [], "ineligible_item_reasons": {"a": "x"}},
            None,
            None,
            False,
        ),
        ("Traceback (most recent call last):\n  boom", True, None, False),
        ("plain text", None, None, False),
        ("", None, None, True),
    ],
)
def test_inferred_outcomes(content: Any, failure: bool | None, failure_class: str | None, empty: bool) -> None:
    assert tool_corpus.reported_failure(content) == (failure, failure_class)
    assert tool_corpus.empty_result(content) is empty


@pytest.mark.parametrize("change", ["corpus_id", "manifest_sha256", "record_id", "arguments", "account", "duplicate"])
def test_reject_misbound_review(edge_corpus: Path, tmp_path: Path, change: str) -> None:
    corpus = tmp_path / "c"
    shutil.copytree(edge_corpus, corpus)
    review = tool_corpus.sample(corpus, 1, "test")
    for item in review["items"]:
        item["verdict"] = "agree"
    call = next(item["record"] for item in review["items"] if "record_id" in item["record"])
    if change in ("corpus_id", "manifest_sha256"):
        review[change] = "different"
    elif change == "account":
        next(item["record"] for item in review["items"] if item["case"].startswith("account:"))["reason"] = "wrong"
    elif change == "duplicate":
        review["items"].append(review["items"][0])
    else:
        call[change] = "missing" if change == "record_id" else {"changed": True}
    findings = tmp_path / "sheet.json"
    findings.write_text(json.dumps(review))
    before = (corpus / "manifest.json").read_bytes()
    with pytest.raises(tool_corpus.CorpusError):
        tool_corpus.record_review(corpus, findings)
    assert (corpus / "manifest.json").read_bytes() == before
    assert not list((corpus / "reviews").glob("*.json"))


@pytest.mark.parametrize("name", ["calls.jsonl", "accounting.jsonl"])
def test_reject_review_if_record_file_changed(edge_corpus: Path, tmp_path: Path, name: str) -> None:
    corpus = tmp_path / "c"
    shutil.copytree(edge_corpus, corpus)
    review = tool_corpus.sample(corpus, 1, "test")
    for item in review["items"]:
        item["verdict"] = "agree"
    findings = tmp_path / "sheet.json"
    findings.write_text(json.dumps(review))
    path = corpus / name
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    with pytest.raises(tool_corpus.CorpusError, match="manifest digest"):
        tool_corpus.record_review(corpus, findings)
    assert not list((corpus / "reviews").glob("*.json"))


def test_review_sheet_round_trip(edge_corpus: Path, tmp_path: Path) -> None:
    copy = tmp_path / "c"
    shutil.copytree(edge_corpus, copy)
    sheet = tmp_path / "sheet.json"
    assert _run("sample", "--corpus-dir", str(copy), "--per-case", "1", "--output", str(sheet))[0] == 0
    review = json.loads(sheet.read_text(encoding="utf-8"))
    cases = {item["case"] for item in review["items"]}
    assert {"parallel", "retry", "unpaired_call", "failure_observed", "account:result_names_no_call"} <= cases
    code, result = _run("record-review", "--corpus-dir", str(copy), "--findings", str(sheet))
    assert (code, result["message"]) == (2, "every item needs a verdict of agree or disagree")
    for item in review["items"]:
        item["verdict"] = "agree"
    sheet.write_text(json.dumps(review), encoding="utf-8")
    code, result = _run("record-review", "--corpus-dir", str(copy), "--findings", str(sheet))
    assert (code, result["agree"], result["disagree"]) == (0, len(review["items"]), 0)
    assert _run("validate", "--corpus-dir", str(copy))[1]["status"] == "valid"
    review["items"][0]["note"] = "Second review of the earlier manifest"
    sheet.write_text(json.dumps(review), encoding="utf-8")
    code, result = _run("record-review", "--corpus-dir", str(copy), "--findings", str(sheet))
    assert code == 2 and "manifest" in result["message"]
    # A later import keeps the review and its digest.
    shutil.copy(EDGE, tmp_path / "edge.atif.json")
    cohort = _cohort(
        tmp_path,
        [{"path": "edge.atif.json", "source_kind": "atif", "family": "edge"}],
        split={"heldout_fraction": 0.5, "salt": "test"},
    )
    assert _run("import", "--cohort", str(cohort), "--corpus-dir", str(copy))[0] == 0
    manifest = json.loads((copy / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["reviews"][0]["file"] in manifest["files"]
    assert _run("validate", "--corpus-dir", str(copy))[1]["status"] == "valid"

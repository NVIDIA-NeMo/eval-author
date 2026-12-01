# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Build a private, versioned corpus of tool calls from Compass traces.

trace_loading loads each source. safe_trace scrubs each trace before extraction.
trace_view supplies tool scope, turn order and result error status. Each import
appends records and rebuilds deduplicated observations and coverage from the full history."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import shutil
import sys
import tempfile
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError, field_validator, model_validator

_shared = Path(__file__).resolve().parents[2] / "eval-author" / "scripts"
if str(_shared) not in sys.path:
    sys.path.insert(0, str(_shared))
from eval_author_shared import fixture_compiler, safe_trace, trace_view  # noqa: E402

if TYPE_CHECKING:
    from trace_ingest import Span, ToolDefinition, Trace, Turn

COHORT_SCHEMA = "nemo.eval_author.tool_corpus_cohort.v1"
MANIFEST_SCHEMA = "nemo.eval_author.tool_corpus.v1"
IMPORT_SCHEMA = "nemo.eval_author.tool_corpus_import.v1"
CALL_SCHEMA = "nemo.eval_author.tool_corpus_call.v1"
TRACE_SCHEMA = "nemo.eval_author.tool_corpus_trace.v1"
ACCOUNT_SCHEMA = "nemo.eval_author.tool_corpus_account.v1"
OBSERVATION_SCHEMA = "nemo.eval_author.tool_corpus_observation.v1"
COVERAGE_SCHEMA = "nemo.eval_author.tool_corpus_coverage.v1"
SPLIT_SCHEMA = "nemo.eval_author.tool_corpus_split.v1"
REVIEW_SCHEMA = "nemo.eval_author.tool_corpus_review.v1"
FILE_KINDS = ("atif", "mlflow", "gym", "trace")
PARTITIONS = ("development", "heldout")
# Appending preserves the prefix digests from earlier imports.
APPEND_ONLY = ("traces.jsonl", "calls.jsonl", "accounting.jsonl")
# Each import rebuilds these files from the full history.
DERIVED = ("observations.jsonl", "coverage.json", "coverage.md")
PAGINATION_REQUEST_KEYS = frozenset(
    {"cursor", "page", "page_token", "pageToken", "offset", "next_token", "start_after", "after", "continuation"}
)
PAGINATION_RESPONSE_KEYS = frozenset(
    {"next_cursor", "next_page_token", "nextPageToken", "has_more", "next_page", "next_offset", "continuation"}
)
STATE_KEYS = frozenset({"version", "expected_version", "observed_version", "etag", "revision", "state_version"})
LONG_STRING = 1000
_TRACE_FIELDS = ("source_index", "source_sha256", "trace_digest", "trace_id", "session_id", "family")


class CorpusError(ValueError):
    """Invalid cohort or corpus. Error messages omit source content."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class CohortSource(_Strict):
    path: str = Field(min_length=1)
    source_kind: Literal["atif", "mlflow", "gym", "trace"]
    family: str = Field(min_length=1, max_length=120)
    row: int | None = Field(default=None, ge=1)
    trace_id: str | None = None
    max_traces: int = Field(default=1000, ge=1)


class SplitPolicy(_Strict):
    heldout_fraction: float = Field(gt=0, lt=1)
    salt: str = Field(min_length=1)
    # Group traces that share an argument value, such as a customer ID.
    link_argument_keys: list[str] = Field(default_factory=list)
    # Keep each trace family in one partition.
    group_by_family: bool = False


class FrozenSplit(_Strict):
    schema_: Literal["nemo.eval_author.tool_corpus_split.v1"] = Field(default=SPLIT_SCHEMA, alias="schema")
    assignments: dict[str, Literal["development", "heldout"]] = Field(default_factory=dict)
    groups: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def matching_keys(self) -> "FrozenSplit":
        if self.assignments.keys() != self.groups.keys():
            raise ValueError("frozen group and partition keys differ")
        return self


class DeclaredTool(_Strict):
    name: str = Field(min_length=1)
    server: str | None = None
    description: str | None = None
    input_schema: dict[str, Any] | None = None


class Cohort(_Strict):
    schema_: Literal["nemo.eval_author.tool_corpus_cohort.v1"] = Field(alias="schema")
    cohort_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
    description: str = ""
    access: str = Field(min_length=1, description="Access classification inherited from the source")
    tool_set: list[str] | None = Field(default=None, description="Tool names to select. Use null for all tools.")
    declared_tools: list[DeclaredTool] = Field(default_factory=list)
    ignore_result_keys: list[str] = Field(default_factory=list)
    split: SplitPolicy
    sources: list[CohortSource] = Field(min_length=1)

    @field_validator("tool_set")
    @classmethod
    def _nonempty_tools(cls, value: list[str] | None) -> list[str] | None:
        if value is not None and (not value or len(set(value)) != len(value)):
            raise ValueError("tool_set must be null or a nonempty list without repeats")
        return value


class SourceReceipt(_Strict):
    index: int
    path: str
    source_kind: str
    family: str
    row: int | None
    trace_id: str | None
    source_sha256: str | None
    status: Literal["loaded", "excluded", "already_imported"]
    reason: str | None = None
    trace_count: int = 0


class ImportAccounting(_Strict):
    model_config = ConfigDict(strict=True)

    traces_imported: int
    tool_spans: int
    selected_calls: int
    paired_calls: int
    unpaired_calls: int
    not_selected_calls: int
    balanced: bool
    reasons: dict[str, int]


class ImportReceipt(_Strict):
    schema_: Literal["nemo.eval_author.tool_corpus_import.v1"] = Field(alias="schema")
    import_id: str
    cohort: Cohort
    cohort_sha256: str
    loader: dict[str, str]
    trace_schema_version: str
    extractor_sha256: str
    sources: list[SourceReceipt]
    accounting: ImportAccounting


class ResultRecord(_Strict):
    content: Any
    content_recorded: bool
    source: Literal["tool_call.results", "span.output"]
    error_status: str
    subagent_refs: int = 0
    replay_exact: bool


class Inferred(_Strict):
    """Values inferred from recorded content or order."""

    reported_failure: bool | None
    failure_class: str | None
    empty_result: bool | None
    pagination_request: Literal["first_page", "continuation"] | None
    pagination_response: Literal["more_available", "exhausted"] | None
    retry_of: str | None
    repeat_of: str | None
    boundary: list[str]


class CallRecord(_Strict):
    schema_: Literal["nemo.eval_author.tool_corpus_call.v1"] = Field(alias="schema")
    record_id: str
    import_id: str
    source_index: int
    source_sha256: str
    trace_digest: str
    trace_id: str
    session_id: str | None
    family: str
    group: str
    partition: Literal["development", "heldout"]
    agent_span_id: str | None
    agent_name: str | None
    span_id: str
    ordinal: int
    execution_order: int
    order_basis: Literal["call_index", "turns", "span_tree"]
    issuing_turn_id: str | None
    parallel_group: str | None
    parallel_size: int | None
    call_id: str | None
    call_index: int | None
    server: str | None
    tool_name: str
    schema_status: Literal["declared", "ambiguous", "undeclared", "unscoped", "cohort_declared"]
    schema_digest: str | None
    arguments: Any
    arguments_recorded: bool
    replay_exact_arguments: bool
    input_shape: str
    results: list[ResultRecord]
    pairing: Literal["paired", "unpaired_call"]
    error_status: str
    span_error: Any
    outcome: Literal["success", "failure", "empty", "unknown", "unpaired"]
    outcome_basis: Literal["observed", "inferred", "none"]
    observed_state: dict[str, Any]
    inferred: Inferred
    start_time: str | None
    end_time: str | None
    turn_timestamp: str | None
    prior_user_text: str | None
    missing: list[str]


class TraceRecord(_Strict):
    schema_: Literal["nemo.eval_author.tool_corpus_trace.v1"] = Field(alias="schema")
    import_id: str
    source_index: int
    source_sha256: str
    trace_digest: str
    trace_id: str
    session_id: str | None
    family: str
    group: str
    link_keys: list[str]
    partition: Literal["development", "heldout"]
    losses: dict[str, int]
    redactions: dict[str, int]
    tool_spans: int
    selected_calls: int
    turns_recorded: bool


class AccountRecord(_Strict):
    schema_: Literal["nemo.eval_author.tool_corpus_account.v1"] = Field(alias="schema")
    import_id: str
    level: Literal["source", "trace", "call", "result", "link"]
    status: Literal["excluded", "unsupported", "unpaired"]
    reason: str
    source_index: int
    trace_digest: str | None = None
    span_id: str | None = None
    turn_id: str | None = None
    tool_name: str | None = None


class ImportEntry(_Strict):
    import_id: str
    cohort_id: str
    cohort_sha256: str
    receipt: str
    lines: dict[str, int]
    prefix_sha256: dict[str, str]


class Manifest(_Strict):
    schema_: Literal["nemo.eval_author.tool_corpus.v1"] = Field(alias="schema")
    corpus_id: str
    access: str
    loader: dict[str, str]
    trace_schema_version: str
    extractor_sha256: str
    split: SplitPolicy
    ignore_result_keys: list[str]
    imports: list[ImportEntry] = Field(min_length=1)
    tool_definitions: dict[str, dict[str, Any]]
    files: dict[str, str]
    counts: dict[str, StrictInt]
    reviews: list[dict[str, Any]]

    @model_validator(mode="after")
    def _ordered_imports(self) -> Manifest:
        for position, entry in enumerate(self.imports, start=1):
            if entry.import_id != f"import-{position:04d}":
                raise ValueError("imports must be numbered consecutively")
        return self


def _sha256(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str).encode()


def _short(value: Any, prefix: str) -> str:
    return f"{prefix}-{hashlib.sha256(_canonical(value)).hexdigest()[:20]}"


def _json_line(model: BaseModel) -> str:
    return json.dumps(model.model_dump(mode="json", by_alias=True), sort_keys=True, ensure_ascii=False) + "\n"


def _json_file(value: Any) -> bytes:
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode()


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("xb") as stream:
        os.chmod(stream.name, 0o600)
        stream.write(data)


def _unset(value: Any) -> bool:
    from trace_ingest import UNSET

    return value is UNSET


def _plain(value: Any) -> Any:
    """Represent the Compass UNSET sentinel as None."""
    if _unset(value):
        return None
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return value


def _parsed(content: Any) -> Any:
    """Decode strings that contain JSON objects or arrays. Keep other values unchanged."""
    if isinstance(content, str) and content.lstrip()[:1] in ("{", "["):
        with contextlib.suppress(ValueError):
            return json.loads(content)
    return content


def _strip_keys(value: Any, keys: frozenset[str]) -> Any:
    if not keys:
        return value
    if isinstance(value, dict):
        return {key: _strip_keys(item, keys) for key, item in value.items() if key not in keys}
    if isinstance(value, list):
        return [_strip_keys(item, keys) for item in value]
    if isinstance(value, str) and value.lstrip()[:1] in ("{", "["):
        parsed = _parsed(value)
        if parsed is not value:
            return _strip_keys(parsed, keys)
    return value


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _lost(value: Any) -> bool:
    return any(safe_trace.lost_source_content(text) for text in _strings(value))


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


def input_shape(arguments: Any) -> str:
    if not isinstance(arguments, dict):
        return _type_name(arguments)
    return "{" + ",".join(f"{key}:{_type_name(arguments[key])}" for key in sorted(arguments)) + "}"


def content_digest(trace: Trace) -> str:
    """Omit source links so re-exports of the same safe trace have the same digest."""
    pending: list[Any] = [payload := trace.model_dump(mode="json")]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            value.pop("source_url", None)
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return _sha256(_canonical(payload))


def extractor_sha256() -> str:
    digest = hashlib.sha256()
    for path in map(Path, (__file__, trace_view.__file__, safe_trace.__file__, fixture_compiler.__file__)):
        digest.update(path.name.encode() + b"\0" + path.read_bytes())
    return "sha256:" + digest.hexdigest()


def reported_failure(content: Any) -> tuple[bool | None, str | None]:
    """Return the failure status and class, if the result reports them."""
    value = _parsed(content)
    if isinstance(value, dict):
        error = value.get("error")
        failure_class = None
        if isinstance(error, dict):
            for key in ("class", "code", "type"):
                if isinstance(error.get(key), str):
                    failure_class = error[key]
                    break
        elif isinstance(error, str) and error:
            failure_class = "error"
        exit_code = value.get("exit_code", value.get("returncode"))
        if (
            error not in (None, "", False, {}, [])
            or value.get("success") is False
            or value.get("ok") is False
            or (isinstance(exit_code, int) and not isinstance(exit_code, bool) and exit_code != 0)
            or value.get("status") in ("error", "failed", "failure")
        ):
            return True, failure_class
        if value.get("success") is True or value.get("ok") is True or exit_code == 0:
            return False, None
        return None, None
    if isinstance(value, str) and (
        "Traceback (most recent call last)" in value or value.startswith(("Error", "ERROR"))
    ):
        return True, None
    return None, None


def empty_result(content: Any) -> bool | None:
    value = _parsed(content)
    if value is None or value in ("", [], {}):
        return True
    if isinstance(value, dict):
        # A nonempty map of per-item reasons counts as content.
        collections = [
            item for key, item in value.items() if isinstance(item, (list, dict)) and key not in ("error", "warnings")
        ]
        if collections:
            return all(not item for item in collections)
        return False
    return False if isinstance(value, (str, list)) else None


def _page_one_request(definition: dict[str, Any] | None) -> str | None:
    schema = (definition or {}).get("input_schema")
    properties = schema.get("properties") if isinstance(schema, dict) else None
    page = properties.get("page") if isinstance(properties, dict) else None
    minimum = page.get("minimum") if isinstance(page, dict) else None
    if isinstance(minimum, bool):
        return None
    if minimum == 1:
        return "first_page"
    return "continuation" if minimum == 0 else None


def pagination(
    arguments: Any, contents: list[Any], definition: dict[str, Any] | None = None
) -> tuple[str | None, str | None]:
    request = None
    if isinstance(arguments, dict):
        present = PAGINATION_REQUEST_KEYS.intersection(arguments)
        if present:
            request = "first_page"
            page = arguments.get("page")
            if page in (1, "1") and not isinstance(page, bool):
                request = _page_one_request(definition)
                present = present - {"page"}
            if any(arguments[key] not in (None, 0, "", "0") for key in present):
                request = "continuation"
    response = None
    for content in contents:
        value = _parsed(content)
        if isinstance(value, dict):
            present = [key for key in value if key in PAGINATION_RESPONSE_KEYS]
            if present:
                more = any(value[key] not in (None, False, "", 0) for key in present)
                response = "more_available" if more else (response or "exhausted")
    return request, response


def boundary_flags(arguments: Any, definition: dict[str, Any] | None) -> list[str]:
    flags: set[str] = set()
    if arguments is None:
        flags.add("arguments_unrecorded")
    elif isinstance(arguments, dict) and not arguments:
        flags.add("empty_arguments")
    pending = [arguments]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            pending.extend(value.values())
        elif isinstance(value, list):
            if not value:
                flags.add("empty_array")
            pending.extend(value)
        elif value is None and arguments is not None:
            flags.add("null_value")
        elif isinstance(value, str):
            if value == "":
                flags.add("empty_string")
            elif len(value) > LONG_STRING:
                flags.add("long_string")
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            if value == 0:
                flags.add("zero")
            elif value < 0:
                flags.add("negative")
    schema = (definition or {}).get("input_schema")
    if isinstance(schema, dict) and isinstance(arguments, dict):
        required = schema.get("required")
        if isinstance(required, list) and any(key not in arguments for key in required if isinstance(key, str)):
            flags.add("missing_required_argument")
        properties = schema.get("properties")
        if isinstance(properties, dict) and any(key not in properties for key in arguments):
            flags.add("undeclared_argument")
    return sorted(flags)


def observed_state(arguments: Any, contents: list[Any]) -> dict[str, Any]:
    state: dict[str, Any] = {}
    if isinstance(arguments, dict):
        state.update({f"arguments.{key}": arguments[key] for key in sorted(arguments) if key in STATE_KEYS})
    for index, content in enumerate(contents):
        value = _parsed(content)
        if isinstance(value, dict):
            state.update({f"results.{index}.{key}": value[key] for key in sorted(value) if key in STATE_KEYS})
    return state


def _load_source(path: Path, source: CohortSource) -> tuple[list[Trace], str]:
    import trace_loading

    with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        return trace_loading.load_snapshot(
            path, source.source_kind, max_traces=source.max_traces, row=source.row, trace_id=source.trace_id
        )


def _definition(definition: ToolDefinition) -> dict[str, Any]:
    return {
        "name": definition.name,
        "server": _plain(definition.server),
        "description": _plain(definition.description),
        "input_schema": _plain(definition.input_schema),
    }


class _Extraction:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.accounts: list[dict[str, Any]] = []
        self.definitions: dict[str, dict[str, Any]] = {}
        self.tool_spans = 0
        self.link_values: list[tuple[str, str]] = []


def _schema_for(
    span: Span, scoped: list[ToolDefinition] | None, declared: dict[str, list[dict[str, Any]]]
) -> tuple[str, dict[str, Any] | None]:
    server = span.tool_call.server if span.tool_call is not None and span.tool_call.server else None
    name = (span.tool_name or "").strip()
    if scoped is not None:
        matches = fixture_compiler.matching_tool_definitions(scoped, server, name)
        if len(matches) == 1:
            return "declared", _definition(matches[0])
        if len(matches) > 1:
            return "ambiguous", None
    candidates = [item for item in declared.get(name, []) if (item.get("server") or None) == server]
    if len(candidates) == 1:
        return "cohort_declared", candidates[0]
    return ("undeclared" if scoped is not None else "unscoped"), None


def _results(span: Span) -> list[tuple[Any, str, str, int, bool]]:
    """Return each result with its source field, error status, subagent count and content-presence flag."""
    recorded = trace_view.tool_results(span)
    if recorded:
        return [
            (
                _plain(result.content),
                "tool_call.results",
                trace_view.error_status(result),
                len(result.subagent_refs),
                not _unset(result.content),
            )
            for result in recorded
        ]
    if not _unset(span.output) and span.output is not None:
        status = "error" if span.error not in (None, "") and not _unset(span.error) else "unrecorded"
        return [(_plain(span.output), "span.output", status, 0, True)]
    return []


def _combined_status(statuses: list[str]) -> str:
    distinct = set(statuses)
    if not distinct:
        return "unrecorded"
    if "invalid" in distinct:
        return "invalid"
    if "conflicting" in distinct or {"error", "not_error"} <= distinct:
        return "conflicting"
    if "error" in distinct:
        return "error"
    if distinct == {"not_error"}:
        return "not_error"
    return "unrecorded"


def _agent_name(agent: Span | None) -> str | None:
    identity = None if agent is None else _plain(agent.agent)
    return identity.get("name") if isinstance(identity, dict) else None


def _iso(value: Any) -> str | None:
    if value is None or _unset(value):
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def execution_order(
    trace: Trace, tool_spans: list[tuple[str | None, Span]]
) -> tuple[list[tuple[int, str | None, Span]], str]:
    """Return TOOL spans with their span-tree ordinals and the basis for their order.

    Use Compass ToolCall.index if every call has a distinct index. Otherwise, use
    turn order across agents if every call has an issuing turn. The fallback follows
    the span tree depth first and can interleave nested agents.
    """
    numbered = [(ordinal, owner, span) for ordinal, (owner, span) in enumerate(tool_spans)]
    indexes = [span.tool_call.index if span.tool_call is not None else None for _, _, span in numbered]
    if numbered and None not in indexes and len(set(indexes)) == len(indexes):
        return sorted(numbered, key=lambda item: item[2].tool_call.index), "call_index"  # type: ignore[union-attr]
    position: dict[str, tuple[int, int]] = {}
    for turn_position, (_, turn) in enumerate(trace_view.turns_in_execution_order(trace)):
        for within, span_id in enumerate(turn.tool_call_span_ids):
            position.setdefault(span_id, (turn_position, within))
    if numbered and all(span.id in position for _, _, span in numbered):
        return sorted(numbered, key=lambda item: position[item[2].id]), "turns"
    return numbered, "span_tree"


def extract(
    trace: Trace,
    *,
    tool_set: frozenset[str] | None,
    declared: dict[str, list[dict[str, Any]]],
    link_keys: tuple[str, ...],
    ignore_result_keys: frozenset[str] = frozenset(),
) -> _Extraction:
    """Extract call records and accounting rows from every TOOL span in a safe trace. Leave split fields unset."""
    out = _Extraction()
    spans = trace_view.spans_by_id(trace)
    scope = trace_view.tool_definitions_in_scope(trace)
    issuing: dict[str, Turn] = {}
    for _, turn in trace_view.iter_turns(trace):
        for span_id in turn.tool_call_span_ids:
            issuing.setdefault(span_id, turn)
        for result in turn.unlinked_results:
            out.accounts.append(
                {"level": "result", "status": "unpaired", "reason": "result_names_no_call", "turn_id": turn.id}
            )
    for loss in trace.losses:
        if loss.code == "unresolved_subagent_ref":
            out.accounts.append(
                {
                    "level": "call",
                    "status": "unsupported",
                    "reason": "subagent_not_loaded",
                    "span_id": loss.span_id,
                    "turn_id": loss.turn_id,
                }
            )
    tool_spans = trace_view.tool_spans(trace)
    ordered, order_basis = execution_order(trace, tool_spans)
    # Track the last matching call for each agent to identify retries and repeats.
    last_call: dict[tuple[str | None, str], dict[str, Any]] = {}
    for position, (ordinal, owner, span) in enumerate(ordered):
        out.tool_spans += 1
        if not span.tool_name:
            out.accounts.append(
                {"level": "call", "status": "unsupported", "reason": "tool_name_unrecorded", "span_id": span.id}
            )
            continue
        if tool_set is not None and span.tool_name not in tool_set:
            out.accounts.append(
                {
                    "level": "call",
                    "status": "excluded",
                    "reason": "not_in_tool_set",
                    "span_id": span.id,
                    "tool_name": span.tool_name,
                }
            )
            continue
        call = span.tool_call
        arguments_recorded = not _unset(span.input)
        arguments = _plain(span.input)
        schema_status, definition = _schema_for(span, scope.get(span.id), declared)
        schema_digest = None
        if definition is not None:
            schema_digest = _short(definition, "tool")
            out.definitions[schema_digest] = definition
        results = _results(span)
        contents = [content for content, _, _, _, recorded in results if recorded]
        statuses = [status for _, _, status, _, _ in results]
        error_status = _combined_status(statuses)
        failures = [reported_failure(content) for content in contents]
        failure = (
            True
            if any(item[0] for item in failures)
            else (False if failures and all(item[0] is False for item in failures) else None)
        )
        failure_class = next((item[1] for item in failures if item[1]), None)
        empties = [empty_result(content) if recorded else None for content, _, _, _, recorded in results]
        empty = all(item is True for item in empties) if empties else None
        if not results:
            outcome, basis = "unpaired", "none"
        elif error_status in ("error", "conflicting", "invalid"):
            outcome, basis = "failure", "observed"
        elif error_status == "not_error":
            outcome, basis = "success", "observed"
        elif failure:
            outcome, basis = "failure", "inferred"
        elif empty:
            outcome, basis = "empty", "inferred"
        elif failure is False:
            outcome, basis = "success", "inferred"
        else:
            outcome, basis = "unknown", "none"
        request, response = pagination(arguments, contents, definition)
        turn = issuing.get(span.id)
        parallel = len(turn.tool_call_span_ids) if turn is not None else None
        key = (owner, span.tool_name + "\0" + _canonical(arguments).decode())
        previous = last_call.get(key)
        retry_of = repeat_of = None
        if previous is not None:
            if previous["outcome"] == "failure":
                retry_of = previous["span_id"]
            else:
                repeat_of = previous["span_id"]
        agent = spans.get(owner) if owner is not None else None
        missing = [
            name
            for name, absent in (
                ("tool_call", call is None),
                ("call_id", call is None or not call.call_id),
                ("arguments", not arguments_recorded),
                ("results", not results),
                ("tool_definition", definition is None),
                ("start_time", span.start_time is None),
                ("end_time", span.end_time is None),
                ("issuing_turn", turn is None),
            )
            if absent
        ]
        record = {
            "agent_span_id": owner,
            "agent_name": _agent_name(agent),
            "span_id": span.id,
            "ordinal": ordinal,
            "execution_order": position,
            "order_basis": order_basis,
            "issuing_turn_id": turn.id if turn is not None else None,
            "parallel_group": turn.id if turn is not None and len(turn.tool_call_span_ids) > 1 else None,
            "parallel_size": parallel,
            "call_id": call.call_id if call is not None else None,
            "call_index": call.index if call is not None else None,
            "server": call.server if call is not None else None,
            "tool_name": span.tool_name,
            "schema_status": schema_status,
            "schema_digest": schema_digest,
            "arguments": arguments,
            "arguments_recorded": arguments_recorded,
            "replay_exact_arguments": not _lost(arguments),
            "input_shape": input_shape(arguments),
            "results": [
                {
                    "content": content,
                    "source": source,
                    "error_status": status,
                    "subagent_refs": refs,
                    "replay_exact": not _lost(_strip_keys(content, ignore_result_keys)),
                    "content_recorded": recorded,
                }
                for content, source, status, refs, recorded in results
            ],
            "pairing": "paired" if results else "unpaired_call",
            "error_status": error_status,
            "span_error": _plain(span.error),
            "outcome": outcome,
            "outcome_basis": basis,
            "observed_state": observed_state(arguments, contents),
            "inferred": {
                "reported_failure": failure,
                "failure_class": failure_class,
                "empty_result": empty,
                "pagination_request": request,
                "pagination_response": response,
                "retry_of": retry_of,
                "repeat_of": repeat_of,
                "boundary": boundary_flags(arguments if arguments_recorded else None, definition),
            },
            "start_time": _iso(span.start_time),
            "end_time": _iso(span.end_time),
            "turn_timestamp": _iso(turn.timestamp) if turn is not None else None,
            "prior_user_text": call.prior_user_text if call is not None else None,
            "missing": missing,
        }
        last_call[key] = record
        out.calls.append(record)
        if isinstance(arguments, dict):
            for name in link_keys:
                value = arguments.get(name)
                if isinstance(value, str) and safe_trace.lost_source_content(value, include_pseudonyms=False):
                    out.accounts.append({"level": "link", "status": "excluded", "reason": "redacted_link_value"})
                elif isinstance(value, (str, int)) and not isinstance(value, bool) and value != "":
                    out.link_values.append((name, str(value)))
    return out


class _Groups:
    """Union-find over link keys."""

    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, key: str) -> str:
        self.parent.setdefault(key, key)
        while self.parent[key] != key:
            self.parent[key] = self.parent[self.parent[key]]
            key = self.parent[key]
        return key

    def union(self, keys: list[str]) -> None:
        roots = sorted({self.find(key) for key in keys})
        for root in roots[1:]:
            self.parent[root] = roots[0]


def _partition(salt: str, anchor: str, fraction: float) -> Literal["development", "heldout"]:
    value = int.from_bytes(hashlib.sha256(f"{salt}\0{anchor}".encode()).digest()[:8], "big") / 2**64
    return "heldout" if value < fraction else "development"


def _hashed(key: str) -> str:
    return "link-" + hashlib.sha256(key.encode()).hexdigest()[:20]


def assign_split(
    traces: list[dict[str, Any]], policy: SplitPolicy, frozen: FrozenSplit
) -> tuple[FrozenSplit, dict[str, tuple[str, str]], dict[str, str]]:
    """Extend the split without merging or relabeling already published groups."""
    groups = _Groups()
    for trace in traces:
        groups.union(trace["link_keys"])
    members: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for trace in traces:
        members[groups.find(trace["link_keys"][0])].append(trace)
    split = frozen.model_copy(deep=True)
    placed: dict[str, tuple[str, str]] = {}
    conflicts: dict[str, str] = {}
    for root in sorted(members):
        component = members[root]
        keys = sorted({key for trace in component for key in trace["link_keys"]})
        sides: set[Literal["development", "heldout"]] = {
            frozen.assignments[key] for key in keys if key in frozen.assignments
        }
        labels = {frozen.groups[key] for key in keys if key in frozen.groups}
        if len(sides) > 1 or len(labels) > 1:
            reason = "links_groups_frozen_on_both_sides_of_split" if len(sides) > 1 else "links_distinct_frozen_groups"
            conflicts.update((trace["trace_digest"], reason) for trace in component)
            continue
        anchor = keys[0]
        partition = sides.pop() if sides else _partition(policy.salt, anchor, policy.heldout_fraction)
        group = labels.pop() if labels else _short(anchor, "group")
        for key in keys:
            split.assignments[key] = partition
            split.groups[key] = group
        for trace in component:
            placed[trace["trace_digest"]] = (group, partition)
    return split, placed, conflicts


class _State:
    """Corpus files used to check the manifest and read records."""

    def __init__(self, directory: Path, *, verify_review_files: bool = False) -> None:
        self.directory = directory
        manifest_bytes = (directory / "manifest.json").read_bytes()
        self.manifest = Manifest.model_validate_json(manifest_bytes)
        self.manifest_sha256 = _sha256(manifest_bytes)
        self.split = FrozenSplit.model_validate_json((directory / "split.json").read_bytes())
        self.lines: dict[str, list[str]] = {}
        for name in APPEND_ONLY:
            raw = (directory / name).read_bytes()
            if verify_review_files and name in ("calls.jsonl", "accounting.jsonl"):
                if _sha256(raw) != self.manifest.files.get(name):
                    raise CorpusError(f"{name} does not match its manifest digest")
            self.lines[name] = raw.decode("utf-8").splitlines(keepends=True)

    def traces(self) -> list[TraceRecord]:
        return [TraceRecord.model_validate_json(line) for line in self.lines["traces.jsonl"]]

    def calls(self) -> list[CallRecord]:
        return [CallRecord.model_validate_json(line) for line in self.lines["calls.jsonl"]]

    def accounts(self) -> list[AccountRecord]:
        return [AccountRecord.model_validate_json(line) for line in self.lines["accounting.jsonl"]]


def _read_cohort(path: Path) -> tuple[Cohort, bytes]:
    raw = path.read_bytes()
    try:
        return Cohort.model_validate_json(raw), raw
    except ValidationError as error:
        locations = sorted({".".join(str(part) for part in item["loc"]) for item in error.errors()})[:8]
        raise CorpusError(f"cohort does not match {COHORT_SCHEMA}: {', '.join(locations)}") from None


def _import(cohort_path: Path, corpus: Path) -> dict[str, Any]:
    cohort, cohort_raw = _read_cohort(cohort_path)
    import trace_loading

    trace_loading.check_installation()
    previous: _State | None = _State(corpus) if corpus.exists() else None
    extractor = extractor_sha256()
    if previous is not None:
        manifest = previous.manifest
        if manifest.extractor_sha256 != extractor:
            raise CorpusError("a different extractor built this corpus. Build a new corpus")
        if (
            manifest.loader != trace_loading.LOADER
            or manifest.trace_schema_version != trace_loading.TRACE_SCHEMA_VERSION
        ):
            raise CorpusError("a different Compass pin built this corpus. Build a new corpus")
        if manifest.split != cohort.split:
            raise CorpusError("the cohort split policy differs from the frozen corpus split")
        if manifest.ignore_result_keys != cohort.ignore_result_keys:
            raise CorpusError("the cohort ignore_result_keys differ from the corpus")
        if manifest.access != cohort.access:
            raise CorpusError("the cohort access classification differs from the corpus")
    import_number = 1 if previous is None else len(previous.manifest.imports) + 1
    import_id = f"import-{import_number:04d}"
    known_sources = (
        set()
        if previous is None
        else {
            (item["source_sha256"], item["source_kind"], item["row"], item["trace_id"])
            for entry in previous.manifest.imports
            for item in json.loads((corpus / entry.receipt).read_bytes())["sources"]
            if item["status"] == "loaded"
        }
    )
    known_traces = {} if previous is None else {trace.trace_digest: trace for trace in previous.traces()}
    known_ids = {trace.trace_id: trace.trace_digest for trace in known_traces.values()}
    frozen = FrozenSplit() if previous is None else previous.split
    declared: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for tool in cohort.declared_tools:
        declared[tool.name].append(tool.model_dump(mode="json"))
    tool_set = frozenset(cohort.tool_set) if cohort.tool_set is not None else None
    link_keys = tuple(cohort.split.link_argument_keys)

    receipts: list[SourceReceipt] = []
    accounts: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    definitions: dict[str, dict[str, Any]] = {}
    seen_digests: set[str] = set()
    for index, source in enumerate(cohort.sources):
        path = Path(source.path)
        if not path.is_absolute():
            path = cohort_path.parent / path
        base: dict[str, Any] = {
            "index": index,
            "path": source.path,
            "source_kind": source.source_kind,
            "family": source.family,
            "row": source.row,
            "trace_id": source.trace_id,
        }
        try:
            traces, digest = _load_source(path, source)
        except trace_loading.TraceLoadError as error:
            receipts.append(SourceReceipt(**base, source_sha256=None, status="excluded", reason=str(error)))
            accounts.append({"level": "source", "status": "excluded", "reason": "load_refused", "source_index": index})
            continue
        except (OSError, ValueError) as error:
            reason = f"{type(error).__name__} while loading"
            receipts.append(SourceReceipt(**base, source_sha256=None, status="excluded", reason=reason))
            accounts.append({"level": "source", "status": "excluded", "reason": "load_failed", "source_index": index})
            continue
        identity = (digest, source.source_kind, source.row, source.trace_id)
        if identity in known_sources:
            receipts.append(
                SourceReceipt(**base, source_sha256=digest, status="already_imported", trace_count=len(traces))
            )
            continue
        known_sources.add(identity)
        receipts.append(SourceReceipt(**base, source_sha256=digest, status="loaded", trace_count=len(traces)))
        for trace in traces:
            try:
                safe, redactions = safe_trace.scrub(trace)
            except safe_trace.SafeTraceError:
                accounts.append(
                    {"level": "trace", "status": "excluded", "reason": "scrub_failed", "source_index": index}
                )
                continue
            trace_digest = content_digest(safe)
            if trace_digest in known_traces or trace_digest in seen_digests:
                accounts.append(
                    {
                        "level": "trace",
                        "status": "excluded",
                        "reason": "duplicate_trace",
                        "source_index": index,
                        "trace_digest": trace_digest,
                    }
                )
                continue
            if safe.id in known_ids:
                accounts.append(
                    {
                        "level": "trace",
                        "status": "excluded",
                        "reason": "trace_id_imported_with_different_content",
                        "source_index": index,
                        "trace_digest": trace_digest,
                    }
                )
                continue
            seen_digests.add(trace_digest)
            known_ids[safe.id] = trace_digest
            extraction = extract(
                safe,
                tool_set=tool_set,
                declared=declared,
                link_keys=link_keys,
                ignore_result_keys=frozenset(cohort.ignore_result_keys),
            )
            definitions.update(extraction.definitions)
            keys = [f"session:{safe.session_id or safe.id}"]
            keys += [f"arg:{name}:{value}" for name, value in extraction.link_values]
            if cohort.split.group_by_family:
                keys.append(f"family:{source.family}")
            pending.append(
                {
                    "source_index": index,
                    "source_sha256": digest,
                    "trace_digest": trace_digest,
                    "trace_id": safe.id,
                    "session_id": safe.session_id,
                    "family": source.family,
                    "link_keys": sorted({_hashed(key) for key in keys}),
                    "losses": dict(sorted(Counter(loss.code for loss in safe.losses).items())),
                    "redactions": redactions,
                    "tool_spans": extraction.tool_spans,
                    "turns_recorded": any(True for _ in trace_view.iter_turns(safe)),
                    "extraction": extraction,
                }
            )
    split, placed, conflicts = assign_split(pending, cohort.split, frozen)
    trace_rows: list[TraceRecord] = []
    call_rows: list[CallRecord] = []
    for trace in pending:
        extraction: _Extraction = trace["extraction"]
        common = {"source_index": trace["source_index"]}
        conflict = trace["trace_digest"] in conflicts
        for account in extraction.accounts:
            if not conflict or account["level"] == "link":
                accounts.append({**account, **common, "trace_digest": trace["trace_digest"]})
        if conflict:
            accounts.append(
                {
                    **common,
                    "level": "trace",
                    "status": "excluded",
                    "reason": conflicts[trace["trace_digest"]],
                    "trace_digest": trace["trace_digest"],
                }
            )
            continue
        group, partition = placed[trace["trace_digest"]]
        span_records = {
            record["span_id"]: _short([trace["trace_digest"], record["span_id"]], "call") for record in extraction.calls
        }
        for record in extraction.calls:
            inferred = dict(record["inferred"])
            for field in ("retry_of", "repeat_of"):
                if inferred[field] is not None:
                    inferred[field] = span_records[inferred[field]]
            call = CallRecord.model_validate(
                {
                    **record,
                    "inferred": inferred,
                    "schema": CALL_SCHEMA,
                    "record_id": span_records[record["span_id"]],
                    "import_id": import_id,
                    "group": group,
                    "partition": partition,
                    **{key: trace[key] for key in _TRACE_FIELDS},
                }
            )
            call_rows.append(call)
        trace_rows.append(
            TraceRecord.model_validate(
                {
                    **{key: value for key, value in trace.items() if key != "extraction"},
                    "schema": TRACE_SCHEMA,
                    "import_id": import_id,
                    "group": group,
                    "partition": partition,
                    "selected_calls": len(extraction.calls),
                }
            )
        )
    account_rows = [AccountRecord(schema=ACCOUNT_SCHEMA, import_id=import_id, **account) for account in accounts]
    receipt = {
        "schema": IMPORT_SCHEMA,
        "import_id": import_id,
        "cohort": json.loads(cohort_raw),
        "cohort_sha256": _sha256(cohort_raw),
        "loader": trace_loading.LOADER,
        "trace_schema_version": trace_loading.TRACE_SCHEMA_VERSION,
        "extractor_sha256": extractor,
        "sources": [item.model_dump(mode="json") for item in receipts],
        "accounting": _import_accounting(trace_rows, call_rows, account_rows).model_dump(),
    }
    return _commit(
        corpus,
        previous,
        cohort,
        import_id,
        receipt,
        list(map(_json_line, trace_rows)),
        list(map(_json_line, call_rows)),
        list(map(_json_line, account_rows)),
        split,
        definitions,
    )


def _import_accounting(
    traces: list[TraceRecord], calls: list[CallRecord], accounts: list[AccountRecord]
) -> ImportAccounting:
    reasons = Counter(f"{item.level}:{item.status}:{item.reason}" for item in accounts)
    paired = sum(call.pairing == "paired" for call in calls)
    unpaired = sum(call.pairing == "unpaired_call" for call in calls)
    tool_spans = sum(trace.tool_spans for trace in traces)
    not_selected = sum(
        item.level == "call" and item.reason in ("not_in_tool_set", "tool_name_unrecorded") for item in accounts
    )
    return ImportAccounting(
        traces_imported=len(traces),
        tool_spans=tool_spans,
        selected_calls=len(calls),
        paired_calls=paired,
        unpaired_calls=unpaired,
        not_selected_calls=not_selected,
        balanced=tool_spans == len(calls) + not_selected and len(calls) == paired + unpaired,
        reasons=dict(reasons),
    )


def _inventory(imports: list[ImportEntry], reviews: list[dict[str, Any]]) -> set[str]:
    return {*APPEND_ONLY, *DERIVED, "split.json", *(entry.receipt for entry in imports), *(r["file"] for r in reviews)}


def _commit(
    corpus: Path,
    previous: _State | None,
    cohort: Cohort,
    import_id: str,
    receipt: dict[str, Any],
    trace_lines: list[str],
    call_lines: list[str],
    account_lines: list[str],
    split: FrozenSplit,
    definitions: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Write the next corpus state to a staging directory, then swap it into place."""
    import trace_loading

    parent = corpus.resolve().parent
    parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".tool-corpus-", dir=parent))
    try:
        staging.chmod(0o700)
        new_lines = {"traces.jsonl": trace_lines, "calls.jsonl": call_lines, "accounting.jsonl": account_lines}
        lines: dict[str, list[str]] = {}
        for name in APPEND_ONLY:
            lines[name] = (previous.lines[name] if previous is not None else []) + new_lines[name]
            _write(staging / name, "".join(lines[name]).encode())
        receipts = [] if previous is None else list(previous.manifest.imports)
        receipt_name = f"imports/{import_id}.json"
        if previous is not None:
            shutil.copytree(corpus / "imports", staging / "imports")
            for review in previous.manifest.reviews:
                _write(staging / review["file"], (corpus / review["file"]).read_bytes())
        _write(staging / receipt_name, _json_file(receipt))
        _write(staging / "split.json", _json_file(split.model_dump(by_alias=True)))
        receipts.append(
            ImportEntry(
                import_id=import_id,
                cohort_id=cohort.cohort_id,
                cohort_sha256=receipt["cohort_sha256"],
                receipt=receipt_name,
                lines={name: len(lines[name]) for name in APPEND_ONLY},
                prefix_sha256={name: _sha256("".join(lines[name]).encode()) for name in APPEND_ONLY},
            )
        )
        tools = {} if previous is None else dict(previous.manifest.tool_definitions)
        tools.update(definitions)
        state_calls = [CallRecord.model_validate_json(line) for line in lines["calls.jsonl"]]
        state_traces = [TraceRecord.model_validate_json(line) for line in lines["traces.jsonl"]]
        state_accounts = [AccountRecord.model_validate_json(line) for line in lines["accounting.jsonl"]]
        observations = build_observations(state_calls, frozenset(cohort.ignore_result_keys))
        _write(
            staging / "observations.jsonl",
            "".join(json.dumps(item, sort_keys=True, ensure_ascii=False) + "\n" for item in observations).encode(),
        )
        coverage = build_coverage(state_calls, state_traces, state_accounts, observations)
        _write(staging / "coverage.json", _json_file(coverage))
        _write(staging / "coverage.md", coverage_markdown(coverage).encode())
        reviews = [] if previous is None else previous.manifest.reviews
        files = {name: _sha256((staging / name).read_bytes()) for name in _inventory(receipts, reviews)}
        manifest = Manifest(
            schema=MANIFEST_SCHEMA,
            corpus_id=cohort.cohort_id if previous is None else previous.manifest.corpus_id,
            access=cohort.access,
            loader=dict(trace_loading.LOADER),
            trace_schema_version=trace_loading.TRACE_SCHEMA_VERSION,
            extractor_sha256=receipt["extractor_sha256"],
            split=cohort.split,
            ignore_result_keys=cohort.ignore_result_keys,
            imports=receipts,
            tool_definitions=dict(sorted(tools.items())),
            files=dict(sorted(files.items())),
            counts={
                "traces": len(state_traces),
                "calls": len(state_calls),
                "observations": len(observations),
                "accounting": len(state_accounts),
            },
            reviews=reviews,
        )
        _write(staging / "manifest.json", _json_file(manifest.model_dump(mode="json", by_alias=True)))
        _swap(staging, corpus)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return {
        "status": "imported",
        "import_id": import_id,
        **{key: receipt["accounting"][key] for key in ("traces_imported", "selected_calls", "balanced")},
    }


def _swap(staging: Path, corpus: Path) -> None:
    retired = corpus.with_name(corpus.name + ".previous")
    if retired.exists():
        raise CorpusError("a previous swap did not finish. Inspect the .previous directory")
    if not corpus.exists():
        staging.rename(corpus)
        return
    corpus.rename(retired)
    try:
        staging.rename(corpus)
    except OSError:
        retired.rename(corpus)
        raise
    shutil.rmtree(retired)


def build_observations(calls: list[CallRecord], ignore: frozenset[str]) -> list[dict[str, Any]]:
    """Group equivalent calls within each partition. Keep their counts and source references.

    Match the tool, schema, arguments, observed error status and observed state.
    Match result content except for keys in ``ignore``. If results differ for the
    same input and state, keep both observations and link them in ``conflicts_with``.
    """
    groups: dict[str, dict[str, Any]] = {}
    for call in calls:
        results = [
            {"content": _strip_keys(result.content, ignore), "error_status": result.error_status}
            for result in call.results
        ]
        stimulus = {
            "partition": call.partition,
            "tool_name": call.tool_name,
            "schema_digest": call.schema_digest,
            "arguments": call.arguments,
            "observed_state": _strip_keys(
                {key: value for key, value in call.observed_state.items() if key.startswith("arguments.")}, ignore
            ),
        }
        response = {"results": results, "error_status": call.error_status, "observed_state": call.observed_state}
        observation_id = _short([stimulus, response], "obs")
        entry: dict[str, Any] | None = groups.get(observation_id)
        if entry is None:
            entry = groups[observation_id] = dict[str, Any](
                {
                    "schema": OBSERVATION_SCHEMA,
                    "observation_id": observation_id,
                    "stimulus_id": _short(stimulus, "stim"),
                    **stimulus,
                    "results": results,
                    "error_status": call.error_status,
                    "observed_state": call.observed_state,
                    "outcome": call.outcome,
                    "frequency": 0,
                    "record_ids": [],
                    "families": [],
                    "traces": [],
                }
            )
        entry["frequency"] += 1
        entry["record_ids"].append(call.record_id)
        if call.family not in entry["families"]:
            entry["families"].append(call.family)
        if call.trace_digest not in entry["traces"]:
            entry["traces"].append(call.trace_digest)
    by_stimulus: dict[str, list[str]] = defaultdict(list)
    for entry in groups.values():
        by_stimulus[entry["stimulus_id"]].append(entry["observation_id"])
    for entry in groups.values():
        siblings = sorted(item for item in by_stimulus[entry["stimulus_id"]] if item != entry["observation_id"])
        entry["conflicts_with"] = siblings
        # Redaction can make distinct inputs look identical and create an apparent conflict.
        entry["conflict_kind"] = (
            None if not siblings else ("redacted_input" if _lost(entry["arguments"]) else "same_input_different_result")
        )
    return sorted(groups.values(), key=lambda item: item["observation_id"])


def build_coverage(
    calls: list[CallRecord],
    traces: list[TraceRecord],
    accounts: list[AccountRecord],
    observations: list[dict[str, Any]],
) -> dict[str, Any]:
    def table(key: Any) -> dict[str, dict[str, int]]:
        result: dict[str, Counter[str]] = defaultdict(Counter)
        for call in calls:
            for row, column in key(call):
                result[row][column] += 1
        return {row: dict(sorted(counts.items())) for row, counts in sorted(result.items())}

    def cases(call: CallRecord) -> list[str]:
        found = []
        inferred = call.inferred
        if call.parallel_group:
            found.append("parallel")
        if inferred.retry_of:
            found.append("retry")
        if inferred.repeat_of:
            found.append("repeat")
        if inferred.pagination_request == "continuation":
            found.append("pagination_continuation")
        if inferred.pagination_response == "more_available":
            found.append("pagination_more_available")
        found.extend(f"boundary:{flag}" for flag in inferred.boundary)
        if any(not result.replay_exact for result in call.results) or not call.replay_exact_arguments:
            found.append("replay_limited_by_redaction")
        return found

    missing = Counter(field for call in calls for field in call.missing)
    losses = Counter()
    for trace in traces:
        losses.update(trace.losses)
    redactions = Counter()
    for trace in traces:
        redactions.update(trace.redactions)
    conflicts = [item for item in observations if item["conflicts_with"]]
    split_traces = Counter(trace.partition for trace in traces)
    split_groups = {
        partition: len({trace.group for trace in traces if trace.partition == partition}) for partition in PARTITIONS
    }
    return {
        "schema": COVERAGE_SCHEMA,
        "totals": {
            "traces": len(traces),
            "calls": len(calls),
            "observations": len(observations),
            "conflicting_observations": len(conflicts),
            "conflicts_from_redacted_input": sum(1 for item in conflicts if item["conflict_kind"] == "redacted_input"),
            "tools": len({call.tool_name for call in calls}),
        },
        "split": {
            "traces": {partition: split_traces.get(partition, 0) for partition in PARTITIONS},
            "groups": split_groups,
            "calls": {partition: sum(1 for call in calls if call.partition == partition) for partition in PARTITIONS},
        },
        "by_tool_outcome": table(lambda call: [(call.tool_name, call.outcome)]),
        "by_tool_outcome_basis": table(lambda call: [(call.tool_name, call.outcome_basis)]),
        "by_tool_input_shape": table(lambda call: [(call.tool_name, call.input_shape)]),
        "by_family_outcome": table(lambda call: [(call.family, call.outcome)]),
        "by_tool_case": table(lambda call: [(call.tool_name, case) for case in cases(call)]),
        "by_tool_schema_status": table(lambda call: [(call.tool_name, call.schema_status)]),
        "by_tool_failure_class": table(
            lambda call: [(call.tool_name, call.inferred.failure_class)] if call.inferred.failure_class else []
        ),
        "missing_fields": dict(sorted(missing.items())),
        "loader_losses": dict(sorted(losses.items())),
        "redactions": dict(sorted(redactions.items())),
        "accounting": dict(sorted(Counter(f"{item.level}:{item.status}:{item.reason}" for item in accounts).items())),
    }


def coverage_markdown(coverage: dict[str, Any]) -> str:
    lines = ["# Tool corpus coverage", ""]
    totals = coverage["totals"]
    lines.append(
        f"{totals['traces']} traces, {totals['calls']} calls, {totals['tools']} tools, "
        f"{totals['observations']} distinct observations ({totals['conflicting_observations']} conflicting, "
        f"{totals['conflicts_from_redacted_input']} of them on redacted inputs)."
    )
    split = coverage["split"]
    lines += [
        "",
        "| Partition | Traces | Groups | Calls |",
        "|---|---:|---:|---:|",
        *(
            f"| {partition} | {split['traces'][partition]} | {split['groups'][partition]} | {split['calls'][partition]} |"
            for partition in PARTITIONS
        ),
    ]

    def matrix(title: str, data: dict[str, dict[str, int]]) -> None:
        columns = sorted({column for row in data.values() for column in row})
        if not columns:
            return
        lines.extend(["", f"## {title}", "", "| | " + " | ".join(columns) + " |", "|---|" + "---:|" * len(columns)])
        for row, counts in data.items():
            lines.append(f"| {row} | " + " | ".join(str(counts.get(column, 0)) for column in columns) + " |")

    matrix("Outcome by tool", coverage["by_tool_outcome"])
    matrix("Outcome basis by tool", coverage["by_tool_outcome_basis"])
    matrix("Outcome by trace family", coverage["by_family_outcome"])
    matrix("Cases by tool", coverage["by_tool_case"])
    matrix("Schema status by tool", coverage["by_tool_schema_status"])
    shapes = {tool: len(counts) for tool, counts in coverage["by_tool_input_shape"].items()}
    lines += ["", "## Input shapes", "", "| Tool | Distinct shapes |", "|---|---:|"]
    lines += [f"| {tool} | {count} |" for tool, count in shapes.items()]
    for title, key in (
        ("Missing fields", "missing_fields"),
        ("Loader losses", "loader_losses"),
        ("Redactions", "redactions"),
        ("Accounting", "accounting"),
    ):
        lines += ["", f"## {title}", ""]
        lines += [f"- `{name}`: {count}" for name, count in coverage[key].items()] or ["- none"]
    return "\n".join(lines) + "\n"


def validate(corpus: Path) -> dict[str, Any]:
    """Check schemas, digests, append-only prefixes, accounting balance and split isolation."""
    try:
        return _validate_state(corpus, _State(corpus))
    except (OSError, ValueError) as error:
        return {"status": "invalid", "problems": [f"corpus files could not be read: {type(error).__name__}"]}


def _validate_state(corpus: Path, state: _State) -> dict[str, Any]:
    problems: list[str] = []
    traces, calls, accounts = state.traces(), state.calls(), state.accounts()
    manifest = state.manifest
    receipt_files = {f"imports/{entry.import_id}.json" for entry in manifest.imports}
    review_files = {path.relative_to(corpus).as_posix() for path in (corpus / "reviews").glob("*.json")}
    if (
        any(entry.receipt != f"imports/{entry.import_id}.json" for entry in manifest.imports)
        or receipt_files != {path.relative_to(corpus).as_posix() for path in (corpus / "imports").glob("*.json")}
        or any(not isinstance(r.get("file"), str) for r in manifest.reviews)
        or review_files != {r["file"] for r in manifest.reviews}
        or set(manifest.files) != _inventory(manifest.imports, manifest.reviews)
    ):
        return {"status": "invalid", "problems": ["manifest file inventory does not match the corpus"]}
    for name, digest in manifest.files.items():
        path = corpus / name
        if not path.is_file() or _sha256(path.read_bytes()) != digest:
            problems.append(f"{name} does not match its manifest digest")
    start = dict.fromkeys(APPEND_ONLY, 0)
    for entry in manifest.imports:
        if set(entry.lines) != set(APPEND_ONLY) or set(entry.prefix_sha256) != set(APPEND_ONLY):
            return {"status": "invalid", "problems": [f"{entry.import_id} prefix inventory is incomplete"]}
        for name in APPEND_ONLY:
            prefix = "".join(state.lines[name][: entry.lines[name]]).encode()
            if _sha256(prefix) != entry.prefix_sha256[name]:
                problems.append(f"{name} lines from {entry.import_id} changed after import")
        trace_rows = traces[start["traces.jsonl"] : entry.lines["traces.jsonl"]]
        call_rows = calls[start["calls.jsonl"] : entry.lines["calls.jsonl"]]
        account_rows = accounts[start["accounting.jsonl"] : entry.lines["accounting.jsonl"]]
        if any(not start[name] <= entry.lines[name] <= len(state.lines[name]) for name in APPEND_ONLY) or any(
            row.import_id != entry.import_id for rows in (trace_rows, call_rows, account_rows) for row in rows
        ):
            problems.append(f"{entry.import_id} row range does not match the records")
        start = entry.lines
        try:
            receipt = ImportReceipt.model_validate_json((corpus / entry.receipt).read_bytes())
        except (ValueError, OSError):
            problems.append(f"{entry.receipt} is unreadable or malformed")
            continue
        if (receipt.import_id, receipt.cohort.cohort_id, receipt.cohort_sha256) != (
            entry.import_id,
            entry.cohort_id,
            entry.cohort_sha256,
        ):
            problems.append(f"{entry.receipt} does not match its import entry")
        if not receipt.accounting.balanced or receipt.accounting != _import_accounting(
            trace_rows, call_rows, account_rows
        ):
            problems.append(f"{entry.import_id} accounting does not balance or match its records")
    for name in APPEND_ONLY:
        if manifest.imports and len(state.lines[name]) != manifest.imports[-1].lines[name]:
            problems.append(f"{name} has lines no import recorded")
    record_ids = [call.record_id for call in calls]
    if len(set(record_ids)) != len(record_ids):
        problems.append("call record ids repeat")
    digests = [trace.trace_digest for trace in traces]
    if len(set(digests)) != len(digests):
        problems.append("two imports added the same trace")
    by_trace = {trace.trace_digest: trace for trace in traces}
    for call in calls:
        trace = by_trace.get(call.trace_digest)
        if trace is None or (trace.partition, trace.group) != (call.partition, call.group):
            problems.append(f"call {call.record_id} disagrees with its trace's split")
        if call.schema_digest is not None and call.schema_digest not in manifest.tool_definitions:
            problems.append(f"call {call.record_id} cites an unknown tool definition")
    sides: dict[str, set[str]] = defaultdict(set)
    for trace in traces:
        for key in trace.link_keys:
            sides[key].add(trace.partition)
        if any(state.split.assignments.get(key) != trace.partition for key in trace.link_keys):
            problems.append(f"trace {trace.trace_digest} disagrees with the frozen split")
        if any(state.split.groups.get(key) != trace.group for key in trace.link_keys):
            problems.append(f"trace {trace.trace_digest} disagrees with the frozen group")
    if state.split.groups.keys() != sides.keys():
        problems.append("frozen group keys do not match the trace records")
    leaked = sum(1 for partitions in sides.values() if len(partitions) > 1)
    if leaked:
        problems.append(f"{leaked} link keys occur on both sides of the split")
    groups: dict[str, set[str]] = defaultdict(set)
    for trace in traces:
        groups[trace.group].add(trace.partition)
    if any(len(partitions) > 1 for partitions in groups.values()):
        problems.append("a group spans both partitions")
    observations = build_observations(calls, frozenset(manifest.ignore_result_keys))
    stored = (corpus / "observations.jsonl").read_text(encoding="utf-8").splitlines()
    if [json.loads(line) for line in stored] != observations:
        problems.append("observations.jsonl does not match the call records")
    if sum(item["frequency"] for item in observations) != len(calls):
        problems.append("observation frequencies do not sum to the call count")
    if build_coverage(calls, traces, accounts, observations) != json.loads((corpus / "coverage.json").read_bytes()):
        problems.append("coverage.json does not match the call records")
    if (corpus.stat().st_mode & 0o077) != 0:
        problems.append("corpus directory is readable by other users")
    counts = {
        "traces": len(traces),
        "calls": len(calls),
        "accounting": len(accounts),
        "observations": len(observations),
    }
    if counts != manifest.counts:
        problems.append("manifest counts do not match the records")
    return {"status": "valid" if not problems else "invalid", "problems": problems, **counts}


REVIEW_CASES: dict[str, Any] = {
    "parallel": lambda call: call.parallel_group is not None,
    "retry": lambda call: call.inferred.retry_of is not None,
    "repeat": lambda call: call.inferred.repeat_of is not None,
    "unpaired_call": lambda call: call.pairing == "unpaired_call",
    "failure_observed": lambda call: call.outcome == "failure" and call.outcome_basis == "observed",
    "failure_inferred": lambda call: call.outcome == "failure" and call.outcome_basis == "inferred",
    "empty": lambda call: call.outcome in ("empty", "success") and call.inferred.empty_result is True,
    "pagination": lambda call: call.inferred.pagination_request is not None,
    "boundary": lambda call: bool(call.inferred.boundary),
    "undeclared_schema": lambda call: call.schema_status in ("undeclared", "unscoped"),
    "success": lambda call: call.outcome == "success",
}


def sample(corpus: Path, per_case: int, salt: str) -> dict[str, Any]:
    """Build a repeatable, stratified review sheet from call records and accounting rows."""
    state = _State(corpus)
    calls = state.calls()
    picked: dict[str, str] = {}
    for case, predicate in REVIEW_CASES.items():
        matches = sorted(
            (call for call in calls if predicate(call)),
            key=lambda call: hashlib.sha256(f"{salt}\0{call.record_id}".encode()).hexdigest(),
        )
        for call in matches[:per_case]:
            picked.setdefault(call.record_id, case)
    by_id = {call.record_id: call for call in calls}
    accounts = [item for item in state.accounts() if item.status in ("unpaired", "unsupported", "excluded")]
    accounts_by_reason: dict[str, list[AccountRecord]] = defaultdict(list)
    for item in accounts:
        accounts_by_reason[item.reason].append(item)
    return {
        "schema": REVIEW_SCHEMA,
        "corpus_id": state.manifest.corpus_id,
        "manifest_sha256": state.manifest_sha256,
        "salt": salt,
        "items": [
            {
                "case": case,
                "record": by_id[record_id].model_dump(mode="json", by_alias=True),
                "verdict": None,
                "note": None,
            }
            for record_id, case in sorted(picked.items(), key=lambda item: (item[1], item[0]))
        ]
        + [
            {
                "case": f"account:{reason}",
                "record": items[0].model_dump(mode="json", by_alias=True),
                "verdict": None,
                "note": None,
            }
            for reason, items in sorted(accounts_by_reason.items())
        ],
    }


def record_review(corpus: Path, findings: Path) -> dict[str, Any]:
    """Store a completed review sheet with the corpus and summarize it in the manifest."""
    raw = findings.read_bytes()
    review = json.loads(raw)
    if not isinstance(review, dict) or review.get("schema") != REVIEW_SCHEMA:
        raise CorpusError(f"findings do not match {REVIEW_SCHEMA}")
    items = review.get("items")
    if not isinstance(items, list) or not items:
        raise CorpusError("findings hold no items")
    if any(not isinstance(item, dict) or item.get("verdict") not in ("agree", "disagree") for item in items):
        raise CorpusError("every item needs a verdict of agree or disagree")
    if any(item["verdict"] == "disagree" and not item.get("note") for item in items):
        raise CorpusError("every disagreement needs a note")
    state = _State(corpus, verify_review_files=True)
    if review.get("corpus_id") != state.manifest.corpus_id:
        raise CorpusError("review sheet belongs to a different corpus")
    if review.get("manifest_sha256") != state.manifest_sha256:
        raise CorpusError("the corpus manifest changed; sample a new review sheet")
    calls = {call.record_id: call for call in state.calls()}
    accounts = {_canonical(account.model_dump(mode="json", by_alias=True)) for account in state.accounts()}
    seen: set[bytes] = set()
    for item in items:
        record = item.get("record")
        case = item.get("case")
        if not isinstance(record, dict) or not isinstance(case, str):
            raise CorpusError("every review item needs a record and a case")
        content = _canonical(record)
        if case.startswith("account:"):
            matches = content in accounts and case == f"account:{record.get('reason')}"
        else:
            record_id = record.get("record_id")
            call = calls.get(record_id) if isinstance(record_id, str) else None
            matches = (
                call is not None
                and case in REVIEW_CASES
                and REVIEW_CASES[case](call)
                and content == _canonical(call.model_dump(mode="json", by_alias=True))
            )
        if not matches:
            raise CorpusError("review item does not match a corpus record for its case")
        if content in seen:
            raise CorpusError("review sheet repeats a record")
        seen.add(content)
    verdicts = Counter(item["verdict"] for item in items)
    digest = _sha256(raw)
    name = f"reviews/{digest.removeprefix('sha256:')[:20]}.json"
    if any(entry["file"] == name for entry in state.manifest.reviews):
        raise CorpusError("these findings are already recorded")
    _write(corpus / name, raw)
    summary = {
        "file": name,
        "sha256": digest,
        "reviewed_manifest_sha256": review.get("manifest_sha256"),
        "items": len(items),
        "agree": verdicts.get("agree", 0),
        "disagree": verdicts.get("disagree", 0),
        "cases": sorted({item["case"] for item in items}),
    }
    manifest = state.manifest.model_copy(
        update={
            "reviews": [*state.manifest.reviews, summary],
            "files": dict(sorted({**state.manifest.files, name: digest}.items())),
        }
    )
    path = corpus / "manifest.json"
    path.unlink()
    _write(path, _json_file(manifest.model_dump(mode="json", by_alias=True)))
    return {"status": "recorded", **{key: summary[key] for key in ("items", "agree", "disagree")}}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    imported = commands.add_parser("import", help="import a cohort and create the corpus if needed")
    imported.add_argument("--cohort", required=True, type=Path)
    imported.add_argument("--corpus-dir", required=True, type=Path)
    checked = commands.add_parser(
        "validate", help="check schemas, digests, append-only history and partition boundaries"
    )
    checked.add_argument("--corpus-dir", required=True, type=Path)
    sampled = commands.add_parser("sample", help="write a stratified review sheet")
    sampled.add_argument("--corpus-dir", required=True, type=Path)
    sampled.add_argument("--per-case", type=int, default=2)
    sampled.add_argument("--salt", default="review")
    sampled.add_argument("--output", required=True, type=Path)
    reviewed = commands.add_parser("record-review", help="store a completed review sheet with the corpus")
    reviewed.add_argument("--corpus-dir", required=True, type=Path)
    reviewed.add_argument("--findings", required=True, type=Path)
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = _parser().parse_args(None if argv is None else list(argv))
    import trace_loading

    try:
        if args.command == "import":
            result = _import(args.cohort.resolve(), args.corpus_dir.resolve())
        elif args.command == "validate":
            result = validate(args.corpus_dir.resolve())
        elif args.command == "sample":
            sheet = sample(args.corpus_dir.resolve(), args.per_case, args.salt)
            _write(args.output, _json_file(sheet))
            result = {"status": "written", "items": len(sheet["items"])}
        else:
            result = record_review(args.corpus_dir.resolve(), args.findings)
    except (CorpusError, trace_loading.TraceLoadError) as error:
        print(json.dumps({"status": "error", "message": str(error)}))
        return 2
    except (OSError, ValueError) as error:
        print(json.dumps({"status": "error", "message": f"{args.command} failed: {type(error).__name__}"}))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0 if result.get("status") != "invalid" else 1


if __name__ == "__main__":
    raise SystemExit(main())

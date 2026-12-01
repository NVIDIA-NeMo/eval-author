# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Group failing traces into recurring failure families and record reproduction evidence.

Signals come only from source-recorded tool error flags, call order and comparable
successful traces on the same task. A family is a hypothesis about recurring behavior;
only fresh-trial evidence recorded by ``record_reproduction`` can mark it reproduced.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import re
import sys
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

_SHARED = Path(__file__).resolve().parents[2] / "eval-author" / "scripts"
if str(_SHARED) not in sys.path:
    sys.path.insert(0, str(_SHARED))
from eval_author_shared.retry_audit import audit_retries  # noqa: E402
from eval_author_shared.trace_view import (  # noqa: E402
    error_status,
    iter_turns,
    spans_by_id,
    tool_results,
    tool_spans,
    turn_text,
)

if TYPE_CHECKING:
    from trace_ingest import Span, ToolResult, Trace

OUTCOMES_SCHEMA = "nemo.eval_author.trace_outcomes.v1"
INVENTORY_SCHEMA = "nemo.eval_author.failure_families.v1"
REPRODUCTION_SCHEMA = "nemo.eval_author.failure_reproduction.v1"
OUTCOMES = ("success", "failure", "unknown")
EVALUATIONS = ("valid", "invalid", "unknown")
CAUSES = ("agent_error", "tool_service_failure", "invalid_evaluation", "unknown")
STATUSES = ("reproduced", "not_reproduced", "missing_evidence")
SIGNATURE_KINDS = ("unrecovered_error", "repeat_after_error", "omitted_tool", "unexpected_tool", "fewer_calls")
LIMITATIONS = (
    "Signals use recorded tool error flags, call order and comparable successes; result text is never an error flag.",
    "Environment state the trace does not record cannot separate families that differ only in that state.",
    "A family is a recurring-behavior hypothesis. Clustering and replay do not establish a reproduced agent failure.",
)

_SERVICE = re.compile(
    r"\b5\d\d\b|\b429\b|timed? ?out|timeout|unavailable|connection (?:refused|reset)|rate limit", re.IGNORECASE
)
_QUOTED = re.compile(r"\"[^\"]*\"|'[^']*'")
_HEX = re.compile(r"\b0x[0-9a-f]+\b|\b[0-9a-f]{12,}\b", re.IGNORECASE)
_NUMBER = re.compile(r"(?P<status>(?:^|\b(?:http(?:/\d+(?:\.\d+)?)?|status(?:[ _-]code)?)\s*[:=]?\s*)[45]\d\d\b)|\d+")
_SPACE = re.compile(r"\s+")
_ERROR_CLASS_CHARS = 80


class FamilyError(ValueError):
    """An input or record violates the failure-family contract."""


@dataclass(frozen=True)
class TraceLabel:
    outcome: str
    evaluation: str = "valid"
    task: str | None = None


def load_labels(document: Mapping[str, Any]) -> dict[str, TraceLabel]:
    """Validate an outcome-label document keyed by trace id."""
    if document.get("schema") != OUTCOMES_SCHEMA:
        raise FamilyError(f"outcome labels must declare schema {OUTCOMES_SCHEMA}")
    traces = document.get("traces")
    if not isinstance(traces, dict) or not traces:
        raise FamilyError("outcome labels need a non-empty traces object")
    labels: dict[str, TraceLabel] = {}
    for trace_id, value in traces.items():
        if not isinstance(value, dict) or set(value) - {"outcome", "evaluation", "task"}:
            raise FamilyError("label must hold only outcome, evaluation and task")
        label = TraceLabel(value.get("outcome"), value.get("evaluation", "valid"), value.get("task"))
        if label.outcome not in OUTCOMES or label.evaluation not in EVALUATIONS:
            raise FamilyError("label has an unsupported outcome or evaluation")
        if label.task is not None and not (isinstance(label.task, str) and label.task):
            raise FamilyError("label task must be a non-empty string")
        labels[trace_id] = label
    return labels


def error_class(text: str) -> str:
    """A wording-stable template of an error's first line; HTTP-like 4xx/5xx codes survive."""
    line = next((part for part in text.splitlines() if part.strip()), "")
    line = _HEX.sub("#", _QUOTED.sub("#", line.lower()))
    line = _NUMBER.sub(lambda match: match["status"] or "#", line.strip())
    return _SPACE.sub(" ", line).strip()[:_ERROR_CLASS_CHARS] or "unrecorded"


def _result_text(result: ToolResult) -> str:
    from trace_ingest import UNSET

    content = result.content
    if content is UNSET or content is None:
        return ""
    if isinstance(content, str):
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError:
            return content
        content = parsed
    if isinstance(content, dict):
        content = content.get("error", content)
        if isinstance(content, dict):
            content = content.get("message", content.get("text"))
    if isinstance(content, list):
        return "\n".join(
            text for part in content if isinstance(part, dict) and isinstance(text := part.get("text"), str)
        )
    return content if isinstance(content, str) else ""


def _is_service(error: str) -> bool:
    return bool(_SERVICE.search(error))


@dataclass(frozen=True)
class ToolBaseline:
    """Tools used by every (``every``) and any (``any``) comparable success, and the fewest calls to each in ``every``."""

    every: list[str]
    any: list[str]
    min_calls: dict[str, int]


@dataclass
class TraceSignals:
    trace_id: str
    task: str
    tools: list[str]
    tool_calls: int
    call_counts: dict[str, int]
    key: list[str]
    context: list[str]
    unrecorded_results: int
    service_signals: list[str] = field(default_factory=list)


def _task_key(trace: Trace, label: TraceLabel) -> str:
    from trace_ingest import TurnRole

    if label.task is not None:
        return label.task
    for _, turn in iter_turns(trace):
        if turn.role is TurnRole.USER and (text := turn_text(turn)):
            return "instruction:" + hashlib.sha256(text.strip().encode()).hexdigest()[:16]
    return "instruction:unrecorded"


def _ordered_tool_spans(trace: Trace) -> list[Span]:
    owned = {span.id: span for _, span in tool_spans(trace)}
    ordered = [
        owned.pop(span_id) for _, turn in iter_turns(trace) for span_id in turn.tool_call_span_ids if span_id in owned
    ]
    return ordered + list(owned.values())


def trace_signals(trace: Trace, label: TraceLabel, baseline: ToolBaseline | None = None) -> TraceSignals:
    """Derive behavioral signals for one trace against the tools its comparable successes used."""
    calls = _ordered_tool_spans(trace)
    tools = sorted({span.tool_name for span in calls if span.tool_name})
    counts = dict(Counter(span.tool_name for span in calls if span.tool_name))
    last_error: dict[str, str | None] = {}
    service_errors: set[str] = set()
    recovered: set[str] = set()
    unrecorded = 0
    last_success: dict[str, int] = {}
    positions = {span.id: index for index, span in enumerate(calls)}
    for span in calls:
        tool = span.tool_name or "unnamed"
        results = tool_results(span)
        statuses = [error_status(result) for result in results]
        unrecorded += sum(status in ("unrecorded", "invalid", "conflicting") for status in statuses)
        if "error" in statuses:
            error = error_class(_result_text(results[statuses.index("error")]))
            last_error[tool] = error
            if _is_service(error):
                service_errors.add(span.id)
        elif statuses and all(status == "not_error" for status in statuses):
            if last_error.get(tool) is not None:
                recovered.add(f"recovered_error:{tool}:{last_error[tool]}")
            last_success[tool] = positions[span.id]
            last_error[tool] = None
    key: set[str] = set()
    service: list[str] = []
    for tool, error in last_error.items():
        if error is not None:
            signal = f"unrecovered_error:{tool}:{error}"
            key.add(signal)
            if _is_service(error):
                service.append(signal)
    spans = spans_by_id(trace)
    retry_spans: dict[str, set[str]] = {}
    for finding in audit_retries(trace, safe_trace_sha256="unscrubbed")["findings"]:
        if finding["code"] == "repeat_after_error":
            span_ids = finding["span_ids"]
            tool = spans[span_ids[0]].tool_name or "unnamed"
            if tool in last_success and positions[span_ids[-1]] < last_success[tool]:
                continue
            signal = f"repeat_after_error:{tool}"
            retry_spans.setdefault(signal, set()).update(span_ids)
    key.update(retry_spans)
    service.extend(signal for signal, ids in retry_spans.items() if ids <= service_errors)
    if baseline is not None:
        key.update(f"omitted_tool:{tool}" for tool in set(baseline.every) - set(tools))
        key.update(f"unexpected_tool:{tool}" for tool in set(tools) - set(baseline.any))
        key.update(
            f"fewer_calls:{tool}" for tool, fewest in baseline.min_calls.items() if 0 < counts.get(tool, 0) < fewest
        )
    return TraceSignals(
        trace_id=trace.id,
        task=_task_key(trace, label),
        tools=tools,
        tool_calls=len(calls),
        call_counts=counts,
        key=sorted(key),
        context=sorted(recovered),
        unrecorded_results=unrecorded,
        service_signals=sorted(service),
    )


def _cause(signals: TraceSignals, label: TraceLabel) -> tuple[str, list[str]]:
    if label.evaluation == "invalid":
        return "invalid_evaluation", []
    if not signals.key:
        return "unknown", ["agent_error", "tool_service_failure", "invalid_evaluation"]
    service = set(signals.service_signals)
    if service == set(signals.key):
        # The agent may still have mishandled the outage, so it stays a competing explanation.
        return "tool_service_failure", ["agent_error"]
    if service:
        return "unknown", ["agent_error", "tool_service_failure"]
    return "agent_error", ["invalid_evaluation"] if label.evaluation == "unknown" else []


def _confidence(cause: str, members: list[TraceSignals]) -> str:
    if cause == "unknown" or len(members) == 1:
        return "low"
    if len(members) >= 3 and not any(member.unrecorded_results for member in members):
        return "high"
    return "medium"


def _family_id(cause: str, signature: tuple[str, ...], task: str | None) -> str:
    identity = [cause, signature] if task is None else [cause, signature, task]
    digest = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:10]
    return f"ff-{digest}"


def cluster(traces: Iterable[Trace], labels: Mapping[str, TraceLabel]) -> dict[str, Any]:
    """Return the failure-family inventory for a labelled trace cohort."""
    traces = list(traces)
    ids = [trace.id for trace in traces]
    if len(set(ids)) != len(ids):
        raise FamilyError("trace ids must be unique within the cohort")
    missing = sorted(set(ids) - set(labels))
    extra = sorted(set(labels) - set(ids))
    if missing or extra:
        raise FamilyError(f"labels must cover the cohort exactly; missing {len(missing)}, unknown {len(extra)}")
    base = {trace.id: trace_signals(trace, labels[trace.id]) for trace in traces}
    successes: dict[str, list[TraceSignals]] = {}
    for trace_id, signals in base.items():
        label = labels[trace_id]
        if label.outcome == "success" and label.evaluation == "valid":
            successes.setdefault(signals.task, []).append(signals)
    baselines = {
        task: ToolBaseline(
            every=sorted(set.intersection(*(set(member.tools) for member in members))),
            any=sorted(set.union(*(set(member.tools) for member in members))),
            # One success is too little evidence that fewer calls cannot also succeed.
            min_calls={
                tool: min(member.call_counts[tool] for member in members)
                for tool in set.intersection(*(set(member.tools) for member in members))
            }
            if len(members) >= 2
            else {},
        )
        for task, members in successes.items()
    }
    grouped: dict[tuple[str, tuple[str, ...], str | None], list[tuple[TraceSignals, list[str]]]] = {}
    for trace in traces:
        label = labels[trace.id]
        if label.outcome != "failure" and label.evaluation != "invalid":
            continue
        signals = trace_signals(trace, label, baselines.get(base[trace.id].task))
        cause, competing = _cause(signals, label)
        task_scope = None if signals.key else signals.task
        grouped.setdefault((cause, tuple(signals.key), task_scope), []).append((signals, competing))
    families: list[dict[str, Any]] = []
    for (cause, signature, task_scope), entries in grouped.items():
        members = [signals for signals, _ in entries]
        tasks = sorted({member.task for member in members})
        representative = min(members, key=lambda m: (len(m.context), m.tool_calls, m.trace_id))
        families.append(
            {
                "family_id": _family_id(cause, signature, task_scope),
                "cause": cause,
                "competing_causes": sorted({cause for _, competing in entries for cause in competing}),
                "signature": list(signature),
                "frequency": len(members),
                "confidence": _confidence(cause, members),
                "trace_ids": sorted(member.trace_id for member in members),
                "tasks": tasks,
                "tool_baselines": {task: asdict(baselines[task]) for task in tasks if task in baselines},
                "comparable_success_trace_ids": sorted(
                    success.trace_id for task in tasks for success in successes.get(task, [])
                ),
                "context_signals": dict(sorted(Counter(s for m in members for s in m.context).items())),
                "unrecorded_tool_results": sum(member.unrecorded_results for member in members),
                "representative": {
                    "trace_id": representative.trace_id,
                    "reason": "fewest incidental error signals, then fewest tool calls",
                },
            }
        )
    families.sort(key=lambda family: (-family["frequency"], family["family_id"]))
    counts = Counter(label.outcome for label in labels.values())
    return {
        "schema": INVENTORY_SCHEMA,
        "cohort": {
            "traces": len(traces),
            "outcomes": {outcome: counts.get(outcome, 0) for outcome in OUTCOMES},
            "invalid_evaluations": sum(label.evaluation == "invalid" for label in labels.values()),
            "clustered": sum(family["frequency"] for family in families),
        },
        "families": families,
        "limitations": list(LIMITATIONS),
    }


def family(inventory: Mapping[str, Any], family_id: str) -> dict[str, Any]:
    if inventory.get("schema") != INVENTORY_SCHEMA:
        raise FamilyError(f"inventory must declare schema {INVENTORY_SCHEMA}")
    for candidate in inventory["families"]:
        if candidate["family_id"] == family_id:
            return candidate
    raise FamilyError("family_id is not in the inventory")


def matches_family(trace: Trace, record: Mapping[str, Any], task: str) -> bool:
    """True when a trial trace shows every signal of the family signature, whatever its wording."""
    baseline = record["tool_baselines"].get(task)
    signals = trace_signals(trace, TraceLabel("failure", task=task), ToolBaseline(**baseline) if baseline else None)
    return bool(record["signature"]) and set(record["signature"]) <= set(signals.key)


def wilson_interval(successes: int, trials: int, z: float = 1.96) -> list[float] | None:
    if trials == 0:
        return None
    rate = successes / trials
    denominator = 1 + z * z / trials
    centre = (rate + z * z / (2 * trials)) / denominator
    margin = z * math.sqrt(rate * (1 - rate) / trials + z * z / (4 * trials * trials)) / denominator
    return [round(max(0.0, centre - margin), 4), round(min(1.0, centre + margin), 4)]


def _validate_reward(value: object) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or (isinstance(value, float) and not math.isfinite(value))
    ):
        raise FamilyError("reward must be a finite number")


@dataclass(frozen=True)
class TrialResult:
    trace_id: str
    reward: float
    reason: str | None
    task: str | None = None

    def __post_init__(self) -> None:
        _validate_reward(self.reward)


@dataclass(frozen=True)
class ControlResult:
    name: str
    expected: str
    reward: float
    reason: str | None

    def __post_init__(self) -> None:
        _validate_reward(self.reward)


def _trial_task_match(trace: Trace, result: TrialResult, task: str) -> str:
    from trace_ingest import RunInfo

    metadata = [trace.attributes, *(root.run.extra for root in trace.root_spans if isinstance(root.run, RunInfo))]
    explicit = [m[key] for m in metadata for key in ("task", "task_id") if m.get(key) is not None]
    if result.task is not None:
        explicit.append(result.task)
    if any(not isinstance(label, str) or not label.strip() for label in explicit):
        raise FamilyError("trial task must be a nonblank string")
    if any(label != task for label in explicit):
        raise FamilyError("trial task contradicts the reproduction task")
    if re.fullmatch(r"instruction:[0-9a-f]{16}", task):
        observed = _task_key(trace, TraceLabel("unknown"))
        if observed != "instruction:unrecorded":
            if observed != task:
                raise FamilyError("trial instruction contradicts the reproduction task")
            return "instruction_matched"
    return "label_matched" if explicit else "unverified"


def _trial_summary(
    trials: list[tuple[TrialResult, Trace]], record: Mapping[str, Any], task: str, intended_reason: str
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    # A family without a behavioral signature can only be counted by its verifier reason.
    by_signature = bool(record["signature"])
    for result, trace in trials:
        if result.trace_id != trace.id:
            raise FamilyError("trial result trace_id does not match its trace")
        task_match = _trial_task_match(trace, result, task)
        matched = matches_family(trace, record, task) if by_signature else None
        failed = result.reward < 1
        rows.append(
            {
                "trace_id": result.trace_id,
                "reward": result.reward,
                "reason": result.reason,
                **({"task_match": task_match} if not by_signature else {}),
                "signature_matched": matched,
                "recurred": matched is not False and failed and result.reason == intended_reason,
            }
        )
    recurred = sum(row["recurred"] for row in rows)
    return {
        "matching": "signature_and_verifier_reason" if by_signature else "verifier_reason_only",
        "trials": len(rows),
        "recurred": recurred,
        "failed_other_reason": sum(row["reward"] < 1 and not row["recurred"] for row in rows),
        "passed": sum(row["reward"] >= 1 for row in rows),
        "recurrence_rate": round(recurred / len(rows), 4) if rows else None,
        "recurrence_95ci": wilson_interval(recurred, len(rows)),
        "results": rows,
    }


def _check_controls(controls: list[ControlResult], intended_reason: str) -> list[dict[str, Any]]:
    failing = [control for control in controls if control.name == "known_failing"]
    passing = [control for control in controls if control.name in ("corrected", "valid_alternative")]
    if not failing or any(control.expected != "reject" for control in failing):
        raise FamilyError("controls need a known_failing control that expects reject")
    if not passing or any(control.expected != "pass" for control in passing):
        raise FamilyError("controls need a corrected or valid_alternative control that expects pass")
    checked = []
    for control in controls:
        if control.expected not in ("reject", "pass"):
            raise FamilyError("control expected must be reject or pass")
        if control.expected == "reject":
            ok = control.reward < 1 and control.reason == intended_reason
        else:
            ok = control.reward >= 1
        checked.append({**asdict(control), "as_intended": ok})
    return checked


def record_reproduction(
    inventory: Mapping[str, Any],
    family_id: str,
    *,
    task: str,
    task_version: str,
    intended_reason: str,
    controls: list[ControlResult],
    fresh: list[tuple[TrialResult, Trace]],
    replay: list[tuple[TrialResult, Trace]],
    missing_state: list[str],
    reconstructed_state: list[str],
    commands: list[str],
    minimization: Mapping[str, Any] | None = None,
    infrastructure_errors: Sequence[str] = (),
) -> dict[str, Any]:
    """Bind a reproduction attempt to its family; replay never counts toward recurrence."""
    if not isinstance(intended_reason, str) or not intended_reason.strip():
        raise FamilyError("intended_reason must be a nonblank string")
    if not isinstance(infrastructure_errors, (list, tuple)) or not all(
        isinstance(value, str) and value.strip() for value in infrastructure_errors
    ):
        raise FamilyError("infrastructure_errors must list nonblank attempt IDs")
    ungraded = set(infrastructure_errors)
    if len(ungraded) != len(infrastructure_errors) or any(
        result.trace_id in ungraded for result, _ in (*fresh, *replay)
    ):
        raise FamilyError("infrastructure_errors must name distinct ungraded attempts")
    record = family(inventory, family_id)
    if task not in record["tasks"]:
        raise FamilyError("task is not one of the family's tasks")
    checked = _check_controls(controls, intended_reason) if controls else []
    controls_ok = bool(checked) and all(control["as_intended"] for control in checked)
    recorded_ids = set(record["trace_ids"]) | {result.trace_id for result, _ in replay}
    for result, _ in fresh:
        if result.trace_id in recorded_ids:
            raise FamilyError("fresh trial trace_id reuses a source or replay trace ID")
    fresh_summary = _trial_summary(fresh, record, task, intended_reason)
    replay_summary = _trial_summary(replay, record, task, intended_reason)
    reasons = []
    if record["cause"] != "agent_error":
        reasons.append(f"family cause is {record['cause']}, not an agent error")
    if missing_state:
        reasons.append("required state is missing from the evidence")
    if not checked:
        reasons.append("no verifier controls were run")
    elif not controls_ok:
        reasons.append("verifier controls did not behave as intended")
    if not fresh:
        reasons.append("no fresh-agent trials were graded" if ungraded else "no fresh-agent trials were run")
    elif fresh_summary["recurred"] == 0:
        reasons.append("the failure did not recur in fresh-agent trials")
    if not record["signature"]:
        reasons.append("the family has no behavioral signature, so recurrence counts the verifier reason only")
    if missing_state or not fresh or not checked:
        status = "missing_evidence"
    else:
        status = "not_reproduced" if reasons else "reproduced"
    return {
        "schema": REPRODUCTION_SCHEMA,
        "family_id": family_id,
        "cause": record["cause"],
        "signature": record["signature"],
        "status": status,
        "reasons": reasons,
        "task": {"id": task, "version": task_version, "intended_failure_reason": intended_reason},
        "state": {"reconstructed": reconstructed_state, "missing": missing_state},
        "controls": checked,
        "fresh_agent": fresh_summary,
        "recorded_replay": replay_summary,
        "infrastructure_error_id_sha256": [
            hashlib.sha256(value.encode()).hexdigest() for value in infrastructure_errors
        ],
        "minimization": dict(minimization) if minimization else None,
        "commands": commands,
    }


def render_markdown(inventory: Mapping[str, Any], reproductions: Iterable[Mapping[str, Any]] = ()) -> str:
    """Render the inventory with every family visible, reproduced or not."""
    by_family = {record["family_id"]: record for record in reproductions}
    cohort = inventory["cohort"]
    lines = [
        "# Failure families",
        "",
        f"Cohort: {cohort['traces']} traces; {cohort['outcomes']['failure']} failures, "
        f"{cohort['outcomes']['success']} successes, {cohort['outcomes']['unknown']} unknown; "
        f"{cohort['invalid_evaluations']} invalid evaluations. {cohort['clustered']} traces clustered.",
        "",
        "| Family | Cause | Signature | Traces | Confidence | Reproduction | Fresh recurrence | Replay |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for record in inventory["families"]:
        reproduction = by_family.get(record["family_id"])
        signature = "<br>".join(f"`{signal}`" for signal in record["signature"]) or "none"
        if reproduction is None:
            status, fresh, replay = "not attempted", "—", "—"
        else:
            status = reproduction["status"]
            f, r = reproduction["fresh_agent"], reproduction["recorded_replay"]
            fresh = (
                f"{f['recurred']}/{f['trials']} (95% CI {f['recurrence_95ci'][0]:.2f}–{f['recurrence_95ci'][1]:.2f})"
                if f["trials"]
                else "none graded"
            )
            replay = f"{r['recurred']}/{r['trials']}" if r["trials"] else "none graded"
        lines.append(
            f"| `{record['family_id']}` | {record['cause']} | {signature} | {record['frequency']} | "
            f"{record['confidence']} | {status} | {fresh} | {replay} |"
        )
    for reproduction in by_family.values():
        if "infrastructure_error_id_sha256" not in reproduction:
            lines.append(f"\n`{reproduction['family_id']}`: infrastructure errors not recorded.")
            continue
        count = len(reproduction["infrastructure_error_id_sha256"])
        if count:
            label = "error" if count == 1 else "errors"
            lines.append(f"\n`{reproduction['family_id']}`: {count} infrastructure {label}, excluded from recurrence.")
    unresolved = [r for r in by_family.values() if r["status"] != "reproduced"]
    if unresolved:
        lines += ["", "## Not reproduced", ""]
        lines += [f"- `{r['family_id']}` ({r['status']}): {'; '.join(r['reasons'])}." for r in unresolved]
    lines += ["", "## Limits", ""] + [f"- {limit}" for limit in inventory["limitations"]]
    return "\n".join(lines) + "\n"


def _read_json(path: Path) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise FamilyError("cannot read JSON input") from error
    if not isinstance(document, dict):
        raise FamilyError("expected a JSON object")
    return document


def _load(source: Path, source_kind: str) -> list[Trace]:
    # Compass diagnostics can contain excerpts of unreviewed trace content.
    try:
        with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            import trace_loading

            return trace_loading.load_traces(source, source_kind, max_traces=trace_loading.DEFAULT_MAX_TRACES)
    except Exception:
        raise FamilyError("trace loading failed") from None


def _required_field(row: Mapping[str, Any], field: str) -> Any:
    if not isinstance(row, dict) or field not in row:
        raise FamilyError(f"missing required field: {field}")
    return row[field]


def _trials(section: Mapping[str, Any] | None, base: Path) -> list[tuple[TrialResult, Trace]]:
    if not section:
        return []
    traces = {
        trace.id: trace
        for trace in _load(base / _required_field(section, "traces"), section.get("source_kind", "atif"))
    }
    results = [
        TrialResult(
            _required_field(row, "trace_id"), _required_field(row, "reward"), row.get("reason"), row.get("task")
        )
        for row in _required_field(section, "results")
    ]
    named = [result.trace_id for result in results]
    if len(set(named)) != len(named) or set(named) != set(traces):
        raise FamilyError("trial results and traces must match one-to-one by trace_id")
    return [(result, traces[result.trace_id]) for result in results]


def _reproduction_from_manifest(inventory: Mapping[str, Any], manifest_path: Path) -> dict[str, Any]:
    manifest = _read_json(manifest_path)
    base = manifest_path.parent
    controls = [
        ControlResult(
            _required_field(c, "name"), _required_field(c, "expected"), _required_field(c, "reward"), c.get("reason")
        )
        for c in _required_field(manifest, "controls")
    ]
    return record_reproduction(
        inventory,
        _required_field(manifest, "family_id"),
        task=_required_field(manifest, "task"),
        task_version=_required_field(manifest, "task_version"),
        intended_reason=_required_field(manifest, "intended_reason"),
        controls=controls,
        fresh=_trials(manifest.get("fresh"), base),
        replay=_trials(manifest.get("replay"), base),
        missing_state=list(manifest.get("missing_state", [])),
        reconstructed_state=list(manifest.get("reconstructed_state", [])),
        commands=list(manifest.get("commands", [])),
        minimization=manifest.get("minimization"),
        infrastructure_errors=manifest.get("infrastructure_errors", []),
    )


def _write(path: Path, text: str) -> None:
    from trace_loading import write_private

    path.parent.mkdir(parents=True, exist_ok=True)
    write_private(path, text.encode("utf-8"))


def _dump(value: Any) -> str:
    return json.dumps(value, indent=2, sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    clustering = commands.add_parser("cluster", help="Group failing traces of a labelled cohort into families")
    clustering.add_argument("--traces", type=Path, required=True)
    clustering.add_argument("--source-kind", default="trace", choices=("atif", "mlflow", "trace"))
    clustering.add_argument("--labels", type=Path, required=True)
    clustering.add_argument("--out", type=Path, required=True, help="New inventory JSON path")
    reproduction = commands.add_parser("record-reproduction", help="Bind one family's reproduction evidence")
    reproduction.add_argument("--inventory", type=Path, required=True)
    reproduction.add_argument("--manifest", type=Path, required=True)
    reproduction.add_argument("--out", type=Path, required=True)
    report = commands.add_parser("report", help="Render the inventory and reproduction records as Markdown")
    report.add_argument("--inventory", type=Path, required=True)
    report.add_argument("--reproduction", type=Path, action="append", default=[])
    report.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "cluster":
            inventory = cluster(_load(args.traces, args.source_kind), load_labels(_read_json(args.labels)))
            _write(args.out, _dump(inventory))
            summary = {"families": len(inventory["families"]), **inventory["cohort"]}
        elif args.command == "record-reproduction":
            record = _reproduction_from_manifest(_read_json(args.inventory), args.manifest)
            _write(args.out, _dump(record))
            summary = {"family_id": record["family_id"], "status": record["status"]}
        else:
            records = [_read_json(path) for path in args.reproduction]
            _write(args.out, render_markdown(_read_json(args.inventory), records))
            summary = {"report": str(args.out), "reproductions": len(records)}
    except FamilyError as error:
        print(json.dumps({"ok": False, "error": str(error)}))
        return 1
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OSError):
        print(json.dumps({"ok": False, "error": "invalid input or output"}))
        return 1
    print(json.dumps({"ok": True, "command": args.command, **summary}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

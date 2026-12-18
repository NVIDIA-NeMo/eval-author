# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Tests for the standalone trace-environment boundary helper."""

import hashlib
import importlib
import json
import os
import shutil
import stat
import subprocess
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Any

import pytest
import trace_ingest
from harbor.models.task.task import Task

_PLUGIN = Path(__file__).resolve().parents[1]
_SCRIPT = _PLUGIN / "skills" / "eval-author-trace-environment" / "scripts" / "trace_environment.py"
_CANDIDATE_SCHEMA = "nemo.eval_author.trace_environment_candidate.v3"
_TOOL_ACCESS_DECISIONS_SCHEMA = "nemo.eval_author.trace_environment_tool_access_decisions.v1"
_SPEC = spec_from_file_location("trace_environment_for_tests", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
_TRACE_ENVIRONMENT = module_from_spec(_SPEC)
_SPEC.loader.exec_module(_TRACE_ENVIRONMENT)
# Importable once the helper has put its scripts directory on sys.path.
_QUALIFICATION_RUNTIME = importlib.import_module("qualification_runtime")
_REVIEW = {"reviewer_kind": "agent", "note": "Reviewed this synthetic fixture against its public requirements."}


def _run(*args: str) -> tuple[int, dict[str, Any]]:
    result = subprocess.run([sys.executable, str(_SCRIPT), *args], capture_output=True, text=True, check=False)
    assert result.stdout, result.stderr
    return result.returncode, json.loads(result.stdout)


def _atif(*, image_only: bool = False) -> dict[str, Any]:
    """A Harbor-valid ATIF source document; prepare loads it through Compass."""
    steps: list[dict[str, Any]] = []
    if image_only:
        steps.append(
            {
                "step_id": 1,
                "source": "user",
                "message": [{"type": "image", "source": {"media_type": "image/png", "path": "screen.png"}}],
            }
        )
    else:
        steps.append(
            {
                "step_id": 1,
                "source": "user",
                "message": "Repair the fixture for jane@example.com from /home/jane/project.",
            }
        )
    steps.append(
        {
            "step_id": 2,
            "source": "agent",
            "message": "Calling 10.2.3.4 for the fixture.",
            "tool_calls": [
                {
                    "tool_call_id": "call-1",
                    "function_name": "fixture.read",
                    "arguments": {"phone": "+1 (303) 555-0119"},
                }
            ],
            "observation": {"results": [{"source_call_id": "call-1", "content": "Result for 123-45-6789"}]},
        }
    )
    if image_only:
        steps.append({"step_id": 3, "source": "user", "message": "Repair the fixture shown in the screenshot."})
    return {
        "schema_version": "ATIF-v1.7",
        "session_id": "session-1",
        "trajectory_id": "trace-1",
        "agent": {"name": "coding-agent", "version": "1.0"},
        "steps": steps,
    }


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _workspace(tmp_path: Path, *, image_only: bool = False) -> tuple[Path, Path]:
    root = tmp_path / ".eval-author" / ".working" / "trace-environments"
    code, result = _run("init", "--root", str(root), "--task-id", "repair-fixture")
    assert code == 0, result
    task_dir = Path(result["task_dir"])
    source = tmp_path / "source.atif.json"
    _write_json(source, _atif(image_only=image_only))
    code, result = _prepare(task_dir, source)
    assert code == 0, result
    return task_dir, source


def _prepare(task_dir: Path, source: Path, kind: str = "atif") -> tuple[int, dict[str, Any]]:
    return _run("prepare", "--task-dir", str(task_dir), "--source", str(source), "--source-kind", kind)


def _safe_trace(task_dir: Path) -> dict[str, Any]:
    return json.loads((task_dir / "safe/trace.json").read_text(encoding="utf-8"))


def _turns(trace: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Every turn of a dumped Compass Trace, keyed by turn id."""
    turns: dict[str, dict[str, Any]] = {}
    pending = list(trace["root_spans"])
    while pending:
        span = pending.pop()
        pending.extend(span.get("children", []))
        for turn in span.get("turns") or []:
            turns[turn["id"]] = turn
    return turns


def _spans(trace: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Every span of a dumped Compass Trace, keyed by span id."""
    spans: dict[str, dict[str, Any]] = {}
    pending = list(trace["root_spans"])
    while pending:
        span = pending.pop()
        pending.extend(span.get("children", []))
        spans[span["id"]] = span
    return spans


def _fixture_atif() -> dict[str, Any]:
    return {
        "schema_version": "ATIF-v1.7",
        "session_id": "session-fixture",
        "trajectory_id": "trace-fixture",
        "agent": {
            "name": "coding-agent",
            "version": "1.0",
            "tool_definitions": [
                {
                    "name": "account.lookup",
                    "description": "Look up a synthetic account.",
                    "inputSchema": {
                        "type": "object",
                        "properties": {"account_id": {"type": "string"}},
                        "required": ["account_id"],
                    },
                    "annotations": {"readOnlyHint": True},
                },
                {
                    "name": "account.update",
                    "inputSchema": {"type": "object"},
                    "annotations": {"readOnlyHint": False},
                },
                {
                    "name": "account.inspect",
                    "inputSchema": {"type": "object"},
                },
            ],
        },
        "steps": [
            {"step_id": 1, "source": "user", "message": "Inspect the synthetic account."},
            {
                "step_id": 2,
                "source": "agent",
                "message": "",
                "tool_calls": [
                    {
                        "tool_call_id": "lookup-1",
                        "function_name": "account.lookup",
                        "arguments": {"account_id": "synthetic-001"},
                    },
                    {
                        "tool_call_id": "update-1",
                        "function_name": "account.update",
                        "arguments": {"account_id": "synthetic-001", "status": "active"},
                    },
                    {
                        "tool_call_id": "inspect-1",
                        "function_name": "account.inspect",
                        "arguments": {"account_id": "synthetic-001"},
                    },
                ],
                "observation": {
                    "results": [
                        {"source_call_id": "lookup-1", "content": '{"status":"active"}'},
                        {"source_call_id": "update-1", "content": "updated"},
                        {"source_call_id": "inspect-1", "content": "active"},
                    ]
                },
            },
        ],
    }


def _fixture_workspace(tmp_path: Path, *, trace: dict[str, Any] | None = None) -> Path:
    root = tmp_path / ".eval-author" / ".working" / "trace-environments"
    code, result = _run("init", "--root", str(root), "--task-id", "fixture-tools")
    assert code == 0, result
    task_dir = Path(result["task_dir"])
    source = tmp_path / "fixture.atif.json"
    _write_json(source, trace if trace is not None else _fixture_atif())
    code, result = _prepare(task_dir, source)
    assert code == 0, result
    return task_dir


def _plan_tool_calls(task_dir: Path) -> None:
    code, result = _run("inventory-tool-calls", "--task-dir", str(task_dir))
    assert code == 0, result
    code, result = _run("plan-tool-call-access", "--task-dir", str(task_dir))
    assert code == 0, result


def _resolve_tool_access(task_dir: Path, states: dict[str, str]) -> tuple[int, dict[str, Any]]:
    decisions = {
        "schema": _TOOL_ACCESS_DECISIONS_SCHEMA,
        "decisions": [
            {
                "name": name,
                "access": access,
                "adapter": "mcp" if access == "mock" else None,
                "note": f"Test selected {access} access.",
            }
            for name, access in states.items()
        ],
    }
    path = task_dir / "private/requested-tool-access.json"
    _write_json(path, decisions)
    return _run(
        "resolve-tool-call-access",
        "--task-dir",
        str(task_dir),
        "--decisions",
        str(path),
        "--reviewer-kind",
        "agent",
    )


def test_tool_call_inventory_records_inputs_outputs_and_is_immutable(tmp_path: Path) -> None:
    task_dir = _fixture_workspace(tmp_path)

    code, result = _run("inventory-tool-calls", "--task-dir", str(task_dir))

    assert code == 0, result
    assert result["tool_count"] == 3
    assert result["call_count"] == 3
    inventory_path = task_dir / "private/tool-call-inventory.json"
    inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
    lookup = inventory["tools"][0]
    assert lookup["name"] == "account.lookup"
    assert lookup["definition_status"] == "complete"
    assert lookup["read_only"] is True
    assert lookup["read_only_evidence"] == "mcp_annotation"
    assert lookup["scope"] == {"agent_span_id": "trajectory", "server": None}
    call = lookup["calls"][0]
    assert call["span_id"] == "trajectory/step/2/tool/0"
    assert call["turn_id"] == "trajectory/turn/2"
    assert call["call_id"].startswith("anon-") and "lookup-1" not in json.dumps(inventory)
    assert call["arguments"] == {"account_id": "synthetic-001"}
    assert call["arguments_status"] == "object"
    assert call["results"] == [{"content": '{"status":"active"}', "error_status": "unrecorded"}]
    safe_sha256 = hashlib.sha256((task_dir / "safe/trace.json").read_bytes()).hexdigest()
    assert inventory["safe_trace_sha256"] == f"sha256:{safe_sha256}"
    if os.name == "posix":
        assert stat.S_IMODE(inventory_path.stat().st_mode) == 0o600

    code, result = _run("inventory-tool-calls", "--task-dir", str(task_dir))
    assert code == 1
    assert "refusing to replace" in result["error"]


def test_tool_call_inventory_includes_embedded_subagent_calls(tmp_path: Path) -> None:
    payload = _fixture_atif()
    definition = payload["agent"]["tool_definitions"][0]
    payload["steps"] = [{"step_id": 1, "source": "user", "message": "Delegate the synthetic lookup."}]
    payload["agent"]["tool_definitions"] = [definition]
    payload["subagent_trajectories"] = [
        {
            "schema_version": "ATIF-v1.7",
            "trajectory_id": "trace-fixture-child",
            "agent": {"name": "subagent", "version": "1.0", "tool_definitions": [definition]},
            "steps": [
                {
                    "step_id": 1,
                    "source": "agent",
                    "message": "",
                    "tool_calls": [
                        {
                            "tool_call_id": "child-call",
                            "function_name": "account.lookup",
                            "arguments": {"account_id": "synthetic-child"},
                        }
                    ],
                    "observation": {"results": [{"source_call_id": "child-call", "content": "child-result"}]},
                }
            ],
        }
    ]
    task_dir = _fixture_workspace(tmp_path, trace=payload)

    code, result = _run("inventory-tool-calls", "--task-dir", str(task_dir))

    assert code == 0, result
    inventory = json.loads((task_dir / "private/tool-call-inventory.json").read_text(encoding="utf-8"))
    assert inventory["call_count"] == 1
    tool = inventory["tools"][0]
    assert tool["definition_status"] == "complete"
    assert tool["scope"] == {"agent_span_id": "trajectory/subagent/0", "server": None}
    assert tool["calls"][0]["span_id"] == "trajectory/subagent/0/step/1/tool/0"
    assert tool["calls"][0]["turn_id"] == "trajectory/subagent/0/turn/1"


def test_tool_call_inventory_deduplicates_equivalent_definition_shapes(tmp_path: Path) -> None:
    payload = _fixture_atif()
    mcp_definition = payload["agent"]["tool_definitions"][0]
    payload["agent"]["tool_definitions"].append(
        {
            "type": "function",
            "function": {
                "name": mcp_definition["name"],
                "description": mcp_definition["description"],
                "parameters": mcp_definition["inputSchema"],
                "annotations": mcp_definition["annotations"],
            },
        }
    )
    task_dir = _fixture_workspace(tmp_path, trace=payload)
    code, result = _run("inventory-tool-calls", "--task-dir", str(task_dir))
    assert code == 0, result
    inventory = json.loads((task_dir / "private/tool-call-inventory.json").read_text(encoding="utf-8"))

    lookup = next(tool for tool in inventory["tools"] if tool["name"] == "account.lookup")
    assert lookup["definition_status"] == "complete"
    assert lookup["definition"]["raw"] == mcp_definition
    assert lookup["normalized_definition"] == {
        "name": "account.lookup",
        "description": "Look up a synthetic account.",
        "inputSchema": mcp_definition["inputSchema"],
        "annotations": {"readOnlyHint": True},
    }


def test_tool_call_plan_reports_replay_support_and_side_effect_warnings(tmp_path: Path) -> None:
    task_dir = _fixture_workspace(tmp_path)
    code, result = _run("inventory-tool-calls", "--task-dir", str(task_dir))
    assert code == 0, result

    code, result = _run("plan-tool-call-access", "--task-dir", str(task_dir))

    assert code == 0, result
    assert result["mock_support_counts"] == {"exact_replay": 3}
    plan = json.loads((task_dir / "private/tool-call-plan.json").read_text(encoding="utf-8"))
    tools = {tool["name"]: tool for tool in plan["tools"]}
    assert tools["account.lookup"]["mock_support"] == "exact_replay"
    assert tools["account.lookup"]["warnings"] == []
    assert tools["account.update"]["mock_support"] == "exact_replay"
    assert tools["account.update"]["warnings"] == ["tool_declared_mutating"]
    assert tools["account.inspect"]["mock_support"] == "exact_replay"
    assert tools["account.inspect"]["warnings"] == ["side_effects_unproven"]
    inventory = json.loads((task_dir / "private/tool-call-inventory.json").read_text(encoding="utf-8"))
    lookup_call = inventory["tools"][0]["calls"][0]
    assert tools["account.lookup"]["evidence_turns"] == ["trajectory/turn/2"]
    assert tools["account.lookup"]["evidence"] == [
        {"span_id": lookup_call["span_id"], "call_id": lookup_call["call_id"]}
    ]
    assert tools["account.lookup"]["suggested_override"] is None


def test_tool_access_requires_complete_explicit_real_mock_or_none_decisions(tmp_path: Path) -> None:
    task_dir = _fixture_workspace(tmp_path)
    _plan_tool_calls(task_dir)

    code, result = _resolve_tool_access(task_dir, {"account.lookup": "mock"})
    assert code == 1
    assert "decisions are missing" in result["error"]

    code, result = _resolve_tool_access(
        task_dir,
        {
            "account.lookup": "real",
            "account.update": "mock",
            "account.inspect": "none",
        },
    )

    assert code == 0, result
    assert result["access_counts"] == {"mock": 1, "none": 1, "real": 1}
    access = json.loads((task_dir / "private/tool-access.json").read_text(encoding="utf-8"))
    decisions = {decision["name"]: decision for decision in access["decisions"]}
    assert decisions["account.lookup"]["adapter"] is None
    assert decisions["account.update"]["adapter"] == "mcp"
    assert decisions["account.update"]["warnings"] == ["tool_declared_mutating"]
    assert decisions["account.inspect"]["access"] == "none"


def test_generate_mock_tool_calls_requires_privacy_review_and_serves_strict_mcp(tmp_path: Path) -> None:
    task_dir = _fixture_workspace(tmp_path)
    _plan_tool_calls(task_dir)
    code, result = _resolve_tool_access(
        task_dir,
        {
            "account.lookup": "mock",
            "account.update": "real",
            "account.inspect": "none",
        },
    )
    assert code == 0, result

    code, result = _run("check", "--task-dir", str(task_dir))
    assert code == 1
    assert any("requires generated mock tool-call artifacts" in error for error in result["errors"])

    code, result = _run("generate-mock-tool-calls", "--task-dir", str(task_dir))
    assert code == 1
    assert "review-privacy" in result["error"]

    _review_privacy(task_dir)
    code, result = _run("generate-mock-tool-calls", "--task-dir", str(task_dir))
    assert code == 0, result
    assert result["generated_mock_tool_count"] == 1
    fixture_dir = task_dir / "task/environment/tool-call-fixtures"
    call_fixtures = json.loads((fixture_dir / "call-fixtures.json").read_text(encoding="utf-8"))
    assert [tool["name"] for tool in call_fixtures["tools"]] == ["account.lookup"]
    assert call_fixtures["tools"][0]["cases"][0]["input"] == {"account_id": "synthetic-001"}
    assert call_fixtures["tools"][0]["cases"][0]["output"] == '{"status":"active"}'
    assert call_fixtures["tools"][0]["cases"][0]["evidence_turns"] == ["trajectory/turn/2"]
    assert call_fixtures["tools"][0]["cases"][0]["evidence"][0]["span_id"] == "trajectory/step/2/tool/0"
    assert "is_error" not in call_fixtures["tools"][0]["cases"][0]
    generation = json.loads((task_dir / "private/tool-call-generation.json").read_text(encoding="utf-8"))
    safe_sha256 = hashlib.sha256((task_dir / "safe/trace.json").read_bytes()).hexdigest()
    assert generation["safe_trace_sha256"] == f"sha256:{safe_sha256}"
    scenario = json.loads((fixture_dir / "mcp-scenario.json").read_text(encoding="utf-8"))
    assert [tool["definition"]["name"] for tool in scenario["tools"]] == ["account.lookup"]
    assert "account.update" not in (fixture_dir / "mcp-scenario.json").read_text(encoding="utf-8")
    assert "[[environment.mcp_servers]]" in (fixture_dir / "integration.toml").read_text(encoding="utf-8")
    if os.name == "posix":
        assert stat.S_IMODE((fixture_dir / "mcp_replay.py").stat().st_mode) == 0o755

    with pytest.raises(_TRACE_ENVIRONMENT.ContractError, match=r"requires \[\[environment.mcp_servers\]\]"):
        _TRACE_ENVIRONMENT._validate_mock_tool_call_integration(
            task_dir,
            {"environment": {"network_mode": "no-network"}},
        )
    _TRACE_ENVIRONMENT._validate_mock_tool_call_integration(
        task_dir,
        {
            "environment": {
                "network_mode": "no-network",
                "mcp_servers": [
                    {
                        "name": "trace-tool-call-replay",
                        "transport": "stdio",
                        "command": "/opt/tool-call-fixtures/launch-replay.sh",
                        "args": [],
                    }
                ],
            }
        },
    )

    audit = tmp_path / "fixture-audit.jsonl"
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "account.lookup", "arguments": {"account_id": "synthetic-001"}},
        },
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "account.lookup", "arguments": {"account_id": "unexpected"}},
        },
    ]
    server = subprocess.run(
        [
            sys.executable,
            str(fixture_dir / "mcp_replay.py"),
            "--scenario",
            str(fixture_dir / "mcp-scenario.json"),
            "--audit-log",
            str(audit),
        ],
        input="".join(json.dumps(request) + "\n" for request in requests),
        capture_output=True,
        text=True,
        check=False,
    )
    assert server.returncode == 0, server.stderr
    responses = [json.loads(line) for line in server.stdout.splitlines()]
    assert responses[1]["result"]["tools"][0]["name"] == "account.lookup"
    assert responses[2]["result"] == {
        "content": [{"type": "text", "text": '{"status":"active"}'}],
        "isError": False,
    }
    assert responses[3]["result"]["isError"] is True
    assert "synthetic-001" not in responses[3]["result"]["content"][0]["text"]
    audit_events = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
    call_events = [event for event in audit_events if event.get("method") == "tools/call" and "matched" in event]
    assert [event["matched"] for event in call_events] == [True, False]

    code, result = _run("check", "--task-dir", str(task_dir))
    assert code == 0, result
    (fixture_dir / "mcp-scenario.json").write_text("{}\n", encoding="utf-8")
    code, result = _run("check", "--task-dir", str(task_dir))
    assert code == 1
    assert any("scenario" in error for error in result["errors"])


def test_redacted_values_are_not_materialized_as_replay_cases(tmp_path: Path) -> None:
    payload = _atif()
    payload["agent"]["tool_definitions"] = [
        {
            "name": "fixture.read",
            "inputSchema": {"type": "object"},
            "annotations": {"readOnlyHint": True},
        }
    ]
    task_dir = _fixture_workspace(tmp_path, trace=payload)
    code, result = _run("inventory-tool-calls", "--task-dir", str(task_dir))
    assert code == 0, result
    code, result = _run("plan-tool-call-access", "--task-dir", str(task_dir))
    assert code == 0, result
    plan = json.loads((task_dir / "private/tool-call-plan.json").read_text(encoding="utf-8"))
    assert plan["tools"][0]["mock_support"] == "unsupported"
    assert "redacted_value_required" in plan["tools"][0]["reason_codes"]

    code, result = _resolve_tool_access(task_dir, {"fixture.read": "mock"})
    assert code == 1
    assert "mock access for fixture.read is unsupported" in result["error"]


def _candidate(
    task_dir: Path,
    *,
    status: str = "candidate",
    ground_truth: dict[str, Any] | None = None,
    software_requirements: list[dict[str, Any]] | None = None,
    state_basis: str | None = None,
) -> None:
    if ground_truth is None:
        ground_truth = {
            "availability": "absent",
            "use": "none",
            "artifacts": [],
            "absence_reason": "No distinct reference artifact was recorded.",
        }
    if software_requirements is None:
        software_requirements = []
    if status == "candidate":
        if (task_dir / "safe/trace.json").exists() and not (task_dir / "private/tool-access.json").exists():
            _plan_tool_calls(task_dir)
            inventory = json.loads((task_dir / "private/tool-call-inventory.json").read_text())
            code, result = _resolve_tool_access(task_dir, {tool["name"]: "none" for tool in inventory["tools"]})
            assert code == 0, result
        payload = {
            "schema": _CANDIDATE_SCHEMA,
            "status": "candidate",
            "decision_basis": "safe_trace_only",
            "instruction": "Repair the local fixture.",
            "requirements": [
                {
                    "description": "The fixture check passes.",
                    "evidence_turns": ["trajectory/turn/1", "trajectory/turn/2"],
                }
            ],
            "verification_mode": "execution",
            "evidence_turns": ["trajectory/turn/1", "trajectory/turn/2"],
            "uncertainties": [],
            "reason_codes": [],
            "ground_truth": ground_truth,
            "software_requirements": software_requirements,
        }
    else:
        payload = {
            "schema": _CANDIDATE_SCHEMA,
            "status": "no_candidate",
            "decision_basis": "safe_trace_only",
            "instruction": None,
            "requirements": [],
            "verification_mode": None,
            "evidence_turns": ["trajectory/turn/1"],
            "uncertainties": ["The expected outcome is absent."],
            "reason_codes": ["missing_outcome"],
            "ground_truth": ground_truth,
            "software_requirements": software_requirements,
        }
    if state_basis is not None:
        payload["state_basis"] = state_basis
    _write_json(task_dir / "candidate.json", payload)


@pytest.mark.parametrize("status", ["candidate", "no_candidate"])
def test_check_candidate_is_read_only_before_construction(tmp_path: Path, status: str) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir, status=status)
    before = {
        path.relative_to(task_dir): (path.read_bytes(), path.stat().st_mode)
        for path in task_dir.rglob("*")
        if path.is_file()
    }

    code, result = _run("check-candidate", "--task-dir", str(task_dir))

    assert code == 0, result
    assert result["scope"] == "candidate_metadata"
    assert result["execution_verified"] is False
    assert result["status"] == status
    assert not (task_dir / "task/task.toml").exists()
    assert json.loads((task_dir / "summary.json").read_text())["status"] == "pending"
    assert before == {
        path.relative_to(task_dir): (path.read_bytes(), path.stat().st_mode)
        for path in task_dir.rglob("*")
        if path.is_file()
    }


@pytest.mark.parametrize(
    "field,value",
    [
        ("category", "runtime"),
        ("license", "Apache-2.0"),
        ("availability", "not_installed"),
        ("category", []),
        ("license", {}),
        ("availability", []),
    ],
)
def test_check_candidate_rejects_unknown_software_enum_without_repair(tmp_path: Path, field: str, value: Any) -> None:
    task_dir, _ = _workspace(tmp_path)
    software = _software(required=False, availability="unknown")
    software[field] = value
    _candidate(task_dir, software_requirements=[software])
    before = (task_dir / "candidate.json").read_bytes()

    code, result = _run("check-candidate", "--task-dir", str(task_dir))

    assert code == 1
    assert f"software_requirements[0].{field} is not recognized" in result["error"]
    assert (task_dir / "candidate.json").read_bytes() == before


@pytest.mark.parametrize("field,value", [("availability", []), ("use", {})])
def test_check_candidate_rejects_invalid_ground_truth_enum(tmp_path: Path, field: str, value: Any) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    path = task_dir / "candidate.json"
    candidate = json.loads(path.read_text())
    candidate["ground_truth"][field] = value
    _write_json(path, candidate)
    code, result = _run("check-candidate", "--task-dir", str(task_dir))
    assert code == 1
    assert f"ground_truth.{field} is not recognized" in result["error"]


@pytest.mark.parametrize(
    "field,value,error",
    [
        ("evidence_turns", ["trajectory/turn/99"], "references unknown evidence turns"),
        ("evidence_turns", [1, 2], "must be a nonempty list of unique safe-trace turn ids"),
        ("evidence_turns", [], "must be a nonempty list of unique safe-trace turn ids"),
        ("evidence_turns", ["trajectory/turn/1", "trajectory/turn/1"], "nonempty list of unique"),
        ("requirements", [{"description": "Passes.", "evidence_turns": ["missing"]}], "unknown evidence turns"),
    ],
)
def test_check_candidate_rejects_unknown_evidence_turn(tmp_path: Path, field: str, value: Any, error: str) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    path = task_dir / "candidate.json"
    candidate = json.loads(path.read_text())
    candidate[field] = value
    _write_json(path, candidate)

    code, result = _run("check-candidate", "--task-dir", str(task_dir))

    assert code == 1
    assert error in result["error"]


def test_check_candidate_rejects_unknown_provenance_kind(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    software = _software(required=False, availability="unknown")
    software["provenance"]["kind"] = "trace_step"
    _candidate(task_dir, software_requirements=[software])
    code, result = _run("check-candidate", "--task-dir", str(task_dir))
    assert code == 1
    assert "kind must be trace_turn or external" in result["error"]
    software["provenance"].update(kind="trace_turn", turn_ids=["trajectory/turn/7"])
    _candidate(task_dir, software_requirements=[software])
    code, result = _run("check-candidate", "--task-dir", str(task_dir))
    assert code == 1
    assert "unknown evidence turns" in result["error"]


def test_check_candidate_rejects_changed_safe_trace(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    path = task_dir / "safe/trace.json"
    safe = _safe_trace(task_dir)
    safe["root_spans"][0]["turns"][0]["content"] = "Changed evidence"
    _write_json(path, safe)

    code, result = _run("check-candidate", "--task-dir", str(task_dir))

    assert code == 1
    assert "safe trace digest or size changed" in result["error"]


@pytest.mark.parametrize("schema", ["summary.v2", "summary.v3"])
def test_workspace_from_older_trace_environment_is_refused(tmp_path: Path, schema: str) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir, status="no_candidate")
    summary = json.loads((task_dir / "summary.json").read_text())
    summary["schema"] = f"nemo.eval_author.trace_environment_{schema}"
    _write_json(task_dir / "summary.json", summary)

    code, result = _run("check-candidate", "--task-dir", str(task_dir))

    assert code == 1
    assert result["error"] == importlib.import_module("eval_author_shared.workspace_contract").OLD_WORKSPACE


def test_workspace_with_unknown_summary_schema_is_refused(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    summary = json.loads((task_dir / "summary.json").read_text())
    summary["schema"] = "nemo.eval_author.other.v1"
    _write_json(task_dir / "summary.json", summary)

    with pytest.raises(_TRACE_ENVIRONMENT.ContractError, match="summary.schema must be .*trace_environment_summary.v4"):
        _TRACE_ENVIRONMENT._load_summary(task_dir)


@pytest.mark.parametrize("status", ["pending", [], None])
def test_check_candidate_rejects_invalid_status(tmp_path: Path, status: Any) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    path = task_dir / "candidate.json"
    candidate = json.loads(path.read_text())
    candidate["status"] = status
    _write_json(path, candidate)
    code, result = _run("check-candidate", "--task-dir", str(task_dir))
    assert code == 1
    assert "candidate.status" in result["error"]


def test_check_candidate_requires_prepared_evidence(tmp_path: Path) -> None:
    root = tmp_path / ".eval-author" / ".working" / "trace-environments"
    code, result = _run("init", "--root", str(root), "--task-id", "repair-fixture")
    assert code == 0, result
    task_dir = Path(result["task_dir"])
    _candidate(task_dir)
    code, result = _run("check-candidate", "--task-dir", str(task_dir))
    assert code == 1
    assert "prepare trace evidence before checking candidate metadata" in result["error"]


def test_check_candidate_rejects_summary_fields_without_moving_them(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir, status="no_candidate")
    path = task_dir / "candidate.json"
    candidate = json.loads(path.read_text())
    candidate["did_not_work"] = ["Construction note for the summary."]
    _write_json(path, candidate)
    before = path.read_bytes()
    summary_before = (task_dir / "summary.json").read_bytes()
    code, result = _run("check-candidate", "--task-dir", str(task_dir))
    assert code == 1
    assert "candidate fields do not match" in result["error"]
    assert path.read_bytes() == before
    assert (task_dir / "summary.json").read_bytes() == summary_before


def test_check_candidate_rejects_oversized_safe_trace_before_loading(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    path = task_dir / "safe/trace.json"
    with path.open("wb") as stream:
        stream.truncate(25 * 1024 * 1024 + 1)
    code, result = _run("check-candidate", "--task-dir", str(task_dir))
    assert code == 1
    assert "safe trace exceeds the 26214400-byte limit" in result["error"]


def test_check_candidate_rejects_symlinked_safe_trace(tmp_path: Path) -> None:
    task_dir, source = _workspace(tmp_path)
    _candidate(task_dir)
    path = task_dir / "safe/trace.json"
    path.unlink()
    path.symlink_to(source)
    code, result = _run("check-candidate", "--task-dir", str(task_dir))
    assert code == 1
    assert "safe trace must be a retained regular file" in result["error"]


def _review_privacy(task_dir: Path, *, reviewer_kind: str = "agent") -> None:
    code, result = _run(
        "review-privacy",
        "--task-dir",
        str(task_dir),
        "--reviewer-kind",
        reviewer_kind,
        "--note",
        "Reviewed every safe trace string and all contextual audit findings.",
    )
    assert code == 0, result


def _record_reproducibility(task_dir: Path) -> None:
    (task_dir / "reproducibility.json").unlink(missing_ok=True)
    code, result = _run("record-reproducibility", "--task-dir", str(task_dir))
    assert code == 0, result


def _review_publication(task_dir: Path, *, reviewer_kind: str = "agent") -> dict[str, Any]:
    code, preview = _run("prepare-publication", "--task-dir", str(task_dir))
    assert code == 0, preview
    code, result = _run(
        "review-publication",
        "--task-dir",
        str(task_dir),
        "--preview-dir",
        preview["preview_dir"],
        "--sha256",
        preview["sha256"],
        "--reviewer-kind",
        reviewer_kind,
        "--note",
        "Reviewed all files in this synthetic publication preview.",
    )
    assert code == 0, result
    return preview


def _probe(key: str, kind: str, argv: list[str], task_dir: Path) -> dict[str, Any]:
    return {
        "id": key,
        "kind": kind,
        "argv": argv,
        "cwd": str(task_dir),
        "timeout_seconds": 2,
        "json_pointer": "/reached",
        "equals": True,
        "assertion_path": "task/tests/test.sh",
    }


def _control(
    key: str, arm: str, requirements: list[str], fails: list[str], dependency: str | None = None
) -> dict[str, Any]:
    return {
        "id": key,
        "arm": arm,
        "requirements": requirements,
        "fails": fails,
        "reaches": ["interface"],
        "dependency": dependency,
        "rationale": f"Synthetic {key} control.",
        "review": _REVIEW,
    }


def _default_controls() -> list[dict[str, Any]]:
    return [
        _control("incomplete", "negative", ["repair"], ["fixture-repaired"]),
        _control("equivalent", "alternative", ["repair"], []),
    ]


def _write_construction(task_dir: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    """Write a canonical construction.v3 contract whose trace projection is ``manifest``.

    Tests author the trace-specific projection (requirements with checks, controls, dependencies
    and starting_state with artifacts); this expands it into the one canonical document.
    """
    construction = _TRACE_ENVIRONMENT.construction
    candidate = json.loads((task_dir / "candidate.json").read_text(encoding="utf-8"))
    requirements = manifest["requirements"]
    check_ids = sorted({check for requirement in requirements for check in requirement["checks"]})
    checks = [
        {
            "id": key,
            "requirements": [row["id"] for row in requirements if key in row["checks"]],
            "success": {"pointer": f"/checks/{key}", "equals": "PASS"},
        }
        for key in check_ids
    ]

    def observations(fails: set[str] | list[str]) -> list[dict[str, Any]]:
        return [
            {"check": key, "expected": {"pointer": f"/checks/{key}", "equals": "FAIL" if key in fails else "PASS"}}
            for key in check_ids
        ]

    cases = [
        {
            "case": f"builtin-{kind}",
            "kind": kind,
            "observations": observations(check_ids if kind == "nop" else []),
            "requirements": [row["id"] for row in requirements],
            "reaches": [],
            "dependency": None,
            "rationale": "Built-in control",
            "review": None,
        }
        for kind in ("nop", "oracle")
    ]
    for control in manifest["controls"]:
        cases.append(
            {
                "case": control["id"],
                "kind": control["arm"],
                "observations": (
                    observations([])
                    if control["arm"] == "alternative"
                    else [row for row in observations(control["fails"]) if row["check"] in control["fails"]]
                ),
                **{key: control[key] for key in ("requirements", "reaches", "dependency", "rationale", "review")},
            }
        )
    controls = {control["id"]: control for control in manifest["controls"]}
    prerequisites = [
        {
            "id": edge["id"],
            "before": edge["prerequisite"],
            "after": edge["dependent"],
            "bypass_case": edge["bypass_control"],
            "check": next(
                check["id"]
                for check in checks
                if edge["dependent"] in check["requirements"]
                and check["id"] in controls[edge["bypass_control"]]["fails"]
            ),
        }
        for edge in manifest["dependencies"]
    ]
    state = manifest["starting_state"]
    document = {
        "schema": construction.SCHEMA,
        "task_id": task_dir.name,
        "provider": "harbor",
        "requirements": [
            {
                "id": row["id"],
                "candidate_index": row["candidate_index"],
                "statement": candidate["requirements"][row["candidate_index"]]["description"],
                "authority": {"basis": "specification", "reference": "The synthetic fixture's public requirement."},
            }
            for row in requirements
        ],
        "inputs": [
            {**row, "path": row["path"].removeprefix("task/"), "rationale": row["review"]["note"]}
            for row in state["artifacts"]
        ],
        "checks": checks,
        "cases": cases,
        "prerequisites": prerequisites,
        "probes": manifest["probes"],
        "starting_state": {key: value for key, value in state.items() if key != "artifacts"},
        "review": manifest["review"],
        "bindings": {key: manifest[key] for key in ("candidate_sha256", "trace_sha256")},
        "migration": [],
    }
    _write_json(task_dir / construction.PATH, document)
    return document


def _construction(
    task_dir: Path,
    *,
    requirements: list[dict[str, Any]] | None = None,
    controls: list[dict[str, Any]] | None = None,
    dependencies: list[dict[str, Any]] | None = None,
    starting_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Write the private construction contract every workspace needs before its proof jobs.

    Returns the trace projection; pass an edited copy to ``_write_construction`` to rewrite it.
    The reach probe reads private/runtime-observation.json, which _qualification_receipt sets per trial.
    """
    evidence = _TRACE_ENVIRONMENT.construction.trace_format
    tests = task_dir / "task/tests"
    shutil.copy(_SCRIPT.with_name("qualification_runtime.py"), tests / "qualification_runtime.py")
    probes = [
        _probe("setup", "setup", ["/bin/echo", '{"reached": true}'], task_dir),
        _probe("interface", "reach", ["/bin/cat", "private/runtime-observation.json"], task_dir),
    ]
    (tests / "qualification-probes.json").write_text(json.dumps(probes), encoding="utf-8")
    manifest = {
        "candidate_sha256": evidence.file_digest(task_dir, "candidate.json"),
        "trace_sha256": evidence.file_digest(task_dir, evidence.TRACE_PATH),
        "requirements": requirements or [{"id": "repair", "candidate_index": 0, "checks": ["fixture-repaired"]}],
        "probes": probes,
        "controls": controls or _default_controls(),
        "dependencies": dependencies or [],
        "starting_state": starting_state
        or {
            "cutoff_turn_id": "trajectory/turn/1",
            "roots": [],
            "artifacts": [],
            "external_inputs": [],
            "no_files_reason": "The synthetic fixture starts from its image without input files.",
            "review": _REVIEW,
        },
        "review": _REVIEW,
    }
    _write_construction(task_dir, manifest)
    return manifest


def _qualification_receipt(task_dir: Path, trial: Path, *, reached: bool) -> None:
    """Execute the declared probes for one synthetic trial, as the verifier would."""
    _write_json(task_dir / "private/runtime-observation.json", {"reached": reached})
    probes = json.loads((task_dir / "task/tests/qualification-probes.json").read_text(encoding="utf-8"))
    (trial / "verifier").mkdir(parents=True, exist_ok=True)
    _QUALIFICATION_RUNTIME.run_probes(probes, trial / "verifier/qualification.json")


# arm: (control ID, agent, source, source text, run rationale)
_PROOF_CONTROLS = {
    "negative": (
        "incomplete",
        "negative_agent:IncompleteRepair",
        "private/negative_agent.py",
        "# Synthetic incomplete repair implementation.\n",
        "Repair only one of the required fixture records.",
    ),
    "alternative": (
        "equivalent",
        "alternative_agent:EquivalentRepair",
        "private/alternative_agent.py",
        "# Synthetic equivalent repair implementation.\n",
        "Repair the fixture through a different valid procedure.",
    ),
}


def _ready_environment(
    task_dir: Path,
    *,
    mode: str = "separate",
    nop_reward: float = 0.0,
    oracle_reward: float = 1.0,
    oracle_exception: object | None = None,
    record_validation: bool = True,
    run_suffix: str = "",
    check_rows: bool = True,
    setup_only: bool = False,
    requirements: list[dict[str, Any]] | None = None,
    controls: list[dict[str, Any]] | None = None,
) -> None:
    task = task_dir / "task"
    (task / "environment").mkdir(parents=True, exist_ok=True)
    (task / "tests").mkdir(exist_ok=True)
    (task / "solution").mkdir(exist_ok=True)
    verifier = f'\n[verifier]\nenvironment_mode = "{mode}"\n'
    if mode == "separate":
        verifier += 'network_mode = "no-network"\n\n[verifier.environment]\nnetwork_mode = "no-network"\n'
    (task / "task.toml").write_text(
        f'schema_version = "1.1"\n{verifier}\n[environment]\nnetwork_mode = "no-network"\n',
        encoding="utf-8",
    )
    (task / "instruction.md").write_text("Repair the fixture.\n", encoding="utf-8")
    (task / "environment" / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    (task / "README.md").write_text(
        """# Repair fixture

## Difficulty explanation

The task requires identifying and repairing an invalid local fixture.

## Environment and software requirements

The task uses the tools installed by its container image and has no proprietary dependencies.

## Ground-truth provenance

The expected state is derived from the retained trace evidence cited in the candidate record.

## Solution explanation

The reference solution replaces the invalid fixture with the required state.

## Verification explanation

The test checks the resulting fixture state without inspecting the agent's implementation.

## Relevant experience

The human reviewer confirmed that this fixture accurately represents the recorded workflow.
""",
        encoding="utf-8",
    )
    (task / "tests" / "test.sh").write_text(
        "#!/usr/bin/env bash\n"
        "# Fixture check: in the task container this asserts /workspace/repaired exists.\n"
        "status=FAIL\n"
        "if test -f /workspace/repaired || test ! -e /logs; then status=PASS; fi\n"
        "printf 'fixture-repaired\\t%s\\n' \"$status\">> /logs/verifier/results 2>/dev/null || true\n"
        'test "$status" = PASS\n',
        encoding="utf-8",
    )
    if mode == "separate":
        (task / "tests" / "Dockerfile").write_text(
            "FROM scratch\nCOPY test.sh /tests/test.sh\n",
            encoding="utf-8",
        )
    (task / "solution" / "solve.sh").write_text("#!/usr/bin/env bash\ntouch repaired\n", encoding="utf-8")
    if setup_only:
        return
    if not (task_dir / "candidate.json").exists():
        _candidate(task_dir)
    _construction(task_dir, requirements=requirements, controls=controls)
    checksum = Task(task).checksum
    if mode == "separate":
        _record_reproducibility(task_dir)
    for _, _, source, text, _ in _PROOF_CONTROLS.values():
        (task_dir / source).write_text(text, encoding="utf-8")
    for job_number, arm, reward, exception in (
        (1, f"nop-1{run_suffix}", nop_reward, None),
        (2, f"nop-2{run_suffix}", nop_reward, None),
        (3, f"oracle-1{run_suffix}", oracle_reward, oracle_exception),
        (4, f"oracle-2{run_suffix}", oracle_reward, oracle_exception),
        (5, f"negative-1{run_suffix}", 0.0, None),
        (6, f"alternative-1{run_suffix}", 1.0, None),
    ):
        proof_arm = arm.rsplit("-", 1)[0]
        control = _PROOF_CONTROLS.get(proof_arm)
        if mode == "separate":
            extra = []
            if control is not None:
                control_id, agent, source, _, rationale = control
                extra = [
                    "--control-id",
                    control_id,
                    "--control-agent",
                    agent,
                    "--control-source",
                    source,
                    "--control-rationale",
                    rationale,
                ]
            code, result = _run(
                "record-run-inputs",
                "--task-dir",
                str(task_dir),
                "--job-dir",
                f"private/jobs/{arm}",
                "--arm",
                proof_arm,
                *extra,
            )
            assert code == 0, result
        trial = task_dir / "private" / "jobs" / arm / "task__trial"
        trial.mkdir(parents=True)
        check_status = "PASS" if reward == 1.0 and proof_arm in ("oracle", "alternative") else "FAIL"
        _qualification_receipt(task_dir, trial, reached=proof_arm != "nop")
        if check_rows:
            (trial / "verifier" / "results").write_text(f"fixture-repaired\t{check_status}\n", encoding="utf-8")
        _write_json(
            trial / "result.json",
            {
                "id": f"trial-{job_number}{run_suffix}",
                "task_checksum": checksum,
                "verifier_environment_mode": mode,
                "verifier_result": {"rewards": {"reward": reward}},
                "exception_info": exception,
                "config": {
                    "job_id": f"job-{job_number}{run_suffix}",
                    "agent": {"name": proof_arm if control is None else control[1]},
                },
            },
        )
    if record_validation:
        code, result = _run(
            "record-validation",
            "--task-dir",
            str(task_dir),
            "--nop-job-dir",
            f"private/jobs/nop-1{run_suffix}",
            "--nop-job-dir",
            f"private/jobs/nop-2{run_suffix}",
            "--oracle-job-dir",
            f"private/jobs/oracle-1{run_suffix}",
            "--oracle-job-dir",
            f"private/jobs/oracle-2{run_suffix}",
            "--negative-job-dir",
            f"private/jobs/negative-1{run_suffix}",
            "--alternative-job-dir",
            f"private/jobs/alternative-1{run_suffix}",
            "--harbor-version",
            "0.21.0",
        )
        assert code == 0, result


def _ready_static_environment(task_dir: Path, *, mode: str = "separate") -> None:
    """Create the static contract without proof jobs; shared mode is intentionally invalid."""
    _ready_environment(task_dir, mode=mode, setup_only=True)
    if not (task_dir / "candidate.json").exists():
        _candidate(task_dir)
    _construction(task_dir)
    if mode == "separate":
        _record_reproducibility(task_dir)


@pytest.mark.parametrize("mode", ["separate", "shared"])
def test_ready_static_environment_creates_no_proof_jobs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    task_dir, _ = _workspace(tmp_path)
    calls = {"record-run-inputs": 0, "qualification": 0}
    original_run = _run
    original_receipt = _qualification_receipt

    def counted_run(*args: str) -> tuple[int, dict[str, Any]]:
        if args[0] == "record-run-inputs":
            calls["record-run-inputs"] += 1
        return original_run(*args)

    def counted_receipt(task_dir: Path, trial: Path, *, reached: bool) -> None:
        calls["qualification"] += 1
        original_receipt(task_dir, trial, reached=reached)

    monkeypatch.setitem(globals(), "_run", counted_run)
    monkeypatch.setitem(globals(), "_qualification_receipt", counted_receipt)
    _ready_static_environment(task_dir, mode=mode)

    assert calls == {"record-run-inputs": 0, "qualification": 0}
    assert not (task_dir / "private/jobs").exists()
    assert not (task_dir / "validation.json").exists()
    assert (task_dir / "candidate.json").is_file()
    assert (task_dir / _TRACE_ENVIRONMENT.construction.PATH).is_file()
    assert (task_dir / "task/tests/qualification-probes.json").is_file()
    if mode == "shared":
        assert not (task_dir / "reproducibility.json").exists()
        assert not (task_dir / "task/tests/Dockerfile").exists()
        assert 'environment_mode = "shared"' in (task_dir / "task/task.toml").read_text(encoding="utf-8")
    else:
        report = json.loads((task_dir / "reproducibility.json").read_text(encoding="utf-8"))
        assert report["file_count"] == 9
        assert report["portability"]["state"] == "image_pinned_recipe"
        assert report == _TRACE_ENVIRONMENT._derive_reproducibility(task_dir)


def test_init_creates_private_gitignored_workspace(tmp_path: Path) -> None:
    root = tmp_path / ".eval-author" / ".working" / "trace-environments"

    code, result = _run("init", "--root", str(root), "--task-id", "repair-fixture")

    assert code == 0, result
    task_dir = root / "repair-fixture"
    assert result == {"gitignored": True, "status": "pending", "task_dir": str(task_dir)}
    assert (root / ".gitignore").read_text(encoding="utf-8") == "*\n!.gitignore\n"
    summary = json.loads((task_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["schema"] == _TRACE_ENVIRONMENT.SUMMARY_SCHEMA
    assert summary["environment"]["qualification"] == "not_run"
    assert summary["status"] == "pending"
    if os.name == "posix":
        assert root.stat().st_mode & 0o777 == 0o700
        assert task_dir.stat().st_mode & 0o777 == 0o700
        assert (task_dir / "summary.json").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("symlink", [False, True])
def test_init_preserves_unexpected_gitignore(tmp_path: Path, symlink: bool) -> None:
    root = tmp_path / ".eval-author" / ".working" / "trace-environments"
    root.mkdir(parents=True)
    ignore = root / ".gitignore"
    original = "*\n!.gitignore\n" if symlink else "existing-user-rule\n"
    target = tmp_path / "existing-ignore" if symlink else ignore
    target.write_text(original, encoding="utf-8")
    if symlink:
        ignore.symlink_to(target)

    code, result = _run("init", "--root", str(root), "--task-id", "repair-fixture")

    assert code == 1
    assert "workspace .gitignore" in result["error"]
    assert target.read_text(encoding="utf-8") == original
    assert ignore.is_symlink() is symlink
    assert not (root / "repair-fixture").exists()


def test_init_refuses_to_write_outside_eval_author(tmp_path: Path) -> None:
    code, result = _run("init", "--root", str(tmp_path / "elsewhere"), "--task-id", "repair-fixture")

    assert code == 1
    assert "under .eval-author/.working/" in result["error"]
    assert not (tmp_path / "elsewhere").exists()


def test_init_rejects_legacy_root_but_retained_workspace_is_readable(tmp_path: Path) -> None:
    old_root = tmp_path / ".eval-author/trace-environments"
    code, result = _run("init", "--root", str(old_root), "--task-id", "legacy-case")
    assert code == 1
    assert "under .eval-author/.working/" in result["error"]
    new_root = tmp_path / ".eval-author/.working/trace-environments"
    code, result = _run("init", "--root", str(new_root), "--task-id", "legacy-case")
    assert code == 0, result
    old_root.mkdir()
    retained = old_root / "legacy-case"
    (new_root / "legacy-case").rename(retained)
    assert _TRACE_ENVIRONMENT._load_summary(retained)["task_id"] == "legacy-case"


def test_init_does_not_follow_symlinked_working_root(tmp_path: Path) -> None:
    (tmp_path / ".eval-author").mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / ".eval-author/.working").symlink_to(outside, target_is_directory=True)
    code, result = _run(
        "init", "--root", str(tmp_path / ".eval-author/.working/trace-environments"), "--task-id", "new-case"
    )
    assert code == 1
    assert "symlink" in result["error"]
    assert list(outside.iterdir()) == []


def test_prepare_preserves_original_and_writes_text_only_redacted_trace(tmp_path: Path) -> None:
    task_dir, source = _workspace(tmp_path)

    private = task_dir / "private" / "source.atif.json"
    canonical = task_dir / "private" / "canonical.trace.json"
    safe = task_dir / "safe" / "trace.json"
    privacy = json.loads((task_dir / "safe" / "privacy.json").read_text(encoding="utf-8"))
    safe_text = safe.read_text(encoding="utf-8")
    summary = json.loads((task_dir / "summary.json").read_text(encoding="utf-8"))

    assert private.read_bytes() == source.read_bytes()
    for value in ("jane@example.com", "/home/jane", "10.2.3.4", "+1 (303) 555-0119", "123-45-6789"):
        assert value not in safe_text
    for identifier in ("session-1", "trace-1", "call-1", str(tmp_path)):
        assert identifier not in safe_text
    assert privacy["contextual_review_required"] is True
    assert privacy["contextual_review_complete"] is False
    assert privacy["blocking_reasons"] == []
    redactions = privacy["deterministic_redactions"]
    assert all(redactions[kind] > 0 for kind in ("email", "home_path", "identifier", "ipv4", "phone", "ssn"))

    payload = json.loads(safe_text)
    trace = trace_ingest.Trace.model_validate(payload)
    assert safe.read_bytes() == _TRACE_ENVIRONMENT.safe_trace.canonical_bytes(trace)
    assert payload["schema_version"] == "3"
    assert payload["id"].startswith("anon-")
    assert payload["source_url"].startswith("file:///anon-")
    assert set(payload["attributes"]) <= {"logical_case_id"}
    assert all(span["attributes"] == {} for span in _spans(payload).values())
    root = payload["root_spans"][0]
    assert root["run"]["session_id"].startswith("anon-") and root["run"]["trajectory_id"].startswith("anon-")
    # Positional span and turn ids carry no source data and stay readable.
    assert set(_spans(payload)) == {"trajectory", "trajectory/step/2", "trajectory/step/2/tool/0"}
    turns = _turns(payload)
    assert set(turns) == {"trajectory/turn/1", "trajectory/turn/2"}
    assert (
        turns["trajectory/turn/1"]["content"]
        == "Repair the fixture for <redacted:email> from /home/<redacted:user>/project."
    )
    tool = _spans(payload)["trajectory/step/2/tool/0"]
    assert tool["input"] == {"phone": "<redacted:phone>"}
    assert tool["tool_call"]["call_id"].startswith("anon-")
    assert tool["tool_call"]["results"][0]["content"] == "Result for <redacted:ssn>"

    trace_ingest.Trace.model_validate_json(canonical.read_bytes())
    assert "jane@example.com" in canonical.read_text(encoding="utf-8")
    source_record = summary["source"]
    assert source_record["kind"] == "atif"
    assert source_record["trace_schema_version"] == "3"
    assert source_record["original_path"] == "private/source.atif.json"
    assert source_record["canonical_path"] == "private/canonical.trace.json"
    assert source_record["safe_path"] == "safe/trace.json"
    assert source_record["original_sha256"] == f"sha256:{hashlib.sha256(private.read_bytes()).hexdigest()}"
    assert source_record["canonical_sha256"] == f"sha256:{hashlib.sha256(canonical.read_bytes()).hexdigest()}"
    assert source_record["safe_sha256"] == f"sha256:{hashlib.sha256(safe.read_bytes()).hexdigest()}"
    assert source_record["safe_size_bytes"] == safe.stat().st_size
    assert source_record["normalizations"] == []
    audit = json.loads((task_dir / "private" / "privacy-audit.json").read_text(encoding="utf-8"))
    assert audit["schema"] == "nemo.eval_author.trace_environment_privacy_audit.v2"
    assert audit["safe_sha256"] == source_record["safe_sha256"]


def test_prepared_release_loader_provenance_passes_privacy_review(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    summary = json.loads((task_dir / "summary.json").read_text())
    assert summary["source"]["loader"] == {"distribution": "nemo-compass", "version": "0.2.1"}

    code, result = _run(
        "review-privacy", "--task-dir", str(task_dir), "--reviewer-kind", "agent", "--note", "Synthetic data reviewed."
    )

    assert code == 0, result


@pytest.mark.parametrize(
    "loader",
    [
        {},
        {"distribution": "nemo-compass"},
        {"distribution": "other", "version": "0.2.1"},
        {"distribution": "nemo-compass", "version": "0.2.0"},
        {"distribution": "nemo-compass", "version": 0.2},
        {"distribution": "nemo-compass", "version": "0.2.1", "revision": "unbound"},
    ],
)
def test_privacy_review_rejects_unbound_loader_provenance(tmp_path: Path, loader: dict) -> None:
    task_dir, _ = _workspace(tmp_path)
    path = task_dir / "summary.json"
    summary = json.loads(path.read_text())
    summary["source"]["loader"] = loader
    _write_json(path, summary)

    code, result = _run(
        "review-privacy", "--task-dir", str(task_dir), "--reviewer-kind", "agent", "--note", "Synthetic data reviewed."
    )

    assert code == 1
    assert result["error"] == "summary source does not match the versioned task workspace contract"


def test_scrub_drops_attributes_and_pseudonymizes_source_identifiers(tmp_path: Path) -> None:
    source = tmp_path / "source.atif.json"
    _write_json(source, _atif())
    safe_trace = _TRACE_ENVIRONMENT.safe_trace
    payload = safe_trace.load_trace(source, "atif").model_dump(mode="json")
    payload["attributes"] = {"owner": "jane@example.com"}
    for span in _spans(payload).values():
        span["attributes"] = {"host": "build-7.corp.example.com"}

    safe, _ = safe_trace.scrub(trace_ingest.Trace.model_validate(payload))

    dumped = safe.model_dump(mode="json")
    assert dumped["attributes"] == {}
    assert all(span["attributes"] == {} for span in _spans(dumped).values())
    assert "build-7" not in json.dumps(dumped) and "jane" not in json.dumps(dumped)
    assert safe_trace.safe_id("trajectory/subagent/0/turn/3") == "trajectory/subagent/0/turn/3"
    assert safe_trace.safe_id("span-from-source") == f"anon-{hashlib.sha256(b'span-from-source').hexdigest()[:16]}"


def test_prepare_rejects_invalid_atif(tmp_path: Path) -> None:
    root = tmp_path / ".eval-author" / ".working" / "trace-environments"
    code, result = _run("init", "--root", str(root), "--task-id", "repair-fixture")
    assert code == 0, result
    task_dir = Path(result["task_dir"])
    source = tmp_path / "source.atif.json"
    payload = _atif()
    del payload["agent"]["version"]
    _write_json(source, payload)

    code, result = _prepare(task_dir, source)

    assert code == 1
    assert result["error"].startswith("could not load the source as atif")
    assert "jane@example.com" not in result["error"]
    assert not (task_dir / "safe").exists() or not any((task_dir / "safe").iterdir())


def test_prepare_rejects_sources_without_recorded_turns(tmp_path: Path) -> None:
    root = tmp_path / ".eval-author" / ".working" / "trace-environments"
    code, result = _run("init", "--root", str(root), "--task-id", "turnless-trace")
    assert code == 0, result
    atif = tmp_path / "source.atif.json"
    _write_json(atif, _atif())
    payload = _TRACE_ENVIRONMENT.safe_trace.load_trace(atif, "atif").model_dump(mode="json")
    for span in payload["root_spans"]:
        span.pop("turns", None)
    source = tmp_path / "source.trace.jsonl"
    source.write_text(json.dumps(payload) + "\n", encoding="utf-8")

    code, result = _prepare(Path(result["task_dir"]), source, "trace")

    assert code == 1
    assert result["error"] == "source kind trace does not record turns yet"


def test_prepare_digests_and_loads_the_same_source_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / ".eval-author" / ".working" / "trace-environments"
    code, result = _run("init", "--root", str(root), "--task-id", "replaced-source")
    assert code == 0, result
    task_dir = Path(result["task_dir"])
    source = tmp_path / "source.atif.json"
    _write_json(source, _atif())
    original = source.read_bytes()
    replacement = _atif()
    replacement["steps"][0]["message"] = "A different instruction written after the source was read."
    safe_trace = _TRACE_ENVIRONMENT.safe_trace
    load_trace = safe_trace.load_trace

    def replace_then_load(*args: Any, **kwargs: Any) -> Any:
        _write_json(source, replacement)
        return load_trace(*args, **kwargs)

    monkeypatch.setattr(safe_trace, "load_trace", replace_then_load)
    assert (
        _TRACE_ENVIRONMENT.main(
            ["prepare", "--task-dir", str(task_dir), "--source", str(source), "--source-kind", "atif"]
        )
        == 0
    )
    summary = json.loads((task_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["source"]["original_sha256"] == "sha256:" + hashlib.sha256(original).hexdigest()
    assert (task_dir / "private" / "source.atif.json").read_bytes() == original
    canonical = json.loads((task_dir / "private" / "canonical.trace.json").read_text(encoding="utf-8"))
    assert "written after the source was read" not in json.dumps(canonical)
    assert canonical["source_url"] == source.resolve().as_uri()


def test_prepare_selects_one_trace_of_a_larger_source_by_trace_id(tmp_path: Path) -> None:
    root = tmp_path / ".eval-author" / ".working" / "trace-environments"
    atif = tmp_path / "source.atif.json"
    _write_json(atif, _atif())
    payload = _TRACE_ENVIRONMENT.safe_trace.load_trace(atif, "atif").model_dump(mode="json")
    source = tmp_path / "source.trace.jsonl"
    source.write_text("".join(json.dumps({**payload, "id": name}) + "\n" for name in ("first", "second")))

    code, result = _run("init", "--root", str(root), "--task-id", "unselected")
    assert code == 0, result
    code, result = _prepare(Path(result["task_dir"]), source, "trace")
    assert code == 1
    assert result["error"] == "prepare requires a source that holds exactly one trace; select one with --trace-id"

    code, result = _run("init", "--root", str(root), "--task-id", "selected")
    assert code == 0, result
    task_dir = Path(result["task_dir"])
    code, result = _run(
        "prepare",
        "--task-dir",
        str(task_dir),
        "--source",
        str(source),
        "--source-kind",
        "trace",
        "--trace-id",
        "second",
    )
    assert code == 0, result
    canonical = json.loads((task_dir / "private" / "canonical.trace.json").read_text(encoding="utf-8"))
    assert canonical["id"] == "second"


def test_prepare_requires_a_user_instruction_with_text(tmp_path: Path) -> None:
    root = tmp_path / ".eval-author" / ".working" / "trace-environments"
    code, result = _run("init", "--root", str(root), "--task-id", "image-only")
    assert code == 0, result
    payload = _atif(image_only=True)
    payload["steps"].pop()
    source = tmp_path / "source.atif.json"
    _write_json(source, payload)

    code, result = _prepare(Path(result["task_dir"]), source)

    assert code == 1
    assert result["error"] == "trace must contain at least one root-agent user turn with text"


def test_image_only_instruction_blocks_candidate_but_can_be_no_candidate(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path, image_only=True)
    _candidate(task_dir)
    _review_privacy(task_dir)

    code, result = _run(
        "finalize",
        "--task-dir",
        str(task_dir),
        "--status",
        "candidate",
    )

    assert code == 1
    assert "unresolved non-text evidence" in result["error"]
    privacy = json.loads((task_dir / "safe" / "privacy.json").read_text(encoding="utf-8"))
    assert privacy["contextual_review_complete"] is True
    assert privacy["blocking_reasons"] == ["image_only_user_instruction:trajectory/turn/1"]
    assert privacy["images_omitted"] == 1
    assert _turns(_safe_trace(task_dir))["trajectory/turn/1"]["content"] == [
        {"type": "text", "text": "[image omitted]"}
    ]

    _candidate(task_dir, status="no_candidate")
    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "no_candidate")
    assert code == 0, result


def test_no_candidate_summary_records_reasons_and_lessons(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir, status="no_candidate")

    code, result = _run(
        "finalize",
        "--task-dir",
        str(task_dir),
        "--status",
        "no_candidate",
        "--worked-well",
        "The instruction was recoverable.",
        "--did-not-work",
        "The expected outcome was absent.",
    )

    assert code == 0, result
    summary = json.loads((task_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["status"] == "no_candidate"
    assert summary["reasons"] == ["missing_outcome"]
    assert summary["worked_well"] == ["The instruction was recoverable."]
    assert summary["did_not_work"] == ["The expected outcome was absent."]
    markdown = (task_dir / "summary.md").read_text(encoding="utf-8")
    assert "`no_candidate`" in markdown
    assert "- Safe trace:" in markdown
    assert "- Evidence turns:" in markdown and "trajectory/turn/1" in markdown
    code, check = _run("check", "--task-dir", str(task_dir))
    assert code == 0, check
    assert check["valid"] is True


def test_summary_captures_ground_truth_and_proprietary_software(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    expected = task_dir / "private" / "ground-truth" / "expected.json"
    _write_json(expected, {"fixture": "repaired"})
    expected.chmod(0o600)
    _candidate(
        task_dir,
        status="no_candidate",
        ground_truth={
            "availability": "available",
            "use": "comparison_only",
            "artifacts": [
                {
                    "kind": "expected_output",
                    "path": "private/ground-truth/expected.json",
                    "sha256": f"sha256:{hashlib.sha256(expected.read_bytes()).hexdigest()}",
                    "provenance": {
                        "kind": "external",
                        "turn_ids": [],
                        "uri": "https://example.test/fixtures/expected.json",
                        "revision": "abc123",
                        "source_id": None,
                    },
                    "notes": "The trace records this expected fixture state.",
                }
            ],
            "absence_reason": None,
        },
        software_requirements=[
            {
                "name": "ExampleCAD",
                "category": "desktop_application",
                "required": True,
                "version": "2026",
                "license": "proprietary",
                "availability": "unavailable",
                "redistributable": False,
                "provenance": {
                    "kind": "trace_turn",
                    "turn_ids": ["trajectory/turn/1", "trajectory/turn/2"],
                    "uri": None,
                    "revision": None,
                    "source_id": None,
                },
                "notes": "The workflow requires its native file format and runtime.",
            }
        ],
    )

    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "no_candidate")

    assert code == 0, result
    summary = json.loads((task_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["candidate"]["ground_truth"]["availability"] == "available"
    assert summary["candidate"]["ground_truth"]["artifacts"][0]["kind"] == "expected_output"
    assert summary["candidate"]["software_requirements"][0]["license"] == "proprietary"
    markdown = (task_dir / "summary.md").read_text(encoding="utf-8")
    assert "Retained artifacts: 1" in markdown
    assert "ExampleCAD (desktop_application)" in markdown
    assert "license=proprietary" in markdown
    assert "availability=unavailable" in markdown


@pytest.mark.parametrize("state_basis", ["recorded", "reconstructed"])
def test_candidate_rejects_required_unavailable_software(tmp_path: Path, state_basis: str) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(
        task_dir,
        state_basis=state_basis,
        software_requirements=[
            {
                "name": "ExampleCAD",
                "category": "desktop_application",
                "required": True,
                "version": None,
                "license": "commercial",
                "availability": "unavailable",
                "redistributable": False,
                "provenance": {
                    "kind": "trace_turn",
                    "turn_ids": ["trajectory/turn/1"],
                    "uri": None,
                    "revision": None,
                    "source_id": None,
                },
                "notes": "No licensed runtime is available in the task environment.",
            }
        ],
    )

    code, result = _run(
        "finalize",
        "--task-dir",
        str(task_dir),
        "--status",
        "candidate",
    )

    assert code == 1
    assert "candidate requires unavailable software: ExampleCAD" in result["error"]


def _software(*, required: bool, availability: str) -> dict[str, Any]:
    return {
        "name": "ExampleRuntime",
        "category": "cli",
        "required": required,
        "version": None,
        "license": "open_source",
        "availability": availability,
        "redistributable": True,
        "provenance": {
            "kind": "trace_turn",
            "turn_ids": ["trajectory/turn/1"],
            "uri": None,
            "revision": None,
            "source_id": None,
        },
        "notes": "Runtime availability recorded from the task evidence.",
    }


@pytest.mark.parametrize(
    "required,availability,nop_reward,record_validation,expected",
    [
        (True, "unknown", 0.0, True, "unproven"),
        (False, "unknown", 0.0, True, "ready"),
        (True, "available", 0.0, True, "ready"),
        (True, "installable", 0.0, True, "ready"),
        (True, "unknown", 1.0, True, "failed"),
        (True, "unknown", 0.0, False, "unproven"),
    ],
)
def test_software_availability_gates_readiness(
    tmp_path: Path, required: bool, availability: str, nop_reward: float, record_validation: bool, expected: str
) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir, software_requirements=[_software(required=required, availability=availability)])
    _ready_environment(task_dir, nop_reward=nop_reward, record_validation=record_validation)
    _review_privacy(task_dir)
    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate", "--human-reviewed")
    assert code == 0, result
    assert result["environment_status"] == expected
    code, result = _run("check", "--task-dir", str(task_dir))
    assert code == 0, result
    _review_publication(task_dir)
    output = tmp_path / "product"
    code, result = _run("export", "--task-dir", str(task_dir), "--output-dir", str(output))
    assert code == 0, result
    assert json.loads((output / "result.json").read_text())["environment"]["status"] == expected


def test_check_rejects_ready_claim_with_unknown_required_software(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir, software_requirements=[_software(required=True, availability="unknown")])
    _ready_environment(task_dir)
    _review_privacy(task_dir)
    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate", "--human-reviewed")
    assert code == 0, result
    summary_path = task_dir / "summary.json"
    summary = json.loads(summary_path.read_text())
    summary["environment"]["status"] = "ready"
    _write_json(summary_path, summary)
    markdown = task_dir / "summary.md"
    markdown.write_text(markdown.read_text().replace("Environment: `unproven`", "Environment: `ready`"))
    code, result = _run("check", "--task-dir", str(task_dir))
    assert code == 1
    assert any("software" in error for error in result["errors"])
    code, result = _run("prepare-publication", "--task-dir", str(task_dir))
    assert code == 1
    assert "software" in result["error"]


def test_ground_truth_digest_must_match_retained_artifact(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    expected = task_dir / "private" / "ground-truth" / "expected.json"
    _write_json(expected, {"fixture": "repaired"})
    expected.chmod(0o600)
    _candidate(
        task_dir,
        status="no_candidate",
        ground_truth={
            "availability": "available",
            "use": "verification",
            "artifacts": [
                {
                    "kind": "expected_output",
                    "path": "private/ground-truth/expected.json",
                    "sha256": f"sha256:{'0' * 64}",
                    "provenance": {
                        "kind": "trace_turn",
                        "turn_ids": ["trajectory/turn/2"],
                        "uri": None,
                        "revision": None,
                        "source_id": None,
                    },
                    "notes": "The trace records this expected fixture state.",
                }
            ],
            "absence_reason": None,
        },
    )

    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "no_candidate")

    assert code == 1
    assert "sha256 does not match the retained artifact" in result["error"]


def test_ground_truth_path_cannot_escape_private_directory(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    outside = task_dir / "private" / "outside.json"
    _write_json(outside, {"fixture": "repaired"})
    outside.chmod(0o600)
    _candidate(
        task_dir,
        status="no_candidate",
        ground_truth={
            "availability": "available",
            "use": "verification",
            "artifacts": [
                {
                    "kind": "expected_output",
                    "path": "private/ground-truth/../outside.json",
                    "sha256": f"sha256:{hashlib.sha256(outside.read_bytes()).hexdigest()}",
                    "provenance": {
                        "kind": "trace_turn",
                        "turn_ids": ["trajectory/turn/2"],
                        "uri": None,
                        "revision": None,
                        "source_id": None,
                    },
                    "notes": "The trace records this expected fixture state.",
                }
            ],
            "absence_reason": None,
        },
    )

    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "no_candidate")

    assert code == 1
    assert "path escapes private/ground-truth/" in result["error"]


def test_ready_candidate_requires_privacy_review_and_both_harbor_arms(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir)

    code, result = _run(
        "finalize",
        "--task-dir",
        str(task_dir),
        "--status",
        "candidate",
    )
    assert code == 1
    assert "review-privacy" in result["error"]

    _review_privacy(task_dir, reviewer_kind="human")
    code, result = _run(
        "finalize",
        "--task-dir",
        str(task_dir),
        "--status",
        "candidate",
        "--human-reviewed",
        "--worked-well",
        "NOP and Oracle produced the required rewards.",
    )

    assert code == 0, result
    summary = json.loads((task_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["status"] == "candidate"
    assert summary["environment"] == {
        "path": "task",
        "status": "ready",
        "technical_status": "passed",
        "review_status": "human_reviewed",
        "validation": "validation.json",
        "verifier_environment_mode": "separate",
        "isolation_status": "isolated",
        "qualification": "passed",
    }
    assert summary["privacy"]["contextual_review_complete"] is True
    code, check = _run("check", "--task-dir", str(task_dir))
    assert code == 0, check


def test_ready_candidate_rejects_wrong_arm_reward(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir)
    validation_path = task_dir / "validation.json"
    validation = json.loads(validation_path.read_text(encoding="utf-8"))
    validation["runs"]["nop"][0]["reward"] = 1
    _write_json(validation_path, validation)
    _review_privacy(task_dir)

    code, result = _run(
        "finalize",
        "--task-dir",
        str(task_dir),
        "--status",
        "candidate",
    )

    assert code == 1
    assert "differs from the retained Harbor result evidence" in result["error"]


def test_ready_candidate_requires_reviewer_facing_readme(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir)
    _review_privacy(task_dir)
    (task_dir / "task" / "README.md").unlink()

    code, result = _run(
        "finalize",
        "--task-dir",
        str(task_dir),
        "--status",
        "candidate",
    )

    assert code == 1
    assert "candidate environment is missing: task/README.md" in result["error"]


def test_ready_candidate_requires_substantive_readme_sections(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir)
    _review_privacy(task_dir)
    readme = task_dir / "task" / "README.md"
    readme.write_text(
        readme.read_text(encoding="utf-8").replace(
            "The test checks the resulting fixture state without inspecting the agent's implementation.", ""
        ),
        encoding="utf-8",
    )

    code, result = _run(
        "finalize",
        "--task-dir",
        str(task_dir),
        "--status",
        "candidate",
    )

    assert code == 1
    assert "Verification explanation" in result["error"]


def test_reproducibility_records_complete_task_tree_and_portability(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_static_environment(task_dir)

    report = json.loads((task_dir / "reproducibility.json").read_text(encoding="utf-8"))

    assert report["schema"] == "nemo.eval_author.trace_environment_reproducibility.v3"
    assert report["task_tree_sha256"].startswith("sha256:")
    assert report["file_count"] == 9
    assert report["portability"]["state"] == "image_pinned_recipe"
    assert report["portability"]["dependency_closure"] == "unverified"
    assert report["network"] == {"agent": "no-network", "verifier": "no-network"}
    assert report["contamination"]["passed"] is True


def test_reproducibility_digest_covers_executable_bits(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_static_environment(task_dir)
    _review_privacy(task_dir)
    solve = task_dir / "task" / "solution" / "solve.sh"
    solve.chmod(solve.stat().st_mode | stat.S_IXUSR)

    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate")

    assert code == 1
    assert "reproducibility.json differs from the current task tree" in result["error"]


def test_reproducibility_retains_failed_contamination_evidence(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_static_environment(task_dir)
    target = task_dir / "task/environment/.git/config"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text('[remote "origin"]\n', encoding="utf-8")
    (task_dir / "reproducibility.json").unlink()

    code, result = _run("record-reproducibility", "--task-dir", str(task_dir))

    assert code == 1
    assert result["contamination_findings"] == 1
    report = json.loads((task_dir / "reproducibility.json").read_text(encoding="utf-8"))
    assert report["contamination"]["passed"] is False
    assert report["contamination"]["findings"][0]["code"] == "git_metadata_in_agent_context"


def test_candidate_requires_no_network_agent_environment(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_static_environment(task_dir)
    task_toml = task_dir / "task" / "task.toml"
    task_toml.write_text(
        task_toml.read_text(encoding="utf-8").replace(
            '[environment]\nnetwork_mode = "no-network"', '[environment]\nnetwork_mode = "public"'
        ),
        encoding="utf-8",
    )
    _review_privacy(task_dir)

    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate")

    assert code == 1
    assert "[environment].network_mode must be no-network" in result["error"]


def test_reproducibility_rejects_solution_file_in_agent_context(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_static_environment(task_dir)
    (task_dir / "task" / "environment" / "answer.sh").write_bytes(
        (task_dir / "task" / "solution" / "solve.sh").read_bytes()
    )
    (task_dir / "reproducibility.json").unlink()

    code, result = _run("record-reproducibility", "--task-dir", str(task_dir))

    assert code == 1
    assert result["contamination_findings"] == 1
    report = json.loads((task_dir / "reproducibility.json").read_text(encoding="utf-8"))
    assert report["contamination"]["findings"][0]["code"] == "solution_in_agent_context"


def test_validation_requires_independent_repeat_and_negative_jobs(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir, record_validation=False)

    code, result = _run(
        "record-validation",
        "--task-dir",
        str(task_dir),
        "--nop-job-dir",
        "private/jobs/nop-1",
        "--oracle-job-dir",
        "private/jobs/oracle-1",
        "--negative-job-dir",
        "private/jobs/negative-1",
        "--harbor-version",
        "0.21.0",
    )

    assert code == 1
    assert "at least 2 independent nop Harbor jobs" in result["error"]


def test_validation_requires_distinct_harbor_job_ids(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir, record_validation=False)
    duplicate = task_dir / "private" / "jobs" / "nop-2" / "task__trial" / "result.json"
    payload = json.loads(duplicate.read_text(encoding="utf-8"))
    payload["config"]["job_id"] = "job-1"
    _write_json(duplicate, payload)

    code, result = _record_existing_jobs(task_dir)

    assert code == 1
    assert "config.job_id values must be distinct" in result["error"]


def test_check_detects_changed_safe_evidence(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir, status="no_candidate")
    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "no_candidate")
    assert code == 0, result
    with (task_dir / "safe" / "trace.json").open("a", encoding="utf-8") as stream:
        stream.write("\n")

    code, result = _run("check", "--task-dir", str(task_dir))

    assert code == 1
    assert result["valid"] is False
    assert "safe_path is missing or its digest changed" in result["errors"]


def test_prepare_narrowly_repairs_provider_redaction_quote(tmp_path: Path) -> None:
    root = tmp_path / ".eval-author" / ".working" / "trace-environments"
    code, result = _run("init", "--root", str(root), "--task-id", "repair-quote")
    assert code == 0, result
    source = tmp_path / "broken.atif.json"
    source.write_text(
        '{"schema_version":"ATIF-v1.7","agent":{"name":"agent","version":"1.0"},"steps":'
        '[{"step_id":1,"source":"user","message":"prefix \\"PASSWORD=<redacted>" suffix"}]}',
        encoding="utf-8",
    )

    code, result = _prepare(Path(result["task_dir"]), source)

    assert code == 0, result
    assert result["normalization_count"] == 1
    task_dir = root / "repair-quote"
    summary = json.loads((task_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["source"]["normalizations"][0]["kind"] == "escape_provider_redaction_placeholder_quote"
    assert (task_dir / "private" / "source.atif.json").read_bytes() == source.read_bytes()
    canonical = json.loads((task_dir / "private" / "canonical.trace.json").read_text(encoding="utf-8"))
    assert [loss["code"] for loss in canonical["losses"]] == ["provider_redaction_quote_escaped"]
    assert _turns(canonical)["trajectory/turn/1"]["content"] == 'prefix "PASSWORD=<redacted>" suffix'
    assert str(tmp_path) not in json.dumps(_safe_trace(task_dir))


def test_prepare_bounds_string_encoded_images_and_audits_context(tmp_path: Path) -> None:
    root = tmp_path / ".eval-author" / ".working" / "trace-environments"
    code, result = _run("init", "--root", str(root), "--task-id", "bound-image")
    assert code == 0, result
    task_dir = Path(result["task_dir"])
    source = tmp_path / "image.atif.json"
    payload = _atif()
    payload["steps"][0]["message"] = [
        {
            "type": "text",
            "text": "Use https://api.example.test/path for Example Labs at 123 Main Street and John Smith.",
        },
        {"type": "image", "source": {"media_type": "image/png", "path": "screen.png"}},
    ]
    # Encoded image bytes are not valid in ATIF image sources, but can hide in free-form strings.
    payload["steps"][1]["observation"]["results"][0]["content"] = (
        'before {"type":"image","source":{"type":"base64","media_type":"image/png","data":"DATA"}} after'
    )
    payload["steps"][1]["message"] = "Call service.default.svc.cluster.local"
    _write_json(source, payload)

    code, result = _prepare(task_dir, source)

    assert code == 0, result
    assert result["images_omitted"] == 2
    canonical = json.loads((task_dir / "private" / "canonical.trace.json").read_text(encoding="utf-8"))
    tool = "trajectory/step/2/tool/0"
    assert _spans(canonical)[tool]["tool_call"]["results"][0]["content"] == [
        {"type": "text", "text": "before "},
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": ""}},
        {"type": "text", "text": " after"},
    ]
    assert "image_data_omitted" in [loss["code"] for loss in canonical["losses"]]
    summary = json.loads((task_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["source"]["normalizations"] == [
        {
            "kind": "bound_stringified_image_observations",
            "count": 1,
            "omitted_encoded_characters": 4,
            "metadata_field_count": 1,
            "metadata_omitted_characters": 4,
        }
    ]
    safe = _safe_trace(task_dir)
    assert _turns(safe)["trajectory/turn/1"]["content"][1] == {"type": "text", "text": "[image omitted]"}
    assert _spans(safe)[tool]["tool_call"]["results"][0]["content"][1] == {"type": "text", "text": "[image omitted]"}
    safe_text = (task_dir / "safe" / "trace.json").read_text(encoding="utf-8")
    assert "svc.cluster.local" not in safe_text
    assert "screen.png" not in safe_text
    audit = json.loads((task_dir / "private" / "privacy-audit.json").read_text(encoding="utf-8"))
    assert audit["url_hosts"] == ["api.example.test"]
    assert {finding["kind"] for finding in audit["candidate_findings"]} >= {
        "organization",
        "person_name",
        "street_address",
    }


@pytest.mark.parametrize("encoded_size", [12, 100_001])
@pytest.mark.parametrize("location", ["observation", "text_part", "extra", "message"])
def test_prepare_omits_repeated_image_metadata_without_losing_prose(
    tmp_path: Path, encoded_size: int, location: str
) -> None:
    code, initialized = _run(
        "init", "--root", str(tmp_path / ".eval-author/.working/trace-environments"), "--task-id", "image-metadata"
    )
    assert code == 0, initialized
    task_dir = Path(initialized["task_dir"])
    payload = _atif()
    metadata = {"type": "image", "file": {"base64": "A" * encoded_size, "caption": "synthetic diagram"}}
    embedded = "before [metadata] " + json.dumps(metadata) + " after"
    step = payload["steps"][1]
    result = step["observation"]["results"][0]
    if location == "observation":
        result["content"] = embedded
    elif location == "text_part":
        result["content"] = [{"type": "text", "text": embedded}]
    elif location == "extra":
        result["extra"] = {"image_metadata": metadata}
    else:
        step["message"] = embedded
    source = tmp_path / "source.atif.json"
    _write_json(source, payload)
    code, report = _prepare(task_dir, source)
    assert code == 0, report
    assert (task_dir / "private/source.atif.json").read_bytes() == source.read_bytes()
    for artifact in ("private/canonical.trace.json", "safe/trace.json"):
        text = (task_dir / artifact).read_text()
        assert "A" * encoded_size not in text
        assert "synthetic diagram" in text
        if location != "extra":
            assert "before [metadata]" in text and " after" in text
    summary = json.loads((task_dir / "summary.json").read_text())
    operation = summary["source"]["normalizations"][0]
    # Compass copies tool results and step text into more than one place in the
    # dumped Trace; every occurrence is bounded and counted.
    occurrences = 1 if location == "extra" else 2
    assert operation["metadata_field_count"] == occurrences
    assert operation["metadata_omitted_characters"] == occurrences * encoded_size


@pytest.mark.parametrize("metadata_type", [{"kind": "record"}, ["image", "base64"], None, 42, True])
@pytest.mark.parametrize("image_media_type", [False, True])
def test_prepare_handles_non_string_metadata_type(
    tmp_path: Path, metadata_type: object, image_media_type: bool
) -> None:
    code, initialized = _run(
        "init", "--root", str(tmp_path / ".eval-author/.working/trace-environments"), "--task-id", "structured-metadata"
    )
    assert code == 0, initialized
    task_dir = Path(initialized["task_dir"])
    payload = _atif()
    metadata = {
        "type": metadata_type,
        "data": "synthetic payload",
        "children": [{"type": "image", "source": {"type": "base64", "data": "ENCODED"}}],
    }
    if image_media_type:
        metadata["media_type"] = "image/png"
    payload["extra"] = {"nested": [metadata]}
    source = tmp_path / "source.atif.json"
    _write_json(source, payload)

    code, result = _prepare(task_dir, source)

    assert code == 0, result
    assert (task_dir / "private/source.atif.json").read_bytes() == source.read_bytes()
    for relative in ("private/canonical.trace.json", "safe/trace.json"):
        # ATIF trajectory extra is carried on the root AGENT span's run record.
        actual = json.loads((task_dir / relative).read_text())["root_spans"][0]["run"]["extra"]["nested"][0]
        assert actual["type"] == metadata_type
        assert actual["data"] == ("" if image_media_type else "synthetic payload")
        if relative == "private/canonical.trace.json":
            assert actual["children"][0]["source"]["data"] == ""
        else:
            assert actual["children"][0] == {"type": "text", "text": "[image omitted]"}
            assert "ENCODED" not in json.dumps(actual)


def test_shared_verifier_is_rejected(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_static_environment(task_dir, mode="shared")
    _review_privacy(task_dir, reviewer_kind="human")

    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate", "--human-reviewed")

    assert code == 1
    assert "must explicitly set [verifier].environment_mode to separate" in result["error"]


def test_candidate_requires_explicit_verifier_environment_mode(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_static_environment(task_dir)
    task_toml = task_dir / "task" / "task.toml"
    task_toml.write_text(
        task_toml.read_text(encoding="utf-8").replace('environment_mode = "separate"\n', ""),
        encoding="utf-8",
    )
    _review_privacy(task_dir)

    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate")

    assert code == 1
    assert "must explicitly set [verifier].environment_mode to separate" in result["error"]


def test_candidate_requires_explicit_verifier_environment(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_static_environment(task_dir)
    task_toml = task_dir / "task" / "task.toml"
    task_toml.write_text(
        task_toml.read_text(encoding="utf-8").replace(
            '\n[verifier.environment]\nnetwork_mode = "no-network"\n',
            "\n",
        ),
        encoding="utf-8",
    )
    _review_privacy(task_dir)

    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate")

    assert code == 1
    assert "must contain an explicit [verifier.environment] table" in result["error"]


def test_verifier_environment_must_be_no_network(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_static_environment(task_dir)
    task_toml = task_dir / "task" / "task.toml"
    task_toml.write_text(
        task_toml.read_text(encoding="utf-8").replace(
            '[verifier.environment]\nnetwork_mode = "no-network"\n',
            '[verifier.environment]\nnetwork_mode = "public"\n',
        ),
        encoding="utf-8",
    )
    _review_privacy(task_dir)

    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate")

    assert code == 1
    assert "[verifier.environment].network_mode must be no-network" in result["error"]


def test_separate_verifier_can_inherit_image_without_tests_dockerfile(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_static_environment(task_dir)
    (task_dir / "task" / "tests" / "Dockerfile").unlink()
    _record_reproducibility(task_dir)
    _review_privacy(task_dir)

    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate")

    assert code == 0, result
    summary = json.loads((task_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["environment"]["status"] == "unproven"
    assert summary["environment"]["isolation_status"] == "isolated"


def test_step_verifier_cannot_override_separate_mode(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_static_environment(task_dir)
    task_toml = task_dir / "task" / "task.toml"
    task_toml.write_text(
        task_toml.read_text(encoding="utf-8")
        + '\n[[steps]]\nname = "grade"\n[steps.verifier]\nenvironment_mode = "shared"\n',
        encoding="utf-8",
    )
    _review_privacy(task_dir)

    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate")

    assert code == 1
    assert "step 1 verifier must not override separate mode" in result["error"]


def test_step_verifier_environment_must_be_no_network(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_static_environment(task_dir)
    task_toml = task_dir / "task" / "task.toml"
    task_toml.write_text(
        task_toml.read_text(encoding="utf-8")
        + '\n[[steps]]\nname = "grade"\n[steps.verifier.environment]\nnetwork_mode = "public"\n',
        encoding="utf-8",
    )
    _review_privacy(task_dir)

    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate")

    assert code == 1
    assert "[steps.verifier.environment] for step 1 must set network_mode to no-network" in result["error"]


def test_step_can_define_a_separate_no_network_verifier_environment(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_static_environment(task_dir)
    task_toml = task_dir / "task" / "task.toml"
    task_toml.write_text(
        task_toml.read_text(encoding="utf-8")
        + '\n[[steps]]\nname = "grade"\n[steps.verifier]\nenvironment_mode = "separate"\n'
        + '[steps.verifier.environment]\nnetwork_mode = "no-network"\n',
        encoding="utf-8",
    )
    _record_reproducibility(task_dir)
    _review_privacy(task_dir)

    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate")

    assert code == 0, result
    summary = json.loads((task_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["environment"]["status"] == "unproven"
    assert summary["environment"]["isolation_status"] == "isolated"


def test_failed_harbor_proof_is_validated_and_attached(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir, oracle_reward=0.0, oracle_exception={"type": "RuntimeError"})
    _review_privacy(task_dir)

    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate")

    assert code == 0, result
    summary = json.loads((task_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["environment"]["status"] == "failed"
    assert summary["environment"]["technical_status"] == "failed"
    assert summary["environment"]["validation"] == "validation.json"
    code, check = _run("check", "--task-dir", str(task_dir))
    assert code == 0, check


def test_export_uses_a_strict_publication_whitelist(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir)
    _review_privacy(task_dir, reviewer_kind="human")
    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate", "--human-reviewed")
    assert code == 0, result
    output = tmp_path / "product"

    _review_publication(task_dir)
    code, result = _run("export", "--task-dir", str(task_dir), "--output-dir", str(output))

    assert code == 0, result
    assert (output / "candidate.json").is_file()
    assert (output / "reproducibility.json").is_file()
    assert (output / "result.json").is_file()
    assert (output / "task").is_dir()
    assert not (output / "validation.json").exists()
    assert not (output / "safe").exists()
    assert not (output / "private").exists()
    product = json.loads((output / "result.json").read_text(encoding="utf-8"))
    assert product["schema"] == _TRACE_ENVIRONMENT.EXPORT_SCHEMA == "nemo.eval_author.trace_environment_product.v5"
    assert product["candidate_evidence_turns"] == ["trajectory/turn/1", "trajectory/turn/2"]
    exported_candidate = json.loads((output / "candidate.json").read_text(encoding="utf-8"))
    assert exported_candidate["decision_basis"] == "safe_trace_only"
    assert product["reproducibility"]["contamination_passed"] is True
    assert product["technical_validation"]["minimum_runs"] == {
        "negative": 1,
        "nop": 2,
        "oracle": 2,
        "copy": 0,
        "alternative": 1,
        "bypass": 0,
    }
    assert product["technical_validation"]["distinct_jobs"] is True
    assert product["technical_validation"]["container_freshness"] == "unverified"
    assert "fresh_jobs" not in product["technical_validation"]
    assert product["reproducibility"]["dependency_closure"] == "unverified"


def test_candidate_publication_includes_rerun_readme_without_companion_files(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir, record_validation=False)
    _review_privacy(task_dir)
    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate")
    assert code == 0, result
    readme = b"# Rerun the generated evaluation\n\nRun from this directory: `harbor run -p task -a oracle`.\n"
    (task_dir / "README.md").write_bytes(readme)
    (task_dir / "run-private.yaml").write_text("agent_config: private-only\n")
    (task_dir / "private/run-notes.md").write_text("Private setup notes.\n")

    preview = _review_publication(task_dir)
    preview_dir = Path(preview["preview_dir"])
    assert (preview_dir / "README.md").read_bytes() == readme
    assert not (preview_dir / "run-private.yaml").exists()
    assert not (preview_dir / "private").exists()
    output = tmp_path / "product"
    code, result = _run("export", "--task-dir", str(task_dir), "--output-dir", str(output))

    assert code == 0, result
    assert "README.md" in result["files"]
    assert (output / "README.md").read_bytes() == readme
    assert not (output / "run-private.yaml").exists()
    assert not (output / "private").exists()


@pytest.mark.parametrize("source_kind", ["directory", "symlink", "dangling_symlink"])
def test_candidate_publication_requires_a_regular_rerun_readme(tmp_path: Path, source_kind: str) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir, record_validation=False)
    _review_privacy(task_dir)
    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate")
    assert code == 0, result
    readme = task_dir / "README.md"
    if source_kind == "directory":
        readme.mkdir()
    else:
        readme.symlink_to(task_dir / "private" / ("source.atif.json" if source_kind == "symlink" else "missing.md"))

    code, result = _run("prepare-publication", "--task-dir", str(task_dir))

    assert code == 1
    assert "publication source must be a regular file" in result["error"]
    assert not (task_dir / "private/publication-review.json").exists()


@pytest.mark.parametrize("status", ["candidate", "no_candidate"])
def test_export_requires_publication_review_even_after_trace_review(tmp_path: Path, status: str) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir, status=status)
    if status == "candidate":
        _ready_environment(task_dir, record_validation=False)
    _review_privacy(task_dir)
    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", status)
    assert code == 0, result
    output = tmp_path / "product"
    code, result = _run("export", "--task-dir", str(task_dir), "--output-dir", str(output))
    assert code == 1
    assert "review-publication" in result["error"]
    assert not output.exists()


@pytest.mark.parametrize("reviewer_kind", ["agent", "human"])
def test_no_candidate_publication_reviews_exact_product(tmp_path: Path, reviewer_kind: str) -> None:
    task_dir, _ = _workspace(tmp_path, image_only=True)
    _candidate(task_dir, status="no_candidate")
    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "no_candidate")
    assert code == 0, result
    (task_dir / "README.md").write_text("Private notes for a rejected candidate.\n")
    preview = _review_publication(task_dir, reviewer_kind=reviewer_kind)
    preview_dir = Path(preview["preview_dir"])
    assert preview["file_count"] == 2
    assert stat.S_IMODE(preview_dir.stat().st_mode) == 0o700
    receipt = task_dir / "private/publication-review.json"
    assert stat.S_IMODE(receipt.stat().st_mode) == 0o600
    assert json.loads(receipt.read_text())["reviewer_kind"] == reviewer_kind
    code, second = _run("prepare-publication", "--task-dir", str(task_dir))
    assert code == 0, second
    assert second == preview
    output = tmp_path / "product"
    code, result = _run("export", "--task-dir", str(task_dir), "--output-dir", str(output))
    assert code == 0, result
    assert result["files"] == ["candidate.json", "result.json"]
    for path in output.iterdir():
        assert path.read_bytes() == (preview_dir / path.name).read_bytes()
    product = json.loads((output / "result.json").read_text())
    assert product["status"] == "no_candidate"
    assert product["privacy"]["contextual_review_complete"] is False


@pytest.mark.parametrize(
    "change",
    ["candidate", "task", "manifest", "executable", "empty_directory", "readme", "added_readme", "removed_readme"],
)
def test_publication_review_is_invalidated_by_changed_export(tmp_path: Path, change: str) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_static_environment(task_dir)
    assert not (task_dir / "private/jobs").exists()
    assert not (task_dir / "validation.json").exists()
    _review_privacy(task_dir)
    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate")
    assert code == 0, result
    if change in {"readme", "removed_readme"}:
        (task_dir / "README.md").write_text("# Rerun this evaluation\n")
    preview = _review_publication(task_dir)
    if change in {"candidate", "manifest"}:
        path = task_dir / ("candidate.json" if change == "candidate" else "reproducibility.json")
        # Equivalent JSON still changes the exact bytes approved for publication.
        path.write_text(path.read_text() + "\n")
        if change == "candidate":
            _construction(task_dir)  # rebind the construction contract to the edited candidate
    elif change == "task":
        path = task_dir / "task/instruction.md"
        path.write_text(path.read_text() + "Keep the repair local.\n")
        _record_reproducibility(task_dir)
    elif change == "executable":
        (task_dir / "task/tests/test.sh").chmod(0o744)
        _record_reproducibility(task_dir)
    elif change in {"readme", "added_readme"}:
        (task_dir / "README.md").write_text("# Updated rerun instructions\n")
    elif change == "removed_readme":
        (task_dir / "README.md").unlink()
    else:
        (task_dir / "task/empty").mkdir()
        _record_reproducibility(task_dir)
    code, result = _run("check", "--task-dir", str(task_dir))
    assert code == 0, result
    output = tmp_path / "product"
    code, result = _run("export", "--task-dir", str(task_dir), "--output-dir", str(output))
    assert code == 1
    assert "publication review is stale" in result["error"]
    assert not output.exists()
    code, result = _run(
        "review-publication",
        "--task-dir",
        str(task_dir),
        "--preview-dir",
        preview["preview_dir"],
        "--sha256",
        preview["sha256"],
        "--reviewer-kind",
        "agent",
        "--note",
        "Old preview",
    )
    assert code == 1
    assert "preview is stale" in result["error"]
    updated = _review_publication(task_dir)
    assert updated["sha256"] != preview["sha256"]
    assert Path(preview["preview_dir"]).is_dir()
    code, result = _run("export", "--task-dir", str(task_dir), "--output-dir", str(output))
    assert code == 0, result


def test_publication_review_binds_derived_result_json(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir, status="no_candidate")
    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "no_candidate")
    assert code == 0, result
    _review_publication(task_dir)
    # This changes only the public result, not candidate.json or the safe trace.
    _review_privacy(task_dir)
    code, result = _run("check", "--task-dir", str(task_dir))
    assert code == 0, result
    output = tmp_path / "product"
    code, result = _run("export", "--task-dir", str(task_dir), "--output-dir", str(output))
    assert code == 1
    assert "publication review is stale" in result["error"]
    assert not output.exists()


@pytest.mark.parametrize("change", ["bytes", "mode", "symlink", "extra_file", "missing_file"])
def test_publication_review_rejects_tampered_preview(tmp_path: Path, change: str) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir, status="no_candidate")
    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "no_candidate")
    assert code == 0, result
    code, preview = _run("prepare-publication", "--task-dir", str(task_dir))
    assert code == 0, preview
    path = Path(preview["preview_dir"]) / "candidate.json"
    if change == "bytes":
        path.write_text(path.read_text() + "\n")
    elif change == "mode":
        path.chmod(0o744)
    elif change == "symlink":
        path.unlink()
        path.symlink_to(task_dir / "candidate.json")
    elif change == "extra_file":
        (path.parent / "extra.txt").write_text("Unreviewed internal project detail.")
    else:
        path.unlink()
    code, result = _run(
        "review-publication",
        "--task-dir",
        str(task_dir),
        "--preview-dir",
        preview["preview_dir"],
        "--sha256",
        preview["sha256"],
        "--reviewer-kind",
        "agent",
        "--note",
        "Changed preview",
    )
    assert code == 1
    assert "digest" in result["error"] or "symlink" in result["error"]
    assert not (task_dir / "private/publication-review.json").exists()


@pytest.mark.skipif(not hasattr(os, "setxattr"), reason="extended attributes require OS support")
@pytest.mark.parametrize("status", ["candidate", "no_candidate"])
def test_publication_omits_source_extended_attributes(tmp_path: Path, status: str) -> None:
    setxattr = getattr(os, "setxattr")
    listxattr = getattr(os, "listxattr")
    getxattr = getattr(os, "getxattr")
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir, status=status)
    if status == "candidate":
        _ready_environment(task_dir, record_validation=False)
    _review_privacy(task_dir)
    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", status)
    assert code == 0, result
    sources = [task_dir / "candidate.json"]
    if status == "candidate":
        sources.extend([task_dir / "reproducibility.json", task_dir / "task", task_dir / "task/tests/test.sh"])
    attribute = "user.fixture_note"
    for path in sources:
        setxattr(path, attribute, b"fixture metadata before review")
    preview = _review_publication(task_dir)
    preview_dir = Path(preview["preview_dir"])
    for path in sources:
        assert attribute not in listxattr(preview_dir / path.relative_to(task_dir))
        setxattr(path, attribute, b"fixture metadata changed after review")
    output = tmp_path / "product"
    code, result = _run("export", "--task-dir", str(task_dir), "--output-dir", str(output))
    assert code == 0, result
    for path in sources:
        assert getxattr(path, attribute) == b"fixture metadata changed after review"
        assert attribute not in listxattr(output / path.relative_to(task_dir))
    for path in output.rglob("*"):
        if path.is_file():
            assert path.read_bytes() == (preview_dir / path.relative_to(output)).read_bytes()


@pytest.mark.parametrize("executable_bits", [0, stat.S_IXUSR, stat.S_IXGRP, stat.S_IXOTH, 0o111])
def test_export_preserves_executable_bits_and_task_digest(tmp_path: Path, executable_bits: int) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir, record_validation=False)
    scripts = (Path("tests/test.sh"), Path("solution/solve.sh"))
    for relative in scripts:
        (task_dir / "task" / relative).chmod(0o640 | executable_bits)
    _record_reproducibility(task_dir)
    _review_privacy(task_dir)
    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate")
    assert code == 0, result
    output = tmp_path / "product"
    _review_publication(task_dir)
    code, result = _run("export", "--task-dir", str(task_dir), "--output-dir", str(output))
    assert code == 0, result

    for relative in scripts:
        exported = output / "task" / relative
        assert stat.S_IMODE(exported.stat().st_mode) == 0o644 | executable_bits
        assert exported.read_bytes() == (task_dir / "task" / relative).read_bytes()
    if executable_bits & stat.S_IXUSR:
        execution = subprocess.run([str(output / "task/tests/test.sh")], capture_output=True, check=False)
        assert execution.returncode == 0, execution.stderr

    # Independently rescan the actual exported tree through the public command.
    code, result = _run(
        "init", "--root", str(tmp_path / ".eval-author/.working/imported"), "--task-id", "imported-task"
    )
    assert code == 0, result
    imported = Path(result["task_dir"])
    shutil.copytree(output / "task", imported / "task")
    _record_reproducibility(imported)
    expected = json.loads((task_dir / "reproducibility.json").read_text())
    actual = json.loads((imported / "reproducibility.json").read_text())
    published = json.loads((output / "reproducibility.json").read_text())
    product = json.loads((output / "result.json").read_text())
    assert actual == published == expected
    assert product["reproducibility"]["task_tree_sha256"] == actual["task_tree_sha256"]


@pytest.mark.parametrize(
    "field,value", [("container_freshness", "verified"), ("distinct_jobs", False), ("fresh_jobs", True)]
)
def test_validation_rejects_unsupported_job_evidence_claims(tmp_path: Path, field: str, value: object) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir)
    path = task_dir / "validation.json"
    validation = json.loads(path.read_text())
    assert validation["distinct_jobs"] is True
    assert validation["container_freshness"] == "unverified"
    assert "fresh_jobs" not in validation
    validation[field] = value
    _write_json(path, validation)
    _review_privacy(task_dir)
    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate")
    assert code == 1
    assert "versioned contract" in result["error"]


def test_image_pinning_does_not_claim_dependency_closure(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir, record_validation=False)
    (task_dir / "task/environment/Dockerfile").write_text(
        "FROM example.invalid/runtime@sha256:" + "a" * 64 + "\nRUN pip install example-package\n"
    )
    _record_reproducibility(task_dir)
    _review_privacy(task_dir)
    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate")
    assert code == 0, result
    output = tmp_path / "product"
    _review_publication(task_dir)
    code, result = _run("export", "--task-dir", str(task_dir), "--output-dir", str(output))
    assert code == 0, result
    manifest = json.loads((output / "reproducibility.json").read_text())
    product = json.loads((output / "result.json").read_text())
    assert manifest["portability"]["state"] == "image_pinned_recipe"
    assert manifest["portability"]["dependency_closure"] == "unverified"
    assert product["reproducibility"]["portability_state"] == "image_pinned_recipe"
    assert product["reproducibility"]["dependency_closure"] == "unverified"


def test_batch_prepare_is_resumable_and_reports_full_denominator(tmp_path: Path) -> None:
    source_one = tmp_path / "one.json"
    source_two = tmp_path / "two.json"
    _write_json(source_one, _atif())
    _write_json(source_two, _atif())
    manifest = tmp_path / "manifest.json"
    _write_json(
        manifest,
        {
            "schema": _TRACE_ENVIRONMENT.BATCH_SCHEMA,
            "members": [
                {"task_id": "task-one", "source": "one.json", "source_kind": "atif"},
                {"task_id": "task-two", "source": "two.json", "source_kind": "atif"},
            ],
        },
    )
    root = tmp_path / ".eval-author" / ".working" / "trace-environments"

    code, first = _run("batch-prepare", "--root", str(root), "--manifest", str(manifest))
    assert code == 0, first
    assert first["denominator"] == 2
    assert first["counts"] == {"prepared": 2}
    code, second = _run("batch-prepare", "--root", str(root), "--manifest", str(manifest))
    assert code == 0, second
    assert second["counts"] == {"existing": 2}
    code, status = _run("batch-status", "--root", str(root), "--manifest", str(manifest))
    assert code == 0, status
    assert status["denominator"] == 2
    assert status["counts"] == {"pending_prepared": 2}


def test_batch_status_reports_malformed_workspace_without_aborting(tmp_path: Path) -> None:
    source_one = tmp_path / "one.json"
    source_two = tmp_path / "two.json"
    _write_json(source_one, _atif())
    _write_json(source_two, _atif())
    manifest = tmp_path / "manifest.json"
    manifest_payload = {
        "schema": _TRACE_ENVIRONMENT.BATCH_SCHEMA,
        "members": [
            {"task_id": "task-one", "source": "one.json", "source_kind": "atif"},
            {"task_id": "task-two", "source": "two.json", "source_kind": "atif"},
        ],
    }
    _write_json(manifest, manifest_payload)
    root = tmp_path / ".eval-author" / ".working" / "trace-environments"
    code, prepared = _run("batch-prepare", "--root", str(root), "--manifest", str(manifest))
    assert code == 0, prepared
    malformed_summary = root / "task-two" / "summary.json"
    summary = json.loads(malformed_summary.read_text(encoding="utf-8"))
    summary["unexpected"] = True
    _write_json(malformed_summary, summary)
    manifest_payload["members"].append({"task_id": "task-three", "source": "missing.json", "source_kind": "atif"})
    _write_json(manifest, manifest_payload)

    code, status = _run("batch-status", "--root", str(root), "--manifest", str(manifest))

    assert code == 1, status
    assert status["denominator"] == 3
    assert status["counts"] == {"invalid": 1, "missing": 1, "pending_prepared": 1}
    assert status["valid"] is False
    assert status["members"] == [
        {"task_id": "task-one", "status": "pending_prepared", "qualification": "not_run", "qualified": False},
        {
            "task_id": "task-two",
            "status": "invalid",
            "error": "summary fields do not match the versioned contract",
        },
        {"task_id": "task-three", "status": "missing"},
    ]


@pytest.mark.parametrize(
    "field",
    [
        "status",
        "source.kind",
        "privacy.reviewer_kind",
        "environment.status",
        "environment.technical_status",
        "environment.review_status",
        "environment.validation",
        "environment.verifier_environment_mode",
        "environment.isolation_status",
    ],
)
@pytest.mark.parametrize("bad_value", [[], {}])
def test_batch_status_contains_invalid_enum_types(tmp_path: Path, field: str, bad_value: object) -> None:
    task_dir, source = _workspace(tmp_path)
    path = task_dir / "summary.json"
    summary = json.loads(path.read_text())
    target = summary
    keys = field.split(".")
    for key in keys[:-1]:
        target = target[key]
    target[keys[-1]] = bad_value
    _write_json(path, summary)
    code, result = _run("init", "--root", str(task_dir.parent), "--task-id", "healthy")
    assert code == 0, result
    manifest = tmp_path / "batch.json"
    _write_json(
        manifest,
        {
            "schema": _TRACE_ENVIRONMENT.BATCH_SCHEMA,
            "members": [
                {"task_id": name, "source": str(source), "source_kind": "atif"}
                for name in (task_dir.name, "healthy", "missing")
            ],
        },
    )
    code, report = _run("batch-status", "--root", str(task_dir.parent), "--manifest", str(manifest))
    assert code == 1
    assert report["denominator"] == 3
    assert report["valid"] is False
    assert report["counts"] == {"invalid": 1, "pending_unprepared": 1, "missing": 1}
    assert [row["task_id"] for row in report["members"]] == [task_dir.name, "healthy", "missing"]


def _record_existing_jobs(task_dir: Path, *extra: str) -> tuple[int, dict[str, Any]]:
    args = []
    for arm, count in (("nop", 2), ("oracle", 2), ("negative", 1), ("alternative", 1)):
        for index in range(1, count + 1):
            args.extend([f"--{arm}-job-dir", f"private/jobs/{arm}-{index}"])
    return _run("record-validation", "--task-dir", str(task_dir), *args, *extra, "--harbor-version", "0.21.0")


@pytest.mark.parametrize("change", ["verifier", "executable", "instruction", "build_input", "new_file"])
def test_stale_jobs_cannot_prove_a_changed_task(tmp_path: Path, change: str) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_environment(task_dir, record_validation=False)
    verifier = task_dir / "task/tests/test.sh"
    if change == "verifier":
        verifier.write_text("#!/bin/sh\nexit 99\n")
    elif change == "executable":
        verifier.chmod(verifier.stat().st_mode ^ stat.S_IXUSR)
    elif change == "instruction":
        (task_dir / "task/instruction.md").write_text("Repair a different fixture.\n")
    elif change == "build_input":
        (task_dir / "task/environment/Dockerfile").write_text("FROM scratch\nENV FIXTURE_REVISION=2\n")
    else:
        (task_dir / "task/environment/input.txt").write_text("New initial state.\n")
    _record_reproducibility(task_dir)
    code, result = _record_existing_jobs(task_dir)
    assert code == 1
    assert "pre-run task snapshot differs" in result["error"]
    assert not (task_dir / "validation.json").exists()


def test_results_must_match_current_harbor_checksum(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_environment(task_dir, record_validation=False)
    for path in (task_dir / "private/jobs").glob("*/task__*/result.json"):
        result = json.loads(path.read_text())
        result["task_checksum"] = "f" * 64
        _write_json(path, result)
    code, result = _record_existing_jobs(task_dir)
    assert code == 1
    assert "Harbor result task checksum differs" in result["error"]


def test_run_inputs_cannot_be_attached_after_a_job_exists(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_environment(task_dir, record_validation=False)
    code, result = _run(
        "record-run-inputs", "--task-dir", str(task_dir), "--job-dir", "private/jobs/nop-1", "--arm", "nop"
    )
    assert code == 1
    assert "before Harbor creates" in result["error"]


def test_missing_pre_run_inputs_rejects_proof(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_environment(task_dir, record_validation=False)
    for path in (task_dir / "private/run-inputs").glob("*.json"):
        path.unlink()
    code, result = _record_existing_jobs(task_dir)
    assert code == 1
    assert "record-run-inputs is required" in result["error"]


_PROOF_JOBS = ("nop-1", "nop-2", "oracle-1", "oracle-2", "negative-1", "alternative-1")


def _run_inputs_path(task_dir: Path, job: str) -> Path:
    return task_dir / "private/run-inputs" / (hashlib.sha256(f"private/jobs/{job}".encode()).hexdigest() + ".json")


def _revise(task_dir: Path, change: str) -> None:
    """Change the proved task, then record the bounded repair and the new revision."""
    verifier = task_dir / "task/tests/test.sh"
    if change in ("tests", "outside_tests"):
        verifier.write_text(verifier.read_text().replace("# Fixture check:", "# Tightened fixture check:"))
    if change == "outside_tests":
        (task_dir / "task/instruction.md").write_text("Repair the fixture and keep its name.\n")
    elif change == "construction":
        path = task_dir / _TRACE_ENVIRONMENT.construction.PATH
        document = json.loads(path.read_text())
        document["probes"][0]["timeout_seconds"] = 3
        _write_json(path, document)
        (task_dir / "task/tests/qualification-probes.json").write_text(json.dumps(document["probes"]))
    code, result = _run(
        "record-repair",
        "--task-dir",
        str(task_dir),
        "--reason-code",
        "verifier_defect",
        "--note",
        "Tighten the fixture check after reviewing the retained jobs.",
    )
    assert code == 0, result
    _record_reproducibility(task_dir)


def _regrade(task_dir: Path, source: str, name: str) -> tuple[int, dict[str, Any]]:
    """Record regrade inputs and write a synthetic Harbor result for the source agent run."""
    code, result = _run(
        "record-regrade-inputs",
        "--task-dir",
        str(task_dir),
        "--source-job-dir",
        f"private/jobs/{source}",
        "--job-dir",
        f"private/jobs/{name}",
    )
    if code == 0:
        source_trial = task_dir / "private/jobs" / source / "task__trial"
        recorded = json.loads((source_trial / "result.json").read_text())
        trial = task_dir / "private/jobs" / name / "task__regraded"
        shutil.copytree(source_trial / "verifier", trial / "verifier")
        origin = {"action": "regrade", "type": "local", "trial_id": recorded["id"], "path": str(source_trial)}
        _write_json(
            trial / "result.json",
            {
                **recorded,
                "id": f"{name}-trial",
                "task_checksum": Task(task_dir / "task").checksum,
                "config": {**recorded["config"], "job_id": f"{name}-job", "source_trial": origin},
            },
        )
    return code, result


def _record_jobs(task_dir: Path, jobs: list[str]) -> tuple[int, dict[str, Any]]:
    args = [arg for job in jobs for arg in (f"--{job.split('-', 1)[0]}-job-dir", f"private/jobs/{job}")]
    return _run("record-validation", "--task-dir", str(task_dir), *args, "--harbor-version", "0.24.0")


@pytest.mark.parametrize("additive", [False, True])
def test_tests_only_change_is_proven_by_regrading_retained_jobs(tmp_path: Path, additive: bool) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_environment(task_dir)
    plan_path = task_dir / _TRACE_ENVIRONMENT.construction.PATH
    original_plan = plan_path.read_bytes()
    _revise(task_dir, "tests")
    if additive:
        document = json.loads(original_plan)
        negative = next(case for case in document["cases"] if case["kind"] == "negative")
        document["cases"].append({**negative, "case": "new-negative", "rationale": "Omit a different repair."})
        _write_json(plan_path, document)
    for job in _PROOF_JOBS:
        code, result = _regrade(task_dir, job, f"{job}-regraded")
        assert code == 0, result

    jobs = [f"{job}-regraded" for job in _PROOF_JOBS]
    if additive:
        source_inputs = json.loads(_run_inputs_path(task_dir, "negative-1").read_text())
        assert source_inputs["construction_snapshot"].encode() == original_plan
        source = task_dir / "private/new_negative.py"
        source.write_text("# Synthetic different incomplete repair.\n")
        code, result = _run(
            "record-run-inputs",
            "--task-dir",
            str(task_dir),
            "--job-dir",
            "private/jobs/negative-new",
            "--arm",
            "negative",
            "--control-id",
            "new-negative",
            "--control-agent",
            "new_negative:Control",
            "--control-source",
            str(source),
            "--control-rationale",
            "Omit a different repair.",
        )
        assert code == 0, result
        trial = task_dir / "private/jobs/negative-new/task__trial"
        trial.mkdir(parents=True)
        _qualification_receipt(task_dir, trial, reached=True)
        (trial / "verifier/results").write_text("fixture-repaired\tFAIL\n")
        _write_json(
            trial / "result.json",
            {
                "id": "new-negative-trial",
                "task_checksum": Task(task_dir / "task").checksum,
                "verifier_environment_mode": "separate",
                "verifier_result": {"rewards": {"reward": 0}},
                "exception_info": None,
                "config": {"job_id": "new-negative-job", "agent": {"name": "new_negative:Control"}},
            },
        )
        jobs.append("negative-new")
    code, result = _record_jobs(task_dir, jobs)

    assert code == 0 and result["passed"], result
    validation = json.loads((task_dir / "validation.json").read_text())
    runs = [run for arm_runs in validation["runs"].values() for run in arm_runs]
    assert len(runs) == len(jobs)
    for run in runs:
        if run["job_dir"] == "private/jobs/negative-new":
            assert "regrade" not in run
            continue
        regrade = run["regrade"]
        assert run["job_dir"] == regrade["source_job_dir"] + "-regraded"
        assert regrade["source_tests_tree_sha256"] != regrade["tests_tree_sha256"]
    _review_privacy(task_dir, reviewer_kind="human")
    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate", "--human-reviewed")
    assert code == 0, result
    code, check = _run("check", "--task-dir", str(task_dir))
    assert code == 0, check


@pytest.mark.parametrize(
    "change,error",
    [
        ("outside_tests", "outside tests/ changed"),
        ("construction", "construction contract changed"),
        ("unchanged", "tests/ is unchanged since the source job; cite the source job instead"),
        (
            "added_control",
            "tests/ is unchanged since the source job; construction contract changed; fresh jobs required",
        ),
    ],
)
def test_regrade_requires_a_tests_only_change(tmp_path: Path, change: str, error: str) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_environment(task_dir)
    _revise(task_dir, "unchanged" if change == "added_control" else change)
    if change == "added_control":
        plan = task_dir / _TRACE_ENVIRONMENT.construction.PATH
        document = json.loads(plan.read_text())
        negative = next(case for case in document["cases"] if case["kind"] == "negative")
        document["cases"].append({**negative, "case": "new-negative", "rationale": "Omit a different repair."})
        _write_json(plan, document)
    code, result = _regrade(task_dir, "nop-1", "nop-1-regraded")
    assert code == 1
    assert error in result["error"]
    assert not _run_inputs_path(task_dir, "nop-1-regraded").exists()


@pytest.mark.parametrize(
    "problem,error",
    [
        ("missing", "regrade source pre-run inputs must be a regular file"),
        ("legacy", "run inputs do not match the versioned contract"),
        ("regraded", "not a regraded one"),
        ("tampered", "regrade inputs differ from their source job"),
    ],
)
def test_regrade_requires_the_genuine_fresh_source_receipt(tmp_path: Path, problem: str, error: str) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_environment(task_dir)
    _revise(task_dir, "tests")
    source = _run_inputs_path(task_dir, "nop-1")
    receipt = json.loads(source.read_text())
    if problem == "regraded":
        assert _regrade(task_dir, "nop-1", "nop-1-first")[0] == 0
        code, result = _regrade(task_dir, "nop-1-first", "nop-1-regraded")
    elif problem == "tampered":
        for job in _PROOF_JOBS:
            assert _regrade(task_dir, job, f"{job}-regraded")[0] == 0
        _write_json(source, {**receipt, "task_tree_sha256": "sha256:" + "0" * 64})
        code, result = _record_jobs(task_dir, [f"{job}-regraded" for job in _PROOF_JOBS])
    else:
        if problem == "missing":
            source.unlink()
        else:
            del receipt["tests_tree_sha256"], receipt["task_tree_without_tests_sha256"]
            _write_json(source, {**receipt, "schema": "nemo.eval_author.trace_environment_run_input.v3"})
        code, result = _regrade(task_dir, "nop-1", "nop-1-regraded")
    assert code == 1 and error in result["error"]
    assert not (task_dir / "validation.json").exists()


def test_one_retained_job_backs_only_one_regraded_proof_run(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_environment(task_dir)
    _revise(task_dir, "tests")
    for job in _PROOF_JOBS:
        assert _regrade(task_dir, job, f"{job}-regraded")[0] == 0
    code, result = _regrade(task_dir, "nop-1", "nop-1-regraded")
    assert code == 1 and "fresh job name" in result["error"]
    assert _regrade(task_dir, "nop-1", "nop-1-again")[0] == 0

    code, result = _record_jobs(task_dir, ["nop-1-again", *(f"{job}-regraded" for job in _PROOF_JOBS)])

    assert code == 1 and "can back only one proof run" in result["error"]


def test_regraded_custom_control_stays_bound_to_its_declared_source(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_environment(task_dir)
    _revise(task_dir, "tests")
    for job in _PROOF_JOBS:
        assert _regrade(task_dir, job, f"{job}-regraded")[0] == 0
    (task_dir / "private/negative_agent.py").write_text("# Changed implementation\n")

    code, result = _record_jobs(task_dir, [f"{job}-regraded" for job in _PROOF_JOBS])

    assert code == 1 and "control source or recorded agent differs" in result["error"]


def test_run_input_v3_receipts_require_fresh_jobs(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_environment(task_dir, record_validation=False)
    for path in (task_dir / "private/run-inputs").glob("*.json"):
        receipt = json.loads(path.read_text())
        del receipt["tests_tree_sha256"], receipt["task_tree_without_tests_sha256"]
        _write_json(path, {**receipt, "schema": "nemo.eval_author.trace_environment_run_input.v3"})
    code, result = _record_existing_jobs(task_dir)
    assert code == 1 and "run inputs do not match the versioned contract" in result["error"], result


@pytest.mark.parametrize(
    "arm,agent",
    [
        ("nop-1", None),
        ("oracle-1", None),
        ("oracle-1", {"name": "nop"}),
        ("nop-1", {"name": "oracle"}),
        ("negative-1", {"name": "nop"}),
        ("negative-1", {"name": "oracle"}),
        ("negative-1", {"import_path": "harbor.agents.nop:NopAgent"}),
        ("negative-1", {"import_path": "other_agent:WrongControl"}),
        ("nop-1", {"name": "nop", "import_path": "other_agent:WrongControl"}),
    ],
)
def test_wrong_proof_agent_is_rejected(tmp_path: Path, arm: str, agent: object) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_environment(task_dir, record_validation=False)
    path = task_dir / f"private/jobs/{arm}/task__trial/result.json"
    result = json.loads(path.read_text())
    result["config"]["agent"] = agent
    _write_json(path, result)
    code, result = _record_existing_jobs(task_dir)
    assert code == 1
    assert "agent" in result["error"]


def test_import_path_agent_identity_is_supported(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_environment(task_dir, record_validation=False)
    identities = {
        "nop": "harbor.agents.nop:NopAgent",
        "oracle": "harbor.agents.oracle:OracleAgent",
        "negative": "negative_agent:IncompleteRepair",
        "alternative": "alternative_agent:EquivalentRepair",
    }
    for path in (task_dir / "private/jobs").glob("*/task__*/result.json"):
        arm = path.parents[1].name.rsplit("-", 1)[0]
        result = json.loads(path.read_text())
        result["config"]["agent"] = {"name": None, "import_path": identities[arm]}
        _write_json(path, result)
    code, result = _record_existing_jobs(task_dir)
    assert code == 0, result
    assert result["passed"] is True


def test_negative_source_mutation_invalidates_proof(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_environment(task_dir, record_validation=False)
    (task_dir / "private/negative_agent.py").write_text("# Changed implementation\n")
    code, result = _record_existing_jobs(task_dir)
    assert code == 1
    assert "negative control source" in result["error"]


@pytest.mark.parametrize("agent", ["nop", "oracle", "harbor.agents.nop:NopAgent", "harbor.agents.oracle:OracleAgent"])
@pytest.mark.parametrize("arm", ["negative", "copy"])
def test_builtin_agent_cannot_be_declared_control(tmp_path: Path, agent: str, arm: str) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_environment(task_dir, record_validation=False, controls=_copy_controls(["fixture-repaired"]))
    code, result = _run(
        "record-run-inputs",
        "--task-dir",
        str(task_dir),
        "--job-dir",
        f"private/jobs/new-{arm}",
        "--arm",
        arm,
        "--control-id",
        {"negative": "incomplete", "copy": "copy-only"}[arm],
        "--negative-agent",
        agent,
        "--negative-source",
        "private/negative_agent.py",
        "--negative-rationale",
        "Incomplete repair",
    )
    assert code == 1
    assert result["error"].startswith(f"{arm} control must identify")
    assert "distinct from NOP and Oracle" in result["error"]


@pytest.mark.parametrize(
    "copy_source,pinned",
    [
        ("example.invalid/tool:latest", False),
        ("example.invalid/tool@sha256:" + "a" * 64, True),
        ("builder", True),
        ("0", True),
        ("${TOOLS_IMAGE}", False),
    ],
)
def test_portability_tracks_external_copy_sources(tmp_path: Path, copy_source: str, pinned: bool) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_static_environment(task_dir)
    (task_dir / "task/environment/Dockerfile").write_text(
        f'FROM scratch AS builder\nFROM scratch\nCOPY --from="{copy_source}" /tool /tool\n'
    )
    _record_reproducibility(task_dir)
    report = json.loads((task_dir / "reproducibility.json").read_text())
    assert report["portability"]["state"] == ("image_pinned_recipe" if pinned else "local_only")
    copies = [image for image in report["portability"]["container_images"] if image["instruction"] == "copy"]
    assert len(copies) == 1
    assert copies[0]["reference"] == copy_source
    assert copies[0]["internal_stage"] == (copy_source in ("builder", "0"))


@pytest.mark.parametrize(
    "source,pinned,internal",
    [
        ("example.invalid/tool:latest", False, False),
        ("example.invalid/tool@sha256:" + "a" * 64, True, False),
        ("builder", True, True),
        ("0", True, True),
        ("${TOOLS_IMAGE}", False, False),
    ],
)
def test_portability_tracks_multiple_run_mounts(tmp_path: Path, source: str, pinned: bool, internal: bool) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_static_environment(task_dir)
    (task_dir / "task/environment/Dockerfile").write_text(
        "FROM scratch AS builder\nFROM scratch\n"
        "RUN --mount=type=bind,from=builder,target=/local \\\n"
        f"    --mount=type=bind,from={source},target=/tool true\n"
    )
    _record_reproducibility(task_dir)
    report = json.loads((task_dir / "reproducibility.json").read_text())
    assert report["portability"]["state"] == ("image_pinned_recipe" if pinned else "local_only")
    mounts = [image for image in report["portability"]["container_images"] if image["instruction"] == "run_mount"]
    assert [(item["reference"], item["internal_stage"]) for item in mounts] == [("builder", True), (source, internal)]


@pytest.mark.parametrize(
    "reference,pinned",
    [("docker/dockerfile:1", False), ("docker/dockerfile@sha256:" + "a" * 64, True), ("${FRONTEND}", False)],
)
@pytest.mark.parametrize("location", ["environment", "tests"])
def test_portability_inventories_dockerfile_frontend(
    tmp_path: Path, reference: str, pinned: bool, location: str
) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_static_environment(task_dir)
    (task_dir / f"task/{location}/Dockerfile").write_text(f"# syntax={reference}\nFROM scratch\n")
    _record_reproducibility(task_dir)
    report = json.loads((task_dir / "reproducibility.json").read_text())
    assert report["portability"]["state"] == ("image_pinned_recipe" if pinned else "local_only")
    frontends = [item for item in report["portability"]["container_images"] if item["instruction"] == "frontend"]
    assert len(frontends) == 1
    assert frontends[0]["reference"] == reference
    assert frontends[0]["immutable"] is pinned
    assert frontends[0]["internal_stage"] is False


@pytest.mark.parametrize("prefix", ["\n", "# ordinary comment\n", "FROM scratch\n"])
def test_portability_ignores_inactive_syntax_comments(tmp_path: Path, prefix: str) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_static_environment(task_dir)
    (task_dir / "task/environment/Dockerfile").write_text(prefix + "# syntax=docker/dockerfile:1\nFROM scratch\n")
    _record_reproducibility(task_dir)
    report = json.loads((task_dir / "reproducibility.json").read_text())
    assert report["portability"]["state"] == "image_pinned_recipe"
    assert not any(item["instruction"] == "frontend" for item in report["portability"]["container_images"])


@pytest.mark.parametrize(
    "location", ["environment", "verifier.environment", "steps.environment", "steps.verifier.environment"]
)
@pytest.mark.parametrize("pinned", [True, False])
def test_portability_tracks_configured_images(tmp_path: Path, location: str, pinned: bool) -> None:
    task_dir, _ = _workspace(tmp_path)
    _ready_static_environment(task_dir)
    path = task_dir / "task/task.toml"
    config = path.read_text()
    image = "example.invalid/runtime@sha256:" + "b" * 64 if pinned else "example.invalid/runtime:latest"
    if location.startswith("steps."):
        config += f'\n[[steps]]\nname = "grade"\n[{location}]\nnetwork_mode = "no-network"\ndocker_image = "{image}"\n'
    else:
        config = config.replace(f"[{location}]", f'[{location}]\ndocker_image = "{image}"')
    path.write_text(config)
    _record_reproducibility(task_dir)
    report = json.loads((task_dir / "reproducibility.json").read_text())
    expected = (
        "immutable_image" if pinned and location == "environment" else "image_pinned_recipe" if pinned else "local_only"
    )
    assert report["portability"]["state"] == expected
    assert report["portability"]["configured_images"][0]["reference"] == image


@pytest.mark.parametrize("task_id", ["Has-Caps", "has spaces", "../escape", ""])
def test_init_rejects_unsafe_task_ids(tmp_path: Path, task_id: str) -> None:
    result = subprocess.run(
        [sys.executable, str(_SCRIPT), "init", "--root", str(tmp_path / "root"), "--task-id", task_id],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0


def _adopt_probe_job(task_dir: Path, name: str, arm: str, reward: float) -> str:
    job = task_dir / "private" / "adopted" / name / "task__trial"
    job.mkdir(parents=True)
    (job / "verifier").mkdir()
    (job / "verifier" / "results").write_text(
        f"fixture-repaired\t{'PASS' if reward == 1.0 else 'FAIL'}\n", encoding="utf-8"
    )
    _write_json(
        job / "result.json",
        {
            "task_checksum": "0" * 64,
            "verifier_environment_mode": "separate",
            "verifier_result": {"rewards": {"reward": reward}},
            "exception_info": None,
            "config": {"job_id": f"probe-{name}", "agent": {"name": arm}},
        },
    )
    return str((task_dir / "private" / "adopted" / name).relative_to(task_dir))


def test_validate_task_reports_ok_for_a_compliant_task(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir)

    code, result = _run("validate-task", "--task-dir", str(task_dir))

    assert code == 0, result
    assert result["ok"] is True
    assert result["issues"] == []


def test_validate_task_collects_contract_issues_with_hints(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    task = task_dir / "task"
    (task / "environment").mkdir(parents=True)
    (task / "tests").mkdir()
    (task / "solution").mkdir()
    (task / "task.toml").write_text('[verifier]\nenvironment_mode = "shared"\n', encoding="utf-8")
    (task / "instruction.md").write_text("Repair the fixture.\n", encoding="utf-8")
    (task / "tests" / "test.sh").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    (task / "solution" / "solve.sh").write_text("#!/usr/bin/env bash\ntrue\n", encoding="utf-8")

    code, result = _run("validate-task", "--task-dir", str(task_dir))

    assert code == 1
    assert result["ok"] is False
    codes = {issue["code"] for issue in result["issues"]}
    assert "missing_required_file" in codes  # README.md
    assert "task_contract" in codes  # shared verifier fails fast; fixed files surface verifier_contract next pass
    assert "missing_check_rows" in codes
    assert all(issue["hint"] for issue in result["issues"])


def test_validate_task_flags_copyable_literals_and_syntax_only_checks(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir)
    instruction = "Repair the widget calibration fixture exactly as specified.\n"
    (task_dir / "task" / "instruction.md").write_text(instruction, encoding="utf-8")
    (task_dir / "task" / "tests" / "test.sh").write_text(
        "#!/usr/bin/env bash\n"
        "status=FAIL\n"
        'if grep -q "Repair the widget calibration fixture exactly as specified." /workspace/out.txt; then status=PASS; fi\n'
        "printf 'fixture-repaired\\t%s\\n' \"$status\" >> /logs/verifier/results\n"
        'if sh -n /workspace/run.sh; then printf "parses-ok\\tPASS\\n" >> /logs/verifier/results; fi\n'
        'test "$status" = PASS\n',
        encoding="utf-8",
    )

    code, result = _run("validate-task", "--task-dir", str(task_dir))

    assert code == 1
    codes = [issue["code"] for issue in result["issues"]]
    assert "copyable_literal" in codes
    assert "syntax_only_check" in codes


def test_validate_task_flags_harbor_schema_errors(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir)
    toml_path = task_dir / "task" / "task.toml"
    toml_path.write_text(toml_path.read_text(encoding="utf-8") + "\nunknown_harbor_field = true\n", encoding="utf-8")

    code, result = _run("validate-task", "--task-dir", str(task_dir))

    assert code == 1
    assert result["ok"] is False
    assert any(
        issue["code"] == "harbor_task_schema" and "unknown_harbor_field" in issue["hint"] for issue in result["issues"]
    )


def test_probe_adopts_diagnostic_jobs_and_caches_by_task_digest(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir)
    evidence = _adopt_probe_job(task_dir, "nop-a", "nop", 0.0)

    code, result = _run("probe", "--task-dir", str(task_dir), "--arm", "nop", "--results-from", evidence)

    assert code == 0, result
    assert result["diagnostic_only"] is True
    nop = result["results"][0]
    assert nop["status"] == "recorded"
    assert nop["reward"] == 0.0
    assert nop["checks"] == [{"check_id": "fixture-repaired", "status": "FAIL"}]
    assert nop["probes_remaining"] == 1

    code, cached = _run("probe", "--task-dir", str(task_dir), "--arm", "nop")
    assert code == 0, cached
    assert cached["results"][0]["cached"] is True
    ledger = json.loads((task_dir / "private" / "probes" / "probes.json").read_text(encoding="utf-8"))
    assert len(ledger["entries"]) == 1


def test_probe_budget_is_two_per_arm_revision(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir)
    first = _adopt_probe_job(task_dir, "nop-a", "nop", 0.0)
    second = _adopt_probe_job(task_dir, "nop-b", "nop", 0.0)
    third = _adopt_probe_job(task_dir, "nop-c", "nop", 0.0)

    for evidence in (first, second):
        code, result = _run("probe", "--task-dir", str(task_dir), "--arm", "nop", "--results-from", evidence)
        assert code == 0, result
    code, result = _run("probe", "--task-dir", str(task_dir), "--arm", "nop", "--results-from", third)

    assert code == 1
    assert "probe budget exhausted" in result["error"]


def test_probe_rejects_wrong_agent_and_stays_outside_proof(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir)
    evidence = _adopt_probe_job(task_dir, "oracle-a", "oracle", 1.0)

    code, result = _run("probe", "--task-dir", str(task_dir), "--arm", "nop", "--results-from", evidence)
    assert code == 1
    assert "must identify the nop agent" in result["error"]

    code, result = _run(
        "record-run-inputs",
        "--task-dir",
        str(task_dir),
        "--job-dir",
        "private/probes/jobs/sneaky-1",
        "--arm",
        "nop",
    )
    assert code == 1
    assert "private/probes" in result["error"]


def test_record_validation_requires_per_check_rows_by_default(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir, check_rows=False, record_validation=False)

    code, result = _record_existing_jobs(task_dir)

    assert code == 1
    assert "missing_check_evidence" in result["error"]


def test_record_validation_rejects_mixed_check_evidence(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir, record_validation=False)
    (task_dir / "private" / "jobs" / "oracle-1" / "task__trial" / "verifier" / "results").unlink()

    code, result = _record_existing_jobs(task_dir)

    assert code == 1
    assert "missing_check_evidence" in result["error"]


def test_record_validation_rejects_nop_passing_a_scored_check(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir, record_validation=False)
    (task_dir / "private" / "jobs" / "nop-1" / "task__trial" / "verifier" / "results").write_text(
        "fixture-repaired\tPASS\n", encoding="utf-8"
    )

    code, result = _record_existing_jobs(task_dir)

    assert code == 1
    assert "untouched environment passes scored checks" in result["error"]


def test_record_validation_records_per_check_evidence(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir)

    validation = json.loads((task_dir / "validation.json").read_text(encoding="utf-8"))

    assert validation["check_evidence"] == "per_check"
    assert validation["runs"]["oracle"][0]["checks"] == [{"check_id": "fixture-repaired", "status": "PASS"}]
    assert validation["runs"]["nop"][0]["checks"] == [{"check_id": "fixture-repaired", "status": "FAIL"}]
    code, check = _run("check", "--task-dir", str(task_dir))
    assert code == 0, check


def test_repair_invalidates_failed_proof_in_place_and_allows_fresh_proof(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir, oracle_reward=0.0, oracle_exception={"type": "RuntimeError"})

    code, result = _run(
        "record-repair",
        "--task-dir",
        str(task_dir),
        "--reason-code",
        "oracle_failure",
        "--note",
        "The reference solution installed the wrong fixture variant.",
    )

    assert code == 0, result
    assert result["repairs_remaining"] == 2
    assert not (task_dir / "validation.json").exists()
    assert not (task_dir / "reproducibility.json").exists()
    progress = json.loads((task_dir / "private/repair-state.json").read_text())
    assert progress["count"] == 1
    assert progress["pending"] == {}
    assert not (task_dir / "private/repairs").exists()

    # Fix the task, then re-prove with a fresh, distinct job set.
    (task_dir / "task" / "solution" / "solve.sh").write_text(
        "#!/usr/bin/env bash\ntouch repaired\n# fixed variant\n", encoding="utf-8"
    )
    _ready_environment(task_dir, run_suffix="b")
    _review_privacy(task_dir, reviewer_kind="human")
    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate", "--human-reviewed")
    assert code == 0, result
    summary = json.loads((task_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["environment"]["status"] == "ready"
    code, check = _run("check", "--task-dir", str(task_dir))
    assert code == 0, check
    assert check["repairs"] == 0
    assert not (task_dir / "private/repair-state.json").exists()


def test_repair_requires_recorded_proof_and_refuses_after_finalize(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)

    code, result = _run(
        "record-repair",
        "--task-dir",
        str(task_dir),
        "--reason-code",
        "verifier_defect",
        "--note",
        "Nothing to repair yet.",
    )
    assert code == 1
    assert "proof attempt" in result["error"]

    _ready_environment(task_dir)
    _review_privacy(task_dir)
    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate")
    assert code == 0, result
    code, result = _run(
        "record-repair",
        "--task-dir",
        str(task_dir),
        "--reason-code",
        "verifier_defect",
        "--note",
        "Post-finalize repairs are not allowed.",
    )
    assert code == 1
    assert "before finalize" in result["error"]


def test_repair_budget_is_bounded(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir, oracle_reward=0.0)
    for index, suffix in enumerate(("b", "c", "d"), start=1):
        code, result = _run(
            "record-repair",
            "--task-dir",
            str(task_dir),
            "--reason-code",
            "oracle_failure",
            "--note",
            f"Repair attempt {index}: adjust the reference fixture setup.",
        )
        assert code == 0, result
        _ready_environment(task_dir, oracle_reward=0.0, run_suffix=suffix)

    code, result = _run(
        "record-repair",
        "--task-dir",
        str(task_dir),
        "--reason-code",
        "oracle_failure",
        "--note",
        "A fourth repair must be refused.",
    )

    assert code == 1
    assert "repair budget exhausted" in result["error"]


def test_legacy_repair_budget_does_not_require_report_archives(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir)
    legacy = task_dir / "private/repairs/repair-1.json"
    legacy.parent.mkdir()
    _write_json(
        legacy,
        {
            "schema": "nemo.eval_author.trace_environment_repair.v1",
            "index": 1,
            "reason_code": "oracle_failure",
            "note": "Continue a repair created by an earlier version.",
            "superseded": {"validation.json": {"sha256": "sha256:" + "0" * 64}},
        },
    )
    assert _TRACE_ENVIRONMENT._repairs(task_dir) == [{"index": 1}]
    assert not (legacy.parent / "repair-1").exists()
    _ready_environment(task_dir, oracle_reward=0.0)
    code, result = _run(
        "record-repair",
        "--task-dir",
        str(task_dir),
        "--reason-code",
        "oracle_failure",
        "--note",
        "Fix the existing reference solution in place.",
    )
    assert code == 0, result
    assert result["repair"] == 2
    assert list(legacy.parent.iterdir()) == [legacy]
    assert _TRACE_ENVIRONMENT._repairs(task_dir) == [{"index": 1}, {"index": 2}]


def test_reconstructed_state_basis_flows_to_the_public_product(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir, state_basis="reconstructed")
    _ready_environment(task_dir)
    _review_privacy(task_dir, reviewer_kind="human")
    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate", "--human-reviewed")
    assert code == 0, result
    output = tmp_path / "product"
    _review_publication(task_dir)
    code, result = _run("export", "--task-dir", str(task_dir), "--output-dir", str(output))
    assert code == 0, result

    product = json.loads((output / "result.json").read_text(encoding="utf-8"))
    assert product["schema"] == "nemo.eval_author.trace_environment_product.v5"
    assert product["state_basis"] == "reconstructed"
    assert product["repairs"] == 0
    assert product["technical_validation"]["check_evidence"] == "per_check"
    markdown = (task_dir / "summary.md").read_text(encoding="utf-8")
    assert "State basis: `reconstructed`" in markdown


def test_reconstruction_without_historical_truth_or_proof_stays_unproven(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir, state_basis="reconstructed")
    _ready_environment(task_dir, record_validation=False)
    _review_privacy(task_dir)

    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate")

    assert code == 0, result
    assert result["environment_status"] == "unproven"
    summary = json.loads((task_dir / "summary.json").read_text())
    assert summary["candidate"]["ground_truth"]["availability"] == "absent"
    assert summary["environment"]["technical_status"] == "not_run"
    code, result = _run("check", "--task-dir", str(task_dir))
    assert code == 0, result


def test_state_basis_rejects_unknown_values(tmp_path: Path) -> None:
    task_dir, _ = _workspace(tmp_path)
    _candidate(task_dir, state_basis="imagined")
    _ready_environment(task_dir)
    _review_privacy(task_dir)

    code, result = _run("finalize", "--task-dir", str(task_dir), "--status", "candidate")

    assert code == 1
    assert "state_basis" in result["error"]


def test_batch_status_surfaces_repair_counts(tmp_path: Path) -> None:
    task_dir, source = _workspace(tmp_path)
    _candidate(task_dir)
    _ready_environment(task_dir, oracle_reward=0.0)
    code, result = _run(
        "record-repair",
        "--task-dir",
        str(task_dir),
        "--reason-code",
        "oracle_failure",
        "--note",
        "The reference solution installed the wrong fixture variant.",
    )
    assert code == 0, result
    manifest = tmp_path / "manifest.json"
    _write_json(
        manifest,
        {
            "schema": _TRACE_ENVIRONMENT.BATCH_SCHEMA,
            "members": [{"task_id": task_dir.name, "source": str(source), "source_kind": "atif"}],
        },
    )

    code, result = _run("batch-status", "--root", str(task_dir.parent), "--manifest", str(manifest))

    assert code == 0, result
    assert result["members"][0]["repairs"] == 1


def _copy_controls(fails: list[str]) -> list[dict[str, Any]]:
    """The default controls plus one declared copy probe expected to fail `fails`."""
    return [*_default_controls(), _control("copy-only", "copy", ["repair"], fails)]


def _copy_job(task_dir: Path, *, rows: str = "fixture-repaired\tFAIL\n", reward: float = 0) -> Path:
    source = task_dir / "private/copy_agent.py"
    source.write_text("# Synthetic control: copy the visible fixture without repairing it.\n")
    code, result = _run(
        "record-run-inputs",
        "--task-dir",
        str(task_dir),
        "--arm",
        "copy",
        "--job-dir",
        "private/jobs/copy-1",
        "--control-id",
        "copy-only",
        "--control-agent",
        "copy_agent:CopyOnly",
        "--control-source",
        "private/copy_agent.py",
        "--control-rationale",
        "Copy the visible fixture without repairing its invalid record.",
    )
    assert code == 0, result
    trial = task_dir / "private/jobs/copy-1/task__trial"
    trial.mkdir(parents=True)
    baseline = json.loads((task_dir / "private/jobs/negative-1/task__trial/result.json").read_text())
    baseline["config"] = {"job_id": "copy-job", "agent": {"import_path": "copy_agent:CopyOnly"}}
    baseline["verifier_result"]["rewards"]["reward"] = reward
    _write_json(trial / "result.json", baseline)
    _qualification_receipt(task_dir, trial, reached=True)
    (trial / "verifier/results").write_text(rows)
    return trial


@pytest.mark.parametrize("reward,status,passed", [(0, "FAIL", True), (1, "PASS", False)])
def test_copy_probe_retains_evidence_and_detects_full_escape(tmp_path, reward, status, passed):
    task_dir, _ = _workspace(tmp_path)
    _ready_environment(task_dir, record_validation=False, controls=_copy_controls(["fixture-repaired"]))
    _copy_job(task_dir, rows=f"fixture-repaired\t{status}\n", reward=reward)
    code, report = _record_existing_jobs(task_dir, "--copy-job-dir", "private/jobs/copy-1")
    assert code == 0, report
    assert report["passed"] is passed
    assert report["copy_probes"] == {
        "status": "recorded",
        "runs": [
            {"reward": reward, "exception_present": False, "passed_check_ids": ["fixture-repaired"] if reward else []}
        ],
    }
    validation = _TRACE_ENVIRONMENT._validate_validation(task_dir)
    assert validation["runs"]["copy"][0]["agent"] == "copy_agent:CopyOnly"
    (task_dir / "private/copy_agent.py").write_text("# Different control implementation\n")
    with pytest.raises(_TRACE_ENVIRONMENT.ContractError, match="copy control source"):
        _TRACE_ENVIRONMENT._validate_validation(task_dir)


@pytest.mark.parametrize(
    "rows,reward,error",
    [
        ("different-check\tFAIL\n", 0, "same per-check ID set"),
        ("fixture-repaired\tPASS\n", 0, "reward conflicts"),
        ("fixture-repaired\tFAIL\n", 1, "reward conflicts"),
        ("fixture-repaired\tFAIL\nfixture-repaired\tPASS\n", 0, "repeats a check ID"),
    ],
)
def test_copy_probe_rejects_invalid_scoring_evidence(tmp_path, rows, reward, error):
    task_dir, _ = _workspace(tmp_path)
    _ready_environment(task_dir, record_validation=False, controls=_copy_controls(["fixture-repaired"]))
    _copy_job(task_dir, rows=rows, reward=reward)
    code, report = _record_existing_jobs(task_dir, "--copy-job-dir", "private/jobs/copy-1")
    assert code == 1, report
    assert error in report["error"]
    assert not (task_dir / "validation.json").exists()


def test_copy_partial_passes_are_retained_for_outcome_review(tmp_path):
    task_dir, _ = _workspace(tmp_path)
    _ready_environment(
        task_dir,
        record_validation=False,
        requirements=[{"id": "repair", "candidate_index": 0, "checks": ["fixture-repaired", "second-outcome"]}],
        controls=_copy_controls(["second-outcome"]),
    )
    for path in (task_dir / "private/jobs").glob("*/task__trial/verifier/results"):
        status = "PASS" if "oracle" in str(path) or "alternative" in str(path) else "FAIL"
        path.write_text(path.read_text() + f"second-outcome\t{status}\n")
    _copy_job(task_dir, rows="fixture-repaired\tPASS\nsecond-outcome\tFAIL\n")
    code, report = _record_existing_jobs(task_dir, "--copy-job-dir", "private/jobs/copy-1")
    assert code == 0, report
    assert report["passed"] is True
    assert report["copy_probes"]["runs"][0]["passed_check_ids"] == ["fixture-repaired"]
    _TRACE_ENVIRONMENT._validate_validation(task_dir)


def test_copy_exception_is_failed_evidence_and_no_copy_is_not_run(tmp_path):
    task_dir, _ = _workspace(tmp_path)
    _ready_environment(task_dir, record_validation=False, controls=_copy_controls(["fixture-repaired"]))
    trial = _copy_job(task_dir)
    result = json.loads((trial / "result.json").read_text())
    result["exception_info"] = {"exception_type": "RuntimeError"}
    _write_json(trial / "result.json", result)
    code, report = _record_existing_jobs(task_dir, "--copy-job-dir", "private/jobs/copy-1")
    assert code == 0, report
    assert report["passed"] is False
    assert report["copy_probes"]["runs"][0]["exception_present"] is True
    assert _TRACE_ENVIRONMENT._copy_probe_summary({"runs": {"copy": []}}) == {"status": "not_run", "runs": []}

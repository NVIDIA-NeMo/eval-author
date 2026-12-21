# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Tests for the optional audit trace code provenance probe."""

from __future__ import annotations

import hashlib
import importlib
import json
import shutil
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from test_audit_report_content import assert_markdown_links, example_data, save
from test_skill_contract import _AUDIT_MEASURE, _AUDIT_REPORT, _run_json_script, _write_audit
from test_trace_loading import gym_record, mlflow_record

ROOT = Path(__file__).resolve().parents[1]
AUDIT_SKILL = ROOT / "skills/eval-author-audit"
AUDIT_SCRIPTS = AUDIT_SKILL / "scripts/audit_spec"
PROVENANCE_SCRIPT = AUDIT_SCRIPTS / "code_provenance.py"
PROVENANCE_SCHEMA_PATH = AUDIT_SKILL / "schemas/audit_provenance.schema.json"
PROVENANCE_EXAMPLE_PATH = AUDIT_SKILL / "examples/schemas/provenance.json"
EXAMPLE_DIR = AUDIT_SKILL / "examples"


def _write_atif(path: Path, *, session_id: str, tool_calls: list[dict]) -> Path:
    payload = {
        "schema_version": "ATIF-v1.7",
        "session_id": session_id,
        "agent": {"name": "cad-agent", "version": "1.0"},
        "steps": [
            {"step_id": 1, "source": "user", "message": "Build the bracket."},
            {
                "step_id": 2,
                "source": "agent",
                "message": "Running CAD script.",
                "tool_calls": tool_calls,
                "observation": {
                    "results": [
                        {"source_call_id": call["tool_call_id"], "content": "ok"}
                        for call in tool_calls
                        if "tool_call_id" in call
                    ]
                },
            },
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def _write_cad_sources(root: Path) -> tuple[Path, Path]:
    skill_path = root / "skills/freecad/SKILL.md"
    skill_path.parent.mkdir(parents=True, exist_ok=True)
    skill_path.write_text(
        "\n".join(
            [
                "# FreeCAD skill",
                "",
                "Use this helper to create a filleted flange:",
                "",
                "```python",
                "import FreeCAD",
                "import Part",
                "",
                "def build_flange(doc, length, width, thickness):",
                "    box = Part.makeBox(length, width, thickness)",
                "    fillet = box.makeFillet(2.0, box.Edges)",
                '    obj = doc.addObject("Part::Feature", "Flange")',
                "    obj.Shape = fillet",
                "    return obj",
                "```",
                "",
            ]
        ),
        encoding="utf-8",
    )
    prompt_path = root / "prompts/system.md"
    prompt_path.parent.mkdir(parents=True, exist_ok=True)
    prompt_path.write_text(
        "\n".join(
            [
                "You are a CAD assistant.",
                "import FreeCAD",
                "SECRET_PROMPT_SENTINEL = 'do-not-leak-in-output'",
                'Part.export([obj], "/workspace/out.step")',
                "",
            ]
        ),
        encoding="utf-8",
    )
    return skill_path, prompt_path


def test_example_provenance_report_matches_schema() -> None:
    schema = json.loads(PROVENANCE_SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    example = json.loads(PROVENANCE_EXAMPLE_PATH.read_text(encoding="utf-8"))
    errors = list(Draft202012Validator(schema).iter_errors(example))
    assert errors == []


def test_distinguishes_verbatim_copied_routine_from_original_code(tmp_path: Path) -> None:
    _write_cad_sources(tmp_path)

    copied_script = "\n".join(
        [
            "# Added comment that should be treated as trivial",
            "import FreeCAD",
            "import Part",
            "",
            "    box = Part.makeBox(length, width, thickness)",
            "    fillet = box.makeFillet(2.0, box.Edges)",
            '    obj = doc.addObject("Part::Feature", "Flange")',
            "    obj.Shape = fillet",
            "    return obj",
            "pass",
            "}",
        ]
    )
    original_script = "\n".join(
        [
            "import FreeCAD",
            "import Part",
            "doc = FreeCAD.newDocument('CustomBracket')",
            "cyl = Part.makeCylinder(12.5, 40.0)",
            "hole = Part.makeCylinder(4.0, 40.0)",
            "cut_shape = cyl.cut(hole)",
            'part_obj = doc.addObject("Part::Feature", "Bracket")',
            "part_obj.Shape = cut_shape",
            'Part.export([part_obj], "/workspace/custom.step")',
        ]
    )

    copied_trace = _write_atif(
        tmp_path / "runs/copied.json",
        session_id="run-copied",
        tool_calls=[
            {
                "tool_call_id": "tc-1",
                "function_name": "run_freecad",
                "arguments": {
                    "code": copied_script,
                    "path": "/workspace/flange.py",
                    "old_string": "box = Part.makeBox(length, width, thickness)",
                    "timeout": 30,
                },
            }
        ],
    )
    original_trace = _write_atif(
        tmp_path / "runs/original.json",
        session_id="run-original",
        tool_calls=[
            {
                "tool_call_id": "tc-2",
                "function_name": "run_freecad",
                "arguments": {"code": original_script},
            }
        ],
    )

    out_path = tmp_path / ".eval-author/audit-provenance-report.json"
    code, cli_summary, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(copied_trace),
        "--trace",
        str(original_trace),
        "--source",
        str(tmp_path / "skills"),
        "--source",
        str(tmp_path / "prompts/system.md"),
        "--root",
        str(tmp_path),
        "--out",
        str(out_path),
    )
    assert code == 0, stderr or cli_summary
    assert cli_summary["valid"] is True
    assert cli_summary["written"] is True
    assert cli_summary["trace_count"] == 2
    assert cli_summary["source_count"] == 2

    raw_text = out_path.read_text(encoding="utf-8")
    assert "SECRET_PROMPT_SENTINEL" not in raw_text
    assert "makeCylinder" not in raw_text
    assert "makeFillet" not in raw_text

    report = json.loads(raw_text)
    copied_entry, original_entry = report["traces"]

    # 7 non-trivial lines (comment, blank line, "pass", and "}" are trivial); old_string is ignored.
    # SKILL.md has `def build_flange(...)` between the imports and the 5-line function body,
    # so the longest contiguous copied block is the 5-line body.
    assert copied_entry["summary"]["non_trivial_lines"] == 7
    assert copied_entry["summary"]["matched_lines"] == 7
    assert copied_entry["summary"]["original_lines"] == 0
    assert copied_entry["summary"]["copied_line_share"] == 1.0
    assert copied_entry["summary"]["longest_matched_block_lines"] == 5
    assert copied_entry["summary"]["by_source"][0] == {
        "source": "skills/freecad/SKILL.md",
        "matched_lines": 7,
        "matched_line_share": 1.0,
    }
    # Shared line "import FreeCAD" also matches prompts/system.md without double-counting trace matched_lines.
    assert copied_entry["summary"]["by_source"][1] == {
        "source": "prompts/system.md",
        "matched_lines": 1,
        "matched_line_share": round(1 / 7, 6),
    }
    arg = copied_entry["arguments"][0]
    assert arg["arg_path"] == "$.code"
    assert arg["matched_sources"][0]["source"] == "skills/freecad/SKILL.md"
    assert arg["matched_sources"][0]["source_line_numbers"] == [6, 7, 10, 11, 12, 13, 14]

    # Original trace only shares the two import lines with the skill.
    assert original_entry["summary"]["non_trivial_lines"] == 9
    assert original_entry["summary"]["matched_lines"] == 2
    assert original_entry["summary"]["original_lines"] == 7
    assert original_entry["summary"]["copied_line_share"] == round(2 / 9, 6)
    assert original_entry["summary"]["longest_matched_block_lines"] == 2

    # Overall summary aggregates both traces and never emits a pass/fail verdict.
    assert report["summary"]["non_trivial_lines"] == 16
    assert report["summary"]["matched_lines"] == 9
    assert report["summary"]["original_lines"] == 7
    assert report["summary"]["copied_line_share"] == round(9 / 16, 6)
    assert "verdict" not in report
    assert "passed" not in report


def test_contiguous_block_does_not_stitch_different_sources(tmp_path: Path) -> None:
    _write_cad_sources(tmp_path)
    stitched = "\n".join(
        [
            "box = Part.makeBox(length, width, thickness)",
            'Part.export([obj], "/workspace/out.step")',
            "fillet = box.makeFillet(2.0, box.Edges)",
        ]
    )
    trace_path = _write_atif(
        tmp_path / "stitched.json",
        session_id="stitched",
        tool_calls=[{"tool_call_id": "tc-1", "function_name": "run_freecad", "arguments": {"code": stitched}}],
    )
    out_path = tmp_path / "prov.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(trace_path),
        "--source",
        str(tmp_path / "skills/freecad/SKILL.md"),
        "--source",
        str(tmp_path / "prompts/system.md"),
        "--root",
        str(tmp_path),
        "--out",
        str(out_path),
    )
    assert code == 0, stderr
    summary = json.loads(out_path.read_text(encoding="utf-8"))["traces"][0]["summary"]
    assert summary["matched_lines"] == 3
    assert summary["longest_matched_block_lines"] == 1


def test_coverage_report_mode_deduplicates_traces_and_verifies_relocated_bundle(tmp_path: Path) -> None:
    _write_cad_sources(tmp_path)
    audit = _write_audit(tmp_path)
    trace_path = _write_atif(
        tmp_path / "traces/t1.json",
        session_id="run-1",
        tool_calls=[
            {
                "tool_call_id": "tc-1",
                "function_name": "customer.lookup",
                "arguments": {"code": "box = Part.makeBox(length, width, thickness)\nreturn obj\n"},
            }
        ],
    )
    measurements = tmp_path / "measurements"
    code, res, stderr = _run_json_script(
        _AUDIT_MEASURE,
        "--audit",
        str(audit),
        "--trace",
        str(trace_path),
        "--task-id",
        "cad-task",
        "--run-id",
        "run-1",
        "--evidence-class",
        "agent_under_test",
        "--measure",
        "tool_calls,capabilities",
        "--out-dir",
        str(measurements),
    )
    assert code == 0, stderr or res

    coverage_report = tmp_path / ".eval-author/audit-coverage-report.json"
    code, res, stderr = _run_json_script(
        _AUDIT_REPORT,
        "--audit",
        str(audit),
        "--coverage-dir",
        str(measurements),
        "--out",
        str(coverage_report),
    )
    assert code == 0, stderr or res

    prov_path = tmp_path / ".eval-author/audit-provenance-report.json"
    code, res, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--coverage-report",
        str(coverage_report),
        "--source",
        str(tmp_path / "skills"),
        "--root",
        str(tmp_path),
        "--out",
        str(prov_path),
    )
    assert code == 0, stderr or res
    prov = json.loads(prov_path.read_text(encoding="utf-8"))
    # Both tool_calls and capabilities measured the same trace, so provenance probes it once.
    assert prov["summary"]["trace_count"] == 1
    assert prov["traces"][0]["subject"]["task_id"] == "cad-task"
    assert prov["traces"][0]["subject"]["run_id"] == "run-1"
    assert prov["traces"][0]["subject"]["evidence_class"] == "agent_under_test"
    assert prov["traces"][0]["summary"]["matched_lines"] == 2
    assert "coverage_report" in prov

    # Verify in place and after moving the whole directory.
    code, verify_res, stderr = _run_json_script(PROVENANCE_SCRIPT, "--verify-existing", str(prov_path))
    assert code == 0, stderr or verify_res
    assert verify_res["valid"] is True

    relocated = tmp_path.parent / (tmp_path.name + "-relocated")
    shutil.copytree(tmp_path, relocated)
    try:
        relocated_prov = relocated / ".eval-author/audit-provenance-report.json"
        code, verify_moved, stderr = _run_json_script(PROVENANCE_SCRIPT, "--verify-existing", str(relocated_prov))
        assert code == 0, stderr or verify_moved

        # Modifying a bound source file breaks verification.
        (relocated / "skills/freecad/SKILL.md").write_text("# modified\n", encoding="utf-8")
        code, bad_res, _ = _run_json_script(PROVENANCE_SCRIPT, "--verify-existing", str(relocated_prov))
        assert code == 1
        assert bad_res["valid"] is False
    finally:
        shutil.rmtree(relocated, ignore_errors=True)


def test_supports_trial_dir_no_code_null_share_filters_and_binary_warnings(tmp_path: Path) -> None:
    _write_cad_sources(tmp_path)
    (tmp_path / "skills/freecad/assets").mkdir(parents=True, exist_ok=True)
    (tmp_path / "skills/freecad/assets/icon.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00")

    # Harbor trial directory with a custom argument key and a second trace with zero code arguments.
    trial_dir = tmp_path / "harbor/trial-01"
    _write_atif(
        trial_dir / "agent/trajectory.json",
        session_id="trial-01",
        tool_calls=[
            {
                "tool_call_id": "tc-1",
                "function_name": "custom_cad",
                "arguments": {"freecad_macro": "box = Part.makeBox(length, width, thickness)\n"},
            },
            {
                "tool_call_id": "tc-2",
                "function_name": "lookup_docs",
                "arguments": {"query": "how to fillet"},
            },
        ],
    )
    (trial_dir / "result.json").write_text(
        json.dumps({"task_name": "bracket-01", "trial_name": "trial-01", "config": {"agent": {"name": "codex"}}}),
        encoding="utf-8",
    )

    # Default arg keys miss custom key "freecad_macro", so copied_line_share must be null (not 0.0).
    out_empty = tmp_path / "prov-empty.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trial-dir",
        str(trial_dir),
        "--source",
        str(tmp_path / "skills"),
        "--root",
        str(tmp_path),
        "--out",
        str(out_empty),
    )
    assert code == 0, stderr
    empty_report = json.loads(out_empty.read_text(encoding="utf-8"))
    assert empty_report["traces"][0]["subject"]["task_id"] == "bracket-01"
    assert empty_report["traces"][0]["subject"]["evidence_class"] == "agent_under_test"
    assert empty_report["traces"][0]["summary"]["non_trivial_lines"] == 0
    assert empty_report["traces"][0]["summary"]["copied_line_share"] is None
    assert empty_report["summary"]["copied_line_share"] is None
    assert any(w["kind"] == "skipped_binary_source" for w in empty_report["warnings"])

    # Verify still passes even when directory scanning emitted a skipped_binary_source warning.
    code, verify_warn, stderr = _run_json_script(PROVENANCE_SCRIPT, "--verify-existing", str(out_empty))
    assert code == 0, stderr or verify_warn

    # Explicit --tool and --arg-key extract freecad_macro and match the skill.
    out_custom = tmp_path / "prov-custom.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trial-dir",
        str(trial_dir),
        "--source",
        str(tmp_path / "skills"),
        "--root",
        str(tmp_path),
        "--tool",
        "custom_cad",
        "--arg-key",
        "freecad_macro",
        "--out",
        str(out_custom),
    )
    assert code == 0, stderr
    custom_report = json.loads(out_custom.read_text(encoding="utf-8"))
    assert custom_report["config"]["tools"] == ["custom_cad"]
    assert custom_report["config"]["arg_keys"] == ["freecad_macro"]
    assert custom_report["traces"][0]["summary"]["tool_calls_scanned"] == 1
    assert custom_report["traces"][0]["summary"]["matched_lines"] == 1
    assert custom_report["traces"][0]["summary"]["copied_line_share"] == 1.0


def test_supports_mlflow_gym_and_nested_list_arguments(tmp_path: Path) -> None:
    _write_cad_sources(tmp_path)

    nested_trace = _write_atif(
        tmp_path / "nested.json",
        session_id="nested-1",
        tool_calls=[
            {
                "tool_call_id": "tc-1",
                "function_name": "run_notebook",
                "arguments": {"files": [{"path": "cell.py", "content": ["import FreeCAD\n", "import Part\n"]}]},
            }
        ],
    )
    out_nested = tmp_path / "prov-nested.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(nested_trace),
        "--source-kind",
        "atif",
        "--task-id",
        "nb-task",
        "--run-id",
        "nested-1",
        "--source",
        str(tmp_path / "skills/freecad/SKILL.md"),
        "--root",
        str(tmp_path),
        "--out",
        str(out_nested),
    )
    assert code == 0, stderr
    nested_report = json.loads(out_nested.read_text(encoding="utf-8"))
    assert nested_report["traces"][0]["arguments"][0]["arg_path"] == "$[0][0].content"
    assert nested_report["traces"][0]["summary"]["matched_lines"] == 2

    mlflow_path = tmp_path / "mlflow.json"
    mlflow_path.write_text(json.dumps(mlflow_record()), encoding="utf-8")
    out_mlflow = tmp_path / "prov-mlflow.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(mlflow_path),
        "--source-kind",
        "mlflow",
        "--source",
        str(tmp_path / "skills/freecad/SKILL.md"),
        "--root",
        str(tmp_path),
        "--out",
        str(out_mlflow),
    )
    assert code == 0, stderr
    assert json.loads(out_mlflow.read_text(encoding="utf-8"))["traces"][0]["subject"]["source_kind"] == "mlflow"

    gym_path = tmp_path / "gym.json"
    gym_path.write_text(json.dumps(gym_record()), encoding="utf-8")
    out_gym = tmp_path / "prov-gym.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(gym_path),
        "--source-kind",
        "gym",
        "--source",
        str(tmp_path / "skills/freecad/SKILL.md"),
        "--root",
        str(tmp_path),
        "--out",
        str(out_gym),
    )
    assert code == 0, stderr
    assert json.loads(out_gym.read_text(encoding="utf-8"))["traces"][0]["subject"]["source_kind"] == "gym"


def test_rejects_symlink_sources_and_conflicting_cli_options(tmp_path: Path) -> None:
    skill_path, _ = _write_cad_sources(tmp_path)
    symlink = tmp_path / "link.md"
    symlink.symlink_to(skill_path)
    trace_path = _write_atif(tmp_path / "t.json", session_id="s1", tool_calls=[])

    code, res, _ = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(trace_path),
        "--source",
        str(symlink),
        "--out",
        str(tmp_path / "out.json"),
    )
    assert code == 1
    assert res["error_type"] == "input"

    code, res, _ = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(trace_path),
        "--trace",
        str(trace_path),
        "--task-id",
        "ambiguous",
        "--source",
        str(skill_path),
        "--out",
        str(tmp_path / "out.json"),
    )
    assert code == 1
    assert res["error_type"] == "input"


def test_audit_report_renders_bound_provenance_next_to_coverage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(str(AUDIT_SCRIPTS))
    content_mod = importlib.import_module("report_content")
    renderer_mod = content_mod.load_module("audit_markdown_renderer_prov", AUDIT_SCRIPTS / "render_report.py")

    shutil.copytree(EXAMPLE_DIR / "report-sources", tmp_path / "report-sources")
    shutil.copy2(EXAMPLE_DIR / "report-content.json", tmp_path / "report-content.json")
    _write_cad_sources(tmp_path)

    trace_path = _write_atif(
        tmp_path / "report-sources/cad-run.json",
        session_id="run-cad-1",
        tool_calls=[
            {
                "tool_call_id": "tc-1",
                "function_name": "run_freecad",
                "arguments": {
                    "code": "import FreeCAD\nimport Part\nbox = Part.makeBox(length, width, thickness)\n"
                    "custom_line = Part.makeSphere(5.0)\n"
                },
            }
        ],
    )
    prov_path = tmp_path / "report-sources/provenance.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(trace_path),
        "--task-id",
        "T1",
        "--run-id",
        "run-cad-1",
        "--source",
        str(tmp_path / "skills/freecad/SKILL.md"),
        "--root",
        str(tmp_path),
        "--out",
        str(prov_path),
    )
    assert code == 0, stderr

    data = example_data(tmp_path)
    data["sources"].append(
        {
            "id": "S_PROV",
            "kind": "code_provenance",
            "path": "report-sources/provenance.json",
            "sha256": hashlib.sha256(prov_path.read_bytes()).hexdigest(),
        }
    )
    data["inputs"]["code_provenance"] = "S_PROV"
    save(tmp_path, data)

    # Leaving bound traces or declared agent sources unselected must fail validation.
    with pytest.raises(content_mod.ContentError, match="Select the bound code provenance source"):
        content_mod.load(Path("report-content.json"), tmp_path)

    skill_path = tmp_path / "skills/freecad/SKILL.md"
    data["sources"].extend(
        [
            {
                "id": "S_PROV_TRACE",
                "kind": "run",
                "path": "report-sources/cad-run.json",
                "sha256": hashlib.sha256(trace_path.read_bytes()).hexdigest(),
            },
            {
                "id": "S_PROV_SKILL",
                "kind": "document",
                "path": "skills/freecad/SKILL.md",
                "sha256": hashlib.sha256(skill_path.read_bytes()).hexdigest(),
            },
        ]
    )
    save(tmp_path, data)

    model = content_mod.load(Path("report-content.json"), tmp_path)
    binding_paths = {row["path"] for row in model.result()["bindings"]}
    assert "skills/freecad/SKILL.md" in binding_paths
    assert "report-sources/cad-run.json" in binding_paths
    rendered, _ = renderer_mod.render(model)
    text = rendered.decode("utf-8")

    # Code provenance appears inside Coverage report (before Verifier cheat screening), not as pass/fail.
    coverage_pos = text.index("## Coverage report")
    prov_pos = text.index("### Code provenance")
    screening_pos = text.index("## Verifier cheat screening")
    assert coverage_pos < prov_pos < screening_pos
    assert "| Trial | Task | Non-trivial lines | Copied verbatim | Longest block | Matched sources |" in text
    assert "3 / 4 (75%)" in text
    assert "skills/freecad/SKILL.md (75%)" in text
    assert "- **Code provenance JSON:** [provenance.json]" in text

    # Changing the bound skill file invalidates report-content validation.
    skill_path.write_text("# changed\n", encoding="utf-8")
    with pytest.raises(content_mod.ContentError, match="Saved source bytes changed"):
        content_mod.load(Path("report-content.json"), tmp_path)


def test_rejects_symlink_traversal_in_sources_traces_out_and_verify(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    outside = tmp_path / "outside"
    skill_path, _ = _write_cad_sources(repo)
    outside.mkdir(parents=True)
    outside_copy = outside / "SKILL.md"
    outside_copy.write_bytes(skill_path.read_bytes())

    trace_path = _write_atif(
        repo / "runs/t1.json",
        session_id="run-1",
        tool_calls=[
            {"tool_call_id": "tc-1", "function_name": "run_freecad", "arguments": {"code": "import FreeCAD\n"}}
        ],
    )

    # Parent-directory symlink in --source is rejected.
    link_dir = repo / "linked-skills"
    link_dir.symlink_to(repo / "skills/freecad")
    code, res, _ = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(trace_path),
        "--source",
        str(link_dir / "SKILL.md"),
        "--out",
        str(repo / "out.json"),
    )
    assert code == 1
    assert res["error_type"] == "input"

    # Symlink --trace and symlink --out are rejected.
    trace_link = repo / "runs/t1-link.json"
    trace_link.symlink_to(trace_path)
    code, res, _ = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(trace_link),
        "--source",
        str(skill_path),
        "--out",
        str(repo / "out.json"),
    )
    assert code == 1
    assert res["error_type"] == "input"

    out_link = repo / "out-link.json"
    out_link.symlink_to(outside / "stolen.json")
    code, res, _ = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(trace_path),
        "--source",
        str(skill_path),
        "--out",
        str(out_link),
    )
    assert code == 1
    assert res["error_type"] == "input"

    # Replacing a bound source with a symlink to identical bytes fails --verify-existing.
    prov_path = repo / "prov.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(trace_path),
        "--source",
        str(skill_path),
        "--root",
        str(repo),
        "--out",
        str(prov_path),
    )
    assert code == 0, stderr
    skill_path.unlink()
    skill_path.symlink_to(outside_copy)
    code, verify_res, _ = _run_json_script(PROVENANCE_SCRIPT, "--verify-existing", str(prov_path))
    assert code == 1
    assert verify_res["valid"] is False


def test_verify_existing_rejects_dropped_duplicated_and_relabeled_entries(tmp_path: Path) -> None:
    skill_path, prompt_path = _write_cad_sources(tmp_path)
    audit = _write_audit(tmp_path)
    trace_a = _write_atif(
        tmp_path / "traces/a.json",
        session_id="run-a",
        tool_calls=[
            {"tool_call_id": "tc-1", "function_name": "customer.lookup", "arguments": {"code": "import FreeCAD\n"}}
        ],
    )
    trace_b = _write_atif(
        tmp_path / "traces/b.json",
        session_id="run-b",
        tool_calls=[
            {
                "tool_call_id": "tc-2",
                "function_name": "customer.lookup",
                "arguments": {"code": "box = Part.makeBox(length, width, thickness)\n"},
            }
        ],
    )
    measurements = tmp_path / "measurements"
    for task_id, run_id, path in (("t-a", "run-a", trace_a), ("t-b", "run-b", trace_b)):
        code, res, stderr = _run_json_script(
            _AUDIT_MEASURE,
            "--audit",
            str(audit),
            "--trace",
            str(path),
            "--task-id",
            task_id,
            "--run-id",
            run_id,
            "--evidence-class",
            "agent_under_test",
            "--measure",
            "tool_calls",
            "--out-dir",
            str(measurements),
        )
        assert code == 0, stderr or res

    coverage_report = tmp_path / ".eval-author/audit-coverage-report.json"
    code, res, stderr = _run_json_script(
        _AUDIT_REPORT,
        "--audit",
        str(audit),
        "--coverage-dir",
        str(measurements),
        "--out",
        str(coverage_report),
    )
    assert code == 0, stderr or res

    prov_path = tmp_path / ".eval-author/audit-provenance-report.json"
    code, res, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--coverage-report",
        str(coverage_report),
        "--source",
        str(skill_path),
        "--source",
        str(prompt_path),
        "--root",
        str(tmp_path),
        "--out",
        str(prov_path),
    )
    assert code == 0, stderr or res
    original_bytes = prov_path.read_bytes()

    # Dropping a trace from a coverage-report-bound provenance file fails verification.
    tampered = json.loads(original_bytes)
    tampered["traces"] = tampered["traces"][:1]
    tampered["binding"]["traces"] = tampered["binding"]["traces"][:1]
    prov_path.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")
    code, res, _ = _run_json_script(PROVENANCE_SCRIPT, "--verify-existing", str(prov_path))
    assert code == 1
    assert "coverage report" in res["error"]

    # Duplicating a trace in report["traces"] fails verification.
    dup = json.loads(original_bytes)
    dup["traces"] = [dup["traces"][0], dup["traces"][0]]
    prov_path.write_text(json.dumps(dup, indent=2) + "\n", encoding="utf-8")
    code, res, _ = _run_json_script(PROVENANCE_SCRIPT, "--verify-existing", str(prov_path))
    assert code == 1
    assert res["valid"] is False

    # Relabeling a source file to an unrelated name fails verification.
    relabeled = json.loads(original_bytes)
    relabeled["sources"][0]["label"] = "forged/benign.py"
    prov_path.write_text(json.dumps(relabeled, indent=2) + "\n", encoding="utf-8")
    code, res, _ = _run_json_script(PROVENANCE_SCRIPT, "--verify-existing", str(prov_path))
    assert code == 1
    assert "source label" in res["error"]

    # Passing duplicate --trace directly on CLI is rejected.
    code, res, _ = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(trace_a),
        "--trace",
        str(trace_a),
        "--source",
        str(skill_path),
        "--out",
        str(tmp_path / "dup-cli.json"),
    )
    assert code == 1
    assert "duplicate trace" in res["error"]

    # Tampering with a bound coverage.json input rejects --coverage-report mode.
    cov_files = sorted(measurements.rglob("coverage.json"))
    cov_files[0].write_text(cov_files[0].read_text(encoding="utf-8") + "\n", encoding="utf-8")
    code, res, _ = _run_json_script(
        PROVENANCE_SCRIPT,
        "--coverage-report",
        str(coverage_report),
        "--source",
        str(skill_path),
        "--out",
        str(tmp_path / "tampered-cov.json"),
    )
    assert code == 1
    assert "digest changed" in res["error"]


def test_report_content_enforces_repo_containment_and_measurement_coupling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(str(AUDIT_SCRIPTS))
    content_mod = importlib.import_module("report_content")
    renderer_mod = content_mod.load_module("audit_markdown_renderer_prov2", AUDIT_SCRIPTS / "render_report.py")

    repo = tmp_path / "repo"
    outside = tmp_path / "outside"
    shutil.copytree(EXAMPLE_DIR / "report-sources", repo / "report-sources")
    shutil.copy2(EXAMPLE_DIR / "report-content.json", repo / "report-content.json")
    outside_skill, _ = _write_cad_sources(outside)
    repo_skill, _ = _write_cad_sources(repo)

    trace_path = _write_atif(
        repo / "report-sources/cad-run.json",
        session_id="run|special<script>",
        tool_calls=[
            {"tool_call_id": "tc-1", "function_name": "run_freecad", "arguments": {"code": "import FreeCAD\n"}}
        ],
    )

    # Provenance referencing an outside-repo source must be rejected by report_content.load().
    outside_prov = repo / "report-sources/outside-prov.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(trace_path),
        "--task-id",
        "T1-source-answer",
        "--run-id",
        "run|special<script>",
        "--source",
        str(outside_skill),
        "--out",
        str(outside_prov),
    )
    assert code == 0, stderr

    data = example_data(repo)
    data["sources"].append(
        {
            "id": "S_PROV",
            "kind": "code_provenance",
            "path": "report-sources/outside-prov.json",
            "sha256": hashlib.sha256(outside_prov.read_bytes()).hexdigest(),
        }
    )
    data["inputs"]["code_provenance"] = "S_PROV"
    save(repo, data)
    with pytest.raises(content_mod.ContentError, match="stay inside the repository"):
        content_mod.load(Path("report-content.json"), repo)

    # Repo-local provenance with full task alias ("T1-source-answer") and special chars links cleanly.
    repo_prov = repo / "report-sources/repo-prov.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(trace_path),
        "--task-id",
        "T1-source-answer",
        "--run-id",
        "run|special<script>",
        "--source",
        str(repo_skill),
        "--root",
        str(repo),
        "--out",
        str(repo_prov),
    )
    assert code == 0, stderr
    data = example_data(repo)
    data["sources"][-1] = {
        "id": "S_PROV",
        "kind": "code_provenance",
        "path": "report-sources/repo-prov.json",
        "sha256": hashlib.sha256(repo_prov.read_bytes()).hexdigest(),
    }
    data["sources"].extend(
        [
            {
                "id": "S_PROV_TRACE",
                "kind": "run",
                "path": "report-sources/cad-run.json",
                "sha256": hashlib.sha256(trace_path.read_bytes()).hexdigest(),
            },
            {
                "id": "S_PROV_SKILL",
                "kind": "document",
                "path": "skills/freecad/SKILL.md",
                "sha256": hashlib.sha256(repo_skill.read_bytes()).hexdigest(),
            },
        ]
    )
    save(repo, data)
    model = content_mod.load(Path("report-content.json"), repo)
    rendered, _ = renderer_mod.render(model)
    text = rendered.decode("utf-8")
    assert "[T1-source-answer](" in text
    assert r"run\|special\<script\>" in text
    assert_markdown_links(text, renderer_mod)

    # Provenance bound to a coverage report is rejected when inputs.measurement is null.
    audit = _write_audit(repo)
    measurements = repo / "measurements"
    code, _, stderr = _run_json_script(
        _AUDIT_MEASURE,
        "--audit",
        str(audit),
        "--trace",
        str(trace_path),
        "--task-id",
        "T1",
        "--run-id",
        "run-cov",
        "--evidence-class",
        "agent_under_test",
        "--measure",
        "tool_calls",
        "--out-dir",
        str(measurements),
    )
    assert code == 0, stderr
    cov_report = repo / "report-sources/cov.json"
    code, _, stderr = _run_json_script(
        _AUDIT_REPORT,
        "--audit",
        str(audit),
        "--coverage-dir",
        str(measurements),
        "--out",
        str(cov_report),
    )
    assert code == 0, stderr
    cov_prov = repo / "report-sources/cov-prov.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--coverage-report",
        str(cov_report),
        "--source",
        str(repo_skill),
        "--root",
        str(repo),
        "--out",
        str(cov_prov),
    )
    assert code == 0, stderr
    data["sources"] = [row for row in data["sources"] if row["id"] != "S_PROV"]
    data["sources"].extend(
        [
            {
                "id": "S_PROV",
                "kind": "code_provenance",
                "path": "report-sources/cov-prov.json",
                "sha256": hashlib.sha256(cov_prov.read_bytes()).hexdigest(),
            },
            {
                "id": "S_COV",
                "kind": "measurement",
                "path": "report-sources/cov.json",
                "sha256": hashlib.sha256(cov_report.read_bytes()).hexdigest(),
            },
        ]
    )
    data["inputs"]["measurement"] = None
    save(repo, data)
    with pytest.raises(content_mod.ContentError, match="inputs.measurement must select it"):
        content_mod.load(Path("report-content.json"), repo)


def test_handles_string_inputs_label_disambiguation_oversized_and_error_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(str(AUDIT_SCRIPTS))
    prov_mod = importlib.import_module("code_provenance")

    # Colliding basenames outside --root disambiguate via trailing suffix without host root paths.
    dir_a = tmp_path / "ext-a"
    dir_b = tmp_path / "ext-b"
    dir_a.mkdir()
    dir_b.mkdir()
    file_a = dir_a / "SKILL.md"
    file_b = dir_b / "SKILL.md"
    file_a.write_text("import FreeCAD\n", encoding="utf-8")
    file_b.write_text("import Part\n", encoding="utf-8")
    oversized = dir_a / "huge.txt"
    oversized.write_bytes(b"x = 123456789\n" * 100_000)

    root_dir = tmp_path / "project"
    root_dir.mkdir()
    trace_path = _write_atif(
        root_dir / "t.json",
        session_id="s-json",
        tool_calls=[
            {"tool_call_id": "tc-1", "function_name": "run_freecad", "arguments": {"code": "import FreeCAD\n"}}
        ],
    )
    out_path = root_dir / "prov.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(trace_path),
        "--source",
        str(file_a),
        "--source",
        str(file_b),
        "--root",
        str(root_dir),
        "--out",
        str(out_path),
    )
    assert code == 0, stderr
    report = json.loads(out_path.read_text(encoding="utf-8"))
    labels = [s["label"] for s in report["sources"]]
    assert "ext-a/SKILL.md" in labels
    assert "ext-b/SKILL.md" in labels
    assert all(not label.startswith("/") for label in labels)

    # Oversized file inside a directory source emits skipped_oversized_source warning.
    out_dir_scan = root_dir / "prov-dir.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(trace_path),
        "--source",
        str(dir_a),
        "--root",
        str(root_dir),
        "--out",
        str(out_dir_scan),
    )
    assert code == 0, stderr
    dir_report = json.loads(out_dir_scan.read_text(encoding="utf-8"))
    assert any(w["kind"] == "skipped_oversized_source" for w in dir_report["warnings"])

    # JSON-encoded object/array string span.input and empty string handling in extract_trace_arguments.
    from trace_ingest import Span, SpanKind, ToolCall, Trace, TraceAggregate

    fake_trace = Trace(
        id="tr-str",
        aggregate=TraceAggregate(),
        root_spans=[
            Span(
                id="sp-1",
                kind=SpanKind.TOOL,
                tool_name="run_a",
                tool_call=ToolCall(call_id="c1"),
                input='[{"code": "import FreeCAD\\n"}]',
            ),
            Span(
                id="sp-2",
                kind=SpanKind.TOOL,
                tool_name="run_b",
                tool_call=ToolCall(call_id="c2"),
                input="   ",
            ),
            Span(
                id="sp-3",
                kind=SpanKind.TOOL,
                tool_name="run_c",
                tool_call=ToolCall(call_id="c3"),
                input="import Part\n",
            ),
        ],
    )
    scanned, extracted = prov_mod.extract_trace_arguments(fake_trace, config=prov_mod.ProbeConfig())
    assert scanned == 3
    assert [(a.tool, a.arg_path, a.text) for a in extracted] == [
        ("run_a", "$[0].code", "import FreeCAD\n"),
        ("run_c", "$", "import Part\n"),
    ]

    # Non-UTF-8 file passed to --verify-existing returns structured exit 1, not a traceback.
    bad_utf8 = tmp_path / "bad.bin"
    bad_utf8.write_bytes(b"\xff\xfe\x00\x01")
    code, res, stderr = _run_json_script(PROVENANCE_SCRIPT, "--verify-existing", str(bad_utf8))
    assert code == 1
    assert stderr == ""
    assert res["valid"] is False

    # Passing a directory as --out returns structured exit 2 (environment error), not a traceback.
    code, res, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(trace_path),
        "--source",
        str(file_a),
        "--out",
        str(root_dir),
    )
    assert code == 2
    assert stderr == ""
    assert res["error_type"] == "environment"


def test_longest_block_requires_adjacent_in_order_source_lines(tmp_path: Path) -> None:
    skill = tmp_path / "skills/block.py"
    skill.parent.mkdir(parents=True)
    skill.write_text(
        "# header\nalpha_step = compute_alpha(1)\nbeta_step = compute_beta(2)\ngamma_step = compute_gamma(3)\n",
        encoding="utf-8",
    )

    repeated_trace = _write_atif(
        tmp_path / "repeated.json",
        session_id="run-repeat",
        tool_calls=[
            {
                "tool_call_id": "tc-1",
                "function_name": "run",
                "arguments": {"code": "alpha_step = compute_alpha(1)\n" * 5},
            }
        ],
    )
    reversed_trace = _write_atif(
        tmp_path / "reversed.json",
        session_id="run-reverse",
        tool_calls=[
            {
                "tool_call_id": "tc-1",
                "function_name": "run",
                "arguments": {
                    "code": "gamma_step = compute_gamma(3)\nbeta_step = compute_beta(2)\nalpha_step = compute_alpha(1)\n"
                },
            }
        ],
    )
    forward_trace = _write_atif(
        tmp_path / "forward.json",
        session_id="run-forward",
        tool_calls=[
            {
                "tool_call_id": "tc-1",
                "function_name": "run",
                "arguments": {
                    "code": "alpha_step = compute_alpha(1)\nbeta_step = compute_beta(2)\ngamma_step = compute_gamma(3)\n"
                },
            }
        ],
    )

    out = tmp_path / "block-prov.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(repeated_trace),
        "--trace",
        str(reversed_trace),
        "--trace",
        str(forward_trace),
        "--source",
        str(skill),
        "--root",
        str(tmp_path),
        "--out",
        str(out),
    )
    assert code == 0, stderr
    report = json.loads(out.read_text(encoding="utf-8"))
    by_run = {entry["subject"]["run_id"]: entry["summary"]["longest_matched_block_lines"] for entry in report["traces"]}
    assert by_run == {"run-repeat": 1, "run-reverse": 1, "run-forward": 3}


def test_trace_byte_limit_reuses_shared_trace_loading_module(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(AUDIT_SCRIPTS))
    prov_mod = importlib.import_module("code_provenance")
    trace_loading_mod = prov_mod.trace_loading_module()
    assert prov_mod.sys.modules["trace_loading"] is trace_loading_mod
    sentinel = 123_456
    monkeypatch.setattr(trace_loading_mod, "MAX_RECORD_BYTES", sentinel)
    assert prov_mod._max_trace_bytes() == sentinel


def test_source_line_numbers_split_on_newlines_only(tmp_path: Path) -> None:
    src = tmp_path / "skills/helper.py"
    src.parent.mkdir(parents=True)
    src.write_text(
        "alpha_value = compute(1)\nbeta_value = compute(2)\n\x0cgamma_value = compute(3)\ndelta_value = compute(4)\n",
        encoding="utf-8",
    )
    trace = _write_atif(
        tmp_path / "trace.json",
        session_id="run-ff",
        tool_calls=[
            {"tool_call_id": "tc-1", "function_name": "run", "arguments": {"code": "delta_value = compute(4)\n"}}
        ],
    )
    out = tmp_path / "out.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT, "--trace", str(trace), "--source", str(src), "--root", str(tmp_path), "--out", str(out)
    )
    assert code == 0, stderr
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["sources"][0]["total_lines"] == 4
    assert report["traces"][0]["arguments"][0]["matched_sources"][0]["source_line_numbers"] == [4]


def test_argv_command_list_joins_with_newlines_instead_of_concatenating(tmp_path: Path) -> None:
    src = tmp_path / "skills/helper.py"
    src.parent.mkdir(parents=True)
    src.write_text("alpha_value = compute(1)\nbeta_value = compute(2)\n", encoding="utf-8")
    trace = _write_atif(
        tmp_path / "trace.json",
        session_id="run-argv",
        tool_calls=[
            {
                "tool_call_id": "tc-1",
                "function_name": "bash",
                "arguments": {"command": ["bash", "-lc", "alpha_value = compute(1)\nbeta_value = compute(2)\n"]},
            }
        ],
    )
    out = tmp_path / "out.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT, "--trace", str(trace), "--source", str(src), "--root", str(tmp_path), "--out", str(out)
    )
    assert code == 0, stderr
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["traces"][0]["arguments"][0]["matched_lines"] == 2


def test_arg_path_redacts_trace_controlled_dict_keys(tmp_path: Path) -> None:
    src = tmp_path / "skills/helper.py"
    src.parent.mkdir(parents=True)
    src.write_text("delta_value = compute(4)\n", encoding="utf-8")
    trace = _write_atif(
        tmp_path / "trace.json",
        session_id="run-keys",
        tool_calls=[
            {
                "tool_call_id": "tc-1",
                "function_name": "write",
                "arguments": {"files": {"/home/u/.ssh/SECRETKEYNAME": {"content": "delta_value = compute(4)\n"}}},
            }
        ],
    )
    out = tmp_path / "out.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT, "--trace", str(trace), "--source", str(src), "--root", str(tmp_path), "--out", str(out)
    )
    assert code == 0, stderr
    report = json.loads(out.read_text(encoding="utf-8"))
    arg_path = report["traces"][0]["arguments"][0]["arg_path"]
    assert "SECRETKEYNAME" not in arg_path
    assert arg_path == "$[0][0].content"


def test_directory_source_scan_emits_skipped_symlink_source_warnings(tmp_path: Path) -> None:
    src_dir = tmp_path / "skills"
    src_dir.mkdir()
    src = src_dir / "helper.py"
    src.write_text("alpha_value = compute(1)\n", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_file = outside / "secret.py"
    outside_file.write_text("secret_value = compute(9)\n", encoding="utf-8")
    (src_dir / "linked.py").symlink_to(outside_file)
    (src_dir / "linked_dir").symlink_to(outside)

    trace = _write_atif(
        tmp_path / "trace.json",
        session_id="run-sym",
        tool_calls=[
            {"tool_call_id": "tc-1", "function_name": "run", "arguments": {"code": "alpha_value = compute(1)\n"}}
        ],
    )
    out = tmp_path / "out.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT, "--trace", str(trace), "--source", str(src_dir), "--root", str(tmp_path), "--out", str(out)
    )
    assert code == 0, stderr
    report = json.loads(out.read_text(encoding="utf-8"))
    symlink_warnings = [w for w in report["warnings"] if w["kind"] == "skipped_symlink_source"]
    assert {w["path"] for w in symlink_warnings} == {"skills/linked.py", "skills/linked_dir"}


def test_direct_trace_in_harbor_layout_rejects_symlinked_result_json(tmp_path: Path) -> None:
    src = tmp_path / "skills/helper.py"
    src.parent.mkdir(parents=True)
    src.write_text("alpha_value = compute(1)\n", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_result = outside / "result.json"
    outside_result.write_text('{"task_name": "LEAKED_FROM_OUTSIDE", "trial_name": "t1"}', encoding="utf-8")

    trial_dir = tmp_path / "harbor-trial"
    harbor_trace = _write_atif(
        trial_dir / "agent/trajectory.json",
        session_id="run-harbor",
        tool_calls=[
            {"tool_call_id": "tc-1", "function_name": "run", "arguments": {"code": "alpha_value = compute(1)\n"}}
        ],
    )
    (trial_dir / "result.json").symlink_to(outside_result)
    code, res, _ = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(harbor_trace),
        "--source",
        str(src),
        "--out",
        str(tmp_path / "harbor-out.json"),
    )
    assert code == 1
    assert "symlink" in res["error"]


def test_positive_share_allows_rounded_zero_in_schema(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(AUDIT_SCRIPTS))
    prov_mod = importlib.import_module("code_provenance")
    report = json.loads(PROVENANCE_EXAMPLE_PATH.read_text(encoding="utf-8"))
    report["summary"]["by_source"][0]["matched_line_share"] = 0.0
    prov_mod._validate_report(report)


def test_report_content_binds_direct_trace_over_8mb(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(AUDIT_SCRIPTS))
    content_mod = importlib.import_module("report_content")

    shutil.copytree(EXAMPLE_DIR / "report-sources", tmp_path / "report-sources")
    shutil.copy2(EXAMPLE_DIR / "report-content.json", tmp_path / "report-content.json")
    skill_path, _ = _write_cad_sources(tmp_path)

    # Create a valid ATIF trace exceeding report_content.MAX_BYTES (8 MB) but well under 128 MiB.
    padding = "x" * (8_500_000)
    large_trace = _write_atif(
        tmp_path / "report-sources/large-run.json",
        session_id="run-large",
        tool_calls=[
            {
                "tool_call_id": "tc-1",
                "function_name": "run_freecad",
                "arguments": {"code": "import FreeCAD\n", "notes": padding},
            }
        ],
    )
    assert large_trace.stat().st_size > content_mod.MAX_BYTES

    prov_path = tmp_path / "report-sources/large-prov.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(large_trace),
        "--task-id",
        "T1",
        "--run-id",
        "run-large",
        "--source",
        str(skill_path),
        "--root",
        str(tmp_path),
        "--out",
        str(prov_path),
    )
    assert code == 0, stderr

    # --source-digest handles traces over 8 MB up to trace_loading.MAX_RECORD_BYTES.
    code, digest_res, stderr = _run_json_script(
        AUDIT_SCRIPTS / "report_content.py",
        "--repo",
        str(tmp_path),
        "--source-digest",
        "report-sources/large-run.json",
    )
    assert code == 0, stderr
    assert digest_res["sha256"] == hashlib.sha256(large_trace.read_bytes()).hexdigest()

    data = example_data(tmp_path)
    data["sources"].extend(
        [
            {
                "id": "S_PROV",
                "kind": "code_provenance",
                "path": "report-sources/large-prov.json",
                "sha256": hashlib.sha256(prov_path.read_bytes()).hexdigest(),
            },
            {
                "id": "S_LARGE_TRACE",
                "kind": "run",
                "path": "report-sources/large-run.json",
                "sha256": digest_res["sha256"],
            },
            {
                "id": "S_PROV_SKILL",
                "kind": "document",
                "path": "skills/freecad/SKILL.md",
                "sha256": hashlib.sha256(skill_path.read_bytes()).hexdigest(),
            },
        ]
    )
    data["inputs"]["code_provenance"] = "S_PROV"
    # Also cite the >8 MB trace from content.runs[] and content.tasks[].run_ids.
    data["runs"].append({"id": "run-large", "task_id": "T1", "source": "S_LARGE_TRACE"})
    data["tasks"][0]["run_ids"].append("run-large")
    save(tmp_path, data)

    model = content_mod.load(Path("report-content.json"), tmp_path)
    assert model.code_provenance is not None
    assert "report-sources/large-run.json" in {row["path"] for row in model.result()["bindings"]}


def test_render_code_provenance_headline_reading_guide_by_source_sorted_runs_and_definitions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(str(AUDIT_SCRIPTS))
    content_mod = importlib.import_module("report_content")
    renderer_mod = content_mod.load_module("audit_markdown_renderer_prov_rich", AUDIT_SCRIPTS / "render_report.py")

    shutil.copytree(EXAMPLE_DIR / "report-sources", tmp_path / "report-sources")
    shutil.copy2(EXAMPLE_DIR / "report-content.json", tmp_path / "report-content.json")
    skill_path, _ = _write_cad_sources(tmp_path)
    unused_path = tmp_path / "prompts/unused.md"
    unused_path.parent.mkdir(parents=True, exist_ok=True)
    unused_path.write_text("unrelated_helper = compute_other(99)\n", encoding="utf-8")

    low_trace = _write_atif(
        tmp_path / "report-sources/run-low.json",
        session_id="run-low",
        tool_calls=[
            {
                "tool_call_id": "tc-1",
                "function_name": "run_freecad",
                "arguments": {
                    "code": "import FreeCAD\ncustom_one = make_custom(1)\ncustom_two = make_custom(2)\ncustom_three = make_custom(3)\n"
                },
            }
        ],
    )
    high_trace = _write_atif(
        tmp_path / "report-sources/run-high.json",
        session_id="run-high",
        tool_calls=[
            {
                "tool_call_id": "tc-2",
                "function_name": "run_freecad",
                "arguments": {"code": "import FreeCAD\nimport Part\nbox = Part.makeBox(length, width, thickness)\n"},
            }
        ],
    )
    prov_path = tmp_path / ".eval-author/audit-provenance-report.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(low_trace),
        "--trace",
        str(high_trace),
        "--source",
        str(skill_path),
        "--source",
        str(unused_path),
        "--root",
        str(tmp_path),
        "--out",
        str(prov_path),
    )
    assert code == 0, stderr

    content_mod.bind_code_provenance(Path("report-content.json"), tmp_path, prov_path)
    model = content_mod.load(Path("report-content.json"), tmp_path)
    rendered, _ = renderer_mod.render(model)
    text = rendered.decode("utf-8")

    assert (
        "Across 2 trials, 4 of 7 non-trivial code lines (57%) match declared agent sources. "
        "Most matches come from skills/freecad/SKILL.md." in text
    )
    assert "**How to read this**" in text
    assert "This is descriptive evidence. It does not change coverage or any score." in text
    assert "[Code provenance terms](#code-provenance-terms)" in text

    by_source_pos = text.index("#### By declared source")
    per_run_pos = text.index("#### Per trial")
    assert by_source_pos < per_run_pos
    assert "| Declared source | Copied lines | Copied-line share | Trials with matches |" in text
    assert "| skills/freecad/SKILL.md | 4 | 57% | 2 |" in text
    assert "| prompts/unused.md | 0 | 0% | 0 |" in text

    # Per-run rows are sorted by copied-line share descending: run-high (100%) before run-low (25%).
    per_run_block = text[per_run_pos : text.index("## Verifier cheat screening")]
    assert per_run_block.index("| run-high |") < per_run_block.index("| run-low |")

    # Definitions section includes all six terms under Code provenance terms.
    defs_block = text[text.index("### Code provenance terms") :]
    for term in (
        "**Code line:**",
        "**Non-trivial line:**",
        "**Copied line:**",
        "**Copied-line share:**",
        "**Longest copied block:**",
        "**Declared source:**",
    ):
        assert term in defs_block


def test_render_code_provenance_empty_code_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(AUDIT_SCRIPTS))
    content_mod = importlib.import_module("report_content")
    renderer_mod = content_mod.load_module("audit_markdown_renderer_prov_empty", AUDIT_SCRIPTS / "render_report.py")

    shutil.copytree(EXAMPLE_DIR / "report-sources", tmp_path / "report-sources")
    shutil.copy2(EXAMPLE_DIR / "report-content.json", tmp_path / "report-content.json")
    skill_path, _ = _write_cad_sources(tmp_path)

    empty_trace = _write_atif(
        tmp_path / "report-sources/run-empty.json",
        session_id="run-empty",
        tool_calls=[
            {"tool_call_id": "tc-1", "function_name": "run_freecad", "arguments": {"code": "# only comment\n"}}
        ],
    )
    prov_path = tmp_path / ".eval-author/audit-provenance-report.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(empty_trace),
        "--task-id",
        "T1",
        "--run-id",
        "run-empty",
        "--source",
        str(skill_path),
        "--root",
        str(tmp_path),
        "--out",
        str(prov_path),
    )
    assert code == 0, stderr

    content_mod.bind_code_provenance(Path("report-content.json"), tmp_path, prov_path)
    model = content_mod.load(Path("report-content.json"), tmp_path)
    rendered, _ = renderer_mod.render(model)
    text = rendered.decode("utf-8")

    assert "Across 1 trial, no non-trivial code lines appeared in the scanned tool-call arguments." in text
    assert "| skills/freecad/SKILL.md | 0 | - | 0 |" in text
    assert "| run-empty |" in text


def test_render_code_provenance_no_matches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(AUDIT_SCRIPTS))
    content_mod = importlib.import_module("report_content")
    renderer_mod = content_mod.load_module("audit_markdown_renderer_prov_nomatch", AUDIT_SCRIPTS / "render_report.py")

    shutil.copytree(EXAMPLE_DIR / "report-sources", tmp_path / "report-sources")
    shutil.copy2(EXAMPLE_DIR / "report-content.json", tmp_path / "report-content.json")
    skill_path, _ = _write_cad_sources(tmp_path)

    orig_trace = _write_atif(
        tmp_path / "report-sources/run-orig.json",
        session_id="run-orig",
        tool_calls=[
            {
                "tool_call_id": "tc-1",
                "function_name": "run_freecad",
                "arguments": {"code": "custom_alpha = build_widget(10)\ncustom_beta = build_widget(20)\n"},
            }
        ],
    )
    prov_path = tmp_path / ".eval-author/audit-provenance-report.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(orig_trace),
        "--task-id",
        "T1",
        "--run-id",
        "run-orig",
        "--source",
        str(skill_path),
        "--root",
        str(tmp_path),
        "--out",
        str(prov_path),
    )
    assert code == 0, stderr

    content_mod.bind_code_provenance(Path("report-content.json"), tmp_path, prov_path)
    model = content_mod.load(Path("report-content.json"), tmp_path)
    rendered, _ = renderer_mod.render(model)
    text = rendered.decode("utf-8")

    assert "Across 1 trial, 0 of 2 non-trivial code lines (0%) match declared agent sources." in text
    assert "| skills/freecad/SKILL.md | 0 | 0% | 0 |" in text
    assert "| 0 / 2 (0%) | 0 | None |" in text


def test_bind_code_provenance_cli_round_trip_and_verify_existing(tmp_path: Path) -> None:
    shutil.copytree(EXAMPLE_DIR / "report-sources", tmp_path / "report-sources")
    shutil.copy2(EXAMPLE_DIR / "report-content.json", tmp_path / "report-content.json")
    skill_path, _ = _write_cad_sources(tmp_path)

    trace_path = _write_atif(
        tmp_path / "report-sources/auto-run.json",
        session_id="run-auto",
        tool_calls=[
            {"tool_call_id": "tc-1", "function_name": "run_freecad", "arguments": {"code": "import FreeCAD\n"}}
        ],
    )
    prov_path = tmp_path / ".eval-author/audit-provenance-report.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(trace_path),
        "--task-id",
        "T1",
        "--run-id",
        "run-auto",
        "--source",
        str(skill_path),
        "--root",
        str(tmp_path),
        "--out",
        str(prov_path),
    )
    assert code == 0, stderr

    code, bind_res, stderr = _run_json_script(
        AUDIT_SCRIPTS / "report_content.py",
        "--repo",
        str(tmp_path),
        "--content",
        "report-content.json",
        "--bind-code-provenance",
    )
    assert code == 0, stderr or bind_res
    assert bind_res["valid"] is True
    assert bind_res["added_sources"] == 3

    code, verify_res, stderr = _run_json_script(PROVENANCE_SCRIPT, "--verify-existing", str(prov_path))
    assert code == 0, stderr
    assert verify_res["valid"] is True


def test_bind_code_provenance_rejects_over_source_cap_with_clear_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(str(AUDIT_SCRIPTS))
    content_mod = importlib.import_module("report_content")

    shutil.copytree(EXAMPLE_DIR / "report-sources", tmp_path / "report-sources")
    shutil.copy2(EXAMPLE_DIR / "report-content.json", tmp_path / "report-content.json")
    skill_path, _ = _write_cad_sources(tmp_path)
    trace_path = _write_atif(
        tmp_path / "report-sources/cap-run.json",
        session_id="run-cap",
        tool_calls=[{"tool_call_id": "tc-1", "function_name": "run", "arguments": {"code": "import FreeCAD\n"}}],
    )
    prov_path = tmp_path / ".eval-author/audit-provenance-report.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(trace_path),
        "--task-id",
        "T1",
        "--run-id",
        "run-cap",
        "--source",
        str(skill_path),
        "--root",
        str(tmp_path),
        "--out",
        str(prov_path),
    )
    assert code == 0, stderr

    before = (tmp_path / "report-content.json").read_bytes()
    monkeypatch.setattr(content_mod, "MAX_SOURCES", 5)
    with pytest.raises(ValueError, match="Narrow --source"):
        content_mod.bind_code_provenance(Path("report-content.json"), tmp_path, prov_path)
    assert (tmp_path / "report-content.json").read_bytes() == before


def test_html_audit_tab_renders_code_provenance_and_collapses_over_10_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(str(AUDIT_SCRIPTS))
    content_mod = importlib.import_module("report_content")
    renderer_mod = content_mod.load_module("audit_markdown_renderer_prov_html", AUDIT_SCRIPTS / "render_report.py")
    suite_report = content_mod.suite_report_module()

    shutil.copytree(EXAMPLE_DIR / "report-sources", tmp_path / "report-sources")
    shutil.copy2(EXAMPLE_DIR / "report-content.json", tmp_path / "report-content.json")
    skill_path, _ = _write_cad_sources(tmp_path)

    trace_args: list[str] = []
    for index in range(12):
        trace_path = _write_atif(
            tmp_path / f"report-sources/run-{index:02d}.json",
            session_id=f"run-{index:02d}",
            tool_calls=[
                {
                    "tool_call_id": f"tc-{index}",
                    "function_name": "run_freecad",
                    "arguments": {"code": "import FreeCAD\n"},
                }
            ],
        )
        trace_args.extend(["--trace", str(trace_path)])

    prov_path = tmp_path / ".eval-author/audit-provenance-report.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        *trace_args,
        "--source",
        str(skill_path),
        "--root",
        str(tmp_path),
        "--out",
        str(prov_path),
    )
    assert code == 0, stderr

    content_mod.bind_code_provenance(Path("report-content.json"), tmp_path, prov_path)
    model = content_mod.load(Path("report-content.json"), tmp_path)
    rendered, _ = renderer_mod.render(model)
    body = rendered.decode("utf-8").split("\n\n", 1)[1]

    html = suite_report.render_audit_html(
        body, ".eval-author/report_markdown/audits.md", [], [], tmp_path, generated=True
    )
    assert 'id="audit-code-provenance"' in html
    assert 'href="#audit-code-provenance-terms"' in html
    assert 'id="audit-code-provenance-terms"' in html
    assert '<details class="code-provenance-runs"><summary>Per-trial code provenance (12 trials)</summary>' in html
    # The By declared source table remains visible outside the collapsed details block.
    assert html.index("Declared source") < html.index('<details class="code-provenance-runs">')


def test_bind_code_provenance_refreshes_digests_on_rebind_after_source_edit(tmp_path: Path) -> None:
    shutil.copytree(EXAMPLE_DIR / "report-sources", tmp_path / "report-sources")
    shutil.copy2(EXAMPLE_DIR / "report-content.json", tmp_path / "report-content.json")
    skill_path, _ = _write_cad_sources(tmp_path)
    trace_path = _write_atif(
        tmp_path / "report-sources/rebind-run.json",
        session_id="run-rebind",
        tool_calls=[
            {"tool_call_id": "tc-1", "function_name": "run_freecad", "arguments": {"code": "import FreeCAD\n"}}
        ],
    )
    prov_path = tmp_path / ".eval-author/audit-provenance-report.json"

    for extra_line in ("", "\nextra_helper = build_extra(42)\n"):
        if extra_line:
            skill_path.write_text(skill_path.read_text(encoding="utf-8") + extra_line, encoding="utf-8")
        code, _, stderr = _run_json_script(
            PROVENANCE_SCRIPT,
            "--trace",
            str(trace_path),
            "--task-id",
            "T1",
            "--run-id",
            "run-rebind",
            "--source",
            str(skill_path),
            "--root",
            str(tmp_path),
            "--out",
            str(prov_path),
        )
        assert code == 0, stderr
        code, bind_res, stderr = _run_json_script(
            AUDIT_SCRIPTS / "report_content.py",
            "--repo",
            str(tmp_path),
            "--content",
            "report-content.json",
            "--bind-code-provenance",
        )
        assert code == 0, stderr or bind_res
        assert bind_res["valid"] is True


def test_bind_code_provenance_from_coverage_report_requires_measurement_first(tmp_path: Path) -> None:
    shutil.copytree(EXAMPLE_DIR / "report-sources", tmp_path / "report-sources")
    shutil.copy2(EXAMPLE_DIR / "report-content.json", tmp_path / "report-content.json")
    skill_path, _ = _write_cad_sources(tmp_path)
    trace_path = _write_atif(
        tmp_path / "report-sources/cov-run.json",
        session_id="run-cov",
        tool_calls=[
            {"tool_call_id": "tc-1", "function_name": "run_freecad", "arguments": {"code": "import FreeCAD\n"}}
        ],
    )
    audit = tmp_path / "report-sources/audit.md"
    measurements = tmp_path / "measurements"
    code, _, stderr = _run_json_script(
        _AUDIT_MEASURE,
        "--audit",
        str(audit),
        "--trace",
        str(trace_path),
        "--task-id",
        "T1",
        "--run-id",
        "run-cov",
        "--evidence-class",
        "agent_under_test",
        "--measure",
        "tool_calls",
        "--out-dir",
        str(measurements),
    )
    assert code == 0, stderr
    cov_report = tmp_path / ".eval-author/audit-coverage-report.json"
    code, _, stderr = _run_json_script(
        _AUDIT_REPORT,
        "--audit",
        str(audit),
        "--coverage-dir",
        str(measurements),
        "--out",
        str(cov_report),
    )
    assert code == 0, stderr
    prov_path = tmp_path / ".eval-author/audit-provenance-report.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--coverage-report",
        str(cov_report),
        "--source",
        str(skill_path),
        "--root",
        str(tmp_path),
        "--out",
        str(prov_path),
    )
    assert code == 0, stderr

    # Unset inputs.measurement fails with an actionable error instead of half-binding and rolling back.
    before = (tmp_path / "report-content.json").read_bytes()
    code, res, _ = _run_json_script(
        AUDIT_SCRIPTS / "report_content.py",
        "--repo",
        str(tmp_path),
        "--content",
        "report-content.json",
        "--bind-code-provenance",
    )
    assert code != 0
    assert "inputs.measurement unset" in json.dumps(res)
    assert (tmp_path / "report-content.json").read_bytes() == before

    # Mismatched inputs.measurement fails with an actionable error.
    other_cov = tmp_path / ".eval-author/other-coverage-report.json"
    other_cov.write_bytes(cov_report.read_bytes())
    data = example_data(tmp_path)
    data["sources"].append(
        {
            "id": "S_OTHER_COV",
            "kind": "measurement",
            "path": ".eval-author/other-coverage-report.json",
            "sha256": hashlib.sha256(other_cov.read_bytes()).hexdigest(),
        }
    )
    data["inputs"]["measurement"] = "S_OTHER_COV"
    save(tmp_path, data)
    code, res, _ = _run_json_script(
        AUDIT_SCRIPTS / "report_content.py",
        "--repo",
        str(tmp_path),
        "--content",
        "report-content.json",
        "--bind-code-provenance",
    )
    assert code != 0
    assert "does not match inputs.measurement" in json.dumps(res)

    # Matching inputs.measurement with its bound coverage.json and trace succeeds.
    per_run_cov = next(measurements.rglob("coverage.json"))
    per_run_rel = per_run_cov.relative_to(tmp_path).as_posix()
    data = example_data(tmp_path)
    data["sources"].extend(
        [
            {
                "id": "S_COV",
                "kind": "measurement",
                "path": ".eval-author/audit-coverage-report.json",
                "sha256": hashlib.sha256(cov_report.read_bytes()).hexdigest(),
            },
            {
                "id": "S_COV_RUN",
                "kind": "measurement",
                "path": per_run_rel,
                "sha256": hashlib.sha256(per_run_cov.read_bytes()).hexdigest(),
            },
            {
                "id": "S_COV_TRACE",
                "kind": "run",
                "path": "report-sources/cov-run.json",
                "sha256": hashlib.sha256(trace_path.read_bytes()).hexdigest(),
            },
        ]
    )
    data["inputs"]["measurement"] = "S_COV"
    save(tmp_path, data)
    code, res, stderr = _run_json_script(
        AUDIT_SCRIPTS / "report_content.py",
        "--repo",
        str(tmp_path),
        "--content",
        "report-content.json",
        "--bind-code-provenance",
    )
    assert code == 0, stderr or res
    assert res["valid"] is True


def test_bind_code_provenance_protects_cited_evidence_and_prunes_orphaned_rows(tmp_path: Path) -> None:
    shutil.copytree(EXAMPLE_DIR / "report-sources", tmp_path / "report-sources")
    shutil.copy2(EXAMPLE_DIR / "report-content.json", tmp_path / "report-content.json")
    skill_path, _ = _write_cad_sources(tmp_path)
    helper_path = tmp_path / "skills/freecad/helper.py"
    helper_path.write_text("helper_call = compute_helper(7)\n", encoding="utf-8")
    trace_path = _write_atif(
        tmp_path / "report-sources/own-run.json",
        session_id="run-own",
        tool_calls=[
            {"tool_call_id": "tc-1", "function_name": "run_freecad", "arguments": {"code": "import FreeCAD\n"}}
        ],
    )
    prov_path = tmp_path / ".eval-author/audit-provenance-report.json"

    # First bind with both SKILL.md and helper.py.
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(trace_path),
        "--task-id",
        "T1",
        "--run-id",
        "run-own",
        "--source",
        str(skill_path),
        "--source",
        str(helper_path),
        "--root",
        str(tmp_path),
        "--out",
        str(prov_path),
    )
    assert code == 0, stderr
    code, bind_res, stderr = _run_json_script(
        AUDIT_SCRIPTS / "report_content.py",
        "--repo",
        str(tmp_path),
        "--content",
        "report-content.json",
        "--bind-code-provenance",
    )
    assert code == 0, stderr or bind_res

    # Delete helper.py, rerun probe with SKILL.md only, and rebind: orphaned S_CP_* row is pruned cleanly.
    helper_path.unlink()
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(trace_path),
        "--task-id",
        "T1",
        "--run-id",
        "run-own",
        "--source",
        str(skill_path),
        "--root",
        str(tmp_path),
        "--out",
        str(prov_path),
    )
    assert code == 0, stderr
    code, bind_res, stderr = _run_json_script(
        AUDIT_SCRIPTS / "report_content.py",
        "--repo",
        str(tmp_path),
        "--content",
        "report-content.json",
        "--bind-code-provenance",
    )
    assert code == 0, stderr or bind_res
    saved = json.loads((tmp_path / "report-content.json").read_text(encoding="utf-8"))
    assert all(row["path"] != "skills/freecad/helper.py" for row in saved["sources"])

    # Cite SKILL.md in a finding's evidence, edit SKILL.md, rerun probe, and rebind: must reject instead of overwriting.
    skill_row = next(row for row in saved["sources"] if row["path"] == "skills/freecad/SKILL.md")
    saved["findings"][0]["evidence"].append(skill_row["id"])
    save(tmp_path, saved)
    skill_path.write_text(skill_path.read_text(encoding="utf-8") + "\nnew_line = compute_more(9)\n", encoding="utf-8")
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(trace_path),
        "--task-id",
        "T1",
        "--run-id",
        "run-own",
        "--source",
        str(skill_path),
        "--root",
        str(tmp_path),
        "--out",
        str(prov_path),
    )
    assert code == 0, stderr
    code, res, _ = _run_json_script(
        AUDIT_SCRIPTS / "report_content.py",
        "--repo",
        str(tmp_path),
        "--content",
        "report-content.json",
        "--bind-code-provenance",
    )
    assert code != 0
    assert "cited elsewhere in report-content.json" in json.dumps(res)


def test_render_code_provenance_definitions_reflect_probe_config_and_overlap_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(str(AUDIT_SCRIPTS))
    content_mod = importlib.import_module("report_content")
    renderer_mod = content_mod.load_module("audit_markdown_renderer_prov_cfg", AUDIT_SCRIPTS / "render_report.py")

    shutil.copytree(EXAMPLE_DIR / "report-sources", tmp_path / "report-sources")
    shutil.copy2(EXAMPLE_DIR / "report-content.json", tmp_path / "report-content.json")
    skill_path, _ = _write_cad_sources(tmp_path)
    trace_path = _write_atif(
        tmp_path / "report-sources/cfg-run.json",
        session_id="run-cfg",
        tool_calls=[
            {
                "tool_call_id": "tc-1",
                "function_name": "run_freecad",
                "arguments": {"script": "box = Part.makeBox(length, width, thickness)\n"},
            }
        ],
    )
    prov_path = tmp_path / ".eval-author/audit-provenance-report.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(trace_path),
        "--task-id",
        "T1",
        "--run-id",
        "run-cfg",
        "--source",
        str(skill_path),
        "--min-line-chars",
        "20",
        "--arg-key",
        "script",
        "--tool",
        "run_freecad",
        "--root",
        str(tmp_path),
        "--out",
        str(prov_path),
    )
    assert code == 0, stderr

    content_mod.bind_code_provenance(Path("report-content.json"), tmp_path, prov_path)
    model = content_mod.load(Path("report-content.json"), tmp_path)
    rendered, _ = renderer_mod.render(model)
    text = rendered.decode("utf-8")

    assert "A line found in several declared sources counts once for each source" in text
    assert (
        "**Code line:** One line of a code argument (`script`) or a raw string input in a matching tool call (`run_freecad`)."
        in text
    )
    assert "**Non-trivial line:** A code line with at least 20 characters without outer whitespace." in text


def test_bind_code_provenance_keeps_measurement_paths_and_prunes_moved_report(tmp_path: Path) -> None:
    shutil.copytree(EXAMPLE_DIR / "report-sources", tmp_path / "report-sources")
    shutil.copy2(EXAMPLE_DIR / "report-content.json", tmp_path / "report-content.json")
    skill_path, _ = _write_cad_sources(tmp_path)
    t1 = _write_atif(
        tmp_path / "report-sources/m-run-1.json",
        session_id="run-m1",
        tool_calls=[
            {"tool_call_id": "tc-1", "function_name": "run_freecad", "arguments": {"code": "import FreeCAD\n"}}
        ],
    )
    t2 = _write_atif(
        tmp_path / "report-sources/m-run-2.json",
        session_id="run-m2",
        tool_calls=[{"tool_call_id": "tc-2", "function_name": "run_freecad", "arguments": {"code": "import Part\n"}}],
    )

    # First bind creates S_CP_* for m-run-1.json and S_CODE_PROVENANCE at default path.
    prov1 = tmp_path / ".eval-author/audit-provenance-report.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(t1),
        "--task-id",
        "T1",
        "--run-id",
        "run-m1",
        "--source",
        str(skill_path),
        "--root",
        str(tmp_path),
        "--out",
        str(prov1),
    )
    assert code == 0, stderr
    code, res, stderr = _run_json_script(
        AUDIT_SCRIPTS / "report_content.py",
        "--repo",
        str(tmp_path),
        "--content",
        "report-content.json",
        "--bind-code-provenance",
    )
    assert code == 0, stderr or res

    # Measure m-run-1.json and bind inputs.measurement reusing the existing S_CP_* row for m-run-1.json.
    audit = tmp_path / "report-sources/audit.md"
    measurements = tmp_path / "measurements"
    code, _, stderr = _run_json_script(
        _AUDIT_MEASURE,
        "--audit",
        str(audit),
        "--trace",
        str(t1),
        "--task-id",
        "T1",
        "--run-id",
        "run-m1",
        "--evidence-class",
        "agent_under_test",
        "--measure",
        "tool_calls",
        "--out-dir",
        str(measurements),
    )
    assert code == 0, stderr
    cov_report = tmp_path / ".eval-author/audit-coverage-report.json"
    code, _, stderr = _run_json_script(
        _AUDIT_REPORT, "--audit", str(audit), "--coverage-dir", str(measurements), "--out", str(cov_report)
    )
    assert code == 0, stderr
    per_run_cov = next(measurements.rglob("coverage.json"))
    saved = json.loads((tmp_path / "report-content.json").read_text(encoding="utf-8"))
    saved["sources"].extend(
        [
            {
                "id": "S_COV",
                "kind": "measurement",
                "path": ".eval-author/audit-coverage-report.json",
                "sha256": hashlib.sha256(cov_report.read_bytes()).hexdigest(),
            },
            {
                "id": "S_COV_RUN",
                "kind": "measurement",
                "path": per_run_cov.relative_to(tmp_path).as_posix(),
                "sha256": hashlib.sha256(per_run_cov.read_bytes()).hexdigest(),
            },
        ]
    )
    saved["inputs"]["measurement"] = "S_COV"
    save(tmp_path, saved)

    # Re-probe with only m-run-2.json at a new provenance path, delete old report, and rebind:
    # m-run-1.json stays because measurement selects it by path, and the deleted old report row is pruned.
    prov2 = tmp_path / ".eval-author/provenance-v2.json"
    code, _, stderr = _run_json_script(
        PROVENANCE_SCRIPT,
        "--trace",
        str(t2),
        "--task-id",
        "T1",
        "--run-id",
        "run-m2",
        "--source",
        str(skill_path),
        "--root",
        str(tmp_path),
        "--out",
        str(prov2),
    )
    assert code == 0, stderr
    prov1.unlink()
    code, res, stderr = _run_json_script(
        AUDIT_SCRIPTS / "report_content.py",
        "--repo",
        str(tmp_path),
        "--content",
        "report-content.json",
        "--bind-code-provenance",
        ".eval-author/provenance-v2.json",
    )
    assert code == 0, stderr or res
    assert res["valid"] is True
    updated = json.loads((tmp_path / "report-content.json").read_text(encoding="utf-8"))
    paths = {row["path"] for row in updated["sources"]}
    assert "report-sources/m-run-1.json" in paths
    assert ".eval-author/audit-provenance-report.json" not in paths
    assert ".eval-author/provenance-v2.json" in paths


def test_code_provenance_definitions_escape_backticks_in_tool_and_arg_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(str(AUDIT_SCRIPTS))
    layout = importlib.import_module("report_layout")
    content_mod = importlib.import_module("report_content")
    suite_report = content_mod.suite_report_module()

    defs = layout.code_provenance_definitions(
        {"min_line_chars": 8, "arg_keys": ["scr`ipt"], "tools": ["run`[click](https://evil.example)`x"]}
    )
    html = suite_report.render_audit_html(
        "- **Code line:** " + defs["Code line"] + "\n",
        ".eval-author/report_markdown/audits.md",
        [],
        [],
        tmp_path,
        generated=True,
    )
    assert "<a " not in html
    assert "<code>scr`ipt</code>" in html
    assert "<code>run`[click](https://evil.example)`x</code>" in html

# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

from rubric_base_simulation import demo  # noqa: E402

REFUND_BASE = ROOT / "skills/eval-author-rubric/examples/refund/base"
CONTROLS_PATH = ROOT / "skills/eval-author-rubric/examples/refund/controls.json"


def _extract_embedded_data(html_text: str) -> dict[str, Any]:
    prefix = "const DATA = "
    for line in html_text.splitlines():
        if line.startswith(prefix) and line.endswith(";"):
            return json.loads(line[len(prefix) : -1])
    raise AssertionError("const DATA payload line not found in demo.html")


def test_demo_source_is_ascii_only() -> None:
    text = (ROOT / "tools/rubric_base_simulation/demo.py").read_text(encoding="utf-8")
    non_ascii = [ch for ch in text if ord(ch) >= 128]
    assert non_ascii == []


def test_control_scenarios_cover_all_bundled_controls() -> None:
    controls = json.loads(CONTROLS_PATH.read_text(encoding="utf-8"))["cases"]
    control_ids = {case["id"] for case in controls}
    assert control_ids == set(demo.CONTROL_SCENARIOS)
    for text in demo.CONTROL_SCENARIOS.values():
        assert text.strip()


def test_build_refund_rules_matches_contract() -> None:
    contract_text = (REFUND_BASE / "environment/contract.json").read_text(encoding="utf-8")
    contract = json.loads(contract_text)
    rules = demo.build_refund_rules(contract_text)

    assert rules["required_count"] == 8
    assert rules["optional_count"] == 1
    assert "$80 remaining" in rules["formula"]
    assert "$50 approval threshold" in rules["formula"]
    assert {item["id"] for item in rules["items"]} == set(contract["requirements"])
    mandatory = {item["id"] for item in rules["items"] if item["required"]}
    assert mandatory == set(contract["scoring"]["mandatory"])


def test_validate_dashboard_url_rejects_unsafe_inputs() -> None:
    assert demo.validate_dashboard_url("https://example.com/?view=rubric") == "https://example.com/?view=rubric"
    assert demo.validate_dashboard_url("./?view=rubric") == "./?view=rubric"
    bad_urls = [
        "",
        "   ",
        "javascript:alert(1)",
        "java\x00script:alert(1)",
        "//evil.example/phish",
        "http:evil.example",
        "https://evil.example\\path",
    ]
    for bad in bad_urls:
        with pytest.raises(ValueError):
            demo.validate_dashboard_url(bad)


def test_validate_output_path_guards(tmp_path: Path) -> None:
    # Unresolved tmp_path may live under a symlinked OS parent such as /var -> /private/var.
    assert demo.validate_output_path(tmp_path / "ok-dir", ROOT) == (tmp_path / "ok-dir").resolve()

    with pytest.raises(ValueError, match="outside the eval-author checkout"):
        demo.validate_output_path(ROOT / "tmp-demo", ROOT)
    with pytest.raises(ValueError, match="ancestor"):
        demo.validate_output_path(ROOT.parent, ROOT)
    with pytest.raises(ValueError, match="must not contain"):
        demo.validate_output_path(tmp_path / ".." / "escape", ROOT)

    regular_file = tmp_path / "not-a-dir"
    regular_file.write_text("hi", encoding="utf-8")
    with pytest.raises(ValueError, match="not a directory"):
        demo.validate_output_path(regular_file, ROOT)


def test_render_html_escapes_script_breakout_sequences() -> None:
    rendered = demo.render_html({"x": "</script><!--<script>alert(1)</script>"})
    assert "</script><!--<script>" not in rendered
    assert "\\u003c/script\\u003e\\u003c!--\\u003cscript\\u003e" in rendered


def test_overwrite_does_not_delete_existing_output_on_invalid_args(tmp_path: Path) -> None:
    existing = tmp_path / "keep-me"
    existing.mkdir()
    sentinel = existing / "sentinel.txt"
    sentinel.write_text("preserve", encoding="utf-8")

    for bad_args in (
        ["--output", str(existing), "--overwrite", "--mutation", "base"],
        ["--output", str(existing), "--overwrite", "--mutation", "does-not-exist"],
        ["--output", str(existing), "--overwrite", "--eval-author", str(tmp_path)],
    ):
        with pytest.raises(SystemExit) as excinfo:
            demo.main(bad_args)
        assert excinfo.value.code != 0
        assert sentinel.read_text(encoding="utf-8") == "preserve"


def test_demo_builds_single_page_html_including_missing_contract(tmp_path: Path) -> None:
    out_dir = tmp_path / "rubric-demo"
    rc = demo.main(
        [
            "--output",
            str(out_dir),
            "--mutation",
            "completion-only",
            "--mutation",
            "unpinned-image",
            "--mutation",
            "missing-contract",
            "--dashboard-url",
            "https://example.com/?view=rubric",
        ]
    )
    assert rc == 0

    demo_html = out_dir / "demo.html"
    assert demo_html.is_file()
    content = demo_html.read_text(encoding="utf-8")
    assert all(ord(ch) < 128 for ch in content)
    for section_id in ('id="step-a"', 'id="step-b"', 'id="step-c"', 'id="step-d"'):
        assert section_id in content

    payload = _extract_embedded_data(content)
    assert payload["base"]["total"] == 69
    assert payload["base"]["max_total"] == 69
    assert len(payload["base"]["controls"]) == 22
    assert all(c["passed"] for c in payload["base"]["controls"])

    by_id = {m["id"]: m for m in payload["mutations"]}
    assert by_id["completion-only"]["mut_total"] == 46
    assert by_id["completion-only"]["rubric_changed"] == 8
    assert by_id["completion-only"]["control_diff"]["verdict_flips"] == 14
    assert by_id["unpinned-image"]["mut_total"] == 66
    assert by_id["unpinned-image"]["unassessed_count"] == 1
    assert by_id["missing-contract"]["control_diff"]["error"] is True
    assert by_id["missing-contract"]["control_diff"]["verdict_flips"] == 0
    assert by_id["missing-contract"]["unassessed_count"] == 3
    assert payload["agent_run"] is None


def test_demo_attaches_optional_agent_run_as_step_e(tmp_path: Path) -> None:
    # First generate a real rubric_table.py assessment directory via demo's simulation run.
    seed_dir = tmp_path / "seed"
    assert demo.main(["--output", str(seed_dir), "--mutation", "completion-only"]) == 0
    agent_table_dir = seed_dir / "simulation-run/completion-only/table"
    probe_file = tmp_path / "probe.json"
    probe_file.write_text(json.dumps({"observations": [{"probe": "call", "ok": True}]}), encoding="utf-8")

    out_dir = tmp_path / "with-agent"
    rc = demo.main(
        [
            "--output",
            str(out_dir),
            "--mutation",
            "completion-only",
            "--agent-table",
            str(agent_table_dir),
            "--agent-label",
            "gpt-5.6-luna (blind run)",
            "--agent-case",
            "completion-only",
            "--agent-probe",
            str(probe_file),
        ]
    )
    assert rc == 0

    content = (out_dir / "demo.html").read_text(encoding="utf-8")
    assert all(ord(ch) < 128 for ch in content)
    assert 'id="step-e"' in content
    payload = _extract_embedded_data(content)
    agent = payload["agent_run"]
    assert agent is not None
    assert agent["label"] == "gpt-5.6-luna (blind run)"
    assert agent["case"] == "completion-only"
    assert agent["total"] == 46
    assert "example_fixtures.py" in agent["command"]
    assert "hermes chat" in agent["command"]
    assert "--agent-table" in agent["command"]
    assert "--agent-table" in payload["run_command"]
    assert agent["probe"]["name"] == "probe.json"
    assert '"probe": "call"' in agent["probe"]["content"]


def test_invalid_agent_inputs_do_not_delete_existing_output(tmp_path: Path) -> None:
    existing = tmp_path / "keep-me"
    existing.mkdir()
    sentinel = existing / "sentinel.txt"
    sentinel.write_text("preserve", encoding="utf-8")

    bad_table = tmp_path / "empty-table"
    bad_table.mkdir()
    (bad_table / "assessment.json").write_text('{"report": {}}', encoding="utf-8")

    for bad_args in (
        ["--output", str(existing), "--overwrite", "--agent-table", str(bad_table)],
        ["--output", str(existing), "--overwrite", "--agent-case", "completion-only"],
        ["--output", str(existing), "--overwrite", "--agent-table", str(existing)],
    ):
        with pytest.raises(SystemExit) as excinfo:
            demo.main(bad_args)
        assert excinfo.value.code != 0
        assert sentinel.read_text(encoding="utf-8") == "preserve"

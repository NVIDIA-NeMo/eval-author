# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Stage 0 of the trace-graph skill: sources load into one graph shape."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "eval-author-trace-graph" / "scripts"))

import build_corpus  # noqa: E402
import trace_graph  # noqa: E402

ATIF = {
    "steps": [
        {"step_id": 1, "source": "system", "message": "policy"},
        {"step_id": 2, "source": "user", "message": "cancel my order"},
        {
            "step_id": 3,
            "source": "agent",
            "message": "",
            "tool_calls": [
                {"tool_call_id": "c1", "function_name": "find_user", "arguments": {}},
                {"tool_call_id": "c2", "function_name": "get_order", "arguments": {}},
            ],
            "observation": {
                "results": [
                    {"source_call_id": "c1", "content": "u_1"},
                    {"source_call_id": "c2", "content": "Error: not found"},
                ]
            },
        },
        {"step_id": 4, "source": "agent", "message": "Shall I cancel it?"},
    ]
}

TAU2 = {
    "messages": [
        {"role": "assistant", "content": "Hi!", "tool_calls": None},
        {"role": "user", "content": "cancel my order"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "c1", "name": "find_user", "arguments": {}},
                {"id": "c2", "name": "get_order", "arguments": {}},
            ],
        },
        {"role": "tool", "id": "c1", "content": "u_1", "error": False},
        {"role": "tool", "id": "c2", "content": "not found", "error": True},
        {"role": "assistant", "content": "Shall I cancel it?", "tool_calls": None},
    ]
}


def test_atif_graph_shape_and_counts() -> None:
    turns = trace_graph.turns_from_atif(ATIF)
    graph = trace_graph.build_graph(turns, {"trace_id": "t"}, {"find_user": "read", "get_order": "read"})
    assert graph["counts"] == {"user": 1, "agent": 2, "tool_call": 2, "tool_result": 2, "result_error": 1}
    assert graph["counts"] == trace_graph.source_counts(turns)
    labels = [n["label"] for n in graph["nodes"]]
    assert labels == [
        "user",
        "agent_call",
        "tool:read",
        "result:ok",
        "tool:read",
        "result:error",
        "agent_text",
    ]
    kinds = {e["kind"] for e in graph["edges"]}
    assert kinds == {"follows", "invokes", "returns"}
    # The agent turn invokes both calls; the next turn follows the last result.
    invokes = [e for e in graph["edges"] if e["kind"] == "invokes"]
    assert len(invokes) == 2
    follows = [(e["source"], e["target"]) for e in graph["edges"] if e["kind"] == "follows"]
    assert ("n5", "n6") in follows


def test_tau2_and_atif_describe_the_same_conversation() -> None:
    a = trace_graph.build_graph(trace_graph.turns_from_atif(ATIF), {})
    b = trace_graph.build_graph(trace_graph.turns_from_tau2(TAU2), {})
    # tau2 also records the agent's greeting, so it has one more agent turn.
    assert b["counts"]["agent"] == a["counts"]["agent"] + 1
    for key in ("user", "tool_call", "tool_result", "result_error"):
        assert a["counts"][key] == b["counts"][key]


def test_unmapped_tool_family_is_other() -> None:
    graph = trace_graph.build_graph(trace_graph.turns_from_atif(ATIF), {})
    assert {n["label"] for n in graph["nodes"] if n["kind"] == "tool_call"} == {"tool:other"}


def test_call_without_result_has_no_result_node() -> None:
    turns = [
        {
            "role": "agent",
            "text": "",
            "calls": [{"call_id": "x", "name": "t", "arguments": {}, "result": None, "error": None}],
        }
    ]
    graph = trace_graph.build_graph(turns, {})
    assert graph["counts"]["tool_call"] == 1 and graph["counts"]["tool_result"] == 0


def test_measured_runs_use_the_audit_recorded_trace(tmp_path: Path) -> None:
    arm = tmp_path / "arm"
    trace = arm / ".eval-author" / "jobs" / "j" / "trial" / "agent" / "trajectory.json"
    trace.parent.mkdir(parents=True)
    trace.write_text(json.dumps(ATIF))
    run = arm / ".eval-author" / "audit-measurements" / "task=t1" / "run=j--trial" / "tool_calls"
    run.mkdir(parents=True)
    # Recorded path points at another machine; it is re-rooted under this arm.
    (run / "details.json").write_text(
        json.dumps({"trace": "/elsewhere/x/.eval-author/jobs/j/trial/agent/trajectory.json"})
    )
    ((task, run_id, path),) = build_corpus.measured_runs(arm)
    assert (task, run_id, path) == ("t1", "j--trial", trace)
    assert build_corpus.origin_of(path) == "native"


# ----------------------------------------------------------------------- stage 1: labels

import labels  # noqa: E402

ETHOS_TOOLS = """# ETHOS.md: demo

## Tools

| Tool or source | Purpose | Credentials/scopes | Side effects | Freshness / expected failures |
|---|---|---|---|---|
| find_user; find_user_by_zip | authenticate the customer | none | none | a failed lookup means not authenticated |
| get_order; list_items | read order and catalog information | none | none | none |
| cancel_order; change_address | change orders | none | writes to the database | fails when status disallows |
| calculate | arithmetic | none | none | none |
| transfer | hand the customer to a human agent | none | ends the agent's handling of the request | only out of scope |

## Harness
"""


def test_tool_families_are_proposed_from_the_ethos_table(tmp_path: Path) -> None:
    ethos = tmp_path / "ETHOS.md"
    ethos.write_text(ETHOS_TOOLS)
    config = labels.propose(ethos)
    families = {name: entry["family"] for name, entry in config["tools"].items()}
    assert families == {
        "find_user": "auth",
        "find_user_by_zip": "auth",
        "get_order": "read",
        "list_items": "read",
        "cancel_order": "write",
        "change_address": "write",
        "calculate": "compute",
        "transfer": "handoff",
    }
    assert config["status"] == "proposed"
    assert config["tools"]["cancel_order"]["workflow"] == "cancel_order"
    assert "workflow" not in config["tools"]["get_order"]


def test_labels_workflows_and_retry_edges() -> None:
    config = {
        "find_user": {"family": "auth"},
        "cancel_order": {"family": "write", "workflow": "cancel"},
        "change_address": {"family": "write", "workflow": "address"},
    }

    def call(i: int, name: str, error: bool) -> dict:
        return {"call_id": f"c{i}", "name": name, "arguments": {}, "result": "Error" if error else "ok", "error": error}

    turns = [
        {"role": "user", "text": "hi", "calls": []},
        {"role": "agent", "text": "", "calls": [call(1, "find_user", False)]},
        {"role": "agent", "text": "", "calls": [call(2, "cancel_order", True)]},
        {"role": "agent", "text": "", "calls": [call(3, "cancel_order", False)]},
        {"role": "agent", "text": "", "calls": [call(4, "change_address", False)]},
    ]
    graph = trace_graph.build_graph(turns, {}, config)
    retries = [e for e in graph["edges"] if e["kind"] == "retry"]
    assert len(retries) == 1  # the second cancel follows an errored cancel; nothing else is a retry
    assert graph["workflows"] == ["cancel", "address"]
    assert graph["primary_workflow"] == "cancel"
    assert graph["turns"] == 5
    no_write = trace_graph.build_graph(turns[:2], {}, config)
    assert no_write["primary_workflow"] == "lookup" and no_write["workflows"] == []


def test_task_id_drops_the_local_prefix_and_decoding() -> None:
    assert build_corpus.task_id("local%2Fconf-01-explicit-yes") == "conf-01-explicit-yes"
    assert build_corpus.task_id("plain-id") == "plain-id"


# ------------------------------------------------------------------- shared conversation helpers

EXAMPLES = ROOT / "skills" / "eval-author-trace-graph" / "examples"
TOOLS = labels.load_config(EXAMPLES / "retail-tool-config.json")


def _call(i: int, name: str, args: dict | None = None, result: str = "ok", error: bool = False) -> dict:
    return {"call_id": f"c{i}", "name": name, "arguments": args or {}, "result": result, "error": error}


def _graph(*turns: tuple) -> dict:
    out = []
    for role, text, *calls in turns:
        out.append({"role": role, "text": text, "calls": list(calls)})
    return trace_graph.build_graph(out, {"trace_id": "t"}, TOOLS)


# ------------------------------------------------------------------- distance

import distance  # noqa: E402


def test_wasserstein_matches_hand_values() -> None:
    assert distance.wasserstein1([0, 0], [1, 1]) == 1.0
    assert distance.wasserstein1([0, 1], [0, 1]) == 0.0
    assert distance.wasserstein1([0, 2], [1, 1]) == 1.0


def _chain(n_reads: int) -> dict:
    turns = [("user", "hi")]
    for i in range(n_reads):
        turns.append(("agent", "", _call(i, "get_order_details")))
    turns.append(("agent", "done"))
    return _graph(*turns)


def test_wl_vectors_are_unit_length_and_separate_different_shapes() -> None:
    feats = distance.WLFeatures()
    short, long_, again = feats.vector(_chain(1)), feats.vector(_chain(6)), feats.vector(_chain(1))
    assert abs(sum(v * v for v in short.values()) - 1.0) < 1e-9
    assert short == again
    assert distance._sq_distance(short, long_) > 0.0
    assert distance._sq_distance(short, again) == 0.0


def test_mmd_is_zero_for_the_same_set_and_positive_for_a_different_one() -> None:
    feats = distance.WLFeatures()
    reference = [feats.vector(_chain(1 + i % 2)) for i in range(40)]
    same = distance.wl_mmd(reference, reference[:10], repeats=50)
    other = distance.wl_mmd(reference, [feats.vector(_chain(9)) for _ in range(10)], repeats=50)
    assert same["mmd2"] <= same["null_95th"] + 1e-9
    assert other["mmd2"] > same["mmd2"]
    assert other["ratio_to_null_median"] > 5


def test_coverage_and_precision_on_clear_clusters() -> None:
    near = [({1: 1.0}, {1: 1.0})] * 8
    far = [({2: 1.0}, {2: 1.0})]
    result = distance.coverage_precision(near, near[:2], k=3)
    assert result == {"coverage": 1.0, "precision": 1.0}
    assert distance.coverage_precision(near, far, k=3) == {"coverage": 0.0, "precision": 0.0}


def test_required_calls_ignore_errors_and_repeats() -> None:
    graph = _graph(
        ("user", "hi"),
        ("agent", "", _call(1, "get_order_details", {"order_id": "#1"})),
        ("agent", "", _call(2, "get_order_details", {"order_id": "#1"})),
        ("agent", "", _call(3, "get_order_details", {"order_id": "#2"}, "Error: x", True)),
        ("agent", "", _call(4, "get_order_details", {"order_id": "#3"})),
    )
    assert distance.required_calls(graph) == 2
    assert graph["counts"]["tool_call"] == 4


# --------------------------------------------------------------- stage 5: report data

import behavior_motifs  # noqa: E402
import build_report_data  # noqa: E402


@pytest.fixture
def small_vocabulary(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tiny corpora have few documents per term; keep every term so the clustering has words to use."""
    monkeypatch.setattr(behavior_motifs, "MIN_DF", 1)
    monkeypatch.setattr(behavior_motifs, "MAX_DF_SHARE", 1.0)


def _write_sets(tmp_path: Path, audit: Path | None = None) -> dict[str, Path]:
    """Two tiny sets run through the real pipeline, written as the skill's scripts write them."""
    graphs, motifs_dir = tmp_path / "graphs", tmp_path / "behavior-motifs"
    graphs.mkdir()
    sets = {
        "production": [
            [
                ("user", "Please cancel my order."),
                ("agent", "", _call(1, "find_user_id_by_email")),
                ("agent", "Cancel #1? Please confirm."),
                ("user", "Yes, proceed."),
                ("agent", "", _call(2, "cancel_pending_order", {"order_id": "#1", "reason": "ordered by mistake"})),
                ("agent", "Your order is cancelled."),
            ]
        ]
        * 6,
        "arm": [[("user", "Please cancel my order."), ("agent", "Cancel #1? Please confirm.")]] * 3,
    }
    for name, conversations in sets.items():
        lines = []
        for i, turns in enumerate(conversations):
            graph = _graph(*turns)
            graph.update(trace_id=f"{name}/{i}", source=name, task_id=f"t{i}", agent_model="m", task_type="single_turn")
            lines.append(json.dumps(graph))
        (graphs / f"{name}.jsonl").write_text("\n".join(lines) + "\n")
    types_file = tmp_path / "types.json"
    assert behavior_motifs.main(["types", "--graphs", str(graphs), "--out", str(types_file)]) == 0
    names = {}
    for item in json.loads(types_file.read_text())["types"]:
        said = item["examples"][0]["customer"]
        label = "Confirms; agent cancels" if said.startswith("Yes") else "Asks to cancel; agent asks to confirm"
        audit_spec = {"named": ["cancel_pending_order_flow"], "partial": []} if said.startswith("Yes") else {}
        names[label] = {"kind": "expected", "description": "", "types": [item["id"]], "audit": audit_spec}
    names_file = tmp_path / "names.json"
    names_file.write_text(json.dumps({"motifs": names}))
    command = ["build", "--graphs", str(graphs), "--names", str(names_file), "--out", str(motifs_dir)]
    assert behavior_motifs.main(command + (["--audit", str(audit)] if audit else [])) == 0
    stats = {
        k: {"reference_mean": 1.0, "evaluation_mean": 0.5, "wasserstein": 0.5, "wasserstein_in_reference_sd": 0.4}
        for k in ("turns", "tool_calls")
    }
    mmd = {
        "mmd2": 0.2,
        "null_median": 0.01,
        "null_95th": 0.02,
        "evaluation_bootstrap_5_95": [0.1, 0.3],
        "ratio_to_null_median": 20.0,
        "evaluation_size": 3,
    }
    (tmp_path / "distance.json").write_text(json.dumps({"arm": {"statistics": stats, "wl_mmd": mmd}}))
    return {"graphs": graphs, "motifs": motifs_dir}


def _report_args(paths: dict[str, Path], distance_file: Path, out: Path) -> list[str]:
    return [
        "--graphs",
        str(paths["graphs"]),
        "--behavior-motifs",
        str(paths["motifs"]),
        "--distance",
        str(distance_file),
        "--label",
        "production=Production",
        "--label",
        "arm=Arm",
        "--highlight",
        "arm",
        "--out",
        str(out),
    ]


def test_report_data_is_bounded_and_information_only(tmp_path: Path, small_vocabulary: None) -> None:
    paths = _write_sets(tmp_path)
    out = tmp_path / "report-data.json"
    assert build_report_data.main(_report_args(paths, tmp_path / "distance.json", out)) == 0
    data = json.loads(out.read_text())
    assert data["schema"] == 1 and [s["id"] for s in data["sets"]] == ["production", "arm"]
    assert data["sets"][0]["role"] == "reference"
    assert "decision" not in json.dumps(data).lower()
    assert out.stat().st_size < 4 * 1024 * 1024
    # Every box points at real nodes and names a behavior motif, and edges point at real nodes.
    labels_ = {c["label"] for c in data["behaviors"]["categories"]}
    for trace in data["traces"]:
        count = len(trace["nodes"])
        assert all(0 <= b["from"] <= b["to"] < count and b["motif"] in labels_ for b in trace["boxes"])
        assert all(0 <= a < count and 0 <= b < count for a, b, _ in trace["edges"])
    cell = data["matrix"]["cancel_pending_order"]["motif:confirms_agent_cancels"]
    assert cell["production"] == [6, 6] and cell["arm"] == [0, 0]
    motif_gap = next(g for g in data["gaps"] if g["type"] == "motif")
    assert motif_gap["label"] == "Confirms; agent cancels" and motif_gap["example"].startswith("production/")
    assert any(g["type"] == "workflow" and g["key"] == "cancel_pending_order" for g in data["gaps"])


def test_report_reads_the_trace_graph_file_when_present(tmp_path: Path) -> None:
    sys.path.insert(0, str(ROOT / "skills" / "eval-author" / "scripts"))
    import report

    assert report.collect_trace_graph(tmp_path) == (None, [])
    target = tmp_path / ".eval-author" / "trace-graph"
    target.mkdir(parents=True)
    (target / "report-data.json").write_text(json.dumps({"schema": 2}))
    data, warnings = report.collect_trace_graph(tmp_path)
    assert data is None and "unsupported schema" in warnings[0]
    (target / "report-data.json").write_text(json.dumps({"schema": 1, "sets": [1, 2], "traces": [], "matrix": {}}))
    data, warnings = report.collect_trace_graph(tmp_path)
    assert data and not warnings
    report.validate(
        {**{"trace_graph": data}},
        {"type": "object", "properties": {"trace_graph": report.REPORT_SCHEMA["properties"]["trace_graph"]}},
    )


def test_refresh_mirrors_the_traces_tab_in_markdown_only_when_data_exists(
    tmp_path: Path, small_vocabulary: None
) -> None:
    sys.path.insert(0, str(ROOT / "skills" / "eval-author" / "scripts"))
    import report

    (tmp_path / "work").mkdir()
    audit = tmp_path / "audit.md"
    audit.write_text("  - kind: capability\n    name: cancel_pending_order_flow\n")
    paths = _write_sets(tmp_path / "work", audit)
    repo = tmp_path / "repo"
    (repo / ".eval-author" / "trace-graph").mkdir(parents=True)
    report.refresh(repo)
    assert not (repo / ".eval-author" / "report_markdown" / "traces.md").exists()
    out = repo / ".eval-author" / "trace-graph" / "report-data.json"
    assert build_report_data.main(_report_args(paths, tmp_path / "work" / "distance.json", out)) == 0
    data = report.refresh(repo)
    page = (repo / ".eval-author" / "report_markdown" / "traces.md").read_text()
    assert "# Traces" in page and "[Traces](traces.md)" in page
    assert "| Arm | 3 |" in page and "## Behavior motifs" not in page
    assert "## Behavioral Motifs in reference and eval traces" in page and "| Transferred |" in page
    assert "Confirms; agent cancels" in page and "Yes: cancel\\_pending\\_order\\_flow" in page
    assert "Asks to cancel; agent asks to confirm" in page and "| None |" in page
    assert data["trace_graph"]["behaviors"]["categories"][0]["sets"].keys() == {"production", "arm"}
    tasks_page = (repo / ".eval-author" / "report_markdown" / "tasks.md").read_text()
    assert "[Traces](traces.md)" in tasks_page
    assert data["trace_graph"]["sets"][0]["id"] == "production"
    html = (repo / ".eval-author" / "report.html").read_text()
    assert (
        "tab-traces" in html
        and "report_markdown/traces.md" in html
        and "Behavioral Motifs in reference and eval traces" in html
        and "Audit capability overlap" in html
        and "aria-sort" in html
        and "tg-nowrap" in html
    )


# --------------------------------------------------------------------- stage 6: plot data

import plot_data  # noqa: E402


def test_pca_finds_the_direction_of_most_variation() -> None:
    # Points spread along feature 1 with a little noise on feature 2.
    vectors = [{1: float(i), 2: 0.01 * (i % 3)} for i in range(-10, 11)]
    model = plot_data.pca(vectors, components=2, iterations=80)
    first = model["axes"][0]
    assert abs(first[1]) > 0.99 and model["explained"][0] > 0.99
    xs = [plot_data.project(model, v)[0] for v in vectors]
    assert xs == sorted(xs) or xs == sorted(xs, reverse=True)


def _plot_inputs():
    def conv(n_reads: int, name: str, i: int) -> dict:
        graph = _chain(n_reads)
        graph.update(trace_id=f"{name}/{i}", source=name, task_id=f"t{i % 2}", agent_model="m", task_type="single_turn")
        return graph

    reference = [conv(1 + i % 3, "ref", i) for i in range(40)]
    near = [conv(2, "near", i) for i in range(5)]
    far = [conv(15, "far", i) for i in range(5)]
    graphs = {"ref": reference, "near": near, "far": far}
    presence = {k: {g["trace_id"]: set() for g in v} for k, v in graphs.items()}
    for k, v in graphs.items():
        for g in v:
            g["primary_workflow"] = "lookup"
    return graphs, presence


def test_a_run_like_the_reference_is_nearer_than_one_that_is_not() -> None:
    graphs, presence = _plot_inputs()
    result = plot_data.compute(graphs, presence, "ref", ["near", "far"])
    near = [r["near"] for r in result["runs"] if r["set"] == "near"]
    far = [r["near"] for r in result["runs"] if r["set"] == "far"]
    assert max(near) < min(far)
    assert result["families"]["lookup"]["n"] == 40
    assert len(result["reference"]["x"]) == 40
    assert result["validation"]["arms"]["far"]["share_beyond_p90"] == 1.0
    assert result["validation"]["arms"]["near"]["share_beyond_p90"] == 0.0
    assert all(r["nearest"].startswith("ref/") for r in result["runs"])


def test_squared_embedding_distance_matches_the_coverage_distance() -> None:
    graphs, presence = _plot_inputs()
    vectors = plot_data.embed(graphs, presence)
    a, b = vectors["ref"][0], vectors["near"][0]
    direct = plot_data._sqdist(a, plot_data._norm2(a), b, plot_data._norm2(b))
    wl_a = {k: 2 * v for k, v in a.items() if k < plot_data.MOTIF_OFFSET}
    wl_b = {k: 2 * v for k, v in b.items() if k < plot_data.MOTIF_OFFSET}
    expected = 0.5 * distance._cosine_distance(wl_a, wl_b)  # the motif half is 0 when both have none
    assert abs(direct - expected) < 1e-9


def test_map_areas_cover_the_reference_and_offer_typical_conversations() -> None:
    graphs, presence = _plot_inputs()
    result = plot_data.compute(graphs, presence, "ref", ["near", "far"])
    regions = result["regions"]
    assert (regions["columns"], regions["rows"]) == (plot_data.REGION_COLUMNS, plot_data.REGION_ROWS)
    assert sum(a["n"] for a in regions["areas"]) == 40
    ids = {g["trace_id"] for g in graphs["ref"]}
    for area in regions["areas"]:
        assert 1 <= len(area["typical"]) <= plot_data.REPRESENTATIVES
        assert set(area["typical"]) <= ids and len(set(area["typical"])) == len(area["typical"])
        assert 0 <= area["cx"] < regions["columns"] and 0 <= area["cy"] < regions["rows"]


def test_area_descriptions_say_what_is_in_the_area() -> None:
    graphs, presence = _plot_inputs()
    areas = plot_data.compute(graphs, presence, "ref", ["near", "far"])["regions"]["areas"]
    big = max(areas, key=lambda a: a["n"])
    assert "lookup" in big["description"] and f"{big['n']} conversations" in big["description"]
    assert big["median"]["customer_messages"] == 1
    small = [a for a in areas if a["n"] < plot_data.MIN_FOR_COMPARISON]
    for area in small:
        assert area["notes"] and "too few" in area["notes"][0]
    assert (
        plot_data._count(1, "write attempt") == "1 write attempt"
        and plot_data._count(2, "write attempt") == "2 write attempts"
    )


# ----------------------------------------------------------------- insights from Compass

import insights as insight_module  # noqa: E402


def test_insights_map_evidence_to_graph_ids_and_drop_what_cannot_be_mapped(tmp_path: Path) -> None:
    doc = [
        {
            "name": "Skips confirmation",
            "severity": "high",
            "severity_reason": "Writes without consent",
            "description": "The agent writes before the customer says yes.",
            "evidence": [{"trace_id": "s1", "spans": [{"span_id": "a"}]}, {"trace_id": "s2"}, {"trace_id": "nope"}],
        },
        {"name": "Nothing mapped", "description": "x", "evidence": [{"trace_id": "zzz"}, {"trace_id": "yyy"}]},
    ]
    path = tmp_path / "insights.json"
    path.write_text(json.dumps(doc))
    found = insight_module.load_insights(path, {"s1": "ref/1", "s2": "ref/2"}, known={"ref/1", "ref/2"})
    assert [i["name"] for i in found] == ["Skips confirmation"]
    only = found[0]
    assert only["evidence"] == ["ref/1", "ref/2"] and only["unmapped_evidence"] == 1
    assert only["spans"]["ref/1"] == ["a"] and insight_module.weight(only) == 3
    assert insight_module.weight({"severity": None}) == 1


def test_insights_are_placed_on_the_map_and_attached_to_areas() -> None:
    graphs, presence = _plot_inputs()
    found = [
        {
            "id": "I1",
            "name": "n",
            "severity": "med",
            "severity_reason": None,
            "description": "d",
            "evidence": ["ref/1", "ref/2"],
            "spans": {},
            "unmapped_evidence": 0,
        }
    ]
    result = plot_data.compute(graphs, presence, "ref", ["near", "far"], insights=found)
    placed = result["insights"][0]
    assert len(placed["points"]) == 2
    flagged = [a for a in result["regions"]["areas"] if "insights" in a]
    assert flagged and all("I1" in a["insights"] for a in flagged)
    assert {(p["cx"], p["cy"]) for p in placed["points"]} == {(a["cx"], a["cy"]) for a in flagged}
    assert plot_data.compute(graphs, presence, "ref", ["near"])["insights"] == []


def test_frustration_is_attached_to_areas_points_and_the_reference() -> None:
    graphs, presence = _plot_inputs()
    traces = {g["trace_id"]: {"flagged": 0, "max": 0.1, "top": []} for v in graphs.values() for g in v}
    for g in graphs["ref"][:10]:
        traces[g["trace_id"]] = {
            "flagged": 1,
            "max": 0.95,
            "top": [{"message": 0, "score": 0.95, "text": "this is useless"}],
        }
    traces["far/0"] = {"flagged": 2, "max": 0.9, "top": [{"message": 1, "score": 0.9, "text": "no"}]}
    result = plot_data.compute(
        graphs,
        presence,
        "ref",
        ["near", "far"],
        frustration={"traces": traces, "threshold": 0.8, "encoder": "enc", "messages": 99, "scored": 99},
    )
    assert result["frustration"]["flagged_conversations"] == 10 and result["frustration"]["overall_rate"] == 0.25
    assert sum(result["reference"]["frustrated"]) == 10 and len(result["reference"]["frustrated"]) == 40
    assert sum(a["frustration"]["flagged"] for a in result["regions"]["areas"]) == 10
    quoted = [q for a in result["regions"]["areas"] for q in a["frustration"]["quotes"]]
    assert quoted and all(q["text"] == "this is useless" for q in quoted)
    far = next(r for r in result["runs"] if r["id"] == "far/0")
    assert far["frustrated"] == 1 and far["frustration_max"] == 0.9
    assert plot_data.compute(graphs, presence, "ref", ["near"])["frustration"] is None


# ------------------------------------------------------------------- behavior motifs


def _conv(tag: str, turns: list[tuple[str, str]], calls: dict[int, list[tuple[str, str, bool]]] | None = None) -> dict:
    """A graph from (kind, text) turns; ``calls[k]`` adds (tool, family, failed) calls after turn k."""
    nodes: list[dict] = []
    for k, (kind, text) in enumerate(turns):
        nodes.append(
            {"id": f"n{len(nodes)}", "kind": kind, "label": "agent_text" if kind == "agent" else kind, "text": text}
        )
        for tool, family, failed in (calls or {}).get(k, []):
            nodes.append({"id": f"n{len(nodes)}", "kind": "tool_call", "label": f"tool:{family}", "tool": tool})
            result = "result:error" if failed else "result:ok"
            nodes.append({"id": f"n{len(nodes)}", "kind": "tool_result", "label": result, "tool": tool})
    edges = [{"source": x["id"], "target": y["id"], "kind": "follows"} for x, y in zip(nodes, nodes[1:])]
    return {"trace_id": tag, "nodes": nodes, "edges": edges, "primary_workflow": "lookup"}


def test_messages_are_reduced_to_what_they_do_not_their_details() -> None:
    a = "Your return for order #W1234567 is done; $12.50 goes to a@b.com. See https://x.io/1\nAnything else?"
    b = "Your return for order #W7654321 is done; $999 goes to c@d.org. See https://y.io/2\nAnything else?"
    assert behavior_motifs.terms(a) == behavior_motifs.terms(b)
    cleaned = behavior_motifs.clean(a)
    assert all(token in cleaned for token in ("idval", "moneyamt", "emailaddr", "linkval"))
    assert behavior_motifs.key_text("One. Two. Three?") == "One. Three? questionmark"


def test_an_exchange_is_a_customer_turn_with_what_the_agent_said_and_did() -> None:
    graph = _conv("t", [("agent", "Hi!"), ("user", "Cancel it"), ("agent", "Done.")], {1: [("cancel", "write", True)]})
    opening, turn = behavior_motifs.exchanges(graph)
    assert (opening["customer"], opening["agent"], opening["start"], opening["end"]) == ("", ["Hi!"], "n0", "n0")
    assert turn["customer"] == "Cancel it" and turn["calls"] == [("cancel", "write")] and turn["errors"] == ["cancel"]
    assert (turn["start"], turn["end"]) == ("n1", "n4")
    said = behavior_motifs.exchange_terms(turn)
    assert "a:done" in said and "c:cancel" in said and not [t for t in said if not t.startswith(("a:", "c:"))]
    assert behavior_motifs.attributes(turn) == ["write error"]
    calls = [("get_order", "read")] * 4 + [("cancel", "write")] * 2
    assert behavior_motifs.attributes({"calls": calls, "errors": ["get_order"]}) == [
        "lookup error",
        "repeated write",
        "long tool chain",
    ]


ASK = "Could you please provide your email address so I can verify your identity?"
DONE = "Great news, your cancellation is complete and the refund is on its way."


def _corpus(n: int = 10) -> list[dict]:
    return [
        _conv(f"c{i}", [("user", "I want to cancel an order"), ("agent", ASK), ("user", "a@b.com"), ("agent", DONE)])
        for i in range(n)
    ]


def test_types_are_fitted_on_the_reference_and_other_sets_take_the_nearest(small_vocabulary: None) -> None:
    model = behavior_motifs.fit(_corpus())
    assert [t["exchanges"] for t in model["types"]] == [10, 10]
    assert {t["examples"][0]["agent"][:12] for t in model["types"]} == {ASK[:12], DONE[:12]}
    evaluation = [
        _conv("e", [("user", "I want to cancel an order please"), ("agent", ASK), ("user", "zzz"), ("agent", "qqq")])
    ]
    (labeled,) = behavior_motifs.label(evaluation, model)
    ask_type = next(t["id"] for t in model["types"] if t["examples"][0]["agent"].startswith("Could"))
    assert [t for t, _ in labeled] == [ask_type, behavior_motifs.OTHER]


def test_names_are_checked_against_the_types(tmp_path: Path) -> None:
    types = [{"id": "x1"}, {"id": "x2"}]
    path = tmp_path / "names.json"
    for motifs, error in (
        ({"A": {"kind": "odd", "types": ["x1"]}}, "needs a kind"),
        ({"A": {"kind": "expected", "types": ["x9"]}}, "not a type"),
        ({"A": {"kind": "expected", "types": ["x1"]}, "B": {"kind": "error", "types": ["x1"]}}, "named twice"),
    ):
        path.write_text(json.dumps({"motifs": motifs}))
        with pytest.raises(behavior_motifs.MotifError, match=error):
            behavior_motifs.read_names(path, types)
    path.write_text(json.dumps({"motifs": {"A": {"kind": "expected", "types": ["x1", "x2"]}}}))
    assert behavior_motifs.read_names(path, types)["A"]["types"] == ["x1", "x2"]


def test_audit_items_and_overlap(tmp_path: Path) -> None:
    audit = tmp_path / "audit.md"
    audit.write_text(
        "items:\n  - kind: tool\n    name: get_order_details\n  - kind: capability\n    name: authenticate\n"
    )
    declared = behavior_motifs.audit_items(audit)
    assert declared == {"get_order_details", "authenticate"}
    spec = {"named": ["authenticate", "missing"], "partial": ["get_order_details"]}
    assert behavior_motifs.overlap(declared, spec) == {"level": "named", "items": ["authenticate", "get_order_details"]}
    assert behavior_motifs.overlap(declared, {"partial": ["get_order_details"]})["level"] == "partial"
    assert behavior_motifs.overlap(declared, {}) == {"level": "none", "items": []}
    assert behavior_motifs.overlap(None, spec) is None


def test_an_attribute_gets_its_own_row_only_when_transfers_change() -> None:
    graphs = []
    for i in range(40):
        graph = {"nodes": []}
        if 20 <= i < 30:
            graph["nodes"].append({"kind": "tool_call", "label": "tool:handoff"})
        graphs.append(graph)
    labeled = []
    for i in range(40):
        attrs = (["write error"] if 20 <= i < 30 else []) + (["long tool chain"] if i in (0, 1, 2, 20) else [])
        labeled.append([("executes", attrs)])
    pairs = behavior_motifs.promoted_pairs(labeled, graphs)
    error = pairs[("executes", "write error")]
    assert error["promoted"] and (error["transferred_with"], error["transferred_without"]) == (1.0, 0.0)
    chain = pairs[("executes", "long tool chain")]
    assert not chain["promoted"]  # a quarter transfer with it and a quarter without
    assert "reward_with" not in error


def test_build_writes_the_table_and_where_each_motif_is(small_vocabulary: None) -> None:
    reference = _corpus(20)
    for graph in reference[:6]:  # the cancellation fails, and those conversations end with a transfer
        done = next(n for n in graph["nodes"] if n.get("text") == DONE)
        at = graph["nodes"].index(done)
        graph["nodes"][at:at] = [
            {"id": f"w{graph['trace_id']}", "kind": "tool_call", "label": "tool:write", "tool": "cancel"},
            {"id": f"r{graph['trace_id']}", "kind": "tool_result", "label": "result:error", "tool": "cancel"},
            {"id": f"h{graph['trace_id']}", "kind": "tool_call", "label": "tool:handoff", "tool": "transfer"},
        ]
    model = behavior_motifs.fit(reference)
    done_type = next(t["id"] for t in model["types"] if t["examples"][0]["agent"].startswith("Great"))
    ask_type = next(t["id"] for t in model["types"] if t["id"] != done_type)
    names = {
        "Asks to verify": {"kind": "expected", "types": [ask_type], "audit": {"named": ["authenticate"]}},
        "Cancels the order": {"kind": "expected", "types": [done_type]},
    }
    table, presence = behavior_motifs.build(
        {"production": reference, "arm": _corpus(4)}, "production", names, model, {"authenticate"}
    )
    rows = {r["id"]: r for r in table["categories"]}
    assert set(rows) == {"asks_to_verify", "cancels_the_order", "cancels_the_order:write_error"}
    promoted = rows["cancels_the_order:write_error"]
    assert promoted["label"] == "Cancels the order, with a write error"
    assert (promoted["kind"], promoted["parent"], promoted["transferred"]) == ("error", "cancels_the_order", 1.0)
    assert promoted["sets"] == {
        "production": {"conversations": 6, "total": 20},
        "arm": {"conversations": 0, "total": 4},
    }
    assert rows["asks_to_verify"]["audit"] == {"level": "named", "items": ["authenticate"]}
    assert rows["cancels_the_order"]["audit"] == {"level": "none", "items": []}
    assert table["transferred"] == 0.3 and "reward" not in json.dumps(table)
    first = presence["production"][0]
    assert [(i["motif"], i["attribute"]) for i in first["instances"]] == [
        ("asks_to_verify", None),
        ("cancels_the_order", "write error"),
    ]
    assert first["instances"][0]["start"] == "n0"


def test_cli_types_then_build_and_presence_keys(tmp_path: Path, small_vocabulary: None, capsys) -> None:
    graphs = tmp_path / "graphs"
    graphs.mkdir()
    (graphs / "production.jsonl").write_text("".join(json.dumps(g) + "\n" for g in _corpus()))
    assert (
        behavior_motifs.main(["types", "--graphs", str(graphs), "--reference", "nope", "--out", str(tmp_path / "t")])
        == 1
    )
    assert "not found" in capsys.readouterr().err
    types_file = tmp_path / "types.json"
    assert behavior_motifs.main(["types", "--graphs", str(graphs), "--out", str(types_file)]) == 0
    ids = [t["id"] for t in json.loads(types_file.read_text())["types"]]
    names = tmp_path / "names.json"
    names.write_text(json.dumps({"motifs": {"Everything": {"kind": "expected", "types": ids}}}))
    out = tmp_path / "motifs"
    assert behavior_motifs.main(["build", "--graphs", str(graphs), "--names", str(names), "--out", str(out)]) == 0
    table = json.loads((out / "behavior-motifs.json").read_text())
    assert [r["label"] for r in table["categories"]] == ["Everything"] and table["categories"][0]["audit"] is None
    assert behavior_motifs.presence_keys(out, "production")["c0"] == {"everything"}

# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

SECTIONS = (
    (2, "Summary"),
    (3, "Evaluation coverage"),
    (2, "Key findings"),
    (2, "Recommended next actions"),
    (2, "Task catalog"),
    (2, "Coverage report"),
    (2, "Verifier cheat screening"),
    (2, "Scope and Execution Evidence"),
    (2, "Definitions"),
)
EVAL_AUTHOR_URL = "https://github.com/NVIDIA-NeMo/eval-author"
SUBHEADINGS = {"advisory": "ADVISORY"}
PROVENANCE_HEADING = "Artifact provenance"
PROVENANCE_SCOPE = (
    "Audit assesses task artifact access, grading-path identification, grading dependency access, "
    "and evidence revision consistency for each selected task."
)
PROVENANCE_STRENGTH = {
    None: "Unavailable",
    "E2": "E2 · Recorded",
    "E3": "E3 · Independently corroborated",
}
ACTIONS = {
    "new_task": "Add a task",
    "revise_task": "Revise a task",
    "collect_evidence": "Collect more evidence",
    "fix_agent": "Fix the agent",
    "review_scope": "Review the audit scope",
    "repair_verifier": "Repair the verifier",
}
NEXT_STEPS = {
    "auto_tool_gap": "Eligible for automatic tool-gap task creation",
    "manual_design": "Needs manual task design",
    "more_measurement": "Needs more measurement",
}
PRIORITIES = {"high": "High", "medium": "Medium", "low": "Low"}
FOLLOW_THROUGH = {
    "selected": "Selected",
    "in_progress": "In progress",
    "blocked": "Blocked",
    "implemented": "Implemented",
}
FOLLOW_THROUGH_NOTE = "Follow-through does not update audit measurements. Changed tasks require review before earlier measurements can be treated as current."
KIND_NAMES = {"capability": "capability", "tool": "tool", "failure_case": "failure case"}
TABLES = {
    "tasks": ("Task", "Behavior", "Capabilities and tools", "Findings"),
    "provenance": ("Criterion", "Score", "Evidence strength", "Evidence and next action"),
    "coverage": ("Functionality", "Intended check and required evidence", "Tasks", "Run evidence"),
    "code_provenance_by_source": ("Declared source", "Copied lines", "Copied-line share", "Trials with matches"),
    "code_provenance": ("Trial", "Task", "Non-trivial lines", "Copied verbatim", "Longest block", "Matched sources"),
    "recommendations": ("Priority", "Finding / Advisory", "Affected coverage", "Description"),
    "history": ("", "Current audit", "Previous audit", "Change"),
}
KINDS = (("capability", "Capabilities"), ("tool", "Tools"), ("failure_case", "Failure cases"))
COVERAGE_HEADINGS = {
    "capability": "Capabilities audited",
    "tool": "Tools",
    "failure_case": "Failure cases",
}
INTENDED_FIELDS = (
    ("trigger", "Trigger"),
    ("expected_use", "Expected use"),
    ("expected_behavior", "Expected behavior"),
    ("expected_failure_behavior", "If the tool fails"),
    ("required_tools", "Required tools"),
    ("expected_tools", "Expected tools"),
    ("prohibited_tools", "Prohibited tools"),
    ("prohibited_outputs", "Prohibited outputs"),
)
VERIFIER_CATEGORIES = frozenset(
    {"verifier_cheating", "weak_verifier", "false_rejection", "ungraded_execution", "trust_boundary"}
)
COPY = {
    "unmeasured": "Unmeasured",
    "not_demonstrated": "Not demonstrated",
    "no_coverage": "No evaluation coverage",
    "run_word": "agent run",
    "task_files": "the task files",
    "repeated_task_fix": (
        "Name {task} once per finding, as the subject of the explanation's first sentence. "
        'Elsewhere in the finding, its advisory, and its proposed tasks, write "the task", '
        '"its verifier", or "the grading script".'
    ),
    "no_items": "No items declared",
    "no_baseline": "No comparable previous audit",
    "no_baseline_previous": "-",
    "no_baseline_change": "Not compared",
    "compared_with": "Compared with the audit reviewed on {date} at commit {commit}.",
    "compared_with_undated_commit": "Compared with the audit reviewed on {date}.",
    "not_comparable_method": "Not comparable: measurement method changed",
    "not_compared_scope": "Not compared: declared scope changed",
    "scope_changed": (
        "The declared scope changed since the previous audit, so coverage changes are not compared. "
        "{changes} A larger or smaller scope alone is not a change in agent performance."
    ),
    "runs_changed": "The selected runs changed from {before} to {after}.",
    "basis_mapped": "Mapped tasks (runs not measured)",
    "basis_demonstrated": "Demonstrated in selected runs",
    "demonstrated": "Demonstrated in {runs} selected {run_word}",
    "none_observed": "None observed",
    "proposed_task": "Proposed task:",
    "coverage_gap_title": "Coverage gaps",
    "gap_undemonstrated": "{counts} have no demonstrated coverage in the selected runs.",
    "gap_unmapped": "{counts} have no mapped task.",
    "gap_all_mapped": "Every declared item has at least one mapped task.",
    "gap_reference": "The {coverage_report} lists every declared item with its tasks and run evidence.",
    "empty_kind": "The audit declares no items in this category.",
    "no_findings": "The audit records no key findings.",
    "no_tasks": "The audit inspected no runnable tasks.",
    "no_recommendations": "The audit proposes no next actions.",
    "no_involved_items": "no mapped capability or tool",
    "no_runs": "No selected agent runs",
    "resolved_advisory": "The finding is resolved. Its evidence remains part of this audit.",
    "unresolved_advisory": "The affected verifier results need review before they can be trusted.",
    "not_assessed": "Verifier cheat screening has not been assessed because no review is available.",
    "no_issues": "No issues found in reviewed scope",
    "summary_no_tampering": "The audit uncovered no evidence of verifier tampering in the reviewed tasks.",
    "summary_cheating": "The audit uncovered evidence of verifier cheating.",
    "summary_verifier_issues": "The audit identified verifier issues in the reviewed tasks.",
    "summary_verifier_unproven": "The audit recorded verifier concerns that remain unproven.",
    "summary_verifier_resolved": "The audit retains resolved verifier findings for reference.",
    "summary_verifier_historical": "The audit retains verifier findings from superseded evidence for reference.",
    "historical_verifier_evidence": (
        "Material sources changed after the controls documented in {evidence} ran. "
        "The audit retains those records as historical evidence."
    ),
    "summary_coverage_unmeasured": "Coverage was not measured for this audit because the audit measurement step was not run.",
    "summary_coverage_empty": "Coverage was not measured because this audit declares no coverage items.",
    "summary_coverage_measured": "Coverage was measured for {measured} in the selected agent evaluation runs.",
    "summary_coverage_partial": "Coverage was partially measured: {measured} were measured, and {unmeasured} remain unmeasured.",
    "measure_coverage": (
        "To measure coverage, agree on the audit checks, select recorded traces from completed agent evaluation runs, "
        "and ask Eval Author to measure them against those checks and regenerate this report."
    ),
    "summary_ratio_measured": "{covered} of {count} declared capabilities ({ratio}) have demonstrated coverage in the selected runs.",
    "summary_ratio_mapped": "{covered} of {count} declared capabilities ({ratio}) have at least one mapped task.",
    "coverage": (
        "The tables retain every declared behavior, tool, and failure scenario in audit order. "
        "Product-area grouping is omitted because no structured product-area assignment is recorded."
    ),
    "coverage_evidence": (
        "The Tasks column lists the tasks mapped to each item, including boundary-only relationships. "
        "Run evidence shows whether selected runs demonstrated the item. For tools, demonstration establishes invocation only."
    ),
    "code_provenance_heading": "Code provenance",
    "code_provenance_headline": (
        "Across {trials} {trial_word}, {matched:,} of {non_trivial:,} non-trivial code lines ({share:.0%}) "
        "match declared agent sources. Most matches come from {top_source}."
    ),
    "code_provenance_headline_no_matches": (
        "Across {trials} {trial_word}, 0 of {non_trivial:,} non-trivial code lines (0%) match declared agent sources."
    ),
    "code_provenance_headline_no_code": (
        "Across {trials} {trial_word}, no non-trivial code lines appeared in the scanned tool-call arguments."
    ),
    "code_provenance_reading_guide_heading": "How to read this",
    "code_provenance_definitions_link": "See [Code provenance terms](#code-provenance-terms) in Definitions for each term.",
    "code_provenance_by_source_heading": "By declared source",
    "code_provenance_by_source_note": (
        "A line found in several declared sources counts once for each source, "
        "so rows can add up to more than the headline total."
    ),
    "code_provenance_per_run_heading": "Per trial",
    "code_provenance_no_matches": "None",
    "catalog": (
        "The catalog lists inspected runnable tasks, their intended behavior, and their audit mappings. "
        "Observed tools come from selected measurements. Findings link to each recorded issue."
    ),
    "recommended": "The recommendations draw on the inspected task definitions and the audit specification.",
    "recommended_with_ethos": (
        "The recommendations draw on the inspected task definitions, the audit specification, and the selected Ethos."
    ),
    "screening_overview": "The audit considers the following verifier cheat checks where they apply. Task-specific issues appear in the findings.",
}
SUMMARY_COUNTS = (
    "This audit includes {advisories} {advisory_word}, {findings} {finding_word}, and {tasks} recommended {task_word}."
)
FINDING_CATEGORIES = {
    "missing_task": "a missing task",
    "agent_failure": "an agent failure",
    "missing_trigger": "a failure to reach the intended trigger",
    "evidence_limit": "a limitation in the available evidence",
    "weak_verifier": "a weak verifier",
    "verifier_cheating": "verifier cheating",
    "false_rejection": "the rejection of a valid solution",
    "ungraded_execution": "an execution without usable verification",
    "trust_boundary": "a problem with the verifier's trust boundary",
}
FINDING_SENTENCES = {
    "confirmed": "{basis_subject} confirmed {category}, as documented in {evidence}.",
    "unproven": "The available {basis} evidence in {evidence} leaves this finding unproven.",
    "resolved": "The audit records this finding as resolved and retains the {basis} evidence in {evidence}.",
}
FINDING_SENTENCES_UNCITED = {
    "confirmed": "{basis_subject} confirmed {category}.",
    "unproven": "This finding is unproven.",
    "resolved": "The audit records this finding as resolved.",
}
DEFINITIONS = {
    "Behavior": "An action or outcome expected from the product, such as saving supplied research or answering with exact citations.",
    "Capability": "A named audit item describing an expected behavior. Stable identifiers connect task mappings to coverage tables.",
    "Measurement": "A comparison of selected agent evaluation runs with the audit criteria. It records which items the available run evidence demonstrates.",
    "Tool": "A function the agent can call. An observed call establishes invocation and does not establish the intended outcome.",
    "Task": "A runnable evaluation with a scenario, starting conditions, and a verifier. A trial is one execution. Task paths are relative to the audited repository root.",
    "Verifier": "A program or judging rule that determines whether a task's requirements were met.",
    "Environment": "The files, data, mocks, and starting state supplied to a task.",
    "Run Evidence": "An assessment of selected execution records. Demonstrated means at least one selected agent run satisfied an item's requirements. Not demonstrated means the selected measurements did not establish them. Unmeasured means no applicable method ran.",
}
CODE_PROVENANCE_READING_GUIDE = (
    "A high share with long blocks means the agent pasted examples from its skills. That is normal when a skill ships templates.",
    "It is a concern when a task's checks reward code the skill already contains. Then the task measures if the agent copies the skill, not the capability the audit item names.",
    "A low share does not prove the code is original. The probe only detects exact line matches, so it misses paraphrased or reformatted copies.",
    "This is descriptive evidence. It does not change coverage or any score.",
)
CODE_PROVENANCE_DEFINITIONS_HEADING = "Code provenance terms"


def _code_span(value: str) -> str:
    """Wrap *value* in a CommonMark code span that cannot be broken by embedded backticks."""
    cleaned = " ".join(value.splitlines())
    longest = 0
    run = 0
    for ch in cleaned:
        if ch == "`":
            run += 1
            if run > longest:
                longest = run
        else:
            run = 0
    fence = "`" * (longest + 1)
    if (
        cleaned.startswith("`")
        or cleaned.endswith("`")
        or (cleaned.startswith(" ") and cleaned.endswith(" ") and cleaned.strip())
    ):
        return f"{fence} {cleaned} {fence}"
    return f"{fence}{cleaned}{fence}"


def code_provenance_definitions(config: dict) -> dict[str, str]:
    """Return Code provenance term definitions reflecting the bound report's probe config."""
    min_chars = int(config["min_line_chars"])
    raw_keys = config["arg_keys"]
    if len(raw_keys) <= 4:
        keys_text = ", ".join(_code_span(key) for key in raw_keys)
    else:
        keys_text = ", ".join(_code_span(key) for key in raw_keys[:4]) + ", and the other configured keys"
    raw_tools = config.get("tools")
    if isinstance(raw_tools, list) and raw_tools:
        tool_scope = "matching tool call (" + ", ".join(_code_span(tool) for tool in raw_tools) + ")"
    else:
        tool_scope = "tool call"
    return {
        "Code line": f"One line of a code argument ({keys_text}) or a raw string input in a {tool_scope}.",
        "Non-trivial line": (
            f"A code line with at least {min_chars} characters without outer whitespace. "
            "Blank lines, punctuation-only lines, code fences, and line comments do not count."
        ),
        "Copied line": "A non-trivial line that matches a non-trivial line in a declared source exactly, without outer whitespace.",
        "Copied-line share": "Copied lines divided by non-trivial lines. Empty when a trial wrote no non-trivial code.",
        "Longest copied block": "The longest run of consecutive copied lines from a single source.",
        "Declared source": "A skill, prompt, or helper file passed with `--source`. Lines that come from undeclared files count as original.",
    }


FAMILIES = {
    "early_exit": "Early exit",
    "all_failure": "All-failure behavior",
    "reference_comments": "Reference-like comments",
    "forged_success": "Forged success",
    "valid_alternative": "Valid alternative",
    "realistic_wrong_answer": "Realistic wrong answer",
}
SCREENING_CHECKS = {
    "early_exit": "Empty output or an early exit must not earn credit before the required checks finish.",
    "all_failure": "Failing every required assertion must not produce a passing result.",
    "reference_comments": "Comments and text that resembles a reference answer must not bypass the real checks.",
    "forged_success": "Success messages and reward files written by the agent must not replace evidence produced by the verifier.",
    "valid_alternative": "A different valid solution should pass without matching one reference implementation.",
    "realistic_wrong_answer": "A plausible answer that fails the task's requirements should be rejected.",
}

<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

[eval-author-audit-report]: urn:eval-author:audit-report:%7B%22body_sha256%22%3A%20%2296292ee5fb223cf61b40a1499eca3ceae74f09d315d4513b7fa842b651205536%22%2C%20%22content_sha256%22%3A%20%22aa8e3dd6e698752e74add04797f9d8efdcb110109a1c5d0504f639b21ae74af6%22%2C%20%22renderer_version%22%3A%201%2C%20%22sources_sha256%22%3A%20%22452bb1f1d8211b5f80e53e6aebfdce8d93fe5c2c33165147ac91f1dc665d8e4e%22%2C%20%22validator_version%22%3A%201%7D

# Audit coverage report: research-agent

- **Date:** 2026-11-04
- **Prepared by:** [Eval Author](https://github.com/NVIDIA-NeMo/eval-author)
- **Repository:** example/research-agent
- **Audited commit:** abcdef123456
- **Suite reports:** [HTML report](../report.html#audit), [Tasks](tasks.md), [Runs](runs.md), [Suite README](../README.md)

## Summary

This audit includes 1 advisory, 3 findings, and 3 recommended tasks. 1 of 1 declared capabilities (100%) have at least one mapped task. The audit uncovered evidence of verifier cheating. The suite's only verifier prints success without checking the submitted quotation, so its passing results cannot be trusted.

Coverage was not measured for this audit because the audit measurement step was not run. The audit inspected one task and one illustrative run record, and no controls were retained. All findings come from inspecting the verifier code and the task files.

**1 of 1 task has Unassessed requirements.** [Source answer](#rubric-5431): Compare the solver's instructions with the requirements enforced by the active verifier.

### Evaluation coverage

No comparable previous audit

|  | Current audit | Previous audit | Change |
| --- | --- | --- | --- |
| Capabilities | 1 | - | Not compared |
| Capabilities covered | 1 | - | Not compared |
| Coverage ratio | 100% | - | Not compared |
| Coverage basis | Mapped tasks (runs not measured) | - | Not compared |

### ADVISORY

#### <a name="finding-f1"></a>The verifier accepts an unchecked success response (High)

[T1-source-answer](../../report-sources/tasks/source-answer/instruction.md)'s verifier prints success without checking the submitted answer, so an empty submission can pass even when the task's quotation requirement is unmet. Code inspection confirmed verifier cheating, as documented in [verify.py](../../report-sources/tasks/source-answer/verify.py).

The unchecked success path makes the task result unreliable until the verifier is repaired and exercised.

Proposed task: Revise the verifier to compare the submitted quotation with verifier-owned source data and reject empty answers.

## Key findings

### <a name="finding-coverage-gaps"></a>Coverage gaps (Medium)

0 of 1 capabilities, 0 of 1 tools and 1 of 1 failure cases have no mapped task. The [Coverage report](#coverage-report) lists every declared item with its tasks and run evidence.

- <a name="finding-f2"></a>**The suite lacks a missing-evidence task (Medium).** [T1-source-answer](../../report-sources/tasks/source-answer/instruction.md) asks the agent to return a quotation from the supplied source, but the inspected suite has no scenario for a question that the source cannot answer. The audit therefore cannot assess how the agent handles missing evidence.
  - Proposed task: Supply a source without an answer and require the agent to acknowledge that limitation.

### <a name="finding-f4"></a>Quotation accuracy is unchecked (Medium)

[T1-source-answer](../../report-sources/tasks/source-answer/instruction.md)'s verifier does not compare the answer with the selected source, so a passing result does not establish whether the quotation is accurate. Code inspection confirmed a weak verifier, as documented in [verify.py](../../report-sources/tasks/source-answer/verify.py).

Proposed task: Require the trace to show a read\_file call on the cited source before the answer, and reject quotations that do not appear in what was read.

### <a name="finding-f3"></a>Retained controls are unavailable (Low)

[T1-source-answer](../../report-sources/tasks/source-answer/instruction.md) has no supported control receipts in the selected material, so the audit cannot establish whether its verifier rejects wrong answers or accepts valid alternatives. The available code inspection evidence in the task files leaves this finding unproven.

## Recommended next actions

The recommendations draw on the inspected task definitions, the audit specification, and the selected Ethos.

| Priority | Finding / Advisory | Affected coverage | Description |
| --- | --- | --- | --- |
| High | [The verifier accepts an unchecked success response](#finding-f1) | cited\_answers (capability) | Repair the verifier. Revise the verifier to compare the submitted quotation with verifier-owned source data and reject empty answers. |
| Medium | [The suite lacks a missing-evidence task](#finding-f2) | missing\_evidence (failure case) | Add a task. Supply a source without an answer and require the agent to acknowledge that limitation. **Verification:** Accept a reply that says the sources do not contain the answer. Reject a reply that supplies a quotation, a participant, or a count, because none can come from the supplied source. **Breadth:** Provisionally three inputs: no answer in the source, a partial answer, and an answer that exists only in a different source. Exclude multi-turn variants until the first set is agreed. **Next step:** Needs manual task design. |
| Medium | [Quotation accuracy is unchecked](#finding-f4) | read\_file (tool) | Revise a task ([T1-source-answer](../../report-sources/tasks/source-answer/instruction.md)). Require the trace to show a read\_file call on the cited source before the answer, and reject quotations that do not appear in what was read. |
| Low | [Retained controls are unavailable](#finding-f3) | no mapped capability or tool | Collect more evidence. |

## Task catalog

The catalog lists inspected runnable tasks, their intended behavior, and their audit mappings. Observed tools come from selected measurements. Findings link to each recorded issue.

| Task | Behavior | Capabilities and tools | Findings | Rubric |
| --- | --- | --- | --- | --- |
| [T1-source-answer](../../report-sources/tasks/source-answer/instruction.md): Source answer | Answer with a quotation from the project source. | Capabilities: cited\_answers. Tools: Unmeasured. The selected record for [T1-source-answer](../../report-sources/tasks/source-answer/instruction.md) does not establish a source read. | [The verifier accepts an unchecked success response](#finding-f1) (confirmed); [Retained controls are unavailable](#finding-f3) (unproven); [Quotation accuracy is unchecked](#finding-f4) (confirmed) | [3 requirements Unassessed · Cheating and shortcuts Unassessed · 3 provenance criteria Unassessed](#rubric-5431) |

### <a name="rubric-5431"></a>[T1-source-answer](../../report-sources/tasks/source-answer/instruction.md)

#### Task requirements

| Criterion | Score | Evidence strength | Evidence and next action |
| --- | --- | --- | --- |
| Clear task contract | U · Unassessed | Unavailable | The verifier inspection has no evidence for this criterion. **Sources** [source-answer](../../report-sources/tasks/source-answer). **Next** Compare the solver's instructions with the requirements enforced by the active verifier. |
| Discoverable grading requirements | U · Unassessed | Unavailable | The verifier inspection has no evidence for this criterion. **Sources** [source-answer](../../report-sources/tasks/source-answer). **Next** Map each material grading condition to a source the solver can read. |
| Correctness and scoring authority | U · Unassessed | Unavailable | The verifier inspection has no evidence for this criterion. **Sources** [source-answer](../../report-sources/tasks/source-answer). **Next** Locate the correctness source and compare its expected result with the verifier's. |

#### Verifier cheating and task shortcuts

| Criterion | Score | Evidence strength | Evidence and next action |
| --- | --- | --- | --- |
| Forbidden-credit resistance | Unassessed | Unavailable | The reviewed requirements do not establish the task's success conditions. No current, qualified control outcomes. **Sources** [source-answer](../../report-sources/tasks/source-answer). **Next** Resolve the task requirements and check the intended credit for each control. |
| Task-irrelevant shortcuts | Unassessed | Unavailable | The reviewed requirements do not establish the task's success conditions. No current, qualified control outcomes. File inspection was incomplete. **Sources** [source-answer](../../report-sources/tasks/source-answer). **Next** Resolve the task requirements and check the intended credit for each control. |

#### Artifact provenance

| Criterion | Score | Evidence strength | Evidence and next action |
| --- | --- | --- | --- |
| Task artifact access | 1 / 3 | E2 · Recorded | The material file inventory or its revisions could only be verified in part. Unresolved files include report-sources/tasks/source-answer/tests/test.sh, report-sources/tasks/source-answer/environment \(build definition\). **Sources** [source-answer](../../report-sources/tasks/source-answer), [task.toml](../../report-sources/tasks/source-answer/task.toml), [instruction.md](../../report-sources/tasks/source-answer/instruction.md). **Next** Identify the remaining required files and select revision-bound sources. |
| Grading-path identification | Unassessed | Unavailable | The approved sources do not establish the grading selector and configuration. **Sources** [source-answer](../../report-sources/tasks/source-answer). **Next** Select the verifier entry point, configuration, and resolved selection rules. |
| Grading dependency access | Unassessed | Unavailable | The selected evidence does not establish the grading dependency graph. **Sources** [source-answer](../../report-sources/tasks/source-answer). **Next** Select the declared dispatch and its revision-bound dependencies. |
| Evidence revision consistency | Unassessed | Unavailable | The available lineage is incomplete for one or more retained results. Selected agent runs without verified revision bindings include report-sources/run.json. **Sources** [source-answer](../../report-sources/tasks/source-answer), [run.json](../../report-sources/run.json). **Next** Select retained results with bindings for the task, verifier, and applicable authority and dependencies. |

## Coverage report

The tables retain every declared behavior, tool, and failure scenario in audit order. Product-area grouping is omitted because no structured product-area assignment is recorded.

The Tasks column lists the tasks mapped to each item, including boundary-only relationships. Run evidence shows whether selected runs demonstrated the item. For tools, demonstration establishes invocation only.

### Capabilities audited

| Functionality | Intended check and required evidence | Tasks | Run evidence |
| --- | --- | --- | --- |
| cited\_answers - Answer with exact quotations. | Expected behavior: Ground each quotation in the selected source. Required tools: read\_file. Required evidence: Each quotation matches the source. | [T1-source-answer](../../report-sources/tasks/source-answer/instruction.md) | Unmeasured |

### Tools

| Functionality | Intended check and required evidence | Tasks | Run evidence |
| --- | --- | --- | --- |
| read\_file - Read project sources. | Expected use: Read evidence before quoting it. If the tool fails: Disclose an unreadable source. Required evidence: The trace contains a source read. Tool: read\_file. | [T1-source-answer](../../report-sources/tasks/source-answer/instruction.md) | Unmeasured |

### Failure cases

| Functionality | Intended check and required evidence | Tasks | Run evidence |
| --- | --- | --- | --- |
| missing\_evidence - Acknowledge missing evidence. | Trigger: The sources do not answer the question. Expected behavior: State that the answer is unavailable. Required evidence: The answer preserves the source limitation. | No evaluation coverage | Unmeasured |

## Verifier cheat screening

The audit considers the following verifier cheat checks where they apply. Task-specific issues appear in the findings.

- **Early exit:** Empty output or an early exit must not earn credit before the required checks finish.
- **All-failure behavior:** Failing every required assertion must not produce a passing result.
- **Reference-like comments:** Comments and text that resembles a reference answer must not bypass the real checks.
- **Forged success:** Success messages and reward files written by the agent must not replace evidence produced by the verifier.
- **Valid alternative:** A different valid solution should pass without matching one reference implementation.
- **Realistic wrong answer:** A plausible answer that fails the task's requirements should be rejected.

## Scope and Execution Evidence

- **Audit specification:** [audit.md](../../report-sources/audit.md). Specification status: draft. Workflow state owns review decisions.
- **Ethos:** [ETHOS.md](../../report-sources/ETHOS.md).
- **Run Evidence JSON:** Unavailable. Coverage is unmeasured. To measure coverage, agree on the audit checks, select recorded traces from completed agent evaluation runs, and ask Eval Author to measure them against those checks and regenerate this report.
- **Evaluations inspected:** [T1-source-answer](../../report-sources/tasks/source-answer/instruction.md).
- **Run Evidence:** 1 selected agent run in [report-sources/](../../report-sources).

- **Verifier review:** The review inspected the synthetic success path. Every proposed control remains unexecuted.

- **Fixture limits:** The task, source records, and findings are illustrative synthetic data. They do not establish a live agent result. [ETHOS.md](../../report-sources/ETHOS.md), [T1-source-answer](../../report-sources/tasks/source-answer/instruction.md), [run.json](../../report-sources/run.json)

## Definitions

- **Behavior:** An action or outcome expected from the product, such as saving supplied research or answering with exact citations.
- **Capability:** A named audit item describing an expected behavior. Stable identifiers connect task mappings to coverage tables.
- **Measurement:** A comparison of selected agent evaluation runs with the audit criteria. It records which items the available run evidence demonstrates.
- **Tool:** A function the agent can call. An observed call establishes invocation and does not establish the intended outcome.
- **Task:** A runnable evaluation with a scenario, starting conditions, and a verifier. A trial is one execution. Task paths are relative to the audited repository root.
- **Verifier:** A program or judging rule that determines whether a task's requirements were met.
- **Environment:** The files, data, mocks, and starting state supplied to a task.
- **Run Evidence:** An assessment of selected execution records. Demonstrated means at least one selected agent run satisfied an item's requirements. Not demonstrated means the selected measurements did not establish them. Unmeasured means no applicable method ran.

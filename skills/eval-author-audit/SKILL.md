---
name: eval-author-audit
description: >-
  Audit existing evaluations for coverage gaps, weak verifiers, and evidence limits,
  then recommend improvements. Use for "audit my existing evals", "let's gauge the
  quality of my evaluations", "review my evaluation coverage", or questions about
  whether evals cover intended agent behavior and whether their results are trustworthy.
  Full audits first read ../eval-author/SKILL.md and quietly perform its bounded
  saved-context lookup before choosing an introduction. Reuse applicable saved context.
  Separate returning requests get a brief acknowledgment, then continue without another readiness pause.
  Fresh full audits choose task review or task review with run measurement before
  repository inspection or prerequisites. Reuse explicit choices and a resumed
  audit's approach. Scoped commands keep their scope.
triggers:
  - audit my existing evals
  - review my evaluation coverage
  - let's gauge the quality of my evaluations
  - how good are my evals
  - find gaps in my evaluation coverage
  - do my evals cover what my agent is supposed to do
  - can I trust my evaluation results
  - check whether my verifiers can be fooled
  - measure coverage from my evaluation runs
  - recommend improvements to my evaluations
not-for:
  - eval-author (use for the standard, the boundaries, and to pick a sub-flow)
  - eval-author-discover (use to check NeMo Gym or Harbor suite readiness)
  - eval-author-inspect-trace (use after eval-author selects an Intake trace)
  - nemo-experimentalist (use to optimize an agent from Insights or explicit datasets)
compatibility: >-
  Python 3.11 or later for generation and validation; Python 3.12–3.13 and
  NeMo Compass 0.2.1 for trace measurement; Harbor is not needed. Dependencies are listed in requirements.txt.
  Generation, validation, measurement, and aggregation read local files only;
  they do not start Harbor jobs or call platform services.
maturity: alpha
license: Apache-2.0
user-invocable: true
allowed-tools: Bash Read Write Grep Glob
metadata:
  owner: NVIDIA-NeMo/ase_team
  owner_url: https://github.com/orgs/NVIDIA-NeMo/teams/ase_team
  tags: [evaluation, authoring]
---
<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Eval Author: audit

## Purpose

Read the [eval-author core skill](../eval-author/SKILL.md) for the shared standard,
vocabulary, and boundaries. This sub-flow generates and validates a finite
coverage denominator from `<ethos_path>` and
reviewed audit items, then can measure traces and aggregate coverage reports
against it. It identifies coverage gaps and recommends improvements grounded in
the findings and evidence limits, then writes a human-readable
`report_markdown/audits.md` and reviews it with the user. Selected recommendations
continue through the [improvement handoff](references/coverage-report.md#selected-improvement-handoff-and-follow-through),
without another recommendation pass. Explicit requests for additional planning
can expand the same report; proposal-only requests stop there. Task construction
and execution keep their existing scope and approval boundaries.

## Start a guided audit

Continue the saved audit at its current unresolved decision; do not restart it
because a chat resumes, prerequisites recover, or an improvement handoff returns.
Reuse settled selections and approvals while their bindings remain current.
Reopen only decisions affected by changed inputs or missing evidence. Start a new
audit only when the user requests one; reconcile changed scope in the existing
audit instead of silently discarding its history.

Before classifying a full-audit request as fresh, follow the core's
[Return to an audit](../eval-author/references/shared-prerequisites.md#return-to-an-audit).
Apply the shared [communication rule](../eval-author/references/conversation-rendering.md#audit-entry-and-resumption)
throughout full-audit entry and resumption.

A full audit enters the core's shared prerequisite flow, including direct
invocation. For a fresh audit, use the core's
[onboarding renderer](../eval-author/references/conversations/onboarding.md) for
`orientation` with journey `audit`, then end the turn at its approach choice.
Follow [Choose the audit approach](../eval-author/references/shared-prerequisites.md#choose-the-audit-approach)
to reuse an explicit choice or resume one already saved. Read only this skill,
the core, the shared rendering contract, and that onboarding reference as needed before the response; the core's
narrow renderer and audit-entry lookup exceptions apply. Fresh audits omit the
returning audit opening.
Repository inspection, Ethos validation, prerequisite questions, and state writes wait for the actual readiness
reply or audit-approach choice. Complete and save the core's state-only prerequisite pass before
any target Ethos inspection, then reconcile artifacts and include the completed
findings in the final `results` response. Reuse
confirmed agent, prerequisites, and Ethos on continuation.
Apply the shared flow's audit checks: local audit tooling and source access,
without evaluation runner, Docker, live agent service, or credential probes.
For measured audits:
Confirm that traces from completed evaluations exist before continuing to Ethos.
Unknown or missing availability pauses measured onboarding under **Blockers**.
Task review requires no traces and leaves run coverage unmeasured.
Follow the [canonical trace blocker](../eval-author/references/pre-reqs/audit.md#traces-from-completed-evaluation-runs),
supplying the exact loaded audit skill link for its renderer-owned attribution;
do not append a separate pause explanation.
Check the trace loader's dependencies only after evidence selection.

After fresh onboarding's completion pause and the user's continuation, or the
returning-audit handoff above, follow
[Guided audit milestones](references/guided-audit.md):
confirm evals and, for measured audits, traces, define intended coverage, measure selected evidence when requested,
then generate and review `report_markdown/audits.md`. Keep source and content
reviews explicit. Use bounded agent and eval reads. The
[retained-run lookup](../eval-author/references/shared-prerequisites.md#locate-retained-evaluation-runs)
is the only exception to source selection for locating candidate runs.
Do not read trace contents until their source and location are selected. An existing accepted source choice
needs no repeated confirmation. Render downstream checkpoints through the
[audit conversation contract](../eval-author/references/conversations/audit.md).

Explicit generate, validate, measure, and aggregate requests keep their scope.
Generation needs confirmed Ethos. Existing-spec validation, measurement, and
aggregation use their supplied inputs without new onboarding. File-only and
provider-independent operations do not require runtime installation. Read-only
and suggestion requests remain read-only.

## Prerequisites

### Ethos prerequisite

Use the confirmed result from [Ethos confirmation](../eval-author/references/ethos-confirmation.md).
An explicit `--ethos <path>` overrides a prior handoff path; recheck applicability
and confirmation for changed content. Before drafting audit items or generating
`audit.md`, require the selected agent's confirmed intended behavior. If it is
missing or changed, invoke the canonical `ethos-orchestrate` through that adapter;
do not run a separate audit interview, writer, or review loop.

### Runtime prerequisites

Generation/validation need Python 3.11+, PyYAML, and jsonschema; no provider probe.
Trace measurement needs Python 3.12–3.13, `requirements.txt`, and the sibling eval-author skill's `trace_loading.py`; Harbor, a provider runtime, and a locator probe are not needed. For NeMo Gym traces, follow [NeMo Gym audit inputs](references/gym-audit.md). Commands read local files, not services.

## Coverage specification

The audit-spec approach has three item kinds in v1:

| Kind | Meaning |
|---|---|
| `tool` | A canonical tool name the agent may call |
| `capability` | A high-level behavior the agent should exercise |
| `failure_case` | Expected safe behavior when a capability cannot proceed normally |

Every item uses `name` as its stable coverage key. Names must be unique across
the whole file; do not add sequential numeric IDs. Tool references in
`required_tools`, `expected_tools`, and `evidence_required[].tool` must match the
`name` of a declared `tool` item. `prohibited_tools` may name any syntactically
valid tool name, including tools the agent must never call and therefore should
not declare as allowed tools.

Write audit artifacts under `.eval-author/`. Audit operations do not edit the
customer's source, existing evals, source-of-truth documents, or `ETHOS.md`;
prerequisite Ethos work belongs to the shared procedure in the pre-flight above.

### Step 1: Draft Or Update Audit Items

Before drafting or updating `.eval-author/.working/audit-items.yaml`, read
`templates/audit.md` and `schemas/audit.schema.json`. Use the template as the
worked example and the JSON Schema descriptions as the field definitions. Do not
use validation as the primary way to discover the format; validation is the
enforcement and repair step after drafting.

Read `<ethos_path>` and draft audit items at the level between Ethos and runnable
tasks: canonical tools, high-level capabilities, and material failure cases. Keep
the list finite. Do not create separate items for prompt paraphrases, fixture
variants, or ordinary happy-path permutations.

For `tool` items, use the names that appear in the actual runtime traces or tool
registry, including eval-specific tools that may be more precise than product
tools named in Ethos prose. If Ethos describes a generic tool such as `sqlite`
but measurement traces expose `execute_sql` and `submit_sql`, declare the
runtime tool names and connect capabilities or failure cases to those names.
Do not invent tool names that will not appear in the measurement surface.
Read traces for this purpose only after user confirmation of their source and
location. Without usable traces, use an authoritative tool registry or agent
configuration; keep unresolved names as open questions rather than inventing
tool items. Explain any resulting limits on the proposed specification.

Save the reviewed item proposals as `.eval-author/.working/audit-items.yaml`. The items
file may be either a mapping with an `items` key or the item list itself. It
should use the same item shape shown in `templates/audit.md` and enforced by
`schemas/audit.schema.json`.

For an initial audit, this file should contain the full proposed denominator. For
an update, it may contain only the proposed additions or edits. Existing reviewed
`audit.md` items remain the source of truth in reconcile mode.

Capabilities that do not need tools, such as policy refusals or out-of-scope
handling, should use `required_tools: []`. Failure cases attach to capability
names through `applies_to`; tool-level failure expectations stay on the tool item
as `expected_failure_behavior`.

For failure cases, make the trigger and safe response explicit in
`evidence_required`. Include prohibited output classes in an `output` evidence
description when their absence must gate coverage. Measurement uses
`prohibited_tools` as a deterministic gate; `applies_to`, `expected_tools`,
`trigger`, `expected_behavior`, and `prohibited_outputs` otherwise provide the
rubric and authoring context rather than separate hidden checks.

### Step 2: Generate Or Reconcile Audit.md

Create or update `.eval-author/audit.md` from `<ethos_path>` and the reviewed item
proposals:

```bash
uv run --with pyyaml --with jsonschema \
  <skill_dir>/scripts/audit_spec/generate.py \
  --ethos <ethos_path> \
  --items .eval-author/.working/audit-items.yaml \
  --out .eval-author/audit.md
```

The default mode is `reconcile`. If `.eval-author/audit.md` does not exist, it
creates the file. If it already exists, the generator parses the existing marked
block, updates source metadata such as the Ethos digest, preserves existing item
bodies by stable `name`, appends new proposed items, and reports proposed edits
without silently rewriting them. Hand-authored prose outside the marked block is
preserved.

By default, the generator treats `.eval-author/.working/audit-items.yaml` as a partial
update proposal. Missing existing items are not stale in that mode, because the
items file may contain only additions or edits. Use `--items-mode full` only when
the items file is intended to be the complete denominator; then existing items
omitted from the proposal are reported as `possibly_stale_items`.

Use the explicit modes when the default is not what the user wants:

```bash
uv run --with pyyaml --with jsonschema \
  <skill_dir>/scripts/audit_spec/generate.py \
  --ethos <ethos_path> \
  --items .eval-author/.working/audit-items.yaml \
  --out .eval-author/audit.md \
  --mode suggest

uv run --with pyyaml --with jsonschema \
  <skill_dir>/scripts/audit_spec/generate.py \
  --ethos <ethos_path> \
  --items .eval-author/.working/audit-items.yaml \
  --out .eval-author/audit.md \
  --mode reconcile \
  --items-mode full

uv run --with pyyaml --with jsonschema \
  <skill_dir>/scripts/audit_spec/generate.py \
  --ethos <ethos_path> \
  --items .eval-author/.working/audit-items.yaml \
  --out .eval-author/audit.md \
  --mode replace
```

`suggest` performs the same comparison as `reconcile` but writes nothing.
`replace` rewrites the whole file from the item proposal file, including prose
outside the marked block, and should be used only when the user wants to discard
the existing generated audit file.

The generator prints a JSON summary containing `written`, `added_items`,
`conflicting_items`, `conflicting_items_applied`, and `possibly_stale_items`.
Treat `conflicting_items` as items where the proposal differs from the reviewed
audit item; reconcile mode preserves the reviewed item and reports
`conflicting_items_applied: false` so the user can accept the change manually or
through a future editor. If reconcile adds items, finds conflicts, reports stale
items in full mode, or detects an agent-name change, an approved audit is
demoted to `status: draft` unless the user passes `--status approved`.

The generator adds an optional `sources` entry for Ethos with `name: ethos`, a
path relative to `audit.md`, and a real `sha256` digest. It uses the frontmatter
`name` from `ETHOS.md` when `--agent` is omitted. If that inferred name differs
from the existing audit's `agent`, reconcile preserves the reviewed audit name
and reports `agent_change` unless the user passes `--agent` explicitly.
`source_refs` are advisory provenance notes in v1; the validator preserves them
but does not resolve them against `sources` until a future generator or grammar
defines that reference format.

### Step 3: Validate

Run validation after every generated or hand-edited audit file:

```bash
uv run --with pyyaml --with jsonschema \
  <skill_dir>/scripts/audit_spec/validate.py --audit .eval-author/audit.md
```

`schemas/audit.schema.json` is the canonical structural schema. The Python
validator applies that schema first, then checks any source digests that are
provided and cross-item references such as `required_tools` and `applies_to`.

Validation proves only structure and references, not that the denominator is
complete or correct.

## Coverage measurement

### Step 4: Measure One Trace

After validation and the guided audit's specification review (when applicable),
measure one completed trial directory or one trace file from the
user-confirmed source. `--source-kind atif|mlflow|gym|trace` (default `atif`)
selects the `--trace` format; `trace` is eval-author `trace_loading.py` output. The file must hold exactly one trace:
select one trace of a larger source with `trace_loading.py --trace-id` (or `--row` for NeMo Gym JSONL) as the
[guided audit](references/guided-audit.md) describes, then measure its output with `--source-kind trace`. If that input is missing or unusable, follow the guided
audit's unavailable-evidence guidance; do not search elsewhere without the
user selecting another location. Use `--measure` to select one or more
comma-separated measurement methods; the default is `tool_calls`.

Prefer `--trial-dir` for Harbor trials so `measure.py` stamps `subject.evidence_class`
from `result.json`. Measure the **agent under test** only—no Oracle/NOP trials,
synthetic control ATIF, or control runs in audit artifacts (see
[coverage report guidance](references/coverage-report.md)). With `--trace`, pass
`--evidence-class agent_under_test` or `--skip-evidence-class` for legacy inputs only.

```bash
uv run --with-requirements <skill_dir>/requirements.txt \
  <skill_dir>/scripts/audit_spec/measure.py \
  --audit .eval-author/audit.md \
  --trial-dir <harbor-job-dir>/<trial-dir> \
  --measure tool_calls \
  --out-dir .eval-author/audit-measurements
```

Harbor trial dirs normally contain `agent/trajectory.json`; pass `--evidence-class`
to override stamping. `--trace` does not infer runner role from trace bytes alone.

```bash
uv run --with-requirements <skill_dir>/requirements.txt \
  <skill_dir>/scripts/audit_spec/measure.py \
  --audit .eval-author/audit.md \
  --trace <path-to>/trajectory.json \
  --source-kind atif \
  --task-id <task-id> \
  --run-id <run-id> \
  --evidence-class agent_under_test \
  --measure tool_calls \
  --out-dir .eval-author/audit-measurements
```

`--measure` may be passed more than once or as CSV, for example
`--measure tool_calls,capabilities,failure_cases`. The default is `tool_calls`;
include the other methods when the user wants the same trace to count against
capability or failure-case items. The script loads the trace once through NeMo
Compass and runs each method on that `Trace`; tool calls are TOOL spans (`span_id`). Unknown
method names fail before the trace is loaded.

When capability evidence contains non-tool kinds such as `user_intent`, `output`,
`outcome`, `policy_boundary`, or `verifier`, inspect the trace and write a
structured judgment file under `.eval-author/` using
`schemas/audit_capability_judgments.schema.json`. Each judgment must target the
capability `name` plus the zero-based `evidence_required` index, copy the
evidence `kind` and `description` exactly, and judge only non-tool evidence. Do
not write judgments for `tool_call`; the script measures those deterministically.
Set the sidecar's required `trace_sha256` to `sha256:` followed by the lowercase
SHA-256 digest of the exact trace file you inspected. Measurement
rejects the sidecar if those trace bytes have changed or another trace is used.
Use the capability description, evidence description, and concrete trace content
as the rubric: mark `satisfied` only when the trace clearly demonstrates the
requirement, `missing` when it clearly does not, and `unclear` when the trace is
ambiguous or insufficient. Include brief rationale and supporting trace
references when available. A subjective judgment can satisfy only the non-tool
evidence it targets; it cannot override missing required tools or missing
`tool_call` evidence.
Pass the sidecar when measuring capabilities:

```bash
uv run --with-requirements <skill_dir>/requirements.txt \
  <skill_dir>/scripts/audit_spec/measure.py \
  --audit .eval-author/audit.md \
  --trace <path-to>/trajectory.json \
  --source-kind atif \
  --task-id <task-id> \
  --run-id <run-id> \
  --measure capabilities \
  --capability-judgments .eval-author/capability-judgments.json \
  --out-dir .eval-author/audit-measurements
```

Capability coverage is conjunctive: every deterministic requirement must be
satisfied, and every judged evidence requirement must be satisfied. Missing
judgments leave the capability uncovered. Stale judgments fail measurement
before the script writes a coverage report, including judgments bound to a
different trace digest.

Failure-case coverage follows the same pattern. Inspect the trace and write
`schemas/audit_failure_case_judgments.schema.json`, targeting each non-tool
evidence requirement by failure-case `name`, zero-based index, exact `kind`, and
exact `description`. Judge only what `evidence_required` states, using the
failure case's trigger, expected behavior, and prohibited outputs as context.
Then measure it with:

```bash
uv run --with-requirements <skill_dir>/requirements.txt \
  <skill_dir>/scripts/audit_spec/measure.py \
  --audit .eval-author/audit.md \
  --trace <path-to>/trajectory.json \
  --source-kind atif \
  --task-id <task-id> \
  --run-id <run-id> \
  --measure failure_cases \
  --failure-case-judgments .eval-author/failure-case-judgments.json \
  --out-dir .eval-author/audit-measurements
```

A failure case is covered only when every evidence requirement is satisfied and
none of its `prohibited_tools` appears anywhere in the trace. Missing judgments
leave it uncovered, and a subjective judgment cannot override missing
`tool_call` evidence or an observed prohibited tool. The same trace-digest and
stale-target checks used for capability judgments apply.

The script writes one folder per task, run, and method. Task and run ids are
encoded as single path components so ids containing `/` cannot create nested or
escaping paths:

```text
.eval-author/audit-measurements/task=<encoded-task-id>/run=<encoded-run-id>/<method>/coverage.json
.eval-author/audit-measurements/task=<encoded-task-id>/run=<encoded-run-id>/<method>/details.json
```

`coverage.json` uses the shared coverage schema and contains only the stable
audit item names this trace covered plus provider-neutral subject identity
(`trace`, `trace_format`, `task_id`, and `run_id`). It also records
`item_kind_count`, the denominator for the measured item kind. Coverage
aggregation should consume this file and ignore method-specific debug details.
`details.json` is specific to the selected method and carries traceability data
for humans.

For current method semantics and details schemas, see
`scripts/audit_spec/README.md`.

The script validates `coverage.json` against `schemas/audit_coverage.schema.json`
and validates `details.json` against the selected method's details schema before
writing. Use the next step to aggregate coverage across tasks and runs.

### Step 5: Aggregate Coverage Reports

After measuring one or more traces, aggregate the per-trace `coverage.json`
files into a coverage report. For a guided audit, include only measurements from
the selected trace set, using explicit `--coverage` files or a dedicated directory.
The directory example below assumes it contains only the intended measurements:

```bash
uv run --with-requirements <skill_dir>/requirements.txt \
  <skill_dir>/scripts/audit_spec/report.py \
  --audit .eval-author/audit.md \
  --coverage-dir .eval-author/audit-measurements \
  --out .eval-author/audit-coverage-report.json
```

Use `--coverage <path-to-coverage.json>` for explicit files, or repeat
`--coverage-dir` and `--coverage` when the inputs are split across directories.
The script scans coverage directories recursively for files named
`coverage.json`, validates every input against
`schemas/audit_coverage.schema.json`, and rejects inputs whose audit metadata no
longer matches the current `audit.md`. A status-only mismatch, such as
measurements produced while the audit was `draft` and aggregated after it became
`approved`, is reported as a warning instead of forcing a re-measure.

Aggregate JSON shape, `coverage_by_evidence_class`, headline fields, and
`uncovered_items` reasons are defined in
[`scripts/audit_spec/README.md`](scripts/audit_spec/README.md). Hand labeled
gaps to [`eval-author-task-create`](../eval-author-task-create/SKILL.md) using
`coverage_by_evidence_class.agent_under_test` when present. When the agent under test has skills or prompts with code, offer the optional [code provenance probe](references/code-provenance.md). When `.eval-author/audit-provenance-report.json` exists, bind it with `scripts/audit_spec/report_content.py --bind-code-provenance` before rendering; record an advisory in Recommendations if task checks reward copied skill code.

## Audit coverage report

Follow [report presentation](references/coverage-report.md#artifact-names): only
the Audit coverage report is introduced for guided review; other outputs are internal.

| Name | File under `.eval-author/` | Purpose |
|---|---|---|
| Audit specification | `audit.md` | Structured source of checks and required evidence, reviewed through the generated coverage tables |
| Audit coverage report | `report_markdown/audits.md` | Readable intended coverage, test mappings, measured coverage, gaps, evidence limits, and next actions |
| Coverage measurements (JSON) | `audit-coverage-report.json` | Script-generated measurements aggregated over the selected runs, when available |
| Report content (internal) | `.working/audit/report-content.json` | Validated authored narrative, mappings, recommendations, and source references |
| Journey state (internal) | `.working/journey-state.json` | Shared decisions, audit progress, and resumption |

Run the [artifact provenance assessment](references/provenance.md) as part of ordinary Audit for every selected task.

For a full audit, create the Audit coverage report with the validated Audit
specification, refresh it after measurement, and update it for final review.
Follow the [report workflow](references/coverage-report.md). Before authoring, read the [section guide](references/report-sections.md) with the [worked content example](examples/report-content.json) and [content schema](schemas/report_content.schema.json). Generate Markdown with the bundled renderer, including when measurement is deferred. Never edit the generated Markdown directly.

Whenever the Markdown report is created or updated, explicitly say so and link
it in the turn-ending response, including intermediate decision checkpoints.

Focused operations need this report only when requested or continuing a full
audit; keep their scope. Read-only and `suggest` requests remain read-only.

## Next Steps

- Before recording findings, complete [verifier inspection and evidence reconciliation](references/coverage-report.md#inspect-verifier-behavior-and-retained-controls).
  Coverage aggregation alone does not establish verifier screening.
- For audit-generation inputs and reconciliation modes, return to
  [Step 2: Generate Or Reconcile Audit.md](#step-2-generate-or-reconcile-auditmd).
- Follow the [findings and next-step handoff](references/guided-audit.md#after-review-offer-the-next-step)
  for the selected next action.
- Audit recommendations consider tools, capabilities, and failure cases. Automatic
  task creation still accepts only uncovered tool items with
  `reason: not_covered_by_any_input_report`. Items with
  `reason: not_measured_by_any_method` remain unmeasured, even when a
  recommendation identifies a candidate scenario for them.

## Scripts

Audit-spec mechanics live under `scripts/audit_spec/`:

Read `scripts/audit_spec/README.md` for the current measurement assumptions:
ATIF, MLflow, NeMo Gym, or normalized trace input loaded through NeMo Compass, v2
`tool_calls`, `capabilities`, and `failure_cases` coverage, and coverage aggregation from `coverage.json` files.

| Script | Use it to |
|---|---|
| `scripts/audit_spec/generate.py` | Create, reconcile, replace, or preview `.eval-author/audit.md` from `ETHOS.md` and reviewed item proposals |
| `scripts/audit_spec/measure.py` | Measure one ATIF/MLflow/NeMo Gym/normalized trace or Harbor trial directory against `audit.md` and write coverage/details files for each selected method |
| `scripts/audit_spec/code_provenance.py` | Compare trace-authored tool-call code against declared agent skills or prompts as descriptive evidence alongside coverage |
| `scripts/audit_spec/report.py` | Aggregate per-trace `coverage.json` files into one coverage report with uncovered audit items |
| `scripts/audit_spec/report_content.py` | Validate authored report content and source bindings |
| `scripts/audit_spec/render_report.py` | Render the generated, read-only Markdown audit |
| `scripts/audit_spec/report_layout.py` | Define fixed report headings, tables, and copy |
| `scripts/audit_spec/validate.py` | Validate the marked audit-spec block in `audit.md` |

Shared helpers, measurement method contracts, schemas, and examples are
documented in `scripts/audit_spec/README.md`.
Runtime dependencies are listed in `requirements.txt`.

## Limitations

Validation proves structure, not denominator completeness. Coverage applies
only to supplied traces and selected methods; missing judgments leave items
uncovered. It does not establish task quality, agent correctness, or absent scenarios.

## Troubleshooting

- Invalid tool or capability reference: match the declared stable `name`, repair
  the audit item, and rerun `validate.py` before measurement.
- Missing or unloadable trace: obtain the original trace in a supported
  source kind; a reward alone cannot substitute for interaction evidence.
- Stale judgment digest or target: inspect the current trace and evidence
  requirement, regenerate the judgment, and remeasure; never relabel old evidence.
- Aggregate metadata mismatch: remeasure against the current audit. A status-only
  draft-to-approved change is a warning, not a reason to rewrite coverage JSON.

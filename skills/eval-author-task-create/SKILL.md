---
name: eval-author-task-create
description: >-
  Create a task from a recorded interaction in trace source mode, without requiring
  an audit gap. Or propose dataset improvements from Eval Author audit findings, then optionally
  create one NeMo Gym or Harbor task from one actionable uncovered tool. Prove it with
  NeMo Gym controls and native execution or Harbor's Oracle, then run it repeatedly
  with the repository's real agent when authorized, and accept it only when
  measured traces close the selected gap every time in audit-gap mode. Trace source
  mode reports task qualification separately from audit closure. Failure-family mode
  clusters failures across a labelled trace cohort into regression tasks. Use when the user asks to
  suggest dataset changes, fill an eval gap, turn audit uncovered_items into a
  NeMo Gym or Harbor task, or add missing tool coverage. Writes proposals, drafts, and
  measurements only under `.eval-author/`.
triggers:
  - create a task from a recorded interaction
  - turn a recorded trace into a Harbor or NeMo Gym task
  - find recurring failures across many traces
  - turn recurring trace failures into regression tasks
  - create a NeMo Gym task from an audit gap
  - create a Harbor task from an audit gap
  - fill an uncovered eval tool
  - generate missing eval tasks
  - close audit coverage gaps
  - turn uncovered_items into Harbor tasks
  - propose dataset improvements from audit findings
  - suggest new evals based on this audit
not-for:
  - eval-author-first-eval (use when the user has no evaluations yet)
  - eval-author (use for the shared standard and routing)
  - eval-author-audit (use to create the denominator and coverage report)
  - eval-author-discover (use to prove an existing suite is runnable)
  - nemo-evaluator (use to run an existing benchmark without authoring tasks)
compatibility: >-
  Proposals read local audit artifacts and task evidence without running NeMo Gym or Harbor.
  Task creation needs the selected provider’s authoring runtime verified by
  eval-author’s shared locator and runtime-policy.json. Keep NeMo Gym separate.
  Docker is required for Oracle and Docker-backed real-agent runs. Real-agent
  runs may require provider credentials and explicit user approval.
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

# Eval Author: create task

## Trace source mode

For a user-requested task from an ATIF, MLflow, NeMo Gym or normalized trace, use the shared
[trace source handoff](../eval-author/references/trace-input.md): privacy review,
candidate admission, environment preparation, construction and native qualification.
This source mode does not require an audit gap and does not claim coverage closure. To turn recurring failures across many traces into regression tasks, follow [failure-family mode](references/failure-families.md) first. It reports a family reproduced only from fresh-agent trials.
Skip the audit selector and gap-only scaffold/acceptance steps; use the selected
provider's native task initialization and the handoff's qualification procedure.
For journey `expand`, [save and render the existing task scope](../eval-author/references/conversations/expansion.md#existing-scope-checkpoint)
after applicable privacy/admission checks, reusing an already agreed answer.
For an approved `user_sim` task, call [user-sim authoring](../eval-author-user-sim/SKILL.md) after native task initialization and environment proof, preserving its blockers and this flow's qualification rules.

## Purpose

Apply the [simulation opt-in gate](../eval-author/references/coverage-planning.md#enable-experimental-user-simulation) before selecting interaction types, authoring scenarios, or executing simulation.
Use `eval-author` for shared evidence rules and `eval-author-audit` for measurement and aggregation. Use Step 1 for explicitly requested recommendations or planning across tools, capabilities,
and failure cases. Proposal-only requests stop after Step 1. Keep shared lifecycle decisions and pending work
only in `.eval-author/.working/journey-state.json`; recommendations stay user-facing and native evidence immutable.
For journey `expand`, follow [creation and validation progress](../eval-author/references/conversations/expansion.md#creation-and-validation-progress).
Reuse prior findings and answers. For guided audits and `scopes.expand.audit_handoff`, follow the
[selected audit continuation](../eval-author/references/conversations/expansion.md#selected-audit-improvements)
instead of requiring another proposal step. Recording findings alone does not
select implementation work.
For task creation, consume the core's shared prerequisite result, including direct
invocation. Proposal-only requests keep their supplied-input scope. Reuse the
confirmed Ethos and prerequisites.
A general expansion request follows the core's expansion handoff; this skill
creates tasks from actionable audit tool gaps.
If required audit inputs are missing, obtain those
inputs through the audit flow and return to proposals; do not restart first-eval
onboarding or infer permission to create or run tasks.
For task-creation requests, continue with an eligible tool gap through the
existing execution path:

```text
actionable uncovered tool
  → NeMo Gym-native or Harbor-native draft
  → native positive and negative controls
  → repeated real-agent traces
  → target tool covered in every report
```

Create and prove one tool gap at a time. Keep every generated artifact under
`.eval-author/`; do not edit existing tasks or customer source.

For an existing suite without sufficient audit findings, preserve the requested outcome:
audit or proposal work obtains its missing coverage inputs through
`eval-author-audit`; readiness work belongs in `eval-author-discover`. A missing
report alone is not a first-eval request. A reviewed specification and Markdown
report can support proposal-only work without measurement JSON: label such ideas
as unmeasured candidates and carry the measurement limitation forward. Do not
repeat an already-deferred measurement just to propose candidates. Automatic
tool-gap task creation still requires the aggregate JSON report.

## Available Scripts

Run `uv run <skill_dir>/scripts/task_pipeline.py <command>`; its inline metadata
declares PyYAML and jsonschema for audit binding verification, including in a
customer repository without those packages. Run `task_evidence.py`
with the selected runtime's Python; Harbor preparation imports Harbor.

| Script | Purpose | Arguments |
|---|---|---|
| `scripts/task_evidence.py` | Record current-revision native controls and agent runs | `prepare --task-dir --contract --out`; `run --manifest --case --run-id --result --out [--trace] [--regrade-of <receipt>] -- <command>` |
| `scripts/candidate_admission.py` | Check trace candidacy, privacy and tool-access gates | `--task-dir [--out <private-receipt>]` |
| `scripts/task_evidence.py workspace` | Retain trace-workspace evidence and finalize/check its status | `<probe\|record-run-inputs\|record-regrade-inputs\|record-validation\|record-repair\|finalize\|check> --task-dir`; use `<command> --help` |
| `scripts/task_pipeline.py` | Select, scaffold, and verify one audit-gap task | `select --report`; `scaffold --report --target` plus task metadata; `verify --before --after --target --evidence` |

The three deterministic commands have these verdicts:

| Command | Verdict |
|---|---|
| `select` | Lists only tool items with `reason: not_covered_by_any_input_report` and emits a deterministic `task_slug` plus artifact paths |
| `scaffold` | Calls NeMo Gym's native scaffolder with `--provider gym` or Harbor's `harbor task init`, requires matching draft/proposal names for that slug, and installs the supplied instruction |
| `verify` | Exits 0 only with current-revision control and agent receipts, matching task/trace identities, and tool coverage in both distinct agent runs |

The script prints one JSON object. Exit code 0 is success; do not replace its
verdict with model judgment.

## Step 1: propose dataset improvements

Apply [private construction declarations](../eval-author/references/construction-plan.md)
to each proposal: name grading authority, copied versus authored starting inputs,
and the intended requirement-to-check mapping. Retain unresolved authority as an
open design question; proposal-only work still stops here without scaffolding.

Use the shared [Coverage planning](../eval-author/references/coverage-planning.md)
procedure for source scope, breadth, and interaction types. Save `interaction_type`
and the applicable fields defined there. Reuse the audit's confirmed corpus and
exclusions when inspecting evidence. A discovered path is not permission to include another corpus. Ask about an unresolved source
before searching or reading it. Proposal-only work can use the available reviewed
findings without requiring new traces or a creation-scope checkpoint.

When available, read the **Audit coverage report** ([its location](../eval-author-audit/references/coverage-report.md#artifact-names))
for test mappings, findings, limitations, and agreed next actions. Check its applicability
against the underlying specification and reports; a mapped test does not establish
measured coverage. The Markdown report supplies context, while measurement JSON
remains the input for deterministic tool-gap selection and verification. Its
absence alone does not require repeating an otherwise usable audit.

Keep the audit's [artifact names](../eval-author-audit/references/coverage-report.md#artifact-names)
in proposal replies and links: Audit specification (`audit.md`), Audit coverage
report (`report_markdown/audits.md`), and Coverage measurements (JSON)
(`audit-coverage-report.json`). Review status does not change these names.

Read available aggregate measurements, relevant per-trace `details.json` and
capability judgments, and the selected source traces or verifier results needed
to explain the findings. When measurement is unavailable, ground candidate
proposals in the reviewed specification and inspected eval definitions instead.
Check existing task instructions, fixtures, and verifiers before
claiming a scenario is absent or proposing a duplicate. A capability covered in
one run can still fail in another; review observed failures even when the item
is absent from `uncovered_items`.

Distinguish the basis for each recommendation:

| Basis | What it supports |
|---|---|
| Observed failure | A trace or verifier shows incorrect behavior on an exercised scenario. Distinguish agent failure from verifier false acceptance/rejection or ungraded execution before recommending an agent fix. Preserve a genuine failing task as a regression; propose verifier repair when the evidence identifies a grading defect. |
| Coverage gap in inspected inputs | A measured item is not demonstrated and the inspected tasks or traces lack the intended scenario. Propose a concrete new task or extension; state the inspected scope rather than claiming the entire dataset lacks coverage. |
| Unmeasured or insufficient evidence | The method was not selected or is unsupported, judgments are missing or unclear, or the scenario's trigger is unverified. Recommend measurement or inspection first. Ethos-backed scenarios may still be proposed as candidates, with their unmeasured status explicit. |

`not_covered_by_any_input_report` alone does not distinguish an absent scenario,
an agent failure, or missing judgments. `not_measured_by_any_method` is a
measurement limitation, not proof of a dataset deficiency. Failure-case coverage requires the audit
skill's `failure_cases` measurement; manual observations alone do not change
measurement status. Failure cases remain ineligible for automatic tool-gap generation.

Rank by expected value and strength of evidence, explaining why the first action
comes first. Apply established user priorities, including cost when relevant, and
distinguish them from suggested priorities still awaiting review. Prefer a short,
useful list over one suggestion per uncovered item. A written recommendation is
not a generated, validated, or accepted NeMo Gym or Harbor task.

Expand only the recommendation the user selects, using the [report workflow](../eval-author-audit/references/coverage-report.md#findings-limitations-and-next-actions).
Fill its `details` in the authored report content, then revalidate, regenerate
the Markdown, and retain its input bindings for renewed review. Keep generated Markdown and measurement JSON read-only. Unselected
recommendations keep their one-sentence `proposed_task`. Author these fields:

- **Change and scenario:** the recommendation's `proposed_task`. Say whether to add a task,
  strengthen a named task, retain a regression, or gather evidence, and describe the
  concrete request and the fixture or failure trigger.
- **Verification:** `details.verification`. The outcome to check, how a verifier
  distinguishes correct from incorrect behavior, and any unresolved trust boundary.
  For failure cases, identify the trigger evidence and the expected response. If the task asks for both an action and an answer, plan the [omitted-answer and wrong-answer controls](../eval-author/references/task-validation.md#review-the-verifier-before-running).
- **Breadth:** `details.breadth`. Distinct inputs, behavior variations, difficulty,
  positive and negative scenarios, exclusions, and cost assumptions. Label counts and
  tradeoffs provisional until agreed. Repeated runs are not new examples.
- **Next step:** `details.next_step`: `auto_tool_gap` when automatic tool-gap task
  creation applies, `manual_design` when a person must design the task, or
  `more_measurement` when evidence comes first.

Do not author these in the report content:

- **Basis and evidence.** They already live on the finding. Mark proposed fixture
  details as proposals, not observed facts.
- **The Verifier link.** The renderer links each affected task's README Verifier
  section once it exists. Document the applicable
  [simple-cheat controls](../eval-author/references/task-validation.md#screen-simple-cheats)
  and expected rejection only in that README section while authoring the task.
- **NeMo Gym version and rerun plan.** Put the [version and rerun plan](references/gym-tasks.md#version-and-rerun-plan)
  in the task README and run configuration: exact pins supported by the available
  evidence, unresolved versions, and the settings and reset procedure. The report
  links to the task instead of repeating it. Carry the selected plan into task creation;
  a proposed pin is not a verified lock.

Lead the proposal response with the highest-value recommendations and enough
scenario and expected-behavior detail to act on them. Follow with supporting
coverage counts, measurement limits, and links to the recommendation entries in the Audit coverage report.
Full tool coverage or an unsupported task-generation path must not suppress
useful capability or failure-case suggestions. Do not relabel those suggestions
as tool gaps to pass the selector. If evidence supports no dataset change, say why
and identify any useful measurement or agent-fix action instead of inventing
additions. Do not scaffold or run tasks for a proposal-only request.

## Step 2: select one actionable gap

```bash
uv run <skill_dir>/scripts/task_pipeline.py select \
  --report .eval-author/audit-coverage-report.json
```

Choose one item from `actionable_tools`, matching any retained recommendation
selection. If that selection has no match, or the list is empty, stop task
creation and explain the implementation limit while retaining the audit
recommendation. Do not offer another proposal as a substitute
for the requested change. An empty selector means no eligible tool
gaps, not that there are no useful dataset improvements. Capability and
failure-case items are not task-generation inputs in v1, even when capability
coverage was measured.

Each actionable tool includes a deterministic `task_slug` of the form
`cover-<tool-name>` and a `paths` object for the proposal, draft, and
measurement directories. Use those paths verbatim for the rest of this flow.
Do not invent alternate slugs or filenames.

## Step 3: design the smallest objective task

After the scope checkpoint below and draft creation, materialize the private
[construction plan](../eval-author/references/construction-plan.md), validate its
input hashes and native check mappings, and bind it when preparing run evidence.
Declare prerequisites only when they matter to the task; plan a bypass control
that targets the dependent check. A declaration is not proof of necessity.

Before generating task instructions, fixtures, or scaffolds, use the shared
[coverage-planning checkpoint](../eval-author/references/coverage-planning.md).
For journey `expand`, [save and render this same checkpoint](../eval-author/references/conversations/expansion.md#existing-scope-checkpoint)
with `expansion_scope`; do not introduce another proposal or approval stage.
Use the core's [provider-selection rule](../eval-author/SKILL.md#select-the-evaluation-provider)
to resolve NeMo Gym or Harbor when mapping scope to execution counts. NeMo Gym repeats
selected dataset rows, while Harbor repeats tasks. Keep estimates conditional
if that choice remains open.
Present priorities and breadth for review, offering a minimal pilot and expansion.
Reuse already agreed scope. Save the agreement in `.eval-author/.working/journey-state.json`
with the shared [saved-agreement fields](../eval-author/references/coverage-planning.md#explain-ongoing-cost-and-settle-the-plan), and reflect it in the selected
recommendation in the Audit coverage report. Keep it out of agent-facing instructions.
Answer questions or complete scoped detours, then resume this checkpoint with
the existing decisions intact.

Explain how the agreement maps to the selected tool gap. The deterministic
pipeline creates one tool-gap draft at a time; repeated runs test closure on
the selected inputs and do not add distinct input examples. Keep any agreed
examples beyond the current draft visible as pending work. A capability or
failure-case proposal outside the generator's support remains an explicit gap
requiring manual design, not a completed example or a relabeled tool gap.
If the reviewed priorities change the target, return to Step 2 before generation.

Read the selected item's `description`, `focus`, `needed_tools`, and
`evidence_required`. Read one nearby task for domain conventions only. Do not
copy its directory: a sibling can carry an obsolete Harbor schema, placeholder
verifier, or unrelated solution.

Write the instruction only to `paths.proposal` from Step 2. State the observable
goal, paths, and constraints without naming the target tool or leaking verifier
logic. The task should naturally require the selected tool and no unrelated
capability.

Decide the verifier before scaffolding. Prefer deterministic shell or pytest.
The verifier must grade the task outcome, not the tool call; trace measurement
proves tool coverage separately.

## Step 4: scaffold with NeMo Gym or Harbor

Select the provider from the user's request and existing suite.
For **NeMo Gym**, follow [Author and prove a NeMo Gym evaluation](references/gym-tasks.md)
for native scaffolding, verifier controls, and real-agent runs. Keep Steps 1–3's
selected gap and instruction, then return to the shared coverage verification
steps. Do not apply Harbor file layouts or Oracle CLI flags to NeMo Gym. For either
provider, build the task's environment with
[`eval-author-environment`](../eval-author-environment/SKILL.md) and pass its
smoke task before writing the verifier. Reuse a proven kit and derive expected values
with an independent reference query over its data.

For **Harbor**, use the following native scaffold:

```bash
uv run <skill_dir>/scripts/task_pipeline.py scaffold \
  --report .eval-author/audit-coverage-report.json \
  --target <tool-name> \
  --out .eval-author/tasks/<task-slug> \
  --task-name <org>/<task-slug> \
  --description "<one-line description>" \
  --author "<author>" \
  --instruction-file .eval-author/.working/proposals/<task-slug>-instruction.md
```

Use the Step 2 `task_slug` for `<task-slug>` in every path above. `scaffold`
rejects mismatched draft, task-name, or proposal filenames.
For either provider, record the scaffold as **Draft** using
[Task status](../eval-author/references/shared-prerequisites.md#task-status)
before refreshing the report.

Then complete Harbor's generated files:
- `environment/`: a copy of the agent's environment kit plus this task's own
  records, buildable on its own rather than `FROM` a local kit image, and never
  the solution.
- `tests/test.sh`: deterministic reward writer using absolute paths.
- `solution/solve.sh`: executable Oracle solution.
- `task.toml`: nonempty keywords, metadata, realistic timeouts and resources.
- `README.md`: purpose, behavior under test, expected result, environment, verifier, layout, and persistent suite and
  individual-item run instructions.

For each approved `user_sim` task, call [user-sim authoring](../eval-author-user-sim/SKILL.md) after preparing its environment records, smoke proof, and README Verifier section. Preserve its blockers and this flow's eligibility and native checks.

For either provider, refresh `.eval-author/report.html` and the marked report
section of `.eval-author/README.md` after authoring and after controls or
actual-agent runs using [Report generation](../eval-author/references/suite-readme.md#report-generation).
Finish the task README, including its
[Verifier section](../eval-author/references/suite-readme.md#task-documentation)
and setup/run instructions, before preparing validation evidence.
Maintain later results and rerun summaries in the suite README outside generated
markers. Reporting failure does not change
acceptance or execution evidence.

For either provider, maintain the generated suite's top-level review and rerun guide using
[Review and rerun guidance](../eval-author/references/suite-readme.md#review-and-rerun-guidance).
For a standalone task, use `.eval-author/README.md` and link its finalized task README;
when adding it to a generated collection, refresh the shared report and maintain the
collection guide, preserving the existing coverage mapping. Present and link the
case inventory when the cases are authored, with execution pending, then refresh
it after native controls and actual-agent runs with their available results and
execution traces.

Do not leave generated placeholders, `pass`, unconditional reward 1, or empty
keywords.

## Step 5: prove task correctness with native controls

Confirm the environment kit's proof passed first; a proof failure is an
environment defect to fix, not a task result, and that proof stays in the kit's
plan rather than among the task's receipts. The task's own controls never count
as environment proof.

Apply [Task validation and execution evidence](../eval-author/references/task-validation.md). If the user asks for both an action and an answer, include the omitted-answer control.
Prepare the result contract and revision manifest before execution. Record each
native control and each agent attempt as its own `scripts/task_evidence.py run`
invocation, with fresh native results and receipts outside the task tree. Harbor
requires a reference, a realistic incorrect control, and an empty/no-op control; include applicable
valid-alternative and side-effect cases. A failing command or missing evidence is
not a passing negative control. Use the same Harbor Python runtime for
preparation and runs.

Follow [Execution recovery](../eval-author/references/execution-recovery.md)
for native controls, real-agent trials, and reporting. Compatibility repairs
must preserve the selected provider and original grading semantics.

For NeMo Gym, use the positive and negative controls and native execution in the
[NeMo Gym guide](references/gym-tasks.md). For Harbor, record the Oracle reference
before spending model credentials. `harbor trial start` writes `result.json` and
`agent/trajectory.json` under its `--trials-dir` and `--trial-name`, giving the
recorder fixed paths; a Harbor job names its trials randomly:

```bash
TRIALS="$PWD/.eval-author/jobs/<task-slug>"
<harbor_python> <skill_dir>/scripts/task_evidence.py run \
  --manifest .eval-author/task-measurements/<task-slug>/revision-1.json \
  --case reference --run-id reference-1 \
  --result "$TRIALS/reference-1/result.json" \
  --out .eval-author/task-measurements/<task-slug>/reference-1.json \
  -- harbor trial start -p .eval-author/tasks/<task-slug> -a oracle \
  --trial-name reference-1 --trials-dir "$TRIALS"
```

Continue only when the receipt reports `passed`, with no exception and reward
1.0. Record the incorrect and empty controls separately the same way, choosing their agents as described
in [Review the verifier before running](../eval-author/references/task-validation.md#review-the-verifier-before-running).
Fix the task, solution, or verifier when Oracle fails; do not weaken the verifier
merely to make it pass. After a tests-only repair, [regrade recorded trials](../eval-author/references/task-validation.md#regrade-after-a-tests-only-change).

## Step 6: run the real agent twice

For journey `expand`, first use [task review and execution approval](../eval-author/references/conversations/expansion.md#task-review-and-execution-approval).
Run the real agent within the requested scope and shared [model-call policy](../eval-author/references/shared-prerequisites.md#model-calls-for-requested-work).
Use the repository's proven agent configuration and point it at
the draft. Record each attempt as its own invocation with fresh native output:
one NeMo Gym repeat per recorded run, or one Harbor trial per run with a distinct
trial name. One job with two attempts cannot back two receipts. Keep all outputs
under `.eval-author/`:

```bash
<harbor_python> <skill_dir>/scripts/task_evidence.py run \
  --manifest .eval-author/task-measurements/<task-slug>/revision-1.json \
  --case agent --run-id repeat-1 \
  --result "$TRIALS/repeat-1/result.json" \
  --trace "$TRIALS/repeat-1/agent/trajectory.json" \
  --out .eval-author/task-measurements/<task-slug>/agent-1.json \
  -- harbor trial start -p .eval-author/tasks/<task-slug> \
  -a <agent> -m <model> --trial-name repeat-1 --trials-dir "$TRIALS"
```

Repeat with `repeat-2` and `agent-2.json`. Carry a proven Harbor job's agent
settings into the equivalent trial options or a trial `--config`.

Require both trials to:

1. finish without an exception,
2. receive the intended verifier reward, and
3. retain interaction evidence the audit `measure.py` loads through NeMo Compass:
   Harbor's `agent/trajectory.json` (ATIF), or a NeMo Gym rollout loaded with
   `trace_loading.py` and bound by its receipt ([NeMo Gym evidence](references/gym-evidence.md)).

For Harbor, `SUPPORTS_ATIF = true` is not evidence that the emitted JSON matches
Harbor's current schema. A `measure.py` load failure is an agent-adapter defect,
not a coverage result.

## Step 7: measure and aggregate each trial

Run `eval-author-audit`'s `measure.py` and `report.py` separately for each
recorded attempt. Measure the recorded trace with the recorder's `--run-id` and
the selected `<task-slug>`; `verify` rejects any other trace. For Harbor, pass the
recorded trial directory so `subject.evidence_class` is stamped from
`result.json`. For NeMo Gym, pass the recorded `traces.normalized.jsonl` with `--trace --source-kind trace`
and `--evidence-class agent_under_test` on real agent repeats (`reference_solution`
or `nop` only when remeasuring those control traces for audit context). Keep
repeat outputs separate so one successful run cannot hide another:

```bash
uv run --with-requirements <audit_skill_dir>/requirements.txt \
  <audit_skill_dir>/scripts/audit_spec/measure.py \
  --audit .eval-author/audit.md \
  --trial-dir "$TRIALS/repeat-1" \
  --task-id <task-slug> \
  --run-id repeat-1 \
  --out-dir .eval-author/task-measurements/<task-slug>/repeat-1

uv run --with-requirements <audit_skill_dir>/requirements.txt \
  <audit_skill_dir>/scripts/audit_spec/report.py \
  --audit .eval-author/audit.md \
  --coverage-dir .eval-author/task-measurements/<task-slug>/repeat-1 \
  --out .eval-author/task-measurements/<task-slug>/repeat-1-report.json
```

Repeat for `repeat-2`.

These newly generated trials are evidence for the selected draft. Retain their
relationship to the agreed examples separately from the original selected
corpus; do not silently add them to or replace that corpus in an audit report.

## Step 8: verify closure and review the results

```bash
uv run <skill_dir>/scripts/task_pipeline.py verify \
  --before .eval-author/audit-coverage-report.json \
  --after .eval-author/task-measurements/<task-slug>/repeat-1-report.json \
  --after .eval-author/task-measurements/<task-slug>/repeat-2-report.json \
  --target <tool-name> \
  --evidence .eval-author/task-measurements/<task-slug>/reference-1.json \
  --evidence .eval-author/task-measurements/<task-slug>/incorrect-1.json \
  --evidence .eval-author/task-measurements/<task-slug>/empty-1.json \
  --evidence .eval-author/task-measurements/<task-slug>/agent-1.json \
  --evidence .eval-author/task-measurements/<task-slug>/agent-2.json
```

Add receipts for every other declared control. Use absolute trace paths in the
measurement subjects, matching the recorder's trace paths and run IDs. v2
verification rejects stale revisions, missing controls, unrelated tasks,
reused native runs, and traces unrelated to the execution receipts. Task
validation, successful agent execution, and coverage closure are separate fields.

Save the verification JSON and run the [acceptance recheck](../eval-author/references/task-validation.md#revalidate-saved-acceptance).
`accepted: true` is required technical closure, not user approval. Report native
control rewards, both real-agent rewards, both run/trace paths, and the verify JSON.
For journey `expand`, follow [results review and task acceptance](../eval-author/references/conversations/expansion.md#results-review-and-task-acceptance)
for the attempt table and explicit post-run user decision before recording
**Accepted** through [Task status](../eval-author/references/shared-prerequisites.md#task-status).
In other journeys, record **Accepted** through Task status when `accepted` is `true` and the recheck passes.
Otherwise keep **Draft**. If either repeat misses the tool, revise and rerun both attempts within the authorized scope.
After acceptance, follow [Keep task paths stable](../eval-author/SKILL.md#keep-task-paths-stable)
when adding the task to the runnable suite. Acceptance changes status and explicit
suite membership at the existing task path; it does not copy or move the task.
Finish and link the suite's review and rerun guide at handoff, including when
execution is blocked. Preserve the actual agent settings in the full-suite and selected-item
commands; link measured coverage reports separately from run instructions.

At the handoff, reconcile agreed scope with delivered examples in
the selected recommendation in the Audit coverage report, including partial or blocked
work. Show planned and delivered distinct input counts per behavior, links to
their tasks, and generated, validated, and actually executed examples separately.
Include completed checks and run evidence, remaining variations or outcomes,
and any changed exclusions or cost constraints. Separate deterministic tool-gap
closure from the wider behavior coverage agreement. Reuse the shared planning
checkpoint before an expansion changes scope; keep pending expansion visible
without claiming the pilot completes it.

## Prerequisites

Proposals need audit findings and the relevant task or trace evidence. Automated
task creation additionally needs an actionable measured tool gap, Python 3.11+,
and the selected native runtime: NeMo Gym in its separate environment or a Harbor
CLI supporting `harbor task init`. Docker is needed for Docker-backed execution;
measurement uses the audit skill's dependencies.
Use the repository's proven agent configuration for jobs within the requested scope.

## Limitations

The generator handles one eligible tool gap at a time; capabilities and failure
cases can inform proposals but are not automatic task-generation inputs.
Two passing measured repeats prove closure only for those runs; distinct example
counts come from the task's inputs, not its repeats. An uncovered item
alone cannot distinguish missing scenarios, missing evidence, and agent failure.
Proposal-only requests end before scaffolding or execution.

## Troubleshooting

- Empty `actionable_tools`: report the evidence-backed proposals; do not relabel
  unmeasured or non-tool gaps to force selection.
- Scaffold path mismatch: use the selector's `task_slug` and `paths` verbatim.
- Native control failure: repair the task, solution, or verifier against the intended
  outcome, then rerun; preserve the assertion being tested.
- Unloadable traces or repeated run identities: fix the adapter or obtain two distinct
  recorded trials before measurement; a reward cannot replace trajectory evidence.
- `verify` reports a trace or run-ID mismatch: measure the recorder's exact trace
  with its `--run-id` and `--task-id <task-slug>`.
- `accepted: false`: inspect both reports, revise the draft if needed, and rerun
  both attempts within the authorized scope before claiming closure.

<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Read your results

- Start with the HTML report for your requested workflow.
- Read its evidence and limitations before deciding what to change.
- Use the [rubric table](#rubric-table) section to read the experimental rubric's output.

Eval Author normally saves reports and evaluation artifacts in the repository you are working on. The rubric simulation writes to a private output directory that you choose.

## Rubric table

`rubric_table.py` writes one table with all 23 rubric criteria in `results.md`, `results.html` and `assessment.json`. Each row has its level (task or suite), score, evidence strength and the anchor its evidence met. In the CLI, Markdown and HTML, the three task-contract scores include a short label. **2 · Meets requirements** means the report can show how the task instructions, verifier checks and expected results agree for that criterion. **3 · Independently confirmed** also requires independent corroboration. Simulated evidence and cited task-contract defects have strength E1. Other recorded scores have E2, or E3 when a different actor corroborates. If the evidence is insufficient, the criterion is **U · Unassessed**. When an owner decision would change the assessment, the report names the grading question.

The [rubric base simulation](determinism-checks.md#rubric-base-simulation) writes this table for the refund base and each mutation under `<case>/table/`. Its `summary.html` shows the base table, what each mutation lowered and every score side by side; `summary.md` and `summary.json` hold the same scores. Each case's `simulated-premises.json` lists its simulated inputs.

## Recovery comparisons

The experimental [recovery comparison runner](../labs/metric-benchmark/docs/run-evals.md#recovery-comparisons) compares the same agent on a baseline task and a task with one controlled obstacle. Its `difficulty-matrix.json` lists paired outcomes, scenario severity, and whether the intended failure occurred. Open the linked trial files to inspect tool responses and recovery behavior.

Scripted controls show that the obstacle can cause its intended failure and that a correct strategy still passes. Model trials measure the selected agent. Read failed baseline trials first: a failure in both arms usually has a cause unrelated to the obstacle. Difficulty results do not change rubric scores. All bundled scenarios are synthetic.

## Case and run catalog

Open `.eval-author/report.html` in a browser. It is a single offline file with
four tabs:

- **Tasks** lists every task with its status, the behavior it tests, its expected
  outcome, and its verifier, with **Draft** tasks first. A filter above the table
  offers **All**, **Proposed**, **Draft**, and **Accepted** with their counts, plus
  **Unknown** when any task lacks a status, and narrows the list to one status. Open a task's README, or its
  Harbor task viewer where available.
- **Runs** lists each evaluation job with its role, completion, combined reward, and
  one result cell per task. Select a row to open that run's page: a summary, then
  one row per task with a score for each trial, read from the job directory. Select
  a task or its cell to see each attempt's time, token use, and Harbor viewer link.
- **Audit** shows the latest [audit coverage report](#coverage-audits). Task names
  in the audit open their rows in Tasks, and run evidence opens Runs.
- **Settings** sets the Harbor viewer addresses.

`.eval-author/README.md` introduces the suite: its contents, what each tab
helps you decide, and links to every report. The Harbor task and job viewers each
serve one folder at a time, so if your tasks or jobs span several folders, start a
viewer on one folder and change its address in **Settings** before moving to the
next. If the browser blocks the report's cross-origin viewer check, the link opens
Harbor directly without checking the viewer's mode, catalog, or source folder.
Confirm that Harbor shows the intended task or run; a stopped viewer shows the
browser's connection error.
The same content is in Markdown under
`.eval-author/report_markdown/` for agents and reviews: `tasks.md`, `runs.md`,
and `audits.md`. Point a coding agent at these files when it needs to work with
the suite's tasks, runs, or audit findings.

To refresh the report, ask: “Use Eval Author to refresh the HTML report for evaluations in
this repository.” Eval Author also refreshes it after authoring, runs, and audits.
Refresh rewrites `report.html`, `tasks.md`, `runs.md`, and the generated section of
`.eval-author/README.md` between its `BEGIN EVAL AUTHOR REPORT` and
`END EVAL AUTHOR REPORT` markers. Your own README content outside the markers is
kept. Suites created before this layout had their task and run tables inside the
README; the next refresh replaces them with the introduction, and the tables move
to `tasks.md` and `runs.md`. No action is needed.

See the [Report generation](../skills/eval-author/references/suite-readme.md#report-generation)
for selected roots, metadata, and CLI usage. The report reads existing artifacts;
it does not run evaluations. Missing task descriptions show `Not documented`.
The Runs table has one row per native Harbor job, using its exact directory name
and path, and one column per task so the same task lines up across jobs. Every
job is in the one table, newest first, whether it attempted one task or several.
A task cell counts passed attempts out of scored attempts, such as `2/3`, only
when the job has a documented pass rule, and names errors and other unscored
attempts under the cell, not in the count; otherwise it shows the task's mean reward, colored only
when the reward range is documented. A red outline with no fill marks a mean
whose attempts include a reward outside that range; its tooltip names the
problem and the task's attempts explain it. On a run's page, selecting a task
opens its attempts under its row: any warning, what the task tests, and one row
per trial. The reward graph combines scored trial rewards, including partial
credit, using the documented reward range. Execution completion and scored trial
counts appear separately; an incomplete job's score is labeled partial. Missing
rewards do not become zeroes. Without a documented reward range, the numeric
total appears without a graph. Native scores without a documented pass rule
are not labeled passed or failed. Standalone controls and other individual trials
remain accessible in the separate Individual attempts section and are not combined
into inferred jobs.

Markdown tables use inline labels and text separators, so they render in
terminal interfaces without HTML support.

## User-simulation scenarios

For an approved Harbor **User-sim** task with
[experimental user simulation enabled](first-evals.md#enable-experimental-user-simulation),
Eval Author writes `user-sim.yaml` in the task directory. It describes the neutral user's goal, opening request, known
facts, and any task-specific conversation rules. The task README links this file
and explains which parts of the exchange the verifier checks.

A suite with User-sim tasks runs as one Harbor job from `.eval-author/run.yaml`,
like any other suite, so each run is a single job directory under
`.eval-author/jobs/`. The simulated customer reads each task's own `user-sim.yaml`.
Single Turn and Scripted Multi-step tasks in the same suite join that job: the
customer sends a Single Turn task's instruction as its only message, and a
Scripted Multi-step task's `user-script.yaml` messages in order. Each attempt
records its interaction type in `user-agent/simulation.json`.

For a terminal simulator, Eval Author can instead translate one scenario into
a native Harbor `run.yaml` and private simulator prompt files in a separate
directory under `.eval-author/.working/`. It preserves the selected target,
environment, and verifier settings. Each scenario gets a separate configuration.
Translation rejects tasks with `trajectory.json` and target
`kwargs.prompt_template_path` settings because Harbor's ACP flow cannot preserve
their behavior with user simulation.

An interactive runner and checked information boundaries are still required
before execution. In each trial, your agent's trajectory is in `agent/` and the
simulated user's messages are in `user-agent/`. Valid files
and passing synthetic controls do not establish an actual-agent run or measured
coverage. Native NeMo Gym User-sim authoring is not supported yet.

## Discovery and readiness

Open `.eval-author/discovery.md`. An inventory describes the evaluations found,
what they test, and documented or source-derived run commands. It does not prove
that the suite can run. A report that found no evaluations describes the scope
inspected; it is not a claim about material outside that scope.

A readiness report adds Harbor validation evidence and any blockers. Check which
validation steps completed, which could not run, and what needs attention. A
missing backend or credential is a readiness problem, not a failed agent test.
See [Check readiness](existing-evals.md#check-readiness) for the next step.

## Review generated cases

Use the **Tasks** tab in `.eval-author/report.html` to review tasks at a high
level throughout their lifecycle. Once a task has been created, open its README
or use the Harbor viewer, where available, for a closer look.

**Proposed** tasks have not been created yet.

When improving an existing suite, the post-run chat shows one row per authorized
attempt, with its score or execution error and links to the available output and
actions, full trace, and verifier explanation. Missing attempts and unavailable
evidence remain visible. Execution blockers appear with retained results and must
be resolved before acceptance or another run. Results use the unique planned task
IDs, including when tasks share a title. Review those outputs, request changes, or explicitly
approve the tasks. Task-design approval, permission to run, and passing checks
do not move new tasks out of **Draft**. Only your post-run approval together with
the workflow's current technical checks makes them **Accepted**; approving a
subset leaves the others in Draft. Changed tasks or acceptance evidence require
review again.

Standalone drafts use `.eval-author/tasks/<task-slug>/README.md`. Trace candidates use
`<task-dir>/README.md`, and generated batches also have a collection-root guide.
The guide is refreshed after runs and linked in the handoff, including when
execution is blocked.

Task README files allow users to inspect its Input, Behavior under test,
Expected result, and Verifier sections. Input links the instruction and fixtures.
Verifier links the actual verifier code and criteria or judge files. The report's
Expected outcome column shows the opening summary paragraph from Expected result;
open the task README for its detailed assertions and expected values. Existing
sections that begin with a list or table continue to display their full text.

At the accepted-task handoff, create a flat `.eval-author/tasks/` catalog for new
environments; follow the existing final task-directory convention for existing
environments. Future suite commands point to the accepted tasks in that catalog.

Its case inventory explains what each case tests, its input, expected outcome,
and grading criteria, with links to task and verifier details. Readable summaries
and links let you review the cases without reconstructing the conversation or
formatting raw JSONL. Source evidence used to design a case is labeled separately
from task validation controls and actual-agent attempts. A source trace does not
prove that the generated case passed.

Follow the guide's result links and verified viewer commands where available to
inspect saved evidence. Unexecuted cases remain visible as **not run**; missing
traces or other evidence are called out explicitly. Controls that passed do not
stand in for agent results. The same guide saves setup, full-suite and coverage
item rerun commands, and known execution blockers.

## First evaluations

Your first evaluations give you a small starting suite that you can expand over
time. You agree on one to three evaluation tasks, then Eval Author builds one
draft for you to review. Check that it tests the behavior you care about and
grades the outcome fairly. Once you're happy with that first task, Eval Author
builds and validates the remaining tasks in your agreed set. You review the
suite before running it, then use the results to decide whether to add coverage.

The HTML report and `report_markdown/tasks.md` show proposed, authored, validated, and
executed task totals for your full saved plan. Use the
[generated case review guide](#review-generated-cases) to inspect cases and their
available evidence.
Expansion tasks count as executed after the current run results are reviewed and
their task acceptance evidence remains current. Run authorization alone does not
establish execution.

Each task in a saved first-eval or expansion plan shows its **interaction type**
in the Tasks list and task catalog, including tasks added through task-create:

- **Single Turn** uses one user request. The agent can make several tool calls
  to complete it.
- **Scripted Multi-step** uses predefined requests and checks intermediate
  outcomes before continuing. For example, add an item to a cart, check that
  it's there, then request its removal.
- **User Simulation** adapts later user messages to the agent's responses. For example,
  a simulated customer chooses among the replacement items the agent actually
  offers, then confirms the selected item.

The interaction type describes the task's design. Runtime readiness and actual
execution are tracked separately. Regenerate saved plans that lack the current
task design fields. If saved workflow state cannot be loaded, the HTML report and
Markdown view show a warning; saved proposals and readiness remain unavailable.

Task controls check the task and its verifier: NeMo Gym's known-correct and negative
verifier fixtures, or Harbor's no-op baseline and reference solution. Results
from running your actual agent are separate evidence of its performance.
A valid task, a working environment, and a successful agent run are distinct
outcomes. See [Build your first evaluations](first-evals.md).

## Open readable cases and traces

Eval Author presents the HTML report before Markdown reports and supporting
artifacts. After execution, use the links to the actual run's retained results
and attempt evidence. Failed or partial runs keep their identities and available
evidence. Only current run evidence is linked; if none is current, the handoff
marks the run evidence unavailable. For Harbor viewer navigation,
use the verified launch command and address, then select the exact native job.
Native Gym run guidance and rollout links live in `.eval-author/README.md`;
the HTML **Runs** table currently supports Harbor only.

Start with the HTML report for artifact paths; run and rerun commands are in
`.eval-author/README.md`. Harbor
tasks and recorded jobs use its native local viewer. Report links target the
Harbor 0.24.0 viewer; refresh the report after upgrading to regenerate trial links.
For NeMo Gym JSONL and ATIF, MLflow, or NeMo Gym traces, Eval Author includes an
offline reader that creates a private `report.html`
you can open directly in a browser; see [Local review](../skills/eval-author/references/local-review.md)
for commands and supported formats.

NeMo Gym reports keep model input separate from verifier and other row fields. The
reader shows recorded messages, tool calls and results, and available rewards
and errors, while preserving raw records and identifying missing or unsupported
content. Select NeMo Gym records by their physical line numbers. Keep generated
cases, source evidence, task controls, and actual-agent attempts in reports
with their respective evidence roles; these are caller-supplied labels, not
verified relationships.

Read attention notices before drawing conclusions. A readable case is not a
validated task, and rendering a trace does not establish a successful run. The
HTML contains the selected source data and belongs in the same private,
gitignored workspace as the evidence. Do not publish it merely because it is
readable in a browser.

## Coverage audits

Each audit records its approach. A task review checks existing tasks, fixtures,
and verifiers against intended behavior. A measured audit includes that review
and adds coverage analysis from selected recorded runs. See
[Audit coverage](existing-evals.md#audit-coverage) for the initial choice and
token tradeoff.

The Audit coverage report is the only document you review. Read it in the
**Audit** tab of `.eval-author/report.html`, where task names link to the Tasks
tab and run evidence to the Runs tab, or as Markdown. Other outputs support
internal validation, measurement, and saved progress:

| Artifact | File | Role |
| --- | --- | --- |
| **Audit specification (internal)** | `.eval-author/audit.md` | Intended checks and evidence requirements |
| **Audit coverage report** | `.eval-author/report_markdown/audits.md`, and the **Audit** tab of `.eval-author/report.html` | Readable scope, test mappings, findings, limits, and next actions |
| **Coverage measurements (internal JSON)** | `.eval-author/audit-coverage-report.json` | Generated measured results aggregated over the selected runs, when available |
| **Code provenance (optional JSON)** | `.eval-author/audit-provenance-report.json` | Share of trace tool-call code that matches declared agent skills or prompts, when run |
| **Report content (internal)** | `.eval-author/.working/audit/report-content.json` | Saved report text and evidence references |
| **Journey state (internal)** | `.eval-author/.working/journey-state.json` | Saved scope and review decisions, partial progress, pending questions, and next action |

When you switch from creating or improving evaluations into an audit, the
originating journey's `scopes` entry keeps its last question and handoff in
`audit_entry`, with the agent and state revision. This context survives an
interrupted turn. The top-level pending question still belongs to the active
conversation.

Start with the Audit coverage report. It contains the complete proposed checks
and links available supporting evidence. A mapping to an existing test describes what that test is
designed to address; it does not establish that a recorded run satisfied the
audit's coverage criteria.

The report opens with a Summary (including an ADVISORY when verifier cheating is
confirmed and the Evaluation coverage table), then Key findings. The report shows
each finding's title and highest linked recommendation priority (High, Medium, Low).
Findings appear highest severity first, with unprioritized findings last and
ties retaining their order. Recommendation and task links use the finding's
title and target its stable ID. Chat shows and sorts by the priorities supplied
by the agent, with unprioritized findings last.

Recommended next actions is a single table, highest priority first, with **Priority**,
**Finding / Advisory**, **Affected coverage** (the tool, capability, or failure
case involved), and **Description** columns; the description gives the action and
the proposed task. The closing conversation lists every recommendation in the
same priority order, including each action’s implementation limits and support status.
The Coverage report maps each audit item to its tasks and run evidence, followed by the task
catalog, verifier cheat screening, scope and execution evidence, and
definitions.

### Code provenance

Code provenance measures how much of an agent's tool-call code came verbatim
from its own skills, prompts, or helper files. When an agent's instructions ship
runnable code examples, a passing trial can paste that code instead of solving
the task. Coverage counts those tool calls either way, so provenance exposes
pasted code that scores alone hide.

Eval Author scores code provenance as descriptive evidence only, with no pass or
fail threshold and no effect on coverage or task scores. For each trial, the
probe counts non-trivial lines in tool-call code arguments that match a declared
`--source` file verbatim without outer whitespace. It then reports the copied
share and longest contiguous copied block.

High overlap with long blocks is normal when a skill ships templates. It becomes
an audit concern when a task's checks reward code the skill already supplies,
because the task then tests paste recall rather than the audited capability. Low
overlap does not prove originality, since exact line matching misses paraphrases
and reformatting. A line present in several declared sources counts once for
each source. See **Code provenance terms** under **Definitions** in the report
for full metric definitions, and [code-provenance.md](../skills/eval-author-audit/references/code-provenance.md#definitions)
for the JSON field mapping.

The audit report is generated. Ask Eval Author to revise and regenerate it when
you need changes. Editing the generated audit Markdown blocks audit regeneration
until the edits are resolved. HTML refresh continues to display the edited report,
and the Audit tab marks it as edited. Each regeneration also refreshes `report.html`
and the Markdown reports.

Audits saved before this layout are at `.eval-author/audit-coverage-report.md`.
The Audit tab shows such a report, labeled with its old location, until the next
audit. That audit writes `report_markdown/audits.md` and removes the old file if it
was not edited; an edited or handwritten old report stays where it is.

Older manually written reports remain readable. Ask for conversion before
regenerating one. Conversion preserves the original report and historical
recommendation files.

Reports do not yet compare coverage across audits.

Measurement details live under `.eval-author/audit-measurements/`;
the Coverage measurements (JSON) file combines only the current selected inputs.
The Audit coverage report explains what those results mean. Journey state saves
a measurement summary and references its evidence; failed inputs and missing
methods keep measurement partial.

Saved audit evidence links original traces and selected suite runs to loaded
traces, their `loading.json` receipts, and measurements. Journey state references the saved
selection manifest. New manifests use
`.eval-author/.working/audit/selection-manifest.json`, outside the source
locations. Resumed audits keep their saved manifest path. Changing the original
source or its selection reopens check review even if the prepared trace is
unchanged. Changed prepared evidence reopens measurement.

Without usable traces, coverage is **unmeasured**, not 0%; the specification can
still be completed and the report prepared while measurement remains
pending. Deferral is recorded only after your explicit choice of independent work.
The unchecked **Measure coverage** step states the reason inline,
for example “deferred — selected trace
directory is missing,” so the limitation remains visible in later reviews.

A task review deliberately leaves run coverage unmeasured. It can complete after
its findings are recorded, without a measurement JSON file or a deferred step.
The incomplete-measurement rules above apply to measured audits. Resuming either
approach preserves its choice and reviews changed inputs before reusing results.

Once an audit's findings are recorded, Eval Author saves a snapshot of it under
`.eval-author/.working/audit-history/`, which a new audit keeps. The next report for the same agent compares
capability coverage with the previous audit in the Evaluation coverage table:
percentage points for the coverage ratio and relative percentages for counts. A
changed declared scope or measurement method is explained and its coverage
change is not compared, so a larger scope never reads as better performance.
The report has one Evaluation coverage table, with Current audit, Previous audit,
and Change columns. The first audit shows `No comparable previous audit` above the
same table, with `-` and `Not compared` in its Previous audit and
Change columns. History stays in your checkout.

A covered item has supporting evidence under the audit's declared criteria.
An uncovered item may lack evidence in the measured traces, or its evidence type
may not have been measured at all. Review that distinction before proposing a
new evaluation. Coverage does not establish overall agent quality or prove that
an unobserved behavior never occurs.

The final checklist step, **Generate and review coverage report**, creates or
updates the Audit coverage report and presents its findings. Findings need no
approval. Whenever a session creates or
updates the report, its final response explicitly says so and links it, even if the
audit stops at an intermediate checkpoint. When an audit resumes, changed
inputs are reconciled with the report before its findings are treated as current.

The audit also inspects selected tasks' grading paths and reconciles retained
cheat-control results before recording findings. Findings distinguish verifier
defects, agent failures, rejected valid solutions, and ungraded execution.
Failed controls remain relevant even when a task has no usable agent trajectory.
A later passing control doesn't erase a failure on the same task revision.
If a bound grading authority changes, the report retains the superseded control
as historical evidence. Current findings use controls that still apply.
Missing or stale evidence leaves screening unproven. These verifier checks do
not establish agent coverage. Planned control definitions and expected rejection
stay in the task README's **Verifier** section. Legacy **Grading** and **Grader**
headings remain supported.

Journey state saves audit decisions and the pending checkpoint across chats
and workflow switches. Recording findings doesn't rewrite the report. See [audit resumption](existing-evals.md#audit-coverage)
for how changed inputs reopen review and measurement.

For the findings and optional next-action handoff, see
[Audit coverage](existing-evals.md#audit-coverage).

### Selected audit improvements

Refer to recommended next actions by their descriptions. You can select one or
several to plan, finish with the findings, or choose an evidence or agent fix.
Recording findings alone does not start improvement work.

Selected improvements survive a later session with their audit context. Their
handoff first recaps your selections and the next steps, including any known
support limits. Any missing scope agreement is resolved before implementation.
Progress and available evidence appear beneath the same recommendation in the
Audit coverage report.
Journey state retains the existing authoring workflow's planning checkpoint,
including its plan, actual scope decision, and unresolved question. This allows
planning to resume without repeating settled choices. Once scope is agreed,
Eval Author does not ask you to approve the plan again; review of the created
tasks and permission to run the agent remain separate.
An implemented change does not by itself establish successful validation or
better coverage. If task files change, earlier audit measurements need review
before they can describe the changed tasks. Eval Author retains the original
findings and explains that limit; it does not automatically repeat the audit.

### Artifact provenance

After the Task catalog, each selected task has four assessments covering artifact
access, grading-path identification, grading dependency access, and evidence
revision consistency. Each row shows the score or **Unassessed**, evidence
strength, supporting sources, and the next action. Expand a task in the HTML
report to see its evidence.

A zero records a confirmed defect under the criterion's rules. Unassessed means
the selected evidence cannot establish a score. Audit can give full grading-path
credit when the task's `task.toml` names the selected dispatch under
`metadata.grading_dispatch` and the selected evidence resolves its scorer and
dependencies. A selected agent run with incomplete revision bindings prevents
full credit for evidence revision consistency. Retained corroboration must
agree with the current observations to affect the score. A row can link to
earlier evidence and say why it was invalidated. Both Audit approaches assess
provenance independently of coverage measurement.

### Identity-aware coverage results

When measurement uses the paired
[`--identity-root` and `--identity-selection` flags](existing-evals.md#measure-coverage-with-an-explicit-identity-selection),
the CLI summary and each per-method `coverage.json` include `identity_preflight`:

- `identity` retains selected artifact records, access states, digests, nullable
  revisions, and stable diagnostics.
- `route` retains the declared scorer and dependency checks. `executed_scorer`
  stays null: resolving a declaration is not evidence that this scorer ran.
- `route_request` retains the selection used to resolve that route. Aggregation
  and retained-report verification recompute the route from the selected files
  and reject an envelope that disagrees with the result.
- `subject` keeps the measured `task_id` and `run_id`, including IDs from
  native trial metadata when you supply no override.
- `measurement_allowed` means the selected identity and source-bound declared
  route passed the gate. The measured trace must also match its selected path
  and digest before the CLI writes coverage.
- `preflight_success` remains false even for a successful coverage measurement.
  This envelope does not certify workflow readiness, task quality, or rubric
  criteria.

The aggregate Coverage measurements (JSON) preserves the envelope in each
`input_reports` entry alongside that input's subject and coverage accounting.
Aggregation rejects unresolved or inconsistent envelopes rather than upgrading
them into passing evidence. It validates retained measurement data without
attesting to a fresh native execution. Ordinary reports without the opt-in
fields remain supported.

Identity-aware reports without `route_request` must be measured again before
aggregation. A route envelope alone cannot establish its source binding.

Identity failures leave coverage unmeasured, not 0%. They do not erase earlier
output files. Do not present an older result as the failed attempt's measurement.

## Trace workflows

Intake inspection writes a report under `.eval-author/traces/` with observed
behavior, issues, recoveries, and uncertainty. Review the cited trace evidence
before treating an observation as a general pattern.

The **experimental** trace-to-environment workflow writes a workspace under
`.eval-author/.working/trace-environments/` containing a summary and the evidence for its
candidate and validation decisions. A `no_candidate` result means the available
evidence did not support a task.
A generated candidate can still have an unproven environment or unresolved
software requirements. Read those limits before attempting execution or
[sharing a task](traces.md#sharing-generated-tasks).

Loading a trace into a NeMo Compass `Trace` produces a structured record for
downstream tools. Loading alone does not measure coverage or validate a
runnable evaluation task.

## Saved output

Shared internal progress and agreed scope are stored in
`.eval-author/.working/journey-state.json`; they are not a second report or plan.
When an audit reopens authoring review, legacy scope values that are not JSON
objects are retained under `legacy_context` alongside the scope's review flags.

`.eval-author/.working/` holds temporary construction files and the current state
needed to recover unfinished work. Final task files and READMEs stay at their
documented paths; source control manages task and verifier history. Eval Author
does not create revision archives. You decide how long to keep evaluation
results; they are not automatically expired or deleted.
Routine update payloads, state-response copies, renderer inputs, and polling
responses are temporary. Managed scratch is removed on ordinary completion or
errors; that does not clear existing user files or results.

These are typical paths relative to the repository being evaluated. The shared
prerequisite flow keeps the selected `ETHOS.md` at its existing agent-local or
repository-root path; see [document selection](getting-started.md#load-the-skills).
Changing that selection reopens affected approvals in the current state.
Workflows may stop before producing every artifact when prerequisites are missing.

| Workflow | Main outputs |
| --- | --- |
| First evaluations | `ETHOS.md`, `.eval-author/README.md`, `.eval-author/tasks/`, and run results under `.eval-author/runs/` for NeMo Gym or `.eval-author/jobs/` for Harbor. Harbor suites also get `.eval-author/run.yaml` when the agent integration supports it. |
| Discovery and readiness | `.eval-author/discovery.md` |
| Coverage audit | The four artifacts listed under [Coverage audits](#coverage-audits), plus supporting evidence in `.eval-author/audit-measurements/` |
| Intake trace inspection | `.eval-author/traces/` |
| Trace-derived environments (**experimental**) | A private, gitignored workspace per task under `.eval-author/.working/trace-environments/`, with a root `README.md` for generated-case review and reruns; generated batches also have a collection-root guide. No-candidate outcomes do not create a suite guide. |

[Choose another workflow](../README.md#choose-your-journey) or review
[runtime requirements](getting-started.md#requirements).

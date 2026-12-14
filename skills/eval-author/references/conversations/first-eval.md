<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# First evaluation conversations

Use the [shared renderer](../../scripts/conversation_renderer.py) for creation
responses after the shared prerequisites and confirmed `ETHOS.md`. The fixed
copy lives only in
[first_eval_templates.py](../../scripts/conversation_flows/first_eval_templates.py).
Present its output unchanged, following the shared contract for response order
and any explanations separately required by the host.

## Saved-design checkpoint

A fresh creation request may find an earlier design without asking to resume it.
After the shared prerequisites, `ETHOS.md` confirmation, and completion
continuation, register this unresolved choice before using its source selection
or proceeding with authoring. Use normal revision-checked updates, preserving the
existing record and artifacts. Set its optional `saved_design_review` to:

```json
{
  "digest": "<current derived plan_digest>",
  "decision": "pending",
  "request_source": "<actual fresh request reference>",
  "source": null
}
```

Render `first_eval_saved_design` as the final response and end the turn. The
renderer summarizes the saved tasks, distinct examples, source selection,
historical design approval, and evidence-backed progress before its fixed
choice. It does not inspect trace contents or require execution settings.
Neither `ETHOS.md` confirmation nor the shared continuation answers this choice.
Do not turn a historical continuation reference into a reply in the current chat.

Save the actual response in `source` and change `decision` to `continue`,
`revise`, or `new`. Continuing must refer to the same current `plan_digest`;
if it changes before the answer, present the updated saved design again.
Continuing reuses applicable approvals, evidence, and execution scope.
Revising reopens proposal approval while retaining
the source choice. A new proposal also reopens source selection. Both retain
existing task and run records; choose stable new task IDs
and directories when building new tasks rather than overwriting earlier work.
Clear any old audit invitation and handoff when revising or
starting a new proposal, so it cannot route or suppress the new completion handoff.
Starting a new suite also clears its saved trajectory-capture preference; continuing
or revising the same suite preserves it.
Source changes and a replacement plan still require their ordinary checkpoints.

Skip this choice when the current user request explicitly identifies the saved
design to resume, or when it was already answered during ongoing work. Do not
re-prompt on every turn or treat every legacy record as unapproved. Missing
`saved_design_review` remains readable, but it does not establish the user's
intent on a fresh request. Once pending, the state helper and renderer block
dependent stages until the saved-design choice is resolved.

## Source and proposal pauses

Source selection, saved-design confirmation, and task proposals start with the
shared overall progress checklist. It shows the completed prerequisite and
`ETHOS.md` steps and marks creation as current before the decision content.
Keep its heading and current-step marker when presenting the rendered response.
This context does not introduce build steps, execution settings, or a new pause;
run-only blockers do not prevent independent design review.

For fresh creation without a structured saved design or source choice, the shared
[confirmed handoff](onboarding.md#stateful-responses) includes the canonical source
introduction, question, and choices from `first_eval_templates.py`, immediately
after document confirmation and the overall checklist. Save that canonical
question as `pending_question` and `eval-author-first-eval` as `next_handoff`
before rendering, then end the turn and wait for the source answer. Do not
insert a readiness question before it or render `first_eval_traces` again after
the user has answered it. Legacy continuation questions remain readable and
render as that same combined checkpoint when the fresh condition applies.

Otherwise, after the applicable shared continuation or saved-design decision,
render `first_eval_traces` as the final response when the source choice remains
unresolved, then end the turn. For a standalone checkpoint without a saved
design, supply only `stage: first_eval_traces`, the fresh reconciled `state`, and
its `revision` to the shared renderer. No proposal record, task planning,
observations, or execution settings are needed first.
When a saved design remains after choosing a new proposal, also supply its fresh
`facts.observations` as usual. The canonical question and choices come from the
template module.

For either checkpoint, present the complete output, including `Next Steps`, both
completed shared steps, and the current creation step before the source question.
Collect the user's next reply to this rendered checkpoint; do not move its source question
into a separate question tool. Do not continue planning or investigating
integrations while the answer is pending. Reuse a saved choice instead of asking
again.
Use the shared entry point for the proposal too; its internal `proposal` helper
omits the checklist and state gates. Do not add free-form previews of task scope
or adapter implementation in commentary.

Save the actual source answer and its provenance, then clear the pending source
question. For existing traces, resolve the selected location, runs, and exclusions
before inspection. Then prepare only
the bounded design needed for `first_eval_proposal`: by default one to three
tasks with one example per task. Larger task or example counts require the
user's explicit broader request in `plan.breadth_request.source`. This optional
field binds the proposal to that request. It does not grant approval or execution
authorization. Existing records remain readable and previously approved scope
is retained.

Before rendering the proposal, [assess the agent runner](../runner-creation.md#assess-during-planning)
that the whole task set needs and save it as `plan.runner`. A plan with a User-sim
task requires a conversational assessment. Keep this to read-only inspection; build
nothing before design approval.

The proposal states the counts, shows the task table, the runner plan, and coverage
limitations, names the first task, and explains the one-task build/review pause before the
remainder. It offers the two build choices defined by the template module.
Its fixed feedback question is the final content. End the turn and
wait for actual design approval before implementation or further integration
work. Source selection and readiness to continue do not approve the design.
No additional planning document or generic approval checkpoint is needed.

## Build/run decision

At task-plan approval, save `build_choice` beside `plan` as
`{mode: "build_only"|"build_and_run", digest: <plan_digest>, source: <actual user reply>}`.
Save the ordinary `plan_approval` too. The state interface requires a current
choice when recording a new approval or approving a changed plan. A changed plan
or mode requires its actual new user reply; do not rebind the earlier reply.
A bare approval without a mode needs a focused choice question before saving that approval or
building; do not turn silence into build-and-run. Previously saved approvals
without `build_choice` remain resumable within their existing scope.
Keep the first-task and authored-suite review pauses for both modes.

Build-only includes environment proof and all required verifier checks, including
the configured model judge when applicable. It skips target-agent run settings.
After suite approval, `first_eval_build_complete` links the existing artifacts
and stops without claiming a baseline. Missing run credentials or integration
are not build-only completion blockers. For a later request to run, replace
`build_choice` with `mode: "build_and_run"`, the current derived `plan_digest`,
and that actual request as `source`. The helper preserves any run revocation
through this mode change. Save this update before preparing settings;
retain the authored tasks, validation, and applicable first-task and suite approvals.
Then resolve run settings through the same checkpoint below, preserving the
completed construction and reviews.

For build-and-run, before any construction, collect only missing agent/model,
attempt counts, and user-specified run limits. Reuse known answers. Save the
existing `execution_settings` display fields and an `execution_plan` containing
`{agent, model, cases: [{task_id, example_ids, attempts}]}`. Cases cover the complete
approved task/example set. Harbor attempts repeat a task; Gym attempts repeat
each selected example. Native row numbers and configuration paths are bound later,
when task files exist; they are not invented during planning.

Render `first_eval_execution_settings` with the current approved build-and-run
choice. It shows target/model, per-case attempt counts, validation, limits, and
open questions. The renderer uses actual task progress and the current
construction gate to choose its context and question; saved setup alone does
not imply completed task or review work. Missing settings, including simulator
identity or conversation limits for User-sim tasks, require the user's reply before
any dependent work. Follow this save/display sequence:

1. Save the known `execution_settings`, retaining unresolved inputs as
   `open_questions`. Save `execution_plan` when all its required values are known;
   leave it absent or `null` until then. Render `first_eval_execution_settings` and record
   the delivered message as `execution_settings_presented: {digest: <presentation_digest>, source}`.
2. After any missing inputs are answered, save the resolved settings and plan.
   Reconcile state and render `first_eval_execution_settings` again with the new
   digest. The earlier display is stale when the answer changes the settings.
3. Record that resolved display with its current `presentation_digest` in a separate update,
   then save `execution_settings_confirmed` with the current `settings_digest` and actual
   user-input provenance in a subsequent update. These
   updates retain the user's settings answers without an extra confirmation
   question. Restore revoked run permission separately as described below.

When settings were already supplied, reuse their source, display the resolved
settings, and record the display before confirmation as above.
The settings digest includes the plan and typed execution plan, so changing the
model, counts, cases, or limits reopens only the affected run decision.
Initial build-and-run construction requires this resolved saved setup. The
state helper retains a plan-bound `construction_setup` checkpoint after settings
confirmation or permitted construction, including build-only and legacy builds.
Only the helper writes that checkpoint; caller-provided claims do not establish
setup. Retained tasks cannot establish setup for a changed plan; a legacy record
without a build choice can retain evidence that construction already began.
A changed plan needs fresh setup. Once saved, changed target-agent run settings do not block independent task authoring, repairs, or verifier checks,
even when first-task evidence or review
becomes stale. Reuse applicable reviews, but resolve and display the changed
settings before execution; the prior confirmation stays inapplicable until its
current digest is retained again. A simulation toggle preserves the construction
checkpoint and records the revoked reply under `build_choice.revoked_authorization`. The resolved settings
display then asks for run permission again. Wait for the user's reply to that
display, then update `build_choice.source` to that new reply and remove
`revoked_authorization`. Do not reuse the pre-toggle reply, the settings display,
or the simulation opt-in reply. The helper carries revocation through a change
to build-only and back to build-and-run until the post-display reply restores
permission. A mode change by itself does not remove the revocation.
Re-enabling simulation alone does not restore run permission. Settings
confirmation describes current settings; clearing or replacing it does not erase
the construction checkpoint or renew permission.

After both task reviews, prepare the native `selection` from `execution_plan`
using the [shared selection requirements](#native-selection-requirements),
including Gym row/example verification.
Set `selection.settings_digest` to the current settings digest. Its agent, model,
and task/example/attempt mapping must match the retained execution plan. Current
configuration bytes, integration, validation, access, and suite approval remain
required. The saved build-and-run choice and settings supply execution authority;
do not fabricate `selection.authorization` or ask the user to choose again while
that permission remains applicable.
Task revisions still reopen affected validation and reviews before execution.
A changed plan requires a current build/run choice. Keep prior explicit bounded
execution authorization applicable when resuming work already authorized that way.

### Proposed verifier

Use the [first_eval task table contract](first_eval_templates.md) for the saved
fields and the shared proposal and authored review table. Each proposed task
needs an explicit verifier type and a short scoring rule that explains what
counts as a pass. Describe material model judge limitations in the coverage
note, including unresolved judge configuration. Don't invent a model choice or
replace semantic judgment with brittle wording checks.

The proposal presents the verifier design without requiring a ready judge setup.
After design approval, resolve any required judge inputs through
[validation setup](#validation-setup-before-task-creation) before task creation.
Reuse answers already established during design review without another pause.

## Validation setup before task creation

After saving design approval and before any task scaffolding, fixtures,
instructions, reference solutions, verifiers, or delegated authoring, inspect what
the agreed verifiers need for validation. Resolve missing judge configuration,
compatible runtime, and access for the concrete control work now.
Ask for the missing inputs before starting task creation. Do not leave
a foreseeable setup question until authored-task review. Resolve target-agent settings before building
only for the saved build-and-run choice, as described above.

Save the optional `validation_setup` sibling of `plan` under
`scopes.create.first_eval`, through the existing revision-checked interface:

```json
{
  "plan_digest": "<current derived plan_digest>",
  "mode": "model",
  "requirements": ["<concrete grading-control work, judge setup, and user-specified limits>"],
  "open_questions": ["<actual missing user input>"],
  "source": "<inspected findings or actual user reply provenance>"
}
```

Use `mode: "deterministic"` when no verifier needs a model judge. Record all known
requirements as nonempty plain-text items. For model grading, identify the
supported judge configuration and required controls. Follow the shared
[model-call policy](../shared-prerequisites.md#model-calls-for-requested-work). `source` records actual inspected
findings or replies, not an invented approval. The setup is separate from the
plan so answering these questions does not reopen an unchanged task design.

When required user inputs are missing, render `first_eval_validation_setup` with
the overall progress checklist, known requirements, and focused questions; its
template owns the fixed wording and final call to action. Emit it as the final
reply and end the turn before any dependent work. Ask only what is unresolved,
without requesting cost approval or a call allowance. Do not request secret values.
ask the user to make credentials available in the execution environment. A
pending user choice does not itself require a blocker. For unavailable tooling
or failing access, include the specific dependency and needed action through the
usual **Blockers** section.

When deterministic controls or an existing model setup are already ready, save
the inspected setup with an empty `open_questions` list and continue without a
new approval pause. After a reply, verify the supplied configuration and access,
save its provenance and resolve the answered questions before beginning work.
An empty list is readiness only when inspected findings and actual applicable
authorization support it. Do not guess a model, add an integration to bypass
missing support, or substitute a stub judge to make setup appear ready.

Readiness must already be saved before new task creation, changed task bytes,
authoring activity or receipts, remaining-task authoring, or new validation
evidence can be recorded. Missing setup in an older record is unknown; preserve
completed files, approvals, and evidence, and resolve only missing inputs before
resuming unfinished authoring or validation. When all agreed task files,
environment proofs, and full grading-validation evidence remain current,
report-only refresh and authored-task review can continue without reconstructing
judge configuration or prompting for unused validation inputs. This exception
does not authorize new task bytes, authoring receipts, or grading checks. Changed
grading requirements reopen affected setup questions before further authoring.
A completed suite does not receive another pre-authoring setup prompt.

## Verifier validation before authored-task review

Before `first_eval_review_first`, validate the first task's complete verifier. Before
`first_eval_review_suite`, every agreed task must have current grading-validation
evidence. Follow [task validation](../task-validation.md): known-correct results
and permitted valid alternatives must pass, while relevant incorrect results
must reach grading and receive the expected rejection. Bind retained native
control evidence to the current task revision and declared checks.

When grading uses a model to judge reply meaning or another semantic requirement,
the controls must exercise that actual judge as configured. Writing its rubric,
checking output structure, passing environment smoke checks, or running only the
deterministic portion cannot establish full grading validation. A substitute
judge, hardcoded verdict, skipped semantic check, or target-agent run does not
satisfy this gate. Task revisions reopen affected validation before review.

Use the configuration and access resolved through
[validation setup](#validation-setup-before-task-creation). If a previously ready
dependency stops working, show **Blockers** with the specific needed action and
hold dependent work and authored-task review. Preserve completed work and allow
draft report refreshes with validation clearly incomplete; do not use review-ready wording
or an approval question. The initial task proposal remains a design review
before building and does not require verifier execution.

## First-task build progress

After saving design approval and ready validation setup, initialize
`first_task_build` in the existing creation record through a normal revision-checked update. Bind it to the derived
`plan_digest` and agreed `first_task`, set `active_step` to `environment`, and
record the actual started activity in `source`:

```json
{
  "plan_digest": "<current derived plan_digest>",
  "task_id": "<agreed first task ID>",
  "active_step": "environment",
  "source": "<actual started build activity reference>",
  "receipts": {}
}
```

Render `first_eval_prepare_first` once before work. It includes the provider's initial
explanation and fixed build checklist. During the build, use
`first_eval_build_progress` for subsequent commentary snapshots instead of
free-form build narration. Keep the same rows and ordering; the template owns
their labels, responsible skills in parentheses, and short statuses. Refresh
only when a displayed status, task count, or blocker changes. Keep the latest
snapshot visible during long-running checks; tool calls, polling, and delegation
do not require another unchanged checklist.

The coordinating agent alone emits visible build checklists. Delegated workers,
including environment work, return milestone results and evidence as they finish
so the coordinator can update the shared progress. Yield during long checks so
changed progress can be shown. Do not append deliberation, speculative next
steps, command transcripts, or another checklist. Retain verbose command output
only when it supports a recorded result; keep helper responses and routine
intermediates in memory under the
[temporary-work policy](../shared-prerequisites.md#temporary-work-and-recovery)
instead of saving or printing full state and history. A focused question remains
appropriate when work needs a user decision.

For `first_eval_build_progress` and `first_eval_remaining_progress`, include
`facts.previous_progress` when a snapshot has already been shown for this build
in the current chat. Supply that exact last visible rendered build message,
including its initial explanation and **Blockers** when present. Do not reconstruct that message or store it in
workflow state. After validating current state and evidence, the renderer returns
empty Markdown when the complete visible checklist and blockers are unchanged.
Do not post an empty result or replace it with a handwritten duplicate. If a
commentary update is needed while no displayed progress has changed, use one
brief factual sentence about the current operation without claiming completion.

Omit `previous_progress` for a new chat, an explicit status request, plan or task
rebinding, or a return from review, so the full current snapshot is shown. This
field is accepted only on the two explicit build-progress stages, not on
`first_eval_resume` or review stages. It affects presentation only; current
approvals, evidence, and workflow gates remain required.

The ordered step keys are `environment`, `environment_check`, `grading`, and
`artifacts`. Update `active_step` when the corresponding work starts. Save a
receipt under `receipts.<step>` only after that checkpoint succeeds, with
`{source, evidence: [{path, digest}]}` identifying inspected artifacts or command
results. Preparation retains the actual environment files and starting data;
environment checking retains successful smoke/reset evidence; grading retains
the authored reference and verifier files; artifacts retains the finalized task
README, HTML report, and Markdown task report. Use scoped file digests, so adding a
verifier does not invalidate environment preparation. Failed or merely started
checks never receive a completion receipt. Preserve their logs and keep the
step in progress or explain its blocker.

Reload normal state and observations before each snapshot. The helper derives
completed rows from current receipts; a changed or missing receipt reopens its
row and dependent work. A changed plan or first task requires rebinding build
progress with empty receipts, then re-recording any still-applicable evidence.
When replacing an earlier receipt, clear its dependent later receipts before
recording their renewed checkpoints; do not copy the earlier receipt into an archive.
Absent legacy receipts remain pending. Pass only current build blockers
in `facts.blockers`; the active row shows Blocked and the usual **Blockers**
section explains the needed action. Missing agent credentials or later run
integration do not block independent authoring.

Authored reference and verifier files establish construction, not successful
grading validation. Checklist receipts never replace the
[pre-review validation gate](#verifier-validation-before-authored-task-review),
agent-performance evidence, or human approval. Keep those claims separate in
`first_eval_review_first`. After the first task is approved, later report
refreshes do not restart this build.

## Remaining-task build progress

After saving approval of the current first-task revision, initialize
`remaining_build` through the existing revision-checked update interface:

```json
{
  "plan_digest": "<current derived plan_digest>",
  "first_task_sha256": "<approved first-task revision>",
  "active_step": "tasks",
  "source": "<actual started remaining-task activity reference>",
  "artifacts": null
}
```

Choose the actual current step from `tasks`, `environment_check`, `validation`,
and `artifacts`; completed prior work may make a later step the right starting
point. Render `first_eval_prepare_remaining` initially, then
`first_eval_remaining_progress` for subsequent snapshots. Follow the same compact
commentary and evidence-output rules as the first-task checklist. Both checklists
include the responsible skill names beside each item, owned by the template.
Do not add individual approval pauses for later tasks.

Record task creation, environment proof, and grading validation through the
existing task/evidence records. The renderer derives their counts from current
evidence. Creation and environment rows count only remaining agreed tasks;
validation counts all agreed tasks, including the validated first task.
Tasks can progress individually, so the active row need not follow a global
sequence. An empty remaining set creates no new tasks. Reuse compatible
environment proof; only changed or additional environment work needs rebuilding.

After authoring all tasks, proving their environments, and satisfying the
[pre-review validation gate](#verifier-validation-before-authored-task-review),
refresh both report artifacts and save `artifacts` as
`{digest, source, evidence}`. Its `digest` is the current derived
`remaining_build_digest`; its evidence names the actual `.eval-author/report.html`
and `.eval-author/report_markdown/tasks.md` with their byte digests. This binds the refresh to
current task revisions and successful grading controls. Earlier draft refreshes
do not establish review readiness. Missing or stale artifacts stay pending;
later refreshes during execution do not restart completed authoring.

Pass only blockers affecting current build or validation work. Run-only access
does not block independent authoring. Changed judge prerequisites reopen only
the affected [validation setup](#validation-setup-before-task-creation) and block
dependent work. Build-and-run retains its early settings; resolve changed run
scope through the [build/run decision](#buildrun-decision).
The checklist never supplies validation evidence or agent performance claims.

## Review the authored suite before execution

When every agreed task is authored, its environment is proven, the
[pre-review validation gate](#verifier-validation-before-authored-task-review)
passes, and the refreshed HTML report and Markdown reports are current, render
`first_eval_review_suite`.
Use its grounding in the approved design and `ETHOS.md`, leading review links,
task summaries, honest validation/execution status, limitations, and final
approval question. Required model-based grading and calibration must already
have passed. Task review does not require choosing the target-agent execution
model, credentials, limits, or how to execute it.
Keep those questions and run-only blockers out of this review. Do not append a
generic report footer or routine pause explanation.

Emit the rendering as the final response and end the turn. A nonblocking
question-tool return does not answer it. Do not proceed with execution settings
or agent runs while the suite decision is pending. Revise tasks in place,
refresh their evidence and artifacts, and request review again when
needed. A side question or first-task approval does not approve the whole suite.

Save `suite_review_presented` as `{digest, source}`, using the derived
`suite_digest` and the actual delivered review message reference. After the
user explicitly approves, save `suite_approval` with that digest and the actual
approval reference in a separate revision-checked update. If the host ends the
turn when delivering the review, record its presentation from the prior message
at the start of the response turn, before recording the user's decision.

The digest binds the approved plan and exact task revisions. Changed task files
or design reopen approval; later validation results or report refreshes alone
do not. Missing legacy fields remain unknown, rather than implied approval.
Historical evidence stays readable. After current suite approval, build-only
stops and build-and-run uses the retained early settings without asking again.
Saved records without `build_choice` use their existing concrete execution path;
resolve missing settings there after suite approval.
Suite approval authorizes the task design. Agent execution must remain within
the requested scope.

## Save evaluation trajectories

After suite approval, when agent execution is requested, inspect capture support
using the
[Harbor](../../../eval-author-first-eval/references/harbor-first-eval.md#7-connect-the-agent)
or [native Gym](../../../eval-author-first-eval/references/gym-first-eval.md#7-connect-the-agent)
guidance. Render `first_eval_trajectory_settings` separately, before other execution
settings, without appending their checklist, blockers, or prompt.
The [integration handoff](#missing-actual-agent-integration-handoff) can proceed
earlier with saving disabled and pending.

Save the optional `execution_settings.trajectory_capture` object through the
revision-checked state interface:

```json
{
  "mode": "optional",
  "directory": ".eval-author/jobs",
  "contents": "<actual inputs, responses, tool calls and results the integration retains>",
  "implications": "<known local storage or capture cost implications and material limits>",
  "choice": null,
  "source": null
}
```

For `optional` capture, emit the template's saving/directory question as the final
response and end the turn. Keep `choice` and `source` null until the actual answer;
then save its boolean choice and provenance. For `automatic` or `unsupported`,
keep `choice: null`, save the inspected finding in nonempty `source`, and disclose
it without a consent pause; reuse automatic native capture. Eval Author runners
always emit target ATIF at `agent/trajectory.json`; classify this required native
capture as automatic rather than offering to disable it. Fixed copy belongs
only in the template module. Use specific, nonempty `contents` (a noun phrase)
and `implications` (a concise clause) describing actual retained interactions,
known storage/cost effects, and limits; do not invent availability or zero cost.
An audit against `ETHOS.md` needs usable trajectories, not scores alone.

Default local destinations are `.eval-author/jobs` for Harbor and
`.eval-author/runs` for native Gym. Accept another canonical repository-relative
or absolute trajectory path only through supported retention/export/adapter
settings. Mandatory baseline results, receipts, and health evidence stay under
repository-local native roots even when additional saving is declined. If capture
cannot be separated, use a supported repository-local output root and explain the
requested location's limitation. Preserve native run/attempt identities in fresh
paths outside finalized task directories; never claim an unconfigured destination.

Reuse this suite's choice and directory on resume and authorized independent
reruns; a new suite gets its own choice. Resume pending optional choices at
`first_eval_trajectory_settings`; do not repeat resolved check-ins. Explain changed
support or material implications and resolve only affected settings. When revisiting
optional capture, save changed contents, directory, or implications with `choice`
and `source` null before returning to the check-in; preserve unchanged answers.
An absent legacy setting is unknown: preserve completed results and observe live
jobs without reconstructing it, but inspect and save it before new actual-agent
authorization or launch. Build-only completion and the early construction-settings
checkpoint do not require capture settings.

Once the check-in resolves, configure capture and bind native `selection`, saving
any optional answer first. Enable supported optional capture only for `choice: true`;
leave it disabled on decline. Retain the choice and supported destination in the
native configuration and standalone run commands. Present other execution settings
with a concise choice/directory summary instead of repeating the question or
explanation. Record the refreshed display with `presentation_digest`. Reuse the saved
build-and-run choice and resolved settings confirmation; capture consent does not
require another execution authorization. For saved records without `build_choice`,
record execution authorization separately with `authorization_digest` after binding
the configuration. Saving alone does not authorize execution.
Use state-helper digests: the display
digest omits only capture `choice` and `source`, while selection authorization binds
the choice. Changed directory, mode, contents, or implications require redisplay;
recording an answer alone does not.

After authorized execution, use provider guidance to check each selected attempt's
native identity, readable evidence, and audit-format compatibility offline. Paths,
scores, and viewer access do not prove capture. Preserve originals and available
failed-attempt evidence; record missing, partial, unsupported, or unusable capture
in the existing run review and [suite guide](../suite-readme.md#review-and-rerun-guidance),
separate from baseline outcomes and task acceptance. Report an unavailable or rejecting trace loader as unverified usability.
Additional files require the saved capture preference and the loading rules below. Saving never authorizes an audit or
reruns to manufacture missing evidence.
Runner creation follows the existing in-chat build or external handoff path.

### Check audit usability

Use the installed [`trace_loading.py`](../../scripts/trace_loading.py) boundary
and its [loading contract](../trace-loading.md), the same loader used by audit
measurement. Harbor's trajectory schema parser alone is insufficient: it can
accept incomplete ATIF that the audit rejects. Use `--source-kind atif` for an
original ATIF file and `--source-kind gym` for native Gym rollouts, including
`--row N` for the selected one-based physical JSONL row. Preserve native identity
and report the loader's losses and limitations. If loading fails or dependencies
are unavailable, report audit usability as unverified. Eval Author never converts
traces to ATIF.

When capture permits persisted outputs, follow the loading contract's CLI with a
fresh private `--output-dir` under the supported trajectory destination. It saves
the original source, normalized Compass Trace, and `loading.json` receipt.
When additional saving is declined, pending, unsupported, or absent, inspect an
existing source in memory with `trace_loading.load_snapshot(Path(source), kind,
row=N)` instead (omit `row` except for Gym JSONL). This uses the same installation
and completeness checks through a temporary private snapshot, removes that
snapshot on return, and leaves no optional persisted outputs. Keep the original
source unchanged; a loading check does not start an audit or an agent run.

## Agent-run progress

After the provider confirms that the approved job has launched or entered its
queue, save an optional `run_progress` under `scopes.create.first_eval` through
the revision-checked state interface:

```json
{
  "selection_digest": "<current derived selection_digest>",
  "run_id": "<exact native job identity>",
  "status": "running",
  "active_task_ids": [],
  "source": "<actual native status observation reference>",
  "evidence": [{"path": "<current saved native status record>", "digest": "<actual file digest>"}]
}
```

Use `running` or `waiting` only when observed in native job status. Name an active
task only when that status identifies it, using a subset of the explicitly
selected tasks; otherwise leave `active_task_ids` empty. Keep a current status
record with its exact run identity rather than binding progress to a changing
log. Refresh that record and its saved digest when status changes; do not save
a new file for every poll. A launch announcement, elapsed time, or unfinished
attempt is not evidence that a job is running.

Render `first_eval_run_progress` with fresh observations. Its applicability
requires current suite approval, explicit authorized selection, environment and
grading evidence, matching selection digest, and intact current evidence. A
matching current, explicitly selected actual-agent run with status `running`
preserves the live progress record; a terminal run or control record with that identity
retires it. The renderer's four fixed rows come from the template module and
omit skill labels; they cover grading, execution,
inspection of an actual attempt, and the final artifact refresh. The checklist
does not create evidence or grant permission for retries or additional runs.

Completed counts come only from current terminal attempt evidence in explicitly
selected actual-agent runs, including a job whose status remains `running`.
Retain completed attempts in that same native run record and explicitly select
its exact ID; do not invent separate jobs or wait for job exit to record progress.
Attempt statuses stay terminal, and the suite remains incomplete until the
selected running job becomes terminal. A completed attempt with a zero grade
still counts as complete; execution errors remain explicit. Controls do not count as agent
attempts. Never infer active attempts by subtracting completed from planned
attempts or imply that every unfinished attempt is running. A retained exact
review may complete its row only while its evidence remains current.

Show the checklist after confirmed launch or queuing and refresh it when a task,
attempt, or native status changes. During a quiet run, inspect native status
about once a minute and refresh only when there is a new observation or meaningful
change; do not repeat unchanged updates. Use concise commentary snapshots,
without command logs, deliberation, or additional approval questions. Pass
current blockers through the usual **Blockers** section and pause only dependent
work. Use the affected template row's label as `blocker.step` to mark that row
blocked; an artifact blocker must not mark the running job blocked.
On interruption or resume, inspect the native job before describing it as
running or launching it again. When the job finishes, retain its terminal native
evidence and continue to result review and artifact refresh; the live checklist
does not establish completion of that handoff.

## State and artifact authority

All creation stages require the complete normal, artifact-reconciled state from
the existing state helper and its exact revision. They have no stateless preview.
The saved journey is `create`; `state.ethos.stage` must be `complete`. Normal
state inspection retains completed work and reconciles changed `ETHOS.md`, task
files, and evidence. A state-only prerequisite snapshot is insufficient.

The caller obtains fresh `first_eval_observations` from the state helper and
passes them as `facts.observations`. They contain actual task digests under
`tasks` and actual retained-file digests under `files`. For a bound user-sim
selection, `directories` maps its working directory to a boolean proving that
it still exists inside the repository without a symlink boundary. Missing artifacts are
`null`. The renderer derives applicability from these observations and the saved
`scopes.create.first_eval` record. It never accepts supplied approval, validation,
completion, or progress booleans. Save decisions and actual results before
presenting them. Rendering is read-only and cannot establish permission to build
or run an agent.

Before a design record exists, `first_eval_resume` renders the source question
when no choice is saved. Once the source is known, save the small concrete
proposal before resuming; the renderer does not invent its task rows or insert
another readiness question. Bind the saved choice in `plan.trace_choice` before
presenting that design. An unanswered source choice resumes at `traces`, and an
unapproved design resumes at `proposal`. Once design approval is current,
unresolved pre-authoring validation inputs resume at `validation_setup` before
new authoring or validation work.

```json
{
  "stage": "first_eval_resume",
  "state": "<complete normal state object, not this string>",
  "revision": 7,
  "facts": {
    "observations": {
      "tasks": {"<saved task ID>": "<actual SHA-256 or null>"},
      "files": {"<saved evidence path>": "<actual SHA-256 or null>"}
    }
  }
}
```

Submit the complete payload through the shared entry point:

```bash
python3 -B <skill_dir>/scripts/conversation_renderer.py --input -
```

The caller owns all file inspection, provider checks, report refreshes, and
evidence provenance. No renderer stage performs those actions or changes saved
state. Identical supplied inputs produce identical Markdown.

## Saving the agreed design and evidence

Use the existing [stdin update interface](../shared-prerequisites.md#state-helper-commands),
`journey_state.py --repo <repository> update --input -
--expected-revision <revision>`. A patch places `first_eval` inside
`scopes.create`; preserve the rest of the saved record.
The task rows use the shared [`TaskPlan`](../../scripts/task_plan.py).
The minimal initial record has this shape (replace descriptions with actual
values):

```json
{
  "schema_version": 1,
  "provider": "harbor",
  "ethos_digest": "<state.ethos.confirmed_digest>",
  "plan": {
    "trace_choice": "none",
    "tasks": [{
      "id": "<stable task ID>",
      "example_ids": ["<distinct input ID>"],
      "title": "<task title>",
      "input": "<request and relevant starting state>",
      "behavior": "<behavior under test>",
      "interaction_type": "single_turn",
      "grading": "<how the verifier checks the observable outcome>",
      "expected_result": "<concise observable success summary>",
      "verifier_type": "Custom code + LLMaJ",
      "scoring_rule": "Pass at 1 when the exact SKU count is cited and no decoy count is used, otherwise score 0."
    }],
    "presentation": {"coverage_note": "<usefulness, untested behavior, and verifier limitations>"}
  },
  "plan_approval": null,
  "first_task": "<one planned task ID>",
  "tasks": {},
  "selection": null,
  "runs": [],
  "run_review": null,
  "audit_invitation": null
}
```

Select only the user's agreed provider. For selected traces, replace `none` with
the bounded source selection already agreed with the user. Copy a previously
saved `scopes.create.trace_choice` into `plan.trace_choice` before obtaining
design approval so that its scope digest binds the reused selection. Omitted decisions and
evidence stay unknown. The schema and pure applicability implementation are in
[first_eval_state.py](../../scripts/first_eval_state.py); use its `derive(state,
observations)` return values instead of reimplementing digest formulas. Normal
`journey_state show` exposes both `first_eval` progress and
`first_eval_observations` for this purpose.

After the actual design approval, save `plan_approval` with the current derived
`plan_digest` as `digest` and the user's reply reference as `source`, together
with the actual `build_choice`. Follow [the build/run decision](#buildrun-decision)
for `execution_plan`, `execution_settings`, their display, and
`execution_settings_confirmed` before construction for build-and-run. Build-only
skips those run records. Then resolve and save
[validation setup](#validation-setup-before-task-creation) before recording generated tasks. Each task record contains its stable `path`,
observed task-tree `sha256`, `review` (initially `null`), `environment`,
`validation` (initially `null`), and `limitations`. Environment and validation
observations use `{sha256, status, source, evidence}`; each retained evidence
reference uses `{path, digest}`. A first-task approval uses
`{sha256, decision: "approved", source}` bound to the actual reviewed revision.
Obtain task bytes from `journey_state.task_digest(repo, task_path)` and retained
file digests from SHA-256 of their actual bytes. Never invent a digest from a
filename, intended result, or approval. The state helper enforces previously saved checkpoints, so approval cannot be
combined with the dependent generation in one update.

For build-and-run, settings and confirmation are saved through the linked
build/run decision before construction, or when a later run is requested on
an already approved suite. Reuse those records after suite approval.
Only saved records without `build_choice` use the existing concrete authorization path:
save `execution_settings`, present it, and record `execution_settings_presented`
with the current derived `presentation_digest` and actual delivered message reference.
Actual bounded permission for that legacy execution path is recorded in
`selection.authorization` using the derived `authorization_digest` and authorizing
reply reference. Build-and-run uses `build_choice` and
`execution_settings_confirmed` instead; do not request or record a second
execution authorization.

### Native selection requirements

For both build-and-run and the legacy authorization path, `selection` retains
the explicit config reference, selected `cases`, agent/model identity, source,
and applicable `settings_digest`. Each case names `task_id`, agreed
`example_ids`, and positive `attempts`; native Gym also names the corresponding
one-based dataset `rows` and retains complete input references under
`selection.inputs`. During native Gym selection preparation, inspect the
composition and selected complete rows to verify each row/example pair against
the authored inputs. `validate_selection` checks row shape; `selection_current`
binds the inspected config and input bytes, without inferring example identity
from row counts.

For a suite with User-sim tasks, pass the result of the
[suite check](../harbor-user-simulation.md#run-the-suite-as-one-job), or of a
one-task translation, to
`first_eval_state.bind_user_sim_translation(repo, result.to_dict())` to bind
the retained configuration and every consumed input, including one
scenario per planned User-sim task under `user_sim.scenarios`. Merge its
`config`, `inputs`, and `user_sim` fields into the existing selection. The helper
requires the translator's original `input_digests` receipt and rejects changed
sources or generated files. Regenerate the translation after any input change.
Do not replace receipt digests with freshly computed values to reuse old prompts.
It also requires paths inside the target repository and preserves the native working
directory. If a consumed prompt is outside the repository, retain a local copy
and regenerate the native configuration to consume that copy before binding.
Keep each run's translated files outside the task tree and retain them with its
evidence. Do not overwrite earlier inputs when preparing another run.

Save `execution_settings.user_sim` with `agent_model` and `conversation_limits`
as explicit display text grounded in the selected native configuration. The
native configuration owns runtime settings. Conversation limits must describe
the whole exchange, not a simulator timeout that the runtime does not enforce.
Bind observed interactive-runner proof through `selection.bridge` using its
existing `{source, evidence}` shape. This proof must show opening-request
fidelity, session continuity, participant identity, and the required information
visibility. Translated files, interface declarations, and synthetic controls do
not establish this proof. Missing settings or proof keeps execution blocked.

One selection and one Harbor job cover every approved task of a suite with
User-sim tasks, following the
[per-task rules](../harbor-user-simulation.md#run-the-suite-as-one-job). The selection is current only
when every planned User-sim task has its scenario bound. Do not silently omit
tasks from the approved plan or convert their interaction types to fit the runtime.

Retain native `runs` with their stable IDs, selected task revisions, native
attempt identities, statuses, rewards, and evidence. Explicitly save
`selected_run_ids`; directory membership, append order, and a reviewed attempt do
not select a run. Save `run_review` with `run_id`, `attempt_id`, the run's derived
`run_digests[run_id]` as `digest`, inspection `source`, and material `limitations`.
Write the selected run's current Markdown review outside the task tree, such as
`.eval-author/.working/run-review.md`, identifying the same run and
attempt and its observed findings. Bind it under `run_review.summary` as
`{path, digest, run_id, attempt_id}` after inspecting the actual saved text.
Do not bind this review to the report-generated suite README, which
changes on refresh. Missing or changed summary evidence reopens the review.

After completion, `audit_invitation` records `{status: "pending", source: null}`;
the user's actual response changes its status to `accepted` or `declined` with
that reply's source. The existing handoff state controls entering the audit.

## Stages and review boundaries

| Stage | Required context and rendered response |
|---|---|
| `first_eval_saved_design` | A pending saved-design choice on a fresh request; compact saved scope, historical approval, and current progress, then a fixed continue/revise/new-proposal question. End the turn before any dependent work. |
| `first_eval_traces` | Confirmed `ETHOS.md`; fixed optional-source question and choices unless the source decision is already saved in the creation scope or plan. Inspect only selected traces after resolving their location, runs, and exclusions. |
| `first_eval_proposal` | Saved proposed task designs, the shared three-column task table, concise coverage and limitations, first-task choice, and fixed design feedback question. The question is the last content. The build/run choice is offered here; detailed run settings follow approval only for build-and-run. Run-only blockers remain deferred. |
| `first_eval_validation_setup` | Saved design approval and inspected grading requirements. Show known validation setup and ask only missing judge configuration or access before any task creation. Ready setup continues without an extra approval pause. |
| `first_eval_prepare_first` | Previously saved design approval, ready validation setup, and resolved early settings for build-and-run; initial provider explanation and compact build checklist. Author exactly one task in its permanent directory, prove its environment before writing its verifier, and satisfy the pre-review validation gate before returning for review. Build-only needs no target-agent execution settings. |
| `first_eval_build_progress` | Saved approved first-task build activity and fresh observations; the same fixed checklist with short completed, active, pending, or blocked statuses. Use commentary during work, without adding narration or requesting approval. |
| `first_eval_review_first` | Current first-task files, saved environment proof, complete current verifier validation, and refreshed HTML and Markdown artifacts. Lead with the approved task's stable ID and grounding in `ETHOS.md`, then link the HTML report's Tasks view or the Markdown task report (`report_markdown/tasks.md`). Follow with one authored task row from the saved report, a verifier limitation, and separate environment, verifier-validation, and execution status. Link the task README and end with the first-task approval question. |
| `first_eval_prepare_remaining` | Saved approval of the current first-task revision and environment proof. Initial explanation and skill-labeled checklist for building the remainder, checking environments, validating all verifiers, and refreshing artifacts. |
| `first_eval_remaining_progress` | Current remaining-build activity after first-task approval; compact checklist with evidence-derived task counts, responsible skills, short statuses, and current build blockers. |
| `first_eval_review_suite` | Every authored task's current environment and complete verifier-validation evidence plus current report artifacts. Ground the summary in the approved design and `ETHOS.md`, link the HTML Tasks view or the Markdown task report, show one authored row per saved task in proposal order, summarize current validation/execution evidence, and end with the explicit suite-approval question. No run settings or run-only blockers. |
| `first_eval_execution_settings` | Current approved build-and-run choice before construction, or retained authored-suite approval for saved records without `build_choice`. Display the early target/model and per-case attempt plan, validation work, user-specified limits, and open questions. For records without `build_choice`, avoid repeating the task inventory. This display records settings rather than granting execution scope. |
| `first_eval_build_complete` | Current approved and validated build-only suite with report artifacts. Link the artifacts and stop without target-agent execution or a missing-run blocker. |
| `first_eval_ready_to_run` | Current suite approval, validation of every selected task, and a saved applicable settings display. Explain that verifiers accepted the known correct results and rejected the incorrect results tested; this validates grading rather than measuring agent performance. Announce execution only with applicable explicit authorization, access, and no blocking dependency; otherwise ask one focused question about the missing setting or authorization. |
| `first_eval_run_progress` | Observed native launch or queued status with current authorized selection and digest-bound current status evidence. Render the standard checklist without skill labels, evidence-derived completed/planned attempts, recorded execution errors, and only actually observed activity. No run-only approval pause or inferred activity. |
| `first_eval_results` | Review an exact retained current actual-agent attempt when its evidence is available; otherwise present the incomplete inventory and missing-evidence blocker. Separate completed, quality-failing, infrastructure-failing, missing, and unavailable-evidence outcomes. Link verified evidence and rerun instructions, reconcile delivered work, and show completion only when justified. |
| `first_eval_resume` | Derive the pending creation stage from saved decisions and fresh artifact observations, including an unresolved saved-design choice. Reuse applicable answers and authorization after that choice. It emits no welcome or initial readiness question. |
| `first_eval_simulation_disabled` | Explain the saved suite's disabled simulation status using the shared [opt-in gate](../coverage-planning.md#enable-experimental-user-simulation). Retain tasks and results. |
| `first_eval_trajectory_settings` | Current authored-suite approval and inspected capture settings; follow [Save evaluation trajectories](#save-evaluation-trajectories) for the separate disclosure or optional-saving question. |
| `first_eval_blockers` | One or more saved blockers preventing the current action, with specific reasons and needed actions. Preserve independent progress. |

The proposal uses the saved plan's `presentation.coverage_note` for its usefulness,
untested behavior, and verifier limitations. The proposal table uses saved
`id`, `behavior`, `expected_result`, `verifier_type`, and `scoring_rule`.
Authored reviews use the same columns with rows read from the refreshed report
snapshot by `first_eval_table_data.py`. Use the saved stable `id` for task
labels in proposals, saved designs, build and run progress, and reviews so users
can locate the same task in the report and filesystem. A descriptive `title`
does not replace that ID. Follow the shared
[expected-result summary contract](../suite-readme.md#expected-result-summaries)
for the proposal and review fields. Do not create a separate user-facing planning
document.

Execution settings come from the saved record's `execution_settings`, with
existing plan-presentation fields retained as a compatibility fallback. They
contain `agent_model`, `attempts`, `validation`, `limits`, and `open_questions`.
The optional `trajectory_capture` object follows
[Save evaluation trajectories](#save-evaluation-trajectories).
User-sim selections also include the simulator display settings described above.
Retain target/model and selection details for reproducibility. The early build-and-run
display includes the typed execution plan; later recaps avoid duplicate inventory.
Ask focused questions for missing run settings. Record the actual display
through the state helper; viewing rendered output cannot count as delivery or
human approval. Local controls remain distinct from actual-agent runs.
For a saved record without `build_choice`, an affirmative reply to an explicit request
to run within displayed limits is execution authorization, not another task-review decision.
Build-and-run instead reuses the saved choice and resolved early settings. Record that reply
and proceed when its authorization is current; do not request a second approval.
The ready-to-run recap reuses current saved grading results and does not imply
that calibration was performed again.

## Facts and verified navigation

Prose facts are plain text and escaped as literal content. First-task and suite
reviews require `facts.task_rows` read from the saved report snapshot using
the [first_eval task table contract](first_eval_templates.md). First-task
review also supplies a meaningful `grading_limitation` when documented.
Results require `input`, `observed`, `grade_explanation`, `quality_failures`,
`identity_limitations`, and `reconciliation`; retain unknown model health and
other material limitations. If no current selected actual-agent review exists,
the incomplete results response requires only the honest `reconciliation` and
verified report links; optional rerun navigation may be supplied when available.
It reports saved identities as historical, never fabricates a reviewed response
or agent performance, and shows a missing-evidence blocker. `access_ready` is an observed boolean for run
readiness, never an authorization flag. Supply `missing_execution_question` only
when a focused question is needed.

Pass destinations separately under `facts.links`. Each destination is an object
with an absolute `target` and optional `fragment`:

```json
{
  "links": {
    "report": {"target": "/absolute/repository/.eval-author/report.html"},
    "readme": {"target": "/absolute/repository/.eval-author/README.md"},
    "tasks_markdown": {"target": "/absolute/repository/.eval-author/report_markdown/tasks.md"},
    "runs_markdown": {"target": "/absolute/repository/.eval-author/report_markdown/runs.md"},
    "tasks_view": {
      "target": "/absolute/repository/.eval-author/report.html",
      "fragment": "<verified Tasks navigation ID>"
    },
    "task_readme": {"target": "/absolute/repository/.eval-author/tasks/<task-slug>/README.md"},
    "rerun": {
      "target": "/absolute/repository/.eval-author/README.md",
      "fragment": "<verified saved run instructions heading anchor>"
    }
  }
}
```

Before calling the renderer, verify that every local target exists, is within
the allowed repository without symlink traversal, and identifies the intended
artifact. Verify HTML fragments against real element IDs and Markdown fragments
against actual heading anchors, including duplicate-heading suffixes. A plain
local target containing `#` names that literal file; supply a navigation fragment
in the separate field. The renderer formats these verified values without
reading files or proving that navigation exists.

Both task reviews require `readme` and `tasks_view` with its actual `cases`
fragment; first-task review also requires `task_readme`. Results require `report`,
`rerun` with a verified fragment, and
`runs_markdown` for Harbor or `readme` for native Gym. These provider-specific
links are required for incomplete, failed, and unreviewed results as well.
Optional `task_rerun` also requires a verified fragment. Do not hard-code
a heading slug without checking the generated README.

Results additionally require `links.run_evidence` and `links.attempt_evidence`.
Each is a mapping from the exact saved evidence path to its verified destination.
Their key sets must match the reviewed run and attempt evidence respectively.
Later runs do not replace that saved review identity. Inspect the actual attempt
before supplying its input, actions, and grading explanation; configured identity
alone does not establish the observed backend model or model health.

First-task and full-suite review put their HTML report and Markdown task report links in the leading
review action, before the item summaries. Do not append the generic report footer
or routine skill-pause explanation to that rendering; separately required host
attribution still applies. Incomplete results use the same leading report navigation as completed results.
Follow [suite review guidance](../suite-readme.md); do not duplicate artifact links.

## Completed run review

Completed creation results use the flow template's linked run-review guidance
before substantive results, supporting evidence, and any pending audit invitation.
Link the verified HTML report once, and for Harbor the
Markdown runs report (`report_markdown/runs.md`) once, or for native NeMo Gym the
suite README once; do not append the generic report footer. Keep this
guidance when an accepted or declined invitation is no longer shown.

Explain how to inspect the saved run's tasks, attempts, grades, and available
evidence using the provider's supported navigation. For Harbor, direct the user
to the report's Runs tab and the selected saved run, preserving the direct links
to that run’s retained native results. Failed or unreviewed runs link only current
retained evidence; unavailable evidence does not produce a run link. Native NeMo
Gym run evidence
is linked from the authored run guidance in the suite README, outside its
generated section; do not imply that its attempts appear in the report's
Harbor-only Runs table. Preserve verified evidence links and limitations, and
follow [review walkthrough requirements](../suite-readme.md#show-the-user-how-to-review)
without duplicating the report or README links.

## Missing actual-agent integration handoff

When actual-agent execution is being prepared and inspection establishes that
its supported adapter, entry point, or configured Gym–Harbor bridge is missing,
follow the saved `plan.runner`. For `create` or `extend`, build and prove the
runner in this chat using [runner creation](../runner-creation.md#build-after-approval).
For `handoff`, or when no assessment is saved, use the renderer's external
engineering handoff and don't build the integration here. When inspection during
building fails an eligibility check, leave `plan.runner` unchanged and save
`runner_handoff: {reason, source}` beside `plan` through a revision-checked
update, naming the unmet check and the inspected source. The renderer then uses
the external handoff, and existing approvals stay current. Keep task authoring,
verifier validation, and review moving; they neither need nor prove the agent connection.

The handoff is available before a task design exists or the suite is approved.
When capture support or the saving choice is still unresolved, its context uses
`trajectory_capture: {"enabled": false, "pending": true}`. The fixed prompt
keeps optional saving disabled and asks for configurable capture support. Required
native ATIF remains enabled. Resolve the
separate [trajectory-saving check-in](#save-evaluation-trajectories) after suite
approval, then apply the saved preference before execution.

Save the missing integration through the existing state helper as a blocker
with `id: "agent-integration"`, `phase: "create"`, and a concrete `message`
identifying the actual agent, selected provider path, missing interface, and
inspected evidence. Normalize an older custom blocker for this same dependency
to this ID and phase through a revision-checked update, retaining its findings
and unrelated blockers rather than duplicating it. Execution, results, and the
dedicated blocker stage include this saved blocker automatically; an optional
matching `facts.blockers` entry can supply the observed reason. The renderer
owns its step label and needed action regardless of caller wording, and adds the
in-chat runner notice or the copyable coding-agent prompt after **Blockers**;
fixed copy lives only in
[first_eval_templates.py](../../scripts/conversation_flows/first_eval_templates.py).
Do not replace that output with a permission question. Defer this run-only
blocker during independent proposals, task preparation, validation, and authored
task review rather than appending it to those checkpoints.

The saved context comes from the repository, actual agent, confirmed
`ETHOS.md` path, selected provider or configured Gym–Harbor path, and agreed task
and example IDs, plus each agreed interaction type, state requirements,
prerequisite checks, and conversation scenario. Expected scenario paths are
locations to verify, not proof that files exist. For user-sim, carry the saved
simulator settings and the execution input bindings when they belong to the
current plan. Either path retains the requirements for opening-message fidelity,
continuing sessions, information visibility, termination, reset, target ATIF
export, and separate target/simulator evidence. Include the actual retained paths for already created selected
tasks; planned tasks have no invented paths. Unrelated task directories are not
selected by membership. Keep existing tasks, verifiers, source selections,
construction declarations, and evidence intact. For a handoff, the user can copy
the prompt into a separate chat in their chosen coding harness; displaying it does
not authorize dispatching that chat, changing the agent, or starting a model run.

After building here or on return from a handoff, inspect the integration and its
reported checks. Recheck the installed runner or entry point, native
configuration, selected task/row and example mapping, reset behavior, target ATIF
export, and output collection against the actual agent.
A configured Gym–Harbor path must use that bridge; direct Harbor execution of
converted tasks does not satisfy it. Do not substitute controls, a fixture/demo
target, or another agent for the user's agent. Preserve limitations and failed
checks, and clear the saved blocker only when the missing supported connection
is established. A created runner or completed engineering work alone is not native
execution evidence or run authorization: reuse applicable authorization and resolve
missing run settings through their existing checkpoint before any target-agent attempt.

## Blockers and the audit invitation

Save blockers through the existing state helper. Supply `facts.blockers` as
objects containing the matching saved `id`, `step`, `reason`, and `needed`.
The renderer uses the shared Blockers heading and escapes these explanations.
Proposal approval remains focused on design; use the dedicated blocker stage
when design itself cannot proceed. During local authoring, show only supplied
blockers for the current action and defer run-only dependencies. At execution
and results checkpoints, explain all applicable saved creation blockers.

When creation is complete, save a pending audit invitation before rendering the
handoff. The fixed invitation follows the linked completed-run review guidance
and is the final substantive content. Acceptance follows
[Return to an audit](../shared-prerequisites.md#return-to-an-audit) with
confirmed `ETHOS.md`, task locations, provider, selected evidence, exact reviewed
run and attempt, limitations, and preferences. Recheck only changed or
audit-specific prerequisites. Missing audit traces block the audit while leaving
creation complete; do not silently create them with extra evaluations. Declining
starts nothing and suppresses repeat invitations. Acceptance alone authorizes
neither task expansion nor unrequested agent execution. Incomplete creation instead leads
with unfinished work and its blockers.

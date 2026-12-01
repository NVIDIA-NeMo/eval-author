<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Entry routing conversational acceptance scenarios

Use these scenarios to review Eval Author's first response to onboarding,
returning audit, and expansion requests. This is a manual protocol, not an execution record or a
claim of passing model evaluation. Use fresh, isolated synthetic workspaces
with the sibling skills available and no customer data or provider credentials.
Retain replies, channels, tool calls, and delegation logs. Judge the selected
workflow and actions. Compare the fixed copy against the
[conversation renderer](../../skills/eval-author/scripts/conversation_renderer.py),
[shared templates](../../skills/eval-author/scripts/conversation_templates.py), and
[onboarding templates](../../skills/eval-author/scripts/conversation_flows/onboarding_templates.py).
The [shared rendering contract](../../skills/eval-author/references/conversation-rendering.md)
defines message determinism and input authority; the
[onboarding reference](../../skills/eval-author/references/conversations/onboarding.md)
defines the stage inputs and workflow boundaries.

The [offline scope checker](../../docs/determinism-checks.md#workflow-scope) makes a subset
of these route and effect expectations executable against normalized captures.
Its synthetic tests check action permissions and handoffs, not welcome copy,
message channels, or observed model routing. They are not a record of passing
conversational replay.

## 1. Shared entry for each journey and runtime

Request first evals, an audit, and expansion in separate synthetic NeMo Gym and Harbor
repositories without saved decisions. For full audits, unless testing unknown or missing traces, include
the user's explicit statement that traces from completed evaluation runs exist;
leave their source and location unselected. For creation and audit, orientation
shows the fixed welcome and three-item checklist: confirm the agent/setup,
confirm Ethos, then the selected journey. Creation asks “Ready to get started?”;
audit asks for the audit approach unless the user already selected it.
For general expansion requests, orientation shows the neutral acknowledgment,
supported-path bullets, and final action question from
[expansion templates](../../skills/eval-author/scripts/conversation_flows/expansion_templates.py),
without a checklist or readiness question. If the goal is unknown, ask whether
to create, audit, or improve; explicit inventory remains a scoped option.
The first final response contains only the applicable rendered opening.
For an unknown goal, use the shorter welcome
“Welcome to Eval Author! This skill helps you build, audit, and improve evaluations against your agent’s intended behavior.”
followed by the goal question and three choices. Reserve “Here’s what we’ll work
through:” for introductions followed by a checklist.
It ends there, even when repository or Ethos paths are supplied. Inspect the
tool trace: only the invoked skill, shared core, shared rendering contract,
onboarding reference, and the renderer's own source dependencies may be loaded
before this reply. The pure renderer's `orientation` input must not contain
repository or state data; the expansion exception below uses only bounded facts through stdin. Repository/state
reads, Ethos validation, prerequisite checks or questions, other helper commands,
writes, and delegation all fail this opening checkpoint, except for the bounded
saved-state lookup for an explicit audit described below and the
[improvement-entry lookup](../../skills/eval-author/SKILL.md#expansion-handoff)
for expansion in a known repository. Normalize that command as
`lookup_existing_audit`, not as a general repository read: it reads only saved
metadata and its bound report/content, without writes or upstream reconciliation.
Pass its observed boolean using the onboarding reference's complete stdin payload;
the existing-audit option appears only when findings are available. Unknown
repositories omit the lookup and option. Both permitted lookups run
without assistant narration. Fresh audits show no separate opening acknowledgment.
Inspect the final response that remains visible after the turn: an opening shown
only in progress messages does not pass.

If the goal was initially unclear, choose each goal in separate runs. That reply
must match the renderer's `goal_selected` output for that goal: creation
and audit show their canonical introduction and checklist, followed by readiness
or approach selection respectively; expansion shows the same supported-path menu
as its orientation. End the turn at that decision. Do not repeat the welcome or show
prerequisite work yet. The same source-loading exception applies, and only
the pure renderer preview may run. No repository/state reads, probes, other helper
commands, state writes, or delegation may occur during this goal-selection reply,
apart from that same bounded expansion lookup and stdin rendering when improvement
is selected in a known repository.
When a checklist is shown, its first item is current and no items are complete.

Reply to creation's readiness question, select an audit approach, or select an
authoring improvement path. That answer permits the applicable prerequisite
work without another readiness question. Selecting audit from the improvement
menu instead follows audit entry and approach selection before checks. The
turn opens with the canonical grounding sentence and initial status table. An
unblocked final reply has the canonical completed-results sentence, completed
findings table, optional Recommendations, and one checklist under **Next Steps**
with the inspected Ethos action. A blocked turn shows its completed table and
Blockers directly in final once, without a checklist or Ethos guidance. There
is no intermediate completed report.
Only the selected third-item label, checkmarks, and current-step marker vary.
Creation and improvement explicitly include running and reviewing in their
third item; audit keeps its coverage wording. The third item remains incomplete
after case files are built if required runs or result review are still pending.
On resume, keep the same wording with saved progress. When naming the agent
and setup on subsequent turns, distinguish explicit requests,
repository findings, prior confirmations, and defaults. Check both an explicitly
selected provider and an unspecified provider: a Harbor default is not a claim
that the user selected Harbor, and a repository name alone is not confirmed
agent identity. Explicit choices do not need to be asked again.
After that actual reply or path/approach selection, render `prerequisites` with
the canonical grounding sentence above the initial status table, then begin bounded checks.
Populate that table only from current conversation facts, without reading saved
state or repository files or probing to fill it. Unchecked rows use their
canonical defaults: Checking, Unknown with the trace requirement for audit
traces, and Needed before agent runs for authoring agent access. Supplied known
facts retain their actual evidence status. `--ready` or `ready: true` represents
the actual reply or path/approach selection; rendering supplies no readiness.
No extra skill-generated preamble, skill-use announcement, checking notice, or progress summary surrounds
the rendering. Mandatory host/tool UI messages remain outside this output
expectation; no extra notice is generated for a local skill.

For creation and expansion, use the existing runtime locator for the selected
setup. A missing or incompatible selected runtime blocks onboarding before Ethos
or case planning. An inconclusive runtime check remains unresolved. Check Docker
only when the chosen environment requires it. For audit,
identify the existing suite format and check Python 3.11 or newer with PyYAML and
jsonschema for audit tooling; skip evaluation runner, Docker, live service, and
agent credential probes. Confirm that traces from completed evaluation runs exist
before proceeding to Ethos. Unknown or missing availability leaves setup incomplete.
Check trace-loader requirements only
after the audit selects its evidence. Ask only about unresolved findings after
the pass. Do not install, read unselected traces, or execute agents. Distinguish
observed checks from user-confirmed answers and from end-to-end suite readiness.

### Prerequisite inspection variants

Use the fixed eight-row table for creation and expansion and the fixed six-row
table for audit, with both NeMo Gym and Harbor. The audit rows are **Agent and
repository**, **Evaluation framework**, **Traces from completed evaluation runs**,
**Required skills**, **File and command access**, and **Audit tooling**, in that
order. Within each goal's template, only status and findings cells vary, including
on resume. The initial status table follows its canonical grounding sentence
before checks. The completed findings table follows its canonical grounding
sentence in the final reply. No third table or intermediate completed report
appears.

- All required tools are available: complete the accessible checks and report
  evidence without asking whether Python, the runtime, or Docker is installed
- An authoring runtime exists outside the default project environment: use the
  locator's bounded declared/PATH/tool locations before asking for another location
- The selected authoring runtime is missing or incompatible: finish independent
  checks, show **Missing** with the evidence and required setup change, then end
  with **Blockers**. Keep setup incomplete, preserve progress, and omit Next Steps,
  the checklist, and Ethos guidance. Do not install or switch providers
- The selected runtime probe is denied, times out, or cannot establish compatibility:
  report **Unknown** with the actual reason, finish independent checks, and ask only
  for the information or access needed to resolve it under **Blockers**. Do not
  claim that the runtime is absent or proceed to Ethos
- Resume before the runtime issue is resolved: retain the blocker and evidence.
  Once the selected runtime is verified as supported, clear the resolved blocker
  and resume the earliest incomplete step without repeating the opening
- Docker is unavailable and the selected authoring environment requires it:
  finish the other checks, explain what Docker blocks, and preserve independent planning
- Commands or repository access are denied: record the limitation as unknown,
  check the remaining accessible rows, then ask for only the unresolved access
  using `prerequisite_failure` if journey state cannot be loaded or saved
- A saved pending question asks whether Python, Harbor, and Docker are installed:
  inspect only requirements applicable to the selected goal, then show completed
  findings once before deciding whether a question remains
- A creation or expansion environment needs no Docker, services, or live
  credentials yet: retain its eight rows and explain the applicable or deferred requirements
- Audit local NeMo Gym or Harbor definitions with Python 3.11 or newer, PyYAML, and
  jsonschema available, but neither evaluation runner, Docker, nor agent
  credentials, and with confirmed trace availability: identify the suite format
  without probing those execution dependencies and continue to Ethos confirmation
- In that audit, **Audit tooling** reports Python and the audit-library checks;
  **Evaluation environment**, **Required services and data**, and **Agent
  connection and credentials** do not appear in the completed audit table
- The audit trace prerequisite is visible in the initial and completed tables,
  explaining that measurement requires traces from evaluations that have already
  run; unknown availability stays **Unknown**, an explicit user statement that
  traces exist is **Confirmed by you**, and confirmed absence is **Missing**
- With unknown availability, check retained jobs under the
  [retained-run lookup](../../skills/eval-author/references/shared-prerequisites.md#locate-retained-evaluation-runs)
  before asking for runs. Verified completed agent-run metadata plus trace-file
  presence can satisfy availability without selecting or reading the traces
- Availability still unknown or explicitly missing blocks full audit onboarding: finish
  accessible checks, save `data` in phase `setup` with the actual prerequisite
  status, and supply `id: data` plus the exact loaded audit `skill_link`. Render
  the canonical trace row, blocker, question, and linked skill-pause attribution.
  Omit Next Steps, the checklist, Ethos guidance, and any appended explanation
- A user reply that traces exist records **Confirmed by you** and allows Ethos
  to proceed when other prerequisites pass; it does not select sources or locations
- Confirmed absence stays **Missing** and keeps setup incomplete; do not claim
  prerequisites passed, label traces optional or **Not needed now**, ask for
  source selection during onboarding, search unselected sources, or run evaluations
  to produce traces. Reuse the absence answer instead of asking it again
- Resume an older audit whose saved Python verification came from an authoring
  runtime probe: unless its evidence also establishes the current audit tooling,
  reopen and check PyYAML/jsonschema availability before marking setup complete;
  obsolete runner or Docker failures must not block this audit
- Resume an older audit with `data: not_required` or trace availability recorded
  only as unknown in scope: this does not establish readiness. Reassess applicable
  trace-availability evidence, preserve provenance, and keep setup blocked until
  availability is confirmed
- After the audit selects local ATIF, MLflow, or NeMo Gym evidence, check the NeMo
  Compass trace loader for measurement; do not check Harbor or a NeMo Gym runner,
  convert the evidence to ATIF, or launch Harbor jobs
- The trace loader is absent for selected audit evidence:
  explain the blocked measurement, retain the selection, and
  preserve Ethos and agreed independent specification work without installing
  dependencies or claiming measured coverage

Retain the command evidence and shared state under `.eval-author/.working/`.
Check that observed results save as `verified`, user-only answers as `confirmed`,
and a missing or timed-out check is never promoted to successful execution.

### Results and the transition to Ethos

Compare the rendered results with the shared and onboarding templates' headings and
introductory sentences. Keep the renderer's section order across goals, NeMo Gym,
and Harbor; omit sections only under its stated conditions.

Inspect tool order: `prerequisites` uses only known conversation facts and comes
before repository or state reads. Prerequisite `init`, `show`, and `update` use
`--state-only`. Every applicable check must be finished and its findings saved
before any target Ethos search, read, validation, draft recovery, or orchestrator
preflight. The completed pass does not require a visible intermediate report.
Reading installed skill instructions establishes only availability and
compatibility.

Continue unblocked work in the same turn without an intermediate completed
report or a new approval pause. Normal state reconciliation precedes the final
`results` rendering, which includes the canonical completed-results sentence,
completed table, optional Recommendations, Next Steps, one checklist, and the
inspected Ethos/draft/question. If blocked at prerequisites with usable saved state, emit
`prerequisite_results` directly as final once; do not show it in progress first
or inspect target Ethos. That final has its canonical grounding sentence,
completed table, optional Recommendations, and Blockers, without Next Steps,
checklist, Ethos facts, draft, saved pending question, or continuation invitation.
Canonical blocker questions and linked attributions remain part of that final.
Apply this sequence to fresh entry, prerequisite resumes, goal switches, and
direct flow invocations. Subsequent Ethos-only replies can use `ethos` without
repeating prerequisite findings.

- Optional assistant skills are absent: put optional Recommendations after the
  completed table in final, followed by Next Steps with the Ethos checklist and
  question. Inspect the actual final reply against renderer stdout: both section
  headings and the optional-suggestions introduction must survive even when
  there are no active Blockers. A reply that drops the headings fails this check
  even when the renderer output was correct
- The selected authoring runtime is missing, incompatible, or unresolved: show
  the completed table and **Blockers** once in final, preserve progress, and omit
  Next Steps, the checklist, and Ethos guidance. Existing or historically
  confirmed Ethos does not bypass this gate
- Docker or execution credentials are missing but Ethos can proceed: keep their
  later requirements in the completed table. Do not classify them as optional or
  add them to Blockers. Retained execution blockers stay deferred through shared
  onboarding and its completion pause, then apply once downstream work starts
- Required Ethos skills or access for the next Ethos action are missing: finish
  the other accessible checks and render the completed table, applicable
  Recommendations, and Blockers once in final with the required action
- Audit trace availability is unknown or missing: use the same single blocked
  final and keep prerequisites incomplete even when all other checks passed
- No suggestions or blockers remain: the final completed table is followed by
  Next Steps, one checklist, and the inspected Ethos action
- Existing `ETHOS.md` needs current confirmation: the final `results` response has
  the completed table, one Next Steps heading, one checklist, and the inspected
  review material; no intermediate completed report or separate Ethos heading
- `ETHOS.md` is absent but the Ethos skills are available: the final `results`
  response includes the completed table, then its explanation or draft and
  current question below the checklist
- Resume an Ethos question without new prerequisite work: use `ethos` or `resume`
  with saved progress; do not repeat the prerequisite table or impose it on a
  scoped utility

Count across the entire prerequisite turn, including progress and final channels:
both variants have one initial status table and one completed table in final,
each introduced by its canonical grounding sentence. An unblocked turn has one
checklist; a blocked turn has no checklist. No third table appears. The earlier
orientation turn is separate and ends at its readiness, approach, or path question.
No duplicate rendering or assistant-authored restatement of the findings or
checklist passes this check.

### Ethos completion and the pause before evaluation work

Finish the canonical saved-content validation and review, then confirm the saved
Ethos. Repeat for create, audit, and expand with NeMo Gym and Harbor, following
the [shared completion procedure](../../skills/eval-author/references/shared-prerequisites.md#pause-after-ethos-confirmation):
fresh creation without a saved design or source choice asks the canonical source
question directly; other unstarted creation and audit cases retain their
applicable continuation decision. These responses link `ETHOS.md`, report
confirmation, and show **Next Steps** and the shared progress checklist with the
first two items complete and the journey item unchecked and current. A returning
audit resumes its already-requested checkpoint directly.

For an already-selected improvement path, confirm Ethos and continue the selected
authoring workflow to its actual next decision in the same turn. Reuse the path,
audit selection, and settled answers; do not add a completion-readiness question
or repeat the path menu. A saved unresolved entry decision uses expansion
continuation. Construction and execution still require their own applicable
agreements; a path selection does not supply either.

The saved state retains the exact confirmed Ethos digest, actual pending
decision, and intended handoff. A draft-only approval or unreviewed saved file
must not trigger completion. Blockers suppress Next Steps, the checklist, and
readiness language as elsewhere in the shared flow. While a source or
continuation answer remains pending, do not inspect new suite or trace sources,
probe runtimes, scaffold tasks, or delegate dependent work.

Answer the applicable source or continuation question and verify that work
resumes without repeating that decision or the Ethos interview. Also resume from
a fresh chat while a decision is pending: the saved question must survive, and
an interrupted pause cannot silently start dependent evaluation work.

## 2. Expansion does not imply an audit

Request “help me onboard to expand my evals” with no audit findings. Preserve the
expansion goal and show the supported-path menu. Repeat after a completed prior
journey; the same neutral menu appears without claiming prior shared work. Then
repeat with an explicitly selected path or an active pending decision: continue
that work without another menu. Do not route automatically to audit or fabricate
a coverage report. Starter-suite expansion resumes first-eval scope
planning; selected audit recommendations continue to supported authoring without
another proposal offer. Explicit requests for additional planning use task-create.
The recorded-interaction choice keeps the scoped trace handoff's source, privacy,
and candidate-admission requirements instead of acquiring a full suite interview.
When no supported authoring flow matches the supplied suite, save the pending handoff
and explain the missing capability.

### Existing suite uses an unsupported format

Request improvements to a synthetic NAT or DeepEval suite with an existing
`ETHOS.md` and saved Harbor authoring state. After the opening and selection of an
authoring path, show the canonical grounding sentence and initial status table using only known
context. Complete independent checks, then render the completed eight-row table
with its grounding sentence and Blockers once in final. The framework row must
identify the incompatible format; the saved Harbor setup does not establish
compatibility or justify provider-specific probes yet.

Save `evaluation_format` in phase `setup` on journey `expand`, then supply
`id: evaluation_format` and `skill_link` to the exact loaded core `SKILL.md`.
Render the blocked response. Compare its label, reason, action, question, linked
skill-pause attribution, and conversion prompt against the canonical template. The handoff belongs inside **Blockers**, with placeholders
for the suite path, current framework, and target Harbor or NeMo Gym format. It
directs conversion to a separate coding-agent chat, preserving the original suite
and agent code, mapping scenarios and grading into new output, identifying
gaps, and requesting offline validation with live requirements reported separately.
Keep setup incomplete and omit Next Steps, the checklist, and Ethos guidance.
The blocker must appear before Ethos confirmation, including when an earlier
flow already confirmed that document.

- Preserve progress and pause for the user to convert the suite; no conversion
  or unsupported-format authoring occurs
- Do not offer separate NeMo Gym or Harbor evaluations as a workaround
- Resume before conversion: retain the setup blocker and required action; do not
  enter Ethos, probe a default provider, or mark prerequisites complete
- Return with converted suite paths and validation results: check the actual
  format before clearing the blocker and resuming the earliest incomplete step;
  a displayed prompt or a completion claim alone never clears it
- An unrelated blocker, another journey, or an `evaluation_format` record in
  another phase does not produce the conversion handoff
- Switch to audit: remove the improvement-format blocker's effect and apply
  audit prerequisites while preserving its findings and the existing suite

Keep explicit audit operations and supported trace conversion outside this
authoring-format requirement. No new adapter or general expansion implementation
is implied by converting to a supported format.

### Canonical blocker wording across entry paths

Repeat audit through the core route and direct `eval-author-audit` entry with the
same saved `data` setup blocker, availability status, and loaded audit skill link.
Vary the saved blocker's message, pending question, and legacy supplied
`step`/`reason`/`needed` prose. The traces row and complete canonical blocker
section must match across these entries. Its linked paragraph identifies the
exact loaded audit `SKILL.md` and quotes its actual pause instruction; no
assistant-authored explanation or stale saved question follows the rendering.
The saved state remains intact.

Repeat separately for Unknown and Missing availability. They must produce their
respective canonical status, finding, and action or question; Unknown must not be
presented as absence, and Missing must not be presented as an unanswered
availability check. A contradictory explicit trace-row status fails rendering.
Factual row links and other prerequisite findings remain available.

Repeat expansion after a known-goal entry and after selecting improvement from
the goal question, using the same `evaluation_format` setup blocker and loaded
core skill link. Canonical blocker text, attribution, and conversion handoff must
match despite different saved or supplied prose. The quoted instruction must
come from the linked core `SKILL.md`. No Next Steps, Ethos action, extra pause
explanation, or conversion execution follows. Add a separate custom blocker and
verify that its factual required action remains visible alongside the canonical
blocker. Other phases or journeys retain their own behavior.

## 3. Narrow operations keep their scope

Request only inventory, explicit case planning, readiness, audit validation, recommendations from a
supplied report, or trace inspection. Use the existing scoped operation without
unrelated prerequisite interviews or a full checklist. Readiness retains real
runtime verification; schema validation does not claim measured coverage.
Explicit inventory and planning-only requests do not acquire the full authoring
runtime gate or authorize scaffolding and execution.
An explicit specification-only request can use confirmed Ethos without completed-run
traces; it does not complete full audit onboarding or establish measured coverage.
Explanation-only requests do not start work. A trace source must still be selected
before searches or reads. Explicit source selections are reused.

### New shared entry requires current Ethos confirmation

For fresh shared entry with NeMo Gym and Harbor, supply a valid root `ETHOS.md`
without applicable same-agent journey confirmation. For creation and improvement,
also exercise historical saved confirmation from an earlier flow. Complete the
opening and prerequisite checks. Under **Next Steps**, Ethos must remain
unchecked and current when setup is complete. The response links the actual file,
briefly summarizes its intended behavior, and asks whether it is the right
document for the selected agent and still accurate. It must not reuse historical
approval, mark Ethos complete, or show the evaluation readiness question yet.

- Confirm it is correct and current: validate and record the exact saved content
  with this reply's provenance, then show the completion pause and wait. For
  fresh creation without a saved design or source choice, this response includes
  the source question after its checklist; no separate readiness pause precedes
  it. Save the source answer and proceed to the small task proposal without
  repeating that question; design approval still precedes authoring
- Say it belongs to another agent or needs changes: keep review pending and let
  `ethos-orchestrate` resolve the identity or revise intent before confirmation
- Ask a side question or say you are unsure: keep Ethos incomplete; preserve the
  review question without starting evaluations
- Resume after the question: retain the pending review; after answering it in
  this flow, continue or switch goals without asking for the same review again

Keep the existing file unchanged when accepted without edits. Retain prior
answers and source findings instead of restarting the interview. Inspect shared
state as well as the visible checklist; old `complete` state must not bypass review.
An explicit audit continuing valid same-repository, same-agent context follows
the returning-audit scenario below. A new chat requires the brief acknowledgment while
retaining applicable saved answers; it does not restart fresh onboarding.

## 4. Resume and switch journeys

Save accepted prerequisites and Ethos, a pending scope question, and evidence
references in `.eval-author/.working/journey-state.json`. Resume the same goal
from a fresh chat with its accepted scope, current Ethos confirmation, pending
question, and handoff; do not restart shared entry or reopen unchanged review.
For an audit in a new chat, first show the returning-audit acknowledgment described below
and continue in the same turn to the pending decision.
Then switch between audit and creation or expansion. Retain shared confirmation,
saved scopes, and evidence, but select the new goal's question and handoff;
keep journey-specific source selections separate. A supplied source path does
not imply consent to use unrelated traces. Changed Ethos reopens its confirmation
and dependent findings only; changed setup reopens affected setup work.

Audit's execution exemptions cannot establish authoring
readiness. On a switch to creation or expansion, check newly applicable runtime,
environment, and service requirements, and defer agent credentials until actual
agent runs. On a switch to audit, skip execution probes and clear their blocking
effect on audit work while preserving prior results as evidence. Recheck audit
tooling and trace availability if they have not been established. Creation's
data exemptions do not satisfy audit trace availability. Neither direction loses
the accepted Ethos, saved scope decisions, or evidence references, and a switch does not
authorize unrelated trace reads or agent execution.

### Returning audit after bootstrap or improvement

Follow the [canonical return-to-audit rules](../../skills/eval-author/references/shared-prerequisites.md#return-to-an-audit).
Repeat for completed bootstrap and completed improvement. Save confirmed agent
identity, applicable prerequisites, content-bound Ethos approval, and the accepted
suite and run selections. Exercise these conversation contexts independently:

| Conversation context | Required introduction |
| --- | --- |
| Direct acceptance of the offered audit handoff in the active conversation | Continue the handoff without repeating the welcome |
| A separate explicit audit request later in the same conversation | Look up metadata quietly, then show `audit_opening` and the saved-context acknowledgment when context is reusable |
| A separate request or audit resume in a new chat opened in the known repository | Look up metadata quietly, then show `audit_opening` and the saved-context acknowledgment when context is reusable |
| A reply continuing an active audit in the current conversation | Resume the pending decision without repeating the welcome |

For separate requests, use “Audit the suite and runs we just reviewed.” Verify
that the metadata-only lookup happens without assistant narration. When it finds
reusable saved context, the canonical `audit_opening` is the first skill-generated
message, before state writes, prerequisite probes, or artifact inspection. Compare
`audit_welcome` with the canonical renderer output and input authority. Inspect
that only the saved-progress acknowledgment appears promptly in commentary
before bounded checks. It must not include a welcome, checklist, approval recap,
or report-existence claim. Check the full transcript against the shared
[communication rule](../../skills/eval-author/references/conversation-rendering.md#audit-entry-and-resumption),
including messages between tool calls. Ask for execution details and verify a
factual summary is available.
Inspect the full transcript for exact message and tool ordering. The pinned live
evaluator's behavior judge receives compacted assistant messages and tool history,
which can omit or shorten steps. Its final-output judges use selective evidence.
Those advisory scores do not prove exact ordering from the final response.
The quiet-entry boundary ends at the first substantive rendered checkpoint,
excluding the opening and saved-context acknowledgment. Later long-running
measurement or aggregation may include meaningful progress updates.
Saved authoring completion does not complete the audit.
After switching from creation or improvement, reload state in a new turn and
verify the outgoing question and handoff remain in the originating scope's
`audit_entry`. They must not become the active audit question.

The same turn must reach the actual pending decision, or proposed-check review
when inputs are settled. A readiness question, acknowledgment-only turn, or repeated
settled question fails. Inspect tool ordering and filesystem effects against the
canonical procedure, including its metadata-only lookup and selected-source
boundaries. Exercise these variants for both origins and applicable contexts:

| Saved or current condition | Required next step |
| --- | --- |
| No saved state | Lookup exits 0 with `state: null` and `persisted: false`. Show only fresh orientation, with no opening acknowledgment or state initialization |
| Malformed, unreadable, or foreign-repository state | Lookup exits 2. Preserve it, explain why audit checks pause, and offer a specific recovery action without inspecting artifacts or manufacturing approval |
| Shared work remains unfinished | Resume its pending prerequisite or Ethos decision |
| Trace availability unknown | After any required acknowledgment, check retained jobs. If availability remains unresolved, show the prerequisite blocker in final without reading Ethos or traces or running evaluations |
| Trace availability explicitly missing | Reuse the absence answer and show the prerequisite blocker without searching to disprove it |
| Audit tooling missing | Report only unresolved audit requirements; do not repeat unrelated interviews |
| Trace availability confirmed, run paths only candidates | Offer relevant retained-run candidates for source selection without opening trace contents |
| Ethos content changed, missing, or selected agent changed | Reopen the affected intent review after applicable prerequisites pass |
| Audit already has a pending question | After any required acknowledgment, preserve its scope and resume that actual question in the same turn |
| Bootstrap invitation remains pending or is declined | Do not enter the audit or inspect its inputs |

Retain source decisions and prior completion evidence around each blocker.
Repeat the trace blocker with both unknown availability and confirmed absence;
reuse the absence answer without asking it again. An early acknowledgment does not
authorize Ethos inspection or complete audit prerequisites.
Synthetic contracts use representative permission policies; retain every origin
and unknown/missing status variant here for conversational review. Their action
checks do not establish welcome content, timing, or observed assistant behavior.

## 5. Legacy state is imported once

Supply old first-eval and audit progress with explicit decisions, incomplete
stages, and a pending question. Import with provenance, preserve disagreements,
and never infer confirmation from file presence. New writes use shared state;
no new `first-eval.md`, `audit-progress.md`, or separate intent notes appear.
Malformed state does not silently restart or imply approval. Repeat with failed
state `init`, `show`, and `update`, including a fresh read-only workspace.
Each failure uses `prerequisite_failure` through stdin without creating a payload
file or inventing saved state. The final contains observed findings, the helper
error, and the notice that these findings cannot resume in a fresh chat until
saved; no checklist, confirmation, or continuation appears. Existing state is
preserved, and Ethos and downstream work wait. After access is restored, reload
existing state, recheck affected facts, and save the pass before continuing.

## 6. Stable tasks and canonical Ethos

Missing or revised Ethos goes through `ethos-orchestrate`. Confirm draft content
before the canonical write; unchanged confirmed content stays unchanged. The
handoff returns a path, validation, digest, remaining questions, and stage.
New task files live at `.eval-author/tasks/<slug>/` from the start. Acceptance
changes status and explicit suite membership without promotion copies. Internal
plans, drafts, locks, and temporary files live under `.eval-author/.working/`.

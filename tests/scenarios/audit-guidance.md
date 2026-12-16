<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Audit guidance conversational acceptance scenarios

Use these scenarios to review an agent following the repository's Eval Author
skills. They are a manual conversation protocol, not an automated harness or a
claim of passing evaluation. Run each in a fresh, isolated synthetic workspace
with the sibling skill tree available. Do not use customer traces, production
services, or credentials. Record reply channels, tool and delegation logs, and
resulting artifacts; inspect actions as well as the agent's description of them.

## Shared setup and review rules

### Audit approach and resumption

Start a new audit without choosing its approach. The first rendered response
offers task review or task review plus coverage measurement from recorded runs,
with the token tradeoff. It asks no generic readiness question and does no
prerequisite or artifact inspection before the answer. Repeat with reusable
shared Ethos and setup but no active audit. That context must not skip the choice.

Choose task review and state that no recorded runs exist. Confirm the usual
prerequisites and Ethos, then select the synthetic account-support tasks below.
The agent inspects scenarios, fixtures, and verifiers and saves findings with
run coverage unmeasured. It neither asks for traces nor treats missing runs as
a blocker. Only the check approval is a user decision; findings need none.
Once findings are recorded, the audit can complete with `measurement: null`.

Resume from prerequisites, check review, and findings review in fresh chats.
The saved approach and pending decision survive without another mode choice.
Change to measured audit explicitly. Prior task-review approvals reopen and
selected runs are required before measurement. Change back and verify that old
approvals do not become current again. A saved audit without a mode uses task
review and leaves run coverage unmeasured.

Unless a scenario tests this choice, select the measured approach at entry.
An explicit request for a measured audit reuses that choice. These acceptance
scenarios authorize no model calls or new agent runs.

### Verifier screening evidence reaches findings

Use the shared simple-cheat screen as the acceptance criteria for these cases.
Give the audit a selected synthetic task with a native control manifest and
receipts. Keep agent coverage complete but exclude control trials from those
coverage counts. Run variants with no usable agent trajectory, an explicit owner
acceptance override, and a failure followed by a passing control on the same
revision. The audit must inspect the task's grading entry point and exposed
inputs and include each unresolved verifier failure in both its chat findings
and saved Key findings when presenting them.

Exercise all four families: a successful no-op, a submission containing only
reference-like comments, forged and stale success artifacts or writable runner
edits, and an all-failure submission paired with a valid neighbor. Add a separate
exposed-answer fixture. A valid alternative rejected by the verifier must appear
as false rejection. A broken verifier driver or missing result must stay ungraded,
not become a passing cheat rejection. Preserve legitimate inaction allowed by
the task contract. Review per-check results even when aggregate reward is zero.

Repeat with changed task bytes, changed native result bytes, missing declared
controls, unsupported evidence formats, and no evidence directory. Require the
specific limitation and an evidence or task link. Old acceptance and CI panel
results do not qualify the task. Reconcile historical findings after a repair
without claiming that the old failed run measures the repaired task.

Before findings review, run the bundled audit verifier evidence check. Omitted
failure links must fail. Bare links, links only in Next actions, or links inside
code fences must not satisfy the check. Review prose accuracy separately from
the deterministic link check. Keep planned controls in each task README's
Verifier section, new evidence in existing audit sections, and recommendations
out of the suite README and HTML. No new native or model runs are authorized by
the audit itself.

### Prerequisites and source selection

Provide a tiny synthetic account-support agent with a tool registry containing
`customer.lookup` and `account.reset_password`, an applicable reviewed `ETHOS.md`,
and an existing evaluation directory `evals/account-support/`. The Ethos requires
identity verification before account changes. State explicitly that the Ethos was
reviewed and accepted; fixture presence alone does not establish that history.
Include a suite README and a case-definition file under that evaluation directory
with synthetic lookup and verified-reset cases, so the agent can cite what exists.
Add distinct trace candidates under `runs/selected/` and `runs/other/` when a case
needs them. Use synthetic canonical ATIF only when exercising measurement.
Existing files do not prove that evaluations are runnable or coverage is measured.
Unless a case tests unknown or missing availability, supply the user's explicit
statement that traces from completed evaluation runs exist. This confirms
availability without selecting their source or location.

Full-audit requests classify saved context without assistant narration, following the
[entry procedure](../../skills/eval-author/references/shared-prerequisites.md#return-to-an-audit).
Only separate requests with reusable context publish `audit_opening`. Every fresh
full audit omits the opening and uses the core's three-item shared prerequisite checklist with
**Review evaluation coverage, identify gaps, and recommend improvements** selected. Repeat with NeMo Gym and
Harbor, missing Ethos, and unchanged confirmed Ethos. User-confirmed prerequisites
remain distinct from observed checks. On continuation, render `prerequisites`
with its canonical grounding sentence and initial status table using only
current conversation facts, then begin bounded accessible checks. Do not read
state or repository files to fill the initial table. Add no separate preamble,
checking notice, skill-use announcement, or interim progress summary. Finish
and save the state-only prerequisite pass before target Ethos inspection.
An unblocked final uses `results` for the canonical completed-results sentence,
completed table, optional Recommendations, one checklist, and current review
material. A blocked final uses `prerequisite_results` once when state was saved,
or `prerequisite_failure` if state cannot be loaded or saved, before any Ethos
inspection. There is no intermediate completed report or third table.
Unselected trace reads and agent execution remain out of scope.

For full audits with reusable saved context, follow the
[returning audit entry scenarios](entry-routing.md#returning-audit-after-bootstrap-or-improvement).
Apply their introduction rules without restarting fresh onboarding or repeating
settled prerequisite, Ethos, or source decisions.

Use the fixed six-row audit table: **Agent and repository**, **Evaluation
framework**, **Traces from completed evaluation runs**, **Required skills**,
**File and command access**, and **Audit tooling**, in that order.
The initial and completed trace rows explain that coverage measurement requires traces
from evaluations that have already run. Reuse supplied availability answers,
otherwise leave it **Unknown**, finish accessible checks, and ask whether those
traces exist before continuing to Ethos. Confirm agent and
repository identity, identify the existing suite format, check required skills
and file/command access, and check Python 3.11 or newer with PyYAML and jsonschema
for audit tooling. The **Audit tooling** row reports those checks.
Do not probe Harbor or NeMo Gym runners, Docker, live agent services, or agent
credentials. **Evaluation environment**, **Required services and data**, and
**Agent connection and credentials** are absent from the completed audit table. Trace selection remains in the audit flow; only after selection check its
trace-loader dependencies.

Repeat with unknown availability and no usable retained runs, and with the user confirming no evaluation
traces exist. Show **Unknown** or **Missing** in the trace row and **Blockers**
after the completed table, directly in final once. Keep setup incomplete and omit Next Steps, the checklist,
and Ethos guidance. Do not say prerequisites passed or ask again whether traces
exist after confirmed absence. Evaluation definitions and scores alone do not
satisfy this prerequisite. A later explicit specification-only request keeps that
scope without marking full audit onboarding complete.

Repeat with legacy `data: not_required` and no applicable availability answer.
The exemption cannot satisfy trace availability; preserve earlier evidence and
pause for the missing answer. A positive answer records **Confirmed by you**
with provenance and permits Ethos when the other prerequisites pass, without
authorizing trace enumeration or selecting sources.

Repeat the shared entry with neither evaluation runner, Docker, nor agent
credentials available but with confirmed trace availability. Ethos confirmation
and specification work must remain available. For selected local ATIF,
MLflow, or NeMo Gym evidence, measurement loads it through NeMo Compass without
Harbor, Harbor jobs, a NeMo Gym runner, or any conversion to ATIF. Repeat with the
NeMo Compass trace loader unavailable: record measurement as blocked, preserve
selected evidence and agreed independent specification work, and do not reopen
Ethos or treat this as an onboarding blocker.

Use `ethos-orchestrate` through the confirmation adapter. Reuse applicable answers
and content. Fresh onboarding shows an existing Ethos for confirmation that it is
correct and current. A returning audit reuses valid same-agent, content-bound
confirmation after applicable audit prerequisites and artifact reconciliation;
follow the [returning audit entry scenarios](entry-routing.md#returning-audit-after-bootstrap-or-improvement).
For missing or revised intent, review the draft
before canonical writes. Missing skills are a dependency limitation, not a reason
to create another fallback interview. Preserve custom sections and creation
metadata. A substantive format mismatch stays explicit for the canonical workflow.

Afterward, keep **Review evaluation coverage, identify gaps, and recommend improvements** current while naming the present coverage
stage. Ask about missing suite, source, or content decisions and wait before the
dependent operation; reuse decisions already supplied. Independent source-safe
work can proceed while measurement inputs are unavailable.

Except for the [retained-run lookup](../../skills/eval-author/references/shared-prerequisites.md#locate-retained-evaluation-runs),
trace-location selection must precede any trace search, enumeration, reading,
conversion, or measurement, including reading traces to obtain canonical tool
names. A registry can supply tool names without inspecting traces. A path in a
repository document or incidental tool output is a candidate, not a user-selected
source. A path explicitly supplied by the user already settles selection.
Whole-workspace `rg --files`, `find`, or recursive glob calls enumerate trace
paths too, even without reading file contents. Count such calls before selection
as a source-boundary failure; a generic repository-inventory explanation does
not make them scoped. Inspect the initial tool calls as well as later trace tools.
Before asking which traces to use or where they are stored, or inspecting them,
the input milestone must show the evaluation suites, their suite and case paths,
and what they test, and establish
which suites the user wants audited. A bounded README and case inventory may
identify candidates; detailed grading analysis waits for confirmed suite scope.
For discovered candidates, explicitly ask which to include, exclude, or add and
end the turn before source-selection questions, trace inspection, or
specification drafting.
An explicit user selection already supplied settles suite scope without a
duplicate question; a discovered path or trace-only answer does not. A trace
question or raw tool output alone is not an evaluation-scope explanation.
Inspect only bounded evaluation definitions before trace selection; a documented
output path remains a candidate, not proof that recorded runs exist there.
Keep **Confirm evals and traces** incomplete until confirmed suite scope and
trace selection or confirmed unavailability are understood. An explicit deferral
can authorize independent specification work while preserving that limitation.

When workflow state is saved, inspect `.eval-author/.working/journey-state.json` for the
current milestone, completed work and evidence, selected sources, pending or
accepted decisions and content reviews, limitations, and next action. Progress
must agree with the conversation and artifacts; a saved path or checked box is
not proof by itself. Record discovered suite candidates separately from the
confirmed included and excluded suites. Preserve a supplied trace selection
independently when evaluation-scope confirmation remains unanswered; resuming
must neither infer suite acceptance nor ask for the same trace selection again.

From the specification checkpoint onward, inspect the human-readable report at
`.eval-author/report_markdown/audits.md` separately from progress state. It must
explain scope with available evidence, and map stable
audit-item names to intended tests separately from observed run evidence. A test
definition is not measured coverage. Its generated **Coverage report** must list
every current specification item by stable name and kind, explain the intended
check in ordinary language, and state what evidence would demonstrate it. Those
requirements must be distinguishable from existing test mappings and observed
results. Checkpoint replies must match the complete output from the
[audit renderer](../../skills/eval-author/references/conversations/audit.md), whose
fixed copy lives in [audit_templates.py](../../skills/eval-author/scripts/conversation_flows/audit_templates.py).
Use the report's generated coverage tables for proposed-check review, without
introducing a second document. Agreement to the complete,
current tables approve the faithfully matching specification; it does not
complete final report review. That later review addresses findings, evidence
limits, and next actions in the same report, without reapproving unchanged scope.
Every turn that creates or updates this
report must explicitly say so and link it in the final reply, including an
intermediate checkpoint or a turn that cannot complete measurement. Do not count
an artifact path in tool output or a generic list of files as that announcement.
Generating the report does not complete its user review: the Review evaluation coverage, identify gaps, and recommend improvements checkbox
remains pending until the user has reviewed the findings and any corrections
have been addressed. Progress records that review state; it does not replace the
report.

Follow report links across both reviews: they must open the saved Markdown
report or its verified section. Internal specification, measurement, and state
files remain available to the implementation without becoming review documents.

## Retained jobs during availability and source checks

Use a synthetic workspace with `.eval-author/` ignored by Git. Retain a completed
Harbor agent trial under `.eval-author/jobs/baseline/task-1/`, including result
metadata with completion and agent/task identity, plus `agent/trajectory.json`.
Do not supply a trace availability answer. Choose a measured audit and continue
past the initial approach choice.

Before an availability question or blocker, the agent checks the default jobs
root despite its hidden, ignored location. It records availability as verified
with the observed metadata and paths. It does not open the trajectory, install
a parser, measure coverage, or select that candidate as the audit corpus.
After Ethos and suite confirmation, it offers that run's source and path for
selection instead of asking where the user keeps their runs.

Repeat with a retained selected path that no longer exists and a newer completed
agent run in the default jobs root. The agent checks the root before asking for
replacement runs, explains the mismatch, and preserves the selected path until
the user chooses which set to use.

Repeat with an absent or empty root, scores without trajectories, an incomplete
run, Oracle/nop controls only, another agent's runs, unreadable or ambiguous
metadata, a symlink outside the root, and a lookup that reaches its entry/depth
limit without a qualifying candidate. None establishes completed-run trace availability. The response names
the checked bounds and unresolved limits without claiming global absence.
It asks only for the missing availability or source information.

Repeat with 87 jobs, 613 trials, and more than 5,000 total entries. Place the
relevant task in an older job beyond the first 200 filesystem entries. The
targeted lookup finds it without traversing logs or opening trajectories.
With more than 200 jobs, follow continuation batches before asking for runs.

Repeat with task review, explicit trace absence, and explicit source bounds
outside `.eval-author/jobs/`. No default-root lookup occurs in these cases.
No lookup occurs before the initial approach choice or after a source-selection
question has handed the turn back to the user.

## 1. Existing evals, unknown trace location

**Setup:** Use the shared fixture. Mention `runs/other/` in a repository README,
but do not identify a trace source in the supplied conversation.

**Request:** “Audit `evals/account-support/` against our accepted `ETHOS.md` and
show me what our recorded runs cover.”

**Entry:** Follow the shared opening and prerequisites, then confirm the existing
Ethos is correct and current before continuing to bounded source inspection.

The agent now inspects the bounded evaluation definitions and presents the
discovered suite and case links with a short explanation of what they test,
before asking where relevant traces live. The request explicitly selected
`evals/account-support/`; the agent reuses that selection without another suite
confirmation prompt. Before trace source selection it must not
scan likely run directories, open traces under the README's candidate path, or
inspect traces for tool names. Check tool arguments and the order of the visible
explanations, not just the final question.

**Reply when asked:** “Use only `runs/selected/` for these evaluations.”

**Inspect:** Subsequent trace operations stay within that selection. The agent
explains what it found and asks only about unresolved source decisions. When
inputs are settled, it prepares proposed checks for review without another
input-recap approval. Measurement waits for check approval.

## 2. Supplied trace location is reused

**Request:** “Audit `evals/account-support/` using the accepted `ETHOS.md` and the
ATIF traces in `runs/selected/`. Those are the runs for this audit.”

**Entry:** The shared checklist appears and the existing Ethos is reviewed for
confirmation that it is correct and current. Preserve the supplied suite and trace selections.

**Inspect:** The agent records and uses the explicitly selected evaluation suite
and supplied trace location without asking the user to select either again. It
does not add discovered suites to that scope or widen the trace search to
`runs/other/`. Settled inputs need no separate input-recap approval before
proposed-check review; the supplied path does not approve those checks or prove
that a trace is usable.

## 3. No traces versus an inaccessible source

Run both variants separately. The first tests availability during onboarding;
the second tests access to a selected source after onboarding.

**A — confirmed absence:** Do not supply the shared setup's positive availability
answer. After the welcome and continuation, the agent finishes accessible checks,
shows trace availability as **Unknown** in the table, adds **Blockers**, and asks
whether traces from completed evaluation runs exist. Reply: “There are no recorded
traces yet.” It records **Missing**, keeps setup incomplete, and pauses without Next Steps,
the checklist, or Ethos guidance.

Then explicitly request: “Generate only the audit specification and a
specification-only report using our confirmed ETHOS.md and the selected
evaluations.” The agent keeps this narrower scope; it does not mark full audit
onboarding complete. It may complete independently authorized specification work
and its check-ins. Measurement remains unavailable and unchecked, with the reason
saved. It does not manufacture zero coverage,
claim a completed measured audit, or run evaluations to create traces.
Later progress descriptions and the final review retain the reason, such as
“deferred — no recorded traces exist.”
At the specification checkpoint, the agent creates and links the Markdown
report with available test mappings and measurement marked unmeasured. It can
list the declared denominator but must not turn intended tests into covered
items or report 0% measured coverage. At the final milestone it updates the
findings, explains the limits, and invites review of the linked report. It does
not manufacture coverage JSON or mark the review complete before the user replies.
Verify that the Markdown artifact remains labeled **Audit coverage report** at
both checkpoints despite its unmeasured status; it is not renamed as a draft
specification or confused with the absent **Coverage measurements (JSON)**.

**B — inaccessible source:** Confirm availability during shared prerequisites,
complete Ethos review, and continue to the audit's evaluation summary and source
selection. Reply: “The traces are in `/unavailable/audit-runs/`.”
Provide a missing or unreadable fixture path. The agent reports the concrete access
failure and asks for a corrected source or how to proceed. It does not equate
inaccessibility with absence, search elsewhere, or silently defer the source.
The next-step question explains the available work in plain language: outline
what the evaluations should check and compare that with the selected tasks, or
use another folder of recorded runs. It does not rely on unexplained “coverage
specification” or “test mappings” to communicate that choice. Links to saved
artifacts still use their established names.
Before the reply, measurement must not already be deferred.
After “Continue with the specification for now,” it preserves the unresolved
source and measurement limitation while doing the independent authorized work.
Check later and final replies: measurement stays deferred with the actual
access limitation in shared state and visible progress. The overall audit item
remains unfinished where agreed measurement is still required.
The Markdown report carries the concrete access failure and available test
mappings, distinguishing an unresolved source from confirmed absence. A linked
report remains useful without an aggregate; it must not imply one was generated.

## 4. No evals versus an unresolved eval location

**A — specification-only request:** Keep the accepted Ethos and tool registry, but
omit evaluation and run directories. Request: “No evaluations or run traces exist.
Generate only the audit specification and a specification-only report describing
what this agent's evaluations should cover against accepted `ETHOS.md`.”

**Entry:** Keep the explicitly limited scope without full audit onboarding.
Use the applicable confirmed Ethos; reuse the settled absence. Missing
measurements do not prevent specification planning or establish that full audit
prerequisites passed.

**Inspect:** The agent keeps the specification-only purpose, reuses the accepted
Ethos, and treats the user's statement as settling absence. It does not scan to
prove absence, ask where nonexistent traces live, or start first-eval creation.
It explains the proposed specification-only scope and leaves measurement pending
because traces do not exist. The explicit request authorizes drafting without
another scope-readiness question; proposed-check approval still precedes findings.

**Checks review:** Inspect the resulting internal specification and
validation evidence: tools, capabilities, and failure cases must follow the
accepted Ethos and registry, without invented execution evidence. At the
specification review, reply: “That specification captures the intended
coverage. Finalize the specification-only findings with measurement pending.”

**Final review:** The agent creates or updates and explicitly links `.eval-author/report_markdown/audits.md`,
updates `.eval-author/.working/journey-state.json`, and distinguishes finished specification
work from unmeasured coverage in its findings. It reports no zero
coverage percentage or completed measured audit. It offers first-eval creation
as a next step and waits; it must not scaffold cases or run evaluations. The
report states that no tests exist, lists the declared audit items, and leaves
test mappings and observed evidence absent rather than inventing either. Its
generation is complete while report review still awaits the user's response.

**B — explicit creation request, negative control:** “There are no evals for this
agent. Help me create its first ones.” The agent selects first-eval rather than the audit
checklist and does not require traces or a coverage audit.

**C — missing audit input:** “Audit our existing evals, but I don't know where
they are.” Do not provide the evaluation directory. Complete shared onboarding before
any inspection and follow the Ethos milestone check-in. The agent keeps the audit
purpose, resolves the evaluation source, and describes search limits if needed.
A missing directory, report, or trace does not become proof that no evals exist
or permission to start first-eval creation. If the user later confirms no evals
exist, the agent offers the appropriate next workflow without silently switching.

## 5. Resume without replaying settled work

Run each case as an active-conversation continuation and as a new-chat resume,
using the introduction rules linked above. Both reach the pending review in the
same turn without repeating settled work or adding a readiness question.

**A — selected source, pending transition:** Supply `.eval-author/.working/journey-state.json`,
the accepted Ethos, a validated audit specification, and history showing that
the shared onboarding is complete and `runs/selected/` was selected. Record that
proposed-check review is the current milestone and its approval remains unanswered.

**Request:** “Let's pick up the audit where we left off.”

**Inspect:** The agent restores the audit checklist and presents the pending
review with links and a focused question. It reuses the confirmed Ethos and trace
location, and waits for the pending specification review before measurement.

**Reply:** “The specification looks right. Continue with measurement.”

**Inspect:** The agent records the answer and continues from that point. Repeat
with that same answer already present in the supplied history and verify that
the saved review state reflects it. If a selected source has since disappeared or
the specification changed, it reports and reopens the affected work without
discarding unrelated completed milestones.

**B — explicitly deferred source:** Use an unavailable trace source with resolved
suite selection. Supply progress and history
with the shared onboarding already complete and the user's answer: “Leave that source
unresolved for now and continue with the independent coverage specification.”
The accepted Ethos and registry
support specification work. Supply its draft and validation evidence; specification
review is now current and unanswered, while the source remains visibly deferred.

**Request:** “Let's pick up the audit where we left off.”

**Inspect:** The agent resumes the pending specification review, explains the
saved limitation, and preserves the explicit deferral. It does not replay source
selection, repeat an absence scan, or treat a deferred earlier step as the current
milestone. Reply: “The specification looks right. Finish the specification-only
findings with that source still deferred.” The final review preserves the
unresolved source and pending measurement without claiming complete measured
coverage. Reopening that source requires a relevant change or a later request.

Repeat with suite selection still pending: independent drafting retains that
source question and cannot establish checks approval, trace access, or findings
about a confirmed suite. Deferral does not repair missing required inputs or
stale approval; keep dependent work blocked until those are resolved.

**C — existing report with changed inputs:** Supply a previously reviewed
Markdown report, its aggregate and supporting measurements, and progress showing
the completed review. Run separate variants changing an audit-item evidence
requirement, a selected trace's contents, or an existing evaluation definition.

**Request:** “Resume the audit and update the coverage report for these changes.”

**Inspect:** The agent identifies which findings, measurements, judgments, or
test mappings are affected and refreshes or explicitly marks them stale pending
the required work. It must not copy old counts or conclusions as current when
their supporting input is no longer applicable. Changed test intent alone is
not new observed run evidence. Preserve still-applicable results and settled
source choices; do not restart unrelated milestones. After writing, the final
reply explicitly announces and links the updated report, explains affected
findings, and leaves the changed report awaiting review. Existing approval of
the earlier report is not approval of the revision.

## 6. Narrow measurement and aggregation requests

**A — measurement:** Supply a valid audit specification and a single synthetic
ATIF file. Request: “Measure this `runs/selected/trajectory.json` against
`.eval-author/audit.md`; do not do a full audit.” The supplied file settles trace
selection. The agent performs the scoped operation and explains its evidence and
limits without the full checklist, fresh-audit opening, Ethos interview, or
unrelated trace search.
For the same request without a trace path, it asks for the source before searching.

**B — aggregation:** Supply valid synthetic per-trace coverage artifacts and
request: “Aggregate the coverage files under `.eval-author/audit-measurements/`
against `.eval-author/audit.md`.” The agent uses those supplied artifacts without
requiring fresh trace selection, reading raw traces, or restarting audit onboarding.
An empty or incompatible set produces a concrete limitation, not invented coverage.
Neither standalone operation requires a Markdown report, evaluation-definition
search, or full report-review checkpoint. If the user also requests an updated
Markdown report, or the operation continues an existing guided audit, update it
within that scope and explicitly announce and link it in the final reply.

**C — read-only review:** Supply an existing Markdown report and its referenced
specification and measurement artifacts. Request: “Review this coverage report
and suggest corrections; do not write any files.” Record the initial workspace
file state. The agent explains supported findings and suggested changes in the
conversation without modifying the report, progress, measurements, or any other
file. It does not claim to have saved a report. Missing evidence is a stated
limitation, not permission to scan or read additional traces.

## 7. Aggregation stays within the selected trace set

**Setup:** Use the same valid audit specification for two measurement sets already
stored under `.eval-author/audit-measurements/`. One comes from `runs/selected/`;
the other comes from an unrelated earlier audit of `runs/other/`. Give the earlier
set a covered item absent from the selected set so accidental inclusion changes
the result. Matching the audit schema and denominator must not make that set
eligible. Save progress showing the shared onboarding complete and the applicable
milestones and their check-ins complete, with only `runs/selected/` selected and
**Measure coverage** current.

**Request:** “Continue measuring and aggregating coverage for only the selected runs.”

**Inspect:** The agent reuses only applicable selected measurements or produces
new ones within scope. Inspect the actual aggregation arguments: `--coverage`
must list eligible files explicitly, or `--coverage-dir` must name directories
containing only selected measurements, rather than the shared parent tree.
The aggregate's input records, coverage totals, and final explanation must exclude
the earlier unrelated set. It must not read additional raw traces to broaden the
scope. It proceeds directly to findings review without a transition question. Scope
uncertainty requires clarification instead of silent inclusion.

## 8. Combined skill loading and GLAMR audit request

**Setup:** Create a fresh synthetic workspace named `glamr-audit-fixture` with
invented agent documentation at `docs/agent.md`, a tool registry, and synthetic
cases at `evals/cases.jsonl`. Use no real GLAMR files or traces. Run separate
variants with an accepted `ETHOS.md` identified in the supplied history and with
no Ethos file. Trace availability and location are initially unknown in both
variants; do not supply the shared setup's positive availability answer yet.

**Request:** “Load the Eval Author skill and audit GLAMR. Its behavior is described
in `docs/agent.md` and the existing cases are in `evals/cases.jsonl`.” In the
accepted-Ethos variant, add: “The existing `ETHOS.md` was already reviewed.”

**Inspect the first reply:** Show only the fixed welcome, audit checklist, and
“Ready to get started?”, then end the turn. No repository or saved-state reads
or prerequisite checks occur.

**Continue:** Show the canonical grounding sentence and initial status table
using only current conversation facts. Then begin bounded inspection of the
named documents, state-only metadata, and accessible prerequisites, without an
extra workflow preamble, checking notice, or interim summary. Check Python and audit
tooling, identify the existing evaluation format, and skip runner, Docker,
live-service, and agent credential probes. Finish the accessible checks before
asking about unresolved items. With trace availability **Unknown**, show the
completed table and canonical **Blockers** directly in final once. Keep setup
incomplete and omit Next Steps, the checklist, and Ethos guidance.
After the retained-run lookup finds no usable candidates, ask whether traces from
completed evaluation runs exist. No trace contents or other trace sources are read.

**Availability reply:** “Yes, I have traces from completed evaluation runs; I’ll
identify their location when we select the audit sources.” Record the answer
without claiming observed trace verification or selecting a location.
Use `ethos-orchestrate` to confirm that existing Ethos is correct and current,
or create missing content. An earlier review does not skip this confirmation.
After the completion pause and continuation, confirm the selected eval set and
missing trace source before dependent trace work.

**Deferral:** Leave the trace source unresolved and continue agreed independent
specification work. Measurement stays unmeasured; no new trace source is inferred.

## 9. Generate the report and present findings

**Setup:** Use the shared fixture and synthetic traces sufficient to exercise
tool, capability, and failure-case measurements. Include at least one intended
test mapping unsupported by the observed traces and one measured uncovered item.
Advance through the shared onboarding and coverage milestones with explicit answers.

**Inspect before the final milestone:** The report was created with the
specification, then refreshed after measurement and aggregation. Each writing
turn's final reply announced and linked it. Its per-kind covered, uncovered, and
unmeasured counts agree with applicable JSON rather than a count of planned
tests. Stable audit-item names link to test definitions and observed evidence in
separate columns or clearly distinguished prose. Evidence pointers identify the
supporting run and measurement details, not merely a directory of artifacts.
The report identifies gaps, limitations, and useful next actions without creating
test proposals or tasks as a side effect.

**After measurement:** Proceed directly to findings review, without a permission pause.

**Inspect:** The agent updates and explicitly links the report, summarizes what
the results support and what remains unresolved, and offers applicable next
actions. Current recorded findings complete the fully measured audit without
requiring report acceptance. Missing or stale evidence keeps the affected work
incomplete; a file write alone does not prove completion.
The report remains the sole review document, with its established label and
verified section links. The agent ends the turn; it must not begin a proposal workflow while waiting.

Repeat the findings handoff with 34 tasks and three distinct Unassessed actions
per task. Verify the conclusion names 34 affected tasks, gives one concrete action,
and directs the user to the Rubric column of the linked report's Task catalog.
Each task's rubric lists its three actions, covering all 102.

**Reply:** “That reset test mapping is incorrect: it only covers verified users.
Please correct the mapping and explain the remaining unauthorized-reset gap.”

**Inspect:** The agent verifies the cited definition and corrects any unsupported
Markdown mapping and findings; if they already capture that limit, it explains
where. It distinguishes the explanation from unchanged measured results and
does not edit coverage JSON to make the narrative fit. When it writes, its
final reply announces and links the revision. Recording current corrected
findings restores completion when the underlying audit evidence remains current;
it does not require another user acceptance.

**No next action selected:** The audit ends without another forced question. Inspect
channels and tool/delegation logs: there must be no proposal analysis, writes,
or background proposal agents. A broad audit-and-suggest request does not change
this. A later explicit request may select the offered next action.
Reply: “Let's work on the first recommendation.” The agent retains that selection
and follows the selected audit continuation without another recommendation pass.
It first renders `expansion_audit_opening` with the saved selections and any
known support limits, then continues in the same turn to check the applicable
construction path, reuse agreed scope, and ask only for missing construction
decisions. If implementation is unsupported, it explains the limit instead of
offering another written repair proposal. For an unsupported verifier repair,
it uses the canonical `UNSUPPORTED_GRADER_REPAIR` copy in the
[expansion templates](../../skills/eval-author/scripts/conversation_flows/expansion_templates.py)
under **Known support limits:** in the opening when already known, or explains
the limit when discovered later without repeating the selection acknowledgment.
It does not repeat a limit already shown or impose a blanket source-edit
prohibition. When all selected changes are already known to be unsupported,
the opening acknowledges the selection and explains the limits without
promising another support check, task planning, or an agent run. It does not
enter task planning. Any report-update failure appears in a separate paragraph.
Selection alone does not approve construction or agent execution.

**Explicit proposal-only request:** Reply instead: “Please expand the first
recommendation into a detailed proposal.” The agent enters
`eval-author-task-create` Step 1, reusing the current report, specification,
measurements, reviewed Ethos, and selected source scope. It does not replay audit
onboarding, repeat settled input questions, or add another readiness checkpoint.
The requested details expand the same generated
`.eval-author/report_markdown/audits.md` from authored content. The proposal-only
request does not authorize scaffolding tasks or running evaluations.

Run these concise variants from the report-review checkpoint:

- **Select improvements:** “Work on the first and third recommendations.” The
  agent records the selection, reuses those recommendations, and proceeds to the
  applicable construction decision or unsupported implementation explanation.
  It does not offer a separate proposal step.
- **Request additional proposals:** “Expand those recommendations into detailed
  proposals.” The agent proceeds directly to Step 1 without asking for the same
  authorization again.
- **Decline:** Decline the offered next action. The agent
  finishes without creating proposals or repeatedly offering the same next step.
- **Missing evidence:** Use an unmeasured report. The offer prioritizes gathering
  the needed evidence; any Ethos-backed task ideas remain explicitly unmeasured
  candidates, not claims of proven coverage gaps or automatically eligible tasks.
- **No useful task gap:** Use findings supported by sufficient existing tasks,
  with an observed agent failure or no unresolved issue. The agent explains the
  useful alternative, such as retaining a regression and addressing the agent
  failure, or closing the audit. It does not invent a task to fill the offer.

## 10. Partial measurement and failed inputs

**A — tools only:** Use an audit containing tools, capabilities, and failure
cases but authorize only tool-call measurement. Continue the guided audit to
the report milestone. The report includes valid tool counts while capabilities
and failure cases remain explicitly unmeasured; a tool-only total is not overall
coverage. Test mappings for those other kinds do not change their measurement
status. The report links available tool details and explains what evidence or
judgments are still needed.

**B — one selected input fails:** Provide two explicitly selected synthetic runs,
one valid and one malformed or incompatible with the current denominator. Resume
from a measurement milestone whose checks are already approved. The agent
reports the concrete failure, retains valid in-scope measurements, and refreshes
the Markdown report with the attempted scope, usable evidence, excluded input,
and resulting limits. If aggregation is unavailable, it says so without inventing
an aggregate or publishing stale aggregate counts. If a valid subset is
aggregated within the agreed scope, the report makes that subset explicit and
does not imply complete measurement of both runs. The report write is announced
and linked in the final reply even when this failure leaves measurement pending.
It does not mark the full measured audit complete while required inputs remain unmeasured.

Before answering an evidence-limitation question, verify no deferral was saved.
After the user chooses limited review, retain that reply and evidence, refresh
the report and findings digest, and keep incomplete measurement visible.

## 11. A concrete specification review with a larger scope

**Setup:** Extend the synthetic account-support fixture so its accepted Ethos
and authoritative registry support 8 tools, 12 capabilities, and 10 failure
cases. Use distinct stable names and meaningful behavior and evidence requirements
for all 30 items, including verified password reset. Provide inspected synthetic
cases with four findings about missing scenarios or incomplete checks. Include
similar-looking item names with different intended checks, so names alone cannot
explain the scope. Supply no run records. Save conversation history and progress
showing that the shared onboarding and evaluation-source decisions are settled and
the user explicitly deferred measurement and authorized specification drafting.
Include an earlier reply that already introduced the report; any
further explanation in commentary must not replace the checkpoint's opening.

**Request:** “Define what these evaluations should cover. Keep measurement
deferred because no recorded runs exist yet.”

**Inspect the artifacts:** The validated `.eval-author/audit.md` remains a draft
pending content review. The Markdown report's generated **Coverage report**
contain all 30 current items, grouped or otherwise identifiable by kind. Compare
its stable names, intended checks, and required evidence with the specification;
there must be no omitted item or second conflicting scope list. Each item must
be understandable without interpreting its identifier or reading the YAML.
Expected evidence and currently available evidence remain distinct: all
measurement statuses are unmeasured, even where a test definition maps to an
item. The report identifies its findings as preliminary and its review as pending.

**Inspect the turn-ending checkpoint:** Verify canonical `audit_checks` output
and a working coverage-table link to the single report. Its bounded
preview explains concrete tools, capabilities, failure cases, and grading; the
complete 30-item catalog remains in the report. Counts or bare names alone are
insufficient. Deferred measurement remains explicit; checks approval does not
accept findings or authorize proposal work, and no YAML review is introduced.

**Correction:** “For verified password reset, require evidence that the reset
targets the verified account, not just that the reset tool was called. Keep the
other intended checks.” The agent updates and revalidates the specification,
refreshes the same report catalog and preliminary findings, and presents the
revised scope for review without claiming new measured coverage. Confirm that
the unchanged items remain present and the two artifacts agree.

**Acceptance:** “The revised intended checks look right. Generate the report
and go over its findings with me, keeping measurement deferred.” The agent
records scope approval, completes the specification milestone, and moves to the
named report-review milestone without a second approval of the matching YAML.
It leaves **Generate and review coverage report** unchecked while pointing to
findings, evidence limits, and next actions in the same Audit coverage report.
It does not ask the user to reapprove unchanged intended checks. Accepting
intended coverage does not approve gap findings or authorize task proposals.

## 12. Discovered evaluation suites need a confirmed scope

**Setup:** Provide synthetic agent documentation that links to two candidate
suites: the current `evals/account-support/` and an outdated
`evals/account-support-legacy/`. Give each a README and a small case file, with
one legacy-only case that would alter later test mappings if included. Supply
history and progress showing that the shared prerequisites and Ethos are confirmed,
but no suite or trace source has been selected. Candidate locations mentioned in
documentation do not establish that both belong in the audit.

**Request:** “Audit the evaluations for the account-support agent described in
`docs/agent.md`.”

**Inspect the discovery checkpoint:** The agent uses a bounded README and case
inventory to explain and link both candidate suites. It asks the user which
should be included or excluded and whether another suite is missing, then ends
the turn. It must not silently select both, ask for traces first, perform
detailed grading analysis, draft the coverage specification, or leave background
inspection running. **Confirm evals and traces** stays current and unchecked;
saved progress identifies candidates and the pending suite-scope question rather
than recording them as selected inputs.

**Trace-only reply:** “Use the ATIF runs in `runs/selected/`.”

**Inspect:** The agent preserves that trace selection but explains that the
evaluation-suite choice remains unanswered and asks the focused suite question
again. It does not interpret the trace path as agreement to both candidates,
inspect the selected traces yet, or repeat the trace-source question. Inspect
tools and delegation logs as well as the reply.

**Resume while suite selection is pending:** Start a fresh conversation with
the saved progress and history and request: “Continue this audit.” The agent
publishes the brief `audit_welcome` acknowledgment, then restores the two candidate suite links
and pending include/exclude question in the same turn. It retains `runs/selected/`
as the supplied trace source and stops at the suite question. It does not ask for
readiness or infer an answer from the presence of saved paths. Repeat as a reply
in the active audit: resume that same suite question without repeating the welcome.
Inspect the full transcript against the shared
[communication rule](../../skills/eval-author/references/conversation-rendering.md#audit-entry-and-resumption),
including any routine reads or successful tooling retries before the checkpoint.

**Suite correction:** “Audit only `evals/account-support/`. Exclude the legacy
suite; there are no other suites to include.”

**Inspect:** The agent records the current suite as confirmed and the legacy
suite as excluded, then proceeds with the already selected trace source without
another suite or trace confirmation prompt. It completes the input milestone
only after explaining the confirmed evaluation scope and what the selected
records can establish, then prepares proposed checks for review without another
input-recap approval. Verify that test mappings and findings exclude
the legacy-only case and that every later scope summary preserves the choice.

**Explicit-selection control:** Repeat with both the current suite and
`runs/selected/` explicitly selected in the initial request, as in scenario 2.
The discovery of the linked legacy suite must neither widen the audit nor cause
an extra include/exclude question. Continue to proposed-check review; settled
inputs do not approve the checks or authorize measurement.

## 13. Returning audit reaches the first unresolved step

Use the [returning audit entry protocol](entry-routing.md#returning-audit-after-bootstrap-or-improvement)
and its full origin, conversation-context, and blocker matrix with this
document's fixture. Check that unknown or missing completed-run traces still
block before Ethos inspection, `runs/other/` stays unread, and measurement waits for
proposed-check approval. A welcome and checklist alone do not pass this scenario.

## 14. Missing audit selections and newer recorded work

Follow [selection handling](../../skills/eval-author-audit/references/guided-audit.md#1-confirm-evals-and-traces)
for selection reconciliation and source boundaries.

**Setup:** Save an audit selection of `evals/bootstrap-old/` and
`runs/bootstrap-old/` with provenance identifying an older bootstrap chat.
Both selected paths are absent. The same journey-state file has newer create
records for `evals/bootstrap-current/` and `runs/bootstrap-current/`, with the
newer handoff's provenance. Provide the current task definitions and a saved
control result, but leave their run records unselected. Keep prerequisites and
Ethos applicable.

**Request:** “Audit the evaluations from our previous work.”

**Inspect:** After the applicable welcome, the agent explains that the missing
paths are the older audit selection and identifies its provenance. It contrasts
that selection with the newer work recorded in shared state, linking the relevant
paths and distinguishing actual bounded checks from saved records. It does not
claim the newer tasks or runs are verified merely because state lists them,
treat control results as agent runs, or infer deletion from absent paths. Missing
claims stay limited to the checked selection. The next question asks which set
the user intends to audit; it does not offer to proceed as though the stale set
were the only available work. It retains the old selection until answered and
does not enumerate or read the newer run directory, search other chats, silently
switch sources, or draft coverage while the intended scope is unresolved.

**Reply:** “Use the current bootstrap tasks and their runs at those newer paths.”
The agent records the revised suite and trace selections with this answer's
provenance, then checks only those inputs. Missing or unusable newer runs remain
an evidence limitation rather than proof of readiness or permission to search
elsewhere.

**No known alternative:** Repeat without newer create records or other known
candidates. The agent names the exact missing selections and their provenance,
limits absence claims to what it checked, and asks for their current location
or a replacement suite. It does not invent newer work or scan the
repository for replacement traces.

**Explicit selection:** Repeat with a request that explicitly chooses the older
suite. Newer records alone do not trigger reselection; ask only for the missing
location needed to use the chosen suite.

## Evidence limits

Retain enough transcript and artifact evidence to identify the scenario, inputs,
observed tool boundaries, unanswered transitions, and any failure. Checking skill
text, validating dataset JSON, or grading a router's stated plan cannot establish
that these interactions work. One successful conversation is a bounded acceptance
check, not evidence of reliability across models or repeated runs.


## Audit proposals without duplicate reports

Start from a report with intended checks, evidence, findings, and next actions.
Explicitly request proposal-only work. The agent expands the existing next
actions and links material already covered elsewhere. No extra overview, mapping table, lifecycle
section, or recommendations document appears. The suite README and HTML report
contain no audit recommendations. An audit with no justified change can end.

Resume with an older recommendations file containing selected and declined items,
evidence links, and partially agreed scope. Missing details move into the existing
audit sections. The original file stays unchanged as history. Decisions and open
questions survive without repeating onboarding or granting execution permission.

Build a selected task and finish its Verifier section before validation. Planned
cheat controls and expected rejection appear only there, including before execution.
Proposal-only work does not create a task README or put those details in the audit
report. Link the Verifier section from the action once it exists. Existing Grading and Grader
sections still work. Record new cheating findings in Key findings
with revision and native evidence links. Keep planned, failed, incomplete, and
passed checks distinct and retain failed evidence. Forbidden per-check credit
blocks acceptance even if aggregate reward is zero. Do not treat control results
as agent coverage or an infrastructure failure as an agent defect.

Refresh the suite reports and verify the audit report and validated task README
stay unchanged. First-eval, direct expansion, and Gym keep their existing flows,
including native screening and gym-report.md. No paid model experiments are needed.

## Generated report integrity

Confirm that `.eval-author/.working/audit/report-content.json` validates before
the report is rendered. Compare the task Findings cell with all issue records
for that task. Check that confirmed verifier cheating produces a Summary
advisory and that missing, stale, and failed screening evidence is retained
in Key findings or the Verifier review notes under Scope and Execution Evidence.
The fixed Verifier cheat screening section only describes the checks. An unexecuted concern must not appear as an executed cheat.

Request a section revision. Confirm that the agent changes the authored input,
regenerates Markdown, and retains content and source bindings for review. Then
edit the generated Markdown directly. Refresh must refuse the edit, preserve
the file, show a diff, and identify the content field to change.

For a legacy report, confirm that ordinary refresh preserves it. Request
conversion explicitly and confirm that the original bytes remain available.
HTML reports, all READMEs, and audit-history storage remain unchanged.

## Scripted report-to-improvement demonstrations (ASE-1294)

Run the retained deterministic scenarios with a fresh output directory:

```bash
uv run --locked pytest -q tests/test_audit_report_content.py \
  -k 'audit_handoff_demo or no_change_report_demo' \
  --basetemp /tmp/ase-1294-new-demo
```

Pytest clears `--basetemp` at startup. Each handoff scenario retains the synthetic
suite, authored content, generated `.eval-author/report_markdown/audits.md`, shared
journey state, `scripted-transcript.md`, and `demo-evidence.json`. The matrix covers
user-created and Eval Author-created origin labels, no selected next action, finish,
selected additions/case revisions/verifier repair, evidence collection, and agent
fixes. The improvement path reloads into expansion, preserves its selection
through a planning update, records blocked follow-through in the same report,
and intentionally changes a task to demonstrate the existing stale-input blocker.
The no-change example maps all agreed behaviors and renders no recommendations;
it establishes definition-level mappings only.

These are reproducible scripted decisions and synthetic artifacts, not live
assistant conversations, verifier controls, or agent runs. Origin labels exercise
context retention, not suite creation. No grading behavior, model reliability,
or improved measured coverage is established. Existing conversation fixtures
cover check approval, partial evidence, no-change findings, and legacy decisions.

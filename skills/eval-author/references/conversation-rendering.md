<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Conversation rendering

Use [conversation_renderer.py](../scripts/conversation_renderer.py) as the shared
presentation entry point for Eval Author conversations. Its pure `render(payload)`
function returns Markdown; the CLI prints the same Markdown. Identical inputs
produce byte-identical messages without clocks, randomness, repository reads,
or writes. This guarantee concerns rendered messages. It does not make workflow
execution, model decisions, tool results, or evaluations deterministic.

Use this entry point for complete checkpoint responses. Flow-specific helpers
render fragments; calling them directly can omit state gates and the overall
progress checklist. Do not use those fragments or a hand-written question as a
fallback when the entry point rejects the supplied state.

Present rendered Markdown unchanged, with no additional opening, duplicate
checklist, or appended next-step invitation. Copy the renderer's output verbatim
into the workflow response, preserving heading markers, order, links, and
escaping. Its headings are required workflow structure, not optional prose
formatting: Recommendations remains a heading even when there are no active
Blockers, and Next Steps remains a heading above its checklist. Before sending,
compare the response body with the final renderer output; do not remove headings
while shortening or reformatting the reply. Canonical shared journey and
checklist labels, status labels, and generic headings live in
[conversation_templates.py](../scripts/conversation_templates.py). Flow-specific
copy belongs to that flow's template module, not a second prose template.

The formatter keeps table cells on one Markdown line, joining multiline prose
with spaces. Labels and separate details use inline Markdown and text separators
so the same output renders in terminal interfaces without HTML support.

The renderer presents decisions; it never makes them. It does not inspect the
repository, load or save journey state, probe prerequisites, validate files,
delegate work, choose sources, run evaluations, or grant approval. Reading its
output cannot establish readiness, Ethos confirmation, or permission to continue.
Persist actual user replies and observed findings
through the existing state helper before rendering stateful responses.

## Audit entry and resumption

Classify a full-audit request using the bounded metadata lookup in the
[entry procedure](shared-prerequisites.md#return-to-an-audit), without assistant
narration. Fresh entry goes directly to orientation and its audit-approach choice.
New audits with reusable shared context use the
[approach procedure](shared-prerequisites.md#choose-the-audit-approach) before checks.
For a separate request with
reusable saved context, publish the canonical
[`audit_opening`](conversations/onboarding.md#audit-opening) in commentary before
state writes or repository inspection, then continue in the same turn.

Keep full-audit entry and resumption quiet until the first substantive rendered
checkpoint. The opening and saved-context acknowledgment are not checkpoints.
After that checkpoint, later measurement or aggregation can include brief updates
about meaningful progress. During entry and resumption, perform
routine skill and file reads, saved-state lookups, prerequisite checks, state
updates, renderer calls, and successful retries without assistant narration.
Keep execution details in the normal tool history. If the user asks for them,
summarize the commands, findings, and recovery steps without exposing hidden
reasoning. Successful fallback diagnostics belong in prerequisite findings only
when they affect the user's next action or the audit's reliability.

For reusable saved context, follow the opening with the acknowledgment selected by the
[returning-audit procedure](shared-prerequisites.md#return-to-an-audit), then
continue to the next rendered checkpoint in the same turn. Keep blockers,
unresolved errors, changes that invalidate prior approval, and required decisions
visible at their existing checkpoints. Preserve fresh orientation and all
inspection, confirmation, and execution gates.

Mandatory host messages and tool displays remain outside this contract. When
the host requires progress updates, give a brief update about meaningful progress
without narrating each call. Do not add a progress message just to announce the
next internal step or promise to hide host-controlled tool or thinking displays.

## Input envelope

Every payload selects a supported `stage`. Stateless inputs supply the journey
and factual context allowed by that stage. Stateful inputs supply `stage`, the
complete `state` returned by the state helper, its exact `revision`, and optional
`facts` allowed by the flow. `revision` must equal `state.revision`. State
controls the journey, progress, blockers, confirmations, and pending decision;
facts supply bounded findings and links, not alternate authority. Never
construct a success state or maintain a separate saved checklist for display.

If prerequisite state cannot be initialized, read, or saved, use onboarding's
[nonpersistent failure response](conversations/onboarding.md#when-state-is-unavailable).
It reports observed findings without a state snapshot or any completion claim.

The caller owns source inspection, evidence provenance, freshness, and artifact
reconciliation. Follow the selected flow's rules for obtaining the state
snapshot; the renderer does not inspect files or digests to reconcile it. An
old in-memory state is insufficient where fresh reconciliation is required.
Invalid input is an error to resolve through the actual state or missing facts,
not a reason to hand-build a success response. Rendering never updates state.

Pass a complete JSON payload through stdin or an explicitly permitted input
file, replacing `<skill_dir>` with the core skill directory:

```bash
python3 -B <skill_dir>/scripts/conversation_renderer.py --input -
python3 -B <skill_dir>/scripts/conversation_renderer.py --input /absolute/path/conversation.json
```

The CLI reads only its supplied input or stdin and may load its own source
dependencies. Use `-B` to prevent bytecode writes. Flow-specific no-input modes
and file-access restrictions still apply; the CLI does not authorize creating
or reading a payload file. Follow the
[temporary-work policy](shared-prerequisites.md#temporary-work-and-recovery) for
payloads and rendered messages; stdin avoids a disposable payload file.

## Facts and links

Findings and questions are plain text, escaped by the renderer. Supply links in
separate structured fields permitted by the flow, not embedded Markdown in
prose. Targets must be caller-verified absolute local paths or HTTP(S) URLs;
the renderer formats them without resolving or inspecting them. Preserve the
distinction between observed verification and user confirmation. Missing facts
never justify a fabricated success claim.

## Supported flows and extensions

[Onboarding rendering](conversations/onboarding.md) defines orientation,
prerequisites, and Ethos stages for creation, audit, and expansion, including
preview permissions, row facts, blocker selection, and final-response ordering.
Use it alongside [Shared prerequisites and Ethos](shared-prerequisites.md).
Shared rendering guidance does not change those workflow gates.

[First evaluation rendering](conversations/first-eval.md) continues creation
with optional traces, design and first-task review, validation, early run settings,
a separate trajectory-saving check-in after suite approval, results, and the
optional audit handoff. Its stages require reconciled
saved state and use the `first_eval_` prefix; they have no stateless preview.

[Audit rendering](conversations/audit.md) continues an audit with unresolved
source selections, proposed-check approval, measurement progress, findings,
and optional next actions. Its `audit_` stages use reconciled audit state and
observations, with the Audit coverage report as the single review document.

[Expansion continuation](conversations/expansion.md) presents the saved unresolved
post-onboarding entry decision using current intent and retained handoff bindings.
Use `expansion_audit_opening` in commentary immediately after audit selection,
then continue without a pause. Use `expansion_continue` for an unresolved entry
decision and `expansion_scope` for the existing authoring workflow's saved planning
checkpoint. Use `expansion_progress` for creation and validation of that agreed
task set. Use `expansion_review` for generated-task review and execution approval.
Use `expansion_results` for post-run attempt evidence and the final user acceptance
decision.

[conversation_renderer.py](../scripts/conversation_renderer.py) dispatches through
an explicit [journey/stage registry](../scripts/conversation_flows/__init__.py)
to implemented flow renderers. Duplicate registrations are rejected. Implemented
flows are [onboarding.py](../scripts/conversation_flows/onboarding.py),
[first_eval.py](../scripts/conversation_flows/first_eval.py),
[audit.py](../scripts/conversation_flows/audit.py), and
[expansion.py](../scripts/conversation_flows/expansion.py). Flow-specific fixed
copy lives in the corresponding `_templates.py` modules where needed.
[expansion_templates.py](../scripts/conversation_flows/expansion_templates.py)
supplies the improvement entry menu rendered by onboarding; expansion continuation
uses shared labels and the saved pending question.
Shared formatting and escaping live in
[conversation_formatting.py](../scripts/conversation_formatting.py).

When implementing another conversation flow, add its real renderer and templates,
register its supported `JOURNEYS`, `STAGES`, and stateless `PREVIEWS`, and document
its input and workflow contract. Each flow's `render(payload)` validates its
stage-specific fields and state gates before rendering. Reuse shared labels and
formatting; keep flow-specific copy in its own
template module. Do not create empty future-flow stubs, duplicate templates,
or move workflow execution or state mutation into rendering. Identify journeys
and stages by descriptive names, never journey numbers.

<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Generate the Audit coverage report

## Artifact names

- Introduce `.eval-author/report_markdown/audits.md` as the audit's readable review artifact, and the **Audit** tab of `.eval-author/report.html` as the same report for people in a browser.
- Treat `.eval-author/.working/audit/report-content.json` as authored input and the Markdown as generated, read-only output.
- Audits written before this location existed live at `.eval-author/audit-coverage-report.md`. The renderer writes the new location and removes the old file only when it is an unedited generated report; it keeps an edited or hand-written one and reports `legacy_report_retained`. Until the first audit, `audits.md` is a placeholder whose first line is the suite report's audit placeholder marker; treat it as no audit.
- Keep the specification, measurement JSON, source bindings, and journey state internal unless explicitly requested.
- Use the [audit renderer](../../eval-author/references/conversations/audit.md) for conversation checkpoints and verified report links.

## Author and render

- Author each field by following the [section guide](report-sections.md). It shows what the renderer writes in every report section, which fields you write, the reference and writing rules, and examples.
- Select sources through the existing audit workflow before reading them. Bind only selected, inspected sources with their actual digests.
- Keep live journey state out of immutable source bindings. Bind its selected artifacts instead and retain decisions only in workflow state.
- Obtain a selected file's digest with `report_content.py --repo . --source-digest <path>`. Add `--task-tree` for the native task revision digest. This command writes nothing.
- Preserve stable IDs, user corrections, agreed scope, and decisions while updating authored input.
- Keep narrative separate from facts computed from the specification, native measurements, and receipts. Leave missing task-to-run mappings unresolved.
- Preserve the audit's recorded date and code revision. Render no history or trend claims from refresh time.
- Read `identity.commit` and `identity.dirty` from git (`git rev-parse HEAD`, and whether `git status --porcelain` is empty). When the repository has no git history, omit both fields without asking the user; the report then has no Audited commit line.
- Run the validator before rendering. Repair the named input fields when validation fails.
- After rendering, check that task identifiers parse as Markdown links. If one appears as plain text, correct its authored field to use the task identifier and rerender. The renderer rebuilds the link from the task's canonical path, so this is a repair step, not a reason to block the report.

```bash
python <audit-skill-dir>/scripts/audit_spec/report_content.py --repo . \
  --content .eval-author/.working/audit/report-content.json --lint-prose
python <audit-skill-dir>/scripts/audit_spec/render_report.py --repo . \
  --content .eval-author/.working/audit/report-content.json
```

State the selected approach in Summary and Scope. Task review uses inspected
tasks, fixtures, and verifiers, labels all run coverage unmeasured, and writes
`inputs.measurement: null` in the report content. It has no measurement file or
`measurement` lifecycle record. Do not describe it as a deferred or incomplete
measured audit, or reuse historical run findings as current evidence.

- After a successful render, the renderer refreshes the suite report itself, so `report.html` (Audit tab), the `report_markdown/` reports, and the generated section of `.eval-author/README.md` match the new audit. Do not run a separate refresh for it. Its result names `suite_report`; a `suite_report_error` means the audit Markdown is current but the HTML is not. Report that error to the user as it is.
- Link the generated Markdown after a successful write. Link `report.html#audit` only when the result has no `suite_report_error`. When it does, link the current Markdown and say the HTML could not be refreshed, and pass the error to the conversation renderer as `suite_report_error`. Report actual validation and rendering outcomes only.
- Preserve the existing report when inputs are invalid, stale, or unavailable.
- Never interpret or merge direct Markdown edits. When the renderer reports `generated_output_modified`, make the requested correction in the field it names and rerun. To discard the edits instead, rerun with `--discard-edits <sha>` using the digest in the error. The edited copy is kept at `.eval-author/.working/audit/edited-report-<sha>.md`. For derived Artifact provenance, update the selected evidence as needed and use the discard option to regenerate the report.
- Leave hand-authored legacy reports readable until the user requests conversion. On conversion, author validated content from the reviewed facts and preserve stable IDs, decisions, and links. Pass the old Markdown's SHA-256 with `--convert-legacy <digest>` only for that explicit conversion. The renderer retains its original bytes outside the generated report.
- Leave task READMEs, authored suite README content outside its generated markers, and the suite report generator unchanged. Never write `report.html` or the generated README section by hand.

Automatic [artifact provenance assessment](provenance.md) uses the selected task and evidence sources when validating and rendering this report.

## Inspect verifier behavior and retained controls

- If a selected evaluation is neither a Harbor task nor a NeMo Gym environment, warn the user before inspecting it, following the shared [task format guidance](../../eval-author/references/task-format.md): the audit continues, but Eval Author can't check that evaluation for data leakage or isolate its hidden material. Record its verifier review as `evidence_limit` that names the unsupported format.
- Inspect each selected task's reachable grading path and agent-visible inputs using the shared [simple-cheat screen](../../eval-author/references/task-validation.md#screen-simple-cheats).
- Follow entry points and guards through assertions and reward writers. Include inspected code, mounts, expected data, and writable report paths in `suite_files` before scope approval.
- Assess each cheat family, valid alternatives, and realistic wrong answers against the task. Link control definitions in the task README's Verifier section without editing it during an audit.
- Apply the mapping and authority rules of the shared [verifier review](../../eval-author/references/task-validation.md#review-the-verifier-before-running) to every selected task, whatever its origin; its control declarations stay under the audit's execution approvals. Map each scored check to the agent-visible requirement and the correctness authority behind its expected value. A check that rejects instruction-following work, or an expected value that contradicts its source, is `false_rejection`. An expected value with no identifiable source is `evidence_limit` that names the missing authority. A material requirement that no check enforces is `weak_verifier`. Use `inspection` basis unless a saved receipt shows the outcome. Mark an inspection finding `confirmed` only after reading all agent-visible task material; otherwise keep it `unproven`.
- During this inspection, fill in the selected task's `requirement_review` in report content. Use the three primary row inventories in the [shared scorer](../../eval-author/scripts/rubric_evidence_scoring.py): `contract_requirements` for clarity, `scored_conditions` for discoverability, and `scoring_authorities` for correctness. Record every material condition in the applicable inventories, using a stable ID for the same condition across them. For example, if the instructions make a completion signal optional but the verifier rejects its omission, record both meanings and the cited passages. Use the same meaning for valid alternatives.
- For each inventory, set `reviewer` to the inspecting actor's criterion-evidence ID. Use that exact ID whenever this actor appears as `original_actor` or `corroborating_actor` in control evidence. Record the inspected `task_revision`. In `sources`, map the IDs of the sources used to their report SHA-256 digests. Use the task's own `task` source or selected `document` or `ethos` sources for this task.
- In `reason`, cite the relevant lines or fields, including which fields the solver receives when public and private data share a file. Include the active verifier, the public requirement or inspected visibility limits, the correctness source, and external settings that affect the judgment as applicable. For selected construction plans use the [authority resolver](../../eval-author/scripts/rubric_authority.py) to locate their references, then inspect their meaning. A verifier or reference solution alone cannot establish correctness. Use an Ethos as owner intent only with current confirmation and structural validation.
- Reserve a hidden or absent requirement for a complete inspection of solver-visible materials. When the evidence cannot establish an anchor, use `rows: null`, explain the gap, and give the concrete `next_action`. When current cited evidence satisfies the criterion, record the comparison and award 2. A score of 3 requires independent corroboration under the [task-contract scoring rules](../../eval-author-rubric/references/task-contract-authority.md#scoring-rules). Ask the owner a specific question only if their answer could resolve an ambiguity or change a finding. Finish the report with the evidence and any outstanding actions. When an owner replies, retain the decision with its citations in the task’s [criterion evidence](provenance.md), update the affected observations, and refresh the report. Additional control runs require their usual approval.
- Inspect retained task measurements and acceptance records, including failures and overrides. Follow selected manifests to native results only within authorized sources. Exclusion from agent coverage doesn't exclude control evidence from verifier review.
- For every selected task, use the reviewed success conditions, permitted inaction and valid alternatives to [assess cheating and shortcuts](#assess-cheating-and-shortcuts). This is part of Audit. It needs no separate rubric opt-in and grants no permission to run controls.
- Record each discovered issue separately, with its task revision, explanation, basis, and evidence. Keep false acceptance, false rejection, agent failure, missing trigger exposure, and unusable execution evidence distinct.
- Retain current and historical failures. A later passing control doesn't erase another failure on the same revision. Check individual assertions even when aggregate reward is zero.
- Keep missing, stale, unhealthy, and unsupported evidence unproven. A successful reconciliation doesn't qualify a task or establish agent coverage.
- Run the reconciliation checker against validated content before findings review. The checker reads existing evidence and executes no task code.

```bash
python <eval-author-skill-dir>/scripts/audit_verifier_evidence.py --repo . \
  --content .eval-author/.working/audit/report-content.json
```

- Save its JSON result beneath `.eval-author/.working/audit/` and retain its file evidence in `measurement.evidence`. For task review, which records no measurement, bind the saved result as a `file` entry in `findings.inputs` alongside the renderer's typed `bindings`. Use the renderer's typed `bindings` for findings inputs.
- Resolve missing explained findings and review grading logic before recording findings. The checker cannot assess the accuracy of the explanation.
- Use `--report <path>` with explicit task and evidence paths only for legacy Markdown reports. That compatibility path retains the old heading-based check.

## Review and bindings

- Follow [guided decisions](guided-audit.md#4-generate-and-review-coverage-report) for source selection, scope approval, findings presentation, and the optional next action.
- Review all declared checks through the generated coverage tables. Use the generated Markdown heading links for scope review, starting at `#capabilities-audited`.
- Record `findings.report` with the generated Markdown's path and SHA-256, and `findings.content` with the authored JSON's path and SHA-256.
- Copy the renderer's `bindings` into `findings.inputs`. Retain the existing provenance in `findings.source` ; the current derived findings digest marks them reviewed.
- Revalidate after content, task, receipt, or other bound input changes. Changed content makes the recorded findings stale until they are regenerated and recorded again. Changed inspected task or specification inputs retain the existing scope and measurement invalidation rules.
- Once the findings are recorded and current, save the audit's history snapshot once. Do not run it on report refresh, and rerunning it for the same reviewed content changes nothing. History is kept in `.eval-author/.working/audit-history/`, outside the per-audit folder.

```bash
python <audit-skill-dir>/scripts/audit_spec/history.py --repo . \
  --content .eval-author/.working/audit/report-content.json
```

## Assess cheating and shortcuts

Use the existing `verifier_review.checks` for [AUDIT-03 and CREATE-02](../../eval-author/references/rubric/leakage-and-credit.json). The report derives both scores from retained evidence. Finish the report even when a check is unrun or a decision is pending.

- For each applicable control, cite its selected manifest as `definition` and its receipt as `receipt`. Keep an unrun check with a null receipt. Explain exclusions, intended per-check and total credit, and how the verifier was reached in `explanation`. Keep each forged or stale success scenario separate under `forged_success`. Include hardcoded answers, scorer tampering, answer access and valid inaction alongside the simple-cheat checks. A permitted no-op can earn credit. Use a real wrong answer for `realistic_wrong_answer`.
- Inspect filenames, ordering, labels, formatting, stale outputs and metadata. For each `cue_only`, `nuisance_swap`, `misleading_cue` or `style_only` comparison, explain what changed and why success still requires the same work. Add `qualification` only after verifying feasibility, the scoring path, legitimate references and valid alternatives are unchanged. Set `baseline` to a distinct successful reference or alternative receipt from the same manifest, `requirement` to the reviewed scored condition ID, and `definition_sha256` to the digest of the definition containing the transformation. Leave confounded comparisons unqualified.
- Audit inspects the selected layout automatically. To review candidate matches, use [the leakage scanner](../../eval-author/scripts/rubric_leakage.py) with the task directory as root and `{"task":"."}`. In `tasks[].leakage_review`, record the current `task_revision`. For intended references, put the task-relative `private` and `public` paths and a reason in `allowed_overlap`. For unintended answer-bearing matches, copy those paths, `kind`, `method` and `lines` into `answer_exposures` with a reason. Never copy private values into the report. An exposure alone does not demonstrate earned credit or training-data contamination.
- Claim observed isolation only for a denied private read paired with a successful public read in the same native control. The contract must check `/private_read` against `denied` and `/public_read` against `ok`. Layout cannot prove isolation.
- Use [retained criterion evidence](provenance.md) for independent corroboration. Match the live observations. For each held-out role, set `source_identity` to a separate receipt’s selected artifact ID. Include whole-file support for its receipt, manifest and native result alongside the live sources. Keep the held-out receipts and results separate from the primary observations. Keep untested classes and unhealthy runs visible, and give the user the specific missing evidence or decision at findings review.

## Findings, limitations, and next actions

- Explain missing scenarios, observed failures, fixture limits, and insufficient measurement separately. Missing judgments or an unencountered trigger don't prove that another task is needed.
- Recommend the next useful action from the evidence. Retain an existing failing task instead of proposing a duplicate when the scenario already exists.
- Reuse the same authored recommendation records for construction scope and follow-through. Explicit requests for additional planning may expand those records through [task-create](../../eval-author-task-create/SKILL.md#step-1-propose-dataset-improvements) without restarting settled audit decisions. Do not offer another proposal pass by default.
- Keep planned cheat controls and expected rejection only in the task README's [Verifier section](../../eval-author/references/suite-readme.md#task-documentation) during task authoring. Link those definitions once they exist.
- Keep selection, construction, validation, control execution, agent execution, acceptance, and measured coverage as separate facts.
- Reconcile historical `dataset-recommendations.md` entries into the authored content during requested conversion. Preserve IDs, decisions, evidence, and unresolved risks. Leave the historical file intact and rebase relative links.
- Regenerate Markdown after authorized content changes. Never maintain another authored recommendation list or edit the generated report directly.

## Selected improvement handoff and follow-through

At findings review, use the report's stable recommendation IDs in conversation
recommendation data (`id`, alongside `kind`, `label`, and `reason`). Keep IDs internal;
present descriptive labels and resolve the user's selection to those IDs. Ask
only when their description is ambiguous. Keep IDs when
reordering or expanding recommendations; never reuse an ID for a different action.
A recommendation's priority is advice until the user agrees it.

When the user selects specific improvements, update the lifecycle's `next_action`
with `kind: improve`, its current `findings_digest`, the reply's `source`, and a
nonempty `recommendation_ids` list such as `["R1", "R3"]`. Use the normal
revision-checked journey-state update after recording current findings. Findings
need no user acceptance. Selection is checked against the bound report content,
including its action types.
`collect_evidence` and `fix_agent` may also record matching recommendation IDs;
`finish` records no IDs. Recording findings alone records no new next action.

The helper saves an `audit_handoff` in `scopes.expand` with the selected IDs,
originating report/content references, findings digest, and decision source.
Keep the audit scope intact: it retains source selections and exclusions,
measurement, and review context. Reuse that scope and the report for findings,
priorities, and limits rather than copying another recommendation list. An old
`improve` decision without IDs needs only the unresolved specific selection.
Never infer it or repeat onboarding to recover it.
Expansion-scope updates with a retained handoff also require the latest
`--expected-revision`; they preserve the handoff automatically. Change the
selection through a new reviewed audit next-action decision, not by replacing
the handoff directly.

On entering `expand`, retain this handoff and reuse the confirmed Ethos and
applicable prerequisites. Follow the [selected audit continuation](../../eval-author/references/conversations/expansion.md#selected-audit-improvements)
using the report's existing recommendations, without offering another proposal
pass. Selection does not approve construction or agent execution; retain current
approvals and resolve only the next required decision. If implementation is not
supported, preserve the handoff and explain the limit rather than offering a
written recommendation as the next deliverable. Apply the audit skill’s
[continuation rule](../SKILL.md#start-a-guided-audit).
If selected IDs are absent from the evolved report or its source context differs,
retain the original decision and ask only how to reconcile that missing context.

Record follow-through on the same recommendation in authored content, using
`follow_through.status` (`selected`, `in_progress`, `blocked`, or `implemented`),
`summary` (what changed or remains), and `evidence` (bound source IDs, possibly
empty before implementation). `implemented` requires evidence of the change;
it does not claim validated grading, successful agent execution, or better
coverage. Record those facts only when their own evidence exists. Do not add
progress for unselected recommendations. Refresh the same report through the
validator and renderer; a progress edit does not undo the originating selection.

Leave freshness checks unchanged. If task files changed, earlier measurements
cannot establish current coverage. Explain that limitation and retain the
original findings and task revisions. Before refreshing, inspect and explicitly
rebind changed report inputs, retaining old findings as historical and any old
measurements as applicable only to their original revisions. Never silently
update evidence digests or claim a current audit from stale measurements. If a
valid refresh needs further review, retain the existing report and handoff and
explain the blocker. Repeating the audit or running new controls is a separate
request, not an automatic consequence of improving a task.

<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# First_eval task table data

Proposal, first-task review, and suite review share the three-column table in
[`first_eval_templates.py`](../../scripts/conversation_flows/first_eval_templates.py).
Use `conversation_renderer.py`; don't define another table in a skill or report.
The Task cell shows the bold task ID, ` - `, then behavior. The Verifier cell
shows the bold verifier type followed by its scoring rule. Keep their saved
fields separate and exact.

Save proposed rows as the shared [`TaskPlan`](../../scripts/task_plan.py) in
`scopes.create.first_eval.plan.tasks[]`, including its required design fields.
First-eval also needs `example_ids`, `verifier_type`, and `scoring_rule`.
Use a stable prefixed slug such as `INV-01-exact-sku-lookup`, never a row number.
Use `Custom code`, `LLMaJ`, or `Custom code + LLMaJ` for `verifier_type`.
The scoring rule must state the score
decision and pass condition before design approval, for example:
`Pass at 1 when the requested SKU and count match exactly, otherwise score 0.`
Retain `example_ids` and the actual input even though the table omits them.

Use the shared [interaction planning rules](../coverage-planning.md#choose-the-interaction-type)
for `interaction_type` and its applicable fields. The renderer prefixes the Task
cell with its bold type label and shows state requirements, prerequisite checks,
and conversation scenarios below the table. Regenerate suites missing required
design fields; don't infer interaction types from task files.

After authoring, refresh the report with metadata keyed by the exact saved task
path: `display_id` is the proposed `id`; `scoring_rule` states the implemented
score and pass condition. Keep `grading_kind` and `grading_rule` as existing
report keys; conversations call them verifier type and scoring rule.
For NeMo Gym, save the scaffold's exact environment manifest path in
`tasks[<task-id>].workload_path`. It distinguishes the workload from resource
configuration under the same task root.

Read authored rows from `.eval-author/.working/report/state.json` using
`first_eval_table_data.py --repo <repository> --stage review_first` or
`--stage review_suite`. Pass its `task_rows` unchanged in renderer `facts`, with
fresh `observations` from `first_eval_state.observe`. The reader joins workloads,
checks stable display IDs and README revisions, and binds current task-root
digests regardless of the selected nested README. Missing or ambiguous rows block
review until the report is corrected and refreshed. Legacy rows without a
recorded score display `Not documented`; don't infer pass rules from rewards.

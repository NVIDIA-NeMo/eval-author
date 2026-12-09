<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Assess artifact provenance during Audit

After task and evidence source selection, the report validator automatically
assesses artifact access, grading-path identification, grading dependency access,
and evidence revision consistency for every selected task. It uses the [shared
criterion definitions](../../eval-author/references/rubric/artifact-configuration-provenance.json)
and scorer. The Markdown and HTML reports show each task's four rows after the
Task catalog. A task review can complete with no selected runs or fresh controls.

The inventory checks the selected native task's configuration, instructions
or parameterization inputs, and verifier entry point. A readable entry point
can identify part of the grading path. Dynamic selection and incomplete
references remain unresolved. An ordinary Audit reads existing sources without
launching controls.

## Reuse selected route and dependencies

The report's optional `tasks[].provenance_selection` field names a bound
document containing `artifacts` and optional `route`, `freshness`, or
`criterion_evidence` inputs. Use the existing
[identity and route records](../../eval-author/scripts/rubric_identity.py).
Select the dispatch named by `metadata.grading_dispatch` in the task's
`task.toml`, using a path relative to the task directory. Select any separate
dependency graph from the approved task files. Full route credit requires a
passing route and a graph bound to those sources. A wrong-scorer finding
requires the retained dispatch to establish the expected scorer. A declaration
identifies the route without attesting which verifier ran.

The selection accepts task files and exact bound Audit, Ethos, and document
sources. Select retained runs or controls only for their bound task and run
or validated receipt. Use [the shared freshness contract](../../eval-author/scripts/rubric_freshness.py)
for their revision bindings. A current validated receipt can supply its task
revision. For other evidence, bind the task directory's tree digest. If a
validated receipt identifies the result, the recorded tree digest must agree
with the receipt. Include required task artifacts outside the task tree in each
result's bindings. Use
role `task_artifact` for additional required task files and record unavailable
external artifacts without opening them.

For [criterion packets](../../eval-author/scripts/rubric_evidence_scoring.py),
the Audit subject record names the selected task directory
with its native revision in `digest`. The packet and its fact sources retain
that same subject digest. Bind corroboration to exact selected records of the
required controls and actor identities. The validator derives the primary
observations from selected sources. To apply a robustness fact, the packet's
primary observations must match the current ones. The fact's `support` must
also reference the external sources used by the assessment, excluding the
selection document. Use whole-file support for sources such as `ETHOS.md`.
Reusing an observation or passing a structural validator does not establish
independent corroboration.

Record sources and use the renderer's existing findings bindings. When a task,
verifier, authority source, or evidence file changes, preserve the retained
records and rerender from the current selection. Keep superseded evidence in
history and surface its disposition. The assessment rows do not feed run
coverage or alter coverage accounting.

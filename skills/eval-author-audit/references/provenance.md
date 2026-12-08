<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Assess artifact provenance during Audit

After task and evidence source selection, the report validator automatically
assesses artifact access, grading-path identification, grading dependency access,
and evidence revision consistency for every selected task. It uses the [shared
criterion definitions](../../eval-author/references/rubric/artifact-configuration-provenance.json)
and scorer. The Markdown and HTML reports show each task's four rows after the
Task catalog. A task review can complete with no selected runs or fresh controls.

The initial inventory checks the selected native task's configuration,
instructions, and verifier entry point. A readable entry point can establish
partial grading-path identification. Dynamic selection, incomplete references,
and unavailable retained evidence stay explicit. A failed search cannot establish
a required file is missing, and declared selection does not show which verifier
executed. An ordinary Audit never launches controls to fill these gaps.

## Reuse selected route and retained evidence

Where the approved sources establish additional facts, use the existing
[artifact identity, declared route, and freshness inputs](../../eval-author/references/rubric/identity.md).
In the report content, `tasks[].provenance_selection` may name a selected
`document` source containing `artifacts` and, when supported, `route`,
`freshness`, or `criterion_evidence`. The report reads the document as a
selection. It accepts file references inside the selected task or to exact
sources already bound in the report. An explicitly unavailable external
artifact may be recorded without opening it. Select the actual task-local
dispatch configuration, corroboration, and material authority sources before
referencing them. Use role `task_artifact` for additional required task files
with selected references establishing their role and access outcome. Never
compose a dispatch or dependency graph as proof of its own correctness. Use retained freshness bindings only for the exact selected
task/run or validated receipt.

For criterion packets, the Audit subject record names the selected task directory
with its native revision in `digest`. The packet and its fact sources retain
that same subject digest. Bind corroboration to exact selected records of the
required controls and actor identities. The validator derives the primary
observations from selected sources and uses only the validated robustness facts
from the packet. Reusing an observation or passing a structural validator does
not establish independent corroboration.

Record sources and use the renderer's existing findings bindings. When a task,
verifier, authority source, or evidence file changes, preserve the retained
records and rerender from the current selection. Keep superseded evidence in
history and surface its disposition. The assessment rows do not feed run
coverage or alter coverage accounting.

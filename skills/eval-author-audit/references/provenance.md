<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Assess artifact provenance during Audit

Audit assesses task artifact access, grading-path identification, and grading dependency access for each selected task.
The Markdown and HTML reports show the assessments after the Task catalog.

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
`document` source containing `artifacts` and, when supported, `route`. The report reads the document as a
selection. It accepts file references inside the selected task or to exact
sources already bound in the report. An explicitly unavailable external
artifact may be recorded without opening it. Select the actual task-local
dispatch configuration, corroboration, and material authority sources before
referencing them. Use role `task_artifact` for additional required task files
with selected references establishing their role and access outcome. Never
compose a dispatch or dependency graph as proof of its own correctness.

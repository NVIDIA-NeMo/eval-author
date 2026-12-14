<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Assess artifact provenance during Audit

Audit assesses task artifact access, grading-path identification, and grading dependency access for each selected task.
The Markdown and HTML reports show the assessments after the Task catalog.

For Harbor-format tasks, the inventory checks the configuration, instructions
or parameterization inputs, verifier entry point, and local file sources
declared by the environment Dockerfile. A missing environment definition or
unresolved build inputs, such as dynamic Dockerfile sources or a Compose
build context, keep the score partial.

For a selected native NeMo Gym environment or scaffold root, Audit reads the
selected `manifest.yaml` or the single manifest in its native catalog.
Dataset paths are relative to the Gym repository or scaffold root. Select
any dataset outside the selected task directory as a bound document. Multiple
manifests, unselected dataset paths, and unresolved component inputs remain
evidence gaps. A missing adjacent `config.yaml` leaves the component
configuration unresolved.

The inventory reads existing sources without launching builds or controls. A
readable native Harbor verifier launcher can identify part of the grading path.
Dynamic selection and incomplete references remain unresolved.

## Reuse selected route and dependencies

The report's optional `tasks[].provenance_selection` field names a bound
document containing `artifacts` and an optional `route`. Use the existing
[identity and route records](../../eval-author/scripts/rubric_identity.py).
Select the dispatch named by `metadata.grading_dispatch` in the task's
`task.toml`, using a path relative to the task directory. Select any separate
dependency graph from the approved task files. Full route credit requires a
passing route and a graph bound to those sources. A wrong-scorer finding
requires the retained dispatch to establish the expected scorer. A declaration
identifies the route without attesting which verifier ran.

The selection accepts task files and exact bound Audit, Ethos, and document
sources. For this assessment, retained runs, receipts, manifests, and control
results stay in their existing Audit evidence records. Record unavailable
external artifacts without opening them. Use role `task_artifact` for
additional required task files, with references establishing their role and
access outcome.

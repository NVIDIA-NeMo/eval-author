<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Assess artifact provenance during Audit

Audit assesses task artifact access for each selected task.
The Markdown and HTML reports show the assessments after the Task catalog.

For Harbor-format tasks, the inventory checks the configuration, instructions
or parameterization inputs, verifier entry point, and local file sources
declared by the environment Dockerfile. Unresolved build inputs, such as
dynamic Dockerfile sources or a Compose build context, keep the score partial.

For a selected native NeMo Gym environment, Audit reads `manifest.yaml`
and checks the declared datasets by repository-relative path. Select any
dataset outside the task directory as a bound document. Unselected dataset
paths and unresolved component inputs remain evidence gaps. The inventory
reads existing sources without launching builds or controls.

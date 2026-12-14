<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Assess artifact provenance during Audit

Audit assesses task artifact access for each selected task.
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
configuration unresolved. The inventory reads existing sources without
launching builds or controls.

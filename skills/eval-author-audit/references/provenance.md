<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Assess artifact provenance during Audit

Audit assesses task artifact access for each selected task.
The Markdown and HTML reports show the assessments after the Task catalog.

The inventory checks the selected native task's configuration, instructions
or parameterization inputs, and verifier entry point. Files that cannot be
identified or inspected remain visible as evidence gaps. A failed search
cannot establish that a required file is missing. The inventory reads existing
sources without launching controls.

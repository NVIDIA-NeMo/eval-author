<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Assess artifact provenance during Audit

Audit assesses task artifact access for each selected task.
The Markdown and HTML reports show the assessments after the Task catalog.

The initial inventory checks the selected native task's configuration,
instructions, and verifier entry point. A readable entry point can establish
partial grading-path identification. Dynamic selection, incomplete references,
and unavailable retained evidence stay explicit. A failed search cannot establish
a required file is missing, and declared selection does not show which verifier
executed. An ordinary Audit never launches controls to fill these gaps.

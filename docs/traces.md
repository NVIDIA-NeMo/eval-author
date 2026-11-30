<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Work with traces

Use a recorded interaction to understand what happened, prepare evidence for a
coverage audit, or build an evaluation task. First follow
[Getting started](getting-started.md) to load Eval Author. Check the
[requirements](getting-started.md#requirements) for your workflow, including
platform access, execution dependencies, and model provider setup.

The trace-to-environment workflow is **experimental**, including task creation,
validation, and publication/export steps.

## Inspect an Intake trace

Provide a trace ID and an explicit NeMo Helix workspace:

```text
Use Eval Author to explain Intake trace TRACE_ID in workspace WORKSPACE.
Identify the outcome, important moments, issues, recoveries, and uncertainty.
Save the report locally.
```

The agent reads the selected trace and relevant evaluator evidence, then writes
`.eval-author/traces/intake-TRACE_ID.md`. Each important finding cites its
supporting evidence. An outcome can be `success`, `failure`, or `unknown`;
an error span alone does not establish that the overall task failed. Because
some producers mark failed tool calls successful, the agent also checks every
tool result for the tool's own failure report, such as an error field, a
non-zero exit code, or a traceback, and states which method found failures.

This workflow requires an existing, working `nemo` CLI and read access to Intake.
It does not set up the platform or ingest new traces. See the
[Intake inspection skill](../skills/eval-author-inspect-trace/SKILL.md).
Keep the report uncommitted and treat its contents as private trace data.

## Load local traces

Eval Author loads provider traces through one shared module,
`skills/eval-author/scripts/trace_loading.py`, backed by NeMo Compass's pinned
`nemo-compass` distribution. It normalizes ATIF (Agent Trajectory Interchange
Format), MLflow, NeMo Gym, and Intake evidence into Compass `Trace` objects; that
`Trace` is Eval Author's only trace interface, and Eval Author never converts
traces into ATIF. See the
[trace loading guide](../skills/eval-author/references/trace-loading.md).
Loading needs Python 3.12 or 3.13 and the skill's `requirements.txt`. It makes
no model calls; only `--source-kind intake` queries a live Intake service.

Coverage audits measure ATIF, MLflow, NeMo Gym, and normalized traces directly.
The experimental trace-to-environment workflow's `prepare` step loads the same
kinds into one Compass `Trace` and scrubs a safe copy; load Intake first and
prepare its normalized output. See the
[trace source guide](../skills/eval-author-inspect-trace/references/sources.md).
A capture that loads successfully can still lack sufficient interaction
evidence, such as recorded turns, for coverage measurement or experimental
environment derivation.

## Build an evaluation task

**Experimental:** This workflow uses the trace-to-environment skill.

```text
Use Eval Author to derive a private Harbor task from
/absolute/path/trace.atif.json. Use the task ID support-case.
Review the trace for private data, explain what ground truth it supports,
and validate the candidate when the required runtime is available.
```

The [trace environment skill](../skills/eval-author-trace-environment/SKILL.md)
creates one private, gitignored workspace per task under
`.eval-author/.working/trace-environments/`. It reviews trace evidence, builds a candidate,
and records validation results. A trace can yield `no_candidate` when it lacks
usable evidence, or a candidate whose environment remains unproven. A recorded
successful answer alone is insufficient ground truth.

Harbor's `nop` baseline and `oracle` reference solution check whether the task
is solvable and its verifier distinguishes outcomes. These checks do not
establish your actual agent's performance. That requires running your agent
with its configured provider and dependencies. See [Understanding results](results.md).
Both output providers also require applicable simple-cheat controls before
readiness, alongside realistic incorrect and valid-alternative solutions. A
successful cheat blocks acceptance; missing control evidence remains unproven.
See [proposal and screening expectations](existing-evals.md#propose-new-evaluations).
Screening covers the tested attacks, not every possible exploit, and does not
retroactively qualify previously generated tasks.

### Produce a NeMo Gym task

Choose NeMo Gym explicitly or use a repository whose existing suite uses NeMo Gym:

```text
Use eval-author-trace-environment to produce a native NeMo Gym task from
/absolute/path/trace.atif.json, with task ID ledger-total.
Review privacy and ground truth, complete the native task, and validate it
with the installed NeMo Gym runtime. Retain controls and exact rerun instructions.
```

The source can be ATIF, MLflow, a NeMo Gym rollout that records turns, or a
normalized trace; source format does not select the output provider. No audit
coverage report is
required. The [NeMo Gym extension](../skills/eval-author-trace-environment/references/gym-output.md)
shares trace preparation and candidacy, then reuses NeMo Gym's native scaffolder,
resources server, datasets, verifier fixtures, and repeated execution controls.
It requires the sibling `eval-author-task-create` skill and an existing NeMo Gym
v0.6.0+ runtime in Python 3.13.14+.

The native task lives under `<task-dir>/gym/`; `gym-report.md` records validation
and remaining blockers. The shared `summary.json` remains a pending preparation
record. NeMo Gym controls do not measure model performance. Harbor's automated
readiness, batch reporting, and publication/export do not cover NeMo Gym products.

## Build a tool corpus from many traces

**Experimental:** Collect the tool calls from a set of traces into one private,
versioned corpus. Mock improvements and failure reproduction draw their
evidence from it. Declare the sources, the tools you care about, and the
development/held-out split in a cohort file, then import it:

```bash
uv run --with-requirements skills/eval-author/requirements.txt \
  skills/eval-author-trace-environment/scripts/tool_corpus.py import \
  --cohort cohort.json --corpus-dir .eval-author/.working/tool-corpus
```

Each call keeps its arguments, results, errors, order, timing and source
digests. Every call the cohort selects is either recorded or counted with a
reason, such as a missing result or an unloaded subagent.

Traces that share a session or a linked argument value, such as a customer ID,
land on the same side of the split. The split stays fixed across later imports.
Import new sources into the same directory. The import skips sources and traces
already in the corpus and never changes earlier records. `coverage.md`
summarizes outcomes, input shapes, pagination, retries and gaps per tool and
trace family. `validate` checks the whole corpus.

The corpus uses the same privacy scrubbing as task creation, so redacted values,
such as emails, cannot be replayed exactly. See the
[tool corpus reference](../skills/eval-author-trace-environment/references/tool-corpus.md)
for the cohort format, files and limits, and the
[simulated Mariner experiment](../labs/tool-corpus/README.md) for measured fidelity.

## Sharing generated tasks

**Experimental:** Publication review and export currently cover Harbor products.
Native NeMo Gym products from this extension remain private.

Keep source traces, intermediate files, and validation jobs private. Before
sharing a generated Harbor product, complete the separate
[publication review](../skills/eval-author-trace-environment/references/publication-review.md)
of the exact files to export. The export command includes only the reviewed
task product; the earlier trace review does not authorize publication.
Any change to that product requires a new review before export.

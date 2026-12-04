<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Changelog

Notable changes to NeMo Eval Author are recorded here. Eval Author is a research
preview: workflows, skills, and saved artifacts may change between releases.

## 0.2.0

Research-preview release tested with Harbor 0.24.0, NeMo Gym v0.6.0, and NeMo Compass 0.2.1. To install this exact version, clone the `v0.2.0` tag and follow the [manual installation steps](docs/getting-started.md#manual-installation-without-nodejs).

### Added

- **Offline HTML and Markdown reports.** Review tasks, runs, and audit results in one offline `.eval-author/report.html` file, with draft tasks listed first and a quick **Copy path** button for each task. Your coding agent reads matching Markdown summaries under `.eval-author/report_markdown/`, so reports stay clear for both people and agents. See [Case and run catalog](docs/results.md#case-and-run-catalog).
- **Guided suite improvement and resumable sessions.** Expand an existing NeMo Gym or Harbor suite step by step, pick up saved work across fresh chats, and turn existing audit recommendations into new tasks. Pre-run task reviews and post-run results reviews let you check generated tasks before you add them to your suite. See [Improve your evaluation suite](README.md#improve-your-evaluation-suite).
- **Flexible first-eval planning and trajectory capture.** Choose up front to build and validate starter tasks or also run your agent right away. Pick each task's interaction style, and decide if you want to save local trajectories for future audits. See [Build your first evaluations](docs/first-evals.md).
- **Built-in agent runners for simple integrations.** Eval Author can now write a small runner in the same chat for simple single-turn or conversational agents. Every runner saves trajectories where Harbor's viewer and coverage audits expect them, while larger integrations hand off a copyable prompt for a separate engineering chat. See [Run and inspect the suite](docs/first-evals.md#run-and-inspect-the-suite).
- **Faster, easier-to-scan coverage audits.** Choose task review without traces or a full measured coverage audit up front. Audits track coverage changes over time, sort findings by severity, show recommendations in a clean table, and finish without an extra approval step. See [Audit coverage](docs/existing-evals.md#audit-coverage).
- **Verifier integrity and anti-cheat checks.** Audit workflows and opt-in integrity checks catch broken verifiers, stale evidence, and tasks that reward shortcuts instead of real agent behavior. See [Verification-integrity checks](docs/determinism-checks.md#verification-integrity-checks).

### Experimental

These workflows and `/labs` prototypes are experimental and not ready for general use.

- **Adaptive user simulation (`eval-author-user-sim`).** Test conversational agents against a simulated user instead of fixed scripts. Author portable scenarios and translate them for Harbor. Off by default per suite. See [Enable experimental user simulation](docs/first-evals.md#enable-experimental-user-simulation).
- **Evaluation quality and leakage rubric (`eval-author-rubric`).** Opt in to score tasks and suites across 23 criteria covering provenance, verifier authority, and data leakage, backed by a simulated benchmark task and mutations. See [eval-author-rubric](skills/eval-author-rubric/SKILL.md) and [Rubric base simulation](docs/determinism-checks.md#rubric-base-simulation).
- **Benchmark and recovery comparisons (`labs/metric-benchmark`).** Compare how agents handle baseline tasks versus controlled obstacles, score paired task mutations, and test MCP-only tool surfaces in a stateful prototype. See [Recovery comparisons](docs/results.md#recovery-comparisons).
- **Failure clustering (`labs/failure-families`).** Group similar trace failures by root cause and behavior to turn common agent errors into regression tasks and measure how often a fresh agent repeats them. See [Find recurring failures across traces](docs/traces.md#find-recurring-failures-across-traces).
- **Multi-trace tool corpus (`labs/tool-corpus`).** Collect tool calls across many traces into a private, append-only dataset with fixed dev and held-out splits to support better mocks and failure reproduction. See [Build a tool corpus from many traces](docs/traces.md#build-a-tool-corpus-from-many-traces).

### Changed

- **Breaking: Ethos skills now install separately.** Ethos authoring moved out of this repository into three standalone skills (`ethos-orchestrate`, `ethos-explore`, and `ethos-write`) in the `nvidia/skills` catalog, so they can update independently. Eval Author now installs 10 active skills instead of 11, and all workflows use uppercase `ETHOS.md`. See [Prerequisites](README.md#prerequisites).
- **Breaking: Harbor 0.24.0 minimum.** All Harbor-backed skills share one runtime check and require Harbor 0.24.0 or newer, so incompatible versions fail early before validation runs. See [Runtime prerequisites](skills/eval-author/references/runtime-prerequisites.md).
- **Breaking: Unified trace loading with NeMo Compass 0.2.1.** All trace formats (ATIF, MLflow, NeMo Gym, and Intake) load through one NeMo Compass loader (Python 3.12 or 3.13). Audits no longer need Harbor, incomplete traces fail early, and Intake reads directly from the Intake service with `NMP_ACCESS_TOKEN`. See [Load local traces](docs/traces.md#load-local-traces).
- **Breaking: Trace workspaces and audit coverage use Compass traces.** Experimental trace-to-environment workspaces scrub and reference Compass traces directly instead of ATIF, and coverage audits write v2 reports. Regenerate existing ATIF workspaces and re-measure v1 audit coverage files. See [trace sources](skills/eval-author-inspect-trace/references/sources.md).
- **Breaking: Consistent task plans across authoring flows.** First-eval and suite-improvement plans share one task design format with an interaction type on every task. Regenerate older saved plans that use the previous format. See [First evaluations](docs/results.md#first-evaluations).
- **Cleaner suite READMEs and stricter audit sources.** `.eval-author/README.md` is now a short overview linking to the HTML and Markdown reports instead of large tables. Audit validation rejects generated reports as primary evidence so findings cannot go stale. See [Case and run catalog](docs/results.md#case-and-run-catalog).
- **Consistent verifier naming and open contributions.** Docs, prompts, and reports use **Verifier** consistently instead of switching between grader and verifier, while still reading legacy headings. Repository links point to `NVIDIA-NeMo/eval-author`, and [CONTRIBUTING.md](CONTRIBUTING.md) welcomes external contributions.

### Removed

- **Breaking: Bundled `ethos` skill.** Replaced by the standalone Ethos skills in `nvidia/skills`.
- **Breaking: ATIF conversion skills and live MLflow queries.** Removed `gym-to-atif`, `mlflow-to-atif`, and direct MLflow tracking-server queries. Export MLflow traces locally and pass source traces directly.
- **Breaking: Legacy audit and trace workspace formats.** Dropped v1 audit coverage aggregation and older ATIF trace workspace formats. Re-measure existing traces or re-prepare workspaces in a new task directory.
- **Retired `eval-author-adapt` skill.** Removed the previously disabled skill directory.

### Security

- **Dependency security updates.** Updated locked dependencies to fix known CVEs in `litellm`, `opentelemetry`, `protobuf`, `multidict`, and `pyjwt`, and updated `certifi` trust-store roots.

## 0.1.0

Initial research-preview release, tested with Harbor 0.20.0 and NeMo Gym v0.6.0.
To install exactly this version, clone the `v0.1.0` tag and follow the
[manual installation steps](docs/getting-started.md#manual-installation-without-nodejs).

### Added

- **Eleven skills that install together**, with `eval-author` as the entry point
  that selects a workflow and saves its output under `.eval-author/`. See
  [Get started](docs/getting-started.md) and the
  [skill reference](DEVELOPMENT.md#skill-reference).
- **Ethos authoring** with the bundled [`ethos` skill](skills/ethos/SKILL.md),
  which records your agent's purpose, boundaries, and success criteria in a
  local `ETHOS.md` that first evaluations and audits build on.
- **First evaluations for NeMo Gym or Harbor.** Agree on a reviewed plan, build
  a starter suite in a proven environment, and validate each task before
  evaluating your agent. See [Build your first evaluations](docs/first-evals.md).
- **Discovery and readiness checks.** Inventory the evaluations in a repository
  and check whether its NeMo Gym and Harbor suites are ready to run. See
  [Find existing evaluations](docs/getting-started.md#find-existing-evaluations)
  and [Check readiness](docs/existing-evals.md#check-readiness).
- **Guided coverage audits.** Define what your evaluations should cover, measure
  coverage from ATIF traces, and review gaps in a readable Audit coverage report.
  See [Audit coverage](docs/existing-evals.md#audit-coverage).
- **Proposals and task creation.** Turn audit findings into ranked
  recommendations, and create a NeMo Gym or Harbor task for an eligible, measured
  tool-coverage gap. See
  [Propose new evaluations](docs/existing-evals.md#propose-new-evaluations) and
  the [NeMo Gym task-authoring guide](skills/eval-author-task-create/references/gym-tasks.md).
- **Reviewable, rerunnable suites.** Each generated suite gets a `README.md` with
  a case inventory and rerun commands, and NeMo Gym records and ATIF traces open in an
  offline HTML reader. See
  [Review generated cases](docs/results.md#review-generated-cases) and
  [Open readable cases and traces](docs/results.md#open-readable-cases-and-traces).
- **Trace tools.** Explain a NeMo Intake trace and convert MLflow and NeMo Gym traces
  to ATIF. See [Inspect an Intake trace](docs/traces.md#inspect-an-intake-trace)
  and [Convert local traces](docs/traces.md#convert-local-traces).
- **Experimental trace-to-environment workflow**, which derives a private Harbor
  or native NeMo Gym task from trace evidence. See
  [Build an evaluation task](docs/traces.md#build-an-evaluation-task).

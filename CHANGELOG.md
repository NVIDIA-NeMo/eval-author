<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Changelog

Notable changes to NeMo Eval Author are recorded here. Eval Author is a research
preview: workflows, skills, and saved artifacts may change between releases.

## 0.2.0

Research-preview release tested with Harbor 0.24.0, NeMo Gym v0.6.0, and NeMo Compass 0.2.1. To install this exact version, clone the `v0.2.0` tag and follow the [manual installation steps](docs/getting-started.md#manual-installation-without-nodejs).

### Added

- HTML and Markdown reports generate an offline `.eval-author/report.html` with Tasks, Runs, Audit, and Settings tabs. Agent-readable Markdown reports write to `.eval-author/report_markdown/` (`tasks.md`, `runs.md`, and `audits.md`). The Tasks tab puts draft tasks first and adds a **Copy path** action. See [Case and run catalog](docs/results.md#case-and-run-catalog).
- Suite improvement journey expands existing NeMo Gym and Harbor suites with persistent state, deterministic conversation rendering, and resume across chats. When unchanged audit findings exist, the entry menu offers to address them and carries selected recommendations into task planning. The flow adds progress checklists, pre-run task review, post-run results review, and follow-through choices. See [Improve your evaluation suite](README.md#improve-your-evaluation-suite).
- First-eval planning offers **Build tasks** or **Build and run tasks** at approval. Task plans select an interaction type (`Single Turn`, `Scripted Multi-step`, or opt-in `User-sim`) and check optional local trajectory saving before agent execution. See [Build your first evaluations](docs/first-evals.md).
- In-chat agent runners connect simple single-turn and conversational agents during first-eval and expansion flows. Every runner writes your agent's trajectory to `agent/trajectory.json` for Harbor's viewer and later audits. Broader integration work hands off a copyable prompt for a separate engineering chat. See [Run and inspect the suite](docs/first-evals.md#run-and-inspect-the-suite).
- Coverage audits ask up front for **Review tasks only** (no traces needed) or **Full review with measured evaluation runs**. Local snapshots compare Current audit, Previous audit, and Change in one table. Eligible audits finish once findings record without a separate approval step. Reports sort findings and verifier advisories from highest to lowest severity, show recommendations in a structured table, reconcile retained verifier-cheat controls (`nemo.eval_author.verifier_cheat_evidence.v3`), and resume from saved checkpoints. See [Audit coverage](docs/existing-evals.md#audit-coverage).
- Verification-integrity checks and the Harbor verifier-cheat panel (`harbor-verifier-cheats-v3`) check saved receipts, required controls, superseded repair manifests, and acceptance claims. Audit and `check-acceptance` require `--integrity`, and retry auditing uses a separate command. See [Verification-integrity checks](docs/determinism-checks.md#verification-integrity-checks).
- Harbor proof regrading regrades stored control and agent runs after a tests-only repair. Use `run --regrade-of` for recorded trials or `record-regrade-inputs` for workspace jobs. Regrade records keep source identities and old and new test digests, while added negative controls run fresh. See [Verification-integrity checks](docs/determinism-checks.md#verification-integrity-checks).
- File-only task search finds Harbor task directories and NeMo Gym candidates using Python's standard library without running repository code. See [Find local tasks without running them](docs/existing-evals.md#find-local-tasks-without-running-them).
- Dev Notes (`docs/dev-notes/`) and a study appendix document Eval Author research on rubrics, reward hacking, and traces.

### Experimental

These workflows and `/labs` prototypes are experimental and not ready for general use.

- User simulation (`eval-author-user-sim`, off by default per suite) authors neutral `user-sim.yaml` scenarios for approved Harbor `User-sim` tasks. It translates each scenario into a native Harbor `run.yaml` and private simulator prompts with a structured customer runner. See [Enable experimental user simulation](docs/first-evals.md#enable-experimental-user-simulation) and [User-simulation scenarios](docs/results.md#user-simulation-scenarios).
- Rubric assessment (`eval-author-rubric`, explicit opt-in only) scores 23 criteria (19 task-level and 4 suite-level) in one table (`results.md`, `results.html`, `assessment.json`), with `METHOD-J1` corroboration qualification beside them. The criteria cover artifact, configuration, and provenance integrity, task contract and scoring authority, and data leakage and forged credit. The [rubric base simulation](docs/determinism-checks.md#rubric-base-simulation) scores a perfect refund task and 26 mutations, optionally with native Harbor panels. See [eval-author-rubric](skills/eval-author-rubric/SKILL.md).
- Metric benchmark and recovery comparisons (`labs/metric-benchmark`) run paired baseline, mutant, and controlled-obstacle Harbor experiments, correlate matched subset scores, and recover separately exported ATIF child traces. A bounded stateful Workplace prototype tests MCP-only tool surfaces, and `labs/case-examples` defines sample task layouts. See [Recovery comparisons](docs/results.md#recovery-comparisons).
- Failure-family clustering (`eval-author-task-create` and `labs/failure-families`) groups labeled trace failures by cause and behavior. It builds resettable regression tasks from representative traces and reports recorded replay and fresh-agent recurrence. See [Find recurring failures across traces](docs/traces.md#find-recurring-failures-across-traces).
- Tool corpus import (`tool_corpus.py import` and `labs/tool-corpus`) collects tool calls from multiple Compass traces into a private, append-only versioned corpus. It records source digests, keeps related traces in fixed development and held-out splits, and deduplicates equivalent calls within each partition. See [Build a tool corpus from many traces](docs/traces.md#build-a-tool-corpus-from-many-traces).

### Changed

- **Breaking:** Ethos skills moved out of the bundled `skills/` directory into three skills (`ethos-orchestrate`, `ethos-explore`, and `ethos-write`) installed from the `nvidia/skills` catalog. Eval Author now installs 10 active skills instead of 11, and all workflows require uppercase `ETHOS.md`. See [Prerequisites](README.md#prerequisites).
- **Breaking:** Harbor minimum version is now 0.24.0. All Harbor-backed skills share one runtime policy and reject older releases before native validators load. User-sim translation rejects target settings that stock ACP adapters ignore, and preflight checks version conflicts for agents selected by import path. See [Runtime prerequisites](skills/eval-author/references/runtime-prerequisites.md).
- **Breaking:** Trace loading runs through one loader (`skills/eval-author/scripts/trace_loading.py`) backed by `nemo-compass` 0.2.1 from PyPI (trace contract v3, Python 3.12 and 3.13). It loads `atif`, `mlflow`, `gym`, `intake`, and `trace` sources and writes `nemo.eval_author.trace_load.v2` receipts. The loader rejects other Compass versions, Git or editable installs, and partially loaded runs. Intake queries the Intake service by workspace and time window with `NMP_ACCESS_TOKEN` instead of reading `nemo intake` CLI exports. See [Load local traces](docs/traces.md#load-local-traces).
- **Breaking:** Audit coverage measurement (`measure.py`) reads ATIF, MLflow, NeMo Gym, and normalized traces through the Compass trace loader, so Harbor is no longer an audit dependency. Coverage files and reports use `nemo.eval_author.audit_coverage.v2` and `nemo.eval_author.audit_coverage_report.v2` with `trace_format: nemo-compass-trace` and `source_kind`. Tool-call evidence cites trace and span IDs.
- **Breaking:** Trace workspaces read Compass `Trace` objects instead of ATIF through `prepare --source <file> --source-kind {atif,mlflow,gym,trace} [--row N] [--trace-id ID]`, which writes `private/canonical.trace.json` and a scrubbed `safe/trace.json`. The safe copy omits media and token IDs, drops source attributes, and pseudonymizes identifiers consistently, and exact replay skips tool calls with redacted or pseudonymized values. Candidates, construction, tool-call fixtures, and evidence audits cite safe-trace turn and span IDs (`evidence_turns`, `trace_turn`, `cutoff_turn_id`, and `{span_id, call_id}`). Load Intake with `trace_loading.py` first, then prepare `traces.normalized.jsonl` with `--source-kind trace`. See [trace sources](skills/eval-author-inspect-trace/references/sources.md).

  | Artifact | Old | New |
  | --- | --- | --- |
  | summary | v2, v3 | v4 |
  | candidate | v2 | v3 |
  | privacy audit | v1 | v2 |
  | tool-call generation | v1 | v2 |
  | product | v4 | v5 |
  | batch (members `{task_id, source, source_kind, row?}`) | v1 | v2 |
  | tool calls, tool-call plan, tool access, call fixtures | v2 | v3 |
  | MCP scenario, schema overrides, evidence audit | v1 | v2 |
  | construction | v2 | v3 |

  Run-input v3, validation v7, tool-access decisions v1, and publication review v1 stay unchanged.
- **Breaking:** Saved task plans require the same design fields across first-eval and expansion, with an `interaction_type` on every task. Regenerate suites with incomplete plans or the former expansion task-row format. Reports show interaction types for both flows and warn when workflow state fails to load. See [First evaluations](docs/results.md#first-evaluations).
- Generated `.eval-author/README.md` sections hold a short suite introduction and report links instead of task, run, and audit tables. Tables move to `.eval-author/report.html` and `.eval-author/report_markdown/` (`tasks.md`, `runs.md`, and `audits.md`), and the next refresh updates existing suites. See [Case and run catalog](docs/results.md#case-and-run-catalog).
- Audit content validation rejects `.eval-author/README.md`, `report.html`, `report_markdown/*`, and legacy `audit-coverage-report.md` as bound evidence (`source_binding`) because publishing an audit rewrites them. Cite underlying tasks, runs, receipts, or measurements in `report-content.json` and drop existing report bindings.
- NeMo Gym closure evidence binds selected rollouts through `trace_load.v2` receipts and normalized traces instead of conversion receipts. See [Native NeMo Gym evidence](skills/eval-author-task-create/references/gym-evidence.md).
- Documentation, prompts, reports, and validation errors use **Verifier** consistently instead of alternating between grader and verifier. Report readers still accept legacy `Grader summary` and `Grading summary` headings.
- Discover and Audit warn when tasks are not in Harbor or NeMo Gym format. Repository references point to `NVIDIA-NeMo/eval-author`, and [CONTRIBUTING.md](CONTRIBUTING.md) welcomes external code contributions.

### Removed

- **Breaking:** Bundled `skills/ethos` skill. Install `ethos-orchestrate`, `ethos-explore`, and `ethos-write` from `nvidia/skills`.
- **Breaking:** ATIF converter skills (`gym-to-atif` and `mlflow-to-atif`), their `nemo.eval_author.gym_to_atif.v1` receipts, `--emit-atif`, and the NeMo Gym `ng-trajectory` CI route. ATIF is now an input format only.
- **Breaking:** Live MLflow tracking server queries. Export traces locally and load the complete export.
- **Breaking:** v1 audit coverage inputs in `report.py`. Re-measure existing traces to produce `nemo.eval_author.audit_coverage.v2` files.
- **Breaking:** Legacy trace workspace paths: `record-validation --allow-aggregate-only` (every proof job needs per-check rows), summary v2/v3, run-input v1/v2/v3 and validation v6 workspaces, `private/workspace.json`, `construction.v1` and `construction.v2`, and historical trace construction imports. Trace workspaces refuse older formats, so run `prepare` in a new task directory. A native first-eval or task-create `construction.v2` contract becomes v3 after you change its schema ID and prepare task evidence again. See [importing existing artifacts](skills/eval-author/references/construction-plan.md#import-existing-artifacts-without-rewriting-evidence).
- Retired `eval-author-adapt` skill directory.

### Security

- Locked dependency updates fix `CVE-2026-40217` (`litellm`), `CVE-2026-126360` (`opentelemetry`), `CVE-2026-0994` (`protobuf`), `CVE-2026-104874` (`multidict`), and `CVE-2026-101918` and `CVE-2026-102275` (`pyjwt`), and raise trust-store floors (`certifi>=2026.10.19` for `GHSA-6q48-6c7w-9gw2`).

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

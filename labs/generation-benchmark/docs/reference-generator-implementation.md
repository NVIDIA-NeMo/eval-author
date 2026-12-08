<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Reference generator implementation

This page specifies the v0 metric and the v0 task generator. The experiment takes any metric and generator command that meets the contracts in [architecture](architecture.md).

v0 points `metric.setup.command` and `metric.score.command` at one executable. The setup invocation passes `--setup`. The score invocation does not.

## Metric setup

`--setup` renders `D` for `tool_calls` into `cases/case-NNNN/metric-setup/output/`. `request.json` names the case's ETHOS and items files. The command copies the ETHOS to `ETHOS.md` in `D`, then runs:

```text
uv run --with pyyaml --with jsonschema skills/eval-author-audit/scripts/audit_spec/generate.py \
  --ethos ETHOS.md --items <items from request.json> \
  --out .eval-author/audit.md --mode replace --items-mode full
```

The command copies those inputs. It does not generate items from ETHOS. Its items file is the case setting `settings.items` in `cases.yml`. Every item has `kind: tool`. `sources[0].path` is `../ETHOS.md`. The command checks the audit it wrote at `.eval-author/audit.md`. It records the digests of ETHOS, the items file, the argv, and `.eval-author/audit.md` in `.eval-author/setup-state.json` under `D`. When the input digests differ from that record, it regenerates the audit, replaces `.eval-author/audit.md`, and rewrites the record. That is the rerun path for an edited ETHOS or items file in the same work root, as [stage 0](stages.md) requires. When the input digests match but the audit's bytes differ from the record, it fails with `metric-setup audit changed; invalidate setup`, because a changed output is a stage error that the user invalidates. This `D` holds the agent's tool items and the audit generated from them, so it carries nothing about `B`. That meets the [no-leak contract](architecture.md#invariants) for `D`.

## Metric command

Without `--setup`, the executable reads the `D` path named in the request, when setup is declared, and `workspace/trials/`. It writes `output/score.json` and `output/audit-coverage-report.json`. Stage 3 stages that output into the generator's workspace under `metric-output/`. It does not write a new audit.

**Measurement.** For each trial whose `agent/trajectory.json` exists, the command measures the tool calls against the audit's items as `agent_under_test` and writes the result under `output/measurements/`. Trials without a trajectory are skipped. `report.py` then aggregates the measurements into the gap report.

**Gap report.** `audit-coverage-report.json` has schema `nemo.eval_author.audit_coverage_report.v2`. `coverage.overall` holds `item_count`, `covered_count`, and `uncovered_count`. The top-level `covered` and `uncovered` lists name the audit's tool items covered or uncovered by any measured trial in the set. `coverage_by_evidence_class.agent_under_test` repeats those lists for the agent under test. The generator reads that bucket's `covered` list as the covered set.

**Score.** `value` is `covered_count / item_count`, the fraction of audit tool items covered. It is null in two cases. `empty_audit` means the audit has no items. `no_measured_trials` means no trial had a trajectory. In the second case the command writes the null score and then exits 2, which is a stage error at stage 1.

**Score output.** The reference declares `score.output` as `generation_benchmark.reference_metric:ToolCallsScoreOutput`. That type extends `ScoreOutput` and loads the gap report, so the orchestrator checks the report's schema before `G` runs.

## Generator

The entry point is `labs/generation-benchmark/eval_author_generation.py`. It
starts a Harbor sidecar and a container, waits for the container, and stops
both before it exits. The container runs `eval-author-task-create`. The sidecar
runs the Harbor trials that container requests. The orchestrator does not
configure either process. On timeout it signals this implementation's process
group.

The container name is
`eval-gen-case-NNNN-<subset-dir>-<first 12 hex of the request digest>`.
After every exit the entry point runs `docker rm -f` on that name.

## Image

The image is built from `--base-image` (default `python:3.12-slim`). It copies
`skills/eval-author`, `skills/eval-author-audit`,
`skills/eval-author-task-create`, and `skills/eval-author-environment`, and
`labs/generation-benchmark/generator/harbor_shim.py`. It sets the label
`org.nvidia.eval-author.generator-source-sha256` to the `glob` digest of those
five paths. The experiment's `generation.digest` uses `method: command` and runs
`python3 -m generator.source_digest`. That command checks the image (below) and
prints the `glob` digest of the four trees and the shim. The lock pins the sha256
of that output, so the lock value is not the bare label.
The build warms the uv cache for
every inline-metadata script and `--with-requirements` file those skills
invoke, then sets `UV_OFFLINE=1`. A missing package is an image-build bug.
The image installs Harbor 0.24.0 at `/opt/harbor-real`, off `PATH`, and the
shim first on `PATH`. It installs Codex CLI (`@openai/codex`, pinned by `CODEX_VERSION`
in the Dockerfile) with Debian's Node.js, and it runs as the non-root `generator`
user (uid 10001).

`generation.settings.image_id` (`sha256:<64 hex>`) is required. The launcher checks it on the host before it starts the container, since the container has no Docker socket. The `generation.digest` command checks it during `sign-generation`: `docker image inspect` must report that id, and the image's source label must equal the skill-tree digest. A missing or stale image fails signing, so the fix is to rebuild, then run `sign-generation` again. The launcher repeats the check on the host before it starts the container, and a mismatch writes `image_mismatch` to `response.json` and exits 2. No container starts. `image_id` is part of `generation.settings`, so it is in `configuration_sha256`.

## Settings

The contract leaves `generation.settings` freeform. This implementation uses:

```yaml
settings:
  image_id: sha256:<64 hex>
  prompt:
    path: prompt.md
  operator_answers:
    path: operator-answers.yaml
  entrypoint: [python3, /opt/generation/entrypoint.py]
  agent_argv: [codex, exec, --json, --skip-git-repo-check, -s, danger-full-access, -C, /workspace, -]
  provider_env: [CODEX_API_KEY]
  network: default                    # or internal
```

`prompt` and `operator_answers` are file references, so the lock pins them and a changed file reruns generation. The launcher reads both paths on the host and mounts them read-only in the container at `/mounts/prompt.md` and `/mounts/operator-answers.yaml`. `entrypoint` is the container entrypoint. `agent_argv` is the coding agent's argv. `provider_env` names the host variables passed into the container. `network` is `default` or `internal`.

## Operator answers

`operator-answers.yaml` has schema `nemo.eval_author.generation_operator_answers.v1`. It is the headless stand-in for the operator's answers to the `expand` journey's prerequisite and scope questions. The reference implementation does not verify its values, and it cannot supply the user's post-run acceptance decision, which `expand` still requires. Task-create's procedure depends on journey state, and this file is the only documented route to seed it without an operator. The skill has no headless mode yet.

```yaml
schema: nemo.eval_author.generation_operator_answers.v1
ethos_confirmation:
  source: <text>
  validation: <text>
journey_update:
  prerequisites:
    code_access: {status: confirmed, source: <text>}
    file_writes: {status: confirmed, source: <text>}
    command_execution: {status: confirmed, source: <text>}
    skills: {status: confirmed, source: <text>}
    ethos_skills: {status: confirmed, source: <text>}
    environment: {status: confirmed, source: <text>}
    services: {status: confirmed, source: <text>}
    data: {status: confirmed, source: <text>}
    agent_connection: {status: confirmed, source: <text>}
    model_credentials: {status: confirmed, source: <text>}
  scopes:
    expand:
      request: <text>
      corpus: {source: .eval-author/audit-coverage-report.json}
      priorities: <text>
      cost_constraints: <text>
      examples_per_behavior: 1
      variations_and_difficulty: <text>
      scenarios: {positive: <text>, negative: <text>}
      expected_outcomes: <text>          # verifier grades the task outcome, not the tool call
      attempts_per_task: 2
      pilot_or_expansion: pilot
      authorizations:
        docker: true
        harbor: true
        real_agent_runs: true
        model_calls: true
      decision_source: <text>
      confirmed: true
      needs_review: false
  journey_status: {expand: in_progress}
  blockers: []
  pending_question: null
  next_handoff: eval-author-task-create
authorizations:
  docker: true
  harbor: true
  real_agent_runs: true
  model_calls: true
```

The entrypoint rejects a mismatch between the two copies, as step 2 describes. Both copies are mounted in the container.

## Launcher

The launcher runs on the host.

1. Check the image, as above.
2. Start the sidecar with a new 32-byte token. It binds `127.0.0.1` on macOS
   and the Docker bridge gateway on Linux, on a free port. A failed start
   writes `adapter_failed` and exits 2.
3. Run the container. Mount the staged workspace read-only at `/input` and
   the output directory read-write at `/output`. Mount `request.json`
   read-only at `/request.json`, outside the workspace. Mount the prompt and
   operator answers named in `generation.settings` read-only at
   `/mounts/prompt.md` and `/mounts/operator-answers.yaml`. Pass the sidecar
   URL, the token, and the provider variables named in `generation.settings`.
   Mount nothing else: no repository and no Docker socket.
4. On SIGTERM, stop the container within 30 seconds, stop the sidecar, and
   exit 143.

## Container layout

```text
/input/                                   # read-only mount of the staged workspace
/request.json                             # read-only; not under /workspace
/workspace/                               # entrypoint copy of /input
  ETHOS.md
  .eval-author/audit.md                   # copied from metric-setup/.eval-author/audit.md; sources[0].path == ../ETHOS.md
  .eval-author/jobs/baseline/<task_id>/   # H(Bᵢ), copied from trials/<task_id>/
  metric-setup/                           # D, from the staged workspace
  metric-output/                          # M(Bᵢ) output, from the staged workspace
  trials/<task_id>/                       # H(Bᵢ), from the staged workspace
  tasks/<task_id>/                        # Bᵢ
  agent/                                  # A's source, after excludes; absent if A has none
  .eval-author/.working/environments/<agent-slug>/   # built by the first tool's task-create; kept across restores
/mounts/prompt.md                         # read-only; the reference prompt named in settings
/mounts/operator-answers.yaml             # read-only; the operator answers named in settings
/output/                                  # the container writes here
/logs/                                    # attempt logs, under /output/logs
```

The launcher mounts nothing from the host measurement tree. The staged
workspace already holds `Bᵢ` under `tasks/`, `H(Bᵢ)` under `trials/`, `D` under
`metric-setup/`, and the stage 2 metric output under `metric-output/`. The
entrypoint copies `/input` to `/workspace`, copies each `trials/<task_id>/` to
`.eval-author/jobs/baseline/<task_id>/`, copies the audit from
`metric-setup/.eval-author/audit.md` to `.eval-author/audit.md`, and reads the
gap report from `metric-output/`. `measure.py` and `report.py` remeasure `Bᵢ`
for task-create. The host
score stays the stage 2 score. Before authoring, this implementation checks
`baseline-report.json` against the gap report's covered set.

## Sidecar

The sidecar is a host process. The launcher starts it for one run. It serves the Harbor trials the container starts, one job at a time. A second submission waits until that job finishes.

One random token authenticates the run, in the `Authorization` header. The
launcher revokes it when the run ends. A sidecar restart fails the run. The
subset becomes `unavailable`. A rerun deletes that subset's directory and
starts fresh.

| Endpoint | Purpose |
| --- | --- |
| `POST /jobs` | One task bundle tar plus `X-Harbor-Job` JSON `{name, kind?, agent, model?, client_task_path, client_trials_dir}`. `kind` is `trial` (default) or `job`. For `generation_controls:ScriptControl`, the tar body also carries a top-level `.control_script` regular-file member with the wrong-answer script bytes. A `config` or `control_script` JSON field is rejected. Returns when the job is queued |
| `GET /jobs/{name}` | Status and exit code |
| `GET /jobs/{name}/artifacts` | The trial directory, with agent environment values and kwargs removed and secrets/host paths redacted |

`POST /jobs` is idempotent on the token and `name` when the bundle digest
matches. The same name and the same digest return the existing job. A
different digest for that name is rejected. The shim writes into
`<trials_dir>/<trial_name>/`, which the client has already created, so a
repeated submit with the same digest must not write that directory again.

The sidecar checksums each bundle with the Harbor it checked at startup. The
job request does not include a Harbor version.

**Agents.** `agent` must be `A`'s `agent_bundle_id`, `oracle`, `nop`, or
`generation_controls:ScriptControl`. That class is code in this
implementation, imported on the host. The container writes the wrong answer as
a nonempty regular script at `<task-dir>/private/incorrect.sh` (flat mode) or
`<task-dir>/../private/incorrect.sh` (workspace mode, when `<task-dir>` is named
`task` and `<task-dir>/private/incorrect.sh` is absent). The shim reads that
file and appends its raw bytes to the `POST /jobs` tar body as a top-level
`.control_script` regular-file member outside `<task-dir>/`. The bundle keeps
its original files and checksum unchanged, and the sidecar never runs anything
from `private/`. The sidecar rejects `.control_script` with any other agent,
rejects non-regular or duplicate `.control_script` members, and rejects a
ScriptControl job without one or with an empty one.
Inside the disposable trial container (the same environment where `solve.sh`
runs), `ScriptControl` uploads the script to `/tmp/incorrect.sh`,
runs `bash /tmp/incorrect.sh`, and captures output to `/logs/agent/script-control.txt`.
The script may exercise the task workspace to produce a plausible wrong answer
and exit 0, without touching `/tests` or `/logs/verifier`, so grading completes
without an exception and assigns reward 0. The container's Python is never
imported on the host. An arbitrary `-a` is rejected before Harbor starts, because
Harbor would load that class in the sidecar process. `A`'s model and trial
config come from `agent.yml`. A supplied model that differs is rejected, and a
`config` field is not accepted.

The prompt names `generation_controls:ScriptControl` and `private/incorrect.sh`.
The coding agent passes `generation_controls:ScriptControl` as `-a` (and as
`--control-agent`, with `private/incorrect.sh` as `--control-source`, when using
workspace-mode `task_evidence.py`). `task_evidence.py` checks the path and the
sha256. It does not import the class.

**Bundle validation.** The sidecar rejects a bundle that contains any of:

- a docker-compose file in `environment/`, `tests/`, or `steps/<step>/tests/` (`docker-compose*.yaml` or `.yml`, or `compose.yaml` or `.yml`, any case)
- a `${…}` template in `[environment].env`, `[verifier]`, `[solution]`, or any
  `[[steps]]` entry of `task.toml`
- `mcp_servers`
- a prebuilt `docker_image`, including in a verifier environment
- the session token

Stage 4 repeats these bundle checks and records a failure. Refer to
[stage 4](stages.md#stage-4-run-and-measure). The sidecar does not accept a host
path or a shell command as a job field. Validation may reject a bundle. It
does not rewrite or strip files.

**Trial directory.** The shim returns a directory with these properties. Path
rewriting is optional.

- The trial runs on the bundle's full file set, with the same names and bytes,
  including dotfiles.
- The shim writes into `<trials_dir>/<trial_name>/`, which the client has
  already created, including `agent/` for an agent run.
- Every edit finishes before the shim exits. Task-create hashes `result.json`
  and `trajectory.json` at that moment.
- Scrubbing strips `env` and `kwargs` under `agent`, `agents`, and `user_agent`
  in JSON artifacts and redacts secret values and host paths across all regular
  files (including non-UTF-8 and binary files), while preserving `config.job_id`,
  `verifier_environment_mode`, `started_at`, `finished_at`, `agent_info`,
  `step_results`, and other non-secret trial metadata in `result.json`.

Harbor runs with the agent's own environment and nothing else from the sidecar
process. The bundle tar's top directory is the basename of the task path the
client used. The sidecar unpacks it under that same name.

## Shim

The shim is part of this image. It is not part of the generator contract.
Task-create calls the `harbor` executable. A different generator does not use
the shim.

The shim is tested against Harbor 0.24.0 and refuses to run when the installed
Harbor is a different version.

| Command | Behavior |
| --- | --- |
| `harbor trial start -p <task> -a <agent> --trial-name <n> --trials-dir <d>` | Tar the task under its basename, `POST /jobs` as a trial named `<n>`, block until it finishes, unpack the artifacts into `<d>/<n>/`, and exit with Harbor's code. For `-a generation_controls:ScriptControl`, also append `<task>/private/incorrect.sh` (or `<task>/../private/incorrect.sh` when `<task>` is named `task` in workspace mode) as the top-level `.control_script` tar member |
| `harbor run -p <task> -a <agent> --jobs-dir <d> --job-name <n>` | The same, as a job, unpacked into `<d>/<n>/` |
| `harbor task init` and other subcommands that need no Docker | Pass through to `/opt/harbor-real/bin/harbor` |
| `harbor view` and any other subcommand that needs Docker or a server | Exit non-zero with a message that names the sidecar |

The shim accepts `-p`/`--path`, `-a`/`--agent`, `--trial-name`, `--trials-dir`,
`--job-name`, and `-o`/`--jobs-dir`. It forwards `-m`/`--model`, and the sidecar
checks that value against `agent.yml`. `-c`/`--config` is not supported; the shim
exits immediately with that message. Any other flag is rejected before submission.
That covers host-escape flags (`--mounts`, `--mounts-json`,
`--extra-docker-compose`, `--allow-environment-host`, `--allow-agent-host`)
and `--ae`/`--agent-kwarg`. `-a` must be `A`, `oracle`, `nop`, or
`generation_controls:ScriptControl`.

`trial start` and `run` block until the job finishes. The shim has no deadline of its own. A job that never finishes ends when the generator timeout stops the container (launcher step 4). A user who needs a shorter per-job limit can add one here.

A bare `harbor` always reaches the shim. Python imports are unaffected. The
scripts inside the container import `harbor.models.task.task.Task` for
checksums. That import needs no Docker. The coding agent runs
`task_evidence.py` with `/opt/harbor-real/bin/python`.

## Entrypoint

The entrypoint runs inside the container, in this order.

1. Copy `/input` to `/workspace`. Delete a copied journey state and its lock
   if they were in the workspace. Journey state binds the absolute repository
   path, so a host copy makes `init` fail.
2. Seed journey state with `journey_state.py` inside the container. Run
   `locate_runtime.py` so `python` and `runtime` are `verified`. Apply
   `--journey expand`. `/mounts/operator-answers.yaml` supplies the ETHOS confirmation
   and the `journey_update` payload. The payload's `authorizations` must match the
   file's top-level `authorizations`. A mismatch writes `authorizations_mismatch` to
   `response.json` and exits 2. The prompt quotes the top-level copy.
3. Run `measure.py` and `report.py` on the copied `H(Bᵢ)` trials. Write
   `.eval-author/audit-coverage-report.json` and copy it to
   `/output/baseline-report.json`. Compare its covered set with the covered set
   in the stage 2 gap report, `/workspace/metric-output/audit-coverage-report.json`.
   The request carries no covered set. When the two differ, write
   `baseline_measurement_mismatch` and exit 3.
4. Run `task_pipeline.py select` on that report. Actionable tools are sorted
   by name and truncated to `max_gaps` when that field is set. Snapshot
   `.eval-author/`.
5. For each tool, fill the prompt from `/mounts/prompt.md` and run the coding
   agent with it on stdin and cwd `/workspace`. The prompt names `generation_controls:ScriptControl` and tells the agent to
   write the wrong answer at `private/incorrect.sh`, pass
   `generation_controls:ScriptControl` as `-a` (and `--control-agent`), and pass
   `private/incorrect.sh` as `--control-source`. The agent's argv is `generation.settings.agent_argv`.
   For Codex that is
   `codex exec --json --skip-git-repo-check -s danger-full-access -C /workspace -`.
   `workspace-write` would block the shim's calls to the sidecar. The
   container is already the sandbox.
   Then, before restoring the snapshot for the next tool, copy `.eval-author/tasks/<slug>/` to `/output/tasks/<slug>/` when task-create's technical acceptance recheck
   passes, and append the tool's attempt line to `logs/attempts.jsonl`. Each
   attempt line includes the journey's `pending_question`. The restore deletes
   the task directory and its acceptance record, so no later step can copy them. The restore keeps the environment kit at `.eval-author/.working/environments/<agent-slug>/`. The first tool's task-create builds that kit with `eval-author-environment`, and later tools reuse it, so each tool does not rebuild it. Headless runs never record
   **Accepted**, because `expand` requires a user decision after the run. A copied
   task therefore stays **Draft**. This copy rule is this implementation's. Stage 4
   receives every directory under `output/tasks/`.
6. Write `/output/response.json` and exit 0.

## Network

The container uses Docker's default network and reaches the model provider
directly. `settings.network: internal` fails with
`internal network requires the relay (Q1)` until the relay exists.

The relay is the network for a case whose tasks or repository can be fetched
from the network. The container then runs on an internal network whose only
extra peer forwards to the sidecar and to the provider addresses pinned for
that run. Trial containers the sidecar starts have open egress. Restricting
that egress is part of the same later work.

The provider variables named in `generation.settings` are the only host
credentials that enter the container. `A`'s model credentials stay on the host.
The sidecar runs `A`'s trials.

<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# run_evals.py

Run each prepared case’s baseline and mutants against its Harbor task inventory.

## Usage

```bash
uv run python labs/metric-benchmark/run_evals.py \
  --cases cases.yml --execution execution.yml --run-id trial-1 --output private-run
```

Supply `--cases` for case definitions, `--execution` for Harbor settings, `--run-id` for this execution's
identifier, and `--output` for the experiment results directory. Run from the
repository root after `uv sync --locked`; the default execution environment
requires Docker. Prepared agents may have additional runtime or credential
requirements defined by their benchmark bundle.

The cases file references manifests supplying the agents and tasks. Execution
settings do not reference cases or analysis. All inputs require SHA pins by default;
add `--allow-unsigned` while iterating to permit missing pins, while still
verifying any supplied pins.

## OpenSandbox execution

Harbor supports remote OpenSandbox task environments with the existing
`local_harbor` backend. The experiment coordinator stays on the machine running
this command; Harbor creates a separate remote sandbox for each agent/task trial,
runs the agent and verifier there, and collects results. Inference credentials
and model settings remain part of the prepared agent configuration.

Use the [OpenSandbox execution settings](../examples/opensandbox/execution.yml)
and supply the endpoint and credential in the coordinator's environment:

```bash
export OPENSANDBOX_DOMAIN="https://opensandbox.example.com"
export OPENSANDBOX_API_KEY="<your-api-key>"

uv run --locked --with 'harbor[opensandbox]==0.24.0' --with 'opensandbox==1.3.0' \
  python labs/metric-benchmark/run_evals.py \
  --cases cases.yml \
  --execution labs/metric-benchmark/examples/opensandbox/execution.yml \
  --run-id opensandbox-1 --output private-opensandbox-run
```

The `--with` options supply Harbor's optional OpenSandbox SDK at the tested
version. Keep credentials out of execution YAML and committed files. The endpoint must present a TLS
certificate trusted by the coordinator. Server proxy mode routes sandbox traffic
through that endpoint, so the coordinator does not need direct access to sandbox
addresses. In SDK 1.3.0, server proxy mode is deprecated and receives only security
and bug fixes; prefer an ingress gateway for new deployments. This example uses
proxy mode for services that still require it.

Each task must specify `environment.docker_image` in its `task.toml`, with an image accessible to the OpenSandbox service; Harbor does not build the
task's Dockerfile for this backend. Commands use the task's `environment.workdir`
or the image's WORKDIR. Set `workdir = "/app"` under `[environment]` in `task.toml`
when the task expects `/app`, and ensure that directory exists in the image.
The example uses the SDK's default sandbox entrypoint.

For the full metric pipeline, pass this execution file to
[`create_benchmark_config.py`](create-benchmark-config.md) with your prepared
benchmark source. Then run `run_experiment.py` with the same environment variables
and `uv run --locked --with 'harbor[opensandbox]==0.24.0' --with 'opensandbox==1.3.0'`
prefix. Generate a new bundle instead of editing an execution file whose SHA is already pinned.

## Baseline-only execution

Use the same agent manifest with `baseline: ...` and an explicit `mutants: []`
to run only the baseline, with normal validation, receipts and completed-job reuse.
`run_experiment.py`, `compute_mutant_scores.py`, and `compute_coverage.py` still
require at least one mutant.
Execution needs no analysis configuration. Without a full experiment bundle for
[SHA signing](sha-sign.md), supply pins on all input references yourself or use
`--allow-unsigned` while iterating.

## Execution and outputs

The loop follows case order, then baseline and mutant order. Each job runs the
whole task inventory with `n_attempts` set to the case's `repetitions` (default 1),
with retries disabled and configured task concurrency. See the
[case configuration example](benchmark-format.md#cases-casesyml).
Outputs are indexed by case ID in `execution.json`:

```text
private-run/
  execution-inputs.json
  execution.json
  cases/case-0000/execution-results/
    results.json
    agents/agent-0000/
      request.json
      native-request.json
      receipt.json
      run-0001/                 # Intact native Harbor job
        result.json
        config.json
        lock.json
        task-name__suffix/      # Native trial, indexed using metadata
          result.json
          agent/
          verifier/
```

Numeric folder aliases are stable within a definition. The index carries actual
case, agent, task and run identities. Each case index has `run_id` from
`--run-id`, a `task_inventory` array, and an `execution_results` array. Each observation retains all native reward metrics and has an
`agent_run_id` for its agent’s job; `native_results_path` locates the trial evidence.
Within each task, the collector assigns repetition numbers starting at 1, in sorted
native trial-directory order, never by reward or completion time. These numbers
identify retained samples.
Collection requires exactly the configured number of trials for every task.
See the [results format](results-format.md) for the complete contract.
No model or private service is involved in
the orchestration itself. Prepared agents may call models when executed.

## Reusing completed work

Rerunning the command verifies completed job receipts and skips those jobs.
Completed outputs and prepared inputs can be moved together. Reuse currently
requires the execution inputs, effective execution settings, and run ID to match.
Analysis settings, subsets, descriptions, and experiment revision may change
without invalidating completed jobs.
With `--allow-unsigned`, the runner hashes inputs without pins when computing this identity, so editing an
unsigned bundle also requires a fresh output directory. This does not sign or
rewrite the prepared manifests. The retained
`native-request.json` records effective Harbor settings and exact original task
paths for collecting saved trials; collection does not guess identities from
path suffixes. Harbor version remains pinned. Native evidence is never rewritten.
This supports collection/reuse of completed jobs, not migration of an active
Harbor job. Older draft output formats require explicit conversion before reuse;
the runner does not rewrite their requests or receipts.
Changed evidence requires a new output directory. Do not run two writers against
the same output directory.

## Interrupted jobs

If execution stopped between jobs, rerun the original command. If a native Harbor
job is incomplete, complete that job first with Harbor's resume command, using
its original input and output locations. For example:

```bash
uv run --locked harbor jobs resume --job-path \
  private-run/cases/case-0000/execution-results/agents/agent-0001/run-0001
```

Replace the path with the interrupted job's directory, then rerun `run_evals.py`
with the original arguments. Harbor reuses completed trials and reruns unfinished
trials; its default resume behavior removes and reruns cancelled trials. Do not
resume a completed job that this runner has already sealed with a receipt, since
changing its evidence makes reuse fail.

## Recovery comparisons

Compare an agent on a baseline task and on the same task with one controlled
obstacle. Scenario definitions and qualification steps are in the
[shared scenario procedure](../../../skills/eval-author/references/recovery-perturbations.md).

Run the scripted control panel from the repository root:

```bash
uv run --locked python labs/metric-benchmark/recovery_trials.py \
  --target naive --repetitions 3 --output .eval-author/recovery-controls
uv run --locked python labs/metric-benchmark/recovery_trials.py \
  --verify --output .eval-author/recovery-controls
```

The runner first runs the reference strategy on both arms of each comparison.
It stops if the reference fails. It then runs the deliberately incomplete
`naive` strategy. Use `--target reference` to repeat the reference strategy
instead. Both targets are scripted controls. They are not model runs or
Harbor-native evidence.

The output directory keeps every trial record and `difficulty-matrix.json`.
The matrix lists paired outcomes, whether each perturbation reached the target,
and whether the intended failure occurred. The runner does not change rubric
scores. `--verify` replays each retained trial and rejects edited records or
totals.

Select the panel with `--scenario ID` and `--task invoice-total` or
`--task stock-total`. Repeat either option to select several values.
`--catalog FILE` loads a reviewed scenario catalog, for example one with higher
severities. Use a new output directory for every run. The runner does not
support scenario combinations.

### External agents

Select an approved decision adapter with `--target external`,
`--target-identity NAME`, and `--command '["python", "/path/to/adapter.py"]'`.
The runner starts a new adapter process for each decision. It sends one JSON
object on stdin with the task instruction, tool schemas, full tool history, and
remaining tool allowance. The adapter returns
`{"tool":"search_records","arguments":{"page":1}}` or `{"finish":true}`.

The runner owns the environment and grading. The adapter must use only the
supplied information and keep its own model identity and usage receipts.
Process separation on the host is not a security sandbox.

Set `--max-tool-calls`, `--max-turns`, and `--wall-seconds` for every study.
Each tool action or explicit finish uses one decision turn, for scripted
controls too. A tool call beyond `--max-tool-calls` ends the trial as budget
exhaustion, not as an agent decision to stop.

`--max-response-bytes` limits each adapter response, stdout and stderr
together, and defaults to 4 MiB. On timeout, the runner ends the adapter's
process group. It cannot end a process that detached on purpose. The runner
has no provider-token cap.

An adapter or provider error is an execution error, not an agent failure. The
runner keeps that trial, records the adapter's error category when it reports
one, and stops the remaining queue. It then writes `interrupted.json`, which
names the failed trial, and does not write `difficulty-matrix.json`. `--verify`
on an interrupted run checks the failed trial and then exits nonzero with the
trial path. Fix the cause and collect a new run in a new output directory.

### NVIDIA adapter

`labs/metric-benchmark/nvidia_recovery_adapter.py` calls only
`https://inference-api.nvidia.com/v1`. Set `NVIDIA_RECOVERY_API_KEY` in the
shell that runs the panel. The adapter offers the model only the scenario tools.
The model has no shell or filesystem access. Each receipt keeps the request,
model identity, token usage, and assistant response. The adapter refuses to run
when `OPENAI_BASE_URL`, `OPENAI_CUSTOM_HEADERS`, or `OPENAI_LOG` is set, because
the OpenAI SDK would apply them to NVIDIA requests.

```bash
PYTHONDONTWRITEBYTECODE=1 \
uv run --locked python labs/metric-benchmark/recovery_trials.py \
  --target external --target-identity nvidia-gpt-6.1-sol \
  --command '["python", "labs/metric-benchmark/nvidia_recovery_adapter.py", "--model", "azure/openai/gpt-6.1-sol"]' \
  --task invoice-total --repetitions 3 --max-tool-calls 24 \
  --max-turns 25 --wall-seconds 300 --output .eval-author/recovery-nvidia
```

The adapter caps each completion at 2,048 tokens. It reports actual usage but
has no total token cap. Each request has a 60-second deadline inside the trial
deadline. The adapter makes no automatic retries and does not follow redirects.
Tool arguments must match their schema types exactly. For example, `1.0` is
rejected where the schema requires an integer.

## Python library

`execute_benchmark(loaded_execution, run_id, output)` runs the same stage as the
CLI and returns the experiment manifest. Obtain `loaded_execution` with
[`load_execution`](tools.md#reading-benchmarks). A future NeMo Helix implementation
can produce the same [results contract](results-format.md).

## Local smoke test

The optional `METRIC_BENCHMARK_DOCKER_TEST=1` execution test runs nine local
Oracle/NOP trials and checks CLI-to-library resume. It requires Docker and the
`python:3.12-slim` image; it does not call a model or a benchmark service.

## Repair observations without copying traces

Import a completed native Harbor campaign once (including OpenSandbox results):

```bash
uv run --locked python labs/metric-benchmark/repair_results.py \
  --cases /absolute/path/prepared/cases.yml \
  --source /absolute/path/completed-results \
  --store /absolute/path/attempt-records \
  --output /absolute/path/cohort-1
```

Each agent × task × repetition is one observation, with attempts numbered 1…N.
Native traces stay where collected. The store contains immutable, hashed attempt
records; the cohort contains a flat selection and the ordinary results index.
No trace tree is recreated, and later cohorts do not reference earlier cohorts.

Repair becomes possible after another native attempt has finished. Use the
existing execution backend to collect it, then describe it in `repair-plan.json`:

```json
{
  "additions": [{
    "case_id": "my-case",
    "evaluation_id": "existing-evaluation-id",
    "native_path": "/absolute/path/new-harbor-trial"
  }]
}
```

Append those attempts and publish a new selection:

```bash
uv run --locked python labs/metric-benchmark/repair_results.py \
  --cases /absolute/path/prepared/cases.yml \
  --source /absolute/path/cohort-1 \
  --plan repair-plan.json \
  --output /absolute/path/cohort-2
```

The earliest successful attempt with an available reward remains selected,
including zero and negative rewards. An unsuccessful replacement remains in
history; it does not displace a valid result. Multiple additions for one
observation are numbered in plan order. Missing observations must already be
accounted for in the initial matrix.

For a result found invalid after collection, add an `invalidations` entry with
`case_id`, `attempt_id` (from `selection.json`), `reason`, and `evidence` containing
an absolute `path` and its `sha256` input digest. The assessment and its evidence
are retained; the next admissible attempt is selected. If none exists, the
observation remains unavailable. Do not invalidate a result merely because its
reward is low. Native identity, task checksum, agent configuration, and execution
settings must still match; changed experimental conditions require a new experiment.

Use the new cohort as `--results-root` for validation, scoring, and coverage.
Keep output/report directories outside retained evidence. Output must be new;
failed validation does not publish a cohort, though unselected immutable records
may remain in the store. Perform repairs serially against the latest cohort;
this command does not coordinate concurrent writers or merge divergent histories.
It assembles already-collected attempts, not scheduling or launching retries.
See the [retention contract](results-format.md#native-attempts-and-selections).

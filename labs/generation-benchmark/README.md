<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Generation benchmark

**How much of a subset's metric gap can a task generator close?**

The benchmark runs case examples for one generator command and one metric scoring command. A case is one eval agent, one task inventory, and that case's predefined subsets. Each case reports `Rᵢ` for its subsets, then the median of the defined values. [Architecture](docs/architecture.md#cases) defines a case.

## Documentation

- [Architecture](docs/architecture.md) defines the flow and the contracts.
- [Stages](docs/stages.md) defines the stage contract.
- [Benchmark format](docs/benchmark-format.md) defines the YAML configs.

## Getting started

Stages 0-5 run from the repository root. The runner checks the lock, runs metric setup, scores the full task set (`M(B)`), scores each subset (`M(Bᵢ)`), runs `generation.command` for subsets with a positive gap, runs and measures the generated tasks (`M(Bᵢ⁺)`), and writes the stage 5 analysis. It prints a JSON summary.

The example is `labs/generation-benchmark/examples/smoke_experiment`. It needs a running Docker daemon. Harbor 0.24.0 comes from the locked environment.

Check the lock:

```bash
uv run --locked labs/generation-benchmark/tools/sign-generation \
  labs/generation-benchmark/examples/smoke_experiment/generation-experiment.yml --check
```

Run the example:

```bash
uv run --locked python labs/generation-benchmark/run_generation_experiment.py \
  --benchmark labs/generation-benchmark/examples/smoke_experiment/generation-experiment.yml \
  --run-id smoke-1 \
  --work-root /tmp/gen-smoke-1
```

`--case smoke_case` limits the run to that case. `--max-gaps N` records a per-subset gap cap on each generation request. Reuse the same `--run-id` and `--work-root` to skip stages whose receipts still match. `--invalidate-stage` accepts `setup`, `baseline`, `subsets`, `generate`, `measure`, or `analysis`. Repeat the flag to invalidate more than one stage (`--invalidate-stage analysis` cannot be combined with `--case`).

A successful run reports `cases.smoke_case.m_full.value` of `1.0`, subset `s1` baseline `0.5`, generated task `cover-gamma` in stage 3, and the stage 5 `analysis` block. Stage outputs (`metric-setup/`, `execution/`, `metric-full/`, `metric-subsets/`, `generation/`, `execution-gen/`, `metric-plus/`, and `generation-analysis.json`) are under `<work-root>/cases/case-0000/`.

After a pinned input changes, rewrite the lock:

```bash
uv run --locked labs/generation-benchmark/tools/sign-generation \
  labs/generation-benchmark/examples/smoke_experiment/generation-experiment.yml --resign
```

## Reference implementation

The reference generator image installs Codex CLI as its coding agent and runs as a non-root user; see the [Dockerfile](generator/Dockerfile).

The experiment takes a metric and a generator command. The metric names a score command and an optional setup command. v0 supplies both in the [reference generator implementation](docs/reference-generator-implementation.md).

To run the reference generator on the smoke experiment, with a scripted driver in place of the coding agent:

```bash
uv run --locked python labs/generation-benchmark/generator/build.py
# Set generation.settings.image_id in examples/smoke_experiment/generation-experiment-reference.yml to the printed id.
uv run --locked labs/generation-benchmark/tools/sign-generation \
  labs/generation-benchmark/examples/smoke_experiment/generation-experiment-reference.yml --resign
uv run --locked python labs/generation-benchmark/run_generation_experiment.py \
  --benchmark labs/generation-benchmark/examples/smoke_experiment/generation-experiment-reference.yml \
  --run-id smoke-ref-1 --work-root /tmp/gen-smoke-ref
```

After you edit the four skill trees or the code the image copies to `/opt/generation/`, rebuild the image, update `image_id`, and re-sign.

## Formal models

[FizzBee](https://fizzbee.io) models in `formal/` check the launcher's signal handling and cleanup, the shim-to-sidecar protocol, the sidecar's concurrent submissions and shutdown, and the entrypoint's attempt loop. Each file's header lists the command to run it and the flag that restores the behavior it caught.

## Roadmap

Details are in [deferred](docs/architecture.md#deferred).

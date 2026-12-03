<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Simulated failure-family study

This lab runs the [failure-family workflow](../../docs/traces.md#find-recurring-failures-across-traces)
end to end without a model, so you can check every step and its numbers.

```bash
uv run --locked python labs/failure-families/run_simulation.py --out .eval-author/.working/failure-families/simulation
```

The run takes a few seconds and is deterministic. Use a new output directory for each run. Read the result in `.eval-author/.working/failure-families/simulation/report.md`.

## What is simulated

Everything in `order_world.py` is synthetic. A small order desk has three tools
(`lookup_item`, `check_stock`, `place_order`) and a five-item catalog. Scripted
policies stand in for agents. One fault switch makes the order service return 503.

The script builds a 61-trace corpus by running those policies and grading each
run with the task's verifier. Three corpus traces get an `invalid` grade on
purpose, to stand in for a broken verifier. The fresh-agent trials pick a policy
at random for each run, at fixed rates, from a seeded generator.

## What is real

The corpus is written as ATIF and loaded through the pinned NeMo Compass loader.
Clustering, signature matching, recurrence, intervals and status decisions run
through the same `failure_families.py` commands that a real cohort uses.

## Result

| Family | Cause | Corpus traces | Fresh recurrence | Status |
|---|---|---|---|---|
| Places an order without checking stock | agent error | 7 | 19/40 | reproduced |
| Repeats an invalid SKU lookup | agent error | 6 | 16/40 | reproduced |
| Answers without looking the item up | agent error | 5 | 8/40 | reproduced |
| Order service returns 503 | tool or service failure | 4 | not run | missing evidence |
| Correct answer graded as wrong | invalid evaluation | 3 | not run | missing evidence |
| Wrong answer format, no tool signal | unknown | 3 | not run | missing evidence |

Each reproduced family passed three controls. The verifier rejected the known
failure for the intended reason and passed a corrected solution and a valid
alternative. Replay of the representative trace failed in all three cases.
Minimization reduced each catalog to the one item the failure needs.

The answer-without-lookup family shows why recurrence needs both conditions. The
fresh-trial rate for the failing policy was 30%, but some runs used
`check_stock` instead of `lookup_item`. Those runs match the family's
behavior but pass the verifier, so they do not count.

## Limits

The policies are scripted, so the recurrence rates measure the simulation's
own mixtures, not any agent. A real study replaces them with your agent under
Harbor or NeMo Gym and records each run with `task_evidence.py`.

## Live pilot

`pilot/` runs the same world as Harbor tasks in Docker with a live model.
A host-side agent reaches the world only through bounded tools that run in
the container, and records an ATIF trajectory for every run.

```bash
uv run --locked python labs/failure-families/pilot/run_pilot.py smoke --out .eval-author/.working/failure-families/pilot
PILOT_MODEL=<model> PILOT_API_KEY_ENV=<key variable> \
  uv run --locked python labs/failure-families/pilot/run_pilot.py cohort --out .eval-author/.working/failure-families/pilot [--tasks a,b] [--runs N]
PILOT_MODEL=<model> PILOT_API_KEY_ENV=<key variable> \
  uv run --locked python labs/failure-families/pilot/run_pilot.py reproduce --out .eval-author/.working/failure-families/pilot --family <id> [--fault <f>] [--trials N]
```

`smoke` needs no model. It checks that every corrected and alternative
solution passes, every known failure is rejected for its intended reason, and
a recorded failure replays.

On 2026-11-30 the pilot ran `azure/openai/gpt-5.6-luna` on the NVIDIA
inference hub. [`pilot/results-2026-11-30/`](pilot/results-2026-11-30/)
holds the run summaries, inventories, labels, reproduction records and
trajectories.

| Run | Tasks | Live runs | Failures |
|---|---|---|---|
| Cohort 1 | 5 original tasks | 30 | 0 |
| Cohort 2 | pagination, unit conversion, bulk order | 24 | 8, all unit conversion |
| Cohort 3 | unit conversion, corrected tool contract | 8 | 0 |
| Reproduction | unit conversion, defective contract restored | 12 | 12 |

All 8 failures in cohort 2 had the same cause. `check_stock` described its
result as units on hand but returned boxes, with no unit field. Each run
called `check_stock` and reported 9 instead of 900. Clustering found no
comparable success and no tool signal, so it filed the family as `unknown`.

Reading the trajectories showed an environment defect, not an agent error. A
careful agent that trusts the tool's description fails the same way. After
`check_stock` reported its unit, the model passed 8 of 8 runs. With the old
contract restored as the `stock_unit_hidden` fault, replay failed and 12 of 12
fresh runs failed with the same reason (95% CI 0.76 to 1.00). The record
reports this recurrence and stays `not_reproduced`, because the family is not
an agent error and has no behavioral signature to match.

The pilot did not find a reproducible agent failure for this model. The [current report](pilot/results-2026-11-30/current/report.md) groups the same eight cohort failures under `ff-7bf2b145be`. The [historical records](pilot/results-2026-11-30/reproduction-ff-ff8805667c/) keep the original ID `ff-ff8805667c` and the recorded command. The first record counted no recurrences. The second counted matches by verifier reason, as the current report does. All three use the same trials.

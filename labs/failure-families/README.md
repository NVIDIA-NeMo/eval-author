<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Simulated failure-family study

This lab runs the [failure-family workflow](../../docs/traces.md#find-recurring-failures-across-traces)
end to end without a model, so you can check every step and its numbers.

```bash
uv run --locked python labs/failure-families/run_simulation.py --out <new-directory>
```

The run takes a few seconds and is deterministic. `<new-directory>/report.md`
holds the result.

## What is simulated

Everything in `order_world.py` is synthetic. A small order desk has three tools
(`lookup_item`, `check_stock`, `place_order`) and a five-item catalog. Scripted
policies stand in for agents. One fault switch makes the order service return 503.

The script builds a 61-trace corpus by running those policies and grading each
run with the task's verifier. Three corpus traces get an `invalid` grade on
purpose, to stand in for a broken grader. The fresh-agent trials pick a policy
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

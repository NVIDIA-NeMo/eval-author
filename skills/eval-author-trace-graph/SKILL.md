---
name: eval-author-trace-graph
description: >-
  Compare an evaluation set with the traces the agent really sees. Turns every
  conversation into a typed event graph (user, agent, tool call, result), labels
  steps the same way in both sets, finds behavior motifs by clustering the reference
  conversations, measures how far the eval
  traces are from the reference traces, and shows the differences as graphs and a
  coverage matrix in the audit report. Runs only when asked. Use for "find behavior
  motifs in my traces", "do my evals look like production?", "which production
  behaviors have no eval?", or "how complex are my eval conversations compared
  with real ones?".
triggers:
  - find behavior motifs in production or reference traces
  - compare evaluation traces with production or reference traces
  - find behaviors the evals do not exercise
  - measure whether eval conversations are as complex as real ones
not-for:
  - eval-author-audit (use to measure which declared tools, capabilities and failure cases the evals cover)
  - eval-author-inspect-trace (use to read one trace)
  - eval-author (use for the evidence standard and workflow routing)
compatibility: >-
  Standard-library Python for graph building. Reads trace files and an arm's
  .eval-author/ folder. Writes only under .eval-author/trace-graph/. Naming the
  behavior motifs is done by the agent running the skill.
maturity: alpha
license: Apache-2.0
user-invocable: false
allowed-tools: Bash Read Write Grep Glob
metadata:
  owner: NVIDIA-NeMo/ase_team
  owner_url: https://github.com/orgs/NVIDIA-NeMo/teams/ase_team
  tags: [evaluation, traces, coverage]
---
<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->


# Trace graph

Follow the evidence standard in the `eval-author` skill. This skill reports what
the traces show and does not claim that an eval is good or bad.

Status: **built** (graphs, labels, behavior motifs, distance, report tab, and the run plots). The plan is
`TRACE-GRAPH-PLAN.md` in the eval-author-baseline repository.

Run this skill only when the user asks for it; the audit never starts it. It does not change how the audit
declares capabilities, tools and failure cases. It reads the reference
traces as a stand-in for production and finds what the agent does there, so a behavior no audit item names can be
considered for the evaluation set.

## Run order

```
# 0 and 1: graphs with step labels. Tool families come from the agent's ETHOS.md.
python scripts/labels.py --ethos ETHOS.md --out trace-graph/tool-config.json   # proposal; the user confirms it
python scripts/build_corpus.py --out OUT --tool-config trace-graph/tool-config.json \
  --tau2 results/*.json --arm baseline=PATH/TO/arm1 --arm usersim=PATH/TO/arm2
# 2: behavior motifs. Cluster the reference exchanges, name the clusters, then label every set.
python scripts/behavior_motifs.py types --graphs OUT --out OUT/behavior-types.json
#    name the types: write OUT/behavior-names.json (references/behavior-motifs.md)
python scripts/behavior_motifs.py build --graphs OUT --names OUT/behavior-names.json \
  --audit .eval-author/audit.md --out OUT/behavior-motifs
# 3: distance from the reference set
python scripts/measure_distance.py --graphs OUT --behavior-motifs OUT/behavior-motifs --arm baseline --arm usersim --out OUT/dist
# 4: the Traces tab in the audit report. Write the data file, then refresh the report.
python scripts/build_report_data.py --graphs OUT --behavior-motifs OUT/behavior-motifs --distance OUT/dist/distance.json \
  --label production=Production --label baseline="Single-turn baseline" \
  --label usersim="User simulation" --highlight usersim --out .eval-author/trace-graph/report-data.json
python ../eval-author/scripts/report.py refresh --repo .
```

Name the behavior motifs yourself and go straight on to `build`; there is no confirmation step. Follow
[references/behavior-motifs.md](references/behavior-motifs.md).

`build_report_data.py` also computes the two plots (`scripts/plot_data.py`): a 2-D map fitted on the reference
set, and per-workflow panels of each run's nearness to the reference against the work it did. A conversation's
position on the map comes from its graph shape and the behavior motifs it contains.

- Reference traces: tau2 results files. Other sources are not wired yet. Benchmark scores and golden answers are
  never used to find or rank behavior motifs: production traces have neither.
- Evaluation arms: the runs the audit measured (`audit-measurements/task=*/run=*`), each read from
  the exact trajectory the audit recorded. Controls, smoke runs and superseded revisions are left out.
- Graph schema `trace-graph/1`. Nodes: `user`, `agent`, `tool_call`, `tool_result`. Edges: `follows`,
  `invokes`, `returns`, `retry`. The simulated customer's own run is never part of the conversation graph.
- `examples/` holds the retail tool config.

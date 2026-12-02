<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Failure families across traces

Use this procedure to turn recurring failures in a labelled trace cohort into
regression tasks. It wraps the single-trace [trace source handoff](../../eval-author/references/trace-input.md).
It does not replace privacy review, admission or qualification for any trace.

Run `python <skill_dir>/scripts/failure_families.py <command>`. Each command
prints one JSON object, exits 1 on a contract error, and refuses to replace an
existing output file. Run the examples from the workspace root. Keep prepared source traces under `.eval-author/.working/trace-inputs/` and family records under `.eval-author/.working/failure-families/`. Both directories stay out of Git.

## 1. Fix the cohort and its labels

Agree the cohort with the user before reading it: the source files, time window
and exclusions. Load it once through `trace_loading.py` and keep the receipt.
Do not add traces after clustering starts. A new import is a new cohort.

Write `.eval-author/.working/failure-families/labels.json` with schema `nemo.eval_author.trace_outcomes.v1` and one entry
per trace id: `outcome` (`success`, `failure`, `unknown`), `evaluation` (`valid`,
`invalid`, `unknown`) and `task`. Take outcomes from verifier results or reviewed
human feedback, never from the agent's own claim of success. Mark a grade
`invalid` only with evidence that the verifier was wrong. `task` groups traces
that attempted the same request. Use only successes with a valid grade on the same task for comparison.

## 2. Cluster

```bash
python <skill_dir>/scripts/failure_families.py cluster \
  --traces .eval-author/.working/trace-inputs/cohort/traces.normalized.jsonl --source-kind trace \
  --labels .eval-author/.working/failure-families/labels.json \
  --out .eval-author/.working/failure-families/inventory.json
```

Every failure and invalid evaluation lands in exactly one family. Signals:

| Signal | Meaning |
|---|---|
| `unrecovered_error:<tool>:<class>` | The tool's last recorded result has `is_error` set. `<class>` is the error's first line with volatile values replaced by `#`. 4xx/5xx codes survive |
| `repeat_after_error:<tool>` | `retry_audit` found an identical call repeated after an error that also failed |
| `omitted_tool:<tool>` | Every comparable success on the task used the tool, and this trace did not |
| `unexpected_tool:<tool>` | No comparable success on the task used the tool, but this trace did |
| `fewer_calls:<tool>` | This trace called the tool at least once. There are at least two comparable successes, and every one called it more often. |

A recovered error is context, not signature. Each family gets one cause:

- `invalid_evaluation` when the label says so.
- `tool_service_failure` when every signal is a timeout, 429 or 5xx-style error.
- `agent_error` for other signals.
- `unknown` when there are no signals, or service and agent signals mix.

Keep failures with no behavioral signature in separate families for each task. An empty signature gives no evidence that failures on different tasks share a cause. Read `competing_causes` as open alternatives.

Clustering cannot see unrecorded state. Before selecting a family, read the full
trajectories of its representative and two other members beside a comparable
success. Split or relabel a family when the traces show different behavior or
state. Record that review in the reproduction manifest's `missing_state` or
`reconstructed_state`. Leave the cluster inventory unchanged.

## 3. Select and reconstruct

Select `agent_error` families by frequency and confidence. Start with the
representative trace and take it through the trace source handoff. Build the
minimum resettable state that exposes the failure. Label reconstructed state, and
never put a successful trace's outputs into the starting fixtures. When required
state cannot be recovered, stop and record it under `missing_state`.

Minimize only while the recorded replay still fails with the intended verifier
reason, still matches the family signature, and the corrected behavior still
passes. Record the dimension reduced, before and after, and the criterion.

## 4. Controls, replay and fresh trials

Run these against the same task version:

- **Controls**: `known_failing` must be rejected with the intended reason. A
  corrected behavior and, when one exists, a valid alternative must pass.
- **Recorded replay**: re-issue the representative's recorded calls and answer.
  Replay shows that the task can express the failure, not that an agent repeats it.
- **Fresh-agent trials**: run the user's agent repeatedly with fixed settings and
  a reset environment, through `task_evidence.py run` so each run is retained.
  Keep every attempt. If infrastructure prevents grading, record the error separately and leave the attempt out of graded results.
  Use each new run's trace ID. The recorder rejects fresh IDs that also appear in the source family or the replay.

## 5. Record the result

Write the manifest in a family-specific directory, such as `.eval-author/.working/failure-families/selected/`. Set `intended_reason` to a nonblank verifier reason code. For each control, replay or fresh trial with reward below 1, record the actual verifier reason. A passing result needs no failure reason.

Relative `fresh.traces` and `replay.traces` paths start at the manifest directory, regardless of where you run the command. In this example, both trace files sit beside the manifest:

```json
{
  "family_id": "ff-…",
  "task": "<task label>",
  "task_version": "sha256:…",
  "intended_reason": "missing_stock_check",
  "controls": [{"name": "known_failing", "expected": "reject", "reward": 0, "reason": "missing_stock_check"},
               {"name": "corrected", "expected": "pass", "reward": 1, "reason": null}],
  "fresh": {"traces": "fresh.atif.jsonl", "source_kind": "atif",
            "results": [{"trace_id": "…", "reward": 0, "reason": "missing_stock_check"}]},
  "replay": {"traces": "replay.atif.jsonl", "source_kind": "atif", "results": […]},
  "missing_state": [], "reconstructed_state": ["…"],
  "minimization": {…}, "commands": ["…"]
}
```

```bash
python <skill_dir>/scripts/failure_families.py record-reproduction \
  --inventory .eval-author/.working/failure-families/inventory.json \
  --manifest .eval-author/.working/failure-families/selected/manifest.json \
  --out .eval-author/.working/failure-families/selected/reproduction.json
python <skill_dir>/scripts/failure_families.py report \
  --inventory .eval-author/.working/failure-families/inventory.json \
  --reproduction .eval-author/.working/failure-families/selected/reproduction.json \
  --out .eval-author/.working/failure-families/report.md
```

Count a graded fresh trial as a recurrence when it fails for the intended reason and matches every signal in the family signature. For a family without a signature, count reason matches only within its task. A reason match alone cannot establish `reproduced`.

| Status | When |
|---|---|
| `reproduced` | Agent-error family, controls as intended, no missing state, and at least one fresh trial recurred |
| `not_reproduced` | Fresh trials and controls ran, but controls failed, no trial recurred, or the cause is not an agent error |
| `missing_evidence` | Required state is missing, or no controls ran or no fresh trial received a grade |

Record every selected family, including those you could not reconstruct. Report
the recurrence rate and its interval over graded fresh trials. Report ungraded infrastructure errors separately from that denominator. Replay results stay
in their own column. Do not edit a recorded status. A new attempt is a new record.

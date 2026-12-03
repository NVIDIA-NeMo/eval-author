<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Tool corpus simulation

The experiment builds a [tool corpus](../../skills/eval-author-trace-environment/references/tool-corpus.md) from synthetic Mariner v4 retail-support traces. The NeMo Compass team's internal `compass-evals` generator keeps a hidden audit log of each call's span, arguments, result, state revision and injected faults. We compared every extracted call with that log.

The corpus recorded all 6,013 calls from 300 traces. Tool names, failures, failure classes, retries and execution order matched the audit exactly. Every conflicting observation traced back to a state change or an injected fault. The grouped split kept all 30 controlled pairs together. The session-only split separated 8 pairs.

## What it runs

Compass loads Mariner v4 traces as normalized `Trace` records. Each trace stores results only in span output. Only the call index gives execution order. Nested specialist agents also run tools. A fifth of the traces come in controlled pairs that share the same simulated customer world. The generator runs in no-model mode and makes no inference calls.

The script:

1. Splits the traces into two batches, with 60% in the first. It also writes the first batch in reverse order to re-export the same traces with different bytes.
2. Imports three cohorts into one corpus and validates after each import:
   - the first batch
   - the second batch, the first batch again, and the [ATIF edge-case fixture](../../tests/fixtures/tool-corpus/edge.atif.json)
   - the re-export
3. Builds the same corpus again in fresh processes and compares every file.
4. Builds a second corpus that splits by session only, without linking traces
   through `customer_id` and `order_id`.
5. Scores both corpora against the hidden audit and writes a stratified review
   sheet.

## Try it

```bash
uv run --locked python labs/tool-corpus/simulate_mariner.py \
  --compass-evals <compass-evals checkout> --count 300 --seed 20261130 \
  --work-dir /tmp/tool-corpus-sim
```

Pass `--mariner <run-dir>` instead of `--compass-evals` to reuse a generated run.
The script prints `results.json` and leaves every corpus in the work directory.

## Results

On 2026-11-30, we ran 300 traces with seed 20261130, `nemo-compass` 0.2.1 and compass-evals commit `1d86439`.

| Check | Result |
|---|---|
| Calls in the audit found in the corpus | 6,013 of 6,013 |
| Tool name matches | 6,013 of 6,013 |
| Arguments identical to the source | 5,694 matches. Only email redaction accounts for the other 319. |
| Failures (result reports `success: false`) | 337 found out of 337 true failures. Precision and recall: 1.0. |
| Failure class matches (`auth_expired`, `validation`, ...) | 337 of 337 |
| Retries after a failure | All 260 labeled retries matched the 260 expected retries |
| Traces whose call order matches execution order | 300 of 300 |
| Same-input conflicts explained by hidden state | 472 by a state revision, 34 by an injected transport fault, 0 unexplained (of 506) |
| Paired worlds split across partitions, grouped split | 0 of 30 |
| Paired worlds split across partitions, session-only split | 8 of 30 |
| First-import records after two more imports | unchanged |
| Calls added by the re-exported batch | 0 (180 traces counted as duplicates) |
| Second build byte-identical | yes |

The full corpus, including the ATIF fixture, contains 301 traces and 6,018 calls across 18 tools. The held-out partition has 64 traces in 59 groups, with 1,257 calls. The corpus records 100 pagination continuations, 82 retries of `get_payments` after credentials expired, and 548 successful calls that returned empty collections. It reports span timing and turns as missing for every Mariner trace.

### Review

We checked a 17-item stratified sample against the source spans. For Mariner calls, we also checked the audit entries. The first review found one error. The corpus counted an eligibility answer (`eligible: false` with per-item reasons) as empty.

It now counts populated maps as content. All 17 items matched on the second review. A regression test covers this case.

### Fixes found by the experiment

- Phone-number redaction in `safe_trace.py` matched UUIDs whose leading segments are all digits. Before the fix, it changed an identifier in 777 of 2,359 calls in a 120-trace run.
- Span-tree order visits nested agents depth first. It matched execution order in only 11 of 120 traces. The corpus now prefers Compass's call index when every call has one, then turn order.
- A trace got a different digest on re-export because its source link changed. Trace digests now ignore source links.

## Open gaps

- Redaction does not preserve differences between emails or between values under secret keys. Every email gets the same marker, so `verify_customer` calls for different customers merged and produced 272 conflicts on redacted inputs. The scrubber also redacts `page_token` values, which prevents exact replay of continuation requests.
- Mariner records no timing, turns or parallel calls. The ATIF fixture covers parallel calls, unpaired results and unloaded subagents once each.
- Mariner hides task family, so the split groups traces by shared customer and order. Families still appear on both sides.

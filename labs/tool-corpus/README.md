<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Tool corpus simulation

This experiment checks the [tool corpus](../../skills/eval-author-trace-environment/references/tool-corpus.md)
against traces whose true tool behavior is known. It builds a corpus from
synthetic Mariner v4
retail-support traces from the NeMo Compass team's internal `compass-evals`
generator. It then
scores every extracted call against the generator's hidden audit log, which
records each call's span, arguments, result, state revision and injected faults.

On 300 traces (6,013 calls), the corpus recorded every call. Tool names, failures,
failure classes, retries and execution order matched the audit exactly. Every
conflicting observation traced back to a state change or an injected fault. The
grouped split kept all 30 controlled trace pairs together. Splitting by session
alone separated 8 of them.

## What it runs

Mariner v4 traces load through Compass as normalized `Trace` records. Each trace
keeps results only in span output and execution order only in each call's index.
Nested specialist agents also run tools. A fifth of the traces come in
controlled pairs that share one customer world. The run uses the generator's
no-model mode, so it makes no inference calls.

The script:

1. Splits the generated traces into a first batch (60%) and a second batch, and
   writes a third file with the first batch in reverse order (new bytes, same
   traces).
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

Run on 2026-11-30 with `nemo-compass` 0.2.1, compass-evals commit
`1d86439`,
300 traces, seed 20261130.

| Check | Result |
|---|---|
| Calls in the audit found in the corpus | 6,013 of 6,013 |
| Tool name matches | 6,013 of 6,013 |
| Arguments identical to the source | 5,694; the other 319 differ only by email redaction |
| Failures (result reports `success: false`) | 337 found, 337 true; precision and recall 1.0 |
| Failure class matches (`auth_expired`, `validation`, ...) | 337 of 337 |
| Retries after a failure | 260 expected, 260 labelled, all matched |
| Traces whose call order matches execution order | 300 of 300 |
| Same-input conflicts explained by hidden state | 472 by a state revision, 34 by an injected transport fault, 0 unexplained (of 506) |
| Paired worlds split across partitions, grouped split | 0 of 30 |
| Paired worlds split across partitions, session-only split | 8 of 30 |
| First-import records after two more imports | unchanged |
| Calls added by the re-exported batch | 0 (180 traces counted as duplicates) |
| Second build byte-identical | yes |

The finished corpus holds 301 traces and 6,018 calls over 18 tools. The
held-out partition has 64 traces in 59 groups with 1,257 calls. Coverage
includes 100 pagination continuations, 82 retries of `get_payments` after
expired credentials, and 548 successful calls that returned empty
collections. Every Mariner trace lacks span timing and turns, which the corpus
reports as missing.

### Review

We reviewed a 17-item stratified sample against each record's source span and,
for Mariner calls, its audit entry. The first round found one error: an
eligibility answer (`eligible: false` with per-item reasons) counted as an
empty result. Empty detection now counts populated maps as content, and the
second round agreed on all 17 items. A regression test covers the case.

### Fixes found by the experiment

- Phone-number redaction matched UUIDs whose leading segments are all digits.
  Before the fix in `safe_trace.py`, it altered an identifier in 777 of 2,359
  calls in a 120-trace run.
- Span-tree order interleaves nested agents depth first and matched execution
  order in only 11 of 120 traces. The corpus now uses Compass's call index when
  every call has one, then turn order.
- A re-exported trace hashed differently because its source link changed.
  Trace digests now ignore source links.

## Open gaps

- Email and secret-key redaction is not consistent. Every email becomes the same
  marker, so `verify_customer` calls for different customers merge. That
  produces 272 conflicts on redacted inputs. The scrubber also redacts
  `page_token` values, so continuation requests cannot replay exactly.
- Mariner's synthetic traces have no recorded timing, turns or parallel calls.
  The ATIF fixture covers parallel calls, unpaired results and unloaded
  subagents, but only once each.
- Task family is hidden in Mariner, so the split groups by shared customer and
  order. Families still appear on both sides of the split.

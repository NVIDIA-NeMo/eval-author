<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Failure families

Cohort: 24 traces; 8 failures, 16 successes, 0 unknown; 0 invalid evaluations. 8 traces clustered.

| Family | Cause | Signature | Traces | Confidence | Reproduction | Fresh recurrence | Replay |
|---|---|---|---|---|---|---|---|
| `ff-7bf2b145be` | unknown | none | 8 | low | not_reproduced | 12/12 (95% CI 0.76–1.00) | 1/1 |

## Not reproduced

- `ff-7bf2b145be` (not_reproduced): family cause is unknown, not an agent error; the family has no behavioral signature, so recurrence counts the verifier reason only.

## Limits

- Signals use recorded tool error flags, call order and comparable successes; result text is never an error flag.
- Environment state the trace does not record cannot separate families that differ only in that state.
- A family is a recurring-behavior hypothesis. Clustering and replay do not establish a reproduced agent failure.

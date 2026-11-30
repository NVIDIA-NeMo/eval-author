<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Workplace source conformance

- Compare new synthetic observations from pinned [Gym source](https://github.com/NVIDIA-NeMo/Gym/blob/0c5cfb71dd8615008fc69b63cdc98c2775278aa5/resources_servers/workplace_assistant/workplace_assistant_tools/email.py) with exact replay and with the reconstructed HTTP service.
- Keep the whole `conformance/` directory out of agent images and task environments. Backend builders may read only `corpus-v1/development/` and `corpus-v1/schemas.json`.
- This corpus is not a set of historical tool traces and is not evidence from a live user service.

## Run

From the repository root, use a Python environment that has the existing repository dependencies, such as `jsonschema`.

```bash
python skills/eval-author-trace-environment/examples/workplace/conformance/runner.py \
  --service skills/eval-author-trace-environment/examples/workplace/runtime/service.py \
  --scratch "${TMPDIR:-/tmp}/workplace-conformance-run" \
  --report skills/eval-author-trace-environment/examples/workplace/conformance/report.json
```

## Exact replay baseline

Omit `--service` to run exact replay only. The report then marks the after comparison as missing.
The runner uses the existing `replay_mcp_server.py` scenario contract and executable. It does not add a second replay implementation.

It compiles replay cases only from the development sessions that the frozen manifest lists.
If one canonical input has conflicting outputs, the runner makes no replay case for it.
Exact replay excludes malformed schema inputs and uncaught source exceptions.

Exact replay cannot mutate state, so its after-state is always the held-out session's initial seed.
This shows state divergence separately from response matching.
The runner compares outputs as JSON values and keeps array order.
The before rates include held-out identifiers that are absent from development data, so they measure more than repeated exact requests.

## Stateful service

Each held-out session starts its own HTTP service with its own seed array and private state directory.
Calls go to `POST /call` as `{name, arguments}` and return `{output, unsupported}`.
After every call, the runner reads `state.json` from that private directory. Its `state` field is the stored email array.
`--state-file` selects a different filename.
The `mcp_server.py` in the same directory supplies the advertised schema through a real `tools/list` request.

## Report

The report keeps every held-out call and denominator, including malformed and unsupported cases.
Output values, output shape, string error or exception behavior, and after-state each have their own result.
`category_results` separates normal coverage from malformed and unsupported probes.
Unsupported responses do not count as output matches.
Description differences appear separately from validation semantics.
Any verification that did not run stays an explicit gap.

The runner exits nonzero for any of these:

- an unexpected mismatch in a supported output
- any after-state mismatch
- a change in input-validation schema semantics

The runner also stops before it runs if the README's Supported behavior section no longer matches the support boundary hash.
The report records repository-relative paths and omits paths outside the repository.

## Frozen evidence

`corpus-v1/freeze.json` binds every independently seeded input session. We froze it before we inspected the backend.
`provenance.json` binds the input freeze, the original upstream tool schemas, and the executed observation files. It also records the source URL and revision, source and license hashes, Python and pandas versions, and execution time.

We redacted the `executable` field in `provenance.json` after capture for privacy because it held a local interpreter path. The observations did not change.
The runner pins both manifest hashes.
It rejects tampering, overlapping session identities, overlapping seed identifiers, split mismatches, and broken state chains.

Every split has search, read, reply, alternate-order, and malformed sessions.
Seeds have six string fields, numeric string IDs, and ISO timestamps.
The source clock stays at `2023-11-30 23:59:00`.

The capture overrides only `reset_state`, to build synthetic pandas rows.
Search, information lookup, reply, and the reply's internal send all run the downloaded upstream class unchanged.
The raw upstream Python file and license stay in private scratch, not in this repository.
The backend contains no upstream operation code.

## Recapture

The capture ran in an isolated scratch environment with pandas, because the repository environment has no pandas. The conformance runner does not need pandas.
`capture.py freeze` refuses to overwrite an existing freeze.
`capture.py observe --scratch PATH` requires the pinned source hash and refuses to overwrite observation files.
A recapture must use a new corpus version and new pinned manifest constants. Do not replace this frozen evidence in place.

## Scope of a report

`report.json` records the hashes of the exact runtime files it tested.
If those runtime files change later, the report covers only the recorded snapshot.
Rerun the comparison on the final runtime files before you treat the report as final integration evidence.
This runner does not check native task grades or expected grades for alternate sequences. The task tests cover those.

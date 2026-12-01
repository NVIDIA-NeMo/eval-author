<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Stateful Workplace prototype

- Run three email tools against reproducible synthetic state.
- Compare their responses and state changes with reserved observations from pinned NeMo Gym source.
- Grade a reply task in Harbor's separate, offline verifier.

## Run

Use Eval Author's prepared Python 3.12 or 3.13 development environment with Harbor 0.24.0 and MCP installed.
Run from the repository root.

```bash
python skills/eval-author-trace-environment/examples/workplace/prepare_trace.py --access-mode stateful_simulation --output /path/to/new-private-workspace
python skills/eval-author-trace-environment/examples/workplace/check_harness.py --output /path/to/new-harness-evidence
python skills/eval-author-trace-environment/examples/workplace/run_harbor.py --output /path/to/new-harbor-evidence --home /path/to/isolated-home
```

The isolated home needs the Docker CLI Compose and Buildx plugins, but not your personal Docker credentials.
The Harbor runner keeps failed attempts, checks the actual rewards and agent exit status, and stops on an unexpected result.
Each rerun needs a new output directory.

### Model-backed host check

For an authorized model-backed host check, add `--live-codex --auth /path/to/existing/auth.json` to `check_harness.py`.
The check uses your existing Codex account, a private temporary configuration, and a read-only shell sandbox.
That configuration approves only the three synthetic MCP tools.
The harness deletes its copy of the auth file when the run ends.
This check uses Harbor's registration writer and real Codex MCP calls, but it does not run a Harbor container trial.

Add `--paired-output /path/to/new-simulation-evidence` to run the same prompt against exact replay first and then against the simulation.
The harness captures the replay calibration from an independent simulation session and compiles it with the conformance runner's exact-match compiler. It serves the result through the production replay runtime, `replay_mcp_server.py`.
This paired check measures one unseen write-then-read outcome. It does not measure source conformance or general model performance.

See [conformance](conformance/README.md) for the frozen development and held-out comparison commands.
Keep that directory out of agent images.

## Supported behavior

The tool interface exposes `email_search_emails`, `email_get_email_information_by_id`, and `email_reply_email`.
Search matches an email when every query word is a case-insensitive substring of its subject, body, or sender/recipient text.
Search also supports inclusive ISO dates, pagination, and empty results.

A reply adds an outbox record that later reads can see.
Missing records and fields return the same responses as the source domain.
Malformed calls and behavior outside the bounded implementation return an explicit unsupported result.
Transport failures stay protocol or execution errors.

The simulation follows [Gym's pinned email implementation](https://github.com/NVIDIA-NeMo/Gym/blob/0c5cfb71dd8615008fc69b63cdc98c2775278aa5/resources_servers/workplace_assistant/workplace_assistant_tools/email.py) for the documented subset.
The source clock stays at `2023-11-30 23:59:00`.
Replies use the source clock's space-separated timestamp format.
The simulation returns an unsupported result for a search whose matches mix timestamp formats, because the source fails to parse them.
This includes a reply found together with a seed record that uses a `T` separator or fractional seconds.
Equal-timestamp ordering, non-ISO date filters, nonpositive page sizes, and generated-ID collisions remain unsupported.
No fallback returns an unrelated recorded response.

## State and grading

`prepare_trace.py` binds the generated task's service and verifier seeds to the private construction snapshot.
The synthetic trace supplies one message's identifier, subject, and body.
We authored the contacts, timestamps, and other initial records as a reconstruction. They are not recovered mailbox history.

The service owns the state in a separate container.
There is no shared state volume, and the agent cannot reach a reset or export endpoint.
After the agent finishes, a collect hook closes writes under a lock and exports the resulting state.
Harbor transfers that file to its separate no-network verifier.
The export labels the initial state as reconstructed and the final state as observed.
The verifier compares against its own trusted seed, not the initial state that the export claims.

The task requires exactly one confirmation reply, and every original record must stay unchanged.
Read order and extra reads do not affect the grade.
Wrong bodies, wrong targets, duplicate replies, and unrelated extra replies fail.
A missing or malformed export is an infrastructure failure, not a task failure.
Each trial starts a new service from the same seed.
The reset tests compare the restored state directly instead of relying only on repeated passing scores.

## Access and evidence boundaries

`real`, `exact_replay`, `stateful_simulation`, and `none` are distinct prototype access modes.
The prototype does not provide real service access.
The existing product `mock` contract is still exact replay and is unchanged.
You must select the simulation explicitly. It does not replace anything in the production fixture compiler.

The conformance corpus holds real executions of pinned Gym code on independently authored synthetic records.
It is not a corpus of historical tool traces, and it does not show fidelity to live workplace services.
We reserved the development and held-out source sessions before we inspected the backend.
We wrote the backend from the source contract without reading the held-out observations.

The before comparison uses exact-response replay compiled from development observations only.
The report keeps state, output values, output shape, error behavior, and unsupported rates as separate measurements.
Injected faults are test controls, not source observations.

The prototype does not show broad task acceptance, production workflow integration, or a model-performance improvement.
The retained [native checks](native-checks.json) hold allowlisted control outcomes and source bindings.
The scripted Harbor controls test the environment and the verifier.
The live host check tests real agent discovery and tool calls.
Both are separate from source conformance and from historical-corpus coverage.

### MCP-only variant

`task/build.py --tool-surface mcp` builds a variant whose instruction names only the configured MCP tools.
This variant has no scripted controls.
In one model-backed Harbor trial on this variant, the agent used the MCP tools to search and reply, ran no shell commands, and earned reward 1.0.
The MCP server imports `client.py` to reach the service, so the file stays in the agent image.
The trial evidence, not the absence of the file, shows that the agent did not bypass MCP.

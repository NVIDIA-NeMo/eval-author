<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Tool corpus

Build one private corpus of tool calls from many traces, for mock fitting and
failure reproduction. Every source loads through
[`trace_loading.py`](../../eval-author/references/trace-loading.md). The same
safe-copy rules as `prepare` scrub every trace before the corpus reads any value. The corpus holds only safe-copy values.

```bash
uv run --with-requirements <eval-author>/requirements.txt \
  <skill_dir>/scripts/tool_corpus.py <command> ...
```

| Command | Purpose | Key arguments |
|---|---|---|
| `import` | Import a declared cohort. Creates the corpus on first use; later imports append | `--cohort --corpus-dir` |
| `validate` | Check record schemas, digests, unchanged history, accounting balance and split isolation | `--corpus-dir` |
| `sample` | Write a stratified review sheet (parallel, retry, repeat, unpaired, failure, empty, pagination, boundary, undeclared schema, success, and one row per accounting reason) | `--corpus-dir --output [--per-case --salt]` |
| `record-review` | Keep a completed review sheet with the corpus; every item needs `agree` or `disagree`, and a disagreement needs a note | `--corpus-dir --findings` |

Every command prints one JSON object. `validate` exits 1 when it finds problems.
Error messages never contain source content.

## Cohort

A cohort file (`nemo.eval_author.tool_corpus_cohort.v1`) declares what to import:

```json
{
  "schema": "nemo.eval_author.tool_corpus_cohort.v1",
  "cohort_id": "support-2026-11",
  "access": "restricted",
  "tool_set": ["get_order", "submit_action"],
  "declared_tools": [{"name": "get_order", "input_schema": {"type": "object"}}],
  "ignore_result_keys": ["request_id"],
  "split": {"heldout_fraction": 0.2, "salt": "support-v1", "link_argument_keys": ["customer_id"]},
  "sources": [{"path": "exports/batch-1.jsonl", "source_kind": "trace", "family": "support"}]
}
```

- `sources[]`: `path` (relative to the cohort file), `source_kind`
  (`atif`, `mlflow`, `gym` or `trace`), `family` (the trace family used in
  coverage), and optional `row`, `trace_id` and `max_traces`. For Intake, load
  with `trace_loading.py` first and import its `traces.normalized.jsonl` as
  `trace`.
- `tool_set`: tool names to select. `null` selects every tool. The corpus counts calls to
  other tools as excluded.
- `declared_tools`: definitions to use only when the trace declares none in
  scope. Such calls get `cohort_declared`, never `declared`.
- `ignore_result_keys`: result keys (at any depth) that the equivalence check
  ignores, such as per-call request ids. The records
  keep them.
- `access`: the source classification. The corpus keeps it and refuses a later
  cohort with a different one.
- `split`: frozen by the first import. A later cohort must repeat it exactly.

## Corpus files

The corpus directory is mode `0700` and every file `0600`. There is no export
command. Treat the corpus as restricted as its most restricted source.

| File | Contents | Changes on import |
|---|---|---|
| `manifest.json` | `nemo.eval_author.tool_corpus.v1`: Compass pin, extractor digest, frozen split, imports with line counts and prefix digests, tool definitions by digest, file digests, reviews | rewritten |
| `imports/import-NNNN.json` | Cohort copy and digest, per-source receipts (`loaded`, `excluded` with reason, `already_imported`), accounting summary | new file |
| `traces.jsonl` | One row per imported trace: content digest, safe ids, family, group, partition, loss and redaction counts | appended |
| `calls.jsonl` | One `nemo.eval_author.tool_corpus_call.v1` row per selected call | appended |
| `accounting.jsonl` | One row per excluded source or trace, unpaired result, unsupported call or call outside the tool set | appended |
| `split.json` | Frozen link key to partition assignments (keys are hashed) | grows |
| `observations.jsonl` | Equivalent calls deduplicated within each partition, with frequency, record ids, families and traces | regenerated |
| `coverage.json`, `coverage.md` | Coverage by tool, outcome, input shape, family and case; missing fields; loader losses; redactions; accounting | regenerated |
| `reviews/*.json` | Recorded review sheets | added by `record-review` |

## Call records

Each call row keeps the source evidence: `source_index`, `source_sha256`,
`trace_digest`, safe `trace_id`, `session_id` and `span_id`, `call_id`,
`call_index`, `server`, agent span and name, `arguments`, every result
(`content`, `content_recorded`, `source`, `error_status`, `subagent_refs`,
`replay_exact`), `span_error`, timing, the issuing turn and its timestamp, and
`prior_user_text`. `missing` lists the fields the source did not record.

Fields that come from the source and fields that are inferred are kept apart:

- Observed: `error_status` (from the result's `is_error`, or `span.error`
  when results live only in span output), `pairing`, `observed_state` (version
  keys such as `version` and `expected_version` in arguments and results), and
  `schema_status` with `schema_digest`. Schema scope follows
  `trace_view.tool_definitions_in_scope`.
- Order: `execution_order` with `order_basis`. Compass's `ToolCall.index`
  is used when every call has a distinct one, then turn order across agents,
  then span-tree order. `ordinal` keeps span-tree order.
- Inferred (in `inferred`): `reported_failure` and `failure_class` from the
  result's own error fields, `empty_result`, `pagination_request` and
  `pagination_response`, `retry_of` (same agent, tool and arguments after a
  failure), `repeat_of` (same, after a non-failure) and `boundary` flags.
- `outcome` is `success`, `failure`, `empty`, `unknown` or `unpaired`, and
  `outcome_basis` says whether it was `observed`, `inferred` or neither.

## Accounting

Every TOOL span in an imported trace is either a call row (`paired` or
`unpaired_call`) or an accounting row. Each import receipt checks that
`tool_spans = selected + not selected` and `selected = paired + unpaired`.
Accounting reasons:

| Level | Reason | Meaning |
|---|---|---|
| source | `load_refused` | The loader refused the source; the receipt has its content-free message (for example an incomplete run) |
| source | `load_failed` | The source could not be read or parsed |
| trace | `scrub_failed` | The safe copy could not be built |
| trace | `duplicate_trace` | The same trace content (ignoring source links) is already in the corpus or this import |
| trace | `trace_id_imported_with_different_content` | The trace id exists with other content; history is kept and the new version is excluded |
| trace | `links_groups_frozen_on_both_sides_of_split` | The trace links groups already on different sides of the split |
| call | `not_in_tool_set` | The tool is outside the cohort's `tool_set` |
| call | `tool_name_unrecorded` | The span names no tool |
| call | `subagent_not_loaded` | Compass could not load a subagent the call ran; its work is unobserved |
| result | `result_names_no_call` | A turn recorded a result that names no call |

## Split

Each trace gets link keys: its session (or trace id), every value of
`link_argument_keys` in its call arguments, and its family when
`group_by_family` is set. Traces that share any key form one group, and the whole
group goes to one partition, chosen by a salted hash of the group's first key.
Later imports inherit the frozen partition of every key they share. The split is
frozen at import, before any mock fitting or failure selection uses the corpus.
Filter observations by `partition` for development and held-out work.

## Privacy and replay limits

The safe copy pseudonymizes identifiers with a consistent, unsalted digest, so
the same identifier maps to the same pseudonym in every trace and relationships
survive. Free-text redaction is not consistent: every email becomes
`<redacted:email>`, and values under keys that look secret (including
`page_token`) become `<redacted:secret>`. Such values cannot be replayed exactly
(`replay_exact` and `replay_exact_arguments` are false), and distinct inputs can
merge into one stimulus. Observations with the same stimulus and different
results set `conflict_kind`: `redacted_input` when the arguments lost content,
otherwise `same_input_different_result` (a state change or nondeterminism to
keep). The safe copy drops source-specific span attributes, so the corpus reports
timing held only in attributes as missing.

## Rebuild rules

An import refuses a corpus built by a different extractor or Compass pin, or with a
different split, `ignore_result_keys` or `access`. Build a new corpus instead.
Repeating the same imports into a new directory produces byte-identical files.

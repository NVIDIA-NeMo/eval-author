<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Tool corpus

Use a private corpus of tool calls from many traces to fit mocks and reproduce failures. The importer loads each source through [`trace_loading.py`](../../eval-author/references/trace-loading.md). Before the corpus reads any values, the scrubber applies the same safe-copy rules as `prepare`. The corpus stores only values from those safe copies.

```bash
uv run --with-requirements <eval-author>/requirements.txt \
  <skill_dir>/scripts/tool_corpus.py <command> ...
```

| Command | Purpose | Key arguments |
|---|---|---|
| `import` | Import a declared cohort. The first import creates the corpus. Later imports append records. | `--cohort --corpus-dir` |
| `validate` | Check record schemas, digests, unchanged history, accounting balance and split isolation | `--corpus-dir` |
| `sample` | Write a stratified review sheet | `--corpus-dir --output [--per-case --salt]` |
| `record-review` | Store a completed review sheet with the corpus | `--corpus-dir --findings` |

The review sheet samples parallel calls, retries, repeats, unpaired cases, failures, empty results, pagination, boundaries, undeclared schemas and successes. It also includes one row per accounting reason. Mark each item `agree` or `disagree`. For a disagreement, include a note.

Edit only the verdict and note for each item. If the manifest changes before you record the review, sample a new sheet and review it against the current corpus.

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

- `sources[]`: Give a `path` relative to the cohort file, a `source_kind` (`atif`, `mlflow`, `gym` or `trace`) and a `family` for coverage reports. The `row`, `trace_id` and `max_traces` fields are optional. For Intake, use `trace_loading.py` first, then import its `traces.normalized.jsonl` as `trace`.
- `tool_set`: List the tool names to select, or use `null` to select every tool. The corpus counts calls to other tools as exclusions.
- `declared_tools`: Supply fallback definitions. The importer uses them only if the trace declares none in scope. It marks those calls `cohort_declared`, never `declared`.
- `ignore_result_keys`: List result keys to ignore at any depth when comparing calls, such as per-call request IDs. The records keep these keys.
- `access`: Specify the source classification. The corpus keeps this classification and refuses later cohorts with a different one.
- `split`: Set the split on the first import. Later cohorts must repeat it exactly.

## Corpus files

The corpus directory has mode `0700`, and every file has mode `0600`. There is no export command. Apply the restrictions of the most restricted source to the whole corpus.

| File | Contents | Changes on import |
|---|---|---|
| `manifest.json` | `nemo.eval_author.tool_corpus.v1`: Compass pin, extractor digest, frozen split, imports with line counts and prefix digests, tool definitions by digest, file digests, reviews | rewritten |
| `imports/import-NNNN.json` | Cohort copy and digest, per-source receipts (`loaded`, `excluded` with reason, `already_imported`), accounting summary | new file |
| `traces.jsonl` | One row per imported trace: content digest, safe ids, family, group, partition, loss and redaction counts | appended |
| `calls.jsonl` | One `nemo.eval_author.tool_corpus_call.v1` row per selected call | appended |
| `accounting.jsonl` | One row per excluded source or trace, redacted link value, unpaired result, unsupported call or call outside the tool set | appended |
| `split.json` | Fixed group and partition for each hashed link key | grows |
| `observations.jsonl` | One observation per set of equivalent calls within a partition, with frequency, record IDs, families and traces | regenerated |
| `coverage.json`, `coverage.md` | Coverage by tool, outcome, input shape, family and case. Also reports missing fields, loader losses, redactions and accounting. | regenerated |
| `reviews/*.json` | Recorded review sheets | added by `record-review` |

## Call records

Each call row keeps evidence from its source:

- Source and trace: `source_index`, `source_sha256`, `trace_digest` and the safe IDs `trace_id`, `session_id` and `span_id`.
- Call: `call_id`, `call_index`, `server`, agent span and name, and `arguments`.
- Results: `content`, `content_recorded`, `source`, `error_status`, `subagent_refs` and `replay_exact` for every result.
- Context: `span_error`, timing, the issuing turn and its timestamp, and `prior_user_text`.

The `missing` field lists what the source did not record. The row distinguishes observations from inferences:

- Observed fields include `pairing` and `error_status`. The latter comes from the result's `is_error`, or from `span.error` if results appear only in span output. The `observed_state` field captures version keys such as `version` and `expected_version` in arguments and results. The `schema_status` and `schema_digest` fields follow `trace_view.tool_definitions_in_scope`.
- For `execution_order`, `order_basis` identifies the ordering rule. When every call has a distinct `ToolCall.index`, the corpus uses that Compass index. Otherwise it uses turn order across agents, then span-tree order as a fallback. The `ordinal` field always keeps span-tree order.
- The `inferred` fields include `reported_failure` and `failure_class` from the result's own error fields. They also include `empty_result`, `pagination_request`, `pagination_response` and `boundary` flags. When the same agent calls the same tool with the same arguments, `retry_of` identifies a retry after failure. After a non-failure, `repeat_of` identifies the repeat.
- The `outcome` is `success`, `failure`, `empty`, `unknown` or `unpaired`. The `outcome_basis` field says whether the outcome was `observed`, `inferred` or neither. An explicit non-error result counts as success even when its content describes a failed operation. For `page=1`, the extractor uses the page minimum from the scoped schema. If the minimum does not establish the numbering convention, the request classification stays unknown.

## Accounting

Every TOOL span in an imported trace is either a call row (`paired` or
`unpaired_call`) or an accounting row. Each import receipt checks that
`tool_spans = selected + not selected` and `selected = paired + unpaired`.
Accounting reasons:

| Level | Reason | Meaning |
|---|---|---|
| source | `load_refused` | The loader refused the source, for example because a run was incomplete. The receipt gives the loader's message without source content. |
| source | `load_failed` | The loader could not read or parse the source |
| trace | `scrub_failed` | The scrubber could not build a safe copy |
| trace | `duplicate_trace` | The same trace content (ignoring source links) is already in the corpus or this import |
| trace | `trace_id_imported_with_different_content` | The trace ID already exists with different content. The import keeps the earlier record and excludes the new version. |
| trace | `links_groups_frozen_on_both_sides_of_split` | The trace links groups already on different sides of the split |
| trace | `links_distinct_frozen_groups` | The trace links separate frozen groups in the same partition |
| link | `redacted_link_value` | The scrubber removed part or all of a link value. The importer skips that link. |
| call | `not_in_tool_set` | The tool is outside the cohort's `tool_set` |
| call | `tool_name_unrecorded` | The span names no tool |
| call | `subagent_not_loaded` | Compass could not load a subagent the call ran, so its work is unknown |
| result | `result_names_no_call` | A turn recorded a result that names no call |

## Split

Each trace has link keys for its session (or trace ID) and for every value of `link_argument_keys` in its call arguments. If `group_by_family` is set, the trace family is also a link key.

Traces that share any key form one group. A salted hash of the group's first key assigns the entire group to a partition. Later imports inherit the group and partition of any key they share. If a new trace connects two frozen groups, the importer excludes it to preserve earlier records. The import freezes the split before anyone uses the corpus to fit mocks or select failures. Filter observations by `partition` for development and held-out work.

## Privacy and replay limits

The safe copy uses an unsalted digest to give each identifier the same pseudonym across traces. This preserves relationships between traces.

Redaction can make distinct inputs look identical. Every email becomes `<redacted:email>`. Values under keys that look secret, including `page_token`, become `<redacted:secret>`. You cannot replay those values exactly (`replay_exact` and `replay_exact_arguments` are false).

When the same input produces different results, `conflict_kind` distinguishes two cases. If the arguments lost content during redaction, the conflict is `redacted_input`. Otherwise the corpus keeps the difference as `same_input_different_result`, which can reflect a state change or nondeterminism.

The safe copy drops source-specific span attributes. If only those attributes contain timing, the corpus reports it as missing.

## Rebuild rules

If the extractor, Compass pin, split, `ignore_result_keys` or `access` differs, the importer refuses the existing corpus. Build a new corpus instead. If your `split.json` records only partitions, rebuild from the original cohorts before you validate or sample. Repeating the same imports in a new directory produces byte-identical files.

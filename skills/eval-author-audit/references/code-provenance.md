<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Optional code provenance probe

Use this optional sub-step when an agent's skills, system prompt, or helper files contain example code. It checks if measured traces paste that code into tool calls.

Coverage measurement records which tools and behaviors ran. Code provenance records how many non-trivial lines in trace tool-call arguments match declared agent sources verbatim, plus which source files they came from. Treat the output as descriptive evidence alongside coverage, never as a pass or fail verdict.

## Run against a coverage report

Pass an aggregated `audit-coverage-report.json` and the agent's declared source files or directories (`--source` is repeatable):

```bash
uv run --with-requirements <skill_dir>/requirements.txt \
  <skill_dir>/scripts/audit_spec/code_provenance.py \
  --coverage-report .eval-author/audit-coverage-report.json \
  --source skills/ \
  --source prompts/system.md \
  --out .eval-author/audit-provenance-report.json
```

The probe resolves each unique measured trace from `input_reports`. It checks each trace digest against the coverage report bindings when present, then loads each trace through NeMo Compass (`atif`, `mlflow`, `gym`, or normalized `trace`).

## Run against direct traces or Harbor trials

You can also probe individual traces or Harbor trial directories without coverage aggregation:

```bash
uv run --with-requirements <skill_dir>/requirements.txt \
  <skill_dir>/scripts/audit_spec/code_provenance.py \
  --trace <path-to>/trajectory.json \
  --source-kind atif \
  --task-id <task-id> \
  --run-id <run-id> \
  --source skills/ \
  --out .eval-author/audit-provenance-report.json
```

Use `--trial-dir <harbor-trial-dir>` (repeatable) for Harbor trials that contain `agent/trajectory.json`. Pass `--root <repo>` outside the repository root so source labels stay repository-relative.

## Line rules and filters

- By default, the probe inspects every TOOL span and extracts string or list-of-string values under common code keys: `cell_source`, `cmd`, `code`, `command`, `content`, `diff`, `file_content`, `file_text`, `macro`, `new_str`, `new_string`, `patch`, `program`, `script`, and `source`. It also inspects raw string tool inputs.
- Pass `--tool <name>` (repeatable) to scan specific tools, and pass `--arg-key <key>` (repeatable) to override the argument keys.
- The probe strips leading and trailing whitespace on each line and compares the rest verbatim. It skips blank lines, lines shorter than `--min-line-chars` (default `8`), punctuation-only lines, Markdown code fences, and common line comments. Those skipped lines stay out of the denominator.
- When a trace has no non-trivial code lines, `copied_line_share` is `null` rather than `0.0`.
- Directory sources skip `.git`, `__pycache__`, symlinks, binary or non-UTF-8 files, and files over 1 MiB. The report records each skipped file in `warnings`.
- Output JSON stays content-free. It records line counts, copied-line shares, the longest contiguous block from one source, span IDs, argument paths, and 1-based source line numbers without raw trace or prompt text.

## Definitions

| Term | Definition | JSON field |
| --- | --- | --- |
| **Code line** | One line of a code argument in a tool call (`code`, `command`, `script`, `new_str`, and the other default keys). | `total_lines` |
| **Non-trivial line** | A code line with at least 8 characters without outer whitespace. Blank lines, punctuation-only lines, code fences, and line comments do not count. | `non_trivial_lines` |
| **Copied line** | A non-trivial line that matches a non-trivial line in a declared source exactly, without outer whitespace. | `matched_lines` |
| **Copied-line share** | Copied lines divided by non-trivial lines. Empty when a run wrote no non-trivial code. | `copied_line_share` |
| **Longest copied block** | The longest run of consecutive copied lines from a single source. | `longest_matched_block_lines` |
| **Declared source** | A skill, prompt, or helper file passed with `--source`. Lines that come from undeclared files count as original. | `sources` |

## Re-check and bind in the Audit coverage report

Re-check a saved report against current source and trace bytes:

```bash
uv run --with-requirements <skill_dir>/requirements.txt \
  <skill_dir>/scripts/audit_spec/code_provenance.py \
  --verify-existing .eval-author/audit-provenance-report.json
```

When `.eval-author/audit-provenance-report.json` exists, bind it into `report-content.json` automatically before rendering:

```bash
uv run --with-requirements <skill_dir>/requirements.txt \
  <skill_dir>/scripts/audit_spec/report_content.py \
  --repo . \
  --bind-code-provenance
```

This command verifies the saved provenance report, adds the provenance JSON (`kind: "code_provenance"`), every bound trace (`kind: "run"`), and every declared source file (`kind: "document"`) with digests, and sets `inputs.code_provenance`. A directory `--source` expands to one bound file per readable file, up to 1,000 files. Because `report-content.json` caps `sources` at 1,000 entries total across all audit inputs, `--bind-code-provenance` exits with an error telling you to narrow `--source` when the total would exceed 1,000.

Every bound trace, declared source, and linked coverage report must stay inside the repository without symlinks and appear in `sources`. When the provenance file binds a coverage report, `inputs.measurement` must select that same report. The renderer adds the **Code provenance** headline, interpretation notes, **By declared source** table, and **Per run** table beside the coverage tables. It also appends **Code provenance terms** under **Definitions** and links the JSON under **Scope and Execution Evidence**. In the HTML **Audit** tab, the **Per run** table collapses automatically when it has more than 10 runs.

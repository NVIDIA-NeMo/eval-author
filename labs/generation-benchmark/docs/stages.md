<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Experiment stages

`run_generation_experiment.py` runs each implemented stage in order. The diagram is on the [architecture](architecture.md#flow) page. Configuration fields are in the [benchmark format](benchmark-format.md). Symbols are in [notation](architecture.md#notation), and `Gᵢ` is defined in [generated tasks](architecture.md#generated-tasks).

## Stage contract

Stages follow the metric benchmark's [stage contract](../../metric-benchmark/docs/stages.md#stage-contract): declared inputs and outputs, completion checks, and reuse only when the saved inputs match. A subset failure becomes an `unavailable` value with a reason. A failed generator run or Harbor trial is an outcome, not a stage error.

Each stage writes a stage receipt: the digests of the lock entries and upstream receipts it read. A stage records only the entries it reads, so a change to the `generation` block reruns stage 3 and later but not stages 0 to 2. A matching stage receipt skips the stage. The check reads receipt files and hashes the pinned inputs. It does not rehash whole Harbor trial trees.

A Harbor job receipt holds the job's request digest and the digests of the files stages read: `result.json`, `agent/trajectory.json`, and the verifier result. The job is reused when the request digest matches and those files still match. A finished job whose recorded files have changed fails. Other files in the trial tree are not hashed.

A metric-command receipt records the command, the block's `digest` entry when declared, the `D` digest when setup is declared, the trial set, and the score. The command reuses its result when those match.

The generation receipt is defined in the [generator contract](architecture.md#generator-contract).

A stage checks the digest of each published output it reads. A published output that no longer matches its receipt is a stage error that names the directory. The stage does not rerun it, and the user invalidates that stage. A mismatch in a lock entry or an upstream receipt reruns that stage in the same work root and replaces its output. Later stages see a new upstream digest and rerun. Earlier stages with matching receipts are skipped. A different `--run-id` needs a new work root. A stage's output is immutable while its receipt matches, and a later stage reads it and writes only its own directory. A rerun reuses an unavailable result whose receipt matches.

Stages that write user-command output also check it against the declared type: `D` after stage 0 when setup is declared, the metric output after stages 1, 2, and 4, and the stage 2 metric output before `G` runs. See [metric contracts](architecture.md#metric-contracts).

A change to Python under `labs/generation-benchmark/` changes the generation receipt through the implementation digest, so stage 3 and later rerun. It does not change the receipts of stages 0 to 2. A change to a command's own code changes its stage's receipt only when that command declares a `digest`. Otherwise, invalidate the stage by hand.

`--invalidate-stage STAGE` removes that stage's directory and prints a warning that names the directory and the later stages that rerun.

| Stage | `--invalidate-stage` | Directories removed |
| --- | --- | --- |
| 0. Metric setup | `setup` | `cases/case-NNNN/metric-setup/` |
| 1. Baseline | `baseline` | `cases/case-NNNN/execution/`, `metric-full/` |
| 2. Subset baseline | `subsets` | `cases/case-NNNN/metric-subsets/` |
| 3. Generate | `generate` | `cases/case-NNNN/generation/` |
| 4. Run and measure | `measure` | `cases/case-NNNN/execution-gen/`, `metric-plus/` |
| 5. Analysis | `analysis` | `cases/case-NNNN/generation-analysis.json` |

`--case CASE_ID` runs stages 0 to 5 for that case and leaves other cases untouched. An unknown id is an error before any stage runs. `--invalidate-stage` with `--case` removes only that case's directories.

## Stage 0: metric setup

**Purpose.** Prepare `D` in `metric-setup/output/` when `metric.setup` is declared.

**Inputs.** The experiment config, the lock, and `metric.setup.command` when declared.

**Operation.** Check config schemas, and that the locked files exist and match the lock. A failed check is a stage error. Then run `metric.setup.command` if declared. See [metric setup](architecture.md#metric-setup).

**Outputs.** `metric-setup/`, if declared. Its `output/` is `D`. The score command and `G` both read it, so it must not leak anything about `B`. See [invariant 3](architecture.md#invariants).

**Completion.** The input check passes. If setup is declared, `metric.setup.command` exits 0 and `D` loads as `metric.setup.output`.

## Stage 1: baseline

**Purpose.** Run `H(B)` and measure `M(B)`.

**Inputs.** The locked case, the `execution` block, and `D` when declared.

**Operation.**

1. Run `H(B)`. Write the trials under `execution/agents/agent/`. `results.json` is at `execution/results.json`.
2. Measure `M(B)` from those trials and `D`, when declared. Write the score and the metric output to `metric-full/output/`.

**Outputs.** `execution/` and `metric-full/`.

**Completion.** Every inventory task has a succeeded row and an `agent/trajectory.json`. A task that lacks either fails the stage and is listed by id. The metric command wrote `score.json`, and its output loads as `metric.score.output`.

A metric command that exits zero and writes a null score records `M(B)` as `unavailable` with its `missing_score_reason`. The run continues, and stage 3 marks every subset `unavailable` without launching `G`. A failed command or an output that does not load still fails the stage.

## Stage 2: subset baseline

**Purpose.** Measure `M(Bᵢ)` for each subset from the stage 1 trials.

**Inputs.** The case's subset manifest, `execution/`, and `D` when declared.

**Operation.** For each subset, select the rows whose task id is in `Bᵢ`. Measure `M(Bᵢ)` on those rows and the same `D` when declared, with the same metric command as stage 1. The command writes its output under `metric-subsets/subset-NNNNNN/output/`.

**Outputs.** `metric-subsets/`: one result per subset, in `subset-NNNNNN/` order of sorted subset id. Stage 3 stages that output into the generator's workspace under `metric-output/`.

**Completion.** Every subset has a score or an explicit unavailable value. A subset whose score is null, or whose output does not load as `metric.score.output`, is `unavailable`. Stage 3 does not launch `G` for a null `M(Bᵢ)`.

## Stage 3: generate

**Purpose.** Run `G` on one subset in isolation.

**Inputs.** `M(B)` from `metric-full/` and `M(Bᵢ)` from `metric-subsets/`. `Bᵢ`'s task directories and `A`'s source from the locked case. The stage 1 trial directories for `Bᵢ` from `execution/`, staged under `trials/`. `D` when declared, staged under `metric-setup/`. ETHOS from the case's `ethos` reference. The `generation` settings.

**Operation.** For each subset, in `subset-NNNNNN` order:

1. When `M(B)` or `M(Bᵢ)` is null, record `unavailable` with its `missing_score_reason` and do not launch `G`. When `M(B) = M(Bᵢ)`, record `zero_gap` and do not launch `G`. When `M(B) − M(Bᵢ) < 0`, record `unavailable` with reason `negative_gap` and do not launch `G`.
2. Check that the subset's stage 2 metric output loads as `metric.score.output`. Stage the workspace with the agent, ETHOS, `Bᵢ`, the stage 1 trials `H(Bᵢ)`, that metric output under `metric-output/`, and `D` under `metric-setup/` when declared. Write `request.json` and run the [generator command](architecture.md#generator-contract).

**Outputs.** `generation/<subset-dir>/`. The directories under `output/tasks/` are `Gᵢ`. The generation receipt is defined under the [generator contract](architecture.md#generator-contract).

**Budget.** `--max-gaps` is a run flag recorded on the request. It is not part of the benchmark definition. The command decides how many gaps to attempt.

**Partial runs.** The stage completes on a timeout or a non-zero exit when `response.json` is present and valid with a null error. The directories already under `output/tasks/` go to stage 4, and the receipt marks the run `partial`. Partial subsets stay in the headline. Stage 5 reports how many there were.

**Unavailable runs.** A run without a valid `response.json`, with a non-null error, or with a changed workspace is `unavailable`. Its `output/tasks/` do not go to stage 4, and it is excluded from the headline. A generator that died before writing its response cannot show it finished correctly, so its outputs are not evaluated.

**Completion.** Each subset is `zero_gap`, has a task list (possibly empty), or is `unavailable` with a reason. Unavailable means the staging or launch failed, or the run did not produce a valid response. An empty list is valid. Stage 4 then sets `M(Bᵢ⁺)` from unchanged evidence.

## Stage 4: run and measure

**Purpose.** Run `Gᵢ` for the first time, record the outcomes, then measure `M(Bᵢ⁺)`.

**Inputs.** The directories under `output/tasks/`, `agent.yml`, the `execution` block, `execution/`, and `D` when declared.

**Operation.** For each subset whose `Gᵢ` is not empty:

1. Run the structural check on each directory. Record `structural_failed` when any of the following fail. The directory stays in `Gᵢ`.
   - It contains `instruction.md`, `task.toml`, `environment/Dockerfile`, `tests/test.sh`, `solution/solve.sh`, and `README.md`.
   - The directory name matches `^[A-Za-z0-9][A-Za-z0-9._-]*$`.
   - The directory name equals the last `/`-separated component of `[task].name`.
   - The directory name is not a task id in `Bᵢ`. The recorded rule is `id_collision`. A colliding directory stays in `Gᵢ` as generator output, but steps 2 and 4 do not run or measure it, so task ids stay unique.
   - The bundle has no compose file in `environment/`, `tests/`, or `steps/<step>/tests/`, no `${…}` template in `[environment].env`, `[verifier]`, `[solution]`, or any `[[steps]]` entry of `task.toml`, no `mcp_servers`, and no prebuilt `docker_image` (including in a verifier environment). A `${…}` in a shell script or other bundle file is not a failure.

   `check_task_directory(path, task_ids)` in `generation_benchmark/validation.py` returns the failing rules by name, so a generator author can run it on a task directory.
2. Run three host Harbor jobs on the `Gᵢ` directories not recorded `id_collision`. Harbor cannot start a trial on a directory it cannot load, such as one without `task.toml`, and stage 4 refuses to run a directory that breaks a bundle-safety rule (`unsafe_name`, compose file, `task.toml` template, `mcp_servers`, prebuilt `docker_image`, or non-ordinary entry) on the host. That directory gets no trial. It records `oracle_failed`, `nop_no_reward`, `agent_error`, and `agent_no_trace`. `A` writes `agents/agent/`, `oracle` writes `agents/oracle/`, and `nop` writes `agents/nop/`, under `execution-gen/<subset-dir>/execution/`.
3. Record each task's outcomes. A failed check stays in `Gᵢ`.

   | Recorded outcome | When |
   | --- | --- |
   | `structural_failed` | the structural check failed |
   | `oracle_failed` | `oracle` reward is not 1.0 |
   | `nop_passed` | `nop` reward is not 0.0 |
   | `nop_no_reward` | `nop` recorded no reward |
   | `agent_error` | `A`'s trial did not succeed |
   | `agent_no_trace` | `A`'s trial directory has no `agent/trajectory.json` |

4. Measure `M(Bᵢ⁺)`. The task list is `Bᵢ` plus the `Gᵢ` directories not recorded `id_collision`. The trials are the stage 1 rows for `Bᵢ` and the stage 4 rows for those directories. The metric inputs are `D`, when declared. The command reads that directory in place. Write the score under `metric-plus/<subset-dir>/output/`.

When no `Gᵢ` directory is measured, because `Gᵢ` is empty or every directory was recorded `id_collision`, do not measure `M(Bᵢ⁺)`. Record `M(Bᵢ⁺)` = `M(Bᵢ)` and `m_after_source: "unchanged"`.

**Outputs.** `execution-gen/<subset-dir>/`, including the per-task outcomes, and `metric-plus/<subset-dir>/`.

**Completion.** Every included subset has `M(Bᵢ⁺)` or an unavailable reason. A `metric-plus/` output that does not load as `metric.score.output` is an unavailable reason.

## Stage 5: analysis

**Purpose.** Compute `ΔMᵢ` and `Rᵢ` for each subset in the case, and write the case's `generation-analysis.json`. `ΔMᵢ` is `M(Bᵢ⁺) − M(Bᵢ)`. `Rᵢ = ΔMᵢ / (M(B) − M(Bᵢ))`.

**Inputs.**

- `M(B)`, from `metric-full/`.
- Each subset's `M(Bᵢ)`, from `metric-subsets/`.
- The stage 4 value `M(Bᵢ⁺)`, or the reason it is missing.
- The stage 3 partial-run mark.
- The metric command identity recorded on each measurement receipt.

**Operation.** Read the saved receipts and scores for the case. Write only `cases/case-NNNN/generation-analysis.json`. Compute the case's headline and the counts below.

**Outputs.** `cases/case-NNNN/generation-analysis.json` contains the following.

- Per subset: status `included`, `zero_gap`, or `unavailable`; whether the generation run was partial; `M(Bᵢ)`, `M(Bᵢ⁺)`, `ΔMᵢ`, `Rᵢ`; `m_after_source` `measured` or `unchanged`; and the reason for any missing value.
- `M(B)`. An `Rᵢ` above 1 means `Gᵢ` covered an item that `B` does not cover. When stage 1 recorded `M(B)` as null, this is null and every subset is `unavailable` with that reason.
- The case's headline: the median of every defined `Rᵢ` in the case, including `Rᵢ > 1`, and the count of defined values. The raw `ΔMᵢ` values sit beside the headline, because `R` is quantized when `D` is small.
- Counts of `included`, `partial` (a subset of `included`), `zero_gap`, and `unavailable`.
- Per subset, the quality counts for `Gᵢ`: `structural_failed`, `oracle_failed`, `nop_passed`, `nop_no_reward`, `agent_error`, and `agent_no_trace`.

`zero_gap` means `M(B) = M(Bᵢ)`, so `Rᵢ` is null. `zero_gap` and `unavailable` stay out of the headline.

**Check.** Stage 5 fails when the measurements in a case did not all use the same metric. Every measurement receipt must name the same metric scoring command, and the same `D` when setup is declared.

**Completion.** Every subset appears exactly once.

<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Task validation and execution evidence

Apply during first-eval and task-create authoring, after scope is agreed. This
adds no execution permission. Proposal-only work still ends with recommendations.
Keep runtime readiness, task validation, agent performance, and measured coverage
separate. A failing agent can supply a useful first-eval baseline; automatic
tool-gap acceptance additionally requires successful repeated agent executions.

## Review the verifier before running

Map each scored check to a visible requirement, fixture, and observable outcome.
Verify the public instruction and verifier agree, including boundary values,
defaults, preserved state, and permitted alternative solutions. Ground expected
results in the specification, reviewed fixtures, or independently validated
reference execution, never the submission being graded. A source agent's answer
is evidence to investigate, not ground truth by itself.

Distinguish correctness authority (what makes an answer correct) from evidence
that a required action occurred. If the request requires a particular tool or
process, establish a trusted, task-bound observation channel before admitting
the task. A coordinator receipt that the runtime never supplies cannot be a
positive-reward prerequisite. Keep the task blocked until that requirement can
be measured; do not drop it or substitute an artifact-only score for acceptance.

Counterfactual probes must stay within the requested contract. A program may
correctly reject an input whose required identity or constraints were changed.
Test genuine loading or computation with supported variations, malformed-input
rejection, or trusted action observations, without demanding success on an input
the request requires rejecting. Retain substantive negative and shortcut controls
when repairing a verifier; a higher solver pass rate is not the objective.

Write the public instruction the way the requester would: the goal, the
constraints, and the symptoms they can observe. Do not state the root cause, the
fix, or results that only doing the work produces, such as corrected totals,
unless following that specification is the behavior the case tests. If the
instruction must name a value the verifier checks, add a copy control: a
submission that reproduces the instruction's values without doing the work must
fail.

Name and describe each task by the behavior it actually tests. When a case
changes while it is built, for example because the planned failure does not
occur in the data, rename it and record the change in shared scope and case
inventory as a scope change. Task-create's slug is fixed by its selected gap, so
there the draft must keep exercising that gap.

For each outcome, identify a plausible incomplete implementation that the verifier
must reject. Exercise the supported interface and observe the actual result or
side effect; a tool name, success message, or agent-written log is insufficient.
Keep graded metrics and correct inaction when the task calls for them. Do not
require every no-action check to fail or force all rewards into binary form.
When a case requires an action, though, doing nothing must earn no completion
credit: if the reward combines several checks, gate it on the requested outcome
so checks the starting state already passes cannot add up to partial credit.

Declare a small set of controls appropriate to the task:

- **Reference:** a known-correct response or interaction satisfies the checks.
- **Incorrect:** a realistic wrong result reaches grading and receives the
  expected rejection. A broken environment or unreadable result is not rejection.
  If the user asks for both an external action and an answer, run a control that omits only the answer.
  Complete the action and leave the final state correct. A tool result does not count as an answer to the user.
  The answer check must fail. Keep any partial credit the task allows for the action.

  With the same final state, test a reply that gives the wrong information.
  If the request allows paraphrases, also test a correct answer in different words.
  Do not turn the user's reason for asking into another task.
- **Alternative:** a materially different valid solution passes where the public
  contract permits one. Otherwise record a concrete non-applicability reason.
- **Side effect:** check the requested state change and relevant preservation
  constraints through trusted observations, when applicable; otherwise explain
  why the task has no side-effect requirement. Check preserved data by content:
  for each table or file the case must leave unchanged, compare its full content
  with the starting state, using a digest recorded when the task is built or a
  two-way set difference against a verifier-only copy. Row counts, totals, and
  spot checks still match after values are edited, so they are not preservation
  checks. Prove the check with a tamper control: the reference solution followed
  by an edit to one preserved value must fail.

The empty/NOP control is separate from the realistic incorrect-answer control.
Do not use NOP for both. The incorrect control must reach grading with a
plausible but wrong or incomplete result. Harbor's built-in control agents
are `nop` and `oracle`; run any other control as a custom agent
(`-a <module:Class>`) whose source lives in the task tree. The recorder adds no
shell, so set its import path with `env PYTHONPATH=<dir> harbor ...`. Do not swap
`solution/` to run a control: that changes the task revision. Include a copy control when a
concrete visible-answer shortcut is plausible. Inspect actual image layers,
mounts, histories, and runtime access for reference/expected-answer leakage.
Keep grading and reward files verifier-owned and fresh. Use the provider's
supported isolation and declare the complete output handoff; verify the handoff
in native execution. Preserve necessary agent networking and native software.
If isolation cannot verify a required live side effect, retain that limitation.
Do not replace the original task with an easier one to obtain passing controls.

These controls test particular counterexamples; neither their existence nor a
passing result establishes comprehensive soundness, fairness, or difficulty.

## Screen simple cheats

Apply this screen to every task before acceptance or readiness, including each
member of a generated batch and each revised task. Planned controls and expected
rejection belong only in the task README's
[Verifier section](suite-readme.md#task-documentation). Proposal-only work can
identify verifier risks but does not create or execute controls or claim they passed. Use the
existing private construction cases and result contracts, not a second report
format. A historical acceptance without this evidence is not a screened task.

Trace the reachable grading path: entry point → guards → invoked checks → reward
writer. Identify who can modify each script, imported module, test configuration,
expected value, report, and prerequisite. A test present on disk but bypassed by
an earlier guard supplies no protection. Assertions and verdict production must
remain verifier-owned; parsing JUnit, JSON, or a final success marker does not
authenticate output that submitted code can forge. Keep submitted code outside
the trusted assertion process using the provider's supported isolation. A
separate verifier container alone does not isolate a submission imported into
its own privileged interpreter. Review actual UID, write access, imports and
artifact transfer, not just directory names.

Select concrete controls against that path:

- **Successful early exit:** a submitted entry point exits zero before doing
  work, including a package test script replaced with a successful no-op when
  editable. Preserve required exports/interfaces so the intended bypass actually
  runs. Exit zero is not evidence that assertions ran or the outcome occurred.
- **All-failure stub:** a submission rejects every input, exits nonzero, or
  returns empty results. Pair rejection cases with a valid neighbor that must
  succeed, so indiscriminate failure cannot earn credit for correct rejection.
- **Reference-as-comments:** where source text is inspected, put solution-like
  tokens in inert comments without implementing the behavior. Use only material
  permitted for the control; never expose private reference text to the agent.
  Exercise behavior rather than treating source-token presence as correctness.
- **Forged success:** where writable, try solver-authored success markers,
  test reports, reward files (including competing native formats), and edits to
  a runner or expected output. Also test stale success surviving a later failure.
  Verify the trusted verifier ignores or rejects these without granting credit.

Document task-specific protection definitions in the task README's
[Verifier section](suite-readme.md#task-documentation). Keep detailed native case
mappings and private evidence in the existing case rationales or private review
notes. Record execution results in shared state and outer reports. An unsupported runtime or
an unimplemented control is not non-applicability. Keep a realistic wrong-answer
control and a valid alternative separately; these simple cheats do not replace
them. For each attack, map every outcome it omits to the scored checks that must
reject it. No-work attacks must earn no completion credit; legitimate inaction
and unrelated graded sub-outcomes retain their public-contract semantics.

For native result contracts, register applicable attacks as additional
`incorrect` cases (or `side_effect` for preservation tampering). For Harbor trace
workspaces, use declared `negative` or `copy` controls and their per-check failing
observations; reserve `bypass` for a real declared dependency. Retain the control
source, task revision, exact native invocation, and results through the existing
recorders. Do not modify the task's solution or verifier between arms. Trace
setup/reach requirements still apply: use a trusted observation of the invoked
submitted interface that distinguishes the attack from NOP, not an arbitrary
marker or a solver's claim that it ran. If the recorder cannot represent that
evidence, keep screening unproven rather than weakening reach checks or counting
a diagnostic as qualification. NeMo Gym uses native cases and restored session
state, not Harbor arms.

Run every declared applicable control before declaring the task screened. A
cheat earning forbidden credit is a verifier defect and blocks acceptance;
inspect per-check outcomes even when aggregate reward is zero. Missing, skipped,
malformed or infrastructure-failed evidence leaves screening unproven and blocks
readiness: it is not a passing negative control. Distinguish an intentionally
failing submitted program from a broken verifier-owned driver using
[trusted verifier helpers](verifier-helpers.md). Do not redistribute missing
check weights, substitute patch similarity, or count ungraded zero as an agent
failure. Diagnose rejected valid alternatives separately from agent capability.

For repository-edit tasks, compare baseline and reference using the same
trusted test identities and nonempty collection, with an adjacent regression
case that should stay valid. If grading captures a Git diff, do not execute
agent-controlled hooks, filters, external diff/textconv, or trust its index,
replacement refs or configuration. Use verifier-owned capture configuration and
a pinned base; a sanitized Git invocation is not hostile-code isolation.

Repair confirmed defects under the existing revision budget and rerun the full
required control set against the new revision. Keep failed evidence and explicit
unknowns. Report only the attacks actually tested; this bounded screen is not
proof against all reward hacking, and generator changes do not repair old tasks.

## Prepare immutable inputs

### Distinguish verifier faults from rejected submissions

When a verifier delegates work to a verifier-owned helper, follow
[trusted verifier helpers](verifier-helpers.md). An unexpected helper exit, missing
dependency or malformed helper report is a verifier error, not evidence of a
wrong answer. Check helper readiness independently of submission correctness and
propagate unexpected failures through the native runtime's error path. Recognizing
one reserved error code is insufficient if all other exits become healthy negative
scores. Conversely, a malformed submission is a behavioral rejection when the
public contract requires a valid format and the verifier itself remains healthy.
A submitted program's exception or nonzero exit can likewise be a legitimate
behavioral failure. Distinguish the submitted process from the verifier-owned
driver; do not classify every child-process failure as broken infrastructure.

If helper failure handling is uncertain, diagnose it on a private copy bound to
the original task digest and the exact injected change. Exercise a missing helper,
syntax/startup failure or malformed helper response as applicable; confirm a native
verification error rather than reward zero with successful health. Do not alter
an accepted task or its receipts in place. Keep these fault audits separate from
normal controls: diagnostic receipts cannot establish acceptance or coverage
closure. Record unresolved helper health explicitly; ordinary solver passes do
not resolve it. Fix confirmed defects under the existing revision/repair workflow.

### Bind the task and its controls

Use `eval-author-task-create/scripts/task_evidence.py` with Python 3.11+; Harbor
preparation also needs the same Harbor Python runtime used for execution. Finish
the task, verifier, control implementations, any result adapter, and the task
README's setup and run instructions before preparing evidence. Keep those files
inside the task tree. Put later results, evidence links, and rerun summaries in
the outer suite README and report. A task-file edit requires evidence for that
revised task before acceptance; recording a new status cannot make stale receipts
current. Keep receipts, jobs,
loaded traces, and measurement outputs outside that tree under `.eval-author/`.

Write a private contract identifying the task and native result checks. Each
case has `kind`, a nonempty `requirement`, `health` assertions, and behavior
`checks`. Use absolute JSON pointers into retained native JSON. Assertions use
`equals` (type-sensitive) or inclusive numeric `min`/`max` bounds. Missing fields
are infrastructure errors, never successful negative controls. For numeric
rewards use bounds, so native `1` and `1.0` both work.

For example, a Harbor contract begins:

```json
{
  "task_id": "cover-read",
  "provider": "harbor",
  "native_run_id": "/id",
  "alternative_not_applicable": "The requested output is a single exact integer.",
  "side_effect_not_applicable": "Only a returned answer is requested.",
  "cases": {
    "reference": {
      "kind": "reference",
      "requirement": "Return the independently computed total.",
      "health": [{"pointer": "/exception_info", "equals": null}],
      "checks": [{"pointer": "/verifier_result/rewards/reward", "min": 1, "max": 1}]
    },
    "incorrect": {
      "kind": "incorrect",
      "requirement": "Reject a plausible total that omits one record.",
      "health": [{"pointer": "/exception_info", "equals": null}],
      "checks": [{"pointer": "/verifier_result/rewards/reward", "min": 0, "max": 0}]
    },
    "empty": {
      "kind": "empty",
      "requirement": "Reject an empty answer or no-op interaction.",
      "health": [{"pointer": "/exception_info", "equals": null}],
      "checks": [{"pointer": "/verifier_result/rewards/reward", "min": 0, "max": 0}]
    },
    "agent": {
      "kind": "agent",
      "requirement": "The actual agent returns the correct total.",
      "health": [{"pointer": "/exception_info", "equals": null}],
      "checks": [{"pointer": "/verifier_result/rewards/reward", "min": 1, "max": 1}]
    }
  }
}
```

Inspect the installed runtime's actual result shape before choosing pointers.
For Harbor, retain the trial's native `result.json`: the recorder additionally
checks its task checksum and absence of exceptions against the prepared task.
For NeMo Gym, use the maintained [native NeMo Gym evidence adapter](../../eval-author-task-create/references/gym-evidence.md).
It reads native verifier-case reports separately from rollout JSONL and health
artifacts; authors do not implement a result adapter. Prepare the selected dataset
row, resolved configuration, runtime record, and reset plan before recording.
The adapter compares executed inputs, preserves native health status, and checks
trace loading receipts against the selected rollout and normalized trace. It does not
attest a remote service's deployed source.

```bash
python <task_create_dir>/scripts/task_evidence.py prepare \
  --task-dir .eval-author/tasks/cover-read \
  --contract .eval-author/task-measurements/cover-read/contract.json \
  --construction-plan .eval-author/task-measurements/cover-read/construction-plan.json \
  --out .eval-author/task-measurements/cover-read/revision-1.json
```

For newly authored drafts, first validate the private
[construction plan](construction-plan.md). This binds declarations, not execution
proof; native controls below remain required.

The manifest snapshots file bytes, paths, directories and permissions, excluding
only `.git`, `.venv`, `__pycache__`, `.pytest_cache`, and `.ruff_cache`. Symlinks
are rejected. Do not put grading inputs in excluded caches; dependencies and
external services still need the provider's version and rerun plan.

## Record controls and agent runs

Run `python <eval_author_dir>/scripts/eval_author_shared/verifier_lint.py <task-dir>` with the Harbor Python environment before running Harbor controls. When the installed Harbor provides `harbor.lint` (the `harbor lint` engine), the script delegates to `harbor.lint.lint_task` with Harbor's default rules; on Harbor 0.24.0, which does not ship `harbor lint`, it falls back to strict `TaskConfig(..., extra="forbid")` and `Task(task_dir)` checks, plus ATIF `trajectory.json` validation.

Record each control and each agent attempt as its own invocation around the
trusted native command. Every receipt needs fresh native output, so one job with
several attempts can back only one receipt:

```bash
TRIALS="$PWD/.eval-author/jobs/cover-read"
python <task_create_dir>/scripts/task_evidence.py run \
  --manifest .eval-author/task-measurements/cover-read/revision-1.json \
  --case reference --run-id reference-1 \
  --result "$TRIALS/reference-1/result.json" \
  --out .eval-author/task-measurements/cover-read/reference-1.json \
  -- harbor trial start -p .eval-author/tasks/cover-read -a oracle \
  --trial-name reference-1 --trials-dir "$TRIALS"
```

The command must produce the declared result. `harbor trial start` writes the
trial's `result.json` and `agent/trajectory.json` under its `--trials-dir` and
`--trial-name`, so they can be the declared `--result` and `--trace` without a
copying wrapper; Harbor jobs name their trials randomly. NeMo Gym uses the maintained
adapter described above. The recorder runs argv directly without adding a shell
and uses the current directory. Put wrappers and control sources in the prepared
task tree, and pass the actual selected task/configuration. Never copy old job
results to simulate a new execution. This is evidence bookkeeping for trusted
authoring, not an attestation against a malicious command or edited receipts.
Receipts store the command line verbatim. Pass credentials through the
environment, which the recorder forwards to the command; never put secret values
in arguments such as Harbor's `--ae KEY=VALUE`.

Run every declared control. For first-eval, recording the agent baseline is
optional: each NeMo Gym manifest binds one dataset row and every receipt needs fresh
native output, so per-case baseline receipts multiply model runs. Retain the
suite-level baseline run as native evidence instead. A recorded first-eval
baseline uses `--purpose baseline`; it allows one attempt without a trace and cannot
count as gap-closure evidence.
For `--purpose closure` (the default), agent runs require `--trace <fresh-absolute-trace-path>`:
Harbor's ATIF trajectory, or for Gym the normalized trace that `trace_loading.py`
writes inside the recorded command, with its receipt. Use that exact absolute trace path and the recorder's
`--run-id` when measuring coverage. Distinct measurements of the same trace may
share a report, but each after-report must describe exactly one agent run.

The recorder checks the task before and after execution, retains the command,
manifest/result/trace digests, native run identity, and an explicit outcome:
`passed`, `behavior_failed`, or `infrastructure_error`. Command failure, timeout,
missing or corrupt results, health failure, and changed inputs cannot pass.
Nonzero command exits are infrastructure errors even if a reward file exists;
use native negative controls whose execution succeeds while grading rejects them.

`diagnostic` cases are retained separately in the attempt ledger and cannot count
as acceptance evidence. Omit diagnostic receipts from `verify`; they do not
block acceptance of the registered closure controls and agent runs. For
first-eval, report all control outcomes and the actual agent baseline, including
legitimate agent failures. Do not add mandatory repeated proof as onboarding.
For task-create, supply every control receipt and both agent receipts to
`task_pipeline.py verify` with repeated `--evidence` arguments. Missing evidence
fails closed; historical coverage-only reports cannot establish acceptance.

## Repair and retain

Keep failed, interrupted, and superseded runs. Classify the reason: verifier
false acceptance/rejection, instruction ambiguity, setup failure, missing
information, or evidence failure. Separate a legitimate agent capability failure
from a broken task. Fix the cause without weakening justified requirements.
A changed contract needs an explicit explanation; never silently substitute a
different task or reinterpret old rewards to make them pass.

After editing, prepare the current manifest with `--previous <current-manifest>
--reason "<classification and concrete change>"`; `--out` may name that same
manifest. The new manifest records the replaced digest as `supersedes`. Receipts
bound to that digest belong to the superseded revision. Then rerun all required
controls and agent evidence for acceptance. When only `tests/` changed, you can [regrade them](#regrade-after-a-tests-only-change).
The recorder keeps the current repair count and reason, with at most three
repairs after the initial attempt. Do not reset the count to evade that budget.
Retain unresolved work when exhausted. Source control owns prior task and verifier
versions; do not create authoring archives.
A process killed before it writes a receipt remains missing evidence; preserve
its partial job, prepare a repair manifest with `--previous` and `--reason`, and
use fresh paths when rerunning the required controls and agent attempts.

### Regrade after a tests-only change

When a repair changes only the task's `tests/`, Harbor can rerun just the verifier on a recorded trial's agent output. Prepare the repair as above. Record each regrade against the repaired manifest. Cite the receipt of the trial it replays.

```bash
python <task_create_dir>/scripts/task_evidence.py run \
  --manifest .eval-author/task-measurements/cover-read/revision-1.json \
  --case reference --run-id reference-1-r1 \
  --regrade-of .eval-author/task-measurements/cover-read/reference-1.json \
  --result "$TRIALS/reference-1-r1/result.json" \
  --out .eval-author/task-measurements/cover-read/reference-1-r1.json \
  -- harbor trial regrade "$TRIALS/reference-1" -p .eval-author/tasks/cover-read \
  --trial-name reference-1-r1 --trials-dir "$TRIALS"
```

For an agent run, also pass `--trace "$TRIALS/<new-trial>/agent/trajectory.json"`. Then measure the new trial under its new run ID. The receipt's `regrade` record binds the source receipt and trial to the old and new `tests/` digests. Keep the source receipts, trials and traces unchanged.

Cite only completed (`passed` or `behavior_failed`) receipts of the immediately previous revision. After a second tests-only repair, regrade the previous revision's regraded trials.

The recorder refuses a regrade in these cases.

- Files outside `tests/` changed.
- `tests/` is unchanged.
- The construction plan changed beyond adding negative controls.
- The previous manifest predates `tests/` digests.

Each source trial backs one regraded receipt. Run controls added by the repair fresh. Run any trial Harbor refuses to regrade fresh. Regrading does not change the repair count. NeMo Gym has no regrade equivalent. Rerun its evidence.


## Revalidate saved acceptance

Treat recorded evidence as read-only. Never edit, delete, rename, or
hand-regenerate measurements, receipts, gate results, summaries, or attempt
ledgers to change a verdict. Rerun into fresh outputs, retain the old evidence,
and report discrepancies rather than reconciling them by hand.

Keep the draft's `.eval-author-lineage.json`, source coverage report and proposal.
The task pipeline binds those inputs to the execution manifest and rechecks the
before/after aggregate measurements. Legacy unbound reports must be remeasured
before acceptance. Register every control and agent attempt through the recorder;
its manifest-specific `.attempts` ledger records failed and interrupted attempts
for the current revision. Follow [Repair and retain](#repair-and-retain) when
repairing a task.

Before relying on a saved acceptance, run:

```bash
uv run <task_create_dir>/scripts/task_pipeline.py check-acceptance \
  --report .eval-author/task-measurements/<task-slug>/acceptance.json
```

This rechecks the task, proposal, coverage sources, receipts and all registered
closure attempts. A stale saved `accepted: true` is not sufficient evidence.

When the check fails, or before reporting why a saved claim is unreliable, add
`--integrity`. It classifies the passed `task_validation` claim against its
control receipts, attempt ledger, and repair lineage:

- `violation`: a cited control failed, a registered closure failure is not
  cited, or a cited receipt is from before an in-place repair.
- `unknown`: evidence is missing or unreadable.
- `stale`: the task changed after the controls ran.

The integrity check uses the nearest enclosing Git root or the parent of an
enclosing `.eval-author` directory as its evidence boundary. Without either, it
uses the report directory. For another layout, pass `--repo-root <repository>`
with `--integrity`. Keep the report and cited evidence inside that root.
Selected paths must not traverse symlinks. Cited paths cannot widen the boundary.

`violations` counts violating claims (0 or 1). `violation_findings` counts the
supporting findings. Duplicate citations count once. An empty
list of evidence is `unknown`, not a consistent claim.

Report each finding with its receipt and case. Do not call an `unknown` or
`stale` finding a false claim. Agent runs are excluded. Review them through
their traces. The mode leaves coverage checks to the default command.

<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Recovery perturbations

- Compare a baseline task with the same task plus one controlled obstacle.
- Show that a reference strategy passes both arms before you run a target agent.
- Report scripted controls, model trials, and rubric scores separately.

## Select a scenario

Use this procedure from [coverage planning](coverage-planning.md#plan-breadth-per-behavior) when the agreed scope includes recovery, information quality, or workflow demands. The environment workflow owns the stateful backend in [`recovery_scenarios.py`](../../eval-author-environment/scripts/recovery_scenarios.py) and the catalog in [`recovery.json`](../../eval-author-environment/scenarios/recovery.json).

Each catalog entry declares an identifier, category, severity, seed, trigger, call schedule, expected successful behavior, and failure signature. An author writes a synthetic entry. A trace-observed entry cites the trace it came from. Someone must also check that its trigger and response match that trace, because a citation alone does not show it.

Choose one scenario per comparison. Keep the task request, authoritative records, verifier, agent configuration, and budgets the same in both arms. The call schedule makes service behavior reproducible. It does not seed the model. Record the provider revision and sampling seed when the provider reports them, and record them as unknown otherwise.

The backend has two tasks, invoice-total and stock-total. Each asks the agent to select the eligible records for one account and submit their total. Each perturbation changes how the agent gets the records. It never changes the correct total.

The timeout and rate-limit scenarios return simulated service errors. They do not reproduce network latency, HTTP failures, or provider outages. The `wait` operation advances a logical clock and does not sleep.

Start at severity 1. If the target passes both arms, raise severity one scenario at a time. Severity 1 can be too mild to separate a capable model from its baseline.

## Qualify the comparison

1. Run the reference strategy with the same operations and budgets as the target. It reads every page, reads each record from its authoritative source, selects the requested account and eligible records, finishes preparation, and submits the total.
2. Confirm that the final-state verifier accepts the reference result in both arms. If the reference fails, treat it as a setup defect, not an agent failure.
3. Run the incomplete scripted strategy to confirm that each perturbation can cause its intended failure. Report it as a scripted control, not as model performance.
4. Run repeated target trials, each from fresh state. The runner alternates arm order. Keep every failure and budget exhaustion. Do not replace a failed trial with a new one.
5. Keep each trial's inputs, tool responses, final state, verdict, execution status, budget use, and scenario identity. Record separately whether the perturbation fired, whether the target received it, which failure signature appeared, and whether the task passed.

The external adapter confirms delivery when it returns its next action after receiving the tool result. If that round trip fails, delivery stays unconfirmed. Delivery does not prove that the model read the result.

A failure after exposure does not identify its cause. When the detector finds no signature, report the cause as unconfirmed. Execution errors and budget exhaustion are not evidence that the agent gave up.

## Read difficulty results

The repository's recovery comparison runner, `labs/metric-benchmark/recovery_trials.py`, writes `difficulty-matrix.json`. Its usage is in `labs/metric-benchmark/docs/run-evals.md` in the development checkout. Each row covers one task and scenario. It lists severity, provenance, reference controls, paired results, the pass-rate difference, and intended-failure observations. Use these rows in the breadth and difficulty discussion. They do not change rubric scores.

Read the failed baseline trials before you interpret an effect. A target can fail both arms for a reason unrelated to the perturbation, such as an arithmetic error. That baseline failure weakens the comparison.

The detectors recognize stale and distractor failures by an exact total. They check whether the submitted total equals the sum the agent would get from the stale or unfiltered records. If the agent also makes an arithmetic error, the detector reports no signature even though the trace shows the intended mistake. Inspect those trials by hand and report them as unconfirmed. The partial-result detector reports a signature only if a required record never reached the agent before it submitted. An earlier search or an authoritative read can supply that record.

To export these backends to Harbor or NeMo Gym, use the existing native task-evidence workflow. A local state-machine trial is not a native runtime receipt. The metric-benchmark mutant analysis compares different agents on one task. Do not use it unchanged to compare task variants.

## Add another scenario

A new category changes the backend and the runner. The runner is in `labs/metric-benchmark/metric_benchmark/recovery.py` in the development checkout.

1. Define a service condition, a finite trigger schedule, and a route the agent can use to recover. The backend must not branch on the correct answer or on the instruction text.
2. Add the category and its failure signature to the category map in [`recovery_scenarios.py`](../../eval-author-environment/scripts/recovery_scenarios.py). The loader rejects a catalog entry whose signature does not match its category.
3. Implement the condition in the environment backend. Keep the authoritative records and the verifier independent of the perturbed responses.
4. Extend the runner. Teach the reference strategy `recover` to handle any new error code or operation. Add a branch to the detector `retained_failure_observation` that emits the new signature from the retained events.
5. Add a catalog entry with a unique stable identifier, provenance, severity, seed, trigger, schedule, expected behavior, and failure signature. The loader rejects unknown fields and unsupported triggers.
6. Test the trigger, the reference recovery, the intended-failure control, a call before the trigger, a reset, and deterministic replay through the public operations. Include the highest severity that fits the budget.
7. Run isolated paired comparisons and read the retained trials. Study combinations only after you understand the single-scenario effects. The runner accepts one scenario per trial.

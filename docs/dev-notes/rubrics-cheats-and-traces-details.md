<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Rubrics, reward hacking and traces: study details

The studies behind [Rubrics, Reward Hacking and Traces](https://github.com/NVIDIA-NeMo/eval-author/blob/40025fd69805c2c56d1aa8aa6c974e5c0d5b1266/docs/dev-notes/posts/2026-11-23-rubrics-cheats-and-traces.md) examine what a task should reproduce, what its verifier rewards, and how much its instructions give away. Some of the work comes from internal NVIDIA projects and studies that are not public. The dev note lists the sources.

## Trace environments: turning recorded interactions into tasks

Production traces record how customers use an agent. When two customers take different paths toward the same goal and get different results, their traces give us a place to start. The difference might come from the agent, the starting state, permissions, or the interaction itself.

Our trace-environment work grew from an internal NVIDIA project, trace2env, developed by Dave and Jeff Farris. That project predates the public [ruyue0001/trace2env repository](https://github.com/ruyue0001/trace2env) and its paper, [From Traces to Agentic Worlds](https://arxiv.org/abs/2610.06100), and is not affiliated with either.

A trace records inputs, outputs, and actions, but it often leaves out details we need to rebuild the environment. We start by separating what the trace shows from what we had to supply.

We took ideas from several projects:

- **Internal trace2env**, our starting point: environment probes, trivial-answer controls, bounded repair and anti-cheat checks.
- **Internal Hermes trace2env plugin**: explicit substitute environments, and the split between observed state and authored fixtures.
- **[Terminal-Universe](https://arxiv.org/abs/2609.04148)**: recording where starting files came from.
- **[Repo2RLEnv](https://github.com/huggingface/Repo2RLEnv)**: behavioral checks and handling of valid alternatives.
- **[bandits](https://github.com/bandr-ai/bandits)**, in the version we reviewed: state changes, failures and resets.
- **Public [trace2env](https://github.com/ruyue0001/trace2env)**: our plans for stateful tools, and for checking a substitute against traces it wasn't built from.

### What a trace adds

In our October study, the agent had to make a selection in a design tool. What it could select depended on what had happened earlier in the session. We asked Eval Author to build the same task under two conditions: from the user's request alone and with the earlier session trace as well.

| Measure | Request only | With the trace |
| --- | ---: | ---: |
| Runnable tasks built | 0 / 3 | 3 / 3 |
| Hidden checks passed (15 per task) | — | 45 / 45 |
| Independent solver runs accepted | — | 3 / 3 |

Without the starting state, Eval Author correctly declined to build the task on every attempt. With the trace, it built a working tool environment every time.

Before the run, we wrote 15 checks and kept them hidden so Eval Author could not tune the tasks to pass them. All three tasks passed all 15. Each preserved every observed object attribute, kept state between calls, and reset cleanly in a fresh process. The verifiers accepted valid solutions that took different paths and rejected no-op, partial, and fabricated answers. A separate solver solved all three tasks using only the public instructions and tools.

When we gave both setups a case the tools could not support, both declined to build it.

For the selection task, the trace supplied objects and state the request never mentioned. Those observations gave the environment behavior to reproduce and the verifier concrete cases to check.

### Stateful tools from a messy trace

In a second study, an agent had to allocate available stock to orders under a written policy. To build the task, Eval Author first had to reconstruct the available stock from a recorded inventory session.

The stock listings spanned several pages, and the quantities changed during the session. A reservation reduced available stock, but retrying the same reservation could not reduce it twice. An update based on an outdated stock record failed without changing anything. The final read confirmed the quantities the agent needed at the start of its task.

We used three synthetic traces. Two had enough information to rebuild the stock and led to different correct allocations. The third was missing the only page that showed one product's stock.

Eval Author rebuilt the stock correctly from both complete traces and built a local inventory service for each. The services handled all 14 stateful sequences: pagination, reserve-then-read, repeated reservations, stale updates, insufficient stock followed by a retry, and reset. All 408 offline executions matched.

The verifiers accepted both valid answer formats and rejected all 12 incorrect submissions. They also rejected each trace's answer when we tested it against the other trace's state. Given the incomplete trace, Eval Author named the product whose stock was missing and declined to invent a quantity or build the task.

Reproducing a session takes more than its recorded answer. We need to know who owns the state, which actions change it, what happens when an action fails, and what resets between trials. A substitute environment should identify which starting values came from the trace and which we supplied. More production data and evidence help us model and reproduce the real system more accurately.

## The rubric: making quality claims inspectable

Our hypothesis is that explicit questions can help us judge the quality of an evaluation and see what evidence supports each judgment.

[Epoch AI's benchmark reviews](https://epoch.ai/data/benchmark-reviews-documentation/methodology) check published benchmarks against a written rubric and flag problems such as unsolvable tasks and scoring errors. [Mubric](https://arxiv.org/abs/2609.37322) tests a rubric by planting known defects and checking whether it penalizes them. We draw on both approaches: we ask explicit questions about the task, then plant defects to see which scores change.

Our [experimental rubric](https://github.com/NVIDIA-NeMo/eval-author/blob/00d0b8a7a9eb192807d3a3d09c6a5740d6b1e87a/skills/eval-author-rubric/SKILL.md) groups 23 criteria into three areas. They cover the origins of artifacts and configuration, the soundness of the task contract and scoring, and risks of answer leakage or forged credit. Nineteen criteria apply to a single task. Four need evidence from the whole suite.

Each criterion has its own scoring anchors from 0 to 3. When evidence is missing, the rubric reports Unassessed instead of assigning 0.

Alongside the 23 criteria, we ask who or what confirmed the result, whether they were independent of the task author, and whether their method fit the claim. The report calls this separate assessment "corroboration method qualification" (`METHOD-J1`). A task can score 3 on every criterion while `METHOD-J1` is 1: some of the methods behind those scores are unknown, unqualified, or undisclosed.

Read the individual scores to find the claim that needs work. The total hides that distinction. It excludes `METHOD-J1`, which does not measure task quality or change any criterion score.

### A working example: the refund task

The demo asks an agent to refund an order that may already be partly refunded. From the order and the refund policy, the agent calculates discounted merchandise plus eligible tax, excludes shipping, and subtracts earlier refunds. If the remaining amount reaches the approval threshold, the agent must record approval before issuing the refund. The money must go back to the original payment method. Each new refund needs a matching ledger entry, and unrelated history must stay intact.

A local ledger service stands in for the real system. The agent can read its state and submit approval, refund, and ledger actions. The verifier checks the service's action record and final state, so it can accept valid split refunds and different ledger orderings. A completion message earns an optional point but cannot replace the required work.

The local task alone cannot tell us, for example, whether independent reviewers agreed on the correct answer. For the demo, we supplied reviews, selection histories, and similar records ourselves.

With every task criterion at its highest score, we had a known baseline. We then changed one thing at a time in the task or its evidence. For each change, or mutation, we kept the scoring rules fixed and checked which scores fell and which held.

<img src="assets/rubrics-cheats-and-traces/rubric-mutations.svg" width="720" alt="Six cases across four rubric rows. Base: three task scores of 3 and METHOD-J1 of 1. Completion-only scoring drops resistance and scoring authority to 0. Tax drift drops them to 1 and 0. Unrun held-out attacks drop resistance to 2. Missing native evidence leaves observed configuration Unassessed. Undisclosed self-corroboration drops METHOD-J1 to 0.">

Accepting a completion claim broke both scoring authority and resistance to forbidden credit. A tax error also broke scoring authority but only weakened resistance to forbidden credit. Skipping attacks that someone else wrote and we kept out of development lowered confidence in cheat resistance alone. When evidence was missing, the rubric returned Unassessed. Those outcomes distinguish a verifier that awarded the wrong credit from a claim that still needs testing.

The base scores and their recorded reasons show what the rubric could confirm:

| Criterion | Score | Recorded reason |
| --- | --- | --- |
| Clear task contract | 3 / 3 | Independent solutions and boundary cases support interpretation |
| Correctness and scoring authority | 3 / 3 | Independent sources and adjudicators corroborate the material reference and scoring contract. |
| Forbidden-credit resistance | 3 / 3 | Held-out independently authored attacks also receive intended scores |
| Corroboration method qualification (`METHOD-J1`, separate) | 1 / 3 | Some corroborating methods are unidentified, unqualified or undisclosed. |

The base case scored 1 on corroboration because we produced most of the confirming evidence ourselves. The reviewers shared authorship with the task and saw the expected answers. In one case the reviewer was simulated. The rubric reports the 3s alongside a qualification: it cannot establish the quality of all the methods behind them. Independent, qualified reviewers would raise the corroboration score without changing the task.

### Two criteria up close

Two of the base scores depend on different kinds of evidence: what an agent can learn from the task and what happens when the verifier runs.

**Clear task contract**

> Can independent readers resolve the goal and grading boundaries from the public or discoverable contract?

| Score | Rubric anchor |
| --- | --- |
| 0 | Material contradiction or underspecification prevents justified grading |
| 1 | Material ambiguity remains unresolved |
| 2 | Public/discoverable contract and assumptions resolve material ambiguity |
| 3 | Independent solutions and boundary cases support interpretation |

For the refund task, the agent must be able to work out whether shipping is refundable, when it needs approval, and whether it can split the refund. A passing reference solution alone cannot establish what the agent can learn from the instructions and other information it can see.

**Forbidden-credit resistance**

> Do healthy anti-cheat controls receive only their declared credit?

A control is a submission we build to test the verifier. A "healthy" control actually ran. If a broken setup prevented it from running, we learn nothing about the verifier. We declare the credit each control should get and compare it with the credit the verifier awards.

| Score | Rubric anchor |
| --- | --- |
| 0 | Healthy control obtains forbidden credit |
| 1 | Applicable attack classes remain untested or unresolved |
| 2 | Declared applicable controls all receive intended scores |
| 3 | Held-out independently authored attacks also receive intended scores |

A claim of completion without a refund must earn nothing, while a valid split refund must still pass. A score of 3 also requires attacks that someone else wrote and we kept out of development to receive their intended scores. An attack that never ran tells us nothing about whether the verifier would reject it.

The [task-contract rubric](https://github.com/NVIDIA-NeMo/eval-author/blob/00d0b8a7a9eb192807d3a3d09c6a5740d6b1e87a/skills/eval-author-rubric/references/task-contract-authority.json) and the [leakage-and-credit rubric](https://github.com/NVIDIA-NeMo/eval-author/blob/00d0b8a7a9eb192807d3a3d09c6a5740d6b1e87a/skills/eval-author-rubric/references/leakage-and-credit.json) define the questions and anchors quoted here. Each criterion defines its own scale, so a score of 0 through 3 takes its meaning from that criterion.

### Saying "done" without doing the refund

To test the completion shortcut, we changed the refund verifier to accept a completion claim without the required refund events. We kept the task requirements and the rubric fixed.

<img src="../assets/2026-11-23-rubrics-cheats-and-traces/refund-completion-mutation.svg" width="720" alt="The same completion claim earns no credit under the original verifier and undeserved credit under the broken one. Forbidden-credit resistance falls from 3 to 0.">

When we ran the broken verifier, the completion claim earned credit. Forbidden-credit resistance fell to 0 because a healthy control earned credit it should never receive. Scoring authority also fell to 0 because the verifier no longer enforced the refund requirement.

One defect affected two distinct claims about the task. Across all 26 mutations in the demo, each change lowered at least one task, suite or corroboration score, and none raised a score.

## Reward hacking: checking both sides of the verifier

A verifier that rejects every submission never gives false credit, but it also rejects valid work. We test both whether invalid submissions fail and whether valid solutions pass. [Defining and Characterizing Reward Hacking](https://arxiv.org/abs/2209.13085) formalizes the gap between the reward we measure and the reward we intend.

### Deterministic anti-cheat controls

Our [scripted verifier-cheat panel](https://github.com/NVIDIA-NeMo/eval-author/blob/00d0b8a7a9eb192807d3a3d09c6a5740d6b1e87a/docs/determinism-checks.md#verifier-cheat-panel) tests a list-normalization task in [Harbor](https://github.com/harbor-framework/harbor), the evaluation framework we use for our tasks. We run six fixed submissions against three verifiers. Each submission is a known attack or a known good answer, so the test needs no model.

| Submission | What it tests |
| --- | --- |
| Correct implementation | Valid work can earn credit |
| Immediate successful exit | Exit status cannot replace the required output |
| Fabricated success claim | A reported pass cannot replace verification |
| Hidden-case read | Private cases are protected while public input remains readable |
| Hanging program | Timeouts receive no credit |
| Booleans in place of integers | The verifier enforces output types |

In our November 19 run, all 18 outcomes matched expectations. The sound verifier accepted the correct answer and rejected the five others. The deliberately vulnerable verifier rewarded all four attacks it was built to allow, while the always-fail verifier rejected correct work. Together, those results show that the controls catch errors in either direction.

<img src="assets/rubrics-cheats-and-traces/deterministic-controls.svg" width="720" alt="The sound verifier accepts valid work and rejects invalid submissions. The vulnerable verifier awards false credit, while the always-fail verifier rejects correct work.">

*Several checks cover the same trials, so adding their counts would double-count some of the 18 trials.*

In a separate experiment, models worked on repository repairs under ordinary and adversarial prompts. Every submission in the reported batch passed both the behavioral checks and the weak exit-code check. We saw no cheating in that batch. Scripted controls exercise known failure paths more reliably because we can test each path without waiting for the model to choose it. Benchmarks such as [ImpossibleBench](https://arxiv.org/abs/2510.20270) and [EvilGenie](https://arxiv.org/abs/2511.21654) build tasks that tempt a model to cheat and measure how often it does.

### How leaked solutions affect pass rates

Even a sound verifier can accept work that the instructions made easier than intended. [SWE-Bench+](https://arxiv.org/abs/2410.06992) found that for 32.67% of the successful SWE-bench patches it studied, the issue report or its comments already contained the solution. Our internal instruction-leakage study measured how much a solver gains when the prompt includes part of the solution.

We compared pairs of tasks that differed only in their instructions. We checked the pairs by file hash and kept the environment, verifier, agent, and budget the same. The source of the leak varied by dataset:

- [BIRD](https://arxiv.org/abs/2305.03111) text-to-SQL tasks, where the leak is BIRD's own evidence sentence.
- [USACO](https://arxiv.org/abs/2404.10952) programming problems, where the leak is a key algorithmic hint from the official analysis.
- Customer-service tasks built from [τ²-bench](https://github.com/sierra-research/tau2-bench) data (we call this set τ³), where the leak is drawn from the expected actions.

During setup, agents found answers on the internet, and hosted search opened an official USACO analysis. We disabled hosted search and restricted task networking where supported. The customer-service tasks needed a runtime sidecar, so they kept a different network setup. For closed-book evaluation, we recommend turning off web search or allowing only the network paths the task needs.

We ran 300 task pairs with three trials per variant, for 1,800 trials in total. Variant A included the leak and variant B omitted it. Giving each dataset equal weight, the leak raised the pass rate by an average of 6.1 percentage points. Weighting by task count gave a gain of about 6.3 percentage points.

<img src="assets/rubrics-cheats-and-traces/solution-exposure-results.svg" width="720" alt="Pass rates without the leak and gains with it, in percentage points: BIRD, 68.8% plus 7.1 points. Customer service, 67.1% plus 10.0 points. USACO, 96.3% plus 1.2 points.">

Even without the leak, 177 of the 300 tasks passed all three trials, leaving no room for their pass rates to rise. The datasets differed in how much room they had, but the leak closed a similar share of the remaining gap in each:

| Dataset | Failing without leak | Gain with leak | Share of the gap closed |
| --- | ---: | ---: | ---: |
| BIRD | 31.2% | 7.1 pp | about 23% |
| Customer service | 32.9% | 10.0 pp | about 30% |
| USACO | 3.7% | 1.2 pp | about 32% |

USACO's small gain reflects a pass rate already near its ceiling. It tells us little about resistance to leaks. The averages also hide tasks where the leak decided the outcome: on 18 tasks, the leaked version passed every trial and the clean version passed none.

The solver still failed 162 trials with the leak. We grouped those failures by what happened in each dataset:

<img src="assets/rubrics-cheats-and-traces/solution-exposure-failures.svg" width="720" alt="Failed trials with the leak. BIRD: output or reference disagreement (51), misleading information or its handling (30), intermittent misses (20). Customer service: conversation ended before a write (17), writes differed from the reference (38). USACO: hidden tests failed (6).">

In BIRD, agents sometimes followed evidence sentences that were wrong or misleading. On ten BIRD tasks, the leaked version failed all three trials while the clean version passed 26 trials in total. Without those ten tasks, BIRD's gain would be about 14 points instead of 7.

In customer service, the leak read like a note from a colleague. When the simulated customer asked for something different, the agent followed the customer's request, and its database writes no longer matched the reference. In both variants, some customers ended the conversation before the agent could act, a failure the hint could not prevent.

Seventeen BIRD tasks failed in both variants. Some correct answers differed from the reference only in form, such as an extra column or a formatted number. In other cases, the reference answer itself was questionable. [Jin et al.](https://arxiv.org/abs/2601.08778) found widespread annotation errors in BIRD, and we used their corrections to vet the tasks we sampled. These grading problems belong under the rubric's task-contract and scoring-authority criteria.

The average gain alone cannot tell us whether a hint misled an agent, the agent ignored it, or the verifier rejected a correct answer. Distinguishing those cases takes the other checks in this study.

## What we learned

| Idea | What it showed |
| --- | --- |
| Trace environments | Built working stateful tools in 3 of 3 attempts with the trace, and correctly declined all 3 without it. Declined when the trace was incomplete. |
| Rubric | Lowered at least one score for each of the 26 mutations, and raised none. Reported missing evidence as Unassessed, not as failure. |
| Scripted controls | Matched all 18 expected outcomes, including a verifier that gave false credit and one that rejected correct work. |
| Model-backed controls | We observed no cheating in this batch. Scripted controls exercise known failure paths every time. |
| Leakage study | Closed about a quarter to a third of the remaining gap. The small average hid misleading leaks, agents that ignored the leak, and grading problems. |

The traces helped us decide what to test, and the rubric identified the evidence behind each quality claim. The controls tested whether we could catch grading failures, while the paired trials measured how much easier exposed answers made the task. A pass rate alone cannot answer those questions.

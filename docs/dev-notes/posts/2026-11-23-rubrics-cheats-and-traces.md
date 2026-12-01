<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Rubrics, Reward Hacking and Traces

What a refund task can tell us about the evaluations we build for agents.

**November 23, 2026 · Research**

## What should a refund task test?

We're building Eval Author to help developers create varied tasks that cover the work their agents do. That includes catching shortcuts a coding agent might introduce when it writes both the task and its verifier. Our [first dev note](https://github.com/NVIDIA-NeMo/eval-author/blob/main/docs/dev-notes/posts/2026-10-08-introducing-eval-author.md) described that broader goal. Here we look at three decisions an author makes along the way: what counts as success, what the solver gets to see, and where the task starts.

A customer wants a refund on an order we've already partly refunded. An agent might calculate the amount correctly and still send the money to the wrong payment method. If every task in our suite asks only for the amount, we'll never learn whether the agent can issue a refund.

In our demo, the agent uses the order and refund policy to calculate discounted merchandise plus eligible tax. It must exclude shipping and subtract earlier refunds. If the remaining amount reaches the approval threshold, it must record approval before refunding anything. The money must go back to the original payment method, and every new refund needs a matching ledger entry.

An author can turn that policy into several different tests. One order might require approval, while another has a prior refund that changes how much the customer is owed. Together those cases can test how an agent reads policy, reasons about earlier actions, uses tools and records the transaction. A suite made up entirely of arithmetic questions would miss most of that work.

Even a task that runs and reports a pass rate can go wrong in several ways:

1. The instructions state the refund amount, so the agent under test copies it instead of calculating it.
2. The verifier checks for a message that says the refund is done, not for the refund itself.
3. The policy leaves out the shipping rule, or the reference answer gets the tax wrong, so a correct refund can fail.
4. Without an order history to work from, the coding agent invents a simpler one that leaves out earlier refunds.

## Check whether the refund happened

An agent can tell a customer "done" without moving any money. Our refund verifier reads the ledger service's action record and final state so it can check the refund itself. Because the policy allows split refunds, the verifier accepts those too. Requiring the exact sequence from our reference answer would turn a legitimate refund into a failure.[^reward-hacking]

In the demo, we deliberately changed the refund verifier to accept a completion message alone. The same message went from earning nothing to getting credit without a refund. Our experimental rubric scored both scoring accuracy and resistance to undeserved credit at 0.[^rubric-sources]

<a href="../assets/rubrics-cheats-and-traces/refund-completion-mutation.svg"><img src="../assets/rubrics-cheats-and-traces/refund-completion-mutation.svg" width="600" alt="The same completion message earns no credit under the original refund verifier but earns credit under the broken one. The rubric score for resisting undeserved credit drops from 3 to 0."></a>

We test verifiers by giving them submissions whose outcomes we know in advance. On a separate list-normalization task, we ran six fixed submissions against three verifiers in [Harbor](https://github.com/harbor-framework/harbor). The submissions include a correct implementation, an immediate exit, a fabricated success message, a read of hidden cases, a program that hangs and an output with the wrong types. We decide what each should earn before we run the verifier.

In our November 19 run, all 18 outcomes matched expectations. The sound verifier accepted the correct answer and rejected the five others. One verifier we deliberately broke gave credit to all four attacks it was built to allow. Another rejected even the correct answer.

<a href="../assets/rubrics-cheats-and-traces/deterministic-controls.svg"><img src="../assets/rubrics-cheats-and-traces/deterministic-controls.svg" width="640" alt="The sound verifier accepts valid work and rejects five invalid submissions. The two deliberately broken verifiers expose false acceptance and false rejection."></a>

In a separate experiment on repository repairs, model submissions passed both the behavioral checks and a weak exit-code check. Because we observed no cheating in that batch, it could not tell us how the behavioral checks would respond to a cheat. The scripted cases let us ask that question on every run.

## Give the solver the policy and keep the answer private

A refund policy needs enough detail for the agent to work out what to do. If the instructions give away the amount, a solver can copy it without doing the calculation. Our refund control copies the amount from the instructions while keeping the approval, refund and ledger entry intact. The submission passes without calculating what the customer is owed.

We measured the effect of similar leaks in an internal study of 300 task pairs across three datasets. We held the solver, environment, verifier and budget fixed and changed only the instructions. Giving the solver part of the answer inflated the pass rate by about 6 percentage points on average across datasets.[^datasets] On 18 tasks, the leaked version passed every trial and the clean version passed none. SWE-Bench+ found solutions in the issue text or comments for 32.67% of the successful patches it studied.[^swe-bench-plus]

To find leaks, we compare material the solver can see with the private solution and test files. To spot missing instructions, the rubric asks:

> Can independent readers resolve the goal and grading boundaries from the public or discoverable contract?

For example, a reader should be able to tell from the policy whether to include shipping and when to seek approval. If readers disagree about shipping, the author knows which part of the policy to revisit. Each rubric question has its own scoring rules from 0 to 3. If the evidence is missing, the rubric leaves that question unassessed.

The scores help an author decide what to repair. We tested this by changing one part of the task or its evidence at a time while leaving the rubric fixed. When the reference calculation got the tax wrong, scoring accuracy fell to 0 and resistance to undeserved credit fell to 1. When we left out the attacks someone else had written, the resistance score fell to 2. The next step in that case was to run the missing checks, not to rewrite the tax calculation.

<a href="../assets/rubrics-cheats-and-traces/rubric-mutations.svg"><img src="../assets/rubrics-cheats-and-traces/rubric-mutations.svg" width="640" alt="Selected refund mutations: incorrect tax weakens scoring and cheat resistance, unrun attacks weaken the evidence for cheat resistance, and missing execution evidence leaves configuration unassessed."></a>

The report prints a total, but two tasks with the same total can need different repairs. We read the score beside each question and check what evidence earned it. For the demo we supplied the reviews and selection histories ourselves. All 26 changes we tested lowered at least one task, suite or corroboration score, and none raised a score. The [study details](../rubrics-cheats-and-traces-details.md#the-rubric-making-quality-claims-inspectable) explain why the base task earned top marks while the methods used to confirm it scored only 1 out of 3.

## Build the starting state from a trace

For a partial refund, the agent needs to know what happened before the customer asked. A trace can supply that history from the inputs, actions and results of an earlier session.[^trace2env] The author can use the recorded state to build a task that would be hard to reconstruct from the request alone.

In October we asked Eval Author to recreate a selection operation in a design tool. The request alone didn't identify the objects from earlier in the session. We tried three builds from the request alone and three with the trace, keeping our 15 checks hidden from Eval Author.

| Measure | Request only | With the trace |
| --- | ---: | ---: |
| Runnable tasks built | 0 / 3 | 3 / 3 |
| Hidden checks passed (15 per task) | n/a | 45 / 45 |

The checks covered behavior a screenshot of the final selection would miss. Each environment kept the observed object attributes, preserved state between calls and reset in a fresh process. A separate solver could use the public instructions and tools to complete all three tasks. When the tools could not support the requested operation, Eval Author declined to build it even with a trace.

In a second study, we used three synthetic inventory traces to see when we could reconstruct enough state for a stock-allocation task. Reservations in the recorded session had already reduced the available stock, so the new task had to start from the closing balance. Two complete traces led to different correct allocations. The third lacked the only page showing one product's stock. Eval Author identified the missing product and declined to invent a balance for it.

## What's next

These six studies will guide which parts of the rubric and trace workflows we bring into the main Eval Author skills:

1. **Validate the rubric on fresh defects.** We will compare the rubric with plain pass/fail scoring on a small set of reviewed tasks. We'll use new defects and real solver outputs that played no part in building the rubric. We will measure missed defects, rejected valid solutions, and cost.
2. **Measure difficulty.** We want to know whether these checks produce tasks that separate stronger agents from weaker ones.[^difficulty]
3. **Make tasks harder on purpose.** We want to try perturbations of tool sequences, along with varied inputs and boundary cases for the verifier, and check that the harder task is still valid.[^taste]
4. **Simulate realistic users.** Customers sometimes leave out a detail or change their minds halfway through a request. We will use [NeMo Data Designer](https://github.com/NVIDIA-NeMo/DataDesigner) and [NeMo User Sim](https://github.com/NVIDIA-NeMo/UserSim) to generate those interactions. Synthetic interactions stay clearly separate from observed traces.
5. **Build stateful tools from many traces.** A single trace shows one path through a tool, while a collection lets us compare what happens when users take different paths. We'll build substitute tools from one set of traces, then compare their responses with the real service's responses in sessions we kept out of development.
6. **Test independent observers.** A separate observer would watch the agent's actions and environment during a trial and collect evidence of cheating or evaluation-aware behavior for the rubric.[^monitoring] We would measure missed detections, false alarms, and the effect of any intervention.

In a future dev note, we will cover where Eval Author gets the source material it generates evaluations from. The checks in this note help authors catch errors in the tasks they build from that material.

## Try it

- `eval-author-rubric` scores tasks against the rubric. It is experimental and runs only when you ask for it by name, for example "apply eval-author-rubric to these tasks."
- `eval-author-trace-environment` builds tasks from traces. See [Traces](../../traces.md).
- To rerun the refund demo and the cheat panel, follow [Running the determinism checks](../../determinism-checks.md).

## Further reading

For the full methods, scoring tables and results by dataset, see [Rubrics, reward hacking and traces: study details](../rubrics-cheats-and-traces-details.md):

- [Trace environments](../rubrics-cheats-and-traces-details.md#trace-environments-turning-recorded-interactions-into-tasks), including the stateful inventory study.
- [The rubric](../rubrics-cheats-and-traces-details.md#the-rubric-making-quality-claims-inspectable), with the full refund task, two criteria and their scoring anchors, and the base-case scores.
- [Deterministic anti-cheat controls](../rubrics-cheats-and-traces-details.md#deterministic-anti-cheat-controls).
- [How leaked solutions affect pass rates](../rubrics-cheats-and-traces-details.md#how-leaked-solutions-affect-pass-rates), including why some leaks did not help.
- [What we learned](../rubrics-cheats-and-traces-details.md#what-we-learned), a one-table summary of every study.

## References

[^reward-hacking]: Skalse et al., [Defining and Characterizing Reward Hacking](https://arxiv.org/abs/2209.13085). Related benchmarks that tempt models to cheat: [ImpossibleBench](https://arxiv.org/abs/2510.20270) and [EvilGenie](https://arxiv.org/abs/2511.21654). Our panel is described in [Running the determinism checks](https://github.com/NVIDIA-NeMo/eval-author/blob/00d0b8a7a9eb192807d3a3d09c6a5740d6b1e87a/docs/determinism-checks.md#verifier-cheat-panel).

[^swe-bench-plus]: [SWE-Bench+](https://arxiv.org/abs/2410.06992) reports 32.67% of the successful patches it studied. See also [Introducing SWE-bench Verified](https://openai.com/index/introducing-swe-bench-verified/) and [Are "Solved Issues" in SWE-bench Really Solved Correctly?](https://arxiv.org/abs/2503.15223).

[^datasets]: [BIRD](https://arxiv.org/abs/2305.03111) text-to-SQL, vetted with corrections from [Pervasive Annotation Errors Break Text-to-SQL Benchmarks and Leaderboards](https://arxiv.org/abs/2601.08778). [USACO](https://arxiv.org/abs/2404.10952) programming problems. Customer-service tasks built from [τ²-bench](https://github.com/sierra-research/tau2-bench) data. We ran three trials per variant, 1,800 in total, with web search turned off. This is an internal NVIDIA study. One finding: some of BIRD's own hint sentences are wrong, and without the ten tasks where the hint misled the agent, BIRD's gain is about 14 points instead of 7.

    <a href="../assets/rubrics-cheats-and-traces/solution-exposure-results.svg"><img src="../assets/rubrics-cheats-and-traces/solution-exposure-results.svg" width="600" alt="Pass-rate gains with part of the answer supplied: BIRD 7.1 percentage points, customer service 10.0, USACO 1.2."></a>

[^rubric-sources]: The rubric borrows from [Epoch AI's benchmark reviews](https://epoch.ai/data/benchmark-reviews-documentation/methodology), which check benchmarks against a written rubric, and [Mubric](https://arxiv.org/abs/2609.37322), which tests a rubric by planting defects. The [experimental rubric](https://github.com/NVIDIA-NeMo/eval-author/blob/00d0b8a7a9eb192807d3a3d09c6a5740d6b1e87a/skills/eval-author-rubric/SKILL.md) is in this repository. Benchmark quality more broadly: [Establishing Best Practices for Building Rigorous Agentic Benchmarks](https://arxiv.org/abs/2507.02825) and [BetterBench](https://arxiv.org/abs/2411.12990).

[^trace2env]: Our trace work grew from an internal NVIDIA project, trace2env, developed by Dave and Jeff Farris. It predates and is not affiliated with the public [trace2env](https://github.com/ruyue0001/trace2env) and [From Traces to Agentic Worlds](https://arxiv.org/abs/2610.06100). We also drew on [Terminal-Universe](https://arxiv.org/abs/2609.04148), [Repo2RLEnv](https://github.com/huggingface/Repo2RLEnv) and [bandits](https://github.com/bandr-ai/bandits).

[^difficulty]: [Fluid Language Model Benchmarking](https://arxiv.org/abs/2509.11106), [Reliable and Efficient Amortized Model-based Evaluation](https://arxiv.org/abs/2503.13335) and [BenchBench](https://arxiv.org/abs/2603.20807).

[^taste]: [A Matter of TASTE](https://arxiv.org/abs/2605.28556). See also [A Framework for Generating Valid Context-Specific Benchmarks through Expert Guidance](https://arxiv.org/abs/2609.16592).

[^monitoring]: [Monitoring and Discovering Reward Hacking with Internal Representations during LLM Evaluations](https://arxiv.org/abs/2609.19101), [Monitoring Reasoning Models for Misbehavior](https://arxiv.org/abs/2503.11926) and [Large Language Models Often Know When They Are Being Evaluated](https://arxiv.org/abs/2505.23836).

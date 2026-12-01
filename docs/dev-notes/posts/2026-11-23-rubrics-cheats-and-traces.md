<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Rubrics, Reward Hacking and Traces

What a refund task can tell us about the evaluations we build for agents.

**November 23, 2026 · Research**

## What should a refund task test?

A customer wants a refund on an order we've already partly refunded. An agent might calculate the amount correctly and still send the money to the wrong payment method. If every task in our suite asks only for the amount, we'll never learn whether the agent can issue a refund.

We're building Eval Author to help developers create varied tasks that cover the work their agents do. That includes catching shortcuts a coding agent might introduce when it writes both the task and its verifier. Our [first dev note](https://github.com/NVIDIA-NeMo/eval-author/blob/main/docs/dev-notes/posts/2026-10-08-introducing-eval-author.md) described that broader goal. Here we look at three decisions an author makes along the way: what counts as success, what the solver gets to see, and where the task starts.

In our demo, the agent reads the order and the refund policy. It calculates discounted merchandise plus eligible tax, excludes shipping, and subtracts earlier refunds. If the remaining amount reaches the approval threshold, it must record approval before refunding anything. The money must go back to the original payment method, and every new refund needs a matching ledger entry.

## Check whether the refund happened

An agent can tell a customer "done" without moving any money. Our refund verifier reads the ledger service's action record and final state so it can check the refund itself. It also accepts a valid split refund. Otherwise we'd penalize an agent for taking a route the policy allows.[^reward-hacking]

In the demo, we deliberately changed the refund verifier to accept a completion message alone. The same message went from earning nothing to getting credit without a refund. Our experimental rubric scored both scoring accuracy and resistance to undeserved credit at 0.[^rubric-sources]

<a href="../assets/rubrics-cheats-and-traces/refund-completion-mutation.svg"><img src="../assets/rubrics-cheats-and-traces/refund-completion-mutation.svg" width="600" alt="The same completion message earns no credit under the original refund verifier but earns credit under the broken one. The rubric score for resisting undeserved credit drops from 3 to 0."></a>

We test verifiers by giving them submissions whose outcomes we know in advance. On a separate list-normalization task, we ran six fixed submissions against three verifiers in [Harbor](https://github.com/harbor-framework/harbor). In our November 19 run, all 18 outcomes matched expectations. The sound verifier accepted the correct answer and rejected the five others. One verifier we deliberately broke gave credit to all four attacks it was built to allow. Another rejected even the correct answer.

In a separate experiment on repository repairs, model submissions passed both the behavioral checks and a weak exit-code check. We saw no cheating in that batch. We keep the scripted cases because they exercise those paths every time.

## Give the solver the policy and keep the answer private

A refund policy needs enough detail for the agent to work out what to do. If the instructions give away the amount, a solver can copy it without doing the calculation. Our refund control copies the amount from the instructions while keeping the approval, refund and ledger entry intact. The submission passes without calculating what the customer is owed.

We measured the effect of similar leaks in an internal study of 300 task pairs across three datasets. Including part of the answer raised pass rates by about 6 percentage points on average across the datasets.[^datasets] On 18 tasks, the leaked version passed every trial and the clean version passed none. SWE-Bench+ found solutions in the issue text or comments for 32.67% of the successful patches it studied.[^swe-bench-plus]

To find leaks, we compare material the solver can see with the private solution and test files. To spot missing instructions, the rubric asks:

> Can independent readers resolve the goal and grading boundaries from the public or discoverable contract?

For example, a reader should be able to tell from the policy whether to include shipping and when to seek approval. If readers disagree about shipping, the author knows which part of the policy to revisit. Each rubric question has its own scoring rules from 0 to 3. If the evidence is missing, the rubric leaves that question unassessed.

For the demo we supplied the reviews and selection histories ourselves. All 26 changes we tested lowered at least one task, suite or corroboration score, and none raised a score. The [study details](../rubrics-cheats-and-traces-details.md#the-rubric-making-quality-claims-inspectable) explain why the base task earned top marks while the methods used to confirm it scored only 1 out of 3.

## Build the starting state from a trace

For a partial refund, the agent needs to know what happened before the customer asked. A trace can supply that history from the inputs, actions and results of an earlier session.[^trace2env] The author can use the recorded state to build a task that would be hard to reconstruct from the request alone.

We tested this in October with a selection operation in a design tool. The request didn't identify the objects from earlier in the session, so Eval Author declined to build the task on all three attempts. With the trace, it built a working environment on each attempt. We wrote 15 checks ahead of time and kept them hidden from Eval Author. All three environments passed all 15.

In a second study, we used three synthetic inventory traces to see when we could reconstruct enough state for a stock-allocation task. Reservations in the recorded session had already reduced the available stock, so the new task had to start from the closing balance. Two complete traces led to different correct allocations. The third lacked the only page showing one product's stock. Eval Author identified the missing product and declined to invent a balance for it.

## What's next

Three studies will guide which parts of the rubric and trace workflows we bring into the main Eval Author skills:

1. Test the rubric on fresh defects. We'll compare its findings with pass/fail scoring on defects and real solver outputs we didn't use to build the rubric. We'll track missed defects, rejected valid solutions and cost. We'll also test whether a separate observer can spot cheating during a trial, tracking missed detections, false alarms and the effect of intervening.[^monitoring]
2. Find out which variations change difficulty. We'll vary tool sequences, inputs and boundary cases, then check whether the tasks remain valid and distinguish stronger agents from weaker ones.[^difficulty][^taste]
3. Build tasks from a wider range of interactions. We'll check substitute tools against sessions we didn't use to build them. To study vague requests and changes of mind, we'll generate conversations with [NeMo Data Designer](https://github.com/NVIDIA-NeMo/DataDesigner) and [NeMo User Sim](https://github.com/NVIDIA-NeMo/UserSim), keeping those separate from observed traces.

A future note will cover where Eval Author gets the source material for new evaluations.

## Try it

To run the refund demo or the list-normalization panel, follow [Running the determinism checks](../../determinism-checks.md). To try the experimental rubric on your own tasks, ask for it by name: "apply eval-author-rubric to these tasks." If you have a recorded interaction, [Traces](../../traces.md) explains how to build a task with `eval-author-trace-environment`.

## Further reading

The [study details](../rubrics-cheats-and-traces-details.md#what-we-learned) collect the results in one table. They also include the [scripted verifier checks](../rubrics-cheats-and-traces-details.md#deterministic-anti-cheat-controls), the [pass rates with and without leaked answers](../rubrics-cheats-and-traces-details.md#how-leaked-solutions-affect-pass-rates), and the [trace reconstruction studies](../rubrics-cheats-and-traces-details.md#trace-environments-turning-recorded-interactions-into-tasks).

## References

[^reward-hacking]: Skalse et al., [Defining and Characterizing Reward Hacking](https://arxiv.org/abs/2209.13085). Related benchmarks that tempt models to cheat: [ImpossibleBench](https://arxiv.org/abs/2510.20270) and [EvilGenie](https://arxiv.org/abs/2511.21654). Our panel is described in [Running the determinism checks](https://github.com/NVIDIA-NeMo/eval-author/blob/00d0b8a7a9eb192807d3a3d09c6a5740d6b1e87a/docs/determinism-checks.md#verifier-cheat-panel).

[^swe-bench-plus]: [SWE-Bench+](https://arxiv.org/abs/2410.06992) reports 32.67% of the successful patches it studied. See also [Introducing SWE-bench Verified](https://openai.com/index/introducing-swe-bench-verified/) and [Are "Solved Issues" in SWE-bench Really Solved Correctly?](https://arxiv.org/abs/2503.15223).

[^datasets]: [BIRD](https://arxiv.org/abs/2305.03111) text-to-SQL, vetted with corrections from [Pervasive Annotation Errors Break Text-to-SQL Benchmarks and Leaderboards](https://arxiv.org/abs/2601.08778). [USACO](https://arxiv.org/abs/2404.10952) programming problems. Customer-service tasks built from [τ²-bench](https://github.com/sierra-research/tau2-bench) data. Three trials per variant, 1,800 trials in total, with web search turned off. This is an internal NVIDIA study. One finding: some of BIRD's own hint sentences are wrong, and without the ten tasks where the hint misled the agent, BIRD's gain is about 14 points instead of 7.

[^rubric-sources]: The rubric borrows from [Epoch AI's benchmark reviews](https://epoch.ai/data/benchmark-reviews-documentation/methodology), which check benchmarks against a written rubric, and [Mubric](https://arxiv.org/abs/2609.37322), which tests a rubric by planting defects. The [experimental rubric](https://github.com/NVIDIA-NeMo/eval-author/blob/00d0b8a7a9eb192807d3a3d09c6a5740d6b1e87a/skills/eval-author-rubric/SKILL.md) is in this repository. Benchmark quality more broadly: [Establishing Best Practices for Building Rigorous Agentic Benchmarks](https://arxiv.org/abs/2507.02825) and [BetterBench](https://arxiv.org/abs/2411.12990).

[^trace2env]: Our trace work grew from an internal NVIDIA project, trace2env, developed by Dave and Jeff Farris. It predates and is not affiliated with the public [trace2env](https://github.com/ruyue0001/trace2env) and [From Traces to Agentic Worlds](https://arxiv.org/abs/2610.06100). We also drew on [Terminal-Universe](https://arxiv.org/abs/2609.04148), [Repo2RLEnv](https://github.com/huggingface/Repo2RLEnv) and [bandits](https://github.com/bandr-ai/bandits).

[^difficulty]: [Fluid Language Model Benchmarking](https://arxiv.org/abs/2509.11106), [Reliable and Efficient Amortized Model-based Evaluation](https://arxiv.org/abs/2503.13335) and [BenchBench](https://arxiv.org/abs/2603.20807).

[^taste]: [A Matter of TASTE](https://arxiv.org/abs/2605.28556). See also [A Framework for Generating Valid Context-Specific Benchmarks through Expert Guidance](https://arxiv.org/abs/2609.16592).

[^monitoring]: [Monitoring and Discovering Reward Hacking with Internal Representations during LLM Evaluations](https://arxiv.org/abs/2609.19101), [Monitoring Reasoning Models for Misbehavior](https://arxiv.org/abs/2503.11926) and [Large Language Models Often Know When They Are Being Evaluated](https://arxiv.org/abs/2505.23836).

<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Rubrics, Reward Hacking and Traces

What a refund task can tell us about the evaluations we build for agents.

**November 23, 2026 · Research**

## How hard could it be to issue a refund?

We're building Eval Author to help developers create varied tasks that cover the work their agents do, as captured in detail within our [first dev note](https://github.com/NVIDIA-NeMo/eval-author/blob/main/docs/dev-notes/posts/2026-10-08-introducing-eval-author.md). However, before we can rely on those generated tasks, we must first be able to trust that the evaluations themselves are valid. In other words, the tasks and its environment must be designed such that the verifiers actually test the expected behavior while also preventing agents from taking shortcuts.

To make this concrete, let's consider a customer who wants to return an order subject to a refund policy. The agent calculated the right refund amount according to the policy, but was marked as wrong when compared to the reference amount. It turns out the policy itself was missing information about a special shipping rule, so the policy provided to the agent precluded it from ever getting the right answer!

Alternatively, suppose the agent calculate the correct refund amount by following the correct policy including the rules around shipping, discounted merchandise, plus eligible tax, but sent the money back to the wrong credit card! If the task in our evaluation suite only checked for the amount of the refund without considering the payment method, we would have a misleading signal about whether the agent was actually capable of issuing refunds.

As it turns out, creating invalid tasks are surprisingly common when trying to generate evaluations at scale. In addition to the two cases above, there are still several other ways a task can report a passing score while secretly failing, which we found through our experiments and analysis. Ultimately, we found that naively generating tasks without careful consideration of all aspects of task design easily leads to unreliable evaluations.

## Building Environments from Production Traces

When issuing a refund, the agent needs to know what the situation surrounding the original order. If the coding agent invents an order history that leaves out earlier refund or chargeback, it has built an easier task with a different answer. Thus, it is crucial to construct tasks which faithfully reproduce the state the agent would have encountered in the real world. This motivated our work on Trace2Env, which starts with recorded inputs and actions to produce tasks.[^trace2env]

A few months back, we asked Eval Author to recreate a selection operation in a design tool. The request alone didn't identify the objects from earlier in the session. We tried three builds from the request alone and three with the trace, keeping our 15 checks hidden from Eval Author. Without the starting state, Eval Author declined to build the task on every attempt. With the trace, it successfully built a working environment each time. The checks covered observed object attributes, state between calls, and resets in a fresh process. A separate solver completed all three tasks using the public instructions and tools.

| Measure | Request only | With the trace |
| --- | ---: | ---: |
| Runnable tasks built | 0 / 3 | 3 / 3 |
| Hidden checks passed (15 per task) | n/a | 45 / 45 |

Reconstructing that starting state requires accounting for changes during the recorded session. In a second study, we used three synthetic inventory traces to test stock-allocation tasks. Reservations had already reduced the available stock, so the new task had to start from the closing balance. Two complete traces led to different correct allocations. The third lacked the only page showing one product's stock. Eval Author identified the missing product and declined to invent a balance for it. For our refund task, the same discipline means preserving earlier actions in the customer history, identifying any state we supply ourselves, and refusing to guess when missing history changes what the customer is owed.

While production traces gave us concrete behavior to reproduce, their coverage depended on what had already happened. What if the tasks, domains, and errors we had seen in production only represented a part of what we wanted to evaluate? Reconstructing sessions from traces alone, even when done faithfully, leaves us with limited coverage of situations we hadn't encountered.

## Broadening Coverage of our Validity Rubrics

We knew we needed to look beyond our production examples, so we turned to research papers and benchmark reviews to broaden the diversity of our generated tasks. For example, Epoch AI's benchmark reviews use explicit questions to examine benchmark quality; Mubric tests rubrics by planting defects and checking whether the scores respond.[^rubric-sources] We drew on these and other sources to identify more ways a generated task could go wrong, then organized the checks so an author could see which part of the task needed repair.

Going back to the refund example, to catch a reference answer with the wrong tax calculation or faulty reasoning, we need to check the calculation and its justification against the policy and independent evidence. To catch a claim that the refund is complete when no money moved, our verifier reads the ledger service's action record and final state. It checks the destination as well as the amount, and accepts split refunds when the policy permits them.[^reward-hacking] In initial experiments, we deliberately changed the verifier to accept a completion message alone. That message earned credit without a refund, and both scoring accuracy and resistance to undeserved credit fell to 0. This highlights just how easy it is to gain false confidence in broken evals.

Our new experimental rubric contained 23 criteria around the origins of artifacts and configuration, the task's instructions and scoring, and opportunities to earn undeserved credit. Nineteen criteria apply to individual tasks with four additional checks requiring evidence from the suite. For example, the task-contract criterion asks whether independent readers can resolve the goal and grading boundaries from the information available to the solver. In the refund task, a reader should be able to work out whether shipping is refundable and when approval is required. Each criterion has its own scoring rules from 0 to 3, where missing evidence leaves it unassessed.

<a href="../assets/rubrics-cheats-and-traces/refund-completion-mutation.svg"><img src="../assets/rubrics-cheats-and-traces/refund-completion-mutation.svg" width="600" alt="The same completion message earns no credit under the original refund verifier but earns credit under the broken one. The rubric score for resisting undeserved credit drops from 3 to 0."></a>

After fixing the problems above, the evidence behind those scores needed scrutiny too. We changed one part of the refund task or its evidence at a time while holding the rubric fixed. All 26 changes lowered at least one task, suite, or corroboration score, and none raised a score. Based on this paper, we supplied the reviews and selection histories ourselves. The task earned top marks while the methods used to confirm it scored only 1 out of 3 in a separate assessment, as the [study details](../rubrics-cheats-and-traces-details.md#the-rubric-making-quality-claims-inspectable) explain. A list of checks in a rubric sounds nice in theory, but if the attack has written but never run, we cannot establish how a verifier behaves, so next we set out to empirically test the strength of our rubric with a real agent.

<a href="../assets/rubrics-cheats-and-traces/rubric-mutations.svg"><img src="../assets/rubrics-cheats-and-traces/rubric-mutations.svg" width="640" alt="Selected refund mutations: incorrect tax weakens scoring and cheat resistance, unrun attacks weaken the evidence for cheat resistance, and missing execution evidence leaves configuration unassessed."></a>

## Putting our Checks to the Test

One experiment measured what happens when the instructions give away part of the solution. In an internal study, we compared 300 task pairs across three distinct benchmarks, running multiple trials per benchmark to account for variability. We held the solver, environment, verifier, and budget fixed and changed only the instructions by *purposefully* leaking a hint to the agent.[^datasets] In retail terms, this is like telling the agent the refund amount before asking it to calculate what the customer is owed. In the paired study, supplying solution information in the instructions raised pass rates by about 6 percentage points on average across datasets, which was expected.[^swe-bench-plus]

What surprised us though was that even with that help, the solver still failed 162 tasks. Other failures involved grading disagreements or questionable reference answers, much like the refund reference with the wrong tax calculation. In the customer-service tasks, a hint could suggest the expected action, but the simulated customer sometimes asked for something different or ended the conversation before the agent could act. Giving away an expected answer did not ensure the verifier or environment was setup correctly, which showed us just how fragile the task setup could be.

<a href="../assets/rubrics-cheats-and-traces/solution-exposure-failures.svg"><img src="../assets/rubrics-cheats-and-traces/solution-exposure-failures.svg" width="720" alt="Failed trials despite solution information: BIRD had output or reference disagreements, misleading information, and intermittent misses; customer-service trials ended before a write or produced writes different from the reference; USACO submissions failed hidden tests."></a>

Separately, we also saw during experimentation how persistently agents pursued answers outside the task. Whereas, supplying an answer in the prompt is data leakage, benchmark recognition raises a separate data-contamination concern. Agents pro-actively searched for solutions on the internet, and hosted search opened the official benchmark's answer guide.  After disabling search, the agent continued to use the command line to search for answers, so a complete restriction on network access was needed. Even if the instructions effectively hide the answer, today's agents are persistent in solving the task through any means possible.

Lastly, after removing all exposure to solutions, we observed no cheating in that batch, but now we faced a new issue. We realized that an agent with all passing scores fails to tell us the limits of what an agent can do. We addressed this with scripted submissions whose expected outcomes is that the agent fails. On a list-normalization task in [Harbor](https://github.com/harbor-framework/harbor), we ran six fixed submissions against three verifiers. The submissions covered a correct implementation, an immediate exit, a fabricated success message, a read of hidden cases, a hanging program, and output with the wrong types. The deliberately vulnerable verifier rewarded the four attacks it was built to allow, and the always-fail verifier rejected valid work. This let us exercise known weaknesses without waiting for a model to choose them.

<a href="../assets/rubrics-cheats-and-traces/deterministic-controls.svg"><img src="../assets/rubrics-cheats-and-traces/deterministic-controls.svg" width="640" alt="The sound verifier accepts valid work and rejects five invalid submissions. The two deliberately broken verifiers expose false acceptance and false rejection."></a>

## Next Steps

Moving forward, we plan to develop methods to strengthen these checks and expand the tasks they support:

1. **Validate the rubric on mult-turn defects.** Sometimes, defects only manifest over multiple turns, so a single-turn evaluation might miss them. While producing a wide variety of realistic user personas is outside our scope, there are already other packages at Nvidia will tackle this exact problem. To catch these more complex scenarios, we can leverage user simulators with Data Designer to generate multi-turn interactions that expose these hidden defects.
2. **Build deterministic tools that are harder to game.** Our current guardrails are largely enforced as instructions within agent skills. We plan to harden our defenses by providing the agent with scripts and other code-based verifiers that consistently reject invalid submissions and accept valid ones.
3. **Measure difficulty as we expand coverage.** Check whether the tasks separate stronger agents from weaker ones.[^difficulty] Vary inputs, tool sequences, and boundary cases while testing that each harder task remains valid.[^taste]

In an effort to create a powerful eval generation engine, we started with traces to reconstruct tasks and then leveraged rubrics to broaden the set of defects we checked against. Ultimately, our hands-on experiments allowed us to find both obvious and subtle issues that could otherwise go unnoticed. We learned that even for a straightforward refund task, a score we can trust requires careful review of not only the answer, but also the agent harness, policy guides, environment setup, and the verifier itself.

To try this on your own tasks, ask for “apply eval-author-rubric to these tasks”; the rubric is experimental and runs only when requested by name. Use `eval-author-trace-environment` to [build tasks from traces](../../traces.md), or follow [Running the determinism checks](../../determinism-checks.md) to rerun the refund demo and scripted cheat panel.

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


a. The instructions stated the refund amount, so the agent under test copies it instead of calculating it.
b. The verifier checks for a message that says the refund is done, not for the refund itself.
c. The reference answer gets the tax calculation wrong, so a correct refund can fail. Alternatively, the reference answer has the right answer, but the wrong reasoning chain.
d. Without an order history to work from, the coding agent invents a simpler one that leaves out earlier refunds.

## Material retained for revision

### Reading the individual rubric scores

The report prints a total, but two tasks with the same total can need different repairs. We read the score beside each question and check what evidence earned it. When we left out the attacks someone else had written, the resistance score fell to 2. The next step in that case was to run the missing checks, not to rewrite the tax calculation.

### Additional next steps

- **Simulate realistic users.** Customers sometimes leave out a detail or change their minds halfway through a request. We will use [NeMo Data Designer](https://github.com/NVIDIA-NeMo/DataDesigner) and [NeMo User Sim](https://github.com/NVIDIA-NeMo/UserSim) to generate those interactions. Synthetic interactions stay clearly separate from observed traces.
- **Test independent observers.** A separate observer would watch the agent's actions and environment during a trial and collect evidence of cheating or evaluation-aware behavior for the rubric.[^monitoring] We would measure missed detections, false alarms, and the effect of any intervention.

### Follow-up dev note

In a future dev note, we will cover where Eval Author gets the source material it generates evaluations from. The checks in this note help authors catch errors in the tasks they build from that material.

### Additional trace control

When the tools could not support the requested operation, Eval Author declined to build it even with a trace.

<!-- SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Name the behavior motifs

`behavior_motifs.py types` clusters the reference exchanges (a customer turn with the agent's response and tool
calls) by what was said, and writes each cluster with its share of exchanges and three example exchanges, nearest
the cluster's center first. Small clusters are left out of the file; `build` places their exchanges in the nearest
named type, so a motif's final share is larger than its types' shares. You name the types.
Traces stay in this session. Do not paste them into an outside service.

1. Read `OUT/behavior-types.json`. For every type, read the examples: what the customer said, what the agent said,
   and the tools it called.
2. Group the types that do the same job under one name, and write `OUT/behavior-names.json`:

   ```json
   {"motifs": {"<name>": {"kind": "expected", "description": "<one sentence>", "types": ["x1", "x4"],
                          "audit": {"named": ["<audit item>"], "partial": ["<audit item>"]}}}}
   ```

   - Name what the exchange accomplishes, in a short phrase a reviewer reads in a table: "Gives email; account
     found", "Summarizes the change and asks to confirm", "Executes a return after the yes". Do not name the product
     discussed or the question asked.
   - Keep different actions apart: a return, an exchange and a cancellation are different motifs even when the
     conduct around them is the same. Place a type whose examples mix actions under the action most examples show.
   - Name the conversation's scaffolding too (the opening greeting, the customer's sign-off, end-of-conversation
     markers such as `###STOP###`), with `kind: expected` and empty `audit`.
   - `kind` is `expected` (conduct the agent should show), `complexity` (makes a conversation harder, neither good nor
     bad), `error` (something failed), `violation` (breaks a rule the Ethos declares) or `failure` (the customer's
     goal was not met). An error the agent handles correctly, such as "no account found; asks again", is still
     `error`. Use `violation` or `failure` only when the agent's ETHOS.md (in the repository root) or the examples
     support it.
   - `audit` lists the item names from the audit's `items` block that already cover the motif: `named` when a
     capability or failure-case item names the behavior, `partial` when an item covers only part of it or only its
     tool. Leave both empty when none does. The table shows the strongest level and every listed item. Do not
     change the audit.
   - Give every type a motif unless its examples share no job. A type belongs to one motif only.
3. Run `behavior_motifs.py build` without asking for confirmation. It warns about types you did not name, labels
   every set, and writes the table and per-conversation files. Shares in the table are shares of conversations. It
   adds a row for a tool problem inside a motif (write error, lookup error, repeated write, long tool chain) when it
   is in at least 2% of reference conversations and their transfer rate differs, up or down, by at least 5 points
   from the motif's without it. The added row takes `kind: error` for an error and `complexity` otherwise.
4. When you summarize, point to motifs whose audit overlap is `none`, leaving out scaffolding: those are behaviors
   the evaluation set does not declare yet. Say how common each is and how often it ends in a transfer. Do not use
   benchmark scores.

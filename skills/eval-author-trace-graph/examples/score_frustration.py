# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Score every customer message for complaints with NeMo Compass's classifier.

Run this with the Python that has NeMo Compass and its local embedding extra installed
(``uv pip install "nemo-compass[local-embedding]"``). It is kept out of ``scripts/``
because it needs torch and numpy, which the skill's own scripts do not.

  score_frustration.py --graphs OUT --sets production baseline usersim --out frustration.json

The encoder is Qwen/Qwen3-Embedding-8B at the revision Compass pins, run locally (on
Apple GPU when present). Messages are embedded in length-sorted batches with left
padding and last-token pooling, which is the same convention Compass uses one message
at a time. Scores are Compass's uncalibrated complaint probabilities; a message at or
above Compass's threshold is flagged.

Output (frustration/1): per conversation, the number of customer messages, how many
were flagged, the highest score, and the top flagged messages with their position
among the customer's messages. Nothing here uses the benchmark's recorded rewards.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from compass.compass_signals.user_embedding.embedding import UserEmbedding, UserEmbeddingGenerator
from compass.compass_signals.user_sentiment.classifier import ComplaintClassifier

QUOTE_LIMIT = 240
TOP = 3


def customer_messages(graphs_dir: Path, sets: list[str]) -> list[tuple[str, str, int, str]]:
    rows = []
    for name in sets:
        for line in (graphs_dir / f"{name}.jsonl").read_text().splitlines():
            graph = json.loads(line)
            position = 0
            for node in graph["nodes"]:
                if node["kind"] == "user":
                    rows.append((name, graph["trace_id"], position, str(node.get("text") or "")))
                    position += 1
    return rows


def embed_batches(generator: UserEmbeddingGenerator, texts: list[str], batch: int):
    """Yield (index, UserEmbedding) for each text, embedding in length-sorted batches."""
    import torch

    tokenizer, model = generator.tokenizer, generator.model
    prefix = generator.projection.metadata["encoder"]["prefix"]
    limit = generator.projection.metadata["max_tokens"]
    lengths = [len(tokenizer(prefix + t[:20000], truncation=False)["input_ids"]) for t in texts]
    order = sorted(range(len(texts)), key=lambda i: lengths[i])
    for start in range(0, len(order), batch):
        chunk = [i for i in order[start : start + batch] if lengths[i] <= limit]
        if not chunk:
            continue
        tokens = tokenizer(
            [prefix + texts[i][:20000] for i in chunk], padding=True, truncation=False, return_tensors="pt"
        )
        with torch.inference_mode():
            hidden = model(**tokens.to(model.device)).last_hidden_state[:, -1].float()
            vectors = torch.nn.functional.normalize(hidden, dim=-1).cpu().numpy()
        for i, vector in zip(chunk, vectors):
            yield i, UserEmbedding(data=generator.projection.compress(vector), token_count=lengths[i])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--graphs", type=Path, required=True)
    parser.add_argument("--sets", nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--device", default=None)
    parser.add_argument("--limit", type=int, default=0, help="score only the first N messages (for a trial run)")
    parser.add_argument("--check", type=int, default=3, help="re-score N messages one at a time and compare")
    args = parser.parse_args(argv)

    rows = customer_messages(args.graphs, args.sets)
    if args.limit:
        rows = rows[: args.limit]
    generator = UserEmbeddingGenerator(device=args.device)
    classifier = ComplaintClassifier(generator.projection)
    threshold = classifier.metadata["threshold"]
    texts = [r[3] for r in rows]
    scores = [None] * len(rows)
    started = time.time()
    done = 0
    for i, embedding in embed_batches(generator, texts, args.batch):
        scores[i] = classifier.classify(embedding).scores["complaint"]
        done += 1
        if done % 200 == 0:
            rate = done / (time.time() - started)
            print(
                f"{done}/{len(rows)} messages, {rate:.1f}/s, about {(len(rows) - done) / rate / 60:.0f} min left",
                flush=True,
            )

    worst = 0.0
    for i in [j for j, s in enumerate(scores) if s is not None][: args.check]:
        single = classifier.classify(generator.generate_local([texts[i]])[0]).scores["complaint"]
        worst = max(worst, abs(single - scores[i]))
    print(f"batched against one-at-a-time scoring, largest difference on {args.check} messages: {worst:.4f}")

    traces: dict[str, dict] = {}
    for (name, trace, position, text), score in zip(rows, scores):
        entry = traces.setdefault(trace, {"set": name, "customer_messages": 0, "flagged": 0, "max": 0.0, "top": []})
        entry["customer_messages"] += 1
        if score is None:
            continue
        entry["max"] = max(entry["max"], round(score, 4))
        if score >= threshold:
            entry["flagged"] += 1
            entry["top"].append({"message": position, "score": round(score, 4), "text": text[:QUOTE_LIMIT]})
    for entry in traces.values():
        entry["top"] = sorted(entry["top"], key=lambda t: -t["score"])[:TOP]
    out = {
        "schema": "frustration/1",
        "encoder": generator.projection.metadata["encoder"]["model"],
        "revision": generator.projection.metadata["encoder"]["revision"],
        "threshold": threshold,
        "messages": len(rows),
        "scored": sum(s is not None for s in scores),
        "seconds": round(time.time() - started),
        "traces": traces,
    }
    args.out.write_text(json.dumps(out, separators=(",", ":")) + "\n")
    flagged = sum(1 for t in traces.values() if t["flagged"])
    print(f"wrote {args.out}: {len(traces)} conversations, {flagged} with at least one flagged message")
    return 0


if __name__ == "__main__":
    sys.exit(main())

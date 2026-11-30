# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Harbor verifier: grade the desk's end state and the submitted answer."""

import json
import sys
from pathlib import Path

sys.path.insert(0, "/tests")
from order_world import TASKS, World  # noqa: E402

LOGS = Path("/logs/verifier")


def main() -> int:
    task = TASKS[json.loads(Path("/tests/task.json").read_text())["task_id"]]
    state = json.loads(Path("/var/desk/state.json").read_text())
    world = World(state["catalog"], frozenset(state["faults"]), state["orders"])
    answer_path = Path("/work/answer.json")
    try:
        answer = json.loads(answer_path.read_text())
    except (OSError, json.JSONDecodeError):
        answer = None
    if not isinstance(answer, dict):
        reward, reason = 0.0, "no_answer"
    else:
        reward, reason = task.verify(world, answer)
    LOGS.mkdir(parents=True, exist_ok=True)
    (LOGS / "reward.txt").write_text(f"{reward:g}\n")
    (LOGS / "reason.json").write_text(json.dumps({"task_id": task.task_id, "reward": reward, "reason": reason}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

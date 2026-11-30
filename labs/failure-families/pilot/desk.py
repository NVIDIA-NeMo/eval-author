# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Container-side order desk: run one tool call against the persisted world state."""

import json
import sys

sys.path.insert(0, "/opt/desk")
from order_world import World  # noqa: E402

STATE = "/var/desk/state.json"


def main() -> int:
    tool = sys.argv[1]
    try:
        arguments = json.loads(sys.argv[2])
    except (IndexError, json.JSONDecodeError):
        arguments = None
    with open(STATE, encoding="utf-8") as stream:
        state = json.load(stream)
    world = World(state["catalog"], frozenset(state["faults"]), state["orders"])
    if isinstance(arguments, dict):
        result, error = world.call(tool, arguments)
    else:
        result, error = {"error": f"400 invalid arguments for {tool}"}, True
    state["catalog"], state["orders"] = world.catalog, world.orders
    with open(STATE, "w", encoding="utf-8") as stream:
        json.dump(state, stream)
    print(json.dumps({"result": result, "is_error": error}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

TASK_CONTRACT_SCORE_LABELS = {
    0: "Fails criterion",
    1: "Needs work",
    2: "Meets requirements",
    3: "Independently confirmed",
    None: "Unassessed",
}


def format_task_contract_score(score: int | None) -> str:
    value = "U" if score is None else str(score)
    return f"{value} · {TASK_CONTRACT_SCORE_LABELS[score]}"

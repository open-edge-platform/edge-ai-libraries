# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Static, reproducible prompt fixtures at ~128 / ~512 / ~2048 input tokens.

Content is neutral, self-contained English prose so runs are deterministic and
carry no external dependency. Actual token counts are verified against the
server's `usage.prompt_tokens` at runtime (see latency.verify_prompt_tokens)
and reported alongside results.
"""

# A single neutral paragraph (~110 words) used as the repeatable base unit.
_UNIT = (
    "The city waterworks began operation in the late nineteenth century, drawing "
    "supply from a reservoir fed by mountain snowmelt. Engineers of the period "
    "designed the pumping stations to run continuously, and the brick buildings "
    "that housed them still stand today. Over the decades the network expanded "
    "outward, adding filtration basins, pressure regulators, and miles of iron "
    "main beneath the streets. Maintenance crews learned to read subtle signs of "
    "wear, replacing valves before they failed and lining pipes to slow "
    "corrosion. The system's reliability became a point of civic pride, quietly "
    "delivering clean water to homes and factories through every season without "
    "the residents above ever giving it a moment of thought. "
)

_INSTRUCTIONS = {
    "short": "Summarize the following passage in one sentence:\n\n",
    "medium": "Read the following document and list its key points:\n\n",
    "long": "Analyze the following text and explain its main argument in detail:\n\n",
}

# Repetition counts tuned so total prompt lands near the target token counts.
# Verified/adjusted at runtime; these are the starting fixtures.
_REPEATS = {
    "short": 1,    # ~128 input tokens
    "medium": 4,   # ~512 input tokens
    "long": 16,    # ~2048 input tokens
}


def get_prompt(bucket):
    if bucket not in _INSTRUCTIONS:
        raise KeyError(f"unknown bucket: {bucket}")
    return _INSTRUCTIONS[bucket] + (_UNIT * _REPEATS[bucket]).strip()


# Approximate target input-token counts, for reporting.
TARGET_INPUT_TOKENS = {"short": 128, "medium": 512, "long": 2048}

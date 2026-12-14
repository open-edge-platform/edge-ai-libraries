# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Sample module with a seeded defect for the code-repair benchmark."""

def divide(a, b):
    # BUG: uses floor division; tests expect true division for floats
    return a // b

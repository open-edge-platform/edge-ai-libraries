# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""GSP1 wire-format constants and codec configuration of the XPU backend (docs/algorithm_gdn.md section 2.6 documents the
byte layout)."""
from __future__ import annotations

import struct
from dataclasses import dataclass

MAGIC = b"GSP1"
VERSION = 1
LEVELS = (0, 2, 3, 4, 8, 16)                     # bits per factor row: 0 = omitted, 16 = fp16
HEADER_FMT = ">4sBBBB8sHHHHHHf"                  # magic, version, weights kind, 2 reserved, fingerprint, Lg B H K V r, budget
HEADER_SIZE = struct.calcsize(HEADER_FMT)


@dataclass(frozen=True)
class SpectralConfig:
    budget_bits: float = 3.15      # bits per state value, side information and headers included
    r_max: int = 96                # SVD components kept per head (96 for >= 3 bit, 64 for 2.3 bit in the prototype)
    side_bits: int = 3             # level map bits per component (fixed by the 6 levels)


def payload_upper_bound(n_layers: int, blocks: int, heads: int, key_dim: int, value_dim: int, budget_bits: float) -> int:
    """Upper bound of one GSP1 payload (the allocator never exceeds the byte budget; 64 bytes cover rounding and the level
    map's last byte, 4 bytes per state the length table).  Mirrors kvweave_spectral::payload_upper_bound."""
    n = n_layers * blocks
    return int(budget_bits * n * heads * key_dim * value_dim / 8.0) + 64 + 4 * n


def framed_upper_bound(n_layers: int, blocks: int, heads: int, key_dim: int, value_dim: int, budget_bits: float) -> int:
    """Upper bound of the framed ssm payload (layer-id prefix + GSP1), excluding the leading flag byte."""
    return 1 + n_layers + payload_upper_bound(n_layers, blocks, heads, key_dim, value_dim, budget_bits)

# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Mapping from registered KV-cache tensors to the weight tables' layer index."""
from __future__ import annotations

import re
from collections.abc import Sequence


def linear_layer_ordinals(kv_names: Sequence[str], layer_types: Sequence[str]) -> list[int]:
    """Index among the model's linear-attention layers of every KV tensor name, in the order given.

    ``kv_names`` are the names ('...layers.<n>....') of one group's KV tensors in chunk layer-axis order (the registration
    order); ``layer_types`` is the model config's per-layer type list.  The weight tables are indexed by this ordinal, so
    anything inconsistent raises instead of silently picking a wrong table."""
    linear = {i: n for n, i in enumerate(i for i, t in enumerate(layer_types) if t == "linear_attention")}
    out = []
    for name in kv_names:
        m = re.search(r"layers\.(\d+)\.", name)
        if m is None:
            raise RuntimeError(f"cannot parse a layer number from kv cache name {name!r}")
        i = int(m.group(1))
        if i not in linear:
            raise RuntimeError(f"kv cache {name!r} (layer {i}) is not a linear_attention layer")
        out.append(linear[i])
    return out

# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Pick which build of the CPU quantization kernels to load.

``setup.py`` builds the CPU kernels once per instruction set
(``kvweave._kvweave_quant_avx2`` / ``kvweave._kvweave_quant_avx512``); the module
``kvweave.kvweave_quant`` loads the best one the running CPU supports. Everything
here is plain Python so the choice can be unit tested without either build.
"""

import importlib.util
import os
import sys

# ISAs in order of preference.
ISA_ORDER = ("avx512", "avx2")

# Kernel flags the build was compiled with (setup.py: AVX512_FLAGS / AVX2_FLAGS),
# as the Linux kernel names them in /proc/cpuinfo.
REQUIRED_CPU_FLAGS = {
    "avx512": frozenset({"avx512f", "avx512bw", "avx512dq", "avx512_fp16", "avx512_bf16"}),
    "avx2": frozenset({"avx2", "fma", "f16c"}),
}

ENV_CPU_ISA = "KVWEAVE_CPU_ISA"


def cpu_flags(cpuinfo_path="/proc/cpuinfo"):
    """CPU feature flags of this host, or an empty set when they cannot be read."""
    if not sys.platform.startswith("linux"):
        return frozenset()
    try:
        with open(cpuinfo_path, encoding="utf-8") as f:
            for line in f:
                if line.startswith("flags"):
                    return frozenset(line.split(":", 1)[1].split())
    except OSError:
        pass
    return frozenset()


def available_builds():
    """ISAs for which an extension module was built into this install."""
    return tuple(
        isa
        for isa in ISA_ORDER
        if importlib.util.find_spec(f"kvweave._kvweave_quant_{isa}") is not None
    )


def choose_isa(requested, flags, available):
    """Return the ISA to load.

    ``requested`` is ``auto`` or an ISA name (``KVWEAVE_CPU_ISA``). ``flags`` are the
    CPU feature flags; an empty set means "unknown" (non-Linux or no /proc), in which
    case only ``avx2`` is assumed to work, as it was before runtime selection existed.
    """
    requested = (requested or "auto").strip().lower() or "auto"
    if requested != "auto" and requested not in ISA_ORDER:
        raise ValueError(f"{ENV_CPU_ISA} must be 'auto', 'avx2' or 'avx512', got {requested!r}")

    def usable(isa):
        if isa not in available:
            return False
        if not flags:
            return isa == "avx2" or requested == isa
        return REQUIRED_CPU_FLAGS[isa] <= flags

    candidates = ISA_ORDER if requested == "auto" else (requested,)
    for isa in candidates:
        if usable(isa):
            return isa

    missing = {
        isa: sorted(REQUIRED_CPU_FLAGS[isa] - flags) if flags else "unknown"
        for isa in ISA_ORDER
        if isa in available
    }
    raise ImportError(
        f"no usable kvweave CPU kernel build (requested={requested}, built={list(available)}, "
        f"CPU flags missing per build={missing}). Rebuild with KVWEAVE_ISA=avx2 or all."
    )


def select_isa():
    """The ISA to load on this host, honouring ``KVWEAVE_CPU_ISA``."""
    return choose_isa(os.environ.get(ENV_CPU_ISA, "auto"), cpu_flags(), available_builds())

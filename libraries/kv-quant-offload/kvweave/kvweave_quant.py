# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""CPU quantization kernels: loads the build that matches the running CPU.

The kernels are compiled once per instruction set (``kvweave._kvweave_quant_avx2``
and, when the compiler supports it, ``kvweave._kvweave_quant_avx512``). Importing
this module picks the best one the CPU can run and stands in for it, so
``from kvweave import kvweave_quant`` keeps working unchanged. Set
``KVWEAVE_CPU_ISA=avx2`` or ``avx512`` to force a build (``auto`` is the default);
``kvweave_quant.build_info()["isa"]`` tells which one is loaded.
"""

import importlib
import sys

from kvweave import _isa

_module = importlib.import_module(f"kvweave._kvweave_quant_{_isa.select_isa()}")

# The loaded extension replaces this module, so attribute access, ``from ... import``
# and ``build_info()`` all go straight to the compiled code.
sys.modules[__name__] = _module

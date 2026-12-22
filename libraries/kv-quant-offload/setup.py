# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import os
import shutil
import subprocess
import sys
from pathlib import Path

import torch
from setuptools import setup
from torch.utils.cpp_extension import BuildExtension, CppExtension, include_paths

CSRC_DIR = Path("kvweave/csrc")
BINDINGS_DIR = Path("kvweave/bindings")
REPO_ROOT = Path(__file__).resolve().parent

# Re-declare third-party include dirs as system headers (-isystem) so
# -Wconversion/-Wall/-Wextra below apply to kvweave's own code without
# erroring on warnings in headers this project doesn't control: libtorch's
# own headers (not -Wconversion-clean), and -- for KVWEAVE_XPU=1 builds --
# the oneAPI/SYCL runtime headers that the `intel-sycl-rt`/`dpcpp-cpp-rt` pip
# packages drop directly under the venv's `sys.prefix/include` (e.g.
# sycl/detail/defines_elementary.hpp, which uses [[deprecated]] in a way
# -Wall treats as an error under -Werror).
THIRDPARTY_ISYSTEM_FLAGS = [
    flag
    for path in [*include_paths(), os.path.join(sys.prefix, "include")]
    for flag in ("-isystem", path)
]

AVX512_FLAGS = [
    "-mavx512bw",
    "-mavx512fp16",
    "-mavx512f",
    "-mavx512dq",
    "-mavx512bf16",
]

AVX2_FLAGS = [
    "-mavx2",
    "-mfma",
    "-mf16c",
]

# KVWEAVE_ISA picks which CPU kernel builds are produced:
#   all     (default) build both; kvweave/kvweave_quant.py loads the best one the
#           running CPU supports (KVWEAVE_CPU_ISA overrides that choice at runtime).
#           If the compiler cannot target AVX-512 FP16/BF16 only avx2 is built.
#   avx2    build only the AVX2 kernels.
#   avx512  build only the AVX-512 kernels (needs AVX-512 FP16/BF16 on the host
#           that loads them; the runtime selection refuses them otherwise).
isa_request = os.environ.get("KVWEAVE_ISA", "all").lower()
if isa_request not in ("all", "avx2", "avx512"):
    raise ValueError("KVWEAVE_ISA must be 'all', 'avx2' or 'avx512'")
ISA_FLAGS = {"avx2": AVX2_FLAGS, "avx512": AVX512_FLAGS}

# Set KVWEAVE_XPU=1 to additionally build the kvweave_quant_xpu extension
# (SYCL/DPC++ quantize/dequantize kernels for Intel GPUs). Default is CPU-only.
xpu_enabled = os.environ.get("KVWEAVE_XPU", "0") == "1"

# Set KVWEAVE_XPU_AOT to a comma-separated list of ocloc device names to also
# compile the XPU kernels ahead of time for those GPUs, e.g. "ptl" (Panther Lake
# Arc B390, IP 30.0.4), "bmg" (BMG-G21: Arc B580 / Pro B60, IP 20.1.0),
# "bmg-g31" (BMG-G31: Arc Pro B70, IP 20.2.0); `ocloc ids <name>` shows a name's
# IP versions, and a binary only runs on the IP version it was built for. Without it the extension carries only
# SPIR-V, which the driver JIT-compiles on the first kernel launch of each
# process -- tens of seconds, during which the calling thread holds the GIL and
# the engine stalls. The generic spir64 image is kept, so GPUs not listed still
# work through JIT. `sycl-ls --verbose` shows a GPU's architecture
# (intel_gpu_<name>); `ocloc compile --help` lists the accepted device names.
xpu_aot_devices = [d.strip() for d in os.environ.get("KVWEAVE_XPU_AOT", "").split(",") if d.strip()]
# SPV_INTEL_split_barrier (spectral_sycl.cpp launch_jacobi) is enabled at the
# device link; with more than one SYCL target the translator option has to name
# each target (-Xspirv-translator=<target>).
SPIRV_SPLIT_BARRIER = "-spirv-ext=+SPV_INTEL_split_barrier"
if xpu_aot_devices:
    XPU_TARGET_COMPILE_FLAGS = ["-fsycl-targets=spir64_gen,spir64"]
    XPU_TARGET_LINK_FLAGS = [
        "-fsycl-targets=spir64_gen,spir64",
        # -Xsycl-target-backend=<triple> takes its value as the NEXT argument.
        "-Xsycl-target-backend=spir64_gen", f"-device {','.join(xpu_aot_devices)}",
        "-Xspirv-translator=spir64_gen", SPIRV_SPLIT_BARRIER,
        "-Xspirv-translator=spir64", SPIRV_SPLIT_BARRIER,
    ]
else:
    XPU_TARGET_COMPILE_FLAGS = []
    XPU_TARGET_LINK_FLAGS = ["-Xspirv-translator", SPIRV_SPLIT_BARRIER]

# Set KVWEAVE_COMPILER=icpx to force the Intel oneAPI compiler for the Python
# extension. This keeps the pybind module/API unchanged while matching the
# native icpx benchmark compiler more closely. KVWEAVE_XPU=1 requires icpx
# regardless of KVWEAVE_COMPILER, since the XPU extension needs -fsycl.
compiler = os.environ.get("KVWEAVE_COMPILER", "").lower()
if compiler not in ("", "default", "icpx"):
    raise ValueError("KVWEAVE_COMPILER must be 'default' or 'icpx'")

if compiler == "icpx" or xpu_enabled:
    os.environ.setdefault("CC", "icx")
    os.environ.setdefault("CXX", "icpx")
    if shutil.which(os.environ["CXX"]) is None:
        raise RuntimeError(
            (
                "KVWEAVE_COMPILER=icpx requested"
                if compiler == "icpx"
                else "KVWEAVE_XPU=1 requested"
            )
            + ", but icpx is not in PATH. Source /opt/intel/oneapi/setvars.sh "
            "or use a container image with oneAPI compiler paths preconfigured."
        )
    compiler = "icpx"
else:
    compiler = Path(os.environ.get("CXX", "default")).name or "default"

# Set KVWEAVE_MULTITHREAD=0 to disable OpenMP multithreading
use_mt = os.environ.get("KVWEAVE_MULTITHREAD", "1") != "0"
# icpx treats -fopenmp as a deprecated spelling of -qopenmp and (with -Werror)
# fails the build over it; gcc/g++ only understands -fopenmp.
OPENMP_FLAG = "-qopenmp" if compiler == "icpx" else "-fopenmp"
MT_COMPILE_FLAGS = [OPENMP_FLAG, "-DUSE_MULTITHREADING"] if use_mt else []
MT_LINK_FLAGS = [OPENMP_FLAG] if use_mt else []

BUILD_DEFINES = [
    f'-DKVWEAVE_BUILD_COMPILER="{compiler}"',
    f'-DKVWEAVE_BUILD_MULTITHREAD={1 if use_mt else 0}',
]


def compiler_accepts(flags):
    """True when the host C++ compiler accepts all of ``flags``."""
    cxx = os.environ.get("CXX", "c++").split()
    try:
        result = subprocess.run(
            [*cxx, *flags, "-x", "c++", "-fsyntax-only", "-"],
            input="int main() { return 0; }\n",
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return False
    return result.returncode == 0


if isa_request == "all":
    isas = ["avx2"]
    if compiler_accepts(AVX512_FLAGS):
        isas.append("avx512")
    else:
        print("kvweave: the compiler cannot target AVX-512 FP16/BF16; building the avx2 kernels only")
else:
    isas = [isa_request]

# Intel-required C/C++ compiler hardening flags for release builds (SDL429).
# Written explicitly rather than relying on a given toolchain's default specs
# (e.g. Ubuntu's patched gcc enables some of these by default, but icpx or a
# plain upstream gcc may not), so protection is guaranteed regardless of the
# build environment.
HARDENING_COMPILE_FLAGS = [
    "-Wall",
    "-Wextra",
    "-Werror",
    "-Wconversion",
    "-Wimplicit-fallthrough",
    "-Wformat",
    "-Wformat-security",
    "-Werror=format-security",
    "-fstack-protector-strong",
    "-fstack-clash-protection",
    # CET (shadow stack + indirect branch tracking). Kept at "full" rather
    # than trading down to "branch" for Spectre retpoline (-mretpoline /
    # -mfunction-return=thunk + -mindirect-branch=thunk), since
    # -fcf-protection=full conflicts with the retpoline thunk flags on GCC.
    # -fsanitize=cfi was evaluated and intentionally not used: it requires
    # -flto (switching object format to LLVM bitcode, which icpx can't also
    # emit as native objects via -ffat-lto-objects) and the standard itself
    # recommends it only for final binaries, not libraries like this one.
    #
    # Under icpx -fsycl, -fcf-protection=full is wrapped in -Xarch_host: CET
    # is an x86 host-CPU feature with no meaning for the spir64 SYCL device
    # compilation pass, and icpx (with -Werror) hard-fails on the "ignored
    # option" warning otherwise. -Xarch_host is icpx/clang-only syntax, so
    # this can't be a flag gcc would also accept.
    *(["-Xarch_host", "-fcf-protection=full"] if compiler == "icpx" else ["-fcf-protection=full"]),
    "-D_FORTIFY_SOURCE=3",
    "-D_GLIBCXX_ASSERTIONS",
]
HARDENING_LINK_FLAGS = [
    "-Wl,-z,relro,-z,now",
    "-Wl,-z,noexecstack",
    # NOTE: -Wl,-z,nodlopen is intentionally omitted. It marks the shared
    # object as refusing dlopen(), but this extension IS loaded via dlopen()
    # by Python's import machinery -- enabling it makes the module unimportable.
]

def make_quant_extension(isa):
    return CppExtension(
        # The Python module kvweave.kvweave_quant selects between these at import time.
        name=f"kvweave._kvweave_quant_{isa}",
        sources=[
            str(BINDINGS_DIR / "kvweave_quant_wrapper.cpp"),
            str(CSRC_DIR / "quant.cpp"),
        ],
        include_dirs=[str(REPO_ROOT / CSRC_DIR)],
        extra_compile_args=[
            "-O3",
            "-std=c++20",
            *ISA_FLAGS[isa],
            *MT_COMPILE_FLAGS,
            *BUILD_DEFINES,
            f'-DKVWEAVE_BUILD_ISA="{isa}"',
            *THIRDPARTY_ISYSTEM_FLAGS,
            *HARDENING_COMPILE_FLAGS,
        ],
        extra_link_args=[*MT_LINK_FLAGS, *HARDENING_LINK_FLAGS],
    )


ext_modules = [make_quant_extension(isa) for isa in isas]

if xpu_enabled:
    xpu_extension = CppExtension(
        name="kvweave.kvweave_quant_xpu",
        sources=[
            str(BINDINGS_DIR / "kvweave_quant_xpu_wrapper.cpp"),
            str(CSRC_DIR / "quant_sycl.cpp"),
            str(CSRC_DIR / "spectral_sycl.cpp"),
        ],
        include_dirs=[str(REPO_ROOT / CSRC_DIR)],
        extra_compile_args=[
            "-std=c++20",
            "-fsycl",
            *XPU_TARGET_COMPILE_FLAGS,
            "-O3",
            "-fp-model=precise",
            "-DKVWEAVE_XPU=1",
            *THIRDPARTY_ISYSTEM_FLAGS,
            *HARDENING_COMPILE_FLAGS,
        ],
        extra_link_args=["-fsycl", *XPU_TARGET_LINK_FLAGS, *HARDENING_LINK_FLAGS],
    )
    ext_modules.append(xpu_extension)

setup(
    ext_modules=ext_modules,
    cmdclass={"build_ext": BuildExtension},
)


# pip uninstall -y kvweave-quant || true && rm -rf build kvweave_quant.egg-info && python setup.py install
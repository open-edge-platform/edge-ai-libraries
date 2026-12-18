// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
//
// XMX (systolic array) matrix multiply for SYCL device code, through the `dpas` instruction.
//
// One call is one sub-group (SIMD16) doing D[8 x 16] (f32) += A[8 x 16] (f16) * B[16 x 16] (f16).  The operands are not
// loaded through joint_matrix: DPC++ 2026.1 has no joint_matrix overload for these Xe3 shapes, and the instruction is
// a plain register-to-register operation, so it is issued with inline vISA asm (the same asm sycl-tla's
// cute::XE_DPAS_TT<8, float, half> uses).
//
// Register image.  A SIMD16 variable of vector type T[n] holds element e of lane l at flat index e * 16 + l.  dpas reads
//   A  as an 8 x 16 row-major half matrix       flat index m * 16 + j      -> lane j, element m   (u16x8)
//   B  as a 16 x 16 VNNI half matrix            flat index (kp * 16 + n) * 2 + t, with k = 2 kp + t
//                                                                           -> lane (f % 16), element (f / 16)   (u16x16)
//   D  as an 8 x 16 f32 matrix                  D[m][n]                    -> lane n, element m   (f32x8)
// A caller that wants one vector load per lane keeps each tile "lane-major" in SLM: lane l reads the 8 (A) / 16 (B)
// halves it owns contiguously, i.e. the tile is stored at index l * 8 + e (A) or l * 16 + e (B).
#pragma once

#include <cstdint>

namespace kvweave_xmx {

using u16x8 = uint16_t __attribute__((ext_vector_type(8)));    // half bits, A operand, per lane
using u16x16 = uint16_t __attribute__((ext_vector_type(16)));  // half bits, B operand, per lane
using f32x8 = float __attribute__((ext_vector_type(8)));       // accumulator, per lane

// d += a * b (f16 x f16 -> f32, 8 x 16 x 16).  Device code only; a no-op on the host pass of a SYCL compilation.
inline void dpas_f16_8x16x16(f32x8& d, const u16x8& a, const u16x16& b) {
#if defined(__SYCL_DEVICE_ONLY__)
    asm("{\n"
        ".decl DST     v_type=G type=f num_elts=128 alias=<%0,0>\n"
        ".decl SRC1_UD v_type=G type=UD num_elts=128 alias=<%2,0>\n"
        ".decl SRC2_UD v_type=G type=UD num_elts=64 alias=<%1,0>\n"
        "dpas.hf.hf.8.8 (M1, 16) DST.0 DST.0 SRC1_UD.0 SRC2_UD(0,0)\n"
        "}\n"
        : "+rw"(d)
        : "rw"(a), "rw"(b));
#else
    (void)d;
    (void)a;
    (void)b;
#endif
}

}  // namespace kvweave_xmx

// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
//
// XPU (SYCL) kernels for the GDN spectral ssm codec (docs/algorithm_gdn.md).  The wire format is GSP1
// (layout: docs/algorithm_gdn.md section 2.6).
#pragma once

#include <sycl/sycl.hpp>
#include <cstdint>

namespace kvweave_spectral {

constexpr int N = 128;        // K == V == 128 (Qwen3.5 GDN head); the kernels are specialised for it
constexpr int NUM_LEVELS = 6; // omit, 2, 3, 4, 8, 16 bit
constexpr int MAX_UNITS = 4096;

struct EncodeArgs {
    int n_states;        // Lg * B
    int H;               // heads per state
    int r;               // components kept per head (<= N)
    int weights_kind;    // 0 none, 1 diag (full is handled outside the kernel)
    int Lg;              // leading layer count of src (layer_idx has Lg entries)
    int B;               // blocks per layer
    double budget;       // allocator byte budget per state, header / g / level map already removed
    float eps_abs;       // Jacobi: skip a rotation when |gamma| <= eps_abs * ||S~||_F^2 (absolute floor)
    int max_sweeps;
    int header_bytes;    // 32 + 4 * n_states (GSP1)
};

// Device workspace, sized by workspace_bytes() and carved by the caller (all device memory).
struct Workspace {
    float* wt;           // [n_states*H][N*N]       weighted state, row = v, col = k
    int32_t* scr;        // [n_states*H][512]       Jacobi inter-phase scratch (norms, ranks, flags, order)
    float* us;           // [n_states*H][r][N]      sigma_j x_j  (V-side, un-normalised), rank-major
    float* vr;           // [n_states*H][r][N]      y_j          (K-side, unit norm)
    float* sig;          // [n_states*H][r]         singular values of the g-normalised head matrix
    float* gbuf;         // [n_states]              state RMS
    float* ss;           // [n_states*H]            per-head sum of squares of the weighted state
    float* dist;         // [n_states][H*r][NUM_LEVELS]
    uint8_t* pick;       // [n_states][H*r]
    uint16_t* rank;      // [n_states][H*r]         position of the unit inside its level section
    uint32_t* lens;      // [n_states]
    int32_t* counts;     // [n_states][NUM_LEVELS]
    uint64_t* offs;      // [n_states + 1]          byte offset of every state record inside the payload
};

size_t workspace_bytes(const EncodeArgs& a);
void carve_workspace(void* base, const EncodeArgs& a, Workspace& w);

// payload size upper bound for the given geometry (header + states), used by estimate_mamba_serialized_size
int64_t payload_upper_bound(int n_states, int H, int r, double budget_bits);

// src: [Lg, B, H, V, K] fp32 (vLLM layout); wk/wv: [Ltab, H, N] fp32 (nullptr for kind none); layer_idx: [Lg] int32.
// dst must hold payload_upper_bound() bytes and already contain the 32-byte GSP1 header; the kernels fill the state
// lengths (big-endian) and the states, and store the total payload length in *total_len (device).
void spectral_encode(sycl::queue& q, const float* src, const float* wk, const float* wv, const int32_t* layer_idx,
                     const EncodeArgs& a, const Workspace& w, uint8_t* dst, int64_t* total_len);

// Gathers one mamba chunk's ssm sub-state straight from paged KV pages into a dense fp32 [Lg, B, elems] buffer
// (elems = H * N * N; the layout inside a page is [H, V, K], i.e. vLLM's).  layer_ptrs: [Lg] device pointers (uintptr),
// block_ids: [B] device ids (checked against num_blocks, a bad id traps), element (l, b, e) is read at
// layer_ptrs[l] + block_ids[b] * page_stride_bytes + base_off_bytes + e * sizeof(T).  dtype: 0 fp16, 1 bf16, 2 fp32.
void spectral_gather_paged(sycl::queue& q, const uintptr_t* layer_ptrs, const int64_t* block_ids, int64_t num_blocks,
                           int64_t page_stride_bytes, int64_t base_off_bytes, int dtype, int Lg, int B, int64_t elems,
                           float* dst);

// payload: starts at the GSP1 header; out: [Lg, B, H, V, K] fp32; wk_inv/wv_inv: [Ltab, H, N] fp32 (nullptr for none)
void spectral_decode(sycl::queue& q, const uint8_t* payload, const float* wk_inv, const float* wv_inv,
                     const int32_t* layer_idx, int Lg, int B, int H, int r, int weights_kind, float* out);

// Same decode, but each state is written (converted to dtype 0 fp16 / 1 bf16 / 2 fp32) straight into its paged KV page:
// element (l, b, head, v, k) goes to layer_ptrs[l] + block_ids[b] * page_stride_bytes + base_off_bytes +
// ((head * N + v) * N + k) * sizeof(T).  The first skip_blocks blocks of every layer are neither computed nor written;
// a block id outside [0, num_blocks) traps.
void spectral_decode_paged(sycl::queue& q, const uint8_t* payload, const float* wk_inv, const float* wv_inv,
                           const int32_t* layer_idx, const uintptr_t* layer_ptrs, const int64_t* block_ids,
                           int64_t num_blocks, int64_t page_stride_bytes, int64_t base_off_bytes, int dtype,
                           int skip_blocks, int Lg, int B, int H, int r, int weights_kind);

}  // namespace kvweave_spectral

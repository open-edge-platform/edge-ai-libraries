// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
//
// GDN spectral ssm codec, XPU kernels.  See docs/algorithm_gdn.md for the math and the stage-by-stage walkthrough.
//
//   encode:  prep (weights + RMS) -> jacobi (one-sided SVD) -> distortion table -> allocator -> offsets -> pack
//   decode:  one fused kernel per state (level map -> dequantise -> sum of outer products -> inverse weights -> write)
//
// One work-group handles one (state, head) matrix in the SVD and distortion stages and one whole state in the allocator,
// pack and decode stages.  Everything is specialised for 128 x 128 heads and the six precision levels
// {omit, 2, 3, 4, 8, 16 bit}.
#include "spectral_sycl.hpp"
#include "xmx_dpas.hpp"

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>
#include <string>

// The index arithmetic mixes int tile coordinates with size_t global offsets everywhere; the values are bounded
// (N = 128, n_states * H * N * N < 2^31 * 2^15) and covered by the unit tests, so the sign-conversion diagnostic
// (part of -Wconversion in the project-wide hardening flags) is silenced for this file only.
#pragma clang diagnostic ignored "-Wsign-conversion"

// Split work-group barrier (SPV_INTEL_split_barrier; setup.py passes -Xspirv-translator -spirv-ext=+SPV_INTEL_split_barrier at the
// device link).  Must be declared at global scope.  Used only in launch_jacobi: arrive (semantics 0x104) after a step's
// write-back, wait (0x102) right before the next step's rotating-block load, so the barrier latency overlaps the work between.
#ifdef __SYCL_DEVICE_ONLY__
extern "C++" SYCL_EXTERNAL void __spirv_ControlBarrierArriveINTEL(int exec, int mem, int sem) noexcept;
extern "C++" SYCL_EXTERNAL void __spirv_ControlBarrierWaitINTEL(int exec, int mem, int sem) noexcept;
#endif

namespace kvweave_spectral {
namespace {

constexpr int SG = 16;                    // sub-group size used throughout
constexpr int RPL = N / SG;               // elements per lane of a 128-long row
constexpr int WG_DIST = 32 * SG;          // distortion: one sub-group per component (r = 96 -> exactly 3 each)
constexpr int WG_STATE = 1024;            // state-level kernels
constexpr int WG_PACK = 32 * SG;          // pack: one work-group per head matrix
constexpr int UPT = MAX_UNITS / WG_STATE; // units per thread in state-level kernels
constexpr int LEVEL_BITS[NUM_LEVELS] = {0, 2, 3, 4, 8, 16};

inline int qmax_of(int bits) { return (1 << (bits - 1)) - 1; }
inline int row_bytes(int bits) { return N * bits / 8; }

inline size_t align_up(size_t x, size_t a) { return (x + a - 1) / a * a; }

// ---------------------------------------------------------------------------------------------------------------
// Row quantisation helpers (sub-group wide; a row of 128 values lives in 8 registers per lane, element = lane + 16 t)
// ---------------------------------------------------------------------------------------------------------------
struct QuantRow {
    float deq[RPL];
    uint8_t code[RPL];
    sycl::half scale;
};

// symmetric min-max quantisation with an fp16 scale
inline QuantRow quant_row(sycl::sub_group sg, const float (&x)[RPL], int bits) {
    const int qmax = qmax_of(bits);
    float am = 0.f;
#pragma unroll
    for (int t = 0; t < RPL; ++t) am = sycl::fmax(am, sycl::fabs(x[t]));
    am = sycl::reduce_over_group(sg, am, sycl::maximum<float>());
    QuantRow r;
    r.scale = static_cast<sycl::half>(am / static_cast<float>(qmax));
    const float sf = static_cast<float>(r.scale);
    const float safe = sf > 0.f ? sf : 1.f;
    // rint(x / safe) without a division per element: y = x * (1 / safe) differs from the device quotient x / safe by at
    // most |y| 4 * 2^-23 (1.5 ulp here, <= 2.5 ulp for the fp32 division, which is not correctly rounded on this GPU),
    // so their rint can only differ when a rounding boundary (a half-integer) lies within that distance of y.  Rows with
    // such an element (rare) are recomputed with the division, so the codes are those of x / safe.
    const float inv = 1.f / safe;
    float y[RPL];
    bool near = false;
#pragma unroll
    for (int t = 0; t < RPL; ++t) {
        y[t] = x[t] * inv;
        near |= sycl::fabs(y[t] - (sycl::floor(y[t]) + 0.5f)) <= sycl::fabs(y[t]) * 0x1p-20f;
    }
    if (sycl::any_of_group(sg, near)) {
#pragma unroll
        for (int t = 0; t < RPL; ++t) y[t] = x[t] / safe;
    }
#pragma unroll
    for (int t = 0; t < RPL; ++t) {
        float q = sycl::rint(y[t]);
        q = sycl::fmin(sycl::fmax(q, static_cast<float>(-qmax)), static_cast<float>(qmax));
        if (!(sf > 0.f)) q = 0.f;
        r.deq[t] = q * sf;
        r.code[t] = static_cast<uint8_t>(static_cast<int>(q) + qmax);
    }
    return r;
}

// factors of component j of head matrix `sh`: A = y_j sqrt(sigma) (K side), B = sigma x_j / sigma * sqrt(sigma) (V side)
inline void load_factors(const float* us, const float* vr, const float* sig, size_t sh, int r, int j, int lane,
                         float (&A)[RPL], float (&B)[RPL]) {
    const float s = sig[sh * static_cast<size_t>(r) + static_cast<size_t>(j)];
    const float sq = sycl::sqrt(sycl::fmax(s, 0.f));
    const size_t base = (sh * static_cast<size_t>(r) + static_cast<size_t>(j)) * N;
#pragma unroll
    for (int t = 0; t < RPL; ++t) {
        A[t] = vr[base + static_cast<size_t>(lane + SG * t)] * sq;
        B[t] = s > 0.f ? us[base + static_cast<size_t>(lane + SG * t)] / s * sq : 0.f;
    }
}

// A component whose singular value is below REL_SV_FLOOR * sigma_max of its head is numerically zero: with the V-free
// factor y_j = S~^T a_j / sigma_j^2 an fp32 rounding error of ~1e-7 * sigma_max in the numerator becomes ~1e-7 * sigma_max /
// sigma_j after the division, which overflows the fp16 level (or poisons the allocator) for the noise-level tail of
// (near) rank-deficient heads.  Such components are dropped (factor 0 -> distortion 0 -> omitted by the allocator).
constexpr float REL_SV_FLOOR = 1e-5f;

inline float sg_sum(sycl::sub_group sg, float v) { return sycl::reduce_over_group(sg, v, sycl::plus<float>()); }

// Lane-wise select through bit masks (m all ones where hi is wanted).  A ternary on array elements is turned into a load
// from a selected address, which moves the arrays out of registers into scratch.
inline float blend(float lo, float hi, uint32_t m) {
    return sycl::bit_cast<float>((sycl::bit_cast<uint32_t>(lo) & ~m) | (sycl::bit_cast<uint32_t>(hi) & m));
}

// Eight sub-group sums at once (transposed butterfly): every xor stage halves both the number of registers and the lanes
// holding a partial of each value, 4 + 2 + 1 + 1 shuffle-adds in total.  The pairing (lane l with l ^ 8, ^ 4, ^ 2, ^ 1) is
// that of reduce_over_group, so every sum is bit for bit the same as sg_sum.  Sum v ends up in lane sg_sum8_lane(v).
constexpr int sg_sum8_lane(int v) { return 8 * (v & 1) + 4 * ((v >> 1) & 1) + 2 * ((v >> 2) & 1); }
inline float sg_sum8(sycl::sub_group sg, int lane, const float (&a)[8]) {
    const uint32_t m3 = (lane & 8) ? ~0u : 0u, m2 = (lane & 4) ? ~0u : 0u, m1 = (lane & 2) ? ~0u : 0u;
    float b[4], c[2];
#pragma unroll
    for (int p = 0; p < 4; ++p)
        b[p] = blend(a[2 * p], a[2 * p + 1], m3) + sycl::permute_group_by_xor(sg, blend(a[2 * p + 1], a[2 * p], m3), 8);
#pragma unroll
    for (int q = 0; q < 2; ++q)
        c[q] = blend(b[2 * q], b[2 * q + 1], m2) + sycl::permute_group_by_xor(sg, blend(b[2 * q + 1], b[2 * q], m2), 4);
    const float d = blend(c[0], c[1], m1) + sycl::permute_group_by_xor(sg, blend(c[1], c[0], m1), 2);
    return d + sycl::permute_group_by_xor(sg, d, 1);
}

// One 128-float SLM column <-> a row in registers (x[e] = col[lane + SG * e]) as a single sub-group block message
// (cl_intel_subgroup_local_block_io) instead of RPL per-lane d32 messages and their address arithmetic.  `col` is a
// local-space pointer, 16-byte aligned (every column of the Jacobi tile is: N * 4 = 512 bytes).  Used only in the QR
// preconditioning: in the sweep loop the block messages were slower than the d32 ones (docs/algorithm_gdn.md 6.16).
#ifdef __SYCL_DEVICE_ONLY__
typedef uint32_t slm_row_t __attribute__((ext_vector_type(RPL)));
#endif
template <typename P>
inline void slm_load_row(P col, int lane, float (&x)[RPL]) {
#ifdef __SYCL_DEVICE_ONLY__
    (void)lane;
    const slm_row_t v =
        __spirv_SubgroupBlockReadINTEL<slm_row_t>(reinterpret_cast<const __attribute__((opencl_local)) uint32_t*>(col));
#pragma unroll
    for (int e = 0; e < RPL; ++e) x[e] = sycl::bit_cast<float>(v[e]);
#else
    for (int e = 0; e < RPL; ++e) x[e] = col[lane + SG * e];
#endif
}
template <typename P>
inline void slm_store_row(P col, int lane, const float (&x)[RPL]) {
#ifdef __SYCL_DEVICE_ONLY__
    (void)lane;
    slm_row_t v;
#pragma unroll
    for (int e = 0; e < RPL; ++e) v[e] = sycl::bit_cast<uint32_t>(x[e]);
    __spirv_SubgroupBlockWriteINTEL(reinterpret_cast<__attribute__((opencl_local)) uint32_t*>(col), v);
#else
    for (int e = 0; e < RPL; ++e) col[lane + SG * e] = x[e];
#endif
}

// ---------------------------------------------------------------------------------------------------------------
// E1: weighted state + per-head sum of squares
// ---------------------------------------------------------------------------------------------------------------
sycl::event launch_prep(sycl::queue& q, const float* src, const float* wk, const float* wv, const int32_t* layer_idx,
                        const EncodeArgs& a, const Workspace& w) {
    const int H = a.H, B = a.B, kind = a.weights_kind;
    float* wt = w.wt;
    float* ss = w.ss;
    return q.submit([&](sycl::handler& h) {
        h.parallel_for(sycl::nd_range<1>(static_cast<size_t>(a.n_states) * static_cast<size_t>(H) * 256, 256),
                       [=](sycl::nd_item<1> it) {
            const size_t sh = it.get_group(0);
            const int s = static_cast<int>(sh / static_cast<size_t>(H));
            const int head = static_cast<int>(sh % static_cast<size_t>(H));
            const int layer = layer_idx[s / B];
            const float* kk = kind != 0 ? wk + (static_cast<size_t>(layer) * static_cast<size_t>(H) + static_cast<size_t>(head)) * N : nullptr;
            const float* vv = kind != 0 ? wv + (static_cast<size_t>(layer) * static_cast<size_t>(H) + static_cast<size_t>(head)) * N : nullptr;
            const float* in = src + sh * N * N;
            float* out = wt + sh * N * N;
            float acc = 0.f;
            for (int e = static_cast<int>(it.get_local_id(0)); e < N * N; e += 256) {
                const int v = e / N, k = e % N;      // vLLM layout [V,K]: k fastest -> coalesced
                float x = in[e];
                if (kind != 0) x = x * kk[k] * vv[v];
                out[e] = x;
                acc += x * x;
            }
            acc = sycl::reduce_over_group(it.get_group(), acc, sycl::plus<float>());
            if (it.get_local_id(0) == 0) ss[sh] = acc;
        });
    });
}

sycl::event launch_g(sycl::queue& q, const EncodeArgs& a, const Workspace& w, sycl::event dep) {
    const int H = a.H;
    float* g = w.gbuf;
    const float* ss = w.ss;
    return q.submit([&](sycl::handler& h) {
        h.depends_on(dep);
        h.parallel_for(sycl::range<1>(static_cast<size_t>(a.n_states)), [=](sycl::id<1> id) {
            const size_t s = id[0];
            float tot = 0.f;
            for (int head = 0; head < H; ++head) tot += ss[s * static_cast<size_t>(H) + static_cast<size_t>(head)];
            const float v = sycl::sqrt(tot / static_cast<float>(H * N * N));
            g[s] = v > 0.f ? v : 1.f;
        });
    });
}

// ---------------------------------------------------------------------------------------------------------------
// E2: one-sided Jacobi (Hestenes) SVD of R^T (S~ = Q R, QR preconditioning), one work-group per head matrix.
// ---------------------------------------------------------------------------------------------------------------
// Block ordering ("ring", recursive halving): the 128 columns form 64 blocks of two.  A sweep has six phases of
// m = 32, 16, 8, 4, 2, 1 steps (63 in total, every block pair exactly once).  In phase ph the blocks are split into
// groups of 2m consecutive blocks; a group's first m blocks are *stationary* (one per sub-group, kept in registers for
// the whole phase) and its last m blocks rotate: in step t sub-group j pairs its stationary block with block
// m + (j + t) % m of the group.  The next phase splits every group into its two halves.  Only the rotating block is
// read from / written to SLM in a step (the stationary one at the phase boundaries), which halves the SLM traffic and
// the store-to-barrier latency that bounds the sweep (docs/algorithm_gdn.md 6.8).

// WG_JAC = 512 work-items (32 sub-groups, four columns each, two blocks) and an SLM footprint of exactly 64 KB (A only) so that
// two work-groups are resident per Xe core and one's barrier stalls overlap the other's work.  Everything else the
// kernel needs between phases (column norms, ranks, sweep flags, component order) goes through a global scratch row,
// because even a few bytes of extra SLM (or the SLM scratch of a work-group collective) would drop it to one WG per core.
constexpr int WG_JAC = 32 * SG;
constexpr int SCR_PER_HEAD = 512;   // int32 words per head matrix: [0,128) norms, [256,288) flags, [384,512) order (rank -> K index for the QR, then component -> column); 128..255 and 288..383 are free

sycl::event launch_jacobi(sycl::queue& q, const EncodeArgs& a, const Workspace& w, sycl::event dep) {
    const int H = a.H, r = a.r, max_sweeps = a.max_sweeps;
    const float eps_abs = a.eps_abs;
    const float* wt = w.wt;
    const float* gbuf = w.gbuf;
    const float* ssq = w.ss;
    float* us = w.us;
    float* vr = w.vr;
    float* sig = w.sig;
    int32_t* scr = w.scr;
    return q.submit([&](sycl::handler& h) {
        h.depends_on(dep);
        sycl::local_accessor<float, 1> A(sycl::range<1>(N * N), h);
        h.parallel_for(sycl::nd_range<1>(static_cast<size_t>(a.n_states) * static_cast<size_t>(H) * WG_JAC, WG_JAC),
                       [=](sycl::nd_item<1> it) [[sycl::reqd_sub_group_size(SG)]] {
            const size_t shd = it.get_group(0);
            const size_t s = shd / static_cast<size_t>(H);
            const int lid = static_cast<int>(it.get_local_id(0));
            auto sg = it.get_sub_group();
            auto grp = it.get_group();
            const int g = lid / SG, lane = lid % SG;
            const float invg = 1.f / gbuf[s];
            const float* src = wt + shd * N * N;
            int32_t* sc = scr + shd * SCR_PER_HEAD;
            float* sc_f = reinterpret_cast<float*>(sc);
            const float tol_abs = eps_abs * ssq[shd] * invg * invg;
            auto As = A.template get_multi_ptr<sycl::access::decorated::yes>().get_decorated();   // the tile, local space

            // rank the columns by norm (global scratch; rank -> K index in the order slots): the QR below eliminates them in
            // decreasing norm order.  SLM column k holds K index k throughout.
            if (lid < N) {
                float s2 = 0.f;
                for (int row = 0; row < N; ++row) { const float x = src[row * N + lid]; s2 += x * x; }
                sc_f[lid] = s2;
            }
            sycl::group_barrier(grp);
            if (lid < N) {
                int rank = 0;
                const float me = sc_f[lid];
                for (int k = 0; k < N; ++k) { const float o = sc_f[k]; rank += static_cast<int>((o > me) || (o == me && k < lid)); }
                sc[3 * N + rank] = lid;
            }
            sycl::group_barrier(grp);
            for (int e = lid; e < N * N; e += WG_JAC) A[(e % N) * N + e / N] = src[e] * invg;   // column of S~ = K index
            sycl::group_barrier(grp);

            // QR preconditioning (Drmac-Veselic): S~ P = Q R with unpivoted Householder QR of the norm-sorted columns, Q is
            // never formed.  The Jacobi sweeps then run on R^T, whose columns (the rows of R) are already graded, which
            // roughly halves the sweep count (docs/algorithm_gdn.md 6.12).  The singular values of R^T are those of S~ and
            // its orthogonalised columns are the K-side vectors sigma_j v_j (entries in K order, as SLM column k is K index k).
            // Column of rank c is owned by sub-group c % 32 and kept in registers; the reflector of step k (H = I - w w^T) is
            // published in that column's SLM slot.  Split barrier with look-ahead: the owner of the next column updates it
            // first, publishes the next reflector and arrives, then updates its other columns; the others arrive at once and
            // do their updates while the owner works.  The reflector is computed with selects only (per-element if()s become
            // divergent branches that cost more than the rest of the step).
            {
                // Only the first QR_STEPS reflectors are applied (N - 1 would give a full triangular R).  Any orthogonal left
                // transform keeps the singular values and the K-side vectors, and the sweep count stays within ~0.1 of the full
                // QR while every step saved is ~6 us (one step of the serial owner chain).
                constexpr int QR_STEPS = 80;
                float xq[4][RPL];
                int pc[4];                              // SLM column (K index) of the column of rank g + 32 qq
#pragma unroll
                for (int qq = 0; qq < 4; ++qq) pc[qq] = sc[3 * N + g + 32 * qq];
#pragma unroll
                for (int qq = 0; qq < 4; ++qq) slm_load_row(As + pc[qq] * N, lane, xq[qq]);
                auto make_reflector = [&](int k, int qq) {     // owner of the rank-k column, qq == k / 32
                    float p[RPL], am[RPL];
#pragma unroll
                    for (int e = 0; e < RPL; ++e) {
                        const int row = lane + SG * e;
                        const float v = xq[qq][e];
                        p[e] = row >= k ? v * v : 0.f;
                        am[e] = row == k ? v : 0.f;
                    }
                    float s2 = 0.f, alpha = 0.f;
#pragma unroll
                    for (int e = 0; e < RPL; ++e) { s2 += p[e]; alpha += am[e]; }
                    s2 = sg_sum(sg, s2);
                    alpha = sg_sum(sg, alpha);
                    const float nx = sycl::sqrt(s2);
                    const float beta = alpha >= 0.f ? -nx : nx;
                    const float vtv = 2.f * (s2 + sycl::fabs(alpha) * nx);
                    const float sw = vtv > 0.f ? sycl::rsqrt(0.5f * vtv) : 0.f;      // w = v sqrt(2 / v^T v)
                    float wr[RPL];
#pragma unroll
                    for (int e = 0; e < RPL; ++e) {
                        const int row = lane + SG * e;
                        const float v = xq[qq][e];
                        wr[e] = (row == k ? alpha - beta : (row > k ? v : 0.f)) * sw;
                        xq[qq][e] = row == k ? beta : (row > k ? 0.f : v);
                    }
                    slm_store_row(As + pc[qq] * N, lane, wr);
                };
                if (g == 0) make_reflector(0, 0);
                sycl::group_barrier(grp);
                int pk = sc[3 * N];
                for (int k = 0; k < QR_STEPS; ++k) {
                    float w[RPL];
                    slm_load_row(As + pk * N, lane, w);
                    pk = sc[3 * N + k + 1];
                    auto apply = [&](int qq) {
                        float d = 0.f;
#pragma unroll
                        for (int e = 0; e < RPL; ++e) d += w[e] * xq[qq][e];
                        d = sg_sum(sg, d);
#pragma unroll
                        for (int e = 0; e < RPL; ++e) xq[qq][e] -= d * w[e];
                    };
                    const bool own = k + 1 < QR_STEPS && g == (k + 1) % 32;
                    const int qn = (k + 1) / 32;
                    if (own) {
#pragma unroll
                        for (int qq = 0; qq < 4; ++qq)
                            if (qq == qn) { apply(qq); make_reflector(k + 1, qq); }
                    }
#ifdef __SYCL_DEVICE_ONLY__
                    __spirv_ControlBarrierArriveINTEL(2, 2, 0x104);
#endif
#pragma unroll
                    for (int qq = 0; qq < 4; ++qq) {
                        if (g + 32 * qq <= k || (own && qq == qn)) continue;
                        apply(qq);
                    }
#ifdef __SYCL_DEVICE_ONLY__
                    __spirv_ControlBarrierWaitINTEL(2, 2, 0x102);
#else
                    sycl::group_barrier(grp);
#endif
                }
                // R^T into the column layout: column i = row i of R (entries in K order)
#pragma unroll
                for (int qq = 0; qq < 4; ++qq)
#pragma unroll
                    for (int e = 0; e < RPL; ++e) A[(lane + SG * e) * N + pc[qq]] = xq[qq][e];
                sycl::group_barrier(grp);
            }

            // A step: a sub-group holds its stationary block (2 columns, registers) and the rotating block (2 columns, loaded
            // from SLM), forms the 4x4 Gram matrix with 10 sub-group reductions and orthogonalises the column pairs in
            // registers, updating the Gram entries analytically after each rotation (no further reductions).  The two
            // intra-block pairs are only visited in the first step of a sweep, so every column pair is visited once.
            constexpr int PI[6] = {0, 2, 0, 1, 0, 1};
            constexpr int PJ[6] = {1, 3, 2, 3, 3, 2};
            int myrot = 0;
            for (int sw = 0; sw < max_sweeps; ++sw) {
                for (int ph = 0; ph < 6; ++ph) {
                    const int m = 32 >> ph, n = 2 * m;
                    const int gid = g / m, jm = g % m;
                    const int sb = gid * n + jm;                 // stationary block of this sub-group in this phase
                    float xs[2][RPL];
                    bool sdirty = false;
                    float gs00 = 0.f, gs11 = 0.f, gs01 = 0.f;    // stationary block's Gram entries, carried across the steps of a phase
                    for (int t = 0; t < m; ++t) {
                        const int rb = gid * n + m + (jm + t) % m;   // rotating block
                        const int col[4] = {2 * sb, 2 * sb + 1, 2 * rb, 2 * rb + 1};
                        float x[4][RPL];
                        float G[4][4];
                        if (t == 0) {
#pragma unroll
                            for (int i = 0; i < 2; ++i)
#pragma unroll
                                for (int e = 0; e < RPL; ++e) xs[i][e] = A[col[i] * N + lane + SG * e];
                        }
#pragma unroll
                        for (int i = 0; i < 2; ++i)
#pragma unroll
                            for (int e = 0; e < RPL; ++e) x[i][e] = xs[i][e];
#ifdef __SYCL_DEVICE_ONLY__
                        if (t > 0) __spirv_ControlBarrierWaitINTEL(2, 2, 0x102);   // pairs with the arrive of the previous step
#endif
#pragma unroll
                        for (int i = 2; i < 4; ++i)
#pragma unroll
                            for (int e = 0; e < RPL; ++e) x[i][e] = A[col[i] * N + lane + SG * e];
                        if (t > 0) {
                            // the stationary block only changes by this sub-group's own rotations: its three Gram entries are
                            // those left by the analytic update of the previous step, so only 7 of the 10 reductions are needed,
                            // done together in one sg_sum8
                            G[0][0] = gs00; G[1][1] = gs11; G[0][1] = G[1][0] = gs01;
                            constexpr int GI[7] = {0, 0, 1, 1, 2, 2, 3}, GJ[7] = {2, 3, 2, 3, 2, 3, 3};
                            float acc[8];
#pragma unroll
                            for (int v = 0; v < 7; ++v) {
                                acc[v] = 0.f;
#pragma unroll
                                for (int e = 0; e < RPL; ++e) acc[v] += x[GI[v]][e] * x[GJ[v]][e];
                            }
                            acc[7] = 0.f;
                            const float red = sg_sum8(sg, lane, acc);
#pragma unroll
                            for (int v = 0; v < 7; ++v)
                                G[GI[v]][GJ[v]] = G[GJ[v]][GI[v]] = sycl::select_from_group(sg, red, sg_sum8_lane(v));
                        } else {
#pragma unroll
                            for (int i = 0; i < 4; ++i)
#pragma unroll
                                for (int j = i; j < 4; ++j) {
                                    float acc = 0.f;
#pragma unroll
                                    for (int e = 0; e < RPL; ++e) acc += x[i][e] * x[j][e];
                                    G[i][j] = G[j][i] = sg_sum(sg, acc);
                                }
                        }
                        bool changed[4] = {false, false, false, false};
                        // the pairs come in rounds of two with disjoint columns ((0,1)(2,3), (0,2)(1,3), (0,3)(1,2)), so the
                        // second pair's test does not depend on the first pair's rotation: test both first, which lets the
                        // compiler overlap the two test chains (same result, bit for bit)
                        const int rstart = (ph == 0 && t == 0) ? 0 : 1;
#pragma unroll
                        for (int rd = 0; rd < 3; ++rd) {
                            if (rd < rstart) continue;
                            bool need[2];
#pragma unroll
                            for (int h = 0; h < 2; ++h) {
                                const int i = PI[2 * rd + h], j = PJ[2 * rd + h];
                                need[h] = sycl::fabs(G[i][j]) > 1e-6f * sycl::sqrt(G[i][i] * G[j][j]) && sycl::fabs(G[i][j]) > tol_abs;
                            }
#pragma unroll
                            for (int h = 0; h < 2; ++h) {
                                const int i = PI[2 * rd + h], j = PJ[2 * rd + h];
                                const float al = G[i][i], be = G[j][j], ga = G[i][j];
                                if (need[h]) {
                                    // x_i' = c x_i - s x_j, x_j' = s x_i + c x_j; alpha' = alpha - t gamma, beta' = beta + t gamma
                                    const float zeta = (be - al) * sycl::native::recip(2.f * ga);
                                    const float tn = sycl::copysign(1.f, zeta) *
                                                     sycl::native::recip(sycl::fabs(zeta) + sycl::sqrt(1.f + zeta * zeta));
                                    const float c = sycl::native::rsqrt(1.f + tn * tn), sn = c * tn;
#pragma unroll
                                    for (int e = 0; e < RPL; ++e) {
                                        const float xi = x[i][e], xj = x[j][e];
                                        x[i][e] = c * xi - sn * xj;
                                        x[j][e] = sn * xi + c * xj;
                                    }
#pragma unroll
                                    for (int k = 0; k < 4; ++k) {
                                        if (k == i || k == j) continue;
                                        const float gik = G[i][k], gjk = G[j][k];
                                        G[i][k] = G[k][i] = c * gik - sn * gjk;
                                        G[j][k] = G[k][j] = sn * gik + c * gjk;
                                    }
                                    G[i][i] = al - tn * ga;
                                    G[j][j] = be + tn * ga;
                                    G[i][j] = G[j][i] = 0.f;
                                    changed[i] = changed[j] = true;
                                    myrot = 1;
                                }
                            }
                        }
                        gs00 = G[0][0]; gs11 = G[1][1]; gs01 = G[0][1];
#pragma unroll
                        for (int i = 0; i < 2; ++i)
#pragma unroll
                            for (int e = 0; e < RPL; ++e) xs[i][e] = x[i][e];
                        sdirty |= changed[0] || changed[1];
#pragma unroll
                        for (int i = 2; i < 4; ++i)
                            if (changed[i]) {
#pragma unroll
                                for (int e = 0; e < RPL; ++e) A[col[i] * N + lane + SG * e] = x[i][e];
                            }
                        if (t == m - 1 && sdirty) {      // hand the stationary block to the next phase
#pragma unroll
                            for (int i = 0; i < 2; ++i)
#pragma unroll
                                for (int e = 0; e < RPL; ++e) A[col[i] * N + lane + SG * e] = xs[i][e];
                        }
#ifdef __SYCL_DEVICE_ONLY__
                        if (t < m - 1) __spirv_ControlBarrierArriveINTEL(2, 2, 0x104);
                        else sycl::group_barrier(grp);   // phase end: full barrier (the stationary blocks change owner)
#else
                        sycl::group_barrier(grp);
#endif
                    }
                }
                // every sub-group that rotated in this sweep leaves a flag in the scratch row
                if (lane == 0) sc[2 * N + g] = myrot;
                myrot = 0;
                sycl::group_barrier(grp);
                int rotated = 0;
                for (int i = 0; i < 32; ++i) rotated |= sc[2 * N + i];
                if (rotated == 0) break;
            }
            // sigma = column norms; stable descending rank (ties by index); keep sigma and the column of the top r components
            if (lid < N) {
                float s2 = 0.f;
                for (int row = 0; row < N; ++row) { const float x = A[lid * N + row]; s2 += x * x; }
                sc_f[lid] = sycl::sqrt(s2);
            }
            sycl::group_barrier(grp);
            if (lid < N) {
                int rank = 0;
                const float me = sc_f[lid];
                for (int k = 0; k < N; ++k) { const float o = sc_f[k]; rank += static_cast<int>((o > me) || (o == me && k < lid)); }
                if (rank < r) {
                    sig[shd * static_cast<size_t>(r) + static_cast<size_t>(rank)] = me;
                    sc[3 * N + rank] = lid;
                }
            }
            sycl::group_barrier(grp);
            // Column j of the Jacobi result is b_j = sigma_j v_j (K side, K order).  Factors: v_j = b_j / sigma_j and the row
            // side a_j = S~ v_j = S~ b_j / sigma_j (= sigma_j u_j).  Thread (rq = lid % 64, jb = lid / 64) owns the components
            // j = jb + 8 i (i < 16) of the two rows rq and rq + 64.  Every b_j element read from SLM is shared by both rows (a
            // lane-uniform address, so one 16-byte broadcast read serves four K indices); four K indices of S~ are read at a time.
            {
                constexpr int KT = 2;                   // rows per thread
                constexpr int KW = N / KT;
                constexpr int JB = WG_JAC / KW;         // component groups (8)
                constexpr int JPT = N / JB;             // components per thread (16)
                constexpr int RV = 4;                   // K indices per SLM read
                const int rq = lid % KW, jb = lid / KW;
                auto Amp = A.template get_multi_ptr<sycl::access::decorated::no>();
                float acc[KT][JPT];
                int colj[JPT];                          // b_j column offset in RV-float vectors
#pragma unroll
                for (int i = 0; i < JPT; ++i) {
#pragma unroll
                    for (int c = 0; c < KT; ++c) acc[c][i] = 0.f;
                    const int j = jb + JB * i;
                    colj[i] = (j < r ? sc[3 * N + j] : 0) * (N / RV);
                }
                const int nmax = (r + JB - 1) / JB;     // components j >= r are never stored: skip the chunks that hold only those
                for (int k = 0; k < N; k += RV) {
                    float x[KT][RV];
#pragma unroll
                    for (int c = 0; c < KT; ++c)
#pragma unroll
                        for (int u = 0; u < RV; ++u) x[c][u] = src[(rq + KW * c) * N + k + u] * invg;
#pragma unroll
                    for (int ch = 0; ch < JPT / 4; ++ch) {
                        if (ch * 4 >= nmax) continue;
#pragma unroll
                        for (int ii = 0; ii < 4; ++ii) {
                            const int i = ch * 4 + ii;
                            sycl::vec<float, RV> b;
                            b.load(colj[i] + k / RV, Amp);
#pragma unroll
                            for (int c = 0; c < KT; ++c)
#pragma unroll
                                for (int u = 0; u < RV; ++u) acc[c][i] += x[c][u] * b[u];
                        }
                    }
                }
#pragma unroll
                for (int i = 0; i < JPT; ++i) {
                    const int j = jb + JB * i;
                    if (j < r) {
                        const float sj = sig[shd * static_cast<size_t>(r) + static_cast<size_t>(j)];
                        const float s0 = sig[shd * static_cast<size_t>(r)];      // rank 0 = largest singular value of this head
                        const float inv = sj > 0.f ? 1.f / sj : 0.f;
                        const bool keep = sj > REL_SV_FLOOR * s0;
                        float* ou = us + (shd * static_cast<size_t>(r) + static_cast<size_t>(j)) * N;
                        float* ov = vr + (shd * static_cast<size_t>(r) + static_cast<size_t>(j)) * N;
#pragma unroll
                        for (int c = 0; c < KT; ++c) {
                            const int n = rq + KW * c;
                            ou[n] = acc[c][i] * inv;
                            ov[n] = keep ? A[colj[i] * RV + n] * inv : 0.f;
                        }
                    }
                }
            }
        });
    });
}

// ---------------------------------------------------------------------------------------------------------------
// E3: distortion of every (component, level)
// ---------------------------------------------------------------------------------------------------------------
sycl::event launch_distortion(sycl::queue& q, const EncodeArgs& a, const Workspace& w, sycl::event dep) {
    const int H = a.H, r = a.r;
    const float* us = w.us;
    const float* vr = w.vr;
    const float* sig = w.sig;
    float* dist = w.dist;
    return q.submit([&](sycl::handler& h) {
        h.depends_on(dep);
        h.parallel_for(sycl::nd_range<1>(static_cast<size_t>(a.n_states) * static_cast<size_t>(H) * WG_DIST, WG_DIST),
                       [=](sycl::nd_item<1> it) [[sycl::reqd_sub_group_size(SG)]] {
            const size_t shd = it.get_group(0);
            const size_t s = shd / static_cast<size_t>(H);
            const int head = static_cast<int>(shd % static_cast<size_t>(H));
            auto sg = it.get_sub_group();
            const int lane = static_cast<int>(sg.get_local_id()[0]);
            const int sgid = static_cast<int>(it.get_local_id(0)) / SG;
            for (int j = sgid; j < r; j += WG_DIST / SG) {
                float A[RPL], B[RPL];
                load_factors(us, vr, sig, shd, r, j, lane, A, B);
                float aa = 0.f, bb = 0.f;
#pragma unroll
                for (int t = 0; t < RPL; ++t) { aa += A[t] * A[t]; bb += B[t] * B[t]; }
                aa = sg_sum(sg, aa);
                bb = sg_sum(sg, bb);
                float d[NUM_LEVELS];
                d[0] = aa * bb;
#pragma unroll
                for (int li = 1; li < NUM_LEVELS; ++li) {
                    float Ah[RPL], Bh[RPL];
                    if (LEVEL_BITS[li] == 16) {
#pragma unroll
                        for (int t = 0; t < RPL; ++t) {
                            Ah[t] = static_cast<float>(static_cast<sycl::half>(A[t]));
                            Bh[t] = static_cast<float>(static_cast<sycl::half>(B[t]));
                        }
                    } else {
                        const QuantRow qa = quant_row(sg, A, LEVEL_BITS[li]);
                        const QuantRow qb = quant_row(sg, B, LEVEL_BITS[li]);
#pragma unroll
                        for (int t = 0; t < RPL; ++t) { Ah[t] = qa.deq[t]; Bh[t] = qb.deq[t]; }
                    }
                    float ab = 0.f, bbh = 0.f, ah2 = 0.f, bh2 = 0.f;
#pragma unroll
                    for (int t = 0; t < RPL; ++t) {
                        ab += A[t] * Ah[t];
                        bbh += B[t] * Bh[t];
                        ah2 += Ah[t] * Ah[t];
                        bh2 += Bh[t] * Bh[t];
                    }
                    ab = sg_sum(sg, ab);
                    bbh = sg_sum(sg, bbh);
                    ah2 = sg_sum(sg, ah2);
                    bh2 = sg_sum(sg, bh2);
                    d[li] = aa * bb - 2.f * ab * bbh + ah2 * bh2;
                }
                if (lane < NUM_LEVELS) {
                    float v = d[0];
                    for (int li = 1; li < NUM_LEVELS; ++li) if (li == lane) v = d[li];
                    dist[((s * static_cast<size_t>(H) * static_cast<size_t>(r)) + static_cast<size_t>(head) * static_cast<size_t>(r) + static_cast<size_t>(j)) * NUM_LEVELS + static_cast<size_t>(lane)] = v;
                }
            }
        });
    });
}

// ---------------------------------------------------------------------------------------------------------------
// E4: allocator (same algorithm as torch vectorized_allocate: per-unit lower hull + bisection of one slope threshold)
// ---------------------------------------------------------------------------------------------------------------
struct LevelBytes { double rb[NUM_LEVELS]; };

inline size_t section_bytes(int level, int count) {
    if (count == 0 || level == 0) return 0;
    if (LEVEL_BITS[level] == 16) return static_cast<size_t>(count) * 2 * 2 * N;
    return static_cast<size_t>(count) * (4 + 2 * static_cast<size_t>(row_bytes(LEVEL_BITS[level])));
}

sycl::event launch_alloc(sycl::queue& q, const EncodeArgs& a, const Workspace& w, sycl::event dep) {
    const int H = a.H, r = a.r;
    const int U = H * r;
    if (U > MAX_UNITS) throw std::invalid_argument("spectral: H * r exceeds the allocator's MAX_UNITS");
    const double budget = a.budget;
    LevelBytes lbts{};
    for (int li = 0; li < NUM_LEVELS; ++li) {
        const int b = LEVEL_BITS[li];
        lbts.rb[li] = b == 0 ? 0.0 : (b == 16 ? 2.0 * (N + N) : (static_cast<double>(N + N) * b / 8.0 + 4.0));
    }
    const int lb = U * 3 / 8;
    const float* dist = w.dist;
    uint8_t* pick = w.pick;
    uint16_t* rank = w.rank;
    uint32_t* lens = w.lens;
    int32_t* counts = w.counts;
    return q.submit([&](sycl::handler& h) {
        h.depends_on(dep);
        sycl::local_accessor<int, 1> cnt(sycl::range<1>(NUM_LEVELS), h);
        sycl::local_accessor<uint8_t, 1> pk(sycl::range<1>(MAX_UNITS), h);
        sycl::local_accessor<int, 1> red(sycl::range<1>(2 * WG_STATE / SG), h);
        h.parallel_for(sycl::nd_range<1>(static_cast<size_t>(a.n_states) * WG_STATE, WG_STATE),
                       [=](sycl::nd_item<1> it) [[sycl::reqd_sub_group_size(SG)]] {
            const size_t s = it.get_group(0);
            const int tid = static_cast<int>(it.get_local_id(0));
            auto grp = it.get_group();
            auto sg = it.get_sub_group();
            const int lane = static_cast<int>(sg.get_local_id()[0]);
            const int sgid = tid / SG;
            double Dv[UPT][NUM_LEVELS];
            double Rc[UPT][NUM_LEVELS];
            double slope[UPT][NUM_LEVELS - 1];
            uint8_t chain[UPT][NUM_LEVELS];
            double my_max = 0.0;
            for (int i = 0; i < UPT; ++i) {
                const int u = tid + WG_STATE * i;
                for (int l = 0; l < NUM_LEVELS; ++l) { Dv[i][l] = 0.0; Rc[i][l] = 0.0; }
                for (int l = 0; l < NUM_LEVELS - 1; ++l) slope[i][l] = 0.0;
                for (int l = 0; l < NUM_LEVELS; ++l) chain[i][l] = 0;
                if (u >= U) continue;
                const float* d = dist + (s * static_cast<size_t>(U) + static_cast<size_t>(u)) * NUM_LEVELS;
                for (int l = 0; l < NUM_LEVELS; ++l) Dv[i][l] = d[l] > 0.f ? static_cast<double>(d[l]) : 0.0;
                int cur = 0;
                chain[i][0] = 0;
                for (int step = 0; step < NUM_LEVELS - 1; ++step) {
                    double best = -1.0;
                    int nxt = cur;
                    for (int l = cur + 1; l < NUM_LEVELS; ++l) {
                        const double den = sycl::fmax(lbts.rb[l] - lbts.rb[cur], 1e-12);
                        const double sl = (Dv[i][cur] - Dv[i][l]) / den;
                        if (sl > best) { best = sl; nxt = l; }
                    }
                    const bool ok = best > 0.0;
                    slope[i][step] = ok ? best : 0.0;
                    if (ok) cur = nxt;
                    chain[i][step + 1] = static_cast<uint8_t>(cur);
                    if (slope[i][step] > my_max) my_max = slope[i][step];
                }
                for (int l = 0; l < NUM_LEVELS; ++l) Rc[i][l] = lbts.rb[chain[i][l]];
            }
            double lo = 0.0;
            double hi = sycl::reduce_over_group(grp, my_max, sycl::maximum<double>()) * 1.0001 + 1e-30;
            // The bisection loop avoids fp64 work and the two barriers of a work-group reduce_over_group (the 60 steps
            // were ~2.5 us each, alloc ran on 8 work-groups only).  Slopes and midpoints are >= 0, so their bit patterns
            // compare as unsigned integers exactly like the doubles; the byte counts are integers (32 b + 4 or 512 per
            // row pair, total < 2^31), so int sums are exact: the decisions are those of the double version.  The
            // sub-group partials go through SLM (double-buffered, so the next step's writes cannot race this step's
            // reads) with one barrier, and every sub-group sums them itself.
            uint64_t skey[UPT][NUM_LEVELS - 1];
            int rci[UPT][NUM_LEVELS];
            for (int i = 0; i < UPT; ++i) {
                for (int l = 0; l < NUM_LEVELS - 1; ++l) skey[i][l] = sycl::bit_cast<uint64_t>(slope[i][l]);
                for (int l = 0; l < NUM_LEVELS; ++l) rci[i][l] = static_cast<int>(Rc[i][l]);
            }
            for (int iter = 0; iter < 60; ++iter) {
                const double mid = 0.5 * (lo + hi);
                const uint64_t mk = sycl::bit_cast<uint64_t>(mid);
                int part = 0;
                for (int i = 0; i < UPT; ++i) {
                    if (tid + WG_STATE * i >= U) continue;
                    int steps = 0;
                    for (int l = 0; l < NUM_LEVELS - 1; ++l) steps += static_cast<int>(skey[i][l] >= mk);
                    part += rci[i][steps];
                }
                int* rb = &red[(iter & 1) * (WG_STATE / SG)];
                part = sycl::reduce_over_group(sg, part, sycl::plus<int>());
                if (lane == 0) rb[sgid] = part;
                sycl::group_barrier(grp);
                int v = 0;
                for (int g2 = lane; g2 < WG_STATE / SG; g2 += SG) v += rb[g2];
                const int total = sycl::reduce_over_group(sg, v, sycl::plus<int>());
                if (static_cast<double>(total) > budget) lo = mid; else hi = mid;
            }
            if (tid < NUM_LEVELS) cnt[tid] = 0;
            sycl::group_barrier(grp);
            for (int i = 0; i < UPT; ++i) {
                const int u = tid + WG_STATE * i;
                if (u >= U) continue;
                int steps = 0;
                for (int l = 0; l < NUM_LEVELS - 1; ++l) steps += static_cast<int>(slope[i][l] >= hi);
                const int lvl = chain[i][steps];
                pick[s * static_cast<size_t>(U) + static_cast<size_t>(u)] = static_cast<uint8_t>(lvl);
                pk[u] = static_cast<uint8_t>(lvl);
                sycl::atomic_ref<int, sycl::memory_order::relaxed, sycl::memory_scope::work_group,
                                 sycl::access::address_space::local_space>(cnt[lvl]).fetch_add(1);
            }
            sycl::group_barrier(grp);
            // rank of every unit inside its level (units in index order), via per-level exclusive scans; the pack
            // kernel places each unit's rows with it
            {
                int lc[NUM_LEVELS] = {0, 0, 0, 0, 0, 0};
                for (int i = 0; i < UPT; ++i) {
                    const int u = tid * UPT + i;
                    if (u < U) lc[pk[u]] += 1;
                }
                int base[NUM_LEVELS];
                for (int l = 0; l < NUM_LEVELS; ++l) base[l] = sycl::exclusive_scan_over_group(grp, lc[l], sycl::plus<int>());
                for (int i = 0; i < UPT; ++i) {
                    const int u = tid * UPT + i;
                    if (u < U) {
                        const uint8_t p = pk[u];
                        rank[s * static_cast<size_t>(U) + static_cast<size_t>(u)] = static_cast<uint16_t>(base[p]);
                        base[p] += 1;
                    }
                }
            }
            if (tid == 0) {
                size_t len = 4 + static_cast<size_t>(lb);
                for (int l = 0; l < NUM_LEVELS; ++l) {
                    counts[s * NUM_LEVELS + static_cast<size_t>(l)] = cnt[l];
                    len += section_bytes(l, cnt[l]);
                }
                lens[s] = static_cast<uint32_t>(len);
            }
        });
    });
}

sycl::event launch_offsets(sycl::queue& q, const EncodeArgs& a, const Workspace& w, uint8_t* dst, int64_t* total_len,
                           sycl::event dep) {
    const int n = a.n_states;
    const uint64_t hdr = static_cast<uint64_t>(a.header_bytes);
    const uint32_t* lens = w.lens;
    uint64_t* offs = w.offs;
    return q.submit([&](sycl::handler& h) {
        h.depends_on(dep);
        h.single_task([=]() {
            uint64_t o = hdr;
            for (int s = 0; s < n; ++s) {
                offs[s] = o;
                const uint32_t L = lens[s];
                uint8_t* p = dst + 32 + 4 * s;                    // big-endian state length table
                p[0] = static_cast<uint8_t>(L >> 24); p[1] = static_cast<uint8_t>(L >> 16);
                p[2] = static_cast<uint8_t>(L >> 8);  p[3] = static_cast<uint8_t>(L);
                o += L;
            }
            offs[n] = o;
            *total_len = static_cast<int64_t>(o);
        });
    });
}

// ---------------------------------------------------------------------------------------------------------------
// E5: pack (level map, scales, integers / fp16 rows)
// ---------------------------------------------------------------------------------------------------------------
inline void store_half(uint8_t* p, sycl::half v) {
    const uint16_t b = sycl::bit_cast<uint16_t>(v);
    p[0] = static_cast<uint8_t>(b & 0xff);
    p[1] = static_cast<uint8_t>(b >> 8);
}

// little-endian bit stream of N codes of BITS bits (code e occupies bits e*BITS .. e*BITS+BITS-1) for the two staged rows
template <int BITS>
inline void pack_rows(const uint8_t* st, uint8_t* pa, uint8_t* pb, int lane) {
    constexpr int NB = N * BITS / 8;
    for (int bj = lane; bj < NB; bj += SG) {
        unsigned ba = 0, bb = 0;
#pragma unroll
        for (int i = 0; i < 8; ++i) {
            const int bit = 8 * bj + i;
            const int e = bit / BITS, sh = bit % BITS;
            ba |= ((static_cast<unsigned>(st[e]) >> sh) & 1u) << i;
            bb |= ((static_cast<unsigned>(st[N + e]) >> sh) & 1u) << i;
        }
        pa[bj] = static_cast<uint8_t>(ba);
        pb[bj] = static_cast<uint8_t>(bb);
    }
}

sycl::event launch_pack(sycl::queue& q, const EncodeArgs& a, const Workspace& w, uint8_t* dst, sycl::event dep) {
    const int H = a.H, r = a.r;
    const int U = H * r;
    const int lb = U * 3 / 8;
    const float* us = w.us;
    const float* vr = w.vr;
    const float* sig = w.sig;
    const float* gbuf = w.gbuf;
    const uint8_t* pick = w.pick;
    const uint16_t* rank = w.rank;
    const int32_t* counts = w.counts;
    const uint64_t* offs = w.offs;
    // One work-group per (state, head): the head's r units, one sub-group per unit; the level-map bytes whose first bit
    // belongs to one of the head's units.  The rank of a unit inside its level comes from the allocator.
    return q.submit([&](sycl::handler& h) {
        h.depends_on(dep);
        sycl::local_accessor<uint8_t, 1> stage(sycl::range<1>(static_cast<size_t>(WG_PACK / SG) * 2 * N), h);
        h.parallel_for(sycl::nd_range<1>(static_cast<size_t>(a.n_states) * static_cast<size_t>(H) * WG_PACK, WG_PACK),
                       [=](sycl::nd_item<1> it) [[sycl::reqd_sub_group_size(SG)]] {
            const size_t shd0 = it.get_group(0);
            const size_t s = shd0 / static_cast<size_t>(H);
            const int head = static_cast<int>(shd0 % static_cast<size_t>(H));
            const int tid = static_cast<int>(it.get_local_id(0));
            auto sg = it.get_sub_group();
            const int lane = static_cast<int>(sg.get_local_id()[0]);
            const int sgid = tid / SG;
            uint8_t* rec = dst + offs[s];
            const uint8_t* pks = pick + s * static_cast<size_t>(U);
            // section bases inside the record
            size_t sec[NUM_LEVELS];
            int cnt[NUM_LEVELS];
            size_t o = 4 + static_cast<size_t>(lb);
            for (int l = 0; l < NUM_LEVELS; ++l) {
                cnt[l] = counts[s * NUM_LEVELS + static_cast<size_t>(l)];
                sec[l] = o;
                o += section_bytes(l, cnt[l]);
            }
            if (head == 0 && tid == 0) {
                const float g = gbuf[s];
                const uint32_t gb = sycl::bit_cast<uint32_t>(g);
                rec[0] = static_cast<uint8_t>(gb >> 24); rec[1] = static_cast<uint8_t>(gb >> 16);
                rec[2] = static_cast<uint8_t>(gb >> 8);  rec[3] = static_cast<uint8_t>(gb);
            }
            // level map: byte j holds bits 8j..8j+7 (3 bits per unit); it is written by the head of unit 8j / 3
            const int jb0 = (3 * r * head + 7) / 8;
            const int jb1 = sycl::min((3 * r * (head + 1) + 7) / 8, lb);
            for (int j = jb0 + tid; j < jb1; j += WG_PACK) {
                unsigned byte = 0;
                for (int i = 0; i < 8; ++i) {
                    const int bit = 8 * j + i;
                    byte |= ((static_cast<unsigned>(pks[bit / 3]) >> (bit % 3)) & 1u) << i;
                }
                rec[4 + j] = static_cast<uint8_t>(byte);
            }
            uint8_t* st = &stage[0] + static_cast<size_t>(sgid) * 2 * N;
            const size_t sh = s * static_cast<size_t>(H) + static_cast<size_t>(head);
            for (int j = sgid; j < r; j += WG_PACK / SG) {
                const int u = head * r + j;
                const int lvl = pks[u];
                if (lvl == 0) continue;
                const int rkk = rank[s * static_cast<size_t>(U) + static_cast<size_t>(u)];
                float A[RPL], B[RPL];
                load_factors(us, vr, sig, sh, r, j, lane, A, B);
                const int c = cnt[lvl];
                if (LEVEL_BITS[lvl] == 16) {
                    uint8_t* pa = rec + sec[lvl] + static_cast<size_t>(rkk) * N * 2;
                    uint8_t* pb = rec + sec[lvl] + static_cast<size_t>(c) * N * 2 + static_cast<size_t>(rkk) * N * 2;
#pragma unroll
                    for (int t = 0; t < RPL; ++t) {
                        store_half(pa + 2 * (lane + SG * t), static_cast<sycl::half>(A[t]));
                        store_half(pb + 2 * (lane + SG * t), static_cast<sycl::half>(B[t]));
                    }
                    continue;
                }
                const int bits = LEVEL_BITS[lvl];
                const int nb = row_bytes(bits);
                const QuantRow qa = quant_row(sg, A, bits);
                const QuantRow qb = quant_row(sg, B, bits);
                uint8_t* base_p = rec + sec[lvl];
                if (lane == 0) {
                    store_half(base_p + 2 * rkk, qa.scale);
                    store_half(base_p + 2 * static_cast<size_t>(c) + 2 * static_cast<size_t>(rkk), qb.scale);
                }
                uint8_t* pa = base_p + 4 * static_cast<size_t>(c) + static_cast<size_t>(rkk) * static_cast<size_t>(nb);
                uint8_t* pb = base_p + 4 * static_cast<size_t>(c) + static_cast<size_t>(c) * static_cast<size_t>(nb) +
                              static_cast<size_t>(rkk) * static_cast<size_t>(nb);
#pragma unroll
                for (int t = 0; t < RPL; ++t) {
                    st[lane + SG * t] = qa.code[t];
                    st[N + lane + SG * t] = qb.code[t];
                }
                sycl::group_barrier(sg);
                switch (bits) {
                    case 2: pack_rows<2>(st, pa, pb, lane); break;
                    case 3: pack_rows<3>(st, pa, pb, lane); break;
                    case 4: pack_rows<4>(st, pa, pb, lane); break;
                    default: pack_rows<8>(st, pa, pb, lane); break;
                }
                sycl::group_barrier(sg);
            }
        });
    });
}

}  // namespace

// ---------------------------------------------------------------------------------------------------------------
size_t workspace_bytes(const EncodeArgs& a) {
    const size_t sh = static_cast<size_t>(a.n_states) * static_cast<size_t>(a.H);
    const size_t U = static_cast<size_t>(a.H) * static_cast<size_t>(a.r);
    size_t n = 0;
    n = align_up(n, 64) + sh * N * N * 4;                                   // wt
    n = align_up(n, 64) + sh * SCR_PER_HEAD * 4;                            // scr
    n = align_up(n, 64) + sh * static_cast<size_t>(a.r) * N * 4;            // us
    n = align_up(n, 64) + sh * static_cast<size_t>(a.r) * N * 4;            // vr
    n = align_up(n, 64) + sh * static_cast<size_t>(a.r) * 4;                // sig
    n = align_up(n, 64) + static_cast<size_t>(a.n_states) * 4;              // gbuf
    n = align_up(n, 64) + sh * 4;                                           // ss
    n = align_up(n, 64) + static_cast<size_t>(a.n_states) * U * NUM_LEVELS * 4;  // dist
    n = align_up(n, 64) + static_cast<size_t>(a.n_states) * U;              // pick
    n = align_up(n, 64) + static_cast<size_t>(a.n_states) * U * 2;          // rank
    n = align_up(n, 64) + static_cast<size_t>(a.n_states) * 4;              // lens
    n = align_up(n, 64) + static_cast<size_t>(a.n_states) * NUM_LEVELS * 4; // counts
    n = align_up(n, 64) + (static_cast<size_t>(a.n_states) + 1) * 8;        // offs
    return align_up(n, 64);
}

void carve_workspace(void* base, const EncodeArgs& a, Workspace& w) {
    auto* p = static_cast<uint8_t*>(base);
    size_t n = 0;
    auto take = [&](size_t bytes) { n = align_up(n, 64); void* r = p + n; n += bytes; return r; };
    const size_t sh = static_cast<size_t>(a.n_states) * static_cast<size_t>(a.H);
    const size_t U = static_cast<size_t>(a.H) * static_cast<size_t>(a.r);
    w.wt = static_cast<float*>(take(sh * N * N * 4));
    w.scr = static_cast<int32_t*>(take(sh * SCR_PER_HEAD * 4));
    w.us = static_cast<float*>(take(sh * static_cast<size_t>(a.r) * N * 4));
    w.vr = static_cast<float*>(take(sh * static_cast<size_t>(a.r) * N * 4));
    w.sig = static_cast<float*>(take(sh * static_cast<size_t>(a.r) * 4));
    w.gbuf = static_cast<float*>(take(static_cast<size_t>(a.n_states) * 4));
    w.ss = static_cast<float*>(take(sh * 4));
    w.dist = static_cast<float*>(take(static_cast<size_t>(a.n_states) * U * NUM_LEVELS * 4));
    w.pick = static_cast<uint8_t*>(take(static_cast<size_t>(a.n_states) * U));
    w.rank = static_cast<uint16_t*>(take(static_cast<size_t>(a.n_states) * U * 2));
    w.lens = static_cast<uint32_t*>(take(static_cast<size_t>(a.n_states) * 4));
    w.counts = static_cast<int32_t*>(take(static_cast<size_t>(a.n_states) * NUM_LEVELS * 4));
    w.offs = static_cast<uint64_t*>(take((static_cast<size_t>(a.n_states) + 1) * 8));
}

int64_t payload_upper_bound(int n_states, int H, int r, double budget_bits) {
    // the allocator never exceeds the budget; round the header-inclusive total up and add slack for the level map
    const double total = budget_bits * n_states * H * N * N / 8.0;
    (void)r;
    return static_cast<int64_t>(total) + 64 + 4 * n_states;
}

void spectral_encode(sycl::queue& q, const float* src, const float* wk, const float* wv, const int32_t* layer_idx,
                     const EncodeArgs& a, const Workspace& w, uint8_t* dst, int64_t* total_len) {
    if (a.r > N || a.r <= 0) throw std::invalid_argument("spectral: r must be in [1, 128]");
    // KVWEAVE_SPECTRAL_PROF=1: serialise the stages and print their wall time (developer profiling only)
    static const bool prof = std::getenv("KVWEAVE_SPECTRAL_PROF") != nullptr;
    double ms[7] = {0, 0, 0, 0, 0, 0, 0};
    auto t0 = std::chrono::steady_clock::now();
    auto lap = [&](sycl::event& ev, int i) {
        if (!prof) return;
        ev.wait();
        const auto t1 = std::chrono::steady_clock::now();
        ms[i] = std::chrono::duration<double, std::milli>(t1 - t0).count();
        t0 = t1;
    };
    sycl::event e = launch_prep(q, src, wk, wv, layer_idx, a, w);
    lap(e, 0);
    e = launch_g(q, a, w, e);
    lap(e, 1);
    e = launch_jacobi(q, a, w, e);
    lap(e, 2);
    e = launch_distortion(q, a, w, e);
    lap(e, 3);
    e = launch_alloc(q, a, w, e);
    lap(e, 4);
    e = launch_offsets(q, a, w, dst, total_len, e);
    lap(e, 5);
    e = launch_pack(q, a, w, dst, e);
    lap(e, 6);
    if (prof)
        std::fprintf(stderr, "SPEC_PROF prep %.2f g %.2f jacobi %.2f dist %.2f alloc %.2f offs %.2f pack %.2f ms\n", ms[0],
                     ms[1], ms[2], ms[3], ms[4], ms[5], ms[6]);
}

// ---------------------------------------------------------------------------------------------------------------
// paged gather: page pool -> dense fp32 (the encoder's input) without leaving the device
// ---------------------------------------------------------------------------------------------------------------
void spectral_gather_paged(sycl::queue& q, const uintptr_t* layer_ptrs, const int64_t* block_ids, int64_t num_blocks,
                           int64_t page_stride_bytes, int64_t base_off_bytes, int dtype, int Lg, int B, int64_t elems,
                           float* dst) {
    if (dtype < 0 || dtype > 2) throw std::invalid_argument("spectral gather: dtype must be 0 (fp16), 1 (bf16) or 2 (fp32)");
    const int64_t total = static_cast<int64_t>(Lg) * B * elems;
    q.parallel_for(sycl::range<1>(static_cast<size_t>(total)), [=](sycl::id<1> id) {
        const int64_t i = static_cast<int64_t>(id[0]);
        const int64_t e = i % elems;
        const int64_t sb = i / elems;
        const int64_t b = sb % B;
        const int64_t l = sb / B;
        const int64_t blk = block_ids[b];
        if (blk < 0 || blk >= num_blocks) __builtin_trap();
        const char* page = reinterpret_cast<const char*>(layer_ptrs[l]) + blk * page_stride_bytes + base_off_bytes;
        float x;
        if (dtype == 0) {
            x = static_cast<float>(reinterpret_cast<const sycl::half*>(page)[e]);
        } else if (dtype == 1) {
            const uint32_t bits = static_cast<uint32_t>(reinterpret_cast<const uint16_t*>(page)[e]) << 16;
            x = sycl::bit_cast<float>(bits);
        } else {
            x = reinterpret_cast<const float*>(page)[e];
        }
        dst[i] = x;
    });
}

// ---------------------------------------------------------------------------------------------------------------
// decode: one fused kernel per state
// ---------------------------------------------------------------------------------------------------------------
namespace {
// Destination of the decoded states when they are scattered straight into paged KV pages (see spectral_decode_paged).
struct PagedOut {
    const uintptr_t* layer_ptrs;
    const int64_t* block_ids;
    int64_t num_blocks, page_stride_bytes, base_off_bytes;
    int dtype;        // 0 fp16, 1 bf16, 2 fp32
    int skip_blocks;  // leading blocks of the chunk that are left untouched
};

// Shared by the dense and the paged entry points; the two differ only in where a decoded element is stored.  PAGED is a
// template parameter (not a runtime flag) so the dense kernel carries no paged code: the extra live state of a runtime
// branch raised its register spill from 192 B to 448 B (+3 % kernel time).
template <bool PAGED>
void decode_impl(sycl::queue& q, const uint8_t* payload, const float* wk_inv, const float* wv_inv,
                 const int32_t* layer_idx, int Lg, int B, int H, int r, int weights_kind, float* out,
                 const PagedOut* paged) {
    (void)Lg;
    const PagedOut po = paged ? *paged : PagedOut{nullptr, nullptr, 0, 0, 0, 2, 0};
    const int n_states = Lg * B;
    const int U = H * r;
    if (U > MAX_UNITS) throw std::invalid_argument("spectral: H * r exceeds MAX_UNITS");
    const int lb = U * 3 / 8;
    const int hdr = 32 + 4 * n_states;
    constexpr int CH = 32;   // components staged per pass
    q.submit([&](sycl::handler& h) {
        sycl::local_accessor<uint8_t, 1> pk(sycl::range<1>(MAX_UNITS), h);
        sycl::local_accessor<uint16_t, 1> rk(sycl::range<1>(MAX_UNITS), h);
        sycl::local_accessor<float, 1> Ach(sycl::range<1>(CH * N), h);
        sycl::local_accessor<float, 1> Bch(sycl::range<1>(CH * N), h);
        h.parallel_for(sycl::nd_range<1>(static_cast<size_t>(n_states) * WG_STATE, WG_STATE),
                       [=](sycl::nd_item<1> it) {
            const size_t s = it.get_group(0);
            const int tid = static_cast<int>(it.get_local_id(0));
            auto grp = it.get_group();
            char* page = nullptr;   // paged mode: this state's destination page + sub-state offset
            if constexpr (PAGED) {
                const int64_t b = static_cast<int64_t>(s) % B;
                if (b < po.skip_blocks) return;   // whole work-group: nothing to write, nothing to compute
                const int64_t blk = po.block_ids[b];
                if (blk < 0 || blk >= po.num_blocks) __builtin_trap();
                page = reinterpret_cast<char*>(po.layer_ptrs[static_cast<int>(s) / B]) + blk * po.page_stride_bytes +
                       po.base_off_bytes;
            }
            // locate the state record from the big-endian length table
            uint64_t off = static_cast<uint64_t>(hdr);
            for (size_t t = 0; t < s; ++t) {
                const uint8_t* p = payload + 32 + 4 * t;
                off += (static_cast<uint64_t>(p[0]) << 24) | (static_cast<uint64_t>(p[1]) << 16) |
                       (static_cast<uint64_t>(p[2]) << 8) | static_cast<uint64_t>(p[3]);
            }
            const uint8_t* rec = payload + off;
            const uint32_t gb = (static_cast<uint32_t>(rec[0]) << 24) | (static_cast<uint32_t>(rec[1]) << 16) |
                                (static_cast<uint32_t>(rec[2]) << 8) | static_cast<uint32_t>(rec[3]);
            const float g = sycl::bit_cast<float>(gb);
            int lc[NUM_LEVELS] = {0, 0, 0, 0, 0, 0};
            for (int i = 0; i < UPT; ++i) {
                const int u = tid * UPT + i;
                if (u >= U) continue;
                unsigned v = 0;
                for (int b = 0; b < 3; ++b) {
                    const int bit = 3 * u + b;
                    v |= ((static_cast<unsigned>(rec[4 + bit / 8]) >> (bit % 8)) & 1u) << b;
                }
                pk[u] = static_cast<uint8_t>(v);
                lc[v] += 1;
            }
            int base[NUM_LEVELS];
            int total[NUM_LEVELS];
            for (int l = 0; l < NUM_LEVELS; ++l) {
                base[l] = sycl::exclusive_scan_over_group(grp, lc[l], sycl::plus<int>());
                total[l] = sycl::reduce_over_group(grp, lc[l], sycl::plus<int>());
            }
            for (int i = 0; i < UPT; ++i) {
                const int u = tid * UPT + i;
                if (u >= U) continue;
                const uint8_t p = pk[u];
                rk[u] = static_cast<uint16_t>(base[p]);
                base[p] += 1;
            }
            size_t sec[NUM_LEVELS];
            size_t o = 4 + static_cast<size_t>(lb);
            for (int l = 0; l < NUM_LEVELS; ++l) { sec[l] = o; o += section_bytes(l, total[l]); }
            sycl::group_barrier(grp);

            const int layer = layer_idx[static_cast<int>(s) / B];
            const int k = tid % N, vb = tid / N;
            for (int head = 0; head < H; ++head) {
                float acc[16];
                for (int i = 0; i < 16; ++i) acc[i] = 0.f;
                for (int j0 = 0; j0 < r; j0 += CH) {
                    for (int pass = 0; pass < 2 * CH * N / WG_STATE; ++pass) {
                        const int idx = pass * WG_STATE + tid;
                        const int which = idx / (CH * N), rem = idx % (CH * N);
                        const int jj = rem / N, e = rem % N, j = j0 + jj;
                        float val = 0.f;
                        if (j < r) {
                            const int u = head * r + j;
                            const int lvl = pk[u], rkk = rk[u];
                            if (lvl != 0) {
                                const int c = total[lvl];
                                const int bits = LEVEL_BITS[lvl];
                                if (bits == 16) {
                                    const uint8_t* p = rec + sec[lvl] + static_cast<size_t>(which) * static_cast<size_t>(c) * N * 2 +
                                                       (static_cast<size_t>(rkk) * N + static_cast<size_t>(e)) * 2;
                                    const uint16_t hb = static_cast<uint16_t>(p[0] | (p[1] << 8));
                                    val = static_cast<float>(sycl::bit_cast<sycl::half>(hb));
                                } else {
                                    const int nb = row_bytes(bits);
                                    const uint8_t* bp = rec + sec[lvl];
                                    const uint8_t* sp = bp + static_cast<size_t>(which) * 2 * static_cast<size_t>(c) + 2 * static_cast<size_t>(rkk);
                                    const uint16_t sb = static_cast<uint16_t>(sp[0] | (sp[1] << 8));
                                    const float sc = static_cast<float>(sycl::bit_cast<sycl::half>(sb));
                                    const uint8_t* rowp = bp + 4 * static_cast<size_t>(c) +
                                                          static_cast<size_t>(which) * static_cast<size_t>(c) * static_cast<size_t>(nb) +
                                                          static_cast<size_t>(rkk) * static_cast<size_t>(nb);
                                    const int bit = e * bits;
                                    const int by = bit / 8, sh = bit % 8;
                                    unsigned two = rowp[by];
                                    if (sh + bits > 8) two |= static_cast<unsigned>(rowp[by + 1]) << 8;
                                    const int code = static_cast<int>((two >> sh) & ((1u << bits) - 1u));
                                    val = static_cast<float>(code - qmax_of(bits)) * sc;
                                }
                            }
                        }
                        (which == 0 ? Ach : Bch)[jj * N + e] = val;
                    }
                    sycl::group_barrier(grp);
                    const int nj = (r - j0) < CH ? (r - j0) : CH;
                    for (int jj = 0; jj < nj; ++jj) {
                        const float av = Ach[jj * N + k];
#pragma unroll
                        for (int i = 0; i < 16; ++i) acc[i] += av * Bch[jj * N + vb * 16 + i];
                    }
                    sycl::group_barrier(grp);
                }
                const size_t sh = s * static_cast<size_t>(H) + static_cast<size_t>(head);
                float* o_ = PAGED ? nullptr : out + sh * N * N;
                const size_t hoff = static_cast<size_t>(head) * N * N;
                const size_t tab = (static_cast<size_t>(layer) * static_cast<size_t>(H) + static_cast<size_t>(head)) * N;
                for (int i = 0; i < 16; ++i) {
                    const int v = vb * 16 + i;
                    float x = acc[i] * g;
                    if (weights_kind != 0) x = x * wk_inv[tab + static_cast<size_t>(k)] * wv_inv[tab + static_cast<size_t>(v)];
                    if constexpr (!PAGED) {
                        o_[v * N + k] = x;
                    } else if (po.dtype == 0) {
                        reinterpret_cast<sycl::half*>(page)[hoff + v * N + k] = static_cast<sycl::half>(x);
                    } else if (po.dtype == 1) {
                        reinterpret_cast<sycl::ext::oneapi::bfloat16*>(page)[hoff + v * N + k] =
                            static_cast<sycl::ext::oneapi::bfloat16>(x);
                    } else {
                        reinterpret_cast<float*>(page)[hoff + v * N + k] = x;
                    }
                }
            }
        });
    });
}
// XMX variant of decode_impl (same arguments, same output up to the f16 rounding of the factors): the factor product
// S[v][k] = sum_j B[j][v] * A[j][k] of every head runs on the systolic array (dpas, f16 x f16 -> f32) instead of scalar FMAs.
//   * The dequantised factors of CH = 32 components are staged as f16 into SLM tiles laid out for the dpas register image
//     (see xmx_dpas.hpp): the V side as 8 x 16 A tiles, the K side as VNNI 16 x 16 B tiles, both lane-major.
//   * Staging is row-wise: sub-group g dequantises component g of both sides, lane l owning elements 8 l .. 8 l + 7 (`bits`
//     consecutive bytes of the row), so the level, rank and scale are read once per row instead of once per element.
//   * 32 sub-groups (512 work-items) each own four of the 128 output 8 x 16 tiles and keep their accumulators in registers across
//     the r / CH chunks.  (1024 work-items does not launch: the accumulators and operands raise the register use.)
// The f16 rounding of the factors costs ~2.5e-4 relative (Frobenius) on the reconstructed state; the quantised factors of the
// 2-8 bit levels are far coarser.  The old path stays the default (see decode_xmx_enabled) until this is validated on every device.
template <bool PAGED>
void decode_xmx_impl(sycl::queue& q, const uint8_t* payload, const float* wk_inv, const float* wv_inv,
                 const int32_t* layer_idx, int Lg, int B, int H, int r, int weights_kind, float* out,
                 const PagedOut* paged) {
    (void)Lg;
    const PagedOut po = paged ? *paged : PagedOut{nullptr, nullptr, 0, 0, 0, 2, 0};
    const int n_states = Lg * B;
    const int U = H * r;
    if (U > MAX_UNITS) throw std::invalid_argument("spectral: H * r exceeds MAX_UNITS");
    const int lb = U * 3 / 8;
    const int hdr = 32 + 4 * n_states;
    constexpr int CH = 32;   // components staged per pass
    constexpr int WGD = 512;  // decode work-group: 32 sub-groups, 4 dpas tiles each
    constexpr int UPTD = MAX_UNITS / WGD;
    q.submit([&](sycl::handler& h) {
        sycl::local_accessor<uint8_t, 1> pk(sycl::range<1>(MAX_UNITS), h);
        sycl::local_accessor<uint16_t, 1> rk(sycl::range<1>(MAX_UNITS), h);
        sycl::local_accessor<uint16_t, 1> Ach(sycl::range<1>(CH * N), h);   // dpas B operand, VNNI: [(j / 2) * N + k][2] halves
        sycl::local_accessor<uint16_t, 1> Bch(sycl::range<1>(CH * N), h);   // dpas A operand, row-major: [v][CH + j] halves
        h.parallel_for(sycl::nd_range<1>(static_cast<size_t>(n_states) * WGD, WGD),
                       [=](sycl::nd_item<1> it) [[sycl::reqd_sub_group_size(16)]] {
            const size_t s = it.get_group(0);
            const int tid = static_cast<int>(it.get_local_id(0));
            auto grp = it.get_group();
            char* page = nullptr;   // paged mode: this state's destination page + sub-state offset
            if constexpr (PAGED) {
                const int64_t b = static_cast<int64_t>(s) % B;
                if (b < po.skip_blocks) return;   // whole work-group: nothing to write, nothing to compute
                const int64_t blk = po.block_ids[b];
                if (blk < 0 || blk >= po.num_blocks) __builtin_trap();
                page = reinterpret_cast<char*>(po.layer_ptrs[static_cast<int>(s) / B]) + blk * po.page_stride_bytes +
                       po.base_off_bytes;
            }
            // locate the state record from the big-endian length table
            uint64_t off = static_cast<uint64_t>(hdr);
            for (size_t t = 0; t < s; ++t) {
                const uint8_t* p = payload + 32 + 4 * t;
                off += (static_cast<uint64_t>(p[0]) << 24) | (static_cast<uint64_t>(p[1]) << 16) |
                       (static_cast<uint64_t>(p[2]) << 8) | static_cast<uint64_t>(p[3]);
            }
            const uint8_t* rec = payload + off;
            const uint32_t gb = (static_cast<uint32_t>(rec[0]) << 24) | (static_cast<uint32_t>(rec[1]) << 16) |
                                (static_cast<uint32_t>(rec[2]) << 8) | static_cast<uint32_t>(rec[3]);
            const float g = sycl::bit_cast<float>(gb);
            int lc[NUM_LEVELS] = {0, 0, 0, 0, 0, 0};
            for (int i = 0; i < UPTD; ++i) {
                const int u = tid * UPTD + i;
                if (u >= U) continue;
                unsigned v = 0;
                for (int b = 0; b < 3; ++b) {
                    const int bit = 3 * u + b;
                    v |= ((static_cast<unsigned>(rec[4 + bit / 8]) >> (bit % 8)) & 1u) << b;
                }
                pk[u] = static_cast<uint8_t>(v);
                lc[v] += 1;
            }
            int base[NUM_LEVELS];
            int total[NUM_LEVELS];
            for (int l = 0; l < NUM_LEVELS; ++l) {
                base[l] = sycl::exclusive_scan_over_group(grp, lc[l], sycl::plus<int>());
                total[l] = sycl::reduce_over_group(grp, lc[l], sycl::plus<int>());
            }
            for (int i = 0; i < UPTD; ++i) {
                const int u = tid * UPTD + i;
                if (u >= U) continue;
                const uint8_t p = pk[u];
                rk[u] = static_cast<uint16_t>(base[p]);
                base[p] += 1;
            }
            size_t sec[NUM_LEVELS];
            size_t o = 4 + static_cast<size_t>(lb);
            for (int l = 0; l < NUM_LEVELS; ++l) { sec[l] = o; o += section_bytes(l, total[l]); }
            sycl::group_barrier(grp);

            const int layer = layer_idx[static_cast<int>(s) / B];
            const int sgi = tid / 16, ln = tid % 16;
            for (int head = 0; head < H; ++head) {
                kvweave_xmx::f32x8 cc[4];   // the sub-group's four 8 x 16 tiles
#pragma unroll
                for (int q = 0; q < 4; ++q) cc[q] = kvweave_xmx::f32x8{0, 0, 0, 0, 0, 0, 0, 0};
                for (int j0 = 0; j0 < r; j0 += CH) {
                    // Row-wise staging: sub-group `sgi` dequantizes row jj = sgi of both factor sides (which = 0: K side -> B tile,
                    // which = 1: V side -> A tile); lane `ln` holds elements 8 ln .. 8 ln + 7, i.e. `bits` consecutive bytes of the row.
#pragma unroll
                    for (int which = 0; which < 2; ++which) {
                        const int jj = sgi, j = j0 + jj;
                        float val[8];
#pragma unroll
                        for (int i = 0; i < 8; ++i) val[i] = 0.f;
                        if (j < r) {
                            const int u = head * r + j;
                            const int lvl = pk[u], rkk = rk[u];
                            if (lvl != 0) {
                                const int c = total[lvl];
                                const int bits = LEVEL_BITS[lvl];
                                if (bits == 16) {
                                    const uint8_t* p = rec + sec[lvl] + static_cast<size_t>(which) * static_cast<size_t>(c) * N * 2 +
                                                       (static_cast<size_t>(rkk) * N + static_cast<size_t>(8 * ln)) * 2;
#pragma unroll
                                    for (int i = 0; i < 8; ++i) {
                                        const uint16_t hb = static_cast<uint16_t>(p[2 * i] | (p[2 * i + 1] << 8));
                                        val[i] = static_cast<float>(sycl::bit_cast<sycl::half>(hb));
                                    }
                                } else {
                                    const int nb = row_bytes(bits);
                                    const uint8_t* bp = rec + sec[lvl];
                                    const uint8_t* sp = bp + static_cast<size_t>(which) * 2 * static_cast<size_t>(c) + 2 * static_cast<size_t>(rkk);
                                    const uint16_t sb = static_cast<uint16_t>(sp[0] | (sp[1] << 8));
                                    const float sc = static_cast<float>(sycl::bit_cast<sycl::half>(sb));
                                    const uint8_t* rowp = bp + 4 * static_cast<size_t>(c) +
                                                          static_cast<size_t>(which) * static_cast<size_t>(c) * static_cast<size_t>(nb) +
                                                          static_cast<size_t>(rkk) * static_cast<size_t>(nb) + static_cast<size_t>(ln * bits);
                                    uint64_t w = 0;
                                    for (int bi = 0; bi < bits; ++bi) w |= static_cast<uint64_t>(rowp[bi]) << (8 * bi);
                                    const unsigned mask = (1u << bits) - 1u;
                                    const int qm = qmax_of(bits);
#pragma unroll
                                    for (int i = 0; i < 8; ++i)
                                        val[i] = static_cast<float>(static_cast<int>((w >> (i * bits)) & mask) - qm) * sc;
                                }
                            }
                        }
                        uint16_t hv[8];
#pragma unroll
                        for (int i = 0; i < 8; ++i) hv[i] = sycl::bit_cast<uint16_t>(static_cast<sycl::half>(val[i]));
                        if (which == 1) {   // A tile (tv = ln, ks): lane j = jj & 15 holds 8 contiguous halves (m = 0..7)
                            kvweave_xmx::u16x8 v8;
#pragma unroll
                            for (int i = 0; i < 8; ++i) v8[i] = hv[i];
                            *reinterpret_cast<kvweave_xmx::u16x8*>(&Bch[(ln * (CH / 16) + (jj >> 4)) * 128 + (jj & 15) * 8]) = v8;
                        } else {            // B tile (ks, tk = ln / 2): register-image half f = (kp * 16 + n) * 2 + t
                            const int ks = jj >> 4, tk = ln >> 1, kp = (jj & 15) >> 1, t = jj & 1;
                            uint16_t* base = &Ach[(ks * 8 + tk) * 256 + kp * 2 + (ln & 1)];
#pragma unroll
                            for (int i = 0; i < 8; ++i) base[(2 * i + t) * 16] = hv[i];
                        }
                    }
                    sycl::group_barrier(grp);
#pragma unroll
                    for (int ks = 0; ks < CH / 16; ++ks) {
#pragma unroll
                        for (int q = 0; q < 4; ++q) {
                            const int tl = sgi * 4 + q, tv = tl / 8, tk = tl % 8;   // tile: v rows 8 tv.., k columns 16 tk..
                            // lane-major tiles: this lane's 8 (A) / 16 (B) register-image halves are contiguous
                            const kvweave_xmx::u16x8 av = *reinterpret_cast<const kvweave_xmx::u16x8*>(&Bch[(tv * (CH / 16) + ks) * 128 + ln * 8]);
                            const kvweave_xmx::u16x16 bv = *reinterpret_cast<const kvweave_xmx::u16x16*>(&Ach[(ks * 8 + tk) * 256 + ln * 16]);
                            kvweave_xmx::dpas_f16_8x16x16(cc[q], av, bv);
                        }
                    }
                    sycl::group_barrier(grp);
                }
                const size_t sh = s * static_cast<size_t>(H) + static_cast<size_t>(head);
                float* o_ = PAGED ? nullptr : out + sh * N * N;
                const size_t hoff = static_cast<size_t>(head) * N * N;
                const size_t tab = (static_cast<size_t>(layer) * static_cast<size_t>(H) + static_cast<size_t>(head)) * N;
#pragma unroll
                for (int q = 0; q < 4; ++q) {
                    const int tl = sgi * 4 + q, tv = tl / 8, tk = tl % 8;
                    const kvweave_xmx::f32x8 cv = cc[q];
#pragma unroll
                    for (int m = 0; m < 8; ++m) {
                        const int v = 8 * tv + m, kk = 16 * tk + ln;
                        float x = cv[m] * g;
                        if (weights_kind != 0) x = x * wk_inv[tab + static_cast<size_t>(kk)] * wv_inv[tab + static_cast<size_t>(v)];
                        if constexpr (!PAGED) {
                            o_[v * N + kk] = x;
                        } else if (po.dtype == 0) {
                            reinterpret_cast<sycl::half*>(page)[hoff + v * N + kk] = static_cast<sycl::half>(x);
                        } else if (po.dtype == 1) {
                            reinterpret_cast<sycl::ext::oneapi::bfloat16*>(page)[hoff + v * N + kk] =
                                static_cast<sycl::ext::oneapi::bfloat16>(x);
                        } else {
                            reinterpret_cast<float*>(page)[hoff + v * N + kk] = x;
                        }
                    }
                }
            }
        });
    });
}

}  // namespace

// The XMX (dpas) decode kernel is on by default; KVWEAVE_SPECTRAL_DPAS=0 selects the scalar kernel.  It was developed on Arc B390
// (Xe3) and measured on B70.  Read on every call (a getenv, negligible next to the kernel) so that tests and A/B runs can switch it
// in-process.  A device without XMX always uses the scalar kernel; the one-time warning is printed only if the variable was set
// explicitly to a non-zero value.
namespace {
bool decode_xmx_enabled(sycl::queue& q) {
    const char* v = std::getenv("KVWEAVE_SPECTRAL_DPAS");
    if (v != nullptr && v[0] == '0') return false;
    const bool explicit_on = v != nullptr && v[0] != '\0';
    static const bool has_xmx = [&] {
        const bool has = q.get_device().has(sycl::aspect::ext_intel_matrix);
        if (!has && explicit_on) std::fprintf(stderr, "kvweave: KVWEAVE_SPECTRAL_DPAS=1 but the device has no XMX; using the scalar decode kernel\n");
        return has;
    }();
    return has_xmx;
}
}  // namespace

void spectral_decode(sycl::queue& q, const uint8_t* payload, const float* wk_inv, const float* wv_inv,
                     const int32_t* layer_idx, int Lg, int B, int H, int r, int weights_kind, float* out) {
    if (decode_xmx_enabled(q))
        decode_xmx_impl<false>(q, payload, wk_inv, wv_inv, layer_idx, Lg, B, H, r, weights_kind, out, nullptr);
    else
        decode_impl<false>(q, payload, wk_inv, wv_inv, layer_idx, Lg, B, H, r, weights_kind, out, nullptr);
}

void spectral_decode_paged(sycl::queue& q, const uint8_t* payload, const float* wk_inv, const float* wv_inv,
                           const int32_t* layer_idx, const uintptr_t* layer_ptrs, const int64_t* block_ids,
                           int64_t num_blocks, int64_t page_stride_bytes, int64_t base_off_bytes, int dtype,
                           int skip_blocks, int Lg, int B, int H, int r, int weights_kind) {
    if (dtype < 0 || dtype > 2) throw std::invalid_argument("spectral decode: dtype must be 0 (fp16), 1 (bf16) or 2 (fp32)");
    const PagedOut po{layer_ptrs, block_ids, num_blocks, page_stride_bytes, base_off_bytes, dtype, skip_blocks};
    if (decode_xmx_enabled(q))
        decode_xmx_impl<true>(q, payload, wk_inv, wv_inv, layer_idx, Lg, B, H, r, weights_kind, nullptr, &po);
    else
        decode_impl<true>(q, payload, wk_inv, wv_inv, layer_idx, Lg, B, H, r, weights_kind, nullptr, &po);
}

}  // namespace kvweave_spectral

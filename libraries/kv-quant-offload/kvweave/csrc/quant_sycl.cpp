// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

#include "quant_sycl.hpp"
#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <limits>
#include <memory>
#include <stdexcept>
#include <mutex>
#include <type_traits>
#include <unordered_map>


// ---------------------------------------------------------------------------
// Sub-group (register + shuffle) quantize path.
//
// One work-group == one 32-lane sub-group == one quantization chunk. Each lane
// owns E = chunk_size / 32 consecutive logical elements, so the first log2(E)
// Hadamard stages run in registers and the last five exchange values across lanes
// with xor shuffles: no SLM, no barriers. The butterflies are applied in the same bit
// order (0, 1, 2, ...) with the same `a + b` / `a - b` operand order as the SLM
// kernels, so the output is bit-identical to them. Preconditioning is a gather at load
// time (x[k] = src[perm[k]] * signs[k]), which is the same value the SLM path scatters
// (local[inv_perm[m]] = src[m] * signs_reordered[m], inv_perm = argsort(perm)).
// Only the 4-bit packed, row-contiguous (per_token / per_tensor-in-SLM) case with a
// power-of-two chunk of 64..1024 elements takes it. With RH on, 2048/4096/8192-element chunks
// (any scaling method, including per_channel) take the multi-sub-group variant below;
// everything else keeps the SLM kernels. KVWEAVE_QUANT_SG=0 / KVWEAVE_QUANT_SG_MULTI=0 disable them.
// ---------------------------------------------------------------------------
static bool sg_quantize_enabled() {
    static const bool enabled = [] {
        const char* v = std::getenv("KVWEAVE_QUANT_SG");
        return !(v && std::string(v) == "0");
    }();
    return enabled;
}

static bool device_supports_sub_group_32(sycl::queue& q) {
    static std::mutex mutex;
    static std::unique_ptr<sycl::device> cached_device;
    static bool cached_value = false;
    std::lock_guard<std::mutex> lock(mutex);
    if (!cached_device || *cached_device != q.get_device()) {
        cached_device = std::make_unique<sycl::device>(q.get_device());
        cached_value = false;
        for (size_t sz : cached_device->get_info<sycl::info::device::sub_group_sizes>()) {
            if (sz == 32) cached_value = true;
        }
    }
    return cached_value;
}

// sycl::vec<KVType, 4> loads/stores exist only for the native 16/32-bit types; bf16 and the
// one-byte fp8 wrappers take the scalar paths.
template<typename KVType>
inline constexpr bool kv_has_vec4_v =
    !std::is_same_v<KVType, sycl::ext::oneapi::bfloat16> &&
    !std::is_same_v<KVType, fp8_e4m3_t> && !std::is_same_v<KVType, fp8_e5m2_t>;

static constexpr int kSgLanes = 32;


// Mirror of sg_store_lane_row: reads `E` consecutive KVType values starting at `p` with wide
// loads (scalar loads when `p` is not 4-byte aligned). Conversion to float is the same
// static_cast the scalar path uses, so values are bit-identical.
template<typename KVType, int E>
static inline void sg_load_lane_row(const KVType* p, float (&x)[E]) {
    constexpr size_t kBytes = static_cast<size_t>(E) * sizeof(KVType);
    if constexpr (kBytes >= 4 && kBytes % 4 == 0) {
        if ((reinterpret_cast<uintptr_t>(p) & 3u) == 0) {
            constexpr int kWords = static_cast<int>(kBytes / 4);
            uint32_t words[kWords];
            const uint32_t* src32 = reinterpret_cast<const uint32_t*>(p);
            constexpr int kVec = (kWords % 4 == 0) ? 4 : ((kWords % 2 == 0) ? 2 : 1);
            bool wide = false;
            if constexpr (kVec == 4) {
                if ((reinterpret_cast<uintptr_t>(p) & 15u) == 0) {
                    #pragma unroll
                    for (int w = 0; w < kWords; w += 4) {
                        sycl::vec<uint32_t, 4> v;
                        v.load(static_cast<size_t>(w / 4),
                               sycl::address_space_cast<sycl::access::address_space::global_space,
                                                        sycl::access::decorated::no>(src32));
                        words[w] = v[0]; words[w + 1] = v[1]; words[w + 2] = v[2]; words[w + 3] = v[3];
                    }
                    wide = true;
                }
            }
            if (!wide) {
                #pragma unroll
                for (int w = 0; w < kWords; ++w) words[w] = src32[w];
            }
            KVType tmp[E];
            __builtin_memcpy(tmp, words, kBytes);
            #pragma unroll
            for (int j = 0; j < E; ++j) x[j] = static_cast<float>(tmp[j]);
            return;
        }
    }
    #pragma unroll
    for (int j = 0; j < E; ++j) x[j] = static_cast<float>(p[j]);
}

// Writes `E` consecutive KVType values starting at `p` with 4/8/16-byte stores. Used by the
// sub-group dequantize kernel so a lane's contiguous slice of the row goes out as one wide
// store instead of E scalar 2-byte stores (which are strided across lanes and measured
// ~1.5-2x slower than the SLM kernel's coalesced vector stores). Falls back to scalar
// stores when `p` is not 4-byte aligned.
template<typename KVType, int E>
static inline void sg_store_lane_row(KVType* p, const float (&x)[E]) {
    constexpr size_t kBytes = static_cast<size_t>(E) * sizeof(KVType);
    if constexpr (kBytes >= 4 && kBytes % 4 == 0) {
        if ((reinterpret_cast<uintptr_t>(p) & 3u) == 0) {
            KVType tmp[E];
            #pragma unroll
            for (int j = 0; j < E; ++j) tmp[j] = static_cast<KVType>(x[j]);
            constexpr int kWords = static_cast<int>(kBytes / 4);
            uint32_t words[kWords];
            #pragma unroll
            for (int w = 0; w < kWords; ++w) {
                uint32_t v;
                __builtin_memcpy(&v, reinterpret_cast<const char*>(tmp) + w * 4, 4);
                words[w] = v;
            }
            uint32_t* dst32 = reinterpret_cast<uint32_t*>(p);
            constexpr int kVec = (kWords % 4 == 0) ? 4 : ((kWords % 2 == 0) ? 2 : 1);
            if constexpr (kVec == 4) {
                if ((reinterpret_cast<uintptr_t>(p) & 15u) == 0) {
                    #pragma unroll
                    for (int w = 0; w < kWords; w += 4) {
                        sycl::vec<uint32_t, 4> v(words[w], words[w + 1], words[w + 2], words[w + 3]);
                        v.store(static_cast<size_t>(w / 4),
                                sycl::address_space_cast<sycl::access::address_space::global_space,
                                                         sycl::access::decorated::no>(dst32));
                    }
                    return;
                }
            }
            #pragma unroll
            for (int w = 0; w < kWords; ++w) dst32[w] = words[w];
            return;
        }
    }
    #pragma unroll
    for (int j = 0; j < E; ++j) p[j] = static_cast<KVType>(x[j]);
}


// Chunks of 2048..8192 elements: one work-group of S = chunk/1024 sub-groups, each lane
// owning E = 32 elements. The in-tile (1024-element) stages run in registers / xor shuffles
// exactly as in the single-sub-group kernel; the last log2(S) stages (the sub-group index
// bits) cross sub-groups through one SLM exchange. Stage and operand order are unchanged,
// so the result stays bit-identical to the SLM kernels.
static bool sg_multi_enabled() {
    static const bool enabled = [] {
        const char* v = std::getenv("KVWEAVE_QUANT_SG_MULTI");
        return !(v && std::string(v) == "0");
    }();
    return enabled;
}

static bool sg_multi_chunk_ok(int64_t chunk_size) {
    return chunk_size == 2048 || chunk_size == 4096 || chunk_size == 8192;
}

// Local accessors for the cross-sub-group exchange exist only when S > 1. A single sub-group kernel
// must not declare any SLM: an unused 4-byte accessor still puts the launch in SLM mode, which
// measured ~25% slower for the small per_token quantize kernel on Arc Pro B70.
struct SgNoLocal {};
template<int S>
using SgLocal = std::conditional_t<(S > 1), sycl::local_accessor<float, 1>, SgNoLocal>;

template<int S>
static inline SgLocal<S> make_sg_local(sycl::handler& cgh, size_t floats)
{
    if constexpr (S > 1) {
        return sycl::local_accessor<float, 1>(sycl::range<1>(floats), cgh);
    } else {
        (void)cgh;
        (void)floats;
        return SgNoLocal{};
    }
}

// Paged Mamba state: compute a state row's address once per sub-group (StateAddr::row_base) instead of per element. Bit-identical;
// on by default, KVWEAVE_QUANT_STATE_FAST=0 turns it off (A/B). Read per call.
static bool state_row_fast_enabled() {
    const char* v = std::getenv("KVWEAVE_QUANT_STATE_FAST");
    return !(v && std::string(v) == "0");
}

// per_channel with rh (the Hadamard runs along head_dim of every token row): the tile quantizes / dequantizes
// straight from / into the external layout (split, fused or paged) with the rotation in registers, instead of rotating into
// an fp32 scratch and running the plain per_channel kernel on it (pc_rh_*_sycl below). Scales / zero points and the
// dequantized output are bit-identical; a quantized value can differ by one step at an exact k + 0.5 tie (see below). On by
// default; KVWEAVE_QUANT_PC_TILE=0 turns it off (A/B). Read per call.
static bool pc_tile_enabled() {
    const char* v = std::getenv("KVWEAVE_QUANT_PC_TILE");
    return !(v && v[0] == '0');
}

// Butterflies over the sub-group-index bits. `ex` holds one chunk of floats laid out
// [j][sub-group][lane] so every access is a contiguous run of lanes (no bank conflicts).
template<int E, int S>
static inline void sg_cross_subgroup_hadamard(
    sycl::nd_item<1>& item, float* ex, float (&x)[E], int sgi, int lane)
{
    #pragma unroll
    for (int j = 0; j < E; ++j) ex[(j * S + sgi) * kSgLanes + lane] = x[j];
    sycl::group_barrier(item.get_group());
    #pragma unroll
    for (int j = 0; j < E; ++j) {
        float v[S];
        #pragma unroll
        for (int u = 0; u < S; ++u) v[u] = ex[(j * S + u) * kSgLanes + lane];
        #pragma unroll
        for (int m = 1; m < S; m <<= 1) {
            #pragma unroll
            for (int u = 0; u < S; ++u) {
                if ((u & m) == 0) {
                    const float a = v[u], b = v[u | m];
                    v[u] = a + b;
                    v[u | m] = a - b;
                }
            }
        }
        #pragma unroll
        for (int u = 0; u < S; ++u) {
            if (u == sgi) x[j] = v[u];
        }
    }
}

// per_channel paged source: element `token` of one (layer, head, channel) column. The chunk spans
// every block of the chunk, so each token resolves its block through the block-id table.
template<typename KVType>
static inline const KVType* paged_column_ptr(
    const KVType* column, const int64_t* block_ids, int64_t block_size,
    int64_t block_stride, int64_t num_blocks, int64_t hidden, int64_t token)
{
    const int64_t block = block_ids[token / block_size];
    if (block < 0 || block >= num_blocks) __builtin_trap();
    return column + block * block_stride + (token % block_size) * hidden;
}

static bool sg_quantize_chunk_ok(int64_t chunk_size) {
    return chunk_size >= 2 * kSgLanes && chunk_size <= 32 * kSgLanes &&
           (chunk_size & (chunk_size - 1)) == 0;
}

// Work-group size for the multi-kernel / elementwise quantization kernels.
static constexpr int WG_SIZE = 256;

// Work-group size for the single-kernel SLM path, which launches one work-group
// per quantization chunk (quantize_block_sycl_impl / dequantize_block_sycl_impl).
// A fixed 256 is wrong for almost every shape: the group wants roughly one lane
// per 16 elements of the row, since the int4 pack/unpack phases hand each lane 8
// of them and extra lanes just idle at the barriers. Measured on the Xe3 iGPU
// (16384 rows, bf16; output is bit-identical at every size):
// ("row width" is the kernel's chunk_size: head_size for fused K/V attention,
// whose K and V halves are quantized as separate heads; the state row width for
// Mamba conv/ssm.)
//   row width         64  128  256  512  1024  2048+
//   best WG           32   32   32   64   128    256
//   best WG, rh quant 32   32   64   64   256    256   (rh quantize wants ~2x)
// per_channel instead reads each chunk with a stride of `hidden`, so it needs
// enough lanes to hide latency and tracks the chunk size (~chunk/8, floor 32,
// cap 256); with a 16-lane group chunk 2048 is 2.7x slower than with 256.
// Chunks too large for SLM never reach this and keep WG_SIZE.
enum class SlmDirection { Quantize, Dequantize };

static size_t slm_work_group_size(bool per_channel, int64_t chunk_size, bool rh, SlmDirection dir) {
    // Escape hatch for tuning / bisecting a regression on other hardware.
    if (const char* v = std::getenv("KVWEAVE_QUANT_SLM_WG")) {
        const int64_t forced = std::atoll(v);
        if (forced >= 16 && forced <= WG_SIZE && (forced & (forced - 1)) == 0) {
            return static_cast<size_t>(forced);
        }
    }
    constexpr int64_t kMinSlmWg = 32;
    if (per_channel) {
        int64_t wg = kMinSlmWg;
        while (wg * 2 <= WG_SIZE && wg * 2 * 8 <= chunk_size) wg *= 2;
        return static_cast<size_t>(wg);
    }
    // Row-contiguous (per_token / per_tensor): indexed by floor(log2(chunk_size)),
    // capped at 12 (4096). Widths such as 6144 land on the cap's bucket.
    static constexpr int kRowWg[13]        = {32, 32, 32, 32, 32, 32, 32, 32, 32, 64, 128, 256, 256};
    static constexpr int kRowWgRhQuant[13] = {32, 32, 32, 32, 32, 32, 32, 32, 64, 64, 256, 256, 256};
    int lg = 0;
    while (lg < 12 && (int64_t(1) << (lg + 1)) <= chunk_size) ++lg;
    const bool rh_quantize = (dir == SlmDirection::Quantize) && rh;
    return static_cast<size_t>(rh_quantize ? kRowWgRhQuant[lg] : kRowWg[lg]);
}

// ---------------------------------------------------------------------------
// Component-level performance profiling (see quant_sycl.hpp for the public
// API and the design rationale). Disabled by default; zero overhead on the
// default code path when off.
// ---------------------------------------------------------------------------
namespace {

constexpr size_t kStageCount = static_cast<size_t>(QuantStage::Count);

// Zero-initialized by static storage duration; no explicit init needed.
std::atomic<uint64_t> g_stage_ns[kStageCount];
std::atomic<uint64_t> g_stage_calls[kStageCount];
std::atomic<int> g_profiling_enabled{-1};  // -1 = uninitialized, 0 = off, 1 = on

bool profiling_enabled_from_env() {
    const char* v = std::getenv("KVWEAVE_QUANT_PROFILE");
    return v && v[0] != '\0' && v[0] != '0';
}

const char* stage_name(QuantStage s) {
    switch (s) {
        case QuantStage::LoadGather: return "LoadGather";
        case QuantStage::Hadamard: return "Hadamard";
        case QuantStage::ReduceQuantize: return "ReduceQuantize";
        case QuantStage::Pack4bit: return "Pack4bit";
        case QuantStage::Unpack4bit: return "Unpack4bit";
        case QuantStage::DequantLoad: return "DequantLoad";
        case QuantStage::HadamardInverse: return "HadamardInverse";
        case QuantStage::PrecondWriteback: return "PrecondWriteback";
        default: return "Unknown";
    }
}

void record_stage(QuantStage stage, uint64_t ns) {
    const size_t idx = static_cast<size_t>(stage);
    g_stage_ns[idx].fetch_add(ns, std::memory_order_relaxed);
    g_stage_calls[idx].fetch_add(1, std::memory_order_relaxed);
}

uint64_t event_duration_ns(const sycl::event& e) {
    const auto start = e.get_profiling_info<sycl::info::event_profiling::command_start>();
    const auto end = e.get_profiling_info<sycl::info::event_profiling::command_end>();
    return end > start ? (end - start) : uint64_t{0};
}

// Lazily creates (and caches) a profiling-enabled queue sharing the device and
// context of `base`. Only reached when profiling is enabled; the caller's
// production queue (e.g. PyTorch's XPU stream queue) is never modified.
sycl::queue& get_profiling_queue(sycl::queue& base) {
    static std::mutex mutex;
    static std::unique_ptr<sycl::queue> cached;
    static std::unique_ptr<sycl::device> cached_device;

    std::lock_guard<std::mutex> lock(mutex);
    if (!cached || *cached_device != base.get_device()) {
        cached_device = std::make_unique<sycl::device>(base.get_device());
        cached = std::make_unique<sycl::queue>(
            base.get_context(), *cached_device,
            sycl::property_list{sycl::property::queue::enable_profiling{}});
    }
    return *cached;
}

// Returns log4(chunk_size) (the number of radix-4 register-tile +
// one-time-transpose rounds needed) when chunk_size is an exact power of 4,
// else -1. Used to gate the SLM Hadamard path's transpose-based
// decomposition, which only applies cleanly when every round can process
// whole groups of 4 contiguous elements.
int64_t compute_log4_rounds(int64_t chunk_size) {
    int64_t c = chunk_size;
    int64_t rounds = 0;
    while (c > 1 && (c % 4) == 0) {
        c /= 4;
        ++rounds;
    }
    return (c == 1) ? rounds : -1;
}

// Computes the largest power-of-two chunk_size that can safely use the SLM/
// fused-kernel path on `dev`, derived from its actual reported local memory
// capacity rather than a value tuned to one specific GPU.
int64_t compute_max_slm_chunk(sycl::device& dev) {
    // Env override for backends where the device query misbehaves.
    if (const char* v = std::getenv("KVWEAVE_MAX_SLM_CHUNK")) {
        const int64_t override_val = std::atoll(v);
        if (override_val > 0 && (override_val & (override_val - 1)) == 0) {
            return override_val;
        }
    }

    const int64_t local_mem_bytes =
        static_cast<int64_t>(dev.get_info<sycl::info::device::local_mem_size>());

    // Stay clear of the exact SLM capacity (can hang the driver):
    // budget = min(90% of nominal, nominal - 4KB).
    constexpr double kPercentBudget = 0.90;
    constexpr int64_t kAbsoluteReserveBytes = 4096;
    const int64_t budget_bytes = std::min(
        static_cast<int64_t>(static_cast<double>(local_mem_bytes) * kPercentBudget),
        local_mem_bytes - kAbsoluteReserveBytes);

    // Reserve reduce_mem (2*WG_SIZE floats); a threshold safe for quantize is
    // safe for dequantize.
    const int64_t reduce_mem_floats = 2 * WG_SIZE;
    int64_t max_data_floats = budget_bytes / static_cast<int64_t>(sizeof(float)) - reduce_mem_floats;

    // Reserve a second chunk_size scratch for the radix-4 Hadamard ping-pong.
    max_data_floats /= 2;

    // Degenerate query: disable the SLM path (0 forces the large-chunk path).
    if (max_data_floats < WG_SIZE) return 0;

    int64_t chunk = 1;
    while (chunk * 2 <= max_data_floats) chunk *= 2;
    return chunk;
}

// Caches compute_max_slm_chunk() per device so the query only runs once per
// distinct device for the process lifetime (this is on the hot path).
int64_t get_max_slm_chunk(sycl::queue& q) {
    static std::mutex mutex;
    static std::unique_ptr<sycl::device> cached_device;
    static int64_t cached_value = -1;

    std::lock_guard<std::mutex> lock(mutex);
    if (!cached_device || *cached_device != q.get_device()) {
        cached_device = std::make_unique<sycl::device>(q.get_device());
        cached_value = compute_max_slm_chunk(*cached_device);
    }
    return cached_value;
}

}  // namespace

void quant_profile_set_enabled(bool enabled) {
    g_profiling_enabled.store(enabled ? 1 : 0, std::memory_order_relaxed);
}

bool quant_profile_is_enabled() {
    int state = g_profiling_enabled.load(std::memory_order_relaxed);
    if (state < 0) {
        state = profiling_enabled_from_env() ? 1 : 0;
        g_profiling_enabled.store(state, std::memory_order_relaxed);
    }
    return state != 0;
}

void quant_profile_reset() {
    for (auto& v : g_stage_ns) v.store(0, std::memory_order_relaxed);
    for (auto& v : g_stage_calls) v.store(0, std::memory_order_relaxed);
}

std::vector<QuantStageStat> quant_profile_snapshot() {
    std::vector<QuantStageStat> out;
    out.reserve(kStageCount);
    for (size_t i = 0; i < kStageCount; ++i) {
        out.push_back({stage_name(static_cast<QuantStage>(i)),
                       g_stage_ns[i].load(std::memory_order_relaxed),
                       g_stage_calls[i].load(std::memory_order_relaxed)});
    }
    return out;
}

// RAII guard for a SYCL device scratch allocation.  On normal completion the
// caller calls release() and hands the pointer to an async host_task free
// chained on the final kernel.  If a submit throws before that hand-off, the
// guard drains the queue and frees the buffer, so scratch is never leaked on
// the exception path.
template <typename T>
class DeviceScratch {
public:
    DeviceScratch(T* ptr, sycl::queue& q) : ptr_(ptr), q_(q) {}
    ~DeviceScratch() {
        if (ptr_) {
            try { q_.wait(); } catch (...) {}
            sycl::free(ptr_, q_);
        }
    }
    DeviceScratch(const DeviceScratch&) = delete;
    DeviceScratch& operator=(const DeviceScratch&) = delete;
    T* get() const { return ptr_; }
    void release() { ptr_ = nullptr; }

private:
    T* ptr_;
    sycl::queue& q_;
};

// ---------------------------------------------------------------------------
// vec4 contiguous load/write-back: stride==1, no permutation,
// element_count % 4 == 0.
// ---------------------------------------------------------------------------
template<typename KVType>
class LoadGatherVec4Kernel;

template<typename KVType>
static sycl::event load_gather_contiguous_vec4(
    sycl::queue& q,
    const KVType* src,
    float* scratch,
    int64_t element_count,
    const std::vector<sycl::event>& deps)
{
    const int64_t num_groups = element_count / 4;
    const int64_t global_size = ((num_groups + WG_SIZE - 1) / WG_SIZE) * WG_SIZE;
    return q.submit([&](sycl::handler& cgh) {
        cgh.depends_on(deps);
        cgh.parallel_for<LoadGatherVec4Kernel<KVType>>(
            sycl::nd_range<1>(static_cast<size_t>(global_size), WG_SIZE),
            [=](sycl::nd_item<1> item) {
                const int64_t g = static_cast<int64_t>(item.get_global_id(0));
                if (g >= num_groups) return;
                auto src_mptr = sycl::address_space_cast<
                    sycl::access::address_space::global_space,
                    sycl::access::decorated::no>(src);
                auto dst_mptr = sycl::address_space_cast<
                    sycl::access::address_space::global_space,
                    sycl::access::decorated::no>(scratch);
                sycl::vec<KVType, 4> sv;
                sv.load(static_cast<size_t>(g), src_mptr);
                sv.template convert<float>().store(static_cast<size_t>(g), dst_mptr);
            });
    });
}

template<typename KVType>
class PrecondWritebackVec4Kernel;

template<typename KVType>
static sycl::event precond_writeback_contiguous_vec4(
    sycl::queue& q,
    const float* scratch,
    KVType* dst,
    int64_t element_count,
    const std::vector<sycl::event>& deps)
{
    const int64_t num_groups = element_count / 4;
    const int64_t global_size = ((num_groups + WG_SIZE - 1) / WG_SIZE) * WG_SIZE;
    return q.submit([&](sycl::handler& cgh) {
        cgh.depends_on(deps);
        cgh.parallel_for<PrecondWritebackVec4Kernel<KVType>>(
            sycl::nd_range<1>(static_cast<size_t>(global_size), WG_SIZE),
            [=](sycl::nd_item<1> item) {
                const int64_t g = static_cast<int64_t>(item.get_global_id(0));
                if (g >= num_groups) return;
                auto src_mptr = sycl::address_space_cast<
                    sycl::access::address_space::global_space,
                    sycl::access::decorated::no>(scratch);
                auto dst_mptr = sycl::address_space_cast<
                    sycl::access::address_space::global_space,
                    sycl::access::decorated::no>(dst);
                sycl::vec<float, 4> fv;
                fv.load(static_cast<size_t>(g), src_mptr);
                fv.template convert<KVType>().store(static_cast<size_t>(g), dst_mptr);
            });
    });
}

// ---------------------------------------------------------------------------
// Quantize kernel: one work-group per chunk
// Small chunks use SLM; large chunks use global scratch with multi-kernel
// Hadamard.
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// Global-memory Hadamard: one butterfly stage over all chunks per launch;
// log2(chunk_size) launches total.
// ---------------------------------------------------------------------------
class HadamardStageBatchedKernel;

static sycl::event hadamard_stage_global_batched(
    sycl::queue& q,
    float* base,             // scratch: num_chunks contiguous chunks of chunk_size
    int64_t chunk_size,      // n, power of two, same for every chunk
    int64_t num_chunks,
    int64_t h,                // butterfly half-stride for this stage
    const std::vector<sycl::event>& deps)
{
    const int64_t num_pairs = chunk_size / 2;
    const int64_t total_pairs = num_chunks * num_pairs;
    const int64_t global_size = ((total_pairs + WG_SIZE - 1) / WG_SIZE) * WG_SIZE;

    return q.submit([&](sycl::handler& cgh) {
        cgh.depends_on(deps);
        cgh.parallel_for<HadamardStageBatchedKernel>(
            sycl::nd_range<1>(static_cast<size_t>(global_size), WG_SIZE),
            [=](sycl::nd_item<1> item) {
                const int64_t gid = static_cast<int64_t>(item.get_global_id(0));
                if (gid >= total_pairs) return;
                const int64_t chunk_id = gid / num_pairs;
                const int64_t local_idx = gid % num_pairs;
                float* buf = base + chunk_id * chunk_size;
                const int64_t stride = h << 1;
                int64_t block = local_idx / h;
                int64_t off_in_block = local_idx % h;
                int64_t i = block * stride + off_in_block;
                float a = buf[i];
                float b = buf[i + h];
                buf[i]     = a + b;
                buf[i + h] = a - b;
            });
    });
}

// Vec4 variant for h >= 4 (contiguous on both sides).
class HadamardStageBatchedVec4Kernel;

static sycl::event hadamard_stage_global_batched_vec4(
    sycl::queue& q,
    float* base,
    int64_t chunk_size,
    int64_t num_chunks,
    int64_t h,                // butterfly half-stride; caller guarantees h >= 4
    const std::vector<sycl::event>& deps)
{
    const int64_t groups_per_h = h / 4;
    const int64_t groups_per_chunk = chunk_size / 8;  // (chunk_size/2)/4
    const int64_t total_groups = num_chunks * groups_per_chunk;
    const int64_t global_size = ((total_groups + WG_SIZE - 1) / WG_SIZE) * WG_SIZE;

    return q.submit([&](sycl::handler& cgh) {
        cgh.depends_on(deps);
        cgh.parallel_for<HadamardStageBatchedVec4Kernel>(
            sycl::nd_range<1>(static_cast<size_t>(global_size), WG_SIZE),
            [=](sycl::nd_item<1> item) {
                const int64_t gid = static_cast<int64_t>(item.get_global_id(0));
                if (gid >= total_groups) return;
                const int64_t chunk_id = gid / groups_per_chunk;
                const int64_t group_idx = gid % groups_per_chunk;
                float* buf = base + chunk_id * chunk_size;
                const int64_t stride = h << 1;
                const int64_t block = group_idx / groups_per_h;
                const int64_t group_in_block = group_idx % groups_per_h;
                const int64_t i = block * stride + group_in_block * 4;

                auto mptr = sycl::address_space_cast<
                    sycl::access::address_space::global_space,
                    sycl::access::decorated::no>(buf);
                const size_t vidx_a = static_cast<size_t>(i / 4);
                const size_t vidx_b = static_cast<size_t>((i + h) / 4);
                sycl::vec<float, 4> va, vb;
                va.load(vidx_a, mptr);
                vb.load(vidx_b, mptr);
                const sycl::vec<float, 4> sum = va + vb;
                const sycl::vec<float, 4> diff = va - vb;
                sum.store(vidx_a, mptr);
                diff.store(vidx_b, mptr);
            });
    });
}

// Fuses stages h=1..block_size/2 into one launch (pairs stay within a block
// when 2h <= block_size). Plain per-stage SLM loop.
class HadamardBlockLocalKernel;

static sycl::event hadamard_block_local_batched(
    sycl::queue& q,
    float* base,
    int64_t block_size,      // B, power of two, always >= WG_SIZE when > 1
    int64_t num_blocks,      // total blocks across all chunks
    const std::vector<sycl::event>& deps)
{
    return q.submit([&](sycl::handler& cgh) {
        cgh.depends_on(deps);
        auto local_block = sycl::local_accessor<float, 1>(sycl::range<1>(static_cast<size_t>(block_size)), cgh);
        cgh.parallel_for<HadamardBlockLocalKernel>(
            sycl::nd_range<1>(static_cast<size_t>(num_blocks) * WG_SIZE, WG_SIZE),
            [=](sycl::nd_item<1> item) {
                const int64_t block_id = static_cast<int64_t>(item.get_group(0));
                const int lid = static_cast<int>(item.get_local_id(0));
                const int wg_size = static_cast<int>(item.get_local_range(0));
                float* blk = base + block_id * block_size;
                float* local_buf = local_block.get_multi_ptr<sycl::access::decorated::no>().get_raw();

                for (int64_t i = lid; i < block_size; i += wg_size)
                    local_buf[i] = blk[i];
                sycl::group_barrier(item.get_group());

                for (int64_t h = 1; h < block_size; h <<= 1) {
                    const int64_t bfly_stride = h << 1;
                    for (int64_t p = lid; p < block_size / 2; p += wg_size) {
                        int64_t blk_idx = p / h;
                        int64_t off_in_block = p % h;
                        int64_t idx = blk_idx * bfly_stride + off_in_block;
                        float a = local_buf[idx];
                        float b = local_buf[idx + h];
                        local_buf[idx]     = a + b;
                        local_buf[idx + h] = a - b;
                    }
                    sycl::group_barrier(item.get_group());
                }

                for (int64_t i = lid; i < block_size; i += wg_size)
                    blk[i] = local_buf[i];
            });
    });
}

// Multiply buffer by a constant (vec4 body + scalar tail).
class ScaleKernelVec4;
class ScaleKernelTail;

static sycl::event scale_buffer(
    sycl::queue& q,
    float* buf,
    int64_t n,
    float factor,
    const std::vector<sycl::event>& deps)
{
    const int64_t num_groups = n / 4;
    const int64_t tail = n - num_groups * 4;

    sycl::event main_event;
    if (num_groups > 0) {
        const int64_t global_size = ((num_groups + WG_SIZE - 1) / WG_SIZE) * WG_SIZE;
        main_event = q.submit([&](sycl::handler& cgh) {
            cgh.depends_on(deps);
            cgh.parallel_for<ScaleKernelVec4>(
                sycl::nd_range<1>(static_cast<size_t>(global_size), WG_SIZE),
                [=](sycl::nd_item<1> item) {
                    const int64_t idx = static_cast<int64_t>(item.get_global_id(0));
                    if (idx >= num_groups) return;
                    auto mptr = sycl::address_space_cast<
                        sycl::access::address_space::global_space,
                        sycl::access::decorated::no>(buf);
                    const size_t vidx = static_cast<size_t>(idx);
                    sycl::vec<float, 4> v;
                    v.load(vidx, mptr);
                    v *= factor;
                    v.store(vidx, mptr);
                });
        });
    }

    if (tail == 0) {
        return main_event;
    }

    std::vector<sycl::event> tail_deps = deps;
    if (num_groups > 0) tail_deps.push_back(main_event);
    return q.submit([&](sycl::handler& cgh) {
        cgh.depends_on(tail_deps);
        cgh.parallel_for<ScaleKernelTail>(
            sycl::range<1>(static_cast<size_t>(tail)),
            [=](sycl::item<1> item) {
                const int64_t idx = num_groups * 4 + static_cast<int64_t>(item.get_id(0));
                buf[idx] *= factor;
            });
    });
}

// Virtual dense flat index -> address, for a dense tensor or paged Mamba state.
struct StateAddr {
    bool paged = false;
    int64_t single_layer_numel = 1;
    int64_t row_len = 1;
    int64_t rows_per_page = 1;
    int64_t page_stride = 0;
    int64_t base_off = 0;
    int64_t row_stride = 0;
    const uintptr_t* layer_ptrs = nullptr;
    const int64_t* block_ids = nullptr;
    int64_t num_blocks = 0;
    int64_t skip_blocks = 0;  // leading block slots a write must leave untouched
    int64_t rows_per_layer = 1;

    // Base address of dense row ``row_global`` (= f_total / row_len) of a paged state, for kernels whose quantization chunk is
    // exactly one state row: the layer / page / slot arithmetic runs once per row instead of once per element. A row's elements
    // are contiguous (element c is at base + c * sizeof(T)).
    char* row_base(int64_t row_global) const {
        const int64_t layer = row_global / rows_per_layer;
        const int64_t row = row_global - layer * rows_per_layer;
        const int64_t slot = row / rows_per_page;
        const int64_t rr = row - slot * rows_per_page;
        const int64_t block = block_ids[slot];
        if (block < 0 || block >= num_blocks) __builtin_trap();
        return reinterpret_cast<char*>(layer_ptrs[layer]) + block * page_stride + base_off + rr * row_stride;
    }

    // Whether the row lies in a skipped leading block (a write must leave it untouched).
    bool row_skipped(int64_t row_global) const {
        if (skip_blocks <= 0) return false;
        const int64_t row = row_global % rows_per_layer;
        return row / rows_per_page < skip_blocks;
    }

    // Address of virtual dense element ``f_total`` (reads, and writes that are
    // never skipped).
    template<typename T>
    T* ptr(T* dense, int64_t f_total) const {
        if (!paged) return dense + f_total;
        const int64_t layer = f_total / single_layer_numel;
        const int64_t f = f_total - layer * single_layer_numel;
        const int64_t row = f / row_len;
        const int64_t col = f - row * row_len;
        const int64_t slot = row / rows_per_page;
        const int64_t rr = row - slot * rows_per_page;
        const int64_t block = block_ids[slot];
        if (block < 0 || block >= num_blocks) __builtin_trap();
        char* base = reinterpret_cast<char*>(layer_ptrs[layer]) + block * page_stride +
                     base_off + rr * row_stride;
        return reinterpret_cast<T*>(base + col * static_cast<int64_t>(sizeof(T)));
    }

    // Like ptr(), for writes: ``nullptr`` for elements in a skipped leading block.
    template<typename T>
    T* wptr(T* dense, int64_t f_total) const {
        if (paged && skip_blocks > 0) {
            const int64_t layer = f_total / single_layer_numel;
            const int64_t row = (f_total - layer * single_layer_numel) / row_len;
            if (row / rows_per_page < skip_blocks) return nullptr;
        }
        return ptr(dense, f_total);
    }
};

StateAddr make_state_addr(const sycl_quantization_args& args, int64_t single_layer_numel) {
    StateAddr a;
    a.single_layer_numel = single_layer_numel;
    if (args.paged_state) {
        a.paged = true;
        a.row_len = args.paged_state_row_len;
        a.rows_per_page = args.paged_state_rows_per_page;
        a.page_stride = args.paged_state_page_stride_bytes;
        a.base_off = args.paged_state_base_off_bytes;
        a.row_stride = args.paged_state_row_stride_bytes;
        a.layer_ptrs = args.paged_layer_ptrs;
        a.block_ids = args.paged_block_ids;
        a.num_blocks = args.paged_num_blocks;
        a.skip_blocks = args.paged_skip_blocks;
        a.rows_per_layer = single_layer_numel / args.paged_state_row_len;
    }
    return a;
}

template<typename KVType, typename QType, bool Pack4Bit>
class QuantizeKernel;

template<typename KVType, typename QType, bool Pack4Bit>
class QuantizeKernelLarge;

template<typename KVType, typename QType, bool Pack4Bit>
class MinMaxPartialKernelLarge;

// Number of work-groups to split each chunk across in the large-chunk
// (global scratch) kernels. With few chunks (e.g. per_tensor: one chunk) a
// work-group-per-chunk launch leaves nearly the whole GPU idle, so split
// each chunk into `splits` equal slices. Returns 1 (legacy behaviour) when
// there are already enough chunks or the chunk doesn't divide evenly.
// Slices stay a multiple of 16 elements so every vector/packed path divides.
static int64_t large_kernel_splits(int64_t num_chunks, int64_t chunk_size) {
    constexpr int64_t kTargetGroups = 256;
    constexpr int64_t kMaxSplits = 128;
    constexpr int64_t kMinSlice = 4096;
    int64_t splits = 1;
    while (num_chunks * splits < kTargetGroups && splits < kMaxSplits &&
           chunk_size % (splits * 2 * 16) == 0 && chunk_size / (splits * 2) >= kMinSlice) {
        splits *= 2;
    }
    return splits;
}

// Single sub-group per_token quantize kernel (original form, see quantize_block_sycl_impl).
template<typename KVType, int E>
class QuantizeSgSingleKernel;

// Register/sub-group variant of the SLM quantize kernel (see quantize_block_sycl_impl).
template<typename KVType, int E, int S>
class QuantizeSgKernel;

// ... and of the SLM dequantize kernel (see dequantize_block_sycl_impl).
template<typename KVType, int E, int S>
class DequantizeSgKernel;

// Pack4Bit: write two 4-bit values per byte, chunk-contiguous layout
// (private to quantize/dequantize_kvcache_sycl; only instantiated with
// int8_t).
template<typename KVType, typename QType, bool Pack4Bit = false>
sycl::event quantize_block_sycl_impl(
    sycl::queue& q,
    const KVType* src,
    QType* dst,
    float* scales_out,
    float* zps_out,
    int64_t element_count,
    const sycl_quantization_args& args,
    const std::vector<sycl::event>& deps)
{
    static_assert(!Pack4Bit || std::is_same_v<QType, int8_t>,
                  "Pack4Bit is only valid for QType=int8_t");

    int64_t chunks_per_layer = 1;
    if (args.scaling_method == "per_token") {
        chunks_per_layer = static_cast<int64_t>(args.blocks_num) * args.block_size;
    } else if (args.scaling_method == "per_channel") {
        chunks_per_layer = args.head_dim;
    }

    const int64_t num_layers = args.num_layers > 0 ? args.num_layers : 1;
    const int64_t num_chunks = num_layers * chunks_per_layer;
    const int64_t chunk_size = element_count / num_chunks;
    // Per-layer element count; for per_channel, chunk_id/stride is the layer and
    // chunk_id%stride the channel.
    const int64_t single_layer_numel = element_count / num_layers;
    const bool is_per_channel = (args.scaling_method == "per_channel");
    const int64_t stride = is_per_channel ? args.head_dim : 1;

    // Fused-source addressing (SLM path only; quantize_kvcache_sycl routes
    // fused calls that can't take the SLM path through a split gather first).
    const bool fused_src = args.fused_src_head_num > 0;
    const bool paged_src = fused_src && args.paged_layer_ptrs != nullptr;
    const bool paged_state = args.paged_state;
    const StateAddr state_addr = make_state_addr(args, single_layer_numel);
    // one quantization chunk == one state row (per_token ssm / conv rows): row-wise paged addressing
    const bool state_row_fast = paged_state && !is_per_channel && chunk_size == args.paged_state_row_len && state_row_fast_enabled();
    const uintptr_t* paged_layer_ptrs = args.paged_layer_ptrs;
    const int64_t* paged_block_ids = args.paged_block_ids;
    const int64_t paged_block_size = args.paged_block_size > 0 ? args.paged_block_size : 1;
    const int64_t paged_block_stride = args.paged_block_stride;
    const int64_t paged_num_blocks = args.paged_num_blocks;
    const int64_t f_head_num = fused_src ? args.fused_src_head_num : 1;
    const int64_t f_head_dim = args.head_dim;
    const int64_t f_hidden = f_head_num * f_head_dim;
    const int64_t f_tokens = fused_src ? single_layer_numel / f_head_dim : 0;
    const int64_t src_stride = fused_src ? (is_per_channel ? f_hidden : 1) : stride;

    const int qbit = args.qbit;
    const bool asym = args.asym;
    const bool rh = args.rh;
    // Large-chunk path: forward gather.
    const int32_t* perm = args.perm;
    const float* signs = args.signs;
    // SLM path: inverse-permutation scatter.
    const int32_t* inv_perm = args.inv_perm;
    const float* signs_reordered = args.signs_reordered;

    const int64_t qmax_int = (1 << (qbit - 1)) - 1;
    const int64_t qmin_int = -(1 << (qbit - 1));
    const float qmax_float = static_cast<float>(qmax_int);
    const float qmin_float = static_cast<float>(qmin_int);
    const float inv_sqrt_n = 1.0f / std::sqrt(static_cast<float>(chunk_size));

    const bool profiling = quant_profile_is_enabled();
    const int64_t max_slm_chunk = get_max_slm_chunk(q);
    const bool use_local_mem = !profiling && (chunk_size <= max_slm_chunk);

    if (!use_local_mem && profiling) {
        std::fprintf(stderr,
                      "[kvweave-quant] chunk_size=%lld exceeds detected SLM capacity "
                      "(max_slm_chunk=%lld); quantize falling back to the global-memory "
                      "scratch path\n",
                      static_cast<long long>(chunk_size), static_cast<long long>(max_slm_chunk));
    }

    if constexpr (Pack4Bit) {
        // Row-contiguous (per_token / per_tensor-in-SLM) chunks of 64..1024 elements use the original single
        // sub-group kernel below, kept separate from the per_channel / multi-sub-group kernel: sharing one
        // kernel body raised its register spills from 2 KB to 9 KB and made per_token quantize ~25% slower.
        if (use_local_mem && !is_per_channel && sg_quantize_enabled() && sg_quantize_chunk_ok(chunk_size)
            && device_supports_sub_group_32(q)) {
            auto launch_sg = [&](auto e_tag) -> sycl::event {
                constexpr int E = decltype(e_tag)::value;
                constexpr int PB = E / 2;  // packed bytes per lane
                return q.submit([&](sycl::handler& cgh) {
                    cgh.depends_on(deps);
                    cgh.parallel_for<QuantizeSgSingleKernel<KVType, E>>(
                        sycl::nd_range<1>(static_cast<size_t>(num_chunks) * kSgLanes, kSgLanes),
                        [=](sycl::nd_item<1> item) [[sycl::reqd_sub_group_size(32)]] {
                            const int chunk_id = static_cast<int>(item.get_group(0));
                            auto sg = item.get_sub_group();
                            const int lane = static_cast<int>(sg.get_local_id()[0]);

                            // Addressing: identical to the SLM kernel (per_token => stride 1).
                            int64_t src_offset = static_cast<int64_t>(chunk_id) * chunk_size;
                            const KVType* srcp = src;
                            if (fused_src) {
                                const int64_t unit = chunk_id / chunks_per_layer;
                                const int64_t in_unit = chunk_id % chunks_per_layer;
                                if (paged_src) {
                                    const int64_t layer = unit / f_head_num;
                                    const int64_t head = unit % f_head_num;
                                    const int64_t block_slot = in_unit / paged_block_size;
                                    const int64_t block = paged_block_ids[block_slot];
                                    if (block < 0 || block >= paged_num_blocks) __builtin_trap();
                                    srcp = reinterpret_cast<const KVType*>(paged_layer_ptrs[layer])
                                        + block * paged_block_stride
                                        + (in_unit % paged_block_size) * f_hidden
                                        + head * f_head_dim;
                                    src_offset = 0;
                                } else {
                                    src_offset = (unit / f_head_num) * f_tokens * f_hidden
                                        + (unit % f_head_num) * f_head_dim
                                        + (is_per_channel ? in_unit : in_unit * f_hidden);
                                }
                            }

                            const char* st_row = state_row_fast ? state_addr.row_base(chunk_id) : nullptr;
                            // Gather-load this lane's E logical elements k = lane * E + j.
                            float x[E];
                            if (!paged_state && src_stride == 1 && !(rh && perm)) {
                                // Contiguous slice of the row: one wide load per lane.
                                sg_load_lane_row<KVType, E>(srcp + src_offset + static_cast<int64_t>(lane) * E, x);
                                if (rh && signs) {
                                    #pragma unroll
                                    for (int j = 0; j < E; ++j) x[j] *= signs[static_cast<int64_t>(lane) * E + j];
                                }
                            } else {
                                #pragma unroll
                                for (int j = 0; j < E; ++j) {
                                    const int64_t k = static_cast<int64_t>(lane) * E + j;
                                    const int64_t m = (rh && perm) ? static_cast<int64_t>(perm[k]) : k;
                                    float v;
                                    if (paged_state) {
                                        v = state_row_fast
                                            ? static_cast<float>(reinterpret_cast<const KVType*>(st_row)[m])
                                            : static_cast<float>(*state_addr.ptr(src, m * src_stride + src_offset));
                                    } else {
                                        v = static_cast<float>(srcp[m * src_stride + src_offset]);
                                    }
                                    if (rh && signs) v *= signs[k];
                                    x[j] = v;
                                }
                            }

                            float lmin = std::numeric_limits<float>::max();
                            float lmax = std::numeric_limits<float>::lowest();
                            if (rh) {
                                // Stages over the register-index bits (lowest bits first).
                                #pragma unroll
                                for (int h = 1; h < E; h <<= 1) {
                                    #pragma unroll
                                    for (int j = 0; j < E; ++j) {
                                        if ((j & h) == 0) {
                                            const float a = x[j], b = x[j | h];
                                            x[j] = a + b;
                                            x[j | h] = a - b;
                                        }
                                    }
                                }
                                // Stages over the lane-index bits: the lane with the bit clear
                                // holds `a`, the lane with it set holds `b`; new a = a + b,
                                // new b = a - b (operand order as in the SLM butterflies).
                                #pragma unroll
                                for (int mask = 1; mask < kSgLanes; mask <<= 1) {
                                    const bool upper = (lane & mask) != 0;
                                    #pragma unroll
                                    for (int j = 0; j < E; ++j) {
                                        const float u = sycl::permute_group_by_xor(sg, x[j], static_cast<uint32_t>(mask));
                                        x[j] = upper ? (u - x[j]) : (x[j] + u);
                                    }
                                }
                                #pragma unroll
                                for (int j = 0; j < E; ++j) {
                                    x[j] *= inv_sqrt_n;
                                    lmin = sycl::fmin(lmin, x[j]);
                                    lmax = sycl::fmax(lmax, x[j]);
                                }
                            } else {
                                #pragma unroll
                                for (int j = 0; j < E; ++j) {
                                    lmin = sycl::fmin(lmin, x[j]);
                                    lmax = sycl::fmax(lmax, x[j]);
                                }
                            }
                            const float min_val = sycl::reduce_over_group(sg, lmin, sycl::minimum<float>());
                            const float max_val = sycl::reduce_over_group(sg, lmax, sycl::maximum<float>());

                            float scale, zeropoint = 0.0f;
                            if (asym) {
                                scale = (max_val - min_val) / (qmax_float - qmin_float);
                                zeropoint = min_val - qmin_float * scale;
                            } else {
                                scale = sycl::fmax(sycl::fabs(min_val), sycl::fabs(max_val)) / qmax_float;
                            }
                            if (lane == 0) {
                                scales_out[chunk_id] = scale;
                                zps_out[chunk_id] = zeropoint;
                            }
                            const float inv_scale = (scale != 0.0f) ? (1.0f / scale) : 0.0f;

                            // Quantize and pack two adjacent logical elements per byte.
                            uint8_t pk[PB];
                            #pragma unroll
                            for (int t = 0; t < PB; ++t) {
                                const float q0 = sycl::clamp(sycl::round((x[2 * t] - zeropoint) * inv_scale), qmin_float, qmax_float);
                                const float q1 = sycl::clamp(sycl::round((x[2 * t + 1] - zeropoint) * inv_scale), qmin_float, qmax_float);
                                const uint8_t lo = static_cast<uint8_t>(static_cast<int8_t>(static_cast<int>(q0))) & 0x0F;
                                const uint8_t hi = static_cast<uint8_t>(static_cast<int8_t>(static_cast<int>(q1))) & 0x0F;
                                pk[t] = static_cast<uint8_t>(lo | (hi << 4));
                            }
                            uint8_t* out_bytes = reinterpret_cast<uint8_t*>(dst)
                                + static_cast<int64_t>(chunk_id) * (chunk_size / 2) + lane * PB;
                            #pragma unroll
                            for (int t = 0; t < PB; ++t) out_bytes[t] = pk[t];
                        });
                });
            };
            switch (chunk_size / kSgLanes) {
                case 2:  return launch_sg(std::integral_constant<int, 2>{});
                case 4:  return launch_sg(std::integral_constant<int, 4>{});
                case 8:  return launch_sg(std::integral_constant<int, 8>{});
                case 16: return launch_sg(std::integral_constant<int, 16>{});
                default: return launch_sg(std::integral_constant<int, 32>{});
            }
        }
        // Multi-sub-group variant for row-contiguous rh chunks of 2048..8192 elements (per_channel rh is rotated
        // into an fp32 scratch by quantize_kvcache_sycl and reaches this function with rh off).
        const bool sg_multi = use_local_mem && rh && !is_per_channel && sg_quantize_enabled() && sg_multi_enabled()
            && sg_multi_chunk_ok(chunk_size);
        if (sg_multi && device_supports_sub_group_32(q)) {
            auto launch_sg = [&](auto e_tag, auto s_tag) -> sycl::event {
                constexpr int E = decltype(e_tag)::value;
                constexpr int S = decltype(s_tag)::value;  // sub-groups per work-group
                constexpr int PB = E / 2;  // packed bytes per lane
                return q.submit([&](sycl::handler& cgh) {
                    cgh.depends_on(deps);
                    // Cross-sub-group exchange / min-max partials (S > 1 only).
                    auto exchange = make_sg_local<S>(cgh, static_cast<size_t>(E) * S * kSgLanes);
                    auto red_mem = make_sg_local<S>(cgh, 2 * S);
                    cgh.parallel_for<QuantizeSgKernel<KVType, E, S>>(
                        sycl::nd_range<1>(static_cast<size_t>(num_chunks) * S * kSgLanes, S * kSgLanes),
                        [=](sycl::nd_item<1> item) [[sycl::reqd_sub_group_size(32)]] {
                            auto sg = item.get_sub_group();
                            const int chunk_id = static_cast<int>(item.get_group(0));
                            const int lane = static_cast<int>(sg.get_local_id()[0]);
                            const int sgi = S > 1 ? static_cast<int>(sg.get_group_id()[0]) : 0;
                            // First logical element owned by this lane.
                            const int64_t k0 = static_cast<int64_t>(sgi) * (kSgLanes * E) + static_cast<int64_t>(lane) * E;

                            // Addressing: identical to the SLM kernel.
                            int64_t src_offset = static_cast<int64_t>(chunk_id) * chunk_size;
                            const KVType* srcp = src;
                            if (fused_src) {
                                const int64_t unit = chunk_id / chunks_per_layer;
                                const int64_t in_unit = chunk_id % chunks_per_layer;
                                if (paged_src) {
                                    const int64_t layer = unit / f_head_num;
                                    const int64_t head = unit % f_head_num;
                                    const int64_t block_slot = in_unit / paged_block_size;
                                    const int64_t block = paged_block_ids[block_slot];
                                    if (block < 0 || block >= paged_num_blocks) __builtin_trap();
                                    srcp = reinterpret_cast<const KVType*>(paged_layer_ptrs[layer])
                                        + block * paged_block_stride
                                        + (in_unit % paged_block_size) * f_hidden
                                        + head * f_head_dim;
                                    src_offset = 0;
                                } else {
                                    src_offset = (unit / f_head_num) * f_tokens * f_hidden
                                        + (unit % f_head_num) * f_head_dim
                                        + in_unit * f_hidden;
                                }
                            }

                            // Gather-load this lane's E logical elements k = lane * E + j.
                            float x[E];
                            if (!paged_state && src_stride == 1 && !(rh && perm)) {
                                // Contiguous slice of the row: one wide load per lane.
                                sg_load_lane_row<KVType, E>(srcp + src_offset + k0, x);
                                if (rh && signs) {
                                    #pragma unroll
                                    for (int j = 0; j < E; ++j) x[j] *= signs[k0 + j];
                                }
                            } else {
                                #pragma unroll
                                for (int j = 0; j < E; ++j) {
                                    const int64_t k = k0 + j;
                                    const int64_t m = (rh && perm) ? static_cast<int64_t>(perm[k]) : k;
                                    float v;
                                    if (paged_state) {
                                        v = static_cast<float>(*state_addr.ptr(src, m * src_stride + src_offset));
                                    } else {
                                        v = static_cast<float>(srcp[m * src_stride + src_offset]);
                                    }
                                    if (rh && signs) v *= signs[k];
                                    x[j] = v;
                                }
                            }

                            float lmin = std::numeric_limits<float>::max();
                            float lmax = std::numeric_limits<float>::lowest();
                            if (rh) {
                                // Stages over the register-index bits (lowest bits first).
                                #pragma unroll
                                for (int h = 1; h < E; h <<= 1) {
                                    #pragma unroll
                                    for (int j = 0; j < E; ++j) {
                                        if ((j & h) == 0) {
                                            const float a = x[j], b = x[j | h];
                                            x[j] = a + b;
                                            x[j | h] = a - b;
                                        }
                                    }
                                }
                                // Stages over the lane-index bits: the lane with the bit clear
                                // holds `a`, the lane with it set holds `b`; new a = a + b,
                                // new b = a - b (operand order as in the SLM butterflies).
                                #pragma unroll
                                for (int mask = 1; mask < kSgLanes; mask <<= 1) {
                                    const bool upper = (lane & mask) != 0;
                                    #pragma unroll
                                    for (int j = 0; j < E; ++j) {
                                        const float u = sycl::permute_group_by_xor(sg, x[j], static_cast<uint32_t>(mask));
                                        x[j] = upper ? (u - x[j]) : (x[j] + u);
                                    }
                                }
                                if constexpr (S > 1) {
                                    sg_cross_subgroup_hadamard<E, S>(
                                        item, exchange.template get_multi_ptr<sycl::access::decorated::no>().get_raw(), x, sgi, lane);
                                }
                                #pragma unroll
                                for (int j = 0; j < E; ++j) {
                                    x[j] *= inv_sqrt_n;
                                    lmin = sycl::fmin(lmin, x[j]);
                                    lmax = sycl::fmax(lmax, x[j]);
                                }
                            } else {
                                #pragma unroll
                                for (int j = 0; j < E; ++j) {
                                    lmin = sycl::fmin(lmin, x[j]);
                                    lmax = sycl::fmax(lmax, x[j]);
                                }
                            }
                            float min_val = sycl::reduce_over_group(sg, lmin, sycl::minimum<float>());
                            float max_val = sycl::reduce_over_group(sg, lmax, sycl::maximum<float>());
                            if constexpr (S > 1) {
                                float* red = red_mem.template get_multi_ptr<sycl::access::decorated::no>().get_raw();
                                if (lane == 0) {
                                    red[sgi] = min_val;
                                    red[S + sgi] = max_val;
                                }
                                sycl::group_barrier(item.get_group());
                                #pragma unroll
                                for (int u = 0; u < S; ++u) {
                                    min_val = sycl::fmin(min_val, red[u]);
                                    max_val = sycl::fmax(max_val, red[S + u]);
                                }
                            }

                            float scale, zeropoint = 0.0f;
                            if (asym) {
                                scale = (max_val - min_val) / (qmax_float - qmin_float);
                                zeropoint = min_val - qmin_float * scale;
                            } else {
                                scale = sycl::fmax(sycl::fabs(min_val), sycl::fabs(max_val)) / qmax_float;
                            }
                            if (lane == 0 && sgi == 0) {
                                scales_out[chunk_id] = scale;
                                zps_out[chunk_id] = zeropoint;
                            }
                            const float inv_scale = (scale != 0.0f) ? (1.0f / scale) : 0.0f;

                            // Quantize and pack two adjacent logical elements per byte.
                            uint8_t pk[PB];
                            #pragma unroll
                            for (int t = 0; t < PB; ++t) {
                                const float q0 = sycl::clamp(sycl::round((x[2 * t] - zeropoint) * inv_scale), qmin_float, qmax_float);
                                const float q1 = sycl::clamp(sycl::round((x[2 * t + 1] - zeropoint) * inv_scale), qmin_float, qmax_float);
                                const uint8_t lo = static_cast<uint8_t>(static_cast<int8_t>(static_cast<int>(q0))) & 0x0F;
                                const uint8_t hi = static_cast<uint8_t>(static_cast<int8_t>(static_cast<int>(q1))) & 0x0F;
                                pk[t] = static_cast<uint8_t>(lo | (hi << 4));
                            }
                            uint8_t* out_bytes = reinterpret_cast<uint8_t*>(dst)
                                + static_cast<int64_t>(chunk_id) * (chunk_size / 2) + k0 / 2;
                            #pragma unroll
                            for (int t = 0; t < PB; ++t) out_bytes[t] = pk[t];
                        });
                });
            };
            using std::integral_constant;
            switch (chunk_size) {
                case 2048: return launch_sg(integral_constant<int, 32>{}, integral_constant<int, 2>{});
                case 4096: return launch_sg(integral_constant<int, 32>{}, integral_constant<int, 4>{});
                case 8192: return launch_sg(integral_constant<int, 32>{}, integral_constant<int, 8>{});
                default: break;
            }
        }
    }

    if (use_local_mem) {
        // Small-chunk path: local memory for data + Hadamard
        const int64_t rounds_L = rh ? compute_log4_rounds(chunk_size) : -1;
        const bool use_transpose_scheme = rounds_L >= 1;
        const size_t slm_wg = slm_work_group_size(is_per_channel, chunk_size, rh, SlmDirection::Quantize);
        return q.submit([&](sycl::handler& cgh) {
            cgh.depends_on(deps);
            auto local_data = sycl::local_accessor<float, 1>(sycl::range<1>(static_cast<size_t>(chunk_size)), cgh);
            auto reduce_mem = sycl::local_accessor<float, 1>(sycl::range<1>(2 * slm_wg), cgh);
            auto local_scratch = sycl::local_accessor<float, 1>(
                sycl::range<1>(static_cast<size_t>(use_transpose_scheme ? chunk_size : 1)), cgh);

            cgh.parallel_for<QuantizeKernel<KVType, QType, Pack4Bit>>(
                sycl::nd_range<1>(static_cast<size_t>(num_chunks) * slm_wg, slm_wg),
                [=](sycl::nd_item<1> item) {
                    const int chunk_id = static_cast<int>(item.get_group(0));
                    const int lid = static_cast<int>(item.get_local_id(0));
                    const int wg_size = static_cast<int>(item.get_local_range(0));
                    float* local_buf = local_data.get_multi_ptr<sycl::access::decorated::no>().get_raw();
                    float* red_buf = reduce_mem.get_multi_ptr<sycl::access::decorated::no>().get_raw();

                    const int64_t offset = is_per_channel
                        ? (chunk_id / stride) * single_layer_numel + (chunk_id % stride)
                        : chunk_id * chunk_size;
                    int64_t src_offset = offset;
                    const KVType* srcp = src;
                    const KVType* pc_column = nullptr;  // paged per_channel column base
                    if (fused_src) {
                        const int64_t unit = chunk_id / chunks_per_layer;
                        const int64_t in_unit = chunk_id % chunks_per_layer;
                        if (paged_src && is_per_channel) {
                            pc_column = reinterpret_cast<const KVType*>(paged_layer_ptrs[unit / f_head_num])
                                + (unit % f_head_num) * f_head_dim + in_unit;
                        } else if (paged_src) {
                            // per_token: one work-group == one (layer, head, token) row.
                            const int64_t layer = unit / f_head_num;
                            const int64_t head = unit % f_head_num;
                            const int64_t block_slot = in_unit / paged_block_size;
                            const int64_t block = paged_block_ids[block_slot];
                            if (block < 0 || block >= paged_num_blocks) __builtin_trap();
                            srcp = reinterpret_cast<const KVType*>(paged_layer_ptrs[layer])
                                + block * paged_block_stride
                                + (in_unit % paged_block_size) * f_hidden
                                + head * f_head_dim;
                            src_offset = 0;
                        } else {
                            src_offset = (unit / f_head_num) * f_tokens * f_hidden
                                + (unit % f_head_num) * f_head_dim
                                + (is_per_channel ? in_unit : in_unit * f_hidden);
                        }
                    }

                    // Load into local memory with optional precond. Iterate
                    // over `m`, src's physical/natural index, so the HBM read
                    // stays sequential; push the permutation indirection onto
                    // the local_buf (SLM) write instead, via inv_perm[m] =
                    // the logical slot that physical position m belongs to.
                    if (paged_state) {
                        // Virtual dense element -> paged KV address (StateAddr).
                        for (int64_t m = lid; m < chunk_size; m += wg_size) {
                            // Paged state is never preconditioned (rh is rejected for it).
                            local_buf[m] = static_cast<float>(*state_addr.ptr(src, m * src_stride + src_offset));
                        }
                    } else if (pc_column != nullptr) {
                        // Paged per_channel column: token m resolves its block through the id table.
                        for (int64_t m = lid; m < chunk_size; m += wg_size) {
                            // No precond: per_channel rh reaches this kernel already rotated, from a dense scratch.
                            local_buf[m] = static_cast<float>(*paged_column_ptr<KVType>(
                                pc_column, paged_block_ids, paged_block_size, paged_block_stride,
                                paged_num_blocks, f_hidden, m));
                        }
                    } else if (rh && (inv_perm || signs_reordered)) {
                        for (int64_t m = lid; m < chunk_size; m += wg_size) {
                            float v = static_cast<float>(srcp[m * src_stride + src_offset]);
                            if (signs_reordered) v *= signs_reordered[m];
                            int64_t k = inv_perm ? static_cast<int64_t>(inv_perm[m]) : m;
                            local_buf[k] = v;
                        }
                    } else if constexpr (kv_has_vec4_v<KVType>) {
                        // vec4 load when stride==1 (no vec for bfloat16).
                        if (src_stride == 1 && (!fused_src || chunk_size % 4 == 0)) {
                            const int64_t num_vec_groups = chunk_size / 4;
                            auto src_mptr = sycl::address_space_cast<
                                sycl::access::address_space::global_space,
                                sycl::access::decorated::no>(srcp + src_offset);
                            auto local_mptr = sycl::address_space_cast<
                                sycl::access::address_space::local_space,
                                sycl::access::decorated::no>(local_buf);
                            for (int64_t g = lid; g < num_vec_groups; g += wg_size) {
                                sycl::vec<KVType, 4> sv;
                                sv.load(static_cast<size_t>(g), src_mptr);
                                sv.template convert<float>().store(static_cast<size_t>(g), local_mptr);
                            }
                        } else {
                            for (int64_t i = lid; i < chunk_size; i += wg_size) {
                                local_buf[i] = static_cast<float>(srcp[i * src_stride + src_offset]);
                            }
                        }
                    } else {
                        for (int64_t i = lid; i < chunk_size; i += wg_size) {
                            local_buf[i] = static_cast<float>(srcp[i * src_stride + src_offset]);
                        }
                    }
                    sycl::group_barrier(item.get_group());

                    // Min/max accumulators, populated below either by the
                    // fused Hadamard-normalize pass (rh) or a plain scan
                    // (!rh); reduced via subgroup shuffle further down.
                    float lmin = std::numeric_limits<float>::max();
                    float lmax = std::numeric_limits<float>::lowest();

                    // Hadamard transform
                    if (rh) {
                        if (rounds_L >= 1) {
                            // Radix-4: per round, stages h=1,2 in registers, then an SLM transpose
                            // (ping-pong via scratch_buf) rotates the next base-4 digit.
                            constexpr int64_t kR = 4;
                            const int64_t num_groups = chunk_size / kR;
                            float* scratch_buf = local_scratch.get_multi_ptr<sycl::access::decorated::no>().get_raw();

                            for (int64_t round = 0; round < rounds_L; ++round) {
                                for (int64_t g = lid; g < num_groups; g += wg_size) {
                                    const int64_t base = g * kR;
                                    const float r0 = local_buf[base + 0];
                                    const float r1 = local_buf[base + 1];
                                    const float r2 = local_buf[base + 2];
                                    const float r3 = local_buf[base + 3];
                                    const float a0 = r0 + r1, a1 = r0 - r1;
                                    const float a2 = r2 + r3, a3 = r2 - r3;
                                    local_buf[base + 0] = a0 + a2;
                                    local_buf[base + 1] = a1 + a3;
                                    local_buf[base + 2] = a0 - a2;
                                    local_buf[base + 3] = a1 - a3;
                                }
                                sycl::group_barrier(item.get_group());

                                if (round + 1 < rounds_L) {
                                    // Swap the base-4 digit at position 0
                                    // with the digit at position (round+1),
                                    // so that digit becomes fast/contiguous
                                    // for the next round.
                                    const int shift1 = static_cast<int>((round + 1) * 2);
                                    for (int64_t a = lid; a < chunk_size; a += wg_size) {
                                        const int64_t d0 = a & 0x3LL;
                                        const int64_t d1 = (a >> shift1) & 0x3LL;
                                        const int64_t new_a = (a & ~0x3LL & ~(0x3LL << shift1)) | d1 | (d0 << shift1);
                                        scratch_buf[new_a] = local_buf[a];
                                    }
                                    sycl::group_barrier(item.get_group());
                                    float* tmp = local_buf;
                                    local_buf = scratch_buf;
                                    scratch_buf = tmp;
                                }
                            }

                            // Final un-transpose; write into the buffer that is not local_buf to avoid
                            // aliasing.
                            {
                                const int top_shift = static_cast<int>((rounds_L - 1) * 2);
                                for (int64_t a = lid; a < chunk_size; a += wg_size) {
                                    const int64_t bottom = a & 0x3LL;
                                    const int64_t rest = a >> 2;
                                    const int64_t n = rest | (bottom << top_shift);
                                    scratch_buf[n] = local_buf[a];
                                }
                                sycl::group_barrier(item.get_group());
                                local_buf = scratch_buf;
                            }
                        } else {
                            // chunk_size is a power of two here (Hadamard invariant), so
                            // every stride h is too: index with 32-bit shifts/masks rather
                            // than a 64-bit div/mod per butterfly (the latter dominated the
                            // transform for non-power-of-4 sizes such as 128 and 512).
                            const int n_half = static_cast<int>(chunk_size / 2);
                            for (int lg = 0; (int64_t(1) << lg) < chunk_size; ++lg) {
                                const int h = 1 << lg;
                                const int hmask = h - 1;
                                for (int base = lid; base < n_half; base += wg_size) {
                                    const int idx = ((base >> lg) << (lg + 1)) + (base & hmask);
                                    float a = local_buf[idx];
                                    float b = local_buf[idx + h];
                                    local_buf[idx]     = a + b;
                                    local_buf[idx + h] = a - b;
                                }
                                sycl::group_barrier(item.get_group());
                            }
                        }
                        // Normalize and accumulate min/max in one pass; no extra barrier needed
                        // (each lane reads only its own writes).
                        if (chunk_size % 4 == 0) {
                            sycl::vec<float, 4> vmin(std::numeric_limits<float>::max());
                            sycl::vec<float, 4> vmax(std::numeric_limits<float>::lowest());
                            auto local_mptr = sycl::address_space_cast<
                                sycl::access::address_space::local_space,
                                sycl::access::decorated::no>(local_buf);
                            const int64_t num_vec_groups = chunk_size / 4;
                            for (int64_t g = lid; g < num_vec_groups; g += wg_size) {
                                sycl::vec<float, 4> v;
                                v.load(static_cast<size_t>(g), local_mptr);
                                v *= inv_sqrt_n;
                                v.store(static_cast<size_t>(g), local_mptr);
                                vmin = sycl::fmin(vmin, v);
                                vmax = sycl::fmax(vmax, v);
                            }
                            lmin = sycl::fmin(sycl::fmin(vmin[0], vmin[1]), sycl::fmin(vmin[2], vmin[3]));
                            lmax = sycl::fmax(sycl::fmax(vmax[0], vmax[1]), sycl::fmax(vmax[2], vmax[3]));
                        } else {
                            for (int64_t i = lid; i < chunk_size; i += wg_size) {
                                float v = local_buf[i] * inv_sqrt_n;
                                local_buf[i] = v;
                                lmin = sycl::fmin(lmin, v);
                                lmax = sycl::fmax(lmax, v);
                            }
                        }
                    } else {
                        if (chunk_size % 4 == 0) {
                            sycl::vec<float, 4> vmin(std::numeric_limits<float>::max());
                            sycl::vec<float, 4> vmax(std::numeric_limits<float>::lowest());
                            auto local_mptr = sycl::address_space_cast<
                                sycl::access::address_space::local_space,
                                sycl::access::decorated::no>(local_buf);
                            const int64_t num_vec_groups = chunk_size / 4;
                            for (int64_t g = lid; g < num_vec_groups; g += wg_size) {
                                sycl::vec<float, 4> v;
                                v.load(static_cast<size_t>(g), local_mptr);
                                vmin = sycl::fmin(vmin, v);
                                vmax = sycl::fmax(vmax, v);
                            }
                            lmin = sycl::fmin(sycl::fmin(vmin[0], vmin[1]), sycl::fmin(vmin[2], vmin[3]));
                            lmax = sycl::fmax(sycl::fmax(vmax[0], vmax[1]), sycl::fmax(vmax[2], vmax[3]));
                        } else {
                            for (int64_t i = lid; i < chunk_size; i += wg_size) {
                                float v = local_buf[i];
                                lmin = sycl::fmin(lmin, v);
                                lmax = sycl::fmax(lmax, v);
                            }
                        }
                    }

                    // Subgroup shuffle reduce, then combine per-subgroup partials via SLM.
                    auto sg = item.get_sub_group();
                    const int sg_id = static_cast<int>(sg.get_group_id()[0]);
                    const int sg_lid = static_cast<int>(sg.get_local_id()[0]);
                    const int num_sg = static_cast<int>(sg.get_group_range()[0]);
                    lmin = sycl::reduce_over_group(sg, lmin, sycl::minimum<float>());
                    lmax = sycl::reduce_over_group(sg, lmax, sycl::maximum<float>());
                    if (sg_lid == 0) {
                        red_buf[sg_id] = lmin;
                        red_buf[wg_size + sg_id] = lmax;
                    }
                    // Barrier: publish local_buf and subgroup partials.
                    sycl::group_barrier(item.get_group());

                    // Compute scale
                    float scale = 0.0f, zeropoint = 0.0f;
                    if (lid == 0) {
                        float min_val = red_buf[0], max_val = red_buf[wg_size];
                        for (int s = 1; s < num_sg; ++s) {
                            min_val = sycl::fmin(min_val, red_buf[s]);
                            max_val = sycl::fmax(max_val, red_buf[wg_size + s]);
                        }
                        if (asym) {
                            scale = (max_val - min_val) / (qmax_float - qmin_float);
                            zeropoint = min_val - qmin_float * scale;
                        } else {
                            scale = sycl::fmax(sycl::fabs(min_val), sycl::fabs(max_val)) / qmax_float;
                        }
                        red_buf[0] = scale;
                        red_buf[1] = zeropoint;
                        scales_out[chunk_id] = scale;
                        zps_out[chunk_id] = zeropoint;
                    }
                    sycl::group_barrier(item.get_group());
                    scale = red_buf[0];
                    zeropoint = red_buf[1];
                    float inv_scale = (scale != 0.0f) ? (1.0f / scale) : 0.0f;

                    // Quantize
                    if constexpr (Pack4Bit) {
                        // Fused int4 packing: chunk-contiguous layout (chunk_size is even).
                        const int64_t packed_chunk_size = chunk_size / 2;
                        QType* packed_dst = dst + static_cast<int64_t>(chunk_id) * packed_chunk_size;
                        if (packed_chunk_size % 4 == 0) {
                            // Vec8 batch: 4 packed bytes (8 logical elements)
                            // per work-item. packed_chunk_size = chunk_size/2
                            // is a multiple of 4 whenever chunk_size is a
                            // power of two >= 8 (always true in practice).
                            const int64_t num_groups = packed_chunk_size / 4;
                            auto local_mptr = sycl::address_space_cast<
                                sycl::access::address_space::local_space,
                                sycl::access::decorated::no>(local_buf);
                            auto packed_mptr = sycl::address_space_cast<
                                sycl::access::address_space::global_space,
                                sycl::access::decorated::no>(packed_dst);
                            for (int64_t g = lid; g < num_groups; g += wg_size) {
                                sycl::vec<float, 8> v;
                                v.load(static_cast<size_t>(g), local_mptr);
                                sycl::vec<float, 8> qf = sycl::clamp(
                                    sycl::round((v - sycl::vec<float, 8>(zeropoint)) * inv_scale),
                                    sycl::vec<float, 8>(qmin_float), sycl::vec<float, 8>(qmax_float));
                                sycl::vec<int8_t, 4> packed;
                                for (int k = 0; k < 4; ++k) {
                                    const uint8_t lo = static_cast<uint8_t>(static_cast<int8_t>(
                                        static_cast<int>(qf[k * 2]))) & 0x0F;
                                    const uint8_t hi = static_cast<uint8_t>(static_cast<int8_t>(
                                        static_cast<int>(qf[k * 2 + 1]))) & 0x0F;
                                    packed[k] = static_cast<int8_t>(lo | (hi << 4));
                                }
                                packed.store(static_cast<size_t>(g), packed_mptr);
                            }
                        } else {
                            for (int64_t p = lid; p < packed_chunk_size; p += wg_size) {
                                const int64_t i0 = p * 2, i1 = i0 + 1;
                                const int q0 = static_cast<int>(sycl::clamp(
                                    sycl::round((local_buf[i0] - zeropoint) * inv_scale), qmin_float, qmax_float));
                                const int q1 = static_cast<int>(sycl::clamp(
                                    sycl::round((local_buf[i1] - zeropoint) * inv_scale), qmin_float, qmax_float));
                                const uint8_t lo = static_cast<uint8_t>(static_cast<int8_t>(q0)) & 0x0F;
                                const uint8_t hi = static_cast<uint8_t>(static_cast<int8_t>(q1)) & 0x0F;
                                packed_dst[p] = static_cast<QType>(static_cast<int8_t>(lo | (hi << 4)));
                            }
                        }
                    } else {
                        for (int64_t i = lid; i < chunk_size; i += wg_size) {
                            float val = local_buf[i];
                            float q_val = sycl::clamp(sycl::round((val - zeropoint) * inv_scale), qmin_float, qmax_float);
                            dst[i * stride + offset] = static_cast<QType>(static_cast<int>(q_val));
                        }
                    }
                });
        });
    } else {
        // Large-chunk path (global scratch); also forced when profiling so each
        // stage is timed.
        sycl::queue& kq = profiling ? get_profiling_queue(q) : q;

        // Allocate a float scratch buffer for the entire element_count.
        float* scratch = sycl::malloc_device<float>(static_cast<size_t>(element_count), kq);
        DeviceScratch<float> scratch_guard(scratch, kq);

        // Step 1: Load into scratch (vec4 fast path when contiguous).
        const bool load_fast_contig = (stride == 1) && !(rh && (perm || signs)) &&
                                       (element_count % 4 == 0);
        sycl::event load_event;
        if constexpr (kv_has_vec4_v<KVType>) {
            if (load_fast_contig) {
                load_event = load_gather_contiguous_vec4<KVType>(kq, src, scratch, element_count, deps);
            } else {
                load_event = kq.submit([&](sycl::handler& cgh) {
                    cgh.depends_on(deps);
                    const int64_t global_size = ((element_count + WG_SIZE - 1) / WG_SIZE) * WG_SIZE;
                    cgh.parallel_for(
                        sycl::nd_range<1>(static_cast<size_t>(global_size), WG_SIZE),
                        [=](sycl::nd_item<1> item) {
                            const int64_t gid = static_cast<int64_t>(item.get_global_id(0));
                            if (gid >= element_count) return;
                            int64_t chunk_id = gid / chunk_size;
                            int64_t i = gid % chunk_size;
                            int64_t offset = is_per_channel
                                ? (chunk_id / stride) * single_layer_numel + (chunk_id % stride)
                                : chunk_id * chunk_size;

                            float v;
                            if (rh && (perm || signs)) {
                                int64_t src_idx = perm ? static_cast<int64_t>(perm[i]) : i;
                                v = static_cast<float>(src[src_idx * stride + offset]);
                                if (signs) v *= signs[i];
                            } else {
                                v = static_cast<float>(src[i * stride + offset]);
                            }
                            scratch[gid] = v;
                        });
                });
            }
        } else {
            load_event = kq.submit([&](sycl::handler& cgh) {
                cgh.depends_on(deps);
                const int64_t global_size = ((element_count + WG_SIZE - 1) / WG_SIZE) * WG_SIZE;
                cgh.parallel_for(
                    sycl::nd_range<1>(static_cast<size_t>(global_size), WG_SIZE),
                    [=](sycl::nd_item<1> item) {
                        const int64_t gid = static_cast<int64_t>(item.get_global_id(0));
                        if (gid >= element_count) return;
                        int64_t chunk_id = gid / chunk_size;
                        int64_t i = gid % chunk_size;
                        int64_t offset = is_per_channel
                            ? (chunk_id / stride) * single_layer_numel + (chunk_id % stride)
                            : chunk_id * chunk_size;

                        float v;
                        if (rh && (perm || signs)) {
                            int64_t src_idx = perm ? static_cast<int64_t>(perm[i]) : i;
                            v = static_cast<float>(src[src_idx * stride + offset]);
                            if (signs) v *= signs[i];
                        } else {
                            v = static_cast<float>(src[i * stride + offset]);
                        }
                        scratch[gid] = v;
                    });
            });
        }
        if (profiling) {
            load_event.wait();
            record_stage(QuantStage::LoadGather, event_duration_ns(load_event));
        }

        // Step 2: Hadamard (if rh): block-local stages in one launch, then one
        // launch per cross-block stage.
        sycl::event had_event = load_event;
        if (rh) {
            uint64_t hadamard_ns = 0;
            sycl::event stage_event = load_event;
            std::vector<sycl::event> stage_deps = {load_event};

            const int64_t block_size = std::min(max_slm_chunk, chunk_size);
            int64_t h_start = 1;
            if (block_size > 1) {
                const int64_t num_blocks = element_count / block_size;
                stage_event = hadamard_block_local_batched(kq, scratch, block_size, num_blocks, stage_deps);
                if (profiling) {
                    stage_event.wait();
                    hadamard_ns += event_duration_ns(stage_event);
                }
                stage_deps = {stage_event};
                h_start = block_size;
            }

            for (int64_t h = h_start; h < chunk_size; h <<= 1) {
                stage_event = (h >= 4)
                    ? hadamard_stage_global_batched_vec4(kq, scratch, chunk_size, num_chunks, h, stage_deps)
                    : hadamard_stage_global_batched(kq, scratch, chunk_size, num_chunks, h, stage_deps);
                if (profiling) {
                    stage_event.wait();
                    hadamard_ns += event_duration_ns(stage_event);
                }
                stage_deps = {stage_event};
            }
            had_event = scale_buffer(kq, scratch, element_count, inv_sqrt_n, {stage_event});
            if (profiling) {
                had_event.wait();
                hadamard_ns += event_duration_ns(had_event);
                record_stage(QuantStage::Hadamard, hadamard_ns);
            }
        }

        // Step 3: Min/max reduction + quantize from scratch buffer. Each chunk is
        // split across `splits` work-groups: a partial min/max pass first, then
        // every quantize group folds its chunk's partials into scale/zp.
        const int64_t splits = large_kernel_splits(num_chunks, chunk_size);
        float* partials = nullptr;
        sycl::event minmax_event = had_event;
        if (splits > 1) {
            partials = sycl::malloc_device<float>(static_cast<size_t>(2 * num_chunks * splits), kq);
            minmax_event = kq.submit([&](sycl::handler& cgh) {
                cgh.depends_on({had_event});
                auto reduce_mem = sycl::local_accessor<float, 1>(sycl::range<1>(2 * WG_SIZE), cgh);
                cgh.parallel_for<MinMaxPartialKernelLarge<KVType, QType, Pack4Bit>>(
                    sycl::nd_range<1>(static_cast<size_t>(num_chunks * splits) * WG_SIZE, WG_SIZE),
                    [=](sycl::nd_item<1> item) {
                        const int grp = static_cast<int>(item.get_group(0));
                        const int chunk_id = grp / static_cast<int>(splits);
                        const int sid = grp % static_cast<int>(splits);
                        const int lid = static_cast<int>(item.get_local_id(0));
                        const int wg_size = static_cast<int>(item.get_local_range(0));
                        float* red_buf = reduce_mem.get_multi_ptr<sycl::access::decorated::no>().get_raw();
                        const int64_t slice = chunk_size / splits;
                        const float* slice_data = scratch + chunk_id * chunk_size + sid * slice;

                        sycl::vec<float, 4> vmin(std::numeric_limits<float>::max());
                        sycl::vec<float, 4> vmax(std::numeric_limits<float>::lowest());
                        auto data_mptr = sycl::address_space_cast<
                            sycl::access::address_space::global_space,
                            sycl::access::decorated::no>(slice_data);
                        for (int64_t g = lid; g < slice / 4; g += wg_size) {
                            sycl::vec<float, 4> v;
                            v.load(static_cast<size_t>(g), data_mptr);
                            vmin = sycl::fmin(vmin, v);
                            vmax = sycl::fmax(vmax, v);
                        }
                        float lmin = sycl::fmin(sycl::fmin(vmin[0], vmin[1]), sycl::fmin(vmin[2], vmin[3]));
                        float lmax = sycl::fmax(sycl::fmax(vmax[0], vmax[1]), sycl::fmax(vmax[2], vmax[3]));
                        auto sg = item.get_sub_group();
                        const int sg_id = static_cast<int>(sg.get_group_id()[0]);
                        const int sg_lid = static_cast<int>(sg.get_local_id()[0]);
                        const int num_sg = static_cast<int>(sg.get_group_range()[0]);
                        lmin = sycl::reduce_over_group(sg, lmin, sycl::minimum<float>());
                        lmax = sycl::reduce_over_group(sg, lmax, sycl::maximum<float>());
                        if (sg_lid == 0) {
                            red_buf[sg_id] = lmin;
                            red_buf[wg_size + sg_id] = lmax;
                        }
                        sycl::group_barrier(item.get_group());
                        if (lid == 0) {
                            float mn = red_buf[0], mx = red_buf[wg_size];
                            for (int s = 1; s < num_sg; ++s) {
                                mn = sycl::fmin(mn, red_buf[s]);
                                mx = sycl::fmax(mx, red_buf[wg_size + s]);
                            }
                            partials[2 * grp] = mn;
                            partials[2 * grp + 1] = mx;
                        }
                    });
            });
        }
        auto quant_event = kq.submit([&](sycl::handler& cgh) {
            cgh.depends_on({minmax_event});
            auto reduce_mem = sycl::local_accessor<float, 1>(sycl::range<1>(2 * WG_SIZE), cgh);

            cgh.parallel_for<QuantizeKernelLarge<KVType, QType, Pack4Bit>>(
                sycl::nd_range<1>(static_cast<size_t>(num_chunks * splits) * WG_SIZE, WG_SIZE),
                [=](sycl::nd_item<1> item) {
                    const int grp = static_cast<int>(item.get_group(0));
                    const int chunk_id = grp / static_cast<int>(splits);
                    const int sid = grp % static_cast<int>(splits);
                    const int lid = static_cast<int>(item.get_local_id(0));
                    const int wg_size = static_cast<int>(item.get_local_range(0));
                    float* red_buf = reduce_mem.get_multi_ptr<sycl::access::decorated::no>().get_raw();

                    const int64_t offset = is_per_channel
                        ? (chunk_id / stride) * single_layer_numel + (chunk_id % stride)
                        : chunk_id * chunk_size;
                    const float* chunk_data = scratch + chunk_id * chunk_size;

                    // Min/max reduction (subgroup shuffle + SLM partials). When the
                    // chunk is split, the partial pass already did this.
                    float lmin = std::numeric_limits<float>::max();
                    float lmax = std::numeric_limits<float>::lowest();
                    if (splits > 1) {
                        // fall through: scale is folded from `partials` below
                    } else if (chunk_size % 4 == 0) {
                        sycl::vec<float, 4> vmin(std::numeric_limits<float>::max());
                        sycl::vec<float, 4> vmax(std::numeric_limits<float>::lowest());
                        auto data_mptr = sycl::address_space_cast<
                            sycl::access::address_space::global_space,
                            sycl::access::decorated::no>(chunk_data);
                        const int64_t num_vec_groups = chunk_size / 4;
                        for (int64_t g = lid; g < num_vec_groups; g += wg_size) {
                            sycl::vec<float, 4> v;
                            v.load(static_cast<size_t>(g), data_mptr);
                            vmin = sycl::fmin(vmin, v);
                            vmax = sycl::fmax(vmax, v);
                        }
                        lmin = sycl::fmin(sycl::fmin(vmin[0], vmin[1]), sycl::fmin(vmin[2], vmin[3]));
                        lmax = sycl::fmax(sycl::fmax(vmax[0], vmax[1]), sycl::fmax(vmax[2], vmax[3]));
                    } else {
                        for (int64_t i = lid; i < chunk_size; i += wg_size) {
                            float v = chunk_data[i];
                            lmin = sycl::fmin(lmin, v);
                            lmax = sycl::fmax(lmax, v);
                        }
                    }
                    auto sg = item.get_sub_group();
                    const int sg_id = static_cast<int>(sg.get_group_id()[0]);
                    const int sg_lid = static_cast<int>(sg.get_local_id()[0]);
                    const int num_sg = static_cast<int>(sg.get_group_range()[0]);
                    if (splits == 1) {
                        lmin = sycl::reduce_over_group(sg, lmin, sycl::minimum<float>());
                        lmax = sycl::reduce_over_group(sg, lmax, sycl::maximum<float>());
                        if (sg_lid == 0) {
                            red_buf[sg_id] = lmin;
                            red_buf[wg_size + sg_id] = lmax;
                        }
                        sycl::group_barrier(item.get_group());
                    }

                    // Compute scale
                    float scale = 0.0f, zeropoint = 0.0f;
                    if (lid == 0) {
                        float min_val, max_val;
                        if (splits > 1) {
                            const float* pp = partials + 2 * static_cast<int64_t>(chunk_id) * splits;
                            min_val = pp[0];
                            max_val = pp[1];
                            for (int s = 1; s < static_cast<int>(splits); ++s) {
                                min_val = sycl::fmin(min_val, pp[2 * s]);
                                max_val = sycl::fmax(max_val, pp[2 * s + 1]);
                            }
                        } else {
                            min_val = red_buf[0];
                            max_val = red_buf[wg_size];
                            for (int s = 1; s < num_sg; ++s) {
                                min_val = sycl::fmin(min_val, red_buf[s]);
                                max_val = sycl::fmax(max_val, red_buf[wg_size + s]);
                            }
                        }
                        if (asym) {
                            scale = (max_val - min_val) / (qmax_float - qmin_float);
                            zeropoint = min_val - qmin_float * scale;
                        } else {
                            scale = sycl::fmax(sycl::fabs(min_val), sycl::fabs(max_val)) / qmax_float;
                        }
                        red_buf[0] = scale;
                        red_buf[1] = zeropoint;
                        if (sid == 0) {
                            scales_out[chunk_id] = scale;
                            zps_out[chunk_id] = zeropoint;
                        }
                    }
                    sycl::group_barrier(item.get_group());
                    scale = red_buf[0];
                    zeropoint = red_buf[1];
                    float inv_scale = (scale != 0.0f) ? (1.0f / scale) : 0.0f;

                    // Quantize this work-group's slice from scratch buffer, write to dst
                    if constexpr (Pack4Bit) {
                        const int64_t packed_chunk_size = chunk_size / 2;
                        QType* packed_dst = dst + static_cast<int64_t>(chunk_id) * packed_chunk_size;
                        if (packed_chunk_size % 4 == 0) {
                            const int64_t slice_groups = packed_chunk_size / 4 / splits;
                            const int64_t g_begin = sid * slice_groups;
                            const int64_t g_end = g_begin + slice_groups;
                            auto data_mptr = sycl::address_space_cast<
                                sycl::access::address_space::global_space,
                                sycl::access::decorated::no>(chunk_data);
                            auto packed_mptr = sycl::address_space_cast<
                                sycl::access::address_space::global_space,
                                sycl::access::decorated::no>(packed_dst);
                            for (int64_t g = g_begin + lid; g < g_end; g += wg_size) {
                                sycl::vec<float, 8> v;
                                v.load(static_cast<size_t>(g), data_mptr);
                                sycl::vec<float, 8> qf = sycl::clamp(
                                    sycl::round((v - sycl::vec<float, 8>(zeropoint)) * inv_scale),
                                    sycl::vec<float, 8>(qmin_float), sycl::vec<float, 8>(qmax_float));
                                sycl::vec<int8_t, 4> packed;
                                for (int k = 0; k < 4; ++k) {
                                    const uint8_t lo = static_cast<uint8_t>(static_cast<int8_t>(
                                        static_cast<int>(qf[k * 2]))) & 0x0F;
                                    const uint8_t hi = static_cast<uint8_t>(static_cast<int8_t>(
                                        static_cast<int>(qf[k * 2 + 1]))) & 0x0F;
                                    packed[k] = static_cast<int8_t>(lo | (hi << 4));
                                }
                                packed.store(static_cast<size_t>(g), packed_mptr);
                            }
                        } else {
                            for (int64_t p = sid * (packed_chunk_size / splits) + lid; p < (sid + 1) * (packed_chunk_size / splits); p += wg_size) {
                                const int64_t i0 = p * 2, i1 = i0 + 1;
                                const int q0 = static_cast<int>(sycl::clamp(
                                    sycl::round((chunk_data[i0] - zeropoint) * inv_scale), qmin_float, qmax_float));
                                const int q1 = static_cast<int>(sycl::clamp(
                                    sycl::round((chunk_data[i1] - zeropoint) * inv_scale), qmin_float, qmax_float));
                                const uint8_t lo = static_cast<uint8_t>(static_cast<int8_t>(q0)) & 0x0F;
                                const uint8_t hi = static_cast<uint8_t>(static_cast<int8_t>(q1)) & 0x0F;
                                packed_dst[p] = static_cast<QType>(static_cast<int8_t>(lo | (hi << 4)));
                            }
                        }
                    } else {
                        for (int64_t i = sid * (chunk_size / splits) + lid; i < (sid + 1) * (chunk_size / splits); i += wg_size) {
                            float val = chunk_data[i];
                            float q_val = sycl::clamp(sycl::round((val - zeropoint) * inv_scale), qmin_float, qmax_float);
                            dst[i * stride + offset] = static_cast<QType>(static_cast<int>(q_val));
                        }
                    }
                });
        });
        if (profiling) {
            quant_event.wait();
            record_stage(QuantStage::ReduceQuantize, event_duration_ns(quant_event));
        }

        // Success: hand scratch off to the async free (chained on quant_event).
        scratch_guard.release();
        kq.submit([&](sycl::handler& cgh) {
            cgh.depends_on(quant_event);
            cgh.host_task([=, &kq]() {
                sycl::free(scratch, kq);
                if (partials) sycl::free(partials, kq);
            });
        });

        return quant_event;
    }
}

// ---------------------------------------------------------------------------
// Dequantize kernel: one work-group per chunk, with Hadamard support
// ---------------------------------------------------------------------------
template<typename KVType, typename QType, bool Pack4Bit>
class DequantizeKernel;

template<typename KVType, typename QType, bool Pack4Bit>
class DequantizeKernelLarge;

// Pack4Bit: src is chunk-contiguous packed nibbles.
template<typename KVType, typename QType, bool Pack4Bit = false>
sycl::event dequantize_block_sycl_impl(
    sycl::queue& q,
    const QType* src,
    KVType* dst,
    const float* scales_in,
    const float* zps_in,
    int64_t element_count,
    const sycl_quantization_args& args,
    const std::vector<sycl::event>& deps)
{
    static_assert(!Pack4Bit || std::is_same_v<QType, int8_t>,
                  "Pack4Bit is only valid for QType=int8_t");

    int64_t chunks_per_layer = 1;
    if (args.scaling_method == "per_token") {
        chunks_per_layer = static_cast<int64_t>(args.blocks_num) * args.block_size;
    } else if (args.scaling_method == "per_channel") {
        chunks_per_layer = args.head_dim;
    }

    const int64_t num_layers = args.num_layers > 0 ? args.num_layers : 1;
    const int64_t num_chunks = num_layers * chunks_per_layer;
    const int64_t chunk_size = element_count / num_chunks;
    // Per-layer element count (per_channel: chunk_id/stride is the layer).
    const int64_t single_layer_numel = element_count / num_layers;
    const bool is_per_channel = (args.scaling_method == "per_channel");
    const int64_t stride = is_per_channel ? args.head_dim : 1;
    const bool rh = args.rh;
    // Large-chunk path: forward scatter.
    const int32_t* perm = args.perm;
    const float* signs = args.signs;
    // SLM path: inverse-permutation gather.
    const int32_t* inv_perm = args.inv_perm;
    const float* signs_reordered = args.signs_reordered;
    const float inv_sqrt_n = 1.0f / std::sqrt(static_cast<float>(chunk_size));

    // Fused-destination addressing (SLM path only; dequantize_kvcache_sycl
    // routes fused calls that can't take the SLM path through a split scratch).
    const bool fused_dst = args.fused_dst_head_num > 0;
    const bool paged_dst = fused_dst && args.paged_layer_ptrs != nullptr;
    const uintptr_t* paged_layer_ptrs = args.paged_layer_ptrs;
    const int64_t* paged_block_ids = args.paged_block_ids;
    const int64_t paged_block_size = args.paged_block_size > 0 ? args.paged_block_size : 1;
    const int64_t paged_block_stride = args.paged_block_stride;
    const int64_t paged_num_blocks = args.paged_num_blocks;
    const int64_t paged_skip_blocks = args.paged_skip_blocks;
    const bool paged_state = args.paged_state;
    const StateAddr state_addr = make_state_addr(args, single_layer_numel);
    const int64_t f_head_num = fused_dst ? args.fused_dst_head_num : 1;
    const int64_t f_head_dim = args.head_dim;
    const int64_t f_hidden = f_head_num * f_head_dim;
    const int64_t f_tokens = fused_dst ? single_layer_numel / f_head_dim : 0;
    const int64_t dst_stride = fused_dst ? (is_per_channel ? f_hidden : 1) : stride;
    const bool state_row_fast = paged_state && !is_per_channel && dst_stride == 1 && chunk_size == args.paged_state_row_len
        && state_row_fast_enabled();

    const bool profiling = quant_profile_is_enabled();
    const int64_t max_slm_chunk = get_max_slm_chunk(q);
    const bool use_local_mem = !profiling && (chunk_size <= max_slm_chunk);

    if (!use_local_mem && profiling) {
        std::fprintf(stderr,
                      "[kvweave-quant] chunk_size=%lld exceeds detected SLM capacity "
                      "(max_slm_chunk=%lld); dequantize falling back to the global-memory "
                      "scratch path\n",
                      static_cast<long long>(chunk_size), static_cast<long long>(max_slm_chunk));
    }

    if constexpr (Pack4Bit) {
        // per_channel stays on the SLM kernel for chunks <= 1024: measured slower here than SLM
        // (its strided write-back gains nothing from the register Hadamard).
        const bool sg_single = use_local_mem && !is_per_channel && sg_quantize_enabled()
            && sg_quantize_chunk_ok(chunk_size);
        // With preconditioning the multi-sub-group dequantize adds a second work-group barrier and
        // doubles the SLM (exchange + inverse-permutation staging); it measured slower than the SLM
        // kernel on Arc Pro B70, so only the plain RH inverse takes it.
        const bool sg_multi = use_local_mem && rh && !(inv_perm || signs_reordered)
            && sg_quantize_enabled() && sg_multi_enabled() && sg_multi_chunk_ok(chunk_size);
        if ((sg_single || sg_multi) && device_supports_sub_group_32(q)) {
            auto launch_sg = [&](auto e_tag, auto s_tag) -> sycl::event {
                constexpr int E = decltype(e_tag)::value;
                constexpr int S = decltype(s_tag)::value;  // sub-groups per work-group
                constexpr int PB = E / 2;  // packed bytes per lane
                return q.submit([&](sycl::handler& cgh) {
                    cgh.depends_on(deps);
                    // One chunk of floats per work-group (== one sub-group): used only to
                    // transpose the preconditioning permutation on the way out.
                    auto local_data = sycl::local_accessor<float, 1>(sycl::range<1>(static_cast<size_t>(chunk_size)), cgh);
                    auto exchange = make_sg_local<S>(cgh, static_cast<size_t>(E) * S * kSgLanes);
                    cgh.parallel_for<DequantizeSgKernel<KVType, E, S>>(
                        sycl::nd_range<1>(static_cast<size_t>(num_chunks) * S * kSgLanes, S * kSgLanes),
                        [=](sycl::nd_item<1> item) [[sycl::reqd_sub_group_size(32)]] {
                            const int chunk_id = static_cast<int>(item.get_group(0));
                            auto sg = item.get_sub_group();
                            const int lane = static_cast<int>(sg.get_local_id()[0]);
                            const int sgi = S > 1 ? static_cast<int>(sg.get_group_id()[0]) : 0;
                            // First logical element owned by this lane.
                            const int64_t k0 = static_cast<int64_t>(sgi) * (kSgLanes * E) + static_cast<int64_t>(lane) * E;

                            // Addressing: identical to the SLM kernel.
                            int64_t dst_offset = is_per_channel
                                ? (chunk_id / stride) * single_layer_numel + (chunk_id % stride)
                                : static_cast<int64_t>(chunk_id) * chunk_size;
                            KVType* dstp = dst;
                            if (fused_dst) {
                                const int64_t unit = chunk_id / chunks_per_layer;
                                const int64_t in_unit = chunk_id % chunks_per_layer;
                                if (paged_dst) {
                                    const int64_t block_slot = in_unit / paged_block_size;
                                    if (block_slot < paged_skip_blocks) return;  // uniform per sub-group
                                    const int64_t layer = unit / f_head_num;
                                    const int64_t head = unit % f_head_num;
                                    const int64_t block = paged_block_ids[block_slot];
                                    if (block < 0 || block >= paged_num_blocks) __builtin_trap();
                                    dstp = reinterpret_cast<KVType*>(paged_layer_ptrs[layer])
                                        + block * paged_block_stride
                                        + (in_unit % paged_block_size) * f_hidden
                                        + head * f_head_dim;
                                    dst_offset = 0;
                                } else {
                                    dst_offset = (unit / f_head_num) * f_tokens * f_hidden
                                        + (unit % f_head_num) * f_head_dim
                                        + (is_per_channel ? in_unit : in_unit * f_hidden);
                                }
                            }
                            const float scale = scales_in[chunk_id];
                            const float zeropoint = zps_in[chunk_id];
                            const bool st_skip = state_row_fast && state_addr.row_skipped(chunk_id);
                            char* st_row = (state_row_fast && !st_skip) ? const_cast<char*>(state_addr.row_base(chunk_id)) : nullptr;

                            // Unpack this lane's E consecutive logical elements.
                            const QType* packed_src = src + static_cast<int64_t>(chunk_id) * (chunk_size / 2) + k0 / 2;
                            float x[E];
                            #pragma unroll
                            for (int t = 0; t < PB; ++t) {
                                const uint8_t byte = static_cast<uint8_t>(packed_src[t]);
                                const uint8_t lo = byte & 0x0F;
                                const uint8_t hi = (byte >> 4) & 0x0F;
                                const int8_t qlo = (lo >= 8) ? static_cast<int8_t>(static_cast<int>(lo) - 16) : static_cast<int8_t>(lo);
                                const int8_t qhi = (hi >= 8) ? static_cast<int8_t>(static_cast<int>(hi) - 16) : static_cast<int8_t>(hi);
                                x[2 * t]     = static_cast<float>(qlo) * scale + zeropoint;
                                x[2 * t + 1] = static_cast<float>(qhi) * scale + zeropoint;
                            }

                            if (rh) {
                                // Same bit order and operand order as the SLM butterflies.
                                #pragma unroll
                                for (int h = 1; h < E; h <<= 1) {
                                    #pragma unroll
                                    for (int j = 0; j < E; ++j) {
                                        if ((j & h) == 0) {
                                            const float a = x[j], b = x[j | h];
                                            x[j] = a + b;
                                            x[j | h] = a - b;
                                        }
                                    }
                                }
                                #pragma unroll
                                for (int mask = 1; mask < kSgLanes; mask <<= 1) {
                                    const bool upper = (lane & mask) != 0;
                                    #pragma unroll
                                    for (int j = 0; j < E; ++j) {
                                        const float u = sycl::permute_group_by_xor(sg, x[j], static_cast<uint32_t>(mask));
                                        x[j] = upper ? (u - x[j]) : (x[j] + u);
                                    }
                                }
                                if constexpr (S > 1) {
                                    sg_cross_subgroup_hadamard<E, S>(
                                        item, exchange.template get_multi_ptr<sycl::access::decorated::no>().get_raw(), x, sgi, lane);
                                }
                                #pragma unroll
                                for (int j = 0; j < E; ++j) x[j] *= inv_sqrt_n;
                            }

                            // Inverse precondition + write, same formulation as the SLM kernel:
                            // dst[m] = local[inv_perm[m]] * signs_reordered[m]. The values are
                            // parked in SLM by logical index k (one sub-group-local pass, no
                            // work-group barrier) so the global stores below stay contiguous per
                            // lane instead of scattering 2-byte writes across the row.
                            const bool precond = rh && (inv_perm || signs_reordered);
                            if (precond) {
                                float* lb = local_data.get_multi_ptr<sycl::access::decorated::no>().get_raw();
                                #pragma unroll
                                for (int j = 0; j < E; ++j) lb[k0 + j] = x[j];
                                // One sub-group owns the whole chunk when S == 1: a sub-group sync is enough
                                // (a work-group barrier is a real barrier instruction).
                                if constexpr (S > 1) {
                                    sycl::group_barrier(item.get_group());
                                } else {
                                    sycl::group_barrier(sg);
                                }
                                #pragma unroll
                                for (int j = 0; j < E; ++j) {
                                    const int64_t m = k0 + j;
                                    const int64_t k = inv_perm ? static_cast<int64_t>(inv_perm[m]) : m;
                                    float v = lb[k];
                                    if (signs_reordered) v *= signs_reordered[m];
                                    x[j] = v;  // x is dead after being parked in SLM; reuse it for the output values
                                    if (paged_state) {
                                        KVType* out = state_row_fast
                                            ? (st_skip ? nullptr : reinterpret_cast<KVType*>(st_row) + m)
                                            : state_addr.wptr(dst, m * dst_stride + dst_offset);
                                        if (out == nullptr) continue;
                                        *out = static_cast<KVType>(v);
                                    }
                                }
                                if (!paged_state) {
                                    if (dst_stride == 1) {
                                        sg_store_lane_row<KVType, E>(dstp + dst_offset + k0, x);
                                    } else {
                                        #pragma unroll
                                        for (int j = 0; j < E; ++j) {
                                            dstp[(k0 + j) * dst_stride + dst_offset] = static_cast<KVType>(x[j]);
                                        }
                                    }
                                }
                            } else {
                                if (paged_state) {
                                    #pragma unroll
                                    for (int j = 0; j < E; ++j) {
                                        const int64_t m = k0 + j;
                                        KVType* out = state_row_fast
                                            ? (st_skip ? nullptr : reinterpret_cast<KVType*>(st_row) + m)
                                            : state_addr.wptr(dst, m * dst_stride + dst_offset);
                                        if (out == nullptr) continue;
                                        *out = static_cast<KVType>(x[j]);
                                    }
                                } else if (dst_stride == 1) {
                                    sg_store_lane_row<KVType, E>(dstp + dst_offset + k0, x);
                                } else {
                                    #pragma unroll
                                    for (int j = 0; j < E; ++j) {
                                        dstp[(k0 + j) * dst_stride + dst_offset] = static_cast<KVType>(x[j]);
                                    }
                                }
                            }
                        });
                });
            };
            using std::integral_constant;
            switch (chunk_size) {
                case 2048: return launch_sg(integral_constant<int, 32>{}, integral_constant<int, 2>{});
                case 4096: return launch_sg(integral_constant<int, 32>{}, integral_constant<int, 4>{});
                case 8192: return launch_sg(integral_constant<int, 32>{}, integral_constant<int, 8>{});
                default: break;
            }
            switch (chunk_size / kSgLanes) {
                case 2:  return launch_sg(integral_constant<int, 2>{}, integral_constant<int, 1>{});
                case 4:  return launch_sg(integral_constant<int, 4>{}, integral_constant<int, 1>{});
                case 8:  return launch_sg(integral_constant<int, 8>{}, integral_constant<int, 1>{});
                case 16: return launch_sg(integral_constant<int, 16>{}, integral_constant<int, 1>{});
                default: return launch_sg(integral_constant<int, 32>{}, integral_constant<int, 1>{});
            }
        }
    }

    if (use_local_mem) {
        const int64_t rounds_L = rh ? compute_log4_rounds(chunk_size) : -1;
        const bool use_transpose_scheme = rounds_L >= 1;
        const size_t slm_wg = slm_work_group_size(is_per_channel, chunk_size, rh, SlmDirection::Dequantize);
        return q.submit([&](sycl::handler& cgh) {
            cgh.depends_on(deps);
            auto local_data = sycl::local_accessor<float, 1>(sycl::range<1>(static_cast<size_t>(chunk_size)), cgh);
            auto local_scratch = sycl::local_accessor<float, 1>(
                sycl::range<1>(static_cast<size_t>(use_transpose_scheme ? chunk_size : 1)), cgh);

            cgh.parallel_for<DequantizeKernel<KVType, QType, Pack4Bit>>(
                sycl::nd_range<1>(static_cast<size_t>(num_chunks) * slm_wg, slm_wg),
                [=](sycl::nd_item<1> item) {
                    const int chunk_id = static_cast<int>(item.get_group(0));
                    const int lid = static_cast<int>(item.get_local_id(0));
                    const int wg_size = static_cast<int>(item.get_local_range(0));
                    float* local_buf = local_data.get_multi_ptr<sycl::access::decorated::no>().get_raw();
                    const int64_t offset = is_per_channel
                        ? (chunk_id / stride) * single_layer_numel + (chunk_id % stride)
                        : chunk_id * chunk_size;
                    int64_t dst_offset = offset;
                    KVType* dstp = dst;
                    if (fused_dst) {
                        const int64_t unit = chunk_id / chunks_per_layer;
                        const int64_t in_unit = chunk_id % chunks_per_layer;
                        if (paged_dst) {
                            // per_token: one work-group == one (layer, head, token) row.
                            // The decision below is uniform per work-group.
                            const int64_t block_slot = in_unit / paged_block_size;
                            if (block_slot < paged_skip_blocks) return;
                            const int64_t layer = unit / f_head_num;
                            const int64_t head = unit % f_head_num;
                            const int64_t block = paged_block_ids[block_slot];
                            if (block < 0 || block >= paged_num_blocks) __builtin_trap();
                            dstp = reinterpret_cast<KVType*>(paged_layer_ptrs[layer])
                                + block * paged_block_stride
                                + (in_unit % paged_block_size) * f_hidden
                                + head * f_head_dim;
                            dst_offset = 0;
                        } else {
                            dst_offset = (unit / f_head_num) * f_tokens * f_hidden
                                + (unit % f_head_num) * f_head_dim
                                + (is_per_channel ? in_unit : in_unit * f_hidden);
                        }
                    }
                    const float scale = scales_in[chunk_id];
                    const float zeropoint = zps_in[chunk_id];

                    // Each thread unpacks both nibbles of one byte (avoids redundant byte reads).
                    if constexpr (Pack4Bit) {
                        const int64_t packed_chunk_size = chunk_size / 2;
                        const QType* packed_src = src + static_cast<int64_t>(chunk_id) * packed_chunk_size;
                        if (packed_chunk_size % 4 == 0) {
                            // Vec4 batch: 4 packed bytes (8 logical elements)
                            // per work-item.
                            const int64_t num_groups = packed_chunk_size / 4;
                            auto packed_mptr = sycl::address_space_cast<
                                sycl::access::address_space::global_space,
                                sycl::access::decorated::no>(packed_src);
                            auto local_mptr = sycl::address_space_cast<
                                sycl::access::address_space::local_space,
                                sycl::access::decorated::no>(local_buf);
                            for (int64_t g = lid; g < num_groups; g += wg_size) {
                                sycl::vec<int8_t, 4> pv;
                                pv.load(static_cast<size_t>(g), packed_mptr);
                                sycl::vec<float, 8> out;
                                for (int k = 0; k < 4; ++k) {
                                    const uint8_t byte = static_cast<uint8_t>(pv[k]);
                                    const uint8_t lo = byte & 0x0F;
                                    const uint8_t hi = (byte >> 4) & 0x0F;
                                    const int8_t qlo = (lo >= 8) ? static_cast<int8_t>(static_cast<int>(lo) - 16) : static_cast<int8_t>(lo);
                                    const int8_t qhi = (hi >= 8) ? static_cast<int8_t>(static_cast<int>(hi) - 16) : static_cast<int8_t>(hi);
                                    out[k * 2]     = static_cast<float>(qlo) * scale + zeropoint;
                                    out[k * 2 + 1] = static_cast<float>(qhi) * scale + zeropoint;
                                }
                                out.store(static_cast<size_t>(g), local_mptr);
                            }
                        } else {
                            for (int64_t p = lid; p < packed_chunk_size; p += wg_size) {
                                const uint8_t byte = static_cast<uint8_t>(packed_src[p]);
                                const uint8_t lo = byte & 0x0F;
                                const uint8_t hi = (byte >> 4) & 0x0F;
                                const int8_t qlo = (lo >= 8) ? static_cast<int8_t>(static_cast<int>(lo) - 16) : static_cast<int8_t>(lo);
                                const int8_t qhi = (hi >= 8) ? static_cast<int8_t>(static_cast<int>(hi) - 16) : static_cast<int8_t>(hi);
                                local_buf[p * 2]     = static_cast<float>(qlo) * scale + zeropoint;
                                local_buf[p * 2 + 1] = static_cast<float>(qhi) * scale + zeropoint;
                            }
                        }
                    } else {
                        for (int64_t i = lid; i < chunk_size; i += wg_size) {
                            float qv = static_cast<float>(src[i * stride + offset]);
                            local_buf[i] = qv * scale + zeropoint;
                        }
                    }
                    sycl::group_barrier(item.get_group());

                    // Inverse Hadamard
                    if (rh) {
                        if (rounds_L >= 1) {
                            // Radix-4 Hadamard (self-inverse, same as forward path).
                            constexpr int64_t kR = 4;
                            const int64_t num_groups = chunk_size / kR;
                            float* scratch_buf = local_scratch.get_multi_ptr<sycl::access::decorated::no>().get_raw();

                            for (int64_t round = 0; round < rounds_L; ++round) {
                                for (int64_t g = lid; g < num_groups; g += wg_size) {
                                    const int64_t base = g * kR;
                                    const float r0 = local_buf[base + 0];
                                    const float r1 = local_buf[base + 1];
                                    const float r2 = local_buf[base + 2];
                                    const float r3 = local_buf[base + 3];
                                    const float a0 = r0 + r1, a1 = r0 - r1;
                                    const float a2 = r2 + r3, a3 = r2 - r3;
                                    local_buf[base + 0] = a0 + a2;
                                    local_buf[base + 1] = a1 + a3;
                                    local_buf[base + 2] = a0 - a2;
                                    local_buf[base + 3] = a1 - a3;
                                }
                                sycl::group_barrier(item.get_group());

                                if (round + 1 < rounds_L) {
                                    const int shift1 = static_cast<int>((round + 1) * 2);
                                    for (int64_t a = lid; a < chunk_size; a += wg_size) {
                                        const int64_t d0 = a & 0x3LL;
                                        const int64_t d1 = (a >> shift1) & 0x3LL;
                                        const int64_t new_a = (a & ~0x3LL & ~(0x3LL << shift1)) | d1 | (d0 << shift1);
                                        scratch_buf[new_a] = local_buf[a];
                                    }
                                    sycl::group_barrier(item.get_group());
                                    float* tmp = local_buf;
                                    local_buf = scratch_buf;
                                    scratch_buf = tmp;
                                }
                            }

                            // Write into the buffer that is not local_buf.
                            {
                                const int top_shift = static_cast<int>((rounds_L - 1) * 2);
                                for (int64_t a = lid; a < chunk_size; a += wg_size) {
                                    const int64_t bottom = a & 0x3LL;
                                    const int64_t rest = a >> 2;
                                    const int64_t n = rest | (bottom << top_shift);
                                    scratch_buf[n] = local_buf[a];
                                }
                                sycl::group_barrier(item.get_group());
                                local_buf = scratch_buf;
                            }
                        } else {
                            // chunk_size is a power of two here (Hadamard invariant), so
                            // every stride h is too: index with 32-bit shifts/masks rather
                            // than a 64-bit div/mod per butterfly (the latter dominated the
                            // transform for non-power-of-4 sizes such as 128 and 512).
                            const int n_half = static_cast<int>(chunk_size / 2);
                            for (int lg = 0; (int64_t(1) << lg) < chunk_size; ++lg) {
                                const int h = 1 << lg;
                                const int hmask = h - 1;
                                for (int base = lid; base < n_half; base += wg_size) {
                                    const int idx = ((base >> lg) << (lg + 1)) + (base & hmask);
                                    float a = local_buf[idx];
                                    float b = local_buf[idx + h];
                                    local_buf[idx]     = a + b;
                                    local_buf[idx + h] = a - b;
                                }
                                sycl::group_barrier(item.get_group());
                            }
                        }
                        for (int64_t i = lid; i < chunk_size; i += wg_size)
                            local_buf[i] *= inv_sqrt_n;
                        sycl::group_barrier(item.get_group());
                    }

                    // Inverse precond + write. Iterate over `m`, dst's
                    // physical/natural index, so the HBM write stays
                    // sequential; the permutation indirection only touches
                    // the local_buf (SLM) read, via inv_perm[m] = the
                    // logical slot whose value belongs at physical position m.
                    if (paged_state) {
                        // Virtual dense element -> paged KV address (StateAddr);
                        // elements of skipped leading blocks are not written.
                        for (int64_t m = lid; m < chunk_size; m += wg_size) {
                            KVType* out = state_addr.wptr(dst, m * dst_stride + dst_offset);
                            if (out == nullptr) continue;
                            *out = static_cast<KVType>(local_buf[m]);
                        }
                    } else if (rh && (inv_perm || signs_reordered)) {
                        for (int64_t m = lid; m < chunk_size; m += wg_size) {
                            int64_t k = inv_perm ? static_cast<int64_t>(inv_perm[m]) : m;
                            float v = local_buf[k];
                            if (signs_reordered) v *= signs_reordered[m];
                            dstp[m * dst_stride + dst_offset] = static_cast<KVType>(v);
                        }
                    } else if constexpr (kv_has_vec4_v<KVType>) {
                        if (dst_stride == 1 && (!fused_dst || chunk_size % 4 == 0)) {
                            const int64_t num_vec_groups = chunk_size / 4;
                            auto local_mptr = sycl::address_space_cast<
                                sycl::access::address_space::local_space,
                                sycl::access::decorated::no>(local_buf);
                            auto dst_mptr = sycl::address_space_cast<
                                sycl::access::address_space::global_space,
                                sycl::access::decorated::no>(dstp + dst_offset);
                            for (int64_t g = lid; g < num_vec_groups; g += wg_size) {
                                sycl::vec<float, 4> fv;
                                fv.load(static_cast<size_t>(g), local_mptr);
                                fv.template convert<KVType>().store(static_cast<size_t>(g), dst_mptr);
                            }
                        } else {
                            for (int64_t i = lid; i < chunk_size; i += wg_size) {
                                dstp[i * dst_stride + dst_offset] = static_cast<KVType>(local_buf[i]);
                            }
                        }
                    } else {
                        for (int64_t i = lid; i < chunk_size; i += wg_size) {
                            dstp[i * dst_stride + dst_offset] = static_cast<KVType>(local_buf[i]);
                        }
                    }
                });
        });
    } else {
        // Large-chunk path (global scratch); also forced when profiling.
        sycl::queue& kq = profiling ? get_profiling_queue(q) : q;

        float* scratch = sycl::malloc_device<float>(static_cast<size_t>(element_count), kq);
        DeviceScratch<float> scratch_guard(scratch, kq);

        // Step 1: Dequantize into scratch buffer (each chunk split across
        // `splits` work-groups so a single large chunk still fills the GPU).
        const int64_t splits = large_kernel_splits(num_chunks, chunk_size);
        auto dequant_event = kq.submit([&](sycl::handler& cgh) {
            cgh.depends_on(deps);
            cgh.parallel_for<DequantizeKernelLarge<KVType, QType, Pack4Bit>>(
                sycl::nd_range<1>(static_cast<size_t>(num_chunks * splits) * WG_SIZE, WG_SIZE),
                [=](sycl::nd_item<1> item) {
                    const int grp = static_cast<int>(item.get_group(0));
                    const int chunk_id = grp / static_cast<int>(splits);
                    const int sid = grp % static_cast<int>(splits);
                    const int lid = static_cast<int>(item.get_local_id(0));
                    const int wg_size = static_cast<int>(item.get_local_range(0));
                    const int64_t offset = is_per_channel
                        ? (chunk_id / stride) * single_layer_numel + (chunk_id % stride)
                        : chunk_id * chunk_size;
                    const float scale = scales_in[chunk_id];
                    const float zeropoint = zps_in[chunk_id];
                    float* chunk_data = scratch + chunk_id * chunk_size;

                    if constexpr (Pack4Bit) {
                        // Unpack both nibbles per thread.
                        const int64_t packed_chunk_size = chunk_size / 2;
                        const QType* packed_src = src + static_cast<int64_t>(chunk_id) * packed_chunk_size;
                        if (packed_chunk_size % 4 == 0) {
                            const int64_t slice_groups = packed_chunk_size / 4 / splits;
                            const int64_t g_begin = sid * slice_groups;
                            const int64_t g_end = g_begin + slice_groups;
                            auto packed_mptr = sycl::address_space_cast<
                                sycl::access::address_space::global_space,
                                sycl::access::decorated::no>(packed_src);
                            auto data_mptr = sycl::address_space_cast<
                                sycl::access::address_space::global_space,
                                sycl::access::decorated::no>(chunk_data);
                            for (int64_t g = g_begin + lid; g < g_end; g += wg_size) {
                                sycl::vec<int8_t, 4> pv;
                                pv.load(static_cast<size_t>(g), packed_mptr);
                                sycl::vec<float, 8> out;
                                for (int k = 0; k < 4; ++k) {
                                    const uint8_t byte = static_cast<uint8_t>(pv[k]);
                                    const uint8_t lo = byte & 0x0F;
                                    const uint8_t hi = (byte >> 4) & 0x0F;
                                    const int8_t qlo = (lo >= 8) ? static_cast<int8_t>(static_cast<int>(lo) - 16) : static_cast<int8_t>(lo);
                                    const int8_t qhi = (hi >= 8) ? static_cast<int8_t>(static_cast<int>(hi) - 16) : static_cast<int8_t>(hi);
                                    out[k * 2]     = static_cast<float>(qlo) * scale + zeropoint;
                                    out[k * 2 + 1] = static_cast<float>(qhi) * scale + zeropoint;
                                }
                                out.store(static_cast<size_t>(g), data_mptr);
                            }
                        } else {
                            for (int64_t p = sid * (packed_chunk_size / splits) + lid; p < (sid + 1) * (packed_chunk_size / splits); p += wg_size) {
                                const uint8_t byte = static_cast<uint8_t>(packed_src[p]);
                                const uint8_t lo = byte & 0x0F;
                                const uint8_t hi = (byte >> 4) & 0x0F;
                                const int8_t qlo = (lo >= 8) ? static_cast<int8_t>(static_cast<int>(lo) - 16) : static_cast<int8_t>(lo);
                                const int8_t qhi = (hi >= 8) ? static_cast<int8_t>(static_cast<int>(hi) - 16) : static_cast<int8_t>(hi);
                                chunk_data[p * 2]     = static_cast<float>(qlo) * scale + zeropoint;
                                chunk_data[p * 2 + 1] = static_cast<float>(qhi) * scale + zeropoint;
                            }
                        }
                    } else {
                        for (int64_t i = sid * (chunk_size / splits) + lid; i < (sid + 1) * (chunk_size / splits); i += wg_size) {
                            float qv = static_cast<float>(src[i * stride + offset]);
                            chunk_data[i] = qv * scale + zeropoint;
                        }
                    }
                });
        });
        if (profiling) {
            dequant_event.wait();
            record_stage(QuantStage::DequantLoad, event_duration_ns(dequant_event));
        }

        // Step 2: Inverse Hadamard per chunk (if rh)
        sycl::event had_event = dequant_event;
        if (rh) {
            uint64_t inverse_ns = 0;
            // Batched like quantize: block-local stages first, then cross-block stages.
            sycl::event stage_event = dequant_event;
            std::vector<sycl::event> stage_deps = {dequant_event};

            const int64_t block_size = std::min(max_slm_chunk, chunk_size);
            int64_t h_start = 1;
            if (block_size > 1) {
                const int64_t num_blocks = element_count / block_size;
                stage_event = hadamard_block_local_batched(kq, scratch, block_size, num_blocks, stage_deps);
                if (profiling) {
                    stage_event.wait();
                    inverse_ns += event_duration_ns(stage_event);
                }
                stage_deps = {stage_event};
                h_start = block_size;
            }

            for (int64_t h = h_start; h < chunk_size; h <<= 1) {
                stage_event = (h >= 4)
                    ? hadamard_stage_global_batched_vec4(kq, scratch, chunk_size, num_chunks, h, stage_deps)
                    : hadamard_stage_global_batched(kq, scratch, chunk_size, num_chunks, h, stage_deps);
                if (profiling) {
                    stage_event.wait();
                    inverse_ns += event_duration_ns(stage_event);
                }
                stage_deps = {stage_event};
            }
            had_event = scale_buffer(kq, scratch, element_count, inv_sqrt_n, {stage_event});
            if (profiling) {
                had_event.wait();
                inverse_ns += event_duration_ns(had_event);
                record_stage(QuantStage::HadamardInverse, inverse_ns);
            }
        }

        // Step 3: Inverse precond + write to dst (vec4 fast path when contiguous).
        const bool write_fast_contig = (stride == 1) && !(rh && (perm || signs)) &&
                                        (element_count % 4 == 0);
        sycl::event write_event;
        if constexpr (kv_has_vec4_v<KVType>) {
            if (write_fast_contig) {
                write_event = precond_writeback_contiguous_vec4<KVType>(kq, scratch, dst, element_count, {had_event});
            } else {
                const int64_t global_size = ((element_count + WG_SIZE - 1) / WG_SIZE) * WG_SIZE;
                write_event = kq.submit([&](sycl::handler& cgh) {
                    cgh.depends_on({had_event});
                    cgh.parallel_for(
                        sycl::nd_range<1>(static_cast<size_t>(global_size), WG_SIZE),
                        [=](sycl::nd_item<1> item) {
                            const int64_t gid = static_cast<int64_t>(item.get_global_id(0));
                            if (gid >= element_count) return;
                            int64_t chunk_id = gid / chunk_size;
                            int64_t i = gid % chunk_size;
                            int64_t offset = is_per_channel
                                ? (chunk_id / stride) * single_layer_numel + (chunk_id % stride)
                                : chunk_id * chunk_size;

                            float v = scratch[gid];
                            if (rh && (perm || signs)) {
                                if (signs) v *= signs[i];
                                int64_t dst_idx = perm ? static_cast<int64_t>(perm[i]) : i;
                                dst[dst_idx * stride + offset] = static_cast<KVType>(v);
                            } else {
                                dst[i * stride + offset] = static_cast<KVType>(v);
                            }
                        });
                });
            }
        } else {
            const int64_t global_size = ((element_count + WG_SIZE - 1) / WG_SIZE) * WG_SIZE;
            write_event = kq.submit([&](sycl::handler& cgh) {
                cgh.depends_on({had_event});
                cgh.parallel_for(
                    sycl::nd_range<1>(static_cast<size_t>(global_size), WG_SIZE),
                    [=](sycl::nd_item<1> item) {
                        const int64_t gid = static_cast<int64_t>(item.get_global_id(0));
                        if (gid >= element_count) return;
                        int64_t chunk_id = gid / chunk_size;
                        int64_t i = gid % chunk_size;
                        int64_t offset = is_per_channel
                            ? (chunk_id / stride) * single_layer_numel + (chunk_id % stride)
                            : chunk_id * chunk_size;

                        float v = scratch[gid];
                        if (rh && (perm || signs)) {
                            if (signs) v *= signs[i];
                            int64_t dst_idx = perm ? static_cast<int64_t>(perm[i]) : i;
                            dst[dst_idx * stride + offset] = static_cast<KVType>(v);
                        } else {
                            dst[i * stride + offset] = static_cast<KVType>(v);
                        }
                    });
            });
        }
        if (profiling) {
            write_event.wait();
            record_stage(QuantStage::PrecondWriteback, event_duration_ns(write_event));
        }

        // Success: hand scratch off to the async free (chained on write_event).
        scratch_guard.release();
        kq.submit([&](sycl::handler& cgh) {
            cgh.depends_on(write_event);
            cgh.host_task([=, &kq]() { sycl::free(scratch, kq); });
        });

        return write_event;
    }
}

// ---------------------------------------------------------------------------
// 4-bit packing kernel
// ---------------------------------------------------------------------------
class PackInt4Kernel;

sycl::event pack_int4_sycl(
    sycl::queue& q,
    const int8_t* logical,
    int8_t* packed,
    int64_t logical_count,
    const std::vector<sycl::event>& deps)
{
    const int64_t packed_count = (logical_count + 1) / 2;
    const int64_t global_size = ((packed_count + WG_SIZE - 1) / WG_SIZE) * WG_SIZE;

    return q.submit([&](sycl::handler& cgh) {
        cgh.depends_on(deps);
        cgh.parallel_for<PackInt4Kernel>(
            sycl::nd_range<1>(static_cast<size_t>(global_size), WG_SIZE),
            [=](sycl::nd_item<1> item) {
                const int64_t idx = static_cast<int64_t>(item.get_global_id(0));
                if (idx >= packed_count) return;

                int64_t lo_idx = idx * 2;
                int64_t hi_idx = lo_idx + 1;
                uint8_t lo_nibble = static_cast<uint8_t>(logical[lo_idx]) & 0x0F;
                uint8_t hi_nibble = (hi_idx < logical_count)
                    ? (static_cast<uint8_t>(logical[hi_idx]) & 0x0F)
                    : 0;
                packed[idx] = static_cast<int8_t>(lo_nibble | (hi_nibble << 4));
            });
    });
}

// ---------------------------------------------------------------------------
// 4-bit unpacking kernel
// ---------------------------------------------------------------------------
class UnpackInt4Kernel;

sycl::event unpack_int4_sycl(
    sycl::queue& q,
    const int8_t* packed,
    int8_t* logical,
    int64_t logical_count,
    const std::vector<sycl::event>& deps)
{
    const int64_t global_size = ((logical_count + WG_SIZE - 1) / WG_SIZE) * WG_SIZE;

    return q.submit([&](sycl::handler& cgh) {
        cgh.depends_on(deps);
        cgh.parallel_for<UnpackInt4Kernel>(
            sycl::nd_range<1>(static_cast<size_t>(global_size), WG_SIZE),
            [=](sycl::nd_item<1> item) {
                const int64_t idx = static_cast<int64_t>(item.get_global_id(0));
                if (idx >= logical_count) return;

                int64_t byte_idx = idx / 2;
                uint8_t byte = static_cast<uint8_t>(packed[byte_idx]);
                uint8_t nibble = ((idx & 1) == 0)
                    ? (byte & 0x0F)
                    : ((byte >> 4) & 0x0F);
                // Sign-extend 4-bit: if bit 3 set, value is negative
                int8_t value = (nibble >= 8)
                    ? static_cast<int8_t>(static_cast<int>(nibble) - 16)
                    : static_cast<int8_t>(nibble);
                logical[idx] = value;
            });
    });
}

// ---------------------------------------------------------------------------
// Fused [layers, tokens, head_num*head_dim] -> split
// [layers*head_num, tokens, head_dim] gather, used only when a fused-source
// quantize can't take the SLM path (which reads the fused layout in place).
// ---------------------------------------------------------------------------
template<typename KVType>
class SplitFusedHeadsKernel;

template<typename KVType>
static sycl::event split_fused_heads_sycl(
    sycl::queue& q,
    const KVType* src,
    KVType* dst,
    int64_t element_count,
    int64_t tokens,
    int64_t head_num,
    int64_t head_dim,
    const std::vector<sycl::event>& deps)
{
    const int64_t unit_elems = tokens * head_dim;
    const int64_t hidden = head_num * head_dim;
    const int64_t global_size = ((element_count + WG_SIZE - 1) / WG_SIZE) * WG_SIZE;
    return q.submit([&](sycl::handler& cgh) {
        cgh.depends_on(deps);
        cgh.parallel_for<SplitFusedHeadsKernel<KVType>>(
            sycl::nd_range<1>(static_cast<size_t>(global_size), WG_SIZE),
            [=](sycl::nd_item<1> item) {
                const int64_t i = static_cast<int64_t>(item.get_global_id(0));
                if (i >= element_count) return;
                const int64_t unit = i / unit_elems;
                const int64_t r = i % unit_elems;
                const int64_t t = r / head_dim;
                const int64_t d = r % head_dim;
                dst[i] = src[((unit / head_num) * tokens + t) * hidden
                             + (unit % head_num) * head_dim + d];
            });
    });
}

// Inverse of split_fused_heads_sycl, for fused-dst dequantize off the SLM path.
template<typename KVType>
class MergeFusedHeadsKernel;

template<typename KVType>
static sycl::event merge_fused_heads_sycl(
    sycl::queue& q,
    const KVType* src,
    KVType* dst,
    int64_t element_count,
    int64_t tokens,
    int64_t head_num,
    int64_t head_dim,
    const std::vector<sycl::event>& deps)
{
    const int64_t unit_elems = tokens * head_dim;
    const int64_t hidden = head_num * head_dim;
    const int64_t global_size = ((element_count + WG_SIZE - 1) / WG_SIZE) * WG_SIZE;
    return q.submit([&](sycl::handler& cgh) {
        cgh.depends_on(deps);
        cgh.parallel_for<MergeFusedHeadsKernel<KVType>>(
            sycl::nd_range<1>(static_cast<size_t>(global_size), WG_SIZE),
            [=](sycl::nd_item<1> item) {
                const int64_t i = static_cast<int64_t>(item.get_global_id(0));
                if (i >= element_count) return;
                const int64_t unit = i / unit_elems;
                const int64_t r = i % unit_elems;
                const int64_t t = r / head_dim;
                const int64_t d = r % head_dim;
                dst[((unit / head_num) * tokens + t) * hidden
                    + (unit % head_num) * head_dim + d] = src[i];
            });
    });
}

template<typename KVType>
class MergeFusedHeadsPagedKernel;
template<typename KVType>
class MergeFusedHeadsPagedVecKernel;

// MergeFusedHeadsKernel's paged variant: scatters the split [unit, token, head_dim] layout into
// the engine's paged KV (one contiguous head row per write). Blocks below `skip_blocks` already
// hold valid KV and are left untouched.
template<typename KVType>
static sycl::event merge_fused_heads_paged_sycl(
    sycl::queue& q,
    const KVType* src,
    int64_t element_count,
    int64_t tokens,
    int64_t head_num,
    int64_t head_dim,
    const sycl_quantization_args& args,
    const std::vector<sycl::event>& deps)
{
    const int64_t unit_elems = tokens * head_dim;
    const int64_t hidden = head_num * head_dim;
    const uintptr_t* layer_ptrs = args.paged_layer_ptrs;
    const int64_t* block_ids = args.paged_block_ids;
    const int64_t block_size = args.paged_block_size > 0 ? args.paged_block_size : 1;
    const int64_t block_stride = args.paged_block_stride;
    const int64_t num_blocks = args.paged_num_blocks;
    const int64_t skip_blocks = args.paged_skip_blocks;
    // One work-item moves 16 bytes (VEC elements of one head row) so the block/row address is
    // resolved once per vector instead of once per element. Rows are VEC-aligned because
    // head_dim % VEC == 0; the destination base alignment lives on the device, so each vector
    // re-checks it and falls back to scalar stores.
    constexpr int64_t VEC = static_cast<int64_t>(16 / sizeof(KVType));
    if (head_dim % VEC == 0 && element_count % VEC == 0 &&
        (reinterpret_cast<uintptr_t>(src) % 16) == 0 &&
        ((hidden * static_cast<int64_t>(sizeof(KVType))) % 16) == 0 &&
        ((block_stride * static_cast<int64_t>(sizeof(KVType))) % 16) == 0) {
        const int64_t vec_count = element_count / VEC;
        const int64_t vglobal = ((vec_count + WG_SIZE - 1) / WG_SIZE) * WG_SIZE;
        return q.submit([&](sycl::handler& cgh) {
            cgh.depends_on(deps);
            cgh.parallel_for<MergeFusedHeadsPagedVecKernel<KVType>>(
                sycl::nd_range<1>(static_cast<size_t>(vglobal), WG_SIZE),
                [=](sycl::nd_item<1> item) {
                    const int64_t v = static_cast<int64_t>(item.get_global_id(0));
                    if (v >= vec_count) return;
                    const int64_t i = v * VEC;
                    const int64_t unit = i / unit_elems;
                    const int64_t r = i - unit * unit_elems;
                    const int64_t t = r / head_dim;
                    const int64_t d = r - t * head_dim;
                    const int64_t block_slot = t / block_size;
                    if (block_slot < skip_blocks) return;
                    const int64_t block = block_ids[block_slot];
                    if (block < 0 || block >= num_blocks) __builtin_trap();
                    const int64_t head = unit % head_num;
                    KVType* dst = reinterpret_cast<KVType*>(layer_ptrs[unit / head_num]) +
                                  block * block_stride + (t - block_slot * block_size) * hidden +
                                  head * head_dim + d;
                    if ((reinterpret_cast<uintptr_t>(dst) % 16) == 0) {
                        *reinterpret_cast<sycl::uint4*>(dst) =
                            *reinterpret_cast<const sycl::uint4*>(src + i);
                    } else {
                        for (int64_t k = 0; k < VEC; ++k) dst[k] = src[i + k];
                    }
                });
        });
    }
    const int64_t global_size = ((element_count + WG_SIZE - 1) / WG_SIZE) * WG_SIZE;
    return q.submit([&](sycl::handler& cgh) {
        cgh.depends_on(deps);
        cgh.parallel_for<MergeFusedHeadsPagedKernel<KVType>>(
            sycl::nd_range<1>(static_cast<size_t>(global_size), WG_SIZE),
            [=](sycl::nd_item<1> item) {
                const int64_t i = static_cast<int64_t>(item.get_global_id(0));
                if (i >= element_count) return;
                const int64_t unit = i / unit_elems;
                const int64_t r = i % unit_elems;
                const int64_t t = r / head_dim;
                const int64_t d = r % head_dim;
                const int64_t block_slot = t / block_size;
                if (block_slot < skip_blocks) return;
                const int64_t block = block_ids[block_slot];
                if (block < 0 || block >= num_blocks) __builtin_trap();
                reinterpret_cast<KVType*>(layer_ptrs[unit / head_num])
                    [block * block_stride + (t % block_size) * hidden
                     + (unit % head_num) * head_dim + d] = src[i];
            });
    });
}

// ---------------------------------------------------------------------------
// Top-level quantize dispatch (handles qbit=4 packing)
// ---------------------------------------------------------------------------
// ---------------------------------------------------------------------------
// Tiny-chunk per_channel kernels (4-bit, no RH)
// ---------------------------------------------------------------------------
// per_channel quantizes one column per chunk. For Mamba conv the chunk is only
// blocks * kernel_history (3, 6, ...) elements while there are conv_dim columns
// per layer, so the general kernels launch ~10^5 work-groups of 256 threads that
// each handle a handful of values (and, for odd chunk sizes, add a malloc and a
// separate pack launch). These kernels give each chunk (or pair of chunks) to one
// work-item and reproduce the general kernels' wire formats byte for byte:
//   even chunk_size: nibbles packed chunk-contiguously (two consecutive rows of a
//                    channel per byte), as the fused Pack4Bit kernel does;
//   odd chunk_size:  nibbles packed over the flat physical index (two adjacent
//                    channels of a row per byte), as pack_int4_sycl does.
std::atomic<bool> g_tiny_chunk_kernel_enabled{true};

constexpr int64_t kTinyChunkMax = 64;

// Whether the tiny-chunk kernels apply: 4-bit per_channel, no RH, no fused head
// layout, a small chunk, and (for odd chunks) an even channel count so adjacent
// channels pair up inside a byte.
bool use_tiny_per_channel(const sycl_quantization_args& args, int64_t element_count,
                          int64_t fused_head_num) {
    if (!g_tiny_chunk_kernel_enabled.load(std::memory_order_relaxed)) return false;
    if (args.qbit != 4 || args.scaling_method != "per_channel" || args.rh ||
        fused_head_num > 0 || args.head_dim <= 0) return false;
    const int64_t layers = args.num_layers > 0 ? args.num_layers : 1;
    const int64_t chunk_size = element_count / (layers * args.head_dim);
    if (chunk_size <= 0 || chunk_size > kTinyChunkMax) return false;
    return chunk_size % 2 == 0 || args.head_dim % 2 == 0;
}

template<typename KVType> class TinyQuantEvenKernel;
template<typename KVType> class TinyQuantOddKernel;
template<typename KVType> class TinyDequantEvenKernel;
template<typename KVType> class TinyDequantOddKernel;

// Scale / zero point from a chunk's min and max, exactly as the general kernels.
inline void tiny_scale(float lmin, float lmax, bool asym, float qmin_f, float qmax_f,
                       float& scale, float& zeropoint) {
    scale = 0.0f;
    zeropoint = 0.0f;
    if (asym) {
        scale = (lmax - lmin) / (qmax_f - qmin_f);
        zeropoint = lmin - qmin_f * scale;
    } else {
        scale = sycl::fmax(sycl::fabs(lmin), sycl::fabs(lmax)) / qmax_f;
    }
}

inline int tiny_q(float v, float zeropoint, float inv_scale, float qmin_f, float qmax_f) {
    return static_cast<int>(
        sycl::clamp(sycl::round((v - zeropoint) * inv_scale), qmin_f, qmax_f));
}

inline uint8_t tiny_nibble(int q) {
    return static_cast<uint8_t>(static_cast<int8_t>(q)) & 0x0F;
}

template<typename KVType>
sycl::event tiny_quantize_per_channel(
    sycl::queue& q, const KVType* src, int8_t* dst, float* scales_out, float* zps_out,
    int64_t element_count, const sycl_quantization_args& args,
    const std::vector<sycl::event>& deps)
{
    const int64_t layers = args.num_layers > 0 ? args.num_layers : 1;
    const int64_t head_dim = args.head_dim;
    const int64_t chunk_size = element_count / (layers * head_dim);
    const int64_t single_layer_numel = chunk_size * head_dim;
    const StateAddr addr = make_state_addr(args, single_layer_numel);
    const bool asym = args.asym;
    const float qmax_f = static_cast<float>((1 << (args.qbit - 1)) - 1);
    const float qmin_f = static_cast<float>(-(1 << (args.qbit - 1)));

    if (chunk_size % 2 == 0) {
        const int64_t num_chunks = layers * head_dim;
        return q.submit([&](sycl::handler& cgh) {
            cgh.depends_on(deps);
            cgh.parallel_for<TinyQuantEvenKernel<KVType>>(
                sycl::range<1>(static_cast<size_t>(num_chunks)), [=](sycl::id<1> id) {
                    const int64_t chunk_id = static_cast<int64_t>(id[0]);
                    const int64_t offset = (chunk_id / head_dim) * single_layer_numel +
                                           (chunk_id % head_dim);
                    float v[kTinyChunkMax];
                    float lmin = std::numeric_limits<float>::max();
                    float lmax = std::numeric_limits<float>::lowest();
                    for (int64_t i = 0; i < chunk_size; ++i) {
                        v[i] = static_cast<float>(*addr.ptr(src, i * head_dim + offset));
                        lmin = sycl::fmin(lmin, v[i]);
                        lmax = sycl::fmax(lmax, v[i]);
                    }
                    float scale, zeropoint;
                    tiny_scale(lmin, lmax, asym, qmin_f, qmax_f, scale, zeropoint);
                    scales_out[chunk_id] = scale;
                    zps_out[chunk_id] = zeropoint;
                    const float inv_scale = (scale != 0.0f) ? (1.0f / scale) : 0.0f;
                    int8_t* out = dst + chunk_id * (chunk_size / 2);
                    for (int64_t p = 0; p < chunk_size / 2; ++p) {
                        const uint8_t lo = tiny_nibble(
                            tiny_q(v[2 * p], zeropoint, inv_scale, qmin_f, qmax_f));
                        const uint8_t hi = tiny_nibble(
                            tiny_q(v[2 * p + 1], zeropoint, inv_scale, qmin_f, qmax_f));
                        out[p] = static_cast<int8_t>(lo | (hi << 4));
                    }
                });
        });
    }
    const int64_t num_pairs = layers * (head_dim / 2);
    return q.submit([&](sycl::handler& cgh) {
        cgh.depends_on(deps);
        cgh.parallel_for<TinyQuantOddKernel<KVType>>(
            sycl::range<1>(static_cast<size_t>(num_pairs)), [=](sycl::id<1> id) {
                const int64_t pid = static_cast<int64_t>(id[0]);
                const int64_t layer = pid / (head_dim / 2);
                const int64_t c0 = 2 * (pid % (head_dim / 2));
                const int64_t base = layer * single_layer_numel;
                float v0[kTinyChunkMax], v1[kTinyChunkMax];
                float mn0 = std::numeric_limits<float>::max();
                float mx0 = std::numeric_limits<float>::lowest();
                float mn1 = mn0, mx1 = mx0;
                for (int64_t i = 0; i < chunk_size; ++i) {
                    v0[i] = static_cast<float>(*addr.ptr(src, base + i * head_dim + c0));
                    v1[i] = static_cast<float>(*addr.ptr(src, base + i * head_dim + c0 + 1));
                    mn0 = sycl::fmin(mn0, v0[i]);
                    mx0 = sycl::fmax(mx0, v0[i]);
                    mn1 = sycl::fmin(mn1, v1[i]);
                    mx1 = sycl::fmax(mx1, v1[i]);
                }
                float s0, z0, s1, z1;
                tiny_scale(mn0, mx0, asym, qmin_f, qmax_f, s0, z0);
                tiny_scale(mn1, mx1, asym, qmin_f, qmax_f, s1, z1);
                const int64_t chunk0 = layer * head_dim + c0;
                scales_out[chunk0] = s0;
                zps_out[chunk0] = z0;
                scales_out[chunk0 + 1] = s1;
                zps_out[chunk0 + 1] = z1;
                const float is0 = (s0 != 0.0f) ? (1.0f / s0) : 0.0f;
                const float is1 = (s1 != 0.0f) ? (1.0f / s1) : 0.0f;
                for (int64_t i = 0; i < chunk_size; ++i) {
                    const uint8_t lo = tiny_nibble(tiny_q(v0[i], z0, is0, qmin_f, qmax_f));
                    const uint8_t hi = tiny_nibble(tiny_q(v1[i], z1, is1, qmin_f, qmax_f));
                    dst[(base + i * head_dim + c0) / 2] = static_cast<int8_t>(lo | (hi << 4));
                }
            });
    });
}

inline float tiny_unpack(uint8_t nibble) {
    return static_cast<float>(
        (nibble >= 8) ? static_cast<int8_t>(static_cast<int>(nibble) - 16)
                      : static_cast<int8_t>(nibble));
}

template<typename KVType>
sycl::event tiny_dequantize_per_channel(
    sycl::queue& q, const int8_t* src, KVType* dst, const float* scales_in,
    const float* zps_in, int64_t element_count, const sycl_quantization_args& args,
    const std::vector<sycl::event>& deps)
{
    const int64_t layers = args.num_layers > 0 ? args.num_layers : 1;
    const int64_t head_dim = args.head_dim;
    const int64_t chunk_size = element_count / (layers * head_dim);
    const int64_t single_layer_numel = chunk_size * head_dim;
    const StateAddr addr = make_state_addr(args, single_layer_numel);

    if (chunk_size % 2 == 0) {
        const int64_t num_chunks = layers * head_dim;
        return q.submit([&](sycl::handler& cgh) {
            cgh.depends_on(deps);
            cgh.parallel_for<TinyDequantEvenKernel<KVType>>(
                sycl::range<1>(static_cast<size_t>(num_chunks)), [=](sycl::id<1> id) {
                    const int64_t chunk_id = static_cast<int64_t>(id[0]);
                    const int64_t offset = (chunk_id / head_dim) * single_layer_numel +
                                           (chunk_id % head_dim);
                    const float scale = scales_in[chunk_id];
                    const float zeropoint = zps_in[chunk_id];
                    const int8_t* in = src + chunk_id * (chunk_size / 2);
                    for (int64_t p = 0; p < chunk_size / 2; ++p) {
                        const uint8_t byte = static_cast<uint8_t>(in[p]);
                        if (KVType* o = addr.wptr(dst, (2 * p) * head_dim + offset)) {
                            *o = static_cast<KVType>(tiny_unpack(byte & 0x0F) * scale + zeropoint);
                        }
                        if (KVType* o = addr.wptr(dst, (2 * p + 1) * head_dim + offset)) {
                            *o = static_cast<KVType>(
                                tiny_unpack((byte >> 4) & 0x0F) * scale + zeropoint);
                        }
                    }
                });
        });
    }
    const int64_t num_pairs = layers * (head_dim / 2);
    return q.submit([&](sycl::handler& cgh) {
        cgh.depends_on(deps);
        cgh.parallel_for<TinyDequantOddKernel<KVType>>(
            sycl::range<1>(static_cast<size_t>(num_pairs)), [=](sycl::id<1> id) {
                const int64_t pid = static_cast<int64_t>(id[0]);
                const int64_t layer = pid / (head_dim / 2);
                const int64_t c0 = 2 * (pid % (head_dim / 2));
                const int64_t base = layer * single_layer_numel;
                const int64_t chunk0 = layer * head_dim + c0;
                const float s0 = scales_in[chunk0], z0 = zps_in[chunk0];
                const float s1 = scales_in[chunk0 + 1], z1 = zps_in[chunk0 + 1];
                for (int64_t i = 0; i < chunk_size; ++i) {
                    const int64_t flat = base + i * head_dim + c0;
                    const uint8_t byte = static_cast<uint8_t>(src[flat / 2]);
                    if (KVType* o = addr.wptr(dst, flat)) {
                        *o = static_cast<KVType>(tiny_unpack(byte & 0x0F) * s0 + z0);
                    }
                    if (KVType* o = addr.wptr(dst, flat + 1)) {
                        *o = static_cast<KVType>(tiny_unpack((byte >> 4) & 0x0F) * s1 + z1);
                    }
                }
            });
    });
}

void set_tiny_chunk_kernel_enabled(bool enabled)
{
    g_tiny_chunk_kernel_enabled.store(enabled, std::memory_order_relaxed);
}

bool tiny_chunk_kernel_enabled()
{
    return g_tiny_chunk_kernel_enabled.load(std::memory_order_relaxed);
}

bool paged_fused_quantize_supported(sycl::queue& q, int64_t head_dim)
{
    return !quant_profile_is_enabled() && head_dim > 0 && head_dim <= get_max_slm_chunk(q);
}

// ---------------------------------------------------------------------------
// rh with per_channel scaling: the Hadamard runs along the channel axis (one token row of head_dim), then the
// per-channel statistics run over the rotated rows. Quantize rotates into an fp32 split [unit, token, head_dim]
// scratch and runs the plain per_channel kernel on it; dequantize runs the plain kernel into the scratch and
// rotates back into the destination layout (split, fused, or paged).
// ---------------------------------------------------------------------------
// Where row `row` of the rotation lives in the external (split / fused / paged) layout.
struct RotateGeom {
    int64_t hd, tokens, fused_heads, hidden;
    const uintptr_t* layer_ptrs;
    const int64_t* block_ids;
    int64_t block_size, block_stride, num_blocks, skip_blocks;

    RotateGeom(const sycl_quantization_args& args, int64_t tokens_, bool inverse)
        : hd(args.head_dim), tokens(tokens_),
          fused_heads(inverse ? args.fused_dst_head_num : args.fused_src_head_num),
          hidden(fused_heads * args.head_dim),
          layer_ptrs(args.paged_layer_ptrs), block_ids(args.paged_block_ids),
          block_size(args.paged_block_size > 0 ? args.paged_block_size : 1),
          block_stride(args.paged_block_stride), num_blocks(args.paged_num_blocks),
          skip_blocks(args.paged_skip_blocks) {}

    // Row start in `flat` (split / fused layouts) or in paged KV; nullptr when the row is skipped.
    template<typename T>
    T* row_ptr(T* flat, int64_t row, bool inverse) const {
        if (fused_heads == 0) return flat + row * hd;
        const int64_t unit = row / tokens;
        const int64_t t = row % tokens;
        const int64_t layer = unit / fused_heads;
        const int64_t head = unit % fused_heads;
        if (layer_ptrs == nullptr) return flat + (layer * tokens + t) * hidden + head * hd;
        const int64_t slot = t / block_size;
        if (inverse && slot < skip_blocks) return nullptr;
        const int64_t block = block_ids[slot];
        if (block < 0 || block >= num_blocks) __builtin_trap();
        return reinterpret_cast<T*>(layer_ptrs[layer]) + block * block_stride + (t % block_size) * hidden + head * hd;
    }
};

template<typename KVType, bool Inverse>
class RotateRowsKernel;
template<typename KVType, bool Inverse, int E>
class RotateRowsSgKernel;

// Rotation of every row of head_dim along the channel axis between the external layout (`ext_src` for the forward
// direction, `ext_dst` for the inverse) and the split fp32 `scratch` rows: forward is out[i] = in[perm[i]] * signs[i]
// then the Hadamard; the inverse is the Hadamard then x[perm[i]] = y[i] * signs[i] (blocks below paged_skip_blocks are
// left untouched).
// head_dim of 64..1024 runs one sub-group per row (E = head_dim / 32 elements per lane: the low stages in registers, the
// last five over xor shuffles, no SLM); other head_dims take the SLM kernel with one work-group per row.
template<typename KVType, bool Inverse, int E>
static sycl::event rotate_rows_sg(
    sycl::queue& q, const KVType* ext_src, KVType* ext_dst, float* scratch, int64_t rows,
    const RotateGeom& g, const int32_t* perm, const float* signs, const std::vector<sycl::event>& deps)
{
    constexpr int kRowsPerGroup = 4;
    const int64_t hd = g.hd;
    const float inv_sqrt_n = 1.0f / sycl::sqrt(static_cast<float>(hd));
    const int64_t groups = (rows + kRowsPerGroup - 1) / kRowsPerGroup;
    return q.submit([&](sycl::handler& cgh) {
        cgh.depends_on(deps);
        cgh.parallel_for<RotateRowsSgKernel<KVType, Inverse, E>>(
            sycl::nd_range<1>(static_cast<size_t>(groups * kRowsPerGroup * kSgLanes),
                              static_cast<size_t>(kRowsPerGroup * kSgLanes)),
            [=](sycl::nd_item<1> item) [[sycl::reqd_sub_group_size(32)]] {
                auto sg = item.get_sub_group();
                const int lane = static_cast<int>(sg.get_local_id()[0]);
                const int64_t row = static_cast<int64_t>(item.get_group(0)) * kRowsPerGroup
                    + static_cast<int64_t>(sg.get_group_id()[0]);
                if (row >= rows) return;  // uniform per sub-group
                KVType* ext = g.row_ptr(Inverse ? ext_dst : const_cast<KVType*>(ext_src), row, Inverse);
                if (ext == nullptr) return;
                float* rot = scratch + row * hd;
                const int64_t k0 = static_cast<int64_t>(lane) * E;
                float x[E];
                if constexpr (!Inverse) {
                    if (perm == nullptr) {
                        sg_load_lane_row<KVType, E>(ext + k0, x);
                    } else {
                        #pragma unroll
                        for (int j = 0; j < E; ++j) x[j] = static_cast<float>(ext[perm[k0 + j]]);
                    }
                    if (signs != nullptr) {
                        #pragma unroll
                        for (int j = 0; j < E; ++j) x[j] *= signs[k0 + j];
                    }
                } else {
                    sg_load_lane_row<float, E>(rot + k0, x);
                }
                #pragma unroll
                for (int h = 1; h < E; h <<= 1) {
                    #pragma unroll
                    for (int j = 0; j < E; ++j) {
                        if ((j & h) == 0) {
                            const float a = x[j], b = x[j | h];
                            x[j] = a + b;
                            x[j | h] = a - b;
                        }
                    }
                }
                #pragma unroll
                for (int mask = 1; mask < kSgLanes; mask <<= 1) {
                    const bool upper = (lane & mask) != 0;
                    #pragma unroll
                    for (int j = 0; j < E; ++j) {
                        const float u = sycl::permute_group_by_xor(sg, x[j], static_cast<uint32_t>(mask));
                        x[j] = upper ? (u - x[j]) : (x[j] + u);
                    }
                }
                #pragma unroll
                for (int j = 0; j < E; ++j) x[j] *= inv_sqrt_n;
                if constexpr (!Inverse) {
                    sg_store_lane_row<float, E>(rot + k0, x);
                } else if (perm == nullptr && signs == nullptr) {
                    sg_store_lane_row<KVType, E>(ext + k0, x);
                } else {
                    #pragma unroll
                    for (int j = 0; j < E; ++j) {
                        ext[perm != nullptr ? perm[k0 + j] : k0 + j] =
                            static_cast<KVType>(signs != nullptr ? x[j] * signs[k0 + j] : x[j]);
                    }
                }
            });
    });
}

template<typename KVType, bool Inverse>
static sycl::event rotate_rows_slm(
    sycl::queue& q, const KVType* ext_src, KVType* ext_dst, float* scratch, int64_t rows,
    const RotateGeom& g, const int32_t* perm, const float* signs, const std::vector<sycl::event>& deps)
{
    const int64_t hd = g.hd;
    int log_hd = 0;
    while ((int64_t{1} << log_hd) < hd) ++log_hd;
    const float inv_sqrt_n = 1.0f / sycl::sqrt(static_cast<float>(hd));
    const int64_t wg = std::max<int64_t>(hd / 2, 1);
    return q.submit([&](sycl::handler& cgh) {
        cgh.depends_on(deps);
        sycl::local_accessor<float, 1> slm(sycl::range<1>(static_cast<size_t>(hd)), cgh);
        cgh.parallel_for<RotateRowsKernel<KVType, Inverse>>(
            sycl::nd_range<1>(static_cast<size_t>(rows * wg), static_cast<size_t>(wg)),
            [=](sycl::nd_item<1> item) {
                const int64_t row = static_cast<int64_t>(item.get_group(0));
                const int64_t tid = static_cast<int64_t>(item.get_local_id(0));
                KVType* ext = g.row_ptr(Inverse ? ext_dst : const_cast<KVType*>(ext_src), row, Inverse);
                if (ext == nullptr) return;  // uniform per work-group
                for (int64_t i = tid; i < hd; i += wg) {
                    if constexpr (!Inverse) {
                        float v = static_cast<float>(ext[perm != nullptr ? perm[i] : i]);
                        slm[static_cast<size_t>(i)] = signs != nullptr ? v * signs[i] : v;
                    } else {
                        slm[static_cast<size_t>(i)] = scratch[row * hd + i];
                    }
                }
                item.barrier(sycl::access::fence_space::local_space);
                for (int s = 0; s < log_hd; ++s) {
                    const int64_t lo_mask = (int64_t{1} << s) - 1;
                    for (int64_t p = tid; p < hd / 2; p += wg) {
                        const size_t i0 = static_cast<size_t>(((p >> s) << (s + 1)) | (p & lo_mask));
                        const size_t i1 = i0 + (size_t{1} << s);
                        const float a = slm[i0];
                        const float b = slm[i1];
                        slm[i0] = a + b;
                        slm[i1] = a - b;
                    }
                    item.barrier(sycl::access::fence_space::local_space);
                }
                for (int64_t i = tid; i < hd; i += wg) {
                    const float v = slm[static_cast<size_t>(i)] * inv_sqrt_n;
                    if constexpr (!Inverse) {
                        scratch[row * hd + i] = v;
                    } else {
                        ext[perm != nullptr ? perm[i] : i] = static_cast<KVType>(signs != nullptr ? v * signs[i] : v);
                    }
                }
            });
    });
}

template<typename KVType, bool Inverse>
static sycl::event rotate_rows_sycl(
    sycl::queue& q, const KVType* ext_src, KVType* ext_dst, float* scratch, int64_t units, int64_t tokens,
    const sycl_quantization_args& args, const std::vector<sycl::event>& deps)
{
    const RotateGeom g(args, tokens, Inverse);
    const int64_t rows = units * tokens;
    const int64_t hd = args.head_dim;
    const bool sg_ok = hd >= 2 * kSgLanes && hd <= 32 * kSgLanes && device_supports_sub_group_32(q);
    auto launch_sg = [&](auto e) {
        return rotate_rows_sg<KVType, Inverse, decltype(e)::value>(
            q, ext_src, ext_dst, scratch, rows, g, args.perm, args.signs, deps);
    };
    if (sg_ok) {
        switch (hd) {
            case 64:   return launch_sg(std::integral_constant<int, 2>{});
            case 128:  return launch_sg(std::integral_constant<int, 4>{});
            case 256:  return launch_sg(std::integral_constant<int, 8>{});
            case 512:  return launch_sg(std::integral_constant<int, 16>{});
            case 1024: return launch_sg(std::integral_constant<int, 32>{});
            default: break;
        }
    }
    return rotate_rows_slm<KVType, Inverse>(q, ext_src, ext_dst, scratch, rows, g, args.perm, args.signs, deps);
}


// ---------------------------------------------------------------------------
// kvbundle rotation (args.bundle_mode != 0). One sub-group per (table row, token, Hadamard block): the lane owns
// E = block / 32 elements of the block, gathers x[perm[i]] * signs[i] from the external fused / paged layout, runs the
// block Hadamard (low stages in registers, last five over xor shuffles) and writes the rotated channel i of the
// plane to the split fp32 scratch [layer * fused_heads + virtual head][token][head_dim]; the inverse reads the
// scratch, runs the Hadamard again and scatters x[perm[i]] = y[i] * signs[i] back. See quant_sycl.hpp for the layouts.
// ---------------------------------------------------------------------------
template<typename KVType, bool Inverse, int E>
class BundleRotateKernel;

template<typename KVType, bool Inverse, int E>
static sycl::event bundle_rotate_sg(
    sycl::queue& q, const KVType* ext_src, KVType* ext_dst, float* scratch, int64_t layers, int64_t tokens,
    const sycl_quantization_args& args, const std::vector<sycl::event>& deps)
{
    const RotateGeom g(args, tokens, Inverse);
    const int64_t hd = args.head_dim;
    const int64_t fh = Inverse ? args.fused_dst_head_num : args.fused_src_head_num;
    const bool per_layer = args.bundle_mode == 2;
    const int64_t planes = per_layer ? 2 : fh;
    const int64_t width = per_layer ? (fh / 2) * hd : hd;
    const int64_t block = args.bundle_block;
    const int64_t nblk = width / block;
    const int64_t items = layers * planes * tokens * nblk;
    const int32_t* tperm = args.bundle_perm;
    const float* tsigns = args.bundle_signs;
    const float inv_sqrt_n = 1.0f / sycl::sqrt(static_cast<float>(block));
    constexpr int kSgPerGroup = 4;
    const int64_t groups = (items + kSgPerGroup - 1) / kSgPerGroup;
    return q.submit([&](sycl::handler& cgh) {
        cgh.depends_on(deps);
        cgh.parallel_for<BundleRotateKernel<KVType, Inverse, E>>(
            sycl::nd_range<1>(static_cast<size_t>(groups * kSgPerGroup * kSgLanes),
                              static_cast<size_t>(kSgPerGroup * kSgLanes)),
            [=](sycl::nd_item<1> item) [[sycl::reqd_sub_group_size(32)]] {
                auto sg = item.get_sub_group();
                const int lane = static_cast<int>(sg.get_local_id()[0]);
                const int64_t id = static_cast<int64_t>(item.get_group(0)) * kSgPerGroup
                    + static_cast<int64_t>(sg.get_group_id()[0]);
                if (id >= items) return;  // uniform per sub-group
                const int64_t j = id % nblk;
                const int64_t token = (id / nblk) % tokens;
                const int64_t trow = id / (nblk * tokens);
                const int64_t layer = trow / planes;
                const int64_t r = trow % planes;  // per_head: fused head (head * 2 + kv); per_layer: kv
                KVType* tok = g.row_ptr(Inverse ? ext_dst : const_cast<KVType*>(ext_src), (layer * fh) * tokens + token,
                                        Inverse);
                if (tok == nullptr) return;  // skipped paged block, uniform per sub-group
                const int32_t* perm = tperm + trow * width;
                const float* signs = tsigns + trow * width;
                const int64_t i0 = j * block + static_cast<int64_t>(lane) * E;
                // Channel c of the table row -> offset inside a token row / row inside the scratch.
                auto ext_off = [&](int64_t c) {
                    return per_layer ? ((c / hd) * 2 + r) * hd + c % hd : r * hd + c;
                };
                auto rot_ptr = [&](int64_t c) {
                    const int64_t vfh = per_layer ? (c / hd) * 2 + r : r;
                    return scratch + (((layer * fh + vfh) * tokens + token) * hd + c % hd);
                };
                float x[E];
                if constexpr (!Inverse) {
                    #pragma unroll
                    for (int e = 0; e < E; ++e) {
                        x[e] = static_cast<float>(tok[ext_off(perm[i0 + e])]) * signs[i0 + e];
                    }
                } else {
                    #pragma unroll
                    for (int e = 0; e < E; ++e) x[e] = *rot_ptr(i0 + e);
                }
                #pragma unroll
                for (int h = 1; h < E; h <<= 1) {
                    #pragma unroll
                    for (int e = 0; e < E; ++e) {
                        if ((e & h) == 0) {
                            const float a = x[e], b = x[e | h];
                            x[e] = a + b;
                            x[e | h] = a - b;
                        }
                    }
                }
                #pragma unroll
                for (int mask = 1; mask < kSgLanes; mask <<= 1) {
                    const bool upper = (lane & mask) != 0;
                    #pragma unroll
                    for (int e = 0; e < E; ++e) {
                        const float u = sycl::permute_group_by_xor(sg, x[e], static_cast<uint32_t>(mask));
                        x[e] = upper ? (u - x[e]) : (x[e] + u);
                    }
                }
                #pragma unroll
                for (int e = 0; e < E; ++e) {
                    const float v = x[e] * inv_sqrt_n;
                    if constexpr (!Inverse) {
                        *rot_ptr(i0 + e) = v;
                    } else {
                        tok[ext_off(perm[i0 + e])] = static_cast<KVType>(v * signs[i0 + e]);
                    }
                }
            });
    });
}

// Checks a kvbundle rotation before anything is enqueued (the fused layout, table and block constraints).
static void validate_bundle_rotation(
    sycl::queue& q, const sycl_quantization_args& args, int64_t element_count, bool inverse)
{
    const int64_t fh = inverse ? args.fused_dst_head_num : args.fused_src_head_num;
    if (args.paged_state || fh <= 0 || args.num_layers % fh != 0) {
        throw std::invalid_argument("kvbundle tables need the fused attention layout");
    }
    if (args.bundle_perm == nullptr || args.bundle_signs == nullptr) {
        throw std::invalid_argument("kvbundle tables missing");
    }
    const int64_t hd = args.head_dim;
    const bool per_layer = args.bundle_mode == 2;
    const int64_t width = per_layer ? (fh / 2) * hd : hd;
    const int64_t block = args.bundle_block;
    if ((args.bundle_mode != 1 && !per_layer) || (per_layer && fh % 2 != 0)) {
        throw std::invalid_argument("invalid kvbundle mode for the fused layout");
    }
    if (block < kSgLanes || block > 32 * kSgLanes || (block & (block - 1)) != 0 || width % block != 0) {
        throw std::invalid_argument("kvbundle Hadamard block must be a power of two in [32, 1024] dividing the table width");
    }
    if (element_count % (args.num_layers * hd) != 0) {
        throw std::invalid_argument("kvbundle rotation needs whole tokens per layer");
    }
    if (!device_supports_sub_group_32(q)) {
        throw std::runtime_error("kvbundle rotation needs a device with 32-lane sub-groups");
    }
}

template<typename KVType, bool Inverse>
static sycl::event bundle_rotate_sycl(
    sycl::queue& q, const KVType* ext_src, KVType* ext_dst, float* scratch, int64_t element_count,
    const sycl_quantization_args& args, const std::vector<sycl::event>& deps)
{
    // The callers run validate_bundle_rotation before allocating the scratch.
    const int64_t fh = Inverse ? args.fused_dst_head_num : args.fused_src_head_num;
    const int64_t hd = args.head_dim;
    const int64_t layers = args.num_layers / fh;
    const int64_t tokens = element_count / (args.num_layers * hd);
    const int64_t block = args.bundle_block;
    auto launch = [&](auto e) {
        return bundle_rotate_sg<KVType, Inverse, decltype(e)::value>(
            q, ext_src, ext_dst, scratch, layers, tokens, args, deps);
    };
    switch (block) {
        case 32:   return launch(std::integral_constant<int, 1>{});
        case 64:   return launch(std::integral_constant<int, 2>{});
        case 128:  return launch(std::integral_constant<int, 4>{});
        case 256:  return launch(std::integral_constant<int, 8>{});
        case 512:  return launch(std::integral_constant<int, 16>{});
        default:   return launch(std::integral_constant<int, 32>{});
    }
}

// fp32 scratch of the rotate-then-quantize paths (per_channel rh, kvbundle). On an in-order queue it is cached per
// queue and only grows, instead of a malloc_device + host_task free per call: inside vLLM (device memory mostly
// taken by the KV cache) that per-call allocation cost ~50 ms per 4096-token retrieve on Qwen3.5-9B, while a
// standalone benchmark does not show it. The entry lock is held from the rotation's submission to the quantize /
// dequantize submission, so the next call's rotation is queued behind this call's kernels and cannot overwrite
// the buffer before they read it. Out-of-order queues and profiling (kernels on a separate queue) keep the
// per-call allocation.
struct RotationScratchEntry {
    std::mutex mu;
    float* ptr = nullptr;
    int64_t count = 0;
};

template<typename Submit>
static sycl::event with_rotation_scratch(sycl::queue& q, int64_t count, Submit&& submit)
{
    if (q.is_in_order() && !quant_profile_is_enabled()) {
        static std::mutex map_mu;
        // Never destroyed: freeing at static-destruction time could outlive the SYCL runtime.
        static auto* entries = new std::unordered_map<sycl::queue, std::shared_ptr<RotationScratchEntry>>();
        std::shared_ptr<RotationScratchEntry> entry;
        {
            std::lock_guard<std::mutex> guard(map_mu);
            auto& slot = (*entries)[q];
            if (!slot) slot = std::make_shared<RotationScratchEntry>();
            entry = slot;
        }
        std::lock_guard<std::mutex> lock(entry->mu);
        if (entry->count < count) {
            if (entry->ptr != nullptr) {
                q.wait();  // earlier calls may still read the old buffer
                sycl::free(entry->ptr, q);
                entry->ptr = nullptr;
                entry->count = 0;
            }
            entry->ptr = sycl::malloc_device<float>(static_cast<size_t>(count), q);
            if (entry->ptr == nullptr) throw std::bad_alloc();
            entry->count = count;
        }
        return submit(entry->ptr);
    }
    float* scratch = sycl::malloc_device<float>(static_cast<size_t>(count), q);
    DeviceScratch<float> guard(scratch, q);
    auto done = submit(scratch);
    guard.release();
    q.submit([&](sycl::handler& cgh) {
        cgh.depends_on(done);
        cgh.host_task([=, &q]() { sycl::free(scratch, q); });
    });
    return done;
}

// Args for the plain per_channel kernel that runs on the rotated split fp32 scratch.
static sycl_quantization_args rotated_plain_args(const sycl_quantization_args& args)
{
    sycl_quantization_args plain = args;
    plain.rh = false;
    plain.bundle_mode = 0;
    plain.bundle_perm = nullptr;
    plain.bundle_signs = nullptr;
    plain.bundle_block = 0;
    plain.fused_src_head_num = 0;
    plain.fused_dst_head_num = 0;
    plain.paged_layer_ptrs = nullptr;
    plain.perm = nullptr;
    plain.signs = nullptr;
    plain.inv_perm = nullptr;
    plain.signs_reordered = nullptr;
    return plain;
}

// ---------------------------------------------------------------------------
// per_channel + rh straight from / into the external layout (on by default, KVWEAVE_QUANT_PC_TILE=0 turns it off).
// Same result as rotate_rows_sycl + the plain per_channel kernel on the fp32 scratch above, without the scratch. The rotated
// values, min / max, scales and zero points are bit-identical (same butterfly order and operand order). The quantize step
// rounds the IEEE fp32 product (x - zp) * inv_scale; the plain kernel's vectorized codegen can resolve a product that lands
// exactly on k + 0.5 the other way, so about one value in 1e5 differs by one quantization step. Dequantization of a given
// payload is bit-identical.
//   quantize   (PcRhQuantKernel, one work-group per (layer, head) unit): pass 1 rotates every token row and takes the
//              per-channel min / max; the work-group reduces them to the scale / zero point exactly as the plain kernel;
//              pass 2 rotates the rows again (mostly from the cache), quantizes and packs two tokens per byte.
//   dequantize (PcRhDequantKernel, kPcRhRowsPerSg rows per sub-group): unpack, q * scale + zero point, inverse rotation,
//              write the rows (rows of skipped blocks untouched).
// The payload is the plain per_channel one: chunk (unit, channel) holds that channel's tokens, two per byte (even token in
// the low nibble); scales / zero points are indexed unit * head_dim + channel.
//
// The rotation of a row (head_dim = 32 * E elements, k = element index) is done by one sub-group. Rows are read with one
// wide load per lane into an SLM row and gathered there through the permutation (a global gather of 2-byte elements is
// slow); writes go the other way. The Hadamard stages run over the bits of k in increasing order with a + b at the lower
// and a - b at the upper index, exactly as rotate_rows_sg, so every intermediate value is the same float:
//   E >= 8: the register-index bits of the lane hold log2(E) bits of k at a time; between such windows the row is
//           transposed through SLM (256 elements: bits 0-2, 3-5, 6-7), which is cheaper than 5 xor-shuffle stages;
//   E <  8: the low log2(E) bits in registers, then the 5 lane bits with xor shuffles (rotate_rows_sg's scheme).
// After the rotation a lane holds elements final_k(lane, j) (a different layout for E >= 8); the per-channel statistics,
// the quantization and the inverse scatter are done in that layout.
// ---------------------------------------------------------------------------
static constexpr int kPcRhRowsPerSg = 16;                            // token rows per segment (8 packed bytes per channel)
static constexpr int kPcRhDqSgs = 8;                                 // dequantize: sub-groups per work-group
static constexpr int kPcRhDqRowsPerWg = kPcRhRowsPerSg * kPcRhDqSgs;
static constexpr int kPcRhQuantSgs = 16;                             // quantize: sub-groups per work-group (one unit)

static constexpr int pc_rh_load_batch(uint32_t vendor_id, uint32_t device_id) {
    return vendor_id == 0x8086 && (device_id == 0xe211 || device_id == 0xe223) ? 1 : 4;
}
static_assert(pc_rh_load_batch(0x8086, 0xe211) == 1);
static_assert(pc_rh_load_batch(0x8086, 0xe223) == 1);
static_assert(pc_rh_load_batch(0x8086, 0xb080) == 4);
static_assert(pc_rh_load_batch(0x8086, 0xe20b) == 4);

template<typename KVType, int E, int LoadBatch> class PcRhQuantKernel;
template<typename KVType, int E> class PcRhDequantKernel;

static bool pc_rh_tile_ok(sycl::queue& q, int64_t head_dim, int64_t units, int64_t tokens, int64_t element_count)
{
    return (head_dim == 64 || head_dim == 128 || head_dim == 256 || head_dim == 512)
        && units > 0 && tokens > 0 && tokens % (kPcRhQuantSgs * kPcRhRowsPerSg) == 0 && tokens % kPcRhDqRowsPerWg == 0
        && units * tokens * head_dim == element_count && !quant_profile_is_enabled() && device_supports_sub_group_32(q);
}

// One sub-group's rotation of rows of HD = 32 * E elements; `buf0` / `buf1` are its two SLM rows. Every SLM write goes to
// the buffer the previous write did not use and is followed by a sub-group barrier, so no other barrier is needed.
template<int E>
struct PcRhRot {
    static constexpr int kE = (E == 2) ? 1 : (E == 4) ? 2 : (E == 8) ? 3 : 4;   // log2(E)
    static constexpr int kN = 5 + kE;                                          // log2(HD)
    static constexpr bool kSlm = E >= 8;
    static constexpr int kPasses = kSlm ? (kN + kE - 1) / kE : 1;
    float* buf0;
    float* buf1;
    int tog = 0;

    static constexpr int window(int p) { return (p * kE + kE > kN) ? kN - kE : p * kE; }
    // Element k held in register j of `lane` when the register bits are bits [lo, lo + kE) of k.
    static inline int k_of(int lane, int j, int lo) {
        return (lane & ((1 << lo) - 1)) | (j << lo) | ((lane >> lo) << (lo + kE));
    }
    static inline int final_k(int lane, int j) { return kSlm ? k_of(lane, j, window(kPasses - 1)) : lane * E + j; }

    inline float* next() { float* b = tog ? buf1 : buf0; tog ^= 1; return b; }

    // Forward input: raw row values `v` (lane holds k = lane * E + j) -> x[j] = row[perm[k]] * signs[k].
    inline void gather(const sycl::sub_group& sg, int lane, const float (&v)[E], const int (&pm)[E], const float (&sn)[E],
                       bool has_signs, float (&x)[E]) {
        float* b = next();
        #pragma unroll
        for (int j = 0; j < E; ++j) b[lane * E + j] = v[j];
        sycl::group_barrier(sg);
        #pragma unroll
        for (int j = 0; j < E; ++j) x[j] = b[pm[j]];
        if (has_signs) {
            #pragma unroll
            for (int j = 0; j < E; ++j) x[j] *= sn[j];
        }
    }

    // Hadamard over all kN bits, then * inv_sqrt_n. In: lane holds k = lane * E + j; out: final_k(lane, j).
    inline void hadamard(const sycl::sub_group& sg, int lane, float (&x)[E], float inv_sqrt_n) {
        if constexpr (kSlm) {
            int done = 0;
            #pragma unroll
            for (int p = 0; p < kPasses; ++p) {
                const int lo = window(p);
                if (p > 0) {
                    const int plo = window(p - 1);
                    float* b = next();
                    #pragma unroll
                    for (int j = 0; j < E; ++j) b[k_of(lane, j, plo)] = x[j];
                    sycl::group_barrier(sg);
                    #pragma unroll
                    for (int j = 0; j < E; ++j) x[j] = b[k_of(lane, j, lo)];
                }
                #pragma unroll
                for (int bit = 0; bit < kE; ++bit) {
                    if (lo + bit < done) continue;   // already applied by the previous window
                    const int h = 1 << bit;
                    #pragma unroll
                    for (int j = 0; j < E; ++j) {
                        if ((j & h) == 0) {
                            const float a = x[j], c = x[j | h];
                            x[j] = a + c;
                            x[j | h] = a - c;
                        }
                    }
                }
                done = lo + kE;
            }
        } else {
            #pragma unroll
            for (int h = 1; h < E; h <<= 1) {
                #pragma unroll
                for (int j = 0; j < E; ++j) {
                    if ((j & h) == 0) {
                        const float a = x[j], c = x[j | h];
                        x[j] = a + c;
                        x[j | h] = a - c;
                    }
                }
            }
            #pragma unroll
            for (int mask = 1; mask < kSgLanes; mask <<= 1) {
                const bool upper = (lane & mask) != 0;
                #pragma unroll
                for (int j = 0; j < E; ++j) {
                    const float u = sycl::permute_group_by_xor(sg, x[j], static_cast<uint32_t>(mask));
                    x[j] = upper ? (u - x[j]) : (x[j] + u);
                }
            }
        }
        #pragma unroll
        for (int j = 0; j < E; ++j) x[j] *= inv_sqrt_n;
    }

    // Inverse output: x in the final layout -> y[j] = row element lane * E + j, row[perm[k]] = x(k) * signs[k]
    // (pmf / snf: perm / signs of final_k(lane, j)).
    inline void scatter(const sycl::sub_group& sg, int lane, const float (&x)[E], const int (&pmf)[E], const float (&snf)[E],
                        bool has_signs, float (&y)[E]) {
        float* b = next();
        #pragma unroll
        for (int j = 0; j < E; ++j) b[pmf[j]] = has_signs ? x[j] * snf[j] : x[j];
        sycl::group_barrier(sg);
        #pragma unroll
        for (int j = 0; j < E; ++j) y[j] = b[lane * E + j];
    }
};

// E 2-byte elements of one lane read raw as 32-bit words (wide loads when aligned), so a batch of rows can be in flight.
template<typename KVType, int E>
struct PcRhRaw {
    static_assert(sizeof(KVType) == 2 && E % 2 == 0, "2-byte elements, an even count per lane");
    static constexpr int kWords = E / 2;
    uint32_t w[kWords];
};

template<typename KVType, int E>
static inline void pc_rh_load_raw(const KVType* p, PcRhRaw<KVType, E>& raw)
{
    constexpr int W = PcRhRaw<KVType, E>::kWords;
    const uintptr_t addr = reinterpret_cast<uintptr_t>(p);
    if constexpr (W % 4 == 0) {
        if ((addr & 15u) == 0) {
            const uint32_t* src32 = reinterpret_cast<const uint32_t*>(p);
            #pragma unroll
            for (int w = 0; w < W; w += 4) {
                sycl::vec<uint32_t, 4> v;
                v.load(static_cast<size_t>(w / 4),
                       sycl::address_space_cast<sycl::access::address_space::global_space, sycl::access::decorated::no>(src32));
                raw.w[w] = v[0]; raw.w[w + 1] = v[1]; raw.w[w + 2] = v[2]; raw.w[w + 3] = v[3];
            }
            return;
        }
    }
    if ((addr & 3u) == 0) {
        const uint32_t* src32 = reinterpret_cast<const uint32_t*>(p);
        #pragma unroll
        for (int w = 0; w < W; ++w) raw.w[w] = src32[w];
        return;
    }
    #pragma unroll
    for (int w = 0; w < W; ++w) {
        const uint16_t lo = sycl::bit_cast<uint16_t>(p[2 * w]);
        const uint16_t hi = sycl::bit_cast<uint16_t>(p[2 * w + 1]);
        raw.w[w] = static_cast<uint32_t>(lo) | (static_cast<uint32_t>(hi) << 16);
    }
}

// The same static_cast<float> as rotate_rows_sg's loads.
template<typename KVType, int E>
static inline void pc_rh_raw_to_float(const PcRhRaw<KVType, E>& raw, float (&v)[E])
{
    #pragma unroll
    for (int w = 0; w < PcRhRaw<KVType, E>::kWords; ++w) {
        v[2 * w] = static_cast<float>(sycl::bit_cast<KVType>(static_cast<uint16_t>(raw.w[w] & 0xFFFFu)));
        v[2 * w + 1] = static_cast<float>(sycl::bit_cast<KVType>(static_cast<uint16_t>(raw.w[w] >> 16)));
    }
}

// perm / signs of element k(j) for every register j of the lane.
template<int E, typename KOf>
static inline void pc_rh_lane_precond(const int32_t* perm, const float* signs, KOf k_of, int (&pm)[E], float (&sn)[E])
{
    #pragma unroll
    for (int j = 0; j < E; ++j) {
        const int k = k_of(j);
        pm[j] = perm != nullptr ? perm[k] : k;
        sn[j] = signs != nullptr ? signs[k] : 1.0f;
    }
}

template<typename KVType, int E, int LoadBatch>
static sycl::event pc_rh_quantize_e(
    sycl::queue& q, const KVType* src, int8_t* dst, float* scales_out, float* zps_out,
    int64_t units, int64_t tokens, const sycl_quantization_args& args, const std::vector<sycl::event>& deps)
{
    using Rot = PcRhRot<E>;
    constexpr int HD = E * kSgLanes;
    constexpr int S = kPcRhQuantSgs;
    constexpr int WG = S * kSgLanes;
    constexpr int kPcRhLoadBatch = LoadBatch;
    const RotateGeom g(args, tokens, /*inverse=*/false);
    const int64_t rows_per_sg = tokens / S;   // a multiple of kPcRhRowsPerSg (pc_rh_tile_ok)
    const int32_t* perm = args.perm;
    const float* signs = args.signs;
    const bool has_signs = signs != nullptr;
    const bool asym = args.asym;
    const float inv_sqrt_n = 1.0f / sycl::sqrt(static_cast<float>(HD));
    const int64_t qmax_int = (1 << (args.qbit - 1)) - 1;
    const int64_t qmin_int = -(1 << (args.qbit - 1));
    const float qmax_float = static_cast<float>(qmax_int);
    const float qmin_float = static_cast<float>(qmin_int);
    return q.submit([&](sycl::handler& cgh) {
        cgh.depends_on(deps);
        // The sub-groups' SLM rows during the passes, the per-sub-group min / max in between.
        sycl::local_accessor<float, 1> smem(sycl::range<1>(static_cast<size_t>(2 * S * HD)), cgh);
        sycl::local_accessor<float, 1> params(sycl::range<1>(static_cast<size_t>(2 * HD)), cgh);
        cgh.parallel_for<PcRhQuantKernel<KVType, E, LoadBatch>>(
            sycl::nd_range<1>(static_cast<size_t>(units) * WG, WG),
            [=](sycl::nd_item<1> item) [[sycl::reqd_sub_group_size(32)]] {
                auto sg = item.get_sub_group();
                const int lane = static_cast<int>(sg.get_local_id()[0]);
                const int sgi = static_cast<int>(sg.get_group_id()[0]);
                const int lid = static_cast<int>(item.get_local_id(0));
                const int64_t unit = static_cast<int64_t>(item.get_group(0));
                const int64_t row_begin = unit * tokens + sgi * rows_per_sg;   // this sub-group's rows
                float* sm = smem.template get_multi_ptr<sycl::access::decorated::no>().get_raw();
                Rot rot{sm + sgi * 2 * HD, sm + sgi * 2 * HD + HD};
                int pm[E];
                float sn[E];
                pc_rh_lane_precond<E>(perm, signs, [&](int j) { return lane * E + j; }, pm, sn);

                // Rotates rows [row, row + kPcRhLoadBatch) and hands each rotated row (final layout) to `use`.
                auto rotate_batch = [&](int64_t row, auto&& use) {
                    PcRhRaw<KVType, E> raw[kPcRhLoadBatch];
                    #pragma unroll
                    for (int b = 0; b < kPcRhLoadBatch; ++b)
                        pc_rh_load_raw<KVType, E>(g.row_ptr(const_cast<KVType*>(src), row + b, false) + lane * E, raw[b]);
                    #pragma unroll
                    for (int b = 0; b < kPcRhLoadBatch; ++b) {
                        float v[E], x[E];
                        pc_rh_raw_to_float<KVType, E>(raw[b], v);
                        rot.gather(sg, lane, v, pm, sn, has_signs, x);
                        rot.hadamard(sg, lane, x, inv_sqrt_n);
                        use(b, x);
                    }
                };

                // Pass 1: per-channel min / max of the rotated rows.
                float mn[E], mx[E];
                #pragma unroll
                for (int j = 0; j < E; ++j) {
                    mn[j] = std::numeric_limits<float>::max();
                    mx[j] = std::numeric_limits<float>::lowest();
                }
                for (int64_t rb = 0; rb < rows_per_sg; rb += kPcRhLoadBatch) {
                    rotate_batch(row_begin + rb, [&](int, const float (&x)[E]) {
                        #pragma unroll
                        for (int j = 0; j < E; ++j) {
                            mn[j] = sycl::fmin(mn[j], x[j]);
                            mx[j] = sycl::fmax(mx[j], x[j]);
                        }
                    });
                }
                sycl::group_barrier(item.get_group());   // the SLM rows and the partials share smem
                #pragma unroll
                for (int j = 0; j < E; ++j) {
                    const int ch = Rot::final_k(lane, j);
                    sm[sgi * HD + ch] = mn[j];
                    sm[(S + sgi) * HD + ch] = mx[j];
                }
                sycl::group_barrier(item.get_group());
                // Per-channel scale / zero point over all the unit's tokens, exactly as the plain per_channel kernel.
                for (int c = lid; c < HD; c += WG) {
                    float min_val = sm[c];
                    float max_val = sm[S * HD + c];
                    #pragma unroll
                    for (int u = 1; u < S; ++u) {
                        min_val = sycl::fmin(min_val, sm[u * HD + c]);
                        max_val = sycl::fmax(max_val, sm[(S + u) * HD + c]);
                    }
                    float scale = 0.0f, zeropoint = 0.0f;
                    if (asym) {
                        scale = (max_val - min_val) / (qmax_float - qmin_float);
                        zeropoint = min_val - qmin_float * scale;
                    } else {
                        scale = sycl::fmax(sycl::fabs(min_val), sycl::fabs(max_val)) / qmax_float;
                    }
                    params[static_cast<size_t>(c)] = scale;
                    params[static_cast<size_t>(HD + c)] = zeropoint;
                    scales_out[unit * HD + c] = scale;
                    zps_out[unit * HD + c] = zeropoint;
                }
                sycl::group_barrier(item.get_group());

                // Pass 2: rotate the same rows again (mostly from the cache), quantize, pack two tokens per byte.
                float zp[E], inv_scale[E];
                #pragma unroll
                for (int j = 0; j < E; ++j) {
                    const int ch = Rot::final_k(lane, j);
                    const float scale = params[static_cast<size_t>(ch)];
                    zp[j] = params[static_cast<size_t>(HD + ch)];
                    inv_scale[j] = (scale != 0.0f) ? (1.0f / scale) : 0.0f;
                }
                constexpr int kWords = kPcRhRowsPerSg / 8;   // packed uint32 words per channel and segment
                for (int64_t seg = 0; seg < rows_per_sg; seg += kPcRhRowsPerSg) {
                    uint32_t pk[E][kWords];
                    #pragma unroll
                    for (int j = 0; j < E; ++j) {
                        #pragma unroll
                        for (int w = 0; w < kWords; ++w) pk[j][w] = 0u;
                    }
                    #pragma unroll
                    for (int rb = 0; rb < kPcRhRowsPerSg; rb += kPcRhLoadBatch) {
                        rotate_batch(row_begin + seg + rb, [&](int b, const float (&x)[E]) {
                            const int r = rb + b;
                            #pragma unroll
                            for (int j = 0; j < E; ++j) {
                                const float qf = sycl::clamp(sycl::round((x[j] - zp[j]) * inv_scale[j]), qmin_float, qmax_float);
                                const uint32_t nib = static_cast<uint32_t>(
                                    static_cast<uint8_t>(static_cast<int8_t>(static_cast<int>(qf))) & 0x0F);
                                pk[j][r / 8] |= nib << ((r % 8) * 4);   // byte r / 2 of the word, low nibble = even token
                            }
                        });
                    }
                    uint8_t* out = reinterpret_cast<uint8_t*>(dst) + (sgi * rows_per_sg + seg) / 2;
                    #pragma unroll
                    for (int j = 0; j < E; ++j) {
                        uint32_t* wp = reinterpret_cast<uint32_t*>(out + (unit * HD + Rot::final_k(lane, j)) * (tokens / 2));
                        #pragma unroll
                        for (int w = 0; w < kWords; ++w) wp[w] = pk[j][w];
                    }
                }
            });
    });
}

template<typename KVType, int E>
static sycl::event pc_rh_dequantize_e(
    sycl::queue& q, const int8_t* src, KVType* dst, const float* scales_in, const float* zps_in,
    int64_t units, int64_t tokens, const sycl_quantization_args& args, const std::vector<sycl::event>& deps)
{
    using Rot = PcRhRot<E>;
    constexpr int HD = E * kSgLanes;
    constexpr int WG = kPcRhDqSgs * kSgLanes;
    const RotateGeom g(args, tokens, /*inverse=*/true);
    const int64_t slices = tokens / kPcRhDqRowsPerWg;
    const int32_t* perm = args.perm;
    const float* signs = args.signs;
    const bool has_signs = signs != nullptr;
    const float inv_sqrt_n = 1.0f / sycl::sqrt(static_cast<float>(HD));
    const size_t groups = static_cast<size_t>(units * slices);
    return q.submit([&](sycl::handler& cgh) {
        cgh.depends_on(deps);
        sycl::local_accessor<float, 1> smem(sycl::range<1>(static_cast<size_t>(kPcRhDqSgs * 2 * HD)), cgh);
        cgh.parallel_for<PcRhDequantKernel<KVType, E>>(
            sycl::nd_range<1>(groups * WG, WG),
            [=](sycl::nd_item<1> item) [[sycl::reqd_sub_group_size(32)]] {
                auto sg = item.get_sub_group();
                const int lane = static_cast<int>(sg.get_local_id()[0]);
                const int sgi = static_cast<int>(sg.get_group_id()[0]);
                const int64_t group = static_cast<int64_t>(item.get_group(0));
                const int64_t unit = group / slices;
                const int64_t slice = group % slices;
                const int64_t t0 = slice * kPcRhDqRowsPerWg + sgi * kPcRhRowsPerSg;
                float* sm = smem.template get_multi_ptr<sycl::access::decorated::no>().get_raw();
                Rot rot{sm + sgi * 2 * HD, sm + sgi * 2 * HD + HD};
                int pmf[E];
                float snf[E];
                pc_rh_lane_precond<E>(perm, signs, [&](int j) { return Rot::final_k(lane, j); }, pmf, snf);
                constexpr int kWords = kPcRhRowsPerSg / 8;
                float scale[E], zp[E];
                uint32_t pk[E][kWords];
                const uint8_t* in = reinterpret_cast<const uint8_t*>(src) + t0 / 2;
                #pragma unroll
                for (int j = 0; j < E; ++j) {
                    const int64_t chunk = unit * HD + lane * E + j;   // the rotation's input layout: k = lane * E + j
                    scale[j] = scales_in[chunk];
                    zp[j] = zps_in[chunk];
                    const uint32_t* wp = reinterpret_cast<const uint32_t*>(in + chunk * (tokens / 2));
                    #pragma unroll
                    for (int w = 0; w < kWords; ++w) pk[j][w] = wp[w];
                }
                #pragma unroll
                for (int r = 0; r < kPcRhRowsPerSg; ++r) {
                    KVType* ext = g.row_ptr(dst, unit * tokens + t0 + r, true);
                    if (ext == nullptr) continue;   // row of a skipped block (uniform per sub-group)
                    float x[E];
                    #pragma unroll
                    for (int j = 0; j < E; ++j) {
                        const uint32_t nib = (pk[j][r / 8] >> ((r % 8) * 4)) & 0x0Fu;
                        const int8_t qv = (nib >= 8) ? static_cast<int8_t>(static_cast<int>(nib) - 16) : static_cast<int8_t>(nib);
                        x[j] = static_cast<float>(qv) * scale[j] + zp[j];
                    }
                    rot.hadamard(sg, lane, x, inv_sqrt_n);
                    float y[E];
                    rot.scatter(sg, lane, x, pmf, snf, has_signs, y);
                    sg_store_lane_row<KVType, E>(ext + lane * E, y);
                }
            });
    });
}

template<typename KVType, int LoadBatch>
static sycl::event pc_rh_quantize_batch_sycl(
    sycl::queue& q, const KVType* src, int8_t* dst, float* scales_out, float* zps_out,
    int64_t units, int64_t tokens, const sycl_quantization_args& args, const std::vector<sycl::event>& deps)
{
    switch (args.head_dim) {
        case 64:  return pc_rh_quantize_e<KVType, 2, LoadBatch>(q, src, dst, scales_out, zps_out, units, tokens, args, deps);
        case 128: return pc_rh_quantize_e<KVType, 4, LoadBatch>(q, src, dst, scales_out, zps_out, units, tokens, args, deps);
        case 256: return pc_rh_quantize_e<KVType, 8, LoadBatch>(q, src, dst, scales_out, zps_out, units, tokens, args, deps);
        default:  return pc_rh_quantize_e<KVType, 16, LoadBatch>(q, src, dst, scales_out, zps_out, units, tokens, args, deps);
    }
}

template<typename KVType>
static sycl::event pc_rh_quantize_sycl(
    sycl::queue& q, const KVType* src, int8_t* dst, float* scales_out, float* zps_out,
    int64_t units, int64_t tokens, const sycl_quantization_args& args, const std::vector<sycl::event>& deps)
{
    const auto device = q.get_device();
    if (device.has(sycl::aspect::ext_intel_device_id) &&
        pc_rh_load_batch(device.get_info<sycl::info::device::vendor_id>(),
                         device.get_info<sycl::ext::intel::info::device::device_id>()) == 1) {
        return pc_rh_quantize_batch_sycl<KVType, 1>(q, src, dst, scales_out, zps_out, units, tokens, args, deps);
    }
    return pc_rh_quantize_batch_sycl<KVType, 4>(q, src, dst, scales_out, zps_out, units, tokens, args, deps);
}

template<typename KVType>
static sycl::event pc_rh_dequantize_sycl(
    sycl::queue& q, const int8_t* src, KVType* dst, const float* scales_in, const float* zps_in,
    int64_t units, int64_t tokens, const sycl_quantization_args& args, const std::vector<sycl::event>& deps)
{
    switch (args.head_dim) {
        case 64:  return pc_rh_dequantize_e<KVType, 2>(q, src, dst, scales_in, zps_in, units, tokens, args, deps);
        case 128: return pc_rh_dequantize_e<KVType, 4>(q, src, dst, scales_in, zps_in, units, tokens, args, deps);
        case 256: return pc_rh_dequantize_e<KVType, 8>(q, src, dst, scales_in, zps_in, units, tokens, args, deps);
        default:  return pc_rh_dequantize_e<KVType, 16>(q, src, dst, scales_in, zps_in, units, tokens, args, deps);
    }
}

template<typename KVType, typename QType>
sycl::event quantize_kvcache_sycl(
    sycl::queue& q,
    const KVType* src,
    QType* dst,
    float* scales_out,
    float* zps_out,
    int64_t element_count,
    const sycl_quantization_args& args,
    const std::vector<sycl::event>& deps)
{
    if (args.paged_state && args.rh) {
        throw std::invalid_argument("paged Mamba state does not support rh");
    }
    if (args.bundle_mode != 0) {
        validate_bundle_rotation(q, args, element_count, false);
        return with_rotation_scratch(q, element_count, [&](float* rotated) {
            auto rotate_event = bundle_rotate_sycl<KVType, false>(q, src, nullptr, rotated, element_count, args, deps);
            return quantize_kvcache_sycl<float, QType>(
                q, rotated, dst, scales_out, zps_out, element_count, rotated_plain_args(args), {rotate_event});
        });
    }
    if (args.rh && args.scaling_method == "per_channel") {
        const int64_t units = args.num_layers > 0 ? args.num_layers : 1;
        if (element_count % (units * args.head_dim) != 0) {
            throw std::invalid_argument("per_channel rh needs whole head_dim rows per layer");
        }
        const int64_t tokens = element_count / (units * args.head_dim);
        if constexpr (std::is_same_v<QType, int8_t> && sizeof(KVType) == 2) {
            if (args.qbit == 4 && pc_tile_enabled() && pc_rh_tile_ok(q, args.head_dim, units, tokens, element_count)
                && reinterpret_cast<uintptr_t>(dst) % 4 == 0) {
                return pc_rh_quantize_sycl<KVType>(
                    q, src, reinterpret_cast<int8_t*>(dst), scales_out, zps_out, units, tokens, args, deps);
            }
        }
        return with_rotation_scratch(q, element_count, [&](float* rotated) {
            auto rotate_event = rotate_rows_sycl<KVType, false>(
                q, src, nullptr, rotated, units, tokens, args, deps);
            return quantize_kvcache_sycl<float, QType>(
                q, rotated, dst, scales_out, zps_out, element_count, rotated_plain_args(args), {rotate_event});
        });
    }
    if (args.paged_state) {
        int64_t chunks_per_layer = 1;
        if (args.scaling_method == "per_token") {
            chunks_per_layer = static_cast<int64_t>(args.blocks_num) * args.block_size;
        } else if (args.scaling_method == "per_channel") {
            chunks_per_layer = args.head_dim;
        }
        const int64_t layers = args.num_layers > 0 ? args.num_layers : 1;
        const int64_t state_chunk = element_count / (layers * chunks_per_layer);
        if (quant_profile_is_enabled() || state_chunk > get_max_slm_chunk(q)) {
            throw std::runtime_error(
                "paged Mamba state quantization requires the SLM kernel path");
        }
    }
    if (args.fused_src_head_num > 0) {
        const int64_t num_layers = args.num_layers > 0 ? args.num_layers : 1;
        const int64_t tokens = element_count / (num_layers * args.head_dim);
        const int64_t chunk_size = (args.scaling_method == "per_channel") ? tokens : args.head_dim;
        if (args.paged_layer_ptrs != nullptr) {
            if (quant_profile_is_enabled() || chunk_size > get_max_slm_chunk(q)) {
                throw std::runtime_error(
                    "paged fused quantization requires the SLM kernel path");
            }
        } else if (quant_profile_is_enabled() || chunk_size > get_max_slm_chunk(q)) {
            KVType* split = sycl::malloc_device<KVType>(static_cast<size_t>(element_count), q);
            DeviceScratch<KVType> split_guard(split, q);
            auto split_event = split_fused_heads_sycl<KVType>(
                q, src, split, element_count, tokens, args.fused_src_head_num,
                args.head_dim, deps);
            sycl_quantization_args split_args = args;
            split_args.fused_src_head_num = 0;
            auto quant_event = quantize_kvcache_sycl<KVType, QType>(
                q, split, dst, scales_out, zps_out, element_count, split_args, {split_event});
            split_guard.release();
            q.submit([&](sycl::handler& cgh) {
                cgh.depends_on(quant_event);
                cgh.host_task([=, &q]() {
                    sycl::free(split, q);
                });
            });
            return quant_event;
        }
    }

    if constexpr (std::is_same_v<QType, int8_t>) {
        if (use_tiny_per_channel(args, element_count, args.fused_src_head_num)) {
            return tiny_quantize_per_channel<KVType>(
                q, src, dst, scales_out, zps_out, element_count, args, deps);
        }
    }

    if (args.qbit == 4) {
        int64_t chunks_per_layer = 1;
        if (args.scaling_method == "per_token") {
            chunks_per_layer = static_cast<int64_t>(args.blocks_num) * args.block_size;
        } else if (args.scaling_method == "per_channel") {
            chunks_per_layer = args.head_dim;
        }
        const int64_t num_layers = args.num_layers > 0 ? args.num_layers : 1;
        const int64_t num_chunks = num_layers * chunks_per_layer;
        const int64_t chunk_size = element_count / num_chunks;

        if (chunk_size % 2 == 0) {
            // Fused path: the quantize kernel writes packed nibbles directly.
            return quantize_block_sycl_impl<KVType, int8_t, /*Pack4Bit=*/true>(
                q, src, reinterpret_cast<int8_t*>(dst), scales_out, zps_out, element_count, args, deps);
        }

        // Odd chunk_size fallback: quantize to int8, then pack.
        const bool profiling = quant_profile_is_enabled();
        sycl::queue& kq = profiling ? get_profiling_queue(q) : q;

        int8_t* logical_buf = sycl::malloc_device<int8_t>(static_cast<size_t>(element_count), kq);
        DeviceScratch<int8_t> logical_guard(logical_buf, kq);

        auto quant_event = quantize_block_sycl_impl<KVType, int8_t>(
            kq, src, logical_buf, scales_out, zps_out,
            element_count, args, deps);

        auto pack_event = pack_int4_sycl(
            kq, logical_buf, reinterpret_cast<int8_t*>(dst),
            element_count, {quant_event});
        if (profiling) {
            pack_event.wait();
            record_stage(QuantStage::Pack4bit, event_duration_ns(pack_event));
        }

        // Success: hand logical_buf off to the async free (chained on pack).
        logical_guard.release();
        kq.submit([&](sycl::handler& cgh) {
            cgh.depends_on(pack_event);
            cgh.host_task([=, &kq]() {
                sycl::free(logical_buf, kq);
            });
        });

        return pack_event;
    }

    return quantize_block_sycl_impl<KVType, QType>(
        q, src, dst, scales_out, zps_out, element_count, args, deps);
}

// ---------------------------------------------------------------------------
// Top-level dequantize dispatch (handles qbit=4 unpacking)
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
template<typename KVType, typename QType>
sycl::event dequantize_kvcache_sycl(
    sycl::queue& q,
    const QType* src,
    KVType* dst,
    const float* scales_in,
    const float* zps_in,
    int64_t element_count,
    const sycl_quantization_args& args,
    const std::vector<sycl::event>& deps)
{
    if (args.paged_state && args.rh) {
        throw std::invalid_argument("paged Mamba state does not support rh");
    }
    if (args.bundle_mode != 0) {
        validate_bundle_rotation(q, args, element_count, true);
        return with_rotation_scratch(q, element_count, [&](float* rotated) {
            auto dequant_event = dequantize_kvcache_sycl<float, QType>(
                q, src, rotated, scales_in, zps_in, element_count, rotated_plain_args(args), deps);
            return bundle_rotate_sycl<KVType, true>(q, nullptr, dst, rotated, element_count, args, {dequant_event});
        });
    }
    if (args.rh && args.scaling_method == "per_channel") {
        const int64_t units = args.num_layers > 0 ? args.num_layers : 1;
        if (element_count % (units * args.head_dim) != 0) {
            throw std::invalid_argument("per_channel rh needs whole head_dim rows per layer");
        }
        const int64_t tokens = element_count / (units * args.head_dim);
        if constexpr (std::is_same_v<QType, int8_t> && sizeof(KVType) == 2) {
            if (args.qbit == 4 && pc_tile_enabled() && pc_rh_tile_ok(q, args.head_dim, units, tokens, element_count)
                && reinterpret_cast<uintptr_t>(src) % 4 == 0) {
                return pc_rh_dequantize_sycl<KVType>(
                    q, reinterpret_cast<const int8_t*>(src), dst, scales_in, zps_in, units, tokens, args, deps);
            }
        }
        return with_rotation_scratch(q, element_count, [&](float* rotated) {
            auto dequant_event = dequantize_kvcache_sycl<float, QType>(
                q, src, rotated, scales_in, zps_in, element_count, rotated_plain_args(args), deps);
            return rotate_rows_sycl<KVType, true>(
                q, nullptr, dst, rotated, units, tokens, args, {dequant_event});
        });
    }
    if (args.paged_state) {
        int64_t chunks_per_layer = 1;
        if (args.scaling_method == "per_token") {
            chunks_per_layer = static_cast<int64_t>(args.blocks_num) * args.block_size;
        } else if (args.scaling_method == "per_channel") {
            chunks_per_layer = args.head_dim;
        }
        const int64_t layers = args.num_layers > 0 ? args.num_layers : 1;
        const int64_t state_chunk = element_count / (layers * chunks_per_layer);
        if (quant_profile_is_enabled() || state_chunk > get_max_slm_chunk(q)) {
            throw std::runtime_error(
                "paged Mamba state dequantization requires the SLM kernel path");
        }
    }
    if (args.fused_dst_head_num > 0) {
        const int64_t num_layers = args.num_layers > 0 ? args.num_layers : 1;
        const int64_t tokens = element_count / (num_layers * args.head_dim);
        const bool per_channel = args.scaling_method == "per_channel";
        const int64_t chunk_size = per_channel ? tokens : args.head_dim;
        // per_channel column writes strided by the fused hidden size measured slower
        // than a split-layout dequantize plus one contiguous device merge; the same holds
        // for writing paged KV, so per_channel paged dequantize splits then scatters.
        const bool paged_dst = args.paged_layer_ptrs != nullptr;
        if (paged_dst && !per_channel
            && (quant_profile_is_enabled() || chunk_size > get_max_slm_chunk(q))) {
            throw std::runtime_error(
                "paged fused dequantization requires the SLM kernel path");
        }
        if ((paged_dst && per_channel)
            || (!paged_dst
                && (per_channel || quant_profile_is_enabled() || chunk_size > get_max_slm_chunk(q)))) {
            KVType* split = sycl::malloc_device<KVType>(static_cast<size_t>(element_count), q);
            DeviceScratch<KVType> split_guard(split, q);
            sycl_quantization_args split_args = args;
            split_args.fused_dst_head_num = 0;
            split_args.paged_layer_ptrs = nullptr;
            auto dequant_event = dequantize_kvcache_sycl<KVType, QType>(
                q, src, split, scales_in, zps_in, element_count, split_args, deps);
            auto merge_event = paged_dst
                ? merge_fused_heads_paged_sycl<KVType>(
                    q, split, element_count, tokens, args.fused_dst_head_num,
                    args.head_dim, args, {dequant_event})
                : merge_fused_heads_sycl<KVType>(
                    q, split, dst, element_count, tokens, args.fused_dst_head_num,
                    args.head_dim, {dequant_event});
            split_guard.release();
            q.submit([&](sycl::handler& cgh) {
                cgh.depends_on(merge_event);
                cgh.host_task([=, &q]() {
                    sycl::free(split, q);
                });
            });
            return merge_event;
        }
    }

    if constexpr (std::is_same_v<QType, int8_t>) {
        if (use_tiny_per_channel(args, element_count, args.fused_dst_head_num)) {
            return tiny_dequantize_per_channel<KVType>(
                q, src, dst, scales_in, zps_in, element_count, args, deps);
        }
    }

    if (args.qbit == 4) {
        int64_t chunks_per_layer = 1;
        if (args.scaling_method == "per_token") {
            chunks_per_layer = static_cast<int64_t>(args.blocks_num) * args.block_size;
        } else if (args.scaling_method == "per_channel") {
            chunks_per_layer = args.head_dim;
        }
        const int64_t num_layers = args.num_layers > 0 ? args.num_layers : 1;
        const int64_t num_chunks = num_layers * chunks_per_layer;
        const int64_t chunk_size = element_count / num_chunks;

        if (chunk_size % 2 == 0) {
            // Fused path: reads packed nibbles directly.
            return dequantize_block_sycl_impl<KVType, int8_t, /*Pack4Bit=*/true>(
                q, reinterpret_cast<const int8_t*>(src), dst, scales_in, zps_in, element_count, args, deps);
        }

        // Fallback for odd chunk_size: unpack, then dequantize.
        const bool profiling = quant_profile_is_enabled();
        sycl::queue& kq = profiling ? get_profiling_queue(q) : q;

        int8_t* logical_buf = sycl::malloc_device<int8_t>(static_cast<size_t>(element_count), kq);
        DeviceScratch<int8_t> logical_guard(logical_buf, kq);

        auto unpack_event = unpack_int4_sycl(
            kq, reinterpret_cast<const int8_t*>(src), logical_buf,
            element_count, deps);
        if (profiling) {
            unpack_event.wait();
            record_stage(QuantStage::Unpack4bit, event_duration_ns(unpack_event));
        }

        auto dequant_event = dequantize_block_sycl_impl<KVType, int8_t>(
            kq, logical_buf, dst, scales_in, zps_in,
            element_count, args, {unpack_event});

        // Success: hand logical_buf off to the async free (chained on dequant).
        logical_guard.release();
        kq.submit([&](sycl::handler& cgh) {
            cgh.depends_on(dequant_event);
            cgh.host_task([=, &kq]() {
                sycl::free(logical_buf, kq);
            });
        });

        return dequant_event;
    }

    return dequantize_block_sycl_impl<KVType, QType>(
        q, src, dst, scales_in, zps_in, element_count, args, deps);
}

// ---------------------------------------------------------------------------
// Explicit template instantiations
// ---------------------------------------------------------------------------
// fp16 (sycl::half)
template sycl::event quantize_kvcache_sycl<sycl::half, int8_t>(
    sycl::queue&, const sycl::half*, int8_t*, float*, float*,
    int64_t, const sycl_quantization_args&, const std::vector<sycl::event>&);
template sycl::event dequantize_kvcache_sycl<sycl::half, int8_t>(
    sycl::queue&, const int8_t*, sycl::half*, const float*, const float*,
    int64_t, const sycl_quantization_args&, const std::vector<sycl::event>&);

// bf16 (sycl::ext::oneapi::bfloat16)
template sycl::event quantize_kvcache_sycl<sycl::ext::oneapi::bfloat16, int8_t>(
    sycl::queue&, const sycl::ext::oneapi::bfloat16*, int8_t*, float*, float*,
    int64_t, const sycl_quantization_args&, const std::vector<sycl::event>&);
template sycl::event dequantize_kvcache_sycl<sycl::ext::oneapi::bfloat16, int8_t>(
    sycl::queue&, const int8_t*, sycl::ext::oneapi::bfloat16*, const float*, const float*,
    int64_t, const sycl_quantization_args&, const std::vector<sycl::event>&);

// fp32
template sycl::event quantize_kvcache_sycl<float, int8_t>(
    sycl::queue&, const float*, int8_t*, float*, float*,
    int64_t, const sycl_quantization_args&, const std::vector<sycl::event>&);
template sycl::event dequantize_kvcache_sycl<float, int8_t>(
    sycl::queue&, const int8_t*, float*, const float*, const float*,
    int64_t, const sycl_quantization_args&, const std::vector<sycl::event>&);

// int16 variants (for qbit > 8)
template sycl::event quantize_kvcache_sycl<sycl::half, int16_t>(
    sycl::queue&, const sycl::half*, int16_t*, float*, float*,
    int64_t, const sycl_quantization_args&, const std::vector<sycl::event>&);
template sycl::event dequantize_kvcache_sycl<sycl::half, int16_t>(
    sycl::queue&, const int16_t*, sycl::half*, const float*, const float*,
    int64_t, const sycl_quantization_args&, const std::vector<sycl::event>&);

template sycl::event quantize_kvcache_sycl<sycl::ext::oneapi::bfloat16, int16_t>(
    sycl::queue&, const sycl::ext::oneapi::bfloat16*, int16_t*, float*, float*,
    int64_t, const sycl_quantization_args&, const std::vector<sycl::event>&);
template sycl::event dequantize_kvcache_sycl<sycl::ext::oneapi::bfloat16, int16_t>(
    sycl::queue&, const int16_t*, sycl::ext::oneapi::bfloat16*, const float*, const float*,
    int64_t, const sycl_quantization_args&, const std::vector<sycl::event>&);

// fp32 + int16
template sycl::event quantize_kvcache_sycl<float, int16_t>(
    sycl::queue&, const float*, int16_t*, float*, float*,
    int64_t, const sycl_quantization_args&, const std::vector<sycl::event>&);
template sycl::event dequantize_kvcache_sycl<float, int16_t>(
    sycl::queue&, const int16_t*, float*, const float*, const float*,
    int64_t, const sycl_quantization_args&, const std::vector<sycl::event>&);

// fp8 KV cache (torch.float8_e4m3fn / torch.float8_e5m2)
template sycl::event quantize_kvcache_sycl<fp8_e4m3_t, int8_t>(
    sycl::queue&, const fp8_e4m3_t*, int8_t*, float*, float*,
    int64_t, const sycl_quantization_args&, const std::vector<sycl::event>&);
template sycl::event dequantize_kvcache_sycl<fp8_e4m3_t, int8_t>(
    sycl::queue&, const int8_t*, fp8_e4m3_t*, const float*, const float*,
    int64_t, const sycl_quantization_args&, const std::vector<sycl::event>&);
template sycl::event quantize_kvcache_sycl<fp8_e4m3_t, int16_t>(
    sycl::queue&, const fp8_e4m3_t*, int16_t*, float*, float*,
    int64_t, const sycl_quantization_args&, const std::vector<sycl::event>&);
template sycl::event dequantize_kvcache_sycl<fp8_e4m3_t, int16_t>(
    sycl::queue&, const int16_t*, fp8_e4m3_t*, const float*, const float*,
    int64_t, const sycl_quantization_args&, const std::vector<sycl::event>&);
template sycl::event quantize_kvcache_sycl<fp8_e5m2_t, int8_t>(
    sycl::queue&, const fp8_e5m2_t*, int8_t*, float*, float*,
    int64_t, const sycl_quantization_args&, const std::vector<sycl::event>&);
template sycl::event dequantize_kvcache_sycl<fp8_e5m2_t, int8_t>(
    sycl::queue&, const int8_t*, fp8_e5m2_t*, const float*, const float*,
    int64_t, const sycl_quantization_args&, const std::vector<sycl::event>&);
template sycl::event quantize_kvcache_sycl<fp8_e5m2_t, int16_t>(
    sycl::queue&, const fp8_e5m2_t*, int16_t*, float*, float*,
    int64_t, const sycl_quantization_args&, const std::vector<sycl::event>&);
template sycl::event dequantize_kvcache_sycl<fp8_e5m2_t, int16_t>(
    sycl::queue&, const int16_t*, fp8_e5m2_t*, const float*, const float*,
    int64_t, const sycl_quantization_args&, const std::vector<sycl::event>&);

// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

#include <torch/extension.h>
#include <c10/xpu/XPUStream.h>
#include <sycl/sycl.hpp>
#include <chrono>
#include <cstdio>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <string>
#include <thread>
#include <tuple>
#include <unordered_map>
#include <vector>
#include <unistd.h>

#include "quant_sycl.hpp"
#include "spectral_sycl.hpp"

namespace {

class NativeTransferTrace {
public:
    explicit NativeTransferTrace(const char* operation)
        : path_(std::getenv("LMCACHE_PIN_TRACE_FILE")), operation_(operation),
          last_(std::chrono::steady_clock::now()) {}

    void mark(const char* stage) {
        if (!path_ || !*path_) return;
        const auto now = std::chrono::steady_clock::now();
        const double ms = std::chrono::duration<double, std::milli>(now - last_).count();
        const double epoch = std::chrono::duration<double>(
            std::chrono::system_clock::now().time_since_epoch()).count();
        FILE* file = std::fopen(path_, "a");
        if (!file) {
            throw std::runtime_error("Cannot open LMCACHE_PIN_TRACE_FILE for native transfer tracing.");
        }
        const int result = std::fprintf(
            file, "t=%.3f pid=%d thread=%zu event=native_%s_%s dur_ms=%.3f\n",
            epoch, static_cast<int>(getpid()), std::hash<std::thread::id>{}(std::this_thread::get_id()),
            operation_, stage, ms);
        const int closed = std::fclose(file);
        if (result < 0 || closed != 0) {
            throw std::runtime_error("Cannot write native transfer trace.");
        }
        last_ = std::chrono::steady_clock::now();
    }

private:
    const char* path_;
    const char* operation_;
    std::chrono::steady_clock::time_point last_;
};

void ensure_xpu_tensor(const torch::Tensor& tensor, const char* name) {
    if (!tensor.device().is_xpu()) {
        throw std::invalid_argument(
            std::string(name) + " tensor must reside on XPU.");
    }
}

void ensure_cpu_tensor(const torch::Tensor& tensor, const char* name) {
    if (!tensor.device().is_cpu()) {
        throw std::invalid_argument(
            std::string(name) + " tensor must reside on CPU.");
    }
}

sycl::queue& get_current_queue() {
    return c10::xpu::getCurrentXPUStream().queue();
}

// RAII guard for sycl::malloc_host (pinned) memory; much faster H2D/D2H for small
// scale transfers than pageable memory.
template <typename T>
class HostScratch {
public:
    HostScratch(int64_t count, sycl::queue& q)
        : ptr_(sycl::malloc_host<T>(static_cast<size_t>(count), q)), q_(q) {}
    ~HostScratch() {
        if (ptr_) sycl::free(ptr_, q_);
    }
    HostScratch(const HostScratch&) = delete;
    HostScratch& operator=(const HostScratch&) = delete;
    T* get() const { return ptr_; }

private:
    T* ptr_;
    sycl::queue& q_;
};

int64_t packed_size_q4(int64_t logical_count) {
    return (logical_count + 1) / 2;
}

// Serialize scales/zps from host buffer into the same binary format as CPU wrapper.
// Format: count(u32) | [chunk_idx(u32) | scale(f32) | zp(f32)] * count
std::string serialize_scales(const float* scales, const float* zps, int64_t num_chunks) {
    uint32_t count = static_cast<uint32_t>(num_chunks);
    constexpr size_t entry_size = sizeof(uint32_t) + 2 * sizeof(float);
    std::string buf;
    buf.resize(sizeof(uint32_t) + count * entry_size);
    char* ptr = buf.data();
    std::memcpy(ptr, &count, sizeof(uint32_t));
    ptr += sizeof(uint32_t);
    for (uint32_t i = 0; i < count; ++i) {
        std::memcpy(ptr, &i, sizeof(uint32_t));
        ptr += sizeof(uint32_t);
        float s = scales[i];
        float z = zps[i];
        std::memcpy(ptr, &s, sizeof(float));
        ptr += sizeof(float);
        std::memcpy(ptr, &z, sizeof(float));
        ptr += sizeof(float);
    }
    return buf;
}

// Deserialize scale blob into flat scale/zp vectors (ordered by chunk_idx).
void deserialize_scales(
    const std::string& blob,
    std::vector<float>& scales,
    std::vector<float>& zps)
{
    const char* ptr = blob.data();
    const char* end = ptr + blob.size();

    if (static_cast<size_t>(end - ptr) < sizeof(uint32_t)) {
        throw std::invalid_argument("Scale blob too small.");
    }
    uint32_t count = 0;
    std::memcpy(&count, ptr, sizeof(uint32_t));
    ptr += sizeof(uint32_t);

    constexpr size_t entry_size = sizeof(uint32_t) + 2 * sizeof(float);
    if (static_cast<size_t>(end - ptr) < count * entry_size) {
        throw std::invalid_argument("Scale blob truncated.");
    }

    scales.resize(count);
    zps.resize(count);
    for (uint32_t i = 0; i < count; ++i) {
        uint32_t chunk_idx = 0;
        std::memcpy(&chunk_idx, ptr, sizeof(uint32_t));
        ptr += sizeof(uint32_t);
        float s = 0.0f, z = 0.0f;
        std::memcpy(&s, ptr, sizeof(float));
        ptr += sizeof(float);
        std::memcpy(&z, ptr, sizeof(float));
        ptr += sizeof(float);
        if (chunk_idx < count) {
            scales[chunk_idx] = s;
            zps[chunk_idx] = z;
        }
    }
}

// Pack/split per-layer scale segments (byte-compatible with the CPU wrapper).
std::string pack_scale_blob_per_layer(
    const float* scales, const float* zps, int64_t num_layers, int64_t chunks_per_layer) {
    std::string blob;
    for (int64_t l = 0; l < num_layers; ++l) {
        blob += serialize_scales(
            scales + l * chunks_per_layer, zps + l * chunks_per_layer, chunks_per_layer);
    }
    return blob;
}

// Inverse of pack_scale_blob_per_layer; also validates each segment's count.
void parse_scale_blob_per_layer(
    const std::string& blob, int64_t num_layers, int64_t chunks_per_layer,
    std::vector<float>& scales, std::vector<float>& zps) {
    constexpr size_t entry_size = sizeof(uint32_t) + 2 * sizeof(float);
    scales.resize(static_cast<size_t>(num_layers * chunks_per_layer));
    zps.resize(static_cast<size_t>(num_layers * chunks_per_layer));
    size_t offset = 0;
    for (int64_t l = 0; l < num_layers; ++l) {
        if (offset + sizeof(uint32_t) > blob.size()) {
            throw std::invalid_argument("kvweave scale blob too short for per-layer split.");
        }
        uint32_t count = 0;
        std::memcpy(&count, blob.data() + offset, sizeof(uint32_t));
        if (static_cast<int64_t>(count) != chunks_per_layer) {
            throw std::invalid_argument("kvweave scale blob chunk count does not match expected layout.");
        }
        size_t segment_bytes = sizeof(uint32_t) + static_cast<size_t>(count) * entry_size;
        if (offset + segment_bytes > blob.size()) {
            throw std::invalid_argument("kvweave scale blob truncated within a layer segment.");
        }
        std::vector<float> layer_scales, layer_zps;
        deserialize_scales(blob.substr(offset, segment_bytes), layer_scales, layer_zps);
        std::copy(layer_scales.begin(), layer_scales.end(),
                   scales.begin() + l * chunks_per_layer);
        std::copy(layer_zps.begin(), layer_zps.end(),
                   zps.begin() + l * chunks_per_layer);
        offset += segment_bytes;
    }
}

sycl_quantization_args build_sycl_args(
    int qbit, int blocks_num, int block_size,
    int head_num, int head_dim,
    bool rh, bool asym,
    const std::string& scaling_method,
    int64_t num_layers = 1)
{
    sycl_quantization_args args;
    args.qbit = qbit;
    args.blocks_num = blocks_num;
    args.block_size = block_size;
    args.head_num = head_num;
    args.head_dim = head_dim;
    args.rh = rh;
    args.asym = asym;
    args.scaling_method = scaling_method;
    args.num_layers = num_layers > 0 ? num_layers : 1;
    return args;
}

int64_t compute_chunks_per_layer(const sycl_quantization_args& args) {
    int64_t chunks_per_layer = 1;
    if (args.scaling_method == "per_token") {
        chunks_per_layer = static_cast<int64_t>(args.blocks_num) * args.block_size;
    } else if (args.scaling_method == "per_channel") {
        chunks_per_layer = args.head_dim;
    }
    return chunks_per_layer;
}

int64_t compute_num_chunks(const sycl_quantization_args& args, [[maybe_unused]] int64_t element_count) {
    const int64_t num_layers = args.num_layers > 0 ? args.num_layers : 1;
    return num_layers * compute_chunks_per_layer(args);
}

int64_t packed_numel_for_qbit(int64_t logical_numel, int qbit) {
    return (qbit == 4) ? packed_size_q4(logical_numel) : logical_numel;
}

// KV element types the attention quantize/dequantize kernels accept: fp16 / bf16 / fp32 and the
// fp8 KV-cache formats (torch.float8_e4m3fn / torch.float8_e5m2).
inline bool is_supported_kv_dtype(torch::ScalarType t) {
    return t == torch::kHalf || t == torch::kBFloat16 || t == torch::kFloat32 ||
           t == torch::kFloat8_e4m3fn || t == torch::kFloat8_e5m2;
}

// Dispatch quantize by input dtype
template<typename QType>
sycl::event dispatch_quantize_by_kvtype(
    sycl::queue& q,
    const torch::Tensor& src,
    QType* dst,
    float* scales_out,
    float* zps_out,
    int64_t element_count,
    const sycl_quantization_args& args,
    const std::vector<sycl::event>& deps)
{
    auto src_type = src.scalar_type();
    if (src_type == torch::kFloat16) {
        return quantize_kvcache_sycl<sycl::half, QType>(
            q, reinterpret_cast<const sycl::half*>(src.data_ptr()),
            dst, scales_out, zps_out, element_count, args, deps);
    } else if (src_type == torch::kBFloat16) {
        return quantize_kvcache_sycl<sycl::ext::oneapi::bfloat16, QType>(
            q, reinterpret_cast<const sycl::ext::oneapi::bfloat16*>(src.data_ptr()),
            dst, scales_out, zps_out, element_count, args, deps);
    } else if (src_type == torch::kFloat32) {
        return quantize_kvcache_sycl<float, QType>(
            q, src.data_ptr<float>(),
            dst, scales_out, zps_out, element_count, args, deps);
    } else if (src_type == torch::kFloat8_e4m3fn) {
        return quantize_kvcache_sycl<fp8_e4m3_t, QType>(
            q, reinterpret_cast<const fp8_e4m3_t*>(src.data_ptr()),
            dst, scales_out, zps_out, element_count, args, deps);
    } else if (src_type == torch::kFloat8_e5m2) {
        return quantize_kvcache_sycl<fp8_e5m2_t, QType>(
            q, reinterpret_cast<const fp8_e5m2_t*>(src.data_ptr()),
            dst, scales_out, zps_out, element_count, args, deps);
    }
    throw std::invalid_argument("Unsupported input dtype for XPU quantization.");
}

// Dispatch dequantize by output dtype
template<typename QType>
sycl::event dispatch_dequantize_by_kvtype(
    sycl::queue& q,
    const QType* src,
    torch::Tensor& dst,
    const float* scales_in,
    const float* zps_in,
    int64_t element_count,
    const sycl_quantization_args& args,
    const std::vector<sycl::event>& deps)
{
    auto dst_type = dst.scalar_type();
    if (dst_type == torch::kFloat16) {
        return dequantize_kvcache_sycl<sycl::half, QType>(
            q, src,
            reinterpret_cast<sycl::half*>(dst.data_ptr()),
            scales_in, zps_in, element_count, args, deps);
    } else if (dst_type == torch::kBFloat16) {
        return dequantize_kvcache_sycl<sycl::ext::oneapi::bfloat16, QType>(
            q, src,
            reinterpret_cast<sycl::ext::oneapi::bfloat16*>(dst.data_ptr()),
            scales_in, zps_in, element_count, args, deps);
    } else if (dst_type == torch::kFloat32) {
        return dequantize_kvcache_sycl<float, QType>(
            q, src,
            dst.data_ptr<float>(),
            scales_in, zps_in, element_count, args, deps);
    } else if (dst_type == torch::kFloat8_e4m3fn) {
        return dequantize_kvcache_sycl<fp8_e4m3_t, QType>(
            q, src,
            reinterpret_cast<fp8_e4m3_t*>(dst.data_ptr()),
            scales_in, zps_in, element_count, args, deps);
    } else if (dst_type == torch::kFloat8_e5m2) {
        return dequantize_kvcache_sycl<fp8_e5m2_t, QType>(
            q, src,
            reinterpret_cast<fp8_e5m2_t*>(dst.data_ptr()),
            scales_in, zps_in, element_count, args, deps);
    }
    throw std::invalid_argument("Unsupported output dtype for XPU dequantization.");
}

// Stage groups per direction (each sums to ~100%).
bool is_quantize_stage(const char* name) {
    return std::string(name) == "LoadGather"
        || std::string(name) == "Hadamard"
        || std::string(name) == "ReduceQuantize"
        || std::string(name) == "Pack4bit";
}

pybind11::dict get_profile_stats_impl() {
    auto stats = quant_profile_snapshot();

    uint64_t quantize_total_ns = 0, dequantize_total_ns = 0;
    for (const auto& s : stats) {
        if (is_quantize_stage(s.name)) {
            quantize_total_ns += s.total_ns;
        } else {
            dequantize_total_ns += s.total_ns;
        }
    }

    pybind11::dict result;
    for (const auto& s : stats) {
        uint64_t group_total = is_quantize_stage(s.name) ? quantize_total_ns : dequantize_total_ns;
        double pct = (group_total > 0)
            ? (100.0 * static_cast<double>(s.total_ns) / static_cast<double>(group_total))
            : 0.0;
        pybind11::dict entry;
        entry["total_ms"] = static_cast<double>(s.total_ns) / 1.0e6;
        entry["calls"] = s.calls;
        entry["pct"] = pct;
        result[s.name] = entry;
    }
    return result;
}

// ---------------------------------------------------------------------------
// Content-keyed LRU cache of device perm/signs (plus inv_perm/signs_reordered).
// Entries are shared_ptr so eviction cannot free tensors in use.
// ---------------------------------------------------------------------------
struct PrecondCacheEntry {
    torch::Tensor perm_cpu;         // caller's perm bytes, kept for hit validation
    torch::Tensor signs_cpu;        // caller's signs bytes (undefined if no signs)
    int64_t device_index = -1;
    uint64_t last_used = 0;
    torch::Tensor perm_device;      // forward perm, cast+moved to device once
    torch::Tensor signs_device;     // forward signs, moved to device once (undefined if no signs)
    torch::Tensor inv_perm;
    torch::Tensor signs_reordered;  // undefined if no signs were provided
};
using PrecondHandle = std::shared_ptr<PrecondCacheEntry>;

constexpr size_t kPrecondCacheCap = 64;

struct PrecondCacheStats {
    uint64_t hits = 0, misses = 0, evictions = 0;
};

std::mutex g_precond_cache_mutex;
std::unordered_map<uint64_t, PrecondHandle> g_precond_cache;
PrecondCacheStats g_precond_stats;
uint64_t g_precond_clock = 0;

// 8 bytes per step (FNV-style multiply); hashes the tensors' raw bytes.
uint64_t hash_bytes(const void* data, size_t bytes, uint64_t h) {
    const auto* p = static_cast<const unsigned char*>(data);
    size_t i = 0;
    for (; i + 8 <= bytes; i += 8) {
        uint64_t w;
        std::memcpy(&w, p + i, 8);
        h = (h ^ w) * 1099511628211ULL;
        h ^= h >> 29;
    }
    for (; i < bytes; ++i) { h = (h ^ p[i]) * 1099511628211ULL; }
    return h;
}

bool same_content(const torch::Tensor& a, const torch::Tensor& b) {
    if (a.defined() != b.defined()) return false;
    if (!a.defined()) return true;
    return a.scalar_type() == b.scalar_type() && a.numel() == b.numel()
        && std::memcmp(a.data_ptr(), b.data_ptr(), static_cast<size_t>(a.nbytes())) == 0;
}

PrecondHandle get_or_build_precond_cache(
    const torch::Tensor& perm_tensor,
    c10::optional<torch::Tensor> signs_opt,
    const torch::Device& device)
{
    // Hash/compare the tensors in whatever dtype they arrive (no conversion
    // on the hit path); dtype conversion happens only when building an entry.
    auto perm_in = perm_tensor.to(torch::kCPU).contiguous();
    torch::Tensor signs_in;
    if (signs_opt.has_value() && signs_opt->defined()) {
        signs_in = signs_opt->to(torch::kCPU).contiguous();
    }
    const int64_t dev_index = device.index();

    const int32_t perm_dtype = static_cast<int32_t>(perm_in.scalar_type());
    uint64_t key = hash_bytes(&dev_index, sizeof(dev_index), 1469598103934665603ULL);
    key = hash_bytes(&perm_dtype, sizeof(perm_dtype), key);
    key = hash_bytes(perm_in.data_ptr(), static_cast<size_t>(perm_in.nbytes()), key);
    const uint8_t has_signs = signs_in.defined() ? 1 : 0;
    key = hash_bytes(&has_signs, 1, key);
    if (has_signs) {
        const int32_t signs_dtype = static_cast<int32_t>(signs_in.scalar_type());
        key = hash_bytes(&signs_dtype, sizeof(signs_dtype), key);
        key = hash_bytes(signs_in.data_ptr(), static_cast<size_t>(signs_in.nbytes()), key);
    }

    {
        std::lock_guard<std::mutex> lock(g_precond_cache_mutex);
        auto it = g_precond_cache.find(key);
        if (it != g_precond_cache.end()
            && it->second->device_index == dev_index
            && same_content(it->second->perm_cpu, perm_in)
            && same_content(it->second->signs_cpu, signs_in)) {
            it->second->last_used = ++g_precond_clock;
            ++g_precond_stats.hits;
            return it->second;
        }
    }

    auto perm_cpu = perm_in.to(torch::kInt64);
    // The kernels index with perm unchecked; validate once per entry (a hit has byte-identical content).
    const int64_t* perm_values = perm_cpu.data_ptr<int64_t>();
    for (int64_t i = 0; i < perm_cpu.numel(); ++i) {
        if (perm_values[i] < 0 || perm_values[i] >= perm_cpu.numel()) {
            throw std::invalid_argument("perm entry out of range");
        }
    }
    torch::Tensor signs_cpu;
    if (signs_in.defined()) signs_cpu = signs_in.to(torch::kFloat32).contiguous();
    auto inv_perm_cpu_long = perm_cpu.argsort();

    auto entry = std::make_shared<PrecondCacheEntry>();
    // Own copies (the caller may mutate its tensors later) for hit validation.
    entry->perm_cpu = perm_in.clone();
    if (signs_in.defined()) entry->signs_cpu = signs_in.clone();
    entry->device_index = dev_index;
    entry->perm_device = perm_cpu.to(torch::kInt32).to(device).contiguous();
    entry->inv_perm = inv_perm_cpu_long.to(torch::kInt32).contiguous().to(device).contiguous();
    if (signs_cpu.defined()) {
        entry->signs_device = signs_cpu.to(device).contiguous();
        entry->signs_reordered =
            signs_cpu.index_select(0, inv_perm_cpu_long).contiguous().to(device).contiguous();
    }

    std::lock_guard<std::mutex> lock(g_precond_cache_mutex);
    ++g_precond_stats.misses;
    entry->last_used = ++g_precond_clock;
    // A same-key entry here is a lost build race or a hash collision; replace it.
    g_precond_cache[key] = entry;
    while (g_precond_cache.size() > kPrecondCacheCap) {
        auto victim = g_precond_cache.begin();
        for (auto it = g_precond_cache.begin(); it != g_precond_cache.end(); ++it) {
            if (it->second->last_used < victim->second->last_used) victim = it;
        }
        g_precond_cache.erase(victim);
        ++g_precond_stats.evictions;
    }
    return entry;
}

pybind11::dict precond_cache_stats_impl() {
    std::lock_guard<std::mutex> lock(g_precond_cache_mutex);
    pybind11::dict d;
    d["size"] = g_precond_cache.size();
    d["hits"] = g_precond_stats.hits;
    d["misses"] = g_precond_stats.misses;
    d["evictions"] = g_precond_stats.evictions;
    return d;
}

// Apply signs/perm tensors to args. precond_keepalive must outlive the kernel call.
// signs_owned is only populated for the signs-without-perm case.
void apply_precond_args(
    sycl_quantization_args& args,
    const c10::optional<torch::Tensor>& signs_opt,
    const c10::optional<torch::Tensor>& perm_opt,
    const torch::Device& device,
    torch::Tensor& signs_owned,
    PrecondHandle& precond_keepalive)
{
    if (perm_opt.has_value() && perm_opt->defined()) {
        precond_keepalive = get_or_build_precond_cache(*perm_opt, signs_opt, device);
        const auto& precond = *precond_keepalive;
        args.perm = precond.perm_device.data_ptr<int32_t>();
        args.inv_perm = precond.inv_perm.data_ptr<int32_t>();
        if (precond.signs_device.defined()) {
            args.signs = precond.signs_device.data_ptr<float>();
            args.signs_reordered = precond.signs_reordered.data_ptr<float>();
        }
    } else if (signs_opt.has_value() && signs_opt->defined()) {
        signs_owned = signs_opt->to(torch::kFloat32).to(device).contiguous();
        args.signs = signs_owned.data_ptr<float>();
        args.signs_reordered = signs_owned.data_ptr<float>();
    }
}

// kvbundle tables (fused / paged attention, see quant_sycl.hpp): signs float32 / perm int32 of shape
// [rows, width], already on the device (zero-copy; the caller keeps them alive) or uploaded here.
void apply_bundle_args(
    sycl_quantization_args& args, bool rh,
    const c10::optional<torch::Tensor>& signs_opt, const c10::optional<torch::Tensor>& perm_opt,
    int bundle_mode, int64_t bundle_block, int64_t layers, int64_t fused_heads, int64_t head_dim,
    const torch::Device& device, torch::Tensor& signs_dev, torch::Tensor& perm_dev)
{
    if (bundle_mode == 0) {
        return;
    }
    if (bundle_mode != 1 && bundle_mode != 2) {
        throw std::invalid_argument("bundle_mode must be 0, 1 (per_head) or 2 (per_layer)");
    }
    if (!rh || !signs_opt.has_value() || !signs_opt->defined() || !perm_opt.has_value() || !perm_opt->defined()) {
        throw std::invalid_argument("bundle preconditioning needs rh with signs and perm tables");
    }
    if (bundle_mode == 2 && fused_heads % 2 != 0) {
        throw std::invalid_argument("per_layer bundle tables need fused K|V heads");
    }
    const int64_t width = bundle_mode == 2 ? (fused_heads / 2) * head_dim : head_dim;
    const int64_t rows = layers * (bundle_mode == 2 ? 2 : fused_heads);
    if (bundle_block < 32 || bundle_block > 1024 || (bundle_block & (bundle_block - 1)) != 0
        || width % bundle_block != 0) {
        throw std::invalid_argument("bundle_block must be a power of two in [32, 1024] dividing the table width");
    }
    if (signs_opt->numel() != rows * width || perm_opt->numel() != rows * width) {
        throw std::invalid_argument("bundle signs/perm must hold layers x table-rows x width entries");
    }
    // On whichever device the tables live (the kernels index with perm unchecked).
    const auto [perm_min, perm_max] = torch::aminmax(*perm_opt);
    if (perm_min.item<int64_t>() < 0 || perm_max.item<int64_t>() >= width) {
        throw std::invalid_argument("bundle perm entry out of range");
    }
    signs_dev = signs_opt->to(device, torch::kFloat32).contiguous();
    perm_dev = perm_opt->to(device, torch::kInt32).contiguous();
    args.bundle_mode = bundle_mode;
    args.bundle_perm = perm_dev.data_ptr<int32_t>();
    args.bundle_signs = signs_dev.data_ptr<float>();
    args.bundle_block = bundle_block;
}

// RH tables for the non-direct entries (signs / perm of the RH transform length: head_dim for per_channel, one chunk
// otherwise, as in quant.h validate_quant_args). The kernels do no bounds checks, so stale or mis-sized tables are
// rejected here rather than read past their end.
// The layout arguments only choose the chunking; reject one that disagrees with the data (a larger layout would read
// past the quantized input, a smaller one silently truncates).
int64_t element_count_from_layout(int blocks_num, int block_size, int head_num, int head_dim) {
    return static_cast<int64_t>(blocks_num) * block_size * head_num * head_dim;
}

void check_layout_matches(int64_t tensor_numel, const char* what,
                          int blocks_num, int block_size, int head_num, int head_dim, int64_t expected_numel) {
    if (blocks_num <= 0 || block_size <= 0 || head_num <= 0 || head_dim <= 0) {
        throw std::invalid_argument("blocks_num, block_size, head_num and head_dim must all be positive");
    }
    if (tensor_numel != expected_numel) {
        throw std::invalid_argument(
            std::string(what) + " has " + std::to_string(tensor_numel) + " elements but blocks_num*block_size*head_num*head_dim"
            " implies " + std::to_string(expected_numel));
    }
}

void check_rh_tables(const sycl_quantization_args& args, int64_t element_count,
                     const c10::optional<torch::Tensor>& signs_opt, const c10::optional<torch::Tensor>& perm_opt)
{
    if (!args.rh) {
        return;
    }
    const int64_t transform_len = args.scaling_method == "per_channel"
        ? args.head_dim : element_count / compute_num_chunks(args, element_count);
    if (transform_len < 1 || (transform_len & (transform_len - 1)) != 0) {
        throw std::invalid_argument("rh (Hadamard) requires the transform length to be a power of 2");
    }
    const int64_t units = args.scaling_method == "per_channel" && args.num_layers > 0 ? args.num_layers : 1;
    if (element_count % (units * transform_len) != 0) {
        throw std::invalid_argument("element_count must be divisible by the rh transform length");
    }
    if (signs_opt.has_value() && signs_opt->defined() && signs_opt->numel() != transform_len) {
        throw std::invalid_argument("signs length must equal the RH transform length");
    }
    // perm values are range-checked when apply_precond_args builds the device cache entry.
    if (perm_opt.has_value() && perm_opt->defined() && perm_opt->numel() != transform_len) {
        throw std::invalid_argument("perm length must equal the RH transform length");
    }
}

}  // namespace

// ---------------------------------------------------------------------------
// Public API: quantize_kvcache_xpu
// ---------------------------------------------------------------------------
// Input: XPU tensor (fp16/bf16/fp32)
// Returns: (quantized_xpu_tensor, scale_bytes)
// Scale bytes use the same binary format as CPU wrapper (compatible with KVW3).
std::tuple<torch::Tensor, pybind11::bytes>
quantize_kvcache_xpu(
    torch::Tensor src,
    int qbit,
    int blocks_num,
    int block_size,
    int head_num,
    int head_dim,
    bool rh,
    bool asym,
    const std::string& scaling_method,
    c10::optional<torch::Tensor> signs_opt,
    c10::optional<torch::Tensor> perm_opt)
{
    ensure_xpu_tensor(src, "src");
    auto src_contig = src.contiguous();
    int64_t element_count = src_contig.numel();
    check_layout_matches(element_count, "src", blocks_num, block_size, head_num, head_dim, element_count_from_layout(blocks_num, block_size, head_num, head_dim));

    auto args = build_sycl_args(
        qbit, blocks_num, block_size, head_num, head_dim, rh, asym, scaling_method);

    // Handle preconditioning tensors (move to XPU if needed)
    torch::Tensor signs_t;
    PrecondHandle perm_t;
    check_rh_tables(args, element_count, signs_opt, perm_opt);
    apply_precond_args(args, signs_opt, perm_opt, src.device(), signs_t, perm_t);

    // Allocate output tensor
    auto q_dtype = (qbit <= 8) ? torch::kInt8 : torch::kInt16;
    int64_t dst_numel = (qbit == 4)
        ? packed_size_q4(element_count)
        : element_count;
    auto dst = torch::empty(
        {dst_numel}, src_contig.options().dtype(q_dtype));

    // Use PyTorch tensors for device scale buffers (avoids sycl::malloc_device leak on iGPU)
    int64_t num_chunks = compute_num_chunks(args, element_count);
    auto scale_opts = src_contig.options().dtype(torch::kFloat32);
    auto d_scales_t = torch::empty({num_chunks}, scale_opts);
    auto d_zps_t = torch::zeros({num_chunks}, scale_opts);
    float* d_scales = d_scales_t.data_ptr<float>();
    float* d_zps = d_zps_t.data_ptr<float>();

    // Launch quantize kernel
    auto& queue = get_current_queue();
    sycl::event quant_event;
    if (qbit <= 8) {
        quant_event = dispatch_quantize_by_kvtype<int8_t>(
            queue, src_contig,
            reinterpret_cast<int8_t*>(dst.data_ptr()),
            d_scales, d_zps, element_count, args, {});
    } else {
        quant_event = dispatch_quantize_by_kvtype<int16_t>(
            queue, src_contig,
            reinterpret_cast<int16_t*>(dst.data_ptr()),
            d_scales, d_zps, element_count, args, {});
    }
    // Copy scales/zps to host via pinned memory; one wait.
    size_t num_chunks_bytes = static_cast<size_t>(num_chunks) * sizeof(float);
    HostScratch<float> h_scales(num_chunks, queue);
    HostScratch<float> h_zps(num_chunks, queue);
    sycl::event scales_evt = queue.memcpy(h_scales.get(), d_scales, num_chunks_bytes, {quant_event});
    sycl::event zps_evt = queue.memcpy(h_zps.get(), d_zps, num_chunks_bytes, {quant_event});
    sycl::event::wait({scales_evt, zps_evt});

    // Serialize to the same format as CPU wrapper
    std::string scale_blob = serialize_scales(
        h_scales.get(), h_zps.get(), num_chunks);

    return std::make_tuple(dst, pybind11::bytes(scale_blob));
}

// ---------------------------------------------------------------------------
// Public API: dequantize_kvcache_xpu
// ---------------------------------------------------------------------------
// Input: XPU quantized tensor + scale bytes
// Returns: dequantized XPU tensor (fp16/bf16/fp32)
torch::Tensor dequantize_kvcache_xpu(
    torch::Tensor src,
    pybind11::bytes scale_bytes_py,
    int qbit,
    int blocks_num,
    int block_size,
    int head_num,
    int head_dim,
    bool rh,
    bool asym,
    const std::string& scaling_method,
    torch::ScalarType output_dtype,
    c10::optional<torch::Tensor> signs_opt,
    c10::optional<torch::Tensor> perm_opt)
{
    ensure_xpu_tensor(src, "src");
    auto src_contig = src.contiguous();

    int64_t element_count = static_cast<int64_t>(blocks_num)
        * block_size * head_num * head_dim;
    check_layout_matches(src_contig.numel(), "quantized src", blocks_num, block_size, head_num, head_dim,
                         qbit == 4 ? packed_size_q4(element_count) : element_count);

    auto args = build_sycl_args(
        qbit, blocks_num, block_size, head_num, head_dim, rh, asym, scaling_method);

    // Handle preconditioning tensors
    torch::Tensor signs_t;
    PrecondHandle perm_t;
    check_rh_tables(args, element_count, signs_opt, perm_opt);
    apply_precond_args(args, signs_opt, perm_opt, src.device(), signs_t, perm_t);

    // Allocate output tensor
    auto dst = torch::empty(
        {element_count},
        src_contig.options().dtype(output_dtype));

    // Deserialize scales from blob (host-only, not the bottleneck).
    std::string scale_blob(scale_bytes_py);
    std::vector<float> h_scales, h_zps;
    deserialize_scales(scale_blob, h_scales, h_zps);
    int64_t num_chunks = static_cast<int64_t>(h_scales.size());

    auto& queue = get_current_queue();

    // Stage scales/zps through pinned host memory for the H2D copy.
    size_t num_chunks_bytes = static_cast<size_t>(num_chunks) * sizeof(float);
    HostScratch<float> h_scales_pinned(num_chunks, queue);
    HostScratch<float> h_zps_pinned(num_chunks, queue);
    std::memcpy(h_scales_pinned.get(), h_scales.data(), num_chunks_bytes);
    std::memcpy(h_zps_pinned.get(), h_zps.data(), num_chunks_bytes);

    auto scale_opts = src_contig.options().dtype(torch::kFloat32);
    auto d_scales_t = torch::empty({num_chunks}, scale_opts);
    auto d_zps_t = torch::empty({num_chunks}, scale_opts);
    float* d_scales = d_scales_t.data_ptr<float>();
    float* d_zps = d_zps_t.data_ptr<float>();
    sycl::event scales_evt = queue.memcpy(d_scales, h_scales_pinned.get(), num_chunks_bytes);
    sycl::event zps_evt = queue.memcpy(d_zps, h_zps_pinned.get(), num_chunks_bytes);

    // Launch dequantize kernel, chained on the H2D copies above (no extra
    // host wait in between).
    sycl::event dequant_event;
    if (qbit <= 8) {
        dequant_event = dispatch_dequantize_by_kvtype<int8_t>(
            queue,
            reinterpret_cast<const int8_t*>(src_contig.data_ptr()),
            dst, d_scales, d_zps, element_count, args, {scales_evt, zps_evt});
    } else {
        dequant_event = dispatch_dequantize_by_kvtype<int16_t>(
            queue,
            reinterpret_cast<const int16_t*>(src_contig.data_ptr()),
            dst, d_scales, d_zps, element_count, args, {scales_evt, zps_evt});
    }
    // Sync point guarding dst.
    dequant_event.wait();

    return dst;
}

// Shared per-plane quantize/dequantize core.
struct XpuPlaneQuantResult {
    // XPU-resident if keep_on_device=true, else CPU.
    torch::Tensor q_data_cpu;
    std::string scale_data;
};

XpuPlaneQuantResult quantize_plane_xpu(
    sycl::queue& queue, const torch::Tensor& plane_xpu, int qbit,
    const sycl_quantization_args& args, int64_t num_layers, int64_t element_count,
    bool keep_on_device = false)
{
    auto q_dtype = (qbit <= 8) ? torch::kInt8 : torch::kInt16;
    int64_t dst_numel = packed_numel_for_qbit(element_count, qbit);
    auto dst = torch::empty({dst_numel}, plane_xpu.options().dtype(q_dtype));

    int64_t num_chunks = compute_num_chunks(args, element_count);
    auto scale_opts = plane_xpu.options().dtype(torch::kFloat32);
    auto d_scales_t = torch::empty({num_chunks}, scale_opts);
    auto d_zps_t = torch::zeros({num_chunks}, scale_opts);
    float* d_scales = d_scales_t.data_ptr<float>();
    float* d_zps = d_zps_t.data_ptr<float>();

    sycl::event quant_event;
    if (qbit <= 8) {
        quant_event = dispatch_quantize_by_kvtype<int8_t>(
            queue, plane_xpu, reinterpret_cast<int8_t*>(dst.data_ptr()),
            d_scales, d_zps, element_count, args, {});
    } else {
        quant_event = dispatch_quantize_by_kvtype<int16_t>(
            queue, plane_xpu, reinterpret_cast<int16_t*>(dst.data_ptr()),
            d_scales, d_zps, element_count, args, {});
    }

    size_t num_chunks_bytes = static_cast<size_t>(num_chunks) * sizeof(float);
    HostScratch<float> h_scales(num_chunks, queue);
    HostScratch<float> h_zps(num_chunks, queue);
    sycl::event scales_evt = queue.memcpy(h_scales.get(), d_scales, num_chunks_bytes, {quant_event});
    sycl::event zps_evt = queue.memcpy(h_zps.get(), d_zps, num_chunks_bytes, {quant_event});
    sycl::event::wait({scales_evt, zps_evt});

    int64_t chunks_per_layer = compute_chunks_per_layer(args);
    std::string scale_data = pack_scale_blob_per_layer(
        h_scales.get(), h_zps.get(), num_layers > 0 ? num_layers : 1, chunks_per_layer);

    // In-order XPU stream: dst.cpu() waits for the kernel. keep_on_device=true skips
    // the D2H so batched callers can download once.
    if (keep_on_device) {
        return {dst, scale_data};
    }
    auto dst_cpu = dst.to(torch::kCPU).contiguous();
    return {dst_cpu, scale_data};
}

bool device_scale_pack_enabled();

class KvwParseScaleBlobKernel;

// Inverse of format_scale_blob_xpu: scatters every (idx, scale, zp) entry of the
// per-layer blob into dense per-chunk arrays (layer-major), the same result as
// parse_scale_blob_per_layer + the host-to-device copies, but on the device.
sycl::event parse_scale_blob_xpu(
    sycl::queue& queue, const uint8_t* d_blob, float* d_scales, float* d_zps,
    int64_t layers, int64_t chunks_per_layer)
{
    const int64_t n = layers * chunks_per_layer;
    constexpr int64_t kWg = 256;
    const size_t global = static_cast<size_t>(((n + kWg - 1) / kWg) * kWg);
    constexpr int64_t kEntryBytes = 12;
    const int64_t seg_bytes = static_cast<int64_t>(sizeof(uint32_t)) + chunks_per_layer * kEntryBytes;
    return queue.submit([&](sycl::handler& cgh) {
        cgh.parallel_for<KvwParseScaleBlobKernel>(
            sycl::nd_range<1>(global, static_cast<size_t>(kWg)),
            [=](sycl::nd_item<1> item) {
                const int64_t i = static_cast<int64_t>(item.get_global_id(0));
                if (i >= n) return;
                const int64_t layer = i / chunks_per_layer;
                const int64_t e = i - layer * chunks_per_layer;
                const uint32_t* ent = reinterpret_cast<const uint32_t*>(
                    d_blob + layer * seg_bytes + 4 + e * kEntryBytes);
                const int64_t idx = static_cast<int64_t>(ent[0]);
                if (idx < chunks_per_layer) {  // same guard as deserialize_scales
                    d_scales[layer * chunks_per_layer + idx] = sycl::bit_cast<float>(ent[1]);
                    d_zps[layer * chunks_per_layer + idx] = sycl::bit_cast<float>(ent[2]);
                }
            });
    });
}

// Same validation parse_scale_blob_per_layer performs, but reading only the
// per-layer count headers (O(layers)); the entries themselves are parsed on the
// device. Returns the number of blob bytes the layers occupy.
size_t validate_scale_blob_per_layer(
    const char* blob, size_t blob_size, int64_t num_layers, int64_t chunks_per_layer)
{
    constexpr size_t entry_size = sizeof(uint32_t) + 2 * sizeof(float);
    size_t offset = 0;
    for (int64_t l = 0; l < num_layers; ++l) {
        if (offset + sizeof(uint32_t) > blob_size) {
            throw std::invalid_argument("kvweave scale blob too short for per-layer split.");
        }
        uint32_t count = 0;
        std::memcpy(&count, blob + offset, sizeof(uint32_t));
        if (static_cast<int64_t>(count) != chunks_per_layer) {
            throw std::invalid_argument("kvweave scale blob chunk count does not match expected layout.");
        }
        const size_t segment_bytes = sizeof(uint32_t) + static_cast<size_t>(count) * entry_size;
        if (offset + segment_bytes > blob_size) {
            throw std::invalid_argument("kvweave scale blob truncated within a layer segment.");
        }
        offset += segment_bytes;
    }
    return offset;
}

// wait=false returns once the work is enqueued on `queue`. `scale_blob` may be freed
// on return (it is staged through a torch pinned buffer that the host allocator keeps
// until the upload has run); `q_xpu` and the destination must stay valid until the
// stream passes this point. The KVWEAVE_DEVICE_SCALE_PACK=0 path still waits for its
// scale uploads (its staging is released on return) but not for the kernel.
torch::Tensor dequantize_plane_xpu(
    sycl::queue& queue, const torch::Tensor& q_xpu, const char* scale_blob, size_t scale_blob_size,
    int qbit, const sycl_quantization_args& args, int64_t num_layers,
    int64_t element_count, torch::ScalarType output_dtype,
    bool paged_dst = false, bool wait = true)
{
    NativeTransferTrace trace("decode");
    int64_t chunks_per_layer = compute_chunks_per_layer(args);
    int64_t layers_in_blob = num_layers > 0 ? num_layers : 1;
    auto scale_opts = q_xpu.options().dtype(torch::kFloat32);
    std::vector<sycl::event> scale_deps;
    torch::Tensor d_scales_t, d_zps_t, d_blob_t;  // keep device buffers alive until the kernel is done
    if (device_scale_pack_enabled()) {
        // One upload of the raw blob; the device parses it (no host entry loop,
        // no intermediate std::vector / pinned staging).
        const size_t used = validate_scale_blob_per_layer(
            scale_blob, scale_blob_size, layers_in_blob, chunks_per_layer);
        const int64_t num_chunks = layers_in_blob * chunks_per_layer;
        d_blob_t = torch::empty({static_cast<int64_t>(used)}, q_xpu.options().dtype(torch::kUInt8));
        d_scales_t = torch::zeros({num_chunks}, scale_opts);  // entries with idx >= count stay 0, as before
        d_zps_t = torch::zeros({num_chunks}, scale_opts);
        if (wait) {
            queue.memcpy(d_blob_t.data_ptr(), scale_blob, used);  // in-order queue: the parse below runs after it
        } else {
            // The caller's blob may be gone before an async copy from it would run.
            auto h_blob = torch::empty({static_cast<int64_t>(used)},
                                       torch::TensorOptions().dtype(torch::kUInt8).pinned_memory(true));
            std::memcpy(h_blob.data_ptr(), scale_blob, used);
            d_blob_t.copy_(h_blob, /*non_blocking=*/true);  // same stream, so still ahead of the parse
        }
        parse_scale_blob_xpu(
            queue, d_blob_t.data_ptr<uint8_t>(), d_scales_t.data_ptr<float>(),
            d_zps_t.data_ptr<float>(), layers_in_blob, chunks_per_layer);
    } else {
        std::vector<float> h_scales, h_zps;
        parse_scale_blob_per_layer(std::string(scale_blob, scale_blob_size), layers_in_blob,
                                   chunks_per_layer, h_scales, h_zps);
        int64_t num_chunks = static_cast<int64_t>(h_scales.size());

        size_t num_chunks_bytes = static_cast<size_t>(num_chunks) * sizeof(float);
        HostScratch<float> h_scales_pinned(num_chunks, queue);
        HostScratch<float> h_zps_pinned(num_chunks, queue);
        std::memcpy(h_scales_pinned.get(), h_scales.data(), num_chunks_bytes);
        std::memcpy(h_zps_pinned.get(), h_zps.data(), num_chunks_bytes);

        d_scales_t = torch::empty({num_chunks}, scale_opts);
        d_zps_t = torch::empty({num_chunks}, scale_opts);
        scale_deps.push_back(queue.memcpy(d_scales_t.data_ptr<float>(), h_scales_pinned.get(), num_chunks_bytes));
        scale_deps.push_back(queue.memcpy(d_zps_t.data_ptr<float>(), h_zps_pinned.get(), num_chunks_bytes));
        // The pinned staging buffers are released on return, so the copies must finish first.
        sycl::event::wait(scale_deps);
    }
    float* d_scales = d_scales_t.data_ptr<float>();
    float* d_zps = d_zps_t.data_ptr<float>();
    trace.mark("scales");

    // paged_dst: the kernel writes straight into paged KV (args.paged_*), so no
    // dense output is allocated; dst_xpu only carries the dtype for dispatch.
    auto dst_xpu = torch::empty({paged_dst ? 0 : element_count},
                                q_xpu.options().dtype(output_dtype));
    trace.mark("output_alloc");
    sycl::event dequant_event;
    if (qbit <= 8) {
        dequant_event = dispatch_dequantize_by_kvtype<int8_t>(
            queue, reinterpret_cast<const int8_t*>(q_xpu.data_ptr()),
            dst_xpu, d_scales, d_zps, element_count, args, scale_deps);
    } else {
        dequant_event = dispatch_dequantize_by_kvtype<int16_t>(
            queue, reinterpret_cast<const int16_t*>(q_xpu.data_ptr()),
            dst_xpu, d_scales, d_zps, element_count, args, scale_deps);
    }
    trace.mark("kernel_submit");
    if (wait) {
        dequant_event.wait();
        trace.mark("kernel_wait");
    }
    return dst_xpu;
}

// Upload the first `q_numel` bytes of a CPU q payload to a fresh device buffer.
// wait=true is torch's copy, which for pageable memory waits for all work already
// queued on the device. wait=false DMAs straight from the host buffer on `queue`
// and returns: the caller keeps `q_data`'s memory alive and unmodified until the
// stream passes this point (e.g. an LMCache SHM slot held until its commit).
torch::Tensor upload_q_to_xpu(
    sycl::queue& queue, const torch::Tensor& q_data, int64_t q_numel, const torch::Device& device, bool wait)
{
    if (wait) {
        return q_data.contiguous().view(torch::kInt8).narrow(0, 0, q_numel)
                     .to(device).contiguous();
    }
    if (!q_data.is_contiguous()) {
        throw std::invalid_argument("nonblocking decode needs a contiguous q_data");
    }
    auto q_xpu = torch::empty({q_numel}, torch::TensorOptions().dtype(torch::kInt8).device(device));
    queue.memcpy(q_xpu.data_ptr(), q_data.data_ptr(), static_cast<size_t>(q_numel));
    return q_xpu;
}

torch::Tensor dequantize_plane_xpu(
    sycl::queue& queue, const torch::Tensor& q_xpu, const std::string& scale_blob,
    int qbit, const sycl_quantization_args& args, int64_t num_layers,
    int64_t element_count, torch::ScalarType output_dtype,
    bool paged_dst = false)
{
    return dequantize_plane_xpu(queue, q_xpu, scale_blob.data(), scale_blob.size(), qbit, args,
                                num_layers, element_count, output_dtype, paged_dst);
}

// ---------------------------------------------------------------------------
// Public API: kvweave_serialize_chunk_state_multi /
// kvweave_dequantize_chunk_state_multi
// ---------------------------------------------------------------------------
// Batched variant of the *_chunk_state functions for N planes. One H2D upload and
// one D2H download. Per-item framing is identical to the single-item calls.
// Requires a homogeneous input (quantize) or output (dequantize) dtype across
// items; qbit, scaling method, rh, asym and layout may differ.
std::vector<pybind11::bytes> kvweave_serialize_chunk_state_multi_xpu(
    std::vector<torch::Tensor> srcs,
    std::vector<pybind11::bytes> header_bytes_list,
    std::vector<int64_t> scale_ids,
    std::vector<int> qbits,
    std::vector<int64_t> blocks_nums,
    std::vector<int64_t> block_sizes,
    std::vector<int64_t> head_nums,
    std::vector<int64_t> head_dims,
    std::vector<int64_t> num_layers_list,
    std::vector<bool> rhs,
    std::vector<bool> asyms,
    std::vector<std::string> scaling_methods,
    std::vector<c10::optional<torch::Tensor>> signs_list,
    std::vector<c10::optional<torch::Tensor>> perm_list,
    int num_threads = 0)
{
    (void)scale_ids;
    (void)num_threads;
    const size_t n = srcs.size();
    if (n == 0) {
        return {};
    }
    if (header_bytes_list.size() != n || qbits.size() != n || blocks_nums.size() != n ||
        block_sizes.size() != n || head_nums.size() != n || head_dims.size() != n ||
        num_layers_list.size() != n || rhs.size() != n || asyms.size() != n ||
        scaling_methods.size() != n || signs_list.size() != n || perm_list.size() != n) {
        throw std::invalid_argument(
            "kvweave_serialize_chunk_state_multi: all per-item argument lists must have the same length as srcs.");
    }
    for (auto& s : srcs) {
        ensure_cpu_tensor(s, "src");
    }
    auto common_dtype = srcs[0].scalar_type();
    for (const auto& s : srcs) {
        if (s.scalar_type() != common_dtype) {
            throw std::invalid_argument(
                "kvweave_serialize_chunk_state_multi requires all items to share one input dtype.");
        }
    }

    // Single combined H2D upload (item dtypes share common_dtype).
    std::vector<torch::Tensor> flat_inputs(n);
    std::vector<int64_t> elem_offsets(n + 1, 0);
    for (size_t i = 0; i < n; ++i) {
        flat_inputs[i] = srcs[i].contiguous().view({-1});
        elem_offsets[i + 1] = elem_offsets[i] + flat_inputs[i].numel();
    }
    auto concat_cpu = torch::cat(flat_inputs, 0);
    auto& queue = get_current_queue();
    auto concat_xpu = concat_cpu.to(torch::Device(torch::kXPU));

    std::vector<XpuPlaneQuantResult> results(n);
    std::vector<torch::Tensor> signs_owned(n);
    std::vector<PrecondHandle> perm_owned(n);
    for (size_t i = 0; i < n; ++i) {
        int64_t element_count = elem_offsets[i + 1] - elem_offsets[i];
        auto plane_xpu = concat_xpu.narrow(0, elem_offsets[i], element_count);

        auto args = build_sycl_args(
            qbits[i], static_cast<int>(blocks_nums[i]), static_cast<int>(block_sizes[i]),
            static_cast<int>(head_nums[i]), static_cast<int>(head_dims[i]),
            rhs[i], asyms[i], scaling_methods[i], num_layers_list[i]);
        check_rh_tables(args, element_count, signs_list[i], perm_list[i]);
        apply_precond_args(
            args, signs_list[i], perm_list[i], plane_xpu.device(), signs_owned[i], perm_owned[i]);

        results[i] = quantize_plane_xpu(
            queue, plane_xpu, qbits[i], args, num_layers_list[i], element_count,
            /*keep_on_device=*/true);
    }

    // Single combined D2H download (byte view; item dtypes may differ).
    std::vector<torch::Tensor> flat_outputs(n);
    std::vector<int64_t> byte_offsets(n + 1, 0);
    for (size_t i = 0; i < n; ++i) {
        flat_outputs[i] = results[i].q_data_cpu.view(torch::kUInt8).view({-1});
        byte_offsets[i + 1] = byte_offsets[i] + flat_outputs[i].numel();
    }
    auto concat_out_xpu = torch::cat(flat_outputs, 0);
    auto concat_out_cpu = concat_out_xpu.to(torch::kCPU).contiguous();

    std::vector<pybind11::bytes> payloads(n);
    for (size_t i = 0; i < n; ++i) {
        auto q_bytes = concat_out_cpu.narrow(0, byte_offsets[i], byte_offsets[i + 1] - byte_offsets[i]);
        std::string hdr_str(header_bytes_list[i]);
        const std::string& scale_data = results[i].scale_data;
        if (scale_data.size() > UINT32_MAX) {
            throw std::runtime_error("kvweave scale blob exceeds uint32 length framing limit");
        }
        uint32_t scale_len = static_cast<uint32_t>(scale_data.size());
        size_t total = hdr_str.size() + 4u + scale_len + static_cast<size_t>(q_bytes.numel());
        std::string out;
        out.reserve(total);
        out += hdr_str;
        auto append_be32 = [&](uint32_t v) {
            out += static_cast<char>((v >> 24) & 0xFF);
            out += static_cast<char>((v >> 16) & 0xFF);
            out += static_cast<char>((v >>  8) & 0xFF);
            out += static_cast<char>((v >>  0) & 0xFF);
        };
        append_be32(scale_len);
        out += scale_data;
        out.append(reinterpret_cast<const char*>(q_bytes.data_ptr()), static_cast<size_t>(q_bytes.numel()));
        payloads[i] = pybind11::bytes(out);
    }
    return payloads;
}

std::vector<torch::Tensor> kvweave_dequantize_chunk_state_multi_xpu(
    std::vector<torch::Tensor> q_datas,
    std::vector<pybind11::bytes> scale_bytes_list,
    std::vector<int64_t> num_layers_list,
    std::vector<int64_t> chunk_tokens_list,
    std::vector<int64_t> h_merged_list,
    std::vector<int> qbits,
    std::vector<int64_t> blocks_nums,
    std::vector<int64_t> block_sizes,
    std::vector<int64_t> head_nums,
    std::vector<int64_t> head_dims,
    std::vector<bool> rhs,
    std::vector<bool> asyms,
    std::vector<std::string> scaling_methods,
    std::vector<torch::ScalarType> output_dtypes,
    std::vector<c10::optional<torch::Tensor>> signs_list,
    std::vector<c10::optional<torch::Tensor>> perm_list,
    int num_threads = 0)
{
    NativeTransferTrace trace("decode_multi");
    (void)num_threads;
    const size_t n = q_datas.size();
    if (n == 0) {
        return {};
    }
    if (scale_bytes_list.size() != n || num_layers_list.size() != n || chunk_tokens_list.size() != n ||
        h_merged_list.size() != n || qbits.size() != n || blocks_nums.size() != n ||
        block_sizes.size() != n || head_nums.size() != n || head_dims.size() != n ||
        rhs.size() != n || asyms.size() != n || scaling_methods.size() != n ||
        output_dtypes.size() != n || signs_list.size() != n || perm_list.size() != n) {
        throw std::invalid_argument(
            "kvweave_dequantize_chunk_state_multi: all per-item argument lists must have the same length as q_datas.");
    }
    for (auto& q : q_datas) {
        ensure_cpu_tensor(q, "q_data");
    }
    auto common_output_dtype = output_dtypes[0];
    for (const auto& dt : output_dtypes) {
        if (dt != common_output_dtype) {
            throw std::invalid_argument(
                "kvweave_dequantize_chunk_state_multi requires all items to share one output dtype.");
        }
    }

    // Single combined H2D upload (byte view; item dtypes may differ).
    std::vector<torch::Tensor> flat_inputs(n);
    std::vector<int64_t> byte_offsets(n + 1, 0);
    for (size_t i = 0; i < n; ++i) {
        auto contig = q_datas[i].contiguous();
        auto expected_dtype = (qbits[i] <= 8) ? torch::kInt8 : torch::kInt16;
        if (contig.scalar_type() != expected_dtype) {
            throw std::invalid_argument("q_data dtype does not match qbit.");
        }
        flat_inputs[i] = contig.view(torch::kUInt8).view({-1});
        byte_offsets[i + 1] = byte_offsets[i] + flat_inputs[i].numel();
    }
    auto concat_cpu = torch::cat(flat_inputs, 0);
    trace.mark("cpu_concat");
    auto& queue = get_current_queue();
    auto concat_xpu = concat_cpu.to(torch::Device(torch::kXPU));
    trace.mark("upload");

    std::vector<torch::Tensor> results(n);
    std::vector<torch::Tensor> signs_owned(n);
    std::vector<PrecondHandle> perm_owned(n);
    for (size_t i = 0; i < n; ++i) {
        auto q_xpu = concat_xpu.narrow(0, byte_offsets[i], byte_offsets[i + 1] - byte_offsets[i]);

        auto args = build_sycl_args(
            qbits[i], static_cast<int>(blocks_nums[i]), static_cast<int>(block_sizes[i]),
            static_cast<int>(head_nums[i]), static_cast<int>(head_dims[i]),
            rhs[i], asyms[i], scaling_methods[i], num_layers_list[i]);
        check_rh_tables(args, num_layers_list[i] * chunk_tokens_list[i] * h_merged_list[i], signs_list[i], perm_list[i]);
        apply_precond_args(
            args, signs_list[i], perm_list[i], q_xpu.device(), signs_owned[i], perm_owned[i]);
        trace.mark("precond");

        int64_t numel = num_layers_list[i] * chunk_tokens_list[i] * h_merged_list[i];
        std::string scale_blob(scale_bytes_list[i]);
        results[i] = dequantize_plane_xpu(
            queue, q_xpu, scale_blob, qbits[i], args, num_layers_list[i], numel, output_dtypes[i]);
        trace.mark("plane");
    }

    // Single combined D2H download.
    auto concat_out_xpu = torch::cat(results, 0);
    trace.mark("device_concat");
    auto concat_out_cpu = concat_out_xpu.to(torch::kCPU).contiguous();
    trace.mark("download");

    std::vector<torch::Tensor> final_results(n);
    int64_t elem_offset = 0;
    for (size_t i = 0; i < n; ++i) {
        int64_t numel = num_layers_list[i] * chunk_tokens_list[i] * h_merged_list[i];
        final_results[i] = concat_out_cpu.narrow(0, elem_offset, numel)
            .view({num_layers_list[i], chunk_tokens_list[i], h_merged_list[i]})
            .contiguous();
        elem_offset += numel;
    }
    return final_results;
}

// ---------------------------------------------------------------------------
// Public API: kvweave_serialize_chunk_state / kvweave_dequantize_chunk_state
// ---------------------------------------------------------------------------
// Single-tensor fused multi-layer entry points; same name, argument order and wire
// framing as the CPU module.
//
// The SYCL kernel spans all layers in one launch, so a single scale segment is
// emitted. scale_id is unused (signature parity with the CPU module).
// Allocate an uninitialised bytes object; the caller must fill all `size` bytes.
pybind11::bytes alloc_bytes(size_t size, char** data) {
    PyObject* obj = PyBytes_FromStringAndSize(nullptr, static_cast<Py_ssize_t>(size));
    if (!obj) throw pybind11::error_already_set();
    *data = PyBytes_AS_STRING(obj);
    return pybind11::reinterpret_steal<pybind11::bytes>(obj);
}

void write_be32(char* out, uint32_t v) {
    out[0] = static_cast<char>((v >> 24) & 0xFF);
    out[1] = static_cast<char>((v >> 16) & 0xFF);
    out[2] = static_cast<char>((v >>  8) & 0xFF);
    out[3] = static_cast<char>((v >>  0) & 0xFF);
}

// A quantized single-plane state payload whose q data is still on the device.
// Wire format: header | scale_len(4BE) | scales | q_data.
struct StatePayload {
    XpuPlaneQuantResult plane;
    std::string header;
    size_t q_bytes = 0;
    size_t total = 0;
};

StatePayload quantize_state_payload(
    sycl::queue& queue,
    const torch::Tensor& src,
    const pybind11::bytes& header_bytes,
    int qbit, int blocks_num, int block_size, int head_num, int head_dim,
    int64_t num_layers, bool rh, bool asym, const std::string& scaling_method,
    const c10::optional<torch::Tensor>& signs_opt,
    const c10::optional<torch::Tensor>& perm_opt)
{
    ensure_cpu_tensor(src, "src");
    auto src_xpu = src.contiguous().to(torch::Device(torch::kXPU)).contiguous();

    auto args = build_sycl_args(
        qbit, blocks_num, block_size, head_num, head_dim, rh, asym, scaling_method, num_layers);

    torch::Tensor signs_t;
    PrecondHandle perm_t;
    check_rh_tables(args, src_xpu.numel(), signs_opt, perm_opt);
    apply_precond_args(args, signs_opt, perm_opt, src_xpu.device(), signs_t, perm_t);

    StatePayload p;
    // keep_on_device=true: q stays on the XPU so write_state_payload controls
    // the single D2H into the final destination.
    p.plane = quantize_plane_xpu(
        queue, src_xpu, qbit, args, num_layers, src_xpu.numel(), true);
    p.header = std::string(header_bytes);
    if (p.plane.scale_data.size() > UINT32_MAX) {
        throw std::runtime_error("kvweave scale blob exceeds uint32 length framing limit");
    }
    p.q_bytes = static_cast<size_t>(p.plane.q_data_cpu.numel()) * ((qbit <= 8) ? 1 : 2);
    p.total = p.header.size() + 4u + p.plane.scale_data.size() + p.q_bytes;
    return p;
}

// Write the payload into out[0, p.total). The q data is DMA'd straight from the
// device into `out`.
void write_state_payload(sycl::queue& queue, const StatePayload& p, char* out) {
    size_t off = 0;
    std::memcpy(out, p.header.data(), p.header.size());
    off += p.header.size();
    write_be32(out + off, static_cast<uint32_t>(p.plane.scale_data.size()));
    off += 4;
    std::memcpy(out + off, p.plane.scale_data.data(), p.plane.scale_data.size());
    off += p.plane.scale_data.size();
    queue.memcpy(out + off, p.plane.q_data_cpu.data_ptr(), p.q_bytes).wait();
}

// ---------------------------------------------------------------------------
// Device-assembled payload (quantize side)
//
// The classic path copies scales/zps to the host, formats the per-layer scale
// blob there entry by entry (and again into a std::string per layer), then does
// a second DMA for q_data -- two device waits plus a host loop that grows with
// the number of rows (590k entries for a 36-layer / 8-KV-head model at 1024
// tokens). Here the quantize kernel writes q_data into its own device buffer, a
// tiny kernel formats the scale blob on the device, and the
// scale blob + q_data are copied out with two async DMAs behind a single host wait.
// The wire bytes are identical to write_state_payload's.
// ---------------------------------------------------------------------------
struct DevicePayloadLayout {
    bool ok = false;
    int64_t pack_layers = 0;
    int64_t chunks_per_layer = 0;
    int64_t num_chunks = 0;
    int64_t element_count = 0;
    size_t scale_len = 0;   // bytes of the per-layer scale blob (without the 4-byte length prefix)
    size_t q_bytes = 0;
    size_t total = 0;       // header + 4 + scale_len + q_bytes
};

bool device_scale_pack_enabled() {
    static const bool enabled = [] {
        const char* v = std::getenv("KVWEAVE_DEVICE_SCALE_PACK");
        return !(v && std::string(v) == "0");
    }();
    return enabled;
}

DevicePayloadLayout plan_device_payload(
    const sycl_quantization_args& args, int64_t num_layers, int64_t element_count,
    int qbit, size_t header_size)
{
    DevicePayloadLayout lay;
    // Only the int8 / packed-int4 quantize kernels are covered; qbit > 8 (int16 output)
    // keeps the classic path.
    if (qbit > 8 || !device_scale_pack_enabled()) return lay;
    lay.pack_layers = num_layers > 0 ? num_layers : 1;
    lay.chunks_per_layer = compute_chunks_per_layer(args);
    lay.num_chunks = compute_num_chunks(args, element_count);
    if (lay.num_chunks != lay.pack_layers * lay.chunks_per_layer) return lay;
    constexpr size_t entry_bytes = sizeof(uint32_t) + 2 * sizeof(float);
    lay.scale_len = static_cast<size_t>(lay.pack_layers) *
        (sizeof(uint32_t) + static_cast<size_t>(lay.chunks_per_layer) * entry_bytes);
    if (lay.scale_len > UINT32_MAX) return lay;
    lay.element_count = element_count;
    lay.q_bytes = static_cast<size_t>(packed_numel_for_qbit(element_count, qbit));
    lay.total = header_size + sizeof(uint32_t) + lay.scale_len + lay.q_bytes;
    lay.ok = true;
    return lay;
}

class KvwFormatScaleBlobKernel;

// The current torch XPU stream's queue is in-order, so none of the launches/copies below
// take explicit event dependencies: passing one makes the L0 backend leave its immediate
// command-list path (measured +70-300 us per small copy).
// Writes `be32(scale_len)` at d_blob[0..4) and, for every layer segment, the same
// bytes serialize_scales() produces: count(u32) | [idx(u32) scale(f32) zp(f32)] * count
// (host byte order, idx local to the layer).
sycl::event format_scale_blob_xpu(
    sycl::queue& queue, const float* d_scales, const float* d_zps, uint8_t* d_blob,
    int64_t pack_layers, int64_t chunks_per_layer, uint32_t scale_len)
{
    const int64_t n = pack_layers * chunks_per_layer;
    constexpr int64_t kWg = 256;
    const size_t global = static_cast<size_t>(((n + kWg - 1) / kWg) * kWg);
    constexpr int64_t kEntryBytes = 12;
    const int64_t seg_bytes = static_cast<int64_t>(sizeof(uint32_t)) + chunks_per_layer * kEntryBytes;
    return queue.submit([&](sycl::handler& cgh) {
        cgh.parallel_for<KvwFormatScaleBlobKernel>(
            sycl::nd_range<1>(global, static_cast<size_t>(kWg)),
            [=](sycl::nd_item<1> item) {
                const int64_t i = static_cast<int64_t>(item.get_global_id(0));
                if (i == 0) {
                    d_blob[0] = static_cast<uint8_t>((scale_len >> 24) & 0xFF);
                    d_blob[1] = static_cast<uint8_t>((scale_len >> 16) & 0xFF);
                    d_blob[2] = static_cast<uint8_t>((scale_len >> 8) & 0xFF);
                    d_blob[3] = static_cast<uint8_t>(scale_len & 0xFF);
                }
                if (i >= n) return;
                const int64_t layer = i / chunks_per_layer;
                const uint32_t idx = static_cast<uint32_t>(i - layer * chunks_per_layer);
                uint8_t* seg = d_blob + 4 + layer * seg_bytes;
                if (idx == 0) {
                    *reinterpret_cast<uint32_t*>(seg) = static_cast<uint32_t>(chunks_per_layer);
                }
                uint32_t* e = reinterpret_cast<uint32_t*>(seg + 4 + static_cast<int64_t>(idx) * kEntryBytes);
                e[0] = idx;
                e[1] = sycl::bit_cast<uint32_t>(d_scales[i]);
                e[2] = sycl::bit_cast<uint32_t>(d_zps[i]);
            });
    });
}

// Quantizes `plane_xpu` and writes the finished payload (header | be32 len | scale
// blob | q_data) into host memory `buf` (>= lay.total bytes). q_data and the scale
// blob live in separate device buffers and both D2H copies are queued before the single
// host wait. (Packing them into one buffer for a single DMA was measured ~3x slower for
// the q_data copy -- 350-530 us vs ~134 us for 2 MiB -- because q_data then starts at a
// non-allocator-aligned device address.)
//
// wait=false returns once everything is enqueued: `buf` is complete only after the
// queue's work up to this point has finished (the caller records an event on the
// queue and waits on it before reading `buf`). The device temporaries below are
// torch tensors on this queue's stream, so the caching allocator only hands their
// memory to work enqueued after these copies; `buf` must stay valid until then.
void quantize_plane_into_host(
    sycl::queue& queue, const torch::Tensor& plane_xpu, int qbit,
    const sycl_quantization_args& args, const DevicePayloadLayout& lay,
    const std::string& header, char* buf, bool wait = true)
{
    NativeTransferTrace trace("store");
    const size_t blob_bytes = sizeof(uint32_t) + lay.scale_len;
    auto d_blob_t = torch::empty({static_cast<int64_t>(blob_bytes)}, plane_xpu.options().dtype(torch::kUInt8));
    auto d_q_t = torch::empty({static_cast<int64_t>(lay.q_bytes)}, plane_xpu.options().dtype(torch::kUInt8));
    auto scale_opts = plane_xpu.options().dtype(torch::kFloat32);
    auto d_scales_t = torch::empty({lay.num_chunks}, scale_opts);
    auto d_zps_t = torch::zeros({lay.num_chunks}, scale_opts);
    float* d_scales = d_scales_t.data_ptr<float>();
    float* d_zps = d_zps_t.data_ptr<float>();
    trace.mark("alloc");
    (void)qbit;  // plan_device_payload guarantees qbit <= 8 (int8 / packed int4 output)

    dispatch_quantize_by_kvtype<int8_t>(
        queue, plane_xpu, reinterpret_cast<int8_t*>(d_q_t.data_ptr()),
        d_scales, d_zps, lay.element_count, args, {});
    trace.mark("quant_submit");
    format_scale_blob_xpu(
        queue, d_scales, d_zps, d_blob_t.data_ptr<uint8_t>(), lay.pack_layers, lay.chunks_per_layer,
        static_cast<uint32_t>(lay.scale_len));
    trace.mark("scales_submit");
    // The header is host-only: write it while the device works.
    std::memcpy(buf, header.data(), header.size());
    queue.memcpy(buf + header.size(), d_blob_t.data_ptr(), blob_bytes);
    auto copy_done = queue.memcpy(buf + header.size() + blob_bytes, d_q_t.data_ptr(), lay.q_bytes);
    trace.mark("copy_submit");
    if (wait) {
        copy_done.wait();
        trace.mark("copy_wait");
    }
}

// Shared fast path of the serialize entry points. Returns true (and sets `result`)
// when the payload was produced on the device; false means "use the classic path".
// wait=false (only with a caller-owned `out`) leaves the payload being written
// asynchronously; see quantize_plane_into_host.
bool try_serialize_device_assembled(
    sycl::queue& queue, const torch::Tensor& plane_xpu, int qbit,
    const sycl_quantization_args& args, int64_t num_layers, int64_t element_count,
    const pybind11::bytes& header_bytes, const c10::optional<torch::Tensor>& out_opt,
    pybind11::object& result, bool wait = true)
{
    const std::string header(header_bytes);
    const DevicePayloadLayout lay = plan_device_payload(args, num_layers, element_count, qbit, header.size());
    if (!lay.ok) return false;
    const bool has_out = out_opt.has_value() && out_opt->defined();
    if (!wait && !has_out) {
        throw std::invalid_argument("nonblocking serialization needs a caller-owned out tensor");
    }
    char* buf = nullptr;
    if (has_out) {
        const auto& out = *out_opt;
        ensure_cpu_tensor(out, "out");
        if (out.scalar_type() != torch::kUInt8 || !out.is_contiguous()
            || static_cast<size_t>(out.numel()) < lay.total) {
            throw std::invalid_argument("out must be a contiguous uint8 tensor large enough for the payload");
        }
        buf = reinterpret_cast<char*>(out.data_ptr());
        result = pybind11::int_(lay.total);
    } else {
        result = alloc_bytes(lay.total, &buf);
    }
    {
        pybind11::gil_scoped_release nogil;
        quantize_plane_into_host(queue, plane_xpu, qbit, args, lay, header, buf, wait);
    }
    return true;
}

pybind11::bytes kvweave_serialize_chunk_state_xpu(
    torch::Tensor src,
    pybind11::bytes header_bytes,
    int64_t scale_id,
    int qbit,
    int blocks_num,
    int block_size,
    int head_num,
    int head_dim,
    int64_t num_layers,
    bool rh,
    bool asym,
    const std::string& scaling_method,
    c10::optional<torch::Tensor> signs_opt,
    c10::optional<torch::Tensor> perm_opt,
    int num_threads = 0)
{
    (void)scale_id;
    (void)num_threads;
    auto& queue = get_current_queue();
    auto p = quantize_state_payload(
        queue, src, header_bytes, qbit, blocks_num, block_size, head_num, head_dim,
        num_layers, rh, asym, scaling_method, signs_opt, perm_opt);
    char* data = nullptr;
    auto result = alloc_bytes(p.total, &data);
    write_state_payload(queue, p, data);
    return result;
}

// Same wire format as kvweave_serialize_chunk_state_xpu, but written straight
// into a caller-owned contiguous uint8 CPU tensor (e.g. LMCache's SHM slot)
// instead of being returned as bytes, so the caller needs no further copy.
// Returns the number of payload bytes written; throws if dst is too small.
int64_t kvweave_serialize_chunk_state_into_xpu(
    torch::Tensor src,
    torch::Tensor dst,
    pybind11::bytes header_bytes,
    int64_t scale_id,
    int qbit,
    int blocks_num,
    int block_size,
    int head_num,
    int head_dim,
    int64_t num_layers,
    bool rh,
    bool asym,
    const std::string& scaling_method,
    c10::optional<torch::Tensor> signs_opt,
    c10::optional<torch::Tensor> perm_opt,
    int num_threads = 0)
{
    (void)scale_id;
    (void)num_threads;
    ensure_cpu_tensor(dst, "dst");
    if (dst.scalar_type() != torch::kUInt8 || !dst.is_contiguous()) {
        throw std::invalid_argument("dst must be a contiguous uint8 CPU tensor.");
    }
    auto& queue = get_current_queue();
    auto p = quantize_state_payload(
        queue, src, header_bytes, qbit, blocks_num, block_size, head_num, head_dim,
        num_layers, rh, asym, scaling_method, signs_opt, perm_opt);
    if (p.total > static_cast<size_t>(dst.numel())) {
        throw std::invalid_argument(
            "encoded payload (" + std::to_string(p.total) + " bytes) exceeds dst capacity ("
            + std::to_string(dst.numel()) + " bytes)");
    }
    write_state_payload(queue, p, reinterpret_cast<char*>(dst.data_ptr()));
    return static_cast<int64_t>(p.total);
}

// XPU analog of the CPU module's kvweave_serialize_fused_chunk_direct: quantizes
// fused [layers, tokens, head_num*head_dim] attention per (layer, head) with the
// kernel reading the fused layout in place. Payload bytes match
// kvweave_serialize_chunk_state (this module) on the head-split tensor.
pybind11::object kvweave_serialize_fused_chunk_direct_xpu(
    torch::Tensor src,
    pybind11::bytes header_bytes,
    int qbit,
    int64_t head_num,
    int64_t head_dim,
    bool rh,
    bool asym,
    const std::string& scaling_method,
    c10::optional<torch::Tensor> signs_opt,
    c10::optional<torch::Tensor> perm_opt,
    int num_threads,
    c10::optional<torch::Tensor> out_opt,
    int bundle_mode,
    int64_t bundle_block)
{
    (void)num_threads;
    // src may be a CPU tensor (uploaded below) or already XPU-resident, in which
    // case it is quantized in place and only the packed payload is copied to host.
    if (!src.device().is_cpu() && !src.device().is_xpu()) {
        throw std::invalid_argument("src tensor must reside on CPU or XPU.");
    }
    if (src.dim() != 3) {
        throw std::invalid_argument("src must be a 3-D [layers, tokens, head_num*head_dim] tensor");
    }
    const int64_t layers = src.size(0);
    const int64_t tokens = src.size(1);
    const int64_t hidden = src.size(2);
    if (layers <= 0 || tokens <= 0 || head_num <= 0 || head_dim <= 0 || hidden != head_num * head_dim) {
        throw std::invalid_argument("src's trailing dim must equal head_num * head_dim");
    }
    if (qbit < 2 || qbit > 8) {
        throw std::invalid_argument("direct fused quantization supports qbit in [2, 8]");
    }
    const bool per_channel = scaling_method == "per_channel";
    if (!per_channel && scaling_method != "per_token") {
        throw std::invalid_argument("direct fused quantization supports per_channel/per_token only");
    }
    if (qbit == 4 && (head_dim % 2) != 0) {
        throw std::invalid_argument("4-bit direct fused quantization requires an even head_dim");
    }
    const auto dtype = src.scalar_type();
    if (!is_supported_kv_dtype(dtype)) {
        throw std::invalid_argument("src dtype must be float16, bfloat16, float32, float8_e4m3fn or float8_e5m2");
    }
    if (tokens > INT32_MAX) {
        throw std::invalid_argument("tokens exceeds int32 range");
    }
    // The Hadamard always runs along the channel axis (one token row of head_dim).
    const int64_t transform_len = head_dim;
    if (rh && (transform_len & (transform_len - 1)) != 0) {
        throw std::invalid_argument("rh (Hadamard) requires the transform length to be a power of 2");
    }
    c10::optional<torch::Tensor> signs_use, perm_use;
    if (rh && bundle_mode == 0 && signs_opt.has_value() && signs_opt->defined()) {
        if (signs_opt->numel() != transform_len) {
            throw std::invalid_argument("signs length must equal the RH transform length");
        }
        signs_use = signs_opt;
    }
    if (rh && bundle_mode == 0 && perm_opt.has_value() && perm_opt->defined()) {
        // Values are range-checked when apply_precond_args builds the device cache entry.
        if (perm_opt->numel() != transform_len) {
            throw std::invalid_argument("perm length must equal the RH transform length");
        }
        perm_use = perm_opt;
    }

    const int64_t units = layers * head_num;
    // blocks_num * block_size == tokens gives one per_token scale per token.
    auto args = build_sycl_args(
        qbit, 1, static_cast<int>(tokens), static_cast<int>(head_num),
        static_cast<int>(head_dim), rh, asym, scaling_method, units);
    args.fused_src_head_num = head_num;

    auto& queue = get_current_queue();
    auto src_xpu = src.device().is_xpu()
        ? src.contiguous()
        : src.contiguous().to(torch::Device(torch::kXPU)).contiguous();
    torch::Tensor signs_t;
    PrecondHandle perm_t;
    apply_precond_args(args, signs_use, perm_use, src_xpu.device(), signs_t, perm_t);
    torch::Tensor bundle_signs_t, bundle_perm_t;
    apply_bundle_args(args, rh, signs_opt, perm_opt, bundle_mode, bundle_block, layers, head_num, head_dim,
                      src_xpu.device(), bundle_signs_t, bundle_perm_t);

    {
        pybind11::object fast;
        if (try_serialize_device_assembled(queue, src_xpu, qbit, args, units, src_xpu.numel(),
                                           header_bytes, out_opt, fast)) {
            return fast;
        }
    }
    StatePayload p;
    p.plane = quantize_plane_xpu(
        queue, src_xpu, qbit, args, units, src_xpu.numel(), /*keep_on_device=*/true);
    p.header = std::string(header_bytes);
    if (p.plane.scale_data.size() > UINT32_MAX) {
        throw std::runtime_error("kvweave scale blob exceeds uint32 length framing limit");
    }
    p.q_bytes = static_cast<size_t>(p.plane.q_data_cpu.numel());
    p.total = p.header.size() + 4u + p.plane.scale_data.size() + p.q_bytes;

    if (out_opt.has_value() && out_opt->defined()) {
        auto& out = *out_opt;
        ensure_cpu_tensor(out, "out");
        if (out.scalar_type() != torch::kUInt8 || !out.is_contiguous()
            || static_cast<size_t>(out.numel()) < p.total) {
            throw std::invalid_argument("out must be a contiguous uint8 tensor large enough for the payload");
        }
        {
            pybind11::gil_scoped_release nogil;
            write_state_payload(queue, p, reinterpret_cast<char*>(out.data_ptr()));
        }
        return pybind11::int_(p.total);
    }
    char* data = nullptr;
    auto result = alloc_bytes(p.total, &data);
    {
        pybind11::gil_scoped_release nogil;
        write_state_payload(queue, p, data);
    }
    return std::move(result);
}

// Paged-source variant of kvweave_serialize_fused_chunk_direct: quantizes the
// fused attention chunk straight out of the engine's paged KV cache (per-layer
// base pointers + block ids), so no gather/scratch copy is needed. Only the
// packed payload is copied to host. per_token or per_channel; payload bytes are
// identical to quantizing the gathered [layers, tokens, head_num*head_dim]
// chunk with kvweave_serialize_fused_chunk_direct.
pybind11::object kvweave_serialize_fused_paged_direct_xpu(
    torch::Tensor layer_ptrs,
    torch::Tensor block_ids,
    int64_t block_size,
    int64_t block_stride_elems,
    int64_t num_blocks,
    torch::ScalarType dtype,
    pybind11::bytes header_bytes,
    int qbit,
    int64_t head_num,
    int64_t head_dim,
    bool rh,
    bool asym,
    c10::optional<torch::Tensor> signs_opt,
    c10::optional<torch::Tensor> perm_opt,
    c10::optional<torch::Tensor> out_opt,
    const std::string& scaling_method,
    int bundle_mode,
    int64_t bundle_block,
    bool nonblocking)
{
    ensure_xpu_tensor(layer_ptrs, "layer_ptrs");
    ensure_xpu_tensor(block_ids, "block_ids");
    if (layer_ptrs.dim() != 1 || layer_ptrs.scalar_type() != torch::kInt64 || !layer_ptrs.is_contiguous()) {
        throw std::invalid_argument("layer_ptrs must be a contiguous int64 XPU vector");
    }
    if (block_ids.dim() != 1 || block_ids.scalar_type() != torch::kInt64 || !block_ids.is_contiguous()) {
        throw std::invalid_argument("block_ids must be a contiguous int64 XPU vector");
    }
    if (block_size <= 0 || block_stride_elems <= 0 || num_blocks <= 0 || head_num <= 0 || head_dim <= 0) {
        throw std::invalid_argument("block_size/block_stride/num_blocks/head_num/head_dim must be positive");
    }
    if (block_ids.numel() == 0) {
        throw std::invalid_argument("block_ids must not be empty");
    }
    if (qbit < 2 || qbit > 8) {
        throw std::invalid_argument("paged fused quantization supports qbit in [2, 8]");
    }
    if (qbit == 4 && (head_dim % 2) != 0) {
        throw std::invalid_argument("4-bit paged fused quantization requires an even head_dim");
    }
    if (!is_supported_kv_dtype(dtype)) {
        throw std::invalid_argument("dtype must be float16, bfloat16, float32, float8_e4m3fn or float8_e5m2");
    }
    const int64_t layers = layer_ptrs.numel();
    const int64_t tokens = block_ids.numel() * block_size;
    const int64_t hidden = head_num * head_dim;
    if (tokens > INT32_MAX) {
        throw std::invalid_argument("tokens exceeds int32 range");
    }
    if (block_stride_elems < block_size * hidden) {
        throw std::invalid_argument("block_stride_elems is smaller than one block");
    }
    const bool per_channel = scaling_method == "per_channel";
    if (!per_channel && scaling_method != "per_token") {
        throw std::invalid_argument("paged fused quantization supports per_channel/per_token only");
    }
    // The Hadamard runs along the channel axis (one token row of head_dim). Without rh a per_channel chunk is one
    // channel column over the chunk's tokens, which is what has to fit the SLM kernel.
    const int64_t transform_len = (per_channel && !rh) ? tokens : head_dim;
    if (rh && (transform_len & (transform_len - 1)) != 0) {
        throw std::invalid_argument("rh (Hadamard) requires the transform length to be a power of 2");
    }
    auto& queue = get_current_queue();
    if (!paged_fused_quantize_supported(queue, transform_len)) {
        throw std::runtime_error("paged fused quantization unsupported for this head_dim/device");
    }
    c10::optional<torch::Tensor> signs_use, perm_use;
    if (rh && bundle_mode == 0 && signs_opt.has_value() && signs_opt->defined()) {
        if (signs_opt->numel() != transform_len) {
            throw std::invalid_argument("signs length must equal the RH transform length");
        }
        signs_use = signs_opt;
    }
    if (rh && bundle_mode == 0 && perm_opt.has_value() && perm_opt->defined()) {
        // Values are range-checked when apply_precond_args builds the device cache entry.
        if (perm_opt->numel() != transform_len) {
            throw std::invalid_argument("perm length must equal the RH transform length");
        }
        perm_use = perm_opt;
    }

    const int64_t units = layers * head_num;
    auto args = build_sycl_args(
        qbit, 1, static_cast<int>(tokens), static_cast<int>(head_num),
        static_cast<int>(head_dim), rh, asym, scaling_method, units);
    args.fused_src_head_num = head_num;
    args.paged_layer_ptrs = reinterpret_cast<const uintptr_t*>(layer_ptrs.data_ptr<int64_t>());
    args.paged_block_ids = block_ids.data_ptr<int64_t>();
    args.paged_block_size = block_size;
    args.paged_block_stride = block_stride_elems;
    args.paged_num_blocks = num_blocks;

    // Placeholder only: carries dtype/device for dispatch; the kernel reads paged KV.
    auto dummy = torch::empty({0}, layer_ptrs.options().dtype(dtype));
    torch::Tensor signs_t;
    PrecondHandle perm_t;
    apply_precond_args(args, signs_use, perm_use, dummy.device(), signs_t, perm_t);
    torch::Tensor bundle_signs_t, bundle_perm_t;
    apply_bundle_args(args, rh, signs_opt, perm_opt, bundle_mode, bundle_block, layers, head_num, head_dim,
                      dummy.device(), bundle_signs_t, bundle_perm_t);

    {
        pybind11::object fast;
        // nonblocking only takes effect here; the classic path below always waits.
        if (try_serialize_device_assembled(queue, dummy, qbit, args, units, layers * tokens * hidden,
                                           header_bytes, out_opt, fast, !nonblocking)) {
            return fast;
        }
    }
    StatePayload p;
    p.header = std::string(header_bytes);
    {
        // The kernel is queued behind the engine's compute event and this call waits for
        // it, so do not hold the GIL (it would stall the engine's Python thread).
        pybind11::gil_scoped_release nogil;
        p.plane = quantize_plane_xpu(
            queue, dummy, qbit, args, units, layers * tokens * hidden, /*keep_on_device=*/true);
    }
    if (p.plane.scale_data.size() > UINT32_MAX) {
        throw std::runtime_error("kvweave scale blob exceeds uint32 length framing limit");
    }
    p.q_bytes = static_cast<size_t>(p.plane.q_data_cpu.numel());
    p.total = p.header.size() + 4u + p.plane.scale_data.size() + p.q_bytes;

    if (out_opt.has_value() && out_opt->defined()) {
        auto& out = *out_opt;
        ensure_cpu_tensor(out, "out");
        if (out.scalar_type() != torch::kUInt8 || !out.is_contiguous()
            || static_cast<size_t>(out.numel()) < p.total) {
            throw std::invalid_argument("out must be a contiguous uint8 tensor large enough for the payload");
        }
        {
            pybind11::gil_scoped_release nogil;
            write_state_payload(queue, p, reinterpret_cast<char*>(out.data_ptr()));
        }
        return pybind11::int_(p.total);
    }
    char* data = nullptr;
    auto result = alloc_bytes(p.total, &data);
    {
        pybind11::gil_scoped_release nogil;
        write_state_payload(queue, p, data);
    }
    return std::move(result);
}

bool kvweave_fused_paged_supported_xpu(int64_t head_dim) {
    return paged_fused_quantize_supported(get_current_queue(), head_dim);
}

// XPU analog of the CPU module's kvweave_dequantize_fused_chunk_direct: the
// dequantize kernel writes the fused [layers, tokens, head_num*head_dim]
// layout directly (no split plane + device permute), then one D2H into dst.
void kvweave_dequantize_fused_chunk_direct_xpu(
    torch::Tensor q_data,
    pybind11::bytes scale_bytes,
    torch::Tensor dst,
    int64_t layers,
    int64_t tokens,
    int64_t head_num,
    int64_t head_dim,
    int qbit,
    bool rh,
    bool asym,
    const std::string& scaling_method,
    c10::optional<torch::Tensor> signs_opt,
    c10::optional<torch::Tensor> perm_opt,
    int num_threads,
    int bundle_mode,
    int64_t bundle_block)
{
    (void)num_threads;
    ensure_cpu_tensor(q_data, "q_data");
    ensure_cpu_tensor(dst, "dst");
    if (layers <= 0 || tokens <= 0 || head_num <= 0 || head_dim <= 0) {
        throw std::invalid_argument("layers, tokens, head_num and head_dim must be positive");
    }
    if (qbit < 2 || qbit > 8) {
        throw std::invalid_argument("direct fused dequantization supports qbit in [2, 8]");
    }
    const bool per_channel = scaling_method == "per_channel";
    if (!per_channel && scaling_method != "per_token") {
        throw std::invalid_argument("direct fused dequantization supports per_channel/per_token only");
    }
    if (qbit == 4 && (head_dim % 2) != 0) {
        throw std::invalid_argument("4-bit direct fused dequantization requires an even head_dim");
    }
    const auto dtype = dst.scalar_type();
    if (!is_supported_kv_dtype(dtype)) {
        throw std::invalid_argument("dst dtype must be float16, bfloat16, float32, float8_e4m3fn or float8_e5m2");
    }
    const int64_t numel = layers * tokens * head_num * head_dim;
    if (!dst.is_contiguous() || dst.numel() != numel) {
        throw std::invalid_argument("dst must be contiguous with layers*tokens*head_num*head_dim elements");
    }
    if (q_data.scalar_type() != torch::kInt8 && q_data.scalar_type() != torch::kUInt8) {
        throw std::invalid_argument("q_data must be int8 or uint8");
    }
    if (tokens > INT32_MAX) {
        throw std::invalid_argument("tokens exceeds int32 range");
    }
    const int64_t q_numel = packed_numel_for_qbit(numel, qbit);
    // Trailing bytes (e.g. SHM slot padding) are allowed and never read.
    if (q_data.numel() < q_numel) {
        throw std::invalid_argument("q_data is smaller than expected for the fused payload");
    }
    // The Hadamard always runs along the channel axis (one token row of head_dim).
    const int64_t transform_len = head_dim;
    if (rh && (transform_len & (transform_len - 1)) != 0) {
        throw std::invalid_argument("rh (Hadamard) requires the transform length to be a power of 2");
    }
    c10::optional<torch::Tensor> signs_use, perm_use;
    if (rh && bundle_mode == 0 && signs_opt.has_value() && signs_opt->defined()) {
        if (signs_opt->numel() != transform_len) {
            throw std::invalid_argument("signs length must equal the RH transform length");
        }
        signs_use = signs_opt;
    }
    if (rh && bundle_mode == 0 && perm_opt.has_value() && perm_opt->defined()) {
        // Values are range-checked when apply_precond_args builds the device cache entry.
        if (perm_opt->numel() != transform_len) {
            throw std::invalid_argument("perm length must equal the RH transform length");
        }
        perm_use = perm_opt;
    }

    const int64_t units = layers * head_num;
    auto args = build_sycl_args(
        qbit, 1, static_cast<int>(tokens), static_cast<int>(head_num),
        static_cast<int>(head_dim), rh, asym, scaling_method, units);
    args.fused_dst_head_num = head_num;

    auto& queue = get_current_queue();
    auto q_xpu = q_data.contiguous().view(torch::kInt8).narrow(0, 0, q_numel)
                     .to(torch::Device(torch::kXPU)).contiguous();
    torch::Tensor signs_t;
    PrecondHandle perm_t;
    apply_precond_args(args, signs_use, perm_use, q_xpu.device(), signs_t, perm_t);
    torch::Tensor bundle_signs_t, bundle_perm_t;
    apply_bundle_args(args, rh, signs_opt, perm_opt, bundle_mode, bundle_block, layers, head_num, head_dim,
                      q_xpu.device(), bundle_signs_t, bundle_perm_t);

    auto dst_xpu = dequantize_plane_xpu(
        queue, q_xpu, std::string(scale_bytes), qbit, args, units, numel, dtype);
    queue.memcpy(dst.data_ptr(), dst_xpu.data_ptr(),
                 static_cast<size_t>(numel) * static_cast<size_t>(dst_xpu.element_size())).wait();
}

// Paged-source quantization of one Mamba sub-state (a conv Q/K/V segment or ssm).
// The state is read in place from paged KV pages -- no gather, no split, no upload of
// raw data -- and only the packed payload is copied to host. The kernel quantizes the
// virtual dense tensor [num_layers, blocks, rows_per_page, row_len] (row_len ==
// head_dim); payload bytes equal kvweave_serialize_chunk_state on that dense tensor.
pybind11::object kvweave_serialize_mamba_state_paged_xpu(
    torch::Tensor layer_ptrs,
    torch::Tensor block_ids,
    int64_t num_blocks,
    int64_t page_stride_bytes,
    int64_t base_off_bytes,
    int64_t row_len,
    int64_t row_stride_bytes,
    int64_t rows_per_page,
    torch::ScalarType dtype,
    pybind11::bytes header_bytes,
    int qbit,
    int blocks_num,
    int head_num,
    int head_dim,
    bool asym,
    const std::string& scaling_method,
    c10::optional<torch::Tensor> out_opt,
    bool nonblocking)
{
    ensure_xpu_tensor(layer_ptrs, "layer_ptrs");
    ensure_xpu_tensor(block_ids, "block_ids");
    if (layer_ptrs.dim() != 1 || layer_ptrs.scalar_type() != torch::kInt64 || !layer_ptrs.is_contiguous()) {
        throw std::invalid_argument("layer_ptrs must be a contiguous int64 XPU vector");
    }
    if (block_ids.dim() != 1 || block_ids.scalar_type() != torch::kInt64 || !block_ids.is_contiguous()) {
        throw std::invalid_argument("block_ids must be a contiguous int64 XPU vector");
    }
    if (dtype != torch::kHalf && dtype != torch::kBFloat16 && dtype != torch::kFloat32) {
        throw std::invalid_argument("dtype must be float16, bfloat16 or float32");
    }
    if (block_ids.numel() == 0 || num_blocks <= 0 || page_stride_bytes <= 0
        || row_len <= 0 || row_stride_bytes <= 0 || rows_per_page <= 0 || base_off_bytes < 0) {
        throw std::invalid_argument("invalid paged Mamba state geometry");
    }
    const int64_t esize = static_cast<int64_t>(c10::elementSize(dtype));
    if (base_off_bytes % esize || page_stride_bytes % esize || row_stride_bytes % esize
        || reinterpret_cast<uintptr_t>(layer_ptrs.data_ptr<int64_t>()) % 8) {
        throw std::invalid_argument("paged Mamba state offsets/strides must be element-aligned");
    }
    if (scaling_method != "per_token" && scaling_method != "per_channel" && scaling_method != "per_tensor") {
        throw std::invalid_argument("unsupported scaling_method");
    }
    if (qbit < 2 || qbit > 8) {
        throw std::invalid_argument("paged Mamba state quantization supports qbit in [2, 8]");
    }
    if (row_len != head_dim) {
        throw std::invalid_argument("row_len must equal head_dim");
    }
    const int64_t layers = layer_ptrs.numel();
    const int64_t blocks = block_ids.numel();
    const int64_t rows_per_layer = blocks * rows_per_page;
    if (static_cast<int64_t>(blocks_num) * head_num != rows_per_layer) {
        throw std::invalid_argument("blocks_num * head_num must equal blocks * rows_per_page");
    }
    const int64_t element_count = layers * rows_per_layer * row_len;
    auto& queue = get_current_queue();

    auto args = build_sycl_args(
        qbit, blocks_num, 1, head_num, head_dim, false, asym, scaling_method, layers);
    args.paged_state = true;
    args.paged_layer_ptrs = reinterpret_cast<const uintptr_t*>(layer_ptrs.data_ptr<int64_t>());
    args.paged_block_ids = block_ids.data_ptr<int64_t>();
    args.paged_num_blocks = num_blocks;
    args.paged_state_rows_per_page = rows_per_page;
    args.paged_state_row_len = row_len;
    args.paged_state_row_stride_bytes = row_stride_bytes;
    args.paged_state_base_off_bytes = base_off_bytes;
    args.paged_state_page_stride_bytes = page_stride_bytes;

    auto dummy = torch::empty({0}, layer_ptrs.options().dtype(dtype));

    {
        pybind11::object fast;
        // nonblocking only takes effect here; the classic path below always waits.
        if (try_serialize_device_assembled(queue, dummy, qbit, args, layers, element_count,
                                           header_bytes, out_opt, fast, !nonblocking)) {
            return fast;
        }
    }
    StatePayload p;
    p.header = std::string(header_bytes);
    {
        // See kvweave_serialize_fused_paged_direct_xpu: do not hold the GIL while waiting.
        pybind11::gil_scoped_release nogil;
        p.plane = quantize_plane_xpu(queue, dummy, qbit, args, layers, element_count, true);
    }
    if (p.plane.scale_data.size() > UINT32_MAX) {
        throw std::runtime_error("kvweave scale blob exceeds uint32 length framing limit");
    }
    p.q_bytes = static_cast<size_t>(p.plane.q_data_cpu.numel()) * ((qbit <= 8) ? 1 : 2);
    p.total = p.header.size() + 4u + p.plane.scale_data.size() + p.q_bytes;

    if (out_opt.has_value() && out_opt->defined()) {
        auto& out = *out_opt;
        ensure_cpu_tensor(out, "out");
        if (out.scalar_type() != torch::kUInt8 || !out.is_contiguous()
            || static_cast<size_t>(out.numel()) < p.total) {
            throw std::invalid_argument("out must be a contiguous uint8 tensor large enough for the payload");
        }
        {
            pybind11::gil_scoped_release nogil;
            write_state_payload(queue, p, reinterpret_cast<char*>(out.data_ptr()));
        }
        return pybind11::int_(p.total);
    }
    char* data = nullptr;
    auto result = alloc_bytes(p.total, &data);
    {
        pybind11::gil_scoped_release nogil;
        write_state_payload(queue, p, data);
    }
    return std::move(result);
}

// Mirror of kvweave_serialize_mamba_state_paged_xpu: dequantize one Mamba sub-state
// payload straight into paged KV pages (conv segment or ssm). Only the sub-state's own
// bytes inside each page are written; the first ``skip_blocks`` blocks of the chunk are
// left untouched. Blocks until the kernel has written paged KV.
void kvweave_dequantize_mamba_state_paged_xpu(
    torch::Tensor q_data,
    pybind11::bytes scale_bytes,
    torch::Tensor layer_ptrs,
    torch::Tensor block_ids,
    int64_t num_blocks,
    int64_t page_stride_bytes,
    int64_t base_off_bytes,
    int64_t row_len,
    int64_t row_stride_bytes,
    int64_t rows_per_page,
    int64_t skip_blocks,
    torch::ScalarType dtype,
    int qbit,
    int blocks_num,
    int head_num,
    int head_dim,
    bool asym,
    const std::string& scaling_method,
    bool nonblocking)
{
    ensure_cpu_tensor(q_data, "q_data");
    ensure_xpu_tensor(layer_ptrs, "layer_ptrs");
    ensure_xpu_tensor(block_ids, "block_ids");
    if (layer_ptrs.dim() != 1 || layer_ptrs.scalar_type() != torch::kInt64 || !layer_ptrs.is_contiguous()) {
        throw std::invalid_argument("layer_ptrs must be a contiguous int64 XPU vector");
    }
    if (block_ids.dim() != 1 || block_ids.scalar_type() != torch::kInt64 || !block_ids.is_contiguous()) {
        throw std::invalid_argument("block_ids must be a contiguous int64 XPU vector");
    }
    if (dtype != torch::kHalf && dtype != torch::kBFloat16 && dtype != torch::kFloat32) {
        throw std::invalid_argument("dtype must be float16, bfloat16 or float32");
    }
    if (q_data.scalar_type() != torch::kInt8 && q_data.scalar_type() != torch::kUInt8) {
        throw std::invalid_argument("q_data must be int8 or uint8");
    }
    if (block_ids.numel() == 0 || num_blocks <= 0 || page_stride_bytes <= 0
        || row_len <= 0 || row_stride_bytes <= 0 || rows_per_page <= 0 || base_off_bytes < 0
        || skip_blocks < 0 || skip_blocks > block_ids.numel()) {
        throw std::invalid_argument("invalid paged Mamba state geometry");
    }
    const int64_t esize = static_cast<int64_t>(c10::elementSize(dtype));
    if (base_off_bytes % esize || page_stride_bytes % esize || row_stride_bytes % esize
        || reinterpret_cast<uintptr_t>(layer_ptrs.data_ptr<int64_t>()) % 8) {
        throw std::invalid_argument("paged Mamba state offsets/strides must be element-aligned");
    }
    if (scaling_method != "per_token" && scaling_method != "per_channel" && scaling_method != "per_tensor") {
        throw std::invalid_argument("unsupported scaling_method");
    }
    if (qbit < 2 || qbit > 8) {
        throw std::invalid_argument("paged Mamba state dequantization supports qbit in [2, 8]");
    }
    if (row_len != head_dim) {
        throw std::invalid_argument("row_len must equal head_dim");
    }
    const int64_t layers = layer_ptrs.numel();
    const int64_t blocks = block_ids.numel();
    const int64_t rows_per_layer = blocks * rows_per_page;
    if (static_cast<int64_t>(blocks_num) * head_num != rows_per_layer) {
        throw std::invalid_argument("blocks_num * head_num must equal blocks * rows_per_page");
    }
    const int64_t element_count = layers * rows_per_layer * row_len;
    const int64_t q_numel = packed_numel_for_qbit(element_count, qbit);
    if (q_data.numel() < q_numel) {
        throw std::invalid_argument("q_data is smaller than expected for the state payload");
    }
    auto& queue = get_current_queue();

    auto args = build_sycl_args(
        qbit, blocks_num, 1, head_num, head_dim, false, asym, scaling_method, layers);
    args.paged_state = true;
    args.paged_layer_ptrs = reinterpret_cast<const uintptr_t*>(layer_ptrs.data_ptr<int64_t>());
    args.paged_block_ids = block_ids.data_ptr<int64_t>();
    args.paged_num_blocks = num_blocks;
    args.paged_skip_blocks = skip_blocks;
    args.paged_state_rows_per_page = rows_per_page;
    args.paged_state_row_len = row_len;
    args.paged_state_row_stride_bytes = row_stride_bytes;
    args.paged_state_base_off_bytes = base_off_bytes;
    args.paged_state_page_stride_bytes = page_stride_bytes;

    char* scales_ptr = nullptr;
    Py_ssize_t scales_len = 0;
    if (PyBytes_AsStringAndSize(scale_bytes.ptr(), &scales_ptr, &scales_len) != 0) {
        throw pybind11::error_already_set();
    }
    // Waits for the kernel (queued behind the engine's compute); do not hold the GIL.
    // (`scale_bytes` is owned by the caller and stays alive, so its buffer is valid below.)
    // nonblocking: only enqueue; `q_data` must stay valid until the stream gets here.
    pybind11::gil_scoped_release nogil;
    auto q_xpu = upload_q_to_xpu(queue, q_data, q_numel, layer_ptrs.device(), !nonblocking);

    dequantize_plane_xpu(
        queue, q_xpu, scales_ptr, static_cast<size_t>(scales_len), qbit, args, layers, element_count, dtype,
        /*paged_dst=*/true, /*wait=*/!nonblocking);
}

bool kvweave_paged_state_supported_xpu(int64_t chunk_size) {
    return paged_fused_quantize_supported(get_current_queue(), chunk_size);
}

// Paged-destination variant of kvweave_dequantize_fused_chunk_direct: dequantizes
// a fused-K/V attention payload (per_token) straight into the engine's paged KV
// cache (per-layer base pointers + block ids), so no dense raw chunk is produced
// or copied back. The first ``skip_blocks`` blocks of the chunk are left
// untouched. Values written equal the dense decode scattered to the same blocks.
void kvweave_dequantize_fused_paged_direct_xpu(
    torch::Tensor q_data,
    pybind11::bytes scale_bytes,
    torch::Tensor layer_ptrs,
    torch::Tensor block_ids,
    int64_t block_size,
    int64_t block_stride_elems,
    int64_t num_blocks,
    int64_t skip_blocks,
    torch::ScalarType dtype,
    int qbit,
    int64_t head_num,
    int64_t head_dim,
    bool rh,
    bool asym,
    c10::optional<torch::Tensor> signs_opt,
    c10::optional<torch::Tensor> perm_opt,
    const std::string& scaling_method,
    int bundle_mode,
    int64_t bundle_block,
    bool nonblocking)
{
    ensure_cpu_tensor(q_data, "q_data");
    ensure_xpu_tensor(layer_ptrs, "layer_ptrs");
    ensure_xpu_tensor(block_ids, "block_ids");
    if (layer_ptrs.dim() != 1 || layer_ptrs.scalar_type() != torch::kInt64 || !layer_ptrs.is_contiguous()) {
        throw std::invalid_argument("layer_ptrs must be a contiguous int64 XPU vector");
    }
    if (block_ids.dim() != 1 || block_ids.scalar_type() != torch::kInt64 || !block_ids.is_contiguous()) {
        throw std::invalid_argument("block_ids must be a contiguous int64 XPU vector");
    }
    if (block_size <= 0 || block_stride_elems <= 0 || num_blocks <= 0 || head_num <= 0 || head_dim <= 0) {
        throw std::invalid_argument("block_size/block_stride/num_blocks/head_num/head_dim must be positive");
    }
    if (block_ids.numel() == 0) {
        throw std::invalid_argument("block_ids must not be empty");
    }
    if (skip_blocks < 0 || skip_blocks > block_ids.numel()) {
        throw std::invalid_argument("skip_blocks must be within [0, number of block ids]");
    }
    if (qbit < 2 || qbit > 8) {
        throw std::invalid_argument("paged fused dequantization supports qbit in [2, 8]");
    }
    if (qbit == 4 && (head_dim % 2) != 0) {
        throw std::invalid_argument("4-bit paged fused dequantization requires an even head_dim");
    }
    if (!is_supported_kv_dtype(dtype)) {
        throw std::invalid_argument("dtype must be float16, bfloat16, float32, float8_e4m3fn or float8_e5m2");
    }
    if (q_data.scalar_type() != torch::kInt8 && q_data.scalar_type() != torch::kUInt8) {
        throw std::invalid_argument("q_data must be int8 or uint8");
    }
    const int64_t layers = layer_ptrs.numel();
    const int64_t tokens = block_ids.numel() * block_size;
    const int64_t hidden = head_num * head_dim;
    if (tokens > INT32_MAX) {
        throw std::invalid_argument("tokens exceeds int32 range");
    }
    if (block_stride_elems < block_size * hidden) {
        throw std::invalid_argument("block_stride_elems is smaller than one block");
    }
    const bool per_channel = scaling_method == "per_channel";
    if (!per_channel && scaling_method != "per_token") {
        throw std::invalid_argument("paged fused quantization supports per_channel/per_token only");
    }
    // The Hadamard runs along the channel axis (one token row of head_dim). Without rh a per_channel chunk is one
    // channel column over the chunk's tokens, which is what has to fit the SLM kernel.
    const int64_t transform_len = (per_channel && !rh) ? tokens : head_dim;
    if (rh && (transform_len & (transform_len - 1)) != 0) {
        throw std::invalid_argument("rh (Hadamard) requires the transform length to be a power of 2");
    }
    auto& queue = get_current_queue();
    if (!paged_fused_quantize_supported(queue, transform_len)) {
        throw std::runtime_error("paged fused dequantization unsupported for this head_dim/device");
    }
    const int64_t numel = layers * tokens * hidden;
    const int64_t q_numel = packed_numel_for_qbit(numel, qbit);
    // Trailing bytes (e.g. SHM slot padding) are allowed and never read.
    if (q_data.numel() < q_numel) {
        throw std::invalid_argument("q_data is smaller than expected for the fused payload");
    }
    c10::optional<torch::Tensor> signs_use, perm_use;
    if (rh && bundle_mode == 0 && signs_opt.has_value() && signs_opt->defined()) {
        if (signs_opt->numel() != transform_len) {
            throw std::invalid_argument("signs length must equal the RH transform length");
        }
        signs_use = signs_opt;
    }
    if (rh && bundle_mode == 0 && perm_opt.has_value() && perm_opt->defined()) {
        // Values are range-checked when apply_precond_args builds the device cache entry.
        if (perm_opt->numel() != transform_len) {
            throw std::invalid_argument("perm length must equal the RH transform length");
        }
        perm_use = perm_opt;
    }

    const int64_t units = layers * head_num;
    auto args = build_sycl_args(
        qbit, 1, static_cast<int>(tokens), static_cast<int>(head_num),
        static_cast<int>(head_dim), rh, asym, scaling_method, units);
    args.fused_dst_head_num = head_num;
    args.paged_layer_ptrs = reinterpret_cast<const uintptr_t*>(layer_ptrs.data_ptr<int64_t>());
    args.paged_block_ids = block_ids.data_ptr<int64_t>();
    args.paged_block_size = block_size;
    args.paged_block_stride = block_stride_elems;
    args.paged_num_blocks = num_blocks;
    args.paged_skip_blocks = skip_blocks;

    char* scales_ptr = nullptr;
    Py_ssize_t scales_len = 0;
    if (PyBytes_AsStringAndSize(scale_bytes.ptr(), &scales_ptr, &scales_len) != 0) {
        throw pybind11::error_already_set();
    }
    // Blocks until the kernel has finished writing paged KV; do not hold the GIL.
    // (`scale_bytes` is owned by the caller and stays alive, so its buffer is valid below.)
    // nonblocking: only enqueue; `q_data` must stay valid until the stream gets here.
    pybind11::gil_scoped_release nogil;
    auto q_xpu = upload_q_to_xpu(queue, q_data, q_numel, layer_ptrs.device(), !nonblocking);
    torch::Tensor signs_t;
    PrecondHandle perm_t;
    apply_precond_args(args, signs_use, perm_use, q_xpu.device(), signs_t, perm_t);
    torch::Tensor bundle_signs_t, bundle_perm_t;
    apply_bundle_args(args, rh, signs_opt, perm_opt, bundle_mode, bundle_block, layers, head_num, head_dim,
                      q_xpu.device(), bundle_signs_t, bundle_perm_t);

    dequantize_plane_xpu(
        queue, q_xpu, scales_ptr, static_cast<size_t>(scales_len), qbit, args, units, numel, dtype,
        /*paged_dst=*/true, /*wait=*/!nonblocking);
}

// Shared front half of the state-payload decoders: upload q, dequantize on the
// device. Returns the dequantized tensor still on the XPU, flat, in the
// native [num_layers, chunk_tokens, h_merged] element order.
torch::Tensor dequantize_state_on_device(
    torch::Tensor q_data,
    const pybind11::bytes& scale_bytes,
    int64_t num_layers,
    int64_t chunk_tokens,
    int64_t h_merged,
    int qbit,
    int blocks_num,
    int block_size,
    int head_num,
    int head_dim,
    bool rh,
    bool asym,
    const std::string& scaling_method,
    torch::ScalarType output_dtype,
    const c10::optional<torch::Tensor>& signs_opt,
    const c10::optional<torch::Tensor>& perm_opt)
{
    NativeTransferTrace trace("decode");
    ensure_cpu_tensor(q_data, "q_data");
    auto q_contig = q_data.contiguous();

    auto q_dtype = (qbit <= 8) ? torch::kInt8 : torch::kInt16;
    if (q_contig.scalar_type() != q_dtype) {
        throw std::invalid_argument("q_data dtype does not match qbit.");
    }

    const int64_t numel = num_layers * chunk_tokens * h_merged;
    const int64_t q_numel = packed_numel_for_qbit(numel, qbit);
    // Minimum-length check only; trailing bytes (e.g. SHM slot padding) are never read.
    if (q_contig.numel() < q_numel) {
        throw std::invalid_argument("q_data is smaller than expected for the state payload.");
    }

    auto& queue = get_current_queue();
    // SHM-backed q_data may include conservative slot padding. The kernel
    // reads only q_numel, so avoid DMAing the unused tail to the device.
    auto q_xpu = q_contig.view({-1}).narrow(0, 0, q_numel)
                     .to(torch::Device(torch::kXPU)).contiguous();
    trace.mark("state_upload");

    auto args = build_sycl_args(
        qbit, blocks_num, block_size, head_num, head_dim, rh, asym, scaling_method, num_layers);

    torch::Tensor signs_t;
    PrecondHandle perm_t;
    check_rh_tables(args, numel, signs_opt, perm_opt);
    apply_precond_args(args, signs_opt, perm_opt, q_xpu.device(), signs_t, perm_t);
    trace.mark("state_precond");

    std::string scale_blob(scale_bytes);
    return dequantize_plane_xpu(
        queue, q_xpu, scale_blob, qbit, args, num_layers, numel, output_dtype);
}

torch::Tensor kvweave_dequantize_chunk_state_xpu(
    torch::Tensor q_data,
    pybind11::bytes scale_bytes,
    int64_t num_layers,
    int64_t chunk_tokens,
    int64_t h_merged,
    int qbit,
    int blocks_num,
    int block_size,
    int head_num,
    int head_dim,
    bool rh,
    bool asym,
    const std::string& scaling_method,
    torch::ScalarType output_dtype,
    c10::optional<torch::Tensor> signs_opt,
    c10::optional<torch::Tensor> perm_opt,
    int num_threads = 0)
{
    (void)num_threads;
    auto dst_xpu = dequantize_state_on_device(
        q_data, scale_bytes, num_layers, chunk_tokens, h_merged, qbit, blocks_num,
        block_size, head_num, head_dim, rh, asym, scaling_method, output_dtype,
        signs_opt, perm_opt);
    return dst_xpu.view({num_layers, chunk_tokens, h_merged}).to(torch::kCPU).contiguous();
}

// Like kvweave_dequantize_chunk_state, but DMAs the result straight into the
// caller-owned contiguous CPU tensor `dst` (e.g. LMCache's decode scratch)
// instead of returning a fresh tensor the caller must copy/merge from.
//
// merge_head_num > 1 declares that the payload holds per-head planes
// [num_layers = layers*merge_head_num, chunk_tokens, h_merged = head_dim] and
// folds them back to [layers, chunk_tokens, merge_head_num*head_dim] on the
// device before the D2H, so dst is written in its final layout (replaces the
// CPU-side kvweave_merge_fused_heads step). dst must hold exactly
// num_layers*chunk_tokens*h_merged elements of output_dtype.
void kvweave_dequantize_chunk_state_into_xpu(
    torch::Tensor q_data,
    pybind11::bytes scale_bytes,
    torch::Tensor dst,
    int64_t num_layers,
    int64_t chunk_tokens,
    int64_t h_merged,
    int qbit,
    int blocks_num,
    int block_size,
    int head_num,
    int head_dim,
    bool rh,
    bool asym,
    const std::string& scaling_method,
    torch::ScalarType output_dtype,
    c10::optional<torch::Tensor> signs_opt,
    c10::optional<torch::Tensor> perm_opt,
    int merge_head_num = 0,
    int num_threads = 0)
{
    (void)num_threads;
    ensure_cpu_tensor(dst, "dst");
    if (!dst.is_contiguous() || dst.scalar_type() != output_dtype) {
        throw std::invalid_argument("dst must be a contiguous CPU tensor of output_dtype.");
    }
    const int64_t numel = num_layers * chunk_tokens * h_merged;
    if (dst.numel() != numel) {
        throw std::invalid_argument("dst has the wrong number of elements for this payload.");
    }
    if (merge_head_num > 1 && num_layers % merge_head_num != 0) {
        throw std::invalid_argument("num_layers is not a multiple of merge_head_num.");
    }

    auto dev = dequantize_state_on_device(
        q_data, scale_bytes, num_layers, chunk_tokens, h_merged, qbit, blocks_num,
        block_size, head_num, head_dim, rh, asym, scaling_method, output_dtype,
        signs_opt, perm_opt);
    if (merge_head_num > 1) {
        dev = dev.view({num_layers / merge_head_num, merge_head_num, chunk_tokens, h_merged})
                 .permute({0, 2, 1, 3})
                 .contiguous();
    }
    // DMA straight into dst.
    get_current_queue().memcpy(
        dst.data_ptr(), dev.data_ptr(),
        static_cast<size_t>(numel) * static_cast<size_t>(dev.element_size())).wait();
}

// ---------------------------------------------------------------------------
// Public API: kvweave_serialize_chunk / kvweave_dequantize_chunk /
// kvweave_dequantize_chunk_into_4d
// ---------------------------------------------------------------------------
// Fused K/V (two-plane) entry points mirroring the CPU wrapper's *_chunk_py
// functions. K and V run back-to-back on the same in-order queue, with no host wait
// in between.
pybind11::bytes kvweave_serialize_chunk_xpu(
    torch::Tensor src,
    pybind11::bytes header_bytes,
    int64_t scale_id_k,
    int64_t scale_id_v,
    int qbit,
    int blocks_num,
    int block_size,
    int head_num,
    int head_dim,
    int64_t num_layers,
    bool rh,
    bool asym,
    const std::string& scaling_method,
    c10::optional<torch::Tensor> signs_opt,
    c10::optional<torch::Tensor> perm_opt,
    int num_threads = 0)
{
    (void)scale_id_k;
    (void)scale_id_v;
    (void)num_threads;
    ensure_cpu_tensor(src, "src");
    auto src_contig = src.contiguous();
    int64_t half_numel = src_contig.numel() / 2;

    auto& queue = get_current_queue();
    auto flat_xpu = src_contig.to(torch::Device(torch::kXPU)).contiguous().view({-1});
    auto plane_k_xpu = flat_xpu.narrow(0, 0, half_numel).contiguous();
    auto plane_v_xpu = flat_xpu.narrow(0, half_numel, half_numel).contiguous();

    auto args = build_sycl_args(
        qbit, blocks_num, block_size, head_num, head_dim, rh, asym, scaling_method, num_layers);

    torch::Tensor signs_t;
    PrecondHandle perm_t;
    check_rh_tables(args, half_numel, signs_opt, perm_opt);
    apply_precond_args(args, signs_opt, perm_opt, flat_xpu.device(), signs_t, perm_t);

    auto plane_k = quantize_plane_xpu(queue, plane_k_xpu, qbit, args, num_layers, half_numel, true);
    auto plane_v = quantize_plane_xpu(queue, plane_v_xpu, qbit, args, num_layers, half_numel, true);

    // Pack: header | k_scale_len(4BE) | k_scales | v_scale_len(4BE) | v_scales | q_k | q_v
    std::string hdr_str(header_bytes);
    if (plane_k.scale_data.size() > UINT32_MAX || plane_v.scale_data.size() > UINT32_MAX) {
        throw std::runtime_error("kvweave scale blob exceeds uint32 length framing limit");
    }
    uint32_t k_len = static_cast<uint32_t>(plane_k.scale_data.size());
    uint32_t v_len = static_cast<uint32_t>(plane_v.scale_data.size());
    size_t item_bytes = (qbit <= 8) ? 1 : 2;
    size_t k_q_bytes = static_cast<size_t>(plane_k.q_data_cpu.numel()) * item_bytes;
    size_t v_q_bytes = static_cast<size_t>(plane_v.q_data_cpu.numel()) * item_bytes;
    size_t q_bytes = k_q_bytes + v_q_bytes;

    size_t total = hdr_str.size()
                 + 4u + k_len
                 + 4u + v_len
                 + q_bytes;
    char* data = nullptr;
    auto result = alloc_bytes(total, &data);
    size_t off = 0;
    std::memcpy(data, hdr_str.data(), hdr_str.size());
    off += hdr_str.size();
    write_be32(data + off, k_len);
    off += 4;
    std::memcpy(data + off, plane_k.scale_data.data(), k_len);
    off += k_len;
    write_be32(data + off, v_len);
    off += 4;
    std::memcpy(data + off, plane_v.scale_data.data(), v_len);
    off += v_len;
    // DMA both q planes straight into the result bytes (see write_state_payload).
    sycl::event q_k_evt = queue.memcpy(data + off, plane_k.q_data_cpu.data_ptr(), k_q_bytes);
    sycl::event q_v_evt = queue.memcpy(data + off + k_q_bytes, plane_v.q_data_cpu.data_ptr(), v_q_bytes);
    sycl::event::wait({q_k_evt, q_v_evt});
    return result;
}

torch::Tensor kvweave_dequantize_chunk_xpu(
    torch::Tensor q_data,
    pybind11::bytes k_scale_bytes,
    pybind11::bytes v_scale_bytes,
    int64_t num_layers,
    int64_t chunk_tokens,
    int64_t h_merged,
    int qbit,
    int blocks_num,
    int block_size,
    int head_num,
    int head_dim,
    bool rh,
    bool asym,
    const std::string& scaling_method,
    torch::ScalarType output_dtype,
    c10::optional<torch::Tensor> signs_opt,
    c10::optional<torch::Tensor> perm_opt,
    int num_threads = 0)
{
    (void)num_threads;
    ensure_cpu_tensor(q_data, "q_data");
    auto q_contig = q_data.contiguous();

    auto q_dtype = (qbit <= 8) ? torch::kInt8 : torch::kInt16;
    if (q_contig.scalar_type() != q_dtype) {
        throw std::invalid_argument("q_data dtype does not match qbit.");
    }

    int64_t half_numel = num_layers * chunk_tokens * h_merged;
    int64_t half_q_numel = packed_numel_for_qbit(half_numel, qbit);
    int64_t expected_numel = 2 * half_q_numel;
    if (q_contig.numel() < expected_numel) {
        throw std::invalid_argument("q_data is smaller than expected for K/V payload.");
    }

    auto& queue = get_current_queue();
    auto q_xpu_flat = q_contig.view({-1}).narrow(0, 0, expected_numel)
                         .to(torch::Device(torch::kXPU)).contiguous().view({-1});
    auto q_k_xpu = q_xpu_flat.narrow(0, 0, half_q_numel).contiguous();
    auto q_v_xpu = q_xpu_flat.narrow(0, half_q_numel, half_q_numel).contiguous();

    auto args = build_sycl_args(
        qbit, blocks_num, block_size, head_num, head_dim, rh, asym, scaling_method, num_layers);

    torch::Tensor signs_t;
    PrecondHandle perm_t;
    check_rh_tables(args, half_numel, signs_opt, perm_opt);
    apply_precond_args(args, signs_opt, perm_opt, q_xpu_flat.device(), signs_t, perm_t);

    std::string k_scale_blob(k_scale_bytes);
    std::string v_scale_blob(v_scale_bytes);
    auto dst_k = dequantize_plane_xpu(
        queue, q_k_xpu, k_scale_blob, qbit, args, num_layers, half_numel, output_dtype);
    auto dst_v = dequantize_plane_xpu(
        queue, q_v_xpu, v_scale_blob, qbit, args, num_layers, half_numel, output_dtype);

    auto result = torch::empty({2, num_layers, chunk_tokens, h_merged}, dst_k.options());
    result.select(0, 0).copy_(dst_k.view({num_layers, chunk_tokens, h_merged}));
    result.select(0, 1).copy_(dst_v.view({num_layers, chunk_tokens, h_merged}));
    return result.to(torch::kCPU).contiguous();
}

void kvweave_dequantize_chunk_into_4d_xpu(
    torch::Tensor q_data,
    pybind11::bytes k_scale_bytes,
    pybind11::bytes v_scale_bytes,
    torch::Tensor dst,
    int64_t num_layers,
    int64_t chunk_tokens,
    int64_t h_merged,
    int qbit,
    int blocks_num,
    int block_size,
    int head_num,
    int head_dim,
    bool rh,
    bool asym,
    const std::string& scaling_method,
    torch::ScalarType output_dtype,
    c10::optional<torch::Tensor> signs_opt,
    c10::optional<torch::Tensor> perm_opt,
    int num_threads = 0,
    int layer_num_threads = 1)
{
    // layer_num_threads is CPU-only; accepted for signature parity.
    (void)num_threads;
    (void)layer_num_threads;
    ensure_cpu_tensor(dst, "dst");
    if (!dst.is_contiguous()) {
        throw std::invalid_argument("dst tensor must be contiguous.");
    }
    if (
        dst.dim() != 4 || dst.size(0) != 2 || dst.size(1) != num_layers ||
        dst.size(2) != chunk_tokens || dst.size(3) != h_merged
    ) {
        throw std::invalid_argument(
            "dst must be contiguous [2, num_layers, chunk_tokens, h_merged].");
    }
    if (dst.scalar_type() != output_dtype) {
        throw std::invalid_argument("dst dtype must match output_dtype.");
    }

    auto q_contig = q_data.contiguous();
    auto q_dtype = (qbit <= 8) ? torch::kInt8 : torch::kInt16;
    if (q_contig.scalar_type() != q_dtype) {
        throw std::invalid_argument("q_data dtype does not match qbit.");
    }

    int64_t half_numel = num_layers * chunk_tokens * h_merged;
    int64_t half_q_numel = packed_numel_for_qbit(half_numel, qbit);
    int64_t expected_numel = 2 * half_q_numel;
    if (q_contig.numel() < expected_numel) {
        throw std::invalid_argument("q_data is smaller than expected for K/V payload.");
    }

    auto& queue = get_current_queue();
    auto q_xpu_flat = q_contig.view({-1}).narrow(0, 0, expected_numel)
                         .to(torch::Device(torch::kXPU)).contiguous().view({-1});
    auto q_k_xpu = q_xpu_flat.narrow(0, 0, half_q_numel).contiguous();
    auto q_v_xpu = q_xpu_flat.narrow(0, half_q_numel, half_q_numel).contiguous();

    auto args = build_sycl_args(
        qbit, blocks_num, block_size, head_num, head_dim, rh, asym, scaling_method, num_layers);

    torch::Tensor signs_t;
    PrecondHandle perm_t;
    check_rh_tables(args, half_numel, signs_opt, perm_opt);
    apply_precond_args(args, signs_opt, perm_opt, q_xpu_flat.device(), signs_t, perm_t);

    std::string k_scale_blob(k_scale_bytes);
    std::string v_scale_blob(v_scale_bytes);
    auto dst_k_xpu = dequantize_plane_xpu(
        queue, q_k_xpu, k_scale_blob, qbit, args, num_layers, half_numel, output_dtype);
    auto dst_v_xpu = dequantize_plane_xpu(
        queue, q_v_xpu, v_scale_blob, qbit, args, num_layers, half_numel, output_dtype);

    dst.select(0, 0).copy_(dst_k_xpu.view({num_layers, chunk_tokens, h_merged}));
    dst.select(0, 1).copy_(dst_v_xpu.view({num_layers, chunk_tokens, h_merged}));
}

// ---------------------------------------------------------------------------
// GDN spectral ssm codec (spectral_sycl.cpp): encode / decode of one mamba chunk
// ---------------------------------------------------------------------------
// src [Lg, B, H, V, K] fp32 on XPU; wk / wv [Ltab, H, 128] fp32 on XPU (None for weights_kind 0); layer_idx [Lg] int32 XPU.
// header: 32 uint8 CPU bytes (GSP1 header built by the caller).  Returns the payload as a uint8 XPU tensor.
// Validates and runs the encoder on a dense fp32 [Lg,B,H,V,K] XPU tensor; shared by the dense and paged entry points.
static torch::Tensor spectral_encode_dense(
    const torch::Tensor& src,
    const c10::optional<torch::Tensor>& wk,
    const c10::optional<torch::Tensor>& wv,
    const torch::Tensor& layer_idx,
    const torch::Tensor& header,
    double budget_bits,
    int64_t r,
    int64_t weights_kind,
    double eps_abs,
    int64_t max_sweeps) {
    ensure_xpu_tensor(src, "src");
    ensure_xpu_tensor(layer_idx, "layer_idx");
    ensure_cpu_tensor(header, "header");
    if (src.scalar_type() != torch::kFloat32 || src.dim() != 5 || !src.is_contiguous())
        throw std::invalid_argument("spectral_encode_chunk: src must be a contiguous fp32 [Lg,B,H,V,K] tensor");
    if (src.size(3) != kvweave_spectral::N || src.size(4) != kvweave_spectral::N)
        throw std::invalid_argument("spectral_encode_chunk: only 128 x 128 heads are supported");
    if (layer_idx.scalar_type() != torch::kInt32 || layer_idx.numel() != src.size(0))
        throw std::invalid_argument("spectral_encode_chunk: layer_idx must be int32 with Lg entries");
    if (header.scalar_type() != torch::kUInt8 || header.numel() != 32)
        throw std::invalid_argument("spectral_encode_chunk: header must be 32 uint8 bytes");
    if (weights_kind != 0) {
        if (!wk || !wv) throw std::invalid_argument("spectral_encode_chunk: weights required for weights_kind != 0");
        ensure_xpu_tensor(*wk, "wk");
        ensure_xpu_tensor(*wv, "wv");
    }
    sycl::queue& q = get_current_queue();
    kvweave_spectral::EncodeArgs a{};
    a.Lg = static_cast<int>(src.size(0));
    a.B = static_cast<int>(src.size(1));
    a.n_states = a.Lg * a.B;
    a.H = static_cast<int>(src.size(2));
    a.r = static_cast<int>(r);
    a.weights_kind = static_cast<int>(weights_kind);
    a.eps_abs = static_cast<float>(eps_abs);
    a.max_sweeps = static_cast<int>(max_sweeps);
    a.header_bytes = 32 + 4 * a.n_states;
    const int N = kvweave_spectral::N;
    const double total = budget_bits * a.n_states * a.H * N * N / 8.0;
    const double state_budget = (total - a.header_bytes) / a.n_states;
    const int lb = a.H * a.r * 3 / 8;
    a.budget = state_budget - 4 - lb;

    auto opts_u8 = torch::TensorOptions().dtype(torch::kUInt8).device(src.device());
    const int64_t ub = kvweave_spectral::payload_upper_bound(a.n_states, a.H, a.r, budget_bits);
    torch::Tensor dst = torch::empty({ub}, opts_u8);
    torch::Tensor ws = torch::empty({static_cast<int64_t>(kvweave_spectral::workspace_bytes(a))}, opts_u8);
    torch::Tensor total_len = torch::zeros({1}, torch::TensorOptions().dtype(torch::kInt64).device(src.device()));
    kvweave_spectral::Workspace w{};
    kvweave_spectral::carve_workspace(ws.data_ptr(), a, w);
    // the two small transfers go through pinned host memory: from / to pageable memory they cost ~0.4 ms per call
    HostScratch<uint8_t> h_hdr(32, q);
    HostScratch<int64_t> h_len(1, q);
    std::memcpy(h_hdr.get(), header.data_ptr<uint8_t>(), 32);
    q.memcpy(dst.data_ptr<uint8_t>(), h_hdr.get(), 32);
    kvweave_spectral::spectral_encode(
        q, src.data_ptr<float>(), wk ? wk->data_ptr<float>() : nullptr, wv ? wv->data_ptr<float>() : nullptr,
        layer_idx.data_ptr<int32_t>(), a, w, dst.data_ptr<uint8_t>(), total_len.data_ptr<int64_t>());
    q.memcpy(h_len.get(), total_len.data_ptr<int64_t>(), sizeof(int64_t)).wait();
    const int64_t n_bytes = *h_len.get();
    if (n_bytes <= 0 || n_bytes > ub) throw std::runtime_error("spectral_encode_chunk: payload length out of range");
    return dst.narrow(0, 0, n_bytes);
}

torch::Tensor spectral_encode_chunk_xpu(
    const torch::Tensor& src,
    const c10::optional<torch::Tensor>& wk,
    const c10::optional<torch::Tensor>& wv,
    const torch::Tensor& layer_idx,
    const torch::Tensor& header,
    double budget_bits,
    int64_t r,
    int64_t weights_kind,
    double eps_abs,
    int64_t max_sweeps) {
    return spectral_encode_dense(src, wk, wv, layer_idx, header, budget_bits, r, weights_kind, eps_abs, max_sweeps);
}

// Paged variant: the ssm sub-state is gathered from the paged KV pages on the device (no raw D2H, no host fp32 copy).
// layer_ptrs / block_ids are the int64 XPU vectors the paged Mamba quantizers take; the ssm of one page is [H, V, K]
// starting ``base_off_bytes`` into the page.  With ``out`` (contiguous uint8 CPU tensor) the payload is copied there
// and its length returned; otherwise the payload is returned as a uint8 XPU tensor.
pybind11::object spectral_encode_chunk_paged_xpu(
    const torch::Tensor& layer_ptrs,
    const torch::Tensor& block_ids,
    int64_t num_blocks,
    int64_t page_stride_bytes,
    int64_t base_off_bytes,
    torch::ScalarType dtype,
    int64_t heads,
    const c10::optional<torch::Tensor>& wk,
    const c10::optional<torch::Tensor>& wv,
    const torch::Tensor& layer_idx,
    const torch::Tensor& header,
    double budget_bits,
    int64_t r,
    int64_t weights_kind,
    double eps_abs,
    int64_t max_sweeps,
    const c10::optional<torch::Tensor>& out) {
    ensure_xpu_tensor(layer_ptrs, "layer_ptrs");
    ensure_xpu_tensor(block_ids, "block_ids");
    if (layer_ptrs.dim() != 1 || layer_ptrs.scalar_type() != torch::kInt64 || !layer_ptrs.is_contiguous())
        throw std::invalid_argument("layer_ptrs must be a contiguous int64 XPU vector");
    if (block_ids.dim() != 1 || block_ids.scalar_type() != torch::kInt64 || !block_ids.is_contiguous())
        throw std::invalid_argument("block_ids must be a contiguous int64 XPU vector");
    int dtype_code;
    if (dtype == torch::kHalf) dtype_code = 0;
    else if (dtype == torch::kBFloat16) dtype_code = 1;
    else if (dtype == torch::kFloat32) dtype_code = 2;
    else throw std::invalid_argument("dtype must be float16, bfloat16 or float32");
    const int64_t esize = static_cast<int64_t>(c10::elementSize(dtype));
    if (layer_ptrs.numel() == 0 || block_ids.numel() == 0 || num_blocks <= 0 || page_stride_bytes <= 0
        || base_off_bytes < 0 || heads <= 0)
        throw std::invalid_argument("invalid paged ssm geometry");
    if (base_off_bytes % esize || page_stride_bytes % esize
        || reinterpret_cast<uintptr_t>(layer_ptrs.data_ptr<int64_t>()) % 8)
        throw std::invalid_argument("paged ssm offsets/strides must be element-aligned");
    const int64_t N = kvweave_spectral::N;
    const int64_t Lg = layer_ptrs.numel();
    const int64_t B = block_ids.numel();
    auto src = torch::empty({Lg, B, heads, N, N}, torch::TensorOptions().dtype(torch::kFloat32).device(layer_ptrs.device()));
    sycl::queue& q = get_current_queue();
    kvweave_spectral::spectral_gather_paged(
        q, reinterpret_cast<const uintptr_t*>(layer_ptrs.data_ptr<int64_t>()), block_ids.data_ptr<int64_t>(),
        num_blocks, page_stride_bytes, base_off_bytes, dtype_code, static_cast<int>(Lg), static_cast<int>(B),
        heads * N * N, src.data_ptr<float>());
    torch::Tensor payload = spectral_encode_dense(src, wk, wv, layer_idx, header, budget_bits, r, weights_kind, eps_abs, max_sweeps);
    if (out.has_value() && out->defined()) {
        const torch::Tensor& o = *out;
        ensure_cpu_tensor(o, "out");
        if (o.scalar_type() != torch::kUInt8 || !o.is_contiguous() || o.numel() < payload.numel())
            throw std::invalid_argument("out must be a contiguous uint8 tensor large enough for the payload");
        const size_t nb = static_cast<size_t>(payload.numel());
        // D2H straight into pageable memory costs ~0.25 ms for a ~0.8 MB payload; through a pinned staging buffer ~0.08 ms
        if (sycl::get_pointer_type(o.data_ptr(), q.get_context()) == sycl::usm::alloc::host) {
            q.memcpy(o.data_ptr(), payload.data_ptr<uint8_t>(), nb).wait();
        } else {
            HostScratch<uint8_t> stage(static_cast<int64_t>(nb), q);
            q.memcpy(stage.get(), payload.data_ptr<uint8_t>(), nb).wait();
            std::memcpy(o.data_ptr(), stage.get(), nb);
        }
        return pybind11::int_(payload.numel());
    }
    return pybind11::cast(payload);
}

// payload: uint8 XPU tensor starting at the GSP1 header; returns [Lg, B, H, V, K] fp32 on XPU
torch::Tensor spectral_decode_chunk_xpu(
    const torch::Tensor& payload,
    const c10::optional<torch::Tensor>& wk_inv,
    const c10::optional<torch::Tensor>& wv_inv,
    const torch::Tensor& layer_idx,
    int64_t Lg, int64_t B, int64_t H, int64_t r,
    int64_t weights_kind) {
    ensure_xpu_tensor(payload, "payload");
    ensure_xpu_tensor(layer_idx, "layer_idx");
    if (payload.scalar_type() != torch::kUInt8 || !payload.is_contiguous())
        throw std::invalid_argument("spectral_decode_chunk: payload must be a contiguous uint8 tensor");
    if (layer_idx.scalar_type() != torch::kInt32 || layer_idx.numel() != Lg)
        throw std::invalid_argument("spectral_decode_chunk: layer_idx must be int32 with Lg entries");
    if (weights_kind != 0) {
        if (!wk_inv || !wv_inv) throw std::invalid_argument("spectral_decode_chunk: inverse weights required");
        ensure_xpu_tensor(*wk_inv, "wk_inv");
        ensure_xpu_tensor(*wv_inv, "wv_inv");
    }
    const int N = kvweave_spectral::N;
    sycl::queue& q = get_current_queue();
    torch::Tensor out = torch::empty({Lg, B, H, N, N}, torch::TensorOptions().dtype(torch::kFloat32).device(payload.device()));
    kvweave_spectral::spectral_decode(
        q, payload.data_ptr<uint8_t>(), wk_inv ? wk_inv->data_ptr<float>() : nullptr,
        wv_inv ? wv_inv->data_ptr<float>() : nullptr, layer_idx.data_ptr<int32_t>(), static_cast<int>(Lg),
        static_cast<int>(B), static_cast<int>(H), static_cast<int>(r), static_cast<int>(weights_kind), out.data_ptr<float>());
    return out;
}

// Paged variant of spectral_decode_chunk: every state is written straight into its paged KV page (ssm [H, V, K] at
// ``base_off_bytes``, converted to ``dtype``); the first ``skip_blocks`` blocks of the chunk are left untouched.
// payload: GSP1 payload (uint8 XPU tensor).  Blocks until the kernel has written the pages.
void spectral_decode_chunk_paged_xpu(
    const torch::Tensor& payload,
    const c10::optional<torch::Tensor>& wk_inv,
    const c10::optional<torch::Tensor>& wv_inv,
    const torch::Tensor& layer_idx,
    const torch::Tensor& layer_ptrs,
    const torch::Tensor& block_ids,
    int64_t num_blocks,
    int64_t page_stride_bytes,
    int64_t base_off_bytes,
    torch::ScalarType dtype,
    int64_t skip_blocks,
    int64_t Lg, int64_t B, int64_t H, int64_t r,
    int64_t weights_kind) {
    ensure_xpu_tensor(payload, "payload");
    ensure_xpu_tensor(layer_idx, "layer_idx");
    ensure_xpu_tensor(layer_ptrs, "layer_ptrs");
    ensure_xpu_tensor(block_ids, "block_ids");
    if (payload.scalar_type() != torch::kUInt8 || !payload.is_contiguous())
        throw std::invalid_argument("spectral_decode_chunk_paged: payload must be a contiguous uint8 tensor");
    if (layer_idx.scalar_type() != torch::kInt32 || layer_idx.numel() != Lg)
        throw std::invalid_argument("spectral_decode_chunk_paged: layer_idx must be int32 with Lg entries");
    if (layer_ptrs.dim() != 1 || layer_ptrs.scalar_type() != torch::kInt64 || !layer_ptrs.is_contiguous())
        throw std::invalid_argument("layer_ptrs must be a contiguous int64 XPU vector");
    if (block_ids.dim() != 1 || block_ids.scalar_type() != torch::kInt64 || !block_ids.is_contiguous())
        throw std::invalid_argument("block_ids must be a contiguous int64 XPU vector");
    if (layer_ptrs.numel() != Lg || block_ids.numel() != B)
        throw std::invalid_argument("spectral_decode_chunk_paged: layer_ptrs / block_ids do not match Lg / B");
    int dtype_code;
    if (dtype == torch::kHalf) dtype_code = 0;
    else if (dtype == torch::kBFloat16) dtype_code = 1;
    else if (dtype == torch::kFloat32) dtype_code = 2;
    else throw std::invalid_argument("dtype must be float16, bfloat16 or float32");
    const int64_t esize = static_cast<int64_t>(c10::elementSize(dtype));
    if (Lg <= 0 || B <= 0 || H <= 0 || num_blocks <= 0 || page_stride_bytes <= 0 || base_off_bytes < 0
        || skip_blocks < 0 || skip_blocks > B)
        throw std::invalid_argument("invalid paged ssm geometry");
    if (base_off_bytes % esize || page_stride_bytes % esize
        || reinterpret_cast<uintptr_t>(layer_ptrs.data_ptr<int64_t>()) % 8)
        throw std::invalid_argument("paged ssm offsets/strides must be element-aligned");
    if (weights_kind != 0) {
        if (!wk_inv || !wv_inv) throw std::invalid_argument("spectral_decode_chunk_paged: inverse weights required");
        ensure_xpu_tensor(*wk_inv, "wk_inv");
        ensure_xpu_tensor(*wv_inv, "wv_inv");
    }
    sycl::queue& q = get_current_queue();
    kvweave_spectral::spectral_decode_paged(
        q, payload.data_ptr<uint8_t>(), wk_inv ? wk_inv->data_ptr<float>() : nullptr,
        wv_inv ? wv_inv->data_ptr<float>() : nullptr, layer_idx.data_ptr<int32_t>(),
        reinterpret_cast<const uintptr_t*>(layer_ptrs.data_ptr<int64_t>()), block_ids.data_ptr<int64_t>(), num_blocks,
        page_stride_bytes, base_off_bytes, dtype_code, static_cast<int>(skip_blocks), static_cast<int>(Lg),
        static_cast<int>(B), static_cast<int>(H), static_cast<int>(r), static_cast<int>(weights_kind));
    q.wait();
}

// ---------------------------------------------------------------------------
// Module registration
// ---------------------------------------------------------------------------
PYBIND11_MODULE(kvweave_quant_xpu, m) {
    m.doc() = "KVWeave XPU quantization kernels (SYCL/DPC++)";
    // kvweave_serialize_fused_chunk_direct accepts an XPU-resident src and
    // quantizes it in place (callers probe this before passing device tensors).
    m.attr("FUSED_DIRECT_ACCEPTS_XPU_SRC") = true;
    m.def("kvweave_serialize_fused_paged_direct", &kvweave_serialize_fused_paged_direct_xpu,
        "Quantize a fused-K/V attention chunk directly from paged KV (per_token or per_channel); "
        "copies only the packed payload to host.",
        pybind11::arg("layer_ptrs"), pybind11::arg("block_ids"),
        pybind11::arg("block_size"), pybind11::arg("block_stride_elems"),
        pybind11::arg("num_blocks"), pybind11::arg("dtype"),
        pybind11::arg("header_bytes"), pybind11::arg("qbit"),
        pybind11::arg("head_num"), pybind11::arg("head_dim"),
        pybind11::arg("rh") = true, pybind11::arg("asym") = true,
        pybind11::arg("signs") = pybind11::none(), pybind11::arg("perm") = pybind11::none(),
        pybind11::arg("out") = pybind11::none(),
        pybind11::arg("scaling_method") = "per_token",
        pybind11::arg("bundle_mode") = 0, pybind11::arg("bundle_block") = 0,
        pybind11::arg("nonblocking") = false);
    m.def("kvweave_dequantize_fused_paged_direct", &kvweave_dequantize_fused_paged_direct_xpu,
        "Dequantize a fused-K/V attention payload (per_token or per_channel) straight into paged KV; "
        "the first skip_blocks blocks are left untouched.",
        pybind11::arg("q_data"), pybind11::arg("scale_bytes"),
        pybind11::arg("layer_ptrs"), pybind11::arg("block_ids"),
        pybind11::arg("block_size"), pybind11::arg("block_stride_elems"),
        pybind11::arg("num_blocks"), pybind11::arg("skip_blocks"),
        pybind11::arg("dtype"), pybind11::arg("qbit"),
        pybind11::arg("head_num"), pybind11::arg("head_dim"),
        pybind11::arg("rh") = true, pybind11::arg("asym") = true,
        pybind11::arg("signs") = pybind11::none(), pybind11::arg("perm") = pybind11::none(),
        pybind11::arg("scaling_method") = "per_token",
        pybind11::arg("bundle_mode") = 0, pybind11::arg("bundle_block") = 0,
        pybind11::arg("nonblocking") = false);
    m.def("kvweave_serialize_mamba_state_paged", &kvweave_serialize_mamba_state_paged_xpu,
        "Quantize one Mamba sub-state straight from paged KV pages (conv segment or ssm); "
        "copies only the packed payload to host.",
        pybind11::arg("layer_ptrs"), pybind11::arg("block_ids"),
        pybind11::arg("num_blocks"), pybind11::arg("page_stride_bytes"),
        pybind11::arg("base_off_bytes"), pybind11::arg("row_len"),
        pybind11::arg("row_stride_bytes"), pybind11::arg("rows_per_page"),
        pybind11::arg("dtype"), pybind11::arg("header_bytes"), pybind11::arg("qbit"),
        pybind11::arg("blocks_num"), pybind11::arg("head_num"), pybind11::arg("head_dim"),
        pybind11::arg("asym") = true,
        pybind11::arg("scaling_method") = "per_token",
        pybind11::arg("out") = pybind11::none(),
        pybind11::arg("nonblocking") = false);
    m.def("kvweave_dequantize_mamba_state_paged", &kvweave_dequantize_mamba_state_paged_xpu,
        "Dequantize one Mamba sub-state payload straight into paged KV pages "
        "(conv segment or ssm); the first skip_blocks blocks are left untouched.",
        pybind11::arg("q_data"), pybind11::arg("scale_bytes"),
        pybind11::arg("layer_ptrs"), pybind11::arg("block_ids"),
        pybind11::arg("num_blocks"), pybind11::arg("page_stride_bytes"),
        pybind11::arg("base_off_bytes"), pybind11::arg("row_len"),
        pybind11::arg("row_stride_bytes"), pybind11::arg("rows_per_page"),
        pybind11::arg("skip_blocks"), pybind11::arg("dtype"), pybind11::arg("qbit"),
        pybind11::arg("blocks_num"), pybind11::arg("head_num"), pybind11::arg("head_dim"),
        pybind11::arg("asym") = true,
        pybind11::arg("scaling_method") = "per_token",
        pybind11::arg("nonblocking") = false);
    m.def("set_tiny_chunk_kernel", &set_tiny_chunk_kernel_enabled, pybind11::arg("enabled"),
        "Enable/disable the tiny-chunk per_channel kernels (identical output either way).");
    m.def("tiny_chunk_kernel_enabled", &tiny_chunk_kernel_enabled);
    m.def("kvweave_paged_state_supported", &kvweave_paged_state_supported_xpu,
        pybind11::arg("chunk_size"));
    m.def("kvweave_fused_paged_supported", &kvweave_fused_paged_supported_xpu,
        pybind11::arg("head_dim"));

    m.def("quantize_kvcache", &quantize_kvcache_xpu,
        "Quantize KV cache on XPU. Returns (quantized_tensor, scale_bytes).",
        pybind11::arg("src"),
        pybind11::arg("qbit"),
        pybind11::arg("blocks_num"),
        pybind11::arg("block_size"),
        pybind11::arg("head_num"),
        pybind11::arg("head_dim"),
        pybind11::arg("rh"),
        pybind11::arg("asym"),
        pybind11::arg("scaling_method"),
        pybind11::arg("signs") = c10::nullopt,
        pybind11::arg("perm") = c10::nullopt);

    m.def("dequantize_kvcache", &dequantize_kvcache_xpu,
        "Dequantize KV cache on XPU. Returns restored tensor.",
        pybind11::arg("src"),
        pybind11::arg("scale_bytes"),
        pybind11::arg("qbit"),
        pybind11::arg("blocks_num"),
        pybind11::arg("block_size"),
        pybind11::arg("head_num"),
        pybind11::arg("head_dim"),
        pybind11::arg("rh"),
        pybind11::arg("asym"),
        pybind11::arg("scaling_method"),
        pybind11::arg("output_dtype"),
        pybind11::arg("signs") = c10::nullopt,
        pybind11::arg("perm") = c10::nullopt);

    m.def("kvweave_serialize_chunk_state", &kvweave_serialize_chunk_state_xpu,
        "Quantize a single tensor (no K/V split) and pack a complete payload, "
        "on XPU. Single-tensor analog of a fused K/V serialize; mirrors the "
        "CPU module's kvweave_serialize_chunk_state signature so callers can "
        "select the native module without branching. Accepts/returns CPU "
        "tensors/bytes, transferring to/from XPU internally.",
        pybind11::arg("src"),
        pybind11::arg("header_bytes"),
        pybind11::arg("scale_id"),
        pybind11::arg("qbit"),
        pybind11::arg("blocks_num"),
        pybind11::arg("block_size"),
        pybind11::arg("head_num"),
        pybind11::arg("head_dim"),
        pybind11::arg("num_layers") = static_cast<int64_t>(1),
        pybind11::arg("rh") = false,
        pybind11::arg("asym") = false,
        pybind11::arg("scaling_method") = "per_token",
        pybind11::arg("signs") = c10::nullopt,
        pybind11::arg("perm") = c10::nullopt,
        pybind11::arg("num_threads") = 0);

    m.def("kvweave_serialize_chunk_state_into", &kvweave_serialize_chunk_state_into_xpu,
        "Like kvweave_serialize_chunk_state, but writes the payload directly "
        "into the caller-provided contiguous uint8 CPU tensor `dst` and "
        "returns the number of bytes written (raises if dst is too small).",
        pybind11::arg("src"),
        pybind11::arg("dst"),
        pybind11::arg("header_bytes"),
        pybind11::arg("scale_id"),
        pybind11::arg("qbit"),
        pybind11::arg("blocks_num"),
        pybind11::arg("block_size"),
        pybind11::arg("head_num"),
        pybind11::arg("head_dim"),
        pybind11::arg("num_layers") = static_cast<int64_t>(1),
        pybind11::arg("rh") = false,
        pybind11::arg("asym") = false,
        pybind11::arg("scaling_method") = "per_token",
        pybind11::arg("signs") = c10::nullopt,
        pybind11::arg("perm") = c10::nullopt,
        pybind11::arg("num_threads") = 0);

    m.def("kvweave_serialize_fused_chunk_direct", &kvweave_serialize_fused_chunk_direct_xpu,
        "Quantize fused [layers, tokens, head_num*head_dim] attention per "
        "(layer, head) on XPU, reading the fused layout in place (no head "
        "split). Same payload as kvweave_serialize_chunk_state on the split "
        "tensor with num_layers=layers*head_num. Supports per_channel/"
        "per_token. Returns bytes, or the written length when `out` "
        "(contiguous uint8 CPU tensor) is given. Mirrors the CPU module's "
        "signature.",
        pybind11::arg("src"),
        pybind11::arg("header_bytes"),
        pybind11::arg("qbit"),
        pybind11::arg("head_num"),
        pybind11::arg("head_dim"),
        pybind11::arg("rh") = false,
        pybind11::arg("asym") = false,
        pybind11::arg("scaling_method") = "per_channel",
        pybind11::arg("signs") = c10::nullopt,
        pybind11::arg("perm") = c10::nullopt,
        pybind11::arg("num_threads") = 0,
        pybind11::arg("out") = c10::nullopt,
        pybind11::arg("bundle_mode") = 0,
        pybind11::arg("bundle_block") = 0);

    m.def("kvweave_dequantize_fused_chunk_direct", &kvweave_dequantize_fused_chunk_direct_xpu,
        "Inverse of kvweave_serialize_fused_chunk_direct on XPU: dequantize the "
        "per-(layer, head) q planes + scale blob straight into the contiguous "
        "fused CPU dst [layers, tokens, head_num*head_dim] (no split plane, no "
        "device head merge). Supports per_channel/per_token. Mirrors the CPU "
        "module's signature.",
        pybind11::arg("q_data"),
        pybind11::arg("scale_bytes"),
        pybind11::arg("dst"),
        pybind11::arg("layers"),
        pybind11::arg("tokens"),
        pybind11::arg("head_num"),
        pybind11::arg("head_dim"),
        pybind11::arg("qbit"),
        pybind11::arg("rh") = false,
        pybind11::arg("asym") = false,
        pybind11::arg("scaling_method") = "per_channel",
        pybind11::arg("signs") = c10::nullopt,
        pybind11::arg("perm") = c10::nullopt,
        pybind11::arg("num_threads") = 0,
        pybind11::arg("bundle_mode") = 0,
        pybind11::arg("bundle_block") = 0);

    m.def("kvweave_dequantize_chunk_state", &kvweave_dequantize_chunk_state_xpu,
        "Dequantize a single-tensor (no K/V split) quant payload, on XPU. "
        "Mirrors the CPU module's kvweave_dequantize_chunk_state signature.",
        pybind11::arg("q_data"),
        pybind11::arg("scale_bytes"),
        pybind11::arg("num_layers"),
        pybind11::arg("chunk_tokens"),
        pybind11::arg("h_merged"),
        pybind11::arg("qbit"),
        pybind11::arg("blocks_num"),
        pybind11::arg("block_size"),
        pybind11::arg("head_num"),
        pybind11::arg("head_dim"),
        pybind11::arg("rh") = false,
        pybind11::arg("asym") = false,
        pybind11::arg("scaling_method") = "per_token",
        pybind11::arg("output_dtype"),
        pybind11::arg("signs") = c10::nullopt,
        pybind11::arg("perm") = c10::nullopt,
        pybind11::arg("num_threads") = 0);

    m.def("kvweave_dequantize_chunk_state_into", &kvweave_dequantize_chunk_state_into_xpu,
        "Like kvweave_dequantize_chunk_state, but writes the result into the "
        "caller-provided contiguous CPU tensor `dst` (exactly num_layers*"
        "chunk_tokens*h_merged elements of output_dtype). merge_head_num > 1 "
        "folds per-head planes back to [layers, tokens, heads*head_dim] on the "
        "device first.",
        pybind11::arg("q_data"),
        pybind11::arg("scale_bytes"),
        pybind11::arg("dst"),
        pybind11::arg("num_layers"),
        pybind11::arg("chunk_tokens"),
        pybind11::arg("h_merged"),
        pybind11::arg("qbit"),
        pybind11::arg("blocks_num"),
        pybind11::arg("block_size"),
        pybind11::arg("head_num"),
        pybind11::arg("head_dim"),
        pybind11::arg("rh") = false,
        pybind11::arg("asym") = false,
        pybind11::arg("scaling_method") = "per_token",
        pybind11::arg("output_dtype"),
        pybind11::arg("signs") = c10::nullopt,
        pybind11::arg("perm") = c10::nullopt,
        pybind11::arg("merge_head_num") = 0,
        pybind11::arg("num_threads") = 0);

    m.def("kvweave_serialize_chunk_state_multi", &kvweave_serialize_chunk_state_multi_xpu,
        "Batched analog of kvweave_serialize_chunk_state for N independently"
        "-configured planes (e.g. Mamba conv-query/conv-key/conv-value/ssm). "
        "Collapses N host<->XPU round trips into 1 by uploading/downloading "
        "all N planes together; per-item output is byte-identical to N calls "
        "of kvweave_serialize_chunk_state. Requires all srcs share one dtype.",
        pybind11::arg("srcs"),
        pybind11::arg("header_bytes_list"),
        pybind11::arg("scale_ids"),
        pybind11::arg("qbits"),
        pybind11::arg("blocks_nums"),
        pybind11::arg("block_sizes"),
        pybind11::arg("head_nums"),
        pybind11::arg("head_dims"),
        pybind11::arg("num_layers_list"),
        pybind11::arg("rhs"),
        pybind11::arg("asyms"),
        pybind11::arg("scaling_methods"),
        pybind11::arg("signs_list"),
        pybind11::arg("perm_list"),
        pybind11::arg("num_threads") = 0);

    m.def("kvweave_dequantize_chunk_state_multi", &kvweave_dequantize_chunk_state_multi_xpu,
        "Batched analog of kvweave_dequantize_chunk_state for N independently"
        "-configured planes. Collapses N host<->XPU round trips into 1. "
        "Requires all items share one output_dtype.",
        pybind11::arg("q_datas"),
        pybind11::arg("scale_bytes_list"),
        pybind11::arg("num_layers_list"),
        pybind11::arg("chunk_tokens_list"),
        pybind11::arg("h_merged_list"),
        pybind11::arg("qbits"),
        pybind11::arg("blocks_nums"),
        pybind11::arg("block_sizes"),
        pybind11::arg("head_nums"),
        pybind11::arg("head_dims"),
        pybind11::arg("rhs"),
        pybind11::arg("asyms"),
        pybind11::arg("scaling_methods"),
        pybind11::arg("output_dtypes"),
        pybind11::arg("signs_list"),
        pybind11::arg("perm_list"),
        pybind11::arg("num_threads") = 0);

    m.def("kvweave_serialize_chunk", &kvweave_serialize_chunk_xpu,
        "Quantize a fused K/V tensor and pack a complete payload, on XPU. "
        "Mirrors the CPU module's kvweave_serialize_chunk signature so "
        "callers can select the native module without branching. Accepts/"
        "returns CPU tensors/bytes, transferring to/from XPU internally.",
        pybind11::arg("src"),
        pybind11::arg("header_bytes"),
        pybind11::arg("scale_id_k"),
        pybind11::arg("scale_id_v"),
        pybind11::arg("qbit"),
        pybind11::arg("blocks_num"),
        pybind11::arg("block_size"),
        pybind11::arg("head_num"),
        pybind11::arg("head_dim"),
        pybind11::arg("num_layers") = static_cast<int64_t>(1),
        pybind11::arg("rh") = false,
        pybind11::arg("asym") = false,
        pybind11::arg("scaling_method") = "per_token",
        pybind11::arg("signs") = c10::nullopt,
        pybind11::arg("perm") = c10::nullopt,
        pybind11::arg("num_threads") = 0);

    m.def("kvweave_dequantize_chunk", &kvweave_dequantize_chunk_xpu,
        "Dequantize a fused K/V quant payload, on XPU. Mirrors the CPU "
        "module's kvweave_dequantize_chunk signature.",
        pybind11::arg("q_data"),
        pybind11::arg("k_scale_bytes"),
        pybind11::arg("v_scale_bytes"),
        pybind11::arg("num_layers"),
        pybind11::arg("chunk_tokens"),
        pybind11::arg("h_merged"),
        pybind11::arg("qbit"),
        pybind11::arg("blocks_num"),
        pybind11::arg("block_size"),
        pybind11::arg("head_num"),
        pybind11::arg("head_dim"),
        pybind11::arg("rh") = false,
        pybind11::arg("asym") = false,
        pybind11::arg("scaling_method") = "per_token",
        pybind11::arg("output_dtype"),
        pybind11::arg("signs") = c10::nullopt,
        pybind11::arg("perm") = c10::nullopt,
        pybind11::arg("num_threads") = 0);

    m.def("kvweave_dequantize_chunk_into_4d", &kvweave_dequantize_chunk_into_4d_xpu,
        "Dequantize a fused K/V quant payload directly into a caller-provided "
        "[2, num_layers, chunk_tokens, h_merged] CPU tensor, on XPU. Mirrors "
        "the CPU module's kvweave_dequantize_chunk_into_4d signature "
        "(layer_num_threads is accepted but ignored -- XPU has no OMP "
        "layer-thread-sweep concept).",
        pybind11::arg("q_data"),
        pybind11::arg("k_scale_bytes"),
        pybind11::arg("v_scale_bytes"),
        pybind11::arg("dst"),
        pybind11::arg("num_layers"),
        pybind11::arg("chunk_tokens"),
        pybind11::arg("h_merged"),
        pybind11::arg("qbit"),
        pybind11::arg("blocks_num"),
        pybind11::arg("block_size"),
        pybind11::arg("head_num"),
        pybind11::arg("head_dim"),
        pybind11::arg("rh") = false,
        pybind11::arg("asym") = false,
        pybind11::arg("scaling_method") = "per_token",
        pybind11::arg("output_dtype"),
        pybind11::arg("signs") = c10::nullopt,
        pybind11::arg("perm") = c10::nullopt,
        pybind11::arg("num_threads") = 0,
        pybind11::arg("layer_num_threads") = 1);

    m.def("spectral_encode_chunk", &spectral_encode_chunk_xpu,
        "GDN spectral ssm codec: encode one mamba chunk [Lg,B,H,V,K] fp32 -> GSP1 payload (uint8 XPU tensor).",
        pybind11::arg("src"), pybind11::arg("wk") = c10::nullopt, pybind11::arg("wv") = c10::nullopt,
        pybind11::arg("layer_idx"), pybind11::arg("header"), pybind11::arg("budget_bits"), pybind11::arg("r"),
        pybind11::arg("weights_kind") = 0, pybind11::arg("eps_abs") = 1e-9, pybind11::arg("max_sweeps") = 20);

    m.def("spectral_encode_chunk_paged", &spectral_encode_chunk_paged_xpu,
        "GDN spectral ssm codec: encode one mamba chunk straight from paged KV pages (ssm [H,V,K] at base_off_bytes of each page).",
        pybind11::arg("layer_ptrs"), pybind11::arg("block_ids"), pybind11::arg("num_blocks"),
        pybind11::arg("page_stride_bytes"), pybind11::arg("base_off_bytes"), pybind11::arg("dtype"), pybind11::arg("heads"),
        pybind11::arg("wk") = c10::nullopt, pybind11::arg("wv") = c10::nullopt, pybind11::arg("layer_idx"),
        pybind11::arg("header"), pybind11::arg("budget_bits"), pybind11::arg("r"), pybind11::arg("weights_kind") = 0,
        pybind11::arg("eps_abs") = 1e-9, pybind11::arg("max_sweeps") = 20, pybind11::arg("out") = c10::nullopt);

    m.def("spectral_decode_chunk", &spectral_decode_chunk_xpu,
        "GDN spectral ssm codec: decode a GSP1 payload (uint8 XPU tensor) -> [Lg,B,H,V,K] fp32.",
        pybind11::arg("payload"), pybind11::arg("wk_inv") = c10::nullopt, pybind11::arg("wv_inv") = c10::nullopt,
        pybind11::arg("layer_idx"), pybind11::arg("Lg"), pybind11::arg("B"), pybind11::arg("H"), pybind11::arg("r"),
        pybind11::arg("weights_kind") = 0);

    m.def("spectral_decode_chunk_paged", &spectral_decode_chunk_paged_xpu,
        "GDN spectral ssm codec: decode a GSP1 payload straight into paged KV pages (ssm [H,V,K] at base_off_bytes of each page).",
        pybind11::arg("payload"), pybind11::arg("wk_inv") = c10::nullopt, pybind11::arg("wv_inv") = c10::nullopt,
        pybind11::arg("layer_idx"), pybind11::arg("layer_ptrs"), pybind11::arg("block_ids"), pybind11::arg("num_blocks"),
        pybind11::arg("page_stride_bytes"), pybind11::arg("base_off_bytes"), pybind11::arg("dtype"),
        pybind11::arg("skip_blocks"), pybind11::arg("Lg"), pybind11::arg("B"), pybind11::arg("H"), pybind11::arg("r"),
        pybind11::arg("weights_kind") = 0);

    m.def("set_quant_profiling", &quant_profile_set_enabled,
        "Enable/disable component-level SYCL kernel profiling "
        "(also settable via KVWEAVE_QUANT_PROFILE=1). When enabled, "
        "quantize/dequantize always use the multi-kernel code path so each "
        "algorithmic stage can be timed independently; this adds overhead "
        "and is intended for offline profiling, not production use.",
        pybind11::arg("enabled"));

    m.def("get_profile_stats", &get_profile_stats_impl,
        "Return cumulative per-stage timing stats collected since the last "
        "reset_profile_stats() call, as {stage_name: {total_ms, calls, pct}}. "
        "'pct' is computed independently within the quantize stages "
        "(LoadGather/Hadamard/ReduceQuantize/Pack4bit) and the dequantize "
        "stages (Unpack4bit/DequantLoad/HadamardInverse/PrecondWriteback), "
        "so each group sums to ~100% on its own.");

    m.def("precond_cache_stats", &precond_cache_stats_impl,
        "Precond cache counters {size, hits, misses, evictions} (for tests).");
    m.def("reset_profile_stats", &quant_profile_reset,
        "Reset all cumulative profiling stats to zero.");
}

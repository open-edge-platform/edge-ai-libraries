// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-FileCopyrightText: Copyright (c) 2017 Mårten Björkman
// SPDX-License-Identifier: Apache-2.0 AND MIT
#define CL_TARGET_OPENCL_VERSION 120

#include "opencl_cudasift_pyramid.hpp"

#include <CL/cl.h>
#include <CL/cl_ext.h>

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

namespace sift_extractor::detail {
namespace {

// Match syclSiftD.h
constexpr int kNumScales = 5;
constexpr int kLaplaceS = kNumScales + 3; // 8
constexpr int kLaplaceR = 4;
constexpr int kLaplaceW = 128;
constexpr int kLowpassR = 4;
constexpr int kMaxOctaves = 8;

constexpr const char *kKernelSource = R"CLC(
#define NUM_SCALES 5
#define LAPLACE_S (NUM_SCALES + 3)
#define LAPLACE_R 4
#define LAPLACE_W 128
#define LOWPASS_R 4

__kernel void cudasift_lowpass(__global const float *src,
                               __global float *dst,
                               __global const float *weights,
                               const int width, const int height) {
  __local float tile[16 * (16 + 2 * LOWPASS_R)];
  const int lx = (int)get_local_id(0);
  const int ly = (int)get_local_id(1);
  const int gx = (int)get_global_id(0);
  const int gy = (int)get_global_id(1);
  for (int row = ly; row < 16 + 2 * LOWPASS_R; row += 16) {
    const int sy = clamp((int)get_group_id(1) * 16 + row - LOWPASS_R, 0,
                         height - 1);
    float sum = 0.0f;
    for (int k = -LOWPASS_R; k <= LOWPASS_R; ++k) {
      const int sx = clamp(gx + k, 0, width - 1);
      sum += src[sy * width + sx] * weights[k + LOWPASS_R];
    }
    tile[row * 16 + lx] = sum;
  }
  barrier(CLK_LOCAL_MEM_FENCE);
  if (gx >= width || gy >= height) return;
  float sum = 0.0f;
  for (int k = -LOWPASS_R; k <= LOWPASS_R; ++k)
    sum += tile[(ly + LOWPASS_R + k) * 16 + lx] * weights[k + LOWPASS_R];
  dst[gy * width + gx] = sum;
}

__kernel void cudasift_laplace_multi(__global const float *image,
                                     __global float *result,
                                     __global const float *laplace_weights,
                                     __local float *buff,
                                     const int width, const int height,
                                     const int octave_slot) {
  const int threads = LAPLACE_W + 2 * LAPLACE_R;
  const int tx = (int)get_local_id(0);
  const int xp = (int)get_group_id(0) * LAPLACE_W + tx;
  const int yp = (int)get_group_id(1);

  float temp[2 * LAPLACE_R + 1];
  float kern[LAPLACE_S][LAPLACE_R + 1];

  if (xp < (width + 2 * LAPLACE_R)) {
    const int sample_x = clamp(xp - LAPLACE_R, 0, width - 1);
    for (int i = 0; i <= 2 * LAPLACE_R; ++i) {
      const int sy = clamp(yp + i - LAPLACE_R, 0, height - 1);
      temp[i] = image[sy * width + sample_x];
    }
    for (int scale = 0; scale < LAPLACE_S; ++scale) {
      __local float *buf = buff + threads * scale;
      const __global float *scale_weights =
          laplace_weights + octave_slot * 12 * 16 + scale * 16;
      for (int i = 0; i <= LAPLACE_R; ++i)
        kern[scale][i] = scale_weights[i];
      float sum = kern[scale][0] * temp[LAPLACE_R];
      for (int j = 1; j <= LAPLACE_R; ++j)
        sum += kern[scale][j] * (temp[LAPLACE_R - j] + temp[LAPLACE_R + j]);
      buf[tx] = sum;
    }
  }
  barrier(CLK_LOCAL_MEM_FENCE);

  if (tx < LAPLACE_W && xp < width) {
    int scale = 0;
    __local float *buf0 = buff + threads * scale;
    float old_res = kern[scale][0] * buf0[tx + LAPLACE_R];
    for (int j = 1; j <= LAPLACE_R; ++j)
      old_res += kern[scale][j] *
                 (buf0[tx + LAPLACE_R - j] + buf0[tx + LAPLACE_R + j]);
    for (scale = 1; scale < LAPLACE_S; ++scale) {
      __local float *buf = buff + threads * scale;
      float res = kern[scale][0] * buf[tx + LAPLACE_R];
      for (int j = 1; j <= LAPLACE_R; ++j)
        res += kern[scale][j] *
               (buf[tx + LAPLACE_R - j] + buf[tx + LAPLACE_R + j]);
      result[(scale - 1) * height * width + yp * width + xp] = res - old_res;
      old_res = res;
    }
  }
}

__kernel void cudasift_scaledown(__global const float *src,
                                 __global float *dst,
                                 __global const float *weights,
                                 const int width, const int height,
                                 const int out_w, const int out_h) {
  const int x = (int)get_global_id(0);
  const int y = (int)get_global_id(1);
  if (x >= out_w || y >= out_h) return;
  const int cx = 2 * x;
  const int cy = 2 * y;
  float row[5];
  for (int dy = -2; dy <= 2; ++dy) {
    const int sy = clamp(cy + dy, 0, height - 1);
    float sum = 0.0f;
    for (int dx = -2; dx <= 2; ++dx) {
      const int sx = clamp(cx + dx, 0, width - 1);
      sum += src[sy * width + sx] * weights[dx + 2];
    }
    row[dy + 2] = sum;
  }
  float value = 0.0f;
  for (int dy = -2; dy <= 2; ++dy)
    value += row[dy + 2] * weights[dy + 2];
  dst[y * out_w + x] = value;
}
)CLC";

void check_opencl(cl_int status, const char *operation) {
  if (status != CL_SUCCESS) {
    throw std::runtime_error(std::string(operation) +
                             " failed with OpenCL status " +
                             std::to_string(status));
  }
}

cl_mem create_buffer(cl_context context, cl_mem_flags flags, size_t bytes,
                     void *host_ptr = nullptr) {
  cl_int status = CL_SUCCESS;
  cl_mem buffer = clCreateBuffer(context, flags, bytes, host_ptr, &status);
  check_opencl(status, "clCreateBuffer");
  return buffer;
}

void prepare_laplace_kernels(int num_octaves, float init_blur, float *kernel) {
  if (num_octaves > 1) {
    const float tot_init_blur =
        std::sqrt(init_blur * init_blur + 0.5f * 0.5f) / 2.0f;
    prepare_laplace_kernels(num_octaves - 1, tot_init_blur, kernel);
  }
  float scale = std::pow(2.0f, -1.0f / static_cast<float>(kNumScales));
  const float diff_scale = std::pow(2.0f, 1.0f / static_cast<float>(kNumScales));
  for (int i = 0; i < kNumScales + 3; ++i) {
    float kernel_sum = 0.0f;
    const float var = scale * scale - init_blur * init_blur;
    for (int j = 0; j <= kLaplaceR; ++j) {
      kernel[num_octaves * 12 * 16 + 16 * i + j] =
          std::exp(-(float)j * j / 2.0f / var);
      kernel_sum += (j == 0 ? 1.0f : 2.0f) *
                    kernel[num_octaves * 12 * 16 + 16 * i + j];
    }
    for (int j = 0; j <= kLaplaceR; ++j)
      kernel[num_octaves * 12 * 16 + 16 * i + j] /= kernel_sum;
    scale *= diff_scale;
  }
}

} // namespace

struct OpenCLCudaSiftPyramid::Impl {
  struct Buffer {
    cl_mem memory = nullptr;
    size_t capacity = 0;
  };

  cl_device_id device = nullptr;
  cl_context context = nullptr;
  cl_command_queue queue = nullptr;
  cl_program program = nullptr;
  cl_kernel lowpass = nullptr;
  cl_kernel laplace = nullptr;
  cl_kernel scaledown = nullptr;

  Buffer input;
  Buffer lowpass_kernel;
  Buffer laplace_kernel;
  Buffer scaledown_kernel;
  Buffer gaussian_volume;
  Buffer dog_volume;
  std::vector<Buffer> gaussian_levels;
  std::vector<Buffer> dog_levels;
  std::vector<Buffer> dog_octave_volumes; // one span of all DoG planes / octave
  std::vector<Buffer> octave_bases; // ScaleDown chain bases
  std::vector<size_t> gaussian_plane_bytes;
  std::vector<size_t> dog_plane_bytes;
  int cached_octaves = 0;
  float cached_init_blur = -1.0f;
  float cached_lowpass_scale = -1.0f;
  float cached_scaledown_variance = -1.0f;

  cl_mem ensure_buffer(Buffer &buffer, cl_mem_flags flags, size_t bytes) {
    if (buffer.memory && buffer.capacity >= bytes)
      return buffer.memory;
    cl_mem replacement = create_buffer(context, flags, bytes);
    if (buffer.memory)
      clReleaseMemObject(buffer.memory);
    buffer.memory = replacement;
    buffer.capacity = bytes;
    return buffer.memory;
  }

  explicit Impl(cl_command_queue shared_queue) {
    if (!shared_queue)
      throw std::invalid_argument("CudaSift pyramid requires a shared queue");
    cl_int status = CL_SUCCESS;
    cl_command_queue_properties properties = 0;
    check_opencl(clGetCommandQueueInfo(shared_queue, CL_QUEUE_PROPERTIES,
                                       sizeof(properties), &properties, nullptr),
                 "clGetCommandQueueInfo(properties)");
    if (properties & CL_QUEUE_OUT_OF_ORDER_EXEC_MODE_ENABLE)
      throw std::invalid_argument("CudaSift pyramid requires an in-order queue");
    check_opencl(clGetCommandQueueInfo(shared_queue, CL_QUEUE_DEVICE,
                                       sizeof(device), &device, nullptr),
                 "clGetCommandQueueInfo(device)");
    check_opencl(clGetCommandQueueInfo(shared_queue, CL_QUEUE_CONTEXT,
                                       sizeof(context), &context, nullptr),
                 "clGetCommandQueueInfo(context)");
    check_opencl(clRetainContext(context), "clRetainContext");
    status = clRetainCommandQueue(shared_queue);
    if (status != CL_SUCCESS) {
      clReleaseContext(context);
      check_opencl(status, "clRetainCommandQueue");
    }
    queue = shared_queue;

    const size_t source_length = std::char_traits<char>::length(kKernelSource);
    const char *source_pointer = kKernelSource;
    program = clCreateProgramWithSource(context, 1, &source_pointer,
                                        &source_length, &status);
    if (status != CL_SUCCESS) {
      clReleaseCommandQueue(queue);
      clReleaseContext(context);
      queue = nullptr;
      context = nullptr;
      check_opencl(status, "clCreateProgramWithSource(cudasift)");
    }
    status = clBuildProgram(program, 1, &device, "-cl-std=CL1.2", nullptr,
                            nullptr);
    if (status != CL_SUCCESS) {
      size_t log_size = 0;
      clGetProgramBuildInfo(program, device, CL_PROGRAM_BUILD_LOG, 0, nullptr,
                            &log_size);
      std::vector<char> log(log_size + 1, '\0');
      clGetProgramBuildInfo(program, device, CL_PROGRAM_BUILD_LOG, log_size,
                            log.data(), nullptr);
      clReleaseProgram(program);
      clReleaseCommandQueue(queue);
      clReleaseContext(context);
      program = nullptr;
      queue = nullptr;
      context = nullptr;
      throw std::runtime_error(
          std::string("OpenCL CudaSift kernel build failed: ") + log.data());
    }

    auto make_kernel = [&](const char *name) {
      cl_kernel kernel = clCreateKernel(program, name, &status);
      if (status != CL_SUCCESS) {
        if (scaledown)
          clReleaseKernel(scaledown);
        if (laplace)
          clReleaseKernel(laplace);
        if (lowpass)
          clReleaseKernel(lowpass);
        clReleaseProgram(program);
        clReleaseCommandQueue(queue);
        clReleaseContext(context);
        scaledown = laplace = lowpass = nullptr;
        program = nullptr;
        queue = nullptr;
        context = nullptr;
        check_opencl(status, name);
      }
      return kernel;
    };
    lowpass = make_kernel("cudasift_lowpass");
    laplace = make_kernel("cudasift_laplace_multi");
    scaledown = make_kernel("cudasift_scaledown");
  }

  ~Impl() {
    for (auto &buffer : dog_levels)
      if (buffer.memory)
        clReleaseMemObject(buffer.memory);
    for (auto &buffer : dog_octave_volumes)
      if (buffer.memory)
        clReleaseMemObject(buffer.memory);
    for (auto &buffer : gaussian_levels)
      if (buffer.memory)
        clReleaseMemObject(buffer.memory);
    for (auto &buffer : octave_bases)
      if (buffer.memory)
        clReleaseMemObject(buffer.memory);
    if (dog_volume.memory)
      clReleaseMemObject(dog_volume.memory);
    if (gaussian_volume.memory)
      clReleaseMemObject(gaussian_volume.memory);
    if (scaledown_kernel.memory)
      clReleaseMemObject(scaledown_kernel.memory);
    if (laplace_kernel.memory)
      clReleaseMemObject(laplace_kernel.memory);
    if (lowpass_kernel.memory)
      clReleaseMemObject(lowpass_kernel.memory);
    if (input.memory)
      clReleaseMemObject(input.memory);
    if (scaledown)
      clReleaseKernel(scaledown);
    if (laplace)
      clReleaseKernel(laplace);
    if (lowpass)
      clReleaseKernel(lowpass);
    if (program)
      clReleaseProgram(program);
    if (queue)
      clReleaseCommandQueue(queue);
    if (context)
      clReleaseContext(context);
  }

  std::vector<float> host_laplace;
  std::vector<float> host_lowpass;
  std::vector<float> host_scaledown;

  void ensure_laplace_table(int octave_count) {
    if (cached_octaves == octave_count && cached_init_blur == 0.0f)
      return;
    // prepare_laplace_kernels indexes slots 1..octave_count (one-based), so
    // allocate kMaxOctaves+1 slots for the maximum remaining-octave index.
    host_laplace.assign(static_cast<size_t>(kMaxOctaves + 1) * 12 * 16, 0.0f);
    // Match SYCL ExtractSift: kernels prepared with initBlur=0 after LowPass.
    prepare_laplace_kernels(octave_count, 0.0f, host_laplace.data());
    const size_t bytes = host_laplace.size() * sizeof(float);
    cl_mem buffer = ensure_buffer(laplace_kernel, CL_MEM_READ_ONLY, bytes);
    // Host vector stays alive for the async write (in-order queue).
    check_opencl(clEnqueueWriteBuffer(queue, buffer, CL_FALSE, 0, bytes,
                                      host_laplace.data(), 0, nullptr, nullptr),
                 "upload Laplace kernels");
    cached_octaves = octave_count;
    cached_init_blur = 0.0f;
  }

  void upload_lowpass_kernel(float scale) {
    if (cached_lowpass_scale == scale && lowpass_kernel.memory)
      return;
    host_lowpass.resize(static_cast<size_t>(2 * kLowpassR + 1));
    float sum = 0.0f;
    const float ivar2 = 1.0f / (2.0f * scale * scale);
    for (int j = -kLowpassR; j <= kLowpassR; ++j) {
      host_lowpass[static_cast<size_t>(j + kLowpassR)] =
          std::exp(-(float)j * j * ivar2);
      sum += host_lowpass[static_cast<size_t>(j + kLowpassR)];
    }
    for (float &weight : host_lowpass)
      weight /= sum;
    const size_t bytes = host_lowpass.size() * sizeof(float);
    cl_mem buffer = ensure_buffer(lowpass_kernel, CL_MEM_READ_ONLY, bytes);
    check_opencl(clEnqueueWriteBuffer(queue, buffer, CL_FALSE, 0, bytes,
                                      host_lowpass.data(), 0, nullptr, nullptr),
                 "upload LowPass kernel");
    cached_lowpass_scale = scale;
  }

  void upload_scaledown_kernel(float variance) {
    if (cached_scaledown_variance == variance && scaledown_kernel.memory)
      return;
    host_scaledown.resize(5);
    float sum = 0.0f;
    for (int j = 0; j < 5; ++j) {
      host_scaledown[static_cast<size_t>(j)] =
          std::exp(-(float)(j - 2) * (j - 2) / 2.0f / variance);
      sum += host_scaledown[static_cast<size_t>(j)];
    }
    for (float &weight : host_scaledown)
      weight /= sum;
    const size_t bytes = host_scaledown.size() * sizeof(float);
    cl_mem buffer = ensure_buffer(scaledown_kernel, CL_MEM_READ_ONLY, bytes);
    check_opencl(clEnqueueWriteBuffer(queue, buffer, CL_FALSE, 0, bytes,
                                      host_scaledown.data(), 0, nullptr,
                                      nullptr),
                 "upload ScaleDown kernel");
    cached_scaledown_variance = variance;
  }
};

OpenCLCudaSiftPyramid::OpenCLCudaSiftPyramid(_cl_command_queue *queue)
    : impl_(new Impl(queue)) {}

OpenCLCudaSiftPyramid::~OpenCLCudaSiftPyramid() { delete impl_; }

GaussianDoGPyramid OpenCLCudaSiftPyramid::build(
    const float *image, size_t image_floats, int width, int height,
    int octave_count, int intervals, float base_sigma, float init_blur,
    bool keep_on_device, bool wait_for_completion, bool assume_finite) {
  if (!impl_)
    throw std::logic_error("CudaSift pyramid is not initialized");
  if (width <= 0 || height <= 0 || octave_count <= 0 ||
      octave_count > kMaxOctaves || intervals != kNumScales ||
      !std::isfinite(base_sigma) || base_sigma < 0.1f || base_sigma > 16.0f ||
      !std::isfinite(init_blur) || init_blur < 0.0f)
    throw std::invalid_argument("Invalid CudaSift pyramid parameters");
  if (!image || image_floats != static_cast<size_t>(width) * height)
    throw std::invalid_argument("Image buffer size does not match dimensions");
  if (!assume_finite) {
    for (size_t i = 0; i < image_floats; ++i) {
      if (!std::isfinite(image[i]))
        throw std::invalid_argument("Pyramid input must contain finite values");
    }
  }

  auto &impl = *impl_;
  const int gaussian_per_octave = intervals + 3;
  const int dog_per_octave = intervals + 2; // NUM_SCALES + 2 == LAPLACE_S - 1
  const float scale_step = std::pow(2.0f, 1.0f / intervals);

  GaussianDoGPyramid result;
  result.gaussian.resize(static_cast<size_t>(octave_count) * gaussian_per_octave);
  result.differences.resize(static_cast<size_t>(octave_count) * dog_per_octave);
  if (keep_on_device) {
    result.device_gaussian.resize(result.gaussian.size());
    result.device_differences.resize(result.differences.size());
  }

  // Metadata (device buffers filled below).
  int meta_w = width;
  int meta_h = height;
  for (int octave = 0; octave < octave_count; ++octave) {
    for (int scale = 0; scale < gaussian_per_octave; ++scale) {
      const size_t index =
          static_cast<size_t>(octave) * gaussian_per_octave + scale;
      const float sigma =
          base_sigma * std::pow(scale_step, static_cast<float>(scale));
      result.gaussian[index] = {octave, scale, meta_w, meta_h, sigma, {}};
      if (scale > 0) {
        const size_t dog_index =
            static_cast<size_t>(octave) * dog_per_octave + (scale - 1);
        const float prev =
            base_sigma * std::pow(scale_step, static_cast<float>(scale - 1));
        result.differences[dog_index] = {
            octave, scale - 1, meta_w, meta_h, std::sqrt(prev * sigma), {}};
      }
    }
    meta_w = meta_w / 2 + meta_w % 2;
    meta_h = meta_h / 2 + meta_h % 2;
  }

  cl_uint alignment_bits = 0;
  check_opencl(clGetDeviceInfo(impl.device, CL_DEVICE_MEM_BASE_ADDR_ALIGN,
                               sizeof(alignment_bits), &alignment_bits, nullptr),
               "CudaSift buffer alignment");
  const size_t alignment_bytes =
      std::max<size_t>(1, (static_cast<size_t>(alignment_bits) + 7) / 8);

  // Pack one base plane per octave; alias every Gaussian group in the octave
  // to that plane via overlapping sub-buffers.
  std::vector<size_t> octave_offsets(static_cast<size_t>(octave_count));
  std::vector<size_t> octave_bytes(static_cast<size_t>(octave_count));
  size_t packed_gaussian = 0;
  for (int octave = 0; octave < octave_count; ++octave) {
    const auto &level =
        result.gaussian[static_cast<size_t>(octave) * gaussian_per_octave];
    const size_t bytes =
        static_cast<size_t>(level.width) * level.height * sizeof(float);
    octave_bytes[octave] = bytes;
    octave_offsets[octave] = packed_gaussian;
    packed_gaussian += bytes;
    const size_t pad =
        (alignment_bytes - packed_gaussian % alignment_bytes) % alignment_bytes;
    packed_gaussian += pad;
  }

  // Rebuild Gaussian sub-buffers when layout changes.
  if (impl.gaussian_plane_bytes != octave_bytes) {
    for (auto &buffer : impl.gaussian_levels) {
      if (buffer.memory)
        clReleaseMemObject(buffer.memory);
      buffer = {};
    }
    for (auto &buffer : impl.octave_bases) {
      if (buffer.memory)
        clReleaseMemObject(buffer.memory);
      buffer = {};
    }
    cl_mem volume =
        impl.ensure_buffer(impl.gaussian_volume, CL_MEM_READ_WRITE, packed_gaussian);
    impl.gaussian_levels.resize(result.gaussian.size());
    impl.octave_bases.resize(static_cast<size_t>(octave_count));
    for (int octave = 0; octave < octave_count; ++octave) {
      cl_buffer_region region{octave_offsets[octave], octave_bytes[octave]};
      cl_int status = CL_SUCCESS;
      cl_mem base = clCreateSubBuffer(volume, CL_MEM_READ_WRITE,
                                      CL_BUFFER_CREATE_TYPE_REGION, &region,
                                      &status);
      check_opencl(status, "clCreateSubBuffer(octave base)");
      impl.octave_bases[octave] = {base, octave_bytes[octave]};
      for (int scale = 0; scale < gaussian_per_octave; ++scale) {
        const size_t index =
            static_cast<size_t>(octave) * gaussian_per_octave + scale;
        cl_mem level = clCreateSubBuffer(volume, CL_MEM_READ_WRITE,
                                         CL_BUFFER_CREATE_TYPE_REGION, &region,
                                         &status);
        check_opencl(status, "clCreateSubBuffer(gaussian alias)");
        impl.gaussian_levels[index] = {level, octave_bytes[octave]};
      }
    }
    impl.gaussian_plane_bytes = octave_bytes;
  }

  // Pack DoG planes: per-octave contiguous volume of dog_per_octave planes.
  size_t packed_dog = 0;
  std::vector<size_t> dog_octave_offsets(static_cast<size_t>(octave_count));
  std::vector<size_t> dog_octave_plane(static_cast<size_t>(octave_count));
  for (int octave = 0; octave < octave_count; ++octave) {
    const auto &level =
        result.differences[static_cast<size_t>(octave) * dog_per_octave];
    const size_t plane =
        static_cast<size_t>(level.width) * level.height * sizeof(float);
    dog_octave_plane[octave] = plane;
    dog_octave_offsets[octave] = packed_dog;
    packed_dog += plane * static_cast<size_t>(dog_per_octave);
    const size_t pad =
        (alignment_bytes - packed_dog % alignment_bytes) % alignment_bytes;
    packed_dog += pad;
  }
  // Per-scale sub-buffers require plane bytes to be a multiple of the device
  // alignment; otherwise scale≥1 origins hit CL_MISALIGNED_SUB_BUFFER_OFFSET.
  // Laplace still writes a tightly packed octave volume; unaligned planes use
  // independent level buffers and are copied out after Laplace (classic path).
  std::vector<char> dog_plane_copy(static_cast<size_t>(octave_count), 0);
  if (impl.dog_plane_bytes != dog_octave_plane) {
    for (auto &buffer : impl.dog_levels) {
      if (buffer.memory)
        clReleaseMemObject(buffer.memory);
      buffer = {};
    }
    for (auto &buffer : impl.dog_octave_volumes) {
      if (buffer.memory)
        clReleaseMemObject(buffer.memory);
      buffer = {};
    }
    cl_mem volume =
        impl.ensure_buffer(impl.dog_volume, CL_MEM_READ_WRITE, packed_dog);
    impl.dog_levels.resize(result.differences.size());
    impl.dog_octave_volumes.resize(static_cast<size_t>(octave_count));
    for (int octave = 0; octave < octave_count; ++octave) {
      const size_t plane = dog_octave_plane[octave];
      const size_t octave_bytes = plane * static_cast<size_t>(dog_per_octave);
      cl_buffer_region octave_region{dog_octave_offsets[octave], octave_bytes};
      cl_int status = CL_SUCCESS;
      cl_mem octave_volume = clCreateSubBuffer(
          volume, CL_MEM_READ_WRITE, CL_BUFFER_CREATE_TYPE_REGION,
          &octave_region, &status);
      check_opencl(status, "clCreateSubBuffer(DoG octave)");
      impl.dog_octave_volumes[octave] = {octave_volume, octave_bytes};
      const bool planes_aligned = (plane % alignment_bytes) == 0;
      dog_plane_copy[static_cast<size_t>(octave)] = planes_aligned ? 0 : 1;
      for (int scale = 0; scale < dog_per_octave; ++scale) {
        const size_t index =
            static_cast<size_t>(octave) * dog_per_octave + scale;
        if (planes_aligned) {
          cl_buffer_region region{dog_octave_offsets[octave] + scale * plane,
                                  plane};
          cl_mem level = clCreateSubBuffer(volume, CL_MEM_READ_WRITE,
                                           CL_BUFFER_CREATE_TYPE_REGION, &region,
                                           &status);
          check_opencl(status, "clCreateSubBuffer(DoG level)");
          impl.dog_levels[index] = {level, plane};
        } else {
          cl_mem level =
              impl.ensure_buffer(impl.dog_levels[index], CL_MEM_READ_WRITE, plane);
          (void)level;
        }
      }
    }
    impl.dog_plane_bytes = dog_octave_plane;
  } else {
    for (int octave = 0; octave < octave_count; ++octave) {
      const size_t plane = dog_octave_plane[octave];
      dog_plane_copy[static_cast<size_t>(octave)] =
          (plane % alignment_bytes) == 0 ? 0 : 1;
    }
  }

  if (keep_on_device) {
    for (size_t i = 0; i < result.gaussian.size(); ++i)
      result.device_gaussian[i] = impl.gaussian_levels[i].memory;
    for (size_t i = 0; i < result.differences.size(); ++i)
      result.device_differences[i] = impl.dog_levels[i].memory;
  } else {
    for (auto &level : result.gaussian)
      level.pixels.resize(static_cast<size_t>(level.width) * level.height);
    for (auto &level : result.differences)
      level.pixels.resize(static_cast<size_t>(level.width) * level.height);
  }

  const size_t image_bytes = image_floats * sizeof(float);
  cl_mem input = impl.ensure_buffer(impl.input, CL_MEM_READ_ONLY, image_bytes);
  check_opencl(clEnqueueWriteBuffer(impl.queue, input, CL_FALSE, 0, image_bytes,
                                    image, 0, nullptr, nullptr),
               "clEnqueueWriteBuffer(cudasift input)");

  const float lowpass_scale = std::max(init_blur, 0.001f);
  impl.upload_lowpass_kernel(lowpass_scale);
  impl.ensure_laplace_table(octave_count);
  impl.upload_scaledown_kernel(0.5f);

  // LowPass → octave 0 base.
  {
    cl_mem dst = impl.octave_bases[0].memory;
    cl_mem weights = impl.lowpass_kernel.memory;
    check_opencl(clSetKernelArg(impl.lowpass, 0, sizeof(input), &input),
                 "lowpass src");
    check_opencl(clSetKernelArg(impl.lowpass, 1, sizeof(dst), &dst),
                 "lowpass dst");
    check_opencl(clSetKernelArg(impl.lowpass, 2, sizeof(weights), &weights),
                 "lowpass kernel");
    check_opencl(clSetKernelArg(impl.lowpass, 3, sizeof(width), &width),
                 "lowpass width");
    check_opencl(clSetKernelArg(impl.lowpass, 4, sizeof(height), &height),
                 "lowpass height");
    const size_t local[2] = {16, 16};
    const size_t global[2] = {
        (static_cast<size_t>(width) + 15) / 16 * 16,
        (static_cast<size_t>(height) + 15) / 16 * 16};
    check_opencl(clEnqueueNDRangeKernel(impl.queue, impl.lowpass, 2, nullptr,
                                        global, local, 0, nullptr, nullptr),
                 "lowpass launch");
  }

  int cur_w = width;
  int cur_h = height;
  for (int octave = 0; octave < octave_count; ++octave) {
    cl_mem base = impl.octave_bases[octave].memory;
    // Octave-spanning DoG volume: Laplace writes all (LAPLACE_S-1) planes.
    cl_mem dog_octave = impl.dog_octave_volumes[octave].memory;
    // SYCL indexes Laplace kernels by remaining-octave count (finest = N).
    const int octave_slot = octave_count - octave;
    cl_mem laplace_table = impl.laplace_kernel.memory;
    const size_t local_bytes =
        static_cast<size_t>(kLaplaceW + 2 * kLaplaceR) * kLaplaceS *
        sizeof(float);
    check_opencl(clSetKernelArg(impl.laplace, 0, sizeof(base), &base),
                 "laplace image");
    check_opencl(
        clSetKernelArg(impl.laplace, 1, sizeof(dog_octave), &dog_octave),
        "laplace result");
    check_opencl(
        clSetKernelArg(impl.laplace, 2, sizeof(laplace_table), &laplace_table),
        "laplace kernel table");
    check_opencl(clSetKernelArg(impl.laplace, 3, local_bytes, nullptr),
                 "laplace local");
    check_opencl(clSetKernelArg(impl.laplace, 4, sizeof(cur_w), &cur_w),
                 "laplace width");
    check_opencl(clSetKernelArg(impl.laplace, 5, sizeof(cur_h), &cur_h),
                 "laplace height");
    check_opencl(
        clSetKernelArg(impl.laplace, 6, sizeof(octave_slot), &octave_slot),
        "laplace octave");
    const size_t threads = static_cast<size_t>(kLaplaceW + 2 * kLaplaceR);
    const size_t blocks_x =
        (static_cast<size_t>(cur_w) + kLaplaceW - 1) / kLaplaceW;
    const size_t global[2] = {blocks_x * threads, static_cast<size_t>(cur_h)};
    const size_t local[2] = {threads, 1};
    check_opencl(clEnqueueNDRangeKernel(impl.queue, impl.laplace, 2, nullptr,
                                        global, local, 0, nullptr, nullptr),
                 "laplace launch");

    if (octave + 1 < octave_count) {
      const int next_w =
          result.gaussian[static_cast<size_t>(octave + 1) * gaussian_per_octave]
              .width;
      const int next_h =
          result.gaussian[static_cast<size_t>(octave + 1) * gaussian_per_octave]
              .height;
      cl_mem next = impl.octave_bases[octave + 1].memory;
      cl_mem weights = impl.scaledown_kernel.memory;
      check_opencl(clSetKernelArg(impl.scaledown, 0, sizeof(base), &base),
                   "scaledown src");
      check_opencl(clSetKernelArg(impl.scaledown, 1, sizeof(next), &next),
                   "scaledown dst");
      check_opencl(clSetKernelArg(impl.scaledown, 2, sizeof(weights), &weights),
                   "scaledown kernel");
      check_opencl(clSetKernelArg(impl.scaledown, 3, sizeof(cur_w), &cur_w),
                   "scaledown width");
      check_opencl(clSetKernelArg(impl.scaledown, 4, sizeof(cur_h), &cur_h),
                   "scaledown height");
      check_opencl(clSetKernelArg(impl.scaledown, 5, sizeof(next_w), &next_w),
                   "scaledown out_w");
      check_opencl(clSetKernelArg(impl.scaledown, 6, sizeof(next_h), &next_h),
                   "scaledown out_h");
      const size_t global_sd[2] = {static_cast<size_t>(next_w),
                                   static_cast<size_t>(next_h)};
      check_opencl(clEnqueueNDRangeKernel(impl.queue, impl.scaledown, 2, nullptr,
                                          global_sd, nullptr, 0, nullptr,
                                          nullptr),
                   "scaledown launch");
      cur_w = next_w;
      cur_h = next_h;
    }
  }

  // Unaligned DoG planes live in independent buffers; copy out of the packed
  // Laplace octave volume so detection sub-views stay valid.
  for (int octave = 0; octave < octave_count; ++octave) {
    if (!dog_plane_copy[static_cast<size_t>(octave)])
      continue;
    const size_t plane = dog_octave_plane[octave];
    cl_mem octave_volume = impl.dog_octave_volumes[octave].memory;
    for (int scale = 0; scale < dog_per_octave; ++scale) {
      const size_t index =
          static_cast<size_t>(octave) * dog_per_octave + scale;
      check_opencl(
          clEnqueueCopyBuffer(impl.queue, octave_volume,
                              impl.dog_levels[index].memory, scale * plane, 0,
                              plane, 0, nullptr, nullptr),
          "copy unaligned DoG plane");
    }
  }

  if (!keep_on_device) {
    for (size_t i = 0; i < result.gaussian.size(); ++i) {
      auto &pixels = result.gaussian[i].pixels;
      check_opencl(clEnqueueReadBuffer(impl.queue, impl.gaussian_levels[i].memory,
                                       CL_FALSE, 0, pixels.size() * sizeof(float),
                                       pixels.data(), 0, nullptr, nullptr),
                   "read gaussian");
    }
    for (size_t i = 0; i < result.differences.size(); ++i) {
      auto &pixels = result.differences[i].pixels;
      check_opencl(clEnqueueReadBuffer(impl.queue, impl.dog_levels[i].memory,
                                       CL_FALSE, 0, pixels.size() * sizeof(float),
                                       pixels.data(), 0, nullptr, nullptr),
                   "read dog");
    }
  }

  if (wait_for_completion || !keep_on_device)
    check_opencl(clFinish(impl.queue), "clFinish(cudasift pyramid)");
  return result;
}

} // namespace sift_extractor::detail

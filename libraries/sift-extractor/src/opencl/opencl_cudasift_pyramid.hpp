// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "opencl_gaussian_pyramid.hpp"

#include <cstddef>

struct _cl_command_queue;

namespace sift_extractor::detail {

// CudaSift / SYCL-style scale space: one LowPass base per octave, then
// LaplaceMulti produces all DoG planes from that base. Orientation and
// descriptors use the octave base (aliased into every Gaussian group).
class OpenCLCudaSiftPyramid {
public:
  OpenCLCudaSiftPyramid() = default;
  explicit OpenCLCudaSiftPyramid(_cl_command_queue *queue);
  ~OpenCLCudaSiftPyramid();

  OpenCLCudaSiftPyramid(const OpenCLCudaSiftPyramid &) = delete;
  OpenCLCudaSiftPyramid &operator=(const OpenCLCudaSiftPyramid &) = delete;
  OpenCLCudaSiftPyramid(OpenCLCudaSiftPyramid &&) = delete;
  OpenCLCudaSiftPyramid &operator=(OpenCLCudaSiftPyramid &&) = delete;

  // NUM_SCALES is fixed at 5 (matches syclSiftD.h). intervals must equal 5.
  // init_blur mirrors SYCL ExtractSift's LowPass argument (ladder uses 1.0).
  GaussianDoGPyramid build(const float *image, std::size_t image_floats,
                           int width, int height, int octave_count,
                           int intervals, float base_sigma, float init_blur,
                           bool keep_on_device = false,
                           bool wait_for_completion = true,
                           bool assume_finite = false);

private:
  struct Impl;
  Impl *impl_ = nullptr;
};

} // namespace sift_extractor::detail

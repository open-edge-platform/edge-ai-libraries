// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
#include "sift_extractor/opencl_extractor.hpp"

#include "opencl_extrema.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>
#include <vector>

namespace sift_extractor {

struct OpenCLExtractor::Impl {
  detail::OpenCLDoGExtrema detector;
};

OpenCLExtractor::OpenCLExtractor() : impl_(std::make_unique<Impl>()) {}
OpenCLExtractor::~OpenCLExtractor() = default;

std::vector<SiftFeature> OpenCLExtractor::extract(const float *pixels, int width,
    int height, std::size_t element_count, OpenCLExtractorOptions options,
    std::size_t row_stride) {
  if (width < 32 || width > 3840 || height < 32 || height > 2160 ||
      options.octaves < 1 || options.octaves > 6 ||
      options.intervals < 1 || options.intervals > 32 ||
      !std::isfinite(options.base_sigma) || options.base_sigma < 0.1f ||
      options.base_sigma > 16.0f || !std::isfinite(options.contrast_threshold) ||
      options.contrast_threshold < 0.0f || !std::isfinite(options.edge_limit) ||
      options.edge_limit <= 0.0f || options.max_features < 0 ||
      !std::isfinite(options.init_blur) || options.init_blur < 0.0f)
    throw std::invalid_argument("Invalid OpenCL extractor dimensions or options");
  if (options.cudasift_scale_space && options.intervals != 5)
    throw std::invalid_argument(
        "OpenCL cudasift_scale_space requires intervals == 5");
  if (!options.materialize_descriptors && options.max_features > 0)
    throw std::invalid_argument(
        "OpenCL materialize_descriptors=false requires max_features == 0 "
        "(capped resident descriptors are not retained on-device)");
  if (!row_stride) row_stride = static_cast<std::size_t>(width);
  const auto width_u = static_cast<std::size_t>(width);
  const auto rows_before_last = static_cast<std::size_t>(height - 1);
  if (!pixels || row_stride < width_u ||
      row_stride > (std::numeric_limits<std::size_t>::max() - width_u) / rows_before_last ||
      element_count < rows_before_last * row_stride + width_u)
    throw std::invalid_argument("Invalid OpenCL extractor input buffer or stride");

  const std::size_t pixel_count = width_u * static_cast<std::size_t>(height);
  std::vector<float> packed;
  const float *image = nullptr;
  std::size_t image_floats = 0;
  if (row_stride == width_u) {
    // Contiguous (ladder/samples): validate once and upload from the caller
    // buffer — no intermediate host copy. Caller must keep pixels alive for
    // the duration of this call (async device write is ordered on the queue).
    if (!std::all_of(pixels, pixels + pixel_count,
                     [](float value) { return std::isfinite(value); }))
      throw std::invalid_argument("OpenCL extractor input must be finite");
    image = pixels;
    image_floats = pixel_count;
  } else {
    packed.resize(pixel_count);
    for (int row = 0; row < height; ++row) {
      const float *source = pixels + static_cast<std::size_t>(row) * row_stride;
      if (!std::all_of(source, source + width,
                       [](float value) { return std::isfinite(value); }))
        throw std::invalid_argument("OpenCL extractor input must be finite");
      std::copy_n(source, width_u,
                  packed.begin() + static_cast<std::size_t>(row) * width_u);
    }
    image = packed.data();
    image_floats = packed.size();
  }

  const auto native = impl_->detector.extract_image(
      image, image_floats, width, height, options.octaves, options.intervals,
      options.base_sigma, options.contrast_threshold, options.edge_limit,
      options.max_features, /*assume_finite=*/true,
      options.materialize_descriptors, options.cudasift_scale_space,
      options.init_blur);
  std::vector<SiftFeature> features(native.size());
  for (std::size_t i = 0; i < native.size(); ++i) {
    const auto &feature = native[i];
    auto &out = features[i];
    out.x = feature.point.keypoint.image_x;
    out.y = feature.point.keypoint.image_y;
    out.scale = feature.point.keypoint.image_sigma;
    out.orientation_degrees = feature.point.orientation_degrees;
    out.response = feature.point.keypoint.local.response;
    out.descriptor = feature.descriptor;
  }
  return features;
}

bool OpenCLExtractor::has_resident_match() const {
  return impl_->detector.has_resident_match();
}

std::vector<SiftMatchResult> OpenCLExtractor::match_last_self() {
  const auto native = impl_->detector.match_last_self();
  std::vector<SiftMatchResult> results(native.size());
  for (std::size_t i = 0; i < native.size(); ++i) {
    results[i].match = native[i].match;
    results[i].score = native[i].score;
    results[i].ambiguity = native[i].ambiguity;
    results[i].match_x = native[i].match_x;
    results[i].match_y = native[i].match_y;
  }
  return results;
}

} // namespace sift_extractor

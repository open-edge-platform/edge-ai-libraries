// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "sift_extractor/features.hpp"
#include "sift_extractor/opencl_matcher.hpp"

#include <cstddef>
#include <memory>
#include <vector>

namespace sift_extractor {

// Public OpenCL owning extractor. Parameter defaults follow the diagnostic
// validate_sift_pair OpenCL path and are NOT equivalent to SyclExtractorOptions.
struct OpenCLExtractorOptions {
  // Structural defaults match OpenCV SIFT::create(): nOctaveLayers=3,
  // contrastThreshold=0.04, edgeThreshold=10, sigma=1.6. Classic DoG uses the
  // same contrast units as OpenCV; cudasift_scale_space uses CudaSift-scaled
  // contrast (set explicitly, e.g. ~1.87 for OpenCV-default density at 1080p).
  int octaves = 4;
  int intervals = 3;
  float base_sigma = 1.6f;
  float contrast_threshold = 0.04f;
  float edge_limit = 10.0f;
  int max_features = 0;
  // When false, GPU descriptors stay device-resident for match_last_self() and
  // returned SiftFeature::descriptor values are left zero. Keypoint geometry
  // (x/y, scale, orientation) is still filled so match_last_self() match_x/
  // match_y and host positions stay valid. Requires max_features == 0.
  // Use for extract→match pipeline timing that mirrors SYCL device-resident
  // MatchSiftData.
  bool materialize_descriptors = true;
  // CudaSift/SYCL-style LowPass + LaplaceMulti scale space. Requires
  // intervals == 5 (NUM_SCALES). init_blur feeds LowPass (SYCL ladder uses 1.0).
  bool cudasift_scale_space = false;
  float init_blur = 1.0f;
};

class OpenCLExtractor {
public:
  OpenCLExtractor();
  ~OpenCLExtractor();
  OpenCLExtractor(const OpenCLExtractor &) = delete;
  OpenCLExtractor &operator=(const OpenCLExtractor &) = delete;
  OpenCLExtractor(OpenCLExtractor &&) = delete;
  OpenCLExtractor &operator=(OpenCLExtractor &&) = delete;

  // Grayscale FP32 pixels, tightly packed by default. Width/height may change
  // between calls. Returns the same public SiftFeature records as SyclExtractor.
  std::vector<SiftFeature> extract(const float *pixels, int width, int height,
                                   std::size_t element_count,
                                   OpenCLExtractorOptions options = {},
                                   std::size_t row_stride = 0);

  // Self-match on descriptors retained from the last extract (same OpenCL
  // context/queue). Prefer this over OpenCLMatcher for extract→match timing.
  bool has_resident_match() const;
  std::vector<SiftMatchResult> match_last_self();

private:
  struct Impl;
  std::unique_ptr<Impl> impl_;
};

} // namespace sift_extractor

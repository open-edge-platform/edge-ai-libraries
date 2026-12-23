// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
#include "sift_extractor/opencl_extractor.hpp"

#include <cmath>
#include <cstdio>
#include <stdexcept>
#include <vector>

namespace {

bool Check(bool condition, const char *message) {
  std::printf("%s: %s\n", condition ? "PASS" : "FAIL", message);
  return condition;
}

std::vector<float> MakeTexturedImage(int width, int height) {
  std::vector<float> image(static_cast<std::size_t>(width) * height, 0.0f);
  for (int y = 0; y < height; ++y) {
    for (int x = 0; x < width; ++x) {
      const float dx = static_cast<float>(x - 40);
      const float dy = static_cast<float>(y - 40);
      image[static_cast<std::size_t>(y) * width + static_cast<std::size_t>(x)] =
          128.0f + 80.0f * std::exp(-(dx * dx + dy * dy) / 80.0f) +
          40.0f * std::exp(-((x - 90) * (x - 90) + (y - 90) * (y - 90)) / 60.0f);
    }
  }
  return image;
}

bool RunResidentCase(const char *label, sift_extractor::OpenCLExtractorOptions options,
                     const std::vector<float> &image, int width, int height) {
  using sift_extractor::OpenCLExtractor;
  std::printf("--- %s ---\n", label);
  OpenCLExtractor extractor;
  const auto features =
      extractor.extract(image.data(), width, height, image.size(), options);
  bool passed = Check(!features.empty(), "extract produced features");
  if (features.empty())
    return false;

  int nonzero_xy = 0;
  int nonzero_desc = 0;
  for (const auto &feature : features) {
    if (std::fabs(feature.x) > 1e-3f || std::fabs(feature.y) > 1e-3f)
      ++nonzero_xy;
    for (float value : feature.descriptor) {
      if (std::fabs(value) > 1e-6f) {
        ++nonzero_desc;
        break;
      }
    }
  }
  passed &= Check(nonzero_xy > 0, "host keypoints have non-zero image_x/y");
  if (options.materialize_descriptors)
    passed &= Check(nonzero_desc > 0, "materialized descriptors are non-zero");
  else
    passed &= Check(nonzero_desc == 0,
                    "resident path leaves host descriptors zero");

  passed &= Check(extractor.has_resident_match(), "extract retained resident match");
  const auto matches = extractor.match_last_self();
  passed &= Check(matches.size() == features.size(),
                  "resident self-match returns one result per feature");
  if (!matches.empty()) {
    int identity = 0;
    int nonzero_match_xy = 0;
    for (std::size_t i = 0; i < matches.size(); ++i) {
      if (matches[i].match == static_cast<int>(i))
        ++identity;
      if (std::fabs(matches[i].match_x) > 1e-3f ||
          std::fabs(matches[i].match_y) > 1e-3f)
        ++nonzero_match_xy;
    }
    passed &= Check(identity > 0, "resident self-match finds some identity pairs");
    passed &= Check(std::isfinite(matches.front().score),
                    "resident self-match scores are finite");
    passed &= Check(nonzero_match_xy > 0,
                    "resident self-match match_x/match_y are non-zero");
  }
  const auto again = extractor.match_last_self();
  passed &= Check(again.size() == matches.size(),
                  "repeated resident self-match stays available");
  return passed;
}

} // namespace

int main() {
  using sift_extractor::OpenCLExtractorOptions;

  constexpr int width = 128;
  constexpr int height = 128;
  const auto image = MakeTexturedImage(width, height);

  OpenCLExtractorOptions classic;
  classic.octaves = 2;
  classic.intervals = 3;
  classic.base_sigma = 1.6f;
  classic.contrast_threshold = 0.5f;
  classic.edge_limit = 10.0f;
  classic.max_features = 0;
  classic.materialize_descriptors = true;
  classic.cudasift_scale_space = false;

  OpenCLExtractorOptions classic_resident = classic;
  classic_resident.materialize_descriptors = false;

  OpenCLExtractorOptions cudasift;
  cudasift.octaves = 3;
  cudasift.intervals = 5;
  cudasift.base_sigma = 1.6f;
  cudasift.contrast_threshold = 1.2f;
  cudasift.edge_limit = 10.0f;
  cudasift.max_features = 0;
  cudasift.materialize_descriptors = true;
  cudasift.cudasift_scale_space = true;
  cudasift.init_blur = 1.0f;

  OpenCLExtractorOptions cudasift_resident = cudasift;
  cudasift_resident.materialize_descriptors = false;

  bool passed = true;
  try {
    passed &= RunResidentCase("classic materialized", classic, image, width, height);
    passed &=
        RunResidentCase("classic resident (no host desc)", classic_resident, image,
                        width, height);
    passed &= RunResidentCase("cudasift materialized", cudasift, image, width, height);
    passed &= RunResidentCase("cudasift resident (ladder path)", cudasift_resident,
                              image, width, height);
  } catch (const std::exception &error) {
    std::fprintf(stderr, "OpenCL resident match test failed: %s\n", error.what());
    return 1;
  }
  return passed ? 0 : 1;
}

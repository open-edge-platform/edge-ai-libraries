// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
//
// Resolution-ladder + matched feature-density benchmarks for OpenCV CPU SIFT,
// Intel OpenCL extract, and SYCL extract+match. Resolution tables use ladder
// defaults. Matched scaling: OpenCV contrastThreshold sets target n; OpenCL/
// SYCL contrast is calibrated per octave so extract/match compare at matched
// feature counts (Ext ms/kfeat, Match ns/pair). Side-by-side @ SXGA/1080p is
// the cross-backend detail view.

#include "sift_extractor/opencl_extractor.hpp"
#include "sift_extractor/opencl_matcher.hpp"
#include "syclSift.h"

#include <opencv2/core.hpp>
#include <opencv2/features2d.hpp>
#include <opencv2/imgcodecs.hpp>
#include <opencv2/imgproc.hpp>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <numeric>
#include <sstream>
#include <string>
#include <sys/wait.h>
#include <unistd.h>
#include <vector>

namespace {

struct Row {
  std::string label;   // resolution or sweep key (for tables)
  std::string backend; // opencv / opencl / sycl
  int width = 0;
  int height = 0;
  int features = 0;
  double upload_ms = 0.0;
  double extract_ms = 0.0;
  double match_ms = -1.0; // <0 means N/A
  bool ok = true;
  std::string error;
};

class SilenceStdout {
public:
  SilenceStdout() {
    fflush(stdout);
    saved_ = dup(STDOUT_FILENO);
    const int devnull = open("/dev/null", O_WRONLY);
    if (saved_ >= 0 && devnull >= 0) {
      dup2(devnull, STDOUT_FILENO);
      close(devnull);
    } else if (devnull >= 0) {
      close(devnull);
    }
  }
  ~SilenceStdout() {
    fflush(stdout);
    if (saved_ >= 0) {
      dup2(saved_, STDOUT_FILENO);
      close(saved_);
    }
  }
  SilenceStdout(const SilenceStdout &) = delete;
  SilenceStdout &operator=(const SilenceStdout &) = delete;

private:
  int saved_ = -1;
};

double median(std::vector<double> values) {
  if (values.empty())
    return 0.0;
  std::sort(values.begin(), values.end());
  const auto n = values.size();
  if (n % 2 == 1)
    return values[n / 2];
  return 0.5 * (values[n / 2 - 1] + values[n / 2]);
}

double total_ms(const Row &row) {
  double total = row.upload_ms + row.extract_ms;
  if (row.match_ms >= 0.0)
    total += row.match_ms;
  return total;
}

cv::Mat load_gray(const std::string &path) {
  cv::Mat image = cv::imread(path, cv::IMREAD_GRAYSCALE);
  if (image.empty())
    throw std::runtime_error("failed to load image: " + path);
  return image;
}

cv::Mat resize_f32(const cv::Mat &src, int width, int height) {
  cv::Mat resized, f32;
  cv::resize(src, resized, cv::Size(width, height));
  resized.convertTo(f32, CV_32FC1);
  return f32;
}

std::vector<float> mat_to_vector(const cv::Mat &f32) {
  std::vector<float> pixels(static_cast<std::size_t>(f32.cols) * f32.rows);
  if (f32.isContinuous()) {
    std::memcpy(pixels.data(), f32.ptr<float>(), pixels.size() * sizeof(float));
  } else {
    for (int y = 0; y < f32.rows; ++y)
      std::memcpy(pixels.data() + static_cast<std::size_t>(y) * f32.cols,
                  f32.ptr<float>(y), static_cast<std::size_t>(f32.cols) * sizeof(float));
  }
  return pixels;
}

Row bench_opencv(const cv::Mat &src, int width, int height, int octaves,
                 double contrast, int warmup, int runs) {
  Row row;
  row.backend = "opencv";
  row.width = width;
  row.height = height;
  try {
    cv::Mat gray_u8;
    cv::Mat f32 = resize_f32(src, width, height);
    f32.convertTo(gray_u8, CV_8U);
    // OpenCV nOctaveLayers is intervals; octave count is automatic from size.
    // Use 5 layers to match CudaSift/SYCL NUM_SCALES and OpenCL cudasift path.
    // Keep contrastThreshold as OpenCV's native knob (not SYCL thresh scale).
    (void)octaves;
    auto sift = cv::SIFT::create(0, 5, contrast, 10.0, 1.6);

    for (int i = 0; i < warmup; ++i) {
      std::vector<cv::KeyPoint> kps;
      cv::Mat desc;
      sift->detectAndCompute(gray_u8, cv::noArray(), kps, desc);
    }

    std::vector<double> extract_times;
    std::vector<cv::KeyPoint> keypoints;
    cv::Mat descriptors;
    for (int i = 0; i < runs; ++i) {
      keypoints.clear();
      descriptors.release();
      const auto start = std::chrono::steady_clock::now();
      sift->detectAndCompute(gray_u8, cv::noArray(), keypoints, descriptors);
      const auto end = std::chrono::steady_clock::now();
      extract_times.push_back(
          std::chrono::duration<double, std::milli>(end - start).count());
    }
    row.extract_ms = median(extract_times);
    row.features = static_cast<int>(keypoints.size());
    row.upload_ms = 0.0; // host path; no device upload

    if (row.features > 10 && !descriptors.empty()) {
      cv::BFMatcher matcher(cv::NORM_L2);
      std::vector<double> match_times;
      for (int i = 0; i < runs; ++i) {
        std::vector<std::vector<cv::DMatch>> knn;
        const auto start = std::chrono::steady_clock::now();
        matcher.knnMatch(descriptors, descriptors, knn, 2);
        const auto end = std::chrono::steady_clock::now();
        match_times.push_back(
            std::chrono::duration<double, std::milli>(end - start).count());
      }
      row.match_ms = median(match_times);
    } else {
      row.match_ms = -1.0;
    }
  } catch (const std::exception &error) {
    row.ok = false;
    row.error = error.what();
  }
  return row;
}

Row bench_opencl(const cv::Mat &src, int width, int height, int octaves,
                 float contrast, int warmup, int runs) {
  Row row;
  row.backend = "opencl";
  row.width = width;
  row.height = height;
  try {
    cv::Mat f32 = resize_f32(src, width, height);
    auto pixels = mat_to_vector(f32);
    sift_extractor::OpenCLExtractor extractor;
    sift_extractor::OpenCLExtractorOptions options;
    options.octaves = octaves;
    // CudaSift/SYCL NUM_SCALES=5 LowPass+LaplaceMulti path.
    options.intervals = 5;
    options.base_sigma = 1.6f;
    options.contrast_threshold = contrast;
    options.edge_limit = 10.0f;
    options.max_features = 0;
    // Ladder Match uses match_last_self(); skip host descriptor materialization
    // so extract timing matches the device-resident SYCL extract path.
    options.materialize_descriptors = false;
    options.cudasift_scale_space = true;
    options.init_blur = 1.0f;

    std::vector<sift_extractor::SiftFeature> features;
    for (int i = 0; i < warmup; ++i) {
      features = extractor.extract(pixels.data(), width, height, pixels.size(),
                                   options);
    }

    std::vector<double> extract_times;
    for (int i = 0; i < runs; ++i) {
      const auto start = std::chrono::steady_clock::now();
      features = extractor.extract(pixels.data(), width, height, pixels.size(),
                                   options);
      const auto end = std::chrono::steady_clock::now();
      extract_times.push_back(
          std::chrono::duration<double, std::milli>(end - start).count());
    }
    row.extract_ms = median(extract_times);
    row.features = static_cast<int>(features.size());
    row.upload_ms = 0.0; // included in extract (host→device inside extractor)

    if (row.features > 10 && extractor.has_resident_match()) {
      // Extract→match residency: same context/queue, no host descriptor re-upload.
      for (int i = 0; i < warmup; ++i)
        (void)extractor.match_last_self();
      std::vector<double> match_times;
      for (int i = 0; i < runs; ++i) {
        const auto start = std::chrono::steady_clock::now();
        (void)extractor.match_last_self();
        const auto end = std::chrono::steady_clock::now();
        match_times.push_back(
            std::chrono::duration<double, std::milli>(end - start).count());
      }
      row.match_ms = median(match_times);
    } else {
      row.match_ms = -1.0;
    }
  } catch (const std::exception &error) {
    row.ok = false;
    row.error = error.what();
  }
  return row;
}

Row bench_sycl(const cv::Mat &src, int width, int height, int octaves,
               float contrast, double init_blur, int warmup, int runs) {
  Row row;
  row.backend = "sycl";
  row.width = width;
  row.height = height;
  try {
    SilenceStdout silence;
    cv::Mat f32 = resize_f32(src, width, height);
    const int pitch = iAlignUp(width, 128);
    std::vector<float> packed(static_cast<std::size_t>(pitch) * height, 0.0f);
    for (int y = 0; y < height; ++y)
      std::memcpy(packed.data() + static_cast<std::size_t>(y) * pitch,
                  f32.ptr<float>(y),
                  static_cast<std::size_t>(width) * sizeof(float));

    SyclImage image;
    image.Allocate(width, height, pitch, true);
    std::memcpy(image.h_data, packed.data(),
                packed.size() * sizeof(float));

    SiftData data{};
    // Device-only SiftData: ExtractSift skips host SiftPoint download; Match
    // uses d_data. Aligns timed extract with OpenCL materialize_descriptors=false.
    InitSiftData(data, 32768, false, true);
    float *scratch = AllocSiftTempMemory(width, height, octaves, false);
    if (!image.d_data || !data.d_data || !scratch)
      throw std::runtime_error("SYCL allocation failed");

    auto &queue = GetSyclQueue();
    for (int i = 0; i < warmup; ++i) {
      queue.memcpy(image.d_data, packed.data(), packed.size() * sizeof(float))
          .wait();
      ExtractSift(data, image, octaves, init_blur, contrast, 0.0f, false,
                  scratch);
      queue.wait();
    }

    std::vector<double> upload_times;
    for (int i = 0; i < runs; ++i) {
      const auto start = std::chrono::steady_clock::now();
      queue.memcpy(image.d_data, packed.data(), packed.size() * sizeof(float))
          .wait();
      const auto end = std::chrono::steady_clock::now();
      upload_times.push_back(
          std::chrono::duration<double, std::milli>(end - start).count());
    }
    row.upload_ms = median(upload_times);

    std::vector<double> extract_times;
    for (int i = 0; i < runs; ++i) {
      queue.memcpy(image.d_data, packed.data(), packed.size() * sizeof(float))
          .wait();
      const auto start = std::chrono::steady_clock::now();
      ExtractSift(data, image, octaves, init_blur, contrast, 0.0f, false,
                  scratch);
      queue.wait();
      const auto end = std::chrono::steady_clock::now();
      extract_times.push_back(
          std::chrono::duration<double, std::milli>(end - start).count());
    }
    row.extract_ms = median(extract_times);
    row.features = data.numPts;

    if (data.numPts > 10) {
      std::vector<double> match_times;
      for (int i = 0; i < runs; ++i) {
        const auto start = std::chrono::steady_clock::now();
        MatchSiftData(data, data);
        const auto end = std::chrono::steady_clock::now();
        match_times.push_back(
            std::chrono::duration<double, std::milli>(end - start).count());
      }
      row.match_ms = median(match_times);
    } else {
      row.match_ms = -1.0;
    }

    FreeSiftTempMemory(scratch);
    FreeSiftData(data);
  } catch (const std::exception &error) {
    row.ok = false;
    row.error = error.what();
  }
  return row;
}

void print_device() {
  try {
    auto device = GetSyclQueue().get_device();
    std::cout << "\n## Hardware Target\n\n";
    std::cout << "| Spec | Value |\n| --- | --- |\n";
    std::cout << "| GPU | " << device.get_info<sycl::info::device::name>()
              << " |\n";
    std::cout << "| Vendor | " << device.get_info<sycl::info::device::vendor>()
              << " |\n";
    std::cout << "| Driver | "
              << device.get_info<sycl::info::device::driver_version>()
              << " |\n";
    std::cout << "| Compute units | "
              << device.get_info<sycl::info::device::max_compute_units>()
              << " |\n";
    std::cout << "| Global memory (MB) | "
              << (device.get_info<sycl::info::device::global_mem_size>() /
                  (1024 * 1024))
              << " |\n";
  } catch (const std::exception &error) {
    std::cout << "\n## Hardware Target\n\nDevice query failed: " << error.what()
              << "\n";
  }
}

void print_fps_cell(double ms) {
  if (ms < 0.0) {
    std::cout << "—";
    return;
  }
  const double fps = ms > 0.0 ? 1000.0 / ms : 0.0;
  std::cout << std::fixed << std::setprecision(0) << fps;
}

// Authoritative row: CudaSift Features/Extract/Match/Total/FPS plus
// complete-gpu-sift Detect/Match/Total FPS. Side-by-side uses the same schema.
void print_detail_header(bool with_backend) {
  if (with_backend)
    std::cout << "| Size | Backend | Features | Extract (ms) | Detect FPS | "
                 "Match (ms) | Match FPS | Total (ms) | Total FPS |\n"
              << "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | "
                 "---: |\n";
  else
    std::cout << "| Resolution | Size | Features | Extract (ms) | Detect FPS | "
                 "Match (ms) | Match FPS | Total (ms) | Total FPS |\n"
              << "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | "
                 "---: |\n";
}

void print_detail_row(const Row &row, bool with_backend,
                      const char *backend_override = nullptr) {
  char size[32];
  std::snprintf(size, sizeof(size), "%dx%d", row.width, row.height);
  if (!row.ok) {
    if (with_backend)
      std::cout << "| " << size << " | "
                << (backend_override ? backend_override : row.backend)
                << " | ERR | ERR | ERR | ERR | ERR | ERR | ERR |\n";
    else
      std::cout << "| " << row.label << " | " << size
                << " | ERR | ERR | ERR | ERR | ERR | ERR | ERR |\n";
    return;
  }
  const double tot = total_ms(row);
  if (with_backend) {
    std::cout << "| " << size << " | "
              << (backend_override ? backend_override : row.backend) << " | "
              << row.features << " | " << std::fixed << std::setprecision(2)
              << row.extract_ms << " | ";
  } else {
    std::cout << "| " << row.label << " | " << size << " | " << row.features
              << " | " << std::fixed << std::setprecision(2) << row.extract_ms
              << " | ";
  }
  print_fps_cell(row.extract_ms);
  std::cout << " | ";
  if (row.match_ms < 0.0)
    std::cout << "—";
  else
    std::cout << std::setprecision(2) << row.match_ms;
  std::cout << " | ";
  print_fps_cell(row.match_ms);
  std::cout << " | " << std::setprecision(2) << tot << " | ";
  print_fps_cell(tot);
  std::cout << " |\n";
}

void print_resolution_table(const std::string &title,
                            const std::vector<Row> &rows) {
  std::cout << "\n### " << title << "\n\n";
  print_detail_header(/*with_backend=*/false);
  for (const auto &row : rows)
    print_detail_row(row, /*with_backend=*/false);
}

// CudaSift README columns: Features / Extract / Match / Total / FPS
void print_classic_ladder_table(const std::string &title,
                                const std::vector<Row> &rows) {
  std::cout << "\n### " << title << "\n\n";
  std::cout << "| Resolution | Size | Features | Extract (ms) | Match (ms) | "
               "Total (ms) | FPS |\n";
  std::cout << "| --- | --- | ---: | ---: | ---: | ---: | ---: |\n";
  for (const auto &row : rows) {
    char size[32];
    std::snprintf(size, sizeof(size), "%dx%d", row.width, row.height);
    if (!row.ok) {
      std::cout << "| " << row.label << " | " << size
                << " | ERR | ERR | ERR | ERR | ERR |\n";
      continue;
    }
    const double tot = total_ms(row);
    const double fps = tot > 0.0 ? 1000.0 / tot : 0.0;
    std::cout << "| " << row.label << " | " << size << " | " << row.features
              << " | " << std::fixed << std::setprecision(2) << row.extract_ms
              << " | ";
    if (row.match_ms < 0.0)
      std::cout << "—";
    else
      std::cout << std::setprecision(2) << row.match_ms;
    std::cout << " | " << std::setprecision(2) << tot << " | "
              << std::setprecision(0) << fps << " |\n";
  }
}

void print_side_by_side(const std::vector<Row> &opencv_rows,
                        const std::vector<Row> &opencl_rows,
                        const std::vector<Row> &sycl_rows, bool include_opencv,
                        bool include_opencl, bool include_sycl) {
  std::cout << "\n### Side-by-side @ SXGA / 1080p\n\n";
  print_detail_header(/*with_backend=*/true);
  auto find_row = [](const std::vector<Row> &rows, int w,
                     int h) -> const Row * {
    for (const auto &row : rows)
      if (row.width == w && row.height == h)
        return &row;
    return nullptr;
  };
  for (auto size : {std::pair<int, int>{1280, 960}, {1920, 1080}}) {
    if (include_opencv)
      if (const Row *row = find_row(opencv_rows, size.first, size.second))
        print_detail_row(*row, true, "OpenCV");
    if (include_opencl)
      if (const Row *row = find_row(opencl_rows, size.first, size.second))
        print_detail_row(*row, true, "OpenCL");
    if (include_sycl)
      if (const Row *row = find_row(sycl_rows, size.first, size.second))
        print_detail_row(*row, true, "SYCL");
  }
}

struct MatchedScalePoint {
  int octaves = 5;
  double opencv_contrast = 0.0;
  float opencl_contrast = 0.0f;
  float sycl_contrast = 0.0f;
  int target_features = 0;
  Row opencv;
  Row opencl;
  Row sycl;
};

// Higher CudaSift/OpenCL contrast → fewer features. Binary-search contrast so
// feature count lands near target (probe uses 1 extract; no match timing).
float calibrate_opencl_contrast(const cv::Mat &src, int width, int height,
                                int octaves, int target, float lo, float hi,
                                int *out_features) {
  float best_c = lo;
  int best_n = -1;
  int best_err = std::numeric_limits<int>::max();
  for (int iter = 0; iter < 10; ++iter) {
    const float mid = 0.5f * (lo + hi);
    Row probe = bench_opencl(src, width, height, octaves, mid, /*warmup=*/0,
                             /*runs=*/1);
    if (!probe.ok) {
      hi = mid;
      continue;
    }
    const int err = std::abs(probe.features - target);
    if (err < best_err) {
      best_err = err;
      best_c = mid;
      best_n = probe.features;
    }
    // Higher contrast → fewer feats.
    if (probe.features > target)
      lo = mid;
    else
      hi = mid;
  }
  if (out_features)
    *out_features = best_n;
  return best_c;
}

float calibrate_sycl_contrast(const cv::Mat &src, int width, int height,
                              int octaves, double init_blur, int target,
                              float lo, float hi, int *out_features) {
  float best_c = lo;
  int best_n = -1;
  int best_err = std::numeric_limits<int>::max();
  for (int iter = 0; iter < 10; ++iter) {
    const float mid = 0.5f * (lo + hi);
    Row probe = bench_sycl(src, width, height, octaves, mid, init_blur,
                           /*warmup=*/0, /*runs=*/1);
    if (!probe.ok) {
      hi = mid;
      continue;
    }
    const int err = std::abs(probe.features - target);
    if (err < best_err) {
      best_err = err;
      best_c = mid;
      best_n = probe.features;
    }
    if (probe.features > target)
      lo = mid;
    else
      hi = mid;
  }
  if (out_features)
    *out_features = best_n;
  return best_c;
}

void print_matched_scaling_table(const std::vector<MatchedScalePoint> &points) {
  std::cout << "\n### Matched feature scaling — OpenCV vs OpenCL vs SYCL "
               "(1080p)\n\n";
  std::cout
      << "OpenCV `contrastThreshold` sets the target feature count. OpenCL and "
         "SYCL contrast are calibrated per octave so **n is matched** before "
         "timing. Extract and match are compared at that density; Ext ms/kfeat "
         "and Match ns/pair show how cost scales with n.\n\n";

  std::cout << "#### Extract (matched n)\n\n";
  std::cout << "| Oct | OCV thr | Target n | OCV n | OCL n | SYCL n | Δn% "
               "OCL/SYCL | OCL thr | SYCL thr | OCV ms | OCL ms | SYCL ms | "
               "Ext ms/kfeat O/OCL/S | OCL/OCV | SYCL/OCV | SYCL/OCL |\n";
  std::cout << "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | "
               "---: | ---: | ---: | ---: | ---: | ---: | ---: |\n";
  for (const auto &p : points) {
    const auto &a = p.opencv;
    const auto &b = p.opencl;
    const auto &c = p.sycl;
    if (!a.ok || !b.ok || !c.ok) {
      std::cout << "| " << p.octaves << " | " << std::fixed
                << std::setprecision(2) << p.opencv_contrast
                << " | ERR | — | — | — | — | — | — | — | — | — | — | — | — | "
                   "— |\n";
      continue;
    }
    auto per_k = [](const Row &r) {
      return r.features > 0 ? r.extract_ms * 1000.0 / r.features : 0.0;
    };
    auto dnpct = [&](int n) -> double {
      return p.target_features > 0
                 ? 100.0 * (n - p.target_features) / p.target_features
                 : 0.0;
    };
    std::ostringstream perk;
    perk << std::fixed << std::setprecision(2) << per_k(a) << "/" << per_k(b)
         << "/" << per_k(c);
    std::ostringstream dn;
    dn << std::fixed << std::setprecision(1) << dnpct(b.features) << "/"
       << dnpct(c.features);
    const double ocl_ocv =
        a.extract_ms > 0.0 ? b.extract_ms / a.extract_ms : 0.0;
    const double sy_ocv =
        a.extract_ms > 0.0 ? c.extract_ms / a.extract_ms : 0.0;
    const double sy_ocl =
        b.extract_ms > 0.0 ? c.extract_ms / b.extract_ms : 0.0;
    std::cout << "| " << p.octaves << " | " << std::fixed << std::setprecision(2)
              << p.opencv_contrast << " | " << p.target_features << " | "
              << a.features << " | " << b.features << " | " << c.features
              << " | " << dn.str() << " | " << std::setprecision(2)
              << p.opencl_contrast << " | " << p.sycl_contrast << " | "
              << a.extract_ms << " | " << b.extract_ms << " | " << c.extract_ms
              << " | " << perk.str() << " | " << std::setprecision(3) << ocl_ocv
              << " | " << sy_ocv << " | " << sy_ocl << " |\n";
  }

  std::cout << "\n#### Match (matched n)\n\n";
  std::cout << "| Oct | OCV thr | Target n | OCV n | OCL n | SYCL n | OCV ms | "
               "OCL ms | SYCL ms | Match ns/pair O/OCL/S | OCL/OCV | SYCL/OCV | "
               "SYCL/OCL |\n";
  std::cout << "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | "
               "---: | ---: | ---: | ---: |\n";
  for (const auto &p : points) {
    const auto &a = p.opencv;
    const auto &b = p.opencl;
    const auto &c = p.sycl;
    if (!a.ok || !b.ok || !c.ok) {
      std::cout << "| " << p.octaves << " | " << std::fixed
                << std::setprecision(2) << p.opencv_contrast
                << " | ERR | — | — | — | — | — | — | — | — | — | — |\n";
      continue;
    }
    auto ns_pair = [](const Row &r) -> double {
      if (r.match_ms < 0.0 || r.features <= 0)
        return -1.0;
      return r.match_ms * 1.0e6 /
             (static_cast<double>(r.features) * r.features);
    };
    const double na = ns_pair(a), nb = ns_pair(b), nc = ns_pair(c);
    std::ostringstream perk;
    perk << std::fixed << std::setprecision(2);
    if (na >= 0.0)
      perk << na;
    else
      perk << "—";
    perk << "/";
    if (nb >= 0.0)
      perk << nb;
    else
      perk << "—";
    perk << "/";
    if (nc >= 0.0)
      perk << nc;
    else
      perk << "—";
    auto ratio = [](double num, double den) -> double {
      return (den > 0.0 && num >= 0.0) ? num / den : -1.0;
    };
    const double ocl_ocv = ratio(b.match_ms, a.match_ms);
    const double sy_ocv = ratio(c.match_ms, a.match_ms);
    const double sy_ocl = ratio(c.match_ms, b.match_ms);
    std::cout << "| " << p.octaves << " | " << std::fixed << std::setprecision(2)
              << p.opencv_contrast << " | " << p.target_features << " | "
              << a.features << " | " << b.features << " | " << c.features
              << " | ";
    if (a.match_ms >= 0.0)
      std::cout << a.match_ms;
    else
      std::cout << "—";
    std::cout << " | ";
    if (b.match_ms >= 0.0)
      std::cout << b.match_ms;
    else
      std::cout << "—";
    std::cout << " | ";
    if (c.match_ms >= 0.0)
      std::cout << c.match_ms;
    else
      std::cout << "—";
    std::cout << " | " << perk.str() << " | ";
    if (ocl_ocv >= 0.0)
      std::cout << std::setprecision(3) << ocl_ocv;
    else
      std::cout << "—";
    std::cout << " | ";
    if (sy_ocv >= 0.0)
      std::cout << sy_ocv;
    else
      std::cout << "—";
    std::cout << " | ";
    if (sy_ocl >= 0.0)
      std::cout << sy_ocl;
    else
      std::cout << "—";
    std::cout << " |\n";
  }
}

std::string json_escape(const std::string &text) {
  std::string out;
  for (char c : text) {
    if (c == '"' || c == '\\')
      out.push_back('\\');
    out.push_back(c);
  }
  return out;
}

void append_row_json(std::ostream &out, const Row &row, bool comma) {
  out << (comma ? ",\n" : "\n");
  out << "    {\"backend\":\"" << json_escape(row.backend) << "\",\"label\":\""
      << json_escape(row.label) << "\",\"width\":" << row.width
      << ",\"height\":" << row.height << ",\"features\":" << row.features
      << ",\"upload_ms\":" << row.upload_ms << ",\"extract_ms\":" << row.extract_ms
      << ",\"match_ms\":" << row.match_ms << ",\"total_ms\":" << total_ms(row)
      << ",\"ok\":" << (row.ok ? "true" : "false") << ",\"error\":\""
      << json_escape(row.error) << "\"}";
}

struct MatrixRow {
  std::string combo; // C1..C4
  std::string label;
  int features = 0;
  double extract_ms = 0.0;
  double match_ms = -1.0;
  double total_ms = 0.0;
  bool ok = true;
};

std::string getenv_str(const char *key) {
  const char *value = std::getenv(key);
  return value ? std::string(value) : std::string();
}

std::string strip_staging_ld_path(std::string path) {
  std::string out;
  std::stringstream ss(path);
  std::string part;
  while (std::getline(ss, part, ':')) {
    if (part.empty() || part.find("sift-extractor-staging") != std::string::npos)
      continue;
    if (!out.empty())
      out.push_back(':');
    out += part;
  }
  return out;
}

std::string default_qm_stage() {
  const std::string override_path = getenv_str("SIFT_QM_STAGE");
  if (!override_path.empty())
    return override_path;
  const char *home = std::getenv("HOME");
  if (!home)
    return {};
  return std::string(home) +
         "/.local/share/sift-extractor-staging/arc-quality-matched-20261103";
}

bool parse_json_number_after(const std::string &text, const std::string &key,
                             double *out) {
  const std::string needle = "\"" + key + "\":";
  const auto pos = text.find(needle);
  if (pos == std::string::npos)
    return false;
  *out = std::atof(text.c_str() + pos + needle.size());
  return true;
}

bool parse_json_int_after(const std::string &text, const std::string &key,
                          int *out) {
  double value = 0.0;
  if (!parse_json_number_after(text, key, &value))
    return false;
  *out = static_cast<int>(value);
  return true;
}

std::vector<MatrixRow> load_matrix_rows_from_json(const std::string &path,
                                                 const std::string &combo,
                                                 const std::string &backend) {
  std::ifstream in(path);
  if (!in)
    return {};
  const std::string text((std::istreambuf_iterator<char>(in)),
                         std::istreambuf_iterator<char>());
  std::vector<MatrixRow> rows;
  const std::string marker = "\"backend\":\"" + backend + "\"";
  for (size_t pos = 0;;) {
    pos = text.find(marker, pos);
    if (pos == std::string::npos)
      break;
    const size_t obj_end = text.find('}', pos);
    if (obj_end == std::string::npos)
      break;
    const std::string obj = text.substr(pos, obj_end - pos);
    MatrixRow row;
    row.combo = combo;
    const auto label_pos = obj.find("\"label\":\"");
    if (label_pos == std::string::npos) {
      pos = obj_end;
      continue;
    }
    const size_t label_start = label_pos + 9;
    const size_t label_end = obj.find('"', label_start);
    row.label = obj.substr(label_start, label_end - label_start);
    parse_json_int_after(obj, "features", &row.features);
    parse_json_number_after(obj, "extract_ms", &row.extract_ms);
    parse_json_number_after(obj, "match_ms", &row.match_ms);
    if (!parse_json_number_after(obj, "total_ms", &row.total_ms)) {
      row.total_ms = row.extract_ms;
      if (row.match_ms >= 0.0)
        row.total_ms += row.match_ms;
    }
    row.ok = obj.find("\"ok\":false") == std::string::npos;
    rows.push_back(row);
    pos = obj_end;
  }
  return rows;
}

int run_matrix_cell_subprocess(const char *exe, const std::string &image_path,
                               int warmup, int runs, const std::string &combo,
                               const std::string &json_path, bool opencl_only,
                               bool use_staged_l0, bool level_zero_selector) {
  const pid_t pid = fork();
  if (pid < 0) {
    std::perror("fork");
    return 1;
  }
  if (pid == 0) {
    std::string ld = getenv_str("LD_LIBRARY_PATH");
    if (use_staged_l0) {
      const std::string qm = default_qm_stage();
      const std::string staged =
          qm + "/sycl-runtime/lib:" + qm + "/runtime-lib-clean";
      ld = staged + (ld.empty() ? "" : (":" + strip_staging_ld_path(ld)));
    } else {
      ld = strip_staging_ld_path(ld);
    }
    setenv("LD_LIBRARY_PATH", ld.c_str(), 1);
    setenv("ZE_ENABLE_TRACING_LAYER", "0", 1);
    setenv("ONEAPI_DEVICE_SELECTOR",
           level_zero_selector ? "level_zero:gpu" : "opencl:gpu", 1);
    setenv("SIFT_MATRIX_CELL", combo.c_str(), 1);

    // Keep cell progress on stderr; silence markdown so the parent report is
    // only the C1–C4 extract/match/total tables.
    const int devnull = open("/dev/null", O_WRONLY);
    if (devnull >= 0) {
      dup2(devnull, STDOUT_FILENO);
      close(devnull);
    }

    const std::string warmup_s = std::to_string(warmup);
    const std::string runs_s = std::to_string(runs);
    std::vector<const char *> args = {
        exe,
        image_path.c_str(),
        warmup_s.c_str(),
        runs_s.c_str(),
        json_path.c_str(),
        opencl_only ? "--opencl-only" : "--sycl-only",
        "--no-sweep",
        "--no-feature-scale",
        "--core-sizes",
        nullptr};
    // execvp searches PATH when argv[0] is a bare name (e.g. launched via PATH).
    execvp(exe, const_cast<char *const *>(args.data()));
    std::perror("execvp");
    _exit(127);
  }
  int status = 0;
  if (waitpid(pid, &status, 0) < 0) {
    std::perror("waitpid");
    return 1;
  }
  if (!WIFEXITED(status) || WEXITSTATUS(status) != 0) {
    std::fprintf(stderr, "matrix cell %s failed (status=%d)\n", combo.c_str(),
                 status);
    return 1;
  }
  return 0;
}

void print_matrix_metric_table(const char *metric,
                               const std::vector<MatrixRow> &rows,
                               double (*getter)(const MatrixRow &)) {
  const char *sizes[] = {"VGA", "SXGA", "1080p"};
  const char *combos[] = {"C1", "C2", "C3", "C4"};
  std::cout << "\n### " << metric << "\n\n";
  std::cout << "| Size | C1 OpenCL/NEO | C2 SYCL/L0 | C3 SYCL→OpenCL | "
               "C4 OpenCL+L0 libs |\n";
  std::cout << "| --- | ---: | ---: | ---: | ---: |\n";
  for (const char *size : sizes) {
    std::cout << "| " << size;
    for (const char *combo : combos) {
      const MatrixRow *found = nullptr;
      for (const auto &row : rows) {
        if (row.combo == combo && row.label == size) {
          found = &row;
          break;
        }
      }
      if (!found || !found->ok) {
        std::cout << " | —";
        continue;
      }
      const double value = getter(*found);
      if (value < 0.0)
        std::cout << " | —";
      else
        std::cout << " | " << std::fixed << std::setprecision(2) << value;
    }
    std::cout << " |\n";
  }
}

int run_backend_matrix(const char *exe, const std::string &image_path,
                       int warmup, int runs, const char *json_out) {
  struct Cell {
    const char *id;
    const char *title;
    bool opencl_only;
    bool staged_l0;
    bool level_zero;
    const char *backend;
  };
  const Cell cells[] = {
      {"C1", "OpenCL extract+match / NEO", true, false, false, "opencl"},
      {"C2", "SYCL extract+match / Level Zero", false, true, true, "sycl"},
      {"C3", "SYCL extract+match / SYCL→OpenCL", false, false, false, "sycl"},
      {"C4", "OpenCL extract+match / staged L0 libs", true, true, false,
       "opencl"},
  };

  std::cout << "# Backend matrix (C1–C4)\n\n";
  std::cout << "Fixture: `" << image_path << "` warmup=" << warmup
            << " runs=" << runs << " (median). Core sizes VGA/SXGA/1080p.\n\n";
  std::cout << "| Id | Pipeline |\n| --- | --- |\n";
  for (const Cell &cell : cells)
    std::cout << "| " << cell.id << " | " << cell.title << " |\n";

  std::vector<MatrixRow> all;
  char tmp_template[] = "/tmp/sift-matrix-XXXXXX";
  const int tmp_fd = mkstemp(tmp_template);
  if (tmp_fd < 0) {
    std::perror("mkstemp");
    return 1;
  }
  close(tmp_fd);
  unlink(tmp_template);
  const std::string tmp_root = tmp_template;

  int failures = 0;
  for (const Cell &cell : cells) {
    const std::string json_path = tmp_root + "-" + cell.id + ".json";
    std::cerr << "matrix cell " << cell.id << " …\n";
    if (run_matrix_cell_subprocess(exe, image_path, warmup, runs, cell.id,
                                   json_path, cell.opencl_only, cell.staged_l0,
                                   cell.level_zero) != 0) {
      ++failures;
      continue;
    }
    auto rows = load_matrix_rows_from_json(json_path, cell.id, cell.backend);
    all.insert(all.end(), rows.begin(), rows.end());
  }

  print_matrix_metric_table("Extract (ms)", all,
                            [](const MatrixRow &r) { return r.extract_ms; });
  print_matrix_metric_table("Match (ms)", all,
                            [](const MatrixRow &r) { return r.match_ms; });
  print_matrix_metric_table("Total (ms)", all,
                            [](const MatrixRow &r) { return r.total_ms; });

  std::cout << "\n### Features\n\n";
  std::cout << "| Size | C1 | C2 | C3 | C4 |\n| --- | ---: | ---: | ---: | ---: |\n";
  for (const char *size : {"VGA", "SXGA", "1080p"}) {
    std::cout << "| " << size;
    for (const char *combo : {"C1", "C2", "C3", "C4"}) {
      const MatrixRow *found = nullptr;
      for (const auto &row : all) {
        if (row.combo == combo && row.label == size) {
          found = &row;
          break;
        }
      }
      if (!found || !found->ok)
        std::cout << " | —";
      else
        std::cout << " | " << found->features;
    }
    std::cout << " |\n";
  }

  // Sanity gate: every combo × core size must report a successful timed row.
  for (const char *combo : {"C1", "C2", "C3", "C4"}) {
    for (const char *size : {"VGA", "SXGA", "1080p"}) {
      const MatrixRow *found = nullptr;
      for (const auto &row : all) {
        if (row.combo == combo && row.label == size) {
          found = &row;
          break;
        }
      }
      if (!found || !found->ok || found->features <= 0 ||
          found->extract_ms <= 0.0) {
        std::fprintf(stderr,
                     "matrix gate failed: %s/%s missing or invalid "
                     "(ok=%d feats=%d extract_ms=%.3f)\n",
                     combo, size, found && found->ok,
                     found ? found->features : 0,
                     found ? found->extract_ms : 0.0);
        ++failures;
      }
    }
  }

  if (json_out) {
    std::ofstream out(json_out);
    out << std::fixed << std::setprecision(6);
    out << "{\n  \"fixture\":\"" << json_escape(image_path)
        << "\",\n  \"warmup\":" << warmup << ",\"runs\":" << runs
        << ",\n  \"matrix\":[\n";
    for (size_t i = 0; i < all.size(); ++i) {
      const auto &row = all[i];
      if (i)
        out << ",\n";
      out << "    {\"combo\":\"" << row.combo << "\",\"label\":\"" << row.label
          << "\",\"features\":" << row.features
          << ",\"extract_ms\":" << row.extract_ms
          << ",\"match_ms\":" << row.match_ms
          << ",\"total_ms\":" << row.total_ms
          << ",\"ok\":" << (row.ok ? "true" : "false") << "}";
    }
    out << "\n  ]\n}\n";
  }

  return failures == 0 ? 0 : 1;
}

bool matched_scale_gate(const std::vector<MatchedScalePoint> &points) {
  // Mid-density bands (1k–9k) must calibrate within 15%; denser OpenCV targets
  // can hit the CudaSift contrast floor and are logged but not hard-failed.
  constexpr double kMaxAbsDeltaPct = 15.0;
  int failures = 0;
  for (const auto &pt : points) {
    if (!pt.opencv.ok || !pt.opencl.ok || !pt.sycl.ok ||
        pt.target_features <= 0) {
      std::fprintf(stderr,
                   "matched-scale gate: invalid point oct=%d ocv_thr=%.2f\n",
                   pt.octaves, pt.opencv_contrast);
      ++failures;
      continue;
    }
    if (pt.target_features < 1000 || pt.target_features > 9000)
      continue;
    const double ocl_pct =
        100.0 * (pt.opencl.features - pt.target_features) / pt.target_features;
    const double sy_pct =
        100.0 * (pt.sycl.features - pt.target_features) / pt.target_features;
    if (std::fabs(ocl_pct) > kMaxAbsDeltaPct ||
        std::fabs(sy_pct) > kMaxAbsDeltaPct) {
      std::fprintf(stderr,
                   "matched-scale gate: Δn%% out of band oct=%d target=%d "
                   "ocl=%d (%.1f%%) sycl=%d (%.1f%%)\n",
                   pt.octaves, pt.target_features, pt.opencl.features, ocl_pct,
                   pt.sycl.features, sy_pct);
      ++failures;
    }
  }
  return failures == 0;
}

} // namespace

int main(int argc, char **argv) {
  if (argc < 2) {
    std::fprintf(
        stderr,
        "Usage: %s IMAGE [warmup] [runs] [json_out]\n"
        "          [--sycl-only|--opencl-only|--matrix]\n"
        "          [--no-sweep] [--no-feature-scale] [--core-sizes] "
        "[--sxga-1080]\n"
        "  --matrix: run C1–C4 (API × device path) and print extract/match/total\n"
        "  --no-sweep: matched scaling uses octave=5 only (skip 3..6)\n"
        "  --no-feature-scale: skip matched OpenCV/OpenCL/SYCL feature scaling\n"
        "  --core-sizes: VGA / SXGA / 1080p only\n"
        "  --sxga-1080: SXGA / 1080p only\n"
        "  IMAGE: grayscale fixture (e.g. data/img1.png)\n"
        "  Env overrides: SIFT_OPENCL_CONTRAST SIFT_SYCL_CONTRAST "
        "SIFT_OPENCV_CONTRAST\n",
        argv[0]);
    return 2;
  }
  const std::string image_path = argv[1];
  const int warmup = argc > 2 ? std::atoi(argv[2]) : 20;
  const int runs = argc > 3 ? std::atoi(argv[3]) : 50;
  const char *json_out = nullptr;
  bool sycl_only = false;
  bool opencl_only = false;
  bool matrix = false;
  bool no_sweep = false;
  bool no_feature_scale = false;
  bool core_sizes = false;
  bool sxga_1080_only = false;
  for (int i = 4; i < argc; ++i) {
    if (std::strcmp(argv[i], "--sycl-only") == 0)
      sycl_only = true;
    else if (std::strcmp(argv[i], "--opencl-only") == 0)
      opencl_only = true;
    else if (std::strcmp(argv[i], "--matrix") == 0)
      matrix = true;
    else if (std::strcmp(argv[i], "--no-sweep") == 0)
      no_sweep = true;
    else if (std::strcmp(argv[i], "--no-feature-scale") == 0)
      no_feature_scale = true;
    else if (std::strcmp(argv[i], "--core-sizes") == 0)
      core_sizes = true;
    else if (std::strcmp(argv[i], "--sxga-1080") == 0)
      sxga_1080_only = true;
    else if (!json_out && argv[i][0] != '-')
      json_out = argv[i];
  }
  if (matrix && std::getenv("SIFT_MATRIX_CELL") == nullptr)
    return run_backend_matrix(argv[0], image_path, warmup, runs, json_out);
  if (sycl_only && opencl_only) {
    std::fprintf(stderr, "Choose at most one of --sycl-only / --opencl-only\n");
    return 2;
  }
  const bool run_opencv = !sycl_only && !opencl_only && !matrix;
  const bool run_opencl = !sycl_only;
  const bool run_sycl = !opencl_only;

  const int octaves = 5;
  // Ladder defaults tuned so 1080p feature counts track OpenCV
  // (nOctaveLayers=5, contrast=0.04): OpenCL≈6606 / SYCL≈6688 / OpenCV≈6603
  // on img1. Override via SIFT_*_CONTRAST env vars.
  const auto env_float = [](const char *name, float fallback) {
    const char *raw = std::getenv(name);
    if (!raw || !*raw) return fallback;
    char *end = nullptr;
    const float value = std::strtof(raw, &end);
    if (end == raw || *end != '\0' || !(value > 0.0f) || !std::isfinite(value))
      return fallback;
    return value;
  };
  const auto env_double = [](const char *name, double fallback) {
    const char *raw = std::getenv(name);
    if (!raw || !*raw) return fallback;
    char *end = nullptr;
    const double value = std::strtod(raw, &end);
    if (end == raw || *end != '\0' || !(value > 0.0) || !std::isfinite(value))
      return fallback;
    return value;
  };
  const float sycl_contrast = env_float("SIFT_SYCL_CONTRAST", 1.3f);
  const float opencl_contrast = env_float("SIFT_OPENCL_CONTRAST", 1.2f);
  const double opencv_contrast = env_double("SIFT_OPENCV_CONTRAST", 0.04);
  const double sycl_init_blur = 1.0;

  cv::Mat src = load_gray(image_path);

  struct Resolution {
    int w;
    int h;
    const char *name;
  };
  std::vector<Resolution> resolutions = {
      {640, 480, "VGA"},      {1280, 720, "720p"},  {1280, 960, "SXGA"},
      {1920, 1080, "1080p"},  {2560, 1440, "1440p"}, {3840, 2160, "4K UHD"},
  };
  if (sxga_1080_only) {
    resolutions = {
        {1280, 960, "SXGA"},
        {1920, 1080, "1080p"},
    };
  } else if (core_sizes) {
    resolutions = {
        {640, 480, "VGA"},
        {1280, 960, "SXGA"},
        {1920, 1080, "1080p"},
    };
  }

  if (sycl_only)
    std::cout << "# SYCL resolution-ladder comparison\n";
  else if (opencl_only)
    std::cout << "# OpenCL resolution-ladder comparison\n";
  else
    std::cout << "# OpenCV / OpenCL / SYCL resolution-ladder comparison\n";
  std::cout << "\nFixture: `" << image_path << "` (resized per resolution)\n";
  std::cout << "Protocol: warmup=" << warmup << " runs=" << runs
            << " (median). Octaves=" << octaves;
  if (run_sycl)
    std::cout << ". SYCL contrast=" << sycl_contrast
              << " initBlur=" << sycl_init_blur;
  if (run_opencl)
    std::cout << ". OpenCL contrast=" << opencl_contrast;
  if (run_opencv)
    std::cout << ". OpenCV contrastThreshold=" << opencv_contrast;
  std::cout << ".\n";
  if (opencl_only || sycl_only) {
    std::cout << "Classic ladder columns: Features / Extract / Match / Total / "
                 "FPS (Total FPS = 1000/(upload+extract[+match])).\n";
  } else {
    std::cout
        << "Columns: Features / Extract / Match / Total (CudaSift ladder) plus "
           "Detect FPS / Match FPS / Total FPS (complete-gpu-sift). "
           "Detect FPS=1000/Extract; Match FPS=1000/Match; "
           "Total FPS=1000/(upload+extract[+match]).\n";
  }
  if (run_opencl) {
    std::cout << "OpenCL Match = extract→match residency (same context; no host "
                 "descriptor re-upload → global-SoA kernel → readback).\n";
  }
  if (run_opencv || (run_opencl && run_sycl)) {
    std::cout
        << "Parameters are **not** algorithm-equivalent across backends.\n";
  }

  print_device();

  std::vector<Row> opencv_rows, opencl_rows, sycl_rows;
  for (const auto &res : resolutions) {
    std::cerr << "resolution " << res.name << " " << res.w << "x" << res.h
              << std::endl;
    if (run_opencv) {
      auto ocv = bench_opencv(src, res.w, res.h, octaves, opencv_contrast,
                              warmup, runs);
      ocv.label = res.name;
      opencv_rows.push_back(ocv);
    }
    if (run_opencl) {
      auto ocl = bench_opencl(src, res.w, res.h, octaves, opencl_contrast,
                              warmup, runs);
      ocl.label = res.name;
      opencl_rows.push_back(ocl);
    }
    if (run_sycl) {
      auto sy = bench_sycl(src, res.w, res.h, octaves, sycl_contrast,
                           sycl_init_blur, warmup, runs);
      sy.label = res.name;
      sycl_rows.push_back(sy);
    }
  }

  if (run_opencv)
    print_resolution_table(
        "OpenCV CPU SIFT (detectAndCompute + BFMatcher self-match)",
        opencv_rows);
  if (opencl_only) {
    print_classic_ladder_table(
        "OpenCL extract + OpenCLMatcher (5 octaves, cudasift contrast)",
        opencl_rows);
  } else if (run_opencl) {
    print_resolution_table("OpenCL extract + OpenCLMatcher self-match",
                           opencl_rows);
  }
  if (sycl_only) {
    print_classic_ladder_table(
        "SYCL extract + MatchSiftData (5 octaves, ladder contrast)", sycl_rows);
  } else if (run_sycl) {
    print_resolution_table(
        "SYCL extract + MatchSiftData (5 octaves, ladder contrast)", sycl_rows);
  }

  if (!opencl_only && !sycl_only)
    print_side_by_side(opencv_rows, opencl_rows, sycl_rows, run_opencv,
                       run_opencl, run_sycl);

  // Matched feature scaling @ 1080p: OpenCV contrastThreshold → target n;
  // calibrate OpenCL/SYCL contrast per octave so extract/match compare at
  // matched feature counts. --no-sweep → octave 5 only; else octaves 3..6.
  std::vector<MatchedScalePoint> matched;
  if (!no_feature_scale && run_opencv && run_opencl && run_sycl) {
    const double ocv_thresholds[] = {0.10, 0.06, 0.04, 0.02, 0.01};
    std::vector<int> octave_list;
    if (no_sweep)
      octave_list = {5};
    else
      octave_list = {3, 4, 5, 6};

    // Time OpenCV once per contrast (octave count is size-driven).
    std::vector<Row> ocv_refs;
    ocv_refs.reserve(sizeof(ocv_thresholds) / sizeof(ocv_thresholds[0]));
    for (double thr : ocv_thresholds) {
      std::cerr << "matched-scale opencv contrastThreshold " << thr
                << std::endl;
      auto ocv = bench_opencv(src, 1920, 1080, 5, thr, warmup, runs);
      ocv.label = "ocv";
      ocv_refs.push_back(ocv);
    }

    for (int oct : octave_list) {
      for (size_t i = 0; i < ocv_refs.size(); ++i) {
        const Row &ocv = ocv_refs[i];
        const double thr = ocv_thresholds[i];
        MatchedScalePoint pt;
        pt.octaves = oct;
        pt.opencv_contrast = thr;
        pt.opencv = ocv;
        pt.target_features = ocv.ok ? ocv.features : 0;
        if (!ocv.ok || pt.target_features <= 0) {
          pt.opencl.ok = false;
          pt.sycl.ok = false;
          matched.push_back(pt);
          continue;
        }
        std::cerr << "matched-scale calibrate oct=" << oct
                  << " target_n=" << pt.target_features << " ocv_thr=" << thr
                  << std::endl;
        int ocl_probe_n = 0, sy_probe_n = 0;
        // Contrast floor 0.15: below that CudaSift rarely adds more feats on
        // this fixture; Δn% in the table flags residual mismatch.
        pt.opencl_contrast = calibrate_opencl_contrast(
            src, 1920, 1080, oct, pt.target_features, 0.15f, 20.0f, &ocl_probe_n);
        pt.sycl_contrast = calibrate_sycl_contrast(
            src, 1920, 1080, oct, sycl_init_blur, pt.target_features, 0.15f,
            20.0f, &sy_probe_n);
        std::cerr << "  ocl_thr=" << pt.opencl_contrast << " (~" << ocl_probe_n
                  << ") sycl_thr=" << pt.sycl_contrast << " (~" << sy_probe_n
                  << ")" << std::endl;
        pt.opencl = bench_opencl(src, 1920, 1080, oct, pt.opencl_contrast,
                                 warmup, runs);
        pt.sycl = bench_sycl(src, 1920, 1080, oct, pt.sycl_contrast,
                             sycl_init_blur, warmup, runs);
        pt.opencl.label = "ocl";
        pt.sycl.label = "sycl";
        matched.push_back(pt);
      }
    }
    print_matched_scaling_table(matched);
    if (!matched_scale_gate(matched)) {
      std::fprintf(stderr, "matched feature scaling gate failed\n");
      return 1;
    }
  } else if (!no_feature_scale && (run_opencl || run_sycl) && !run_opencv) {
    std::cerr << "matched feature scaling requires OpenCV + OpenCL + SYCL "
                 "(omit --sycl-only/--opencl-only)\n";
  }

  if (json_out) {
    std::ofstream out(json_out);
    out << std::setprecision(6) << std::fixed;
    out << "{\n  \"fixture\":\"" << json_escape(image_path) << "\",\n";
    out << "  \"warmup\":" << warmup << ",\"runs\":" << runs
        << ",\"octaves\":" << octaves << ",\"sycl_only\":"
        << (sycl_only ? "true" : "false") << ",\"opencl_only\":"
        << (opencl_only ? "true" : "false") << ",\n";
    out << "  \"knobs\":{\"sycl_contrast\":" << sycl_contrast
        << ",\"opencl_contrast\":" << opencl_contrast
        << ",\"opencv_contrastThreshold\":" << opencv_contrast
        << ",\"sycl_init_blur\":" << sycl_init_blur << "},\n";
    out << "  \"resolution\":[";
    bool first = true;
    for (const auto &row : opencv_rows) {
      append_row_json(out, row, !first);
      first = false;
    }
    for (const auto &row : opencl_rows) {
      append_row_json(out, row, !first);
      first = false;
    }
    for (const auto &row : sycl_rows) {
      append_row_json(out, row, !first);
      first = false;
    }
    out << "\n  ],\n  \"matched_scale\":[";
    first = true;
    for (const auto &pt : matched) {
      out << (first ? "\n" : ",\n");
      first = false;
      out << "    {\"octaves\":" << pt.octaves
          << ",\"opencv_contrast\":" << pt.opencv_contrast
          << ",\"opencl_contrast\":" << pt.opencl_contrast
          << ",\"sycl_contrast\":" << pt.sycl_contrast
          << ",\"target_features\":" << pt.target_features;
      out << ",\"opencv\":{\"features\":" << pt.opencv.features
          << ",\"extract_ms\":" << pt.opencv.extract_ms
          << ",\"match_ms\":" << pt.opencv.match_ms
          << ",\"total_ms\":" << total_ms(pt.opencv)
          << ",\"ok\":" << (pt.opencv.ok ? "true" : "false") << "}";
      out << ",\"opencl\":{\"features\":" << pt.opencl.features
          << ",\"extract_ms\":" << pt.opencl.extract_ms
          << ",\"match_ms\":" << pt.opencl.match_ms
          << ",\"total_ms\":" << total_ms(pt.opencl)
          << ",\"ok\":" << (pt.opencl.ok ? "true" : "false") << "}";
      out << ",\"sycl\":{\"features\":" << pt.sycl.features
          << ",\"extract_ms\":" << pt.sycl.extract_ms
          << ",\"match_ms\":" << pt.sycl.match_ms
          << ",\"total_ms\":" << total_ms(pt.sycl)
          << ",\"ok\":" << (pt.sycl.ok ? "true" : "false") << "}";
      out << "}";
    }
    out << "\n  ]\n}\n";
  }
  return 0;
}

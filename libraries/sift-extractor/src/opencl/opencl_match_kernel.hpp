// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
#pragma once

// Shared OpenCL SIFT match kernel source (extractor residency + OpenCLMatcher).
// Default path mirrors SYCL MatchSiftDataSoAGlobal: one WI per query, dense
// global descriptor stream, no local tile / barriers. On Arc NEO this scales
// with feature count like SYCL L0 nolt (~2x vs the prior TILE=16 local kernel
// at OpenCV-aligned ~6.6k feats).
inline constexpr const char *kOpenCLSiftMatchKernelSource = R"CLC(
#define DESCRIPTOR_SIZE 128
#define WG 16

__kernel void match_sift_descriptors(
    __global const float *query_desc,
    __global const float *train_desc,
    __global const float *train_xy,
    __global int *match_index,
    __global float *best_score,
    __global float *ambiguity,
    __global float *match_x,
    __global float *match_y,
    const int query_count,
    const int train_count) {
  const int query_index = get_global_id(0);
  if (query_index >= query_count)
    return;

  const __global float *query =
      query_desc + (size_t)query_index * DESCRIPTOR_SIZE;
  float best = -1.0f;
  float second = -1.0f;
  int best_index = -1;

  for (int t = 0; t < train_count; ++t) {
    const __global float *train =
        train_desc + (size_t)t * DESCRIPTOR_SIZE;
    float4 acc = (float4)(0.0f);
    for (int i = 0; i < 32; ++i) {
      const int d = i * 4;
      const float4 q = (float4)(query[d + 0], query[d + 1], query[d + 2],
                                query[d + 3]);
      const float4 c = (float4)(train[d + 0], train[d + 1], train[d + 2],
                                train[d + 3]);
      acc += q * c;
    }
    const float dot = acc.x + acc.y + acc.z + acc.w;
    if (dot > best) {
      second = best;
      best = dot;
      best_index = t;
    } else if (dot > second) {
      second = dot;
    }
  }

  match_index[query_index] = best_index;
  best_score[query_index] = best;
  ambiguity[query_index] =
      (second >= 0.0f) ? (second / (best + 1.0e-6f)) : 1.0f;
  match_x[query_index] =
      (best_index >= 0) ? train_xy[best_index * 2 + 0] : 0.0f;
  match_y[query_index] =
      (best_index >= 0) ? train_xy[best_index * 2 + 1] : 0.0f;
}
)CLC";

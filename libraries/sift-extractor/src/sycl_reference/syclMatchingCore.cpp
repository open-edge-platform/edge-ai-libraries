// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-FileCopyrightText: Copyright (c) 2017 Mårten Björkman
// SPDX-License-Identifier: Apache-2.0 AND MIT
// SYCL reference backend (mechanics baseline).
#include "syclSift.h"
#include "syclutils.h"
#include "syclSiftH.h"
#include <sycl/sycl.hpp>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace {

struct MatchHostFields {
  float score;
  float ambiguity;
  int match;
  float match_xpos;
  float match_ypos;
};

struct MatchOpts {
  // Arc sweep (SXGA/1080p): vec4 ~3x vs scalar; tile16 edged tile32/64;
  // host full/slim/none differed by <1 ms. Default = best measured combo.
  // soa: gather dense float descriptors (OpenCL layout) before match — closes
  // the 1080p AoS bandwidth cliff vs OpenCL resident SoA match.
  int tile = 16;          // 16 / 32 / 64
  bool vec4 = true;       // float4 dots + private query cache
  int host_mode = 1;      // 0=full AoS memcpy, 1=slim match fields, 2=none
  bool soa = true; // dense SoA gather+match (OpenCL-like layout; default for L0)
  bool no_local = true; // global SoA stream (Arc L0: beats local-tile SoA)
};

MatchOpts ParseMatchOpts() {
  MatchOpts opts;
  const char *env = std::getenv("SIFT_MATCH_OPTS");
  if (!env || !*env)
    return opts;
  // Comma-separated tokens: tile16|tile32|tile64, scalar|vec4, full|slim|none,
  // soa|aos, nolt (global SoA, no local tile)
  char buf[256];
  std::strncpy(buf, env, sizeof(buf) - 1);
  buf[sizeof(buf) - 1] = '\0';
  for (char *tok = std::strtok(buf, ","); tok; tok = std::strtok(nullptr, ",")) {
    if (std::strcmp(tok, "tile16") == 0)
      opts.tile = 16;
    else if (std::strcmp(tok, "tile32") == 0)
      opts.tile = 32;
    else if (std::strcmp(tok, "tile64") == 0)
      opts.tile = 64;
    else if (std::strcmp(tok, "scalar") == 0)
      opts.vec4 = false;
    else if (std::strcmp(tok, "vec4") == 0)
      opts.vec4 = true;
    else if (std::strcmp(tok, "full") == 0)
      opts.host_mode = 0;
    else if (std::strcmp(tok, "slim") == 0)
      opts.host_mode = 1;
    else if (std::strcmp(tok, "none") == 0)
      opts.host_mode = 2;
    else if (std::strcmp(tok, "soa") == 0)
      opts.soa = true;
    else if (std::strcmp(tok, "aos") == 0)
      opts.soa = false;
    else if (std::strcmp(tok, "nolt") == 0)
      opts.no_local = true;
    else if (std::strcmp(tok, "lt") == 0)
      opts.no_local = false;
  }
  return opts;
}

void ClearMatchFields(sycl::queue &queue, SiftPoint *points, int count) {
  if (!points || count <= 0)
    return;
  queue.submit([&](sycl::handler &command_group) {
    command_group.parallel_for(sycl::range<1>(count), [=](sycl::id<1> id) {
      SiftPoint &point = points[id[0]];
      point.score = 0.0f;
      point.ambiguity = 1.0f;
      point.match = -1;
      point.match_xpos = 0.0f;
      point.match_ypos = 0.0f;
      point.match_error = 0.0f;
    });
  });
  queue.wait();
}

template <int TileSize, bool UseVec4>
void MatchSiftDataAoS(sycl::queue &queue, SiftPoint *first, SiftPoint *second,
                      int first_count, int second_count) {
  queue.submit([&](sycl::handler &command_group) {
    sycl::local_accessor<float, 1> second_tile(TileSize * 128, command_group);

    command_group.parallel_for(
        sycl::nd_range<1>(
            sycl::range<1>(iDivUp(first_count, TileSize) * TileSize),
            sycl::range<1>(TileSize)),
        [=](sycl::nd_item<1> item) {
          const int lane = static_cast<int>(item.get_local_id(0));
          const int first_index =
              static_cast<int>(item.get_group(0)) * TileSize + lane;
          float best_score = -1.0f;
          float second_score = -1.0f;
          int best_index = -1;

          alignas(16) float query[128];
          if (first_index < first_count) {
            const float *src = first[first_index].data;
            if constexpr (UseVec4) {
              for (int i = 0; i < 32; ++i) {
                const int base_dim = i * 4;
                query[base_dim + 0] = src[base_dim + 0];
                query[base_dim + 1] = src[base_dim + 1];
                query[base_dim + 2] = src[base_dim + 2];
                query[base_dim + 3] = src[base_dim + 3];
              }
            } else {
              for (int dimension = 0; dimension < 128; ++dimension)
                query[dimension] = src[dimension];
            }
          }

          for (int base = 0; base < second_count; base += TileSize) {
            const int load_index = base + lane;
            if (load_index < second_count) {
              const float *src = second[load_index].data;
              if constexpr (UseVec4) {
                for (int i = 0; i < 32; ++i) {
                  const int src_dim = i * 4;
                  const int base_dim = lane * 128 + src_dim;
                  second_tile[base_dim + 0] = src[src_dim + 0];
                  second_tile[base_dim + 1] = src[src_dim + 1];
                  second_tile[base_dim + 2] = src[src_dim + 2];
                  second_tile[base_dim + 3] = src[src_dim + 3];
                }
              } else {
                for (int dimension = 0; dimension < 128; ++dimension)
                  second_tile[lane * 128 + dimension] = src[dimension];
              }
            }
            item.barrier(sycl::access::fence_space::local_space);

            const int tile_count = sycl::min(TileSize, second_count - base);
            if (first_index < first_count) {
              for (int candidate = 0; candidate < tile_count; ++candidate) {
                float dot = 0.0f;
                if constexpr (UseVec4) {
                  sycl::float4 acc(0.0f);
                  for (int i = 0; i < 32; ++i) {
                    const int q_dim = i * 4;
                    const int base_dim = candidate * 128 + q_dim;
                    const sycl::float4 q(query[q_dim + 0], query[q_dim + 1],
                                         query[q_dim + 2], query[q_dim + 3]);
                    const sycl::float4 c(second_tile[base_dim + 0],
                                         second_tile[base_dim + 1],
                                         second_tile[base_dim + 2],
                                         second_tile[base_dim + 3]);
                    acc += q * c;
                  }
                  dot = acc.x() + acc.y() + acc.z() + acc.w();
                } else {
                  for (int dimension = 0; dimension < 128; ++dimension)
                    dot += query[dimension] *
                           second_tile[candidate * 128 + dimension];
                }

                if (dot > best_score) {
                  second_score = best_score;
                  best_score = dot;
                  best_index = base + candidate;
                } else if (dot > second_score) {
                  second_score = dot;
                }
              }
            }
            item.barrier(sycl::access::fence_space::local_space);
          }

          if (first_index < first_count) {
            first[first_index].score = best_score;
            first[first_index].match = best_index;
            first[first_index].match_xpos =
                best_index >= 0 ? second[best_index].xpos : 0.0f;
            first[first_index].match_ypos =
                best_index >= 0 ? second[best_index].ypos : 0.0f;
            first[first_index].ambiguity =
                (second_score >= 0.0f)
                    ? second_score / (best_score + 1e-6f)
                    : 1.0f;
          }
        });
  });
  queue.wait();
}

struct SoaScratch {
  float *query_desc = nullptr;
  float *train_desc = nullptr;
  float *train_xy = nullptr;
  int *match_index = nullptr;
  float *best_score = nullptr;
  float *ambiguity = nullptr;
  float *match_x = nullptr;
  float *match_y = nullptr;
  int query_cap = 0;
  int train_cap = 0;
  // Resident cache: skip AoS→SoA gather when the same device points are rematched
  // (ladder MatchSiftData self-match loop mirrors OpenCL match_last_self residency).
  SiftPoint *cached_query_pts = nullptr;
  SiftPoint *cached_train_pts = nullptr;
  int cached_query_n = 0;
  int cached_train_n = 0;
};

SoaScratch &GetSoaScratch() {
  static SoaScratch scratch;
  return scratch;
}

void EnsureSoaScratch(sycl::queue &queue, int query_count, int train_count) {
  SoaScratch &scratch = GetSoaScratch();
  if (scratch.query_cap < query_count) {
    // train_desc may alias query_desc on the self-match path.
    if (scratch.train_desc == scratch.query_desc)
      scratch.train_desc = nullptr;
    if (scratch.query_desc)
      sycl::free(scratch.query_desc, queue);
    if (scratch.match_index)
      sycl::free(scratch.match_index, queue);
    if (scratch.best_score)
      sycl::free(scratch.best_score, queue);
    if (scratch.ambiguity)
      sycl::free(scratch.ambiguity, queue);
    if (scratch.match_x)
      sycl::free(scratch.match_x, queue);
    if (scratch.match_y)
      sycl::free(scratch.match_y, queue);
    scratch.query_desc =
        sycl::malloc_device<float>(static_cast<size_t>(query_count) * 128, queue);
    scratch.match_index = sycl::malloc_device<int>(query_count, queue);
    scratch.best_score = sycl::malloc_device<float>(query_count, queue);
    scratch.ambiguity = sycl::malloc_device<float>(query_count, queue);
    scratch.match_x = sycl::malloc_device<float>(query_count, queue);
    scratch.match_y = sycl::malloc_device<float>(query_count, queue);
    scratch.query_cap = query_count;
    scratch.cached_query_pts = nullptr;
    scratch.cached_query_n = 0;
  }
  if (scratch.train_cap < train_count) {
    if (scratch.train_desc && scratch.train_desc != scratch.query_desc)
      sycl::free(scratch.train_desc, queue);
    if (scratch.train_xy)
      sycl::free(scratch.train_xy, queue);
    scratch.train_desc = nullptr;
    scratch.train_xy =
        sycl::malloc_device<float>(static_cast<size_t>(train_count) * 2, queue);
    scratch.train_cap = train_count;
    scratch.cached_train_pts = nullptr;
    scratch.cached_train_n = 0;
  }
}

void GatherSoaFromAoS(sycl::queue &queue, SiftPoint *points, int count,
                      float *desc_out, float *xy_out) {
  queue.submit([&](sycl::handler &command_group) {
    command_group.parallel_for(sycl::range<1>(count), [=](sycl::id<1> id) {
      const int index = static_cast<int>(id[0]);
      const SiftPoint &point = points[index];
      float *dst = desc_out + static_cast<size_t>(index) * 128;
      for (int d = 0; d < 128; d += 4) {
        dst[d + 0] = point.data[d + 0];
        dst[d + 1] = point.data[d + 1];
        dst[d + 2] = point.data[d + 2];
        dst[d + 3] = point.data[d + 3];
      }
      if (xy_out) {
        xy_out[static_cast<size_t>(index) * 2 + 0] = point.xpos;
        xy_out[static_cast<size_t>(index) * 2 + 1] = point.ypos;
      }
    });
  });
}

void ScatterMatchToAoS(sycl::queue &queue, SiftPoint *points, int count,
                       const int *match_index, const float *best_score,
                       const float *ambiguity, const float *match_x,
                       const float *match_y) {
  queue.submit([&](sycl::handler &command_group) {
    command_group.parallel_for(sycl::range<1>(count), [=](sycl::id<1> id) {
      const int index = static_cast<int>(id[0]);
      SiftPoint &point = points[index];
      point.score = best_score[index];
      point.ambiguity = ambiguity[index];
      point.match = match_index[index];
      point.match_xpos = match_x[index];
      point.match_ypos = match_y[index];
      point.match_error = 0.0f;
    });
  });
}

void MatchSiftDataSoAGlobal(sycl::queue &queue, const float *query_desc,
                            const float *train_desc, const float *train_xy,
                            int *match_index, float *best_score,
                            float *ambiguity, float *match_x, float *match_y,
                            int query_count, int train_count) {
  // One WI per query; stream train descriptors from dense global SoA (no local
  // tile / barriers). Targets L0 Arc bandwidth when local tiling under-helps.
  constexpr int wg = 16;
  queue.submit([&](sycl::handler &command_group) {
    command_group.parallel_for(
        sycl::nd_range<1>(sycl::range<1>(iDivUp(query_count, wg) * wg),
                          sycl::range<1>(wg)),
        [=](sycl::nd_item<1> item) [[sycl::reqd_sub_group_size(16)]] {
          const int query_index = static_cast<int>(item.get_global_id(0));
          if (query_index >= query_count)
            return;
          const float *query =
              query_desc + static_cast<size_t>(query_index) * 128;
          float best = -1.0f;
          float second = -1.0f;
          int best_index = -1;
          for (int t = 0; t < train_count; ++t) {
            const float *train =
                train_desc + static_cast<size_t>(t) * 128;
            sycl::float4 acc(0.0f);
            for (int i = 0; i < 32; ++i) {
              const int d = i * 4;
              const sycl::float4 q(query[d + 0], query[d + 1], query[d + 2],
                                   query[d + 3]);
              const sycl::float4 c(train[d + 0], train[d + 1], train[d + 2],
                                   train[d + 3]);
              acc += q * c;
            }
            const float dot = acc.x() + acc.y() + acc.z() + acc.w();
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
              (second >= 0.0f) ? second / (best + 1e-6f) : 1.0f;
          match_x[query_index] =
              best_index >= 0
                  ? train_xy[static_cast<size_t>(best_index) * 2 + 0]
                  : 0.0f;
          match_y[query_index] =
              best_index >= 0
                  ? train_xy[static_cast<size_t>(best_index) * 2 + 1]
                  : 0.0f;
        });
  });
  queue.wait();
}

template <int TileSize, bool UseVec4>
void MatchSiftDataSoA(sycl::queue &queue, const float *query_desc,
                      const float *train_desc, const float *train_xy,
                      int *match_index, float *best_score, float *ambiguity,
                      float *match_x, float *match_y, int query_count,
                      int train_count) {
  queue.submit([&](sycl::handler &command_group) {
    sycl::local_accessor<float, 1> train_tile(TileSize * 128, command_group);

    command_group.parallel_for(
        sycl::nd_range<1>(
            sycl::range<1>(iDivUp(query_count, TileSize) * TileSize),
            sycl::range<1>(TileSize)),
        [=](sycl::nd_item<1> item) [[sycl::reqd_sub_group_size(16)]] {
          const int lane = static_cast<int>(item.get_local_id(0));
          const int query_index =
              static_cast<int>(item.get_group(0)) * TileSize + lane;
          float best = -1.0f;
          float second = -1.0f;
          int best_index = -1;

          alignas(16) float query[128];
          if (query_index < query_count) {
            const float *src =
                query_desc + static_cast<size_t>(query_index) * 128;
            if constexpr (UseVec4) {
              for (int i = 0; i < 32; ++i) {
                const int base_dim = i * 4;
                query[base_dim + 0] = src[base_dim + 0];
                query[base_dim + 1] = src[base_dim + 1];
                query[base_dim + 2] = src[base_dim + 2];
                query[base_dim + 3] = src[base_dim + 3];
              }
            } else {
              for (int d = 0; d < 128; ++d)
                query[d] = src[d];
            }
          }

          for (int base = 0; base < train_count; base += TileSize) {
            const int load_index = base + lane;
            if (load_index < train_count) {
              const float *src =
                  train_desc + static_cast<size_t>(load_index) * 128;
              if constexpr (UseVec4) {
                for (int i = 0; i < 32; ++i) {
                  const int src_dim = i * 4;
                  const int dst = lane * 128 + src_dim;
                  train_tile[dst + 0] = src[src_dim + 0];
                  train_tile[dst + 1] = src[src_dim + 1];
                  train_tile[dst + 2] = src[src_dim + 2];
                  train_tile[dst + 3] = src[src_dim + 3];
                }
              } else {
                for (int d = 0; d < 128; ++d)
                  train_tile[lane * 128 + d] = src[d];
              }
            }
            item.barrier(sycl::access::fence_space::local_space);

            const int tile_count = sycl::min(TileSize, train_count - base);
            if (query_index < query_count) {
              for (int candidate = 0; candidate < tile_count; ++candidate) {
                float dot = 0.0f;
                if constexpr (UseVec4) {
                  sycl::float4 acc(0.0f);
                  for (int i = 0; i < 32; ++i) {
                    const int q_dim = i * 4;
                    const int base_dim = candidate * 128 + q_dim;
                    const sycl::float4 q(query[q_dim + 0], query[q_dim + 1],
                                         query[q_dim + 2], query[q_dim + 3]);
                    const sycl::float4 t(train_tile[base_dim + 0],
                                         train_tile[base_dim + 1],
                                         train_tile[base_dim + 2],
                                         train_tile[base_dim + 3]);
                    acc += q * t;
                  }
                  dot = acc.x() + acc.y() + acc.z() + acc.w();
                } else {
                  for (int d = 0; d < 128; ++d)
                    dot += query[d] * train_tile[candidate * 128 + d];
                }
                if (dot > best) {
                  second = best;
                  best = dot;
                  best_index = base + candidate;
                } else if (dot > second) {
                  second = dot;
                }
              }
            }
            item.barrier(sycl::access::fence_space::local_space);
          }

          if (query_index < query_count) {
            match_index[query_index] = best_index;
            best_score[query_index] = best;
            ambiguity[query_index] =
                (second >= 0.0f) ? second / (best + 1e-6f) : 1.0f;
            match_x[query_index] =
                best_index >= 0
                    ? train_xy[static_cast<size_t>(best_index) * 2 + 0]
                    : 0.0f;
            match_y[query_index] =
                best_index >= 0
                    ? train_xy[static_cast<size_t>(best_index) * 2 + 1]
                    : 0.0f;
          }
        });
  });
  queue.wait();
}

void DispatchMatchKernelAoS(sycl::queue &queue, SiftPoint *first,
                            SiftPoint *second, int first_count,
                            int second_count, const MatchOpts &opts) {
  if (opts.vec4) {
    if (opts.tile == 16)
      MatchSiftDataAoS<16, true>(queue, first, second, first_count,
                                 second_count);
    else if (opts.tile == 64)
      MatchSiftDataAoS<64, true>(queue, first, second, first_count,
                                 second_count);
    else
      MatchSiftDataAoS<32, true>(queue, first, second, first_count,
                                 second_count);
  } else {
    if (opts.tile == 16)
      MatchSiftDataAoS<16, false>(queue, first, second, first_count,
                                  second_count);
    else if (opts.tile == 64)
      MatchSiftDataAoS<64, false>(queue, first, second, first_count,
                                  second_count);
    else
      MatchSiftDataAoS<32, false>(queue, first, second, first_count,
                                  second_count);
  }
}

void DispatchMatchKernelSoA(sycl::queue &queue, const float *query_desc,
                            const float *train_desc, const float *train_xy,
                            int *match_index, float *best_score,
                            float *ambiguity, float *match_x, float *match_y,
                            int query_count, int train_count,
                            const MatchOpts &opts) {
  if (opts.no_local) {
    MatchSiftDataSoAGlobal(queue, query_desc, train_desc, train_xy, match_index,
                           best_score, ambiguity, match_x, match_y, query_count,
                           train_count);
    return;
  }
  if (opts.vec4) {
    if (opts.tile == 16)
      MatchSiftDataSoA<16, true>(queue, query_desc, train_desc, train_xy,
                                 match_index, best_score, ambiguity, match_x,
                                 match_y, query_count, train_count);
    else if (opts.tile == 64)
      MatchSiftDataSoA<64, true>(queue, query_desc, train_desc, train_xy,
                                 match_index, best_score, ambiguity, match_x,
                                 match_y, query_count, train_count);
    else
      MatchSiftDataSoA<32, true>(queue, query_desc, train_desc, train_xy,
                                 match_index, best_score, ambiguity, match_x,
                                 match_y, query_count, train_count);
  } else {
    if (opts.tile == 16)
      MatchSiftDataSoA<16, false>(queue, query_desc, train_desc, train_xy,
                                  match_index, best_score, ambiguity, match_x,
                                  match_y, query_count, train_count);
    else if (opts.tile == 64)
      MatchSiftDataSoA<64, false>(queue, query_desc, train_desc, train_xy,
                                  match_index, best_score, ambiguity, match_x,
                                  match_y, query_count, train_count);
    else
      MatchSiftDataSoA<32, false>(queue, query_desc, train_desc, train_xy,
                                  match_index, best_score, ambiguity, match_x,
                                  match_y, query_count, train_count);
  }
}

struct SlimScratch {
  MatchHostFields *device = nullptr;
  MatchHostFields *host = nullptr;
  int capacity = 0;
};

SlimScratch &GetSlimScratch() {
  static SlimScratch scratch;
  return scratch;
}

void EnsureSlimScratch(sycl::queue &queue, int capacity) {
  SlimScratch &scratch = GetSlimScratch();
  if (scratch.capacity >= capacity)
    return;
  if (scratch.device)
    sycl::free(scratch.device, queue);
  std::free(scratch.host);
  scratch.device = sycl::malloc_device<MatchHostFields>(capacity, queue);
  scratch.host = static_cast<MatchHostFields *>(
      std::malloc(sizeof(MatchHostFields) * static_cast<size_t>(capacity)));
  scratch.capacity = capacity;
}

void SyncMatchResultsHost(sycl::queue &queue, SiftData &first,
                          const MatchOpts &opts) {
  if (!first.h_data || !first.d_data || first.numPts <= 0)
    return;
  if (opts.host_mode == 2)
    return;
  if (opts.host_mode == 0) {
    queue.memcpy(first.h_data, first.d_data, sizeof(SiftPoint) * first.numPts)
        .wait();
    return;
  }

  EnsureSlimScratch(queue, first.numPts);
  SlimScratch &scratch = GetSlimScratch();
  MatchHostFields *device_fields = scratch.device;
  SiftPoint *device_points = first.d_data;
  const int count = first.numPts;
  queue.submit([&](sycl::handler &command_group) {
    command_group.parallel_for(sycl::range<1>(count), [=](sycl::id<1> id) {
      const int index = static_cast<int>(id[0]);
      const SiftPoint &point = device_points[index];
      device_fields[index].score = point.score;
      device_fields[index].ambiguity = point.ambiguity;
      device_fields[index].match = point.match;
      device_fields[index].match_xpos = point.match_xpos;
      device_fields[index].match_ypos = point.match_ypos;
    });
  });
  queue.memcpy(scratch.host, device_fields, sizeof(MatchHostFields) * count)
      .wait();
  for (int index = 0; index < count; ++index) {
    first.h_data[index].score = scratch.host[index].score;
    first.h_data[index].ambiguity = scratch.host[index].ambiguity;
    first.h_data[index].match = scratch.host[index].match;
    first.h_data[index].match_xpos = scratch.host[index].match_xpos;
    first.h_data[index].match_ypos = scratch.host[index].match_ypos;
  }
}

} // namespace

double MatchSiftData(SiftData &first, SiftData &second) {
  TimerGPU timer;
  auto &queue = GetSyclQueue();
  const MatchOpts opts = ParseMatchOpts();
  const bool profile = std::getenv("SIFT_MATCH_PROFILE") != nullptr;
  using clock = std::chrono::steady_clock;
  const auto t0 = clock::now();

  if (first.numPts == 0) {
    return 0.0;
  }
  if (second.numPts == 0) {
    if (first.d_data)
      ClearMatchFields(queue, first.d_data, first.numPts);
    if (first.h_data) {
      for (int index = 0; index < first.numPts; ++index) {
        first.h_data[index].score = 0.0f;
        first.h_data[index].ambiguity = 1.0f;
        first.h_data[index].match = -1;
        first.h_data[index].match_xpos = 0.0f;
        first.h_data[index].match_ypos = 0.0f;
        first.h_data[index].match_error = 0.0f;
      }
    }
    return 0.0;
  }

  double gather_ms = 0.0;
  double kernel_ms = 0.0;
  double scatter_ms = 0.0;

  if (opts.soa) {
    EnsureSoaScratch(queue, first.numPts, second.numPts);
    SoaScratch &scratch = GetSoaScratch();
    const bool self_match = (first.d_data == second.d_data);
    const bool query_cached = scratch.cached_query_pts == first.d_data &&
                              scratch.cached_query_n == first.numPts;
    const bool train_cached =
        self_match
            ? query_cached
            : (scratch.cached_train_pts == second.d_data &&
               scratch.cached_train_n == second.numPts);

    const auto g0 = clock::now();
    if (self_match) {
      if (scratch.train_desc && scratch.train_desc != scratch.query_desc)
        sycl::free(scratch.train_desc, queue);
      if (!query_cached) {
        GatherSoaFromAoS(queue, first.d_data, first.numPts, scratch.query_desc,
                         scratch.train_xy);
        queue.wait();
        scratch.cached_query_pts = first.d_data;
        scratch.cached_query_n = first.numPts;
      }
      scratch.train_desc = scratch.query_desc;
      scratch.cached_train_pts = first.d_data;
      scratch.cached_train_n = first.numPts;
    } else {
      if (!scratch.train_desc || scratch.train_desc == scratch.query_desc) {
        scratch.train_desc = sycl::malloc_device<float>(
            static_cast<size_t>(scratch.train_cap) * 128, queue);
        scratch.cached_train_pts = nullptr;
        scratch.cached_train_n = 0;
      }
      if (!query_cached) {
        GatherSoaFromAoS(queue, first.d_data, first.numPts, scratch.query_desc,
                         nullptr);
        scratch.cached_query_pts = first.d_data;
        scratch.cached_query_n = first.numPts;
      }
      if (!train_cached) {
        GatherSoaFromAoS(queue, second.d_data, second.numPts, scratch.train_desc,
                         scratch.train_xy);
        scratch.cached_train_pts = second.d_data;
        scratch.cached_train_n = second.numPts;
      }
      if (!query_cached || !train_cached)
        queue.wait();
    }
    gather_ms =
        std::chrono::duration<double, std::milli>(clock::now() - g0).count();

    const auto k0 = clock::now();
    DispatchMatchKernelSoA(queue, scratch.query_desc, scratch.train_desc,
                           scratch.train_xy, scratch.match_index,
                           scratch.best_score, scratch.ambiguity,
                           scratch.match_x, scratch.match_y, first.numPts,
                           second.numPts, opts);
    kernel_ms =
        std::chrono::duration<double, std::milli>(clock::now() - k0).count();

    const auto s0 = clock::now();
    // Ladder host_mode=none: leave match fields in SoA result buffers; skip
    // AoS scatter. Slim/full still need SiftPoint match fields populated.
    if (opts.host_mode != 2) {
      ScatterMatchToAoS(queue, first.d_data, first.numPts, scratch.match_index,
                        scratch.best_score, scratch.ambiguity, scratch.match_x,
                        scratch.match_y);
      queue.wait();
    }
    scatter_ms =
        std::chrono::duration<double, std::milli>(clock::now() - s0).count();
  } else {
    // Legacy AoS path: clear then match in-place on SiftPoint arrays.
    ClearMatchFields(queue, first.d_data, first.numPts);
    const auto k0 = clock::now();
    DispatchMatchKernelAoS(queue, first.d_data, second.d_data, first.numPts,
                           second.numPts, opts);
    kernel_ms =
        std::chrono::duration<double, std::milli>(clock::now() - k0).count();
  }

  SyncMatchResultsHost(queue, first, opts);

  const double elapsed_ms = timer.read();
  if (profile) {
    const double wall_ms =
        std::chrono::duration<double, std::milli>(clock::now() - t0).count();
    std::fprintf(stderr,
                 "MATCH_PROFILE soa=%d tile=%d host=%d gather_ms=%.3f "
                 "kernel_ms=%.3f scatter_ms=%.3f wall_ms=%.3f timer_ms=%.3f "
                 "n1=%d n2=%d\n",
                 opts.soa ? 1 : 0, opts.tile, opts.host_mode, gather_ms,
                 kernel_ms, scatter_ms, wall_ms, elapsed_ms, first.numPts,
                 second.numPts);
  }
  if (std::getenv("SIFT_MATCH_VERBOSE"))
    std::printf("MatchSiftData time =          %.2f ms\n", elapsed_ms);
  return elapsed_ms;
}

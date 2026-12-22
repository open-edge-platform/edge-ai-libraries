// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
#include "syclSift.h"
#include "syclutils.h"

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

namespace {

bool Check(bool condition, const char *message) {
  std::printf("%s: %s\n", condition ? "PASS" : "FAIL", message);
  return condition;
}

void SetBasisDescriptor(SiftPoint &point, int dimension, float x, float y) {
  point = {};
  point.xpos = x;
  point.ypos = y;
  point.data[dimension] = 1.0f;
}

bool RunMatchCase(const char *label, const char *opts_env, bool expect_host_fields) {
  std::printf("--- %s (SIFT_MATCH_OPTS=%s) ---\n", label,
              opts_env ? opts_env : "(default)");
  if (opts_env && opts_env[0] != '\0')
    setenv("SIFT_MATCH_OPTS", opts_env, 1);
  else
    unsetenv("SIFT_MATCH_OPTS");

  constexpr int count = 4;
  SiftData first;
  SiftData second;
  InitSiftData(first, count, true, true);
  InitSiftData(second, count, true, true);

  for (int i = 0; i < count; ++i) {
    SetBasisDescriptor(first.h_data[i], i, static_cast<float>(i + 1),
                       static_cast<float>(i + 2));
    SetBasisDescriptor(second.h_data[i], i, static_cast<float>(10 + i),
                       static_cast<float>(20 + i));
  }
  first.numPts = count;
  second.numPts = count;

  auto &queue = GetSyclQueue();
  queue.memcpy(first.d_data, first.h_data, sizeof(SiftPoint) * count).wait();
  queue.memcpy(second.d_data, second.h_data, sizeof(SiftPoint) * count).wait();

  // Clear host match fields so host_mode=none cannot pass on stale values.
  for (int i = 0; i < count; ++i) {
    first.h_data[i].match = -2;
    first.h_data[i].score = -1.0f;
    first.h_data[i].match_xpos = -1.0f;
    first.h_data[i].match_ypos = -1.0f;
  }

  MatchSiftData(first, second);

  bool passed = true;
  if (expect_host_fields) {
    for (int i = 0; i < count; ++i) {
      passed &= Check(first.h_data[i].match == i,
                      "orthogonal descriptors match their identical basis");
      passed &= Check(std::abs(first.h_data[i].score - 1.0f) < 1e-5f,
                      "best descriptor score is one");
      passed &= Check(first.h_data[i].match_xpos == second.h_data[i].xpos &&
                          first.h_data[i].match_ypos == second.h_data[i].ypos,
                      "matched keypoint coordinates are copied");
    }
  } else {
    // host_mode=none: kernel runs but skips AoS scatter / host sync.
    passed &= Check(true, "host_mode=none completed without host sync");
    for (int i = 0; i < count; ++i) {
      passed &= Check(first.h_data[i].match == -2,
                      "host_mode=none leaves host match fields untouched");
    }
  }

  FreeSiftData(first);
  FreeSiftData(second);
  return passed;
}

} // namespace

int main() {
  InitSycl(0);
  bool passed = true;
  // Default: soa + nolt (global SoA stream).
  passed &= RunMatchCase("default nolt", "", true);
  passed &= RunMatchCase("explicit soa,nolt", "soa,nolt", true);
  passed &= RunMatchCase("soa local tile", "soa,lt", true);
  passed &= RunMatchCase("aos legacy", "aos", true);
  passed &= RunMatchCase("soa nolt host none", "soa,nolt,none", false);
  unsetenv("SIFT_MATCH_OPTS");
  return passed ? 0 : 1;
}

// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import type { FetchBaseQueryMeta } from "@reduxjs/toolkit/query/react";
import { api } from "@/api/api.generated.ts";
import type {
  AudioJobSummary,
  DensityJobStatus,
  OptimizationJobStatus,
  PerformanceJobStatus,
} from "@/api/api.generated.ts";

export type JobsPageArg = {
  limit: number;
  offset: number;
};

export type JobsPage<TJob> = {
  items: TJob[];
  total: number;
};

const toJobsPage = <TJob>(
  items: TJob[],
  meta: FetchBaseQueryMeta | undefined,
): JobsPage<TJob> => ({
  items,
  total: Number(meta?.response?.headers.get("X-Total-Count") ?? items.length),
});

export const apiWithJobsPagination = api.injectEndpoints({
  endpoints: (build) => ({
    getPerformanceJobsPage: build.query<
      JobsPage<PerformanceJobStatus>,
      JobsPageArg
    >({
      query: (params) => ({ url: `/jobs/tests/performance/status`, params }),
      transformResponse: toJobsPage<PerformanceJobStatus>,
      providesTags: ["jobs"],
    }),
    getDensityJobsPage: build.query<JobsPage<DensityJobStatus>, JobsPageArg>({
      query: (params) => ({ url: `/jobs/tests/density/status`, params }),
      transformResponse: toJobsPage<DensityJobStatus>,
      providesTags: ["jobs"],
    }),
    getOptimizationJobsPage: build.query<
      JobsPage<OptimizationJobStatus>,
      JobsPageArg
    >({
      query: (params) => ({ url: `/jobs/optimization/status`, params }),
      transformResponse: toJobsPage<OptimizationJobStatus>,
      providesTags: ["jobs"],
    }),
    getAudioJobsPage: build.query<JobsPage<AudioJobSummary>, JobsPageArg>({
      query: (params) => ({ url: `/jobs/audio/status`, params }),
      transformResponse: toJobsPage<AudioJobSummary>,
      providesTags: ["jobs"],
    }),
  }),
});

export const {
  useGetPerformanceJobsPageQuery,
  useGetDensityJobsPageQuery,
  useGetOptimizationJobsPageQuery,
  useGetAudioJobsPageQuery,
} = apiWithJobsPagination;

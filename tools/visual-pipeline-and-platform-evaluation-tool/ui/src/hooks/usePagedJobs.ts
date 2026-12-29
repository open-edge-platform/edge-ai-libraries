// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { useState } from "react";
import type { JobsPage, JobsPageArg } from "@/api/jobsPagination.ts";

const JOBS_PAGE_SIZE = 20;
const JOBS_POLLING_INTERVAL_MS = 2000;

type JobsPageQueryHook<TJob> = (
  arg: JobsPageArg,
  options: { pollingInterval: number; skip: boolean },
) => { data?: JobsPage<TJob>; isLoading: boolean };

export const usePagedJobs = <TJob>(
  useJobsPageQuery: JobsPageQueryHook<TJob>,
  { skip }: { skip: boolean },
) => {
  const [page, setPage] = useState(1);
  const { data, isLoading } = useJobsPageQuery(
    { limit: JOBS_PAGE_SIZE, offset: (page - 1) * JOBS_PAGE_SIZE },
    { pollingInterval: JOBS_POLLING_INTERVAL_MS, skip },
  );

  const totalPages = data
    ? Math.max(1, Math.ceil(data.total / JOBS_PAGE_SIZE))
    : page;
  if (page > totalPages) {
    setPage(totalPages);
  }

  return {
    jobs: data?.items,
    total: data?.total ?? 0,
    page,
    totalPages,
    setPage,
    isLoading,
  };
};

// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import type { ReactNode } from "react";
import type { Pipeline, PipelineStreamSpec } from "@/api/api.generated.ts";
import { resolvePipelineVariantLabelFromReference } from "@/features/pipeline-tests/pipelineVariantReference";
import { cn } from "@/lib/utils";

interface DensityResultProps {
  result: {
    per_stream_fps: number | null;
    min_stream_fps: number | null;
    total_streams: number | null;
    streams_per_pipeline: PipelineStreamSpec[] | null;
    details: string[];
  };
  pipelines: Pipeline[];
  /** Whether a run met the FPS floor; otherwise the result is only the last run. */
  floorMet: boolean;
}

const streamCount = (streams: number) =>
  `${streams} ${streams === 1 ? "stream" : "streams"}`;

const Cell = ({
  label,
  highlighted = false,
  children,
}: {
  label: string;
  highlighted?: boolean;
  children: ReactNode;
}) => (
  <div
    className={cn(
      "flex flex-col justify-between gap-1 px-3 py-2",
      highlighted && "bg-success/15",
    )}
  >
    <dt className="text-sm font-medium">{label}</dt>
    <dd className={cn("font-semibold", highlighted ? "text-3xl" : "text-lg")}>
      {children}
    </dd>
  </div>
);

/**
 * The configuration a density test reports. Its four cells sit above the
 * columns of the iteration table, which has the same width.
 */
export const DensityResult = ({
  result,
  pipelines,
  floorMet,
}: DensityResultProps) => {
  const shares = result.streams_per_pipeline ?? [];

  return (
    <div className="text-status-fg">
      {result.details.map((detail) => (
        <p key={detail} className="mb-2 text-sm">
          {detail}
        </p>
      ))}
      <div className="-mb-px grid grid-cols-4 border border-brand-accent/20">
        <div className="flex flex-col justify-center px-3 py-2 text-lg font-semibold">
          {shares.map((item) => {
            const { pipelineName, variantName } =
              resolvePipelineVariantLabelFromReference(pipelines, item.id);
            return (
              <span key={item.id}>
                {variantName
                  ? `${pipelineName} · ${variantName}`
                  : pipelineName}
                {/* With one pipeline the total already says how many streams. */}
                {shares.length > 1 && ` (${streamCount(item.streams ?? 0)})`}
              </span>
            );
          })}
        </div>
        <dl className="contents">
          <Cell label="Streams" highlighted={floorMet}>
            {result.total_streams ?? "N/A"}
          </Cell>
          <Cell label="FPS per stream">
            {result.per_stream_fps?.toFixed(2) ?? "N/A"}
          </Cell>
          <Cell label="Slowest stream FPS">
            {result.min_stream_fps?.toFixed(2) ?? "N/A"}
          </Cell>
        </dl>
      </div>
    </div>
  );
};

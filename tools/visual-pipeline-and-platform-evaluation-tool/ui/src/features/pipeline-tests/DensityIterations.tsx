// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useRef } from "react";
import { Check, Info, X } from "lucide-react";
import type { DensityIteration } from "@/api/api.generated.ts";
import {
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

interface DensityIterationsProps {
  iterations: DensityIteration[];
  /** Whether the test still runs, so the last iteration may be in progress. */
  running: boolean;
  /** Stream count of the reported result; its iteration is marked. */
  resultStreams?: number | null;
}

const IterationResult = ({
  passed,
  running,
  repeated,
}: {
  passed: DensityIteration["passed"];
  running: boolean;
  /** Whether an earlier iteration already ran this stream count. */
  repeated: boolean;
}) => {
  if (passed == null) {
    return running ? (
      <span className="animate-pulse">
        {repeated ? "re-checking…" : "measuring…"}
      </span>
    ) : (
      <span>not finished</span>
    );
  }
  return (
    <>
      {passed ? (
        <Check
          className="inline size-4 text-success"
          role="img"
          aria-label="Passed"
        />
      ) : (
        <X
          className="inline size-4 text-destructive"
          role="img"
          aria-label="Rejected"
        />
      )}
      {repeated && <span className="ml-2">re-check</span>}
    </>
  );
};

/** Explains why a stream count was run a second time. */
const RecheckInfo = ({ streams }: { streams: number }) => (
  <Tooltip>
    <TooltipTrigger asChild>
      <button
        type="button"
        aria-label="About this re-check"
        className="ml-1.5 align-middle focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <Info className="size-3.5" />
      </button>
    </TooltipTrigger>
    <TooltipContent side="top" className="max-w-xs">
      The first run with {streams} {streams === 1 ? "stream" : "streams"} came
      close to the target FPS without reaching it, so the same count was
      measured once more. This run decides.
    </TooltipContent>
  </Tooltip>
);

/** Runs of a density search: stream count, measured FPS and the verdict. */
export const DensityIterations = ({
  iterations,
  running,
  resultStreams,
}: DensityIterationsProps) => {
  const scrollRef = useRef<HTMLDivElement>(null);

  // Keep the newest iteration in view.
  useEffect(() => {
    const scroll = scrollRef.current;
    if (scroll) scroll.scrollTop = scroll.scrollHeight;
  }, [iterations.length]);

  if (iterations.length === 0 && !running) return null;

  // A count can be run twice; the last passing run is the reported one.
  const resultIndex = iterations
    .map((iteration) => iteration.passed && iteration.streams === resultStreams)
    .lastIndexOf(true);

  return (
    // A fixed height, so new rows do not push the page down.
    <div
      ref={scrollRef}
      role="region"
      aria-label="Density test iterations"
      // Focusable, so the list can be scrolled with the keyboard.
      tabIndex={0}
      className="h-56 overflow-y-auto border border-brand-accent/20 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      <table className="w-full table-fixed text-sm text-status-fg">
        {/* Opaque, in the colour of the status panel, so rows scroll under it. */}
        <TableHeader className="sticky top-0 bg-[color-mix(in_srgb,var(--brand-accent)_5%,var(--background))]">
          <TableRow className="hover:bg-transparent [&>th]:px-3 [&>th]:text-status-fg">
            <TableHead>Iteration</TableHead>
            <TableHead>Streams</TableHead>
            <TableHead>FPS per stream</TableHead>
            <TableHead>Result</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {iterations.map((iteration, index) => {
            const repeated = iterations
              .slice(0, index)
              .some((earlier) => earlier.streams === iteration.streams);
            return (
              <TableRow
                // The list only grows, so the position identifies a run.
                key={index}
                className={cn(
                  "[&>td]:px-3",
                  index === resultIndex &&
                    "bg-success/15 font-medium hover:bg-success/20",
                )}
              >
                <TableCell>{index + 1}</TableCell>
                <TableCell>{iteration.streams}</TableCell>
                <TableCell>
                  {iteration.per_stream_fps?.toFixed(2) ?? "–"}
                </TableCell>
                <TableCell>
                  <IterationResult
                    passed={iteration.passed}
                    running={running}
                    repeated={repeated}
                  />
                  {repeated && <RecheckInfo streams={iteration.streams} />}
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </table>
    </div>
  );
};

// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { Layers } from "lucide-react";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  isRunPhase,
  MEASURING_RUN_PHASE,
  RUN_PHASE_CAPTION_HEIGHT,
  RUN_PHASES,
} from "@/features/metrics/runPhases";
import { cn } from "@/lib/utils";
import { useAppDispatch, useAppSelector } from "@/store/hooks.ts";
import {
  selectRunPhasesVisible,
  toggleRunPhases,
} from "@/store/reducers/uiConfig.ts";

const CAPTION_FONT_SIZE = 10;
// Approximate width of one caption character at CAPTION_FONT_SIZE.
const CAPTION_CHAR_WIDTH = 5.5;
const CAPTION_PADDING = 4;

interface ChartPoint {
  x?: number | null;
  payload?: { phase?: unknown; streams?: unknown };
}

/** The part of the recharts chart state that `Customized` passes down. */
interface RunPhaseOverlayProps {
  offset?: { top?: number; height?: number };
  formattedGraphicalItems?: ReadonlyArray<{
    props?: { points?: ReadonlyArray<ChartPoint> };
  }>;
}

interface PhaseBand {
  phase: number;
  streams?: number;
  start: number;
  end: number;
}

/** Consecutive points of one phase; `phase` is undefined outside a run. */
interface PhaseRun {
  phase?: number;
  streams?: number;
  first: number;
  last: number;
}

const toBands = (points: ReadonlyArray<ChartPoint>): PhaseBand[] => {
  const runs: PhaseRun[] = [];
  for (const point of points) {
    if (typeof point.x !== "number") continue;
    const { phase: rawPhase, streams: rawStreams } = point.payload ?? {};
    const phase = isRunPhase(rawPhase) ? rawPhase : undefined;
    const streams =
      phase !== undefined && typeof rawStreams === "number"
        ? rawStreams
        : undefined;
    const run = runs[runs.length - 1];
    if (run && run.phase === phase && run.streams === streams) {
      run.last = point.x;
    } else {
      runs.push({ phase, streams, first: point.x, last: point.x });
    }
  }

  // The line between two phases belongs to the one that is not measured.
  const edges = runs
    .slice(1)
    .map((run, index) =>
      run.phase === MEASURING_RUN_PHASE ? run.first : runs[index].last,
    );

  return runs.flatMap(({ phase, streams, first, last }, index) => {
    const start = edges[index - 1] ?? first;
    const end = edges[index] ?? last;
    return phase !== undefined && end > start
      ? [{ phase, streams, start, end }]
      : [];
  });
};

// The legend names the phases; only a measured band says how many streams ran.
const captionFor = (band: PhaseBand): string | undefined => {
  if (band.phase !== MEASURING_RUN_PHASE || !band.streams) return undefined;
  const available = band.end - band.start - 2 * CAPTION_PADDING;
  return [
    `${band.streams} ${band.streams === 1 ? "stream" : "streams"}`,
    String(band.streams),
  ].find((text) => text.length * CAPTION_CHAR_WIDTH <= available);
};

/** Tints each run phase behind the chart line; the stream count sits above. */
export const RunPhaseOverlay = ({
  offset,
  formattedGraphicalItems,
}: RunPhaseOverlayProps) => {
  const points = formattedGraphicalItems?.[0]?.props?.points;
  const top = offset?.top;
  const height = offset?.height;
  if (!points || top === undefined || height === undefined) return null;

  return (
    <g pointerEvents="none">
      {toBands(points).map((band) => {
        const { color } = RUN_PHASES[band.phase];
        const caption = captionFor(band);
        return (
          <g key={band.start}>
            <rect
              x={band.start}
              y={top}
              width={band.end - band.start}
              height={height}
              fill={color}
              fillOpacity={0.12}
            />
            <line
              x1={band.start}
              x2={band.start}
              y1={top - RUN_PHASE_CAPTION_HEIGHT}
              y2={top + height}
              stroke={color}
              strokeOpacity={0.8}
              strokeDasharray="3 3"
            />
            {caption && (
              <text
                x={band.start + CAPTION_PADDING}
                y={top - 4}
                fontSize={CAPTION_FONT_SIZE}
                fill="var(--color-muted-foreground)"
              >
                {caption}
              </text>
            )}
          </g>
        );
      })}
    </g>
  );
};

interface RunPhaseLegendProps {
  phases: number[];
  className?: string;
}

export const RunPhaseLegend = ({ phases, className }: RunPhaseLegendProps) => (
  <ul
    className={cn(
      "flex gap-3 text-[0.625rem] leading-4 text-muted-foreground",
      className,
    )}
  >
    {phases.map((phase) => (
      <li key={phase} className="flex items-center gap-1">
        <span
          aria-hidden="true"
          className="h-2 w-2 opacity-50"
          style={{ backgroundColor: RUN_PHASES[phase].color }}
        />
        {RUN_PHASES[phase].label}
      </li>
    ))}
  </ul>
);

/** Shows or hides the run phases on every chart; the choice is kept. */
export const RunPhaseToggle = () => {
  const visible = useAppSelector(selectRunPhasesVisible);
  const dispatch = useAppDispatch();

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label="Show run phases"
          aria-pressed={visible}
          onClick={() => dispatch(toggleRunPhases())}
          className={cn(
            "shrink-0 transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            visible ? "text-foreground" : "text-muted-foreground/60",
          )}
        >
          <Layers className="size-4" />
        </button>
      </TooltipTrigger>
      <TooltipContent side="top" align="end" className="max-w-xs">
        <p className="font-semibold">
          {visible ? "Hide run phases" : "Show run phases"}
        </p>
        <p>
          Marks when the streams of a run start, warm up, are measured and stop.
          Only the Measuring phase counts towards the result.
        </p>
      </TooltipContent>
    </Tooltip>
  );
};

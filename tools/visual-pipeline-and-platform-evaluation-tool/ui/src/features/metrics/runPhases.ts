// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

interface RunPhase {
  label: string;
  color: string;
}

// Keyed by the `pipeline_run` phase the backend runner pushes with the live FPS.
export const RUN_PHASES: Record<number, RunPhase> = {
  1: { label: "Starting streams", color: "var(--color-yellow-chart)" },
  2: { label: "Warm-up", color: "var(--color-orange-chart)" },
  3: { label: "Measuring", color: "var(--color-green-chart)" },
  4: { label: "Stopping", color: "var(--color-muted-foreground)" },
};

export const MEASURING_RUN_PHASE = 3;

/** Space above the plot area that the stream-count captions need. */
export const RUN_PHASE_CAPTION_HEIGHT = 13;

export const isRunPhase = (phase: unknown): phase is number =>
  typeof phase === "number" && phase in RUN_PHASES;

/** Run phases that occur in the chart data, in the order they happen. */
export const presentRunPhases = (
  data: ReadonlyArray<Record<string, unknown>>,
): number[] =>
  Array.from(
    new Set(data.map((point) => point.phase).filter(isRunPhase)),
  ).sort();

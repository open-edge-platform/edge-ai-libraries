import { useEffect, useRef, useState } from "react";
import { useMetrics } from "@/features/metrics/useMetrics";
import { useAppSelector } from "@/store/hooks.ts";
import { selectIsConnected } from "@/store/reducers/metrics.ts";

export interface GpuMetrics {
  compute?: number;
  render?: number;
  copy?: number;
  video?: number;
  videoEnhance?: number;
  frequency?: number;
  gpuPower?: number;
  pkgPower?: number;
}

export interface MetricHistoryPoint {
  timestamp: number;
  fps?: number;
  runPhase?: number;
  runStreams?: number;
  cpu?: number;
  cpuUser?: number;
  cpuSystem?: number;
  cpuIdle?: number;
  cpuAvgFrequency?: number;
  cpuTemp?: number;
  memory?: number;
  npuUsage?: number;
  npuFrequency?: number;
  npuPower?: number;
  npuTemperature?: number;
  latencyAvg?: number;
  latencyMin?: number;
  latencyMax?: number;
  vlmTtftMs?: number;
  vlmTpotMs?: number;
  vlmGenerateDurationMs?: number;
  gpus: Record<string, GpuMetrics>;
}

const MAX_HISTORY_WINDOW_MS = 60_000;

export const useMetricHistory = () => {
  const metrics = useMetrics();
  const isConnected = useAppSelector(selectIsConnected);
  const [history, setHistory] = useState<MetricHistoryPoint[]>([]);
  const lastUpdateRef = useRef<number>(0);

  useEffect(() => {
    if (!isConnected) {
      return;
    }

    const now = Date.now();

    if (now - lastUpdateRef.current < 1000) {
      return;
    }

    lastUpdateRef.current = now;

    setHistory((prev) => {
      const gpus: Record<string, GpuMetrics> = {};
      metrics.availableGpuIds.forEach((gpuId) => {
        const gpuMetric = metrics.gpuDetailedMetrics[gpuId];
        gpus[gpuId] = {
          compute: gpuMetric?.compute,
          render: gpuMetric?.render,
          copy: gpuMetric?.copy,
          video: gpuMetric?.video,
          videoEnhance: gpuMetric?.videoEnhance,
          frequency: gpuMetric?.frequency,
          gpuPower: gpuMetric?.gpuPower,
          pkgPower: gpuMetric?.pkgPower,
        };
      });

      const newPoint: MetricHistoryPoint = {
        timestamp: now,
        fps: metrics.fps,
        runPhase: metrics.runPhase,
        runStreams: metrics.runStreams,
        cpu: metrics.cpu,
        cpuUser: metrics.cpuDetailed.user,
        cpuIdle: metrics.cpuDetailed.idle,
        cpuAvgFrequency: metrics.cpuDetailed.avgFrequency,
        cpuTemp: metrics.cpuDetailed.temp,
        memory: metrics.memory,
        npuUsage: metrics.npu || undefined,
        npuFrequency: metrics.npuDetailed.frequency,
        npuPower: metrics.npuDetailed.power,
        npuTemperature: metrics.npuDetailed.temperature,
        latencyAvg: metrics.latency?.avgMs,
        latencyMin: metrics.latency?.minMs,
        latencyMax: metrics.latency?.maxMs,
        vlmTtftMs: metrics.vlm?.ttftMs,
        vlmTpotMs: metrics.vlm?.tpotMs,
        vlmGenerateDurationMs: metrics.vlm?.generateDurationMs,
        gpus,
      };

      const updated = [...prev, newPoint];
      const cutoff = now - MAX_HISTORY_WINDOW_MS;
      return updated.filter((point) => point.timestamp >= cutoff);
    });
  }, [
    isConnected,
    metrics.fps,
    metrics.runPhase,
    metrics.runStreams,
    metrics.cpu,
    metrics.cpuDetailed.user,
    metrics.cpuDetailed.idle,
    metrics.cpuDetailed.avgFrequency,
    metrics.cpuDetailed.temp,
    metrics.memory,
    metrics.npu,
    metrics.npuDetailed,
    metrics.availableGpuIds,
    metrics.gpuDetailedMetrics,
    metrics.latency,
    metrics.vlm,
  ]);

  return history;
};

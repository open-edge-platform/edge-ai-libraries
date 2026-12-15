// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import type { CarbonIconType } from '@carbon/icons-react';
import { Chip, DataBase, MachineLearning, Meter, ChartLineSmooth } from '@carbon/icons-react';
import type { TFunction } from 'i18next';
import {
  compareIds,
  HardwareInfo,
  labelGpus,
  MetricSample,
  MetricState,
  StreamDevices,
} from '../../utils/systemMetrics';

export type RailMetricKind = 'percent' | 'rate';

export interface RailMetric {
  key: string;
  /** Short series name, e.g. "CPU" or "GPU.0". */
  name: string;
  /** Hardware model, e.g. "Intel® Core™ Ultra 9 285H". */
  detail?: string;
  icon: CarbonIconType;
  kind: RailMetricKind;
  /** CSS custom property (or literal colour) used for history charts. */
  color: string;
  value: number | null | undefined;
  read: (sample: MetricSample) => number | null | undefined;
  /** The device is installed but the stream carries no series for it. */
  noTelemetry?: boolean;
}

const GPU_COLORS = [
  'var(--oep-electric-rust)',
  'var(--oep-electric-coral)',
  'var(--oep-energy-blue-shade-1)',
  'var(--oep-electric-moss)',
];

const gpuDetail = (model: string | undefined, kind: string | undefined, t: TFunction) => {
  if (!model) return undefined;
  const kindLabel = kind === 'igpu' ? t('railIntegratedGpu') : kind === 'dgpu' ? t('railDiscreteGpu') : '';
  return kindLabel ? `${model} (${kindLabel})` : model;
};

/**
 * Rows for the rail, in display order. GPUs come from the stream; installed
 * GPUs the stream never reported are listed after them without a value.
 */
export const buildRailMetrics = (
  latest: Partial<MetricState>,
  hardware: HardwareInfo | undefined,
  t: TFunction,
  streamDevices?: StreamDevices,
  options: { embeddings?: boolean } = {},
): RailMetric[] => {
  const rows: RailMetric[] = [
    {
      key: 'cpu',
      name: t('railCpu'),
      detail: hardware?.cpu ?? streamDevices?.cpuModel,
      icon: Chip,
      kind: 'percent',
      color: 'var(--oep-primary)',
      value: latest.cpu,
      read: (s) => s.cpu,
    },
  ];

  const gpuIds = Object.keys(latest.gpus ?? {}).sort(compareIds);
  const gpuLabels = labelGpus(gpuIds, hardware, streamDevices?.gpuDrivers);
  gpuLabels.streamed.forEach((gpu, index) => {
    rows.push({
      key: `gpu:${gpu.id}`,
      name: gpu.name,
      detail: gpuDetail(gpu.model, gpu.kind, t),
      icon: Meter,
      kind: 'percent',
      color: GPU_COLORS[index % GPU_COLORS.length],
      value: latest.gpus?.[gpu.id],
      read: (s) => s.gpus?.[gpu.id],
    });
  });
  // Only once the stream is flowing, so a slow first sample doesn't flag every GPU.
  if (latest.cpu !== undefined || gpuIds.length > 0) {
    gpuLabels.unmatched.forEach((device, index) => {
      rows.push({
        key: `gpu-device:${device.id}`,
        name: t('railGpu'),
        detail: gpuDetail(device.model, device.kind, t),
        icon: Meter,
        kind: 'percent',
        color: GPU_COLORS[(gpuIds.length + index) % GPU_COLORS.length],
        value: null,
        read: () => null,
        noTelemetry: true,
      });
    });
  }

  if (latest.npu !== undefined && latest.npu !== null) {
    rows.push({
      key: 'npu',
      name: t('railNpu'),
      detail: hardware?.npu,
      icon: MachineLearning,
      kind: 'percent',
      color: 'var(--oep-success)',
      value: latest.npu,
      read: (s) => s.npu,
    });
  }

  const memoryDetail =
    hardware?.memoryGiB !== undefined
      ? [`${Math.round(hardware.memoryGiB)} GiB`, hardware.memoryType].filter(Boolean).join(' ')
      : undefined;
  rows.push({
    key: 'memory',
    name: t('railMemory'),
    detail: memoryDetail,
    icon: DataBase,
    kind: 'percent',
    color: 'var(--oep-carbon)',
    value: latest.ram,
    read: (s) => s.ram,
  });

  // Only search deployments publish an embedding rate; it has no 0-100 scale.
  // Data prep reports it only while videos or live streams are being embedded,
  // so search deployments keep the row and mark it idle in between.
  const hasRate = latest.embeddingsPerSecond !== undefined && latest.embeddingsPerSecond !== null;
  if (hasRate || options.embeddings) {
    rows.push({
      key: 'embeddings',
      name: t('railEmbeddings'),
      detail: hasRate ? undefined : t('railEmbeddingsIdle'),
      icon: ChartLineSmooth,
      kind: 'rate',
      color: 'var(--oep-energy-blue-shade-1)',
      value: latest.embeddingsPerSecond,
      read: (s) => s.embeddingsPerSecond,
    });
  }

  return rows;
};

export const formatMetricValue = (metric: Pick<RailMetric, 'kind'>, value: number | null | undefined, t: TFunction) => {
  if (value === null || value === undefined || !Number.isFinite(value)) return '–';
  return metric.kind === 'rate' ? t('railRate', { value: value.toFixed(1) }) : `${value.toFixed(1)}%`;
};

export interface SeriesStats {
  min: number;
  avg: number;
  max: number;
}

export const seriesStats = (values: (number | null | undefined)[]): SeriesStats | null => {
  const finite = values.filter((v): v is number => typeof v === 'number' && Number.isFinite(v));
  if (finite.length === 0) return null;
  const sum = finite.reduce((total, v) => total + v, 0);
  return { min: Math.min(...finite), avg: sum / finite.length, max: Math.max(...finite) };
};

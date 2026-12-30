// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

/**
 * Parsing helpers for the Metrics Manager feeds the right rail consumes:
 * the SSE sample stream (`/metrics-manager/metrics/stream`) and the hardware
 * inventory (`/metrics-manager/api/v1/capabilities`). Everything here is pure
 * so it can be unit tested without a live service.
 */

export const METRICS_HEALTH_URL = '/metrics-manager/health';
export const METRICS_STREAM_URL = '/metrics-manager/metrics/stream';
export const METRICS_CAPABILITIES_URL = '/metrics-manager/api/v1/capabilities';

/** Metrics Manager polls once a second, so 300 samples is ~5 minutes of history. */
export const HISTORY_LIMIT = 300;

export type MetricState = {
  cpu: number | null;
  ram: number | null;
  gpu: number | null;
  npu: number | null;
  embeddingsPerSecond?: number | null;
  gpus?: Record<string, number>;
};

export interface MetricSample extends Partial<MetricState> {
  t: number;
}

const sanitizeMetricKey = (value: unknown): string | null => {
  if (typeof value !== 'string') return null;
  const normalized = value.trim().toUpperCase();
  if (!normalized) return null;
  if (normalized === '__PROTO__' || normalized === 'CONSTRUCTOR' || normalized === 'PROTOTYPE') {
    return null;
  }
  if (!/^[A-Z0-9_-]{1,32}$/.test(normalized)) {
    return null;
  }
  return normalized;
};

const sanitizeGpuId = (value: unknown): string => {
  if (typeof value !== 'string') return '0';
  const normalized = value.trim();
  return /^[A-Za-z0-9_.-]{1,32}$/.test(normalized) && !/^(__proto__|constructor|prototype)$/i.test(normalized)
    ? normalized
    : '0';
};

const clampPercent = (value: number): number => Math.min(100, Math.max(0, value));

type StreamMetric = {
  name?: unknown;
  labels?: unknown;
  value?: unknown;
};

/** Reduces one SSE payload to the utilization values the UI shows. */
export const extractMetricState = (payload: unknown): Partial<MetricState> => {
  const metricsArray = Array.isArray(payload) ? payload : (payload as { metrics?: unknown } | null)?.metrics;
  if (!Array.isArray(metricsArray)) return {};

  const next: Partial<MetricState> = {};
  const cpu: { idle?: number; user?: number; system?: number } = {};
  const gpuEngineUsage: Record<string, Record<string, number>> = Object.create(null) as Record<
    string,
    Record<string, number>
  >;

  metricsArray.forEach((rawMetric: StreamMetric) => {
    if (!rawMetric || typeof rawMetric !== 'object') return;
    const name = typeof rawMetric.name === 'string' ? rawMetric.name : '';
    const labels =
      rawMetric.labels && typeof rawMetric.labels === 'object' ? (rawMetric.labels as Record<string, unknown>) : {};
    const value = rawMetric.value;
    if (typeof value !== 'number' || !Number.isFinite(value)) return;
    // Per-core CPU series (cpu0, cpu1, ...) would overwrite the aggregate.
    const isCpuTotal = labels.cpu === undefined || labels.cpu === 'cpu-total';

    switch (name) {
      case 'cpu_usage_idle':
        if (isCpuTotal) cpu.idle = value;
        break;
      case 'cpu_usage_user':
        if (isCpuTotal) cpu.user = value;
        break;
      case 'cpu_usage_system':
        if (isCpuTotal) cpu.system = value;
        break;
      case 'mem_used_percent':
        next.ram = value;
        break;
      case 'gpu_engine_usage_usage': {
        const safeEngineKey = sanitizeMetricKey(labels.engine);
        if (safeEngineKey) {
          const gpuId = sanitizeGpuId(labels.gpu_id);
          const engines = gpuEngineUsage[gpuId] ?? (Object.create(null) as Record<string, number>);
          engines[safeEngineKey] = value;
          gpuEngineUsage[gpuId] = engines;
        }
        break;
      }
      case 'npu_utilization':
        next.npu = value;
        break;
      case 'dataprep_embeddings_per_second':
      case 'dataprep_embeddings_per_second_value':
        next.embeddingsPerSecond = value;
        break;
      default:
        break;
    }
  });

  // Busy time is everything that is not idle (user, system, iowait, irq, ...).
  if (cpu.idle !== undefined) {
    next.cpu = clampPercent(100 - cpu.idle);
  } else if (cpu.user !== undefined || cpu.system !== undefined) {
    next.cpu = clampPercent((cpu.user ?? 0) + (cpu.system ?? 0));
  }

  const gpuUsage = Object.fromEntries(
    Object.entries(gpuEngineUsage).map(([gpuId, engines]) => [gpuId, Math.max(...Object.values(engines))]),
  );
  if (Object.keys(gpuUsage).length > 0) {
    next.gpu = Math.max(...Object.values(gpuUsage));
    next.gpus = gpuUsage;
  }

  return next;
};

/** Device identity carried as labels on the stream, as opposed to sampled values. */
export interface StreamDevices {
  /** Kernel driver per `gpu_id` ("i915", "xe"), when the collector reports it. */
  gpuDrivers: Record<string, string>;
  /** CPU model from the `platform_logical_cpus` series. */
  cpuModel?: string;
}

const sanitizeDriver = (value: unknown): string | undefined =>
  typeof value === 'string' && /^[a-z0-9_-]{1,32}$/i.test(value.trim()) ? value.trim().toLowerCase() : undefined;

/** Reads device identity labels from one SSE payload. */
export const extractStreamDevices = (payload: unknown): StreamDevices => {
  const devices: StreamDevices = { gpuDrivers: Object.create(null) as Record<string, string> };
  const metricsArray = Array.isArray(payload) ? payload : (payload as { metrics?: unknown } | null)?.metrics;
  if (!Array.isArray(metricsArray)) return devices;

  metricsArray.forEach((rawMetric: StreamMetric) => {
    if (!rawMetric || typeof rawMetric !== 'object' || !rawMetric.labels || typeof rawMetric.labels !== 'object') {
      return;
    }
    const labels = rawMetric.labels as Record<string, unknown>;
    if (rawMetric.name === 'gpu_engine_usage_usage') {
      const driver = sanitizeDriver(labels.driver);
      if (driver) devices.gpuDrivers[sanitizeGpuId(labels.gpu_id)] = driver;
    } else if (rawMetric.name === 'platform_logical_cpus' && !devices.cpuModel) {
      devices.cpuModel = prettifyModel(labels.model);
    }
  });
  return devices;
};

export const sameStreamDevices = (left: StreamDevices, right: StreamDevices): boolean => {
  if (left.cpuModel !== right.cpuModel) return false;
  const leftIds = Object.keys(left.gpuDrivers);
  return (
    leftIds.length === Object.keys(right.gpuDrivers).length &&
    leftIds.every((id) => left.gpuDrivers[id] === right.gpuDrivers[id])
  );
};

/** Appends a sample, dropping the oldest ones past `limit`. Returns a new array. */
export const appendSample = (history: MetricSample[], sample: MetricSample, limit = HISTORY_LIMIT): MetricSample[] => {
  const next = history.length >= limit ? history.slice(history.length - limit + 1) : history.slice();
  next.push(sample);
  return next;
};

export const compareIds = (left: string, right: string): number =>
  left.localeCompare(right, undefined, { numeric: true });

// ── Hardware inventory ────────────────────────────────────────────────

export type DeviceKind = 'cpu' | 'igpu' | 'dgpu' | 'npu';

export interface HardwareDevice {
  /** DRM card name for GPUs ("card1"). */
  id: string;
  kind: DeviceKind;
  model: string;
  /** Kernel driver, reported by the expanded capabilities profile. */
  driver?: string;
}

export interface HardwareInfo {
  cpu?: string;
  npu?: string;
  /** Integrated and discrete GPUs, sorted by DRM card id. */
  gpus: HardwareDevice[];
  memoryGiB?: number;
  memoryType?: string;
}

const MAX_MODEL_LENGTH = 96;

/** "Intel(R) Core(TM) Ultra 9 285H" -> "Intel® Core™ Ultra 9 285H". */
export const prettifyModel = (value: unknown): string | undefined => {
  if (typeof value !== 'string') return undefined;
  const cleaned = value
    .replace(/\(R\)/gi, '®')
    .replace(/\(TM\)/gi, '™')
    .replace(/\s+/g, ' ')
    .trim();
  if (!cleaned) return undefined;
  return cleaned.length > MAX_MODEL_LENGTH ? `${cleaned.slice(0, MAX_MODEL_LENGTH - 1)}…` : cleaned;
};

const isDeviceKind = (value: unknown): value is DeviceKind =>
  value === 'cpu' || value === 'igpu' || value === 'dgpu' || value === 'npu';

/** Extracts device model names and installed memory from a capabilities response. */
export const parseCapabilities = (payload: unknown): HardwareInfo => {
  const info: HardwareInfo = { gpus: [] };
  if (!payload || typeof payload !== 'object') return info;
  const body = payload as { devices?: unknown; platform?: unknown };

  if (Array.isArray(body.devices)) {
    body.devices.forEach((raw) => {
      if (!raw || typeof raw !== 'object') return;
      const device = raw as Record<string, unknown>;
      if (device.present === false || !isDeviceKind(device.category)) return;
      const model = prettifyModel(device.commercial_reference) ?? prettifyModel(device.model);
      if (!model) return;
      const id = typeof device.id === 'string' ? device.id : '';
      if (device.category === 'cpu') info.cpu ??= model;
      else if (device.category === 'npu') info.npu ??= model;
      else info.gpus.push({ id, kind: device.category, model, driver: sanitizeDriver(device.driver) });
    });
    info.gpus.sort((a, b) => compareIds(a.id, b.id));
  }

  const memory = (body.platform as { system_memory?: unknown } | undefined)?.system_memory;
  if (memory && typeof memory === 'object') {
    const { installed_gib: gib, type } = memory as { installed_gib?: unknown; type?: unknown };
    if (typeof gib === 'number' && Number.isFinite(gib) && gib > 0) info.memoryGiB = gib;
    if (typeof type === 'string' && /^[A-Za-z0-9 -]{1,16}$/.test(type.trim())) info.memoryType = type.trim();
  }

  return info;
};

export interface GpuLabel {
  /** `gpu_id` as reported in the metrics stream. */
  id: string;
  /** Short series name, e.g. "GPU.0". */
  name: string;
  model?: string;
  kind?: Extract<DeviceKind, 'igpu' | 'dgpu'>;
}

export interface GpuLabels {
  /** One entry per stream `gpu_id`, sorted by id. */
  streamed: GpuLabel[];
  /** Inventory GPUs that certainly have no stream series. */
  unmatched: HardwareDevice[];
}

const driversAgree = (left?: string, right?: string) => !left || !right || left === right;

/**
 * Pairs `gpu_id`s from the metrics stream with capabilities devices.
 *
 * The two sources number GPUs differently (`gpu_id` is the render node index,
 * capabilities use the DRM card name), but both follow PCI probe order. So:
 *
 * 1. When the counts agree and no pair has conflicting drivers, pair them in
 *    sorted order.
 * 2. Otherwise pair within each kernel driver, again only where the counts
 *    agree (e.g. one i915 iGPU plus one xe dGPU whose telemetry is missing).
 *
 * Anything still ambiguous keeps its generic name rather than risk
 * attributing load to the wrong card.
 */
export const labelGpus = (
  gpuIds: string[],
  hardware?: HardwareInfo,
  drivers: Record<string, string> = {},
): GpuLabels => {
  const ids = [...gpuIds].sort(compareIds);
  const devices = hardware?.gpus ?? [];
  const pairs = new Map<string, HardwareDevice>();

  if (ids.length === devices.length && ids.every((id, index) => driversAgree(drivers[id], devices[index].driver))) {
    ids.forEach((id, index) => pairs.set(id, devices[index]));
  } else {
    const groups = new Map<string, { ids: string[]; devices: HardwareDevice[] }>();
    const group = (driver: string) => {
      const existing = groups.get(driver);
      if (existing) return existing;
      const created = { ids: [] as string[], devices: [] as HardwareDevice[] };
      groups.set(driver, created);
      return created;
    };
    ids.forEach((id) => {
      if (drivers[id]) group(drivers[id]).ids.push(id);
    });
    devices.forEach((device) => {
      if (device.driver) group(device.driver).devices.push(device);
    });
    groups.forEach((entry) => {
      if (entry.ids.length === entry.devices.length) {
        entry.ids.forEach((id, index) => pairs.set(id, entry.devices[index]));
      }
    });
  }

  // A device is only reported as silent when that is certain: every stream
  // GPU found its device, or no stream GPU uses the device's driver.
  const used = new Set(pairs.values());
  const allPaired = pairs.size === ids.length;
  const streamDrivers = ids.every((id) => drivers[id]) ? new Set(ids.map((id) => drivers[id])) : undefined;
  return {
    streamed: ids.map((id) => {
      const device = pairs.get(id);
      return {
        id,
        name: `GPU.${id}`,
        model: device?.model,
        kind: device?.kind as GpuLabel['kind'],
      };
    }),
    unmatched: devices.filter(
      (device) =>
        !used.has(device) &&
        (allPaired ||
          (device.driver !== undefined && streamDrivers !== undefined && !streamDrivers.has(device.driver))),
    ),
  };
};

export const formatPercent = (value: number | null | undefined): string =>
  value === null || value === undefined || Number.isNaN(value) ? '–' : `${value.toFixed(1)}%`;

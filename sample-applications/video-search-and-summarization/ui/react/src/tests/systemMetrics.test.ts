// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { describe, expect, it } from 'vitest';
import {
  appendSample,
  extractMetricState,
  extractStreamDevices,
  labelGpus,
  parseCapabilities,
  prettifyModel,
} from '../utils/systemMetrics';

describe('extractMetricState', () => {
  it('maps Metrics Manager SSE names to UI state', () => {
    const state = extractMetricState({
      metrics: [
        { name: 'cpu_usage_idle', labels: { cpu: 'cpu-total' }, value: 87.5 },
        { name: 'cpu_usage_user', labels: { cpu: 'cpu-total' }, value: 10 },
        { name: 'mem_used_percent', labels: {}, value: 45.25 },
        { name: 'gpu_engine_usage_usage', labels: { engine: 'compute', gpu_id: '0' }, value: 71 },
        { name: 'npu_utilization', labels: {}, value: 33 },
        { name: 'dataprep_embeddings_per_second', labels: {}, value: 9.5 },
      ],
    });

    expect(state).toEqual({
      cpu: 12.5,
      ram: 45.25,
      gpu: 71,
      npu: 33,
      embeddingsPerSecond: 9.5,
      gpus: { 0: 71 },
    });
  });

  it('derives CPU busy time from idle, ignoring per-core series', () => {
    expect(
      extractMetricState({
        metrics: [
          { name: 'cpu_usage_idle', labels: { cpu: 'cpu0' }, value: 0 },
          { name: 'cpu_usage_idle', labels: { cpu: 'cpu-total' }, value: 94 },
        ],
      }).cpu,
    ).toBeCloseTo(6);
  });

  it('falls back to user + system when idle is missing', () => {
    expect(
      extractMetricState({
        metrics: [
          { name: 'cpu_usage_user', labels: { cpu: 'cpu-total' }, value: 5 },
          { name: 'cpu_usage_system', labels: { cpu: 'cpu-total' }, value: 1.5 },
        ],
      }).cpu,
    ).toBe(6.5);
  });

  it('reports each GPU as its busiest engine', () => {
    const state = extractMetricState({
      metrics: [
        { name: 'gpu_engine_usage_usage', labels: { engine: 'compute', gpu_id: '0' }, value: 71 },
        { name: 'gpu_engine_usage_usage', labels: { engine: 'render', gpu_id: '0' }, value: 12 },
        { name: 'gpu_engine_usage_usage', labels: { engine: 'compute', gpu_id: '1' }, value: 8 },
        { name: 'gpu_engine_usage_usage', labels: { engine: 'render', gpu_id: '1' }, value: 17 },
      ],
    });

    expect(state).toMatchObject({ gpu: 71, gpus: { 0: 71, 1: 17 } });
  });

  it('ignores malformed, non-finite, and unsafe samples', () => {
    const state = extractMetricState({
      metrics: [
        null,
        { name: 'cpu_usage_user', value: Number.NaN },
        { name: 'gpu_engine_usage_usage', labels: { engine: '__proto__' }, value: 10 },
        { name: 'gpu_engine_usage_usage', labels: { engine: 'render', gpu_id: '__proto__' }, value: 10 },
        { name: 'npu_utilization', value: 'not-a-number' },
      ],
    });

    expect(state).toEqual({ gpu: 10, gpus: { 0: 10 } });
    expect(Object.prototype).not.toHaveProperty('RENDER');
  });

  it('accepts the Prometheus value suffix used by some Telegraf versions', () => {
    expect(
      extractMetricState({ metrics: [{ name: 'dataprep_embeddings_per_second_value', value: 4.25 }] }),
    ).toMatchObject({ embeddingsPerSecond: 4.25 });
  });
});

describe('extractStreamDevices', () => {
  // Shape of a Metrics Manager 2026.3 sample: GPU series carry the kernel
  // driver, per-client series share the gpu_id, and the CPU model rides on
  // platform_logical_cpus.
  const payload = {
    metrics: [
      { name: 'platform_logical_cpus', labels: { arch: 'amd64', model: 'Intel(R) Core(TM) Ultra 9 285H' }, value: 16 },
      { name: 'gpu_engine_usage_usage', labels: { driver: 'i915', engine: 'render', gpu_id: '0' }, value: 4 },
      { name: 'gpu_engine_usage_usage', labels: { driver: 'xe', engine: 'compute', gpu_id: '1' }, value: 90 },
      { name: 'gpu_client_engine_usage', labels: { comm: 'ovms', driver: 'xe', gpu_id: '1', pid: '42' }, value: 88 },
      { name: 'gpu_engine_usage_usage', labels: { driver: 'bad driver!', engine: 'render', gpu_id: '2' }, value: 1 },
    ],
  };

  it('reads GPU drivers and the CPU model', () => {
    expect(extractStreamDevices(payload)).toEqual({
      gpuDrivers: { 0: 'i915', 1: 'xe' },
      cpuModel: 'Intel® Core™ Ultra 9 285H',
    });
  });

  it('keeps per-client GPU series out of utilization', () => {
    expect(extractMetricState(payload)).toEqual({ gpu: 90, gpus: { 0: 4, 1: 90, 2: 1 } });
  });

  it('tolerates payloads without identity labels', () => {
    expect(extractStreamDevices(null)).toEqual({ gpuDrivers: {} });
    expect(extractStreamDevices({ metrics: [{ name: 'platform_logical_cpus', labels: { model: 7 } }] })).toEqual({
      gpuDrivers: {},
    });
  });
});

describe('appendSample', () => {
  it('keeps at most `limit` samples, dropping the oldest', () => {
    let history = [] as ReturnType<typeof appendSample>;
    for (let t = 1; t <= 5; t += 1) history = appendSample(history, { t, cpu: t }, 3);
    expect(history.map((s) => s.t)).toEqual([3, 4, 5]);
  });
});

describe('capabilities', () => {
  const capabilities = {
    platform: { system_memory: { installed_gib: 62.12, type: 'DDR5' } },
    devices: [
      { id: 'cpu', category: 'cpu', present: true, model: 'Intel(R) Core(TM) Ultra 9 285H' },
      { id: 'card1', category: 'igpu', present: true, commercial_reference: 'Intel Graphics' },
      { id: 'card0', category: 'dgpu', present: true, model: 'Intel(R) Arc(TM) B580' },
      { id: '0000:00:0b.0', category: 'npu', present: true, model: 'Intel NPU' },
      { id: 'card9', category: 'dgpu', present: false, model: 'Unplugged' },
      { id: 'x', category: 'fpga', model: 'Unknown' },
    ],
  };

  it('extracts model names and memory, sorting GPUs by card id', () => {
    expect(parseCapabilities(capabilities)).toEqual({
      cpu: 'Intel® Core™ Ultra 9 285H',
      npu: 'Intel NPU',
      gpus: [
        { id: 'card0', kind: 'dgpu', model: 'Intel® Arc™ B580' },
        { id: 'card1', kind: 'igpu', model: 'Intel Graphics' },
      ],
      memoryGiB: 62.12,
      memoryType: 'DDR5',
    });
  });

  it('tolerates empty or malformed payloads', () => {
    expect(parseCapabilities(null)).toEqual({ gpus: [] });
    expect(parseCapabilities({ devices: 'nope', platform: { system_memory: { installed_gib: -1 } } })).toEqual({
      gpus: [],
    });
  });

  it('trims and bounds model names', () => {
    expect(prettifyModel('  Intel(R)   Arc(TM) ')).toBe('Intel® Arc™');
    expect(prettifyModel('x'.repeat(200))).toHaveLength(96);
    expect(prettifyModel(42)).toBeUndefined();
  });

  it('keeps the kernel driver from the expanded profile', () => {
    expect(
      parseCapabilities({
        devices: [
          { id: 'card1', category: 'igpu', model: 'Intel Graphics', driver: 'i915' },
          { id: 'card2', category: 'dgpu', model: 'Intel(R) Arc(TM) B580', driver: 'xe' },
        ],
      }).gpus,
    ).toEqual([
      { id: 'card1', kind: 'igpu', model: 'Intel Graphics', driver: 'i915' },
      { id: 'card2', kind: 'dgpu', model: 'Intel® Arc™ B580', driver: 'xe' },
    ]);
  });
});

describe('labelGpus', () => {
  const igpu = { id: 'card1', kind: 'igpu' as const, model: 'Intel Graphics', driver: 'i915' };
  const arc = { id: 'card2', kind: 'dgpu' as const, model: 'Intel® Arc™ B580', driver: 'xe' };
  const arc2 = { id: 'card3', kind: 'dgpu' as const, model: 'Intel® Arc™ A770', driver: 'xe' };
  const named = (id: string, device?: { model: string; kind: string }) => ({
    id,
    name: `GPU.${id}`,
    model: device?.model,
    kind: device?.kind,
  });

  it('names a single integrated GPU', () => {
    expect(labelGpus(['0'], { gpus: [igpu] }, { 0: 'i915' })).toEqual({
      streamed: [named('0', igpu)],
      unmatched: [],
    });
  });

  it('pairs iGPU + dGPU + dGPU by sorted order (card10 after card9)', () => {
    const card10 = { ...arc2, id: 'card10' };
    const card9 = { ...arc, id: 'card9' };
    const hardware = { gpus: [igpu, card9, card10] };
    expect(labelGpus(['2', '0', '1'], hardware, { 0: 'i915', 1: 'xe', 2: 'xe' }).streamed).toEqual([
      named('0', igpu),
      named('1', card9),
      named('2', card10),
    ]);
  });

  it('pairs by order when the stream has no driver labels (older Metrics Manager)', () => {
    expect(labelGpus(['1', '0'], { gpus: [igpu, arc] }).streamed).toEqual([named('0', igpu), named('1', arc)]);
  });

  it('falls back to per-driver pairing when one GPU has no telemetry', () => {
    // Only the dGPU reports; order alone would wrongly name it after the iGPU.
    expect(labelGpus(['1'], { gpus: [igpu, arc] }, { 1: 'xe' })).toEqual({
      streamed: [named('1', arc)],
      unmatched: [igpu],
    });
  });

  it('rejects order pairing when drivers disagree', () => {
    expect(labelGpus(['0', '1'], { gpus: [igpu, arc] }, { 0: 'xe', 1: 'i915' }).streamed).toEqual([
      named('0', arc),
      named('1', igpu),
    ]);
  });

  it('leaves ambiguous GPUs generic instead of guessing', () => {
    // Two xe cards, only one streaming: either could be it, so neither is
    // flagged as silent. The i915 iGPU certainly is.
    expect(labelGpus(['1'], { gpus: [igpu, arc, arc2] }, { 1: 'xe' })).toEqual({
      streamed: [named('1')],
      unmatched: [igpu],
    });
    // Counts differ and the stream has no driver labels.
    expect(labelGpus(['0'], { gpus: [igpu, arc] })).toEqual({ streamed: [named('0')], unmatched: [] });
    expect(labelGpus(['0']).streamed).toEqual([named('0')]);
  });

  it('lists every installed GPU as silent when the stream has no GPU series', () => {
    expect(labelGpus([], { gpus: [igpu, arc] })).toEqual({ streamed: [], unmatched: [igpu, arc] });
  });
});

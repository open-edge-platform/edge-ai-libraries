// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { useEffect, useRef, useState } from 'react';
import {
  appendSample,
  extractMetricState,
  extractStreamDevices,
  HardwareInfo,
  METRICS_CAPABILITIES_URL,
  METRICS_HEALTH_URL,
  METRICS_STREAM_URL,
  MetricSample,
  MetricState,
  parseCapabilities,
  sameStreamDevices,
  StreamDevices,
} from '../utils/systemMetrics';
import { FEATURE_METRICS } from '../config';
import { FEATURE_STATE } from '../utils/constant';

const HEALTH_INTERVAL_MS = 15_000;
/** Deployments without Metrics Manager say so, and its routes would only answer 502. */
const METRICS_DEPLOYED = FEATURE_METRICS !== FEATURE_STATE.OFF;

export interface SystemMetrics {
  /** False until the first health check returns, so callers can avoid flashing. */
  checked: boolean;
  /** Metrics Manager answered its health check (it is opt-in and may be absent). */
  available: boolean;
  /** The SSE stream is open. */
  connected: boolean;
  latest: Partial<MetricState>;
  history: MetricSample[];
  hardware?: HardwareInfo;
  /** Device identity labels seen on the stream (GPU drivers, CPU model). */
  streamDevices?: StreamDevices;
  lastUpdated: number | null;
}

/**
 * Subscribes to Metrics Manager once for the whole app. Keeps ~5 minutes of
 * samples so the rail's sparklines and the history dialog have data from the
 * moment they render, including after the rail was collapsed.
 */
export const useSystemMetrics = (): SystemMetrics => {
  const [checked, setChecked] = useState(!METRICS_DEPLOYED);
  const [available, setAvailable] = useState(false);
  const [connected, setConnected] = useState(false);
  const [latest, setLatest] = useState<Partial<MetricState>>({});
  const [history, setHistory] = useState<MetricSample[]>([]);
  const [hardware, setHardware] = useState<HardwareInfo>();
  const [streamDevices, setStreamDevices] = useState<StreamDevices>();
  const [lastUpdated, setLastUpdated] = useState<number | null>(null);
  const hardwareLoaded = useRef(false);

  useEffect(() => {
    if (!METRICS_DEPLOYED) return undefined;
    let cancelled = false;

    const loadHardware = async () => {
      if (hardwareLoaded.current) return;
      try {
        const res = await fetch(METRICS_CAPABILITIES_URL);
        if (!res.ok) return;
        const info = parseCapabilities(await res.json());
        if (cancelled) return;
        hardwareLoaded.current = true;
        setHardware(info);
      } catch {
        // Model names are cosmetic; the next health check retries.
      }
    };

    const checkHealth = async () => {
      try {
        const res = await fetch(METRICS_HEALTH_URL);
        if (cancelled) return;
        setAvailable(res.ok);
        if (res.ok) void loadHardware();
      } catch {
        if (!cancelled) setAvailable(false);
      } finally {
        if (!cancelled) setChecked(true);
      }
    };

    void checkHealth();
    const timer = window.setInterval(checkHealth, HEALTH_INTERVAL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  useEffect(() => {
    if (!available || typeof EventSource === 'undefined') {
      setConnected(false);
      return undefined;
    }

    const source = new EventSource(METRICS_STREAM_URL);
    source.onopen = () => setConnected(true);
    source.onerror = () => setConnected(false);
    source.onmessage = (event: MessageEvent<string>) => {
      let data: unknown;
      try {
        data = JSON.parse(event.data);
      } catch {
        return;
      }
      if (!data || typeof data !== 'object' || 'error' in data) {
        setConnected(false);
        return;
      }
      const next = extractMetricState(data);
      if (Object.keys(next).length === 0) return;
      const now = Date.now();
      setConnected(true);
      const devices = extractStreamDevices(data);
      setStreamDevices((prev) => (prev && sameStreamDevices(prev, devices) ? prev : devices));
      setLatest((prev) => ({ ...prev, ...next }));
      setHistory((prev) => appendSample(prev, { t: now, ...next }));
      setLastUpdated(now);
    };

    return () => source.close();
  }, [available]);

  return { checked, available, connected, latest, history, hardware, streamDevices, lastUpdated };
};

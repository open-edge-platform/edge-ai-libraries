// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { configureStore } from '@reduxjs/toolkit';
import { Provider } from 'react-redux';
import RightRail from '../components/RightRail/RightRail';
import { buildRailMetrics } from '../components/RightRail/railMetrics';
import { RAIL_OPEN_KEY, UIActions, UIReducer, initialState } from '../redux/ui/ui.slice';
import type { SystemMetrics } from '../hooks/useSystemMetrics';

vi.mock('react-i18next', async () => ({
  ...(await vi.importActual('react-i18next')),
  useTranslation: () => ({
    t: (key: string, opts?: Record<string, unknown>) => (opts ? `${key} ${JSON.stringify(opts)}` : key),
  }),
}));

vi.mock('chart.js/auto', () => ({
  default: class {
    data = { labels: [], datasets: [{ data: [] }] };
    update = vi.fn();
    destroy = vi.fn();
  },
}));

const metrics: { current: SystemMetrics } = { current: {} as SystemMetrics };
vi.mock('../hooks/useSystemMetrics', () => ({ useSystemMetrics: () => metrics.current }));

const now = Date.now();
const live = (overrides: Partial<SystemMetrics> = {}): SystemMetrics => ({
  checked: true,
  available: true,
  connected: true,
  latest: { cpu: 32.14, ram: 58.4, npu: 21.05, gpu: 66.82, gpus: { 0: 66.82, 1: 44.37 } },
  history: [
    { t: now - 2000, cpu: 30, ram: 58, npu: 20, gpus: { 0: 60, 1: 40 } },
    { t: now - 1000, cpu: 32.14, ram: 58.4, npu: 21.05, gpus: { 0: 66.82, 1: 44.37 } },
  ],
  hardware: {
    cpu: 'Intel® Core™ Ultra 7',
    npu: 'Intel® AI Boost',
    gpus: [
      { id: 'card0', kind: 'dgpu', model: 'Intel® Arc™ B580' },
      { id: 'card1', kind: 'igpu', model: 'Intel® Graphics' },
    ],
    memoryGiB: 31.6,
    memoryType: 'DDR5',
  },
  lastUpdated: now - 1000,
  ...overrides,
});

const makeStore = (railOpen = true) =>
  configureStore({ reducer: { ui: UIReducer }, preloadedState: { ui: { ...initialState, railOpen } } });

const renderRail = (store = makeStore()) => ({
  store,
  ...render(
    <Provider store={store}>
      <RightRail />
    </Provider>,
  ),
});

const expectMeter = (meter: HTMLElement, name: string, detail: string) => {
  expect(meter.querySelector('.rrail__meter-label')).toHaveTextContent(name);
  expect(meter.querySelector('.rrail__meter-detail')).toHaveTextContent(detail);
};

describe('RightRail', () => {
  beforeEach(() => {
    localStorage.clear();
    metrics.current = live();
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({} as never);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('shows named devices with values, bars and sparklines', () => {
    renderRail();

    expectMeter(screen.getByTestId('rrail-meter-cpu'), 'railCpu', 'Intel® Core™ Ultra 7');
    expect(screen.getByTestId('rrail-meter-cpu')).toHaveTextContent('32.1%');
    expectMeter(screen.getByTestId('rrail-meter-gpu:0'), 'GPU.0', 'Intel® Arc™ B580 (railDiscreteGpu)');
    expectMeter(screen.getByTestId('rrail-meter-gpu:1'), 'GPU.1', 'Intel® Graphics (railIntegratedGpu)');
    expectMeter(screen.getByTestId('rrail-meter-npu'), 'railNpu', 'Intel® AI Boost');
    expectMeter(screen.getByTestId('rrail-meter-memory'), 'railMemory', '32 GiB DDR5');
    expect(screen.getAllByTestId('sparkline')).toHaveLength(5);
    // Freshness is shown in the history dialog only.
    expect(screen.queryByText(/railLive/)).not.toBeInTheDocument();
  });

  it('names GPUs by driver and lists installed GPUs without telemetry', () => {
    metrics.current = live({
      latest: { cpu: 12, ram: 40, gpu: 70, gpus: { 1: 70 } },
      history: [{ t: now - 1000, cpu: 12, ram: 40, gpus: { 1: 70 } }],
      hardware: {
        gpus: [
          { id: 'card1', kind: 'igpu', model: 'Intel® Graphics', driver: 'i915' },
          { id: 'card2', kind: 'dgpu', model: 'Intel® Arc™ B580', driver: 'xe' },
        ],
      },
      streamDevices: { gpuDrivers: { 1: 'xe' }, cpuModel: 'Intel® Core™ Ultra 9 285H' },
    });
    renderRail();

    // Capabilities lack a CPU entry, so the stream's model is used.
    expectMeter(screen.getByTestId('rrail-meter-cpu'), 'railCpu', 'Intel® Core™ Ultra 9 285H');
    expectMeter(screen.getByTestId('rrail-meter-gpu:1'), 'GPU.1', 'Intel® Arc™ B580 (railDiscreteGpu)');
    const silent = screen.getByTestId('rrail-meter-gpu-device:card1');
    expectMeter(silent, 'railGpu', 'Intel® Graphics (railIntegratedGpu) · railNoTelemetry');
    expect(silent).toHaveTextContent('–');
    expect(silent).toHaveAttribute('title', expect.stringContaining('railNoTelemetry'));
  });

  it('hides resource utilization when Metrics Manager is unavailable but keeps learning links', () => {
    metrics.current = live({ available: false, connected: false, history: [], latest: {} });
    renderRail();

    expect(screen.queryByTestId('rrail-resources')).not.toBeInTheDocument();
    const links = screen.getAllByRole('link');
    expect(links).toHaveLength(3);
    links.forEach((link) => {
      expect(link).toHaveAttribute('target', '_blank');
      expect(link).toHaveAttribute('rel', 'noopener noreferrer');
      expect(link.getAttribute('href')).toMatch(/^https:\/\/docs\.openedgeplatform\.intel\.com\//);
    });
  });

  it('shows stream freshness in the history dialog and flags a stale stream', async () => {
    await import('../components/RightRail/ResourceHistoryModal');
    metrics.current = live({ lastUpdated: now - 60_000 });
    renderRail();
    await act(async () => {
      fireEvent.click(screen.getByTestId('rrail-view-history'));
    });
    const status = await screen.findByTestId('rrail-status');
    expect(status).toHaveTextContent(/railStale/);
    expect(status).toHaveClass('is-warning');
  });

  it('collapses to an icon strip from its edge handle and remembers the choice', () => {
    const { store } = renderRail();
    const toggle = screen.getByTestId('right-rail-toggle');
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(toggle).toHaveAttribute('aria-controls', 'right-rail');
    expect(screen.queryByTestId('rrail-strip')).toBeNull();

    fireEvent.click(toggle);

    expect(store.getState().ui.railOpen).toBe(false);
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.getByTestId('right-rail')).toHaveClass('is-collapsed');
    expect(screen.getByTestId('rrail-resources')).not.toBeVisible();
    expect(screen.getByTestId('rrail-strip')).toBeVisible();
    expect(localStorage.getItem(RAIL_OPEN_KEY)).toBe('false');

    fireEvent.click(screen.getByTestId('right-rail-toggle-edge'));
    expect(store.getState().ui.railOpen).toBe(true);
  });

  it('reopens from the collapsed strip icons', () => {
    const { store } = renderRail(makeStore(false));
    fireEvent.click(screen.getByTestId('rrail-strip-resources'));
    expect(store.getState().ui.railOpen).toBe(true);

    act(() => {
      store.dispatch(UIActions.toggleRail());
    });
    fireEvent.click(screen.getByTestId('rrail-strip-learn'));
    expect(store.getState().ui.railOpen).toBe(true);
  });

  it('offers only the learning icon when metrics are unavailable', () => {
    metrics.current = { ...metrics.current, available: false };
    renderRail(makeStore(false));
    expect(screen.queryByTestId('rrail-strip-resources')).toBeNull();
    expect(screen.getByTestId('rrail-strip-learn')).toBeTruthy();
  });

  it('opens the history dialog focused on the clicked metric', async () => {
    renderRail();
    await act(async () => {
      fireEvent.click(screen.getByTestId('rrail-meter-gpu:1'));
    });

    const card = await screen.findByTestId('rrail-history-gpu:1');
    expect(card).toHaveClass('is-focused');
    expect(screen.getByTestId('rrail-history-cpu')).not.toHaveClass('is-focused');
    expect(within(card).getByText('railStatMax')).toBeInTheDocument();
    expect(within(card).getAllByText('44.4%').length).toBeGreaterThan(0);
    // Carbon focuses this rather than the Close button, whose tooltip would swallow Escape.
    expect(card).toHaveAttribute('data-modal-primary-focus');
  });

  it('renders the history dialog outside the rail so its backdrop covers sticky page content', async () => {
    renderRail();
    await act(async () => {
      fireEvent.click(screen.getByTestId('rrail-view-history'));
    });

    const card = await screen.findByTestId('rrail-history-cpu');
    expect(card.closest('.rrail-history')?.parentElement).toBe(document.body);
    expect(screen.getByTestId('right-rail').contains(card)).toBe(false);
  });

  it('returns focus to the meter when the history dialog closes', async () => {
    renderRail();
    const meter = screen.getByTestId('rrail-meter-npu');
    meter.focus();
    await act(async () => {
      fireEvent.click(meter);
    });
    await screen.findByTestId('rrail-history-npu');

    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    await waitFor(() => expect(screen.queryByTestId('rrail-history-npu')).not.toBeInTheDocument());
    await waitFor(() => expect(meter).toHaveFocus());
  });
});

describe('buildRailMetrics embeddings row', () => {
  const t = ((key: string) => key) as unknown as Parameters<typeof buildRailMetrics>[2];

  it('keeps an idle embeddings row in search deployments while no rate is reported', () => {
    const rows = buildRailMetrics({ cpu: 5, ram: 30 }, undefined, t, undefined, { embeddings: true });
    const row = rows.find((r) => r.key === 'embeddings');
    expect(row).toMatchObject({ value: undefined, detail: 'railEmbeddingsIdle' });
  });

  it('omits the row elsewhere until a rate arrives, then shows it without the idle note', () => {
    expect(buildRailMetrics({ cpu: 5 }, undefined, t).some((r) => r.key === 'embeddings')).toBe(false);
    const row = buildRailMetrics({ cpu: 5, embeddingsPerSecond: 3.2 }, undefined, t).find(
      (r) => r.key === 'embeddings',
    );
    expect(row).toMatchObject({ value: 3.2, detail: undefined });
  });
});

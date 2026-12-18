// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Activity } from '@carbon/icons-react';
import { Modal } from '@carbon/react';
import Chart from 'chart.js/auto';
import { FC, useEffect, useMemo, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { HISTORY_LIMIT, MetricSample } from '../../utils/systemMetrics';
import { formatMetricValue, RailMetric, seriesStats } from './railMetrics';

interface ResourceHistoryModalProps {
  open: boolean;
  onClose: () => void;
  metrics: RailMetric[];
  history: MetricSample[];
  focusKey: string | null;
  /** How fresh the samples are, e.g. "Live from Metrics Manager · updated 2 s ago". */
  status: string;
  statusWarning: boolean;
}

/** Resolves `var(--token)` to a concrete colour; canvas cannot read custom properties. */
const resolveColor = (value: string, fallback: string): string => {
  const match = /^var\((--[\w-]+)\)$/.exec(value.trim());
  if (!match) return value;
  const resolved = getComputedStyle(document.documentElement).getPropertyValue(match[1]).trim();
  return resolved || fallback;
};

const withAlpha = (hex: string, alpha: number): string => {
  const m = /^#([0-9a-f]{6})$/i.exec(hex);
  if (!m) return 'transparent';
  const n = Number.parseInt(m[1], 16);
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
};

const timeLabel = (t: number) =>
  new Date(t).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });

/** The x axis is a fixed window in seconds before the newest sample, so ticks stay put as data scrolls. */
const WINDOW_S = HISTORY_LIMIT;
const TICK_STEP_S = 60;

interface HistoryChartProps {
  metric: RailMetric;
  times: number[];
  values: (number | null)[];
}

const HistoryChart: FC<HistoryChartProps> = ({ metric, times, values }) => {
  const { t } = useTranslation();
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const chartRef = useRef<Chart | null>(null);
  const latestRef = useRef(0);

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext('2d');
    if (!canvas || !ctx) return undefined;
    const line = resolveColor(metric.color, '#0054ae');
    const grid = resolveColor('var(--oep-border)', '#e9e9e9');
    const ticks = resolveColor('var(--oep-muted-foreground)', '#5c5c5c');
    chartRef.current = new Chart(ctx, {
      type: 'line',
      data: {
        datasets: [
          {
            label: metric.name,
            data: [],
            borderColor: line,
            backgroundColor: withAlpha(line, 0.12),
            fill: true,
            tension: 0.3,
            pointRadius: 0,
            pointHoverRadius: 3,
            borderWidth: 1.75,
            spanGaps: false,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        interaction: { mode: 'index', intersect: false },
        scales: {
          x: {
            type: 'linear',
            min: -WINDOW_S,
            max: 0,
            grid: { display: false },
            ticks: {
              color: ticks,
              stepSize: TICK_STEP_S,
              maxRotation: 0,
              callback: (v) =>
                Number(v) === 0 ? t('railChartNow') : t('railChartMinutesAgo', { count: -Number(v) / 60 }),
            },
          },
          y: {
            min: 0,
            ...(metric.kind === 'percent' ? { max: 100 } : { suggestedMax: 10 }),
            grid: { color: grid },
            border: { display: false },
            ticks: {
              color: ticks,
              maxTicksLimit: 5,
              callback: (v) => (metric.kind === 'percent' ? `${v}%` : `${v}`),
            },
          },
        },
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              title: (items) => {
                const x = items[0]?.parsed.x;
                return typeof x === 'number' ? timeLabel(latestRef.current + x * 1000) : '';
              },
              label: (item) => `${metric.name}: ${formatMetricValue(metric, item.parsed.y, t)}`,
            },
          },
        },
      },
    });
    return () => {
      chartRef.current?.destroy();
      chartRef.current = null;
    };
    // The chart is rebuilt only when the series identity changes; data updates in place below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [metric.key, metric.kind, metric.color]);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    const latest = times[times.length - 1] ?? 0;
    latestRef.current = latest;
    chart.data.datasets[0].data = values.map((y, i) => ({ x: (times[i] - latest) / 1000, y }));
    chart.update('none');
  }, [times, values]);

  return <canvas ref={canvasRef} role='img' aria-label={t('railChartLabel', { name: metric.name })} />;
};

const ResourceHistoryModal: FC<ResourceHistoryModalProps> = ({
  open,
  onClose,
  metrics,
  history,
  focusKey,
  status,
  statusWarning,
}) => {
  const { t } = useTranslation();
  const cardRefs = useRef<Record<string, HTMLElement | null>>({});
  const times = useMemo(() => history.map((s) => s.t), [history]);
  const series = useMemo(
    () =>
      Object.fromEntries(
        metrics.map((m) => [m.key, history.map((s) => (m.read(s) ?? null) as number | null)]),
      ) as Record<string, (number | null)[]>,
    [metrics, history],
  );

  useEffect(() => {
    if (!open || !focusKey) return undefined;
    // Wait for Carbon's open transition before scrolling the focused card into view.
    const timer = window.setTimeout(() => {
      cardRefs.current[focusKey]?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }, 150);
    return () => window.clearTimeout(timer);
  }, [open, focusKey]);

  return (
    <Modal
      open={open}
      passiveModal
      size='lg'
      className='rrail-history'
      modalHeading={t('railHistoryTitle')}
      modalLabel={t('railResourcesTitle')}
      onRequestClose={onClose}
      aria-label={t('railHistoryTitle')}
    >
      {/* Initial focus goes to the chosen metric (or this subtitle), not the Close
          button: Carbon shows its tooltip on focus and Escape would only dismiss that. */}
      <p
        className='rrail-history__subtitle'
        tabIndex={-1}
        {...(!focusKey || history.length === 0 ? { 'data-modal-primary-focus': true } : {})}
      >
        {t('railHistorySubtitle', { minutes: Math.round(HISTORY_LIMIT / 60) })}
      </p>
      <p className={`rrail__status${statusWarning ? ' is-warning' : ''}`} data-testid='rrail-status'>
        <Activity size={16} aria-hidden='true' />
        <span>{status}</span>
      </p>
      {history.length === 0 ? (
        <p className='rrail-history__empty'>{t('railNoSamples')}</p>
      ) : (
        <div className='rrail-history__grid'>
          {metrics.map((metric) => {
            const values = series[metric.key] ?? [];
            const stats = seriesStats(values);
            const Icon = metric.icon;
            return (
              <section
                key={metric.key}
                ref={(el) => {
                  cardRefs.current[metric.key] = el;
                }}
                className={`rrail-history__card${metric.key === focusKey ? ' is-focused' : ''}`}
                tabIndex={metric.key === focusKey ? -1 : undefined}
                {...(metric.key === focusKey ? { 'data-modal-primary-focus': true } : {})}
                aria-labelledby={`rrail-history-${metric.key}`}
                data-testid={`rrail-history-${metric.key}`}
              >
                <header className='rrail-history__head'>
                  <Icon size={16} aria-hidden='true' />
                  <h3 id={`rrail-history-${metric.key}`} className='rrail-history__name'>
                    {metric.name}
                    {metric.detail && <span className='rrail-history__detail'>{metric.detail}</span>}
                  </h3>
                  <span className='rrail-history__now'>{formatMetricValue(metric, metric.value, t)}</span>
                </header>
                <div className='rrail-history__chart'>
                  <HistoryChart metric={metric} times={times} values={values} />
                </div>
                <dl className='rrail-history__stats'>
                  <div>
                    <dt>{t('railStatMin')}</dt>
                    <dd>{formatMetricValue(metric, stats?.min, t)}</dd>
                  </div>
                  <div>
                    <dt>{t('railStatAvg')}</dt>
                    <dd>{formatMetricValue(metric, stats?.avg, t)}</dd>
                  </div>
                  <div>
                    <dt>{t('railStatMax')}</dt>
                    <dd>{formatMetricValue(metric, stats?.max, t)}</dd>
                  </div>
                </dl>
              </section>
            );
          })}
        </div>
      )}
    </Modal>
  );
};

export default ResourceHistoryModal;

// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Book, Bot, Launch, Meter } from '@carbon/icons-react';
import { FC, lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { DOCS_BASE_URL, FEATURE_SEARCH } from '../../config';
import { FEATURE_STATE } from '../../utils/constant';
import { usePanelPeek } from '../../hooks/usePanelPeek';
import { useSystemMetrics } from '../../hooks/useSystemMetrics';
import { PANEL_SHORTCUTS } from '../../hooks/usePanelShortcuts';
import { useAppDispatch, useAppSelector } from '../../redux/store';
import { RAIL_OPEN_KEY, UIActions, uiSelector } from '../../redux/ui/ui.slice';
import PanelEdgeToggle from '../PanelEdgeToggle/PanelEdgeToggle';
import { buildRailMetrics, formatMetricValue } from './railMetrics';
import Sparkline from './Sparkline';
import './RightRail.scss';

const ResourceHistoryModal = lazy(() => import('./ResourceHistoryModal'));

/** Sparklines show the last minute; the dialog shows the full history. */
const SPARK_POINTS = 60;
const STALE_AFTER_MS = 15_000;

const LEARN_LINKS = [
  { key: 'GetStarted', icon: Book, href: `${DOCS_BASE_URL}/get-started.html` },
  { key: 'Tune', icon: Book, href: `${DOCS_BASE_URL}/how-it-works.html#how-to-use-video-summarization-effectively` },
  { key: 'Mcp', icon: Bot, href: `${DOCS_BASE_URL}/mcp-server.html` },
] as const;

/**
 * Right-hand side panel: live resource utilization and learning links. Collapses
 * from the handle on its border to an icon strip whose icons reopen it; hovering
 * the strip elsewhere peeks the full panel over the page.
 */
const RightRail: FC = () => {
  const { t } = useTranslation();
  const dispatch = useAppDispatch();
  const { railOpen: open } = useAppSelector(uiSelector);
  const toggle = () => dispatch(UIActions.toggleRail());
  const { ref, peek, handlers } = usePanelPeek<HTMLElement>(!open);
  const showBody = open || peek;
  const [historyFocus, setHistoryFocus] = useState<string | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  // The dialog unmounts on close, so focus is handed back to its launcher here.
  const historyLauncher = useRef<HTMLElement | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const { checked, available, connected, latest, history, hardware, streamDevices, lastUpdated } = useSystemMetrics();

  useEffect(() => {
    try {
      window.localStorage.setItem(RAIL_OPEN_KEY, String(open));
    } catch {
      // Storage can be unavailable (private mode); the rail still works for this session.
    }
  }, [open]);

  // Only the history dialog shows how fresh the samples are.
  useEffect(() => {
    if (!historyOpen || !available) return undefined;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [historyOpen, available]);

  const metrics = useMemo(
    () => buildRailMetrics(latest, hardware, t, streamDevices, { embeddings: FEATURE_SEARCH === FEATURE_STATE.ON }),
    [latest, hardware, t, streamDevices],
  );
  const recent = useMemo(() => history.slice(-SPARK_POINTS), [history]);
  const showResources = checked && available;

  const ageSeconds = lastUpdated === null ? null : Math.max(0, Math.round((now - lastUpdated) / 1000));
  const stale = lastUpdated !== null && now - lastUpdated > STALE_AFTER_MS;
  const status = !connected
    ? t('railReconnecting')
    : ageSeconds === null
      ? t('railWaiting')
      : stale
        ? t('railStale', { seconds: ageSeconds })
        : t('railLive', { seconds: ageSeconds });

  const openHistory = (key: string | null) => {
    historyLauncher.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setHistoryFocus(key);
    setHistoryOpen(true);
  };

  const closeHistory = () => {
    setHistoryOpen(false);
    const launcher = historyLauncher.current;
    historyLauncher.current = null;
    if (launcher?.isConnected) window.requestAnimationFrame(() => launcher.focus());
  };

  return (
    <aside
      id='right-rail'
      ref={ref}
      className={`rrail${showBody ? '' : ' is-collapsed'}${peek ? ' is-peek' : ''}`}
      aria-label={t('railLabel')}
      data-testid='right-rail'
      {...handlers}
    >
      {!showBody && (
        <div className='rrail__strip' data-testid='rrail-strip'>
          {showResources && (
            <button
              type='button'
              className='rrail__strip-button'
              aria-label={t('railOpenResources')}
              title={t('railOpenResources')}
              onClick={toggle}
              data-peek-ignore=''
              data-testid='rrail-strip-resources'
            >
              <Meter size={20} aria-hidden='true' />
            </button>
          )}
          <button
            type='button'
            className='rrail__strip-button'
            aria-label={t('railOpenLearn')}
            title={t('railOpenLearn')}
            onClick={toggle}
            data-peek-ignore=''
            data-testid='rrail-strip-learn'
          >
            <Book size={20} aria-hidden='true' />
          </button>
        </div>
      )}

      <div className='rrail__body' hidden={!showBody}>
        {showResources && (
          <section className='rrail__section' aria-labelledby='rrail-resources-title' data-testid='rrail-resources'>
            <div className='rrail__heading'>
              <h2 id='rrail-resources-title'>{t('railResourcesTitle')}</h2>
              <button
                type='button'
                className='rrail__link-button'
                onClick={() => openHistory(null)}
                data-testid='rrail-view-history'
              >
                {t('railViewHistory')}
              </button>
            </div>

            <ul className='rrail__meters'>
              {metrics.map((metric) => {
                const Icon = metric.icon;
                const label = metric.detail ? `${metric.name}: ${metric.detail}` : metric.name;
                const value = formatMetricValue(metric, metric.value, t);
                const width =
                  metric.kind === 'percent' && typeof metric.value === 'number'
                    ? Math.min(100, Math.max(0, metric.value))
                    : 0;
                return (
                  <li key={metric.key}>
                    <button
                      type='button'
                      className='rrail__meter'
                      onClick={() => openHistory(metric.key)}
                      aria-label={t('railOpenHistory', {
                        name: label,
                        value: metric.noTelemetry ? t('railNoTelemetry') : value,
                      })}
                      title={metric.noTelemetry ? `${label} (${t('railNoTelemetry')})` : label}
                      data-testid={`rrail-meter-${metric.key}`}
                    >
                      <span className='rrail__meter-row'>
                        <Icon size={16} className='rrail__meter-icon' aria-hidden='true' />
                        <span className='rrail__meter-label'>{metric.name}</span>
                        <Sparkline
                          className='rrail__spark'
                          values={recent.map(metric.read)}
                          max={metric.kind === 'percent' ? 100 : undefined}
                        />
                        <span className='rrail__meter-value'>{value}</span>
                      </span>
                      {(metric.detail || metric.noTelemetry) && (
                        <span className='rrail__meter-detail'>
                          {[metric.detail, metric.noTelemetry ? t('railNoTelemetry') : undefined]
                            .filter(Boolean)
                            .join(' · ')}
                        </span>
                      )}
                      {metric.kind === 'percent' && (
                        <span className='rrail__bar' aria-hidden='true'>
                          <i style={{ width: `${width}%` }} />
                        </span>
                      )}
                    </button>
                  </li>
                );
              })}
            </ul>
          </section>
        )}

        <section className='rrail__section' aria-labelledby='rrail-learn-title'>
          <h2 id='rrail-learn-title'>{t('railLearnTitle')}</h2>
          <ul className='rrail__learn'>
            {LEARN_LINKS.map(({ key, icon: Icon, href }) => (
              <li key={key}>
                <a href={href} target='_blank' rel='noopener noreferrer' className='rrail__learn-link'>
                  <Icon size={16} className='rrail__learn-icon' aria-hidden='true' />
                  <span className='rrail__learn-title'>
                    {t(`railLearn${key}`)}
                    <Launch size={12} className='rrail__external' aria-label={t('railOpensNewTab')} />
                  </span>
                  <span className='rrail__learn-desc'>{t(`railLearn${key}Desc`)}</span>
                </a>
              </li>
            ))}
          </ul>
        </section>
      </div>

      <PanelEdgeToggle
        side='end'
        expanded={open}
        onToggle={toggle}
        label={open ? t('railCollapse') : t('railExpand')}
        shortcut={PANEL_SHORTCUTS.rail.label}
        ariaShortcut={PANEL_SHORTCUTS.rail.aria}
        controls='right-rail'
        testId='right-rail-toggle'
      />

      {/* Portaled: the rail's z-index makes a stacking context that would put the
          dialog's backdrop under sticky page content such as the summary header. */}
      {historyOpen &&
        createPortal(
          <Suspense fallback={null}>
            <ResourceHistoryModal
              open={historyOpen}
              onClose={closeHistory}
              metrics={metrics}
              history={history}
              focusKey={historyFocus}
              status={status}
              statusWarning={!connected || stale}
            />
          </Suspense>,
          document.body,
        )}
    </aside>
  );
};

export default RightRail;

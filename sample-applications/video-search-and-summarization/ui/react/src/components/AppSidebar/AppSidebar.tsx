// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Report, Search, Settings, Video, type CarbonIconType } from '@carbon/icons-react';
import { CSSProperties, FC, useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { APP_SUBTITLE, APP_VERSION, FEATURE_SEARCH, FEATURE_SUMMARY } from '../../config';
import { LoadRefreshConfig, LoadTags, SearchActions, SearchLoad, SearchSelector } from '../../redux/search/searchSlice';
import { useAppDispatch, useAppSelector } from '../../redux/store';
import { SummarySelector } from '../../redux/summary/summarySlice';
import { AppView, MuxFeatures } from '../../redux/ui/ui.model';
import { SIDEBAR_COLLAPSED_KEY, SIDEBAR_WIDTH_KEY, UIActions, uiSelector } from '../../redux/ui/ui.slice';
import { videosSelector } from '../../redux/video/videoSlice';
import { FEATURE_STATE } from '../../utils/constant';
import { usePanelPeek } from '../../hooks/usePanelPeek';
import { usePanelResize } from '../../hooks/usePanelResize';
import { PANEL_SHORTCUTS } from '../../hooks/usePanelShortcuts';
import PanelEdgeToggle from '../PanelEdgeToggle/PanelEdgeToggle';
import SearchSidebar from '../Search/SearchSidebar';
import SummarySidebar from '../Summaries/SummarySideBar';
import ThemeToggle from '../ThemeToggle/ThemeToggle';
import './AppSidebar.scss';

/** Width limits (rem) for the user-resizable panel; the default comes from AppSidebar.scss. */
const SIDEBAR_MIN_REM = 14;
const SIDEBAR_MAX_REM = 28;

export type AppPage = 'summaries' | 'search' | 'videos' | 'settings';

interface NavItem {
  id: AppPage;
  label: string;
  icon: CarbonIconType;
  count?: number;
  /** Onboarding tour anchor. */
  tour?: string;
  onSelect: () => void;
}

/**
 * App-wide navigation: brand, the pages this deployment offers, and the recent
 * summaries/searches. Dragging its border sets the width (remembered); a click
 * there, or the handle on it, collapses it to an icon rail;
 * hovering the rail peeks the full panel over the page. The recents stay
 * mounted while collapsed so their data keeps loading.
 */
const AppSidebar: FC = () => {
  const { t } = useTranslation();
  const dispatch = useAppDispatch();
  const { view, selectedMux, sidebarCollapsed: collapsed } = useAppSelector(uiSelector);
  const { sidebarSummaries } = useAppSelector(SummarySelector);
  const { triggerLoad, selectedQueryId } = useAppSelector(SearchSelector);
  const { videos } = useAppSelector(videosSelector);
  const { ref, peek, handlers } = usePanelPeek<HTMLDivElement>(collapsed);
  const compact = collapsed && !peek;
  const { width, resizing, edge } = usePanelResize({
    ref,
    min: SIDEBAR_MIN_REM,
    max: SIDEBAR_MAX_REM,
    storageKey: SIDEBAR_WIDTH_KEY,
    side: 'start',
    onCollapse: () => dispatch(UIActions.toggleSidebar()),
  });

  const hasSummary = FEATURE_SUMMARY === FEATURE_STATE.ON;
  const hasSearch = FEATURE_SEARCH === FEATURE_STATE.ON;
  const page: AppPage =
    view === AppView.VIDEOS
      ? 'videos'
      : view === AppView.SETTINGS
        ? 'settings'
        : selectedMux === MuxFeatures.SEARCH
          ? 'search'
          : 'summaries';

  // With a past search open, that search is the current item, not "Search" (the new-search page).
  // The collapsed rail hides that list, so Search keeps the marker there.
  const isCurrent = (id: AppPage) => page === id && !(id === 'search' && selectedQueryId && !compact);

  // The search list is shown on every page, so its loading lives with the sidebar.
  useEffect(() => {
    if (hasSearch && triggerLoad) void dispatch(SearchLoad());
  }, [dispatch, hasSearch, triggerLoad]);

  // Auto-refresh cadence is owned by the backend; fetch it once so the list can describe it.
  useEffect(() => {
    if (hasSearch) void dispatch(LoadRefreshConfig());
  }, [dispatch, hasSearch]);

  useEffect(() => {
    try {
      localStorage.setItem(SIDEBAR_COLLAPSED_KEY, String(collapsed));
    } catch {
      // Storage can be unavailable (private mode); the choice then lasts for this visit.
    }
  }, [collapsed]);

  const brandName = hasSearch && hasSummary ? t('VSSBrand') : hasSearch ? t('VSearchBrand') : t('VSummBrand');

  const items: NavItem[] = [];
  if (hasSummary) {
    items.push({
      id: 'summaries',
      label: t('navSummaries'),
      icon: Report,
      count: sidebarSummaries.length,
      onSelect: () => dispatch(UIActions.setMux(MuxFeatures.SUMMARY)),
    });
  }
  if (hasSearch) {
    items.push({
      id: 'search',
      label: t('search'),
      icon: Search,
      tour: 'search-nav',
      // Opens a fresh search page; past searches stay in the list below.
      onSelect: () => {
        dispatch(SearchActions.clearSelection());
        dispatch(UIActions.setMux(MuxFeatures.SEARCH));
      },
    });
  }
  items.push({
    id: 'videos',
    label: t('libTitle'),
    icon: Video,
    count: videos.length,
    onSelect: () => {
      void dispatch(LoadTags());
      dispatch(UIActions.openVideos());
    },
  });

  const systemItems: NavItem[] = [
    {
      id: 'settings',
      label: t('settingsTitle'),
      icon: Settings,
      onSelect: () => dispatch(UIActions.openSettings(undefined)),
    },
  ];

  const renderItem = ({ id, label, icon: Icon, count, tour, onSelect }: NavItem) => (
    <button
      key={id}
      type='button'
      className='vss-sb__item'
      data-testid={`nav-${id}`}
      data-tour={tour}
      aria-current={isCurrent(id) ? 'page' : undefined}
      aria-label={compact ? label : undefined}
      title={compact ? label : undefined}
      onClick={onSelect}
    >
      <Icon size={16} aria-hidden='true' />
      <span className='vss-sb__label'>{label}</span>
      {count !== undefined && <span className='vss-sb__count'>{count}</span>}
    </button>
  );

  return (
    <div
      id='app-sidebar'
      ref={ref}
      className={`vss-sb${compact ? ' is-collapsed' : ''}${peek ? ' is-peek' : ''}${resizing ? ' is-resizing' : ''}`}
      style={width === undefined ? undefined : ({ '--vss-sb-width': `${width}rem` } as CSSProperties)}
      data-testid='app-sidebar'
      {...handlers}
    >
      <div className='vss-sb__top'>
        <button
          type='button'
          className='vss-sb__brand'
          data-testid='app-brand'
          title={compact ? brandName : undefined}
          aria-label={compact ? brandName : undefined}
          onClick={() => dispatch(UIActions.setMux(hasSummary ? MuxFeatures.SUMMARY : MuxFeatures.SEARCH))}
        >
          <span className='vss-sb__mark' aria-hidden='true' />
          <span className='vss-sb__brand-text'>
            {brandName}
            <small>{APP_SUBTITLE}</small>
          </span>
        </button>
      </div>

      <nav className='vss-sb__nav' aria-label={t('navPrimary')}>
        {items.map(renderItem)}
      </nav>

      <div className={`vss-sb__recent${hasSummary && hasSearch ? ' is-split' : ''}`}>
        {hasSummary && <SummarySidebar active={page === 'summaries'} />}
        {hasSearch && <SearchSidebar active={page === 'search'} />}
      </div>

      <nav className='vss-sb__nav vss-sb__system' aria-label={t('navSystem')}>
        {systemItems.map(renderItem)}
      </nav>

      <div className='vss-sb__footer'>
        <ThemeToggle />
        <span className='vss-sb__version' data-testid='app-version'>
          {t('appVersion', { version: APP_VERSION })}
        </span>
      </div>

      <PanelEdgeToggle
        side='start'
        expanded={!collapsed}
        onToggle={() => dispatch(UIActions.toggleSidebar())}
        label={collapsed ? t('sidebarExpand') : t('sidebarCollapse')}
        shortcut={PANEL_SHORTCUTS.sidebar.label}
        ariaShortcut={PANEL_SHORTCUTS.sidebar.aria}
        controls='app-sidebar'
        testId='sidebar-toggle'
        resize={{ ...edge, label: t('sidebarResize'), hint: t('sidebarResizeHint') }}
      />
    </div>
  );
};

export default AppSidebar;

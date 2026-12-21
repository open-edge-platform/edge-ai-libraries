// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import {
  Download,
  Maximize,
  Notification,
  NotificationOff,
  Renew,
  Search,
  Upload,
  View,
  ViewOff,
} from '@carbon/icons-react';
import { Button, Modal, ModalBody } from '@carbon/react';
import { DragEvent, FC, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { openQuery } from '../../redux/navigation';
import { ResultGroupBy, ResultSortBy, SearchQueryUI, TimeFilterSelection } from '../../redux/search/search';
import {
  defaultTopk,
  LoadSearchConfig,
  LoadTags,
  RerunSearch,
  SearchActions,
  SearchAdd,
  SearchSelector,
  SearchWatch,
} from '../../redux/search/searchSlice';
import { useAppDispatch, useAppSelector } from '../../redux/store';
import { MuxFeatures, SettingsTab } from '../../redux/ui/ui.model';
import { SHOW_DETECTIONS_KEY, UIActions, uiSelector } from '../../redux/ui/ui.slice';
import { videosSelector } from '../../redux/video/videoSlice';
import { GeoActions, geoSelector } from '../../redux/geo/geoSlice';
import { imageSearchEnabled, searchIndexKind } from '../../utils/featureFlags';
import { downloadVideo } from '../Videos/videoLibrary';
import SearchBar, { RecentSearch, useSearchDraft } from './SearchBar';
import SearchFilters, { changedFilters, FilterChip, SearchFilterValues } from './SearchFilters';
import { SearchRefreshStatus } from './SearchRefresh';
import { resultDetection } from './detection';
import { NotificationSeverity, notify } from '../Notification/notify';
import './SearchEntry.scss';

const HOME_RECENT_COUNT = 3;
const DOCK_RECENT_COUNT = 5;

/** The filters a new search starts from: the saved deployment defaults. */
const useDefaultFilters = (): SearchFilterValues => {
  const searchConfig = useAppSelector((state) => state.search.searchConfig);
  const defaultTopK = useAppSelector((state) => state.search.defaultTopK);
  const minPeakScore = searchConfig?.minPeakScoreDefault ?? 0;
  const topK = defaultTopK ?? defaultTopk;
  return useMemo(() => ({ timeFilter: null, topK, minPeakScore, tags: [] }), [topK, minPeakScore]);
};

/** Loads what the filters need (tags to pick from, the default score) once. */
const useSearchFilterData = () => {
  const dispatch = useAppDispatch();
  const hasConfig = useAppSelector((state) => Boolean(state.search.searchConfig));
  useEffect(() => {
    void dispatch(LoadTags());
  }, [dispatch]);
  useEffect(() => {
    if (!hasConfig) void dispatch(LoadSearchConfig());
  }, [hasConfig, dispatch]);
};

/** Text searches, newest first, with repeated wording shown once. */
const recentSearches = (queries: SearchQueryUI[], excludeId?: string): RecentSearch[] => {
  const seen = new Set<string>();
  return [...queries]
    .filter((query) => !query.image && query.query?.trim() && query.queryId !== excludeId)
    .sort((a, b) => (b.createdAt ?? '').localeCompare(a.createdAt ?? ''))
    .filter((query) => {
      const key = query.query.trim().toLowerCase();
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    })
    .map((query) => ({ queryId: query.queryId, label: query.query.trim() }));
};

const hasDraggedFiles = (event: DragEvent) => Array.from(event.dataTransfer?.types ?? []).includes('Files');

/** The search page before a search is opened: a large search bar and the filters it will use. */
export const SearchHome: FC = () => {
  const { t } = useTranslation();
  const dispatch = useAppDispatch();
  const { queries, suggestedTags } = useAppSelector(SearchSelector);
  const { videos } = useAppSelector(videosSelector);
  const defaults = useDefaultFilters();
  const [overrides, setOverrides] = useState<Partial<SearchFilterValues>>({});
  const [dragging, setDragging] = useState(false);
  const draft = useSearchDraft();
  useSearchFilterData();

  const values: SearchFilterValues = { ...defaults, ...overrides };
  const changed = changedFilters(values, defaults).size > 0;
  const recent = recentSearches(queries).slice(0, HOME_RECENT_COUNT);
  const indexKind = searchIndexKind();
  const indexed = videos.filter((video) =>
    indexKind === 'captions' ? video.textEmbeddings : video.searchEmbeddings,
  ).length;

  const submit = ({ query, image }: { query?: string; image?: string }) => {
    void dispatch(
      SearchAdd({
        query,
        image,
        tags: values.tags,
        timeFilter: values.timeFilter,
        minPeakScore: values.minPeakScore,
        topK: values.topK,
      }),
    );
    dispatch(UIActions.setMux(MuxFeatures.SEARCH));
  };

  const dropProps = imageSearchEnabled
    ? {
        onDragOver: (event: DragEvent<HTMLDivElement>) => {
          if (!hasDraggedFiles(event)) return;
          event.preventDefault();
          event.dataTransfer.dropEffect = 'copy';
          if (!dragging) setDragging(true);
        },
        onDragLeave: (event: DragEvent<HTMLDivElement>) => {
          if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragging(false);
        },
        onDrop: (event: DragEvent<HTMLDivElement>) => {
          if (!hasDraggedFiles(event)) return;
          event.preventDefault();
          setDragging(false);
          const file = event.dataTransfer.files?.[0];
          if (file) void draft.attachFile(file);
        },
      }
    : {};

  return (
    <div className={`vss-search-home${dragging ? ' is-dragging' : ''}`} data-testid='search-empty' {...dropProps}>
      <div className='vss-search-home__inner'>
        <div className='vss-search-home__bubble'>
          <Search size={24} aria-hidden='true' />
        </div>
        <h2>{t('searchEmptyTitle')}</h2>
        <p className='vss-search-home__lead'>{t(imageSearchEnabled ? 'searchEmptyBody' : 'searchEmptyBodyText')}</p>
        <SearchBar draft={draft} onSubmit={submit} size='lg' autoFocus />
        <SearchFilters
          values={values}
          defaults={defaults}
          tagOptions={suggestedTags}
          onChange={(patch) => setOverrides((current) => ({ ...current, ...patch }))}
          center
          ariaLabel={t('searchFiltersNext')}
        />
        <div className='vss-search-home__meta'>
          <span data-testid='search-indexed-count'>{t('searchIndexedCount', { count: indexed })}</span>
          <span>
            {changed ? (
              <button type='button' className='vss-link' onClick={() => setOverrides({})}>
                {t('searchFilterReset')}
              </button>
            ) : (
              <span>{t('searchFilterDefaults')}</span>
            )}
            {' · '}
            <button
              type='button'
              className='vss-link'
              onClick={() => dispatch(UIActions.openSettings(SettingsTab.PIPELINE))}
            >
              {t('searchFilterChangeDefaults')}
            </button>
          </span>
        </div>
        {recent.length > 0 && (
          <div className='vss-search-home__recent' role='group' aria-label={t('searchRecentTitle')}>
            {recent.map((item) => (
              <button
                key={item.queryId}
                type='button'
                className='vss-pill'
                title={item.label}
                onClick={() => dispatch(openQuery(item.queryId))}
              >
                <Search size={14} aria-hidden='true' />
                <span>{item.label}</span>
              </button>
            ))}
          </div>
        )}
        {imageSearchEnabled && (
          <div className='vss-search-home__drop' aria-hidden='true'>
            <Upload size={16} />
            {t(dragging ? 'searchDropActive' : 'searchDropHint')}
          </div>
        )}
      </div>
    </div>
  );
};

/** File name for a downloaded search image, with the extension taken from its data URL type. */
const searchImageFileName = (src: string): string => {
  const subtype = /^data:image\/([a-z0-9.+-]+)[;,]/i.exec(src)?.[1]?.toLowerCase();
  const ext = !subtype ? 'png' : subtype === 'jpeg' ? 'jpg' : subtype === 'svg+xml' ? 'svg' : subtype;
  return `search-image.${ext}`;
};

/** Search bar and filters above an open search; filter changes re-run it. */
export const SearchResultsDock: FC<{ query: SearchQueryUI }> = ({ query }) => {
  const { t } = useTranslation();
  const dispatch = useAppDispatch();
  const { queries, suggestedTags } = useAppSelector(SearchSelector);
  const defaults = useDefaultFilters();
  const draft = useSearchDraft(
    query.image ? '' : query.query,
    query.image ? { dataUrl: query.image, name: t('searchByImage') } : null,
  );
  useSearchFilterData();
  const [imagePreview, setImagePreview] = useState(false);

  const queryId = query.queryId;
  const values: SearchFilterValues = {
    timeFilter: query.timeFilter ?? null,
    topK: query.topK,
    minPeakScore: query.minPeakScore ?? defaults.minPeakScore,
    tags: query.tags ?? [],
  };
  const recent = recentSearches(queries, queryId).slice(0, DOCK_RECENT_COUNT);

  const rerun = (change: { timeFilter?: TimeFilterSelection | null; minPeakScore?: number; tags?: string[] }) =>
    void dispatch(RerunSearch({ queryId, ...change }));

  const submit = ({ query: text, image }: { query?: string; image?: string }) => {
    const unchanged = image ? image === query.image : !query.image && text === query.query.trim();
    if (unchanged) {
      rerun({ timeFilter: query.timeFilter });
      return;
    }
    void dispatch(
      SearchAdd({
        query: text,
        image,
        tags: values.tags,
        timeFilter: values.timeFilter,
        minPeakScore: values.minPeakScore,
        topK: values.topK,
      }),
    );
  };

  const onChange = (patch: Partial<SearchFilterValues>) => {
    if (patch.topK !== undefined) dispatch(SearchActions.updateTopK({ queryId, topK: patch.topK }));
    const change: { timeFilter?: TimeFilterSelection | null; minPeakScore?: number; tags?: string[] } = {};
    if (patch.timeFilter !== undefined) {
      dispatch(SearchActions.updateTimeFilter({ queryId, timeFilter: patch.timeFilter }));
      change.timeFilter = patch.timeFilter;
    }
    if (patch.minPeakScore !== undefined) {
      dispatch(SearchActions.updateMinPeakScore({ queryId, minPeakScore: patch.minPeakScore }));
      change.minPeakScore = patch.minPeakScore;
    }
    if (patch.tags !== undefined) {
      dispatch(SearchActions.updateTags({ queryId, tags: patch.tags }));
      change.tags = patch.tags;
    }
    if (Object.keys(change).length > 0) rerun(change);
  };

  const onReset = () => {
    const changed = changedFilters(values, defaults);
    const patch: Partial<SearchFilterValues> = {};
    if (changed.has('date')) patch.timeFilter = defaults.timeFilter;
    if (changed.has('count')) patch.topK = defaults.topK;
    if (changed.has('score')) patch.minPeakScore = defaults.minPeakScore;
    if (changed.has('tags')) patch.tags = defaults.tags;
    onChange(patch);
  };

  return (
    <div className={`vss-search-dock${query.image ? ' has-image' : ''}`}>
      {query.image && (
        <button
          type='button'
          className='vss-search-dock__image'
          data-testid='search-query-image'
          aria-label={t('searchQueryImageEnlarge')}
          title={t('searchQueryImageEnlarge')}
          onClick={() => setImagePreview(true)}
        >
          <img src={query.image} alt='' />
          <span className='vss-search-dock__image-tag'>{t('searchQueryImage')}</span>
          <Maximize size={14} aria-hidden='true' className='vss-search-dock__image-zoom' />
        </button>
      )}
      <div className='vss-search-dock__main'>
        <SearchBar draft={draft} onSubmit={submit} recent={recent} onRecent={(id) => dispatch(openQuery(id))} />
        <SearchFilters
          values={values}
          defaults={defaults}
          tagOptions={suggestedTags}
          onChange={onChange}
          onReset={onReset}
          ariaLabel={t('searchFiltersCurrent')}
        />
      </div>
      {query.image && (
        <Modal
          open={imagePreview}
          onRequestClose={() => setImagePreview(false)}
          modalHeading={t('searchQueryImage')}
          passiveModal
        >
          <ModalBody>
            <div className='vss-search-dock__preview'>
              <img src={query.image} alt={t('searchQueryImage')} className='vss-sbar__preview' />
              <span className='vss-search-dock__download'>
                <Button
                  kind='primary'
                  size='sm'
                  hasIconOnly
                  renderIcon={Download}
                  iconDescription={t('libActionDownload')}
                  tooltipPosition='left'
                  onClick={() => downloadVideo(query.image!, searchImageFileName(query.image!))}
                />
              </span>
            </div>
          </ModalBody>
        </Modal>
      )}
    </div>
  );
};

type ViewMenu = 'sort' | 'group' | null;

/** Result counts and the view controls (map, sort, group, re-run) for the open search. */
export const SearchResultsHeader: FC = () => {
  const { t } = useTranslation();
  const dispatch = useAppDispatch();
  const {
    selectedQuery,
    selectedResults,
    isSelectedRefreshing,
    isSelectedInitialLoading,
    isSelectedInProgress,
    refreshConfig,
  } = useAppSelector(SearchSelector);
  const { hasIntersections, mapDrawerOpen } = useAppSelector(geoSelector);
  const { showDetections } = useAppSelector(uiSelector);
  const [menu, setMenu] = useState<ViewMenu>(null);
  // Caption matches can have a peak timestamp, but not a frame to highlight.
  const hasDetections = useMemo(
    () =>
      searchIndexKind() !== 'captions' &&
      selectedResults.some((result) => resultDetection(result?.metadata?.best_frame_info) !== null),
    [selectedResults],
  );

  if (!selectedQuery) return null;
  const queryId = selectedQuery.queryId;
  const sortBy = selectedQuery.sortBy ?? 'relevance';
  const groupBy = selectedQuery.groupBy ?? 'none';

  const sortItems: { id: ResultSortBy; label: string }[] = [
    { id: 'relevance', label: t('sortRelevance') },
    { id: 'newest', label: t('sortNewest') },
    { id: 'oldest', label: t('sortOldest') },
  ];
  const groupItems: { id: ResultGroupBy; label: string }[] = [
    { id: 'none', label: t('groupNone') },
    { id: 'tag', label: t('groupTag') },
    { id: 'camera', label: t('groupCamera') },
  ];
  // Watched queries are re-run by the backend when new video is indexed.
  const watching = Boolean(selectedQuery.watch);
  const autoRefreshEnabled = refreshConfig?.enabled !== false;
  const refreshSeconds = Math.round((refreshConfig?.intervalMs ?? 0) / 1000);
  const watchHint = !autoRefreshEnabled
    ? t('autoRefreshUnavailable')
    : watching
      ? refreshSeconds > 0
        ? t('autoRefreshEnabledHint', { seconds: refreshSeconds })
        : t('autoRefreshLabel')
      : t('autoRefreshDisabledHint');
  const toggleWatch = () => {
    if (!autoRefreshEnabled) return;
    dispatch(SearchWatch({ queryId, watch: !watching }))
      .unwrap()
      .catch(() => notify(t('watchToggleFailure'), NotificationSeverity.ERROR));
  };

  const videoCount = new Set(selectedResults.map((result) => result?.metadata?.video_id).filter(Boolean)).size;

  const viewMenu = <T extends string>(
    key: Exclude<ViewMenu, null>,
    label: string,
    items: { id: T; label: string }[],
    current: T,
    initial: T,
    onPick: (id: T) => void,
  ) => (
    <FilterChip
      id={`result-${key}-by`}
      label={label}
      value={items.find((item) => item.id === current)?.label ?? ''}
      set={current !== initial}
      open={menu === key}
      onToggle={() => setMenu((open) => (open === key ? null : key))}
      onClose={() => setMenu(null)}
      alignEnd
      popoverLabel={label}
      popoverClassName='vss-fpop--narrow'
    >
      <div role='radiogroup' aria-label={label}>
        {items.map((item) => (
          <label key={item.id} className='vss-fpop__opt'>
            <input
              type='radio'
              name={`result-${key}-${queryId}`}
              checked={item.id === current}
              onChange={() => {
                onPick(item.id);
                setMenu(null);
              }}
            />
            <span>{item.label}</span>
          </label>
        ))}
      </div>
    </FilterChip>
  );

  return (
    <div className='vss-results-head'>
      <h3>{t('searchFilterResults')}</h3>
      {!isSelectedInitialLoading && (
        <span className='vss-results-head__meta'>
          {t('searchResultsClips', { count: selectedResults.length })} ·{' '}
          {t('searchResultsVideos', { count: videoCount })}
        </span>
      )}
      {!isSelectedInitialLoading && <SearchRefreshStatus query={selectedQuery} busy={isSelectedRefreshing} />}
      <span className='vss-results-head__spacer' />
      {hasIntersections && (
        <Button
          kind='ghost'
          size='sm'
          aria-pressed={mapDrawerOpen}
          aria-controls='map-drawer'
          onClick={() => dispatch(GeoActions.toggleMapDrawer())}
        >
          {t('MapView')}
        </Button>
      )}
      <button
        type='button'
        className={`vss-fchip__btn${watching && autoRefreshEnabled ? ' is-set' : ''}`}
        aria-pressed={watching}
        // aria-disabled rather than disabled, so the hint stays reachable by keyboard.
        aria-disabled={!autoRefreshEnabled}
        title={watchHint}
        data-testid='search-watch-toggle'
        onClick={toggleWatch}
      >
        {watching && autoRefreshEnabled ? (
          <Notification size={14} aria-hidden='true' className='vss-fchip__icon' />
        ) : (
          <NotificationOff size={14} aria-hidden='true' className='vss-fchip__icon' />
        )}
        <span className='vss-fchip__label'>{t('watchToggle')}</span>
        <b className='vss-fchip__value'>{t(watching && autoRefreshEnabled ? 'stateOn' : 'stateOff')}</b>
      </button>
      {hasDetections && (
        <button
          type='button'
          className={`vss-fchip__btn${showDetections ? ' is-set' : ''}`}
          aria-pressed={showDetections}
          title={t('detectionToggleHelp')}
          data-testid='detections-toggle'
          onClick={() => {
            dispatch(UIActions.toggleDetections());
            try {
              window.localStorage.setItem(SHOW_DETECTIONS_KEY, String(!showDetections));
            } catch {
              // Storage can be unavailable (private mode); the choice still applies this session.
            }
          }}
        >
          {showDetections ? (
            <View size={14} aria-hidden='true' className='vss-fchip__icon' />
          ) : (
            <ViewOff size={14} aria-hidden='true' className='vss-fchip__icon' />
          )}
          <span className='vss-fchip__label'>{t('detectionToggle')}</span>
          <b className='vss-fchip__value'>{t(showDetections ? 'stateOn' : 'stateOff')}</b>
        </button>
      )}
      <span className='vss-results-head__view'>
        {viewMenu('sort', t('sortBy'), sortItems, sortBy, 'relevance' as ResultSortBy, (id) =>
          dispatch(SearchActions.setSortBy({ queryId, sortBy: id })),
        )}
        {viewMenu('group', t('groupBy'), groupItems, groupBy, 'none' as ResultGroupBy, (id) =>
          dispatch(SearchActions.setGroupBy({ queryId, groupBy: id })),
        )}
      </span>
      <button
        type='button'
        className='vss-ib'
        aria-label={t('SearchRerun')}
        title={t('SearchRerun')}
        // aria-disabled rather than disabled, so keyboard focus stays on the button.
        aria-disabled={isSelectedInProgress}
        data-testid='search-rerun'
        onClick={() => {
          if (!isSelectedInProgress) void dispatch(RerunSearch({ queryId, timeFilter: selectedQuery.timeFilter }));
        }}
      >
        <Renew size={16} aria-hidden='true' className={isSelectedInProgress ? 'vss-spin' : undefined} />
      </button>
    </div>
  );
};

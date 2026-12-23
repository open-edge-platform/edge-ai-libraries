// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import {
  Button,
  Checkbox,
  Dropdown,
  InlineNotification,
  Loading,
  OverflowMenu,
  OverflowMenuItem,
  Pagination,
  Search as SearchInput,
  Tag,
} from '@carbon/react';
import { FolderOpen, Grid, List, MagicWand, Search, TrashCan, Upload, VideoChat } from '@carbon/icons-react';
import { FC, useContext, useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { shallowEqual } from 'react-redux';
import { FEATURE_CAMERA_CONFIG, FEATURE_SEARCH, FEATURE_SUMMARY } from '../../config';
import { selectSearchPending } from '../../redux/library/librarySlice';
import { useAppDispatch, useAppSelector } from '../../redux/store';
import { StateActionStatus } from '../../redux/summary/summary';
import { SummarySelector } from '../../redux/summary/summarySlice';
import { selectCaptioningStateIds } from '../../redux/summary/videoFrameSlice';
import { Video } from '../../redux/video/video';
import { videosLoad, videosSelector } from '../../redux/video/videoSlice';
import { FEATURE_STATE } from '../../utils/constant';
import { searchIndexKind } from '../../utils/featureFlags';
import CameraConfigModal from '../VideoActions/CameraConfigModal';
import SummarizeModal from '../VideoActions/SummarizeModal';
import DeleteVideosModal from './DeleteVideosModal';
import EditVideoModal from './EditVideoModal';
import { VideosHeaderSlot } from './headerSlot';
import StatusTags from './StatusTags';
import UploadVideosDrawer from './UploadVideosDrawer';
import { useLibraryActions } from './useLibraryActions';
import VideoDetailDrawer from './VideoDetailDrawer';
import {
  buildLibraryRows,
  notProcessedKey,
  DEFAULT_FILTERS,
  downloadVideo,
  filterAndSortRows,
  formatDate,
  isFiltered,
  LibraryFilters,
  LibraryRow,
  LibrarySort,
  LibraryStatus,
} from './videoLibrary';
import VideoThumb from './VideoThumb';

type Layout = 'table' | 'grid';
const PAGE_SIZES = [10, 25, 50];

interface Option<T> {
  id: T;
  text: string;
}

const VideosTab: FC = () => {
  const { t } = useTranslation();
  const dispatch = useAppDispatch();
  const { videos, getVideoUrl } = useAppSelector(videosSelector);
  const loading = useAppSelector((state) => state.videos.status === StateActionStatus.IN_PROGRESS);
  const { sidebarSummaries } = useAppSelector(SummarySelector);
  const searchPending = useAppSelector(selectSearchPending);
  const captioningStateIds = useAppSelector(selectCaptioningStateIds, shallowEqual);
  const suggestedTags = useAppSelector((state) => state.search.suggestedTags ?? []);
  const actions = useLibraryActions();

  const hasSearch = FEATURE_SEARCH === FEATURE_STATE.ON;
  // Only the frame index has an "add to search" step; captions come from summarizing.
  const searchIndex = searchIndexKind();
  const canAddToSearch = searchIndex === 'frames';
  const hasSummary = FEATURE_SUMMARY === FEATURE_STATE.ON;
  const hasCameraFolders = hasSearch && FEATURE_CAMERA_CONFIG === FEATURE_STATE.ON;

  const [filters, setFilters] = useState<LibraryFilters>(DEFAULT_FILTERS);
  const [layout, setLayout] = useState<Layout>('table');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(PAGE_SIZES[0]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [loadFailed, setLoadFailed] = useState(false);

  const [uploadOpen, setUploadOpen] = useState(false);
  const headerSlot = useContext(VideosHeaderSlot);
  const [cameraFoldersOpen, setCameraFoldersOpen] = useState(false);
  const [detailId, setDetailId] = useState<string | null>(null);
  const [editVideo, setEditVideo] = useState<Video | null>(null);
  const [deleteRows, setDeleteRows] = useState<LibraryRow[]>([]);
  const [summarizeVideo, setSummarizeVideo] = useState<Video | null>(null);

  const load = () => {
    setLoadFailed(false);
    void dispatch(videosLoad()).then((result) => setLoadFailed(videosLoad.rejected.match(result)));
  };

  useEffect(load, []); // eslint-disable-line react-hooks/exhaustive-deps

  const rows = useMemo(
    () => buildLibraryRows(videos, sidebarSummaries, searchPending, captioningStateIds, searchIndex),
    [videos, sidebarSummaries, searchPending, captioningStateIds, searchIndex],
  );
  const visible = useMemo(() => filterAndSortRows(rows, filters), [rows, filters]);
  const pageCount = Math.max(1, Math.ceil(visible.length / pageSize));
  const currentPage = Math.min(page, pageCount);
  const pageRows = visible.slice((currentPage - 1) * pageSize, currentPage * pageSize);

  // Drop selections that no longer exist, e.g. after a delete from another tab.
  useEffect(() => {
    const ids = new Set(videos.map((video) => video.videoId));
    setSelected((current) => {
      const next = new Set([...current].filter((id) => ids.has(id)));
      return next.size === current.size ? current : next;
    });
    if (detailId && !ids.has(detailId)) setDetailId(null);
  }, [videos, detailId]);

  const selectedRows = rows.filter((row) => selected.has(row.video.videoId));
  const detailRow = rows.find((row) => row.video.videoId === detailId) ?? null;
  const allOnPage = pageRows.length > 0 && pageRows.every((row) => selected.has(row.video.videoId));
  const someOnPage = pageRows.some((row) => selected.has(row.video.videoId));

  const updateFilters = (patch: Partial<LibraryFilters>) => {
    setFilters((current) => ({ ...current, ...patch }));
    setPage(1);
  };

  const toggle = (videoId: string, checked: boolean) =>
    setSelected((current) => {
      const next = new Set(current);
      if (checked) next.add(videoId);
      else next.delete(videoId);
      return next;
    });

  const togglePage = (checked: boolean) =>
    setSelected((current) => {
      const next = new Set(current);
      pageRows.forEach((row) => (checked ? next.add(row.video.videoId) : next.delete(row.video.videoId)));
      return next;
    });

  const tagOptions: Option<string | null>[] = [
    { id: null, text: t('libAllTags') },
    ...suggestedTags.map((tag) => ({ id: tag, text: tag })),
  ];
  const statusOptions: Option<LibraryStatus | null>[] = [
    { id: null, text: t('libAllStatuses') },
    ...(hasSearch ? [{ id: LibraryStatus.SEARCHABLE, text: t('libStatusSearchable') }] : []),
    ...(hasSummary ? [{ id: LibraryStatus.SUMMARIZED, text: t('libStatusSummarizedFilter') }] : []),
    { id: LibraryStatus.PROCESSING, text: t('libStatusProcessing') },
    { id: LibraryStatus.NOT_PROCESSED, text: t(notProcessedKey(hasSearch, hasSummary)) },
  ];
  const sortOptions: Option<LibrarySort>[] = [
    { id: LibrarySort.NEWEST, text: t('sortNewest') },
    { id: LibrarySort.OLDEST, text: t('sortOldest') },
    { id: LibrarySort.NAME, text: t('libSortName') },
  ];

  const rowMenu = (row: LibraryRow, align: 'left' | 'top-end') => {
    const url = getVideoUrl(row.video.videoId);
    return (
      <OverflowMenu
        size='sm'
        flipped
        align={align}
        aria-label={t('libRowActions', { name: row.displayName })}
        iconDescription={t('libRowActions', { name: row.displayName })}
      >
        <OverflowMenuItem itemText={t('libActionDetails')} onClick={() => setDetailId(row.video.videoId)} />
        {hasSummary && (
          <OverflowMenuItem itemText={t('libActionSummarize')} onClick={() => setSummarizeVideo(row.video)} />
        )}
        {canAddToSearch && !row.searchable && (
          <OverflowMenuItem
            itemText={t('libActionAddToSearch')}
            disabled={row.busy !== null}
            onClick={() => void actions.addToSearch([row])}
          />
        )}
        <OverflowMenuItem itemText={t('libEditTitle')} onClick={() => setEditVideo(row.video)} />
        <OverflowMenuItem itemText={t('libActionDuplicate')} onClick={() => void actions.duplicate(row)} />
        {url && <OverflowMenuItem itemText={t('libActionDownload')} onClick={() => downloadVideo(url, row.fileName)} />}
        <OverflowMenuItem hasDivider isDelete itemText={t('delete')} onClick={() => setDeleteRows([row])} />
      </OverflowMenu>
    );
  };

  const nameCell = (row: LibraryRow) => (
    <button type='button' className='vlib-namebtn' onClick={() => setDetailId(row.video.videoId)}>
      <b title={row.displayName}>{row.displayName}</b>
      <small title={row.fileName}>{row.fileName}</small>
    </button>
  );

  const rowCheckbox = (row: LibraryRow, prefix: string) => (
    <Checkbox
      id={`${prefix}-${row.video.videoId}`}
      labelText={t('libSelectVideo', { name: row.displayName })}
      hideLabel
      checked={selected.has(row.video.videoId)}
      onChange={(_event, { checked }) => toggle(row.video.videoId, checked)}
    />
  );

  const renderBody = () => {
    if (loadFailed && videos.length === 0) {
      return (
        <div className='vlib-empty'>
          <InlineNotification kind='error' lowContrast hideCloseButton title={t('libLoadFailed')} />
          <Button kind='tertiary' size='sm' onClick={load}>
            {t('libRetry')}
          </Button>
        </div>
      );
    }
    if (loading && videos.length === 0) {
      return (
        <div className='vlib-empty'>
          <Loading small withOverlay={false} description={t('libLoading')} />
        </div>
      );
    }
    if (videos.length === 0) {
      return (
        <div className='vlib-empty' data-testid='videos-empty'>
          <span className='vlib-empty__icon'>
            <VideoChat size={24} aria-hidden='true' />
          </span>
          <h2>{t('libEmptyTitle')}</h2>
          <p>{t('libEmptyBody')}</p>
          <div className='vlib-empty__actions'>
            <Button kind='primary' size='md' renderIcon={Upload} onClick={() => setUploadOpen(true)}>
              {t('libUploadVideos')}
            </Button>
          </div>
        </div>
      );
    }
    if (visible.length === 0) {
      return (
        <div className='vlib-empty' data-testid='videos-no-match'>
          <h2>{t('libNoMatchTitle')}</h2>
          <p>{t('libNoMatchBody')}</p>
          <Button kind='tertiary' size='sm' onClick={() => updateFilters({ query: '', tag: null, status: null })}>
            {t('libClearFilters')}
          </Button>
        </div>
      );
    }
    if (layout === 'grid') {
      return (
        <div className='vlib-grid' data-testid='videos-grid'>
          {pageRows.map((row) => (
            <article key={row.video.videoId} className='vlib-tile' aria-selected={selected.has(row.video.videoId)}>
              <div className='vlib-tile__cb'>{rowCheckbox(row, 'vlib-tile')}</div>
              <VideoThumb url={getVideoUrl(row.video.videoId)} large />
              <div className='vlib-tile__body'>
                <div className='vlib-tile__title'>
                  {nameCell(row)}
                  {rowMenu(row, 'top-end')}
                </div>
                <StatusTags row={row} />
                <small className='vlib-dim'>{formatDate(row.video.createdAt)}</small>
              </div>
            </article>
          ))}
        </div>
      );
    }
    return (
      <table className='vlib-table' data-testid='videos-table'>
        <thead>
          <tr>
            <th className='vlib-cb'>
              <Checkbox
                id='vlib-select-page'
                labelText={t('libSelectAll')}
                hideLabel
                checked={allOnPage}
                indeterminate={someOnPage && !allOnPage}
                onChange={(_event, { checked }) => togglePage(checked)}
              />
            </th>
            <th>{t('libColVideo')}</th>
            <th>{t('libColTags')}</th>
            <th>{t('libColStatus')}</th>
            <th>{t('libColUploaded')}</th>
            <th className='vlib-act'>
              <span className='cds--visually-hidden'>{t('libColActions')}</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {pageRows.map((row) => (
            <tr key={row.video.videoId} aria-selected={selected.has(row.video.videoId)}>
              <td className='vlib-cb'>{rowCheckbox(row, 'vlib-row')}</td>
              <td className='vlib-namecol'>
                <div className='vlib-vcell'>
                  <VideoThumb url={getVideoUrl(row.video.videoId)} />
                  {nameCell(row)}
                </div>
              </td>
              <td>
                {row.video.tags?.length ? (
                  <div className='vlib-tags'>
                    {row.video.tags.map((tag) => (
                      <Tag key={tag} type='blue' size='sm'>
                        {tag}
                      </Tag>
                    ))}
                  </div>
                ) : (
                  <span className='vlib-dim'>—</span>
                )}
              </td>
              <td>
                <StatusTags row={row} />
              </td>
              <td className='vlib-dim'>{formatDate(row.video.createdAt)}</td>
              <td className='vlib-act'>{rowMenu(row, 'left')}</td>
            </tr>
          ))}
        </tbody>
      </table>
    );
  };

  const showPager = visible.length > 0;

  const primaryActions = (
    <>
      {hasCameraFolders && (
        <Button kind='secondary' size='md' renderIcon={FolderOpen} onClick={() => setCameraFoldersOpen(true)}>
          {t('libCameraFolders')}
        </Button>
      )}
      <Button
        kind='primary'
        size='md'
        renderIcon={Upload}
        onClick={() => setUploadOpen(true)}
        data-testid='upload-videos-button'
      >
        {t('libUploadVideos')}
      </Button>
    </>
  );

  return (
    <>
      <div className='vlib-toolbar'>
        <SearchInput
          size='md'
          labelText={t('libSearchByName')}
          placeholder={t('libSearchByName')}
          value={filters.query}
          onChange={(event) => updateFilters({ query: event.target.value })}
          closeButtonLabelText={t('libClearFilters')}
        />
        <Dropdown<Option<string | null>>
          id='vlib-tag-filter'
          size='md'
          label={t('libAllTags')}
          titleText={t('libColTags')}
          hideLabel
          items={tagOptions}
          itemToString={(item) => item?.text ?? ''}
          selectedItem={tagOptions.find((option) => option.id === filters.tag) ?? tagOptions[0]}
          onChange={({ selectedItem }) => updateFilters({ tag: selectedItem?.id ?? null })}
        />
        <Dropdown<Option<LibraryStatus | null>>
          id='vlib-status-filter'
          size='md'
          label={t('libAllStatuses')}
          titleText={t('libColStatus')}
          hideLabel
          items={statusOptions}
          itemToString={(item) => item?.text ?? ''}
          selectedItem={statusOptions.find((option) => option.id === filters.status) ?? statusOptions[0]}
          onChange={({ selectedItem }) => updateFilters({ status: selectedItem?.id ?? null })}
        />
        <Dropdown<Option<LibrarySort>>
          id='vlib-sort'
          size='md'
          label={t('sortNewest')}
          titleText={t('sortNewest')}
          hideLabel
          items={sortOptions}
          itemToString={(item) => item?.text ?? ''}
          selectedItem={sortOptions.find((option) => option.id === filters.sort)}
          onChange={({ selectedItem }) => selectedItem && updateFilters({ sort: selectedItem.id })}
        />
        {isFiltered(filters) && (
          <button
            type='button'
            className='vlib-link'
            onClick={() => updateFilters({ query: '', tag: null, status: null })}
          >
            {t('libClearFilters')}
          </button>
        )}
        <span className='vlib-push' />
        <div className='vlib-seg' role='group' aria-label={t('libLayout')}>
          <button
            type='button'
            aria-pressed={layout === 'table'}
            aria-label={t('libTableView')}
            title={t('libTableView')}
            onClick={() => setLayout('table')}
          >
            <List size={16} />
          </button>
          <button
            type='button'
            aria-pressed={layout === 'grid'}
            aria-label={t('libGridView')}
            title={t('libGridView')}
            onClick={() => setLayout('grid')}
          >
            <Grid size={16} />
          </button>
        </div>
        {headerSlot ? createPortal(primaryActions, headerSlot) : primaryActions}
      </div>

      {selected.size > 0 && (
        <div className='vlib-bulkbar' role='region' aria-label={t('libSelected', { count: selected.size })}>
          <b>{t('libSelected', { count: selected.size })}</b>
          {canAddToSearch && (
            <Button
              kind='ghost'
              size='sm'
              renderIcon={Search}
              onClick={() => {
                void actions.addToSearch(selectedRows);
                setSelected(new Set());
              }}
            >
              {t('libActionAddToSearch')}
            </Button>
          )}
          {hasSummary && (
            <Button
              kind='ghost'
              size='sm'
              renderIcon={MagicWand}
              onClick={() => {
                void actions.summarizeDefaults(selectedRows);
                setSelected(new Set());
              }}
            >
              {t('libActionSummarize')}
            </Button>
          )}
          <Button kind='danger--ghost' size='sm' renderIcon={TrashCan} onClick={() => setDeleteRows(selectedRows)}>
            {t('delete')}
          </Button>
          <span className='vlib-push' />
          <button type='button' className='vlib-link' onClick={() => setSelected(new Set())}>
            {t('libClearSelection')}
          </button>
        </div>
      )}

      <div className='vlib-card' aria-busy={loading}>
        {renderBody()}
        {showPager && (
          <div className='vlib-pager'>
            <Pagination
              backwardText={t('libPrevPage')}
              forwardText={t('libNextPage')}
              itemsPerPageText={t('libItemsPerPage')}
              page={currentPage}
              pageSize={pageSize}
              pageSizes={PAGE_SIZES}
              totalItems={visible.length}
              itemRangeText={(start: number, end: number, total: number) => t('libPagerItems', { start, end, total })}
              onChange={({ page: nextPage, pageSize: nextSize }: { page: number; pageSize: number }) => {
                setPage(nextPage);
                setPageSize(nextSize);
              }}
            />
          </div>
        )}
      </div>

      <UploadVideosDrawer open={uploadOpen} onClose={() => setUploadOpen(false)} />

      <VideoDetailDrawer
        row={detailRow}
        videoUrl={detailRow ? getVideoUrl(detailRow.video.videoId) : null}
        onClose={() => setDetailId(null)}
        onEdit={(row) => setEditVideo(row.video)}
        onDelete={(row) => setDeleteRows([row])}
        onDuplicate={(row) => void actions.duplicate(row)}
        onSummarize={(row) => setSummarizeVideo(row.video)}
        onAddToSearch={(row) => void actions.addToSearch([row])}
      />

      <EditVideoModal video={editVideo} onClose={() => setEditVideo(null)} />

      <DeleteVideosModal
        rows={deleteRows}
        onClose={() => setDeleteRows([])}
        onDeleted={(ids) => setSelected((current) => new Set([...current].filter((id) => !ids.includes(id))))}
      />

      {summarizeVideo && <SummarizeModal open initialVideo={summarizeVideo} onClose={() => setSummarizeVideo(null)} />}

      {hasCameraFolders && <CameraConfigModal open={cameraFoldersOpen} onClose={() => setCameraFoldersOpen(false)} />}
    </>
  );
};

export default VideosTab;

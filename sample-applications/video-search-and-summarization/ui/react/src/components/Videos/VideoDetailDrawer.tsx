// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Button, IconButton, Tag } from '@carbon/react';
import { Copy, Download, Edit, MagicWand, Search, TrashCan } from '@carbon/icons-react';
import { FC, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { FEATURE_SEARCH, FEATURE_SUMMARY } from '../../config';
import { useAppDispatch } from '../../redux/store';
import { StateActionStatus, UISummaryState } from '../../redux/summary/summary';
import { SummaryActions, SummaryRemove } from '../../redux/summary/summarySlice';
import { MuxFeatures } from '../../redux/ui/ui.model';
import { UIActions } from '../../redux/ui/ui.slice';
import { FEATURE_STATE } from '../../utils/constant';
import { searchIndexKind } from '../../utils/featureFlags';
import { NotificationSeverity, notify } from '../Notification/notify';
import PopupModal from '../PopupModal/PopupModal';
import SidePanel from './SidePanel';
import StatusTags from './StatusTags';
import { downloadVideo, formatDateTime, isSummaryActive, LibraryRow } from './videoLibrary';

export interface VideoDetailDrawerProps {
  row: LibraryRow | null;
  videoUrl: string | null;
  onClose: () => void;
  onEdit: (row: LibraryRow) => void;
  onDelete: (row: LibraryRow) => void;
  onDuplicate: (row: LibraryRow) => void;
  onSummarize: (row: LibraryRow) => void;
  onAddToSearch: (row: LibraryRow) => void;
}

const summaryStatus = (summary: UISummaryState): 'complete' | 'running' | 'queued' | 'failed' => {
  if (summary.videoSummaryStatus === StateActionStatus.COMPLETE) return 'complete';
  if (summary.videoSummaryStatus === StateActionStatus.ERROR || summary.chunkingStatus === StateActionStatus.ERROR) {
    return 'failed';
  }
  if (summary.chunkingStatus === StateActionStatus.QUEUED) return 'queued';
  if (isSummaryActive(summary) && summary.videoSummaryStatus !== StateActionStatus.READY) return 'running';
  return 'queued';
};

const VideoDetailDrawer: FC<VideoDetailDrawerProps> = ({
  row,
  videoUrl,
  onClose,
  onEdit,
  onDelete,
  onDuplicate,
  onSummarize,
  onAddToSearch,
}) => {
  const { t } = useTranslation();
  const dispatch = useAppDispatch();
  const [summaryToDelete, setSummaryToDelete] = useState<UISummaryState | null>(null);
  const hasSearch = FEATURE_SEARCH === FEATURE_STATE.ON;
  const canAddToSearch = searchIndexKind() === 'frames';
  const hasSummary = FEATURE_SUMMARY === FEATURE_STATE.ON;

  if (!row) return null;
  const { video } = row;

  const openSummary = (stateId: string) => {
    dispatch(SummaryActions.selectSummary(stateId));
    dispatch(UIActions.setMux(MuxFeatures.SUMMARY));
  };

  const removeSummary = async () => {
    if (!summaryToDelete) return;
    const target = summaryToDelete;
    setSummaryToDelete(null);
    const result = await dispatch(SummaryRemove(target.stateId));
    notify(
      SummaryRemove.fulfilled.match(result) ? t('summaryDeleteSuccess') : t('summaryDeleteFailed'),
      SummaryRemove.fulfilled.match(result) ? NotificationSeverity.SUCCESS : NotificationSeverity.ERROR,
    );
  };

  const footer = (
    <>
      <Button kind='danger--ghost' renderIcon={TrashCan} onClick={() => onDelete(row)}>
        {t('delete')}
      </Button>
      <span className='vlib-push' />
      <Button kind='ghost' renderIcon={Copy} onClick={() => onDuplicate(row)}>
        {t('libActionDuplicate')}
      </Button>
      {videoUrl && (
        <Button kind='secondary' renderIcon={Download} onClick={() => downloadVideo(videoUrl, row.fileName)}>
          {t('libActionDownload')}
        </Button>
      )}
    </>
  );

  return (
    <>
      <SidePanel
        open
        title={row.displayName}
        subtitle={row.fileName}
        onClose={onClose}
        footer={footer}
        testId='video-detail-drawer'
      >
        {videoUrl && (
          <video className='vlib-player' src={videoUrl} controls preload='metadata' aria-label={row.displayName} />
        )}

        <section className='vlib-sec'>
          <div className='vlib-sec__head'>
            <h4>{t('libColTags')}</h4>
            <Button kind='ghost' size='sm' renderIcon={Edit} onClick={() => onEdit(row)}>
              {t('libDetailEdit')}
            </Button>
          </div>
          {video.tags?.length ? (
            <div className='vlib-tags'>
              {video.tags.map((tag) => (
                <Tag key={tag} type='blue' size='sm'>
                  {tag}
                </Tag>
              ))}
            </div>
          ) : (
            <p className='vlib-dim'>{t('libDetailNoTags')}</p>
          )}
        </section>

        <section className='vlib-sec'>
          <div className='vlib-sec__head'>
            <h4>{t('libDetailInfo')}</h4>
          </div>
          <dl className='vlib-kv'>
            <dt>{t('libColStatus')}</dt>
            <dd>
              <StatusTags row={row} />
            </dd>
            <dt>{t('libDetailVideoId')}</dt>
            <dd className='vlib-mono'>{video.videoId}</dd>
            <dt>{t('libColUploaded')}</dt>
            <dd>{formatDateTime(video.createdAt)}</dd>
            <dt>{t('libDetailUpdated')}</dt>
            <dd>{formatDateTime(video.updatedAt)}</dd>
            {video.dataStore?.bucket && (
              <>
                <dt>{t('libDetailStorage')}</dt>
                <dd className='vlib-mono'>
                  {video.dataStore.bucket}/{video.dataStore.objectName ?? row.fileName}
                </dd>
              </>
            )}
          </dl>
        </section>

        {hasSearch && (
          <section className='vlib-sec'>
            <div className='vlib-sec__head'>
              <h4>{t('search')}</h4>
              {canAddToSearch && !row.searchable && (
                <Button
                  kind='ghost'
                  size='sm'
                  renderIcon={Search}
                  disabled={row.busy !== null}
                  onClick={() => onAddToSearch(row)}
                >
                  {t('libActionAddToSearch')}
                </Button>
              )}
            </div>
            <p className='vlib-dim'>
              {row.busy === 'search'
                ? t('libStatusAddingToSearch')
                : row.searchable
                  ? t('libStatusSearchable')
                  : row.captionSearchable
                    ? t('libStatusCaptionSearchHint')
                    : canAddToSearch
                      ? t('libDetailNotSearchable')
                      : t('libDetailSummarizeToSearch')}
            </p>
          </section>
        )}

        {hasSummary && (
          <section className='vlib-sec'>
            <div className='vlib-sec__head'>
              <h4>{t('libDetailSummaries')}</h4>
              <Button kind='ghost' size='sm' renderIcon={MagicWand} onClick={() => onSummarize(row)}>
                {t('libActionSummarize')}
              </Button>
            </div>
            {row.summaries.length === 0 ? (
              <p className='vlib-dim'>{t('libDetailNoSummaries')}</p>
            ) : (
              <ul className='vlib-rows'>
                {row.summaries.map((summary) => {
                  const status = summaryStatus(summary);
                  return (
                    <li key={summary.stateId}>
                      <span title={summary.title}>{summary.title || summary.stateId}</span>
                      <Tag
                        type={
                          status === 'complete'
                            ? 'green'
                            : status === 'running'
                              ? 'blue'
                              : status === 'failed'
                                ? 'red'
                                : 'gray'
                        }
                        size='sm'
                        title={status === 'failed' ? (summary.lastError ?? undefined) : undefined}
                      >
                        {status === 'complete'
                          ? t('completeTag')
                          : status === 'running'
                            ? t('libSummaryRunning')
                            : status === 'failed'
                              ? t('errorWithUpperCase')
                              : summary.queuePosition
                                ? t('ingestQueuePosition', { position: summary.queuePosition })
                                : t('libSummaryQueued')}
                      </Tag>
                      <Button kind='ghost' size='sm' onClick={() => openSummary(summary.stateId)}>
                        {t('libDetailOpen')}
                      </Button>
                      <IconButton
                        kind='ghost'
                        size='sm'
                        align='left'
                        label={t('libDetailDeleteSummary', { title: summary.title || summary.stateId })}
                        disabled={isSummaryActive(summary)}
                        onClick={() => setSummaryToDelete(summary)}
                      >
                        <TrashCan />
                      </IconButton>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
        )}
      </SidePanel>

      {summaryToDelete && (
        <PopupModal
          open
          onOpen={() => undefined}
          headingMsg={t('deleteSummary')}
          primaryButtonText={t('delete')}
          secondaryButtonText={t('cancel')}
          onSubmit={() => void removeSummary()}
          onClose={() => setSummaryToDelete(null)}
        >
          <p>
            {t('thisWillDelete')}
            <strong>{summaryToDelete.title}</strong>.
          </p>
        </PopupModal>
      )}
    </>
  );
};

export default VideoDetailDrawer;

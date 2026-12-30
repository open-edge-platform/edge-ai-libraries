// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { InlineNotification, Modal } from '@carbon/react';
import { FC, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { FEATURE_SEARCH, FEATURE_SUMMARY } from '../../config';
import { useAppDispatch } from '../../redux/store';
import { SummaryActions } from '../../redux/summary/summarySlice';
import { videoDelete } from '../../redux/video/videoSlice';
import { FEATURE_STATE } from '../../utils/constant';
import { NotificationSeverity, notify } from '../Notification/notify';
import { LibraryRow } from './videoLibrary';

export interface DeleteVideosModalProps {
  rows: LibraryRow[];
  onClose: () => void;
  onDeleted?: (videoIds: string[]) => void;
}

const DeleteVideosModal: FC<DeleteVideosModalProps> = ({ rows, onClose, onDeleted }) => {
  const { t } = useTranslation();
  const dispatch = useAppDispatch();
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (rows.length === 0) return null;

  const single = rows.length === 1 ? rows[0] : null;
  const deletable = rows.filter((row) => row.busy === null);
  const skipped = rows.length - deletable.length;
  const summaries = FEATURE_SUMMARY === FEATURE_STATE.ON ? deletable.flatMap((row) => row.summaries) : [];
  const showSearch = FEATURE_SEARCH === FEATURE_STATE.ON;

  if (deletable.length === 0) {
    const reason = single
      ? single.busy === 'search'
        ? t('libDeleteBlockedSearch')
        : t('libDeleteBlockedSummary')
      : t('libDeleteBlockedAll');
    return (
      <Modal
        open
        size='sm'
        passiveModal={false}
        className='vlib-dialog'
        modalHeading={single ? t('libDeleteBlockedTitle', { name: single.displayName }) : t('libDeleteBlockedAll')}
        primaryButtonText={t('libOk')}
        onRequestSubmit={onClose}
        onRequestClose={onClose}
        data-testid='delete-blocked-modal'
      >
        <InlineNotification kind='info' lowContrast hideCloseButton title={reason} />
      </Modal>
    );
  }

  const confirm = async () => {
    setDeleting(true);
    setError(null);
    const deleted: string[] = [];
    const failures: string[] = [];
    for (const row of deletable) {
      const result = await dispatch(videoDelete(row.video.videoId));
      if (videoDelete.fulfilled.match(result)) {
        deleted.push(row.video.videoId);
        dispatch(SummaryActions.removeSummariesForVideo(row.video.videoId));
      } else {
        failures.push(
          single
            ? (result.payload?.message ?? t('libDeleteFailed'))
            : `${row.displayName}: ${result.payload?.message ?? t('libDeleteFailed')}`,
        );
      }
    }
    setDeleting(false);
    if (deleted.length > 0) {
      notify(t('libDeleted', { count: deleted.length }), NotificationSeverity.SUCCESS);
      onDeleted?.(deleted);
    }
    if (failures.length > 0) {
      if (single) {
        setError(failures[0]);
        return;
      }
      notify(failures.join('; '), NotificationSeverity.ERROR, 8000);
    }
    onClose();
  };

  const heading = single
    ? t('libDeleteTitle', { name: single.displayName })
    : t('libDeleteTitleMany', { count: deletable.length });
  const button = single
    ? summaries.length > 0
      ? t('libDeleteButtonSummaries', { count: summaries.length })
      : t('libDeleteButton')
    : t('libDeleteButtonMany', { count: deletable.length });

  return (
    <Modal
      open
      danger
      size='sm'
      className='vlib-dialog'
      modalHeading={heading}
      primaryButtonText={button}
      secondaryButtonText={t('cancel')}
      primaryButtonDisabled={deleting}
      loadingStatus={deleting ? 'active' : 'inactive'}
      onRequestSubmit={() => void confirm()}
      onRequestClose={() => !deleting && onClose()}
      data-testid='delete-videos-modal'
    >
      <p>{t('libDeleteIntro')}</p>
      <ul className='vlib-bullets'>
        <li>{single ? t('libDeleteFile') : t('libDeleteFiles')}</li>
        {showSearch && <li>{single ? t('libDeleteIndex') : t('libDeleteIndexMany')}</li>}
        {summaries.length > 0 && (
          <li>
            <b>
              {single
                ? t('libDeleteSummaries', { count: summaries.length })
                : t('libDeleteSummariesMany', { count: summaries.length })}
            </b>
            <ul>
              {summaries.map((summary) => (
                <li key={summary.stateId}>{summary.title || summary.stateId}</li>
              ))}
            </ul>
          </li>
        )}
      </ul>
      {skipped > 0 && (
        <InlineNotification kind='info' lowContrast hideCloseButton title={t('libDeleteSkipped', { count: skipped })} />
      )}
      <InlineNotification kind='warning' lowContrast hideCloseButton title={t('libDeleteWarning')} />
      {error && <InlineNotification kind='error' lowContrast hideCloseButton title={error} />}
    </Modal>
  );
};

export default DeleteVideosModal;

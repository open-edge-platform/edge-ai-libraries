// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import { addVideosToSearch, BatchOutcome, summarizeWithDefaults } from '../../redux/library/libraryThunks';
import { useAppDispatch, useAppSelector } from '../../redux/store';
import { toApiError, videoApi } from '../../redux/video/videoApi';
import { videosLoad, videosSelector } from '../../redux/video/videoSlice';
import { NotificationSeverity, notify } from '../Notification/notify';
import { LibraryRow, nextCopyName, videoDisplayName } from './videoLibrary';

const ERROR_MS = 8000;

/** Actions shared by the table rows, the bulk bar and the detail drawer. */
export const useLibraryActions = () => {
  const { t } = useTranslation();
  const dispatch = useAppDispatch();
  const { videos } = useAppSelector(videosSelector);

  const report = useCallback(
    (outcome: BatchOutcome, done: string, failed: string) => {
      if (outcome.succeeded.length > 0) {
        notify(t(done, { count: outcome.succeeded.length }), NotificationSeverity.SUCCESS);
      }
      if (outcome.failed.length > 0) {
        const details = outcome.failed.map((item) => item.message).join('; ');
        notify(t(failed, { details }), NotificationSeverity.ERROR, ERROR_MS);
      }
    },
    [t],
  );

  const addToSearch = useCallback(
    async (rows: LibraryRow[]) => {
      const ids = rows.filter((row) => !row.searchable && row.busy === null).map((row) => row.video.videoId);
      if (ids.length === 0) {
        notify(t('libNothingToAdd'), NotificationSeverity.INFO);
        return;
      }
      notify(t('libSearchStarted', { count: ids.length }), NotificationSeverity.INFO);
      const result = await dispatch(addVideosToSearch(ids));
      if (addVideosToSearch.fulfilled.match(result)) {
        report(result.payload, 'libSearchDone', 'libSearchFailed');
      } else {
        notify(
          t('libSearchFailed', { details: result.payload ?? result.error.message ?? '' }),
          NotificationSeverity.ERROR,
          ERROR_MS,
        );
      }
    },
    [dispatch, report, t],
  );

  const summarizeDefaults = useCallback(
    async (rows: LibraryRow[]) => {
      const result = await dispatch(summarizeWithDefaults(rows.map((row) => row.video)));
      if (summarizeWithDefaults.fulfilled.match(result)) {
        report(result.payload, 'libSummarizeStarted', 'libSummarizeFailed');
      } else {
        notify(
          t('libSummarizeFailed', { details: result.payload ?? result.error.message ?? '' }),
          NotificationSeverity.ERROR,
          ERROR_MS,
        );
      }
    },
    [dispatch, report, t],
  );

  const duplicate = useCallback(
    async (row: LibraryRow) => {
      try {
        const { videoId } = await videoApi.copy(row.video.videoId);
        // The API keeps the source name; rename so the copy is distinguishable. The copy
        // already exists, so a failed rename is not reported as a failed duplicate.
        const name = nextCopyName(row.displayName, videos.map(videoDisplayName), (base, n) =>
          n === 1 ? t('libCopyName', { name: base }) : t('libCopyNameNumbered', { name: base, count: n }),
        );
        await videoApi.update(videoId, { name }).catch(() => undefined);
        notify(t('libDuplicated', { name: row.displayName }), NotificationSeverity.SUCCESS);
        dispatch(videosLoad());
      } catch (error) {
        notify(toApiError(error, t('libDuplicateFailed')).message, NotificationSeverity.ERROR, ERROR_MS);
      }
    },
    [dispatch, t, videos],
  );

  return { addToSearch, summarizeDefaults, duplicate };
};

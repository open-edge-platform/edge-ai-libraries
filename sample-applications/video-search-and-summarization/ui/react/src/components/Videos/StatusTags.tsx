// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Tag } from '@carbon/react';
import { FC } from 'react';
import { useTranslation } from 'react-i18next';
import { FEATURE_SEARCH, FEATURE_SUMMARY } from '../../config';
import { FEATURE_STATE } from '../../utils/constant';
import { completedSummaries, LibraryRow, notProcessedKey } from './videoLibrary';

const StatusTags: FC<{ row: LibraryRow }> = ({ row }) => {
  const { t } = useTranslation();
  const showSearch = FEATURE_SEARCH === FEATURE_STATE.ON;
  const showSummary = FEATURE_SUMMARY === FEATURE_STATE.ON;

  const tags = [];
  if (row.busy === 'summarizing') {
    tags.push(
      <Tag key='busy' type='blue' size='sm'>
        {t('libStatusSummarizing')}
      </Tag>,
    );
  } else if (row.busy === 'search') {
    tags.push(
      <Tag key='busy' type='blue' size='sm'>
        {t('libStatusAddingToSearch')}
      </Tag>,
    );
  }
  if (showSearch && row.searchable) {
    tags.push(
      <Tag key='search' type='green' size='sm'>
        {t('libStatusSearchable')}
      </Tag>,
    );
  }
  if (showSearch && row.captionSearchable) {
    tags.push(
      <Tag key='captions' type='teal' size='sm' title={t('libStatusCaptionSearchHint')}>
        {t('libStatusCaptionSearch')}
      </Tag>,
    );
  }
  const done = completedSummaries(row);
  if (showSummary && done > 0) {
    tags.push(
      <Tag key='sum' type='green' size='sm'>
        {t('libStatusSummarized', { count: done })}
      </Tag>,
    );
  }
  if (tags.length === 0) {
    tags.push(
      <Tag key='none' type='gray' size='sm'>
        {t(notProcessedKey(showSearch, showSummary))}
      </Tag>,
    );
  }
  return <div className='vlib-tags'>{tags}</div>;
};

export default StatusTags;

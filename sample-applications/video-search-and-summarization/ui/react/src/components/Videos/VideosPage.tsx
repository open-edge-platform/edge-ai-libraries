// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { FC, KeyboardEvent, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { FEATURE_LIVE_STREAMS, FEATURE_SEARCH } from '../../config';
import { useAppDispatch, useAppSelector } from '../../redux/store';
import { streamsLoad, streamsSelector } from '../../redux/streams/streamsSlice';
import { VideosTab as Tab } from '../../redux/ui/ui.model';
import { UIActions, uiSelector } from '../../redux/ui/ui.slice';
import { videosSelector } from '../../redux/video/videoSlice';
import { FEATURE_STATE } from '../../utils/constant';
import LiveStreamsTab from '../LiveStreams/LiveStreamsTab';
import { VideosHeaderSlot } from './headerSlot';
import VideosTab from './VideosTab';
import './Videos.scss';

/** Video management page: uploaded videos and, in search mode, live streams. */
const VideosPage: FC = () => {
  const { t } = useTranslation();
  const dispatch = useAppDispatch();
  const { videosTab } = useAppSelector(uiSelector);
  const { videos } = useAppSelector(videosSelector);
  const { streams } = useAppSelector(streamsSelector);

  const hasSearch = FEATURE_SEARCH === FEATURE_STATE.ON;
  const hasStreams = hasSearch && FEATURE_LIVE_STREAMS === FEATURE_STATE.ON;
  const activeTab = hasStreams ? videosTab : Tab.VIDEOS;
  const [headerSlot, setHeaderSlot] = useState<HTMLDivElement | null>(null);

  // Move focus to the page title in the top bar so screen readers announce the new view.
  useEffect(() => {
    document.getElementById('app-page-title')?.focus();
  }, []);

  // The Live streams tab keeps the list fresh while open; load once so its
  // count is right before it is visited.
  useEffect(() => {
    if (hasStreams && activeTab !== Tab.STREAMS) void dispatch(streamsLoad());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const tabs = [
    { id: Tab.VIDEOS, label: t('libTitle'), count: videos.length },
    ...(hasStreams ? [{ id: Tab.STREAMS, label: t('libTabStreams'), count: streams.length }] : []),
  ];

  const onTabKey = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
    event.preventDefault();
    const next = tabs[(index + (event.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length];
    dispatch(UIActions.setVideosTab(next.id));
    document.getElementById(`vlib-tab-${next.id}`)?.focus();
  };

  return (
    <section className='vlib-page' data-testid='videos-page' aria-labelledby='app-page-title'>
      <div className='vlib-page__inner'>
        <div className='vlib-head'>
          <p>{hasStreams ? t('libSubtitle') : t('libSubtitleVideosOnly')}</p>
          <div className='vlib-head__actions' ref={setHeaderSlot} />
        </div>

        {tabs.length > 1 && (
          <div className='vlib-tabs' role='tablist' aria-label={t('libTitle')}>
            {tabs.map((tab, index) => (
              <button
                key={tab.id}
                id={`vlib-tab-${tab.id}`}
                type='button'
                role='tab'
                className='vlib-tab'
                aria-selected={activeTab === tab.id}
                aria-controls={`vlib-panel-${tab.id}`}
                tabIndex={activeTab === tab.id ? 0 : -1}
                onClick={() => dispatch(UIActions.setVideosTab(tab.id))}
                onKeyDown={(event) => onTabKey(event, index)}
              >
                {tab.label}
                <span className='vlib-count'>{tab.count}</span>
              </button>
            ))}
          </div>
        )}

        <div
          id={`vlib-panel-${activeTab}`}
          role={tabs.length > 1 ? 'tabpanel' : undefined}
          aria-labelledby={tabs.length > 1 ? `vlib-tab-${activeTab}` : undefined}
        >
          <VideosHeaderSlot.Provider value={headerSlot}>
            {activeTab === Tab.STREAMS ? <LiveStreamsTab /> : <VideosTab />}
          </VideosHeaderSlot.Provider>
        </div>
      </div>
    </section>
  );
};

export default VideosPage;

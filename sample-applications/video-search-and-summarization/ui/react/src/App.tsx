// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { useEffect, useRef, type FC } from 'react';

import NotificationList from './components/Notification/NotificationList.tsx';
import MainPage from './components/MainPage/MainPage.tsx';
import './utils/i18n';
import { useAppDispatch, useAppSelector } from './redux/store.ts';
import { SummaryActions, SummarySelector, SummaryTitlesRefresh } from './redux/summary/summarySlice.ts';
import { socket } from './socket.ts';
import {
  InferenceConfig,
  // SummaryStreamChunk,
  UIChunk,
  UIFrame,
  UIFrameSummary,
  UIStateStatus,
} from './redux/summary/summary.ts';
import { VideoFramesAction } from './redux/summary/videoFrameSlice.ts';
import { VideoChunkActions } from './redux/summary/videoChunkSlice.ts';
import { FEATURE_LIVE_STREAMS, FEATURE_MUX, FEATURE_SEARCH } from './config.ts';
import { FEATURE_STATE, FeatureMux } from './utils/constant.ts';
import { LoadTags, SearchActions } from './redux/search/searchSlice.ts';
import { VideoActions, videosLoad } from './redux/video/videoSlice.ts';
import { SearchQuery, SearchRefreshedPayload } from './redux/search/search.ts';
import { LiveStream, rememberStreamNames } from './redux/streams/streams.ts';
import { StreamsActions, streamsLoad } from './redux/streams/streamsSlice.ts';
import { useDocumentTitle } from './hooks/useDocumentTitle.ts';
import { FEATURE_MAP } from './mapConfig.ts';
import { GEO_REFRESH_INTERVAL_MS, LoadIntersections } from './redux/geo/geoSlice.ts';

const App: FC = () => {
  const { summaryIds } = useAppSelector(SummarySelector);

  // Use the custom hook to manage document title
  useDocumentTitle();

  const dispatch = useAppDispatch();

  const connectedSocketsRef = useRef<Set<string>>(new Set<string>());
  const searchListenerAttachedRef = useRef(false);
  const connectionLoggedRef = useRef(false);

  useEffect(() => {
    if (!Object.keys(FeatureMux).includes(FEATURE_MUX)) {
      throw new Error(`Feature Mux ${FEATURE_MUX} is not supported`);
    }
  });

  // Without loaded intersections the Map View button and drawer stay hidden.
  useEffect(() => {
    if (FEATURE_SEARCH === FEATURE_STATE.OFF || FEATURE_MAP !== FEATURE_STATE.ON) return undefined;
    dispatch(LoadIntersections());
    const refreshTimer = window.setInterval(() => dispatch(LoadIntersections()), GEO_REFRESH_INTERVAL_MS);
    return () => window.clearInterval(refreshTimer);
  }, [dispatch]);

  useEffect(() => {
    const connectedSockets = connectedSocketsRef.current;

    if (summaryIds.length > 0) {
      for (const summaryId of summaryIds) {
        if (!connectedSockets.has(summaryId)) {
          console.log('Connecting Socket', summaryId);

          connectedSockets.add(summaryId);

          socket.emit('join', summaryId);

          const prefix = `summary:sync/${summaryId}`;

          socket.on(`${prefix}/status`, (statusData: UIStateStatus) => {
            dispatch(
              SummaryActions.updateSummaryStatus({
                stateId: summaryId,
                ...statusData,
              }),
            );
          });
          socket.on(`${prefix}/chunks`, (chunkingData: { chunks: UIChunk[]; frames: UIFrame[] }) => {
            dispatch(
              VideoChunkActions.addChunks(
                chunkingData.chunks.map((chunk) => ({
                  ...chunk,
                  stateId: summaryId,
                })),
              ),
            );

            dispatch(
              VideoFramesAction.addFrames(
                chunkingData.frames.map((frame) => ({
                  ...frame,
                  stateId: summaryId,
                })),
              ),
            );
          });
          socket.on(`${prefix}/frameSummary`, (frameSummary: UIFrameSummary) => {
            dispatch(VideoFramesAction.updateFrameSummary(frameSummary));
          });

          socket.on(`${prefix}/inferenceConfig`, (config: InferenceConfig) => {
            dispatch(
              SummaryActions.updateInferenceConfig({
                stateId: summaryId,
                ...config,
              }),
            );
          });

          socket.on(`${prefix}/summary`, (data: { stateId: string; summary: string }) => {
            dispatch(
              SummaryActions.updateSummaryChunk({
                stateId: data.stateId,
                streamChunk: data.summary,
              }),
            );
          });

          // socket.on(
          //   `summary:sync/${summaryId}/summaryStream`,
          //   (data: SummaryStreamChunk) => {
          //     dispatch(SummaryActions.updateSummaryChunk(data));
          //   },
          // );
        }
      }
    }
    if (!connectionLoggedRef.current) {
      socket.on('connect', () => {
        console.log('[socket] connected', socket.id);
        // A reconnect gets a new server-side socket that is in no rooms, so
        // every summary room has to be joined again or its events are lost.
        for (const summaryId of connectedSocketsRef.current) {
          socket.emit('join', summaryId);
        }
      });
      socket.on('connect_error', (err) => {
        console.error('[socket] connect_error', err.message || err);
      });
      socket.on('disconnect', (reason) => {
        console.warn('[socket] disconnected', reason);
      });
      connectionLoggedRef.current = true;
    }

    if (!searchListenerAttachedRef.current && FEATURE_SEARCH !== FEATURE_STATE.OFF) {
      socket.on('search:update', (data: SearchQuery) => {
        console.log('[socket] search:update received', data.queryId);
        dispatch(SearchActions.updateSearchQuery(data));
      });
      // A watched query re-ran without changes; only its refresh time moved.
      socket.on('search:refreshed', (data: SearchRefreshedPayload) => {
        dispatch(SearchActions.searchRefreshed(data));
      });
      searchListenerAttachedRef.current = true;
    }
  }, [dispatch, summaryIds]);

  useEffect(() => {
    if (FEATURE_SEARCH !== FEATURE_STATE.ON || FEATURE_LIVE_STREAMS !== FEATURE_STATE.ON) {
      return;
    }

    // Load once so search results can show camera names before the Live
    // streams tab is visited.
    void dispatch(streamsLoad());

    // The server only emits while the live-streams room has members, so this
    // listener is idle unless the Live streams tab is open.
    const handler = (payload: LiveStream[]) => {
      rememberStreamNames(payload ?? []);
      dispatch(StreamsActions.streamsSync(payload ?? []));
    };

    socket.on('streams:sync', handler);

    return () => {
      socket.off('streams:sync', handler);
    };
  }, [dispatch]);

  useEffect(() => {
    // The server emits this whenever the tag list gains or loses a tag (an
    // upload, a tag edit, a live-stream tag), so tag pickers stay current.
    const handler = () => {
      dispatch(LoadTags());
    };

    socket.on('tags:sync', handler);

    return () => {
      socket.off('tags:sync', handler);
    };
  }, [dispatch]);

  useEffect(() => {
    // Keeps every open tab in step when another client edits or deletes a
    // video. Deletes are applied locally; edits refetch so names, tags and
    // timestamps all come from the server.
    const handler = (payload?: { videoId?: string; action?: string }) => {
      if (payload?.action === 'deleted' && payload.videoId) {
        dispatch(VideoActions.removeVideo({ videoId: payload.videoId }));
        dispatch(SummaryActions.removeSummariesForVideo(payload.videoId));
        return;
      }
      dispatch(videosLoad());
      // A rename also renames summaries that still carry the video's name.
      if (payload?.action === 'updated') {
        dispatch(SummaryTitlesRefresh());
      }
    };

    socket.on('videos:sync', handler);

    return () => {
      socket.off('videos:sync', handler);
    };
  }, [dispatch]);

  return (
    <>
      <MainPage />
      <NotificationList />
    </>
  );
};

export default App;

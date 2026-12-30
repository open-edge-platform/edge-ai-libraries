// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Button, Dropdown, InlineNotification, Loading, Search } from '@carbon/react';
import { Add, Renew, VideoChat } from '@carbon/icons-react';
import { FC, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { useSelector } from 'react-redux';
import { socket } from '../../socket';
import { useAppDispatch } from '../../redux/store';
import { LiveStream, LiveStreamState } from '../../redux/streams/streams';
import { StateActionStatus } from '../../redux/summary/summary';
import { StreamsActions, streamUpdate, streamsLoad, streamsSelector } from '../../redux/streams/streamsSlice';
import { NotificationSeverity, notify } from '../Notification/notify';
import { VideosHeaderSlot } from '../Videos/headerSlot';
import DeleteStreamConfirm from './DeleteStreamConfirm';
import StreamFormModal from './StreamFormModal';
import StreamList from './StreamList';

/** Fallback poll cadence used only while the socket is down. */
const FALLBACK_POLL_MS = 5000;

/** States from which pausing is the meaningful toggle. */
const PAUSABLE = [
  LiveStreamState.RUNNING,
  LiveStreamState.STARTING,
  LiveStreamState.RECONNECTING,
  LiveStreamState.PENDING,
];

interface StateOption {
  id: LiveStreamState | '';
  labelKey: string;
}

const STATE_OPTIONS: StateOption[] = [
  { id: '', labelKey: 'allStates' },
  { id: LiveStreamState.RUNNING, labelKey: 'streamStateRunning' },
  { id: LiveStreamState.PAUSED, labelKey: 'streamStatePaused' },
  { id: LiveStreamState.RECONNECTING, labelKey: 'streamStateReconnecting' },
  { id: LiveStreamState.ERROR, labelKey: 'streamStateError' },
  { id: LiveStreamState.STOPPED, labelKey: 'streamStateStopped' },
];

/**
 * Live streams tab of the Videos page.
 *
 * Freshness comes from the Pipeline Manager's `streams:sync` broadcast. The
 * server only polls dataprep while this room has members, so subscribing on
 * mount and unsubscribing on unmount is what bounds the backend work - it is
 * not a cosmetic optimisation. The tab is mounted only while it is shown.
 *
 * The interval here is a fallback for when the socket is down; it checks
 * `socket.connected` on every tick instead of being installed conditionally,
 * because the connection can drop while the tab is already open.
 */
const LiveStreamsTab: FC = () => {
  const { t } = useTranslation();
  const dispatch = useAppDispatch();
  const { streams, status, error, filters } = useSelector(streamsSelector);

  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<LiveStream | null>(null);
  const [deleting, setDeleting] = useState<LiveStream | null>(null);
  const [busyIds, setBusyIds] = useState<string[]>([]);
  const [tagInput, setTagInput] = useState('');

  // Always load the whole registry; filters only narrow what this tab shows.
  const refresh = useCallback(() => {
    void dispatch(streamsLoad());
  }, [dispatch]);

  useEffect(() => {
    const subscribe = () => socket.emit('streams:subscribe');
    subscribe();
    // The server drops the subscription with the old socket on a reconnect.
    socket.on('connect', subscribe);
    refresh();

    const timer = window.setInterval(() => {
      if (!socket.connected) refresh();
    }, FALLBACK_POLL_MS);

    return () => {
      window.clearInterval(timer);
      socket.off('connect', subscribe);
      socket.emit('streams:unsubscribe');
    };
  }, [refresh]);

  const visible = useMemo(() => {
    // Filter the synced registry locally so typing does not fire a request per keystroke.
    const needle = tagInput.trim().toLowerCase();
    return streams.filter(
      (stream) =>
        (!filters.state || stream.state === filters.state) &&
        (!needle ||
          stream.tags?.some((tag) => tag.toLowerCase().includes(needle)) ||
          stream.stream_name.toLowerCase().includes(needle)),
    );
  }, [streams, tagInput, filters.state]);

  const withBusy = async (streamId: string, action: () => Promise<void>) => {
    setBusyIds((previous) => [...previous, streamId]);
    try {
      await action();
    } finally {
      setBusyIds((previous) => previous.filter((id) => id !== streamId));
    }
  };

  const handleToggleState = (stream: LiveStream) => {
    const next = PAUSABLE.includes(stream.state) ? LiveStreamState.PAUSED : LiveStreamState.RUNNING;

    void withBusy(stream.stream_id, async () => {
      try {
        await dispatch(
          streamUpdate({
            streamId: stream.stream_id,
            payload: { state: next },
          }),
        ).unwrap();
      } catch (thunkError) {
        notify(typeof thunkError === 'string' ? thunkError : t('streamUpdateFailed'), NotificationSeverity.ERROR, 6000);
      }
    });
  };

  const handleStateFilter = (state: LiveStreamState | '') => {
    dispatch(StreamsActions.setFilters({ ...filters, state }));
  };

  // Show the loader only when there is nothing to show yet. A refresh over an
  // already-populated list must not blank the rows out from under the user.
  const loading = status === StateActionStatus.IN_PROGRESS && streams.length === 0 && !error;
  const selectedState = STATE_OPTIONS.find((option) => option.id === (filters.state ?? '')) ?? STATE_OPTIONS[0];

  const headerSlot = useContext(VideosHeaderSlot);
  const addButton = (
    <Button
      size='md'
      renderIcon={Add}
      data-testid='add-stream-button'
      onClick={() => {
        setEditing(null);
        setFormOpen(true);
      }}
    >
      {t('addStream')}
    </Button>
  );

  return (
    <>
      <p className='vlib-dim vlib-intro'>{t('liveStreamsDescription')}</p>

      {error && (
        <InlineNotification
          kind='error'
          lowContrast
          title={t('streamUpdateFailed')}
          subtitle={error}
          onCloseButtonClick={() => dispatch(StreamsActions.clearError())}
        />
      )}

      <div className='vlib-toolbar'>
        <Search
          id='stream-tag-filter'
          size='md'
          labelText={t('filterByTag')}
          placeholder={t('filterByTag')}
          value={tagInput}
          onChange={(event) => setTagInput(event.target.value)}
        />
        <Dropdown
          id='stream-state-filter'
          titleText={t('filterByState')}
          hideLabel
          label={t('allStates')}
          size='md'
          items={STATE_OPTIONS}
          itemToString={(item: StateOption | null) => (item ? t(item.labelKey) : '')}
          selectedItem={selectedState}
          onChange={({ selectedItem }: { selectedItem: StateOption }) => handleStateFilter(selectedItem?.id ?? '')}
        />
        <span className='vlib-push' />
        <Button
          kind='ghost'
          size='md'
          renderIcon={Renew}
          onClick={refresh}
          disabled={status === StateActionStatus.IN_PROGRESS}
        >
          {t('refreshStreams')}
        </Button>
        {headerSlot ? createPortal(addButton, headerSlot) : addButton}
      </div>

      <div className='vlib-card'>
        {loading ? (
          <div className='vlib-empty'>
            <Loading small withOverlay={false} description={t('loadingStreams')} />
          </div>
        ) : visible.length === 0 ? (
          <div className='vlib-empty'>
            {streams.length === 0 && (
              <span className='vlib-empty__icon'>
                <VideoChat size={24} aria-hidden='true' />
              </span>
            )}
            <h2>{streams.length === 0 ? t('noStreamsAvailable') : t('noStreamsMatchFilter')}</h2>
            {streams.length === 0 && <p>{t('noStreamsDescription')}</p>}
          </div>
        ) : (
          <StreamList
            streams={visible}
            busyIds={busyIds}
            onEdit={(stream) => {
              setEditing(stream);
              setFormOpen(true);
            }}
            onDelete={setDeleting}
            onToggleState={handleToggleState}
          />
        )}
      </div>

      <StreamFormModal
        key={`form-${formOpen}-${editing?.stream_id ?? 'new'}`}
        open={formOpen}
        stream={editing}
        onClose={() => {
          setFormOpen(false);
          setEditing(null);
        }}
      />

      <DeleteStreamConfirm
        key={`delete-${deleting?.stream_id ?? 'none'}`}
        stream={deleting}
        onClose={() => setDeleting(null)}
      />
    </>
  );
};

export default LiveStreamsTab;

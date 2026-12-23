# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Tests for live-stream retention sweeping and credential redaction."""

import logging
from typing import Any, Dict, List

import pytest

from src.common import settings
from src.core.live.manager import LiveStreamManager
from src.core.live.models import LiveStream
from src.core.live.retention import (
    LiveRetentionSweeper,
    get_retention_sweeper,
    media_cutoff,
    reset_retention_sweeper,
)
from src.core.live.segments import segment_object_name, segment_start
from src.core.live.store import InMemoryLiveStreamStore
from src.core.live.urls import redact_stream_url

CREDENTIALED_URL = "rtsp://admin:s3cr3t@camera-1.local:554/stream1"
PASSWORD = "s3cr3t"


class RecordingManager(LiveStreamManager):
    """Manager that records purge calls instead of touching any backend."""

    def __init__(self, streams: List[LiveStream]) -> None:
        super().__init__(InMemoryLiveStreamStore())
        for stream in streams:
            self.store.upsert(stream)
        self.purges: List[Dict[str, Any]] = []
        self.count_refreshes: List[str] = []

    def purge_embeddings(self, stream, before_epoch=None):  # type: ignore[override]
        self.purges.append({"kind": "embeddings", "before": before_epoch})
        return 1

    def purge_media(self, stream, before_epoch=None):  # type: ignore[override]
        self.purges.append({"kind": "media", "before": before_epoch})
        return 1

    def refresh_embeddings_retained(self, stream):  # type: ignore[override]
        self.count_refreshes.append(stream.stream_id)
        stream.stats.embeddings_retained = 2
        self._persist(stream)
        return 2


@pytest.fixture
def sweeper():
    stream = LiveStream.new(stream_url=CREDENTIALED_URL)
    manager = RecordingManager([stream])
    yield LiveRetentionSweeper(manager), manager
    reset_retention_sweeper()


# --------------------------------------------------------------------------
# Retention
# --------------------------------------------------------------------------
def test_retention_is_disabled_by_default(sweeper, monkeypatch):
    sweep, manager = sweeper
    monkeypatch.setattr(settings, "LIVE_RETENTION_HOURS", 0.0)

    assert sweep.enabled is False
    assert sweep.start() is True
    if sweep._thread is not None:
        sweep._thread.join(timeout=2)
    assert sweep.sweep() == 0
    # Nothing is ever deleted while retention is off.
    assert manager.purges == []
    # Counts are still initialized for streams restored from older registry rows.
    assert manager.count_refreshes


def test_sweep_purges_embeddings_and_media_past_the_cutoff(sweeper, monkeypatch):
    sweep, manager = sweeper
    monkeypatch.setattr(settings, "LIVE_RETENTION_HOURS", 2.0)

    assert sweep.sweep(now=10_000.0) == 1

    kinds = [purge["kind"] for purge in manager.purges]
    assert kinds == ["embeddings", "media"]
    assert manager.purges[0]["before"] == 10_000.0 - 7200.0
    assert manager.purges[1]["before"] == media_cutoff(10_000.0 - 7200.0)


def test_sweep_keeps_a_segment_that_straddles_the_embedding_cutoff(monkeypatch):
    # A segment named before the cutoff still holds frames stamped after it;
    # those embeddings survive, so the segment must too.
    from types import SimpleNamespace

    import src.core.storage as storage_module

    monkeypatch.setattr(settings, "LIVE_RETENTION_HOURS", 1.0)
    monkeypatch.setattr(settings, "LIVE_SEGMENT_DURATION_SECONDS", 10)
    stream = LiveStream.new(stream_url=CREDENTIALED_URL)
    now = 100_000.0
    cutoff = now - 3600.0
    expired = segment_object_name(stream.stream_id, cutoff - 600.0)
    straddling = segment_object_name(stream.stream_id, cutoff - 5.0)
    current = segment_object_name(stream.stream_id, cutoff + 60.0)
    deleted: List[str] = []

    class FakeStorage:
        def bucket_exists(self, bucket):
            return True

        def list_objects_in_directory(self, bucket, prefix):
            return [SimpleNamespace(object_name=n) for n in (expired, straddling, current)]

        def delete_object(self, bucket, name):
            deleted.append(name)

    monkeypatch.setattr(storage_module, "get_storage", lambda: FakeStorage())
    monkeypatch.setattr(LiveStreamManager, "purge_embeddings", lambda s, *a, **k: 0)
    monkeypatch.setattr(LiveStreamManager, "refresh_embeddings_retained", lambda s, *a: 0)
    manager = LiveStreamManager(InMemoryLiveStreamStore())
    manager.store.upsert(stream)

    LiveRetentionSweeper(manager).sweep(now=now)

    assert deleted == [expired]


def test_sweep_uses_a_fractional_hour_window(sweeper, monkeypatch):
    sweep, manager = sweeper
    monkeypatch.setattr(settings, "LIVE_RETENTION_HOURS", 0.5)

    sweep.sweep(now=10_000.0)
    assert manager.purges[0]["before"] == 10_000.0 - 1800.0


def test_sweep_refreshes_retained_embedding_count(sweeper, monkeypatch):
    sweep, manager = sweeper
    monkeypatch.setattr(settings, "LIVE_RETENTION_HOURS", 2.0)

    sweep.sweep(now=10_000.0)

    stream = manager.list()[0]
    assert manager.count_refreshes == [stream.stream_id]
    assert stream.stats.embeddings_retained == 2


def test_sweep_is_a_no_op_without_registered_streams(monkeypatch):
    monkeypatch.setattr(settings, "LIVE_RETENTION_HOURS", 1.0)
    sweep = LiveRetentionSweeper(RecordingManager([]))
    assert sweep.sweep() == 0


def test_sweep_prunes_tombstoned_streams_within_the_window(monkeypatch):
    monkeypatch.setattr(settings, "LIVE_RETENTION_HOURS", 2.0)
    tombstone = LiveStream.new(stream_url=CREDENTIALED_URL)
    tombstone.tombstoned_ts = 10_000.0  # just now relative to the sweep
    manager = RecordingManager([tombstone])
    sweep = LiveRetentionSweeper(manager)

    assert sweep.sweep(now=10_000.0) == 1
    # Still within the window: pruned but not dropped.
    assert manager.store.get(tombstone.stream_id) is not None
    assert [p["kind"] for p in manager.purges] == ["embeddings", "media"]


def test_sweep_drops_tombstones_past_the_window(monkeypatch):
    monkeypatch.setattr(settings, "LIVE_RETENTION_HOURS", 2.0)
    tombstone = LiveStream.new(stream_url=CREDENTIALED_URL)
    tombstone.tombstoned_ts = 10_000.0
    manager = RecordingManager([tombstone])
    sweep = LiveRetentionSweeper(manager)

    # Sweep well past the 2h window: the tombstone and its data are removed.
    assert sweep.sweep(now=10_000.0 + 3 * 3600.0) == 1
    assert manager.store.get(tombstone.stream_id) is None


def test_dropping_a_tombstone_purges_segments_still_in_the_media_grace(monkeypatch):
    # Dropping a tombstone must not orphan the newest segments that the media
    # grace period would otherwise still keep: it purges everything left.
    from types import SimpleNamespace

    import src.core.storage as storage_module

    monkeypatch.setattr(settings, "LIVE_RETENTION_HOURS", 1.0)
    monkeypatch.setattr(settings, "LIVE_SEGMENT_DURATION_SECONDS", 10)
    tombstoned_at = 100_000.0
    now = tombstoned_at + 3600.0
    tombstone = LiveStream.new(stream_url=CREDENTIALED_URL)
    tombstone.tombstoned_ts = tombstoned_at
    in_grace = segment_object_name(tombstone.stream_id, tombstoned_at - 5.0)
    assert segment_start(tombstoned_at - 5.0, 10) >= media_cutoff(now - 3600.0)
    remaining = [in_grace]
    embedding_purges: List[Any] = []

    class FakeStorage:
        def bucket_exists(self, bucket):
            return True

        def list_objects_in_directory(self, bucket, prefix):
            return [SimpleNamespace(object_name=n) for n in remaining]

        def delete_object(self, bucket, name):
            remaining.remove(name)

    monkeypatch.setattr(storage_module, "get_storage", lambda: FakeStorage())
    monkeypatch.setattr(
        LiveStreamManager,
        "purge_embeddings",
        lambda s, *a, **k: embedding_purges.append(k.get("before_epoch")) or 0,
    )
    manager = LiveStreamManager(InMemoryLiveStreamStore())
    manager.store.upsert(tombstone)

    LiveRetentionSweeper(manager).sweep(now=now)

    assert manager.store.get(tombstone.stream_id) is None
    assert remaining == []
    assert embedding_purges == [None]


def test_sweeper_start_and_stop_are_idempotent(sweeper, monkeypatch):
    sweep, _ = sweeper
    monkeypatch.setattr(settings, "LIVE_RETENTION_HOURS", 1.0)
    monkeypatch.setattr(settings, "LIVE_RETENTION_SWEEP_MINUTES", 60.0)

    assert sweep.start() is True
    assert sweep.start() is True  # second call must not spawn a second thread
    sweep.stop(timeout=2)
    sweep.stop(timeout=2)


def test_process_wide_sweeper_is_a_singleton():
    assert get_retention_sweeper() is get_retention_sweeper()
    reset_retention_sweeper()


# --------------------------------------------------------------------------
# Credential redaction at every boundary
# --------------------------------------------------------------------------
def test_credentials_never_reach_the_vector_metadata():
    from src.core.live.worker import LiveStreamWorker

    worker = LiveStreamWorker(
        LiveStream.new(stream_url=CREDENTIALED_URL), on_update=lambda _s: None
    )
    metadata = worker._metadata_dict()
    metadata["live"].pop("segment_url_builder")

    assert PASSWORD not in str(metadata)
    assert "admin" not in str(metadata)


def test_credentials_never_reach_the_api_representation():
    info = LiveStream.new(stream_url=CREDENTIALED_URL).to_info()
    assert PASSWORD not in info.model_dump_json()


def test_credentials_never_reach_the_logs(caplog):
    manager = LiveStreamManager(InMemoryLiveStreamStore(), worker_factory=_NullWorker)
    with caplog.at_level(logging.DEBUG):
        stream = manager.create(stream_url=CREDENTIALED_URL)
        manager.delete(stream.stream_id)

    assert PASSWORD not in caplog.text
    # The host is still logged, so an operator can identify the camera.
    assert "camera-1.local" in caplog.text


def test_media_object_names_never_embed_the_url():
    stream = LiveStream.new(stream_url=CREDENTIALED_URL)
    start = segment_start(1_000_000.0, 10)

    assert PASSWORD not in segment_object_name(stream.stream_id, start)


def test_redaction_is_stable_under_repeated_application():
    once = redact_stream_url(CREDENTIALED_URL)
    assert redact_stream_url(once) == once


class _NullWorker:
    """Worker that does nothing, so manager logging can be tested in isolation."""

    def __init__(self, stream, *, on_update=None, **_kwargs):
        self.stream = stream

    @property
    def stream_id(self):
        return self.stream.stream_id

    def is_alive(self):
        return False

    def start(self, paused: bool = False):
        pass

    def stop(self, join: bool = True, timeout: float = 0.0):
        pass

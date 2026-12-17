# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Process-wide registry and lifecycle control for live streams.

This is the module the API layer talks to. It owns the mapping from
``stream_id`` to a running :class:`~src.core.live.worker.LiveStreamWorker`,
persists every registration through the configured
:class:`~src.core.live.store.LiveStreamStore`, and restores streams after a
service restart.

Design notes
------------
* **Persisted intent, observed state.** A record carries both what the caller
  asked for (``desired_state``) and what the worker currently sees (``state``).
  Restart restores the intent; the worker then reports reality.
* **Bounded concurrency.** Each running stream holds decode/detect/embed threads
  and shared-memory blocks, so ``MM_DATAPREP_LIVE_STREAM_MAX_CONCURRENT`` is
  enforced at create/resume time rather than letting the shared pools starve.
* **Credential hygiene.** The credentialed URL never leaves a record: callers
  receive :meth:`LiveStream.to_info`, which redacts it.
"""

from __future__ import annotations

import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

from src.common import logger, sanitize_for_log, settings
from src.common.schema import LiveStreamStateEnum
from src.core.live.models import LiveStream
from src.core.live.segments import SEGMENT_PREFIX
from src.core.live.store import LiveStreamStore, get_live_stream_store
from src.core.live.urls import redact_stream_url, validate_stream_url
from src.core.live.worker import LiveStreamWorker


class LiveStreamLimitError(RuntimeError):
    """Raised when starting a stream would exceed the concurrency limit."""


class LiveStreamNotFoundError(KeyError):
    """Raised when an operation references an unknown ``stream_id``."""


class LiveStreamPurgeError(RuntimeError):
    """Raised when a requested purge failed, so the stream was *not* deleted.

    The registration is kept (marked ``error``) so the caller still owns the
    ``stream_id`` and can retry the delete once the backend recovers.
    """

    def __init__(self, stream_id: str, *, embeddings_failed: bool, media_failed: bool) -> None:
        self.stream_id = stream_id
        self.embeddings_failed = embeddings_failed
        self.media_failed = media_failed
        targets = [
            name
            for name, failed in (("embeddings", embeddings_failed), ("media", media_failed))
            if failed
        ]
        super().__init__(f"Failed to purge {' and '.join(targets)} for stream {stream_id}.")


class LivePurgeBackendError(RuntimeError):
    """Raised by a purge helper when the vector DB or storage backend failed.

    Distinct from a successful delete that simply cannot report an exact count
    (the vector stores return ``-1`` for that), so callers can tell a real
    failure apart from a countless success.
    """


def _run_in_daemon_thread(task: Callable[[], None]) -> None:
    """Run ``task`` on a short-lived daemon thread."""
    threading.Thread(target=task, name="live-tag-sync", daemon=True).start()


class LiveStreamManager:
    """Owns every registered live stream and its worker."""

    def __init__(
        self,
        store: Optional[LiveStreamStore] = None,
        *,
        worker_factory: Optional[Callable[..., LiveStreamWorker]] = None,
        background: Optional[Callable[[Callable[[], None]], None]] = None,
    ) -> None:
        self._store = store
        #: Injectable so tests (and future alternative runtimes) can supply a
        #: worker that does not open a real RTSP connection.
        self._worker_factory = worker_factory or LiveStreamWorker
        #: Runs slow vector-DB maintenance off the request path; injectable so
        #: tests can run it inline.
        self._background = background or _run_in_daemon_thread
        self._workers: Dict[str, LiveStreamWorker] = {}
        self._lock = threading.RLock()
        #: Serialises tag rewrites so the last one always applies the latest tags.
        self._tag_sync_lock = threading.Lock()

    # -- plumbing ----------------------------------------------------------
    @property
    def store(self) -> LiveStreamStore:
        """The registry store, resolved lazily."""
        if self._store is None:
            self._store = get_live_stream_store()
        return self._store

    def _persist(self, stream: LiveStream) -> None:
        """Write a record back to the registry, tolerating store failures."""
        try:
            self.store.upsert(stream)
        except Exception as exc:  # noqa: BLE001 - a store hiccup must not kill a worker
            logger.error(
                "Failed to persist live stream %s: %s",
                sanitize_for_log(stream.stream_id, max_length=64),
                sanitize_for_log(str(exc), max_length=256),
            )

    def _running_count(self) -> int:
        """Number of workers currently ingesting (paused ones do not count)."""
        return sum(
            1
            for worker in self._workers.values()
            if worker.is_alive()
            and worker.stream.state
            not in (
                LiveStreamStateEnum.paused,
                LiveStreamStateEnum.stopped,
                LiveStreamStateEnum.error,
            )
        )

    def _assert_capacity(self) -> None:
        """Raise when another running stream would exceed the configured cap."""
        limit = int(settings.LIVE_STREAM_MAX_CONCURRENT)
        if self._running_count() >= limit:
            raise LiveStreamLimitError(
                f"Maximum of {limit} concurrent live streams already running. "
                "Pause or delete a stream, or raise MM_DATAPREP_LIVE_STREAM_MAX_CONCURRENT."
            )

    def _spawn(self, stream: LiveStream, paused: bool) -> LiveStreamWorker:
        """Create, register, and start a worker for ``stream``."""
        worker = self._worker_factory(stream, on_update=self._persist)
        self._workers[stream.stream_id] = worker
        worker.start(paused=paused)
        return worker

    # -- CRUD --------------------------------------------------------------
    def create(
        self,
        *,
        stream_url: str,
        stream_name: Optional[str] = None,
        description: Optional[str] = None,
        sensor_id: Optional[str] = None,
        frame_interval: Optional[int] = None,
        enable_object_detection: Optional[bool] = None,
        tags: Optional[List[str]] = None,
        start: bool = True,
    ) -> LiveStream:
        """Register a stream and (by default) start ingesting it."""
        validated_url = validate_stream_url(stream_url)

        stream = LiveStream.new(
            stream_url=validated_url,
            stream_name=stream_name,
            description=description,
            sensor_id=sensor_id,
            frame_interval=int(
                frame_interval if frame_interval is not None else settings.FRAME_INTERVAL
            ),
            enable_object_detection=bool(
                enable_object_detection
                if enable_object_detection is not None
                else settings.ENABLE_OBJECT_DETECTION
            ),
            bucket_name=settings.LIVE_STREAM_BUCKET,
            tags=tags,
            start=start,
        )

        with self._lock:
            if start:
                self._assert_capacity()
            self._persist(stream)
            self._spawn(stream, paused=not start)

        logger.info(
            "Registered live stream %s (%s) start=%s",
            sanitize_for_log(stream.stream_id, max_length=64),
            sanitize_for_log(stream.redacted_url, max_length=256),
            start,
        )
        return stream

    def get(self, stream_id: str) -> LiveStream:
        """Return a registered stream, preferring the in-memory worker record."""
        with self._lock:
            worker = self._workers.get(stream_id)
            if worker is not None:
                return worker.stream
        stream = self.store.get(stream_id)
        if stream is None or stream.is_tombstone:
            raise LiveStreamNotFoundError(stream_id)
        return stream

    def list(
        self,
        *,
        state: Optional[LiveStreamStateEnum] = None,
        tags: Optional[List[str]] = None,
    ) -> List[LiveStream]:
        """Return registered streams, optionally filtered by state and tags."""
        with self._lock:
            live_records = {sid: w.stream for sid, w in self._workers.items()}
        streams = [live_records.get(s.stream_id, s) for s in self.store.list()]
        # Include workers not yet flushed to the store (belt and braces).
        known = {s.stream_id for s in streams}
        streams.extend(s for sid, s in live_records.items() if sid not in known)
        # Tombstones are deregistered streams kept only for the retention sweep.
        streams = [s for s in streams if not s.is_tombstone]

        if state is not None:
            streams = [s for s in streams if s.state == state]
        if tags:
            wanted = set(tags)
            streams = [s for s in streams if wanted.issubset(set(s.tags))]
        return streams

    def update(
        self,
        stream_id: str,
        *,
        stream_name: Optional[str] = None,
        description: Optional[str] = None,
        frame_interval: Optional[int] = None,
        enable_object_detection: Optional[bool] = None,
        tags: Optional[List[str]] = None,
        state: Optional[LiveStreamStateEnum] = None,
    ) -> LiveStream:
        """Update a stream's configuration and/or pause/resume it.

        Processing parameters take effect on the next ingestion session. When
        one of them changes on a *running* stream, the current session is
        restarted so the new value applies immediately.
        """
        with self._lock:
            stream = self.get(stream_id)
            worker = self._workers.get(stream_id)

            processing_changed = False
            tags_changed = False
            if stream_name is not None:
                stream.stream_name = stream_name
            if description is not None:
                stream.description = description
            if tags is not None:
                tags_changed = list(tags) != stream.tags
                stream.tags = list(tags)
                processing_changed = True
            if frame_interval is not None and frame_interval != stream.frame_interval:
                stream.frame_interval = int(frame_interval)
                processing_changed = True
            if (
                enable_object_detection is not None
                and enable_object_detection != stream.enable_object_detection
            ):
                stream.enable_object_detection = bool(enable_object_detection)
                processing_changed = True

            stream.updated_ts = time.time()
            self._persist(stream)

            if tags_changed:
                # Queue before the bounce below ends the session, so the rewrite
                # also covers what that session is still writing with old tags.
                self._schedule_tag_sync(stream_id, worker)

            if state is LiveStreamStateEnum.paused:
                self._pause_locked(stream, worker)
            elif state is LiveStreamStateEnum.running:
                self._resume_locked(stream, worker)
            elif processing_changed and worker is not None and worker.is_alive():
                if stream.state in (
                    LiveStreamStateEnum.running,
                    LiveStreamStateEnum.starting,
                    LiveStreamStateEnum.reconnecting,
                ):
                    # Bounce the session so the new parameters take effect now.
                    self._pause_locked(stream, worker)
                    self._resume_locked(stream, worker)

            return stream

    def _schedule_tag_sync(self, stream_id: str, worker: Optional[LiveStreamWorker]) -> None:
        """Rewrite the stream's already-indexed tags once no session can add old ones."""

        def start() -> None:
            self._background(lambda: self.sync_indexed_tags(stream_id))

        run_after_session = getattr(worker, "run_after_session", None)
        if not (callable(run_after_session) and run_after_session(start)):
            start()

    def sync_indexed_tags(self, stream_id: str) -> Optional[int]:
        """Apply a stream's current tags to every embedding it already stored.

        New embeddings take the tags from the session's metadata, so without
        this a tag edit would only label footage recorded afterwards. Reads the
        tags at run time (under a lock), so overlapping edits settle on the
        latest. Best-effort: returns the number of embeddings updated, or
        ``None`` when the stream is gone or the vector DB update failed.
        """
        from src.core.vectorstores import get_vector_store

        with self._tag_sync_lock:
            with self._lock:
                try:
                    stream = self.get(stream_id)
                except LiveStreamNotFoundError:
                    return None
                bucket = stream.bucket_name or settings.LIVE_STREAM_BUCKET
                tags = list(stream.tags)
            try:
                updated = get_vector_store().update_embeddings_metadata(
                    bucket, stream_id, {"tags": tags}
                )
            except Exception as exc:  # noqa: BLE001 - the tag edit itself already succeeded
                logger.error(
                    "Failed to update indexed tags for live stream %s: %s",
                    sanitize_for_log(stream_id, max_length=64),
                    sanitize_for_log(str(exc), max_length=256),
                )
                return None
        logger.info(
            "Updated tags on %d indexed embeddings of live stream %s",
            updated,
            sanitize_for_log(stream_id, max_length=64),
        )
        return updated

    def _pause_locked(self, stream: LiveStream, worker: Optional[LiveStreamWorker]) -> None:
        """Pause a stream (caller holds the lock)."""
        stream.desired_state = LiveStreamStateEnum.paused
        if worker is not None and worker.is_alive():
            worker.pause()
        else:
            stream.state = LiveStreamStateEnum.paused
        self._persist(stream)

    def _resume_locked(self, stream: LiveStream, worker: Optional[LiveStreamWorker]) -> None:
        """Resume (or start) a stream (caller holds the lock)."""
        stream.desired_state = LiveStreamStateEnum.running
        stream.last_error = None
        if worker is not None and worker.is_alive():
            self._assert_capacity()
            worker.resume()
        else:
            self._assert_capacity()
            self._spawn(stream, paused=False)
        self._persist(stream)

    def delete(
        self,
        stream_id: str,
        *,
        purge_embeddings: bool = False,
        purge_media: bool = False,
    ) -> Tuple[LiveStream, Optional[int], Optional[int]]:
        """Stop, deregister, and optionally purge a stream's data.

        Returns ``(stream, embeddings_purged, media_purged)``; the purge counts
        are ``None`` when the corresponding purge was not requested and ``-1``
        when a backend cannot report an exact count.
        """
        with self._lock:
            stream = self.get(stream_id)
            worker = self._workers.pop(stream_id, None)

        if worker is not None:
            worker.stop()

        # Attempt the requested purges. A purge that raises LivePurgeBackendError
        # means the backend failed; a -1 return is a success the backend could
        # not count. Do not deregister when a requested purge failed: keep the
        # registration (marked error) so the caller still owns the id and can
        # retry once the backend recovers.
        embeddings_purged: Optional[int] = None
        media_purged: Optional[int] = None
        embeddings_failed = False
        media_failed = False
        if purge_embeddings:
            try:
                embeddings_purged = self.purge_embeddings(stream)
            except LivePurgeBackendError:
                embeddings_failed = True
        if purge_media:
            try:
                media_purged = self.purge_media(stream)
            except LivePurgeBackendError:
                media_failed = True

        if embeddings_failed or media_failed:
            stream.state = LiveStreamStateEnum.error
            stream.last_error = "Delete aborted: data purge failed; retry the delete."
            self._persist(stream)
            raise LiveStreamPurgeError(
                stream_id,
                embeddings_failed=embeddings_failed,
                media_failed=media_failed,
            )

        stream.state = LiveStreamStateEnum.stopped
        # When retention is on and the caller kept some data (the default), the
        # stream is tombstoned rather than forgotten, so the sweeper can still
        # age out that data. Purging both, or running with retention off, drops
        # the record outright.
        data_retained = not (purge_embeddings and purge_media)
        if data_retained and float(settings.LIVE_RETENTION_HOURS) > 0:
            stream.tombstoned_ts = time.time()
            self._persist(stream)
            logger.info(
                "Tombstoned live stream %s; retained data will be swept by retention "
                "(purge_embeddings=%s purge_media=%s)",
                sanitize_for_log(stream_id, max_length=64),
                purge_embeddings,
                purge_media,
            )
            return stream, embeddings_purged, media_purged

        self.store.delete(stream_id)
        logger.info(
            "Deleted live stream %s (purge_embeddings=%s purge_media=%s)",
            sanitize_for_log(stream_id, max_length=64),
            purge_embeddings,
            purge_media,
        )
        return stream, embeddings_purged, media_purged

    # -- purge helpers -----------------------------------------------------
    @staticmethod
    def purge_embeddings(stream: LiveStream, before_epoch: Optional[float] = None) -> int:
        """Delete a stream's vectors, optionally only those older than a cutoff.

        Returns the number deleted, or ``-1`` when the vector store succeeded but
        cannot report an exact count (VDMS and Milvus never do). Raises
        :class:`LivePurgeBackendError` when the backend itself fails, so a
        countless success (``-1``) is never mistaken for a failure.
        """
        from src.core.vectorstores import get_vector_store

        bucket = stream.bucket_name or settings.LIVE_STREAM_BUCKET
        try:
            store = get_vector_store()
            if before_epoch is None:
                return store.delete_embeddings(bucket, stream.stream_id)
            return store.delete_embeddings_before(bucket, stream.stream_id, before_epoch)
        except Exception as exc:  # noqa: BLE001 - surfaced as a purge failure
            logger.error(
                "Failed to purge embeddings for live stream %s: %s",
                sanitize_for_log(stream.stream_id, max_length=64),
                sanitize_for_log(str(exc), max_length=256),
            )
            raise LivePurgeBackendError(str(exc)) from exc

    def refresh_embeddings_retained(self, stream: LiveStream) -> int:
        """Recount indexed vectors for a stream and persist the refreshed stat."""
        from src.core.vectorstores import get_vector_store

        bucket = stream.bucket_name or settings.LIVE_STREAM_BUCKET
        count = get_vector_store().count_embeddings(bucket, stream.stream_id)
        with self._lock:
            current_worker = self._workers.get(stream.stream_id)
            current = current_worker.stream if current_worker else stream
            current.stats.embeddings_retained = count
            self._persist(current)
        return count

    @staticmethod
    def purge_media(stream: LiveStream, before_epoch: Optional[float] = None) -> int:
        """Delete a stream's recorded media, optionally only older objects.

        Object names embed the segment's start epoch (see
        :mod:`src.core.live.segments`), so age filtering needs no object
        metadata lookup. Returns the number of objects deleted; raises
        :class:`LivePurgeBackendError` when the storage backend cannot be listed
        or an object cannot be deleted, so partial failures abort a delete.
        """
        from src.core.storage import get_storage

        bucket = stream.bucket_name or settings.LIVE_STREAM_BUCKET
        deleted = 0
        try:
            storage = get_storage()
            if not storage.bucket_exists(bucket):
                return 0
            objects = storage.list_objects_in_directory(bucket, stream.stream_id)
        except Exception as exc:  # noqa: BLE001 - surfaced as a purge failure
            logger.error(
                "Failed to list live media for stream %s: %s",
                sanitize_for_log(stream.stream_id, max_length=64),
                sanitize_for_log(str(exc), max_length=256),
            )
            raise LivePurgeBackendError(str(exc)) from exc

        failures = 0
        for obj in objects:
            name = getattr(obj, "object_name", None) or getattr(obj, "name", "")
            if before_epoch is not None and not _object_is_older_than(name, before_epoch):
                continue
            try:
                storage.delete_object(bucket, name)
                deleted += 1
            except Exception as exc:  # noqa: BLE001 - keep purging the rest
                failures += 1
                logger.warning(
                    "Failed to delete live media object %s: %s",
                    sanitize_for_log(name, max_length=256),
                    sanitize_for_log(str(exc), max_length=256),
                )
        if failures:
            raise LivePurgeBackendError(
                f"{failures} media object(s) for stream {stream.stream_id} could not be deleted."
            )
        return deleted

    # -- tombstones --------------------------------------------------------
    def list_tombstones(self) -> List[LiveStream]:
        """Return deregistered streams whose retained data still needs sweeping."""
        try:
            return [s for s in self.store.list() if s.is_tombstone]
        except Exception as exc:  # noqa: BLE001 - never break the sweeper
            logger.error(
                "Could not read tombstoned live streams: %s",
                sanitize_for_log(str(exc), max_length=256),
            )
            return []

    def drop_tombstone(self, stream: LiveStream) -> None:
        """Purge any remaining data for a tombstone and remove its record.

        A backend purge failure is logged and swallowed: the record is kept so a
        later sweep retries rather than orphaning data by forgetting the handle.
        """
        try:
            self.purge_embeddings(stream)
            self.purge_media(stream)
        except LivePurgeBackendError as exc:
            logger.error(
                "Could not purge tombstoned live stream %s; keeping it for a later sweep: %s",
                sanitize_for_log(stream.stream_id, max_length=64),
                sanitize_for_log(str(exc), max_length=256),
            )
            return
        self.store.delete(stream.stream_id)
        logger.info(
            "Retention removed tombstoned live stream %s and its remaining data.",
            sanitize_for_log(stream.stream_id, max_length=64),
        )

    # -- startup / shutdown ------------------------------------------------
    def restore(self) -> List[LiveStream]:
        """Restore persisted registrations, restarting those meant to be running.

        Called from the app lifespan. Every restored stream is logged explicitly
        so an operator can see, at startup, exactly what ingestion the service
        resumed on its own.
        """
        if not settings.LIVE_STREAM_ENABLED:
            logger.info("Live-stream ingestion is disabled; skipping restore.")
            return []

        try:
            streams = self.store.list()
        except Exception as exc:  # noqa: BLE001 - never block startup
            logger.error(
                "Could not read the live-stream registry: %s",
                sanitize_for_log(str(exc), max_length=256),
            )
            return []

        # Tombstones are not live registrations; leave them for the sweeper.
        streams = [s for s in streams if not s.is_tombstone]
        if not streams:
            logger.info("No live streams registered; nothing to restore.")
            return []

        limit = int(settings.LIVE_STREAM_MAX_CONCURRENT)
        started = 0
        logger.info("Restoring %d registered live stream(s):", len(streams))
        for stream in streams:
            should_run = stream.desired_state == LiveStreamStateEnum.running
            action = "paused"
            with self._lock:
                if should_run and started < limit:
                    self._spawn(stream, paused=False)
                    started += 1
                    action = "started"
                else:
                    if should_run:
                        stream.last_error = (
                            "Not restarted automatically: concurrency limit "
                            f"({limit}) reached. Resume it with PATCH."
                        )
                        action = "deferred (limit reached)"
                    stream.state = LiveStreamStateEnum.paused
                    self._spawn(stream, paused=True)
                self._persist(stream)

            logger.info(
                "  - %s | %s | name=%s | tags=%s | %s",
                sanitize_for_log(stream.stream_id, max_length=64),
                sanitize_for_log(redact_stream_url(stream.stream_url), max_length=256),
                sanitize_for_log(stream.stream_name, max_length=128),
                sanitize_for_log(",".join(stream.tags), max_length=128) or "-",
                action,
            )
        return streams

    def stop_all(self) -> None:
        """Stop every worker (called on service shutdown)."""
        with self._lock:
            workers = list(self._workers.values())
            self._workers.clear()
        for worker in workers:
            try:
                worker.stop()
            except Exception as exc:  # noqa: BLE001 - shutdown must not raise
                logger.warning(
                    "Error stopping live stream worker %s: %s",
                    sanitize_for_log(worker.stream_id, max_length=64),
                    sanitize_for_log(str(exc), max_length=256),
                )
        if workers:
            logger.info("Stopped %d live stream worker(s).", len(workers))

    def running_embeddings_by_stream(self) -> Dict[str, int]:
        """Per-stream ``embeddings_created`` for every currently-ingesting worker.

        The throughput aggregator diffs these counts per stream so that a stream
        (re)joining the running set -- a resumed or freshly started stream --
        does not register its already-accumulated backlog as a single interval's
        burst. Paused, stopped and errored streams are excluded: their frozen
        counters would otherwise reappear in the total on resume and produce a
        huge false spike (and, on pause, a negative delta).
        """
        with self._lock:
            return {
                worker.stream_id: worker.stream.stats.embeddings_created
                for worker in self._workers.values()
                if worker.is_alive()
                and worker.stream.state
                not in (
                    LiveStreamStateEnum.paused,
                    LiveStreamStateEnum.stopped,
                    LiveStreamStateEnum.error,
                )
            }

    def running_throughput_by_stream(self) -> Dict[str, Tuple[int, float]]:
        """Per-stream ``(embeddings_created, active_seconds)`` for running workers.

        ``active_seconds`` is the cumulative detect+embed+store compute time the
        worker has spent producing its embeddings (decode excluded -- for a live
        source that stage's wall time is the real-time wait for frames). The
        throughput aggregator diffs *both* values per stream over an interval and
        divides summed new embeddings by summed new active seconds, so the gauge
        reports the rate at which the device actually ingests while processing
        rather than the delivered rate diluted by the camera's real-time cadence.
        The same running-only filter as :meth:`running_embeddings_by_stream`
        applies, so paused/stopped/errored streams neither inflate the rate nor
        produce a spurious delta on resume.
        """
        with self._lock:
            return {
                worker.stream_id: (
                    worker.stream.stats.embeddings_created,
                    worker.stream.stats.active_seconds,
                )
                for worker in self._workers.values()
                if worker.is_alive()
                and worker.stream.state
                not in (
                    LiveStreamStateEnum.paused,
                    LiveStreamStateEnum.stopped,
                    LiveStreamStateEnum.error,
                )
            }

    def running_embeddings_total(self) -> int:
        """Sum embeddings created across all currently-ingesting workers.

        The Metrics Manager ``dataprep_embeddings_per_second`` gauge is a single
        process-wide value, so the fleet throughput must be computed centrally:
        if every worker published its own per-stream rate the last writer would
        win and the panel would show one stream's rate (~5-7 eps) instead of the
        combined total across, say, four streams (>20 eps). The process-wide
        :class:`~src.core.live.metrics.LiveThroughputAggregator` reads the
        per-stream rolling counts each tick and publishes one combined rate.
        Paused, stopped and errored streams are excluded so their frozen counters
        neither inflate the rate nor produce a spurious delta.
        """
        return sum(self.running_embeddings_by_stream().values())

    def counts(self) -> Dict[str, int]:
        """Return a state histogram, used by the health endpoint."""
        histogram: Dict[str, int] = {}
        for stream in self.list():
            histogram[stream.state.value] = histogram.get(stream.state.value, 0) + 1
        histogram["total"] = sum(value for key, value in histogram.items() if key != "total")
        return histogram


def _object_is_older_than(object_name: str, cutoff_epoch: float) -> bool:
    """True when a live media object's encoded start epoch precedes the cutoff."""
    if not object_name:
        return False
    parts = object_name.split("/")
    if len(parts) < 3 or parts[1] != SEGMENT_PREFIX:
        return False
    stem = parts[-1].split(".")[0]
    epoch_token = stem.split("_")[0]
    try:
        return float(epoch_token) < float(cutoff_epoch)
    except ValueError:
        return False


_manager: Optional[LiveStreamManager] = None
_manager_lock = threading.Lock()


def get_live_stream_manager() -> LiveStreamManager:
    """Return the process-wide manager, creating it on first use."""
    global _manager
    if _manager is not None:
        return _manager
    with _manager_lock:
        if _manager is None:
            _manager = LiveStreamManager()
    return _manager


def set_live_stream_manager(manager: Optional[LiveStreamManager]) -> None:
    """Override the process-wide manager (test helper)."""
    global _manager
    with _manager_lock:
        _manager = manager


def reset_live_stream_manager() -> None:
    """Stop and drop the process-wide manager."""
    global _manager
    with _manager_lock:
        if _manager is not None:
            _manager.stop_all()
        _manager = None

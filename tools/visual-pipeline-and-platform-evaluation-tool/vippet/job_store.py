# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""
Persistence of jobs of every type in the ``jobs`` table.

Managers keep running jobs in memory and write them here on every state change
(and throttled while running); finished jobs are read back from the database.
"""

import asyncio
import logging
import threading
import time
from collections.abc import Awaitable, Callable
from contextlib import AbstractContextManager, nullcontext
from enum import StrEnum
from typing import NamedTuple, Protocol, cast

from sqlalchemy import CursorResult, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import database
from job_codec import decode, encode
from orm_models import (
    BenchmarkSuiteRun,
    BenchmarkTestCaseRun,
    BenchmarkWorkloadRun,
    JobRow,
)

logger = logging.getLogger(__name__)

JOB_FLUSH_INTERVAL_S = 5.0
INTERRUPTED_DETAIL = "Interrupted by application restart"

_RUNNING = "RUNNING"
_FAILED = "FAILED"
_UNFINISHED_BENCHMARK_RUN_STATUSES = ("running", "created")


class JobType(StrEnum):
    PERFORMANCE = "performance"
    DENSITY = "density"
    BENCHMARK = "benchmark"
    OPTIMIZATION = "optimization"
    VALIDATION = "validation"
    MODEL_DOWNLOAD = "model_download"
    AUDIO = "audio"


class _Identified(Protocol):
    @property
    def id(self) -> str: ...


class JobRecord(NamedTuple):
    """One job row, in the argument order of ``JobStore.save``."""

    job_type: JobType
    job_id: str
    state: str
    start_time: int | None
    end_time: int | None
    payload: dict


def state_columns(payload: dict) -> tuple[str, int | None, int | None]:
    """Read the ``state``, ``start_time`` and ``end_time`` columns from a payload."""
    return payload["state"], payload["start_time"], payload["end_time"]


def decode_stored[T](cls: type[T], payload: dict) -> T | None:
    """
    Decode a stored job payload.

    Args:
        cls: Job status class.
        payload: Stored job data.

    Returns:
        T | None: The job, or None if the row does not fit ``cls`` (e.g. it holds
        an enum value this version no longer has); the error is logged with the
        job id.
    """
    try:
        return decode(cls, payload)
    except Exception:
        logger.exception("Cannot decode stored job %s", payload.get("id"))
        return None


def decode_stored_page[T](cls: type[T], payloads: list[dict]) -> list[T]:
    """
    Decode a page of stored job payloads, leaving out the undecodable ones.

    One bad row thereby does not break a whole list. The total counted by the
    database still includes the skipped rows, so it can exceed the number of jobs
    that can be listed, and a page can be shorter than its limit.
    """
    return [
        job for payload in payloads if (job := decode_stored(cls, payload)) is not None
    ]


class JobStore:
    """
    Reads and writes job rows of any type.

    Holds no job data; the only state is the time of the last write per job id,
    used by ``save_throttled``. Each manager owns one instance.
    """

    def __init__(self) -> None:
        self._last_write: dict[str, float] = {}
        self._lock = threading.Lock()

    async def save_async(
        self,
        job_type: JobType,
        job_id: str,
        state: str,
        start_time: int | None,
        end_time: int | None,
        payload: dict,
    ) -> None:
        """
        Insert the job, or replace the stored one with the same id.

        Args:
            job_type: Type of the job.
            job_id: Job identifier.
            state: Job state, stored in an indexed column for filtering.
            start_time: Start time in milliseconds since epoch, used for ordering.
            end_time: End time in milliseconds since epoch, or None while running.
            payload: JSON-safe job data, usually from ``job_codec.encode``.
        """
        self._mark_written(job_id, state)
        async with _session_maker()() as session:
            await session.merge(
                JobRow(
                    id=job_id,
                    type=str(job_type),
                    state=state,
                    start_time=start_time,
                    end_time=end_time,
                    payload=payload,
                )
            )
            await session.commit()

    def save(
        self,
        job_type: JobType,
        job_id: str,
        state: str,
        start_time: int | None,
        end_time: int | None,
        payload: dict,
    ) -> None:
        """
        Synchronous ``save_async`` for worker and threadpool threads.

        Uses ``asyncio.run``, so it must not be called from a running event loop.
        """
        asyncio.run(
            self.save_async(job_type, job_id, state, start_time, end_time, payload)
        )

    def save_throttled(
        self,
        job_type: JobType,
        job_id: str,
        state: str,
        start_time: int | None,
        end_time: int | None,
        payload: dict,
    ) -> bool:
        """
        Synchronous save for progress updates of running jobs.

        Skipped while the job was written less than ``JOB_FLUSH_INTERVAL_S`` ago.
        It never replaces a stored job that is no longer running, so a progress
        update racing with the final save of the job cannot undo it.

        Uses ``asyncio.run``, so it must not be called from a running event loop.

        Returns:
            bool: True if the job was written.
        """
        with self._lock:
            now = time.monotonic()
            last = self._last_write.get(job_id)
            if last is not None and now - last < JOB_FLUSH_INTERVAL_S:
                return False
            self._last_write[job_id] = now
        written = asyncio.run(
            _save_unless_finished(
                JobRow(
                    id=job_id,
                    type=str(job_type),
                    state=state,
                    start_time=start_time,
                    end_time=end_time,
                    payload=payload,
                )
            )
        )
        if not written:
            with self._lock:
                self._last_write.pop(job_id, None)
        return written

    async def get_async(self, job_type: JobType, job_id: str) -> dict | None:
        """Return the payload of the stored job, or None if there is none."""
        async with _session_maker()() as session:
            return await session.scalar(
                select(JobRow.payload).where(
                    JobRow.id == job_id, JobRow.type == str(job_type)
                )
            )

    def get(self, job_type: JobType, job_id: str) -> dict | None:
        """
        Synchronous ``get_async`` for worker and threadpool threads.

        Uses ``asyncio.run``, so it must not be called from a running event loop.
        """
        return asyncio.run(self.get_async(job_type, job_id))

    async def page_async(
        self,
        job_type: JobType,
        *,
        limit: int | None,
        offset: int,
        state: str | None,
        exclude_ids: set[str],
    ) -> tuple[list[dict], int]:
        """
        Return one page of stored job payloads, newest first, and the total count.

        Args:
            job_type: Type of the jobs.
            limit: Maximum number of payloads, or None for all.
            offset: Number of matching jobs to skip.
            state: Only jobs in this state, or None for any state.
            exclude_ids: Job ids to leave out, e.g. jobs still held in memory.

        Returns:
            tuple[list[dict], int]: Payloads ordered by start time then id, both
            descending, and the number of matching jobs ignoring limit and offset.
        """
        conditions = [JobRow.type == str(job_type)]
        if state is not None:
            conditions.append(JobRow.state == state)
        if exclude_ids:
            conditions.append(JobRow.id.not_in(exclude_ids))
        async with _session_maker()() as session:
            total = await session.scalar(
                select(func.count()).select_from(JobRow).where(*conditions)
            )
            if limit == 0:
                return [], total or 0
            payloads = await session.scalars(
                select(JobRow.payload)
                .where(*conditions)
                .order_by(JobRow.start_time.desc(), JobRow.id.desc())
                .limit(limit)
                .offset(offset)
            )
            return list(payloads), total or 0

    async def finished_with_payload_value_async(
        self, job_type: JobType, key: str, *, offset: int
    ) -> list[dict]:
        """
        Return finished jobs whose payload has a non-null value under ``key``.

        Args:
            job_type: Type of the jobs.
            key: Top-level payload key that must hold a value.
            offset: Number of newest matching jobs to skip.

        Returns:
            list[dict]: Payloads ordered by end time then id, both descending.
        """
        async with _session_maker()() as session:
            payloads = await session.scalars(
                select(JobRow.payload)
                .where(
                    JobRow.type == str(job_type),
                    JobRow.state != _RUNNING,
                    JobRow.payload[key].as_string().is_not(None),
                )
                .order_by(JobRow.end_time.desc(), JobRow.id.desc())
                .offset(offset)
            )
            return list(payloads)

    def page(
        self,
        job_type: JobType,
        *,
        limit: int | None,
        offset: int,
        state: str | None,
        exclude_ids: set[str],
    ) -> tuple[list[dict], int]:
        """
        Synchronous ``page_async`` for worker and threadpool threads.

        Uses ``asyncio.run``, so it must not be called from a running event loop.
        """
        return asyncio.run(
            self.page_async(
                job_type,
                limit=limit,
                offset=offset,
                state=state,
                exclude_ids=exclude_ids,
            )
        )

    def _mark_written(self, job_id: str, state: str) -> None:
        with self._lock:
            if state == _RUNNING:
                self._last_write[job_id] = time.monotonic()
            else:
                self._last_write.pop(job_id, None)


class JobPersistence:
    """
    Stores the jobs a manager holds in memory.

    A finished job is dropped from memory only once it is stored, so a job that
    cannot be stored stays readable.
    """

    def __init__(
        self,
        job_type: JobType,
        store: JobStore,
        *,
        lock: AbstractContextManager[object] | None = None,
        log: logging.Logger = logger,
        extra: Callable[[str], dict] | None = None,
        columns: Callable[[dict], tuple[str, int | None, int | None]] = state_columns,
    ) -> None:
        """
        Args:
            job_type: Type of the stored jobs.
            store: Store of the manager.
            lock: Lock guarding the in-memory jobs; None if no thread can change
                them concurrently. It must not be held when calling ``save`` or
                ``persist_finished``.
            log: Logger for failures to store a finished job.
            extra: Returns additional payload keys for a job id; called like
                ``build_record``, so under ``lock``.
            columns: Reads the state, start time and end time from a payload.
        """
        self._job_type = job_type
        self._store = store
        self._lock = nullcontext() if lock is None else lock
        self._log = log
        self._extra = extra
        self._columns = columns

    def build_record(self, job: _Identified) -> JobRecord:
        """Snapshot a job into its row. The caller must hold the lock."""
        payload = cast(dict, encode(job))
        if self._extra is not None:
            payload |= self._extra(job.id)
        return JobRecord(self._job_type, job.id, *self._columns(payload), payload)

    def save(self, job: _Identified) -> None:
        """
        Store the current state of a job; errors are raised.

        Uses ``asyncio.run``, so it must not be called from a running event loop.
        """
        with self._lock:
            record = self.build_record(job)
        self._store.save(*record)

    async def save_async(self, job: _Identified) -> None:
        """``save`` for code running in an event loop."""
        with self._lock:
            record = self.build_record(job)
        await self._store.save_async(*record)

    def persist_finished(
        self, job: _Identified, *, forget: Callable[[], object]
    ) -> bool:
        """
        Store a finished job and then drop it from memory.

        Uses ``asyncio.run``, so it must not be called from a running event loop.

        Args:
            job: The finished job.
            forget: Removes the job from memory; called under the lock, and only
                if the job was stored.

        Returns:
            bool: False if the job could not be stored; the error is logged.
        """
        try:
            self.save(job)
        except Exception:
            self._log_unstored(job)
            return False
        with self._lock:
            forget()
        return True

    async def persist_finished_async(
        self, job: _Identified, *, forget: Callable[[], object]
    ) -> bool:
        """``persist_finished`` for code running in an event loop."""
        try:
            await self.save_async(job)
        except Exception:
            self._log_unstored(job)
            return False
        with self._lock:
            forget()
        return True

    def _log_unstored(self, job: _Identified) -> None:
        self._log.exception(
            "Failed to store finished %s job %s", self._job_type, job.id
        )


async def _save_unless_finished(row: JobRow) -> bool:
    """
    Update the job only while its stored state is running, or insert it if missing.

    The conditional UPDATE and the INSERT that fails on an existing id are each
    atomic, so a job finished by a concurrent save is never written over.
    """
    async with _session_maker()() as session:
        result = cast(
            CursorResult,
            await session.execute(
                update(JobRow)
                .where(JobRow.id == row.id, JobRow.state == _RUNNING)
                .values(
                    type=row.type,
                    state=row.state,
                    start_time=row.start_time,
                    end_time=row.end_time,
                    payload=row.payload,
                )
            ),
        )
        if result.rowcount:
            await session.commit()
            return True
        session.add(row)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            return False
        return True


def merge_page[T: _Identified](
    running: list[T],
    db_page: Callable[[int | None, int, set[str]], tuple[list[T], int]],
    *,
    limit: int | None,
    offset: int,
) -> tuple[list[T], int]:
    """
    Return a window over the running jobs followed by the stored ones.

    The window is taken over the concatenation of ``running`` and the stored jobs
    that are not running, so the database is asked only for the part of the
    window that the running jobs do not fill.

    Args:
        running: In-memory jobs, already filtered by state and sorted newest first.
        db_page: Called as ``db_page(limit, offset, exclude_ids)``; returns one
            page of stored jobs without the excluded ids, and their total count.
        limit: Maximum number of jobs, or None for all.
        offset: Number of jobs to skip.

    Returns:
        tuple[list[T], int]: The jobs in the window and the total number of jobs.
    """
    taken, db_limit, db_offset = _split_window(running, limit, offset)
    stored, db_total = db_page(db_limit, db_offset, {job.id for job in running})
    return taken + stored, len(running) + db_total


async def merge_page_async[T: _Identified](
    running: list[T],
    db_page: Callable[[int | None, int, set[str]], Awaitable[tuple[list[T], int]]],
    *,
    limit: int | None,
    offset: int,
) -> tuple[list[T], int]:
    """``merge_page`` with a ``db_page`` that is awaited."""
    taken, db_limit, db_offset = _split_window(running, limit, offset)
    stored, db_total = await db_page(db_limit, db_offset, {job.id for job in running})
    return taken + stored, len(running) + db_total


def _split_window[T](
    running: list[T], limit: int | None, offset: int
) -> tuple[list[T], int | None, int]:
    """Return the in-memory part of the window, and the database limit and offset."""
    end = None if limit is None else offset + limit
    taken = running[offset:end]
    db_limit = None if limit is None else limit - len(taken)
    return taken, db_limit, max(0, offset - len(running))


async def reconcile_interrupted_jobs(
    session_maker: async_sessionmaker[AsyncSession],
) -> int:
    """
    Fail the jobs and benchmark runs a previous process left unfinished.

    A job stored as running cannot still run after a restart, so it becomes
    failed with ``INTERRUPTED_DETAIL``; unfinished benchmark suite, workload and
    test case runs become failed too. Everything is written in one commit.

    Args:
        session_maker: Session factory of the application database.

    Returns:
        int: Number of jobs marked failed.
    """
    now_ms = int(time.time() * 1000)
    async with session_maker() as session:
        rows = list(
            await session.scalars(select(JobRow).where(JobRow.state == _RUNNING))
        )
        for row in rows:
            row.state = _FAILED
            row.end_time = now_ms
            row.payload = _interrupted_payload(row.type, row.payload, now_ms)
        for model in (BenchmarkSuiteRun, BenchmarkWorkloadRun, BenchmarkTestCaseRun):
            await session.execute(
                update(model)
                .where(model.status.in_(_UNFINISHED_BENCHMARK_RUN_STATUSES))
                .values(status="failed")
            )
        await session.commit()
    if rows:
        logger.info("Marked %d jobs interrupted by restart as failed", len(rows))
    return len(rows)


def _interrupted_payload(job_type: str, payload: dict, now_ms: int) -> dict:
    if job_type == JobType.AUDIO:
        return {**payload, "status": _FAILED, "error": INTERRUPTED_DETAIL}
    return {
        **payload,
        "state": _FAILED,
        "end_time": now_ms,
        "details": [INTERRUPTED_DETAIL],
    }


def _session_maker() -> async_sessionmaker[AsyncSession]:
    if database.async_session_maker is None:
        raise RuntimeError("Database is not initialized")
    return database.async_session_maker

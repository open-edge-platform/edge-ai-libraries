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
from collections.abc import Callable
from enum import StrEnum
from typing import Protocol, cast

from sqlalchemy import CursorResult, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import database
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


class _Identified(Protocol):
    @property
    def id(self) -> str: ...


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
    end = None if limit is None else offset + limit
    taken = running[offset:end]
    db_limit = None if limit is None else limit - len(taken)
    db_offset = max(0, offset - len(running))
    stored, db_total = db_page(db_limit, db_offset, {job.id for job in running})
    return taken + stored, len(running) + db_total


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

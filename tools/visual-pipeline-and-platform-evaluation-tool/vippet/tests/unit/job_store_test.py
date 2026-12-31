# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for the job store, the running/stored page merge and restart reconciliation."""

import asyncio
import threading
import time
import unittest
from dataclasses import dataclass
from datetime import datetime, timezone
from unittest.mock import patch

from sqlalchemy import select

import database
from internal_types import InternalAudioJobState
from job_store import (
    INTERRUPTED_DETAIL,
    JOB_FLUSH_INTERVAL_S,
    JobPersistence,
    JobStore,
    JobType,
    decode_stored,
    decode_stored_page,
    merge_page,
    merge_page_async,
    reconcile_interrupted_jobs,
)
from orm_models import (
    BenchmarkSuite,
    BenchmarkSuiteRun,
    BenchmarkTestCase,
    BenchmarkTestCaseRun,
    BenchmarkWorkload,
    BenchmarkWorkloadRun,
    JobRow,
)
from tests.unit.db_test_utils import use_temp_database


def _payload(job_id: str, state: str, start_time: int) -> dict:
    return {"id": job_id, "state": state, "start_time": start_time, "details": []}


class _StoreTestCase(unittest.TestCase):
    def setUp(self) -> None:
        use_temp_database(self)
        self.store = JobStore()

    def _save(
        self,
        job_id: str,
        state: str = "COMPLETED",
        start_time: int = 1,
        job_type: JobType = JobType.PERFORMANCE,
    ) -> None:
        end_time = None if state == "RUNNING" else start_time + 1
        self.store.save(
            job_type,
            job_id,
            state,
            start_time,
            end_time,
            _payload(job_id, state, start_time),
        )


@dataclass
class _Decodable:
    id: str
    state: InternalAudioJobState


class TestDecodeStored(unittest.TestCase):
    def test_page_skips_and_logs_undecodable_rows(self) -> None:
        payloads = [
            {"id": "good", "state": "COMPLETED"},
            {"id": "removed-enum-value", "state": "GONE"},
            {"id": "missing-field"},
        ]

        with self.assertLogs("job_store", level="ERROR") as logs:
            jobs = decode_stored_page(_Decodable, payloads)

        self.assertEqual([job.id for job in jobs], ["good"])
        self.assertIn("removed-enum-value", logs.output[0])
        self.assertIn("missing-field", logs.output[1])

    def test_single_undecodable_row_is_none(self) -> None:
        with self.assertLogs("job_store", level="ERROR"):
            job = decode_stored(_Decodable, {"id": "bad", "state": "GONE"})

        self.assertIsNone(job)


class TestJobStoreSaveAndGet(_StoreTestCase):
    def test_save_and_get(self) -> None:
        self._save("job-1", "RUNNING", 100)

        self.assertEqual(
            self.store.get(JobType.PERFORMANCE, "job-1"),
            _payload("job-1", "RUNNING", 100),
        )
        self.assertIsNone(self.store.get(JobType.PERFORMANCE, "missing"))
        self.assertIsNone(self.store.get(JobType.DENSITY, "job-1"))

    def test_save_upserts(self) -> None:
        self._save("job-1", "RUNNING", 100)
        self._save("job-1", "COMPLETED", 100)

        rows, total = self.store.page(
            JobType.PERFORMANCE, limit=None, offset=0, state=None, exclude_ids=set()
        )
        self.assertEqual(total, 1)
        self.assertEqual(rows, [_payload("job-1", "COMPLETED", 100)])

    def test_save_throttled_skips_within_interval(self) -> None:
        with patch("job_store.time.monotonic") as monotonic:
            monotonic.return_value = 1000.0
            self.assertTrue(
                self.store.save_throttled(
                    JobType.PERFORMANCE, "job-1", "RUNNING", 1, None, {"v": 1}
                )
            )
            monotonic.return_value = 1000.0 + JOB_FLUSH_INTERVAL_S - 0.1
            self.assertFalse(
                self.store.save_throttled(
                    JobType.PERFORMANCE, "job-1", "RUNNING", 1, None, {"v": 2}
                )
            )
            self.assertTrue(
                self.store.save_throttled(
                    JobType.PERFORMANCE, "job-2", "RUNNING", 1, None, {"v": 1}
                )
            )
            self.assertEqual(self.store.get(JobType.PERFORMANCE, "job-1"), {"v": 1})

            monotonic.return_value = 1000.0 + JOB_FLUSH_INTERVAL_S
            self.assertTrue(
                self.store.save_throttled(
                    JobType.PERFORMANCE, "job-1", "RUNNING", 1, None, {"v": 3}
                )
            )
            self.assertEqual(self.store.get(JobType.PERFORMANCE, "job-1"), {"v": 3})

    def test_save_throttled_keeps_finished_job(self) -> None:
        self._save("job-1", "RUNNING", 100)
        self._save("job-1", "COMPLETED", 100)

        written = self.store.save_throttled(
            JobType.PERFORMANCE,
            "job-1",
            "RUNNING",
            100,
            None,
            _payload("job-1", "RUNNING", 100),
        )

        self.assertFalse(written)
        self.assertEqual(
            self.store.get(JobType.PERFORMANCE, "job-1"),
            _payload("job-1", "COMPLETED", 100),
        )
        self.assertNotIn("job-1", self.store._last_write)

    def test_save_throttled_loses_race_with_final_save(self) -> None:
        self._save("job-1", "RUNNING", 100)
        finisher = JobStore()
        clock = time.monotonic
        calls = 0

        def finish_job_during_throttle_check() -> float:
            nonlocal calls
            calls += 1
            if calls > 1:
                return clock()
            finisher.save(
                JobType.PERFORMANCE,
                "job-1",
                "COMPLETED",
                100,
                101,
                _payload("job-1", "COMPLETED", 100),
            )
            return clock()

        with patch(
            "job_store.time.monotonic", side_effect=finish_job_during_throttle_check
        ):
            written = self.store.save_throttled(
                JobType.PERFORMANCE,
                "job-1",
                "RUNNING",
                100,
                None,
                _payload("job-1", "RUNNING", 100),
            )

        self.assertFalse(written)
        self.assertEqual(
            self.store.get(JobType.PERFORMANCE, "job-1"),
            _payload("job-1", "COMPLETED", 100),
        )

    def test_save_throttled_inserts_new_job(self) -> None:
        self.assertTrue(
            self.store.save_throttled(
                JobType.DENSITY, "new", "RUNNING", 1, None, {"id": "new"}
            )
        )
        self.assertEqual(self.store.get(JobType.DENSITY, "new"), {"id": "new"})

    def test_save_async_from_event_loop(self) -> None:
        async def scenario() -> dict | None:
            await self.store.save_async(
                JobType.AUDIO, "a-1", "RUNNING", None, None, {"status": "RUNNING"}
            )
            return await self.store.get_async(JobType.AUDIO, "a-1")

        self.assertEqual(asyncio.run(scenario()), {"status": "RUNNING"})


class TestJobStoreFinishedWithPayloadValue(_StoreTestCase):
    def _save_audio(
        self, job_id: str, state: str, end_time: int | None, path: str | None
    ) -> None:
        self.store.save(
            JobType.AUDIO,
            job_id,
            state,
            1,
            end_time,
            {"id": job_id, "artifact_path": path},
        )

    def test_returns_finished_jobs_with_value_after_offset_newest_first(self) -> None:
        self._save_audio("oldest", "FAILED", 2, "a")
        self._save_audio("middle", "COMPLETED", 3, "b")
        self._save_audio("newest", "COMPLETED", 4, "c")
        self._save_audio("cleared", "COMPLETED", 5, None)
        self._save_audio("running", "RUNNING", None, "d")

        payloads = asyncio.run(
            self.store.finished_with_payload_value_async(
                JobType.AUDIO, "artifact_path", offset=1
            )
        )

        self.assertEqual([p["id"] for p in payloads], ["middle", "oldest"])


class TestJobStorePage(_StoreTestCase):
    def test_page_orders_newest_first_and_counts(self) -> None:
        self._save("b", start_time=200)
        self._save("a", start_time=200)
        self._save("c", start_time=100)
        self._save("d", start_time=300)
        self._save("other", start_time=999, job_type=JobType.DENSITY)

        rows, total = self.store.page(
            JobType.PERFORMANCE, limit=2, offset=1, state=None, exclude_ids=set()
        )

        self.assertEqual(total, 4)
        self.assertEqual([row["id"] for row in rows], ["b", "a"])

    def test_page_filters_state(self) -> None:
        self._save("r1", "RUNNING", 1)
        self._save("c1", "COMPLETED", 2)
        self._save("f1", "FAILED", 3)
        self._save("c2", "COMPLETED", 4)

        rows, total = self.store.page(
            JobType.PERFORMANCE,
            limit=None,
            offset=0,
            state="COMPLETED",
            exclude_ids=set(),
        )

        self.assertEqual(total, 2)
        self.assertEqual([row["id"] for row in rows], ["c2", "c1"])

    def test_page_excludes_ids(self) -> None:
        for index, job_id in enumerate(["a", "b", "c"]):
            self._save(job_id, start_time=index)

        rows, total = self.store.page(
            JobType.PERFORMANCE, limit=None, offset=0, state=None, exclude_ids={"b"}
        )

        self.assertEqual(total, 2)
        self.assertEqual([row["id"] for row in rows], ["c", "a"])

    def test_page_with_zero_limit_returns_only_the_count(self) -> None:
        self._save("a")

        rows, total = self.store.page(
            JobType.PERFORMANCE, limit=0, offset=0, state=None, exclude_ids=set()
        )

        self.assertEqual((rows, total), ([], 1))


@dataclass
class _StoredJob:
    id: str
    state: str = "COMPLETED"
    start_time: int = 1
    end_time: int | None = 2


class TestJobPersistence(_StoreTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.lock = threading.Lock()
        self.forgotten: list[bool] = []
        self.persistence = JobPersistence(
            JobType.VALIDATION, self.store, lock=self.lock
        )

    def _forget(self) -> None:
        self.forgotten.append(self.lock.locked())

    def test_save_stores_payload_and_columns(self) -> None:
        self.persistence.save(_StoredJob("job", state="RUNNING", end_time=None))

        self.assertEqual(
            self.store.get(JobType.VALIDATION, "job"),
            {"id": "job", "state": "RUNNING", "start_time": 1, "end_time": None},
        )
        _, total = self.store.page(
            JobType.VALIDATION, limit=1, offset=0, state="RUNNING", exclude_ids=set()
        )
        self.assertEqual(total, 1)

    def test_save_async_stores_payload_and_columns(self) -> None:
        asyncio.run(
            self.persistence.save_async(
                _StoredJob("job", state="RUNNING", end_time=None)
            )
        )

        self.assertEqual(
            self.store.get(JobType.VALIDATION, "job"),
            {"id": "job", "state": "RUNNING", "start_time": 1, "end_time": None},
        )
        self.assertFalse(self.lock.locked())

    def test_save_raises_when_the_job_cannot_be_stored(self) -> None:
        with patch.object(self.store, "save", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                self.persistence.save(_StoredJob("job"))

    def test_persist_finished_forgets_stored_job_under_lock(self) -> None:
        stored = self.persistence.persist_finished(
            _StoredJob("job"), forget=self._forget
        )

        self.assertTrue(stored)
        self.assertEqual(self.forgotten, [True])
        self.assertIsNotNone(self.store.get(JobType.VALIDATION, "job"))

    def test_persist_finished_keeps_job_that_cannot_be_stored(self) -> None:
        with patch.object(self.store, "save", side_effect=OSError("disk")):
            with self.assertLogs("job_store", level="ERROR") as logs:
                stored = self.persistence.persist_finished(
                    _StoredJob("job"), forget=self._forget
                )

        self.assertFalse(stored)
        self.assertEqual(self.forgotten, [])
        self.assertIn("Failed to store finished validation job job", logs.output[0])

    def test_persist_finished_async_forgets_stored_job_under_lock(self) -> None:
        stored = asyncio.run(
            self.persistence.persist_finished_async(
                _StoredJob("job"), forget=self._forget
            )
        )

        self.assertTrue(stored)
        self.assertEqual(self.forgotten, [True])
        self.assertIsNotNone(self.store.get(JobType.VALIDATION, "job"))

    def test_persist_finished_async_keeps_job_that_cannot_be_stored(self) -> None:
        with patch.object(self.store, "save_async", side_effect=OSError("disk")):
            with self.assertLogs("job_store", level="ERROR") as logs:
                stored = asyncio.run(
                    self.persistence.persist_finished_async(
                        _StoredJob("job"), forget=self._forget
                    )
                )

        self.assertFalse(stored)
        self.assertEqual(self.forgotten, [])
        self.assertIn("Failed to store finished validation job job", logs.output[0])

    def test_extra_keys_and_custom_columns(self) -> None:
        persistence = JobPersistence(
            JobType.AUDIO,
            self.store,
            extra=lambda job_id: {"note": job_id},
            columns=lambda payload: ("FAILED", 5, None),
        )

        record = persistence.build_record(_StoredJob("job"))

        self.assertEqual(record.payload["note"], "job")
        self.assertEqual(
            (record.state, record.start_time, record.end_time), ("FAILED", 5, None)
        )


@dataclass
class _Job:
    id: str


class _FakeDb:
    def __init__(self, ids: list[str]) -> None:
        self.jobs = [_Job(job_id) for job_id in ids]
        self.calls: list[tuple[int | None, int, set[str]]] = []

    def page(
        self, limit: int | None, offset: int, exclude_ids: set[str]
    ) -> tuple[list[_Job], int]:
        self.calls.append((limit, offset, exclude_ids))
        jobs = [job for job in self.jobs if job.id not in exclude_ids]
        end = None if limit is None else offset + limit
        return jobs[offset:end], len(jobs)


class TestMergePage(unittest.TestCase):
    def setUp(self) -> None:
        self.running = [_Job("r0"), _Job("r1"), _Job("r2")]
        self.db = _FakeDb(["d0", "d1", "d2", "d3", "d4", "r1"])

    def test_merge_page_window_spans_memory_and_db(self) -> None:
        jobs, total = merge_page(self.running, self.db.page, limit=4, offset=2)

        self.assertEqual([job.id for job in jobs], ["r2", "d0", "d1", "d2"])
        self.assertEqual(total, 8)
        self.assertEqual(self.db.calls, [(3, 0, {"r0", "r1", "r2"})])

    def test_merge_page_window_only_in_db(self) -> None:
        jobs, total = merge_page(self.running, self.db.page, limit=2, offset=5)

        self.assertEqual([job.id for job in jobs], ["d2", "d3"])
        self.assertEqual(total, 8)

    def test_merge_page_window_only_in_memory(self) -> None:
        jobs, total = merge_page(self.running, self.db.page, limit=2, offset=0)

        self.assertEqual([job.id for job in jobs], ["r0", "r1"])
        self.assertEqual(total, 8)

    def test_merge_page_no_limit_returns_all(self) -> None:
        jobs, total = merge_page(self.running, self.db.page, limit=None, offset=0)

        self.assertEqual(
            [job.id for job in jobs], ["r0", "r1", "r2", "d0", "d1", "d2", "d3", "d4"]
        )
        self.assertEqual(total, 8)
        self.assertEqual(self.db.calls[0][0], None)

    def test_merge_page_offset_beyond_total(self) -> None:
        jobs, total = merge_page(self.running, self.db.page, limit=4, offset=20)

        self.assertEqual((jobs, total), ([], 8))


class TestMergePageAsync(unittest.TestCase):
    def test_merge_page_async_window_spans_memory_and_db(self) -> None:
        calls: list[tuple[int | None, int, set[str]]] = []

        async def db_page(
            limit: int | None, offset: int, exclude_ids: set[str]
        ) -> tuple[list[_Job], int]:
            calls.append((limit, offset, exclude_ids))
            return [_Job("stored")], 4

        jobs, total = asyncio.run(
            merge_page_async([_Job("a"), _Job("b")], db_page, limit=2, offset=1)
        )

        self.assertEqual([job.id for job in jobs], ["b", "stored"])
        self.assertEqual(total, 6)
        self.assertEqual(calls, [(1, 0, {"a", "b"})])


class TestReconcileInterruptedJobs(_StoreTestCase):
    def _reconcile(self) -> int:
        assert database.async_session_maker is not None
        return asyncio.run(reconcile_interrupted_jobs(database.async_session_maker))

    def _row(self, job_id: str) -> JobRow:
        async def load() -> JobRow:
            assert database.async_session_maker is not None
            async with database.async_session_maker() as session:
                row = await session.get(JobRow, job_id)
                assert row is not None
                return row

        return asyncio.run(load())

    def test_reconcile_marks_running_failed(self) -> None:
        self.store.save(
            JobType.PERFORMANCE,
            "run",
            "RUNNING",
            10,
            None,
            {"id": "run", "state": "RUNNING", "end_time": None, "details": ["go"]},
        )
        self._save("done", "COMPLETED", 20)
        self._save("bad", "FAILED", 30)
        self.store.save(
            JobType.AUDIO,
            "audio",
            "RUNNING",
            None,
            None,
            {"id": "audio", "status": "RUNNING", "error": None},
        )

        with patch("job_store.time.time", return_value=1234.5):
            self.assertEqual(self._reconcile(), 2)

        run = self._row("run")
        self.assertEqual((run.state, run.end_time), ("FAILED", 1234500))
        self.assertEqual(
            run.payload,
            {
                "id": "run",
                "state": "FAILED",
                "end_time": 1234500,
                "details": [INTERRUPTED_DETAIL],
            },
        )
        audio = self._row("audio")
        self.assertEqual(audio.state, "FAILED")
        self.assertEqual(
            audio.payload,
            {"id": "audio", "status": "FAILED", "error": INTERRUPTED_DETAIL},
        )
        self.assertEqual(self._row("done").payload, _payload("done", "COMPLETED", 20))
        self.assertEqual(self._row("bad").state, "FAILED")
        self.assertEqual(self._row("bad").end_time, 31)

        self.assertEqual(self._reconcile(), 0)

    def test_reconcile_fails_benchmark_run_rows(self) -> None:
        asyncio.run(self._insert_benchmark_runs())

        self._reconcile()

        statuses = asyncio.run(self._benchmark_statuses())
        self.assertEqual(
            statuses,
            {
                "suite": ["failed", "completed", "failed"],
                "workload": ["failed", "failed", "cancelled"],
                "test_case": ["failed", "completed", "failed"],
            },
        )

    async def _insert_benchmark_runs(self) -> None:
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        assert database.async_session_maker is not None
        async with database.async_session_maker() as session:
            suite = BenchmarkSuite(
                slug="s", name="S", description="", created_at=now, last_run_at=now
            )
            session.add(suite)
            await session.flush()
            workload = BenchmarkWorkload(
                suite_id=suite.id, pipeline_id="p", variants="cpu"
            )
            session.add(workload)
            await session.flush()
            test_case = BenchmarkTestCase(
                workload_id=workload.id, variant_id="cpu", streams=1
            )
            session.add(test_case)
            await session.flush()
            suite_runs = [
                BenchmarkSuiteRun(suite_id=suite.id, job_id=f"s{i}", status=status)
                for i, status in enumerate(["running", "completed", "created"])
            ]
            session.add_all(suite_runs)
            await session.flush()
            workload_runs = [
                BenchmarkWorkloadRun(
                    workload_id=workload.id,
                    suite_run_id=suite_runs[0].id,
                    status=status,
                )
                for status in ["created", "running", "cancelled"]
            ]
            session.add_all(workload_runs)
            await session.flush()
            session.add_all(
                BenchmarkTestCaseRun(
                    test_case_id=test_case.id,
                    workload_run_id=workload_runs[0].id,
                    job_id=f"t{i}",
                    status=status,
                )
                for i, status in enumerate(["running", "completed", "created"])
            )
            await session.commit()

    async def _benchmark_statuses(self) -> dict[str, list[str]]:
        assert database.async_session_maker is not None
        async with database.async_session_maker() as session:
            return {
                name: list(
                    await session.scalars(select(model.status).order_by(model.id))
                )
                for name, model in (
                    ("suite", BenchmarkSuiteRun),
                    ("workload", BenchmarkWorkloadRun),
                    ("test_case", BenchmarkTestCaseRun),
                )
            }


if __name__ == "__main__":
    unittest.main()

# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Unit tests of how BenchmarkManager persists benchmark jobs."""

import asyncio
import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from sqlalchemy import select

import database
from internal_types import (
    InternalBenchmarkJobStatus,
    InternalPerformanceJobStatus,
    InternalTestJobState,
)
from job_codec import encode
from job_store import (
    INTERRUPTED_DETAIL,
    JobStore,
    JobType,
    reconcile_interrupted_jobs,
)
from managers.benchmark_manager import BenchmarkManager
from managers.tests_manager import TestsManager
from orm_models import (
    BenchmarkSuite,
    BenchmarkSuiteRun,
    BenchmarkTestCase,
    BenchmarkTestCaseRun,
    BenchmarkWorkload,
    BenchmarkWorkloadRun,
)
from tests.unit.db_test_utils import use_temp_database

SUITE_SLUG = "suite"
_MODULE = "managers.benchmark_manager"


class _InlineThread:
    def __init__(self, target, args, daemon):
        self._target = target
        self._args = args

    def start(self):
        self._target(*self._args)


async def _insert_suite() -> None:
    assert database.async_session_maker is not None
    async with database.async_session_maker() as session:
        now = datetime.now(timezone.utc)
        suite = BenchmarkSuite(
            slug=SUITE_SLUG,
            name="Suite",
            description="Suite",
            created_at=now,
            last_run_at=now,
        )
        session.add(suite)
        await session.flush()
        workload = BenchmarkWorkload(
            suite_id=suite.id, pipeline_id="pipeline", variants="cpu"
        )
        session.add(workload)
        await session.flush()
        session.add(
            BenchmarkTestCase(workload_id=workload.id, variant_id="cpu", streams=1)
        )
        await session.commit()


async def _insert_running_runs() -> None:
    assert database.async_session_maker is not None
    async with database.async_session_maker() as session:
        suite_run = BenchmarkSuiteRun(suite_id=1, job_id="bench", status="running")
        session.add(suite_run)
        await session.flush()
        workload_run = BenchmarkWorkloadRun(
            workload_id=1, suite_run_id=suite_run.id, status="running"
        )
        session.add(workload_run)
        await session.flush()
        session.add(
            BenchmarkTestCaseRun(
                test_case_id=1,
                workload_run_id=workload_run.id,
                job_id="perf",
                status="running",
            )
        )
        await session.commit()


async def _run_statuses() -> list[str]:
    assert database.async_session_maker is not None
    async with database.async_session_maker() as session:
        statuses: list[str] = []
        for model in (BenchmarkSuiteRun, BenchmarkWorkloadRun, BenchmarkTestCaseRun):
            statuses.extend(await session.scalars(select(model.status)))
        return statuses


def _job(
    job_id: str,
    start_time: int,
    state: InternalTestJobState = InternalTestJobState.COMPLETED,
) -> InternalBenchmarkJobStatus:
    return InternalBenchmarkJobStatus(
        id=job_id,
        suite_slug=SUITE_SLUG,
        suite_run_id=1,
        state=state,
        start_time=start_time,
    )


def _store(job_type: JobType, job) -> None:
    payload = encode(job)
    assert isinstance(payload, dict)
    JobStore().save(
        job_type, job.id, job.state.value, job.start_time, job.end_time, payload
    )


class TestBenchmarkJobPersistence(unittest.TestCase):
    def setUp(self):
        use_temp_database(self)
        asyncio.run(_insert_suite())
        self._reset_singletons()
        self.addCleanup(self._reset_singletons)

    @staticmethod
    def _reset_singletons():
        BenchmarkManager._instance = None
        TestsManager._instance = None

    def _restart(self) -> BenchmarkManager:
        self._reset_singletons()
        return BenchmarkManager()

    def _run_suite(self, during_test_case=None) -> str:
        def run_test_case(**_):
            if during_test_case is not None:
                during_test_case()
            return {
                "state": InternalTestJobState.COMPLETED,
                "total_fps": 30.0,
                "metrics": None,
                "cancelled": False,
            }

        variant = MagicMock(id="cpu")
        variant.name = "CPU"
        with (
            patch(f"{_MODULE}.threading.Thread", _InlineThread),
            patch(f"{_MODULE}.PipelineManager") as pipeline_manager,
            patch(f"{_MODULE}.TestsManager") as tests_manager,
            patch.object(BenchmarkManager, "_is_device_available", return_value=True),
            patch.object(BenchmarkManager, "_build_internal_performance_spec"),
        ):
            pipeline_manager.return_value.get_pipeline_by_id.return_value.variants = [
                variant
            ]
            tests_manager.return_value.test_performance_sync.side_effect = run_test_case
            tests_manager.return_value.get_job_status.return_value = None
            return BenchmarkManager().start_suite(SUITE_SLUG)

    def test_finished_benchmark_job_read_from_db_after_restart(self):
        job_id = self._run_suite()

        self.assertEqual(BenchmarkManager().jobs, {})
        manager = self._restart()
        job = manager.get_job_status(job_id)
        assert job is not None
        self.assertEqual(job.state, InternalTestJobState.COMPLETED)
        self.assertEqual(job.completed_test_cases, 1)
        self.assertIsNotNone(job.end_time)
        summary = manager.get_job_summary(job_id)
        assert summary is not None
        self.assertEqual(summary.suite_slug, SUITE_SLUG)
        self.assertEqual(manager.get_job_statuses(), [job])
        success, message = manager.stop_job(job_id)
        self.assertFalse(success)
        self.assertIn("not running", message)

    def test_running_job_and_its_progress_are_stored(self):
        stored: list[dict] = []

        def read_stored():
            job_id = next(iter(BenchmarkManager().jobs))
            payload = JobStore().get(JobType.BENCHMARK, job_id)
            assert payload is not None
            stored.append(payload)

        self._run_suite(during_test_case=read_stored)

        self.assertEqual(stored[0]["state"], "RUNNING")
        self.assertIsNotNone(stored[0]["current_performance_job_id"])

    def test_failed_suite_job_is_stored(self):
        def fail():
            raise RuntimeError("boom")

        job_id = self._run_suite(during_test_case=fail)

        job = self._restart().get_job_status(job_id)
        assert job is not None
        self.assertEqual(job.state, InternalTestJobState.FAILED)
        self.assertEqual(job.details, ["boom"])

    def test_cancelled_job_is_stored(self):
        def cancel():
            manager = BenchmarkManager()
            manager.stop_job(next(iter(manager.jobs)))

        job_id = self._run_suite(during_test_case=cancel)

        job = self._restart().get_job_status(job_id)
        assert job is not None
        self.assertEqual(job.state, InternalTestJobState.FAILED)
        self.assertEqual(job.details, ["Cancelled by user"])

    def test_job_stored_as_failed_when_thread_does_not_start(self):
        with (
            patch(
                f"{_MODULE}.threading.Thread", side_effect=RuntimeError("no threads")
            ),
            self.assertRaises(RuntimeError),
        ):
            BenchmarkManager().start_suite(SUITE_SLUG)

        self.assertEqual(BenchmarkManager().jobs, {})
        (job,) = BenchmarkManager().get_job_statuses()
        self.assertEqual(job.state, InternalTestJobState.FAILED)
        self.assertEqual(job.details, ["no threads"])

    def test_job_that_cannot_be_stored_stays_in_memory(self):
        real_save = JobStore.save

        def save(store, job_type, job_id, state, *args):
            if state != "RUNNING":
                raise OSError("disk full")
            real_save(store, job_type, job_id, state, *args)

        with patch.object(JobStore, "save", save):
            job_id = self._run_suite()

        job = BenchmarkManager().get_job_status(job_id)
        assert job is not None
        self.assertEqual(job.state, InternalTestJobState.COMPLETED)

    def test_unstarted_job_kept_in_memory_when_failed_save_fails(self):
        real_save = JobStore.save

        def save(store, job_type, job_id, state, *args):
            if state != "RUNNING":
                raise OSError("disk full")
            real_save(store, job_type, job_id, state, *args)

        with (
            patch.object(JobStore, "save", save),
            patch(
                f"{_MODULE}.threading.Thread", side_effect=RuntimeError("no threads")
            ),
            self.assertLogs("benchmark_manager", level="ERROR"),
            self.assertRaises(RuntimeError),
        ):
            BenchmarkManager().start_suite(SUITE_SLUG)

        (job_id,) = BenchmarkManager().jobs
        job = BenchmarkManager().get_job_status(job_id)
        assert job is not None
        self.assertEqual(job.state, InternalTestJobState.FAILED)
        self.assertEqual(job.details, ["no threads"])

    def test_unstarted_job_stored_when_suite_run_update_fails(self):
        with (
            patch(
                f"{_MODULE}.threading.Thread", side_effect=RuntimeError("no threads")
            ),
            patch.object(
                BenchmarkManager,
                "_update_suite_run_status",
                side_effect=OSError("disk full"),
            ),
            self.assertLogs("benchmark_manager", level="ERROR"),
            self.assertRaises(RuntimeError),
        ):
            BenchmarkManager().start_suite(SUITE_SLUG)

        self.assertEqual(BenchmarkManager().jobs, {})
        (job,) = BenchmarkManager().get_job_statuses()
        self.assertEqual(job.state, InternalTestJobState.FAILED)

    def test_stop_of_job_not_in_memory_leaves_no_cancel_request(self):
        _store(JobType.BENCHMARK, _job("phantom", 1, InternalTestJobState.RUNNING))
        manager = BenchmarkManager()

        success, _ = manager.stop_job("phantom")

        self.assertFalse(success)
        self.assertEqual(manager._cancel_requested, set())

    def test_page_running_first(self):
        _store(JobType.BENCHMARK, _job("old", 1))
        _store(JobType.BENCHMARK, _job("new", 3, InternalTestJobState.FAILED))
        manager = BenchmarkManager()
        manager.jobs["running"] = _job("running", 2, InternalTestJobState.RUNNING)

        jobs, total = manager.get_job_statuses_page()
        self.assertEqual([j.id for j in jobs], ["running", "new", "old"])
        self.assertEqual(total, 3)

        jobs, total = manager.get_job_statuses_page(limit=1, offset=1)
        self.assertEqual([j.id for j in jobs], ["new"])
        self.assertEqual(total, 3)

        jobs, total = manager.get_job_statuses_page(
            state=InternalTestJobState.COMPLETED
        )
        self.assertEqual([j.id for j in jobs], ["old"])
        self.assertEqual(total, 1)
        self.assertEqual(
            [j.id for j in manager.get_job_statuses()], ["running", "new", "old"]
        )

    def test_interrupted_benchmark_and_sub_job_and_runs_failed(self):
        _store(JobType.BENCHMARK, _job("bench", 1, InternalTestJobState.RUNNING))
        _store(
            JobType.PERFORMANCE,
            InternalPerformanceJobStatus(
                id="perf",
                request={},
                state=InternalTestJobState.RUNNING,
                start_time=2,
            ),
        )
        asyncio.run(_insert_running_runs())
        assert database.async_session_maker is not None

        asyncio.run(reconcile_interrupted_jobs(database.async_session_maker))

        benchmark_job = self._restart().get_job_status("bench")
        performance_job = TestsManager().get_job_status("perf")
        for job in (benchmark_job, performance_job):
            assert job is not None
            self.assertEqual(job.state, InternalTestJobState.FAILED)
            self.assertEqual(job.details, [INTERRUPTED_DETAIL])
        self.assertEqual(asyncio.run(_run_statuses()), ["failed"] * 3)


if __name__ == "__main__":
    unittest.main()

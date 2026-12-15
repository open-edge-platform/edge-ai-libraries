# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Job lifecycle of OptimizerManager (submit, cancel, shutdown, worker I/O) with a fake worker process."""

import json
import logging
import subprocess
import types

import pytest

from api.schema import OptimizeRequest
from core import optimizer_manager
from core.optimizer_manager import (
    OptimizerBusyError,
    OptimizerJob,
    OptimizerManager,
    OptimizerPreprocessError,
    OptimizerState,
    preprocess_pipeline,
)

PIPELINE = "videotestsrc ! gvafpscounter ! fakesink"


class FakeStdin:
    def __init__(self):
        self.lines = []

    def write(self, text):
        self.lines.append(text)

    def flush(self):
        pass


class BrokenStdin(FakeStdin):
    def write(self, text):
        raise BrokenPipeError("worker gone")


class FakeProcess:
    """Stands in for the optimizer_worker subprocess. returncode None means still running."""

    def __init__(self, stdout_lines=(), stderr_lines=(), exit_code=0, hang=False, stdin=None):
        self.stdin = stdin if stdin is not None else FakeStdin()
        self.stdout = iter(stdout_lines)
        self.stderr = iter(stderr_lines)
        self.returncode = None
        self.exit_code = exit_code
        self.hang = hang
        self.killed = False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if self.hang and not self.killed:
            raise subprocess.TimeoutExpired("optimizer_worker", timeout)
        if self.returncode is None:
            self.returncode = self.exit_code
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9

    def sent(self):
        return [json.loads(line) for line in self.stdin.lines]


class FakeTimer:
    instances = []

    def __init__(self, interval, function, args=None, kwargs=None):
        self.interval = interval
        self.function = function
        self.args = args or ()
        self.daemon = False
        self.started = False
        FakeTimer.instances.append(self)

    def start(self):
        self.started = True

    def fire(self):
        self.function(*self.args)


@pytest.fixture
def timers(monkeypatch):
    FakeTimer.instances = []
    monkeypatch.setattr(optimizer_manager.threading, "Timer", FakeTimer)
    return FakeTimer.instances


@pytest.fixture
def manager():
    return OptimizerManager()


@pytest.fixture
def no_reader_threads(monkeypatch):
    """Submit starts reader threads; replace their bodies so tests drive the readers directly."""
    monkeypatch.setattr(OptimizerManager, "_read_events", lambda self, job: None)
    monkeypatch.setattr(OptimizerManager, "_read_stderr", lambda self, job: None)


def _settings(**overrides):
    return OptimizeRequest(pipeline=PIPELINE, **overrides).model_dump()


def _running_job(manager, process=None, **settings):
    job = OptimizerJob(job_id="job-1", settings=_settings(**settings))
    job.process = process
    manager._jobs[job.job_id] = job
    manager._active_job_id = job.job_id
    return job


class TestSubmit:

    def test_starts_worker_and_sends_start_command(self, manager, monkeypatch, no_reader_threads):
        process = FakeProcess()
        monkeypatch.setattr(optimizer_manager.subprocess, "Popen", lambda *a, **k: process)
        settings = _settings(search_duration=20)

        job_id = manager.submit(settings)

        job = manager.get(job_id)
        assert job.state == OptimizerState.RUNNING
        assert job.process is process
        assert process.sent() == [{"cmd": "start", "job_id": job_id, **settings}]
        assert manager._active_job_id == job_id

    def test_second_submit_while_running_is_busy(self, manager, monkeypatch, no_reader_threads):
        monkeypatch.setattr(optimizer_manager.subprocess, "Popen", lambda *a, **k: FakeProcess())
        manager.submit(_settings())

        with pytest.raises(OptimizerBusyError):
            manager.submit(_settings())

    def test_worker_launch_failure_ends_job_in_error(self, manager, monkeypatch):
        def fail(*args, **kwargs):
            raise OSError("no such file")

        monkeypatch.setattr(optimizer_manager.subprocess, "Popen", fail)

        job = manager.get(manager.submit(_settings()))

        assert job.state == OptimizerState.ERROR
        assert "failed to launch optimizer worker" in job.message
        assert manager._active_job_id is None

    def test_start_command_failure_ends_job_and_kills_worker(self, manager, monkeypatch):
        process = FakeProcess(stdin=BrokenStdin())
        monkeypatch.setattr(optimizer_manager.subprocess, "Popen", lambda *a, **k: process)

        job = manager.get(manager.submit(_settings()))

        assert job.state == OptimizerState.ERROR
        assert "failed to send start command" in job.message
        assert process.killed
        assert manager._active_job_id is None

    def test_submit_after_shutdown_is_rejected(self, manager):
        manager._shutting_down.set()

        with pytest.raises(RuntimeError, match="shutting down"):
            manager.submit(_settings())

    def test_jobs_are_listed(self, manager, monkeypatch, no_reader_threads):
        monkeypatch.setattr(optimizer_manager.subprocess, "Popen", lambda *a, **k: FakeProcess())
        job_id = manager.submit(_settings())

        assert [job.job_id for job in manager.list_jobs()] == [job_id]
        assert manager.get("unknown") is None


class TestCancel:

    def test_unknown_job_returns_false(self, manager):
        assert manager.cancel("unknown") is False

    def test_finished_job_returns_false(self, manager):
        job = _running_job(manager)
        manager._finish(job, OptimizerState.COMPLETED)

        assert manager.cancel(job.job_id) is False

    def test_sends_cancel_and_schedules_kill_timer(self, manager, timers):
        process = FakeProcess()
        job = _running_job(manager, process, sample_duration=20)

        assert manager.cancel(job.job_id) is True

        assert job.cancel_requested
        assert process.sent() == [{"cmd": "cancel", "job_id": job.job_id}]
        assert timers[0].started and timers[0].daemon
        assert timers[0].interval == 60  # three sample durations beats the 30 s minimum

    def test_grace_period_has_a_minimum(self, manager, timers):
        job = _running_job(manager, FakeProcess(), sample_duration=1)

        manager.cancel(job.job_id)

        assert timers[0].interval == 30

    def test_repeated_cancel_is_accepted_without_resending(self, manager, timers):
        process = FakeProcess()
        job = _running_job(manager, process)
        manager.cancel(job.job_id)

        assert manager.cancel(job.job_id) is True

        assert len(process.sent()) == 1
        assert len(timers) == 1

    def test_kill_timer_kills_worker_that_ignores_cancel(self, manager, timers):
        process = FakeProcess()
        job = _running_job(manager, process)
        manager.cancel(job.job_id)

        timers[0].fire()

        assert process.killed

    def test_kill_timer_leaves_finished_job_alone(self, manager, timers):
        process = FakeProcess()
        job = _running_job(manager, process)
        manager.cancel(job.job_id)
        manager._finish(job, OptimizerState.CANCELLED, "cancelled")

        timers[0].fire()

        assert not process.killed


class TestShutdown:

    def test_without_active_job_only_blocks_new_submissions(self, manager):
        manager.shutdown()

        assert manager._shutting_down.is_set()

    def test_cancels_active_job_and_waits_for_worker(self, manager, timers):
        process = FakeProcess()
        job = _running_job(manager, process)

        manager.shutdown()

        assert job.cancel_requested
        assert process.sent() == [{"cmd": "cancel", "job_id": job.job_id}]
        assert not process.killed

    def test_kills_worker_that_does_not_stop_in_time(self, manager, timers):
        process = FakeProcess(hang=True)
        _running_job(manager, process)

        manager.shutdown()

        assert process.killed

    def test_job_without_process_returns_immediately(self, manager, timers):
        job = _running_job(manager, process=None)

        manager.shutdown()

        assert job.cancel_requested


class TestSend:

    def test_fails_without_a_process(self, manager):
        job = _running_job(manager, process=None)

        assert manager._send(job, {"cmd": "x"}) is False

    def test_fails_when_worker_has_exited(self, manager):
        process = FakeProcess()
        process.returncode = 1
        job = _running_job(manager, process)

        assert manager._send(job, {"cmd": "x"}) is False

    def test_fails_on_broken_pipe(self, manager):
        job = _running_job(manager, FakeProcess(stdin=BrokenStdin()))

        assert manager._send(job, {"cmd": "x"}) is False

    def test_writes_one_json_line(self, manager):
        process = FakeProcess()
        job = _running_job(manager, process)

        assert manager._send(job, {"cmd": "x"}) is True
        assert process.stdin.lines == ['{"cmd": "x"}\n']


class TestReadEvents:

    def test_applies_worker_events_until_finished(self, manager):
        finished = {"event": "finished", "cancelled": False, "candidates_evaluated": 1,
                    "best": {"pipeline": "cand-1", "metrics": {"fps": 2.0}}}
        process = FakeProcess(stdout_lines=[
            json.dumps({"event": "baseline", "pipeline": "base", "metrics": {"fps": 1.0}}) + "\n",
            "\n",
            json.dumps(finished) + "\n",
        ])
        job = _running_job(manager, process)

        manager._read_events(job)

        assert job.state == OptimizerState.COMPLETED
        assert job.baseline["metrics"]["fps"] == 1.0
        assert job.best["metrics"]["fps"] == 2.0

    def test_non_json_output_is_logged_and_skipped(self, manager, caplog):
        process = FakeProcess(stdout_lines=[
            "warming up\n",
            json.dumps({"event": "finished", "cancelled": False}) + "\n",
        ])
        job = _running_job(manager, process)

        with caplog.at_level(logging.INFO, logger="core.optimizer_manager"):
            manager._read_events(job)

        assert "warming up" in caplog.text
        assert job.state == OptimizerState.COMPLETED

    def test_unexpected_worker_exit_is_an_error(self, manager):
        job = _running_job(manager, FakeProcess(exit_code=3))

        manager._read_events(job)

        assert job.state == OptimizerState.ERROR
        assert "exit code 3" in job.message
        assert manager._active_job_id is None

    def test_worker_exit_after_cancel_is_cancelled(self, manager):
        job = _running_job(manager, FakeProcess(exit_code=-9))
        job.cancel_requested = True

        manager._read_events(job)

        assert job.state == OptimizerState.CANCELLED

    def test_worker_exit_after_finish_keeps_final_state(self, manager):
        process = FakeProcess(stdout_lines=[json.dumps({"event": "finished", "cancelled": False}) + "\n"], exit_code=1)
        job = _running_job(manager, process)

        manager._read_events(job)

        assert job.state == OptimizerState.COMPLETED

    def test_stderr_lines_are_logged(self, manager, caplog):
        job = _running_job(manager, FakeProcess(stderr_lines=["gst warning\n", "\n"]))

        with caplog.at_level(logging.INFO, logger="core.optimizer_manager"):
            manager._read_stderr(job)

        assert "gst warning" in caplog.text


class TestFinish:

    def test_final_state_is_not_overwritten(self, manager):
        job = _running_job(manager)
        manager._finish(job, OptimizerState.COMPLETED)

        manager._finish(job, OptimizerState.ERROR, "late failure")

        assert job.state == OptimizerState.COMPLETED
        assert job.message == ""

    def test_records_end_time_and_frees_slot(self, manager):
        job = _running_job(manager)

        manager._finish(job, OptimizerState.ERROR, "boom")

        assert job.end_time is not None
        assert manager._active_job_id is None


class TestPreprocessErrors:

    @staticmethod
    def _run_returning(monkeypatch, stdout="", stderr=""):
        completed = types.SimpleNamespace(stdout=stdout, stderr=stderr)
        monkeypatch.setattr(optimizer_manager.subprocess, "run", lambda *a, **k: completed)

    def test_timeout(self, monkeypatch):
        def timeout(*args, **kwargs):
            raise subprocess.TimeoutExpired("optimizer_worker", 30)

        monkeypatch.setattr(optimizer_manager.subprocess, "run", timeout)

        with pytest.raises(OptimizerPreprocessError, match="timed out"):
            preprocess_pipeline("x")

    def test_launch_failure(self, monkeypatch):
        def fail(*args, **kwargs):
            raise OSError("exec failed")

        monkeypatch.setattr(optimizer_manager.subprocess, "run", fail)

        with pytest.raises(OptimizerPreprocessError, match="failed to launch"):
            preprocess_pipeline("x")

    def test_no_output_reports_stderr(self, monkeypatch):
        self._run_returning(monkeypatch, stderr="import failed\n")

        with pytest.raises(OptimizerPreprocessError, match="import failed"):
            preprocess_pipeline("x")

    def test_no_output_and_no_stderr(self, monkeypatch):
        self._run_returning(monkeypatch)

        with pytest.raises(OptimizerPreprocessError, match="no output from optimizer worker"):
            preprocess_pipeline("x")

    def test_output_that_is_not_json(self, monkeypatch):
        self._run_returning(monkeypatch, stdout="garbage\n", stderr="traceback")

        with pytest.raises(OptimizerPreprocessError, match="traceback"):
            preprocess_pipeline("x")

    def test_payload_without_processed_pipeline(self, monkeypatch):
        self._run_returning(monkeypatch, stdout="{}\n")

        with pytest.raises(OptimizerPreprocessError, match="no processed_pipeline"):
            preprocess_pipeline("x")

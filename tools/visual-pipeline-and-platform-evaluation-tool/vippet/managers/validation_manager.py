import logging
import threading
import time
import uuid
from typing import cast

from internal_types import (
    InternalPipelineValidation,
    InternalValidationJob,
    InternalValidationJobState,
    InternalValidationJobStatus,
    InternalValidationJobSummary,
)
from dlsps2_runner import Dlsps2PipelineRunner
from job_codec import decode, encode
from job_store import JobStore, JobType, merge_page
from managers.execution_coordinator import (
    ExecutionCoordinator,
    ExecutionLease,
    PIPELINE_EXECUTION_GROUP,
)

logger = logging.getLogger("validation_manager")


class ValidationManager:
    """
    Thread-safe singleton that manages validation jobs, run on DLSPS 2.0.

    Implements singleton pattern using __new__ with double-checked locking.
    Create instances with ValidationManager() to get the shared singleton instance.

    Responsibilities:

    * create and track :class:`InternalValidationJob` instances,
    * run validations asynchronously in background threads,
    * use :class:`Dlsps2PipelineRunner` in validation mode to execute pipelines,
    * expose job status and summaries in a thread-safe manner,
    * store jobs in the database; only unfinished ones are kept in memory.

    All internal state uses Graph objects and internal types from internal_types.
    Conversion to API types happens in the route layer.
    """

    _instance: "ValidationManager | None" = None
    _lock = threading.Lock()

    def __new__(cls) -> "ValidationManager":
        if cls._instance is None:
            with cls._lock:
                # Double-checked locking
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self) -> None:
        # Protect against multiple initialization
        if hasattr(self, "_initialized"):
            return
        self._initialized = True

        # Jobs not yet stored as finished, keyed by job id
        self.jobs: dict[str, InternalValidationJob] = {}
        # Shared lock protecting access to ``jobs``
        self._jobs_lock = threading.Lock()
        self.logger = logging.getLogger("ValidationManager")
        self._job_store = JobStore()

    @staticmethod
    def _generate_job_id() -> str:
        """
        Generate a unique job ID using UUID.

        A dedicated helper makes it trivial to stub in tests.
        """
        return uuid.uuid1().hex

    def run_validation(self, validation_request: InternalPipelineValidation) -> str:
        """
        Start a validation job in the background and return its job id.

        The method:

        * validates the RTSP URLs of rtspsrc nodes,
        * converts the internal Graph to a pipeline description string,
        * extracts and validates runtime parameters (e.g. ``max-runtime``),
        * creates a new :class:`InternalValidationJob` with RUNNING state,
        * spawns a background thread that executes the pipeline via
          :class:`Dlsps2PipelineRunner` in validation mode.

        Args:
            validation_request: Internal validation request with Graph object
                and optional parameters.

        Returns:
            Job identifier string.

        Raises
        ------
        ValueError
            If user-provided parameters are invalid (e.g. ``max-runtime``
            is less than 1) or an rtspsrc node has an invalid location.

        Uses ``asyncio.run`` to store the job, so it must not be called from a
        running event loop. The same applies to the other public methods.
        """
        validation_request.pipeline_graph.validate_rtsp_sources()

        # Get pipeline description from internal Graph
        pipeline_description = (
            validation_request.pipeline_graph.to_pipeline_description()
        )

        params = validation_request.parameters or {}
        max_runtime = params.get("max-runtime", 10)

        # Max runtime must be a positive integer for validation mode
        try:
            max_runtime = int(max_runtime)
        except (TypeError, ValueError):
            raise ValueError("Parameter 'max-runtime' must be an integer.")

        if max_runtime < 1:
            raise ValueError(
                "Parameter 'max-runtime' must be greater than or equal to 1."
            )

        # Hard timeout is max-runtime + 60 seconds
        hard_timeout = max_runtime + 60

        job_id = self._generate_job_id()
        execution_lease = ExecutionCoordinator().acquire(
            job_id=job_id,
            job_kind="validation",
            groups=[PIPELINE_EXECUTION_GROUP],
        )

        stored = False
        try:
            job = InternalValidationJob(
                id=job_id,
                request=validation_request,
                state=InternalValidationJobState.RUNNING,
                start_time=int(time.time() * 1000),  # milliseconds
                pipeline_description=pipeline_description,
            )

            with self._jobs_lock:
                self.jobs[job_id] = job
            self._save_job(job)
            stored = True

            self.logger.info(
                "Validation started for job %s with max-runtime=%s, hard-timeout=%s",
                job_id,
                max_runtime,
                hard_timeout,
            )

            thread = threading.Thread(
                target=self._execute_validation,
                args=(
                    job_id,
                    pipeline_description,
                    max_runtime,
                    hard_timeout,
                    execution_lease,
                ),
                daemon=True,
            )
            thread.start()
        except Exception as e:
            if stored:
                self._update_job_error(job_id, str(e))
                self._persist_finished_job(job_id)
            else:
                with self._jobs_lock:
                    self.jobs.pop(job_id, None)
            ExecutionCoordinator().release(execution_lease)
            raise

        return job_id

    def _execute_validation(
        self,
        job_id: str,
        pipeline_description: str,
        max_runtime: int,
        hard_timeout: int,
        execution_lease: ExecutionLease | None = None,
    ) -> None:
        """
        Execute the validation process in a background thread.

        The method uses :class:`Dlsps2PipelineRunner` in validation mode and updates
        the corresponding :class:`InternalValidationJob` accordingly.

        Validity is determined by exit_code == 0 and no errors found in stderr.

        The details list is cleared when transitioning to a new state, then
        new entries for that state are appended.
        """
        try:
            # Create the pipeline runner in validation mode. `job_id` is
            # forwarded for API consistency with performance and density
            # paths, even though validation mode never pushes FPS metrics.
            runner = Dlsps2PipelineRunner(
                mode="validation",
                max_runtime=max_runtime,
                hard_timeout=hard_timeout,
                job_id=job_id,
            )

            # Run pipeline validation
            result = runner.run(pipeline_description)

            # Pipeline is valid only if exit code is 0 and no errors found
            is_valid = result.exit_code == 0 and len(result.stderr) == 0

            with self._jobs_lock:
                job = self.jobs.get(job_id)
                if job is None:
                    # Job might have been pruned in a future extension;
                    # nothing more to do here.
                    return

                job.end_time = int(time.time() * 1000)
                job.is_valid = is_valid

                if is_valid:
                    job.state = InternalValidationJobState.COMPLETED
                    job.details = ["Pipeline is valid"]
                    self.logger.info(
                        "Validation job %s completed: exit_code=%d, pipeline is valid",
                        job_id,
                        result.exit_code,
                    )
                else:
                    job.state = InternalValidationJobState.FAILED
                    job.details = []
                    if result.stderr:
                        for error in result.stderr:
                            job.details.append(f"Pipeline validation failed: {error}")
                    else:
                        job.details.append(
                            f"Pipeline validation failed with exit_code={result.exit_code}"
                        )
                    self.logger.error(
                        "Validation job %s failed: exit_code=%d, errors=%s",
                        job_id,
                        result.exit_code,
                        result.stderr,
                    )

        except Exception as e:
            # Any unexpected exception is treated as a FAILED state
            self._update_job_error(job_id, str(e))
        finally:
            self._persist_finished_job(job_id)
            if execution_lease is not None:
                ExecutionCoordinator().release(execution_lease)

    def _save_job(self, job: InternalValidationJob) -> None:
        with self._jobs_lock:
            payload = cast(dict, encode(job))
        self._job_store.save(
            JobType.VALIDATION,
            job.id,
            payload["state"],
            payload["start_time"],
            payload["end_time"],
            payload,
        )

    def _persist_finished_job(self, job_id: str) -> None:
        """Store a finished job and drop it from memory.

        A job that cannot be stored stays in memory, so it can still be read.
        """
        with self._jobs_lock:
            job = self.jobs.get(job_id)
        if job is None:
            return

        try:
            self._save_job(job)
        except Exception:
            self.logger.exception("Failed to store finished job %s", job_id)
            return

        with self._jobs_lock:
            self.jobs.pop(job_id, None)

    def _update_job_error(self, job_id: str, error_message: str) -> None:
        """
        Mark the job as failed, clear the details list, and append the failure message.

        The details list is cleared when transitioning to FAILED state,
        then the new failure message is appended.

        Used for unexpected exceptions in the manager itself.
        """
        with self._jobs_lock:
            job = self.jobs.get(job_id)
            if job is not None:
                job.state = InternalValidationJobState.FAILED
                job.details = [error_message]
                job.end_time = int(time.time() * 1000)
        self.logger.error("Validation job %s failed: %s", job_id, error_message)

    def _build_job_status(
        self, job: InternalValidationJob
    ) -> InternalValidationJobStatus:
        """
        Build an :class:`InternalValidationJobStatus` from the internal job object.

        Centralising this mapping ensures consistency between status
        queries for single jobs and for the list-all endpoint.
        """
        current_time = int(time.time() * 1000)
        elapsed_time = (
            job.end_time - job.start_time
            if job.end_time is not None
            else current_time - job.start_time
        )
        return InternalValidationJobStatus(
            id=job.id,
            start_time=job.start_time,
            elapsed_time=elapsed_time,
            state=job.state,
            details=list(job.details),
            is_valid=job.is_valid,
        )

    def get_all_job_statuses(self) -> list[InternalValidationJobStatus]:
        """
        Return statuses for all known validation jobs.

        Unfinished jobs come first, then stored ones, each newest first.
        """
        statuses, _ = self.get_job_statuses_page()
        self.logger.debug("Current validation job statuses: %s", statuses)
        return statuses

    def get_job_statuses_page(
        self,
        *,
        limit: int | None = None,
        offset: int = 0,
        state: InternalValidationJobState | None = None,
    ) -> tuple[list[InternalValidationJobStatus], int]:
        """
        Return one page of job statuses and the number of matching jobs.

        Args:
            limit: Maximum number of jobs, or None for all.
            offset: Number of matching jobs to skip.
            state: Only jobs in this state, or None for any state.

        Returns:
            tuple[list, int]: Jobs held in memory followed by stored ones, each
            newest first, and the total number of matching jobs.
        """
        with self._jobs_lock:
            # Every job in memory is excluded from the stored page, not only the
            # matching ones: its stored row may be older and in another state.
            in_memory_ids = set(self.jobs)
            matching = [
                self._build_job_status(job)
                for job in sorted(
                    self.jobs.values(),
                    key=lambda job: (job.start_time, job.id),
                    reverse=True,
                )
                if state is None or job.state == state
            ]

        def stored_page(
            db_limit: int | None, db_offset: int, _: set[str]
        ) -> tuple[list[InternalValidationJobStatus], int]:
            payloads, total = self._job_store.page(
                JobType.VALIDATION,
                limit=db_limit,
                offset=db_offset,
                state=None if state is None else state.value,
                exclude_ids=in_memory_ids,
            )
            jobs = (decode(InternalValidationJob, p) for p in payloads)
            return [self._build_job_status(job) for job in jobs], total

        return merge_page(matching, stored_page, limit=limit, offset=offset)

    def _load_job(self, job_id: str) -> InternalValidationJob | None:
        payload = self._job_store.get(JobType.VALIDATION, job_id)
        if payload is None:
            return None
        return decode(InternalValidationJob, payload)

    def get_job_status(self, job_id: str) -> InternalValidationJobStatus | None:
        """
        Return the status for a single validation job.

        ``None`` is returned when the job id is unknown.
        """
        with self._jobs_lock:
            job = self.jobs.get(job_id)
            status = None if job is None else self._build_job_status(job)
        if status is None:
            job = self._load_job(job_id)
            if job is None:
                return None
            status = self._build_job_status(job)
        self.logger.debug("Validation job status for %s: %s", job_id, status)
        return status

    def get_job_summary(self, job_id: str) -> InternalValidationJobSummary | None:
        """
        Return a short summary for a single validation job.

        The summary contains only the job id and the original
        validation request as internal type.
        """
        with self._jobs_lock:
            job = self.jobs.get(job_id)
        if job is None:
            job = self._load_job(job_id)
        if job is None:
            return None

        summary = InternalValidationJobSummary(
            id=job.id,
            request=job.request,
        )
        self.logger.debug("Validation job summary for %s: %s", job_id, summary)
        return summary

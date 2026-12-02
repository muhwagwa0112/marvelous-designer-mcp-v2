from __future__ import annotations

import time
import uuid
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .atomic import atomic_write_json, read_json
from .config import JOBS_DIR
from .lock import InterProcessLock
from .models import JobRecord, utc_now
from .response_projection import job_version, public_job_status, validate_projection

if TYPE_CHECKING:
    from .ipc import DispatcherClient

TERMINAL = {"completed", "failed", "cancelled", "unknown_outcome", "input_required", "interrupted"}


class JobStore:
    def __init__(self, directory: Path = JOBS_DIR) -> None:
        self.directory = Path(directory)

    def _path(self, job_id: str) -> Path:
        if not job_id or any(char not in "0123456789abcdef-" for char in job_id.lower()):
            raise ValueError("Invalid job id")
        return self.directory / f"{job_id}.json"

    def _lock(self, job_id: str) -> InterProcessLock:
        self._path(job_id)
        return InterProcessLock(f"job-{job_id}", directory=self.directory / "locks")

    def _write(self, job: JobRecord) -> None:
        job.updated_at = utc_now()
        atomic_write_json(self._path(job.id), job.model_dump(mode="json"))

    def create(self, capability_id: str) -> JobRecord:
        job = JobRecord(id=str(uuid.uuid4()), capability_id=capability_id, status="queued")
        self.put(job)
        return job

    def get(self, job_id: str) -> JobRecord:
        value = read_json(self._path(job_id))
        if not value:
            raise LookupError(f"Unknown job: {job_id}")
        # Older external callback records retain the workflow identity after cancellation.
        if "observing_external" not in value and value["status"] == "cancel_requested":
            value["observing_external"] = value["capability_id"] in {
                "workflow.rest_callback_request",
                "workflow.rest_callback_multi_request",
            }
        return JobRecord.model_validate(value)

    def public_status(
        self,
        job_id: str,
        wait_ms: int = 0,
        after_version: str | None = None,
        detail: str = "summary",
        fields: list[str] | None = None,
    ) -> dict[str, Any]:
        """Wait for a stored change only; never dispatch or reconcile native work.

        With no cursor, wait for the next change or terminal state. The bounded
        wait holds no job lock, so worker writes and cancellation can proceed.
        """
        validate_projection(detail, fields)
        if type(wait_ms) is not int or not 0 <= wait_ms <= 30_000:
            raise ValueError("wait_ms must be an integer between 0 and 30000")
        deadline = time.monotonic() + wait_ms / 1000
        job = self.get(job_id)
        value = job.model_dump(mode="json")
        baseline = after_version if after_version is not None else job_version(value)
        while wait_ms and job.status not in TERMINAL and job_version(value) == baseline:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(0.1, remaining))
            job = self.get(job_id)
            value = job.model_dump(mode="json")
        return public_job_status(value, after_version=after_version, detail=detail, fields=fields)

    def put(self, job: JobRecord) -> None:
        with self._lock(job.id):
            current = read_json(self._path(job.id))
            if current:
                if current["status"] in TERMINAL:
                    return  # A stale worker must not resurrect a terminal job.
                job.observing_external = (
                    job.status == "waiting_external"
                    or current["status"] == "waiting_external"
                    or bool(current.get("observing_external"))
                )
                job.cancel_requested = job.cancel_requested or bool(current.get("cancel_requested"))
                if job.cancel_requested and job.status not in TERMINAL:
                    job.status = "cancel_requested"
            self._write(job)

    def start(self, job_id: str) -> bool:
        with self._lock(job_id):
            job = self.get(job_id)
            if job.cancel_requested or job.status != "queued":
                return False
            job.status = "running"
            self._write(job)
            return True

    def begin(self, job_id: str) -> bool:
        """start() for executor workers: a failure to record the start must not leave the
        job queued forever, because exceptions raised in executor workers go unobserved."""
        try:
            return self.start(job_id)
        except Exception as error:
            with suppress(Exception):  # nothing else can observe a worker-side failure
                self.complete(
                    job_id,
                    {
                        "status": "error",
                        "effect_state": "none",
                        "reason_code": "JOB_START_NOT_RECORDED",
                        "error": f"{type(error).__name__}: {error}",
                    },
                )
            return False

    def complete(self, job_id: str, result: dict[str, Any]) -> JobRecord:
        with self._lock(job_id):
            job = self.get(job_id)
            if job.status in TERMINAL:
                return job
            from .shared.workflow_results import project_workflow_result

            if job.capability_id.startswith("workflow."):
                result = project_workflow_result(job.capability_id[9:], result)
            status = result.get("status")
            job.status = {
                "ok": "completed",
                "unknown_outcome": "unknown_outcome",
                "input_required": "input_required",
                "cancelled": "cancelled",
                "interrupted": "interrupted",
            }.get(status, "failed")
            # Cancellation is a parent decision; preserve the native receipt and
            # applied prefix while never resurrecting a cancelled parent on success.
            if job.cancel_requested and not job.observing_external and status != "unknown_outcome":
                job.status = "cancelled"
            if status == "ok" and result.get("phase") in {"partial", "partial_progress"}:
                job.status = "cancelled" if job.cancel_requested else "interrupted"
            job.result = result
            native = result.get("native_result")
            request_id = result.get("request_id") or (
                native.get("request_id") if isinstance(native, dict) else None
            )
            if request_id:
                job.request_id = request_id
            self._write(job)
            return job

    def reconcile(self, job_id: str, dispatcher: DispatcherClient) -> JobRecord:
        """Settle a timed-out job only from its authenticated, correlated late response.

        This never invokes native work and never resumes a partially completed workflow.
        A late simulation chunk can advance its count but never restart remaining work.
        """
        with self._lock(job_id):
            job = self.get(job_id)
            if job.status != "unknown_outcome":
                return job
            request_id = job.request_id or (job.result or {}).get("request_id")
            if not request_id:
                return job
            native = (job.result or {}).get("native_result")
            if job.capability_id == "workflow.simulation_chunks" and not (
                isinstance(native, dict) and native.get("request_id")
            ):
                return job  # The uncertain chunk has no correlated dispatch to observe.
            result = dispatcher.observe(request_id)
            if (
                not result.get("authenticated_response")
                or result.get("transport_state") != "responded"
            ):
                return job
            if result.get("request_id") != request_id:
                raise ValueError("Late response request does not match the job")
            from .shared.workflow_results import project_workflow_result

            capability = str(result.get("capability_id", ""))
            if capability.startswith("workflow."):
                result = project_workflow_result(capability[9:], result)
            if job.capability_id == "workflow.simulation_chunks":
                progress = dict(job.result or {})
                native = progress.get("native_result") or {}
                if native.get("request_id") != request_id or native.get(
                    "capability_id"
                ) != result.get("capability_id"):
                    raise ValueError("Late response does not match the pending simulation dispatch")
                pending = progress.get("pending_chunk_steps", 0)
                completed = progress.get("completed_steps", 0)
                requested = progress.get("requested_steps", 0)
                if any(
                    type(value) is not int or value < 0 for value in (pending, completed, requested)
                ):
                    raise ValueError("Invalid simulation step accounting")
                if completed + pending > requested:
                    raise ValueError("Pending simulation chunk exceeds requested steps")
                value = result.get("result")
                credited = 0
                if result.get("capability_id") == "api.utility_api.Simulate":
                    confirmed = result.get("status") == "ok" and value is True
                    credited = pending if confirmed else 0
                elif result.get("capability_id") == "workflow.simulate_for":
                    # A time-budgeted slice reports how many of the pending steps it ran.
                    done = value.get("steps_done") if isinstance(value, dict) else None
                    if result.get("status") == "ok" and (
                        type(done) is not int or not 0 <= done <= pending
                    ):
                        raise ValueError("Invalid late simulation slice step count")
                    confirmed = (
                        result.get("status") == "ok"
                        and isinstance(value, dict)
                        and value.get("ok") is True
                        and done > 0
                    )
                    credited = done if result.get("status") == "ok" else 0
                else:
                    confirmed = False
                completed += credited
                progress["native_result"] = result
                if "viewport_refresh" in result:
                    progress["viewport_refresh"] = result["viewport_refresh"]
                progress["completed_steps"] = completed
                progress["remaining_steps"] = requested - completed
                progress["late_response_observed"] = True
                if result.get("status") == "unknown_outcome":
                    job.status = "unknown_outcome"
                else:
                    progress["pending_chunk_steps"] = 0
                    job.status = (
                        "cancelled"
                        if job.cancel_requested
                        else "completed"
                        if (confirmed or credited) and completed == requested
                        else "interrupted"
                    )
                    if job.cancel_requested:
                        job.status = "cancelled"
                progress["status"] = "ok" if job.status == "completed" else job.status
                effect = result.get("effect_state", "unknown")
                progress["effect_state"] = (
                    "applied"
                    if job.status == "completed"
                    else "partial"
                    if confirmed or credited or (completed and effect == "none")
                    else effect
                )
                job.result = progress
                self._write(job)
                return job
            if result.get("capability_id") != job.capability_id:
                raise ValueError("Late response capability does not match the job")
            job.status = {
                "ok": "completed",
                "unknown_outcome": "unknown_outcome",
                "input_required": "input_required",
            }.get(result.get("status"), "failed")
            if job.cancel_requested and result.get("status") != "unknown_outcome":
                job.status = "cancelled"
            job.request_id = request_id
            job.result = result
            self._write(job)
            return job

    def cancel(self, job_id: str) -> JobRecord:
        with self._lock(job_id):
            job = self.get(job_id)
            if job.status in TERMINAL:
                raise ValueError(f"Job is already terminal: {job.status}")
            job.observing_external |= job.status == "waiting_external"
            job.cancel_requested = True
            job.status = "cancelled" if job.status == "queued" else "cancel_requested"
            self._write(job)
            return job

    def list(self) -> list[dict[str, Any]]:
        return [
            value
            for path in sorted(self.directory.glob("*.json"))
            if isinstance(value := read_json(path), dict)
        ]

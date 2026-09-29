from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from .atomic import atomic_write_json, read_json
from .config import JOBS_DIR
from .lock import InterProcessLock
from .models import JobRecord, utc_now

TERMINAL = {"completed", "failed", "cancelled", "unknown_outcome", "input_required"}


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
        return JobRecord.model_validate(value)

    def put(self, job: JobRecord) -> None:
        with self._lock(job.id):
            current = read_json(self._path(job.id))
            if current:
                if current["status"] in TERMINAL:
                    return  # A stale worker must not resurrect a terminal job.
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

    def complete(self, job_id: str, result: dict[str, Any]) -> JobRecord:
        with self._lock(job_id):
            job = self.get(job_id)
            if job.status in TERMINAL:
                return job
            status = result.get("status")
            job.status = {
                "ok": "completed",
                "unknown_outcome": "unknown_outcome",
                "input_required": "input_required",
            }.get(status, "failed")
            job.result = result
            self._write(job)
            return job

    def cancel(self, job_id: str) -> JobRecord:
        with self._lock(job_id):
            job = self.get(job_id)
            if job.status in TERMINAL:
                raise ValueError(f"Job is already terminal: {job.status}")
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

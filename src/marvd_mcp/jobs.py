from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from .atomic import atomic_write_json, read_json
from .config import JOBS_DIR, ensure_state_dirs
from .models import JobRecord, utc_now


class JobStore:
    def __init__(self, directory: Path = JOBS_DIR) -> None:
        self.directory = directory
        ensure_state_dirs()

    def _path(self, job_id: str) -> Path:
        if not job_id or any(char not in "0123456789abcdef-" for char in job_id.lower()):
            raise ValueError("Invalid job id")
        return self.directory / f"{job_id}.json"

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
        job.updated_at = utc_now()
        atomic_write_json(self._path(job.id), job.model_dump(mode="json"))

    def complete(self, job_id: str, result: dict[str, Any]) -> JobRecord:
        job = self.get(job_id)
        job.status = "completed" if result.get("status") == "ok" else "failed"
        job.result = result
        self.put(job)
        return job

    def cancel(self, job_id: str) -> JobRecord:
        job = self.get(job_id)
        if job.status in {"completed", "failed", "cancelled"}:
            raise ValueError(f"Job is already terminal: {job.status}")
        job.cancel_requested = True
        job.status = "cancel_requested" if job.status == "running" else "cancelled"
        self.put(job)
        return job

    def list(self) -> list[dict[str, Any]]:
        rows = []
        for path in sorted(self.directory.glob("*.json")):
            value = read_json(path)
            if isinstance(value, dict):
                rows.append(value)
        return rows

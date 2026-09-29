"""Immutable per-run evidence plus an atomically replaced latest projection (M00 D-M00.3).

Two files, two jobs. Every layer run writes its own evidence file under runs/<run_id>/ and that
file is never rewritten with different bytes. The projection file next to it is the *latest*
view: it is replaced atomically, and a new run_id starts a new view instead of merging the case
set of an older run into it. Merging old and new case sets was how a case that was never executed
in the current run kept its earlier pass.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .execution_evidence import ExecutionEvidence, case_summary

SCHEMA_VERSION = 2
PROJECTION_NAME = "LATEST_QUALIFICATION.json"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


class QualificationLedger:
    """Write run evidence, then republish the projection from the run's own records."""

    def __init__(
        self,
        *,
        root: str | Path,
        run_id: str,
        package_id: str,
        case_catalog: Sequence[Mapping[str, Any]] = (),
        projection_name: str = PROJECTION_NAME,
        source_tree: Mapping[str, Any] | None = None,
    ) -> None:
        self.root = Path(root)
        self.run_id = str(run_id)
        self.package_id = str(package_id)
        self.case_catalog = tuple(case_catalog)
        self.source_tree = dict(source_tree or {})
        self.projection_path = self.root / projection_name
        self.run_dir = self.root / "runs" / self.run_id

    # ------------------------------------------------------------------ run evidence
    def write_evidence(self, evidence: ExecutionEvidence, *, suffix: str = "") -> dict[str, Any]:
        """Persist one layer run immutably and return its path and digest.

        The file name carries a digest of the record, so several writes of one gate inside one run
        (a batch, then its merge, then a corrected re-measure) each keep their own immutable file
        while the projection shows the latest. An identical record reuses its file.
        """
        payload = {
            "schema_version": SCHEMA_VERSION,
            "package_id": self.package_id,
            "run_id": self.run_id,
            "recorded_at": _now(),
            "evidence": evidence.as_dict(),
        }
        body = json.dumps(evidence.as_dict(), indent=2, sort_keys=True, ensure_ascii=False)
        fingerprint = _sha256(body.encode("utf-8"))[:12]
        target = self.run_dir / (
            evidence.layer + (f"-{suffix}" if suffix else "") + f"-{fingerprint}.json"
        )
        data = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False).encode("utf-8")
        if target.is_file():
            # Same evidence written twice: reuse the immutable file rather than rewriting it.
            data = target.read_bytes()
        else:
            _write_atomic(target, data)
        return {"path": str(target), "sha256": _sha256(data), "bytes": len(data)}

    def record(self, evidence: ExecutionEvidence, *, suffix: str = "") -> dict[str, Any]:
        """Write the run evidence and republish the projection for this run."""
        written = self.write_evidence(evidence, suffix=suffix)
        projection = self._load_projection()
        gates = dict(projection.get("gates") or {})
        gates[evidence.layer] = {
            **evidence.as_dict(),
            "evidence_path": written["path"],
            "evidence_sha256": written["sha256"],
            "updated_at": _now(),
        }
        return self._publish(
            gates,
            replaced_run=projection.get("run_id"),
            replaced_sha=(
                _sha256(self.projection_path.read_bytes())
                if self.projection_path.is_file()
                else None
            ),
        )

    def _load_projection(self) -> dict[str, Any]:
        if not self.projection_path.is_file():
            return {
                "schema_version": SCHEMA_VERSION,
                "package_id": self.package_id,
                "run_id": self.run_id,
                "gates": {},
            }
        payload = json.loads(self.projection_path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or not isinstance(payload.get("gates"), dict):
            raise ValueError("PROJECTION_INVALID:" + str(self.projection_path))
        if payload.get("run_id") != self.run_id:
            # A new run starts a new view: archive the replaced projection, do not merge it.
            archive = (
                self.root
                / "runs"
                / str(payload.get("run_id") or "unknown-run")
                / "projection-at-replacement.json"
            )
            if not archive.is_file():
                _write_atomic(archive, self.projection_path.read_bytes())
            return {
                "schema_version": SCHEMA_VERSION,
                "package_id": self.package_id,
                "run_id": self.run_id,
                "gates": {},
            }
        return payload

    def _publish(
        self,
        gates: Mapping[str, Mapping[str, Any]],
        *,
        replaced_run: str | None,
        replaced_sha: str | None,
    ) -> dict[str, Any]:
        records = {name: self._evidence_from_record(row) for name, row in gates.items()}
        summary = (
            case_summary(records, self.case_catalog)
            if self.case_catalog
            else {
                "cases": {},
                "passed": [],
                "failed": [],
                "scoped": [],
                "passed_count": 0,
                "failed_count": 0,
                "scoped_count": 0,
                "not_run_count": 0,
                "qualification_complete": False,
            }
        )
        projection = {
            "schema_version": SCHEMA_VERSION,
            "package_id": self.package_id,
            "run_id": self.run_id,
            "updated_at": _now(),
            "gates": dict(gates),
            "tested_source_tree": dict(self.source_tree),
            "cases": summary["cases"],
            "summary": {
                key: summary[key]
                for key in (
                    "passed_count",
                    "failed_count",
                    "scoped_count",
                    "not_run_count",
                    "qualification_complete",
                )
            },
            "executed_layer_statuses": {name: row.get("status") for name, row in gates.items()},
            "replaced_run_id": replaced_run if replaced_run != self.run_id else None,
            "replaced_projection_sha256": (replaced_sha if replaced_run != self.run_id else None),
            "note": "Scoped outcomes are not passes; qualification_complete requires every "
            "required case to be executed and measured.",
        }
        _write_atomic(
            self.projection_path,
            json.dumps(projection, indent=2, sort_keys=True, ensure_ascii=False).encode("utf-8"),
        )
        return projection

    @staticmethod
    def _evidence_from_record(row: Mapping[str, Any]) -> ExecutionEvidence:
        return ExecutionEvidence(
            layer=str(row["layer"]),
            origin=str(row.get("origin") or "code_static"),
            executed=bool(row.get("executed")),
            returncode=row.get("returncode"),
            selection_complete=bool(row.get("selection_complete")),
            assertions=tuple(row.get("assertions") or ()),
            command=row.get("command"),
            case_ids=tuple(row.get("case_ids") or ()),
            run_id=row.get("run_id"),
            reason_code=row.get("reason_code"),
            note=row.get("note"),
            started_at=row.get("started_at"),
            finished_at=row.get("finished_at"),
        )

    # ------------------------------------------------------------------ read side
    def snapshot(self) -> dict[str, Any]:
        if not self.projection_path.is_file():
            raise ValueError("PROJECTION_MISSING:" + str(self.projection_path))
        return json.loads(self.projection_path.read_text(encoding="utf-8"))

    @staticmethod
    def strict_exit_code(snapshot: Mapping[str, Any]) -> int:
        """Nonzero while required cases are unfulfilled; report-only mode does not use this."""
        summary = snapshot.get("summary") or {}
        if summary.get("failed_count"):
            return 1
        return 0 if summary.get("qualification_complete") else 2

"""Fresh per-export staging and last-write completion publication."""

from __future__ import annotations

import os
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from ..presets.export_profiles import ExportError
from ..shared.codec import canonical_bytes, digest, loads
from .paths import InspectionLimits, checked_path, file_record, within

_DEFAULT_LIMITS = InspectionLimits()

STAGING_MARKER = "staging.json"
COMPLETION_MANIFEST = "completion.json"


@dataclass(frozen=True)
class StagingArea:
    path: Path
    export_id: str
    marker_digest: str


def create_staging_dir(output_root: Path, export_id: str, *, profile_digest: str) -> StagingArea:
    if str(UUID(export_id)) != export_id:
        raise ExportError("EXPORT_ID_INVALID")
    root = Path(os.path.abspath(output_root))
    checked_path(root, (root,))
    if not root.is_dir():
        raise ExportError("OUTPUT_ROOT_MISSING")
    directory = root / ("export-" + export_id)
    directory.mkdir(mode=0o700, exist_ok=False)  # never reopen or overwrite an older run
    marker = {
        "schema_version": 1,
        "export_id": export_id,
        "profile_sha256": profile_digest,
        "created_ns": time.time_ns(),
        "state": "incomplete",
    }
    with (directory / STAGING_MARKER).open("xb") as handle:
        handle.write(canonical_bytes(marker))
        handle.flush()
        os.fsync(handle.fileno())
    return StagingArea(directory, export_id, digest(marker))


def validate_staging(area: StagingArea) -> None:
    checked_path(area.path, (area.path.parent,))
    marker = checked_path(area.path / STAGING_MARKER, (area.path,))
    with marker.open("rb") as handle:
        raw = handle.read(65537)
    if len(raw) > 65536:
        raise ExportError("STAGING_MARKER_INVALID")
    value = loads(raw)
    if digest(value) != area.marker_digest or value.get("export_id") != area.export_id:
        raise ExportError("STAGING_MARKER_CHANGED")
    if (area.path / COMPLETION_MANIFEST).exists():
        raise ExportError("EXPORT_ALREADY_PUBLISHED")


def inventory(area: StagingArea, limits: InspectionLimits) -> list[Path]:
    paths = []
    pending = [area.path]
    entries = 0
    while pending:
        directory = pending.pop()
        with os.scandir(directory) as listing:
            for entry in listing:
                entries += 1
                if entries > limits.max_files:
                    raise ExportError("ARTIFACT_FILE_COUNT_LIMIT")
                path = checked_path(Path(entry.path), (area.path,))
                if path.is_dir():
                    pending.append(path)
                elif path != area.path / STAGING_MARKER:
                    if path.name == COMPLETION_MANIFEST:
                        raise ExportError("UNEXPECTED_COMPLETION_MANIFEST")
                    paths.append(path)
    return sorted(paths)


def publish_completion_manifest(
    area: StagingArea,
    verification: dict,
    *,
    metadata: dict,
    limits: InspectionLimits = _DEFAULT_LIMITS,
) -> Path:
    """Recheck every measured file, then exclusively publish one final manifest.

    The staging directory stays in place on success/failure. This is not an
    OS-level atomic publication of the entire multi-file bundle.
    """
    validate_staging(area)
    if (
        verification.get("complete") is not True
        or verification.get("staging") != str(area.path)
        or verification.get("export_id") != area.export_id
    ):
        raise ExportError("BUNDLE_NOT_VERIFIED")
    records = verification["files"]
    actual = {str(path) for path in inventory(area, limits)}
    expected = {r["path"] for r in records if within(Path(r["path"]), area.path)}
    if actual != expected:
        raise ExportError("ARTIFACT_INVENTORY_CHANGED")
    roots = (area.path, *(Path(root) for root in verification["approved_source_roots"]))
    for record in records:
        path = checked_path(Path(record["path"]), roots)
        current = file_record(path, limits)
        if any(current[key] != record[key] for key in ("bytes", "sha256", "mtime_ns")):
            raise ExportError("ARTIFACT_CHANGED_BEFORE_PUBLICATION")
    content = {
        "schema_version": 1,
        "complete": True,
        "export_id": area.export_id,
        "verification": verification,
        "metadata": metadata,
        "publication": "completion_manifest_last_write_not_bundle_atomic",
    }
    data = canonical_bytes(content)
    descriptor, temporary = tempfile.mkstemp(prefix=".export-completion-", dir=area.path.parent)
    target = area.path / COMPLETION_MANIFEST
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        # Exclusive link does not replace an existing completion record. The temp
        # lives outside staging so the manifest is the final staging-directory write.
        os.link(temporary, target)
    finally:
        os.unlink(temporary)
    return target

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid5

from ..shared.codec import digest


@dataclass(frozen=True)
class ObservedSnapshot:
    """Constructed by the runtime collector, never deserialized from a tool argument."""

    value: dict[str, Any]
    source: object


def collect_snapshot(
    *,
    document_id: str,
    instance: dict[str, Any],
    runtime_fingerprint: str,
    read: Callable[[str], Any],
    observed_at: str,
    source: object,
    level: str = "attributes",
    topology_epoch: int = 0,
) -> ObservedSnapshot:
    if level not in {"counts", "attributes", "topology", "geometry_3d"}:
        raise ValueError("Unknown observation level")
    namespace = UUID(document_id)
    snapshot = {
        "schema_version": 1,
        "document_id": document_id,
        "instance": deepcopy(instance),
        "runtime_fingerprint": runtime_fingerprint,
        "observed_at": observed_at,
        "provenance": "native_observation",
        "level": level,
        "topology_epoch": topology_epoch,
        "field_errors": {},
        "unknown_fields": [],
        "patterns": [],
        "fabrics": [],
        "colorway": None,
    }
    for kind in ("patterns", "fabrics"):
        rows = read("list_" + kind)
        if not isinstance(rows, list):
            raise ValueError("SNAPSHOT_INVALID: native rows must be arrays")
        seen = set()
        names = [row.get("name") for row in rows]
        for row in rows:
            index = row.get("index")
            if type(index) is not int or index < 0 or index in seen:
                raise ValueError("SNAPSHOT_INVALID: duplicate/invalid observed index")
            seen.add(index)
            observed = deepcopy(row)
            observed["ref"] = str(uuid5(namespace, f"{kind}:{topology_epoch}:{index}"))
            observed["observed_index"] = index
            observed["topology_epoch"] = topology_epoch
            observed["resolution"] = (
                "unresolved"
                if not isinstance(row.get("name"), str) or not row["name"].strip()
                else "ambiguous"
                if names.count(row.get("name")) > 1
                else "resolved"
            )
            observed.setdefault("field_errors", {})
            snapshot[kind].append(observed)
        snapshot[kind + "_count"] = len(rows)
    # Native topology and colorway layouts require version-specific adapters.
    # No invented native JSON fields or default current-colorway identity.
    snapshot["unknown_fields"].append("colorway")
    if level in {"topology", "geometry_3d"}:
        snapshot["field_errors"][level] = "OBSERVATION_ADAPTER_REQUIRED"
    return ObservedSnapshot(snapshot, source)


def resolve_ref(snapshot: dict[str, Any], reference: str, kind: str = "patterns") -> dict[str, Any]:
    matches = [row for row in snapshot.get(kind, []) if row.get("ref") == reference]
    if len(matches) != 1 or matches[0].get("resolution") != "resolved":
        raise ValueError("TARGET_AMBIGUOUS_OR_UNRESOLVED")
    row = matches[0]
    if row.get("topology_epoch") != snapshot.get("topology_epoch"):
        raise ValueError("TARGET_STALE")
    return deepcopy(row)


def invalidate_topology(snapshot: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(snapshot)
    result["topology_epoch"] += 1
    for kind in ("patterns", "fabrics"):
        for row in result.get(kind, []):
            row["resolution"] = "unresolved"
    result["field_errors"]["topology"] = "REINSPECTION_REQUIRED"
    return result


# ---------------------------------------------------------------------------------------------
# One semantic projection, one hash (M01 D-M01.1-3).
#
# The projection is an allowlist, not a blacklist: observation metadata (observed_at, evidence
# paths, latency, request UUIDs) and the expected_state block are not part of the meaning of a
# scene, so they cannot enter the hash. A projection that only skipped a couple of top-level keys
# is what let the seal of a fresh read differ from the seal of the identical next read.
SEMANTIC_SCHEMA_VERSION = 2
INSTANCE_FIELDS = ("pid", "process_created_at", "executable_identity", "plugin_session_nonce")
PATTERN_FIELDS = (
    "ref",
    "index",
    "observed_index",
    "name",
    "fabric_index",
    "resolution",
    "topology_epoch",
    "identity_epoch",
    "field_errors",
    "counts",
    "seam_count",
)
FABRIC_FIELDS = (
    "ref",
    "index",
    "name",
    "resolution",
    "identity_epoch",
    "epoch",
    "field_errors",
    "usage_count",
    "fabric_type",
)
# An opaque native blob has no comparable structure, so the projection carries its digest rather
# than the blob itself. The name stays visible in the comparison scope.
BLOB_FIELDS = ("information", "texture", "material", "outline", "geometry", "internal_shape")
METADATA_KEYS = (
    "observed_at",
    "document_observation",
    "expected_state",
    "evidence_id",
    "evidence_path",
    "latency_ms",
    "request_id",
)


def _project_instance(instance: Any) -> dict[str, Any]:
    if not isinstance(instance, dict):
        return {}
    return {key: deepcopy(instance[key]) for key in INSTANCE_FIELDS if key in instance}


def _project_row(row: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(row, dict):
        return {}
    projected = {field: deepcopy(row[field]) for field in fields if field in row}
    for blob in BLOB_FIELDS:
        if blob in row and row[blob] is not None:
            projected[blob + "_sha256"] = digest(row[blob])
    return projected


def _document_generation(snapshot: dict[str, Any]) -> Any:
    """Generation is identity, so it is projected even though it is observed as metadata."""
    generation = snapshot.get("document_generation")
    if generation is None:
        observation = snapshot.get("document_observation")
        if isinstance(observation, dict):
            generation = observation.get("document_generation")
    return generation


def semantic_projection(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The canonical, comparable meaning of one observation.

    An unobserved field is absent from the projection and an explicitly null field is present with
    null, so a field the native API did not report can never compare equal to a field it reported
    as empty. Rows are ordered by their observed index, which keeps native enumeration order out of
    the hash.
    """
    patterns = [_project_row(row, PATTERN_FIELDS) for row in (snapshot.get("patterns") or ())]
    fabrics = [_project_row(row, FABRIC_FIELDS) for row in (snapshot.get("fabrics") or ())]
    order = lambda row: (row.get("index") is None, row.get("index") or 0)  # noqa: E731
    return {
        "schema_version": SEMANTIC_SCHEMA_VERSION,
        "document_id": snapshot.get("document_id"),
        "document_generation": _document_generation(snapshot),
        "instance": _project_instance(snapshot.get("instance")),
        "runtime_fingerprint": snapshot.get("runtime_fingerprint"),
        "level": snapshot.get("level"),
        "topology_epoch": snapshot.get("topology_epoch"),
        "patterns": sorted(patterns, key=order),
        "fabrics": sorted(fabrics, key=order),
    }


def semantic_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Backwards-compatible name for the single semantic projection."""
    return semantic_projection(snapshot)


def snapshot_hash(snapshot: dict[str, Any]) -> str:
    return digest(semantic_projection(snapshot))


def comparison_scope(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Which fields the hash actually compared, and which facts it could not see.

    This is reported next to the hash, never inside it: the comparable scope is a property of the
    observation, not of the scene.
    """
    rows = {
        "patterns": (PATTERN_FIELDS, snapshot.get("patterns") or ()),
        "fabrics": (FABRIC_FIELDS, snapshot.get("fabrics") or ()),
    }
    compared: dict[str, list[str]] = {}
    unobserved: dict[str, list[str]] = {}
    explicit_nulls: dict[str, list[str]] = {}
    unprojected: dict[str, list[str]] = {}
    for kind, (fields, values) in rows.items():
        present = {field for row in values if isinstance(row, dict) for field in row}
        compared[kind] = [field for field in fields if field in present]
        unobserved[kind] = [field for field in fields if field not in present]
        explicit_nulls[kind] = sorted(
            field
            for field in present
            if all(row.get(field) is None for row in values if isinstance(row, dict))
        )
        known = set(fields) | set(BLOB_FIELDS) | set(METADATA_KEYS)
        unprojected[kind] = sorted(present - known)
    return {
        "semantic_schema_version": SEMANTIC_SCHEMA_VERSION,
        "projected_fields": compared,
        "unobserved_fields": unobserved,
        "explicit_nulls": explicit_nulls,
        "unprojected_fields": unprojected,
    }


def metadata_view(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Observation metadata, kept apart from the semantic projection on purpose."""
    return {key: deepcopy(snapshot[key]) for key in METADATA_KEYS if key in snapshot}

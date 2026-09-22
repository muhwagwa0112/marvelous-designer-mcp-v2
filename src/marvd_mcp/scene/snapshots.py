from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Callable
from uuid import UUID, uuid5

from ..shared.codec import digest


@dataclass(frozen=True)
class ObservedSnapshot:
    """Constructed by the runtime collector, never deserialized from a tool argument."""
    value: dict[str, Any]
    source: object


def collect_snapshot(*, document_id: str, instance: dict[str, Any], runtime_fingerprint: str,
                     read: Callable[[str], Any], observed_at: str, source: object,
                     level: str = "attributes", topology_epoch: int = 0) -> ObservedSnapshot:
    if level not in {"counts", "attributes", "topology", "geometry_3d"}:
        raise ValueError("Unknown observation level")
    namespace = UUID(document_id)
    snapshot = {"schema_version": 1, "document_id": document_id, "instance": deepcopy(instance),
                "runtime_fingerprint": runtime_fingerprint, "observed_at": observed_at,
                "provenance": "native_observation", "level": level,
                "topology_epoch": topology_epoch, "field_errors": {}, "unknown_fields": [],
                "patterns": [], "fabrics": [], "colorway": None}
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
            observed["resolution"] = ("unresolved" if not isinstance(row.get("name"), str) or not row["name"].strip() else
                                      "ambiguous" if names.count(row.get("name")) > 1 else "resolved")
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


def semantic_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {key: deepcopy(value) for key, value in snapshot.items()
            if key not in {"observed_at", "document_observation"}}


def snapshot_hash(snapshot: dict[str, Any]) -> str:
    return digest(semantic_snapshot(snapshot))

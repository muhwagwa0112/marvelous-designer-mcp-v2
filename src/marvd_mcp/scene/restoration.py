"""Pure comparison of observed scene dictionaries across checkpoint reopen."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any, TypedDict
from uuid import UUID


class RestoreComparison(TypedDict):
    matches: bool
    mismatches: list[dict[str, Any]]
    pattern_index_map: dict[int, int]


_ROW_DERIVED = {"ref", "observed_index", "resolution", "topology_epoch", "identity_epoch"}
_ROOT_DERIVED = {"observed_at", "topology_epoch", "identity_epoch"}
#: Root-level bookkeeping every restore necessarily moves: the checkpoint is re-imported, which
#: advances the generation, bumps the topology epoch and rebinds the artifact/paths the observation
#: reports. None of it is scene content, and comparing it made a correct restore report a mismatch
#: (measured 2026-09-24: RESTORE_TARGET_MISMATCH while every fabric, pattern and assignment
#: matched).
_OBSERVATION_BOOKKEEPING = ("active_path", "artifact_id", "document_generation", "original_path")
_SEAL_SUMMARY = "expected_state"


def _difference(expected: Any, actual: Any, path: str, mismatches: list[dict[str, Any]]) -> None:
    """Compare native values without recursively stripping similarly named fields."""
    if type(expected) is not type(actual):
        reason = "type_mismatch"
    elif isinstance(expected, dict):
        for key in sorted(expected.keys() | actual.keys()):
            child = path + "/" + str(key).replace("~", "~0").replace("/", "~1")
            if key not in expected or key not in actual:
                mismatches.append(
                    {
                        "path": child,
                        "reason": "unexpected_field" if key not in expected else "missing_field",
                        "expected": deepcopy(expected.get(key)),
                        "actual": deepcopy(actual.get(key)),
                    }
                )
            else:
                _difference(expected[key], actual[key], child, mismatches)
        return
    elif isinstance(expected, list):
        if len(expected) != len(actual):
            mismatches.append(
                {
                    "path": path,
                    "reason": "length_mismatch",
                    "expected": len(expected),
                    "actual": len(actual),
                }
            )
        for index, (left, right) in enumerate(zip(expected, actual, strict=False)):
            _difference(left, right, f"{path}/{index}", mismatches)
        return
    elif expected == actual:
        return
    else:
        reason = "value_mismatch"
    mismatches.append(
        {"path": path, "reason": reason, "expected": deepcopy(expected), "actual": deepcopy(actual)}
    )


def _catalog(
    snapshot: dict[str, Any], kind: str, side: str, mismatches: list[dict[str, Any]]
) -> dict[int, dict[str, Any]]:
    rows = snapshot.get(kind)
    if not isinstance(rows, list):
        mismatches.append({"path": f"/{kind}", "side": side, "reason": "catalog_not_array"})
        return {}
    result = {}
    for offset, row in enumerate(rows):
        path = f"/{kind}/{offset}"
        if not isinstance(row, dict):
            mismatches.append({"path": path, "side": side, "reason": "row_not_object"})
            continue
        index = row.get("index")
        if type(index) is not int or index < 0 or index in result:
            mismatches.append(
                {"path": path + "/index", "side": side, "reason": "invalid_or_duplicate_index"}
            )
            continue
        result[index] = row
    count = snapshot.get(kind + "_count")
    if kind + "_count" in snapshot and (type(count) is not int or count != len(rows)):
        mismatches.append(
            {"path": f"/{kind}_count", "side": side, "reason": "catalog_count_inconsistent"}
        )
    return result


def _patterns_by_uuid(
    rows: dict[int, dict[str, Any]], side: str, mismatches: list[dict[str, Any]]
) -> dict[str, int]:
    result: dict[str, int] = {}
    ambiguous: set[str] = set()
    for index, row in rows.items():
        information = row.get("information")
        value = information.get("uuid") if isinstance(information, dict) else None
        path = f"/patterns[index={index}]/information/uuid"
        try:
            if not isinstance(value, str):
                raise ValueError("UUID must be a string")
            parsed = UUID(value)
            if parsed.int == 0:
                raise ValueError("UUID must be nonzero")
        except ValueError:
            mismatches.append({"path": path, "side": side, "reason": "missing_or_invalid_uuid"})
            continue
        canonical = str(parsed)
        if canonical in result or canonical in ambiguous:
            result.pop(canonical, None)
            ambiguous.add(canonical)
            mismatches.append(
                {"path": path, "side": side, "reason": "ambiguous_uuid", "uuid": canonical}
            )
        else:
            result[canonical] = index
    return result


def _native_row(row: dict[str, Any], pattern_uuid: str | None = None) -> dict[str, Any]:
    result = {
        key: deepcopy(value)
        for key, value in row.items()
        if key not in _ROW_DERIVED and key != "index"
    }
    if pattern_uuid is not None:
        result["information"].pop("id", None)
        result["information"]["uuid"] = pattern_uuid
    return result


def _root(snapshot: dict[str, Any]) -> dict[str, Any]:
    result = {
        key: deepcopy(value)
        for key, value in snapshot.items()
        if key not in _ROOT_DERIVED and key not in {"patterns", "fabrics", _SEAL_SUMMARY}
    }
    observation = result.get("document_observation")
    if isinstance(observation, dict):
        for key in _OBSERVATION_BOOKKEEPING:
            observation.pop(key, None)
    return result


def compare_restored_snapshot(
    expected: dict[str, Any], actual: dict[str, Any], fabric_index_map: Mapping[int, int]
) -> RestoreComparison:
    """Compare snapshot ``.value`` dictionaries without I/O or input mutation.

    ``fabric_index_map`` is a caller-verified expected-to-actual index map.
    Its keys and values must cover the respective entire fabric catalogs once;
    this function validates the bijection and attributes, not its provenance.
    Pattern identity uses only canonicalized, nonzero information.uuid values.
    Row ordering may change. Names, field_errors and all other native fields
    remain significant, including similarly named nested fields. Only row
    derived metadata/index, matched pattern information.id, root epochs/time,
    the document observation bookkeeping a restore moves (active/artifact path,
    artifact id, generation) and the seal summary are omitted. Document/instance/runtime
    identities are required and compared without normalization.

    Mismatches contain path/reason, with side for invalid inputs and expected/
    actual for value differences. Diagnostic paths identify matched rows by
    native index or UUID. pattern_index_map contains only unambiguous matches
    and may be partial on failure; callers must check matches before using it.
    Equality describes observed data, not unobserved native state; identical
    field_errors remain identical unavailable evidence, not proof of recovery.
    """
    mismatches: list[dict[str, Any]] = []
    pattern_index_map: dict[int, int] = {}
    result: RestoreComparison = {
        "matches": False,
        "mismatches": mismatches,
        "pattern_index_map": pattern_index_map,
    }
    for side, snapshot in (("expected", expected), ("actual", actual)):
        if not isinstance(snapshot, dict):
            mismatches.append({"path": "", "side": side, "reason": "snapshot_not_object"})
    if mismatches:
        return result

    for side, snapshot in (("expected", expected), ("actual", actual)):
        for key in ("document_id", "instance", "runtime_fingerprint"):
            value = snapshot.get(key)
            valid = (
                isinstance(value, dict) and bool(value)
                if key == "instance"
                else isinstance(value, str) and bool(value.strip())
            )
            if not valid:
                mismatches.append(
                    {"path": f"/{key}", "side": side, "reason": "identity_missing_or_invalid"}
                )
    _difference(_root(expected), _root(actual), "", mismatches)

    expected_fabrics = _catalog(expected, "fabrics", "expected", mismatches)
    actual_fabrics = _catalog(actual, "fabrics", "actual", mismatches)
    map_valid = isinstance(fabric_index_map, Mapping)
    if map_valid:
        map_valid = all(
            type(key) is int and key >= 0 and type(value) is int and value >= 0
            for key, value in fabric_index_map.items()
        )
    if map_valid:
        map_valid = (
            set(fabric_index_map) == set(expected_fabrics)
            and set(fabric_index_map.values()) == set(actual_fabrics)
            and len(set(fabric_index_map.values())) == len(fabric_index_map)
        )
    if not map_valid:
        mismatches.append({"path": "/fabric_index_map", "reason": "complete_bijection_required"})
    else:
        for index, restored_index in sorted(fabric_index_map.items()):
            _difference(
                _native_row(expected_fabrics[index]),
                _native_row(actual_fabrics[restored_index]),
                f"/fabrics[index={index}]",
                mismatches,
            )

    expected_patterns = _catalog(expected, "patterns", "expected", mismatches)
    actual_patterns = _catalog(actual, "patterns", "actual", mismatches)
    expected_uuids = _patterns_by_uuid(expected_patterns, "expected", mismatches)
    actual_uuids = _patterns_by_uuid(actual_patterns, "actual", mismatches)
    for canonical in sorted(expected_uuids.keys() | actual_uuids.keys()):
        path = f"/patterns[uuid={canonical}]"
        if canonical not in expected_uuids or canonical not in actual_uuids:
            mismatches.append(
                {
                    "path": path,
                    "reason": "unexpected_pattern"
                    if canonical not in expected_uuids
                    else "missing_pattern",
                }
            )
            continue
        index, restored_index = expected_uuids[canonical], actual_uuids[canonical]
        pattern_index_map[index] = restored_index
        left = _native_row(expected_patterns[index], canonical)
        right = _native_row(actual_patterns[restored_index], canonical)
        if "fabric_index" in left:
            fabric_index = left["fabric_index"]
            if type(fabric_index) is int and fabric_index >= 0:
                if map_valid and fabric_index in fabric_index_map:
                    left["fabric_index"] = fabric_index_map[fabric_index]
                else:
                    mismatches.append(
                        {"path": path + "/fabric_index", "reason": "fabric_assignment_not_mapped"}
                    )
        if "fabric_index" in right:
            fabric_index = right["fabric_index"]
            if (
                type(fabric_index) is int
                and fabric_index >= 0
                and fabric_index not in actual_fabrics
            ):
                mismatches.append(
                    {"path": path + "/fabric_index", "reason": "fabric_assignment_not_in_catalog"}
                )
        _difference(left, right, path, mismatches)
    result["matches"] = not mismatches
    return result

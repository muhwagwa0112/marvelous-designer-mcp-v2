"""Same-dispatch fabric projections and assignment indices, without mutation.

GetFabricInfo is the existing observed projection. It cannot prove source-ZFAB
equivalence, hidden physics, texture identity or the active colorway/face scope.
Every global catalog entry is retained, including unused and duplicate names.
"""

from __future__ import annotations

from . import native_call_budget as call_budget
from .authoring_scope import runtime_key
from .codec import canonical_bytes, digest
from .fabric_readback import material_properties
from .native_pattern_binding import _identity, _signatures

CONTRACT = "native_material_inventory_v1"
MAX_PATTERNS = 128
MAX_FABRICS = 256
MAX_INFORMATION_BYTES = 1024 * 1024
MAX_TOTAL_INFORMATION_BYTES = 4 * 1024 * 1024
SIGNATURES = {
    "pattern_api": {
        "GetPatternCount": {"GetPatternCount() -> int"},
        "GetPatternPieceName": {"GetPatternPieceName(arg0: int) -> str"},
    },
    "fabric_api": {
        "GetFabricCount": {"GetFabricCount(_bCurrentColorway: bool = True) -> int"},
        "GetFabricNameW": {"GetFabricNameW(arg0: int) -> str"},
        "GetFabricInfo": {"GetFabricInfo(arg0: int) -> str"},
        "GetFabricIndexForPattern": {"GetFabricIndexForPattern(arg0: int) -> int"},
    },
}
REMAINING = (
    "MATERIAL_SOURCE_ASSET_EQUIVALENCE_UNOBSERVED",
    "MATERIAL_FACE_ASSIGN_OPTION_MAPPING_UNQUALIFIED",
    "CURRENT_COLORWAY_IDENTITY_UNOBSERVED",
    "MATERIAL_HIDDEN_PHYSICS_UNOBSERVED",
    "MATERIAL_TEXTURE_IDENTITY_UNOBSERVED",
    "MATERIAL_SELECTIVE_PRESERVATION_UNAVAILABLE",
)


def qualify(pattern_api, fabric_api):
    result = {
        "contract": CONTRACT,
        "available": False,
        "required_methods": {module: sorted(methods) for module, methods in SIGNATURES.items()},
        "max_patterns": MAX_PATTERNS,
        "max_fabrics": MAX_FABRICS,
        "material_mutation_available": False,
        "remaining": list(REMAINING),
    }
    try:
        _signatures(pattern_api, SIGNATURES["pattern_api"])
        _signatures(fabric_api, SIGNATURES["fabric_api"])
        result.update(available=True, reason_code=None)
    except (ValueError, AttributeError, TypeError) as error:
        result["reason_code"] = str(error)
    return result


def _source(source):
    observed = source()
    return {**_identity(observed), "runtime_key": runtime_key(observed)}


def _count(value, maximum, label):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError("MATERIAL_INVENTORY_" + label + "_INVALID")
    return value


def _text(value):
    if type(value) is not str or "\0" in value or len(value.encode("utf-8")) > 4096:
        raise ValueError("MATERIAL_INVENTORY_NAME_INVALID")
    return value


def _snapshot(pattern, fabric, calls):
    def call(module, api, name, *args):
        counter = call_budget.budget_for(api)
        before = counter.used
        try:
            return getattr(api, name)(*args)
        finally:
            if counter.used > before:
                calls.append({"module": module, "function": name, "args": list(args)})

    pattern_count = _count(
        call("pattern_api", pattern, "GetPatternCount"), MAX_PATTERNS, "PATTERN_COUNT"
    )
    fabric_count = _count(
        call("fabric_api", fabric, "GetFabricCount", False), MAX_FABRICS, "FABRIC_COUNT"
    )
    fabrics, panels, consumed = [], [], 0
    for index in range(fabric_count):
        name = _text(call("fabric_api", fabric, "GetFabricNameW", index))
        information = call("fabric_api", fabric, "GetFabricInfo", index)
        if type(information) is not str:
            raise ValueError("MATERIAL_INVENTORY_INFORMATION_TYPE_INVALID")
        size = len(information.encode("utf-8"))
        consumed += size
        if size > MAX_INFORMATION_BYTES or consumed > MAX_TOTAL_INFORMATION_BYTES:
            raise ValueError("MATERIAL_INVENTORY_INFORMATION_LIMIT")
        properties = material_properties(information)
        canonical_bytes(properties)
        fabrics.append(
            {
                "index": index,
                "name": name,
                "information_sha256": digest(information),
                "properties": properties,
            }
        )
    for index in range(pattern_count):
        name = _text(call("pattern_api", pattern, "GetPatternPieceName", index))
        # Its scope is deliberately raw: no observed current-colorway identity
        # proves this index belongs to the catalog enumerated with False.
        assignment = _count(
            call("fabric_api", fabric, "GetFabricIndexForPattern", index), 16383, "ASSIGNMENT_INDEX"
        )
        panels.append({"index": index, "name": name, "fabric_index_raw": assignment})
    if (
        _count(call("pattern_api", pattern, "GetPatternCount"), MAX_PATTERNS, "PATTERN_COUNT")
        != pattern_count
        or _count(call("fabric_api", fabric, "GetFabricCount", False), MAX_FABRICS, "FABRIC_COUNT")
        != fabric_count
    ):
        raise ValueError("MATERIAL_INVENTORY_CATALOG_CHANGED_DURING_OBSERVATION")
    return {"fabric_count_global": fabric_count, "fabrics": fabrics, "panels": panels}


def observe(kwargs, pattern_api, fabric_api, *, source, budget=None):
    result = {
        "status": "precondition_failed",
        "changed": False,
        "effect_state": "none",
        "postcondition_state": "unavailable",
        "success_scope": "not_confirmed",
        "native_started": False,
        "actual_calls": [],
    }
    counter, initial = None, 0
    try:
        clean, pattern, counter = call_budget.prepare(kwargs, pattern_api, budget=budget)
        initial = counter.used
        fabric = call_budget.wrap(fabric_api, counter)
        if clean:
            raise ValueError("MATERIAL_INVENTORY_INPUT_INVALID")
        contract = qualify(pattern, fabric)
        if not contract["available"]:
            raise ValueError(contract["reason_code"])
        before = _source(source)
        first = _snapshot(pattern, fabric, result["actual_calls"])
        second = _snapshot(pattern, fabric, result["actual_calls"])
        if first != second or _source(source) != before:
            raise ValueError("MATERIAL_INVENTORY_CHANGED_DURING_OBSERVATION")
        inventory = {
            "contract": CONTRACT,
            "source": before,
            **first,
            "catalog_sha256": digest(
                [{k: row[k] for k in ("index", "name")} for row in first["fabrics"]]
            ),
            "projection_sha256": digest(first["fabrics"]),
            "assignments_sha256": digest(first["panels"]),
            "fabric_scope": "GetFabricCount(False)_GetFabricInfo_projection",
            "assignment_scope": "raw_GetFabricIndexForPattern_colorway_unqualified",
            "source_material_equivalence_verified": False,
            "hidden_physics_verified": False,
            "texture_identity_verified": False,
            "current_colorway_verified": False,
            "face_assignment_verified": False,
            "full_preservation_verified": False,
            "remaining": list(REMAINING),
        }
        result.update(
            status="ok",
            postcondition_state="passed",
            success_scope="material_inventory_projection_readback",
            inventory=inventory,
        )
    except Exception as error:
        result.update(
            reason_code=str(error)
            if isinstance(error, ValueError)
            else "MATERIAL_INVENTORY_NATIVE_READ_FAILED",
            error=str(error)[:240],
        )
    finally:
        if counter is not None:
            result[call_budget.RESULT] = counter.to_dict()
            result["native_started"] = counter.used > initial
    return result

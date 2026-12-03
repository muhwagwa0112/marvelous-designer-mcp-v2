"""Native return meanings shared by the installed dispatcher and host contracts.

These meanings describe a return, not evidence of a document postcondition.
"""

import os
import re
from pathlib import Path


def exact_primary_path_returned(requested, returned):
    """Match an absolute primary path, changing only Windows return separators.

    This lexical comparison preserves exact case and does not resolve returned
    aliases or authorize a path. Root, reparse and file checks remain separate.
    """
    values = [returned] if type(returned) is str else returned
    if (
        type(requested) is not str
        or not Path(requested).is_absolute()
        or type(values) is not list
        or not values
        or any(type(value) is not str for value in values)
    ):
        return False
    path = str(Path(os.path.abspath(requested)))
    return any(
        Path(value).is_absolute()
        and (value.replace("/", "\\") if os.name == "nt" else value) == path
        for value in values
    )


# Reviewed signatures already recorded by fixture_profiles, builtins, graphics and
# native MD 2026.1.149/219 manifests. A present function with another signature
# remains unresolved. This table grants no execution authority or effect evidence.
_SIGNATURES = {
    ("utility_api", "Simulate"): ("BooleanSuccess", ("Simulate(arg0: int) -> bool",)),
    ("utility_api", "SetSimulationQuality"): (
        "VoidReadback",
        ("SetSimulationQuality(arg0: int, arg1: int) -> None",),
    ),
    ("import_api", "ImportAvatar"): (
        "BooleanSuccess",
        ("ImportAvatar(arg0: str, arg1: Marvelous::ImportExportOption) -> bool",),
    ),
    ("import_api", "ImportOBJW"): (
        "BooleanSuccess",
        ("ImportOBJW(arg0: str, arg1: Marvelous::ImportExportOption) -> bool",),
    ),
    **{
        ("export_api", name): (
            "ArtifactSet",
            (f"{name}(arg0: str, arg1: Marvelous::ImportExportOption) -> List[str]",),
        )
        for name in ("ExportFBXW", "ExportAlembicW")
    },
    ("export_api", "ExportOBJW"): (
        "ArtifactSet",
        (
            "ExportOBJW(arg0: str, arg1: Marvelous::ImportExportOption) -> List[str]",
            # Observed in the signed MD 2026.1.237 runtime catalogue. This binding
            # names the same native option DTO through its Python ApiTypes module.
            "ExportOBJW(arg0: str, arg1: ApiTypes.ImportExportOption) -> List[str]",
        ),
    ),
    ("export_api", "ExportUSDW"): (
        "ArtifactSet",
        (
            'ExportUSDW(arg0: str, arg1: Marvelous::ImportExportOption, arg2: '
            'Marvelous::ExportUSDOption) -> List[str]',
        ),
    ),
    ("export_api", "ExportZPrjW"): ("NonEmptyPath", ("ExportZPrjW(arg0: str, arg1: bool) -> str",)),
    ("pattern_api", "CreatePatternWithPoints"): (
        "NonNegativeIndex",
        ("CreatePatternWithPoints(arg0: List[Tuple[float, float, int]]) -> int",),
    ),
    ("fabric_api", "AddFabric"): ("NonNegativeIndex", ("AddFabric(arg0: str) -> int",)),
    ("fabric_api", "AssignFabricToPattern"): (
        "BooleanSuccess",
        ("AssignFabricToPattern(arg0: int, arg1: int, arg2: int) -> bool",),
    ),
    ("fabric_api", "ReplaceFabric"): (
        "BooleanSuccess",
        ("ReplaceFabric(arg0: int, arg1: str) -> bool",),
    ),
    ("pattern_api", "ImportPatternJSON"): (
        "BooleanSuccess",
        ("ImportPatternJSON(arg0: str) -> bool",),
    ),
    # Exact signatures in policy-preparation-probe-runtime.json. A true bool
    # alone establishes neither file bytes nor pattern/seam semantics.
    ("pattern_api", "ExportPatternJSON"): (
        "BooleanSuccess",
        ("ExportPatternJSON(arg0: str) -> bool",),
    ),
    ("pattern_api", "ExportPatternCPX"): (
        "BooleanSuccess",
        ("ExportPatternCPX(arg0: str) -> bool",),
    ),
    # Scalar SDK status only. Whole-scene readback is separately unavailable;
    # the native raw exchange entry quarantines these calls after entry.
    ("pattern_api", "ImportPatternCPX"): (
        "BooleanSuccess",
        ("ImportPatternCPX(arg0: str) -> bool",),
    ),
    ("pattern_api", "ConvertPatternJSONToCPX"): (
        "BooleanSuccess",
        ("ConvertPatternJSONToCPX(arg0: str, arg1: str) -> bool",),
    ),
    ("pattern_api", "AddSeamlinePairGroup"): (
        "BooleanSuccess",
        tuple(
            "AddSeamlinePairGroup("
            + ", ".join(f"arg{i}: {'int' if i < count else 'bool'}" for i in range(count + 2))
            + ") -> bool"
            for count in (4, 5, 6)
        ),
    ),
    # Presence/signatures observed read-only on MD 2026.1.237. The status-code
    # meaning is the reviewed adapter contract; this is not effect verification.
    ("pattern_api", "AddSeamlinePairGroupPartial"): (
        "ZeroSuccess",
        tuple(
            "AddSeamlinePairGroupPartial("
            + ", ".join(f"arg{i}: {kind}" for i, kind in enumerate(kinds))
            + ") -> int"
            for kinds in (
                ("int", "int", "float", "float", "bool", "int", "int", "float", "float", "bool"),
                (
                    "int",
                    "int",
                    "float",
                    "float",
                    "bool",
                    "int",
                    "int",
                    "int",
                    "float",
                    "float",
                    "bool",
                ),
                (
                    "int",
                    "int",
                    "int",
                    "float",
                    "float",
                    "bool",
                    "int",
                    "int",
                    "int",
                    "float",
                    "float",
                    "bool",
                ),
            )
        ),
    ),
    ("utility_api", "SetMaterialProperties"): (
        "JSONStatusSuccess",
        (
            'SetMaterialProperties(arg0: int, arg1: int, arg2: '
            'Marvelous::ObjectBrowserContextOptions, '
            'arg3: Marvelous::MaterialPropertyOptions, arg4: '
            'Marvelous::MaterialPropertyOptions) -> str',
        ),
    ),
    ("utility_api", "AddGraphicStyleToPatternV2"): (
        "JSONStatusSuccess",
        (
            'AddGraphicStyleToPatternV2(arg0: int, arg1: int, arg2: float, arg3: float, '
            'arg4: float, '
            "arg5: float, arg6: int, arg7: float, arg8: float) -> str",
        ),
    ),
    ("fabric_api", "SetFabricNameW"): (
        "VoidReadback",
        ("SetFabricNameW(arg0: int, arg1: str) -> None",),
    ),
    ("pattern_api", "SetParticleDistanceOfPattern"): (
        "VoidReadback",
        ("SetParticleDistanceOfPattern(arg0: int, arg1: float) -> None",),
    ),
    ("pattern_api", "SetPatternPieceGrainDirection"): (
        "VoidReadback",
        ("SetPatternPieceGrainDirection(arg0: int, arg1: float) -> None",),
    ),
    ("pattern_api", "GetPatternCount"): (
        "GetterValue",
        ("GetPatternCount() -> int",),
    ),
    ("pattern_api", "GetPatternPieceName"): (
        "GetterValue",
        ("GetPatternPieceName(arg0: int) -> str",),
    ),
    ("pattern_api", "GetPatternLayer"): (
        "GetterValue",
        ("GetPatternLayer(arg0: int) -> int",),
    ),
    **{
        ("pattern_api", name): (
            "VoidReadback",
            (f"{name}(arg0: int, arg1: {kind}) -> None",),
        )
        for name, kind in (
            ("SetPatternPieceName", "str"),
            ("SetPatternLayer", "int"),
            ("SetPatternFreeze", "bool"),
            ("SetPatternHide3D", "bool"),
            ("SetPatternStrengthen", "bool"),
        )
    },
}


def resolve_return_contract(module, function, signature_text):
    """Resolve only a code-owned exact native signature, independent of call expect."""
    rule, signatures = _SIGNATURES.get((module, function), ("Unresolved", ()))
    observed = {
        re.sub(r"^\d+\.\s*", "", line.strip()) for line in (signature_text or "").splitlines()
    }
    if (
        function.startswith(("Get", "Is"))
        and module in {"pattern_api", "fabric_api", "utility_api", "export_api", "import_api"}
        and any(line.startswith(function + "(") and " -> " in line for line in observed)
    ):
        return "GetterValue"
    return rule if observed.intersection(signatures) else "Unresolved"


def return_contract_available(module, function, rule):
    return rule != "Unresolved" and (
        rule != "VoidReadback" or (module, function) in _SETTER_READBACKS
    )


_SETTER_READBACKS = {
    ("utility_api", "SetSimulationQuality"): (
        "GetSimulationQuality",
        "GetSimulationQuality() -> Tuple[int, int]",
        "quality_pair",
    ),
    ("pattern_api", "SetPatternPieceName"): (
        "GetPatternPieceName",
        "GetPatternPieceName(arg0: int) -> str",
        "str",
    ),
    ("pattern_api", "SetPatternLayer"): (
        "GetPatternLayer",
        "GetPatternLayer(arg0: int) -> int",
        "int",
    ),
    ("pattern_api", "SetParticleDistanceOfPattern"): (
        "GetParticleDistanceOfPattern",
        "GetParticleDistanceOfPattern(arg0: int) -> float",
        "float",
    ),
    ("pattern_api", "SetPatternPieceGrainDirection"): (
        "GetPatternPieceGrainDirection",
        "GetPatternPieceGrainDirection(arg0: int) -> float",
        "float",
    ),
}


def verify_void_return(operation, value, rule, import_module, invoke):
    """Narrow setter/getter comparison, never treat a void return as effect evidence."""
    if rule != "VoidReadback" or value is not None:
        return {"state": "unavailable", "reason_code": "READBACK_UNAVAILABLE"}
    binding = _SETTER_READBACKS.get((operation["module"], operation["function"]))
    if not binding:
        return {"state": "unavailable", "reason_code": "READBACK_UNAVAILABLE"}
    getter, signature, kind = binding
    module = import_module(operation["module"])
    native = getattr(module, getter, None)
    lines = {
        re.sub(r"^\d+\.\s*", "", line.strip())
        for line in (getattr(native, "__doc__", "") or "").splitlines()
    }
    if not callable(native) or signature not in lines:
        return {"state": "unavailable", "reason_code": "READBACK_SIGNATURE_UNRESOLVED"}
    args, kwargs = operation.get("args", []), operation.get("kwargs", {})
    target = args[0] if args else kwargs.get("arg0")
    expected = args[1] if len(args) > 1 else kwargs.get("arg1")
    if type(target) is not int or target < 0:
        return {"state": "unavailable", "reason_code": "READBACK_TARGET_UNRESOLVED"}
    quality_pair = kind == "quality_pair"
    observed = invoke(
        {
            "module": operation["module"],
            "function": getter,
            "args": [] if quality_pair else [target],
            "kwargs": {},
        }
    )
    if quality_pair:
        expected = [target, expected]
        good = (
            type(observed) in (tuple, list)
            and len(observed) == 2
            and all(type(v) is int for v in (*observed, *expected))
            and list(observed) == expected
        )
    elif kind == "float":
        import math

        good = (
            type(observed) in (int, float)
            and type(expected) in (int, float)
            and math.isfinite(observed)
            and math.isfinite(expected)
            and math.isclose(observed, expected, rel_tol=1e-6, abs_tol=1e-6)
        )
    else:
        good = type(observed).__name__ == kind and type(expected).__name__ == kind
        good = good and observed == expected
    return {
        "state": "passed" if good else "failed",
        "getter": getter,
        "target": target,
        "expected": expected,
        "observed": observed,
        "reason_code": None if good else "READBACK_MISMATCH",
    }


SEAMLINE_PAIR_RESULT_CODES = {
    0: "SEAMLINE_PAIR_SUCCESS",
    1: "SEAMLINE_PAIR_ERROR_NO_PATTERN_EDITOR",
    2: "SEAMLINE_PAIR_ERROR_INVALID_PATTERN",
    3: "SEAMLINE_PAIR_ERROR_INVALID_LINE",
    4: "SEAMLINE_PAIR_ERROR_INVALID_INNER_SHAPE",
    5: "SEAMLINE_PAIR_ERROR_RATIO_OUT_OF_RANGE",
    6: "SEAMLINE_PAIR_ERROR_EMPTY_SEGMENT",
    7: "SEAMLINE_PAIR_ERROR_CREATE_FAILED",
}


def _result(api_outcome, reason_code=None):
    return {"api_outcome": api_outcome, "reason_code": reason_code}


def evaluate_api_return(value, rule):
    """False, zero, empty collections and void mean different things per binding."""
    if rule == "GetterValue":
        return _result("success")
    if rule == "JSONStatusSuccess":
        from .graphic_catalog import graphic_json_status

        status = graphic_json_status(value)
        if status is None:
            return _result("unknown", "RETURN_STATUS_UNRESOLVED")
        if status.lower() == "success":
            return _result("success")
        if status.lower() in {"error", "failed", "failure"}:
            return _result("failed", "API_REPORTED_FAILURE")
        return _result("unknown", "RETURN_STATUS_UNRESOLVED")
    if rule == "JsonSuccessPayload":
        from .codec import CodecError, loads

        if type(value) is not str or not value.strip():
            return _result("unknown", "RETURN_STATUS_UNRESOLVED")
        try:
            parsed = loads(value)
        except (CodecError, ValueError):
            return _result("unknown", "RETURN_STATUS_UNRESOLVED")
        if type(parsed) is dict:
            status = parsed.get("status") or parsed.get("result")
            if type(status) is str:
                low = status.lower()
                if low in {"success", "ok"}:
                    return _result("success")
                if low in {"error", "failed", "failure"}:
                    return _result("failed", "API_REPORTED_FAILURE")
            if type(parsed.get("success")) is bool:
                return (
                    _result("success")
                    if parsed["success"]
                    else _result("failed", "API_REPORTED_FAILURE")
                )
            if parsed.get("error"):
                return _result("failed", "API_REPORTED_FAILURE")
            return _result("success")
        if type(parsed) is list:
            return _result("success")
        return _result("unknown", "RETURN_STATUS_UNRESOLVED")
    if rule == "SeamlineResultCode":
        if type(value) is not int:
            return _result("unknown", "RETURN_TYPE_MISMATCH")
        if value == 0:
            return _result("success")
        return _result(
            "failed", SEAMLINE_PAIR_RESULT_CODES.get(value, f"SEAMLINE_PAIR_ERROR_{value}")
        )
    if rule == "BooleanSuccess":
        if type(value) is not bool:
            return _result("unknown", "RETURN_TYPE_MISMATCH")
        return _result("success" if value else "failed", None if value else "API_REPORTED_FAILURE")
    if rule == "NonNegativeIndex":
        if type(value) is not int:  # bool is deliberately excluded
            return _result("unknown", "RETURN_TYPE_MISMATCH")
        return _result(
            "success" if value >= 0 else "failed", None if value >= 0 else "INVALID_RETURN_INDEX"
        )
    if rule == "ZeroSuccess":
        if type(value) is not int:
            return _result("unknown", "RETURN_TYPE_MISMATCH")
        return _result(
            "success" if value == 0 else "failed", None if value == 0 else "API_REPORTED_FAILURE"
        )
    if rule == "NonEmptyPath":
        if type(value) is not str:
            return _result("unknown", "RETURN_TYPE_MISMATCH")
        valid = bool(value.strip()) and "\x00" not in value
        return _result("success" if valid else "failed", None if valid else "EMPTY_RETURN_PATH")
    if rule in {"ArtifactSet", "NestedPathList"}:
        if type(value) not in (list, tuple):
            return _result("unknown", "RETURN_TYPE_MISMATCH")
        # Nested path arrays are documented (e.g. snapshot3D). Limit inspection even
        # before the codec's independent wire limits; never touch the filesystem.
        pending = [(value, 0)]
        paths = []
        nodes = 0
        while pending:
            child, depth = pending.pop()
            nodes += 1
            if depth > 32 or nodes > 100_000:
                return _result("unknown", "RETURN_LIMIT_EXCEEDED")
            if type(child) in (tuple, list):
                if not child:
                    return _result("failed", "EMPTY_ARTIFACT_SET")
                pending.extend((item, depth + 1) for item in child)
            elif type(child) is str and child.strip() and "\x00" not in child:
                paths.append(child)
            else:
                return _result("failed", "INVALID_ARTIFACT_PATH")
        return _result("success" if paths else "failed", None if paths else "EMPTY_ARTIFACT_SET")
    if rule == "VoidReadback":
        if value is not None:
            return _result("unknown", "RETURN_TYPE_MISMATCH")
        return _result("unknown", "READBACK_REQUIRED")
    return _result("unknown", "CONTRACT_UNRESOLVED")

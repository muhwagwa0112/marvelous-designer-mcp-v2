"""Installed exact-build calibrations, independent of current document evidence.

Only installed Python records are loaded. Request JSON and runtime presence cannot
install a calibration. The legacy source contract remains an exact historical key.
"""

import re
from dataclasses import dataclass

from .codec import canonical_bytes, digest, loads

CONTRACT = "installed_build_source_v1"
SOURCE_VERSION = "native_readback_source_v1"
DISPATCHER_VERSION = "ordinary_authoring_v1"
LEGACY_EXECUTABLE = "97854b7ca3a79f075e3ba2ed7fffde517cf9de983baff80b4a53afd003b878de"
LEGACY_BUILD = "2026.1.149.58486"
LEGACY_ABI = "cpython-311"
PATTERN_SIGNATURES = {
    "GetPatternCount": {"GetPatternCount() -> int"},
    "GetPatternPieceName": {"GetPatternPieceName(arg0: int) -> str"},
    "GetPatternInputInformation": {
        "GetPatternInputInformation(*args, **kwargs)",
        "GetPatternInputInformation(arg0: int) -> str",
        "GetPatternInputInformation() -> str",
    },
    "GetLineLength": {
        "GetLineLength(*args, **kwargs)",
        "GetLineLength(arg0: int, arg1: int) -> float",
        "GetLineLength(arg0: int, arg1: int, arg2: int) -> float",
    },
}
SEAM_JSON_SIGNATURES = {
    **PATTERN_SIGNATURES,
    "ExportPatternJSON": {"ExportPatternJSON(arg0: str) -> bool"},
    "GetSeamlinePairGroupCount": {"GetSeamlinePairGroupCount() -> int"},
}
PRESERVATION_SIGNATURES = {
    ("fabric_api", "GetFabricCount"): "GetFabricCount(_bCurrentColorway: bool = True) -> int",
    ("fabric_api", "GetFabricNameW"): "GetFabricNameW(arg0: int) -> str",
    ("fabric_api", "GetFabricInfo"): "GetFabricInfo(arg0: int) -> str",
    ("fabric_api", "GetFabricIndexForPattern"): "GetFabricIndexForPattern(arg0: int) -> int",
    ("pattern_api", "GetPatternLayer"): "GetPatternLayer(arg0: int) -> int",
    ("pattern_api", "SetPatternLayer"): "SetPatternLayer(arg0: int, arg1: int) -> None",
}


def signature_rows(signatures):
    """Canonical exact module/name/overload sets (no subset signature acceptance)."""
    if type(signatures) is not dict:
        raise ValueError("BUILD_SOURCE_SIGNATURES_INVALID")
    for key, values in signatures.items():
        if (
            type(key) is not tuple
            or len(key) != 2
            or any(type(part) is not str or not part for part in key)
            or type(values) not in (set, list, tuple)
            or not values
            or any(type(value) is not str or not value for value in values)
            or len(set(values)) != len(values)
        ):
            raise ValueError("BUILD_SOURCE_SIGNATURES_INVALID")
    return tuple(
        sorted(
            (module, name, tuple(sorted(values))) for (module, name), values in signatures.items()
        )
    )


def _signature_json(rows):
    return [[module, name, list(values)] for module, name, values in rows]


def documented_signatures(name, documentation):
    if type(documentation) is not str:
        return set()
    return {
        re.sub(r"^\d+\.\s*", "", line.strip())
        for line in documentation.splitlines()
        if re.match(r"^(?:\d+\.\s*)?" + re.escape(name) + r"\(", line.strip())
    }


@dataclass(frozen=True)
class InstalledBuildContract:
    feature: str
    executable_sha256: str
    md_build: str
    python_abi: str
    dispatcher_version: str
    source_version: str
    signatures: tuple
    calibration_json: str
    evidence_id: str
    legacy: bool = False


def installed_build_contracts():
    """Exact installed feature records and separately deployed physical bundles."""
    try:
        from .installed_physical_calibration import BUILD_RECORDS
    except ModuleNotFoundError as error:
        if error.name != __package__ + ".installed_physical_calibration":
            raise
        BUILD_RECORDS = ()
    historical = (
        InstalledBuildContract(
            "pattern_2d_linear",
            LEGACY_EXECUTABLE,
            LEGACY_BUILD,
            LEGACY_ABI,
            DISPATCHER_VERSION,
            SOURCE_VERSION,
            signature_rows(
                {("pattern_api", name): docs for name, docs in PATTERN_SIGNATURES.items()}
            ),
            canonical_bytes(
                {
                    "unit": "mm",
                    "meters_per_native_unit": 0.001,
                    "scope": "pattern linear-vertex coordinates and outer edge length",
                    "native_3d_basis_verified": False,
                }
            ).decode(),
            "md2026-pattern-length-mm-ui-cm-20260922",
            True,
        ),
        InstalledBuildContract(
            "partial_preservation_projection",
            LEGACY_EXECUTABLE,
            LEGACY_BUILD,
            LEGACY_ABI,
            DISPATCHER_VERSION,
            SOURCE_VERSION,
            signature_rows({key: {value} for key, value in PRESERVATION_SIGNATURES.items()}),
            canonical_bytes(
                {
                    "full_reimport_supported": False,
                    "scope": [
                        "global_catalog_names_and_GetFabricInfo_projection",
                        "current_colorway_assignment_observation",
                        "panel_layer_restore_readback",
                    ],
                }
            ).decode(),
            "legacy-md149-partial-preservation-projection-v1",
            True,
        ),
        InstalledBuildContract(
            "seam_relation_pattern_json",
            LEGACY_EXECUTABLE,
            LEGACY_BUILD,
            LEGACY_ABI,
            DISPATCHER_VERSION,
            SOURCE_VERSION,
            signature_rows(
                {("pattern_api", name): docs for name, docs in SEAM_JSON_SIGNATURES.items()}
            ),
            canonical_bytes(
                {
                    "backend": "pattern_json_md149_v1",
                    "schema": "SeamLinePairGroupList_md149_v1",
                    "endpoints": True,
                    "intervals": True,
                    "directions": True,
                }
            ).decode(),
            "sewing-probe-7e042c5e-4c0e-40c2-a10a-f16be7128b49",
            True,
        ),
    )
    measured_pattern = InstalledBuildContract(
        "pattern_2d_linear",
        "1df67e5b4eef19c06e35769d4660861ee37650345c5d10d2f44fd7bea8fee64a",
        "2026.1.263.59265",
        "cpython-311",
        "ordinary_authoring_v1",
        "native_readback_source_v1",
        signature_rows({("pattern_api", name): docs for name, docs in PATTERN_SIGNATURES.items()}),
        canonical_bytes(
            {
                "unit": "mm",
                "meters_per_native_unit": 0.001,
                "scope": "pattern linear-vertex coordinates and outer edge length",
                "native_3d_basis_verified": False,
            }
        ).decode(),
        "measured:2659e9a36a1012047d8ce42e8b91840b4136e9207f1f0f597f331bd98ddadc1c",
    )
    if any(
        (row.feature, row.executable_sha256, row.md_build, row.python_abi)
        == (
            measured_pattern.feature,
            measured_pattern.executable_sha256,
            measured_pattern.md_build,
            measured_pattern.python_abi,
        )
        for row in BUILD_RECORDS
    ):
        return historical + tuple(BUILD_RECORDS)
    return (*historical, measured_pattern, *BUILD_RECORDS)


def _records():
    records = installed_build_contracts()
    for row in records:
        if (
            type(row) is not InstalledBuildContract
            or not re.fullmatch(r"[0-9a-f]{64}", row.executable_sha256)
            or any(
                type(value) is not str or not value or "*" in value
                for value in (
                    row.feature,
                    row.md_build,
                    row.python_abi,
                    row.dispatcher_version,
                    row.source_version,
                    row.evidence_id,
                )
            )
            or type(loads(row.calibration_json)) is not dict
            or type(row.legacy) is not bool
            or type(row.signatures) is not tuple
            or not row.signatures
        ):
            raise ValueError("BUILD_SOURCE_INSTALLED_RECORD_INVALID")
        try:
            normalized = signature_rows(
                {(module, name): values for module, name, values in row.signatures}
            )
            if normalized != row.signatures:
                raise ValueError("noncanonical signature rows")
        except (ValueError, TypeError) as error:
            raise ValueError("BUILD_SOURCE_INSTALLED_RECORD_INVALID") from error
    return records


def source_contract():
    """Server/dispatcher implementation pairing, covered by existing bundle hashes."""
    return {
        "contract": CONTRACT,
        "dispatcher_version": DISPATCHER_VERSION,
        "source_version": SOURCE_VERSION,
    }


def select_build_contract(
    feature, *, executable_sha256, md_build, python_abi, signatures=None, source=None
):
    rows = [
        row
        for row in _records()
        if row.feature == feature
        and (row.executable_sha256, row.md_build, row.python_abi)
        == (executable_sha256, md_build, python_abi)
    ]
    if not rows:
        raise ValueError("BUILD_SOURCE_UNQUALIFIED:" + feature)
    current = source_contract()
    if source is not None and canonical_bytes(source) != canonical_bytes(current):
        raise ValueError("BUILD_SOURCE_IMPLEMENTATION_CHANGED:" + feature)
    rows = [
        row
        for row in rows
        if row.dispatcher_version == DISPATCHER_VERSION
        and row.source_version == SOURCE_VERSION
        and (source is not None or row.legacy)
    ]
    if len(rows) != 1:
        raise ValueError("BUILD_SOURCE_IMPLEMENTATION_UNQUALIFIED:" + feature)
    row = rows[0]
    if signatures is not None and signature_rows(signatures) != row.signatures:
        raise ValueError("BUILD_SOURCE_SIGNATURE_CHANGED:" + feature)
    return {
        "calibration": loads(row.calibration_json),
        "evidence_id": row.evidence_id,
        "legacy": row.legacy,
        "binding": {
            "feature": feature,
            "executable_sha256": row.executable_sha256,
            "md_build": row.md_build,
            "python_abi": row.python_abi,
            "source": current,
            "signatures_sha256": digest(_signature_json(row.signatures)),
            "evidence_id": row.evidence_id,
            "calibration_sha256": digest(loads(row.calibration_json)),
        },
    }


def validate_unit_binding(unit, *, signatures=None):
    if type(unit) is not dict:
        raise ValueError("PATTERN_UNIT_UNQUALIFIED")
    binding = unit.get("build_qualification")
    selected = select_build_contract(
        "pattern_2d_linear",
        executable_sha256=unit.get("executable_sha256"),
        md_build=unit.get("md_build"),
        python_abi=unit.get("python_abi"),
        signatures=signatures,
        source=binding.get("source") if type(binding) is dict else None,
    )
    if (
        unit.get("evidence_id") != selected["evidence_id"]
        or any(
            canonical_bytes(unit.get(key)) != canonical_bytes(value)
            for key, value in selected["calibration"].items()
            if key in {"unit", "meters_per_native_unit"}
        )
        or (
            binding is not None and canonical_bytes(binding) != canonical_bytes(selected["binding"])
        )
    ):
        raise ValueError("PATTERN_UNIT_UNQUALIFIED")
    # The installed straight-pattern implementation compares/designs native
    # coordinates in mm. A different calibrated scale needs its own conversion
    # implementation; a registry entry alone cannot add that algorithm.
    if unit.get("unit") != "mm" or canonical_bytes(
        unit.get("meters_per_native_unit")
    ) != canonical_bytes(0.001):
        raise ValueError("PATTERN_UNIT_COORDINATE_MAPPING_UNSUPPORTED")
    return selected


def feature_calibrations(feature):
    """Return independent installed feature evidence, never current target data."""
    return tuple((row, loads(row.calibration_json)) for row in _records() if row.feature == feature)


def validate_feature_binding(feature, binding, unit, *, signatures, calibration=None):
    # Old source-installed bases/frames remain historical-only. New builds must
    # supply a separately installed, source-bound calibration for this feature.
    if binding is None and validate_unit_binding(unit)["legacy"]:
        return
    selected = select_build_contract(
        feature,
        executable_sha256=unit.get("executable_sha256"),
        md_build=unit.get("md_build"),
        python_abi=unit.get("python_abi"),
        signatures=signatures,
        source=(binding or {}).get("source"),
    )
    if canonical_bytes(binding) != canonical_bytes(selected["binding"]):
        raise ValueError("BUILD_SOURCE_FEATURE_BINDING_CHANGED:" + feature)
    if calibration is not None and any(
        canonical_bytes(selected["calibration"].get(key)) != canonical_bytes(value)
        for key, value in calibration.items()
    ):
        raise ValueError("BUILD_SOURCE_FEATURE_CALIBRATION_CHANGED:" + feature)


def runtime_signatures(runtime, keys):
    result = {}
    for module, name in keys:
        entries = [
            row
            for row in runtime.get("modules", {}).get(module, {}).get("functions", [])
            if row.get("name") == name
        ]
        if len(entries) != 1:
            raise ValueError("BUILD_SOURCE_SIGNATURE_UNAVAILABLE:" + module + "." + name)
        row = entries[0]
        signatures = row.get("signatures")
        if signatures is None:
            signatures = documented_signatures(name, row.get("doc"))
        if (
            type(signatures) not in (list, set, tuple)
            or not signatures
            or any(type(s) is not str for s in signatures)
        ):
            raise ValueError("BUILD_SOURCE_SIGNATURE_UNAVAILABLE:" + module + "." + name)
        # Pybind numbers overloads in help text. A manifest can preserve those
        # labels even though the SDK and installed build record omit them.
        result[module, name] = {
            re.sub(r"^\d+\.\s*(?=" + re.escape(name) + r"\()", "", s) for s in signatures
        }
    return result

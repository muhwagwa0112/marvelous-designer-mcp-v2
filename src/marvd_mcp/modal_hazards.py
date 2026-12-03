"""Refuse native calls that are known to block Marvelous Designer behind a modal dialog.

A modal dialog stops MD's main thread until a person clicks it, and every later request
queues behind it with an unknown outcome. These calls were each observed or verified on
MD 2026.1.263.59265 to trigger a blocking modal dialog, so they are refused before
dispatch (in BOTH V2 and V4 runtimes) with a structured ``MODAL_HAZARD`` reason.
"""

from __future__ import annotations

import math
from typing import Any

_BLOCKING_CALLS = {
    # Observed 2026-10-06 on MD 2026.1.149: exporting a library (CLO-SET) fabric to .jfab
    # opened a modal "cannot export" dialog and froze MD until someone clicked it.
    ("fabric_api", "ExportFabric"): (
        "MODAL_HAZARD_LIBRARY_FABRIC_EXPORT: edit .zfab files with md_fabric_physics instead"
    ),
    ("fabric_api", "ExportFabricW"): (
        "MODAL_HAZARD_LIBRARY_FABRIC_EXPORT: edit .zfab files with md_fabric_physics instead"
    ),
    ("utility_api", "DisplayMessageBox"): (
        "MODAL_HAZARD_UI_DIALOG_FORBIDDEN: DisplayMessageBox blocks MD's main thread indefinitely"
    ),
    ("utility_api", "DisplayMessageBoxW"): (
        "MODAL_HAZARD_UI_DIALOG_FORBIDDEN: DisplayMessageBoxW blocks MD's main thread indefinitely"
    ),
    ("utility_api", "CreateProgressBar"): (
        "MODAL_HAZARD_UI_DIALOG_FORBIDDEN: progress-bar UI modals are forbidden in MCP dispatch"
    ),
    ("utility_api", "DeleteProgressBar"): (
        "MODAL_HAZARD_UI_DIALOG_FORBIDDEN: progress-bar UI modals are forbidden in MCP dispatch"
    ),
    ("utility_api", "SetProgress"): (
        "MODAL_HAZARD_UI_DIALOG_FORBIDDEN: progress-bar UI modals are forbidden in MCP dispatch"
    ),
    ("utility_api", "SetProgressW"): (
        "MODAL_HAZARD_UI_DIALOG_FORBIDDEN: progress-bar UI modals are forbidden in MCP dispatch"
    ),
}

_EXPORTS_NEEDING_IMPORT_EXPORT_OPTION = frozenset(
    {
        ("export_api", "ExportOBJ"),
        ("export_api", "ExportOBJW"),
        ("export_api", "ExportFBX"),
        ("export_api", "ExportFBXW"),
        ("export_api", "ExportAlembic"),
        ("export_api", "ExportAlembicW"),
    }
)

_EXPORTS_NEEDING_USD_OPTIONS = frozenset(
    {
        ("export_api", "ExportUSD"),
        ("export_api", "ExportUSDW"),
    }
)

_EXPORTS_NEEDING_NONEMPTY_PATH = frozenset(
    {
        ("export_api", "ExportSnapshot3D"),
        ("export_api", "ExportSnapshot3DW"),
        ("export_api", "ExportSnapshot2D"),
        ("export_api", "ExportCustomViewSnapshot"),
        ("export_api", "ExportCustomViewSnapshotW"),
        ("export_api", "ExportThumbnail3D"),
        ("export_api", "ExportThumbnail3DW"),
        ("export_api", "ExportThumbnail2D"),
        ("export_api", "ExportTurntableVideo"),
        ("export_api", "ExportTurntableVideoW"),
        ("export_api", "ExportAnimationVideo"),
        ("export_api", "ExportAnimationVideoW"),
        ("export_api", "ExportPose"),
        ("export_api", "ExportPoseW"),
        ("export_api", "ExportZPac"),
        ("export_api", "ExportZPacW"),
        ("export_api", "ExportZPrj"),
        ("export_api", "ExportZPrjW"),
        ("export_api", "ExportAVT"),
        ("export_api", "ExportAVTW"),
    }
)

_IMPORTS_NEEDING_OPTION: dict[tuple[str, str], str] = {
    ("import_api", "ImportOBJ"): "ImportExportOption",
    ("import_api", "ImportOBJW"): "ImportExportOption",
    ("import_api", "ImportFBX"): "ImportExportOption",
    ("import_api", "ImportFBXW"): "ImportExportOption",
    ("import_api", "ImportFile"): "ImportExportOption",
    ("import_api", "ImportFileW"): "ImportExportOption",
    ("import_api", "ImportAvatar"): "ImportExportOption",
    ("import_api", "ImportZpac"): "ImportExportOption",
    ("import_api", "ImportZprj"): "ImportZPRJOption",
    ("import_api", "ImportZprjW"): "ImportZPRJOption",
    ("import_api", "ImportAlembic"): "ImportAlembicOption",
}


def _option_type_name(value: Any) -> str | None:
    if not isinstance(value, dict):
        return None
    if isinstance(value.get("$type"), str):
        return value["$type"]
    if value.get("$codec") == "native" and isinstance(value.get("type"), str):
        return value["type"]
    return None


def _has_option_type(args: list[Any], kwargs: dict[str, Any], expected: str) -> bool:
    return any(_option_type_name(value) == expected for value in list(args) + list(kwargs.values()))


def _first_string_path(args: list[Any], kwargs: dict[str, Any]) -> str | None:
    if args:
        if isinstance(args[0], str):
            return args[0]
        if isinstance(args[0], dict) and ("$ref" in args[0] or "$stage_ref" in args[0]):
            # Defer dynamic reference arguments to batch/stage path-policy validators.
            return "<deferred-ref>"
    for key in (
        "arg0",
        "_filePath",
        "filePath",
        "_targetFolderPath",
        "_avtPath",
        "_csvPath",
        "_folderPath",
    ):
        val = kwargs.get(key)
        if isinstance(val, str):
            return val
        if isinstance(val, dict) and ("$ref" in val or "$stage_ref" in val):
            return "<deferred-ref>"
    return None


def _invalid_partial_interval(start: Any, end: Any) -> bool:
    if type(start) not in (int, float) or type(end) not in (int, float):
        return False
    if not (math.isfinite(start) and math.isfinite(end)):
        return True
    return start < 0.0 or end > 1.0 or start >= end


def modal_hazard(module: str, function: str, args: list[Any], kwargs: dict[str, Any]) -> str | None:
    """Return a refusal reason for a call that would open a blocking dialog, else None."""
    if module == "pattern_api" and function == "AddSeamlinePairGroup":
        a = list(args)
        same = (len(a) == 6 and a[0] == a[2] and a[1] == a[3]) or (
            len(a) == 8 and a[0] == a[3] and a[1] == a[4] and a[2] == a[5]
        )
        if same:
            return (
                "MODAL_HAZARD: sewing a line to itself opens MD's modal 'abnormal seamlines' "
                "dialog and blocks MD until someone clicks it; sew two different lines"
            )
    if module == "pattern_api" and function == "AddSeamlinePairGroupPartial":
        a = list(args)
        same = (len(a) == 10 and a[0] == a[5] and a[1] == a[6]) or (
            len(a) == 12 and a[0] == a[6] and a[1] == a[7] and a[2] == a[8]
        )
        if same:
            return (
                "MODAL_HAZARD: partial sewing of a line to itself is refused (sewing a line to "
                "itself opens MD's blocking 'abnormal seamlines' dialog); sew two different lines"
            )
        if len(a) == 10 and (
            _invalid_partial_interval(a[2], a[3]) or _invalid_partial_interval(a[7], a[8])
        ):
            return (
                "MODAL_HAZARD_SELF_OR_INVALID_PARTIAL_SEW: partial seam intervals must satisfy "
                "0.0 <= start < end <= 1.0"
            )
        if len(a) == 11 and (
            _invalid_partial_interval(a[2], a[3]) or _invalid_partial_interval(a[8], a[9])
        ):
            return (
                "MODAL_HAZARD_SELF_OR_INVALID_PARTIAL_SEW: partial seam intervals must satisfy "
                "0.0 <= start < end <= 1.0"
            )
        if len(a) == 12 and (
            _invalid_partial_interval(a[3], a[4]) or _invalid_partial_interval(a[9], a[10])
        ):
            return (
                "MODAL_HAZARD_SELF_OR_INVALID_PARTIAL_SEW: partial seam intervals must satisfy "
                "0.0 <= start < end <= 1.0"
            )
    if (module, function) in _BLOCKING_CALLS:
        return (
            f"MODAL_HAZARD: {function} is refused before dispatch — "
            f"{_BLOCKING_CALLS[(module, function)]}"
        )
    if (module, function) in _EXPORTS_NEEDING_IMPORT_EXPORT_OPTION:
        path = _first_string_path(args, kwargs)
        if not path or not path.strip():
            return (
                f"MODAL_HAZARD: {function} without an explicit output file path opens MD's "
                "Save File dialog and freezes MD"
            )
        if not _has_option_type(args, kwargs, "ImportExportOption"):
            return (
                f"MODAL_HAZARD: {function} without an ImportExportOption opens MD's export dialog "
                "(or hangs for the full timeout); pass "
                "{'$type': 'ImportExportOption', 'fields': {...}}"
            )
    if (module, function) in _EXPORTS_NEEDING_USD_OPTIONS:
        path = _first_string_path(args, kwargs)
        if (
            not path
            or not path.strip()
            or not _has_option_type(args, kwargs, "ImportExportOption")
            or not _has_option_type(args, kwargs, "ExportUSDOption")
        ):
            return (
                f"MODAL_HAZARD_MISSING_USD_OPTIONS: {function} requires an explicit output path, "
                "ImportExportOption, and ExportUSDOption"
            )
    if (module, function) in {
        ("export_api", "ExportTurntableImages"),
        ("export_api", "ExportTurntableImagesW"),
    }:
        # Live MD 2026.1.263 supports the 1-arg ExportTurntableImages(count: int) overload
        # non-modally: it renders count frames into MD's per-PID temp folder and returns the
        # emitted PNG paths without opening a Save File dialog.
        is_nonmodal_1arg_count = (
            function == "ExportTurntableImages"
            and len(args) == 1
            and type(args[0]) is int
            and args[0] >= 1
            and not kwargs
        )
        if not is_nonmodal_1arg_count:
            path = _first_string_path(args, kwargs)
            if not path or not path.strip():
                return (
                    f"MODAL_HAZARD_MISSING_TURNTABLE_PATH: {function} without a file path opens "
                    "MD's Save File dialog"
                )
    if (module, function) in _EXPORTS_NEEDING_NONEMPTY_PATH:
        path = _first_string_path(args, kwargs)
        if not path or not path.strip():
            return (
                f"MODAL_HAZARD_EMPTY_EXPORT_PATH: {function} without a non-empty file path opens "
                "MD's Save File dialog and freezes MD"
            )
    if (module, function) in _IMPORTS_NEEDING_OPTION:
        expected_option = _IMPORTS_NEEDING_OPTION[(module, function)]
        path = _first_string_path(args, kwargs)
        if not path or not path.strip():
            return (
                f"MODAL_HAZARD_MISSING_IMPORT_OPTION_OR_PATH: {function} requires an explicit "
                "non-empty input path"
            )
        if not _has_option_type(args, kwargs, expected_option):
            return (
                f"MODAL_HAZARD_MISSING_IMPORT_OPTION_OR_PATH: {function} requires "
                f"{expected_option} to avoid MD's blocking import dialog"
            )
    for value in list(args) + list(kwargs.values()):
        if isinstance(value, dict) and isinstance(value.get("$type"), str):
            type_name = value["$type"]
            if type_name not in {"bytes", "ndarray", "tuple"} and "$repr" not in value:
                extra_keys = sorted(k for k in value if k not in {"$type", "fields"})
                if extra_keys:
                    return (
                        f"MODAL_HAZARD_UNNESTED_OPTION_FIELDS: {type_name} fields must be "
                        f"nested under 'fields' (unexpected top-level keys: {extra_keys}); "
                        "flat keys would otherwise be ignored by the dispatcher"
                    )
        if _option_type_name(value) == "ExportTechpackOption":
            fields = value.get("fields") or {}
            if fields.get("m_bShowModalProgressBar") is True:
                return (
                    "MODAL_HAZARD_PROGRESS_BAR_FLAG: ExportTechpackOption.m_bShowModalProgressBar "
                    "must be False in headless MCP dispatch"
                )
    return None

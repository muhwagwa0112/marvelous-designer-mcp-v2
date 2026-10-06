"""Refuse native calls that are known to block Marvelous Designer behind a modal dialog.

A modal dialog stops MD's main thread until a person clicks it, and every later request
queues behind it with an unknown outcome. These calls were each observed to do that on
MD 2026.x, so they are refused before dispatch with an explanation instead.
"""

from __future__ import annotations

from typing import Any

_OPTION_TYPES = {"ImportExportOption"}
_BLOCKING_CALLS = {
    # Observed 2026-10-06 on MD 2026.1.149: exporting a library (CLO-SET) fabric to .jfab
    # opened a modal "cannot export" dialog and froze MD until someone clicked it. Fabrics
    # the authoring workflow uses come from .zfab files it wrote (md_fabric_physics), so the
    # export is never needed there.
    ("fabric_api", "ExportFabric"): "edit .zfab files with md_fabric_physics instead",
    ("fabric_api", "ExportFabricW"): "edit .zfab files with md_fabric_physics instead",
}
_EXPORTS_NEEDING_OPTION = {
    ("export_api", "ExportOBJ"),
    ("export_api", "ExportOBJW"),
    ("export_api", "ExportFBX"),
    ("export_api", "ExportFBXW"),
}


def _has_option(args: list[Any], kwargs: dict[str, Any]) -> bool:
    values = list(args) + list(kwargs.values())
    return any(isinstance(v, dict) and v.get("$type") in _OPTION_TYPES for v in values)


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
    if (module, function) in _BLOCKING_CALLS:
        return (
            f"MODAL_HAZARD: {function} can open a blocking dialog in MD (library fabrics cannot "
            f"be exported) and freeze MD until someone clicks it; "
            f"{_BLOCKING_CALLS[(module, function)]}"
        )
    if (module, function) in _EXPORTS_NEEDING_OPTION and not _has_option(args, kwargs):
        return (
            f"MODAL_HAZARD: {function} without an ImportExportOption opens MD's export dialog "
            "(or hangs for the full timeout); pass {'$type': 'ImportExportOption', 'fields': {...}}"
        )
    return None

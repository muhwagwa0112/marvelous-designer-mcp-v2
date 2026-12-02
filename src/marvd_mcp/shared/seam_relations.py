"""Measured MD seam-relation JSON grammar, independent of host geometry imports."""

from __future__ import annotations

import math
from dataclasses import dataclass

EVIDENCE_ID = "sewing-probe-7e042c5e-4c0e-40c2-a10a-f16be7128b49"
SEAM_LIST_KEY = "SeamLinePairGroupList"


class SeamRelationError(ValueError):
    def __init__(self, reason_code):
        self.reason_code = reason_code
        super().__init__(reason_code)


@dataclass(frozen=True)
class ExportedSeamEnd:
    shape_id: str
    line_id: str
    direction: bool
    start_ratio: float | None
    end_ratio: float | None


@dataclass(frozen=True)
class ExportedSeam:
    name: str
    first: ExportedSeamEnd
    second: ExportedSeamEnd
    pair_count: int
    turned: bool


def _text(value, reason):
    if not isinstance(value, str) or not value:
        raise SeamRelationError(reason)
    return value


def _ratio(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise SeamRelationError("NONFINITE_COORDINATE")
    if abs(value) > 1e9:
        raise SeamRelationError("GEOMETRY_RANGE_EXCEEDED")
    if not 0 <= value <= 1:
        raise SeamRelationError("SEAM_JSON_RATIO_INVALID")
    return float(value)


def _end(entry):
    if not isinstance(entry, dict):
        raise SeamRelationError("SEAM_JSON_END_INVALID")
    direction = entry.get("Direction")
    if type(direction) is not bool:
        raise SeamRelationError("SEAM_JSON_DIRECTION_UNOBSERVED")
    length = entry.get("LengthParam") if isinstance(entry.get("LengthParam"), dict) else {}
    return ExportedSeamEnd(
        shape_id=_text(entry.get("ShapeID"), "SEAM_JSON_SHAPE_ID_INVALID"),
        line_id=_text(entry.get("LineID"), "SEAM_JSON_LINE_ID_INVALID"),
        direction=direction,
        start_ratio=_ratio(length.get("fStart")),
        end_ratio=_ratio(length.get("fEnd")),
    )


def parse_seams(payload):
    """No missing interval defaults: an omitted ratio remains unknown (None)."""
    if not isinstance(payload, dict) or not isinstance(payload.get(SEAM_LIST_KEY), list):
        raise SeamRelationError("SEAM_JSON_SEAM_LIST_MISSING")
    seams = []
    for entry in payload[SEAM_LIST_KEY]:
        if not isinstance(entry, dict):
            raise SeamRelationError("SEAM_JSON_GROUP_INVALID")
        pairs = entry.get("PairList")
        if not isinstance(pairs, list) or not pairs:
            raise SeamRelationError("SEAM_JSON_PAIR_LIST_INVALID")
        for pair in pairs:
            if not isinstance(pair, dict) or set(pair) != {"First", "Second"}:
                raise SeamRelationError("SEAM_JSON_PAIR_INVALID")
            seams.append(
                ExportedSeam(
                    name=_text(entry.get("Name"), "SEAM_JSON_GROUP_NAME_INVALID"),
                    first=_end(pair["First"]),
                    second=_end(pair["Second"]),
                    pair_count=len(pairs),
                    turned=entry.get("bIsTurned") is True,
                )
            )
    if len({seam.name for seam in seams}) != len(seams):
        raise SeamRelationError("SEAM_JSON_GROUP_NAME_DUPLICATE")
    return tuple(seams)

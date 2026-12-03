"""Validation, connectivity parsing & native DTO builders for WP-4 sewing & topstitching."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from typing import Any

from ..modal_hazards import modal_hazard
from ..sewing_ops_bindings import CLO_API_ANCHOR_POINT_ENUM
from ..shared.api_returns import SEAMLINE_PAIR_RESULT_CODES, evaluate_api_return


class SewingOpsError(ValueError):
    """Structured error raised when a sewing, seamtaping, or topstitch request is invalid."""

    def __init__(
        self,
        reason_code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(f"{reason_code}: {message}")
        self.reason_code = reason_code
        self.message = message
        self.details = dict(details or {})


SEAMLINE_RESULT_NAMES: dict[int, str] = dict(SEAMLINE_PAIR_RESULT_CODES)
VALID_ANCHOR_NAMES: frozenset[str] = frozenset(CLO_API_ANCHOR_POINT_ENUM)


def _require_nonneg_int(value: Any, label: str) -> int:
    if type(value) is not int or value < 0:
        raise SewingOpsError(
            "INVALID_INDEX",
            f"{label} must be a non-negative integer, got {value!r}",
        )
    return value


def _require_bool(value: Any, label: str) -> bool:
    if type(value) is not bool:
        raise SewingOpsError(
            "INVALID_BOOLEAN",
            f"{label} must be a bool, got {value!r}",
        )
    return value


def _require_finite_float(value: Any, label: str) -> float:
    if type(value) not in (int, float):
        raise SewingOpsError(
            "INVALID_NUMBER",
            f"{label} must be a finite number, got {value!r}",
        )
    numeric = float(value)
    if not math.isfinite(numeric):
        raise SewingOpsError(
            "INVALID_NUMBER",
            f"{label} must be finite, got {value!r}",
        )
    return numeric


def _validate_interval(interval: Sequence[float], label: str) -> tuple[float, float]:
    if not isinstance(interval, (tuple, list)) or len(interval) != 2:
        raise SewingOpsError(
            "INVALID_PARTIAL_INTERVAL",
            f"{label} must be a (start, end) 2-tuple in [0.0, 1.0]",
        )
    start = _require_finite_float(interval[0], f"{label}[0]")
    end = _require_finite_float(interval[1], f"{label}[1]")
    if start < 0.0 or end > 1.0 or start >= end:
        raise SewingOpsError(
            "INVALID_PARTIAL_INTERVAL",
            f"{label} must satisfy 0.0 <= start < end <= 1.0, got ({start}, {end})",
            details={"label": label, "start": start, "end": end},
        )
    return (start, end)


def decode_seamline_result(code: Any) -> dict[str, Any]:
    """Decode an ``AddSeamlinePairGroupPartial`` integer status using ``SeamlineResultCode``."""
    evaluation = evaluate_api_return(code, "SeamlineResultCode")
    if evaluation["api_outcome"] == "success":
        return {
            "ok": True,
            "code": 0,
            "enum_name": SEAMLINE_RESULT_NAMES[0],
            "reason_code": None,
        }
    if type(code) is int:
        enum_name = SEAMLINE_RESULT_NAMES.get(code, f"SEAMLINE_PAIR_ERROR_{code}")
    else:
        enum_name = "SEAMLINE_PAIR_ERROR_TYPE_MISMATCH"
    return {
        "ok": False,
        "code": code,
        "enum_name": enum_name,
        "reason_code": evaluation["reason_code"] or enum_name,
    }


def validate_partial_seam_request(
    pattern_a: int,
    line_a: int,
    interval_a: tuple[float, float] = (0.0, 1.0),
    rev_a: bool = False,
    pattern_b: int = 0,
    line_b: int = 0,
    interval_b: tuple[float, float] = (0.0, 1.0),
    rev_b: bool = False,
    *,
    internal_a: int | None = None,
    internal_b: int | None = None,
    length_a_mm: float | None = None,
    length_b_mm: float | None = None,
    allow_length_mismatch_ratio: float = 1.35,
    gather_or_ease: bool = False,
) -> dict[str, Any]:
    """Validate partial or full seam parameters, modal hazards, and ease/gather length ratio.

    Returns canonical overload selection and exact positional arguments for both
    ``AddSeamlinePairGroupPartial`` and ``AddSeamlinePairGroup``.
    """
    pat_a = _require_nonneg_int(pattern_a, "pattern_a")
    ln_a = _require_nonneg_int(line_a, "line_a")
    pat_b = _require_nonneg_int(pattern_b, "pattern_b")
    ln_b = _require_nonneg_int(line_b, "line_b")
    int_a = None if internal_a is None else _require_nonneg_int(internal_a, "internal_a")
    int_b = None if internal_b is None else _require_nonneg_int(internal_b, "internal_b")
    dir_a = _require_bool(rev_a, "rev_a")
    dir_b = _require_bool(rev_b, "rev_b")
    allow_gather = _require_bool(gather_or_ease, "gather_or_ease")
    iv_a = _validate_interval(interval_a, "interval_a")
    iv_b = _validate_interval(interval_b, "interval_b")

    if (pat_a, int_a, ln_a) == (pat_b, int_b, ln_b):
        raise SewingOpsError(
            "MODAL_HAZARD_SELF_SEW",
            "Refusing to sew a pattern line to itself (opens MD blocking abnormal-seam dialog)",
            details={"pattern": pat_a, "internal": int_a, "line": ln_a},
        )

    max_allowed = _require_finite_float(allow_length_mismatch_ratio, "allow_length_mismatch_ratio")
    if max_allowed < 1.0:
        raise SewingOpsError(
            "INVALID_LENGTH_RATIO_LIMIT",
            f"allow_length_mismatch_ratio must be >= 1.0, got {max_allowed}",
        )

    warnings: list[str] = []
    effective_a: float | None = None
    effective_b: float | None = None
    arc_length_ratio: float | None = None
    symmetric_ratio: float | None = None

    if length_a_mm is not None or length_b_mm is not None:
        if length_a_mm is None or length_b_mm is None:
            raise SewingOpsError(
                "INCOMPLETE_LENGTH_OBSERVATION",
                "Both length_a_mm and length_b_mm must be provided together for ratio checking",
            )
        len_a = _require_finite_float(length_a_mm, "length_a_mm")
        len_b = _require_finite_float(length_b_mm, "length_b_mm")
        if len_a <= 0.0 or len_b <= 0.0:
            raise SewingOpsError(
                "ZERO_OR_NEGATIVE_EDGE_LENGTH",
                f"Edge lengths must be strictly positive, got ({len_a}, {len_b})",
            )
        span_a = iv_a[1] - iv_a[0]
        span_b = iv_b[1] - iv_b[0]
        effective_a = len_a * span_a
        effective_b = len_b * span_b
        arc_length_ratio = effective_a / effective_b
        symmetric_ratio = max(arc_length_ratio, 1.0 / arc_length_ratio)
        if symmetric_ratio > max_allowed:
            if not allow_gather:
                raise SewingOpsError(
                    "SEAM_ARC_LENGTH_RATIO_EXCEEDED",
                    (
                        f"Effective seam arc-length ratio {arc_length_ratio:.3f} "
                        f"(symmetric {symmetric_ratio:.3f}) exceeds limit {max_allowed:.3f}; "
                        "set gather_or_ease=True to permit intentional gathering/easing"
                    ),
                    details={
                        "effective_length_a_mm": effective_a,
                        "effective_length_b_mm": effective_b,
                        "arc_length_ratio": arc_length_ratio,
                        "symmetric_ratio": symmetric_ratio,
                        "allow_length_mismatch_ratio": max_allowed,
                    },
                )
            warnings.append(
                f"EASE_OR_GATHER_RATIO_EXCEEDS_DEFAULT:{symmetric_ratio:.3f}>{max_allowed:.3f}"
            )

    swapped = False
    if int_a is None and int_b is None:
        overload = "outline_outline"
        partial_args: tuple[Any, ...] = (
            pat_a,
            ln_a,
            iv_a[0],
            iv_a[1],
            dir_a,
            pat_b,
            ln_b,
            iv_b[0],
            iv_b[1],
            dir_b,
        )
        full_args: tuple[Any, ...] = (pat_a, ln_a, pat_b, ln_b, dir_a, dir_b)
    elif int_a is None and int_b is not None:
        overload = "outline_internal"
        partial_args = (
            pat_a,
            ln_a,
            iv_a[0],
            iv_a[1],
            dir_a,
            pat_b,
            int_b,
            ln_b,
            iv_b[0],
            iv_b[1],
            dir_b,
        )
        full_args = (pat_a, ln_a, pat_b, int_b, ln_b, dir_a, dir_b)
    elif int_a is not None and int_b is None:
        # MD exposes (outline_A, internal_B) as its 2nd overload; canonicalize by swapping sides.
        swapped = True
        overload = "outline_internal"
        partial_args = (
            pat_b,
            ln_b,
            iv_b[0],
            iv_b[1],
            dir_b,
            pat_a,
            int_a,
            ln_a,
            iv_a[0],
            iv_a[1],
            dir_a,
        )
        full_args = (pat_b, ln_b, pat_a, int_a, ln_a, dir_b, dir_a)
    else:
        assert int_a is not None and int_b is not None
        overload = "internal_internal"
        partial_args = (
            pat_a,
            int_a,
            ln_a,
            iv_a[0],
            iv_a[1],
            dir_a,
            pat_b,
            int_b,
            ln_b,
            iv_b[0],
            iv_b[1],
            dir_b,
        )
        full_args = (pat_a, int_a, ln_a, pat_b, int_b, ln_b, dir_a, dir_b)

    partial_hazard = modal_hazard(
        "pattern_api", "AddSeamlinePairGroupPartial", list(partial_args), {}
    )
    if partial_hazard is not None:
        raise SewingOpsError("MODAL_HAZARD_REFUSED", partial_hazard)
    full_hazard = modal_hazard("pattern_api", "AddSeamlinePairGroup", list(full_args), {})
    if full_hazard is not None:
        raise SewingOpsError("MODAL_HAZARD_REFUSED", full_hazard)

    is_partial = iv_a != (0.0, 1.0) or iv_b != (0.0, 1.0)
    return {
        "overload": overload,
        "swapped": swapped,
        "is_partial": is_partial,
        "partial_args": list(partial_args),
        "full_args": list(full_args),
        "interval_a": iv_a,
        "interval_b": iv_b,
        "effective_length_a_mm": effective_a,
        "effective_length_b_mm": effective_b,
        "arc_length_ratio": arc_length_ratio,
        "symmetric_ratio": symmetric_ratio,
        "warnings": warnings,
    }


def _extract_member_info(item: Any) -> tuple[int | None, str | None, list[Any], list[Any]]:
    """Extract (pattern_index, pattern_name, seam_groups, attachments) from one entry."""
    if type(item) is int:
        return item, None, [], []
    if type(item) is str:
        if item.isdigit():
            return int(item), item, [], []
        return None, item, [], []
    if isinstance(item, Mapping):
        idx = None
        for key in ("patternIndex", "pattern_index", "PatternIndex", "index", "id"):
            val = item.get(key)
            if type(val) is int and val >= 0:
                idx = val
                break
            if isinstance(val, str) and val.isdigit():
                idx = int(val)
                break
        name = None
        for key in ("patternName", "pattern_name", "PatternName", "name", "Name"):
            val = item.get(key)
            if isinstance(val, str) and val:
                name = val
                break
        seams: list[Any] = []
        for key in ("seamGroups", "seam_groups", "seamlines", "SeamlinePairGroups"):
            val = item.get(key)
            if isinstance(val, list):
                seams.extend(val)
        attachments: list[Any] = []
        for key in ("attachments", "Attachments"):
            val = item.get(key)
            if isinstance(val, list):
                attachments.extend(val)
        return idx, name, seams, attachments
    return None, None, [], []


def parse_connectivity_json(raw: str | Mapping[str, Any] | Sequence[Any]) -> dict[str, Any]:
    """Parse ``GetPatternGroupsBySeamlineConnectivity`` JSON into normalized graph components.

    Replaces deprecated ``ExportPatternJSON`` for connected-component and isolated-panel
    inspection on MD 2026.1.263+.
    """
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise SewingOpsError("CONNECTIVITY_JSON_INVALID", "Connectivity JSON string is empty")
        try:
            parsed: Any = json.loads(text)
        except ValueError as exc:
            raise SewingOpsError(
                "CONNECTIVITY_JSON_INVALID",
                f"Failed to parse connectivity JSON: {exc}",
            ) from exc
    elif isinstance(raw, (Mapping, list, tuple)):
        parsed = raw
    else:
        raise SewingOpsError(
            "CONNECTIVITY_JSON_INVALID",
            f"Unsupported connectivity payload type: {type(raw).__name__}",
        )

    raw_groups: list[tuple[str, Any]] = []
    explicit_isolated: list[Any] = []
    explicit_seam_groups: list[Any] = []

    if isinstance(parsed, (list, tuple)):
        for i, entry in enumerate(parsed):
            raw_groups.append((f"group_{i}", entry))
    elif isinstance(parsed, Mapping):
        group_container = None
        for key in (
            "groups",
            "Groups",
            "patternGroups",
            "PatternGroups",
            "connectedGroups",
            "ConnectedGroups",
            "connected_components",
            "components",
        ):
            if key in parsed and isinstance(parsed[key], (list, dict)):
                group_container = parsed[key]
                break
        for key in ("isolated", "isolatedPanels", "isolated_panels", "unconnected"):
            if isinstance(parsed.get(key), list):
                explicit_isolated.extend(parsed[key])
        for key in ("seamGroups", "seam_groups", "SeamlinePairGroups"):
            if isinstance(parsed.get(key), list):
                explicit_seam_groups.extend(parsed[key])

        if isinstance(group_container, list):
            for i, entry in enumerate(group_container):
                gid = f"group_{i}"
                if isinstance(entry, Mapping):
                    for id_key in ("groupId", "group_id", "id", "name", "Name"):
                        if entry.get(id_key) is not None:
                            gid = str(entry[id_key])
                            break
                raw_groups.append((gid, entry))
        elif isinstance(group_container, Mapping):
            for gid, entry in group_container.items():
                raw_groups.append((str(gid), entry))
        elif group_container is None:
            # Handle direct map of group_id -> member list (e.g. {"0": [0, 1], "1": [2]})
            for gid, entry in parsed.items():
                if gid in {
                    "isolated",
                    "isolatedPanels",
                    "isolated_panels",
                    "unconnected",
                    "seamGroups",
                    "seam_groups",
                    "SeamlinePairGroups",
                }:
                    continue
                if isinstance(entry, (list, Mapping)):
                    raw_groups.append((str(gid), entry))
    else:
        raise SewingOpsError(
            "CONNECTIVITY_JSON_INVALID",
            f"Connectivity JSON root must be an object or array, got {type(parsed).__name__}",
        )

    connected_components: list[dict[str, Any]] = []
    isolated_panels: list[dict[str, Any]] = []
    seam_groups_seen: list[Any] = list(explicit_seam_groups)
    all_pattern_tokens: set[str] = set()

    for gid, entry in raw_groups:
        members: list[Any]
        group_attachments: list[Any] = []
        group_components: list[Any] = []
        if isinstance(entry, list):
            members = entry
        elif isinstance(entry, Mapping):
            members = []
            for mkey in ("patterns", "Patterns", "patternList", "patternIndices", "members"):
                if isinstance(entry.get(mkey), list):
                    members = entry[mkey]
                    break
            if isinstance(entry.get("attachments"), list):
                group_attachments.extend(entry["attachments"])
            if isinstance(entry.get("components"), list):
                group_components.extend(entry["components"])
            for skey in ("seamGroups", "seam_groups", "seamlineGroups"):
                if isinstance(entry.get(skey), list):
                    seam_groups_seen.extend(entry[skey])
        else:
            members = [entry]

        indices: list[int] = []
        names: list[str] = []
        member_records: list[dict[str, Any]] = []
        for member in members:
            idx, name, mseams, mattach = _extract_member_info(member)
            seam_groups_seen.extend(mseams)
            group_attachments.extend(mattach)
            if idx is not None and idx not in indices:
                indices.append(idx)
            if name is not None and name not in names:
                names.append(name)
            token = f"idx:{idx}" if idx is not None else f"name:{name}"
            if idx is not None or name is not None:
                all_pattern_tokens.add(token)
                member_records.append({"pattern_index": idx, "pattern_name": name})

        indices.sort()
        names.sort()
        comp = {
            "group_id": gid,
            "pattern_indices": indices,
            "pattern_names": names,
            "patterns": member_records,
            "attachments": group_attachments,
            "components": group_components,
            "size": len(member_records),
        }
        connected_components.append(comp)
        if len(member_records) == 1:
            isolated_panels.append(member_records[0])

    for iso in explicit_isolated:
        idx, name, mseams, _ = _extract_member_info(iso)
        seam_groups_seen.extend(mseams)
        rec = {"pattern_index": idx, "pattern_name": name}
        if rec not in isolated_panels and (idx is not None or name is not None):
            isolated_panels.append(rec)
            token = f"idx:{idx}" if idx is not None else f"name:{name}"
            all_pattern_tokens.add(token)

    dedup_seams: list[Any] = []
    for item in seam_groups_seen:
        if item not in dedup_seams:
            dedup_seams.append(item)

    return {
        "connected_components": connected_components,
        "isolated_panels": isolated_panels,
        "seam_groups": dedup_seams,
        "component_count": len(connected_components),
        "isolated_count": len(isolated_panels),
        "total_patterns_observed": len(all_pattern_tokens),
        "raw_shape": type(parsed).__name__,
    }


def build_topstitch_line_payload(
    line_number: int,
    start_xy: Sequence[float],
    end_xy: Sequence[float],
    anchor_name: str = "CLOAPI_ANCHOR_CENTER",
) -> dict[str, Any]:
    """Build V4 ``$codec`` native/enum payload for ``PlaceTopstitchOnInternalLine``."""
    ln = _require_nonneg_int(line_number, "line_number")
    if not isinstance(start_xy, (tuple, list)) or len(start_xy) != 2:
        raise SewingOpsError("INVALID_POINT", "start_xy must be a 2-tuple (x, y)")
    if not isinstance(end_xy, (tuple, list)) or len(end_xy) != 2:
        raise SewingOpsError("INVALID_POINT", "end_xy must be a 2-tuple (x, y)")
    sx = _require_finite_float(start_xy[0], "start_xy[0]")
    sy = _require_finite_float(start_xy[1], "start_xy[1]")
    ex = _require_finite_float(end_xy[0], "end_xy[0]")
    ey = _require_finite_float(end_xy[1], "end_xy[1]")
    if math.hypot(ex - sx, ey - sy) == 0.0:
        raise SewingOpsError(
            "DEGENERATE_TOPSTITCH_LINE",
            "start_xy and end_xy must define a non-zero length line segment",
        )
    if not isinstance(anchor_name, str) or anchor_name not in VALID_ANCHOR_NAMES:
        raise SewingOpsError(
            "INVALID_ANCHOR_POINT",
            f"anchor_name must be one of {sorted(VALID_ANCHOR_NAMES)}, got {anchor_name!r}",
        )
    return {
        "line": {
            "$codec": "native",
            "type": "CloApiLine",
            "fields": {
                "lineNumber": ln,
                "start": {
                    "$codec": "native",
                    "type": "CloApiPoint",
                    "fields": {"x": sx, "y": sy},
                },
                "end": {
                    "$codec": "native",
                    "type": "CloApiPoint",
                    "fields": {"x": ex, "y": ey},
                },
            },
        },
        "anchor": {
            "$codec": "enum",
            "type": "CloApiAnchorPoint",
            "name": anchor_name,
        },
    }


def validate_seamtaping_request(
    pattern_index: int,
    line_index: int,
    *,
    enabled: bool = True,
    width_mm: float | None = 10.0,
) -> dict[str, Any]:
    """Validate pattern/line indices and stay-tape seamtaping width."""
    pat = _require_nonneg_int(pattern_index, "pattern_index")
    ln = _require_nonneg_int(line_index, "line_index")
    flag = _require_bool(enabled, "enabled")
    width: float | None = None
    if width_mm is not None:
        width = _require_finite_float(width_mm, "width_mm")
        if width <= 0.0:
            raise SewingOpsError(
                "INVALID_SEAMTAPING_WIDTH",
                f"width_mm must be > 0, got {width}",
            )
    return {"pattern_index": pat, "line_index": ln, "enabled": flag, "width_mm": width}


def validate_topstitch_rgba(rgba: Sequence[int]) -> tuple[int, int, int, int]:
    """Validate a 4-channel 0..255 integer RGBA tuple for ``SetTopStitchColor``."""
    if not isinstance(rgba, (tuple, list)) or len(rgba) != 4:
        raise SewingOpsError("INVALID_TOPSTITCH_RGBA", "color_rgba must be a 4-tuple (r, g, b, a)")
    channels: list[int] = []
    for idx, ch in enumerate(rgba):
        if type(ch) is not int or not 0 <= ch <= 255:
            raise SewingOpsError(
                "INVALID_TOPSTITCH_RGBA",
                f"color_rgba[{idx}] must be an integer in 0..255, got {ch!r}",
            )
        channels.append(ch)
    return (channels[0], channels[1], channels[2], channels[3])

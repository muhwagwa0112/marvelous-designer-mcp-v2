"""Pure pattern-index, deletion-order, area-conservation & bbox helpers (WP-3)."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import Any

_NUMERIC_RE = re.compile(
    r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(?:[A-Za-z%]+)?\s*$"
)


def _finite_positive(value: Any, *, label: str) -> float:
    if type(value) not in (int, float) or not math.isfinite(float(value)) or float(value) <= 0.0:
        raise ValueError(f"PATTERN_OPS_POSITIVE_NUMBER_REQUIRED:{label}")
    return float(value)


def resolve_pattern_index_map(names: Sequence[str]) -> dict[str, int]:
    """Build a unique ``name -> index`` mapping from the current MD pattern catalog.

    Raises ``ValueError`` if any name is empty/non-string or duplicated so ambiguous
    pattern references fail closed instead of targeting the wrong piece.
    """
    mapping: dict[str, int] = {}
    for index, name in enumerate(names):
        if type(name) is not str or not name.strip():
            raise ValueError(f"PATTERN_NAME_INVALID_AT_INDEX:{index}")
        if name in mapping:
            raise ValueError(f"DUPLICATE_PATTERN_NAME:{name}:indices={mapping[name]},{index}")
        mapping[name] = index
    return mapping


def resolve_pattern_ref(ref: int | str, current_names: Sequence[str]) -> tuple[int, str]:
    """Resolve a pattern reference (index or unique name) against ``current_names``."""
    if type(ref) is int:
        if not (0 <= ref < len(current_names)):
            raise ValueError(f"PATTERN_INDEX_OUT_OF_RANGE:{ref}:count={len(current_names)}")
        name = current_names[ref]
        if type(name) is not str or not name.strip():
            raise ValueError(f"PATTERN_NAME_INVALID_AT_INDEX:{ref}")
        return ref, name
    if type(ref) is str:
        if not ref.strip():
            raise ValueError("PATTERN_REF_EMPTY")
        index_map = resolve_pattern_index_map(current_names)
        if ref not in index_map:
            raise ValueError(f"PATTERN_NAME_NOT_FOUND:{ref}")
        return index_map[ref], ref
    raise ValueError(f"PATTERN_REF_TYPE_INVALID:{type(ref).__name__}")


def plan_descending_deletion(
    target_refs: Sequence[int | str],
    current_names: Sequence[str],
) -> dict[str, Any]:
    """Plan safe multi-pattern deletion in strictly descending index order.

    Deleting index ``i`` in Marvelous Designer shifts all indices ``> i`` down by 1.
    Sorting target indices strictly descending guarantees every ``DeletePatternPiece``
    call targets the exact intended pattern piece without index drift.
    """
    if not target_refs:
        raise ValueError("DELETE_TARGETS_EMPTY")
    if not current_names:
        raise ValueError("PATTERN_CATALOG_EMPTY")
    # Ensure names are valid; if any ref is a string, duplicate names fail closed.
    index_map: dict[str, int] | None = None
    resolved_pairs: list[tuple[int, str]] = []
    seen_indices: set[int] = set()

    for ref in target_refs:
        if type(ref) is str:
            if index_map is None:
                index_map = resolve_pattern_index_map(current_names)
            if ref not in index_map:
                raise ValueError(f"PATTERN_NAME_NOT_FOUND:{ref}")
            idx = index_map[ref]
            name = ref
        elif type(ref) is int:
            if not (0 <= ref < len(current_names)):
                raise ValueError(f"PATTERN_INDEX_OUT_OF_RANGE:{ref}:count={len(current_names)}")
            idx = ref
            name = current_names[ref]
            if type(name) is not str or not name.strip():
                raise ValueError(f"PATTERN_NAME_INVALID_AT_INDEX:{ref}")
        else:
            raise ValueError(f"PATTERN_REF_TYPE_INVALID:{type(ref).__name__}")
        if idx in seen_indices:
            raise ValueError(f"DELETE_DUPLICATE_TARGET_INDEX:{idx}")
        seen_indices.add(idx)
        resolved_pairs.append((idx, name))

    ordered = sorted(resolved_pairs, key=lambda pair: pair[0], reverse=True)
    expected_remaining = [name for idx, name in enumerate(current_names) if idx not in seen_indices]
    return {
        "ordered_indices": [idx for idx, _ in ordered],
        "ordered_names": [name for _, name in ordered],
        "expected_remaining_names": expected_remaining,
        "before_count": len(current_names),
        "expected_after_count": len(expected_remaining),
    }


def verify_unfold_area(
    before_area: float,
    after_area: float,
    *,
    rel_tol: float = 0.02,
) -> dict[str, Any]:
    """Verify that unfolding a half-pattern doubles its 2D area within ``rel_tol``."""
    before = _finite_positive(before_area, label="before_area")
    after = _finite_positive(after_area, label="after_area")
    tol = _finite_positive(rel_tol, label="rel_tol")
    expected = 2.0 * before
    ratio = after / before
    rel_error = abs(after - expected) / expected
    return {
        "passed": rel_error <= tol,
        "before_area": before,
        "after_area": after,
        "expected_area": expected,
        "ratio": round(ratio, 6),
        "rel_error": round(rel_error, 6),
        "rel_tol": tol,
    }


def verify_cut_conservation(
    before_area: float,
    after_areas: Sequence[float],
    *,
    rel_tol: float = 0.02,
) -> dict[str, Any]:
    """Verify that cutting a pattern conserves total 2D area across the split panels."""
    before = _finite_positive(before_area, label="before_area")
    tol = _finite_positive(rel_tol, label="rel_tol")
    if len(after_areas) < 2:
        raise ValueError("CUT_CONSERVATION_MIN_TWO_PANELS_REQUIRED")
    cleaned = [
        _finite_positive(area, label=f"after_areas[{i}]") for i, area in enumerate(after_areas)
    ]
    total_after = sum(cleaned)
    rel_error = abs(total_after - before) / before
    return {
        "passed": rel_error <= tol,
        "before_area": before,
        "after_areas": cleaned,
        "after_area_sum": round(total_after, 6),
        "rel_error": round(rel_error, 6),
        "rel_tol": tol,
    }


def _parse_numeric_field(value: Any, *, key: str) -> float:
    if type(value) in (int, float):
        num = float(value)
    elif isinstance(value, str):
        match = _NUMERIC_RE.match(value)
        if not match:
            raise ValueError(f"BBOX_FIELD_NOT_NUMERIC:{key}:{value!r}")
        num = float(match.group(1))
    else:
        raise ValueError(f"BBOX_FIELD_TYPE_INVALID:{key}:{type(value).__name__}")
    if not math.isfinite(num):
        raise ValueError(f"BBOX_FIELD_NON_FINITE:{key}")
    return num


def parse_bbox_dict(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Parse MD ``GetBoundingBoxOfPattern`` ``Dict[str, str]`` into typed floats.

    Normalizes ``width`` and ``height`` (accepting case variants and optional unit
    suffixes like ``"420.5 mm"``), preserves extra bounds (``min_x``, ``max_x``,
    ``min_y``, ``max_y``) and optional ``pattern_name``.
    """
    if not isinstance(raw, Mapping) or not raw:
        raise ValueError("BBOX_DICT_EMPTY_OR_INVALID")
    lowered = {str(k).strip().lower(): (str(k), v) for k, v in raw.items()}

    width_entry = lowered.get("width")
    height_entry = lowered.get("height")
    if width_entry is None or height_entry is None:
        # Derive width/height from minX/maxX/minY/maxY if provided instead.
        min_x_e = lowered.get("minx") or lowered.get("min_x")
        max_x_e = lowered.get("maxx") or lowered.get("max_x")
        min_y_e = lowered.get("miny") or lowered.get("min_y")
        max_y_e = lowered.get("maxy") or lowered.get("max_y")
        if not (min_x_e and max_x_e and min_y_e and max_y_e):
            raise ValueError(f"BBOX_DIMENSIONS_MISSING:keys={sorted(raw.keys())}")
        min_x = _parse_numeric_field(min_x_e[1], key=min_x_e[0])
        max_x = _parse_numeric_field(max_x_e[1], key=max_x_e[0])
        min_y = _parse_numeric_field(min_y_e[1], key=min_y_e[0])
        max_y = _parse_numeric_field(max_y_e[1], key=max_y_e[0])
        width = max_x - min_x
        height = max_y - min_y
    else:
        width = _parse_numeric_field(width_entry[1], key=width_entry[0])
        height = _parse_numeric_field(height_entry[1], key=height_entry[0])

    if width < 0.0 or height < 0.0:
        raise ValueError(f"BBOX_NEGATIVE_DIMENSIONS:width={width},height={height}")

    parsed: dict[str, Any] = {
        "width": width,
        "height": height,
        "raw": {str(k): v for k, v in raw.items()},
    }
    for alias_key, out_key in (
        ("minx", "min_x"),
        ("min_x", "min_x"),
        ("maxx", "max_x"),
        ("max_x", "max_x"),
        ("miny", "min_y"),
        ("min_y", "min_y"),
        ("maxy", "max_y"),
        ("max_y", "max_y"),
    ):
        if alias_key in lowered and out_key not in parsed:
            orig_k, val = lowered[alias_key]
            parsed[out_key] = _parse_numeric_field(val, key=orig_k)
    for name_key in ("patternname", "pattern_name", "name"):
        if name_key in lowered and isinstance(lowered[name_key][1], str):
            parsed["pattern_name"] = lowered[name_key][1]
            break
    return parsed

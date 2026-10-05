"""Scalar same-call readbacks for a fixed set of reviewed native primitives."""

import math

from .graphic_catalog import (
    GRAPHIC_FACE_MAPPINGS,
    catalog_addition,
    graphic_face,
    graphic_json_status,
    parse_style_catalog,
)

ADAPTERS = {
    "graphic_style_created",
    "graphic_item_added",
    "segment_topstitch_added",
    "trim_style_imported",
}


def _count(value):
    if type(value) is not int or not 0 <= value <= 16383:
        raise ValueError("ADVANCED_PRIMITIVE_COUNT_INVALID")
    return value


def _name(value):
    if type(value) is not str or not value:
        raise ValueError("ADVANCED_PRIMITIVE_NAME_INVALID")
    return value


def prepare_advanced_readback(operation, adapter, load_module):
    expected = {
        "graphic_style_created": ("import_api", "ImportGraphicStyleFromImage"),
        "graphic_item_added": ("utility_api", "AddGraphicStyleToPattern"),
        "segment_topstitch_added": ("pattern_api", "AddSegmentTopstitch"),
        "trim_style_imported": ("import_api", "ImportTrim"),
    }
    route = (operation["module"], operation["function"])
    if operation["kind"] != "api" or (
        route != expected[adapter]
        and not (
            adapter == "graphic_item_added"
            and route == ("utility_api", "AddGraphicStyleToPatternV2")
        )
    ):
        raise ValueError("READBACK_CONTRACT_MISMATCH")
    utility = load_module("utility_api")
    args = operation["args"]
    if adapter in {"graphic_style_created", "trim_style_imported"}:
        trim = adapter == "trim_style_imported"
        read_catalog = (
            utility.GetTrimStyleListWithIndex if trim else utility.GetGraphicStyleListWithIndex
        )
        before = parse_style_catalog(read_catalog())

        def observe(value):
            after = parse_style_catalog(read_catalog())
            change = catalog_addition(before, after)
            index = change["style_index"]
            matched = (value is None if trim else value is True) and change["matched"]
            return {
                "matched": matched,
                "changed": after != before,
                "observation": {
                    "adapter": adapter,
                    "domain": "trim" if trim else "graphic_style",
                    "before_count": len(before),
                    "after_count": len(after),
                    **{key: item for key, item in change.items() if key != "matched"},
                    "style_index_readback": index,
                    "catalog_source": "GetTrimStyleListWithIndex"
                    if trim
                    else "GetGraphicStyleListWithIndex",
                    "scope": "Object Browser style entry only; placed instance not proven",
                    "placed_instance_verified": False,
                },
                "artifacts": [],
            }

        return observe
    if adapter == "graphic_item_added":
        if len(args) != 9:
            raise ValueError("GRAPHIC_PLACEMENT_ARGUMENTS_REQUIRED")
        pattern, index = args[:2]
        catalog = parse_style_catalog(utility.GetGraphicStyleListWithIndex())
        if (
            type(pattern) is not int
            or pattern < 0
            or type(index) is not int
            or index not in catalog
        ):
            raise ValueError("GRAPHIC_TARGET_INDEX_INVALID")
        face = graphic_face(args[6])
        if (
            any(
                type(args[i]) not in (int, float) or not math.isfinite(args[i])
                for i in (2, 3, 4, 5, 7, 8)
            )
            or args[4] <= 0
            or args[5] <= 0
        ):
            raise ValueError("GRAPHIC_PLACEMENT_DIMENSIONS_INVALID")
        label = catalog[index]
        patterns = load_module("pattern_api")
        pattern_count = _count(patterns.GetPatternCount())
        if pattern >= pattern_count:
            raise ValueError("GRAPHIC_PATTERN_TARGET_STALE")
        pattern_name = _name(patterns.GetPatternPieceName(pattern))
        before = _count(utility.GetTotalGraphicItemQuantity())

        def observe(value):
            after = _count(utility.GetTotalGraphicItemQuantity())
            current_catalog = parse_style_catalog(utility.GetGraphicStyleListWithIndex())
            current = current_catalog.get(index)
            v2 = operation["function"] == "AddGraphicStyleToPatternV2"
            status = graphic_json_status(value) if v2 else None
            succeeded = status is not None and status.lower() == "success" if v2 else value is True
            return {
                "matched": succeeded
                and after == before + 1
                and current_catalog == catalog
                and patterns.GetPatternCount() == pattern_count
                and patterns.GetPatternPieceName(pattern) == pattern_name,
                "changed": after != before or current_catalog != catalog,
                "observation": {
                    "adapter": adapter,
                    "domain": "graphic",
                    "pattern_index": pattern,
                    "before_count": before,
                    "after_count": after,
                    "style_index": index,
                    "style_name": current,
                    "style_index_readback": index if current == label else None,
                    "native_status": status,
                    "requested_placement": dict(
                        zip(
                            ("x", "y", "width", "height", "face_raw", "z_offset", "angle"),
                            args[2:],
                            strict=False,
                        )
                    ),
                    "face_raw": face,
                    "known_face_mappings": GRAPHIC_FACE_MAPPINGS,
                    "placement_verified": False,
                    "scope": "native item quantity and selected style; position not inferred",
                },
                "artifacts": [],
            }

        return observe
    module = load_module("pattern_api")
    pattern, line, style = args
    if any(type(v) is not int or v < 0 for v in (pattern, line, style)) or style >= _count(
        utility.GetTopStitchCount(False)
    ):
        raise ValueError("TOPSTITCH_TARGET_INDEX_INVALID")
    label = _name(utility.GetTopStitchName(style))
    pattern_count = _count(module.GetPatternCount())
    if pattern >= pattern_count:
        raise ValueError("TOPSTITCH_PATTERN_TARGET_STALE")
    pattern_name = _name(module.GetPatternPieceName(pattern))
    if utility.GetTopStitchIndex(label) != style:
        raise ValueError("TOPSTITCH_STYLE_IDENTITY_MISMATCH")
    before = _count(module.GetPatternAssignedTopstitchCount(pattern))

    def observe(value):
        after = _count(module.GetPatternAssignedTopstitchCount(pattern))
        actual = (
            module.GetPatternAssignedTopstitchStyleIndex(pattern, before)
            if after == before + 1
            else None
        )
        return {
            "matched": value is True
            and after == before + 1
            and type(actual) is int
            and actual == style
            and module.GetPatternCount() == pattern_count
            and module.GetPatternPieceName(pattern) == pattern_name,
            "changed": after != before,
            "observation": {
                "adapter": adapter,
                "domain": "stitch",
                "pattern_index": pattern,
                "line_index": line,
                "before_count": before,
                "after_count": after,
                "assigned_index": before,
                "style_index": style,
                "style_name": label,
                "style_index_readback": actual,
            },
            "artifacts": [],
        }

    return observe

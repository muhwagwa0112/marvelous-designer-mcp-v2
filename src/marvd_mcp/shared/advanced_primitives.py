"""Scalar same-call readbacks for a fixed set of reviewed native primitives."""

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
    if (
        operation["kind"] != "api"
        or (operation["module"], operation["function"]) != expected[adapter]
    ):
        raise ValueError("READBACK_CONTRACT_MISMATCH")
    utility = load_module("utility_api")
    args = operation["args"]
    if adapter in {"graphic_style_created", "trim_style_imported"}:
        trim = adapter == "trim_style_imported"
        count = (lambda: utility.GetTrimStyleCount(False)) if trim else utility.GetGraphicStyleCount
        name = utility.GetTrimStyleName if trim else utility.GetGraphicStyleName
        before = _count(count())
        names = [_name(name(i)) for i in range(before)]

        def observe(value):
            after = _count(count())
            current = [_name(name(i)) for i in range(after)]
            index = before if after == before + 1 else None
            label = current[index] if index is not None else None
            reverse = utility.GetTrimStyleIndex(label) if trim and label is not None else index
            matched = (
                (value is None if trim else value is True)
                and after == before + 1
                and current[:before] == names
                and type(reverse) is int
                and reverse == index
            )
            return {
                "matched": matched,
                "changed": after != before,
                "observation": {
                    "adapter": adapter,
                    "domain": "trim" if trim else "graphic_style",
                    "before_count": before,
                    "after_count": after,
                    "style_index": index,
                    "style_name": label,
                    "style_index_readback": reverse,
                },
                "artifacts": [],
            }

        return observe
    if adapter == "graphic_item_added":
        pattern, index = args[:2]
        if (
            type(pattern) is not int
            or pattern < 0
            or type(index) is not int
            or not 0 <= index < _count(utility.GetGraphicStyleCount())
        ):
            raise ValueError("GRAPHIC_TARGET_INDEX_INVALID")
        label = _name(utility.GetGraphicStyleName(index))
        patterns = load_module("pattern_api")
        pattern_count = _count(patterns.GetPatternCount())
        if pattern >= pattern_count:
            raise ValueError("GRAPHIC_PATTERN_TARGET_STALE")
        pattern_name = _name(patterns.GetPatternPieceName(pattern))
        before = _count(utility.GetTotalGraphicItemQuantity())

        def observe(value):
            after = _count(utility.GetTotalGraphicItemQuantity())
            current = _name(utility.GetGraphicStyleName(index))
            return {
                "matched": value is True
                and after == before + 1
                and current == label
                and patterns.GetPatternCount() == pattern_count
                and patterns.GetPatternPieceName(pattern) == pattern_name,
                "changed": after != before,
                "observation": {
                    "adapter": adapter,
                    "domain": "graphic",
                    "pattern_index": pattern,
                    "before_count": before,
                    "after_count": after,
                    "style_index": index,
                    "style_name": current,
                    "style_index_readback": index,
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

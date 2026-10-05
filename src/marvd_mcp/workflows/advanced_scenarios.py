"""Owned scalar graphic/trim/topstitch operations through existing NativeSession."""

import math

from ..advanced_primitive_profiles import FAMILIES
from ..geometry_inspection import inspect_pattern_geometry
from ..shared.codec import NativeCodec
from ..shared.graphic_catalog import graphic_face, parse_style_catalog


def run_advanced_primitives(runner, payload):
    domain = payload["domain"]
    if domain not in FAMILIES:
        raise ValueError("FINAL_REVIEWED_RETOPOLOGY_OBSERVER_UNAVAILABLE")
    session = runner.session
    placement_function = "AddGraphicStyleToPattern"
    if domain == "graphic":
        # Style reassignment resets position and dimensions in MD. This workflow
        # creates new placements only; it has no verified instance-addressed
        # geometry restoration and must never guess an item index from a count.
        if (
            payload.get("reassign")
            or payload.get("preserve_placement")
            or "graphic_index" in payload
            or "existing_graphic_index" in payload
            or payload.get("operation", "add") != "add"
        ):
            raise ValueError("GRAPHIC_STYLE_REASSIGNMENT_RESETS_PLACEMENT_UNSUPPORTED")
        if "api.utility_api.AddGraphicStyleToPatternV2" in session.bridge.bindings:
            placement_function = "AddGraphicStyleToPatternV2"
    runner.require(
        *(
            "api." + name
            for name in FAMILIES[domain]
            if name
            not in {
                "utility_api.AddGraphicStyleToPattern",
                "utility_api.AddGraphicStyleToPatternV2",
            }
            or name == "utility_api." + placement_function
        )
    )
    if domain in {"graphic", "stitch"}:
        snapshot = session.inspect().value
        matches = [
            p
            for p in snapshot["patterns"]
            if p["name"] == payload["pattern_name"] and p["resolution"] == "resolved"
        ]
        if len(matches) != 1:
            raise ValueError("ADVANCED_PRIMITIVE_PATTERN_AMBIGUOUS")
        target = matches[0]
    if domain == "graphic":
        # Existing fixture callers retain the deliberate tiny placement. Product
        # callers may supply all placement fields, never a partial restoration.
        placement = payload.get(
            "placement",
            {
                "x": 0.0,
                "y": 0.0,
                "width": 10.0,
                "height": 10.0,
                "face": 0,
                "z_offset": 0.0,
                "angle": 0.0,
            },
        )
        fields = ("x", "y", "width", "height", "face", "z_offset", "angle")
        if type(placement) is not dict or set(placement) != set(fields):
            raise ValueError("GRAPHIC_EXPLICIT_PLACEMENT_REQUIRED")
        values = [placement[field] for field in fields]
        values[4] = graphic_face(values[4], payload.get("face_mapping"))
        for position in (0, 1, 2, 3, 5, 6):
            value = values[position]
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError("GRAPHIC_PLACEMENT_DIMENSIONS_INVALID")
            values[position] = float(value)
        if values[2] <= 0 or values[3] <= 0:
            raise ValueError("GRAPHIC_PLACEMENT_DIMENSIONS_INVALID")
        source = runner.source(payload["source"])
        runner.call("import_api", "ImportGraphicStyleFromImage", [str(source)])
        imported = NativeCodec().decode(runner.report["native_results"][-1]["result"])[
            "postcondition"
        ]
        index = imported["style_index"]
        catalog = parse_style_catalog(runner.call("utility_api", "GetGraphicStyleListWithIndex"))
        if type(index) is not int or catalog.get(index) != imported["style_name"]:
            raise ValueError("GRAPHIC_STYLE_IDENTITY_CHANGED")
        # Explicit placement inputs do not constitute visual/geometry readback.
        runner.call(
            "utility_api",
            placement_function,
            [target["index"], index, *values],
        )
    elif domain == "trim":
        source = runner.source(payload["source"])
        runner.call("import_api", "ImportTrim", [str(source), False])
    else:
        count = runner.call("utility_api", "GetTopStitchCount", [False])
        if type(count) is not int or not 1 <= count <= 16383:
            raise ValueError("TOPSTITCH_NATIVE_STYLE_UNAVAILABLE")
        # Index zero is used only after native count/name/reverse-index validation.
        label = runner.call("utility_api", "GetTopStitchName", [0])
        style = runner.call("utility_api", "GetTopStitchIndex", [label])
        if type(style) is not int or not 0 <= style < count:
            raise ValueError("TOPSTITCH_NATIVE_STYLE_IDENTITY_INVALID")
        geometry = inspect_pattern_geometry(session, target["ref"])
        runner.report["native_results"].extend(geometry["native_receipts"])
        edges = geometry["geometry"]["outline"]["edges"]
        line = payload.get("line_index", edges[0]["segment_index"])
        if type(line) is not int or line not in {e["segment_index"] for e in edges}:
            raise ValueError("TOPSTITCH_NATIVE_EDGE_UNRESOLVED")
        runner.call("pattern_api", "AddSegmentTopstitch", [target["index"], line, style])
    receipt = runner.report["native_results"][-1]
    post = NativeCodec().decode(receipt["result"])["postcondition"]
    if post["domain"] != domain:
        raise ValueError("ADVANCED_PRIMITIVE_READBACK_DOMAIN_MISMATCH")
    runner.report["advanced_observation"] = {
        **post,
        "kind": "native_primitive",
        "native_request_id": receipt["request_id"],
    }

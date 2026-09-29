"""Owned scalar graphic/trim/topstitch operations through existing NativeSession."""

from ..advanced_primitive_profiles import FAMILIES
from ..geometry_inspection import inspect_pattern_geometry
from ..shared.codec import NativeCodec


def run_advanced_primitives(runner, payload):
    domain = payload["domain"]
    if domain not in FAMILIES:
        raise ValueError("FINAL_REVIEWED_RETOPOLOGY_OBSERVER_UNAVAILABLE")
    runner.require(*("api." + name for name in FAMILIES[domain]))
    session = runner.session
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
        source = runner.source(payload["source"])
        runner.call("import_api", "ImportGraphicStyleFromImage", [str(source)])
        imported = NativeCodec().decode(runner.report["native_results"][-1]["result"])[
            "postcondition"
        ]
        index = imported["style_index"]
        label = runner.call("utility_api", "GetGraphicStyleName", [index])
        if label != imported["style_name"]:
            raise ValueError("GRAPHIC_STYLE_IDENTITY_CHANGED")
        # Deliberate tiny fixture; no position/visual-quality success is inferred.
        runner.call(
            "utility_api",
            "AddGraphicStyleToPattern",
            [target["index"], index, 0.0, 0.0, 10.0, 10.0, 0, 0.0, 0.0],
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

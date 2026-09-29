"""Observe what a spline/Bezier vertex type means for CreatePatternWithPoints.

WP10 experiment: the API list documents each vertex as (X, Y, VertexType) with 0=straight,
2=spline and 3=Bezier, but never says how control points are grouped. This probe creates one
closed rectangle whose second vertex is typed 2, reads the native result back, and - only if
that succeeded - repeats with a type-3 vertex. The native readback (point/line inventory plus
per-line type and length) and MD own pattern JSON are recorded; no codec is inferred beyond
the observed data.

--stop-before-restore leaves the created geometry in place so the operator restore path can be
exercised against a real mutation; otherwise the checkpoint is restored in-run and verified.
"""

import argparse
import json
from pathlib import Path
from uuid import uuid4

from marvd_mcp.atomic import sha256_file
from marvd_mcp.bootstrap import create_v3_runtime
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.shared.codec import NativeCodec, canonical_bytes

RECT = [[0.0, 0.0], [100.0, 0.0], [100.0, 150.0], [0.0, 150.0]]
CANDIDATES = (("spline_vertex", 2), ("bezier_vertex", 3))


def jsonable(value):
    if isinstance(value, tuple):
        return [jsonable(item) for item in value]
    if isinstance(value, dict):
        return {key: jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [jsonable(item) for item in value]
    return value


def api(capability, module, function, args, preconditions=()):
    return {
        "kind": "api",
        "capability_id": capability,
        "module": module,
        "function": function,
        "workflow": None,
        "args": list(args),
        "kwargs": {},
    }


def call(session, function, args, preconditions):
    return session.call(
        api("api.pattern_api." + function, "pattern_api", function, args, preconditions),
        timeout=120,
        observed_preconditions=preconditions,
    )


def raw_return(receipt):
    value = receipt.get("result")
    if isinstance(value, dict) and "$codec" in value:
        value = NativeCodec().decode(value)
    if isinstance(value, dict) and "native_return" in value:
        value = value["native_return"]
    return value


def run(args):
    if not args.execute:
        raise ValueError("Explicit --execute required")
    root = args.output_root.resolve() / ("curve-probe-" + str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    record = {
        "status": "running",
        "base_rectangle": RECT,
        "candidates": [name for name, _ in CANDIDATES],
    }

    def persist(phase):
        record["phase"] = phase
        (root / "journey.json").write_bytes(canonical_bytes(jsonable(record)))
        print(phase, str(root), flush=True)

    checkpoint = None
    try:
        with session.writer():
            before = session.inspect().value
            if before["patterns"]:
                raise ValueError("Expected empty original scene")
            original = Path(session.original_path)
            record.update(
                before=before, original_path=str(original), original_sha256=sha256_file(original)
            )
            checkpoint = session.checkpoint({"purpose": "curve_probe_original"})
            record["checkpoint"] = checkpoint
            persist("checkpoint")
            if not checkpoint["valid"]:
                raise ValueError("Original checkpoint invalid")
            creations = []
            for name, vertex_type in CANDIDATES:
                points = [
                    (x, y, vertex_type if index == 1 else 0) for index, (x, y) in enumerate(RECT)
                ]
                receipt = call(
                    session,
                    "CreatePatternWithPoints",
                    [NativeCodec().encode(points)],
                    ("owned_fixture_checkpoint",),
                )
                index = returned(receipt)
                entry = {
                    "candidate": name,
                    "vertex_type": vertex_type,
                    "points_sent": [list(point) for point in points],
                    "creation": receipt,
                    "native_index": index,
                }
                shapes = []
                info = call(
                    session,
                    "GetPatternInputInformation",
                    [index],
                    ("scene_observed", "target_resolved"),
                )
                entry["input_information"] = info
                raw = raw_return(info)
                try:
                    payload = json.loads(raw)
                except (ValueError, TypeError):
                    payload = None
                entry["input_information_parsed"] = payload
                if isinstance(payload, dict):
                    patterns = payload.get("Pattern InputInformation") or []
                    if patterns and isinstance(patterns[0], dict):
                        children = (patterns[0].get("Children Information") or [])[1:]
                        for row in children:
                            if not isinstance(row, dict):
                                continue
                            shape_index = row.get("Shape index")
                            lines = (row.get("LineList") or [])[1:]
                            lengths = []
                            if isinstance(shape_index, (int, str)):
                                try:
                                    child = int(shape_index)
                                except (TypeError, ValueError):
                                    child = None
                                if child is not None:
                                    for line in lines:
                                        if not isinstance(line, dict):
                                            continue
                                        position = line.get("Line index")
                                        try:
                                            line_index = int(position)
                                        except (TypeError, ValueError):
                                            continue
                                        measured = call(
                                            session,
                                            "GetLineLength",
                                            [index, child, line_index],
                                            ("target_resolved",),
                                        )
                                        lengths.append(
                                            {
                                                "line_index": line_index,
                                                "declared_length": line.get("Line length"),
                                                "declared_type": line.get("Line type"),
                                                "measured": raw_return(measured),
                                            }
                                        )
                            shapes.append(
                                {
                                    "shape_type": row.get("Shape type"),
                                    "shape_index": shape_index,
                                    "lines": lengths,
                                }
                            )
                entry["shapes"] = shapes
                export_path = root / (name + ".json")
                export_receipt = session.call(
                    api(
                        "api.pattern_api.ExportPatternJSON",
                        "pattern_api",
                        "ExportPatternJSON",
                        [str(export_path)],
                        (),
                    ),
                    timeout=120,
                )
                entry["pattern_json_export"] = export_receipt
                if export_path.is_file():
                    try:
                        exported = json.loads(export_path.read_text(encoding="utf-8-sig"))
                    except (ValueError, UnicodeError):
                        exported = None
                    entry["pattern_json"] = exported
                    if isinstance(exported, dict):
                        rows = exported.get("PatternList") or []
                        exported_points = []
                        for row in rows if isinstance(rows, list) else []:
                            if not isinstance(row, dict):
                                continue
                            shapes = []
                            for line in ((row.get("ShapeInfo") or {}).get("LineList")) or []:
                                if not isinstance(line, dict):
                                    continue
                                shapes.append(
                                    {
                                        "line": line.get("ID"),
                                        "point_types": [
                                            point.get("PointType")
                                            for point in (line.get("PointList") or [])
                                        ],
                                    }
                                )
                            exported_points.append({"pattern": row.get("Name"), "shapes": shapes})
                        entry["exported_points"] = exported_points
                creations.append(entry)
            record["creations"] = creations
            persist("created")
        if not args.stop_before_restore:
            with session.writer():
                record["restore"] = session.restore(checkpoint)
                record["final"] = session.inspect().value
                if (
                    not record["restore"]["valid"]
                    or record["final"]["patterns"]
                    or sha256_file(original) != record["original_sha256"]
                ):
                    raise ValueError("Original restoration failed")
                record.update(status="observed_and_restored", original_file_preserved=True)
                persist("observed_and_restored")
        else:
            record.update(status="mutated_left_for_operator", original_file_preserved=False)
            persist("mutated_left_for_operator")
    except BaseException as error:
        record.update(
            status="stopped",
            error_type=type(error).__name__,
            error=str(error)[:400],
            replay_allowed=False,
        )
        persist("stopped")
        raise
    finally:
        context.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment", type=Path, required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--stop-before-restore", action="store_true")
    parser.add_argument("--execute", action="store_true")
    run(parser.parse_args())

"""Measure consecutive typed vertices (two or three in a row) on CreatePatternWithPoints.

The single-vertex layout is already measured (one type-3 vertex becomes a Bezier pair, one
type-2 vertex becomes a Polyline through-point). WP10 still needs the consecutive case, so
this probe creates rectangles whose adjacent vertices carry the same type and records MD's own
exported outline point types and positions for each candidate. The checkpoint is restored and
verified afterwards; no codec is inferred beyond the recorded data.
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
CANDIDATES = (
    ("bezier_pair", (1, 2), 3),
    ("polyline_pair", (1, 2), 2),
    ("bezier_triple", (1, 2, 3), 3),
)


def jsonable(value):
    if isinstance(value, tuple):
        return [jsonable(item) for item in value]
    if isinstance(value, dict):
        return {key: jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [jsonable(item) for item in value]
    return value


def call(session, function, args, preconditions=()):
    operation = {
        "kind": "api",
        "capability_id": "api.pattern_api." + function,
        "module": "pattern_api",
        "function": function,
        "workflow": None,
        "args": list(args),
        "kwargs": {},
    }
    return session.call(operation, timeout=120, observed_preconditions=preconditions)


def outline(payload):
    """Raw outline point types and positions from MD's own export, without any codec."""
    shapes = []
    for pattern in payload.get("PatternList") or []:
        shape = pattern.get("ShapeInfo") or {}
        lines = []
        for line in shape.get("LineList") or []:
            points = [
                {
                    "type": item.get("PointType"),
                    "position": [
                        (item.get("Position") or {}).get("x"),
                        (item.get("Position") or {}).get("y"),
                    ],
                }
                for item in (line.get("PointList") or [])
            ]
            lines.append({"id": line.get("ID"), "points": points})
        shapes.append({"id": pattern.get("ID"), "name": pattern.get("Name"), "lines": lines})
    return shapes


def run(args):
    if not args.execute:
        raise ValueError("Explicit --execute required")
    root = args.output_root.resolve() / ("curve-multipoint-" + str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    record = {
        "status": "running",
        "base_rectangle": RECT,
        "candidates": [
            {"name": name, "typed_indices": list(indices), "vertex_type": kind}
            for name, indices, kind in CANDIDATES
        ],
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
            checkpoint = session.checkpoint({"purpose": "curve_multipoint_original"})
            record["checkpoint"] = checkpoint
            persist("checkpoint")
            if checkpoint["valid"] is not True:
                raise ValueError("Original checkpoint invalid")
            creations = []
            for name, indices, kind in CANDIDATES:
                points = [
                    (x, y, kind if index in indices else 0) for index, (x, y) in enumerate(RECT)
                ]
                receipt = call(
                    session,
                    "CreatePatternWithPoints",
                    [NativeCodec().encode(points)],
                    ("owned_fixture_checkpoint",),
                )
                index = returned(receipt)
                path = root / (name + ".json")
                export = call(session, "ExportPatternJSON", [str(path)], ())
                payload = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
                information = call(session, "GetPatternInformation", [index], ())
                creations.append(
                    {
                        "name": name,
                        "typed_indices": list(indices),
                        "vertex_type": kind,
                        "native_index": index,
                        "points_sent": jsonable(points),
                        "creation": receipt,
                        "export": export,
                        "pattern_json_sha256": sha256_file(path) if path.is_file() else None,
                        "outline": outline(payload),
                        "information_raw": information.get("result"),
                    }
                )
                persist("created:" + name)
            record["creations"] = creations
        with session.writer():
            record["restore"] = session.restore(checkpoint)
            final = session.inspect().value
            record["final"] = {"patterns_count": final["patterns_count"]}
            record["original_file_preserved"] = (
                sha256_file(Path(session.original_path)) == record["original_sha256"]
            )
            if (
                record["restore"].get("valid") is not True
                or final["patterns_count"] != 0
                or record["original_file_preserved"] is not True
            ):
                raise ValueError("Original restoration failed")
            record["status"] = "observed_and_restored"
        persist("observed_and_restored")
    except BaseException as error:
        record.update(status="incomplete", error=str(error), error_type=type(error).__name__)
        persist("stopped")
        if checkpoint is not None:
            try:
                with session.writer():
                    record["failure_restore"] = session.restore(checkpoint)
                    record["failure_final"] = session.inspect().value["patterns_count"]
            except Exception as restore_error:
                record["failure_restore_error"] = type(restore_error).__name__
            persist("stopped")
        raise
    finally:
        (root / "journey.json").write_bytes(canonical_bytes(jsonable(record)))
        context.close()
    for created in record["creations"]:
        counts = [
            (line["id"], [point["type"] for point in line["points"]])
            for shape in created["outline"]
            for line in shape["lines"]
        ]
        print(
            json.dumps(
                {
                    "candidate": created["name"],
                    "pattern_index": created["native_index"],
                    "lines": counts,
                },
                ensure_ascii=True,
            )[:600]
        )
    print(json.dumps({"status": record["status"], "root": str(root)}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment", type=Path, required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--execute", action="store_true")
    run(parser.parse_args())

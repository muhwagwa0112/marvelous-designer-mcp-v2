"""Compare MD's native child inventory with its own exported pattern JSON.

WP10's last open question: does GetPatternInputInformation report every child? This probe
checkpoints the owned original, imports the owned fixture that already contains an internal
shape, reads GetPatternInputInformation and GetPatternInformation for every pattern, exports
MD's own pattern JSON for the same state and records all of it before restoring.
"""

import argparse
import json
from pathlib import Path
from uuid import uuid4

from marvd_mcp.adapters.project import compile_open_project
from marvd_mcp.atomic import sha256_file
from marvd_mcp.bootstrap import create_v3_runtime
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.shared.codec import canonical_bytes


def jsonable(value):
    if isinstance(value, tuple):
        return [jsonable(item) for item in value]
    if isinstance(value, dict):
        return {key: jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [jsonable(item) for item in value]
    return value


def call(session, module, function, args=(), preconditions=()):
    operation = {
        "kind": "api",
        "capability_id": "api." + module + "." + function,
        "module": module,
        "function": function,
        "workflow": None,
        "args": list(args),
        "kwargs": {},
    }
    return session.call(operation, timeout=120, observed_preconditions=preconditions)


def native_children(raw):
    """Summarise the native children inventory without interpreting the omitted slot."""
    if not isinstance(raw, str) or not raw.strip().startswith("{"):
        return {"parsed": False}
    payload = json.loads(raw)
    rows = []
    for entry in payload.get("Pattern InputInformation") or []:
        children = entry.get("Children Information") or []
        declared = next(
            (
                item.get("Children shape count")
                for item in children
                if "Children shape count" in item
            ),
            None,
        )
        base_lines = entry.get("LineList") or []
        rows.append(
            {
                "pattern_name": entry.get("Pattern name"),
                "pattern_index": entry.get("Pattern index"),
                "children_shape_count": declared,
                "returned_children": [
                    {
                        "shape_name": item.get("Shape name"),
                        "shape_type": item.get("Shape type"),
                        "line_count_field": (item.get("LineList") or [{}])[0].get("Line count"),
                        "lines": len(item.get("LineList") or []) - 1,
                    }
                    for item in children
                    if "LineList" in item
                ],
                "base_line_count_field": (base_lines or [{}])[0].get("Line count"),
                "base_lines": len(base_lines) - 1,
            }
        )
    return {"parsed": True, "patterns": rows}


def exported_children(payload):
    rows = []
    for pattern in payload.get("PatternList") or []:
        shape = pattern.get("ShapeInfo") or {}
        internal = pattern.get("InternalLineList") or []
        rows.append(
            {
                "pattern_id": pattern.get("ID"),
                "pattern_name": pattern.get("Name"),
                "base_line_list_groups": len(shape.get("LineList") or []),
                "base_line_points": [
                    len(line.get("PointList") or []) for line in shape.get("LineList") or []
                ],
                "internal_shape_groups": len(internal),
                "internal_lines_per_group": [
                    len(group.get("LineList") or []) for group in internal
                ],
                "internal_points": [
                    [len(line.get("PointList") or []) for line in group.get("LineList") or []]
                    for group in internal
                ],
            }
        )
    return rows


def run(args):
    if not args.execute:
        raise ValueError("Explicit --execute required")
    if sha256_file(args.fixture) != args.fixture_sha256:
        raise ValueError("Owned unchanged fixture required")
    root = args.output_root.resolve() / ("child-inventory-" + str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    record = {
        "status": "running",
        "fixture": str(args.fixture.resolve()),
        "fixture_sha256": args.fixture_sha256,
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
            checkpoint = session.checkpoint({"purpose": "child_inventory_original"})
            record["checkpoint"] = checkpoint
            persist("checkpoint")
            if checkpoint["valid"] is not True:
                raise ValueError("Original checkpoint invalid")
            imported = session.call(
                compile_open_project(str(args.fixture.resolve())),
                internal_restore=True,
                observed_preconditions=(
                    "project_load_semantics_explicit",
                    "checkpoint_valid",
                    "import_zprj_codec_registered",
                ),
            )
            returned(imported)
            session._accept_native_project_path(imported)
            snapshot = session.inspect().value
            record["fixture_snapshot"] = {"patterns_count": snapshot["patterns_count"]}
            persist("imported")
            raw_information = {}
            raw_native = {}
            for row in snapshot["patterns"]:
                index = row["index"]
                information = call(session, "pattern_api", "GetPatternInformation", [index])
                native = call(
                    session,
                    "pattern_api",
                    "GetPatternInputInformation",
                    [index],
                    ("target_resolved",),
                )
                raw_information[str(index)] = information.get("result")
                raw_native[str(index)] = native.get("result")
            path = root / "children-export.json"
            export = call(session, "pattern_api", "ExportPatternJSON", [str(path)])
            payload = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
            record["native_information_raw"] = raw_information
            record["native_children_raw"] = raw_native
            record["native_children_summary"] = {
                key: native_children(value) for key, value in raw_native.items()
            }
            record["export"] = export
            record["export_path"] = str(path)
            record["export_sha256"] = sha256_file(path) if path.is_file() else None
            record["export_children_summary"] = exported_children(payload)
            persist("observed")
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
    for key, summary in (record["native_children_summary"] or {}).items():
        print("native", key, json.dumps(summary, ensure_ascii=True)[:400])
    print("export", json.dumps(record["export_children_summary"], ensure_ascii=True)[:600])
    print(json.dumps({"status": record["status"], "root": str(root)}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--fixture-sha256", required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--execute", action="store_true")
    run(parser.parse_args())

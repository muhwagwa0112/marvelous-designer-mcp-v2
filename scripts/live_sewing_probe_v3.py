"""Observe MD's real AddSeamlinePairGroup contract on an owned checkpoint.

Probe deployments only. Creates two owned rectangles, sews one outer/outer pair, and
records the returned type, the seam group count/name readback, the raw stitch property
JSON and MD's behaviour when the same pair is requested a second time. Restores the
checkpoint and re-verifies the original file. No production profile or recipe is
enabled by this run.
"""

import argparse
import json
from pathlib import Path
from uuid import uuid4

from marvd_mcp.adapters.pattern import PatternSpec, compile_pattern
from marvd_mcp.atomic import sha256_file
from marvd_mcp.bootstrap import create_v3_runtime
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.geometry import contour_from_points
from marvd_mcp.shared.codec import canonical_bytes

RECT_A = [[0.0, 0.0], [100.0, 0.0], [100.0, 150.0], [0.0, 150.0]]
RECT_B = [[200.0, 0.0], [300.0, 0.0], [300.0, 150.0], [200.0, 150.0]]
# A line 1 is the x=100 edge (going +Y); B line 3 is the x=200 edge (going -Y).
SEW_ARGS = [0, 1, 1, 3, True, False]
SEW_CAPABILITY = "api.pattern_api.AddSeamlinePairGroup"


def jsonable(value):
    """The evidence codec accepts JSON lists, never Python tuples."""
    if isinstance(value, tuple):
        return [jsonable(item) for item in value]
    if isinstance(value, dict):
        return {key: jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [jsonable(item) for item in value]
    return value


def api(capability: str, module: str, function: str, args: list, preconditions: tuple = ()) -> dict:
    return {
        "kind": "api",
        "capability_id": capability,
        "module": module,
        "function": function,
        "workflow": None,
        "args": list(args),
        "kwargs": {},
    }


def read(
    session, function: str, args: list, preconditions: tuple, module: str = "pattern_api"
) -> object:
    receipt = session.call(
        api("api." + module + "." + function, module, function, args, preconditions),
        timeout=60,
        observed_preconditions=preconditions,
    )
    return returned(receipt), receipt


def export_pattern_json(session, path: Path) -> dict:
    if path.exists():
        raise ValueError("Fresh pattern JSON path required")
    receipt = session.call(
        api(
            "api.pattern_api.ExportPatternJSON", "pattern_api", "ExportPatternJSON", [str(path)], ()
        ),
        timeout=120,
    )
    payload = None
    if path.is_file() and path.stat().st_size > 0:
        raw = path.read_text(encoding="utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {"unparsed_prefix": raw[:400]}
    return {
        "receipt": receipt,
        "path": str(path),
        "sha256": sha256_file(path) if path.is_file() else None,
        "bytes": path.stat().st_size if path.is_file() else 0,
        "json": payload,
    }


def run(args):
    if not args.execute:
        raise ValueError("Explicit --execute required")
    root = args.output_root.resolve() / ("sewing-probe-" + str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    record = {
        "status": "running",
        "sew_args": SEW_ARGS,
        "capability": SEW_CAPABILITY,
        "fixture": {"pattern_a": RECT_A, "pattern_b": RECT_B},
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
            avatars, _ = read(session, "GetAvatarCount", [], (), module="export_api")
            if avatars != 0:
                raise ValueError("Expected no avatar")
            original = Path(session.original_path)
            record.update(
                before=before,
                original_path=str(original),
                original_sha256=sha256_file(original),
                avatars_before=avatars,
            )
            checkpoint = session.checkpoint({"purpose": "sewing_probe_original"})
            record["checkpoint"] = checkpoint
            persist("checkpoint")
            if not checkpoint["valid"]:
                raise ValueError("Original checkpoint invalid")
            created = []
            for pattern_id, name, points in (
                ("a", "MCP_SEW_A", RECT_A),
                ("b", "MCP_SEW_B", RECT_B),
            ):
                outline = contour_from_points([(x, y) for x, y in points], unit="mm", closed=True)
                compiled = compile_pattern(PatternSpec(pattern_id, name, outline), native_unit="mm")
                receipt = session.call(
                    compiled.creation_operation(),
                    timeout=120,
                    observed_preconditions=("owned_fixture_checkpoint", "checkpoint_valid"),
                )
                index = returned(receipt)
                snapshot = session.inspect().value
                rows = [row for row in snapshot["patterns"] if row["index"] == index]
                if len(rows) != 1:
                    raise ValueError("Created pattern row not observed")
                rename = session.call(
                    api(
                        "api.pattern_api.SetPatternPieceName",
                        "pattern_api",
                        "SetPatternPieceName",
                        [index, name],
                        ("target_resolved",),
                    ),
                    timeout=120,
                    observed_preconditions=("target_resolved",),
                    target_preconditions=session.target_guard(rows[0], snapshot),
                )
                returned(rename)
                created.append(
                    {
                        "pattern_id": pattern_id,
                        "name": name,
                        "index": index,
                        "creation": receipt,
                        "rename": rename,
                    }
                )
            record["created"] = created
            record["scene_after_create"] = session.inspect().value["patterns"]
            persist("created")
            stitch_before, _ = read(session, "GetAllStitchProperty", [], ())
            count_before, _ = read(session, "GetSeamlinePairGroupCount", [], ("scene_observed",))

            def pattern_json(label):
                value, _ = read(session, "GetPatternInformation", [label], ())
                line, _ = read(session, "GetPatternLineInfo", [label], ("target_resolved",))
                return {"pattern_information": value, "line_info": line}

            info_before = {str(index): pattern_json(index) for index in (0, 1)}
            export_before = export_pattern_json(session, root / "patterns-before.json")
            record["before_sewing"] = {
                "stitch_property_raw": stitch_before,
                "seam_group_count": count_before,
                "pattern_readback": info_before,
                "pattern_json_export": export_before,
            }
            persist("before_sewing")
            first = session.call(
                api(
                    SEW_CAPABILITY,
                    "pattern_api",
                    "AddSeamlinePairGroup",
                    SEW_ARGS,
                    ("owned_fixture_checkpoint",),
                ),
                timeout=120,
                observed_preconditions=("owned_fixture_checkpoint",),
            )
            returned(first)
            count_after, _ = read(session, "GetSeamlinePairGroupCount", [], ("scene_observed",))
            names, list_receipts = {}, []
            for pattern_index in (0, 1):
                value, receipt = read(
                    session,
                    "GetSeamlinePairGroupListInPattern",
                    [pattern_index],
                    ("target_resolved",),
                )
                names[str(pattern_index)] = value
                list_receipts.append(receipt)
            group_names = {}
            for index in range(max(0, int(count_after)) if type(count_after) is int else 0):
                value, _ = read(session, "GetSeamlinePairGroupName", [index], ("target_resolved",))
                group_names[str(index)] = value
            stitch_after, stitch_receipt = read(session, "GetAllStitchProperty", [], ())
            info_after = {str(index): pattern_json(index) for index in (0, 1)}
            export_after = export_pattern_json(session, root / "patterns-after.json")
            record["first_sewing"] = {
                "receipt": first,
                "seam_group_count": count_after,
                "groups_in_pattern": names,
                "group_names": group_names,
                "stitch_property_raw": stitch_after,
                "pattern_readback": info_after,
                "pattern_json_export": export_after,
                "stitch_receipt": stitch_receipt,
                "group_list_receipts": list_receipts,
            }
            persist("first_sewing")
            second = session.call(
                api(
                    SEW_CAPABILITY,
                    "pattern_api",
                    "AddSeamlinePairGroup",
                    SEW_ARGS,
                    ("owned_fixture_checkpoint",),
                ),
                timeout=120,
                observed_preconditions=("owned_fixture_checkpoint",),
            )
            returned(second)
            count_duplicate, _ = read(session, "GetSeamlinePairGroupCount", [], ("scene_observed",))
            stitch_duplicate, _ = read(session, "GetAllStitchProperty", [], ())
            info_duplicate = {str(index): pattern_json(index) for index in (0, 1)}
            record["duplicate_sewing"] = {
                "receipt": second,
                "seam_group_count": count_duplicate,
                "stitch_property_raw": stitch_duplicate,
                "pattern_readback": info_duplicate,
                "same_pair_requested_twice": True,
            }
            persist("duplicate_sewing")
            record["stitch_property_changed"] = stitch_after != stitch_duplicate
            record["pattern_readback_changed_by_sewing"] = info_before != info_after
        with session.writer():
            record["restore"] = session.restore(checkpoint)
            record["final"] = session.inspect().value
            avatars_final, _ = read(session, "GetAvatarCount", [], (), module="export_api")
            record["avatars_final"] = avatars_final
            if (
                not record["restore"]["valid"]
                or record["final"]["patterns"]
                or avatars_final != 0
                or sha256_file(original) != record["original_sha256"]
            ):
                raise ValueError("Original restoration failed")
            record.update(status="observed_and_restored", original_file_preserved=True)
            persist("observed_and_restored")
    except BaseException as error:
        record.update(
            status="incomplete",
            error_type=type(error).__name__,
            error=str(error)[:400],
            replay_allowed=False,
        )
        persist("stopped")
        if checkpoint is not None:
            with session.writer():
                try:
                    record["failure_restore"] = session.restore(checkpoint)
                    record["failure_restore_valid"] = bool(record["failure_restore"]["valid"])
                except Exception as restore_error:
                    record["failure_restore_error"] = type(restore_error).__name__
            persist("stopped")
        raise
    finally:
        context.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment", type=Path, required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--execute", action="store_true")
    run(parser.parse_args())

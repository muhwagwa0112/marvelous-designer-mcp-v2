"""Measure whether MD's cloth positions can be sampled as WP13 cache evidence.

Probe deployments only. Checkpoints the owned empty original, imports the owned
avatar+garment fixture, reads GetClothPositions before and after a bounded Simulate, tries a
pre-sized output list, then moves the animation frame and re-samples. The checkpoint and the
animation timeline are both restored afterwards. No production animation profile is enabled
by this run and GetClothPositions is a scene_read route, so a failed readback can never
quarantine the writer.
"""

import argparse
import json
import traceback
from pathlib import Path
from uuid import uuid4

from marvd_mcp.adapters.project import compile_open_project
from marvd_mcp.atomic import sha256_file
from marvd_mcp.bootstrap import create_v3_runtime
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.shared.codec import canonical_bytes

FRAME_GETTERS = (
    "GetStartAnimationFrame",
    "GetEndAnimationFrame",
    "GetCurrentAnimationFrame",
    "GetTotalEndAnimationFrame",
)
SAMPLE_FRAMES = (0.0, 1.0, 2.0, 3.0)


def jsonable(value):
    """The evidence codec accepts JSON lists, never Python tuples."""
    if isinstance(value, tuple):
        return [jsonable(item) for item in value]
    if isinstance(value, dict):
        return {key: jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [jsonable(item) for item in value]
    return value


def call(
    session,
    function: str,
    args: list,
    preconditions: tuple = (),
    *,
    module: str = "utility_api",
    timeout: float = 120,
) -> dict:
    operation = {
        "kind": "api",
        "capability_id": "api." + module + "." + function,
        "module": module,
        "function": function,
        "workflow": None,
        "args": list(args),
        "kwargs": {},
    }
    from marvd_mcp.animation_observation import call_with_frame_observation

    return call_with_frame_observation(
        session, operation, timeout=timeout, observed_preconditions=preconditions
    )


def postcondition_value(receipt: dict, name: str):
    """Read one field the same-call readback recorded, without guessing its shape."""
    encoded = receipt.get("result")
    if not isinstance(encoded, dict) or encoded.get("$codec") != "map":
        return None
    for key, value in encoded.get("items") or []:
        if key != "postcondition" or not isinstance(value, dict):
            continue
        for field, item in value.get("items") or []:
            if field == name:
                return item
    return None


def cloth_sample(session, pre_size: int | None = None) -> dict:
    """Call the documented cloth-position getter and keep whatever the readback proves."""
    argument = [0.0] * pre_size if pre_size else []
    receipt = call(session, "GetClothPositions", [argument])
    return {
        "pre_size": pre_size,
        "axes": {
            key: receipt.get(key)
            for key in (
                "transport_state",
                "api_outcome",
                "postcondition_state",
                "effect_state",
                "native_started",
                "reason_code",
            )
        },
        "vertex_count": postcondition_value(receipt, "vertex_count"),
        "coordinate_count": postcondition_value(receipt, "coordinate_count"),
        "positions_sha256": postcondition_value(receipt, "positions_sha256"),
        "sample_head": postcondition_value(receipt, "sample_head"),
        "receipt": receipt,
    }


def frames(session) -> dict:
    observed = {}
    for function in FRAME_GETTERS:
        receipt = call(session, function, [])
        entry = {
            "axes": {
                key: receipt.get(key)
                for key in ("transport_state", "api_outcome", "postcondition_state", "effect_state")
            },
            "value": None,
        }
        try:
            entry["value"] = jsonable(returned(receipt))
        except ValueError:
            entry["value"] = {"state": "unsettled", "reason_code": receipt.get("reason_code")}
        observed[function] = entry
    return observed


def restore_timeline(session, original: dict, call) -> dict:
    restored = {}
    for function, key in (
        ("SetStartAnimationFrame", "GetStartAnimationFrame"),
        ("SetEndAnimationFrame", "GetEndAnimationFrame"),
        ("SetCurrentAnimationFrame", "GetCurrentAnimationFrame"),
    ):
        value = (original.get(key) or {}).get("value")
        if type(value) not in (int, float):
            continue
        receipt = call(session, function, [float(value)], ("owned_fixture_checkpoint",))
        restored[function] = {
            "value": value,
            "api_outcome": receipt.get("api_outcome"),
            "postcondition_state": receipt.get("postcondition_state"),
        }
    return restored


def run(args):
    if not args.execute:
        raise ValueError("Explicit --execute required")
    if sha256_file(args.fixture) != args.fixture_sha256:
        raise ValueError("Owned unchanged fixture required")
    root = args.output_root.resolve() / ("cloth-sampling-probe-" + str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    record = {
        "status": "running",
        "fixture": str(args.fixture.resolve()),
        "fixture_sha256": args.fixture_sha256,
        "simulate_steps": args.simulate_steps,
        "sample_frames": list(SAMPLE_FRAMES),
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
            record["empty_original"] = {"frames": frames(session), "cloth": cloth_sample(session)}
            checkpoint = session.checkpoint({"purpose": "cloth_sampling_probe_original"})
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
            record["before_simulation"] = {
                "frames": frames(session),
                "cloth": cloth_sample(session),
                "cloth_pre_sized": cloth_sample(session, pre_size=args.pre_size),
            }
            persist("imported")
            simulation = call(
                session, "Simulate", [args.simulate_steps], ("simulation_preconditions_observed",)
            )
            record["simulation"] = simulation
            if (
                simulation.get("api_outcome") != "success"
                or simulation.get("postcondition_state") != "passed"
            ):
                raise ValueError("SIMULATE_NOT_SETTLED")
            record["after_simulation"] = {
                "frames": frames(session),
                "cloth": cloth_sample(session),
                "cloth_pre_sized": cloth_sample(session, pre_size=args.pre_size),
            }
            persist("simulated")
            sampled = []
            for frame in SAMPLE_FRAMES:
                moved = call(
                    session, "MoveAnimationFrame", [float(frame)], ("owned_fixture_checkpoint",)
                )
                sample = cloth_sample(session)
                sampled.append(
                    {
                        "frame": frame,
                        "move_axes": {
                            key: moved.get(key)
                            for key in ("api_outcome", "postcondition_state", "effect_state")
                        },
                        "cloth": sample,
                    }
                )
            record["frame_samples"] = sampled
            distinct = {
                row["cloth"]["positions_sha256"]
                for row in sampled
                if row["cloth"]["positions_sha256"]
            }
            record["distinct_frame_hashes"] = len(distinct)
            persist("frame_samples")
            record["final_scene"] = session.inspect().value
        with session.writer():
            record["restore"] = session.restore(checkpoint)
            record["timeline_restore"] = restore_timeline(
                session, record["empty_original"]["frames"], call
            )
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
            record["final_frames"] = frames(session)
            record["status"] = "observed_and_restored"
        persist("observed_and_restored")
    except BaseException as error:
        record.update(
            status="incomplete",
            error=str(error),
            error_type=type(error).__name__,
            traceback=traceback.format_exc()[-4000:],
        )
        persist("stopped")
        if checkpoint is not None:
            try:
                with session.writer():
                    record["failure_restore"] = session.restore(checkpoint)
                    record["failure_timeline_restore"] = restore_timeline(
                        session, record.get("empty_original", {}).get("frames") or {}, call
                    )
                    record["failure_final"] = session.inspect().value["patterns_count"]
            except Exception as restore_error:
                record["failure_restore_error"] = type(restore_error).__name__
            persist("stopped")
        raise
    finally:
        (root / "journey.json").write_bytes(canonical_bytes(jsonable(record)))
        context.close()
    print(
        json.dumps(
            {
                "status": record["status"],
                "root": str(root),
                "after_simulation_vertices": (record["after_simulation"]["cloth"] or {}).get(
                    "vertex_count"
                ),
                "distinct_frame_hashes": record["distinct_frame_hashes"],
            }
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--fixture-sha256", required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--simulate-steps", type=int, default=5)
    parser.add_argument("--pre-size", type=int, default=3000)
    parser.add_argument("--execute", action="store_true")
    run(parser.parse_args())

"""Measure which animation/recording calls change observable host state (WP13 probe).

Probe deployments only. Checkpoints the owned empty original, imports the owned
avatar-and-garment fixture, reads the frame and animation-layer getters around each frame
setter, then around arming and disarming animation recording. One bounded recording call is
available behind --run-recording. Everything is restored afterwards and the original file
hash is re-verified. No production animation profile is enabled by this run.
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

LAYERS = (0, 1, 2, 3, 15)
FRAME_GETTERS = (
    "GetStartAnimationFrame",
    "GetEndAnimationFrame",
    "GetTotalEndAnimationFrame",
    "GetCurrentAnimationFrame",
)
FRAME_SETTERS = (
    ("SetStartAnimationFrame", 0.0),
    ("SetEndAnimationFrame", 2.0),
    ("SetCurrentAnimationFrame", 0.0),
    ("MoveAnimationFrame", 1.0),
)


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
    timeout: float = 60,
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


def value_of(
    session,
    function: str,
    args: list = (),
    preconditions: tuple = (),
    *,
    module: str = "utility_api",
) -> tuple:
    """Read one getter and keep the settled/unsettled distinction explicit.

    An unsettled receipt (for example a documented -FLT_MAX sentinel that the wire codec
    refuses to encode) is evidence in itself, so the probe records the axes and the reason
    code instead of aborting the whole measurement.
    """
    receipt = call(session, function, args, preconditions, module=module)
    value = None
    try:
        value = jsonable(returned(receipt))
        state, reason = "observed", None
    except ValueError:
        state, reason = "unsettled", receipt.get("reason_code")
    observation = {
        "state": state,
        "reason_code": reason,
        "value": value,
        "axes": {
            key: receipt.get(key)
            for key in (
                "transport_state",
                "api_outcome",
                "postcondition_state",
                "effect_state",
                "native_started",
            )
        },
        "receipt": receipt,
    }
    return observation, receipt


def observe(session, label: str) -> dict:
    """Read every animation state getter the runtime advertises."""
    frames = {}
    for function in FRAME_GETTERS:
        frames[function] = value_of(session, function)[0]
    layers = {}
    for index in LAYERS:
        layers[str(index)] = value_of(session, "GetAnimationLayerFrameRange", [index])[0]
    cloth_receipt = call(session, "GetClothPositions", [[]])
    cloth = {
        "axes": {
            key: cloth_receipt.get(key)
            for key in (
                "transport_state",
                "api_outcome",
                "postcondition_state",
                "effect_state",
                "native_started",
                "reason_code",
            )
        },
        "receipt": cloth_receipt,
        "positions_sha256": None,
        "vertex_count": None,
    }
    encoded = cloth_receipt.get("result")
    if isinstance(encoded, dict) and encoded.get("$codec") == "map":
        for key, value in encoded.get("items") or []:
            if key != "postcondition" or not isinstance(value, dict):
                continue
            for name, item in value.get("items") or []:
                if name in {"positions_sha256", "vertex_count"}:
                    cloth[name] = item
    return {"label": label, "frames": frames, "layer_ranges": layers, "cloth_positions": cloth}


def changed_keys(before: dict, after: dict) -> list:
    """Compare only what both observations actually settled."""
    keys = []
    for group in ("frames", "layer_ranges"):
        for key, entry in after[group].items():
            previous = before[group].get(key) or {}
            if (
                entry.get("state") == "observed"
                and previous.get("state") == "observed"
                and previous.get("value") != entry.get("value")
            ):
                keys.append(group + "." + key)
    previous_cloth = (before.get("cloth_positions") or {}).get("positions_sha256")
    current_cloth = (after.get("cloth_positions") or {}).get("positions_sha256")
    if current_cloth and previous_cloth != current_cloth:
        keys.append("cloth_positions.positions_sha256")
    return keys


def restore_timeline(session, record: dict, call) -> dict:
    """Put the frame range back: an owned checkpoint does not cover the timeline.

    Measured 2026-09-22: importing the checkpoint restores the document but leaves the
    animation frame range where the experiment left it, so start/end/current frame are
    restored explicitly through the same reviewed setters the probe used.
    """
    original = (record.get("state_empty_original") or {}).get("frames") or {}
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
            "effect_state": receipt.get("effect_state"),
        }
    return restored


def run(args):
    if not args.execute:
        raise ValueError("Explicit --execute required")
    if sha256_file(args.fixture) != args.fixture_sha256:
        raise ValueError("Owned unchanged fixture required")
    root = args.output_root.resolve() / ("animation-probe-" + str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    record = {
        "status": "running",
        "fixture": str(args.fixture.resolve()),
        "fixture_sha256": args.fixture_sha256,
        "layers_queried": list(LAYERS),
        "run_recording": bool(args.run_recording),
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
            avatar_observation, avatar_receipt = value_of(
                session, "GetAvatarCount", [], ("scene_observed",), module="export_api"
            )
            avatars = avatar_observation["value"]
            if avatar_observation["state"] != "observed" or avatars != 0:
                raise ValueError("Expected no avatar in the original")
            original = Path(session.original_path)
            record.update(
                before=before,
                avatars_before=avatars,
                avatar_receipt=avatar_receipt,
                original_path=str(original),
                original_sha256=sha256_file(original),
            )
            checkpoint = session.checkpoint({"purpose": "animation_probe_original"})
            record["checkpoint"] = checkpoint
            persist("checkpoint")
            if checkpoint["valid"] is not True:
                raise ValueError("Original checkpoint invalid")
            record["state_empty_original"] = observe(session, "empty_original")
            persist("empty_original")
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
            record["fixture_import"] = imported
            snapshot = session.inspect().value
            avatars_after = value_of(
                session, "GetAvatarCount", [], ("scene_observed",), module="export_api"
            )[0]["value"]
            record["fixture_snapshot"] = {
                "patterns_count": snapshot["patterns_count"],
                "avatars_count": avatars_after,
            }
            if type(avatars_after) is not int or avatars_after < 1:
                raise ValueError("Expected the owned avatar fixture")
            record["state_after_import"] = observe(session, "after_import")
            persist("imported")
            frame_calls = []
            previous = record["state_after_import"]
            for function, frame in FRAME_SETTERS:
                receipt = call(session, function, [frame], ("owned_fixture_checkpoint",))
                observed = observe(session, "after_" + function)
                frame_calls.append(
                    {
                        "function": function,
                        "frame": frame,
                        "receipt": receipt,
                        "state": observed,
                        "changed": changed_keys(previous, observed),
                    }
                )
                previous = observed
            record["frame_setters"] = frame_calls
            persist("frame_setters")
            if args.include_recording_toggle:
                # Measured 2026-09-22: this call has no same-call readback on this build, so the
                # evaluator classifies it as an unknown effect and quarantines the writer. It is
                # therefore behind an explicit flag and never part of the default probe.
                recording_calls = []
                for function, argument in (
                    ("SetAnimationRecording", True),
                    ("SetAnimationRecording", False),
                ):
                    receipt = call(session, function, [argument], ("owned_fixture_checkpoint",))
                    observed = observe(session, f"after_{function}_{argument}")
                    recording_calls.append(
                        {
                            "function": function,
                            "argument": argument,
                            "receipt": receipt,
                            "state": observed,
                            "changed": changed_keys(previous, observed),
                        }
                    )
                    previous = observed
                record["recording_calls"] = recording_calls
                record["recording_state_observable"] = bool(recording_calls[0]["changed"])
                persist("recording_toggle")
            else:
                record["recording_calls"] = []
                record["recording_toggle_skipped"] = (
                    "SetAnimationRecording has no same-call readback on MD 2026.1.149.58486; "
                    "calling it is an unknown-effect mutation that quarantines the writer, so the "
                    "probe only calls it with --include-recording-toggle"
                )
            if args.run_recording:
                receipt = call(
                    session,
                    "RunAnimationRecording",
                    [args.recording_start, args.recording_end],
                    ("owned_fixture_checkpoint",),
                    timeout=args.recording_timeout,
                )
                observed = observe(session, "after_RunAnimationRecording")
                record["bounded_recording"] = {
                    "arguments": [args.recording_start, args.recording_end],
                    "receipt": receipt,
                    "state": observed,
                    "changed": changed_keys(previous, observed),
                }
                previous = observed
                record["recorded_layer_ranges"] = observed["layer_ranges"]
                persist("bounded_recording")
            record["final_scene"] = session.inspect().value
        with session.writer():
            record["restore"] = session.restore(checkpoint)
            record["timeline_restore"] = restore_timeline(session, record, call)
            final = session.inspect().value
            final_avatars = value_of(
                session, "GetAvatarCount", [], ("scene_observed",), module="export_api"
            )[0]["value"]
            record["final"] = {
                "patterns_count": final["patterns_count"],
                "avatars_count": final_avatars,
            }
            record["final_state"] = observe(session, "restored_original")
            record["original_file_preserved"] = (
                sha256_file(Path(session.original_path)) == record["original_sha256"]
            )
            if (
                record["restore"].get("valid") is not True
                or final["patterns_count"] != 0
                or final_avatars != 0
                or record["original_file_preserved"] is not True
            ):
                raise ValueError("Original restoration failed")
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
                    record["failure_timeline_restore"] = restore_timeline(session, record, call)
                    final = session.inspect().value
                    record["failure_final"] = {"patterns_count": final["patterns_count"]}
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
                "recording_state_observable": record.get("recording_state_observable"),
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
    parser.add_argument("--run-recording", action="store_true")
    parser.add_argument("--recording-start", type=float, default=0.0)
    parser.add_argument("--recording-end", type=float, default=1.0)
    parser.add_argument(
        "--include-recording-toggle",
        action="store_true",
        help="Also call SetAnimationRecording(true/false); measured to quarantine the writer "
        "because this build has no recording-state readback",
    )
    parser.add_argument("--recording-timeout", type=float, default=180)
    parser.add_argument("--execute", action="store_true")
    run(parser.parse_args())

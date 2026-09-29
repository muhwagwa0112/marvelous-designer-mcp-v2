"""Arm recording through the reviewed toggle, simulate, disarm, then read the recorded state.

The animation profile carries the frame/layer bindings; the advanced profiles carry the
reviewed record toggle. The owned fixture is checkpointed first and both the document and the
animation timeline are restored afterwards. The native SetAnimationRecording route is not used
(it has no same-call readback on this build).
"""

import argparse
import asyncio
import json
import traceback
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from mcp.shared.memory import create_connected_server_and_client_session

from marvd_mcp.adapters.project import compile_open_project
from marvd_mcp.advanced_observers import panel_state, record_toggle_state
from marvd_mcp.atomic import sha256_file
from marvd_mcp.bootstrap import create_v3_runtime
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.server import create_server
from marvd_mcp.shared.codec import canonical_bytes
from marvd_mcp.ui import UIAutomation

LAYERS = (0, 1, 2, 3)
FRAME_GETTERS = (
    "GetStartAnimationFrame",
    "GetEndAnimationFrame",
    "GetTotalEndAnimationFrame",
    "GetCurrentAnimationFrame",
)


def jsonable(value):
    if isinstance(value, tuple):
        return [jsonable(item) for item in value]
    if isinstance(value, dict):
        return {key: jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [jsonable(item) for item in value]
    return value


def call(session, function, args=(), preconditions=(), *, module="utility_api", timeout=120):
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


def frames(session):
    observed = {}
    for function in FRAME_GETTERS:
        receipt = call(session, function)
        entry = {
            "axes": {
                key: receipt.get(key)
                for key in ("api_outcome", "postcondition_state", "effect_state")
            },
            "value": None,
        }
        try:
            entry["value"] = jsonable(returned(receipt))
        except ValueError:
            entry["value"] = {"state": "unsettled", "reason_code": receipt.get("reason_code")}
        observed[function] = entry
    return observed


def layers(session):
    observed = {}
    for index in LAYERS:
        receipt = call(session, "GetAnimationLayerFrameRange", [index])
        try:
            observed[str(index)] = jsonable(returned(receipt))
        except ValueError:
            observed[str(index)] = {"state": "unsettled", "reason_code": receipt.get("reason_code")}
    return observed


def restore_timeline(session, original, call):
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


def close_panel(pid):
    state = panel_state(pid)
    if not state["present"]:
        return {"action": "none", "panel_present_before": False}
    controls = UIAutomation(pid).catalog(include_menus=False)
    target = next(
        (
            row
            for row in controls
            if (row.get("automation_id") or "").endswith("CloseBtn")
            and "Animation Editor" in (row.get("automation_id") or "")
        ),
        None,
    )
    if target is None:
        return {"action": "close_button_missing", "panel_present_before": True}
    UIAutomation(pid)._find(auto_id=target["automation_id"], control_type="Button").click_input()
    return {"action": "clicked_close", "panel_present_before": True}


async def domain_run(client, profile, pid):
    response = await client.call_tool(
        "md_domain_run", {"domain": "advanced", "profile_id": profile, "payload": {}, "pid": pid}
    )
    text = response.content[0].text if response.content else ""
    try:
        return json.loads(text)
    except ValueError:
        return {"error_text": text[:400]}


async def run(args):
    if not args.execute:
        raise ValueError("Explicit --execute required")
    if sha256_file(args.fixture) != args.fixture_sha256:
        raise ValueError("Owned unchanged fixture required")
    root = args.output_root.resolve() / ("recording-lifecycle-" + str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    record = {
        "status": "running",
        "fixture": str(args.fixture.resolve()),
        "simulate_steps": args.simulate_steps,
    }

    def persist(phase):
        record["phase"] = phase
        (root / "journey.json").write_bytes(canonical_bytes(jsonable(record)))
        print(phase, str(root), flush=True)

    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    server = create_server(context)
    checkpoint = None
    try:
        record["panel_before"] = panel_state(args.pid)
        record["pre_cleanup"] = close_panel(args.pid)
        with session.writer():
            before = session.inspect().value
            if before["patterns"]:
                raise ValueError("Expected empty original scene")
            original = Path(session.original_path)
            record.update(
                before=before, original_path=str(original), original_sha256=sha256_file(original)
            )
            record["timeline_before"] = frames(session)
            record["layers_before"] = layers(session)
            checkpoint = session.checkpoint({"purpose": "recording_lifecycle_original"})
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
            timeline_set = {}
            for function, value in (
                ("SetStartAnimationFrame", float(args.start_frame)),
                ("SetEndAnimationFrame", float(args.end_frame)),
                ("SetCurrentAnimationFrame", float(args.start_frame)),
            ):
                receipt = call(session, function, [value], ("owned_fixture_checkpoint",))
                timeline_set[function] = {
                    "value": value,
                    "api_outcome": receipt.get("api_outcome"),
                    "postcondition_state": receipt.get("postcondition_state"),
                }
            record["timeline_set"] = timeline_set
            record["layers_after_set"] = layers(session)
            persist("timeline_set")
        async with create_connected_server_and_client_session(
            server, read_timeout_seconds=timedelta(minutes=5)
        ) as client:
            record["open_profile"] = await domain_run(client, "animation_editor_open", args.pid)
            record["record_state_after_open"] = record_toggle_state(args.pid)
            record["arm_profile"] = await domain_run(client, "animation_record_on", args.pid)
            record["record_state_armed"] = record_toggle_state(args.pid)
            persist("armed")
            with session.writer():
                simulation = call(
                    session,
                    "Simulate",
                    [args.simulate_steps],
                    ("simulation_preconditions_observed",),
                )
            record["simulation"] = simulation
            record["timeline_after_simulation"] = None
            persist("simulated")
            record["disarm_profile"] = await domain_run(client, "animation_record_off", args.pid)
            record["record_state_disarmed"] = record_toggle_state(args.pid)
            persist("disarmed")
        with session.writer():
            record["timeline_after_recording"] = frames(session)
            record["layers_after_recording"] = layers(session)
            record["final_scene"] = session.inspect().value
            persist("observed")
        with session.writer():
            record["restore"] = session.restore(checkpoint)
            record["timeline_restore"] = restore_timeline(session, record["timeline_before"], call)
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
            record["final_timeline"] = frames(session)
            record["status"] = "observed_and_restored"
        persist("observed_and_restored")
    except BaseException as error:
        record.update(
            status="incomplete",
            error=str(error),
            error_type=type(error).__name__,
            traceback=traceback.format_exc()[-3000:],
        )
        persist("stopped")
        if checkpoint is not None:
            try:
                with session.writer():
                    record["failure_restore"] = session.restore(checkpoint)
                    record["failure_timeline_restore"] = restore_timeline(
                        session, record.get("timeline_before") or {}, call
                    )
                    record["failure_final"] = session.inspect().value["patterns_count"]
            except Exception as restore_error:
                record["failure_restore_error"] = type(restore_error).__name__
            persist("stopped")
        raise
    finally:
        try:
            record["post_cleanup"] = close_panel(args.pid)
        except Exception as cleanup_error:
            record["post_cleanup_error"] = type(cleanup_error).__name__
        (root / "journey.json").write_bytes(canonical_bytes(jsonable(record)))
        server.close()
        context.close()
    print(
        json.dumps(
            {
                "status": record["status"],
                "root": str(root),
                "armed": (record.get("record_state_armed") or {}).get("toggle_state"),
                "disarmed": (record.get("record_state_disarmed") or {}).get("toggle_state"),
                "layers_after_recording": record.get("layers_after_recording"),
                "total_end": (record.get("timeline_after_recording") or {}).get(
                    "GetTotalEndAnimationFrame"
                ),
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
    parser.add_argument("--simulate-steps", type=int, default=3)
    parser.add_argument("--start-frame", type=int, default=0)
    parser.add_argument("--end-frame", type=int, default=2)
    parser.add_argument("--execute", action="store_true")
    asyncio.run(run(parser.parse_args()))

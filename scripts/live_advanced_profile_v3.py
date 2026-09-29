"""Exercise reviewed advanced UI profiles through the v3 journal.

The script closes a leftover Animation Editor panel first (host cleanup, recorded), then runs
each requested profile through the public MCP surface, which resolves the reviewed UI action
through the prepared-action journal and observes the resulting host state. Nothing here
confirms a dialog, edits the document or places a click outside the reviewed control identity.
"""

import argparse
import asyncio
import json
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from mcp.shared.memory import create_connected_server_and_client_session

from marvd_mcp.advanced_observers import panel_state, record_toggle_state
from marvd_mcp.bootstrap import create_v3_runtime
from marvd_mcp.server import create_server
from marvd_mcp.shared.codec import canonical_bytes
from marvd_mcp.ui import UIAutomation

DEFAULT_PROFILES = ("animation_editor_open",)


def close_panel(pid: int) -> dict:
    """Close a leftover panel through its measured close button; never required for success."""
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
    return {
        "action": "clicked_close",
        "panel_present_before": True,
        "automation_id": target["automation_id"],
    }


def host_state(pid: int) -> dict:
    state = panel_state(pid)
    return {**state, "record_toggle": record_toggle_state(pid)}


async def run(args):
    if not args.execute:
        raise ValueError("Explicit --execute required")
    root = args.output_root.resolve() / ("advanced-profile-" + str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    profiles = list(args.profile or DEFAULT_PROFILES)
    record = {"status": "running", "profiles": profiles, "pid": args.pid}

    def persist(phase):
        record["phase"] = phase
        (root / "journey.json").write_bytes(canonical_bytes(record))
        print(phase, str(root), flush=True)

    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    server = create_server(context)
    try:
        record["panel_before"] = host_state(args.pid)
        record["pre_run_cleanup"] = close_panel(args.pid)
        record["panel_after_cleanup"] = host_state(args.pid)
        persist("cleanup")
        async with create_connected_server_and_client_session(
            server, read_timeout_seconds=timedelta(minutes=5)
        ) as client:
            runs = []
            for profile in profiles:
                before = host_state(args.pid)
                response = await client.call_tool(
                    "md_domain_run",
                    {"domain": "advanced", "profile_id": profile, "payload": {}, "pid": args.pid},
                )
                payload = json.loads(response.content[0].text)
                runs.append(
                    {
                        "profile": profile,
                        "before": before,
                        "after": host_state(args.pid),
                        "response": payload,
                    }
                )
                persist("profile:" + profile)
            record["runs"] = runs
        record["status"] = "completed"
        persist("completed")
    except BaseException as error:
        record.update(status="incomplete", error=str(error), error_type=type(error).__name__)
        persist("stopped")
        raise
    finally:
        try:
            record["post_run_cleanup"] = close_panel(args.pid)
            record["panel_final"] = host_state(args.pid)
        except Exception as cleanup_error:
            record["post_run_cleanup_error"] = type(cleanup_error).__name__
        (root / "journey.json").write_bytes(canonical_bytes(record))
        server.close()
        context.close()
    for entry in record.get("runs") or []:
        response = entry["response"]
        print(
            json.dumps(
                {
                    "profile": entry["profile"],
                    "api_outcome": response.get("api_outcome"),
                    "postcondition_state": response.get("postcondition_state"),
                    "effect_state": response.get("effect_state"),
                    "record_state": (entry["after"].get("record_toggle") or {}).get("toggle_state"),
                    "panel_present": entry["after"].get("present"),
                }
            )
        )
    print(
        json.dumps(
            {
                "status": record["status"],
                "root": str(root),
                "panel_final": (record.get("panel_final") or {}).get("present"),
            }
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment", type=Path, required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--profile", action="append")
    parser.add_argument("--execute", action="store_true")
    asyncio.run(run(parser.parse_args()))

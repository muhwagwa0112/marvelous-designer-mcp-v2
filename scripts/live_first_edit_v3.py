"""Execute the owned F-A journey on an initially empty MD scene; never auto-retry."""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from datetime import timedelta
from pathlib import Path

from mcp.shared.memory import create_connected_server_and_client_session

from marvd_mcp.adapters.project import compile_open_project
from marvd_mcp.atomic import atomic_write_bytes, sha256_file
from marvd_mcp.bootstrap import create_v3_runtime
from marvd_mcp.server import create_server
from marvd_mcp.shared.codec import NativeCodec, canonical_bytes


def operation(module, function, args):
    return {
        "kind": "api",
        "capability_id": f"api.{module}.{function}",
        "module": module,
        "function": function,
        "workflow": None,
        "args": args,
        "kwargs": {},
    }


def decode(result):
    if (
        result.get("transport_state") != "responded"
        or result.get("api_outcome") != "success"
        or result.get("postcondition_state") not in {"passed", "not_applicable"}
        or result.get("effect_state") not in {"none", "applied"}
    ):
        raise RuntimeError("Native outcome not settled: " + str(result.get("reason_code")))
    value = NativeCodec().decode(result["result"])
    return value["native_return"] if isinstance(value, dict) and "native_return" in value else value


def catalog_observation(snapshot):
    # Session-generated refs/epochs change after reopening. Compare every native
    # catalog attribute (including errors), while retaining both raw snapshots.
    generated = {'ref', 'observed_index', 'topology_epoch', 'identity_epoch', 'resolution'}
    return [
        {key: value for key, value in row.items() if key not in generated}
        for row in snapshot['fabrics']
    ]


async def run(args):
    root = args.output_root.resolve() / ("fa-" + str(uuid.uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    record = {
        "kind": "real_md_first_edit_fixture",
        "status": "running",
        "transport": "in_process_MCP_memory_protocol",
        "stdio_verified": False,
        "coordinate_unit": "native_unqualified",
        "operations": [],
        "phase": "inspect",
    }

    def persist(phase):
        record["phase"] = phase
        atomic_write_bytes(root / "journey.json", canonical_bytes(record))
        print(phase, flush=True)

    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    server = create_server(context)

    def call(op, **options):
        result = session.call(op, **options)
        record["operations"].append({"operation": op, "result": result})
        persist("native:" + op["capability_id"])
        return decode(result)

    try:
        with session.writer():
            before = session.inspect().value
            avatar_count = call(operation("export_api", "GetAvatarCount", []))
            if before["patterns"] or avatar_count != 0:
                raise RuntimeError(
                    "F-A requires no patterns or avatars; no existing scene will be reset"
                )
            # MD retains a default global fabric entry in an otherwise empty
            # scene. Preserve the complete baseline catalog through checkpoint.
            record['baseline_fabric_catalog'] = catalog_observation(before)
            record["before"] = before
            original = Path(session.original_path)
            record["original_path"] = str(original)
            record["original_sha256"] = sha256_file(original)
            atomic_write_bytes(root / "original-file-copy.zprj", original.read_bytes())
            checkpoint = session.checkpoint({"purpose": "original_empty_scene"})
            record["original_checkpoint"] = checkpoint
            persist("original_checkpoint")
            if not checkpoint["valid"]:
                raise RuntimeError("Original checkpoint failed; fixture not created")
            fabrics = []
            for path in args.fabric:
                fabrics.append(
                    call(
                        operation("fabric_api", "AddFabric", [str(path.resolve())]),
                        observed_preconditions=("owned_fixture_checkpoint",),
                    )
                )
            record["fixture_fabric_indices"] = fabrics
            for label, offset in (("__MCP_FA_FRONT", 0.0), ("__MCP_FA_BACK", 200.0)):
                points = [
                    (offset, 0.0, 0),
                    (offset + 100.0, 0.0, 0),
                    (offset + 100.0, 150.0, 0),
                    (offset, 150.0, 0),
                ]
                index = call(
                    operation(
                        "pattern_api", "CreatePatternWithPoints", [NativeCodec().encode(points)]
                    ),
                    observed_preconditions=("owned_fixture_checkpoint",),
                )
                snapshot = session.inspect().value
                row = next(item for item in snapshot["patterns"] if item["index"] == index)
                call(
                    operation("pattern_api", "SetPatternPieceName", [index, label]),
                    observed_preconditions=("target_resolved",),
                    target_preconditions=session.target_guard(row, snapshot),
                )
                snapshot = session.inspect().value
                row = next(item for item in snapshot['patterns'] if item['index'] == index)
                initial_fabric = fabrics[0] if label == '__MCP_FA_FRONT' else fabrics[1]
                material = next(
                    item for item in snapshot['fabrics'] if item['index'] == initial_fabric
                )
                call(
                    operation('fabric_api', 'AssignFabricToPattern', [initial_fabric, index, 1]),
                    observed_preconditions=('target_resolved', 'colorway_scope_resolved'),
                    target_preconditions=session.target_guard(row, snapshot, material),
                )
            fixture = session.save_copy(str(root / "fixture.zprj"))
            record["fixture_save"] = fixture
            if not fixture["valid"]:
                raise RuntimeError("Fixture save failed")
            persist("fixture_prepared")
        async with create_connected_server_and_client_session(
            server, read_timeout_seconds=timedelta(minutes=5)
        ) as client:

            async def tool(name, arguments):
                response = await client.call_tool(name, arguments)
                if response.isError:
                    raise RuntimeError(f"MCP tool {name} failed: {response.content}")
                value = response.structuredContent
                if value is None:
                    value = json.loads(response.content[0].text)
                record.setdefault("mcp_calls", []).append({"name": name, "result": value})
                persist("mcp:" + name)
                return value

            snapshot = (await tool("md_scene_inspect", {"pid": args.pid}))["snapshot"]
            front = next(p for p in snapshot["patterns"] if p["name"] == "__MCP_FA_FRONT")
            fabric = next(f for f in snapshot["fabrics"] if f["index"] == fabrics[1])
            edits = [
                {"kind": "rename", "pattern_ref": front["ref"], "name": "__MCP_FA_RENAMED"},
                {
                    "kind": "assign_fabric",
                    "pattern_ref": front["ref"],
                    "fabric_ref": fabric["ref"],
                    "scope": "current_colorway",
                },
            ]
            sealed = await tool(
                "md_plan_seal",
                {"edits": edits, "output_path": str(root / "edited.zprj"), "pid": args.pid},
            )
            if sealed.get("status") != "ready":
                raise RuntimeError("First edit plan not ready")
            applied = await tool(
                "md_plan_apply",
                {
                    "plan_id": sealed["plan_id"],
                    "approval_sha256": sealed["approval_sha256"],
                    "pid": args.pid,
                },
            )
            if applied.get("status") != "completed":
                raise RuntimeError("First edit did not complete")
            changed = (await tool("md_scene_inspect", {"pid": args.pid}))["snapshot"]
            target = next(p for p in changed["patterns"] if p["name"] == "__MCP_FA_RENAMED")
            if target["fabric_index"] != fabrics[1]:
                raise RuntimeError("Actual assigned fabric mismatch")
            restored = await tool(
                "md_plan_restore", {"plan_id": sealed["plan_id"], "pid": args.pid}
            )
            if restored.get("status") != "rolled_back":
                raise RuntimeError("First edit restore failed")
            record["restored_fixture"] = (await tool("md_scene_inspect", {"pid": args.pid}))[
                "snapshot"
            ]
            persist("first_edit_and_restore_verified")
            with session.writer():
                saved = applied["save_result"]
                expected_hash = saved["result"]["artifacts"][0]["sha256"]
                if sha256_file(root / "edited.zprj") != expected_hash:
                    raise RuntimeError("Owned edited output changed before reopen")
                reopened = session.call(
                    compile_open_project(str(root / "edited.zprj")),
                    internal_restore=True,
                    observed_preconditions=(
                        "project_load_semantics_explicit",
                        "checkpoint_valid",
                        "import_zprj_codec_registered",
                    ),
                )
                record["reopen_operation"] = reopened
                decode(reopened)
                session._accept_native_project_path(reopened)
                reopened_snapshot = session.inspect().value
                target = next(
                    p for p in reopened_snapshot["patterns"] if p["name"] == "__MCP_FA_RENAMED"
                )
                restored_material = next(
                    item
                    for item in reopened_snapshot['fabrics']
                    if item['index'] == target['fabric_index']
                )
                if restored_material['name'] != fabric['name']:
                    raise RuntimeError("Persisted fabric mismatch after reopen")
                record["reopened_snapshot"] = reopened_snapshot
                persist("saved_edit_reopened")
                restored_original = session.restore(checkpoint)
                record["original_restore"] = restored_original
                final = session.inspect().value
                if (
                    not restored_original["valid"]
                    or final["patterns"]
                    or catalog_observation(final) != record['baseline_fabric_catalog']
                    or call(operation('export_api', 'GetAvatarCount', [])) != 0
                ):
                    raise RuntimeError("Original empty scene restore mismatch")
                if sha256_file(original) != record["original_sha256"]:
                    raise RuntimeError("Original file changed")
                record["final"] = final
        record.update(
            status="completed",
            original_file_preserved=True,
            original_empty_scene_restored=True,
            topology_verified=False,
            sewing_verified=False,
            simulation_verified=False,
        )
        persist("completed")
    except BaseException as error:
        record.update(
            status="incomplete",
            error_type=type(error).__name__,
            error=str(error),
            automatic_retry_allowed=False,
            automatic_cleanup_performed=False,
        )
        persist("stopped")
        raise
    finally:
        server.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment", type=Path, required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--fabric", type=Path, action="append", required=True)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    if not args.execute or len(args.fabric) != 2 or any(not path.is_file() for path in args.fabric):
        parser.error("Explicit --execute and exactly two existing local fabric assets required")
    asyncio.run(run(args))

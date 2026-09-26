"""Final closeout inventory phase."""

from __future__ import annotations

from marvd_mcp.qualification.source_identity import (
    source_manifest,
)
from scripts.closeout_common import (
    REPO,
    SPEC,
    read,
    write,
)


def inventory(args):
    import asyncio

    from marvd_mcp.bootstrap import create_offline_runtime
    from marvd_mcp.evidence import PROFILE_CASES
    from marvd_mcp.server import create_server

    root = args.output_root
    server = create_server(create_offline_runtime(root / "private/offline-state"))
    try:
        tools = [tool.model_dump(mode="json") for tool in asyncio.run(server.list_tools())]
    finally:
        server.close()
    source = source_manifest(REPO)
    required = read(SPEC / "SURFACE_SCOPE.json")
    record = {
        "tools": tools,
        "profiles": {k: sorted(v) for k, v in PROFILE_CASES.items()},
        "requirements": required,
        "source": source,
        "rw_cases": read(REPO / "docs/remaining_work_20260923/ACCEPTANCE_CASES.json"),
        "fc_cases": read(SPEC / "ACCEPTANCE_CASES.json"),
    }
    write(root / "INVENTORY.json", record)
    from scripts.run_native_surface_cases import inventory_surface

    locked = REPO / "docs/final_closeout_20260926/inherited-scope-lock.json"
    surface = inventory_surface(REPO, locked, root / "surface-inventory")
    write(root / "SURFACE_MATRIX.json", surface["matrix"])
    return 0

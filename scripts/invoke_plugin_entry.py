"""One reviewed, ticket-free invocation of the installed v3 plugin entry (operator tool).

Use this when a queued request needs the plugin to run *without* a bootstrap ticket - the bootstrap
path always returns before draining the queue. It performs exactly one reviewed menu invocation, so
the operator decides when it happens; it never loops, never confirms a dialog and never retries by
itself.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from uuid import uuid4

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.config import PUBLIC_PLUGIN_SETTINGS  # noqa: E402
from marvd_mcp.plugin_entry import invoke_plugin_entry  # noqa: E402
from marvd_mcp.ui_worker import UIWorkerClient  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid", type=int, required=True, help="Marvelous Designer process id")
    parser.add_argument("--title", default=None, help="exact registered plugin title")
    parser.add_argument("--settings", type=Path, default=PUBLIC_PLUGIN_SETTINGS)
    parser.add_argument("--timeout", type=float, default=8.0)
    parser.add_argument("--request-id", default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    request_id = args.request_id or str(uuid4())
    client = UIWorkerClient(args.pid, timeout=args.timeout)
    result = invoke_plugin_entry(
        client,
        request_id=request_id,
        settings_path=args.settings,
        entry_title=args.title,
        timeout=args.timeout,
    )
    report = {"pid": args.pid, "request_id": request_id, **result}
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False), encoding="utf-8"
        )
    print(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False))
    return 0 if (result["invocation"] or {}).get("status") in (None, "delivered") else 1


if __name__ == "__main__":
    raise SystemExit(main())

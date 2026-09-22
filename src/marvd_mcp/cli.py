"""Thin CLI over the broker control plane (never starts MD work by itself)."""
from __future__ import annotations

import argparse
import json
import sys

from .broker import control


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="marvd-mcp", description=__doc__)
    parser.add_argument("--root", help="broker state root (default: per-user LOCALAPPDATA)")
    sub = parser.add_subparsers(dest="command", required=True)
    submit = sub.add_parser("submit", help="store a job durably")
    submit.add_argument("--kind", required=True)
    submit.add_argument("--request", default="{}", help="job request as JSON")
    submit.add_argument("--job-id")
    for name in ("status", "cancel"):
        child = sub.add_parser(name)
        child.add_argument("job_id")
    events = sub.add_parser("events")
    events.add_argument("job_id")
    events.add_argument("--after", type=int, default=0)
    args = parser.parse_args(argv)
    root = args.root
    from pathlib import Path
    root_path = Path(root) if root else None
    try:
        if args.command == "submit":
            result = control.submit(args.kind, json.loads(args.request), job_id=args.job_id,
                                    root=root_path)
        elif args.command == "status":
            result = control.status(args.job_id, root=root_path)
        elif args.command == "events":
            result = control.events(args.job_id, after=args.after, root=root_path)
        else:
            result = control.cancel(args.job_id, root=root_path)
    except (ValueError, LookupError) as error:
        print(json.dumps({"error": str(error)}))
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

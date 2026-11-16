"""Continue an approved completion batch from this source checkout.

Advance an ALREADY APPROVED run using its original durable journal. No batch,
confirmation, quality profile, deadline, native limit or replacement intent is
created here. This is an explicit local command, not a new resident service.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--profile-id", required=True)
    parser.add_argument("--allow-local-edits", action="store_true")
    parser.add_argument("--max-wait-seconds", type=float,
                        help="Optional local wait cap; never extends the approved run deadline")
    args = parser.parse_args()
    if args.max_wait_seconds is not None and not 0 <= args.max_wait_seconds <= 86400:
        parser.error("--max-wait-seconds must be finite and between 0 and 86400")
    repository = Path(__file__).resolve().parents[1]
    source = repository / "src"
    sys.path[:0] = [str(source), str(repository)]
    from marvd_mcp import server
    if not Path(server.__file__).resolve().is_relative_to(source):
        raise RuntimeError("COMPLETION_SERVER_SOURCE_MISMATCH")
    from marvd_mcp.bootstrap import create_v3_runtime
    from marvd_mcp.generated_store import GeneratedCandidateStore
    from marvd_mcp.broker.store import JobStore
    from marvd_mcp.generated_journey import run_generated_journey
    from marvd_mcp.shared.protocol import strict_uuid

    strict_uuid(args.run_id)
    context = create_v3_runtime(args.deployment, allow_local_edits=args.allow_local_edits)
    host = server.create_server(context, tool_mode="core")
    try:
        bridge = context.bridge
        store = GeneratedCandidateStore(JobStore(bridge.authority_root), approval_root=bridge.root)
        plan = store.load_approved_batch(args.run_id)
        if store.approval_manifest(args.run_id)["production_profile_id"] != args.profile_id:
            raise ValueError("COMPLETION_APPROVED_PROFILE_CHANGED")
        deadline = datetime.fromisoformat(plan.deadline_utc.replace("Z", "+00:00"))
        if deadline.tzinfo is None:
            raise ValueError("COMPLETION_EXPLICIT_UTC_DEADLINE_REQUIRED")
        remaining = max(0.0, (deadline - datetime.now(timezone.utc)).total_seconds())
        if args.max_wait_seconds is not None:
            remaining = min(remaining, args.max_wait_seconds)
        end = time.monotonic() + remaining
        while True:
            progress = run_generated_journey(bridge, args.run_id, profile_id=args.profile_id,
                max_wait_seconds=min(60.0, max(0.0, end - time.monotonic())))
            if progress.state != "observe_only" or progress.action_id is None:
                break
            child = store.child_job(progress.action_id)
            # Only accepted, normally running work may consume further waiting.
            # Unknown SDK/consumer outcomes, missing children and input failures
            # return their original reason without issuing another attempt.
            if child is None or child["state"] not in {"queued", "running"} or time.monotonic() >= end:
                break
        print(json.dumps({"run_id": args.run_id, "profile_id": args.profile_id,
            "approved_deadline_utc": plan.deadline_utc, "progress": asdict(progress),
            "delivery_verified": progress.state == "completed"}, ensure_ascii=False, indent=2))
    finally:
        host.close()


if __name__ == "__main__":
    main()

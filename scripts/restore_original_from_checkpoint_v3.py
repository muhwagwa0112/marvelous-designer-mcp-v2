"""Restore an owned original from its checkpoint after an aborted recipe run.

Operator recovery for the case where a recipe stopped before its own failure restore,
for example because the writer lease was quarantined by an uncertain request. The
checkpoint must live inside the deployment state root and keep its recorded hash.
"""

import argparse
from pathlib import Path
from uuid import uuid4

from marvd_mcp.atomic import sha256_file
from marvd_mcp.bootstrap import create_v3_runtime
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.shared.codec import canonical_bytes


def run(args):
    if not args.execute:
        raise ValueError("Explicit --execute required")
    checkpoint = args.checkpoint.resolve(strict=True)
    if sha256_file(checkpoint) != args.checkpoint_sha256:
        raise ValueError("CHECKPOINT_CHANGED")
    root = args.output_root.resolve() / ("restore-" + str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    record = {
        "status": "running",
        "checkpoint": str(checkpoint),
        "checkpoint_sha256": args.checkpoint_sha256,
    }

    def persist(phase):
        record["phase"] = phase
        (root / "journey.json").write_bytes(canonical_bytes(record))
        print(phase, str(root), flush=True)

    try:
        with session.writer():
            record["before"] = session.inspect().value
            persist("before")
            record["restore"] = session.restore(
                {"path": str(checkpoint), "sha256": args.checkpoint_sha256, "valid": True}
            )
            record["after"] = session.inspect().value
            avatars = returned(
                session.call(
                    {
                        "kind": "api",
                        "capability_id": "api.export_api.GetAvatarCount",
                        "module": "export_api",
                        "function": "GetAvatarCount",
                        "workflow": None,
                        "args": [],
                        "kwargs": {},
                    },
                    timeout=60,
                )
            )
            record["avatars_after"] = avatars
            if not record["restore"]["valid"] or record["after"]["patterns"] or avatars != 0:
                raise ValueError("RESTORE_VERIFICATION_FAILED")
            record.update(status="restored", patterns_after=len(record["after"]["patterns"]))
            persist("restored")
    except BaseException as error:
        record.update(status="incomplete", error_type=type(error).__name__, error=str(error)[:300])
        persist("stopped")
        raise
    finally:
        context.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment", type=Path, required=True)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--checkpoint-sha256", required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--execute", action="store_true")
    run(parser.parse_args())

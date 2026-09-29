"""Append a Resolution record for an observation condition whose prerequisite is now met (R6).

The original record is never edited: the resolution names the fingerprint it supersedes and carries
the evidence file's hash, so a later reader can check what changed. The condition values default to
the recorded ones because resolving means the *prerequisite* changed, not the build.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.atomic import sha256_file  # noqa: E402
from marvd_mcp.observation import ConditionRegistry  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, required=True)
    parser.add_argument("--source-id", required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--build", default=None)
    parser.add_argument("--contract", default=None)
    parser.add_argument("--fixture", default=None)
    args = parser.parse_args(argv)
    registry = ConditionRegistry(args.registry)
    open_rows = registry.open_conditions(args.source_id)
    if not open_rows:
        print(json.dumps({"status": "no_open_condition", "source_id": args.source_id}))
        return 2
    current = open_rows[-1]
    resolved = registry.resolve(
        source_id=args.source_id,
        supersedes=current.fingerprint,
        build=args.build or current.build,
        contract=args.contract or current.contract,
        fixture=args.fixture or current.fixture,
        evidence={
            "evidence_path": str(args.evidence),
            "evidence_sha256": sha256_file(args.evidence),
            "superseded_question": current.question,
        },
    )
    print(
        json.dumps(
            {
                "status": "resolved",
                "source_id": args.source_id,
                "superseded": current.fingerprint,
                "resolution": resolved.to_dict(),
                "still_open": sorted(
                    {
                        row.source_id
                        for row in registry.records()
                        if row.condition_state == "open" and row.supersedes is None
                    }
                ),
            },
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Append a Resolution record for a conditional blocker whose prerequisite is now satisfied (R6).

It never edits the original record: the resolution names the fingerprint it supersedes and carries
the evidence file's hash, so a later reader can check what changed. The condition values default to
the ones on the open record, because resolving means the *prerequisite* changed, not the build.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.atomic import sha256_file  # noqa: E402
from marvd_mcp.observation import BlockerRegistry  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, required=True)
    parser.add_argument("--case-id", required=True)
    parser.add_argument("--evidence", type=Path, required=True,
                        help="file that demonstrates the prerequisite is now met")
    parser.add_argument("--build", default=None)
    parser.add_argument("--contract", default=None)
    parser.add_argument("--fixture", default=None)
    args = parser.parse_args(argv)
    registry = BlockerRegistry(args.registry)
    open_records = registry.open_blockers(args.case_id)
    if not open_records:
        print(json.dumps({"status": "no_open_blocker", "case_id": args.case_id}))
        return 2
    current = open_records[-1]
    resolved = registry.resolve(
        case_id=args.case_id,
        build=args.build or current.build,
        contract=args.contract or current.contract,
        fixture=args.fixture or current.fixture,
        supersedes=current.fingerprint,
        evidence={"evidence_path": str(args.evidence),
                  "evidence_sha256": sha256_file(args.evidence),
                  "superseded_condition": current.condition})
    print(json.dumps({"status": "resolved", "case_id": args.case_id,
                      "superseded": current.fingerprint, "resolution": resolved.to_dict(),
                      "still_blocked": sorted(registry.applicability_blockers())},
                     indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

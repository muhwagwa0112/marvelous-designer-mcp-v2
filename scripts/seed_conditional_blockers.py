"""Seed the conditional blocker registry from the recorded, still-open prerequisites (R6).

Each entry states the *condition* under which the capability is unavailable (build + contract +
fixture) so the same probe is not repeated until that condition changes. The list is deliberately
small and factual: it mirrors what `docs/WORK_ORDER_PROBLEMS_20260922.md` already recorded.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.observation import BlockerRegistry  # noqa: E402

BUILD = "2026.1.149.58486"
CONTRACT = "cbc02478"

ENTRIES = (
    ("AC-081", "animation", "motion fixture U07 absent",
     ("reviewed avatar rig", "user-owned motion source"), "user", "U07"),
    ("AC-082", "animation", "motion fixture U07 absent",
     ("reviewed avatar rig", "user-owned motion source"), "user", "U07"),
    ("AC-083", "animation", "motion fixture U07 absent",
     ("reviewed avatar rig", "user-owned motion source"), "user", "U07"),
    ("AC-079", "static_export", "consumer tool session absent",
     ("Blender 4.5.8 session",), "user", "consumer"),
    ("AC-086", "core_readonly", "license/login modal observation required",
     ("interactive MD login",), "user", "ui-session"),
    ("AC-073", "simulation", "world-position/collision getter absent",
     ("reviewed collision observation primitive",), "runtime", "collision"),
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path,
                        default=REPO / "artifacts" / "host-fixtures"
                        / "blocker-registry-20260922.json")
    parser.add_argument("--build", default=BUILD)
    parser.add_argument("--contract", default=CONTRACT)
    args = parser.parse_args(argv)
    registry = BlockerRegistry(args.registry)
    added, skipped = [], []
    for case_id, capability, condition, prerequisites, owner, fixture in ENTRIES:
        decision = registry.should_probe(case_id=case_id, build=args.build,
                                         contract=args.contract, fixture=fixture)
        if not decision["run"]:
            skipped.append(case_id)
            continue
        registry.record(case_id=case_id, capability=capability, condition=condition,
                        build=args.build, contract=args.contract, fixture=fixture,
                        prerequisites=prerequisites, owner=owner,
                        evidence={"source": "docs/WORK_ORDER_PROBLEMS_20260922.md",
                                  "observed": "not available"})
        added.append(case_id)
    print(json.dumps({"registry": str(args.registry), "added": added, "already_blocked": skipped,
                      "open_blockers": sorted(registry.applicability_blockers())},
                     indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Answer "may this probe run?" from the blocker registry, before any native call (R6 / LR15).

It runs the same request twice: once with the recorded condition (must be refused, with the owner
and prerequisites) and once with a changed build to show the condition change is what reopens the
probe. Nothing here calls MD; the report is evidence about the decision, not about the product.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.observation import BlockerRegistry  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path,
                        default=REPO / "artifacts" / "host-fixtures"
                        / "blocker-registry-20260922.json")
    parser.add_argument("--build", default=None, help="default: the newest recorded build")
    parser.add_argument("--changed-build", default="next-build",
                        help="a build value that represents a real condition change")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    registry = BlockerRegistry(args.registry)
    blockers = registry.applicability_blockers()
    if not blockers:
        print(json.dumps({"status": "no_open_blockers", "registry": str(args.registry)}))
        return 0
    decisions = {}
    for case_id, blocker in sorted(blockers.items()):
        build = args.build or blocker["build"]
        refused = registry.should_probe(case_id=case_id, build=build,
                                        contract=blocker["contract"], fixture=blocker["fixture"])
        reopened = registry.should_probe(case_id=case_id, build=args.changed_build,
                                         contract=blocker["contract"], fixture=blocker["fixture"])
        decisions[case_id] = {"condition": blocker["condition"], "owner": blocker["owner"],
                              "prerequisites": blocker["prerequisites"], "recorded": refused,
                              "after_condition_change": reopened}
    report = {"schema_version": 1, "registry": str(args.registry),
              "generated_at": datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"),
              "recorded_build": args.build or "per-case recorded build",
              "changed_build": args.changed_build, "native_calls": 0, "decisions": decisions}
    out = args.out or REPO / "docs" / "verification" / "lr15-probe-plan-20260922.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    failures = [case for case, row in decisions.items()
                if row["recorded"]["run"] or not row["after_condition_change"]["run"]]
    print(json.dumps({"report": str(out), "cases": len(decisions),
                      "refused_while_blocked": sum(1 for row in decisions.values()
                                                   if not row["recorded"]["run"]),
                      "reopened_on_change": sum(1 for row in decisions.values()
                                                if row["after_condition_change"]["run"]),
                      "failures": failures}, indent=2, sort_keys=True))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

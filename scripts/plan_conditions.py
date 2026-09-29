"""Answer "may this scope be probed?" from the condition registry, before any native call (R6/LR15).

It asks twice for every recorded condition: once with the recorded condition (must refuse, with the
owner, the resolving work and the whole block scope) and once with a changed build to show that only
a real condition change reopens the probe. No MD instance is touched and no case verdict is set -
the cases stay ``not_run``.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.observation import ConditionRegistry  # noqa: E402

DEFAULT_REGISTRY = REPO / "artifacts" / "host-fixtures" / "condition-registry-20260922.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    parser.add_argument(
        "--changed-build",
        default="next-build",
        help="build value representing a real condition change",
    )
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    registry = ConditionRegistry(args.registry)
    source_ids = sorted(
        {
            row.source_id
            for row in registry.records()
            if row.condition_state == "open" and row.supersedes is None
        }
    )
    if not source_ids:
        print(json.dumps({"status": "no_open_conditions", "registry": str(args.registry)}))
        return 0
    decisions = {}
    for source_id in source_ids:
        open_rows = registry.open_conditions(source_id)
        if not open_rows:
            continue
        current = open_rows[-1]
        recorded = registry.should_probe(
            source_id=source_id,
            build=current.build,
            contract=current.contract,
            fixture=current.fixture,
        )
        reopened = registry.should_probe(
            source_id=source_id,
            build=args.changed_build,
            contract=current.contract,
            fixture=current.fixture,
        )
        decisions[source_id] = {
            "question": current.question,
            "owner": current.owner,
            "resolve_with": current.resolve_with,
            "block_scope": current.block_scope,
            "case_ids": list(current.case_ids),
            "case_state": current.case_state,
            "requires_user_input": current.requires_user_input,
            "prerequisites": list(current.prerequisites),
            "recorded": recorded,
            "after_condition_change": reopened,
        }
    report = {
        "schema_version": 2,
        "registry": str(args.registry),
        "generated_at": datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"),
        "changed_build": args.changed_build,
        "native_calls": 0,
        "case_verdicts_set": [],
        "decisions": decisions,
    }
    out = args.out or (
        REPO / "docs" / "verification" / f"lr15-condition-plan-{report['generated_at']}.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False), encoding="utf-8"
    )
    failures = [
        source_id
        for source_id, row in decisions.items()
        if row["recorded"]["run"] or not row["after_condition_change"]["run"]
    ]
    print(
        json.dumps(
            {
                "report": str(out),
                "conditions": len(decisions),
                "refused_while_open": sum(
                    1 for row in decisions.values() if not row["recorded"]["run"]
                ),
                "reopened_on_change": sum(
                    1 for row in decisions.values() if row["after_condition_change"]["run"]
                ),
                "owner": {source_id: row["owner"] for source_id, row in decisions.items()},
                "failures": failures,
            },
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
        )
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Seed the observation-condition registry from the work order itself, not from opinion (R6).

Owner, ``resolve_with`` and ``block_scope`` come from the work order's own
``data/uncertainties.json``; the two facts that are not uncertainties (collision getter absence,
license/login modal) cite the document that recorded them. Seeding never sets a case verdict: cases
stay ``not_run`` and only the scope a condition blocks is named.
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

UNCERTAINTIES = (
    REPO
    / "artifacts"
    / "work-order-20260921"
    / "MD_MCP_Work_Order_20260921"
    / "data"
    / "uncertainties.json"
)
DEFAULT_REGISTRY = REPO / "artifacts" / "host-fixtures" / "condition-registry-20260922.json"
BUILD = "2026.1.149.58486"
CONTRACT = "cbc02478"
U07_CASES = ("AC-081", "AC-082", "AC-083")
U10_CASES = ("AC-079",)


def uncertainties(path: Path = UNCERTAINTIES) -> dict[str, dict]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    items = payload.get("items") if isinstance(payload, dict) else payload
    if not isinstance(items, list) or not items:
        raise ValueError("UNCERTAINTIES_UNAVAILABLE")
    return {str(item["id"]): item for item in items}


def seed_u07(
    registry: ConditionRegistry, *, build: str, contract: str, source: dict[str, dict]
) -> str:
    entry = source["U07"]
    if not registry.should_probe(source_id="U07", build=build, contract=contract, fixture="U07")[
        "run"
    ]:
        return "skipped"
    # The motion fixture is generated deterministically (N09); the condition stays recorded so the
    # remaining native-only part is visible as a scope outcome instead of a request to a person.
    registry.record(
        source_id="U07",
        question=entry["question"],
        owner=entry["owner"],
        resolve_with="deterministic_own_motion_fixture",
        block_scope=entry["block_scope"],
        build=build,
        contract=contract,
        fixture="U07",
        case_ids=U07_CASES,
        prerequisites=["generate_cdwo_fixtures.py --root <owned root>"],
        evidence={
            "source": UNCERTAINTIES.name,
            "work_order": entry,
            "scope_outcome": "NOT_RUN_ENVIRONMENT for native BVH mapping",
            "generated_by": "marvd_mcp.qualification.fixtures",
        },
    )
    return "added"


def seed_u10(
    registry: ConditionRegistry,
    *,
    build: str,
    contract: str,
    source: dict[str, dict],
    evidence: Path | None,
) -> list[str]:
    """U10 (consumer compatibility) is resolved by the selected consumer import we performed."""
    entry = source["U10"]
    events: list[str] = []
    if registry.should_probe(source_id="U10", build=build, contract=contract, fixture="consumer")[
        "run"
    ]:
        registry.record(
            source_id="U10",
            question=entry["question"],
            owner=entry["owner"],
            resolve_with=entry["resolve_with"],
            block_scope=entry["block_scope"],
            build=build,
            contract=contract,
            fixture="consumer",
            case_ids=U10_CASES,
            prerequisites=["selected consumer import"],
            evidence={"source": UNCERTAINTIES.name, "work_order": entry},
        )
        events.append("U10-added")
    open_rows = registry.open_conditions("U10")
    if open_rows and evidence is not None and evidence.is_file():
        registry.resolve(
            source_id="U10",
            supersedes=open_rows[-1].fingerprint,
            build=build,
            contract=contract,
            fixture="consumer",
            evidence={
                "evidence_path": str(evidence),
                "evidence_sha256": sha256_file(evidence),
                "measured_with": ["OpenUSD 0.25.11", "Blender 4.5.8"],
            },
        )
        events.append("U10-resolved")
    return events or ["U10-skipped"]


def seed_capability_conditions(
    registry: ConditionRegistry, *, build: str, contract: str
) -> list[str]:
    events = []
    if registry.should_probe(
        source_id="PROBLEM-AC073", build=build, contract=contract, fixture="collision"
    )["run"]:
        registry.record(
            source_id="PROBLEM-AC073",
            question="world-position/collision getter absent",
            owner="runtime",
            resolve_with="reviewed collision observation primitive",
            block_scope="collision observation",
            build=build,
            contract=contract,
            fixture="collision",
            case_ids=["AC-073"],
            prerequisites=["reviewed collision observation primitive"],
            evidence={"source": "docs/WORK_ORDER_PROBLEMS_20260922.md"},
        )
        events.append("PROBLEM-AC073-added")
    if registry.should_probe(
        source_id="RECOVERY-USER-INPUT", build=build, contract=contract, fixture="ui-session"
    )["run"]:
        registry.record(
            source_id="RECOVERY-USER-INPUT",
            question="license/login modal observation",
            owner="user",
            resolve_with="사용자 자격증명/로그인 입력(자동 정상화 금지)",
            block_scope="license/login modal observation",
            build=build,
            contract=contract,
            fixture="ui-session",
            case_ids=["AC-086"],
            prerequisites=["interactive MD login"],
            requires_user_input=True,
            evidence={
                "source": "02_RECOVERY_PROTOCOL.md#UI 라이선스/로그인/알 수 없는 모달",
                "design_rule": "인증/라이선스 입력은 사용자가 처리하며 자동 정상화하지 않는다",
            },
        )
        events.append("RECOVERY-USER-INPUT-added")
    return events or ["capability-conditions-skipped"]


def scope_outcomes(registry: ConditionRegistry) -> list[dict]:
    """Every open condition ends as a scope outcome, never as a wait for a person (N09 step 7)."""
    from marvd_mcp.observation.conditions import scoped_outcome

    outcomes: list[dict] = []
    for condition in registry.records():
        if condition.condition_state != "open":
            continue
        outcome = scoped_outcome(condition)
        outcomes.append(
            {
                "source_id": condition.source_id,
                "block_scope": condition.block_scope,
                "status": outcome["status"],
                "scope": outcome["scope"],
            }
        )
    return outcomes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--build", default=BUILD)
    parser.add_argument("--contract", default=CONTRACT)
    parser.add_argument("--consumer-evidence", type=Path, default=None)
    args = parser.parse_args(argv)
    source = uncertainties()
    registry = ConditionRegistry(args.registry)
    events = [seed_u07(registry, build=args.build, contract=args.contract, source=source)]
    events += seed_u10(
        registry,
        build=args.build,
        contract=args.contract,
        source=source,
        evidence=args.consumer_evidence,
    )
    events += seed_capability_conditions(registry, build=args.build, contract=args.contract)
    open_rows = [
        row
        for row in registry.records()
        if row.condition_state == "open" and row.supersedes is None
    ]
    print(
        json.dumps(
            {
                "registry": str(args.registry),
                "events": events,
                "open_conditions": [row.to_dict() for row in open_rows],
                "cases_with_conditions": sorted(registry.conditions_by_case()),
            },
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

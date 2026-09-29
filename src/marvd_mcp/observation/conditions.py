"""Work-order observation conditions: record what a condition still needs, not a case verdict (R6).

The work order already defines the vocabulary this module uses. Each uncertainty in
``data/uncertainties.json`` names a *question*, an ``owner`` (a work package, not a person), how it
is ``resolve_with``, and the ``block_scope`` the answer blocks. This registry records exactly those
fields per condition, plus the condition fingerprint (build + contract + fixture) so the same probe
is not repeated while the condition is unchanged.

It deliberately does **not** set a case's ``execution_state``. That state belongs to the acceptance
catalog and is one of ``not_run / blocked / failed / verified``; ``blocked`` means *the execution
path itself is uncertain*, which is a judgement this registry is not entitled to make. Nor does it
hand work to the user: ``owner: user`` appears only where the design requires a person (credentials,
license/login modals, rights-unsettled user assets).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 2
OPEN = "open"
RESOLVED = "resolved"
CASE_STATES = ("not_run", "blocked", "failed", "verified")
USER_INPUT_OWNERS = ("user",)


def condition_fingerprint(*, build: str, contract: str, fixture: str) -> str:
    payload = {"build": str(build), "contract": str(contract), "fixture": str(fixture)}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Condition:
    """One recorded, still-open (or resolved) observation condition from the work order."""

    source_id: str
    question: str
    owner: str
    resolve_with: str
    block_scope: str
    build: str
    contract: str
    fixture: str
    case_ids: tuple[str, ...] = ()
    prerequisites: tuple[str, ...] = ()
    requires_user_input: bool = False
    condition_state: str = OPEN
    case_state: str = "not_run"
    blocks_execution: bool = False
    evidence: Mapping[str, Any] = field(default_factory=dict)
    supersedes: str | None = None

    def __post_init__(self) -> None:
        if not self.source_id or not self.question or not self.owner:
            raise ValueError("CONDITION_IDENTITY_REQUIRED")
        if self.condition_state not in (OPEN, RESOLVED):
            raise ValueError("CONDITION_STATE_INVALID")
        if self.case_state not in CASE_STATES:
            raise ValueError("CONDITION_CASE_STATE_INVALID")
        if self.requires_user_input and self.owner != "user":
            raise ValueError("CONDITION_USER_INPUT_OWNER_INVALID")
        if self.owner == "user" and not self.requires_user_input:
            # Handing work to a person is only allowed at a design-stated user-input boundary.
            raise ValueError("CONDITION_USER_OWNER_REQUIRES_USER_INPUT")

    @property
    def fingerprint(self) -> str:
        return condition_fingerprint(build=self.build, contract=self.contract, fixture=self.fixture)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "question": self.question,
            "owner": self.owner,
            "resolve_with": self.resolve_with,
            "block_scope": self.block_scope,
            "build": self.build,
            "contract": self.contract,
            "fixture": self.fixture,
            "case_ids": list(self.case_ids),
            "prerequisites": list(self.prerequisites),
            "requires_user_input": bool(self.requires_user_input),
            "condition_state": self.condition_state,
            "case_state": self.case_state,
            "blocks_execution": bool(self.blocks_execution),
            "evidence": dict(self.evidence),
            "supersedes": self.supersedes,
            "fingerprint": self.fingerprint,
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> Condition:
        return cls(
            source_id=value["source_id"],
            question=value["question"],
            owner=value["owner"],
            resolve_with=value.get("resolve_with", "unknown"),
            block_scope=value.get("block_scope", "unstated"),
            build=value.get("build", "unknown"),
            contract=value.get("contract", "unknown"),
            fixture=value.get("fixture", "none"),
            case_ids=tuple(value.get("case_ids") or ()),
            prerequisites=tuple(value.get("prerequisites") or ()),
            requires_user_input=bool(value.get("requires_user_input")),
            condition_state=value.get("condition_state", OPEN),
            case_state=value.get("case_state", "not_run"),
            blocks_execution=bool(value.get("blocks_execution")),
            evidence=dict(value.get("evidence") or {}),
            supersedes=value.get("supersedes"),
        )


SCOPE_OUTCOMES = ("NOT_RUN_AUTH", "NOT_RUN_PROTECTED_STATE", "NOT_RUN_ENVIRONMENT", "INCONCLUSIVE")


def scoped_outcome(condition: Condition) -> dict[str, Any]:
    """Resolve one condition to a terminal scope outcome instead of waiting for a person (N09).

    A user-input boundary (credentials, license/login modal, rights-unsettled assets) ends the
    *scope* as NOT_RUN_AUTH; a missing host/tool ends it as NOT_RUN_ENVIRONMENT. The case itself is
    never upgraded or downgraded here, and no condition asks the user to come back later.
    """
    if condition.requires_user_input or condition.owner in USER_INPUT_OWNERS:
        return {
            "status": "NOT_RUN_AUTH",
            "scope": condition.block_scope,
            "source_id": condition.source_id,
            "question": condition.question,
            "owner": condition.owner,
            "resolve_with": condition.resolve_with,
            "fingerprint": condition.fingerprint,
            "native_calls": 0,
            "note": "credentials and licence/login states are out of scope for automation",
        }
    if condition.resolve_with in {"native_host", "md_native", "host_fixture"}:
        return {
            "status": "NOT_RUN_ENVIRONMENT",
            "scope": condition.block_scope,
            "source_id": condition.source_id,
            "fingerprint": condition.fingerprint,
            "prerequisites": list(condition.prerequisites),
            "native_calls": 0,
        }
    return {
        "status": "INCONCLUSIVE",
        "scope": condition.block_scope,
        "source_id": condition.source_id,
        "fingerprint": condition.fingerprint,
        "resolve_with": condition.resolve_with,
        "native_calls": 0,
    }


def proof_scope_outcome(condition: Condition, proof: Mapping[str, Any] | None) -> dict[str, Any]:
    """Turn a recorded proof into a resolved condition, or keep the scope outcome explicit."""
    if not proof:
        return scoped_outcome(condition)
    verified = bool(proof.get("verified"))
    return {
        "status": "resolved" if verified else "INCONCLUSIVE",
        "scope": condition.block_scope,
        "source_id": condition.source_id,
        "fingerprint": condition.fingerprint,
        "evidence": dict(proof),
        "native_calls": int(proof.get("native_calls") or 0),
    }


class ConditionRegistry:
    """Append-only registry of work-order observation conditions."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def _load(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        records = payload.get("records") if isinstance(payload, dict) else payload
        if not isinstance(records, list):
            raise ValueError("CONDITION_REGISTRY_INVALID")
        return records

    def _write(self, records: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(
                {"schema_version": SCHEMA_VERSION, "records": records}, indent=2, sort_keys=True
            ),
            encoding="utf-8",
        )

    def records(self) -> list[Condition]:
        return [Condition.from_mapping(row) for row in self._load()]

    def append(self, condition: Condition) -> Condition:
        records = self._load()
        for row in records:
            existing = Condition.from_mapping(row)
            if (
                existing.source_id == condition.source_id
                and existing.fingerprint == condition.fingerprint
                and existing.condition_state == condition.condition_state == OPEN
                and existing.supersedes is None
            ):
                raise ValueError("CONDITION_ALREADY_RECORDED")
        records.append(condition.to_dict())
        self._write(records)
        return condition

    def record(
        self,
        *,
        source_id: str,
        question: str,
        owner: str,
        resolve_with: str,
        block_scope: str,
        build: str,
        contract: str,
        fixture: str,
        case_ids: Iterable[str] = (),
        prerequisites: Iterable[str] = (),
        requires_user_input: bool = False,
        blocks_execution: bool = False,
        evidence: Mapping[str, Any] | None = None,
        supersedes: str | None = None,
    ) -> Condition:
        return self.append(
            Condition(
                source_id=source_id,
                question=question,
                owner=owner,
                resolve_with=resolve_with,
                block_scope=block_scope,
                build=build,
                contract=contract,
                fixture=fixture,
                case_ids=tuple(case_ids),
                prerequisites=tuple(prerequisites),
                requires_user_input=requires_user_input,
                blocks_execution=blocks_execution,
                evidence=dict(evidence or {}),
                supersedes=supersedes,
            )
        )

    def resolve(
        self,
        *,
        source_id: str,
        supersedes: str,
        build: str,
        contract: str,
        fixture: str,
        evidence: Mapping[str, Any] | None = None,
    ) -> Condition:
        """Append a resolved record naming the open one it supersedes (history is never edited)."""
        if not supersedes:
            raise ValueError("SUPERSEDES_REQUIRED")
        previous = [row for row in self.open_conditions(source_id)]
        if not previous:
            raise LookupError("CONDITION_NOT_FOUND")
        last = previous[-1]
        return self.append(
            Condition(
                source_id=source_id,
                question=last.question,
                owner=last.owner,
                resolve_with=last.resolve_with,
                block_scope=last.block_scope,
                build=build,
                contract=contract,
                fixture=fixture,
                case_ids=last.case_ids,
                prerequisites=(),
                requires_user_input=last.requires_user_input,
                condition_state=RESOLVED,
                case_state=last.case_state,
                blocks_execution=last.blocks_execution,
                evidence=dict(evidence or {}),
                supersedes=supersedes,
            )
        )

    def open_conditions(self, source_id: str) -> list[Condition]:
        history = [row for row in self.records() if row.source_id == source_id]
        closed = {row.supersedes for row in history if row.supersedes}
        return [
            row
            for row in history
            if row.condition_state == OPEN
            and row.supersedes is None
            and row.fingerprint not in closed
        ]

    def conditions_by_case(self) -> dict[str, list[Condition]]:
        buckets: dict[str, list[Condition]] = {}
        for source_id in {row.source_id for row in self.records()}:
            for condition in self.open_conditions(source_id):
                for case_id in condition.case_ids:
                    buckets.setdefault(case_id, []).append(condition)
        return buckets

    def should_probe(
        self, *, source_id: str, build: str, contract: str, fixture: str
    ) -> dict[str, Any]:
        """May this scope be probed now? Same condition, no; changed condition, yes."""
        wanted = condition_fingerprint(build=build, contract=contract, fixture=fixture)
        history = [row for row in self.records() if row.source_id == source_id]
        if not history:
            return {"run": True, "reason_code": "NO_RECORDED_CONDITION", "fingerprint": wanted}
        open_rows = self.open_conditions(source_id)
        if not open_rows:
            return {"run": True, "reason_code": "CONDITION_RESOLVED", "fingerprint": wanted}
        latest = open_rows[-1]
        if latest.fingerprint == wanted:
            return {
                "run": False,
                "reason_code": "CONDITION_OPEN_UNCHANGED",
                "question": latest.question,
                "owner": latest.owner,
                "resolve_with": latest.resolve_with,
                "block_scope": latest.block_scope,
                "prerequisites": list(latest.prerequisites),
                "requires_user_input": latest.requires_user_input,
                "fingerprint": wanted,
            }
        return {
            "run": True,
            "reason_code": "CONDITION_CHANGED",
            "fingerprint": wanted,
            "previous_fingerprint": latest.fingerprint,
            "supersedes": latest.fingerprint,
        }

    def case_conditions(self) -> dict[str, dict[str, Any]]:
        """Per-case condition view for the applicability engine.

        ``execution_state`` is always ``not_run``: this registry never upgrades or downgrades a case
        verdict, and ``blocks_execution`` stays false unless a condition really makes the *path*
        uncertain.
        """
        view: dict[str, dict[str, Any]] = {}
        for case_id, conditions in self.conditions_by_case().items():
            primary = conditions[0]
            view[case_id] = {
                "execution_state": "not_run",
                "blocks_execution": all(row.blocks_execution for row in conditions),
                "requires_user_input": any(row.requires_user_input for row in conditions),
                "sources": [
                    {
                        "source_id": row.source_id,
                        "question": row.question,
                        "owner": row.owner,
                        "resolve_with": row.resolve_with,
                        "block_scope": row.block_scope,
                        "prerequisites": list(row.prerequisites),
                    }
                    for row in conditions
                ],
                "owner": primary.owner,
                "block_scope": primary.block_scope,
            }
        return view

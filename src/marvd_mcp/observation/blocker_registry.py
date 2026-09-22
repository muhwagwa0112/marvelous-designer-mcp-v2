"""Conditional blockers: a negative capability is recorded, not re-probed forever (R6 / LR15).

When a capability cannot be observed for a specific *condition* (build + contract + fixture), that
is a fact about the condition, not an invitation to run the same probe again. The registry stores
one append-only record per (case, condition) with the prerequisites and the owner of the following
work, and answers ``should_probe`` from that evidence: unchanged condition, no probe; changed
condition, a new record and a fresh permission to probe. Records are never edited or deleted - a
condition change supersedes by adding a new record that names the one it replaces.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

SCHEMA_VERSION = 1
UNRESOLVED = "blocked"
RESOLVED = "resolved"


def condition_fingerprint(*, build: str, contract: str, fixture: str) -> str:
    payload = {"build": str(build), "contract": str(contract), "fixture": str(fixture)}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Blocker:
    case_id: str
    capability: str
    condition: str
    build: str
    contract: str
    fixture: str
    prerequisites: tuple[str, ...] = ()
    owner: str | None = None
    evidence: Mapping[str, Any] = field(default_factory=dict)
    state: str = UNRESOLVED
    supersedes: str | None = None

    @property
    def fingerprint(self) -> str:
        return condition_fingerprint(build=self.build, contract=self.contract, fixture=self.fixture)

    def to_dict(self) -> dict[str, Any]:
        return {"case_id": self.case_id, "capability": self.capability, "condition": self.condition,
                "build": self.build, "contract": self.contract, "fixture": self.fixture,
                "prerequisites": list(self.prerequisites), "owner": self.owner,
                "evidence": dict(self.evidence), "state": self.state,
                "supersedes": self.supersedes, "fingerprint": self.fingerprint}

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> Blocker:
        return cls(case_id=value["case_id"], capability=value.get("capability", "unknown"),
                   condition=value["condition"], build=value.get("build", "unknown"),
                   contract=value.get("contract", "unknown"), fixture=value.get("fixture", "none"),
                   prerequisites=tuple(value.get("prerequisites") or ()), owner=value.get("owner"),
                   evidence=dict(value.get("evidence") or {}), state=value.get("state", UNRESOLVED),
                   supersedes=value.get("supersedes"))


class BlockerRegistry:
    """Append-only JSON registry (one file, stable order, no in-place rewriting of records)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def _load(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        records = payload.get("records") if isinstance(payload, dict) else payload
        if not isinstance(records, list):
            raise ValueError("BLOCKER_REGISTRY_INVALID")
        return records

    def records(self) -> list[Blocker]:
        return [Blocker.from_mapping(row) for row in self._load()]

    def append(self, blocker: Blocker) -> Blocker:
        records = self._load()
        for row in records:
            existing = Blocker.from_mapping(row)
            if (existing.case_id == blocker.case_id
                    and existing.fingerprint == blocker.fingerprint
                    and existing.state == blocker.state == UNRESOLVED):
                raise ValueError("BLOCKER_ALREADY_RECORDED")
        records.append(blocker.to_dict())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"schema_version": SCHEMA_VERSION, "records": records},
                                        indent=2, sort_keys=True), encoding="utf-8")
        return blocker

    def record(self, *, case_id: str, capability: str, condition: str, build: str, contract: str,
               fixture: str, prerequisites: Iterable[str] = (), owner: str | None = None,
               evidence: Mapping[str, Any] | None = None,
               supersedes: str | None = None) -> Blocker:
        return self.append(Blocker(case_id=case_id, capability=capability, condition=condition,
                                   build=build, contract=contract, fixture=fixture,
                                   prerequisites=tuple(prerequisites), owner=owner,
                                   evidence=dict(evidence or {}), supersedes=supersedes))

    def resolve(self, *, case_id: str, build: str, contract: str, fixture: str,
                supersedes: str, evidence: Mapping[str, Any] | None = None) -> Blocker:
        """Mark a condition resolved by appending a record that names the one it replaces."""
        if not supersedes:
            raise ValueError("SUPERSEDES_REQUIRED")
        previous = [row for row in self.open_blockers(case_id)]
        if not previous:
            raise LookupError("BLOCKER_NOT_FOUND")
        return self.append(Blocker(case_id=case_id, capability=previous[-1].capability,
                                   condition=previous[-1].condition, build=build, contract=contract,
                                   fixture=fixture, prerequisites=(), owner=None,
                                   evidence=dict(evidence or {}), state=RESOLVED,
                                   supersedes=supersedes))

    def should_probe(self, *, case_id: str, build: str, contract: str,
                     fixture: str) -> dict[str, Any]:
        """May this probe run now, given the recorded condition?"""
        wanted = condition_fingerprint(build=build, contract=contract, fixture=fixture)
        history = [row for row in self.records() if row.case_id == case_id]
        if not history:
            return {"run": True, "reason_code": "NO_RECORDED_CONDITION", "fingerprint": wanted}
        open_blockers = self.open_blockers(case_id)
        if not open_blockers:
            return {"run": True, "reason_code": "CONDITION_RESOLVED", "fingerprint": wanted}
        latest = open_blockers[-1]
        if latest.fingerprint == wanted:
            return {"run": False, "reason_code": "BLOCKED_CONDITION_UNCHANGED",
                    "condition": latest.condition, "prerequisites": list(latest.prerequisites),
                    "owner": latest.owner, "fingerprint": wanted}
        return {"run": True, "reason_code": "CONDITION_CHANGED", "fingerprint": wanted,
                "previous_fingerprint": latest.fingerprint,
                "supersedes": latest.fingerprint}

    def applicability_blockers(self) -> dict[str, dict[str, Any]]:
        """Shape consumed by ``qualification.evaluate_applicability`` (LR15)."""
        result: dict[str, dict[str, Any]] = {}
        for case_id in {row.case_id for row in self.records()}:
            open_blockers = self.open_blockers(case_id)
            if not open_blockers:
                continue
            row = open_blockers[-1]
            result[case_id] = {"condition": row.condition, "build": row.build,
                               "contract": row.contract, "fixture": row.fixture,
                               "fingerprint": row.fingerprint, "resolved": False,
                               "prerequisites": list(row.prerequisites), "owner": row.owner}
        return result

    def open_blockers(self, case_id: str) -> list[Blocker]:
        """Unresolved records that no later record has superseded."""
        history = [row for row in self.records() if row.case_id == case_id]
        closed = {row.supersedes for row in history if row.supersedes}
        return [row for row in history if row.state == UNRESOLVED
                and row.supersedes is None and row.fingerprint not in closed]

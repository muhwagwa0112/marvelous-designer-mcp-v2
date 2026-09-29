"""Technical dependency closure per acceptance case, and metadata that is not a dependency (R4).

The old applicability key was the whole deployment hash, so any unrelated edit invalidated every
record. A dependency closure is the small set of files (and their digests) a case actually
executes: the test source, the modules it imports, the fixture, the evaluator and the relevant
build. Descriptive text - ``source_scope`` sentences, deployment directories, profile display
names - is stored as metadata and never enters the technical key.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

METADATA_FIELDS = ("source_scope", "display_name", "deployment_name", "note", "profile_name")
UNDECIDED = "undecided"
# The wire/kernel contract surface: these files decide what code the kernel loads and how both sides
# encode it, so a change here is conservatively retested by every case that cannot prove otherwise.
# Ordinary server modules (broker/, state/, qualification/, ...) are decided by each case's own
# import closure instead of being blanket-invalidated.
COMMON_DEPENDENCY_PREFIXES = ("src/marvd_mcp/shared/", "plugin/")
COMMON_DEPENDENCY_FILES = (
    "src/marvd_mcp/ipc_v3.py",
    "src/marvd_mcp/bundle.py",
    "src/marvd_mcp/results.py",
)


def common_changes(changes: Mapping[str, str]) -> list[str]:
    """Changed paths whose impact cannot be decided from one case's closure alone."""
    return sorted(
        path
        for path in changes
        if path in COMMON_DEPENDENCY_FILES
        or any(path.startswith(prefix) for prefix in COMMON_DEPENDENCY_PREFIXES)
    )


@dataclass(frozen=True)
class CaseDependency:
    case_id: str
    capability: str
    test_id: str
    test_revision: str
    closure: Mapping[str, str] = field(default_factory=dict)
    fixture: str | None = None
    evaluator: str | None = None
    build: str | None = None
    assertions: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.case_id or not self.test_id or not self.test_revision:
            raise ValueError("DEPENDENCY_IDENTITY_REQUIRED")
        if not self.capability:
            raise ValueError("DEPENDENCY_CAPABILITY_REQUIRED")

    @property
    def dependency_key(self) -> dict[str, Any]:
        """Technical key. Metadata is deliberately absent."""
        return {
            "case_id": self.case_id,
            "capability": self.capability,
            "test_id": self.test_id,
            "test_revision": self.test_revision,
            "closure": dict(sorted(self.closure.items())),
            "fixture": self.fixture,
            "evaluator": self.evaluator,
            "build": self.build,
            "assertions": list(self.assertions),
        }

    def to_dict(self) -> dict[str, Any]:
        return {**self.dependency_key, "metadata": dict(self.metadata)}


def metadata_fields(value: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value[key] for key in METADATA_FIELDS if key in value}


def closure_digest(closure: Mapping[str, str]) -> str:
    digest = hashlib.sha256()
    for name, value in sorted(closure.items()):
        digest.update(name.encode("utf-8"))
        digest.update(str(value).encode("utf-8"))
    return digest.hexdigest()


def impacted(dependency: CaseDependency, changes: Mapping[str, str]) -> str:
    """``"yes"``, ``"no"`` or ``"undecided"`` for one case against a change set.

    A path in the closure with a different digest is an impact. An empty closure is undecided on
    purpose: the caller must then retest the whole group instead of assuming it is unaffected.
    """
    if not dependency.closure:
        return UNDECIDED
    if dependency.closure.get("__closure_truncated__") == "true":
        # A bounded walk that ran out of budget cannot prove independence.
        return UNDECIDED
    for path, digest in dependency.closure.items():
        if path in changes and changes[path] != digest:
            return "yes"
    return "no"


def load_legacy_catalog(path: str | Path) -> list[dict[str, Any]]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    cases = payload.get("cases") if isinstance(payload, dict) else payload
    if not isinstance(cases, list) or not cases:
        raise ValueError("CATALOG_EMPTY")
    for case in cases:
        if not isinstance(case, dict) or not str(case.get("id", "")).startswith("AC-"):
            raise ValueError("CATALOG_CASE_INVALID")
    return cases


def capability_groups(
    cases: Iterable[Mapping[str, Any]], *, mapping: Mapping[str, str]
) -> dict[str, list[str]]:
    """Map every case to exactly one capability group; missing or duplicate mappings are errors."""
    groups: dict[str, list[str]] = {}
    seen: set[str] = set()
    for case in cases:
        case_id = str(case["id"])
        if case_id in seen:
            raise ValueError(f"DUPLICATE_CASE:{case_id}")
        seen.add(case_id)
        group = mapping.get(case_id)
        if group is None:
            raise ValueError(f"UNMAPPED_CASE:{case_id}")
        groups.setdefault(group, []).append(case_id)
    return {group: sorted(ids) for group, ids in groups.items()}

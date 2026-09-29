"""Explicit profile manifest: capabilities decide behaviour, display names never do (R3 / LR12).

The old coupling was a string prefix - a ``sewing``-prefixed ``profile_id`` installed extra seam
bindings, so renaming a profile changed what the product could do. A manifest states the explicit
capabilities, the build predicates it needs, whether it may run probe-only bindings
(``trust_level``)
and which observer answers each capability. ``display_name`` is documentation: it is not part of
:func:`selection_key`, so it cannot be used to pass or fail an applicability decision.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

TRUST_LEVELS = ("reviewed", "probe")
UNKNOWN_BUILD = "unknown"


@dataclass(frozen=True)
class ProfileManifest:
    profile_id: str
    display_name: str
    capabilities: frozenset[str] = field(default_factory=frozenset)
    trust_level: str = "reviewed"
    build_predicates: Mapping[str, str] = field(default_factory=dict)
    observer_mapping: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.profile_id, str) or not self.profile_id:
            raise ValueError("PROFILE_ID_INVALID")
        if not isinstance(self.display_name, str) or not self.display_name:
            raise ValueError("PROFILE_DISPLAY_NAME_INVALID")
        if self.trust_level not in TRUST_LEVELS:
            raise ValueError("PROFILE_TRUST_LEVEL_INVALID")
        for capability in self.capabilities:
            if not isinstance(capability, str) or not capability:
                raise ValueError("PROFILE_CAPABILITY_INVALID")

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> ProfileManifest:
        return cls(
            profile_id=value["profile_id"],
            display_name=value["display_name"],
            capabilities=frozenset(value.get("capabilities") or ()),
            trust_level=value.get("trust_level", "reviewed"),
            build_predicates=dict(value.get("build_predicates") or {}),
            observer_mapping=dict(value.get("observer_mapping") or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "display_name": self.display_name,
            "capabilities": sorted(self.capabilities),
            "trust_level": self.trust_level,
            "build_predicates": dict(self.build_predicates),
            "observer_mapping": dict(self.observer_mapping),
        }


def selection_key(manifest: ProfileManifest) -> tuple[Any, ...]:
    """Everything a policy decision may depend on. ``display_name`` is deliberately absent."""
    return (
        manifest.profile_id,
        tuple(sorted(manifest.capabilities)),
        manifest.trust_level,
        tuple(sorted(manifest.build_predicates.items())),
        tuple(sorted(manifest.observer_mapping.items())),
    )


def policy_digest(manifest: ProfileManifest) -> str:
    return hashlib.sha256(
        json.dumps(selection_key(manifest), sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def _satisfies(predicate: str, observed: str | None) -> bool:
    if observed in (None, UNKNOWN_BUILD):
        return False
    for term in str(predicate).split(","):
        term = term.strip()
        if not term:
            continue
        for operator in (">=", "<=", "==", ">", "<"):
            if term.startswith(operator):
                expected = term[len(operator) :].strip()
                if operator == ">=" and not observed >= expected:
                    return False
                if operator == "<=" and not observed <= expected:
                    return False
                if operator == "==" and observed != expected:
                    return False
                if operator == ">" and not observed > expected:
                    return False
                if operator == "<" and not observed < expected:
                    return False
                break
        else:
            if observed != term:
                return False
    return True


def probe_enabled(manifest: ProfileManifest, observed: Mapping[str, str] | None = None) -> bool:
    """Probe bindings need ``trust_level='probe'`` *and* satisfied build predicates."""
    if manifest.trust_level != "probe":
        return False
    seen = dict(observed or {})
    return all(
        _satisfies(predicate, seen.get(key)) for key, predicate in manifest.build_predicates.items()
    )


def resolve_capabilities(
    manifests: Iterable[ProfileManifest], capability: str, observed: Mapping[str, str] | None = None
) -> tuple[str, ...]:
    """Profiles that may serve one capability, in deterministic order (no name heuristics)."""
    picked: set[str] = set()
    for manifest in manifests:
        if capability not in manifest.capabilities:
            continue
        if manifest.trust_level == "probe" and not probe_enabled(manifest, observed):
            continue
        # Two manifests that differ only in display_name describe one policy, not two.
        picked.add(manifest.profile_id)
    return tuple(sorted(picked))

"""Reviewed AddSeamlinePairGroup overload bindings for the sewing fixture probe.

The runtime manifest advertises three overloads (6, 7 and 8 positional arguments, all
annotated ``-> bool``) while the prose documentation of the same function claims the
sewing group name is returned. WP10 requires that conflict to be resolved by a native
fixture, so the probe profile binds one capability per overload, keeps each signature
exact, observes the raw return without interpreting it, and proves the group count and
name through the same-call readback. Production profiles receive nothing until the
fixture result is recorded.
"""

from __future__ import annotations

from collections.abc import Iterable

from .contracts import runtime_fingerprint
from .shared.codec import digest

# The *manifest capability* decides whether these bindings exist: a profile id or display name
# that merely starts with "sewing" never does (N08 step 5, CD-061).
SEWING_CAPABILITY = "pattern_sewing"

# One capability per documented overload. The suffix keeps each signature exact instead
# of collapsing three different argument shapes into one permissive declaration.
OVERLOADS = (
    (
        "api.pattern_api.AddSeamlinePairGroup",
        "AddSeamlinePairGroup(arg0: int, arg1: int, arg2: int, arg3: int, arg4: bool, arg5: bool) "
        "-> bool",
    ),
    (
        "api.pattern_api.AddSeamlinePairGroup.inner",
        "AddSeamlinePairGroup(arg0: int, arg1: int, arg2: int, arg3: int, arg4: int, arg5: bool, "
        "arg6: bool) -> bool",
    ),
    (
        "api.pattern_api.AddSeamlinePairGroup.inner_pair",
        "AddSeamlinePairGroup(arg0: int, arg1: int, arg2: int, arg3: int, arg4: int, arg5: int, "
        "arg6: bool, arg7: bool) -> bool",
    ),
)


PATTERN_JSON_EXPORT = (
    "api.pattern_api.ExportPatternJSON",
    "ExportPatternJSON(arg0: str) -> bool",
    [{"position": 0, "name": "arg0", "direction": "output"}],
)


def _runtime_spellings(runtime: dict) -> list[str]:
    entry = next(
        (
            item
            for item in runtime["modules"].get("pattern_api", {}).get("functions", [])
            if item["name"] == "AddSeamlinePairGroup"
        ),
        None,
    )
    if entry is None:
        raise ValueError("SEWING_RUNTIME_ENTRY_MISSING")
    spellings = []
    for raw in entry.get("signatures", []):
        if ". " not in raw:
            continue
        spellings.append(raw.split(". ", 1)[1].strip())
    return spellings


def sewing_bindings(
    runtime: dict, *, profile_id: str, capabilities: Iterable[str] | None = None
) -> dict:
    """Bind the runtime-observed sewing overloads for capability-declaring profiles.

    The caller states the manifest capabilities; a name prefix is never a capability (CD-061).
    The probe flag still decides how much the raw return may be interpreted.
    """
    declared = frozenset(capabilities or ())
    if SEWING_CAPABILITY not in declared:
        return {}
    from .adapters.sewing import DOCUMENTED_SIGNATURES, OBSERVED_RETURN_RULE

    probe = "sewing_probe" in declared or profile_id.endswith("-probe")
    fingerprint = runtime_fingerprint(runtime)
    if fingerprint is None:
        raise ValueError("RUNTIME_FINGERPRINT_UNRESOLVED")
    spellings = _runtime_spellings(runtime)
    bindings = {}
    # Read-only companion used by the same probe to test whether MD's own pattern JSON
    # exposes seam relations. Presence is the only thing the binding claims.
    export_capability, export_signature, export_paths = PATTERN_JSON_EXPORT
    export_entry = next(
        (
            item
            for item in runtime["modules"].get("pattern_api", {}).get("functions", [])
            if item["name"] == "ExportPatternJSON"
        ),
        None,
    )
    if export_entry is None or export_signature not in export_entry.get("signatures", []):
        raise ValueError("SEWING_RUNTIME_SIGNATURE_UNRESOLVED:" + export_signature)
    export_binding = {
        "profile_id": profile_id,
        "kind": "api",
        "module": "pattern_api",
        "function": "ExportPatternJSON",
        "workflow": None,
        "signature": export_signature,
        "return_rule": "BooleanSuccess",
        "effects": ["scene_read", "file_write"],
        "paths": export_paths,
        "runtime_fingerprint": fingerprint,
        "preconditions": [],
        "required_postconditions": ["pattern_json_exported"],
        "scope": (
            "sewing probe companion: exports MD's pattern JSON into an artifact root and "
            "proves file presence only; seam relations are neither claimed nor assumed"
        ),
        "source": (
            "bundled official_api_manifest.json pattern_api.ExportPatternJSON plus the observed "
            "runtime manifest"
        ),
    }
    export_binding["contract_sha256"] = digest(export_binding)
    bindings[export_capability] = export_binding
    for capability, signature in OVERLOADS:
        if signature not in spellings:
            raise ValueError("SEWING_RUNTIME_SIGNATURE_UNRESOLVED:" + signature)
        documented = DOCUMENTED_SIGNATURES[OVERLOADS.index((capability, signature))]
        binding = {
            "profile_id": profile_id,
            "kind": "api",
            "module": "pattern_api",
            "function": "AddSeamlinePairGroup",
            "workflow": None,
            "signature": signature,
            # Probe profiles observe the raw return without interpreting it; resolved
            # profiles use the live-probe rule and carry both spellings as evidence.
            "return_rule": "GetterValue" if probe else OBSERVED_RETURN_RULE,
            "effects": ["scene_write"],
            "paths": [],
            "runtime_fingerprint": fingerprint,
            "preconditions": ["owned_fixture_checkpoint"],
            "required_postconditions": ["seam_pair_group_observed"],
            "invalidates_topology": False,
            "observed_signatures": [signature],
            "documented_signatures": [documented],
            "scope": (
                "sewing fixture probe: the documented bool/group-name conflict is still open, so "
                "the raw return is only observed and the same-call readback proves the group "
                "count and name. Endpoint and direction semantics are not claimed here."
            ),
            "source": (
                "bundled official_api_manifest.json pattern_api.AddSeamlinePairGroup plus the "
                "observed runtime manifest"
            ),
        }
        binding["contract_sha256"] = digest(binding)
        bindings[capability] = binding
    return bindings

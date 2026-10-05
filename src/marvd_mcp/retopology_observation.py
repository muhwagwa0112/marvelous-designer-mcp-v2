"""Refuse native retopology until MD's applied mesh can be observed.

The captured MD runtime has selection getters and a mesh-count map, but neither
is an applied-topology reader. The UI capture exposes a retopology menu/tool,
not face connectivity or its correspondence to the selected document target.
These adapters are deliberately read-only and never submit a nested native
request while an advanced UI journal request is in flight.
"""

from __future__ import annotations

from copy import deepcopy
from uuid import uuid4

from .adapters.advanced import SemanticObservation
from .contracts import runtime_fingerprint
from .scene.snapshots import resolve_ref

RETOPOLOGY_OBSERVER = "routed_retopology_v1"
RETOPOLOGY_PRECONDITIONS = "routed_retopology_v1_preconditions"
RETOPOLOGY_PRECONDITION = "native_retopology_target_and_topology_observed"
RETOPOLOGY_UNAVAILABLE = "RETOPOLOGY_NATIVE_SEMANTIC_PRECONDITION_UNAVAILABLE"

# Existing discovery is reported only as context, never admitted as a semantic
# reader. SetMeshType changes the mesh-count query type; it is not retopology.
RELATED_FUNCTIONS = {
    "pattern_api": (
        "GetSelectedPattern",
        "GetSelectedPatternViaIndex",
        "GetMeshCountByType",
        "GetPatternInformation",
        "SetMeshType",
    ),
    "utility_api": ("GetProjectFilePath", "GetClothPositions"),
}

# These are host data requirements, not invented SDK function names. No decoder
# or acquisition binding for these surfaces exists in the captured runtime.
MISSING_HOST_SURFACES = (
    "native applied retopology vertex identities and edge/face connectivity",
    "native correspondence from the selected pattern to the applied mesh in the active document",
    "native applied target-topology parameter readback",
    "native applied boundary, per-face UV and material correspondence",
    "reviewed native apply route with document-bound before/after semantic readback",
)


class RetopologyPreconditionUnavailable(ValueError):
    """An unavailable host surface prevents input, rather than failing after input."""

    def __init__(self, details: dict):
        self.reason_code = RETOPOLOGY_UNAVAILABLE
        self.details = deepcopy(details)
        super().__init__(self.reason_code)


def retopology_availability(session) -> dict:
    """Describe the already authenticated runtime without waking MD or touching UI.

    Discovery alone cannot qualify a new host version. Even a newly discovered
    retopology-named function still needs an actual acquisition binding and a
    decoder for the applied mesh, selection and document correspondence.
    """
    runtime = getattr(session, "_runtime_snapshot", None)
    runtime = runtime if type(runtime) is dict else {}
    modules = runtime.get("modules") or {}
    available = {}
    for module, names in RELATED_FUNCTIONS.items():
        rows = (modules.get(module) or {}).get("functions") or []
        for name in names:
            matches = [row for row in rows if row.get("name") == name]
            if len(matches) == 1:
                available[f"{module}.{name}"] = deepcopy(matches[0].get("signatures") or [])
    fingerprint = runtime_fingerprint(runtime) if runtime else None
    bridge = getattr(session, 'bridge', None)
    native = getattr(bridge, 'bindings', {}).get('workflow.qt_retopology') or {}
    profiles = getattr(bridge, 'domain_profiles', {}).get('advanced') or {}
    configured = [
        name
        for name, row in profiles.items()
        if isinstance(row, dict) and row.get('kind') == 'native_retopology'
    ]
    native_route = bool(
        configured
        and native.get('qt_dialog_contract')
        and fingerprint
        and native.get('runtime_fingerprint') == fingerprint
    )
    return {
        "status": "conditional" if native_route else "precondition_unavailable",
        "reason_code": None if native_route else RETOPOLOGY_UNAVAILABLE,
        "runtime_observed": bool(runtime),
        "runtime_fingerprint": runtime_fingerprint(runtime) if runtime else None,
        "related_runtime_functions": available,
        "missing_host_surfaces": list(MISSING_HOST_SURFACES),
        "native_retopology_applied_verified": False,
        'native_qt_route': {
            'installed': native_route,
            'domain': 'advanced',
            'profiles': configured,
            'capability_id': 'workflow.qt_retopology',
            'scope': 'explicit whole-document selection with native OBJ name and surface-region '
            'correspondence',
            'selected_subset_available': False,
            'selected_subset_reason_code': 'RETOPOLOGY_CONTEXT_TARGET_UNOBSERVED',
            'selected_subset_requires': (
                'native topology-point context target bound to the requested pattern; '
                'pattern selection and QAction enabled state do not establish this target'
            ),
            'whole_document_route_installed': (
                native_route
                and native.get('whole_document_finalize_action')
                == 'actionTopologyReplacePatternAll'
            ),
            'applied_mesh_verification': 'native before/after OBJ connectivity, UV, material and '
            'boundary readback',
        },
    }


def inspect_retopology_target(session, pattern_ref: str) -> dict:
    """Resolve a real snapshot target and return the missing semantic precondition.

    The snapshot reference is scoped to this broker document and topology epoch;
    it is explicitly not a persistent native mesh identity. This operation does
    not select a different pattern, export a substitute mesh or apply anything.
    """
    with session.writer():
        observed = session.inspect()
        snapshot = observed.value
        if observed.source is not session:
            raise ValueError("RETOPOLOGY_SNAPSHOT_SOURCE_MISMATCH")
        if (
            snapshot.get("document_id") != session.document_id
            or snapshot.get("instance") != session.instance.to_dict()
        ):
            raise ValueError("RETOPOLOGY_TARGET_DOCUMENT_MISMATCH")
        target = resolve_ref(snapshot, pattern_ref)
        return {
            **retopology_availability(session),
            "target": {
                "document_id": session.document_id,
                "document_generation": session.document_generation,
                "instance": session.instance.to_dict(),
                "pattern_ref": target["ref"],
                "pattern_index": target["index"],
                "pattern_name": target["name"],
                "topology_epoch": target["topology_epoch"],
                "identity_scope": "broker snapshot; native selected mesh correspondence "
                "unavailable",
            },
        }


def retopology_preconditions(session, contract, values) -> tuple:
    """Refuse before the prepared UI action can submit any native input."""
    details = retopology_availability(session)
    expected = contract.binding.get("runtime_fingerprint")
    if not expected or details["runtime_fingerprint"] != expected:
        raise ValueError("RETOPOLOGY_RUNTIME_BINDING_UNOBSERVED_OR_CHANGED")
    raise RetopologyPreconditionUnavailable(details)


def retopology_observed(session, contract, values, request_id, delivery) -> SemanticObservation:
    """A defensive observer never upgrades delivery or counts to an applied result.

    The precondition prevents this path in normal execution. If input already
    happened, the shared journal must retain unknown-effect recovery semantics.
    """
    measurements = retopology_availability(session)
    measurements["route_completed"] = (
        type(delivery) is dict and delivery.get("route_completed") is True
    )
    measurements["delivery_reason_code"] = (
        delivery.get("reason_code") if type(delivery) is dict else None
    )
    return SemanticObservation(
        source=session,
        request_id=request_id,
        postcondition=contract.postcondition,
        passed=None,
        effect_state="unknown",
        measurements=measurements,
        evidence_id=str(uuid4()),
    )


def register_retopology_adapters(bridge) -> None:
    """Register the refusal adapters without replacing another owner's adapters.

    Registration grants no input authority: reviewed profile construction and
    its semantic precondition still decide whether a native route may run.
    """
    bridge.observation_adapters.setdefault(RETOPOLOGY_OBSERVER, retopology_observed)
    bridge.observation_adapters.setdefault(RETOPOLOGY_PRECONDITIONS, retopology_preconditions)

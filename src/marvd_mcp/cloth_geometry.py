"""Consume complete cloth XYZ and acquire a same-state signed cloth/OBJ pair.

Pairing does not assert equal array ordering, topology, units or physical IDs.
"""

from dataclasses import dataclass

from .shared.cloth_coordinates import MAX_CLOTH_VERTICES, full_cloth_observation
from .shared.codec import NativeCodec, digest
from .simulation_geometry import NativeObjGeometryObserver, require

CAPABILITY = "api.utility_api.GetClothPositions"


@dataclass(frozen=True)
class ClothCoordinates:
    before: tuple[tuple[float, float, float], ...]
    after: tuple[tuple[float, float, float], ...]
    positions_sha256: str
    read_stable: bool


def parse_cloth_coordinates(result):
    """Validate complete values, not receipt authority; caller authenticates first."""
    require(
        result.get("transport_state") == "responded"
        and result.get("api_outcome") == "success"
        and result.get("postcondition_state") == "passed"
        and result.get("effect_state") == "none"
        and result.get("native_started") is True,
        "CLOTH_NATIVE_READ_UNCONFIRMED",
    )
    value = NativeCodec().decode(result["result"])
    require(
        type(value) is dict
        and value.get("native_return") is None
        and type(value.get("postcondition")) is dict,
        "CLOTH_FULL_OBSERVATION_REQUIRED",
    )
    observation = value["postcondition"]
    arrays = []
    for key in ("before_positions_xyz", "positions_xyz"):
        rows = observation.get(key)
        require(
            type(rows) is list
            and 0 < len(rows) <= MAX_CLOTH_VERTICES
            and all(type(row) is list and len(row) == 3 for row in rows),
            "CLOTH_FULL_TRIPLETS_REQUIRED",
        )
        arrays.append([v for row in rows for v in row])
    measured = full_cloth_observation(*arrays)
    require(observation == measured, "CLOTH_FULL_OBSERVATION_MISMATCH")
    return ClothCoordinates(
        tuple(tuple(row) for row in measured["before_positions_xyz"]),
        tuple(tuple(row) for row in measured["positions_xyz"]),
        measured["positions_sha256"],
        measured["read_stable"],
    )


def acquire_cloth_obj_pair(observer: NativeObjGeometryObserver, *, timeout=30):
    """Two native reads bracket one OBJ export, using existing reviewed bindings.

    Every read internally observes before/after; all four arrays must agree.
    Refuses drift rather than treating moving cloth as a calibration reference.
    No caller-supplied XYZ, calibration metadata or IDs are admitted.
    """
    require(
        isinstance(observer, NativeObjGeometryObserver) and observer.target_kind == "garment",
        "CLOTH_PAIR_GARMENT_OBSERVER_REQUIRED",
    )
    require(type(timeout) in (int, float) and 0 < timeout <= 120, "CLOTH_PAIR_TIMEOUT_INVALID")
    session = observer.session
    with session.writer():
        scope = observer._scope()
        binding = session.bridge.bindings.get(CAPABILITY, {})
        require(
            binding.get("required_postconditions") == ["cloth_positions_sampled"]
            and binding.get("effects") == ["scene_read"],
            "CLOTH_FULL_BINDING_REQUIRED",
        )

        def read():
            operation = {
                "kind": "api",
                "module": "utility_api",
                "function": "GetClothPositions",
                "capability_id": CAPABILITY,
                "workflow": None,
                "args": [[]],
                "kwargs": {},
            }
            result = session.call(operation, timeout=timeout)
            command, receipt, ref = observer._authenticated(result["request_id"], CAPABILITY, scope)
            require(
                command.request_view["operation"] == operation
                and (result.get("receipt_ref") or {}).get("receipt_hash") == digest(receipt),
                "CLOTH_PAIR_REQUEST_MISMATCH",
            )
            parsed = parse_cloth_coordinates(receipt["operation_result"])
            require(parsed.read_stable, "CLOTH_PAIR_READ_UNSTABLE")
            return parsed, ref

        first, first_ref = read()
        exported = observer._sample(None)
        second, second_ref = read()
        require(first.after == second.before == second.after, "CLOTH_PAIR_CHANGED_DURING_EXPORT")
        require(
            observer._scope() == scope == exported.evidence["scope"], "CLOTH_PAIR_SCOPE_CHANGED"
        )
        # Reauthenticate source bytes after the final read; no old receipt upgrade.
        from pathlib import Path

        from .artifacts.mesh_observation import read_obj_geometry

        mesh = exported.evidence["mesh"]
        require(
            read_obj_geometry(Path(mesh["artifact"]["path"]), limits=observer.limits) == mesh,
            "CLOTH_PAIR_EXPORT_CHANGED",
        )
        evidence = {
            "scope": scope,
            "before_read": first_ref,
            "after_read": second_ref,
            "native_positions_xyz": [list(v) for v in first.after],
            "native_positions_sha256": first.positions_sha256,
            "export_geometry": exported.evidence,
            "read_stable_across_export": True,
            "native_array_order_scope": "per_read_native_array_order_not_OBJ_or_temporal_ID",
            "vertex_counts_equal": len(first.after) == mesh["vertex_count"],
            "correspondence_verified": False,
            "absolute_units_verified": False,
            "topology_verified": False,
            "collisions_clear": None,
            "continuity_verified": False,
        }
        evidence["evidence_id"] = digest(evidence)
        return evidence

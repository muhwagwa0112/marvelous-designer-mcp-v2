"""Bounded complete native XYZ observation shared by SDK producer and host parser."""

import math

from .codec import MAX_BYTES, MAX_NODES, NativeCodec, canonical_bytes, digest

MAX_CLOTH_VERTICES = (MAX_NODES - 4096) // 16
MAX_CLOTH_OBSERVATION_BYTES = MAX_BYTES // 2
ORDER_SCOPE = "native_output_array_order_for_this_read_only_not_temporal_vertex_ids"


def checked_coordinates(values):
    # Bound immediately after the native output-list call, before float copying.
    # This cannot bound allocation performed internally by the vendor function.
    if type(values) is not list or len(values) > MAX_CLOTH_VERTICES * 3:
        raise ValueError("CLOTH_COORDINATE_LIMIT")
    if len(values) % 3:
        raise ValueError("CLOTH_COORDINATE_TRIPLETS_REQUIRED")
    if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
        raise ValueError("CLOTH_COORDINATE_NONFINITE_OR_INVALID")
    return [float(value) for value in values]


def full_cloth_observation(before, after):
    before, after = checked_coordinates(before), checked_coordinates(after)
    complete = bool(after)
    observation = {
        "adapter": "cloth_positions_sampled",
        "vertex_count": len(after) // 3 if complete else None,
        "coordinate_count": len(after),
        "positions_sha256": digest(after) if complete else None,
        "sample_head": after[:9],
        "scope": (
            "raw cloth vertex positions read in the same call; no claim about cache frames, time "
            "samples, topology or simulation state"
        ),
        "full_observation_version": 1,
        "before_positions_xyz": [before[i : i + 3] for i in range(0, len(before), 3)],
        "positions_xyz": [after[i : i + 3] for i in range(0, len(after), 3)],
        "before_coordinate_count": len(before),
        "before_positions_sha256": digest(before),
        "read_stable": before == after,
        "native_array_order_scope": ORDER_SCOPE,
        "temporal_vertex_identity_verified": False,
        "topology_verified": False,
        "absolute_units_verified": False,
    }
    # Leave half the existing protocol budget for the result/receipt envelope.
    if len(canonical_bytes(NativeCodec().encode(observation))) > MAX_CLOTH_OBSERVATION_BYTES:
        raise ValueError("CLOTH_OBSERVATION_BYTE_LIMIT")
    return observation

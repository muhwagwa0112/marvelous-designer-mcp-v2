"""Actual corner/UV transfer reader; it cannot install calibration."""

import math
from collections import Counter
from copy import deepcopy

from marvd_mcp.shared.codec import canonical_bytes, digest


def require(value, reason):
    if not value:
        raise ValueError(reason)


def _soup(mesh, *, position_tolerance, uv_tolerance):
    faces = mesh.get("triangle_corners", mesh["face_corners"])
    require(position_tolerance > 0 and uv_tolerance > 0, "FINAL_UV_TRANSFER_TOLERANCE_REQUIRED")

    def token(corner):
        v, uv, _ = corner
        require(uv is not None, "FINAL_UV_CORNER_MISSING")
        return [
            *[round(x / position_tolerance) for x in mesh["vertices"][v]],
            *[round(x / uv_tolerance) for x in mesh["texture_coordinates"][uv]],
        ]

    rows = Counter()
    for face in faces:
        values = [token(c) for c in face]
        require(len(values) == 3, "FINAL_UV_ACTUAL_TRIANGULATION_REQUIRED")
        rows[min(canonical_bytes(values[i:] + values[:i]) for i in range(3))] += 1
    return rows


def require_final_uv_transfer(current, reference, slice_record, receipt, uv, *, session, format):
    """Original source -> actual processor corners -> reimported output corners."""
    from marvd_mcp.garment_quality import canonical_vertices
    from marvd_mcp.generated_output_sources import _original_parent, read_blender_original

    config = _original_parent(session)["delivery"]["installed_output_settings"]
    rules = config["formats"][format]["uv_transfer"]
    require(
        rules["validation_receipts"] and rules["native_uv_calibration_sha256"] == digest(uv),
        "FINAL_UV_TRANSFER_NOT_PAIRED_WITH_NATIVE_CALIBRATION",
    )
    tolerance, uv_tolerance = rules["position_tolerance_mm"], rules["uv_tolerance"]
    actual, _ = read_blender_original(session, key="inspect:" + format, installed=config["blender"])
    actual_mesh = deepcopy(actual["geometry"])
    actual_mesh["vertices"] = canonical_vertices(
        actual_mesh["vertices"], config["formats"][format]["decoded_coordinates"]
    )
    if slice_record is not None:
        derived, derivation = read_blender_original(
            session, key="derive:" + format, installed=config["blender"]
        )
        before = deepcopy(derived["geometry"])
        before["vertices"] = canonical_vertices(before["vertices"], config["processor_coordinates"])
        require(
            _soup(before, position_tolerance=tolerance, uv_tolerance=uv_tolerance)
            == _soup(actual_mesh, position_tolerance=tolerance, uv_tolerance=uv_tolerance),
            "FINAL_EXPORT_CHANGED_PROCESSOR_POSITION_OR_UV_STREAM",
        )
        for obj in derived["retopology"]:
            require(obj["uv_transfer"], "FINAL_RETOPO_UV_TRANSFER_RECORD_MISSING")
            for row in obj["uv_transfer"]:
                weights = row["weights"]
                require(
                    len(weights) == 3 and abs(sum(weights) - 1) <= 1e-10 and min(weights) >= 0,
                    "FINAL_RETOPO_BARYCENTRIC_WEIGHTS_CHANGED",
                )
                expected = [
                    sum(w * point[i] for w, point in zip(weights, row["source_uv"], strict=True))
                    for i in range(2)
                ]
                position = [
                    sum(
                        w * point[i]
                        for w, point in zip(weights, row["source_positions"], strict=True)
                    )
                    for i in range(3)
                ]
                require(
                    math.dist(expected, row["output_uv"]) <= uv_tolerance
                    and math.dist(position, row["projected_position"])
                    <= rules["processor_position_tolerance"],
                    "FINAL_RETOPO_UV_TRANSFER_RECOMPUTATION_CHANGED",
                )
        sources = [derivation, receipt, *rules["validation_receipts"]]
    else:
        # No topology/UV operation is present in this native export route. A
        # complete face-corner multiset must match the actual reference panels.
        positions = []
        corners = []
        tex = []
        for part in reference["garments"].values():
            vo, to = len(positions), len(tex)
            positions.extend(part["vertices"])
            tex.extend(part["texture_coordinates"])
            corners.extend(
                [
                    [[v + vo, None if t is None else t + to, n] for v, t, n in face]
                    for face in part["face_corners"]
                ]
            )
        expected = {"vertices": positions, "texture_coordinates": tex, "face_corners": corners}
        require(
            _soup(expected, position_tolerance=tolerance, uv_tolerance=uv_tolerance)
            == _soup(actual_mesh, position_tolerance=tolerance, uv_tolerance=uv_tolerance),
            "FINAL_NATIVE_EXPORT_POSITION_OR_UV_LINEAGE_UNRESOLVED",
        )
        sources = [receipt, *rules["validation_receipts"]]
    return {
        "route": "authenticated_source_processor_final_corner_stream_v1",
        "final_artifact_sha256": actual["source_sha256"],
        "source_receipts": sources,
        "position_quantization_bound_mm": math.sqrt(3) * tolerance,
        "uv_quantization_bound": math.sqrt(2) * uv_tolerance,
        "claim_scope": "serialized_artifact_uv_transfer",
        "live_repair_authority": False,
    }

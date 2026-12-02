import math
from copy import deepcopy

import pytest

from marvd_mcp.garment_quality import evaluate, topology_digest
from marvd_mcp.garment_seam_quality import measure_seam_gaps


def paired_boundaries():
    def panel(z):
        return {
            "vertices": [[0, 0, z], [5, 0, z], [10, 0, z], [10, 5, z], [0, 5, z]],
            "faces": [[0, 1, 4], [1, 3, 4], [1, 2, 3]],
        }

    meshes = {"front": panel(0), "back": panel(2)}
    scope = {"document_id": "doc", "document_epoch": 2, "mesh_epoch": 3, "build_key": "build"}

    def endpoint(name, reverse):
        return {
            "panel_id": name,
            "topology_sha256": topology_digest(meshes[name]),
            "vertex_indices": [2, 1, 0] if reverse else [0, 1, 2],
            "rest_arc_parameters": [0, 0.5, 1],
            "rest_length_mm": 10,
            "normalized_arc_interval": [0, 1],
            "reverse": reverse,
        }

    return {
        **scope,
        "identity_verified": True,
        "avatar_required": False,
        "garments": meshes,
        "source_receipts": ["authenticated-current-export"],
        "expected_seams": ["shoulder"],
        "seam_correspondence": {
            **scope,
            "route": "semantic_mesh_boundary_rest_arc_v1",
            "source_semantics_verified": True,
            "validation_receipts": ["native-boundary-route"],
            "seams": [
                {
                    "id": "shoulder",
                    "region": "shoulder",
                    "native_relation_receipts": ["native-seam"],
                    "first": endpoint("front", False),
                    "second": endpoint("back", True),
                }
            ],
        },
    }


def test_semantic_seam_gap_uses_exact_partners_direction_intervals_and_all_breakpoints():
    obs = paired_boundaries()
    profile = {
        "metrics": {
            "seam_gap_max_mm": {"unit": "mm", "max": 2},
            "seam_gap_rms_mm": {"unit": "mm", "max": 2, "region": "shoulder"},
        }
    }
    report = measure_seam_gaps(obs)
    assert report["available"] and report["max_mm"] == report["rms_mm"] == 2
    assert evaluate(obs, profile)["quality_state"] == "pass"
    seam = obs["seam_correspondence"]["seams"][0]
    seam["second"]["reverse"] = False
    assert measure_seam_gaps(obs)["max_mm"] == pytest.approx(math.sqrt(104))
    assert evaluate(obs, profile)["quality_state"] == "fail"
    seam["second"]["reverse"] = True
    for endpoint in (seam["first"], seam["second"]):
        endpoint["normalized_arc_interval"] = [0.2, 0.8]
    assert measure_seam_gaps(obs)["max_mm"] == pytest.approx(2)
    for endpoint in (seam["first"], seam["second"]):
        endpoint["normalized_arc_interval"] = [0, 1]
    obs["garments"]["back"]["vertices"][1][2] = 4
    report = measure_seam_gaps(obs)
    assert report["max_mm"] == 4  # Endpoints alone would incorrectly say 2.
    assert report["rms_mm"] == pytest.approx(math.sqrt(28 / 3))
    assert report["sample_count"] == 3
    for modify, reason in (
        (lambda o: o["seam_correspondence"].update(mesh_epoch=0), "STALE"),
        (lambda o: o.update(expected_seams=["shoulder", "missing"]), "COVERAGE"),
        (
            lambda o: o["seam_correspondence"]["seams"][0].update(native_relation_receipts=[]),
            "UNOBSERVED",
        ),
        (
            lambda o: o["seam_correspondence"]["seams"][0]["first"].update(
                vertex_indices=[0, 3, 2]
            ),
            "BOUNDARY",
        ),
        (lambda o: o["seam_correspondence"]["seams"][0].update(first=None), "ENDPOINT"),
    ):
        broken = deepcopy(obs)
        modify(broken)
        report = measure_seam_gaps(broken)
        assert report["available"] is False and report["max_mm"] is None
        assert reason in report["reason_code"]
        assert evaluate(broken, profile)["quality_state"] == "unknown"
    obs.pop("seam_correspondence")
    assert evaluate(obs, profile)["quality_state"] == "unknown"

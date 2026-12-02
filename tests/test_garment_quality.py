import importlib.util
import json
from pathlib import Path

import pytest

from marvd_mcp.garment_quality import (
    evaluate,
    evaluate_avatar_measurements,
    section_contours,
    topology_digest,
    triangle_strain,
    validate_profile,
)
from marvd_mcp.geometry.surface_clearance import measure_self_collision


def observation():
    mesh = {
        "vertices": [[0, 0, 0], [2, 0, 0], [0, 3, 0]],
        "faces": [[0, 1, 2]],
        "grainline": [1, 0],
    }
    return {
        "garments": {"panel": mesh},
        "avatar_required": False,
        "identity_verified": True,
        "document_id": "doc",
        "document_epoch": 1,
        "mesh_epoch": 1,
        "build_key": "build",
        "source_receipts": ["admitted-export-receipt"],
        "rest_correspondence": {
            "route": "native_face_corner",
            "build_key": "build",
            "source_semantics_verified": True,
            "validation_receipts": ["route-receipt"],
            "document_id": "doc",
            "document_epoch": 1,
            "mesh_epoch": 1,
            "panels": {
                "panel": {
                    "topology_sha256": topology_digest(mesh),
                    "face_rest2d": [[[0, 0], [1, 0], [0, 1]]],
                }
            },
        },
    }


PROFILE = {
    "id": "locked",
    "metrics": {
        "warp_strain_p95": {"unit": "ratio", "min": 0.9, "max": 1.1, "required": True},
        "weft_strain_p95": {"unit": "ratio", "min": 1.9, "max": 2.1, "required": True},
    },
}


def test_anisotropic_strain_respects_grain_rotation():
    rest = [[0, 0], [1, 0], [0, 1]]
    current = [[0, 0, 0], [2, 0, 0], [0, 3, 0]]
    a, b = triangle_strain(rest, current, [1, 0]), triangle_strain(rest, current, [0, 1])
    assert (a["warp_strain"], a["weft_strain"]) == (1, 2)
    assert (b["warp_strain"], b["weft_strain"]) == (2, 1)
    assert a["shear_deg"] == pytest.approx(0)
    assert a["rest_area_mm2"] == 0.5


def test_quality_missing_or_stale_rest_never_passes():
    obs = observation()
    assert evaluate(obs, PROFILE)["quality_state"] == "pass"
    obs["rest_correspondence"]["mesh_epoch"] = 0
    result = evaluate(obs, PROFILE)
    assert result["quality_state"] == "unknown"
    assert result["metrics"][0]["value"] is None
    assert result["metrics"][0]["reason_code"] == "REST_CORRESPONDENCE_STALE"
    obs.pop("rest_correspondence")
    assert evaluate(obs, PROFILE)["quality_state"] == "unknown"
    obs["garments"] = {}
    assert evaluate(obs, PROFILE)["quality_state"] == "fail"


def test_required_avatar_and_grain_are_not_optional_by_failure():
    obs = observation()
    obs["avatar_required"] = True
    assert "AVATAR_TARGET_MISSING" in evaluate(obs, PROFILE)["errors"]
    obs["avatar_required"] = False
    obs["garments"]["panel"].pop("grainline")
    assert evaluate(obs, PROFILE)["quality_state"] == "unknown"


def test_self_collision_detects_nonadjacent_intersection_and_budget_is_unknown():
    mesh = {
        "vertices": [[-2, -2, 0], [2, -2, 0], [0, 2, 0], [0, -1, -1], [0, -1, 1], [0, 1, 0]],
        "faces": [[0, 1, 2], [3, 4, 5]],
    }
    assert measure_self_collision(mesh)["clear"] is False
    assert measure_self_collision(mesh, max_work=1)["clear"] is None


def test_garment_boundary_contact_does_not_hide_another_overlapping_face():
    mesh = {
        "vertices": [
            [0, 0, 0],
            [2, 0, 0],
            [0, 2, 0],
            [2, 0, 0],
            [4, 0, 0],
            [2, 2, 0],
            [0.25, 0.25, 0],
            [1, 0.25, 0],
            [0.25, 1, 0],
        ],
        "faces": [[0, 1, 2], [3, 4, 5], [6, 7, 8]],
    }
    result = measure_self_collision(mesh)
    assert result["clear"] is False
    assert result["witness"] == {"triangle_a": 0, "triangle_b": 2}


@pytest.mark.parametrize("separated", [False, True])
def test_self_collision_quality_covers_distinct_panels_without_an_avatar(separated):
    obs = observation()
    obs.pop("rest_correspondence")
    shift = 20 if separated else 0
    obs["garments"] = {
        "front": {"vertices": [[-2, -2, 0], [2, -2, 0], [0, 2, 0]], "faces": [[0, 1, 2]]},
        "back": {
            "vertices": [[shift, -1, -1], [shift, -1, 1], [shift, 1, 0]],
            "faces": [[0, 1, 2]],
        },
    }
    profile = {"metrics": {"self_collision": {"unit": "boolean", "max": 0}}}
    result = evaluate(obs, profile)
    assert result["quality_state"] == ("pass" if separated else "fail")
    report = result["observations"]["self_collision"]
    assert report["clear"] is separated
    if not separated:
        assert report["witness"] == {
            "triangle_a": {"panel_id": "front", "face_index": 0},
            "triangle_b": {"panel_id": "back", "face_index": 0},
        }


def cube(shift=(0, 0, 0)):
    vertices = [
        [x + shift[0], y + shift[1], z + shift[2]]
        for x, y, z in (
            (0, 0, 0),
            (2, 0, 0),
            (2, 2, 0),
            (0, 2, 0),
            (0, 0, 2),
            (2, 0, 2),
            (2, 2, 2),
            (0, 2, 2),
        )
    ]
    faces = [
        [0, 2, 1],
        [0, 3, 2],
        [4, 5, 6],
        [4, 6, 7],
        [0, 1, 5],
        [0, 5, 4],
        [1, 2, 6],
        [1, 6, 5],
        [2, 3, 7],
        [2, 7, 6],
        [3, 0, 4],
        [3, 4, 7],
    ]
    return {"target_id": "custom", "vertices": vertices, "faces": faces}


def test_avatar_translation_height_and_split_section_contours():
    body = cube((100, -200, 500))
    request = {
        "avatar_ref": "custom",
        "template_id": "explicit-test-template",
        "coordinate_provenance": {
            "units": "mm",
            "axis_transform": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        },
        "measurements": {
            "height": {"kind": "height"},
            "waist": {"kind": "section", "fraction_of_height": 0.5},
        },
    }
    result = evaluate_avatar_measurements(body, request)
    assert result["measurements"]["height"]["value"] == 2
    assert result["measurements"]["waist"]["value"] == pytest.approx(8)
    other = cube((110, -200, 500))
    vertices = body["vertices"] + other["vertices"]
    faces = body["faces"] + [[i + 8 for i in f] for f in other["faces"]]
    contours = section_contours(vertices, faces, axis=2, coordinate_mm=501)
    assert len(contours) == 2 and all(c["circumference_mm"] == pytest.approx(8) for c in contours)
    body.update(vertices=vertices, faces=faces)
    assert evaluate_avatar_measurements(body, request)["measurements"]["waist"]["value"] is None


def test_qa_wrapper_names_without_provenance_does_not_return_zero_pass(tmp_path):
    path = Path(__file__).parents[1] / "skills/md-garment-authoring/scripts/qa_mesh.py"
    spec = importlib.util.spec_from_file_location("qa_quality_wrapper", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    names = tmp_path / "names.json"
    names.write_text(json.dumps(["Panel"]), encoding="utf-8")
    report = module.main([str(tmp_path / "missing.obj"), str(names), str(tmp_path / "out")])
    assert report["quality_state"] != "pass"
    assert all(metric["value"] is None for metric in report["metrics"])


def test_qa_wrapper_reads_actual_obj_with_explicit_manifest(tmp_path):
    path = Path(__file__).parents[1] / "skills/md-garment-authoring/scripts/qa_mesh.py"
    spec = importlib.util.spec_from_file_location("qa_admitted_wrapper", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    obj = tmp_path / "cloth.obj"
    obj.write_text("v 0 0 0\nv 2 0 0\nv 0 3 0\nf 1 2 3\n", encoding="utf-8")
    config = {
        "coordinate_provenance": {
            "units": "mm",
            "axis_transform": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        },
        "face_roles": {"0": {"role": "garment", "target_id": "panel"}},
        "grainlines": {"panel": [1, 0]},
        "observation": observation(),
        "quality_profile": PROFILE,
    }
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(config), encoding="utf-8")
    report = module.main([str(obj), str(manifest), str(tmp_path / "out")])
    assert report["quality_state"] == "pass"
    assert report["artifact"]["sha256"]


def test_quality_thresholds_reject_nan_and_region_scope_cannot_use_global_metric():
    with pytest.raises(ValueError, match="FINITE"):
        validate_profile({"metrics": {"a": {"unit": "mm", "max": float("nan")}}})
    profile = {"metrics": {"warp_strain_p95": {"unit": "ratio", "max": 2, "region": "collar"}}}
    assert evaluate(observation(), profile)["quality_state"] == "unknown"


def test_strain_exceedance_is_weighted_by_rest_area_not_face_count():
    obs = observation()
    mesh = obs["garments"]["panel"]
    mesh["vertices"] += [[10, 0, 0], [12, 0, 0], [10, 2, 0]]
    mesh["faces"].append([3, 4, 5])
    rest = obs["rest_correspondence"]["panels"]["panel"]
    rest["topology_sha256"] = topology_digest(mesh)
    rest["face_rest2d"].append([[0, 0], [2, 0], [0, 2]])
    profile = {
        "metrics": {
            "warp_strain_exceedance_area_pct": {
                "unit": "%",
                "max": 21,
                "sample_max": 0.5,
            }
        }
    }
    result = evaluate(obs, profile)
    metric = next(m for m in result["metrics"] if m["name"] == "warp_strain_exceedance_area_pct")
    assert metric["value"] == pytest.approx(20)
    assert result["quality_state"] == "pass"


def test_region_strain_requires_current_explicit_face_mapping_and_uses_only_that_region():
    obs = observation()
    mesh = obs["garments"]["panel"]
    mesh["vertices"] += [[10, 0, 0], [12, 0, 0], [10, 2, 0]]
    mesh["faces"].append([3, 4, 5])
    rest = obs["rest_correspondence"]["panels"]["panel"]
    rest["topology_sha256"] = topology_digest(mesh)
    rest["face_rest2d"].append([[0, 0], [2, 0], [0, 2]])
    profile = {
        "metrics": {
            "warp_strain_p95": {"unit": "ratio", "max": 0.01, "region": "collar"},
            "warp_strain_exceedance_area_pct": {
                "unit": "%",
                "max": 0,
                "sample_max": 0.5,
                "region": "collar",
            },
        }
    }
    assert evaluate(obs, profile)["quality_state"] == "unknown"
    scope = {key: obs[key] for key in ("document_id", "document_epoch", "mesh_epoch", "build_key")}
    obs["region_correspondence"] = {
        **scope,
        "route": "semantic_face_regions_v1",
        "source_semantics_verified": True,
        "validation_receipts": ["admitted-collar-face-selection"],
        "regions": {
            "collar": {"panel": {"topology_sha256": topology_digest(mesh), "face_indices": [1]}}
        },
    }
    result = evaluate(obs, profile)
    assert result["quality_state"] == "pass"
    selected = [m for m in result["metrics"] if m["name"] in profile["metrics"]]
    assert all(m["value"] == 0 and m["sample_count"] == 1 and m["coverage"] == 1 for m in selected)
    assert all(m["region"] == "collar" for m in selected)
    obs["region_correspondence"]["regions"]["collar"]["panel"]["face_indices"] = [0]
    assert evaluate(obs, profile)["quality_state"] == "fail"
    obs["region_correspondence"]["mesh_epoch"] = 0
    result = evaluate(obs, profile)
    assert result["quality_state"] == "unknown"
    assert any(m["reason_code"] == "METRIC_REGION_CORRESPONDENCE_STALE" for m in result["metrics"])
    obs["region_correspondence"]["mesh_epoch"] = obs["mesh_epoch"]
    obs["region_correspondence"]["regions"]["collar"]["panel"]["face_indices"] = [99]
    assert evaluate(obs, profile)["quality_state"] == "unknown"


def test_region_collision_checks_selected_faces_against_all_other_surfaces():
    obs = observation()
    obs.pop("rest_correspondence")
    obs["garments"] = {
        "collar": {"vertices": [[20, 0, 0], [22, 0, 0], [20, 2, 0]], "faces": [[0, 1, 2]]},
        "front": {"vertices": [[-2, -2, 0], [2, -2, 0], [0, 2, 0]], "faces": [[0, 1, 2]]},
        "back": {"vertices": [[0, -1, -1], [0, -1, 1], [0, 1, 0]], "faces": [[0, 1, 2]]},
    }
    obs["avatar"] = cube((100, 100, 100))
    profile = {
        "metrics": {
            name: {"unit": "boolean", "max": 0, "region": "collar"}
            for name in ("self_collision", "thin_surface_collision")
        }
    }
    assert evaluate(obs, profile)["quality_state"] == "unknown"
    scope = {key: obs[key] for key in ("document_id", "document_epoch", "mesh_epoch", "build_key")}
    binding = obs["region_correspondence"] = {
        **scope,
        "route": "semantic_face_regions_v1",
        "source_semantics_verified": True,
        "validation_receipts": ["native-region-receipt"],
        "regions": {
            "collar": {
                "collar": {
                    "topology_sha256": topology_digest(obs["garments"]["collar"]),
                    "face_indices": [0],
                }
            }
        },
    }
    result = evaluate(obs, profile)
    assert result["quality_state"] == "pass"
    assert all(
        m["sample_count"] == 1 and m["value"] == 0 and m["region"] == "collar"
        for m in result["metrics"]
        if m["name"] in profile["metrics"]
    )
    # Keep the entire other panel: cropping both sides to the region would miss this hit.
    binding["regions"]["collar"] = {
        "front": {"topology_sha256": topology_digest(obs["garments"]["front"]), "face_indices": [0]}
    }
    assert evaluate(obs, profile)["quality_state"] == "fail"
    binding["mesh_epoch"] = 0
    assert evaluate(obs, profile)["quality_state"] == "unknown"

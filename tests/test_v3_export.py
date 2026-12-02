"""WP12 acceptance fixtures. Files/backends here are synthetic, not native evidence."""

from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import pytest

from marvd_mcp.adapters.export import compile_export_options
from marvd_mcp.artifacts import (
    FormatInspection,
    InspectionLimits,
    create_staging_dir,
    publish_completion_manifest,
    resolve_reference,
    usd_asset_references,
    verify_bundle,
)
from marvd_mcp.artifacts.consumer import compare_consumer_measurements
from marvd_mcp.presets.export_profiles import (
    EXPORT_FIELD_TYPES,
    CoordinateMapping,
    ExportError,
    ExportProfile,
    ReviewedExportBinding,
    profile_from_mapping,
)
from marvd_mcp.shared.codec import NativeCodec, loads
from marvd_mcp.workflows.export import ExportRunner

OBJ = "v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\nf 1/1 2/2 3/3\n"


def _staging(root):
    return create_staging_dir(root, str(uuid4()), profile_digest="a" * 64)


def _verify(area, *, required="dependency_closure", name="옷.obj", **kwargs):
    return verify_bundle(
        area,
        [str(area.path / name)],
        format="obj",
        expected_files=(name,),
        required_level=required,
        **kwargs,
    )


def test_ac075_new_staging_refuses_reuse_and_stale_external_return(tmp_path):
    area = _staging(tmp_path)
    stale = tmp_path / "old.obj"
    stale.write_text(OBJ, encoding="utf-8")
    with pytest.raises(FileExistsError):
        create_staging_dir(tmp_path, area.export_id, profile_digest="a" * 64)
    report = verify_bundle(
        area, [str(stale)], format="obj", expected_files=("옷.obj",), required_level="presence"
    )
    assert not report["complete"]
    assert report["issues"][0]["reason_code"] == "ARTIFACT_OUTSIDE_APPROVED_SCOPE"
    assert not (area.path / "completion.json").exists()


def test_ac076_missing_texture_prevents_completion(tmp_path):
    area = _staging(tmp_path)
    (area.path / "옷.obj").write_text("mtllib 옷.mtl\nusemtl silk\n" + OBJ, encoding="utf-8")
    (area.path / "옷.mtl").write_text(
        "newmtl silk\nKd 1 1 1\nmap_Kd texture.png\n", encoding="utf-8"
    )
    report = _verify(area, require_materials=True, require_uv=True)
    assert report["levels"]["presence"] == "passed"
    assert report["levels"]["dependency_closure"] == "failed"
    assert not report["complete"]
    with pytest.raises(ExportError, match="BUNDLE_NOT_VERIFIED"):
        publish_completion_manifest(area, report, metadata={})
    assert not (area.path / "completion.json").exists()


def test_ac077_completion_is_last_and_cannot_be_overwritten(tmp_path):
    area = _staging(tmp_path)
    (area.path / "옷.obj").write_text(OBJ, encoding="utf-8")
    report = _verify(area, require_uv=True)
    assert report["complete"]
    assert not (area.path / "completion.json").exists()
    manifest = publish_completion_manifest(area, report, metadata={"fixture": "synthetic"})
    assert loads(manifest.read_bytes())["complete"] is True
    assert manifest.stat().st_mtime_ns >= (area.path / "옷.obj").stat().st_mtime_ns
    with pytest.raises(ExportError, match="EXPORT_ALREADY_PUBLISHED"):
        publish_completion_manifest(area, report, metadata={})


def test_changed_artifact_between_inspection_and_publication_blocks_manifest(tmp_path):
    area = _staging(tmp_path)
    mesh = area.path / "옷.obj"
    mesh.write_text(OBJ, encoding="utf-8")
    report = _verify(area)
    mesh.write_text(OBJ.replace("v 1 0 0", "v 2 0 0"), encoding="utf-8")
    with pytest.raises(ExportError, match="ARTIFACT_CHANGED_BEFORE_PUBLICATION"):
        publish_completion_manifest(area, report, metadata={})
    assert not (area.path / "completion.json").exists()


@pytest.mark.parametrize(
    "reference", ["../outside.png", "sub/../../outside.png", r"..\outside.png"]
)
def test_relative_dependency_traversal_rejected(tmp_path, reference):
    with pytest.raises(ExportError, match="ASSET_REFERENCE_TRAVERSAL"):
        resolve_reference(tmp_path / "cloth.mtl", reference, (tmp_path,))


def test_reference_case_mismatch_is_rejected_on_all_hosts(tmp_path):
    (tmp_path / "Silk.png").write_bytes(b"synthetic presence bytes")
    with pytest.raises(ExportError, match="ARTIFACT_CASE_MISMATCH"):
        resolve_reference(tmp_path / "cloth.mtl", "silk.png", (tmp_path,))


def test_obj_mtl_texture_closure_and_unknown_material_are_not_silently_accepted(tmp_path):
    area = _staging(tmp_path)
    (area.path / "옷.obj").write_text("mtllib 옷.mtl\nusemtl silk\n" + OBJ, encoding="utf-8")
    (area.path / "옷.mtl").write_text(
        'newmtl silk\nmap_Kd -s 1 1 1 "무늬 텍스처.png"\n', encoding="utf-8"
    )
    (area.path / "무늬 텍스처.png").write_bytes(b"presence-only texture fixture")
    report = _verify(area, require_materials=True)
    assert report["complete"]
    assert len(report["references"]) == 2
    texture = next(r for r in report["files"] if r["path"].endswith(".png"))
    assert texture["verification_level"] == "presence"  # no image/consumer validity claim
    (area.path / "옷.obj").write_text("mtllib 옷.mtl\nusemtl absent\n" + OBJ, encoding="utf-8")
    assert not _verify(area)["complete"]


def test_ac078_presence_does_not_become_fbx_structure_or_consumer(tmp_path):
    area = _staging(tmp_path)
    (area.path / "cloth.fbx").write_bytes(b"arbitrary synthetic bytes")
    report = verify_bundle(
        area,
        [str(area.path / "cloth.fbx")],
        format="fbx",
        expected_files=("cloth.fbx",),
        required_level="structure",
    )
    assert report["levels"]["presence"] == "passed"
    assert report["levels"]["structure"] == "unavailable"
    assert report["levels"]["consumer"] == "not_tested"
    assert not report["complete"]


def test_usd_asset_scanner_ignores_comments_and_strings():
    text = (
        '#usda 1.0\n# @fake.usd@\ncustom string note = "@not_asset@"\n'
        'subLayers = [@layers/옷.usda@]\nasset tex = @textures/silk.png@\n'
    )
    assert usd_asset_references(text, InspectionLimits()) == ("layers/옷.usda", "textures/silk.png")


def test_usd_reference_closure_recurses_and_rejects_missing_layer(tmp_path):
    area = _staging(tmp_path)
    main = area.path / "cloth.usda"
    main.write_text("#usda 1.0\nsubLayers = [@missing.usda@]\n", encoding="utf-8")

    # Synthetic parser seam exercises host closure, not OpenUSD correctness.
    def fixture_parser(path, limits):
        return FormatInspection(
            "passed", usd_asset_references(path.read_text(encoding="utf-8"), limits)
        )

    report = verify_bundle(
        area,
        [str(main)],
        format="usd",
        expected_files=("cloth.usda",),
        required_level="dependency_closure",
        inspectors={"usd": fixture_parser, "usda": fixture_parser},
    )
    assert not report["complete"]
    assert report["issues"][0]["reason_code"] == "ARTIFACT_DEPENDENCY_MISSING"


def test_ac079_measured_units_and_axes_use_explicit_tolerances():
    expectation = {
        "reference_length_m": 1.0,
        "length_tolerance_m": 0.001,
        "basis_vectors": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        "axis_tolerance_degrees": 0.1,
    }
    observation = {
        "measurements": {
            "length_m": 100.0,
            "basis_vectors": [[1, 0, 0], [0, 0, 1], [0, 1, 0]],
            "materials_match": True,
        }
    }
    comparison = compare_consumer_measurements(observation, expectation, require_materials=True)
    assert comparison["passed"] is False
    assert comparison["length_error_m"] == 99.0
    assert comparison["axis_error_degrees"][1:] == [90.0, 90.0]


def test_missing_explicit_options_do_not_fall_back_to_native_defaults():
    coordinates = CoordinateMapping(
        "synthetic-unit",
        1.0,
        1.0,
        ("X", "Y", "Z"),
        (0, 1, 2),
        (False, False, False),
        "synthetic-evidence",
    )
    profile = ExportProfile(
        "synthetic",
        "obj",
        coordinates,
        {},
        "dependency_closure",
        True,
        False,
        "current_colorway",
        ("cloth.obj",),
    )
    binding = ReviewedExportBinding(
        "synthetic-review",
        "a" * 64,
        "synthetic-evidence",
        {"ImportExportOption": EXPORT_FIELD_TYPES},
    )
    with pytest.raises(ExportError, match="EXPLICIT_EXPORT_OPTIONS_REQUIRED"):
        compile_export_options(profile, binding, runtime_fingerprint="a" * 64)


def test_installer_profile_parser_does_not_create_authority_or_defaults():
    config = {
        "id": "synthetic",
        "format": "obj",
        "coordinates": {
            "unit": "synthetic-unit",
            "meters_per_unit": 1.0,
            "scale": 1.0,
            "axes": ["X", "Y", "Z"],
            "native_axes": [0, 1, 2],
            "invert": [False, False, False],
            "evidence_id": "synthetic-evidence",
        },
        "options": {"bExportGarment": True},
        "required_level": "dependency_closure",
        "require_uv": True,
        "require_materials": False,
        "material_scope": "current_colorway",
        "expected_files": ["cloth.obj"],
    }
    profile = profile_from_mapping(config)
    assert profile.coordinates.native_axes == (0, 1, 2)
    assert profile.options == {"bExportGarment": True}
    config["options"]["bExportGarment"] = False
    assert profile.options["bExportGarment"] is True
    with pytest.raises(ExportError, match="EXPORT_PROFILE_FIELDS_MISMATCH"):
        profile_from_mapping({**config, "approval_id": "not-profile-authority"})
    with pytest.raises(ExportError, match="COORDINATE_MAPPING_INVALID"):
        profile_from_mapping(
            {**config, "coordinates": {**config["coordinates"], "native_axes": [True, 1, 2]}}
        )


class SyntheticSession:
    evidence_origin = "synthetic"

    def __init__(self, uncertain=False, observed_wrapper=False):
        self.calls = []
        self.locked = False
        self.uncertain = uncertain
        self.observed_wrapper = observed_wrapper

    def new_id(self):
        return str(uuid4())

    @contextmanager
    def writer(self):
        assert not self.locked
        self.locked = True
        try:
            yield
        finally:
            self.locked = False

    def call(self, operation, **kwargs):
        assert self.locked
        self.calls.append(operation)
        path = Path(operation["args"][0])
        assert not path.exists()
        path.write_text(OBJ, encoding="utf-8")
        returned = [str(path)]
        if self.observed_wrapper:
            returned = NativeCodec().encode(
                {
                    "native_return": returned,
                    "postcondition": {
                        "adapter": "export_artifact_presence",
                        "verification_level": "presence",
                    },
                }
            )
        return {
            "request_id": str(uuid4()),
            "transport_state": "uncertain" if self.uncertain else "responded",
            "api_outcome": "unknown" if self.uncertain else "success",
            "postcondition_state": "passed",
            "effect_state": "unknown" if self.uncertain else "applied",
            "result": returned,
        }


@pytest.mark.parametrize("uncertain", [False, True])
@pytest.mark.parametrize("observed_wrapper", [False, True])
def test_runner_one_call_unknown_never_promoted_by_discovered_file(
    tmp_path, uncertain, observed_wrapper
):
    session = SyntheticSession(uncertain, observed_wrapper)
    runner = ExportRunner(session, output_root=tmp_path)

    def operation(path):
        return {
            "kind": "api",
            "capability_id": "api.export_api.ExportOBJW",
            "module": "export_api",
            "function": "ExportOBJW",
            "workflow": None,
            "args": [str(path)],
            "kwargs": {},
        }

    result = runner.run_bundle(
        filename="cloth.obj",
        format="obj",
        expected_files=("cloth.obj",),
        required_level="dependency_closure",
        operation_factory=operation,
        metadata={"fixture": "synthetic"},
    )
    assert len(session.calls) == 1
    assert result["complete"] is (not uncertain)
    assert (Path(result["staging_path"]) / "completion.json").exists() is (not uncertain)
    if not uncertain:
        assert result["verification"]["levels"]["dependency_closure"] == "passed"
    if uncertain:
        assert result["status"] == "unknown_outcome"
        assert (Path(result["staging_path"]) / "failure.json").exists()


def _output_quality_profile(**changes):
    from marvd_mcp.output_quality import CORE_METRICS, METRIC_UNITS, OutputQualityProfile

    rules = {
        name: {"unit": METRIC_UNITS[name], "min": 0, "max": 100, "required": True}
        for name in CORE_METRICS
    }
    rules["surface_deviation_mm"]["max"] = 0.1
    rules["material_texture_errors"]["max"] = 0
    return OutputQualityProfile("synthetic-explicit", rules, **changes)


def _quality_mesh():
    return {
        "vertices": [[0, 0, 0], [1, 0, 0], [0, 1, 0]],
        "faces": [[0, 1, 2]],
        "texture_coordinates": [[0.1, 0.1], [0.8, 0.1], [0.1, 0.8]],
        "normals": [[0, 0, 1]],
        "face_corners": [[[0, 0, 0], [1, 1, 0], [2, 2, 0]]],
        "face_scopes": [{"object": "front", "material": "silk"}],
        "coordinate_space": "canonical_mm",
        "artifact": {"sha256": "a" * 64},
    }


def test_output_surface_deviation_is_bounded_and_not_quad_completion():
    from copy import deepcopy

    from marvd_mcp.output_quality import evaluate_output, surface_deviation_bound

    mesh, reference = _quality_mesh(), _quality_mesh()
    assert surface_deviation_bound(mesh, reference) == 0
    mesh = deepcopy(mesh)
    mesh["vertices"] = [[x, y, z + 1] for x, y, z in mesh["vertices"]]
    assert surface_deviation_bound(mesh, reference) == pytest.approx(1)
    result = evaluate_output(
        mesh,
        _output_quality_profile(),
        observation={
            "reference_geometry": reference,
            "reference_receipts": ["synthetic-before"],
            "artifact_sha256": "a" * 64,
            "coordinate_space": "canonical_mm",
        },
    )
    assert result["metrics"]["surface_deviation_mm"]["verdict"] == "fail"
    assert result["metrics"]["silhouette_deviation_mm"]["value"] is None
    assert not result["production_ready"] and not result["simulation_strain_transferred"]


def test_output_uv_overlap_requires_exact_intentional_stack_pair():
    from marvd_mcp.output_quality import mesh_metrics

    mesh = _quality_mesh()
    mesh["vertices"] += [[0, 0, 1], [1, 0, 1], [0, 1, 1]]
    mesh["faces"].append([3, 4, 5])
    mesh["face_corners"].append([[3, 0, 0], [4, 1, 0], [5, 2, 0]])
    mesh["face_scopes"].append({"object": "back", "material": "silk"})
    assert mesh_metrics(mesh, _output_quality_profile())["uv_overlap_pairs"] == 1
    allowed = _output_quality_profile(intentional_uv_stacks=(("front", "back"),))
    assert mesh_metrics(mesh, allowed)["uv_overlap_pairs"] == 0
    unrelated = _output_quality_profile(intentional_uv_stacks=(("front", "lining"),))
    assert mesh_metrics(mesh, unrelated)["uv_overlap_pairs"] == 1


def test_output_surface_conservative_bound_does_not_invent_measured_failure():
    from copy import deepcopy

    from marvd_mcp.output_quality import evaluate_output

    mesh = {
        "vertices": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
        "faces": [[0, 1, 2], [0, 2, 3]],
        "artifact": {"sha256": "a" * 64},
        "coordinate_space": "canonical_mm",
    }
    reference = deepcopy(mesh)
    reference["faces"] = [[0, 1, 3], [1, 2, 3]]
    result = evaluate_output(
        mesh,
        _output_quality_profile(),
        observation={
            "artifact_sha256": "a" * 64,
            "reference_geometry": reference,
            "reference_receipts": ["synthetic-before"],
            "coordinate_space": "canonical_mm",
        },
    )
    metric = result["metrics"]["surface_deviation_mm"]
    assert metric["bounds"]["lower"] == 0 and metric["bounds"]["upper"] > 0.1
    assert metric["verdict"] == "unknown"
    assert metric["reason_code"] == "OUTPUT_SURFACE_BOUND_INCONCLUSIVE"


def test_output_texture_requires_bound_hash_and_missing_evidence_stays_unknown():
    from marvd_mcp.output_quality import evaluate_output

    texture = {
        "slot": "front",
        "channel": "normal",
        "color_space": "data",
        "tangent_convention": "OpenGL",
    }
    profile = _output_quality_profile(material_slots=("front",), texture_requirements=(texture,))
    mesh = _quality_mesh()
    absent = evaluate_output(mesh, profile)
    assert absent["metrics"]["material_texture_errors"]["verdict"] == "unknown"
    observation = {
        "artifact_sha256": "a" * 64,
        "material_slots": ["front"],
        "material_receipts": ["synthetic-slot-readback"],
        "textures": [{**texture, "path": "normal.png", "sha256": "b" * 64}],
    }
    missing = evaluate_output(mesh, profile, observation=observation, verification={"files": []})
    assert missing["metrics"]["material_texture_errors"]["verdict"] == "fail"
    present = evaluate_output(
        mesh,
        profile,
        observation=observation,
        verification={"files": [{"path": "normal.png", "sha256": "b" * 64}]},
    )
    assert present["metrics"]["material_texture_errors"]["value"] == 0
    assert not present["production_ready"]


def test_export_keeps_generated_bundle_when_requested_consumer_unavailable(tmp_path):
    session = SyntheticSession(False, False)
    runner = ExportRunner(session, output_root=tmp_path)
    result = runner.run_bundle(
        filename="cloth.obj",
        format="obj",
        expected_files=("cloth.obj",),
        required_level="consumer",
        consumer_id="absent-consumer",
        metadata={
            "consumer_expectation": {
                "reference_length_m": 1.0,
                "length_tolerance_m": 0.001,
                "basis_vectors": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                "axis_tolerance_degrees": 0.1,
            }
        },
        operation_factory=lambda path: {
            "kind": "api",
            "capability_id": "api.export_api.ExportOBJW",
            "module": "export_api",
            "function": "ExportOBJW",
            "workflow": None,
            "args": [str(path)],
            "kwargs": {},
        },
    )
    assert len(session.calls) == 1 and result["artifact_complete"]
    assert (Path(result["staging_path"]) / "cloth.obj").is_file()
    assert result["consumer_state"] == "unavailable"
    assert not result["complete"] and not result["production_ready"]
    assert not (Path(result["staging_path"]) / "completion.json").exists()


def test_export_profile_quality_gate_blocks_publication_with_missing_observations(tmp_path):
    session = SyntheticSession(False, False)
    runner = ExportRunner(session, output_root=tmp_path)
    result = runner.run_bundle(
        filename="cloth.obj",
        format="obj",
        expected_files=("cloth.obj",),
        required_level="dependency_closure",
        quality_profile=_output_quality_profile(),
        metadata={"profile": {"coordinates": {"meters_per_unit": 1.0}}},
        operation_factory=lambda path: {
            "kind": "api",
            "capability_id": "api.export_api.ExportOBJW",
            "module": "export_api",
            "function": "ExportOBJW",
            "workflow": None,
            "args": [str(path)],
            "kwargs": {},
        },
    )
    assert len(session.calls) == 1 and result["artifact_complete"]
    assert result["quality"]["metrics"]["surface_deviation_mm"]["value"] is None
    assert not result["quality_complete"] and not result["production_ready"]
    assert result["status"] == "failed" and not result["complete"]
    assert not (Path(result["staging_path"]) / "completion.json").exists()

"""One offline signed-boundary integration; no real MD/consumer qualification."""

import json
import zipfile
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_ipc_v4 import SECRET, scripted_result
from test_simulation_export_geometry import Session

from marvd_mcp.artifacts.mesh_observation import read_obj_geometry
from marvd_mcp.garment_delivery import GarmentDelivery
from marvd_mcp.garment_observation import GarmentMeasurementObserver, _canonical_provenance
from marvd_mcp.garment_sample_identity import validate_artifact_sample
from marvd_mcp.output_quality import CORE_METRICS, METRIC_UNITS, OutputQualityProfile
from marvd_mcp.presets.export_profiles import ReviewedExportBinding, profile_from_mapping
from marvd_mcp.scene.snapshots import ObservedSnapshot
from marvd_mcp.shared.codec import NativeCodec, digest
from marvd_mcp.shared.protocol import signed
from marvd_mcp.workflows.export import _json_value
from marvd_mcp.workflows.recipes import StageExecutionContext


def test_signed_delivery_uses_parent_owner_and_changed_files_never_reverify(tmp_path, monkeypatch):
    session = Session(tmp_path)
    session.evidence_origin = "md_native"  # Synthetic native boundary, not native evidence.
    snapshot = {
        "provenance": "native_observation",
        "document_id": session.document_id,
        "instance": session.instance.to_dict(),
        "runtime_fingerprint": "a" * 64,
        "document_epoch": 3,
        "mesh_epoch": 2,
        "patterns": [{"index": 0, "name": "front"}],
        "avatars": [],
    }
    monkeypatch.setattr(session, "inspect", lambda: ObservedSnapshot(deepcopy(snapshot), session))
    monkeypatch.setattr(
        session, "writer", lambda: (_ for _ in ()).throw(AssertionError("nested writer"))
    )
    rules = {
        name: {"unit": METRIC_UNITS[name], "min": 0, "max": 100000, "required": True}
        for name in CORE_METRICS
    }
    quality = OutputQualityProfile("explicit-synthetic", rules)
    config = deepcopy(session.config)
    config["profile"]["coordinates"].update(unit="mm", evidence_id="synthetic-independent-meter")
    config["binding"]["coordinate_evidence_id"] = "synthetic-independent-meter"
    expectation = {
        "reference_length_m": 0.001,
        "length_tolerance_m": 0.000001,
        "basis_vectors": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        "axis_tolerance_degrees": 0.001,
    }
    config["profile"].update(
        required_level="consumer", consumer_id="synthetic-reader", consumer_expectation=expectation
    )
    profile = profile_from_mapping(config["profile"])
    binding = ReviewedExportBinding(**config["binding"])
    session.bridge.bindings = {}
    for cap, kind, module, function, workflow in (
        ("api.export_api.ExportOBJW", "api", "export_api", "ExportOBJW", None),
        ("workflow.save_project", "workflow", None, None, "save_project"),
    ):
        row = {
            "kind": kind,
            "module": module,
            "function": function,
            "workflow": workflow,
            "runtime_fingerprint": "a" * 64,
            "return_rule": "ArtifactSet",
            "required_postconditions": ["artifact_presence"],
            "preconditions": [],
        }
        row["contract_sha256"] = digest(row)
        session.bridge.bindings[cap] = row
    calls, consumers = [], []
    boundary_origin = "md_native"

    def stage_call(key, operation, **options):
        context.require(session)
        calls.append(key)
        contract = session.bridge.bindings[operation["capability_id"]]["contract_sha256"]
        session.h.port.contract_sha256 = contract
        base = session.h.request()
        request = signed(
            {
                **base,
                "contract_sha256": contract,
                "session_id": session.bridge.session_id,
                "operation": operation,
            },
            SECRET,
        )
        fields = {
            "job_id": session.bridge.job_context["job_id"],
            "step_id": str(key),
            "permit_id": str(uuid4()),
            "document_generation": 3,
        }

        def trigger(request_id, timeout):
            with session.h.port.claim(request_id) as claimed:
                path = Path(
                    operation["args"][0]
                    if operation["kind"] == "api"
                    else operation["kwargs"]["path"]
                )
                if path.suffix == ".obj":
                    path.write_text(
                        "o front\nv 0 0 0\nv 1 0 0\nv 0 1 0\n"
                        "vt .1 .1\nvt .8 .1\nvt .1 .8\nvn 0 0 1\nf 1/1/1 2/2/1 3/3/1\n"
                    )
                else:
                    with zipfile.ZipFile(path, "w") as archive:
                        archive.writestr("garment.xml", "opaque synthetic document")
                        archive.writestr(
                            "clofiles.json", json.dumps({"garment.xml": "C:/fixture/garment.xml"})
                        )
                result = scripted_result(request_id)
                result.update(
                    evidence_origin=boundary_origin,
                    result=NativeCodec().encode([str(path)]),
                    artifacts=[
                        {
                            "path": str(path),
                            "sha256": __import__("hashlib").sha256(path.read_bytes()).hexdigest(),
                            "verification_level": "presence",
                        }
                    ],
                )
                session.h.port.write_receipt(claimed, result)

        session.h.client.trigger = trigger
        response = session.h.publish(request, fence_fields=fields)
        response["evidence_origin"] = "md_native"  # The signed origin must still win.
        return response

    def consumer(path, metadata):
        mesh = read_obj_geometry(path)
        consumers.append(mesh["artifact"]["sha256"])
        return {
            "consumer_id": "synthetic-reader",
            "state": "passed",
            "evidence_id": "synthetic-local-reader",
            "measurements": {
                "length_m": mesh["extents"][0] / 1000,
                "basis_vectors": expectation["basis_vectors"],
            },
        }

    def quality_observer(mesh, metadata):
        scope = metadata["scope"]
        return {
            "document_id": scope["document_id"],
            "document_epoch": scope["document_epoch"],
            "mesh_epoch": scope["mesh_epoch"],
            "coordinate_space": "canonical_mm",
            "artifact_sha256": mesh["artifact"]["sha256"],
            "reference_geometry": deepcopy(mesh),
            "reference_receipts": [{"synthetic": "independent-reference"}],
            "material_slots": [],
            "textures": [],
            "material_receipts": [{"synthetic": "material-read"}],
            "metrics": {
                "silhouette_deviation_mm": {
                    "value": 0,
                    "unit": "mm",
                    "coverage": 1,
                    "method": "synthetic-exact-projection",
                    "source_receipts": [{"synthetic": "view-read"}],
                }
            },
        }

    context = StageExecutionContext(
        session,
        SimpleNamespace(call=stage_call),
        object(),
        {"valid": True},
        (),
        {"operations": [], "effect_state": "none"},
        (digest(snapshot["instance"]), session.document_id),
        indices={"front": 0},
    )
    output = SimpleNamespace(
        formats=["obj"],
        editable_project=True,
        require_consumer=True,
        consumer_id="synthetic-reader",
        mesh_quality=SimpleNamespace(to_runtime_profile=lambda: quality),
    )
    plan = SimpleNamespace(
        plan_id="delivery",
        plan_sha256="e" * 64,
        spec=SimpleNamespace(output_profile=output, panels=[SimpleNamespace(id="front")]),
    )
    job = SimpleNamespace(recipe_runner=SimpleNamespace(session=session))
    delivery = GarmentDelivery(
        session,
        output_root=tmp_path / "outputs",
        profiles={"obj": profile},
        bindings={"obj": binding},
        quality_observer=quality_observer,
        consumer=consumer,
    )
    missing = delivery.final_quality(job, plan, context)
    assert missing["effect_state"] == "none" and not calls
    _, scope = delivery._snapshot(context)
    witness = [{"synthetic": "test-only-not-host-qualification"}]
    delivery.qualification = ObservedSnapshot(
        {
            "contract": "garment_delivery_v1",
            "scope": scope,
            "evidence_id": "synthetic-test-only",
            "validation_receipts": witness,
            "profiles": {"obj": digest(_json_value(asdict(profile)))},
            "selection": {
                "scope": "entire_document_garment_only",
                "target_ids": ["front"],
                "native_indices": {"front": 0},
                "validation_receipts": witness,
            },
            "coordinates": {
                "physical_units_verified": True,
                "axis_basis_verified": True,
                "route": "independent_meter_reference_3d",
                "units": "mm",
                "evidence_id": "synthetic-independent-meter",
                "validation_receipts": witness,
            },
            "quality_metric_names": sorted(CORE_METRICS),
            "quality_validation_receipts": witness,
            "consumer": {
                "id": "synthetic-reader",
                "evidence_id": "synthetic-reader-installation",
                "validation_receipts": witness,
            },
        },
        session,
    )
    final = delivery.final_quality(job, plan, context)
    assert final["quality_state"] == "pass", final
    exported = delivery.export(job, plan, context)
    assert exported["delivery_state"] == "verified", exported
    assert all(
        Path(record["staging_path"]).parent == Path(exported["bundle_root"])
        for record in exported["exports"].values()
    )
    assert len(calls) == 2 and len(consumers) == 1
    verified = delivery.consumer_verify(job, plan, context)
    assert verified["delivery_state"] == "verified" and len(calls) == 2 and len(consumers) == 1
    primary = Path(final["export"]["staging_path"]) / "cloth.obj"
    primary.write_text(primary.read_text() + "# external edit\n")
    changed = delivery.consumer_verify(job, plan, context)
    assert (
        changed["delivery_state"] == "unverified" and "ARTIFACT_CHANGED" in changed["reason_code"]
    )
    assert len(calls) == 2  # No retry, export, consumer replay, or another writer.
    boundary_origin = "scripted"
    context = StageExecutionContext(
        session,
        SimpleNamespace(call=stage_call),
        object(),
        {"valid": True},
        (),
        {"operations": [], "effect_state": "none"},
        (digest(snapshot["instance"]), session.document_id),
        indices={"front": 0},
    )
    plan.plan_id, plan.plan_sha256 = "spoofed-boundary", "f" * 64
    refused = delivery.final_quality(job, plan, context)
    assert refused["status"] == "unknown_outcome" and refused["quality_state"] == "unknown"
    assert len(calls) == 3 and len(consumers) == 1  # Stop before the consumer on untrusted origin.
    again = delivery.final_quality(job, plan, context)
    assert again["delivery_state"] == "unverified" and len(calls) == 3

    # Artifact v2 uses managed document/correspondence identity, without claiming
    # a physical mesh epoch. This is still a synthetic qualification, not MD proof.
    boundary_origin = "md_native"
    snapshot.pop("document_epoch")
    snapshot.pop("mesh_epoch")
    snapshot["topology_epoch"] = 0
    snapshot["patterns"][0].update(ref="pattern:front:0", resolution="resolved")
    measurement_configs = {}
    for role in ("garment", "avatar"):
        measurement_config = deepcopy(config)
        measurement_config["profile"].update(
            required_level="dependency_closure", consumer_id=None, consumer_expectation=None
        )
        measurement_config["profile"]["options"].update(
            bExportGarment=role == "garment",
            bExportAvatar=role == "avatar",
            bThin=True,
            bSingleObject=False,
            bIncludeHiddenObject=True,
            bIncludeInnerShape=False,
            bUseInifinteSeams=False,
            bUnifiedUVCoordinates=False,
            bCreateUnifiedTexture=False,
        )
        measurement_configs[role] = measurement_config
    observer = GarmentMeasurementObserver(
        session,
        garment_config=measurement_configs["garment"],
        avatar_config=measurement_configs["avatar"],
    )
    observer._active_measurement_contract = "thin_unwelded_measurement_v2"
    delivery.final_garment_observer = observer
    _, artifact_scope = observer.current_scope(context)
    qualification = deepcopy(delivery.qualification.value)
    qualification.update(
        contract="garment_delivery_v2",
        scope=artifact_scope,
        claim_scope="serialized_artifact_geometry",
        live_repair_authority=False,
    )
    qualification["coordinates"]["basis"] = "right_handed_x_right_y_forward_z_up"
    qualification["coordinates"]["axis_transform"] = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    qualification["garment_partition"] = {
        "mapping_route": "whole_single_native_target",
        "coverage": "entire_export_faces",
        "native_export_scope": "full_native_role_catalog",
        "selection_validation_receipts": witness,
        "unwelded_validation_receipts": witness,
        "targets": [
            {
                "target_id": "front",
                "selected": True,
                "native_index": 0,
                "native_ref": "pattern:front:0",
                "native_name": "front",
            }
        ],
    }
    # A consumer-bearing installed profile must not force a consumer when the
    # request opts out, including when its installed consumer is unavailable.
    qualification.pop("consumer")
    delivery.qualification = ObservedSnapshot(qualification, session)
    output.require_consumer = False
    output.consumer_id = None
    stale_sample = None
    measured_samples = []
    garment_profile = {
        "id": "actual-final-extent",
        "metrics": {
            "fit.front_width": {
                "unit": "mm",
                "min": 1,
                "max": 1,
                "required": True,
                "measurement": {"kind": "extent", "panel_ids": ["front"], "axis": 0},
            }
        },
    }
    plan.spec.quality_profile = SimpleNamespace(model_dump=lambda **_: deepcopy(garment_profile))

    def artifact_quality(mesh, metadata):
        result = quality_observer(mesh, metadata)
        sample = deepcopy(metadata["sample_identity"])
        measured_samples.append(sample)
        result.update(
            observation_contract="garment_artifact_observation_v2",
            claim_scope="serialized_artifact_geometry",
            live_repair_authority=False,
            native_atomic_capture_verified=False,
            document_instance=metadata["scope"]["document_instance"],
            correspondence_generation=metadata["scope"]["correspondence_generation"],
            measurement_profiles=deepcopy(metadata["measurement_profiles"]),
            artifacts=deepcopy(metadata["artifacts"]),
            sample_identities={"garment": stale_sample or sample},
            joint_role_capture={
                "verified": False,
                "reason_code": "SEPARATE_EXPORTS_ARE_NOT_ONE_ARTIFACT_SAMPLE",
            },
        )
        result.update(
            garments=GarmentMeasurementObserver._partition(
                mesh,
                {"units": "mm", "axis_transform": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]},
                qualification["garment_partition"],
            ),
            coordinate_provenance=_canonical_provenance(qualification["coordinates"]),
            expected_panels=["front"],
            identity_verified=True,
            avatar_required=False,
            build_key=metadata["scope"]["runtime_fingerprint"],
            source_receipts=[*witness, sample["export_request"]],
            rest_correspondence=None,
        )
        return result

    delivery.quality_observer = artifact_quality
    context = StageExecutionContext(
        session,
        SimpleNamespace(call=stage_call),
        object(),
        {"valid": True},
        (),
        {"operations": [], "effect_state": "none"},
        (digest(snapshot["instance"]), session.document_id),
        indices={"front": 0},
    )
    plan.plan_id, plan.plan_sha256 = "artifact-delivery", "1" * 64
    with pytest.raises(ValueError, match="GARMENT_DELIVERY_PROJECT_ROUNDTRIP_SOURCE_UNAVAILABLE"):
        delivery.preflight(context, plan)
    assert len(calls) == 3
    rotated = deepcopy(qualification)
    rotated["coordinates"]["axis_transform"] = [[0, -1, 0], [1, 0, 0], [0, 0, 1]]
    delivery.qualification = ObservedSnapshot(rotated, session)
    axis_refused = delivery.final_quality(job, plan, context)
    assert axis_refused["reason_code"] == "GARMENT_DELIVERY_FINAL_AXIS_TRANSFORM_UNSUPPORTED"
    assert axis_refused["effect_state"] == "none" and len(calls) == 3
    delivery.qualification = ObservedSnapshot(qualification, session)
    final_artifact = delivery.final_quality(job, plan, context)
    assert final_artifact["quality_state"] == "pass", (
        final_artifact.get("garment_quality"),
        final_artifact["exports"].get("obj", {}).get("exception_detail"),
    )
    sample = validate_artifact_sample(final_artifact["sample_identity"])
    assert sample == measured_samples[-1]
    assert any(
        row["path"] == sample["artifact"]["path"] and row["sha256"] == sample["artifact"]["sha256"]
        for row in final_artifact["export"]["verification"]["files"]
    )
    assert sample["correspondence_generation"]["physical_mesh_epoch_verified"] is False
    assert sample["target_binding"]["target_kind"] == "garment"
    assert final_artifact["live_repair_authority"] is False
    garment_quality = final_artifact["garment_quality"]
    measured_width = next(
        metric for metric in garment_quality["metrics"] if metric["name"] == "fit.front_width"
    )
    assert measured_width["value"] == 1 and measured_width["verdict"] == "pass"
    assert garment_quality["sample_identity"] == sample
    manifest = json.loads(Path(final_artifact["export"]["completion_manifest"]).read_text())
    assert manifest["verification"]["garment_quality"] == garment_quality
    assert manifest["verification"]["quality"]["state"] == "pass"
    assert len(calls) == 4 and len(consumers) == 1
    # Later live state is unrelated to this serialized sample's quality. Reuse
    # authenticates the same file and never reruns native export or the consumer.
    original_inspect = session.inspect
    monkeypatch.setattr(
        session,
        "inspect",
        lambda: (_ for _ in ()).throw(AssertionError("live state compared to artifact")),
    )
    assert delivery.final_quality(job, plan, context)["sample_identity"] == sample
    project_refused = delivery.export(job, plan, context)
    assert project_refused["reason_code"] == "GARMENT_DELIVERY_PROJECT_ROUNDTRIP_SOURCE_UNAVAILABLE"
    assert len(calls) == 4 and len(consumers) == 1
    monkeypatch.setattr(session, "inspect", original_inspect)
    final_path = Path(sample["artifact"]["path"])
    final_path.write_text(final_path.read_text() + "# replaced final artifact\n")
    replaced = delivery.final_quality(job, plan, context)
    assert replaced["quality_state"] == "unknown" and "ARTIFACT_CHANGED" in replaced["reason_code"]
    assert len(calls) == 4 and len(consumers) == 1
    # Even identical bytes from a fresh export cannot reuse the previous pass:
    # the installed quality source must describe this acquisition's exact sample.
    stale_sample = sample
    context = StageExecutionContext(
        session,
        SimpleNamespace(call=stage_call),
        object(),
        {"valid": True},
        (),
        {"operations": [], "effect_state": "none"},
        (digest(snapshot["instance"]), session.document_id),
        indices={"front": 0},
    )
    plan.plan_id, plan.plan_sha256 = "stale-artifact-delivery", "2" * 64
    stale = delivery.final_quality(job, plan, context)
    assert stale["quality_state"] != "pass", stale
    assert measured_samples[-1]["acquisition_id"] != sample["acquisition_id"]
    assert len(calls) == 5 and len(consumers) == 1
    assert delivery.final_quality(job, plan, context)["quality_state"] != "pass"
    assert len(calls) == 5 and len(consumers) == 1
    # A prior final extent pass and current output mesh pass cannot satisfy a
    # required rest-dependent strain metric. No completion manifest is published.
    stale_sample = None
    garment_profile = {
        "id": "requires-actual-rest",
        "metrics": {
            "warp_strain_p95": {"unit": "ratio", "min": -0.1, "max": 0.1, "required": True}
        },
    }
    context = StageExecutionContext(
        session,
        SimpleNamespace(call=stage_call),
        object(),
        {"valid": True},
        (),
        {"operations": [], "effect_state": "none"},
        (digest(snapshot["instance"]), session.document_id),
        indices={"front": 0},
    )
    plan.plan_id, plan.plan_sha256 = "missing-final-rest", "3" * 64
    no_rest = delivery.final_quality(job, plan, context)
    assert no_rest["quality_state"] == "unknown", no_rest
    failed_export = no_rest["exports"]["obj"]
    assert failed_export["quality"]["state"] == "pass"
    assert failed_export["garment_quality"]["quality_state"] == "unknown"
    assert failed_export["complete"] is False and failed_export["completion_manifest"] is None
    assert failed_export["verification"]["garment_quality"] == failed_export["garment_quality"]
    assert len(calls) == 6 and len(consumers) == 1

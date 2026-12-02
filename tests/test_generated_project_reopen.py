"""Selected-project durable file/admission boundary; no native reopen executed."""

import time
import uuid
from types import SimpleNamespace

import pytest

from marvd_mcp.atomic import sha256_file
from marvd_mcp.generated_candidates import EvidenceRejected
from marvd_mcp.generated_project_reopen import consume_reopen_intent, prepare_reopen_intent
from marvd_mcp.shared.codec import canonical_bytes, digest
from marvd_mcp.state.db import StateDatabase


def test_selected_reopen_one_use_and_unknown_are_observe_only(tmp_path):
    # Import the real dispatch modules too: the new kind must resolve its actual
    # implementation, not an optional/canned wire callback.
    from marvd_mcp.broker.generated_finalizer import KIND, _source
    from marvd_mcp.broker.worker import default_runner
    from marvd_mcp.workorder.generated_finalizer_policy import (
        authorize_generated_finalizer_operation,
    )

    assert KIND == "domain.garment.generated_finalize"
    assert callable(default_runner) and callable(authorize_generated_finalizer_operation)
    db = StateDatabase(tmp_path / "state.sqlite3", clock=time.time)
    session = SimpleNamespace(
        bridge=SimpleNamespace(database=db, observation_adapters={}),
        document_id=str(uuid.uuid4()),
        document_generation=2,
    )
    with pytest.raises(EvidenceRejected, match="GENERATED_FINALIZER_SEMANTIC_SOURCE_UNAVAILABLE"):
        _source(session, "absent", {})
    source = tmp_path / "sealed.zprj"
    source.write_bytes(b"sealed project fixture bytes")
    manifest = tmp_path / "manifest.json"
    manifest.write_bytes(b'{"complete":true}')
    action_id, job_id = str(uuid.uuid4()), str(uuid.uuid4())
    selection = {
        "finalize_action_id": action_id,
        "source_path": str(source),
        "worker_scope": {"project_root": str(tmp_path / "worker")},
        "verifier_local_path": str(tmp_path / "worker" / action_id / "selected.zprj"),
        "selected_project_sha256": sha256_file(source),
        "project_manifest_ref": str(manifest),
        "project_manifest_sha256": sha256_file(manifest),
    }
    grant = {"job_id": job_id, "exact_scope": "fixture-journal-only"}
    operation = prepare_reopen_intent(session, selection, grant)
    assert source.read_bytes() == b"sealed project fixture bytes"
    with pytest.raises(EvidenceRejected, match="INTENT_CHANGED"):
        consume_reopen_intent(
            db,
            action_id=action_id,
            job_id=job_id,
            grant_sha256=digest(grant),
            operation={**operation, "args": [str(source)]},
        )
    consume_reopen_intent(
        db, action_id=action_id, job_id=job_id, grant_sha256=digest(grant), operation=operation
    )
    with pytest.raises(EvidenceRejected, match="OBSERVE_ONLY"):
        consume_reopen_intent(
            db, action_id=action_id, job_id=job_id, grant_sha256=digest(grant), operation=operation
        )
    with db.transaction() as connection:
        connection.execute(
            "UPDATE generated_selected_reopens SET state='unknown' WHERE action_id=?", (action_id,)
        )
    with pytest.raises(EvidenceRejected, match="OBSERVE_ONLY"):
        prepare_reopen_intent(session, selection, grant)
    with pytest.raises(EvidenceRejected, match="OBSERVE_ONLY"):
        consume_reopen_intent(
            db, action_id=action_id, job_id=job_id, grant_sha256=digest(grant), operation=operation
        )


def test_known_terminal_source_gap_projects_failure_not_success():
    # Pure projection boundary; authentication is the caller's separate real
    # journal/counter path. These inputs do not claim a native receipt was run.
    from marvd_mcp.broker.generated_finalizer import _source_unavailable_evidence

    action = SimpleNamespace(
        arguments_json=canonical_bytes(
            {"worker_id": "worker", "candidate_id": "candidate", "project_sha256": "a" * 64}
        )
    )
    source = {
        "terminal_ref": "native-parent:fixture:authenticated-terminal",
        "result": {
            "status": "precondition_failed",
            "effect_state": "none",
            "reason_code": "GENERATED_FINALIZER_SEMANTIC_SOURCE_UNAVAILABLE",
        },
    }
    failure = _source_unavailable_evidence(action, source)
    assert failure.outcome == "source_unavailable" and failure.worker_id == "worker"
    assert (
        failure.selected_candidate_id == "candidate" and failure.selected_project_sha256 == "a" * 64
    )
    assert failure.terminal_settlement_ref == source["terminal_ref"]
    assert not failure.final_garment_quality_passed and not failure.final_output_quality_passed
    assert not failure.delivery_manifests and not failure.consumer_comparison_refs
    assert not failure.generated_semantics_receipt_ref and not failure.final_quality_manifest_ref
    assert not failure.reopened_project_receipt_ref
    source["result"].update(status="unverified", effect_state="applied")
    with pytest.raises(EvidenceRejected):
        _source_unavailable_evidence(action, source)
    source["reopened_project_receipt_ref"] = "generated-selected-reopen:real-journal-ref"
    assert (
        _source_unavailable_evidence(action, source).reopened_project_receipt_ref
        == source["reopened_project_receipt_ref"]
    )
    for status, effect in (
        ("unknown_outcome", "unknown"),
        ("unverified", "partial"),
        ("precondition_failed", "unknown"),
    ):
        source["result"].update(status=status, effect_state=effect)
        with pytest.raises(EvidenceRejected):
            _source_unavailable_evidence(action, source)


def test_frozen_delivery_and_external_unknown_preserve_originals(tmp_path):
    """Real signed host journal/file boundary, no native/semantic qualification."""
    from copy import deepcopy

    from marvd_mcp.broker.generated_finalizer import _parent_table
    from marvd_mcp.garment_specs import GarmentOutputProfile
    from marvd_mcp.generated_delivery_completion import (
        GeneratedDeliveryUnknown,
        _consumer,
        _exclusive_manifest,
        prepare_outputs,
        validate_output_plan,
    )
    from marvd_mcp.output_quality import CORE_METRICS, METRIC_UNITS
    from marvd_mcp.presets.export_profiles import (
        EXPORT_FIELD_TYPES,
        ReviewedExportBinding,
        profile_from_mapping,
    )
    from marvd_mcp.security import sign_mapping, verify_mapping
    from marvd_mcp.shared.codec import loads

    # These installed declarations deliberately say fixture-only. They qualify
    # the compiler/journal contract, never the physical MD runtime.
    options = {
        key: False if kind == "bool" else 0 if kind == "int" else 1.0
        for key, kind in EXPORT_FIELD_TYPES.items()
    }
    options.update(bExportGarment=True, bThin=True, scale=1.0, axisX=0, axisY=1, axisZ=2)
    expectation = {
        "reference_length_m": 1.0,
        "length_tolerance_m": 0.001,
        "basis_vectors": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        "axis_tolerance_degrees": 0.001,
    }
    profile = profile_from_mapping(
        {
            "id": "fixture-obj",
            "format": "obj",
            "coordinates": {
                "unit": "mm",
                "meters_per_unit": 0.001,
                "scale": 1.0,
                "axes": ["X", "Y", "Z"],
                "native_axes": [0, 1, 2],
                "invert": [False] * 3,
                "evidence_id": "fixture-only-coordinate-declaration",
            },
            "options": options,
            "required_level": "consumer",
            "require_uv": False,
            "require_materials": False,
            "material_scope": "current_colorway",
            "expected_files": ["cloth.obj"],
            "consumer_id": "fixture-reader",
            "consumer_expectation": expectation,
        }
    )
    binding = ReviewedExportBinding(
        approval_id="fixture-only",
        runtime_fingerprint="a" * 64,
        coordinate_evidence_id=profile.coordinates.evidence_id,
        option_fields={"ImportExportOption": EXPORT_FIELD_TYPES},
    )
    output = GarmentOutputProfile.model_validate(
        {
            "id": "fixture-output",
            "editable_project": True,
            "formats": ["obj"],
            "consumer_id": "fixture-reader",
            "require_consumer": True,
            "retopology": False,
            "skinned": False,
            "mesh_quality": {
                "id": "explicit-fixture",
                "metrics": {
                    name: {"unit": METRIC_UNITS[name], "min": 0, "max": 1000, "required": True}
                    for name in CORE_METRICS
                },
            },
        }
    )
    selection = {
        "finalize_action_id": str(uuid.uuid4()),
        "selected_project_sha256": "b" * 64,
        "worker_scope_sha256": "c" * 64,
        "output_profile_sha256": digest(output.model_dump(mode="json")),
        "quality_profile_sha256": "d" * 64,
        "worker_scope": {"output_roots": [str(tmp_path)]},
        "requested_formats": ["obj"],
        "require_consumer": True,
        "consumer_id": "fixture-reader",
    }
    native = {
        "api.export_api.ExportOBJW": {
            "effects": ["filesystem_write"],
            "runtime_fingerprint": "a" * 64,
            "signature": "ExportOBJW(arg0: str, arg1: ImportExportOption) -> list[str]",
        }
    }
    prepared = prepare_outputs(
        selection,
        output,
        profiles={"obj": profile},
        bindings={"obj": binding},
        native_bindings=native,
        runtime_fingerprint="a" * 64,
        output_root=tmp_path,
    )
    plan = validate_output_plan(
        prepared.plan_json,
        digest(prepared.plan()),
        selection,
        native_bindings=native,
        runtime_fingerprint="a" * 64,
    )
    changed = deepcopy(plan)
    changed["exports"]["obj"]["operation"]["args"][0] = str(tmp_path / "escape.obj")
    with pytest.raises(EvidenceRejected, match="PATH_CHANGED"):
        validate_output_plan(
            canonical_bytes(changed).decode(),
            digest(changed),
            selection,
            native_bindings=native,
            runtime_fingerprint="a" * 64,
        )
    manifest = tmp_path / "manifest.json"
    _exclusive_manifest(manifest, {"actual": "retained original"})
    before = manifest.stat().st_mtime_ns
    _exclusive_manifest(manifest, {"actual": "retained original"}, read_only=True)
    _exclusive_manifest(manifest, {"actual": "retained original"})
    assert manifest.stat().st_mtime_ns == before
    with pytest.raises(EvidenceRejected, match="MANIFEST_BYTES_CHANGED"):
        _exclusive_manifest(manifest, {"actual": "different"})

    database = StateDatabase(tmp_path / "state.sqlite3", clock=time.time)
    _parent_table(database)
    secret = b"fixture-generated-parent-secret"
    job_id = str(uuid.uuid4())
    grant = {"job_id": job_id, "generated_output_plan": plan}
    payload = {
        "job_id": job_id,
        "grant_sha256": digest(grant),
        "selection": selection,
        "state": "running",
        "delivery": {"outputs": {"obj": {"state": "entering"}}},
    }
    with database.transaction() as db:
        db.execute(
            "INSERT INTO generated_finalizer_parents VALUES(?,?,'running',?,?)",
            (job_id, digest(selection), canonical_bytes(payload), sign_mapping(payload, secret)),
        )
    session = SimpleNamespace(bridge=SimpleNamespace(database=database, secret=secret))
    primary = __import__("pathlib").Path(plan["exports"]["obj"]["operation"]["args"][0])
    primary.parent.mkdir()
    primary.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
    entered = []

    def callback(path, context):
        entered.append(str(path))
        raise TimeoutError("external response missing")

    consume = _consumer(
        session, grant, "obj", callback, SimpleNamespace(_require_active=lambda: None)
    )
    with pytest.raises(GeneratedDeliveryUnknown):
        consume(primary, {"consumer_expectation": expectation})
    with pytest.raises(EvidenceRejected, match="OBSERVE_ONLY"):
        consume(primary, {"consumer_expectation": expectation})
    with database.connection() as db:
        row = db.execute(
            "SELECT * FROM generated_finalizer_parents WHERE job_id=?", (job_id,)
        ).fetchone()
    retained = loads(bytes(row["payload_json"]))
    assert verify_mapping({**retained, "signature": row["signature"]}, secret)
    assert retained["delivery"]["outputs"]["obj"]["consumer"]["state"] == "unknown"
    assert entered == [str(primary)]

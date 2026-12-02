"""Inspect the authored frame coverage of a historical, signed ordinary garment export."""

from pathlib import Path

from .adapters.animation import compile_animation_range, inspect_sample_schedule
from .artifacts.usd_cache import read_usd_cache
from .broker.store import JobStore
from .current_animation import _mesh_paths
from .ordinary_artifacts import OrdinaryArtifactAuthority, _require
from .shared.codec import loads
from .shared.protocol import strict_uuid


def inspect_ordinary_animation_cache(context, request_id, start_frame, end_frame, fps):
    _require(
        context.mode == "windows_legacy" and context.bridge is None,
        "ORDINARY_ANIMATION_CACHE_RUNTIME_REQUIRED",
    )
    strict_uuid(request_id)
    plan = compile_animation_range(start_frame, end_frame, fps=fps)
    store = JobStore()
    authority = OrdinaryArtifactAuthority(store, context.state_root)
    with store.connect() as db:
        row = db.execute(
            "SELECT envelope_json,attempt_id FROM authoring_dispatches WHERE request_id=?",
            (request_id,),
        ).fetchone()
    _require(row is not None, "ORDINARY_ARTIFACT_DISPATCH_NOT_FOUND")
    envelope = loads(row["envelope_json"])
    operation = envelope["operation"]
    attempt = store.inspect_attempt(row["attempt_id"])
    scope = {
        **attempt["context"]["document_identity"],
        "document_epoch": attempt["context"]["document_epoch"],
        "runtime_key": attempt["context"]["capability_key"],
    }
    proof = authority.authenticate(request_id, expected_operation=operation, expected_scope=scope)
    args = operation["args"]
    _require(
        operation["function"] == "ExportUSDW" and len(args) == 3,
        "ORDINARY_ANIMATION_USD_EXPORT_REQUIRED",
    )
    options, usd = args[1:]
    _require(
        options.get("$type") == "ImportExportOption" and usd.get("$type") == "ExportUSDOption",
        "ORDINARY_ANIMATION_USD_OPTIONS_REQUIRED",
    )
    flags, roles = options["fields"], usd["fields"]
    _require(
        flags.get("bCreateClothCacheAnimation") is True
        and flags.get("bExportGarment") is True
        and flags.get("bExportAvatar") is False
        and roles.get("m_bAssignGarment") is True
        and roles.get("m_bAssignAvatar") is False
        and roles.get("m_bAssignSceneNProp") is False
        and roles.get("m_bExportSimulationData") is False
        and roles.get("m_garmentPrimPath") == "/Garment",
        "ORDINARY_GARMENT_ONLY_ANIMATION_CACHE_REQUIRED",
    )
    path = Path(proof["artifact"]["path"])
    meshes = _mesh_paths(path)
    _require(
        all(mesh.startswith("/Garment/") for mesh in meshes),
        "ORDINARY_ANIMATION_GARMENT_MESH_SCOPE_MISMATCH",
    )
    value = read_usd_cache(path, mesh_paths=meshes, allow_local_material_connections=True)
    _require(
        value["metadata"]["stage_metadata"]["timeCodesPerSecond"]
        == plan["fps_numerator"] / plan["fps_denominator"],
        "USD_CACHE_OBSERVED_TIMEBASE_MISMATCH",
    )
    _require(
        all(mesh["distinct_point_samples"] >= 2 for mesh in value["motion"].values()),
        "USD_CACHE_ANIMATION_STATIC",
    )
    coverage = inspect_sample_schedule(plan, value["time_samples_seconds"], allow_partial=True)
    _require(
        value["cache_sha256"] == proof["artifact"]["sha256"]
        and authority.authenticate(request_id, expected_operation=operation, expected_scope=scope)
        == proof,
        "ORDINARY_ANIMATION_CACHE_CHANGED",
    )
    return {
        "status": "ok" if coverage["complete"] else "partial",
        "coverage": coverage,
        "expected_range": [start_frame, end_frame],
        "authored_frame_codes": value["authored_time_codes"],
        "time_codes_per_second": value["metadata"]["stage_metadata"]["timeCodesPerSecond"],
        "mesh_motion": value["motion"],
        "artifact": proof["artifact"],
        "source_receipts": proof["source_receipts"],
        "export_scope": scope,
        "scope": "authored_garment_geometry_from_historical_approved_export",
    }

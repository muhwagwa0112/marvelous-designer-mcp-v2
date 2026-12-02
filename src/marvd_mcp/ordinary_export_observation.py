"""Observe an already returned ordinary export; never launch another export."""

from copy import deepcopy
from pathlib import Path

from .adapters.export import compile_export_options, export_operation
from .artifacts.mesh_observation import read_obj_geometry
from .ordinary_artifacts import OrdinaryArtifactAuthority, _require
from .presets.export_profiles import ExportProfile, ReviewedExportBinding
from .shared.codec import digest
from .simulation_geometry import REMAINING, ExportGeometrySample, _geometry_evidence_digest


class OrdinaryObjExportObserver:
    """Separate ordinary receipt authority, with installed profile/option binding.

    This is a historical export observation in its approved document epoch. It
    establishes neither the current live scene nor physical coordinate units,
    temporal vertex identity, fit, collision clearance or delivery readiness.
    """

    def __init__(self, authority, profile, binding, *, runtime_fingerprint):
        _require(
            type(authority) is OrdinaryArtifactAuthority, "ORDINARY_ARTIFACT_AUTHORITY_REQUIRED"
        )
        _require(
            isinstance(profile, ExportProfile)
            and isinstance(binding, ReviewedExportBinding)
            and profile.format == "obj"
            and profile.required_level != "presence",
            "ORDINARY_STRUCTURED_OBJ_PROFILE_REQUIRED",
        )
        garment, avatar = (
            profile.options.get("bExportGarment"),
            profile.options.get("bExportAvatar"),
        )
        _require(
            type(garment) is bool and type(avatar) is bool and garment != avatar,
            "ORDINARY_EXPORT_SINGLE_ROLE_REQUIRED",
        )
        self.authority, self.profile, self.binding = authority, profile, binding
        self.runtime_key = runtime_fingerprint
        self.options = compile_export_options(
            profile, binding, runtime_fingerprint=runtime_fingerprint
        )
        self.target_kind = "garment" if garment else "avatar"
        self.records = []

    def observe(self, request_id, *, expected_scope):
        _require(
            expected_scope.get("runtime_key") == self.runtime_key,
            "ORDINARY_EXPORT_PROFILE_RUNTIME_SCOPE_MISMATCH",
        )
        # Find only the persisted exact path; no caller path/receipt is adopted.
        with self.authority.store.connect() as db:
            row = db.execute(
                "SELECT envelope_json FROM authoring_dispatches WHERE request_id=?", (request_id,)
            ).fetchone()
        _require(row is not None, "ORDINARY_ARTIFACT_DISPATCH_NOT_FOUND")
        from .shared.codec import loads

        operation = loads(row["envelope_json"])["operation"]
        _require(
            type(operation.get("args")) is list
            and operation["args"]
            and type(operation["args"][0]) is str,
            "ORDINARY_EXPORT_PATH_UNAVAILABLE",
        )
        expected = export_operation(self.profile, Path(operation["args"][0]), self.options)
        # Preserve the exact approved remaining allowance; it is dispatcher
        # control metadata, not an option passed to the native exporter.
        if "_native_call_budget" in operation.get("kwargs", {}):
            allowance = operation["kwargs"]["_native_call_budget"]
            _require(type(allowance) is int and allowance >= 0, "NATIVE_CALL_BUDGET_INVALID")
            expected["kwargs"]["_native_call_budget"] = allowance
        proof = self.authority.authenticate(
            request_id, expected_operation=expected, expected_scope=expected_scope
        )
        mesh = read_obj_geometry(
            Path(proof["artifact"]["path"]),
            limits=self.authority.limits,
            require_uv=self.profile.require_uv,
        )
        _require(
            mesh["artifact"] == proof["artifact"], "ORDINARY_ARTIFACT_CHANGED_DURING_GEOMETRY_READ"
        )
        # Reauthenticate after parsing; a file/receipt/journal edit invalidates
        # observation instead of causing another native call.
        again = self.authority.authenticate(
            request_id, expected_operation=expected, expected_scope=expected_scope
        )
        _require(again == proof, "ORDINARY_ARTIFACT_OBSERVATION_CHANGED")
        evidence = {
            "scope": proof["scope"],
            "scope_kind": "historical_approved_export",
            "simulation_request": None,
            "export_request": proof["source_receipts"][0],
            "receipt_protocol": proof["protocol"],
            "evidence_origin": "md_native",
            "mesh": mesh,
            "target_kind": self.target_kind,
            "export_options_sha256": digest(self.options),
            "remaining": list(REMAINING),
            "physical_units_verified": False,
            "physical_vertex_identity_verified": False,
            "collisions_clear": None,
            "settled": None,
            "current_scene_verified": False,
        }
        evidence["evidence_id"] = _geometry_evidence_digest(evidence, self.authority.limits)
        self.records.append(deepcopy(evidence))
        return ExportGeometrySample(self, None, evidence)

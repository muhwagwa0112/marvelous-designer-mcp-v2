"""Session-owned OBJ export observations, deliberately below physical settling.

Uses installed export profiles and the installed version's signed queue. Never accepts
caller-authored files/receipts, guesses units, or treats OBJ indices as identities.
"""

import hashlib
import json
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from .adapters.export import compile_export_options
from .artifacts.mesh_observation import read_obj_geometry
from .artifacts.paths import InspectionLimits, checked_path, file_record
from .garment_sample_identity import correspondence_identity, document_identity, new_artifact_sample
from .ipc_v3 import QueuePaths
from .ipc_v4 import CommandPaths
from .presets.export_profiles import ExportError, ReviewedExportBinding, profile_from_mapping
from .scene.snapshots import snapshot_hash
from .shared.codec import digest
from .shared.command_v4 import parse_command, read_command, validate_receipt_v4
from .shared.protocol import validate_receipt

_DEFAULT_LIMITS = InspectionLimits()

REMAINING = (
    "EXPORT_PHYSICAL_UNITS_AXES_UNQUALIFIED",
    "EXPORT_PHYSICAL_VERTEX_CORRESPONDENCE_UNQUALIFIED",
    "COLLISION_OBSERVER_UNAVAILABLE",
    "CONTINUITY_NOT_ESTABLISHED_BY_EXPORT",
)


def require(condition, reason):
    if not condition:
        raise ExportError(reason)


def _geometry_evidence_digest(value, limits):
    """Hash inspected artifact data without imposing the smaller command budget.

    Encoding remains identical to canonical_bytes. Mesh parsing already bounds
    records/scalars; bound the expanded evidence bytes as well. Wire command and
    receipt validation continue to use the unchanged shared codec limits.
    """
    checksum = hashlib.sha256()
    size = 0
    encoder = json.JSONEncoder(
        ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False
    )
    for piece in encoder.iterencode(value):
        raw = piece.encode('utf-8')
        size += len(raw)
        require(size <= limits.max_total_bytes, 'SIMULATION_GEOMETRY_EVIDENCE_LIMIT')
        checksum.update(raw)
    return checksum.hexdigest()


@dataclass(frozen=True)
class ExportGeometrySample:
    source: object
    request_id: str | None
    evidence: dict

    def physical_geometry(self):
        # CoordinateMapping records reviewed export choices, not measured export
        # units. Existing 2D pattern calibration does not qualify 3D OBJ coordinates.
        raise ExportError(REMAINING[0])


class NativeObjGeometryObserver:
    """Callable owned by one session; export callable comes from domain_runtime.

    Returns raw complete geometry even without physical calibration. It cannot
    produce GeometryObservation until units AND correspondence have a validated
    production contract. No caller-provided verified flag is supported.
    """

    def __init__(
        self,
        session,
        export,
        *,
        profile_config,
        limits=_DEFAULT_LIMITS,
        target_kind="garment",
        calibration_reference=None,
    ):
        self.session, self.export, self.limits = session, export, limits
        require(
            target_kind in {"garment", "avatar", "joint"}, "SIMULATION_GEOMETRY_TARGET_KIND_INVALID"
        )
        self.target_kind, self.calibration_reference = target_kind, calibration_reference
        self.calibration = None
        self.config = deepcopy(profile_config)
        self.profile = profile_from_mapping(self.config["profile"])
        require(
            self.profile.format == "obj" and self.profile.required_level != "presence",
            "SIMULATION_GEOMETRY_STRUCTURED_OBJ_REQUIRED",
        )
        require(
            self.profile.options.get("bExportGarment") is (target_kind in {"garment", "joint"})
            and self.profile.options.get("bExportAvatar") is (target_kind in {"avatar", "joint"}),
            "SIMULATION_GEOMETRY_GARMENT_SCOPE_REQUIRED",
        )
        values = dict(self.config["binding"])
        for key in ("inactive_fields", "unavailable_fields"):
            values[key] = frozenset(values.get(key, []))
        self.options = compile_export_options(
            self.profile,
            ReviewedExportBinding(**values),
            runtime_fingerprint=values["runtime_fingerprint"],
        )
        self.records = []

    def _scope(self):
        s = self.session
        observed = s.inspect()
        require(observed.source is s, "SIMULATION_GEOMETRY_SNAPSHOT_SOURCE_MISMATCH")
        return {
            "session_id": s.bridge.session_id,
            "document_id": s.document_id,
            "document_generation": s.document_generation,
            "instance": s.instance.to_dict(),
            "snapshot_sha256": snapshot_hash(observed.value),
            "runtime_fingerprint": observed.value["runtime_fingerprint"],
            "document_instance": document_identity(s),
            "correspondence_generation": correspondence_identity(
                s, topology_epoch=observed.value.get("topology_epoch")
            ),
        }

    def _authenticated(self, request_id, capability, scope):
        s = self.session
        if getattr(s.bridge, 'profile_version', 4) == 3:
            return self._authenticated_v3(request_id, capability, scope)
        paths = CommandPaths(s.bridge.root / "queue", s.instance)
        receipt_path = checked_path(paths.file("receipts", request_id), (s.bridge.root,))
        try:
            command_path = checked_path(paths.file("commands", request_id), (s.bridge.root,))
            command_file = file_record(command_path, self.limits)
            command = parse_command(
                read_command(command_path),
                s.bridge.secret,
                instance=s.instance,
                authority_root=str(s.bridge.verify_authority_root()),
                authorize_entry=False,
                accepted_versions=(4,),
            )
        except FileNotFoundError:
            # The kernel retires the delivery file on a later queue scan. Only a
            # receipted, nonconflicting journal entry can replace that file.
            command = s._native_budget_observer()._parse_published(request_id)
            command_file = {
                'stored': 'execution_journal',
                'request_id': request_id,
                'command_sha256': command.command_sha256,
            }
        receipt = validate_receipt_v4(
            read_command(receipt_path),
            command,
            secret=s.bridge.secret,
            physical_instance_key=s.instance.key,
            plugin_nonce=s.instance.plugin_session_nonce,
        )
        view = command.request_view
        binding = s.bridge.bindings[capability]
        job = s.bridge.job_context or {}
        require(
            view["operation"]["capability_id"] == capability
            and view["session_id"] == scope["session_id"]
            and view["document_id"] == scope["document_id"]
            and receipt["document_generation"] == scope["document_generation"]
            and receipt["job_id"] == job.get("job_id")
            and receipt["broker_id"] == job.get("broker_instance_id")
            and receipt["epoch"] == job.get("broker_epoch")
            and view["config_sha256"] == s.bridge.config_sha256
            and view["contract_sha256"] == binding["contract_sha256"]
            and binding["runtime_fingerprint"] == scope["runtime_fingerprint"],
            "SIMULATION_GEOMETRY_RECEIPT_SCOPE_MISMATCH",
        )
        require(
            receipt["native_entry_state"] == "returned"
            and receipt["return_kind"] == "synchronous"
            and receipt["api_outcome"] == "success"
            and receipt["postcondition_state"] == "passed"
            and receipt["effect_state"]
            == ("none" if capability == "api.utility_api.GetClothPositions" else "applied")
            and receipt["operation_result"].get("native_started") is True,
            "SIMULATION_GEOMETRY_NATIVE_OUTCOME_UNCONFIRMED",
        )
        return (
            command,
            receipt,
            {
                "request_id": request_id,
                "command": command_file,
                "receipt": file_record(receipt_path, self.limits),
                "receipt_hash": digest(receipt),
                "command_sha256": command.command_sha256,
            },
        )

    def _authenticated_v3(self, request_id, capability, scope):
        s = self.session
        paths = QueuePaths(s.bridge.root / 'queue', s.instance)
        command_path = checked_path(paths.file('processing', request_id), (s.bridge.root,))
        receipt_path = checked_path(paths.file('responses', request_id), (s.bridge.root,))
        request = read_command(command_path)
        command = parse_command(
            request,
            s.bridge.secret,
            instance=s.instance,
            authorize_entry=False,
            accepted_versions=(3,),
        )
        receipt = validate_receipt(read_command(receipt_path), request, s.bridge.secret)
        binding = s.bridge.bindings[capability]
        operation = request['operation']
        require(
            operation['capability_id'] == capability
            and all(
                operation.get(key) == binding.get(key)
                for key in ('kind', 'module', 'function', 'workflow')
            )
            and request['session_id'] == scope['session_id']
            and request['document_id'] == receipt['document_id'] == scope['document_id']
            and request['instance'] == scope['instance']
            and request['config_sha256'] == s.bridge.config_sha256
            and request['contract_sha256'] == binding['contract_sha256']
            and binding['runtime_fingerprint'] == scope['runtime_fingerprint']
            and s.document_generation == scope['document_generation'],
            'SIMULATION_GEOMETRY_RECEIPT_SCOPE_MISMATCH',
        )
        result = receipt['operation_result']
        require(
            result.get('api_outcome') == 'success'
            and result.get('postcondition_state') == 'passed'
            and result.get('native_started') is True
            and result.get('effect_state')
            == ('none' if capability == 'api.utility_api.GetClothPositions' else 'applied'),
            'SIMULATION_GEOMETRY_NATIVE_OUTCOME_UNCONFIRMED',
        )
        return (
            command,
            receipt,
            {
                'request_id': request_id,
                'protocol_version': 3,
                'command': file_record(command_path, self.limits),
                'receipt': file_record(receipt_path, self.limits),
                'receipt_hash': digest(receipt),
                'command_sha256': command.command_sha256,
                'document_generation_scope': 'managed_snapshots_not_signed_v4_generation',
            },
        )

    def calibrate(self, reference):
        """Acquire two exports under one writer; no caller-supplied calibration data.

        The reference is another installed-profile observer for the SAME session
        and garment/avatar scope. It is not a reference meter or physical ID source.
        """
        from .export_geometry_calibration import compare_export_frames

        require(
            isinstance(reference, NativeObjGeometryObserver)
            and reference is not self
            and reference.session is self.session
            and reference.target_kind == self.target_kind,
            "EXPORT_CALIBRATION_SESSION_OR_TARGET_MISMATCH",
        )
        with self.session.writer():
            try:
                before = reference._sample(None)
            finally:
                self.records.extend(deepcopy(reference.records[-1:]))
            after = self._sample(None)
            require(
                before.evidence["scope"] == after.evidence["scope"],
                "EXPORT_CALIBRATION_SCENE_CHANGED",
            )
            # Reauthenticate the first signed acquisition after the second export,
            # so edits to its bytes during acquisition cannot become calibration.
            for owner, sample in ((reference, before), (self, after)):
                evidence = sample.evidence
                _, receipt, _ = owner._authenticated(
                    evidence["export_request"]["request_id"],
                    "api.export_api.ExportOBJW",
                    evidence["scope"],
                )
                mesh = evidence["mesh"]
                path = Path(mesh["artifact"]["path"])
                require(
                    read_obj_geometry(
                        path, limits=owner.limits, require_uv=owner.profile.require_uv
                    )
                    == mesh
                    and digest(receipt) == evidence["export_request"]["receipt_hash"],
                    "EXPORT_CALIBRATION_ACQUISITION_CHANGED",
                )
            measured = compare_export_frames(
                before.evidence["mesh"],
                after.evidence["mesh"],
                reference.options[0]["fields"],
                self.options[0]["fields"],
            )
            self.calibration = {
                **measured,
                "scope": after.evidence["scope"],
                "target_kind": self.target_kind,
                "reference": before.evidence["export_request"],
                "target": after.evidence["export_request"],
                "reference_artifact": before.evidence["mesh"]["artifact"],
                "target_artifact": after.evidence["mesh"]["artifact"],
                "reference_profile_sha256": digest(reference.config),
                "target_profile_sha256": digest(self.config),
                "evidence_origin": after.evidence["evidence_origin"],
                "loaded_avatar_pose_verified": False,
                "remaining": [*REMAINING, "AVATAR_LOADED_POSE_IDENTITY_UNOBSERVED"],
                "native_xyz_reference_scope": (
                    "relative export calibration does not consume native XYZ; "
                    "acquire_cloth_obj_pair separately authenticates full reads"
                ),
            }
            self.calibration["evidence_id"] = _geometry_evidence_digest(
                self.calibration, self.limits
            )
            return after

    def __call__(self, request_id):
        if self.calibration_reference is not None and self.calibration is None:
            require(request_id is None, "EXPORT_CALIBRATION_BASELINE_REQUIRED")
            return self.calibrate(self.calibration_reference)
        return self._sample(request_id)

    def _sample(self, request_id):
        s = self.session
        with s.writer():
            require(len(self.records) < 16, "SIMULATION_GEOMETRY_SAMPLE_LIMIT")
            scope = self._scope()
            require(
                self.config["binding"]["runtime_fingerprint"] == scope["runtime_fingerprint"],
                "SIMULATION_GEOMETRY_PROFILE_SCOPE_MISMATCH",
            )
            simulation_ref = None
            if request_id is not None:
                _, _, simulation_ref = self._authenticated(
                    request_id, "api.utility_api.Simulate", scope
                )
            exported = self.export({})
            # Retain failures, including unknown native outcomes; never re-export.
            self.records.append({"request_id": request_id, "export": exported})
            require(
                exported.get("complete") is True,
                exported.get("reason_code") or "SIMULATION_GEOMETRY_EXPORT_FAILED",
            )
            result = exported["native_result"]
            command, receipt, export_ref = self._authenticated(
                result["request_id"], "api.export_api.ExportOBJW", scope
            )
            if getattr(s.bridge, 'profile_version', 4) == 3:
                require(
                    all(
                        result.get(key) == receipt['operation_result'].get(key)
                        for key in (
                            'api_outcome',
                            'postcondition_state',
                            'effect_state',
                            'native_started',
                            'result',
                            'artifacts',
                            'reason_code',
                        )
                    ),
                    'SIMULATION_GEOMETRY_RECEIPT_HASH_MISMATCH',
                )
            else:
                require(
                    (result.get("receipt_ref") or {}).get("receipt_hash") == digest(receipt),
                    "SIMULATION_GEOMETRY_RECEIPT_HASH_MISMATCH",
                )
            root = checked_path(
                Path(exported["staging_path"]),
                tuple(Path(r).resolve() for r in s.bridge.output_roots),
            )
            path = checked_path(root / self.profile.expected_files[0], (root,))
            require(
                path.suffix.lower() == ".obj"
                and Path(command.request_view["operation"]["args"][0]) == path,
                "SIMULATION_GEOMETRY_EXPORT_PATH_MISMATCH",
            )
            require(
                list(command.request_view["operation"]["args"])[1:] == self.options,
                "SIMULATION_GEOMETRY_EXPORT_OPTIONS_MISMATCH",
            )
            artifacts = (
                receipt['operation_result']['artifacts']
                if command.wire_version == 3
                else receipt['artifacts']
            )
            signed = [a for a in artifacts if Path(a["path"]) == path]
            verified = [a for a in exported["verification"]["files"] if Path(a["path"]) == path]
            require(
                len(signed) == len(verified) == 1 and signed[0].get("sha256"),
                "SIMULATION_GEOMETRY_SIGNED_ARTIFACT_REQUIRED",
            )
            mesh = read_obj_geometry(path, limits=self.limits, require_uv=self.profile.require_uv)
            require(
                mesh["artifact"]["sha256"] == signed[0]["sha256"] == verified[0]["sha256"]
                and mesh["artifact"]["bytes"] == verified[0]["bytes"],
                "SIMULATION_GEOMETRY_ARTIFACT_HASH_MISMATCH",
            )
            require(self._scope() == scope, "SIMULATION_GEOMETRY_DOCUMENT_CHANGED")
            sample_identity = new_artifact_sample(
                document_instance=scope["document_instance"],
                correspondence_generation=scope["correspondence_generation"],
                export_request=export_ref,
                operation_sha256=digest(command.request_view["operation"]),
                artifact=mesh["artifact"],
                profile_sha256=digest(self.config),
                target_binding={
                    "scope": "signed_export_options",
                    "target_kind": self.target_kind,
                    "export_options_sha256": digest(self.options),
                    "native_selection_verified": False,
                },
            )
            evidence = {
                "scope": scope,
                "simulation_request": simulation_ref,
                "export_request": export_ref,
                "evidence_origin": receipt["operation_result"].get("evidence_origin"),
                "mesh": mesh,
                "target_kind": self.target_kind,
                "declared_coordinates": self.config["profile"]["coordinates"],
                "export_profile_sha256": digest(self.config),
                "remaining": list(REMAINING),
                "physical_units_verified": False,
                "physical_vertex_identity_verified": False,
                "collisions_clear": None,
                "settled": None,
                "sample_identity": sample_identity,
            }
            evidence["evidence_id"] = _geometry_evidence_digest(evidence, self.limits)
            self.records[-1]["geometry"] = evidence
            return ExportGeometrySample(s, request_id, evidence)

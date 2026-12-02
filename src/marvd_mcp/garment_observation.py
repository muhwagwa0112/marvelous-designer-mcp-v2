"""Parent-owned acquisition and explicit selection of measurement OBJ surfaces.

Installed host code supplies source-bound qualification observations, not tool
arguments. Export option declarations alone do not establish units, unwelding,
native target identity or a face-to-pattern mapping. No current MD build is
implicitly qualified here. Missing qualification refuses before either export.
"""

from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

from .adapters.export import compile_export_options
from .artifacts.mesh_observation import read_obj_geometry
from .artifacts.paths import InspectionLimits, checked_path, file_record
from .garment_quality import canonical_vertices, evaluate, topology_digest
from .presets.export_profiles import ExportError, ReviewedExportBinding, profile_from_mapping
from .scene.snapshots import ObservedSnapshot, snapshot_hash
from .shared.codec import canonical_bytes, digest, loads
from .shared.protocol import ProtocolError
from .simulation_geometry import NativeObjGeometryObserver, _geometry_evidence_digest
from .workflows.export import ExportRunner
from .workflows.recipes import StageExecutionContext

DEFAULT_INSPECTION_LIMITS = InspectionLimits()


def _require(condition, reason):
    if not condition:
        raise ExportError(reason)


def _receipts(value):
    return type(value) is list and bool(value) and all(type(row) is dict and row for row in value)


def _canonical_provenance(source):
    return {
        "units": "mm",
        "axis_transform": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        "basis": "right_handed_x_right_y_forward_z_up",
        "method": "qualified_export_transform_already_applied",
        "source_coordinate_provenance": deepcopy(source),
    }


class _BorrowedSession:
    """Adapt the existing writer and journal without acquiring either again."""

    def __init__(self, session, context, phase_key):
        self.original, self.context, self.phase_key = session, context, phase_key
        self.role = None

    def __getattr__(self, name):
        return getattr(self.original, name)

    @contextmanager
    def writer(self):
        self.context.require(self.original)
        yield self.context.writer_lease
        self.context.require(self.original)

    def inspect(self):
        self.context.require(self.original)
        observed = self.original.inspect()
        _require(
            isinstance(observed, ObservedSnapshot) and observed.source is self.original,
            "MEASUREMENT_LIVE_SNAPSHOT_REQUIRED",
        )
        return ObservedSnapshot(deepcopy(observed.value), self)

    def call(self, operation, **options):
        self.context.require(self.original)
        return self.context.stages.call(
            ("garment_measurement", self.phase_key, self.role), operation, **options
        )


class GarmentMeasurementObserver:
    """Use installed profiles and qualified observations under one parent owner.

    ``qualification`` is an ObservedSnapshot produced by a trusted native/export
    observation adapter for this exact session. Its value has an explicit v1 or
    v2 measurement contract, exact ``scope`` and profile digests, qualified
    ``coordinates``, and ``roles`` for garment/avatar. Each role records the full
    native target catalogue, explicit selected/unselected targets, an exact mapping route and
    independent selection / unwelded validation receipts. No public payload can supply this object.

    Native exports cover the full catalogue. Separate exports support all faces
    of one observed native target or qualified exact OBJ scopes. A joint export
    requires independently qualified native scopes across both role catalogues;
    OBJ labels alone never decide garment/avatar roles.
    An installed ``qualification_observer(context)`` can renew these current
    native observations. V2 admits serialized geometry only, without fabricating
    native epochs or merging separate role exports. UV rest uses a separately
    qualified same-file face-corner source; seam relations stay independent.
    """

    def __init__(
        self,
        session,
        *,
        garment_config=None,
        avatar_config=None,
        joint_config=None,
        qualification: ObservedSnapshot | None = None,
        qualification_observer=None,
        limits: InspectionLimits = DEFAULT_INSPECTION_LIMITS,
    ):
        self.session, self.qualification, self.limits = session, qualification, limits
        _require(
            qualification_observer is None or callable(qualification_observer),
            "MEASUREMENT_INSTALLED_QUALIFICATION_SOURCE_REQUIRED",
        )
        self.qualification_observer = qualification_observer
        self.joint_config = deepcopy(joint_config)
        self.configs = (
            {"joint": self.joint_config}
            if joint_config is not None
            else {"garment": deepcopy(garment_config), "avatar": deepcopy(avatar_config)}
        )
        _require(
            all(type(config) is dict for config in self.configs.values()),
            "MEASUREMENT_EXPORT_CONFIG_REQUIRED",
        )
        self.profiles, self.bindings = {}, {}
        self.records = []
        self.rest_source = None
        self._seam_source = None
        self._admitted_observation, self._admitted_sha256 = None, None
        for role, config in self.configs.items():
            profile = profile_from_mapping(config["profile"])
            _require(
                profile.format == "obj"
                and profile.required_level != "presence"
                and profile.quality is None,
                "MEASUREMENT_STRUCTURED_OBJ_PROFILE_REQUIRED",
            )
            required = {
                "bExportGarment": role in {"garment", "joint"},
                "bExportAvatar": role in {"avatar", "joint"},
                "bThin": True,
                "bSingleObject": False,
                "bIncludeHiddenObject": True,
                "bIncludeInnerShape": False,
                "bUseInifinteSeams": False,
                "bUnifiedUVCoordinates": False,
                "bCreateUnifiedTexture": False,
            }
            _require(
                all(profile.options.get(key) is value for key, value in required.items()),
                "MEASUREMENT_THIN_UNMERGED_EXPLICIT_TARGET_PROFILE_REQUIRED",
            )
            values = deepcopy(config["binding"])
            for key in ("inactive_fields", "unavailable_fields"):
                values[key] = frozenset(values.get(key, ()))
            binding = ReviewedExportBinding(**values)
            compile_export_options(
                profile, binding, runtime_fingerprint=binding.runtime_fingerprint
            )
            self.profiles[role], self.bindings[role] = profile, binding

    def set_rest_source(self, source):
        """Attach only a concrete same-session planar or face-corner UV source."""
        from .garment_rest import GarmentPlanarRestObserver
        from .garment_uv_rest import GarmentUVRestObserver

        _require(
            type(source) in (GarmentPlanarRestObserver, GarmentUVRestObserver)
            and source.session is self.session
            and source.measurement is self,
            "MEASUREMENT_TRUSTED_REST_SOURCE_REQUIRED",
        )
        self.rest_source = source
        self._seam_source = None

    def rest_observer(self):
        if self.rest_source is None:
            return None
        from .garment_rest import GarmentPlanarRestObserver
        from .garment_uv_rest import GarmentUVRestObserver

        _require(
            type(self.rest_source) in (GarmentPlanarRestObserver, GarmentUVRestObserver)
            and self.rest_source.session is self.session
            and self.rest_source.measurement is self,
            "MEASUREMENT_TRUSTED_REST_SOURCE_REQUIRED",
        )
        return self.rest_source

    def seam_observer(self):
        """Native relation acquisition requires the concrete same-session chain source."""
        rest = self.rest_observer()
        if rest is None:
            return None
        from .garment_rest import GarmentPlanarRestObserver

        if type(rest) is not GarmentPlanarRestObserver:
            # UV material coordinates alone do not observe native seam intervals.
            return None
        from .garment_seam_observation import GarmentSeamMeasurementObserver

        source = getattr(self, "_seam_source", None)
        if source is None:
            source = GarmentSeamMeasurementObserver(self.session, self, rest)
            self._seam_source = source
        _require(
            isinstance(source, GarmentSeamMeasurementObserver)
            and source.session is self.session
            and source.measurement is self
            and source.rest_source is rest,
            "MEASUREMENT_TRUSTED_SEAM_SOURCE_REQUIRED",
        )
        return source

    def admits(self, observation):
        if observation is not self._admitted_observation or self._admitted_sha256 is None:
            return False
        try:
            return _geometry_evidence_digest(observation, self.limits) == self._admitted_sha256
        except (ExportError, ValueError, TypeError):
            return False

    def adaptive_observer(self, context, plan, *, simulation):
        """Concrete physical acquisition, separate from a budgeted runtime port."""
        from .garment_adaptive_observation import GarmentAdaptiveObservationSource

        context.require(self.session)
        key = "garment_adaptive_observation_source"
        source = context.references.get(key)
        if source is None:
            source = GarmentAdaptiveObservationSource(
                context, plan, measurement=self, simulation=simulation
            )
            context.references[key] = source
        _require(
            isinstance(source, GarmentAdaptiveObservationSource)
            and source.context is context
            and source.plan is plan
            and source.measurement is self
            and source.simulation is simulation,
            "ADAPTIVE_OBSERVATION_SOURCE_CHANGED",
        )
        return source

    def _snapshot(self, context, *, artifact_scope=False):
        context.require(self.session)
        observed = self.session.inspect()
        _require(
            isinstance(observed, ObservedSnapshot)
            and observed.source is self.session
            and observed.value.get("provenance") == "native_observation",
            "MEASUREMENT_LIVE_SNAPSHOT_REQUIRED",
        )
        value = observed.value
        _require(
            artifact_scope
            or type(value.get("document_epoch")) is int
            and value["document_epoch"] >= 0
            and type(value.get("mesh_epoch")) is int
            and value["mesh_epoch"] >= 0,
            "MEASUREMENT_NATIVE_EPOCH_OBSERVATION_REQUIRED",
        )
        _require(
            value.get("document_id") == self.session.document_id
            and canonical_bytes(value.get("instance"))
            == canonical_bytes(self.session.instance.to_dict())
            and context.identity == (digest(value["instance"]), value["document_id"]),
            "MEASUREMENT_PARENT_DOCUMENT_CHANGED",
        )
        scope = {
            "session_id": self.session.bridge.session_id,
            "document_id": value["document_id"],
            "document_generation": self.session.document_generation,
            "instance": value["instance"],
            "runtime_fingerprint": value["runtime_fingerprint"],
            "snapshot_sha256": snapshot_hash(value),
            "document_epoch": value.get("document_epoch"),
            "mesh_epoch": value.get("mesh_epoch"),
            "native_catalog_sha256": digest(
                {"patterns": value.get("patterns"), "avatars": value.get("avatars")}
            ),
        }
        if artifact_scope:
            from .garment_sample_identity import correspondence_identity, document_identity

            scope.update(
                document_instance=document_identity(self.session),
                correspondence_generation=correspondence_identity(
                    self.session, topology_epoch=value.get("topology_epoch")
                ),
            )
        return value, scope

    def _artifact_scope(self):
        return getattr(self, "_active_measurement_contract", None) == "thin_unwelded_measurement_v2"

    def current_scope(self, context):
        return (
            self._snapshot(context, artifact_scope=True)
            if self._artifact_scope()
            else self._snapshot(context)
        )

    def _preflight(self, context, expected_panels, avatar_ref):
        _require(isinstance(context, StageExecutionContext), "PARENT_STAGE_CONTEXT_REQUIRED")
        context.require(self.session)
        _require(self.session.evidence_origin == "md_native", "MEASUREMENT_NATIVE_SESSION_REQUIRED")
        qualification = self.qualification
        source = getattr(self, "qualification_observer", None)
        if source is not None:
            qualification = source(context)
        _require(
            isinstance(qualification, ObservedSnapshot) and qualification.source is self.session,
            "MEASUREMENT_COORDINATE_AND_SELECTION_QUALIFICATION_REQUIRED",
        )
        value = loads(canonical_bytes(qualification.value))
        contract = value.get("contract")
        _require(
            contract in {"thin_unwelded_measurement_v1", "thin_unwelded_measurement_v2"}
            and _receipts(value.get("validation_receipts"))
            and value.get("evidence_id"),
            "MEASUREMENT_QUALIFICATION_UNAVAILABLE",
        )
        if contract == "thin_unwelded_measurement_v2":
            _require(
                value.get("claim_scope") == "serialized_artifact_geometry"
                and value.get("live_repair_authority") is False,
                "MEASUREMENT_ARTIFACT_CLAIM_REQUIRED",
            )
        _require(
            self.joint_config is None or contract == "thin_unwelded_measurement_v2",
            "MEASUREMENT_JOINT_ARTIFACT_CONTRACT_REQUIRED",
        )
        self._active_measurement_contract = contract
        snapshot, scope = self.current_scope(context)
        _require(
            canonical_bytes(value.get("scope")) == canonical_bytes(scope),
            "MEASUREMENT_QUALIFICATION_STALE",
        )
        _require(
            value.get("profiles")
            == {role: digest(config) for role, config in self.configs.items()},
            "MEASUREMENT_QUALIFIED_PROFILE_CHANGED",
        )
        coordinates = value.get("coordinates") or {}
        _require(
            type(coordinates) is dict
            and coordinates.get("route")
            in {"independent_meter_reference_3d", "measured_native_reference_3d"}
            and coordinates.get("physical_units_verified") is True
            and coordinates.get("axis_basis_verified") is True
            and coordinates.get("basis") == "right_handed_x_right_y_forward_z_up"
            and _receipts(coordinates.get("validation_receipts"))
            and coordinates.get("evidence_id"),
            "MEASUREMENT_PHYSICAL_UNITS_AXES_UNQUALIFIED",
        )
        canonical_vertices(
            [], coordinates
        )  # Validate units and the complete orthonormal transform.
        _require(
            type(expected_panels) in (list, tuple)
            and expected_panels
            and all(type(panel) is str and panel for panel in expected_panels)
            and len(set(expected_panels)) == len(expected_panels)
            and type(avatar_ref) is str
            and avatar_ref,
            "MEASUREMENT_EXPLICIT_TARGETS_REQUIRED",
        )
        roles = value.get("roles") or {}
        _require(
            type(roles) is dict and set(roles) == {"garment", "avatar"},
            "MEASUREMENT_NATIVE_SELECTION_UNQUALIFIED",
        )
        for role, expected in (("garment", set(expected_panels)), ("avatar", {avatar_ref})):
            selected = roles.get(role) or {}
            _require(type(selected) is dict, "MEASUREMENT_NATIVE_SELECTION_UNQUALIFIED")
            targets = selected.get("targets")
            _require(
                type(targets) is list
                and targets
                and _receipts(selected.get("selection_validation_receipts"))
                and _receipts(selected.get("unwelded_validation_receipts"))
                and selected.get("coverage") == "entire_export_faces"
                and selected.get("native_export_scope") == "full_native_role_catalog",
                "MEASUREMENT_NATIVE_SELECTION_UNQUALIFIED",
            )
            _require(
                all(
                    type(row) is dict
                    and type(row.get("target_id")) is str
                    and type(row.get("native_index")) is int
                    and row["native_index"] >= 0
                    and type(row.get("native_ref")) is str
                    and row["native_ref"]
                    and type(row.get("native_name")) is str
                    and row["native_name"]
                    and type(row.get("selected")) is bool
                    for row in targets
                )
                and {row["target_id"] for row in targets if row["selected"]} == expected
                and len({row["target_id"] for row in targets}) == len(targets),
                "MEASUREMENT_TARGET_SET_MISMATCH",
            )
            native_rows = snapshot.get("patterns" if role == "garment" else "avatars")
            _require(
                type(native_rows) is list and len(native_rows) == len(targets),
                "MEASUREMENT_COMPLETE_NATIVE_CATALOG_REQUIRED",
            )
            for target in targets:
                matches = [
                    row
                    for row in native_rows
                    if row.get("ref") == target.get("native_ref")
                    and type(row.get("index")) is int
                    and row["index"] == target.get("native_index")
                    and row.get("name") == target.get("native_name")
                    and row.get("resolution") == "resolved"
                ]
                _require(len(matches) == 1, "MEASUREMENT_NATIVE_TARGET_STALE_OR_AMBIGUOUS")
                if role == "garment" and target["selected"]:
                    _require(
                        context.indices.get(target["target_id"]) == target["native_index"],
                        "MEASUREMENT_CREATED_PATTERN_CHANGED",
                    )
            _require(
                len({target["native_ref"] for target in targets}) == len(targets)
                and len({target["native_index"] for target in targets}) == len(targets),
                "MEASUREMENT_NATIVE_TARGET_DUPLICATED",
            )
            route = selected.get("mapping_route")
            _require(
                route == "whole_single_native_target"
                and len(targets) == 1
                or route == "qualified_native_obj_scopes",
                "MEASUREMENT_FACE_TARGET_MAPPING_UNAVAILABLE",
            )
            if route == "qualified_native_obj_scopes":
                scopes = [target.get("obj_scope") for target in targets]
                _require(
                    all(
                        type(item) is dict
                        and set(item) == {"object", "groups"}
                        and (item["object"] is None or type(item["object"]) is str)
                        and type(item["groups"]) is list
                        and all(type(group) is str and group for group in item["groups"])
                        and (item["object"] or item["groups"])
                        for item in scopes
                    )
                    and len({digest(item) for item in scopes}) == len(scopes),
                    "MEASUREMENT_FACE_TARGET_MAPPING_UNAVAILABLE",
                )
            export_role = "joint" if self.joint_config is not None else role
            _require(
                self.bindings[export_role].runtime_fingerprint == scope["runtime_fingerprint"],
                "MEASUREMENT_EXPORT_BINDING_STALE",
            )
            declared = self.profiles[export_role].coordinates
            _require(
                declared.unit == coordinates["units"]
                and declared.meters_per_unit
                == {"mm": 0.001, "cm": 0.01, "m": 1}[coordinates["units"]],
                "MEASUREMENT_QUALIFIED_EXPORT_UNITS_CHANGED",
            )
            roots = tuple(Path(path).resolve() for path in self.session.bridge.output_roots)
            checked_path(Path(self.configs[export_role]["output_root"]).resolve(), roots)
        if self.joint_config is not None:
            self._joint_targets(roles)
        return snapshot, scope, coordinates, roles, value

    @staticmethod
    def _joint_targets(roles):
        _require(
            all(
                roles[role]["mapping_route"] == "qualified_native_obj_scopes"
                for role in ("garment", "avatar")
            ),
            "JOINT_NATIVE_ROLE_SCOPE_MAPPING_REQUIRED",
        )
        tagged = [
            (role, target) for role in ("garment", "avatar") for target in roles[role]["targets"]
        ]
        _require(
            len({target["target_id"] for _, target in tagged}) == len(tagged),
            "JOINT_TARGET_ID_COLLISION",
        )
        _require(
            len({canonical_bytes(target["obj_scope"]) for _, target in tagged}) == len(tagged),
            "JOINT_NATIVE_SCOPE_AMBIGUOUS",
        )
        return tagged

    @staticmethod
    def _partition(mesh, coordinates, selection):
        vertices = canonical_vertices(mesh["vertices"], coordinates)
        targets = selection["targets"]
        faces_by_target = {row["target_id"]: [] for row in targets}
        source_faces = {row["target_id"]: [] for row in targets}
        for index, face in enumerate(mesh["faces"]):
            _require(len(face) == 3, "MEASUREMENT_TRIANGLE_SURFACE_REQUIRED")
            if selection["mapping_route"] == "whole_single_native_target":
                matches = targets
            else:
                scope = mesh["face_scopes"][index]
                observed = {"object": scope["object"], "groups": scope["groups"]}
                matches = [
                    row
                    for row in targets
                    if canonical_bytes(row.get("obj_scope")) == canonical_bytes(observed)
                ]
            _require(len(matches) == 1, "MEASUREMENT_EXPORTED_FACE_TARGET_UNRESOLVED")
            target_id = matches[0]["target_id"]
            faces_by_target[target_id].append(face)
            source_faces[target_id].append(index)
        result = {}
        for target in targets:
            target_id = target["target_id"]
            faces = faces_by_target[target_id]
            _require(faces, "MEASUREMENT_SELECTED_TARGET_MISSING")
            if not target["selected"]:
                continue
            used = sorted({index for face in faces for index in face})
            local = {source: index for index, source in enumerate(used)}
            part = {
                "vertices": [vertices[index] for index in used],
                "faces": [[local[index] for index in face] for face in faces],
                "target_id": target_id,
                "native_target": deepcopy(target),
                "source_vertex_indices": used,
                "source_face_indices": source_faces[target_id],
                "index_scope": "single_export_indices_not_temporal_or_rest_correspondence",
                "coordinate_provenance": _canonical_provenance(coordinates),
                "units": "mm",
            }
            if "face_corners" in mesh:
                # Preserve the source's independent v/vt/vn indices at corners.
                # UV seams can have several vt values for a single v.
                corners = [mesh["face_corners"][i] for i in source_faces[target_id]]
                for field, values, source_key in (
                    (1, "texture_coordinates", "source_texture_coordinate_indices"),
                    (2, "normals", "source_normal_indices"),
                ):
                    indices = sorted(
                        {
                            corner[field]
                            for face in corners
                            for corner in face
                            if corner[field] is not None
                        }
                    )
                    lookup = {source: index for index, source in enumerate(indices)}
                    part[values] = [deepcopy(mesh[values][i]) for i in indices]
                    if field == 2:
                        part["source_normals"] = deepcopy(part[values])
                        part[values] = canonical_vertices(
                            part[values],
                            {"units": "mm", "axis_transform": coordinates["axis_transform"]},
                        )
                    part[source_key] = indices
                    part.setdefault(
                        "face_corners",
                        [[[local[c[0]], None, None] for c in face] for face in corners],
                    )
                    for output, original in zip(part["face_corners"], corners, strict=True):
                        for mapped, corner in zip(output, original, strict=True):
                            mapped[field] = None if corner[field] is None else lookup[corner[field]]
                part["source_artifact"] = deepcopy(mesh["artifact"])
                part["face_scopes"] = [
                    deepcopy(mesh["face_scopes"][i]) for i in source_faces[target_id]
                ]
                part["uv_semantics_qualified"] = False
            part["topology_sha256"] = topology_digest(part)
            result[target_id] = part
        return result

    def _partition_joint(self, sample, coordinates, roles, avatar_ref):
        """Partition every original face once before sharing this acquisition."""
        mesh = sample.evidence["mesh"]
        tagged = self._joint_targets(roles)
        lookup = {canonical_bytes(target["obj_scope"]): role for role, target in tagged}
        face_roles = {"garment": [], "avatar": []}
        _require(
            len(mesh["face_scopes"]) == len(mesh["faces"]), "JOINT_FACE_SCOPE_COVERAGE_INCOMPLETE"
        )
        for index, scope in enumerate(mesh["face_scopes"]):
            key = canonical_bytes({"object": scope["object"], "groups": scope["groups"]})
            _require(key in lookup, "JOINT_EXPORTED_FACE_TARGET_UNRESOLVED")
            face_roles[lookup[key]].append(index)
        _require(all(face_roles.values()), "JOINT_ROLE_MISSING")
        parts = self._partition(
            mesh,
            coordinates,
            {
                "mapping_route": "qualified_native_obj_scopes",
                "targets": [target for _, target in tagged],
            },
        )
        garments = {
            target["target_id"]: parts[target["target_id"]]
            for role, target in tagged
            if role == "garment" and target["selected"]
        }
        _require(
            garments
            and {
                target["target_id"]
                for role, target in tagged
                if role == "avatar" and target["selected"]
            }
            == {avatar_ref},
            "JOINT_SELECTED_TARGETS_INVALID",
        )
        _require(
            all(part.get("source_artifact") == mesh["artifact"] for part in parts.values()),
            "JOINT_PARTITION_SOURCE_ARTIFACT_MISMATCH",
        )
        proof = {
            "route": "installed_obj_role_scopes_v1",
            "artifact_sha256": mesh["artifact"]["sha256"],
            "sample_id": sample.evidence["sample_identity"]["sample_id"],
            "selection_binding_sha256": digest(roles),
            "source_face_count": len(mesh["faces"]),
            "source_face_indices_by_role": face_roles,
            "source_receipts": [
                *(
                    receipt
                    for selected in roles.values()
                    for field in ("selection_validation_receipts", "unwelded_validation_receipts")
                    for receipt in selected[field]
                ),
                sample.evidence["export_request"],
            ],
        }
        return garments, parts[avatar_ref], proof

    def observe(
        self, context, *, expected_panels, avatar_ref, phase_key="simulation_quality", timeout=120
    ):
        self._admitted_observation, self._admitted_sha256 = None, None
        snapshot, scope, coordinates, roles, qualification = self._preflight(
            context, expected_panels, avatar_ref
        )
        borrowed = _BorrowedSession(self.session, context, phase_key)
        observers, samples = {}, {}
        try:
            for role in self.configs:
                context.require(self.session)
                borrowed.role = role
                profile, config = self.profiles[role], self.configs[role]
                runner = ExportRunner(
                    borrowed,
                    output_root=Path(config["output_root"]),
                    binding=self.bindings[role],
                    runtime_fingerprint=scope["runtime_fingerprint"],
                    limits=self.limits,
                )
                observer = NativeObjGeometryObserver(
                    borrowed,
                    lambda payload, runner=runner, profile=profile: runner.run(
                        profile, filename=profile.expected_files[0], timeout=timeout
                    ),
                    profile_config=config,
                    target_kind=role,
                    limits=self.limits,
                )
                observers[role] = observer
                samples[role] = observer(None)
                _require(
                    samples[role].evidence.get("evidence_origin") == "md_native",
                    "MEASUREMENT_AUTHENTICATED_NATIVE_EVIDENCE_REQUIRED",
                )
                _require(
                    canonical_bytes(self.current_scope(context)[1]) == canonical_bytes(scope),
                    "MEASUREMENT_DOCUMENT_OR_MESH_CHANGED_DURING_EXPORT",
                )
            # Reauthenticate the first acquisition after the second. Neither a
            # later file nor a successful second export can settle an unknown.
            for role, sample in samples.items():
                evidence = sample.evidence
                observers[role]._authenticated(
                    evidence["export_request"]["request_id"],
                    "api.export_api.ExportOBJW",
                    evidence["scope"],
                )
                artifact = evidence["mesh"]["artifact"]
                _require(
                    file_record(Path(artifact["path"]), self.limits) == artifact,
                    "MEASUREMENT_EXPORT_ARTIFACT_CHANGED",
                )
                _require(
                    read_obj_geometry(
                        Path(artifact["path"]),
                        limits=self.limits,
                        require_uv=self.profiles[role].require_uv,
                    )
                    == evidence["mesh"],
                    "MEASUREMENT_EXPORT_GEOMETRY_CHANGED",
                )
            joint_partition = None
            if self.joint_config is not None:
                garment, avatar, joint_partition = self._partition_joint(
                    samples["joint"], coordinates, roles, avatar_ref
                )
                # Only the authenticated, complete role partition admits sharing
                # one acquisition. Never mint new sample IDs for these roles.
                samples = {role: samples["joint"] for role in ("garment", "avatar")}
            else:
                garment = self._partition(
                    samples["garment"].evidence["mesh"], coordinates, roles["garment"]
                )
                avatar = self._partition(
                    samples["avatar"].evidence["mesh"], coordinates, roles["avatar"]
                )[avatar_ref]
            _require(
                canonical_bytes(self.current_scope(context)[1]) == canonical_bytes(scope),
                "MEASUREMENT_DOCUMENT_OR_MESH_CHANGED_DURING_EXPORT",
            )
            result = {
                "garments": garment,
                "avatar": avatar,
                "avatar_required": True,
                "scope": deepcopy(scope),
                "expected_panels": list(expected_panels),
                "identity_verified": True,
                "document_id": scope["document_id"],
                "document_epoch": scope["document_epoch"],
                "mesh_epoch": scope["mesh_epoch"],
                "build_key": scope["runtime_fingerprint"],
                "coordinate_provenance": _canonical_provenance(coordinates),
                "measurement_profiles": {
                    role: digest(config) for role, config in self.configs.items()
                },
                "measurement_qualification_evidence_id": qualification["evidence_id"],
                "measurement_profile": "thin_unwelded_full_role_export_selected_partitions",
                "native_export_scope": "full_native_role_catalog",
                "measurement_scope": "explicit_selected_partitions_only_omitted_targets_unmeasured",
                "source_receipts": [
                    *qualification["validation_receipts"],
                    *coordinates["validation_receipts"],
                    *(
                        receipt
                        for selected in roles.values()
                        for field in (
                            "selection_validation_receipts",
                            "unwelded_validation_receipts",
                        )
                        for receipt in selected[field]
                    ),
                    *(sample.evidence["export_request"] for sample in samples.values()),
                ],
                "native_selection": deepcopy(roles),
                "artifacts": {
                    role: sample.evidence["mesh"]["artifact"] for role, sample in samples.items()
                },
                "rest_correspondence": None,
                "seam_correspondence": None,
                "remaining": [
                    "REST_CORRESPONDENCE_UNAVAILABLE",
                    "SEAM_BOUNDARY_REST_MAPPING_UNAVAILABLE",
                ],
                "native_persistent_vertex_ids_verified": False,
            }
            if self._artifact_scope():
                # A joint file proves serialized geometry only. It never
                # upgrades native simultaneity or live repair authority.
                result.update(
                    observation_contract="garment_artifact_observation_v2",
                    claim_scope="serialized_artifact_geometry",
                    live_repair_authority=False,
                    native_atomic_capture_verified=False,
                    document_instance=deepcopy(scope["document_instance"]),
                    correspondence_generation=deepcopy(scope["correspondence_generation"]),
                    sample_identities={
                        role: deepcopy(sample.evidence["sample_identity"])
                        for role, sample in samples.items()
                    },
                    joint_role_capture={
                        "verified": False,
                        "reason_code": "SEPARATE_EXPORTS_ARE_NOT_ONE_ARTIFACT_SAMPLE",
                    },
                )
                if joint_partition is not None:
                    result["joint_role_partition"] = joint_partition
                    result["joint_role_capture"] = {
                        "verified": True,
                        "scope": "same_serialized_artifact",
                        "native_atomic_capture_verified": False,
                    }
            self._admitted_sha256 = _geometry_evidence_digest(result, self.limits)
            context.require(self.session)
            self._admitted_observation = result
            return result
        finally:
            for role, observer in observers.items():
                self.records.extend({"role": role, **row} for row in observer.records)

    def attach_correspondence(self, raw_observation, *, context, plan):
        """Join installed sources without altering the admitted acquisition object."""
        _require(self.admits(raw_observation), "MEASUREMENT_ACQUISITION_NOT_ADMITTED")
        rest = self.rest_observer()
        observation = (
            rest.attach(raw_observation, context=context)
            if rest is not None
            else deepcopy(raw_observation)
        )
        observation["expected_seams"] = [seam.id for seam in plan.recipe.seams]
        if plan.recipe.seams:
            seam_source = self.seam_observer()
            if seam_source is not None:
                observation = seam_source.attach(
                    raw_observation, context=context, plan=plan, base=observation
                )
        return observation

    def phase_handler(self, job_context, plan, context):
        """Concrete simulation_quality phase hook for run_garment_plan."""
        _require(
            getattr(getattr(job_context, "recipe_runner", None), "session", None) is self.session,
            "MEASUREMENT_PARENT_SESSION_REQUIRED",
        )
        start = len(self.records)
        try:
            raw_observation = self.observe(
                context,
                expected_panels=[panel.id for panel in plan.spec.panels],
                avatar_ref=plan.spec.avatar_ref,
                phase_key=(plan.plan_id, "simulation_quality"),
            )
            observation = self.attach_correspondence(raw_observation, context=context, plan=plan)
            if observation.get("seam_observation", {}).get("effect_state") == "unknown":
                return {
                    "status": "unknown_outcome",
                    "postcondition_state": "unavailable",
                    "effect_state": "unknown",
                    "quality_state": "unknown",
                    "observation": observation,
                    "reason_code": observation["seam_observation"].get(
                        "reason_code", "SEAM_OBSERVATION_UNKNOWN"
                    ),
                }
            quality = evaluate(observation, plan.spec.quality_profile.model_dump(mode="json"))
            return {
                "status": "ok",
                "postcondition_state": "passed",
                "effect_state": "applied",
                "quality_state": quality["quality_state"],
                "quality": quality,
                "observation": observation,
            }
        except (ExportError, ProtocolError, OSError) as error:
            records = self.records[start:]
            exports = [record["export"] for record in records]
            effect = (
                "unknown"
                if any(record.get("effect_state") == "unknown" for record in exports)
                else "applied"
                if any(record.get("effect_state") == "applied" for record in exports)
                else "none"
            )
            untrusted = bool(exports) and isinstance(error, ProtocolError)
            if untrusted:
                effect = "unknown"
            return {
                "status": "unknown_outcome"
                if effect == "unknown"
                else "precondition_failed"
                if effect == "none"
                else "unverified",
                "postcondition_state": "unavailable",
                "effect_state": effect,
                "native_started": None
                if untrusted
                else any(record.get("native_started") is True for record in exports),
                "quality_state": "unknown",
                "reason_code": getattr(error, "reason_code", str(error)[:200]),
                "exports": deepcopy(records),
            }

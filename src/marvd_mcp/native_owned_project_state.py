"""Concrete, bounded native inputs for owned-project preservation.

The installed getters expose a useful partial projection, not every owned-scene
facet. This source deliberately has no full roundtrip qualification and is not
registered by the production factory. ``observe`` and ``rebind_patterns`` are
host APIs; wire data cannot install a source or qualify an unobserved facet.
"""

from copy import deepcopy
from dataclasses import replace
from uuid import uuid4

from .contracts import runtime_fingerprint
from .fabric_checkpoint import checked_catalog, returned
from .garment_execution_scope import REQUIRED_OWNED_STATES, preservation_state_diagnostics
from .geometry.binding import bind_native_edges
from .geometry.outline_observer import OutlinePatternObserver
from .native_preservation import _geometry_signature, _operation
from .owned_project_restore import (
    STATE_CONTRACT,
    OwnedProjectStateSource,
    _internal_rebind,
    validated_owned_restore_readback,
)
from .reimport_preservation import PreservationUnavailable, semantic_rebind
from .scene.snapshots import ObservedSnapshot, semantic_projection
from .shared import build_qualification as builds
from .shared.codec import MAX_BYTES, canonical_bytes, digest, loads
from .shared.fabric_readback import material_properties


class _StageSession:
    """Run the real NativeSession inspection/parser through the parent's journal."""

    def __init__(self, context, *, max_calls):
        object.__setattr__(self, "_context", context)
        object.__setattr__(self, "_prefix", str(uuid4()))
        object.__setattr__(self, "_max_calls", max_calls)
        object.__setattr__(self, "receipts", [])

    def __getattr__(self, name):
        return getattr(self._context.session, name)

    def __setattr__(self, name, value):
        setattr(self._context.session, name, value)

    def call(self, operation, **options):
        session = self._context.session
        self._context.require(session)
        if len(self.receipts) >= self._max_calls:
            raise PreservationUnavailable("OWNED_PROJECT_OBSERVATION_CALL_LIMIT")
        key = ("owned_project_state", self._prefix, len(self.receipts))
        response = self._context.stages.call(key, operation, **options)
        # Preserve an unsettled receipt too; it never becomes an observed value.
        self.receipts.append(
            {
                "stage_key": list(key),
                "operation": deepcopy(operation),
                "native_result": deepcopy(response),
            }
        )
        if (
            response.get("transport_state") != "responded"
            or response.get("api_outcome") != "success"
            or response.get("native_started") is not True
            or response.get("effect_state") not in {None, "none"}
            or response.get("postcondition_state") in {"failed", "unavailable"}
            or not response.get("request_id")
        ):
            raise PreservationUnavailable("OWNED_PROJECT_NATIVE_READ_UNSETTLED")
        return response

    def read(self, workflow, kwargs=None):
        from .native_runtime import NativeSession

        return NativeSession.read(self, workflow, kwargs)

    def inspect(self):
        from .native_runtime import NativeSession

        return NativeSession.inspect(self)


class NativeOwnedProjectStateSource(OwnedProjectStateSource):
    """Read real available facets without promoting partial getters to full state.

    ``rebind_patterns`` installs fresh native pattern guards for a scene exactly
    covered by the parent's compiled recipe. It does not install 3D rest data or
    authorize a project restore. The full adapter's existing qualification and
    pre-save refusal therefore remain effective even if this object is injected.
    """

    max_patterns = 32
    max_fabrics = 64
    max_avatars = 8
    max_calls = 1024
    max_capture_bytes = MAX_BYTES
    max_captures = 64

    def __init__(self, session):
        self.session = session
        # Admission is producer-held, not a source/session flag in caller JSON.
        self._captures = {}

    @property
    def qualification(self):
        # No installed full material/seam/trim/graphic/3D-order supplier exists.
        return None

    def _require_context(self, context):
        context.require(self.session)
        identity = (digest(self.session.instance.to_dict()), self.session.document_id)
        if context.identity != identity:
            raise PreservationUnavailable("OWNED_PROJECT_STATE_PARENT_IDENTITY_CHANGED")

    def _calibration(self, feature, signatures):
        runtime = self.session._runtime_snapshot or {}
        return builds.select_build_contract(
            feature,
            executable_sha256=self.session.instance.executable_identity,
            md_build=runtime.get("md_build"),
            python_abi=runtime.get("python_abi"),
            signatures=builds.runtime_signatures(runtime, signatures),
            source=runtime.get("build_source_contract"),
        )

    def _read_available(self, port, module, function, args, missing, **options):
        operation = _operation(module, function, args)
        binding = self.session.bridge.bindings.get(operation["capability_id"])
        if binding is None:
            missing.add(operation["capability_id"])
            return {"state": "unobserved", "reason_code": "NATIVE_GETTER_BINDING_UNAVAILABLE"}
        if (
            binding.get("module") != module
            or binding.get("function") != function
            or binding.get("return_rule") != "GetterValue"
            or binding.get("runtime_fingerprint")
            != runtime_fingerprint(self.session._runtime_snapshot)
            or set(binding.get("effects", [])) - {"scene_read", "filesystem_read"}
        ):
            raise PreservationUnavailable("OWNED_PROJECT_GETTER_BINDING_CHANGED:" + function)
        return {"state": "observed", "value": returned(port.call(operation, **options))}

    def _collect(self, context, port):
        snapshot = port.inspect()
        value = snapshot.value
        if len(value["patterns"]) > self.max_patterns or len(value["fabrics"]) > self.max_fabrics:
            raise PreservationUnavailable("OWNED_PROJECT_STATE_INVENTORY_LIMIT")
        missing = set()

        def read(m, f, a=(), **options):
            return self._read_available(port, m, f, list(a), missing, **options)

        raw = {
            "global_fabric_count": read("fabric_api", "GetFabricCount", [False]),
            "fabrics": [],
            "panels": [],
        }
        for row in value["fabrics"]:
            raw["fabrics"].append(
                {
                    "index": row["index"],
                    "name": read("fabric_api", "GetFabricNameW", [row["index"]]),
                    "information": read("fabric_api", "GetFabricInfo", [row["index"]]),
                }
            )
        for row in value["patterns"]:
            options = {
                "target_preconditions": self.session.target_guard(row, value),
                "observed_preconditions": ("target_resolved",),
            }
            raw["panels"].append(
                {
                    "index": row["index"],
                    "name": row.get("name"),
                    "information": deepcopy(row.get("information")),
                    "fabric_index": read(
                        "fabric_api", "GetFabricIndexForPattern", [row["index"]], **options
                    ),
                    "layer": read("pattern_api", "GetPatternLayer", [row["index"]], **options),
                    "grain_angle_raw": read(
                        "pattern_api", "GetPatternPieceGrainDirection", [row["index"]], **options
                    ),
                    "arrangement_metadata": read(
                        "pattern_api", "GetArrangementOfPattern", [row["index"]], **options
                    ),
                }
            )
        raw["arrangement_catalog_metadata"] = read("pattern_api", "GetArrangementList")
        count = raw["avatar_count"] = read("export_api", "GetAvatarCount")
        raw["avatar_names"] = read("export_api", "GetAvatarNameList")
        raw["avatar_properties"] = []
        if count["state"] == "observed":
            count = count["value"]
            if type(count) is not int or not 0 <= count <= self.max_avatars:
                raise PreservationUnavailable("OWNED_PROJECT_AVATAR_INVENTORY_LIMIT")
            raw["avatar_properties"] = [
                read("utility_api", "GetAvatarProperties", [index]) for index in range(count)
            ]
        return snapshot, raw, missing

    def observe(self, context):
        self._require_context(context)
        pending = context.references.get("owned_project_restore_pending")
        if pending is not None:
            lifecycle = validated_owned_restore_readback(self.session, pending["attempt_id"])
            if lifecycle["lifecycle_id"] != pending.get("lifecycle_id") or lifecycle[
                "reopen_request_id"
            ] != pending.get("reopen_request_id"):
                raise PreservationUnavailable("OWNED_PROJECT_PENDING_READBACK_CHANGED")
            lifecycle_id = lifecycle["lifecycle_id"]
        else:
            from .workorder.native_garment_policy import _validated_session_grant

            grant = _validated_session_grant(self.session)
            owned = grant.get("owned_project") if type(grant) is dict else None
            lifecycle_id = owned["observation"]["lifecycle_id"] if type(owned) is dict else None
            # Ordinary authorized parent stages can collect partial inputs. They
            # do not acquire an owned lifecycle from this missing observation.
        port = _StageSession(context, max_calls=self.max_calls)
        before, raw, missing = self._collect(context, port)
        after, confirmed, later_missing = self._collect(context, port)
        if (
            digest(semantic_projection(before.value)) != digest(semantic_projection(after.value))
            or digest(raw) != digest(confirmed)
            or missing != later_missing
        ):
            raise PreservationUnavailable("OWNED_PROJECT_STATE_CHANGED_DURING_READ")
        self._require_context(context)
        states = {
            name: {
                "state": "unobserved",
                "reason_code": "OWNED_PROJECT_FULL_FACET_SOURCE_UNAVAILABLE",
            }
            for name in sorted(REQUIRED_OWNED_STATES)
        }
        for name, reason in {
            "material_physics": "NATIVE_HIDDEN_MATERIAL_PHYSICS_UNOBSERVED",
            "material_appearance": "NATIVE_FULL_APPEARANCE_UNOBSERVED",
            "textures": "NATIVE_TEXTURE_ASSIGNMENT_TRANSFORM_COLORSPACE_UNOBSERVED",
            "internal_shapes": "NATIVE_COMPLETE_INTERNAL_DART_SEMANTICS_UNQUALIFIED",
            "grainline": "NATIVE_GRAIN_ZERO_AXIS_ROTATION_PERIOD_UNQUALIFIED",
            "arrangement": "ARRANGEMENT_METADATA_IS_NOT_QUALIFIED_3D_PLACEMENT",
            "avatar": "AVATAR_METADATA_IS_NOT_FULL_MESH_POSE_PHYSICS",
            "current_3d": "INDEPENDENT_OWNED_VERTEX_ORDER_REST_SOURCE_UNAVAILABLE",
        }.items():
            states[name]["reason_code"] = reason
        parser_errors, fabric_errors, fabrics, panels, internals = [], [], [], [], []
        try:
            catalog = checked_catalog(after.value["fabrics"])
            count = raw["global_fabric_count"]
            if (
                count["state"] != "observed"
                or type(count["value"]) is not int
                or count["value"] != len(catalog)
                or {row["index"] for row in catalog} != set(range(count["value"]))
            ):
                raise PreservationUnavailable("OWNED_PROJECT_GLOBAL_CATALOG_INCOMPLETE")
            for row, observed in zip(catalog, raw["fabrics"], strict=True):
                if (
                    observed["name"].get("value") != row["name"]
                    or observed["information"]["state"] != "observed"
                ):
                    raise PreservationUnavailable("OWNED_PROJECT_FABRIC_PROJECTION_UNOBSERVED")
                properties = material_properties(observed["information"]["value"])
                fabrics.append(
                    {
                        "semantic_id": row["name"],
                        "name": row["name"],
                        "native_index": row["index"],
                        "source_signature": digest(properties),
                    }
                )
            semantic_rebind(fabrics, fabrics)
        except ValueError as error:
            fabric_errors.append(str(error))
            fabrics = []
        compiled_names = {}
        for pattern in context.compiled_recipe:
            compiled_names.setdefault(pattern.name, []).append(pattern.id)
        for row in raw["panels"]:
            try:
                if type(row["name"]) is not str or not row["name"]:
                    raise PreservationUnavailable("OWNED_PROJECT_PANEL_NAME_UNOBSERVED")
                source_signature = _geometry_signature(row["information"])
                candidates = compiled_names.get(row["name"], [])
                if len(candidates) > 1:
                    raise PreservationUnavailable("OWNED_PROJECT_COMPILED_PANEL_AMBIGUOUS")
                panel_id = candidates[0] if candidates else "native:" + row["name"]
                panels.append(
                    {
                        "semantic_id": panel_id,
                        "name": row["name"],
                        "native_index": row["index"],
                        "source_signature": source_signature,
                    }
                )
                info = (
                    loads(row["information"])
                    if type(row["information"]) is str
                    else row["information"]
                )
                for child in info["Pattern InputInformation"][0]["Children Information"][1:]:
                    if child.get("Shape type") != "InnerShape":
                        continue
                    signature = digest(
                        {key: item for key, item in child.items() if key != "Shape index"}
                    )
                    internals.append(
                        {
                            "semantic_id": panel_id + ":internal:" + signature,
                            "panel_id": panel_id,
                            "name": "internal:" + signature,
                            "native_index": child.get("Shape index"),
                            "source_signature": signature,
                        }
                    )
            except (ValueError, KeyError, TypeError) as error:
                parser_errors.append(str(error))
        try:
            mappings = semantic_rebind(panels, panels)
            _internal_rebind(internals, internals, mappings)
        except ValueError as error:
            parser_errors.append(str(error))
        qualification_errors = []
        partial_binding = None
        try:
            selected = self._calibration(
                "partial_preservation_projection", builds.PRESERVATION_SIGNATURES
            )
            partial_binding = selected["binding"]
            if fabric_errors:
                raise PreservationUnavailable("OWNED_PROJECT_FABRIC_MEMBERSHIP_UNOBSERVED")
            receipts = [{"build_qualification": selected["binding"]}, *port.receipts]
            states["global_material_catalog"] = {
                "state": "present",
                "source_receipts": receipts,
                "projection_scope": (
                    'global_membership_and_names; GetFabricInfo_projection_source_identity'
                ),
                "value": sorted(row["semantic_id"] for row in fabrics),
            }
            if parser_errors:
                raise PreservationUnavailable("OWNED_PROJECT_PANEL_MEMBERSHIP_UNOBSERVED")
            by_index = {row["native_index"]: row["semantic_id"] for row in fabrics}
            assignments, layers = {}, {}
            for row, panel in zip(raw["panels"], panels, strict=True):
                assigned, layer = row["fabric_index"], row["layer"]
                if (
                    assigned["state"] != "observed"
                    or type(assigned["value"]) is not int
                    or assigned["value"] not in by_index
                    or layer["state"] != "observed"
                    or type(layer["value"]) is not int
                ):
                    raise PreservationUnavailable("OWNED_PROJECT_PANEL_PROPERTIES_UNOBSERVED")
                assignments[panel["semantic_id"]] = by_index[assigned["value"]]
                layers[panel["semantic_id"]] = layer["value"]
            for facet, projection in (("panel_assignments", assignments), ("layers", layers)):
                states[facet] = {
                    "state": "present",
                    "value": projection,
                    "source_receipts": receipts,
                }
            states["panel_assignments"].update(
                projection_scope="current_colorway_GetFabricIndexForPattern", colorway_identity=None
            )
            states["layers"]["projection_scope"] = "GetPatternLayer_for_each_semantic_panel"
        except ValueError as error:
            qualification_errors.append(str(error))
        value = {
            "contract": STATE_CONTRACT,
            "instance": self.session.instance.to_dict(),
            "document": {
                "document_id": self.session.document_id,
                "generation": self.session.document_generation,
            },
            "lifecycle_id": lifecycle_id,
            "runtime_fingerprint": after.value["runtime_fingerprint"],
            "states": states,
            "panels": panels,
            "fabrics": fabrics,
            "internals": internals,
            "fabric_catalog": deepcopy(after.value["fabrics"]),
            "source_receipts": port.receipts,
            "raw_native_inputs": raw,
            "missing_getter_bindings": sorted(missing),
            "semantic_membership_errors": [*fabric_errors, *parser_errors],
            "qualification_errors": qualification_errors,
            "partial_projection_binding": partial_binding,
            "full_roundtrip_supported": False,
        }
        payload = canonical_bytes(value)
        if len(payload) > self.max_capture_bytes:
            raise PreservationUnavailable("OWNED_PROJECT_STATE_BYTE_LIMIT")
        if len(self._captures) >= self.max_captures:
            raise PreservationUnavailable("OWNED_PROJECT_STATE_CAPTURE_LIMIT")
        # Keep the native snapshot privately for authentic fresh reference resolution.
        self._captures[digest(value)] = (payload, deepcopy(after.value))
        return ObservedSnapshot(loads(payload), self.session)

    def _admitted(self, value):
        if isinstance(value, ObservedSnapshot):
            if value.source is not self.session:
                raise PreservationUnavailable("OWNED_PROJECT_STATE_SOURCE_CHANGED")
            value = value.value
        stored = self._captures.get(digest(value))
        if stored is None or canonical_bytes(value) != stored[0]:
            raise PreservationUnavailable("OWNED_PROJECT_PRODUCER_CAPTURE_REQUIRED")
        return loads(stored[0]), deepcopy(stored[1])

    def rebind_patterns(self, context, before, after):
        """Install only real pattern bindings; no rest or full restore receipt."""
        self._require_context(context)
        before, _ = self._admitted(before)
        after, _ = self._admitted(after)
        if (
            before["instance"] != after["instance"]
            or after["instance"] != self.session.instance.to_dict()
            or before["runtime_fingerprint"] != after["runtime_fingerprint"]
            or after["runtime_fingerprint"] != runtime_fingerprint(self.session._runtime_snapshot)
            or after["document"]
            != {
                "document_id": self.session.document_id,
                "generation": self.session.document_generation,
            }
            or before["semantic_membership_errors"]
            or after["semantic_membership_errors"]
        ):
            raise PreservationUnavailable("OWNED_PROJECT_PATTERN_REBIND_SCOPE_CHANGED")
        signatures = {
            ("pattern_api", name): docs for name, docs in builds.PATTERN_SIGNATURES.items()
        }
        units = self._calibration("pattern_2d_linear", signatures)
        if (
            units["calibration"].get("unit") != "mm"
            or units["calibration"].get("meters_per_native_unit") != 0.001
        ):
            raise PreservationUnavailable("OWNED_PROJECT_PATTERN_UNIT_UNSUPPORTED")
        mappings = {
            name: semantic_rebind(before[name], after[name]) for name in ("panels", "fabrics")
        }
        for name in ("panels", "fabrics"):
            if {row["semantic_id"] for row in before[name]} != {
                row["semantic_id"] for row in after[name]
            }:
                raise PreservationUnavailable("OWNED_PROJECT_MEMBERSHIP_CHANGED:" + name)
        mappings["internals"] = _internal_rebind(
            before["internals"], after["internals"], mappings["panels"]
        )
        compiled = {pattern.id: pattern for pattern in context.compiled_recipe}
        if len(compiled) != len(context.compiled_recipe) or set(compiled) != set(
            mappings["panels"]
        ):
            raise PreservationUnavailable("OWNED_PROJECT_COMPILED_PANEL_COVERAGE_REQUIRED")
        port = _StageSession(context, max_calls=self.max_calls)
        fresh = port.inspect()
        current = [
            {
                "semantic_id": row["name"],
                "name": row["name"],
                "native_index": row["index"],
                "source_signature": _geometry_signature(row.get("information")),
            }
            for row in fresh.value["patterns"]
        ]
        if (
            len(current) != len(after["panels"])
            or semantic_rebind(after["panels"], current) != mappings["panels"]
        ):
            raise PreservationUnavailable("OWNED_PROJECT_PATTERN_CHANGED_BEFORE_REBIND")
        bindings, references, guards = {}, {}, []
        observer = OutlinePatternObserver()
        for panel_id, index in mappings["panels"].items():
            row = next(item for item in fresh.value["patterns"] if item["index"] == index)
            observation = replace(observer.observe_pattern(port, fresh, index), source=self.session)
            references[panel_id] = row["ref"]
            bindings[panel_id] = bind_native_edges(
                compiled[panel_id],
                observation,
                session=self.session,
                reference_id=row["ref"],
                instance_key=context.identity[0],
                document_id=self.session.document_id,
                topology_epoch=self.session.topology_epoch,
                tolerance_mm=0.001,
            )
            guards.append(
                {
                    "semantic_id": panel_id,
                    "target_preconditions": self.session.target_guard(row, fresh.value),
                    "observation_id": observation.observation_id,
                }
            )
        self._require_context(context)
        if (
            after["document"]
            != {
                "document_id": self.session.document_id,
                "generation": self.session.document_generation,
            }
            or fresh.value["topology_epoch"] != self.session.topology_epoch
        ):
            raise PreservationUnavailable("OWNED_PROJECT_PATTERN_CHANGED_DURING_REBIND")
        # Commit together only after every native edge and complete child inventory matches.
        context.indices.clear()
        context.indices.update(mappings["panels"])
        context.bindings.clear()
        context.bindings.update(bindings)
        pending = context.references.get("owned_project_restore_pending")
        context.references.clear()
        if pending is not None:
            context.references["owned_project_restore_pending"] = pending
        context.references.update(references)
        return ObservedSnapshot(
            {
                "contract": "owned_project_pattern_rebind_v1",
                "document": after["document"],
                "semantic_mappings": mappings,
                "target_guard_receipts": guards,
                "source_receipts": port.receipts,
                "pattern_unit_binding": units["binding"],
                "full_restore_verified": False,
                "rest_correspondence_installed": False,
            },
            self.session,
        )

    def rebind(self, context, before, after):
        """The full checkpoint route cannot consume a pattern-only rebind."""
        self._require_context(context)
        before, _ = self._admitted(before)
        after, _ = self._admitted(after)
        diagnostics = preservation_state_diagnostics(
            after["states"], required=REQUIRED_OWNED_STATES
        )
        if diagnostics:
            raise PreservationUnavailable(diagnostics[0]["reason_code"], diagnostics=diagnostics)
        # No currently installed source produces independent vertex-order/rest
        # correspondence. A JSON evidence field cannot supply this missing producer.
        raise PreservationUnavailable("OWNED_PROJECT_INDEPENDENT_REST_SOURCE_UNAVAILABLE")

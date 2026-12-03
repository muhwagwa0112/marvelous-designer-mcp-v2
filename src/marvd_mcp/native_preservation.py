"""Observed catalogue/assignment/layer state in an existing parent execution.

This is deliberately not a scene-reimport adapter. GetFabricInfo does not expose
all material state, and the installed collector cannot identify a colorway.
Only layer writes have a complete selective restoration/readback route here.
"""

from copy import deepcopy
from dataclasses import dataclass
from uuid import uuid4

from .contracts.registry import runtime_fingerprint
from .fabric_checkpoint import checked_catalog, returned
from .reimport_preservation import PreservationUnavailable, semantic_rebind
from .shared import build_qualification as builds
from .shared.codec import canonical_bytes, digest, loads
from .shared.fabric_readback import material_properties


def create_observable_preservation(session, checkpoint_dir):
    """Return the concrete ``observable_checkpoint_v1`` preservation adapter for MD .263."""
    from pathlib import Path

    from .concrete_garment_routes import ObservableCheckpointPreservation

    return ObservableCheckpointPreservation(session, checkpoint_dir=Path(checkpoint_dir))


_SIGNATURES = builds.PRESERVATION_SIGNATURES
_READS = tuple(key for key in _SIGNATURES if key[1] != "SetPatternLayer")
_BLOCKERS = (
    "ZFAB_READD_STYLE_CHIP_LOSS_OBSERVED",
    "MATERIAL_HIDDEN_PHYSICS_AND_TEXTURE_IDENTITY_UNOBSERVED",
    "COLORWAY_APPLICABILITY_UNOBSERVED",
    "SELECTIVE_CURRENT_3D_RESTORE_AND_READBACK_UNAVAILABLE",
    "AVATAR_TRIM_GRAPHIC_INTERNAL_FOLD_SEAM_ARRANGEMENT_PRESERVATION_UNAVAILABLE",
)


def _operation(module, function, args):
    return {
        "kind": "api",
        "capability_id": f"api.{module}.{function}",
        "module": module,
        "function": function,
        "workflow": None,
        "args": args,
        "kwargs": {},
    }


def _geometry_signature(information):
    value = loads(information) if type(information) is str else information
    if type(value) is not dict:
        raise PreservationUnavailable("PRESERVATION_PANEL_SOURCE_GEOMETRY_MISSING")
    entries = value.get("Pattern InputInformation")
    if type(entries) is not list or len(entries) != 1 or type(entries[0]) is not dict:
        raise PreservationUnavailable("PRESERVATION_PANEL_SOURCE_GEOMETRY_AMBIGUOUS")
    entry = {
        key: child
        for key, child in entries[0].items()
        if key not in {"Pattern index", "Pattern name"}
    }
    children = entry.get("Children Information")
    if (
        type(children) is not list
        or len(children) < 2
        or type(children[0]) is not dict
        or type(children[0].get("Children shape count")) is not int
        or children[0]["Children shape count"] != len(children) - 1
        or any(type(child) is not dict for child in children[1:])
    ):
        raise PreservationUnavailable("PRESERVATION_PANEL_SOURCE_GEOMETRY_MISSING")
    bases = [child for child in children[1:] if child.get("Shape type") == "Base Line"]
    if (
        len(bases) != 1
        or type(bases[0].get("LineList")) is not list
        or len(bases[0]["LineList"]) < 2
        or type(bases[0].get("PointList")) is not list
        or len(bases[0]["PointList"]) < 3
    ):
        raise PreservationUnavailable("PRESERVATION_PANEL_SOURCE_GEOMETRY_MISSING")
    # Child ordinals are retained: changed internals conservatively refuse rebinding.
    return digest(entry)


@dataclass(frozen=True)
class PartialPreservationCapture:
    """In-process provenance plus immutable, bounded observed JSON; never wire authority."""

    source: object
    payload: bytes

    @property
    def value(self):
        return loads(self.payload)


class NativePreservationStateAdapter:
    """Reuse StageExecutionContext; never acquire a writer, checkpoint or nested job."""

    current_partial_scope = frozenset(
        {
            "global_catalog_names_and_GetFabricInfo_projection",
            "current_colorway_assignment_observation",
            "panel_layer_restore_readback",
        }
    )

    def __init__(self, context):
        self.context = context
        self.session = context.session
        self._sequence = 0
        self._id = str(uuid4())
        self._state = context.record.setdefault(
            "native_partial_preservation", {"effect_state": "none", "attempts": []}
        )
        self._active_attempt = None

    def _require_settled(self):
        if self._state.get("effect_state") == "unknown":
            raise PreservationUnavailable("PRESERVATION_PRIOR_LAYER_EFFECT_UNKNOWN_NO_REPLAY")

    def _qualified(self, key):
        runtime = getattr(self.session, "_runtime_snapshot", None) or {}
        fingerprint = runtime_fingerprint(runtime)
        if not fingerprint:
            return False
        try:
            builds.select_build_contract(
                "partial_preservation_projection",
                executable_sha256=getattr(
                    getattr(self.session, "instance", None), "executable_identity", None
                ),
                md_build=runtime.get("md_build"),
                python_abi=runtime.get("python_abi"),
                signatures=builds.runtime_signatures(runtime, _SIGNATURES),
                source=runtime.get("build_source_contract"),
            )
            binding = self.session.binding(_operation(*key, []))
            self._state.get("build_source_reasons", {}).pop(".".join(key), None)
        except ValueError as error:
            self._state.setdefault("build_source_reasons", {})[".".join(key)] = str(error)
            return False
        functions = runtime.get("modules", {}).get(key[0], {}).get("functions", [])
        if not any(
            row.get("name") == key[1] and _SIGNATURES[key] in row.get("signatures", [])
            for row in functions
        ):
            return False
        rule = "VoidReadback" if key[1] == "SetPatternLayer" else "GetterValue"
        return (
            binding.get("signature") == _SIGNATURES[key]
            and binding.get("runtime_fingerprint") == fingerprint
            and binding.get("return_rule") == rule
            and (rule != "VoidReadback" or bool(binding.get("required_postconditions")))
        )

    def capture_diagnostics(self):
        missing = [
            f"api.{module}.{function}"
            for module, function in _READS
            if not self._qualified((module, function))
        ]
        unknown = self._state.get("effect_state") == "unknown"
        return {
            "full_reimport_supported": False,
            "current_partial_scope": sorted(self.current_partial_scope),
            "capture_available": not missing and not unknown,
            "missing_capture_bindings": missing,
            "layer_restore_available": not missing
            and not unknown
            and self._qualified(("pattern_api", "SetPatternLayer")),
            "assignment_restore_available": False,
            "catalog_asset_restore_available": False,
            "effect_state": self._state.get("effect_state"),
            "build_source_reasons": dict(self._state.get("build_source_reasons", {})),
            "blockers": list(_BLOCKERS)
            + (["PRESERVATION_PRIOR_LAYER_EFFECT_UNKNOWN_NO_REPLAY"] if unknown else []),
        }

    def _call(self, module, function, args, *, _receipt_field=None, **options):
        self.context.require(self.session)
        if not self._qualified((module, function)):
            raise PreservationUnavailable(
                "PRESERVATION_EXACT_NATIVE_BINDING_UNAVAILABLE:" + function
            )
        self._sequence += 1
        key = (
            self.context.stages.execution_id,
            "SAVED",
            "partial_preservation",
            self._id,
            self._sequence,
        )
        if _receipt_field:
            self._active_attempt[_receipt_field + "_stage_key"] = list(key)
        result = self.context.stages.call(key, _operation(module, function, args), **options)
        if _receipt_field:
            # Retain the actual response before decoding/return validation can fail.
            self._active_attempt[_receipt_field] = deepcopy(result)
        return returned(result)

    def _snapshot(self):
        self.context.require(self.session)
        observed = self.session.inspect()
        if observed.source is not self.session:
            raise PreservationUnavailable("PRESERVATION_OBSERVATION_SOURCE_INVALID")
        snapshot = observed.value
        identity = [digest(snapshot["instance"]), snapshot["document_id"]]
        if tuple(identity) != tuple(self.context.identity):
            raise PreservationUnavailable("PRESERVATION_PARENT_IDENTITY_CHANGED")
        return snapshot, identity

    def _observe(self):
        snapshot, identity = self._snapshot()
        diagnostics = self.capture_diagnostics()
        if not diagnostics["capture_available"]:
            raise PreservationUnavailable(
                "PRESERVATION_CAPTURE_BINDINGS_UNAVAILABLE:"
                + ",".join(diagnostics["missing_capture_bindings"])
            )
        fabrics = checked_catalog(snapshot["fabrics"])
        count = self._call("fabric_api", "GetFabricCount", [False])
        if (
            type(count) is not int
            or count != len(fabrics)
            or {r["index"] for r in fabrics} != set(range(count))
        ):
            raise PreservationUnavailable("PRESERVATION_GLOBAL_CATALOG_INCOMPLETE")
        materials = []
        for row in fabrics:
            name = self._call("fabric_api", "GetFabricNameW", [row["index"]])
            if name != row["name"]:
                raise PreservationUnavailable("PRESERVATION_CATALOG_CHANGED")
            properties = material_properties(
                self._call("fabric_api", "GetFabricInfo", [row["index"]])
            )
            materials.append(
                {
                    "semantic_id": row["name"],
                    "name": name,
                    "native_index": row["index"],
                    "source_signature": digest(properties),
                    "properties": properties,
                }
            )
        panels = []
        materials_by_index = {row["native_index"]: row for row in materials}
        names = [row.get("name") for row in snapshot["patterns"]]
        if len(names) != len(set(names)):
            raise PreservationUnavailable("PRESERVATION_PANEL_NAMES_AMBIGUOUS")
        for row in snapshot["patterns"]:
            if row.get("resolution") != "resolved" or row.get("field_errors"):
                raise PreservationUnavailable("PRESERVATION_PANEL_UNRESOLVED")
            guard = self.session.target_guard(row, snapshot)
            options = {
                "target_preconditions": guard,
                "observed_preconditions": ("target_resolved",),
            }
            fabric = self._call("fabric_api", "GetFabricIndexForPattern", [row["index"]], **options)
            layer = self._call("pattern_api", "GetPatternLayer", [row["index"]], **options)
            if type(fabric) is not int or fabric not in range(count) or type(layer) is not int:
                raise PreservationUnavailable("PRESERVATION_PANEL_STATE_INVALID")
            panels.append(
                {
                    "semantic_id": row["name"],
                    "name": row["name"],
                    "native_index": row["index"],
                    "source_signature": _geometry_signature(row.get("information")),
                    "fabric_name": materials_by_index[fabric]["name"],
                    "layer": layer,
                }
            )
        after, after_identity = self._snapshot()

        def projection(s):
            return {
                kind: [
                    {key: row.get(key) for key in ("index", "name", "information", "fabric_index")}
                    for row in s[kind]
                ]
                for kind in ("patterns", "fabrics")
            }

        if after_identity != identity or digest(projection(snapshot)) != digest(projection(after)):
            raise PreservationUnavailable("PRESERVATION_CAPTURE_CHANGED_DURING_READ")
        if self._call("fabric_api", "GetFabricCount", [False]) != count:
            raise PreservationUnavailable("PRESERVATION_CATALOG_CHANGED")
        for row in materials:
            name = self._call("fabric_api", "GetFabricNameW", [row["native_index"]])
            properties = material_properties(
                self._call("fabric_api", "GetFabricInfo", [row["native_index"]])
            )
            if name != row["name"] or digest(properties) != row["source_signature"]:
                raise PreservationUnavailable("PRESERVATION_CATALOG_CHANGED_DURING_READ")
        for row in panels:
            target = next(
                item for item in after["patterns"] if item["index"] == row["native_index"]
            )
            options = {
                "target_preconditions": self.session.target_guard(target, after),
                "observed_preconditions": ("target_resolved",),
            }
            assigned = self._call(
                "fabric_api", "GetFabricIndexForPattern", [row["native_index"]], **options
            )
            layer = self._call("pattern_api", "GetPatternLayer", [row["native_index"]], **options)
            if (
                type(assigned) is not int
                or assigned not in materials_by_index
                or materials_by_index[assigned]["name"] != row["fabric_name"]
                or type(layer) is not int
                or layer != row["layer"]
            ):
                raise PreservationUnavailable("PRESERVATION_PANEL_CHANGED_DURING_READ")
        return {
            "schema_version": 1,
            "identity": identity,
            "runtime_fingerprint": snapshot["runtime_fingerprint"],
            "materials": materials,
            "panels": panels,
            "colorway_identity": None,
            "diagnostics": diagnostics,
        }, after

    @staticmethod
    def _same_source(saved, now):
        if (
            now["identity"] != saved["identity"]
            or now["runtime_fingerprint"] != saved["runtime_fingerprint"]
        ):
            raise PreservationUnavailable("PRESERVATION_CAPTURE_IDENTITY_CHANGED")
        if len(saved["materials"]) != len(now["materials"]) or len(saved["panels"]) != len(
            now["panels"]
        ):
            raise PreservationUnavailable("PRESERVATION_SCENE_MEMBERSHIP_CHANGED")
        semantic_rebind(saved["materials"], now["materials"])
        indices = semantic_rebind(saved["panels"], now["panels"])
        rows = {row["name"]: row for row in now["panels"]}
        if any(rows[row["name"]]["fabric_name"] != row["fabric_name"] for row in saved["panels"]):
            raise PreservationUnavailable(
                "CURRENT_COLORWAY_IDENTITY_UNOBSERVED_ASSIGNMENT_RESTORE_REFUSED"
            )
        return indices

    def capture(self):
        self._require_settled()
        value, _ = self._observe()
        return PartialPreservationCapture(self, canonical_bytes(value))

    def restore_layers(self, capture):
        """Restore only layers, after exact material projection and panel-geometry rebinding.

        A different assignment is refused before any setter because this host has
        no current-colorway identity. Missing assets are never recreated via ZFab.
        """
        self._require_settled()
        if type(capture) is not PartialPreservationCapture or capture.source is not self:
            raise PreservationUnavailable("PRESERVATION_CAPTURE_SOURCE_INVALID")
        saved = capture.value
        current, _ = self._observe()
        self._same_source(saved, current)
        current_by_name = {row["name"]: row for row in current["panels"]}
        pending = [
            row for row in saved["panels"] if current_by_name[row["name"]]["layer"] != row["layer"]
        ]
        if pending and not self._qualified(("pattern_api", "SetPatternLayer")):
            raise PreservationUnavailable("PRESERVATION_LAYER_SETTER_UNAVAILABLE")
        for row in pending:
            # Freshly verify every material and panel before each setter; never
            # let a stale name/index pair authorize touching another panel.
            now, snapshot = self._observe()
            indices = self._same_source(saved, now)
            target = next(
                item for item in snapshot["patterns"] if item["index"] == indices[row["name"]]
            )
            guard = self.session.target_guard(target, snapshot)
            attempt = {
                "effect_state": "unknown",
                "panel_name": row["name"],
                "native_index": target["index"],
                "expected_layer": row["layer"],
            }
            self._state["effect_state"] = "unknown"
            self._state["attempts"].append(attempt)
            self._active_attempt = attempt
            try:
                self._call(
                    "pattern_api",
                    "SetPatternLayer",
                    [target["index"], row["layer"]],
                    _receipt_field="setter_receipt",
                    target_preconditions=guard,
                    observed_preconditions=("target_resolved",),
                )
                observed_layer = self._call(
                    "pattern_api",
                    "GetPatternLayer",
                    [target["index"]],
                    _receipt_field="readback_receipt",
                    target_preconditions=guard,
                    observed_preconditions=("target_resolved",),
                )
                if type(observed_layer) is not int or observed_layer != row["layer"]:
                    raise PreservationUnavailable("PRESERVATION_LAYER_READBACK_FAILED")
                attempt["effect_state"] = "confirmed"
                self._state["effect_state"] = "applied"
            except BaseException as exc:
                attempt["error"] = {"type": type(exc).__name__, "message": str(exc)}
                raise
            finally:
                self._active_attempt = None
        final, _ = self._observe()
        rebound = self._same_source(saved, final)
        final_by_name = {row["name"]: row for row in final["panels"]}
        if any(
            (final_by_name[row["name"]]["layer"], final_by_name[row["name"]]["fabric_name"])
            != (row["layer"], row["fabric_name"])
            for row in saved["panels"]
        ):
            raise PreservationUnavailable("PRESERVATION_FINAL_READBACK_FAILED")
        return {
            "status": "ok",
            "scope": "panel_layer_restore_readback",
            "panel_indices": rebound,
            "restored_layers": len(pending),
            "material_equivalence_verified": False,
            "current_3d_verified": False,
            "full_reimport_supported": False,
        }

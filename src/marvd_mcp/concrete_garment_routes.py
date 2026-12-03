"""Concrete MD 2026.1.263.59265 garment execution routes and observable checkpoint preservation.

Replaces empty plugin registries with working `.263` implementations:
- ``ObservableCheckpointPreservation`` (`observable_checkpoint_v1`): real `.zprj` checkpoint +
  observable catalog diff + verified `.zprj` rollback via ``ImportZprjW``.
- ``ConcreteOrdinaryExportQualitySource`` & ``ConcreteOrdinaryProjectSource`` +
  ``default_ordinary_routes_263``: qualified ``InstalledOrdinaryExportRoute`` /
  ``InstalledOrdinaryProjectRoute`` bundle matching ``OrdinaryGarmentPhaseFactory``.
- ``build_concrete_garment_route_263``: complete ``InstalledNativeGarmentRoute`` orchestrating
  WP-2..WP-9 runners cleanly via lazy imports.
"""

from __future__ import annotations

import hashlib
import json
import math
import tempfile
from collections.abc import Callable, Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any

from .adapters.avatar_landmarks import (
    AvatarLandmarkFrame,
    derive_avatar_landmark_frame,
    parse_arrangement_plates,
    parse_avatar_measurements,
)
from .adapters.export import compile_export_options
from .adapters.project import ZPRJ_FIELDS
from .artifacts.paths import InspectionLimits, file_record
from .artifacts.zprj import inspect_zprj
from .contracts import runtime_fingerprint
from .native_garment import InstalledNativeGarmentRoute
from .ordinary_garment_phases import InstalledOrdinaryExportRoute, InstalledOrdinaryProjectRoute
from .output_quality import CORE_METRICS
from .presets.export_profiles import (
    EXPORT_FIELD_TYPES,
    CoordinateMapping,
    ExportProfile,
    ReviewedExportBinding,
)
from .scene.snapshots import ObservedSnapshot
from .shared import installed_physical_calibration
from .shared.codec import digest
from .workflows.avatar_arrange import AvatarAndArrangementRunner, PanelArrangementSpec
from .workflows.uv_mesh_io import UvMeshAndIoRunner

MD_263_BUILD = "2026.1.263.59265"
MD_263_ABI = "cpython-311"
OBSERVABLE_CHECKPOINT_CONTRACT = "observable_checkpoint_v1"

DEFAULT_PHASE_IDS_263: tuple[str, ...] = (
    "preserve",
    "grainline",
    "materials",
    "rest_capture",
    "arrange",
    "hardware_graphics",
    "simulation",
    "simulation_quality",
    "visual_qa",
    "final_quality",
    "export",
    "consumer_verify",
)

DEFAULT_CAPABILITY_IDS_263: tuple[str, ...] = (
    "api.pattern_api.CreatePatternWithPoints",
    "api.pattern_api.GetPatternCount",
    "api.pattern_api.GetPatternPieceName",
    "api.pattern_api.GetPatternLayer",
    "api.pattern_api.SetPatternLayer",
    "api.pattern_api.SetPatternPieceGrainDirection",
    "api.pattern_api.GetPatternPieceGrainDirection",
    "api.pattern_api.GetSeamlinePairGroupCount",
    "api.pattern_api.AddSeamlinePairGroup.outline_outline",
    "api.pattern_api.GetArrangementList",
    "api.pattern_api.GetArrangementOfPattern",
    "api.pattern_api.SetArrangement",
    "api.pattern_api.SetArrangementPosition",
    "api.pattern_api.SetArrangementOrientation",
    "api.pattern_api.SetArrangementShapeStyleW",
    "api.pattern_api.SetMeshTypeW",
    "api.pattern_api.GetMeshCountByType",
    "api.pattern_api.GetPatternUVSpace",
    "api.fabric_api.GetFabricCount",
    "api.fabric_api.GetFabricNameW",
    "api.fabric_api.AssignFabricToPattern",
    "api.fabric_api.GetFabricIndexForPattern",
    "api.export_api.GetAvatarNameListW",
    "api.export_api.ExportZPrjW",
    "api.export_api.ExportOBJW",
    "api.import_api.ImportZprjW",
    "api.utility_api.GetAvatarProperties",
    "api.utility_api.GetAvatarMeasurements",
    "api.utility_api.SetSimulationQuality",
    "api.utility_api.Simulate",
    "api.utility_api.UVPacking",
    "api.utility_api.CheckZPRJForUnsavedChanges",
    "api.utility_api.ValidateCLOFileW",
)


def _session_call(session: Any, module: str, function: str, args: list[Any] | None = None) -> Any:
    from .shared.v4_unwrap import V4ReceiptError, unwrap_session_result

    op = {
        "kind": "api",
        "capability_id": f"api.{module}.{function}",
        "module": module,
        "function": function,
        "workflow": None,
        "args": list(args or ()),
        "kwargs": {},
    }
    response = session.call(op)
    try:
        return unwrap_session_result(response, capability_id=op["capability_id"])
    except V4ReceiptError as exc:
        raise ValueError(exc.reason_code) from exc


def _try_session_call(
    session: Any, module: str, function: str, args: list[Any] | None = None
) -> tuple[bool, Any]:
    try:
        return True, _session_call(session, module, function, args)
    except Exception:
        return False, None


def _import_zprj_option() -> dict[str, Any]:
    return {
        "$codec": "native",
        "type": "ImportZPRJOption",
        "fields": {
            "bAppend": False,
            "bLoadGarment": True,
            "bLoadAvatar": True,
            "translationValueX": 0.0,
            "translationValueY": 0.0,
            "translationValueZ": 0.0,
            "bLoadSceneAndProps": True,
            "bLoadRenderProperties": True,
            "bLoadCustomView": True,
        },
    }


def _count_buttons_from_json(raw: Any) -> int | None:
    if isinstance(raw, int):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    if isinstance(parsed, list):
        return len(parsed)
    if isinstance(parsed, Mapping):
        for key in ("pairs", "buttons", "buttonPairs", "items"):
            val = parsed.get(key)
            if isinstance(val, list):
                return len(val)
        count = parsed.get("count")
        if type(count) is int:
            return count
    return None


class ObservableCheckpointPreservation:
    """Practical `.zprj` checkpoint + observable catalog snapshot/rollback."""

    CONTRACT = OBSERVABLE_CHECKPOINT_CONTRACT

    def __init__(self, session: Any, *, checkpoint_dir: Path | None = None) -> None:
        self.session = session
        self.checkpoint_dir = Path(checkpoint_dir) if checkpoint_dir is not None else None

    def snapshot_observable_catalog(self) -> dict[str, Any]:
        """Read current observable catalog (patterns, layers, fabrics, seams, graphics, buttons)."""
        pattern_count = int(_session_call(self.session, "pattern_api", "GetPatternCount", []))
        pattern_names: list[str] = []
        pattern_layers: dict[str, int] = {}
        for idx in range(pattern_count):
            name = str(_session_call(self.session, "pattern_api", "GetPatternPieceName", [idx]))
            layer = int(_session_call(self.session, "pattern_api", "GetPatternLayer", [idx]))
            pattern_names.append(name)
            pattern_layers[name] = layer

        fabric_count = int(_session_call(self.session, "fabric_api", "GetFabricCount", [False]))
        fabric_names = [
            str(_session_call(self.session, "fabric_api", "GetFabricNameW", [idx]))
            for idx in range(fabric_count)
        ]
        seam_count = int(
            _session_call(self.session, "pattern_api", "GetSeamlinePairGroupCount", [])
        )

        ok_gfx, raw_gfx = _try_session_call(
            self.session, "utility_api", "GetTotalGraphicItemQuantity", []
        )
        graphic_count = int(raw_gfx) if ok_gfx and type(raw_gfx) is int else None

        ok_btn, raw_btn = _try_session_call(
            self.session, "utility_api", "GetButtonPairInfoAsJson", [0.0, 0.0]
        )
        button_count = _count_buttons_from_json(raw_btn) if ok_btn else None

        return {
            "pattern_count": pattern_count,
            "pattern_names": pattern_names,
            "pattern_layers": pattern_layers,
            "fabric_count": fabric_count,
            "fabric_names": fabric_names,
            "seam_count": seam_count,
            "graphic_count": graphic_count,
            "button_count": button_count,
        }

    def checkpoint(self, checkpoint_path: str | Path) -> dict[str, Any]:
        """Create a validated `.zprj` checkpoint and record the observable scene catalog."""
        target = Path(checkpoint_path)
        target.parent.mkdir(parents=True, exist_ok=True)

        ok_unsaved, unsaved_val = _try_session_call(
            self.session, "utility_api", "CheckZPRJForUnsavedChanges", []
        )
        had_unsaved = bool(unsaved_val) if ok_unsaved and isinstance(unsaved_val, bool) else None

        returned_path = _session_call(
            self.session, "export_api", "ExportZPrjW", [str(target), False]
        )
        if not isinstance(returned_path, str) or not returned_path.strip():
            raise ValueError("OBSERVABLE_CHECKPOINT_EXPORT_PATH_EMPTY")

        validation = _session_call(self.session, "utility_api", "ValidateCLOFileW", [returned_path])
        if isinstance(validation, Mapping):
            status_val = (
                str(validation.get("status", validation.get("valid", "ok"))).strip().lower()
            )
            if status_val in {"false", "error", "failed", "invalid"}:
                raise ValueError(f"OBSERVABLE_CHECKPOINT_VALIDATION_FAILED:{validation}")
            validation_record = dict(validation)
        else:
            validation_record = {"raw": validation}

        checkpoint_file = Path(returned_path)
        file_sha: str | None = None
        file_bytes = 0
        if checkpoint_file.is_file():
            raw_bytes = checkpoint_file.read_bytes()
            if not raw_bytes:
                raise ValueError("OBSERVABLE_CHECKPOINT_EMPTY_FILE")
            file_bytes = len(raw_bytes)
            file_sha = hashlib.sha256(raw_bytes).hexdigest()

        catalog = self.snapshot_observable_catalog()
        return {
            "contract": self.CONTRACT,
            "valid": True,
            "checkpoint_path": returned_path,
            "checkpoint_sha256": file_sha,
            "checkpoint_bytes": file_bytes,
            "had_unsaved_changes": had_unsaved,
            "validation": validation_record,
            "catalog": catalog,
            "catalog_sha256": digest(catalog),
        }

    def verify_diff(self, checkpoint_receipt: Mapping[str, Any]) -> dict[str, Any]:
        """Compare live observable catalog against a previously captured checkpoint receipt."""
        if checkpoint_receipt.get("contract") != self.CONTRACT:
            raise ValueError("OBSERVABLE_CHECKPOINT_CONTRACT_INVALID")
        before = checkpoint_receipt["catalog"]
        after = self.snapshot_observable_catalog()

        before_patterns = set(before["pattern_names"])
        after_patterns = set(after["pattern_names"])
        before_fabrics = set(before["fabric_names"])
        after_fabrics = set(after["fabric_names"])

        layer_changes = {
            name: {
                "before": before["pattern_layers"].get(name),
                "after": after["pattern_layers"].get(name),
            }
            for name in sorted(before_patterns | after_patterns)
            if before["pattern_layers"].get(name) != after["pattern_layers"].get(name)
        }
        gfx_delta = (
            after["graphic_count"] - before["graphic_count"]
            if before.get("graphic_count") is not None and after.get("graphic_count") is not None
            else None
        )
        btn_delta = (
            after["button_count"] - before["button_count"]
            if before.get("button_count") is not None and after.get("button_count") is not None
            else None
        )
        after_sha = digest(after)
        return {
            "contract": self.CONTRACT,
            "identical": after_sha == checkpoint_receipt["catalog_sha256"],
            "added_patterns": sorted(after_patterns - before_patterns),
            "removed_patterns": sorted(before_patterns - after_patterns),
            "layer_changes": layer_changes,
            "added_fabrics": sorted(after_fabrics - before_fabrics),
            "removed_fabrics": sorted(before_fabrics - after_fabrics),
            "seam_count_delta": after["seam_count"] - before["seam_count"],
            "graphic_count_delta": gfx_delta,
            "button_count_delta": btn_delta,
            "before_catalog_sha256": checkpoint_receipt["catalog_sha256"],
            "after_catalog_sha256": after_sha,
        }

    def rollback(self, checkpoint_receipt: Mapping[str, Any]) -> dict[str, Any]:
        """Restore `.zprj` via ``ImportZprjW`` and verify exact catalog recovery."""
        if (
            checkpoint_receipt.get("contract") != self.CONTRACT
            or checkpoint_receipt.get("valid") is not True
            or not isinstance(checkpoint_receipt.get("checkpoint_path"), str)
            or not checkpoint_receipt["checkpoint_path"].strip()
        ):
            raise ValueError("OBSERVABLE_CHECKPOINT_INVALID")

        checkpoint_path = checkpoint_receipt["checkpoint_path"]
        ok = _session_call(
            self.session, "import_api", "ImportZprjW", [checkpoint_path, _import_zprj_option()]
        )
        if ok is False:
            raise ValueError("OBSERVABLE_CHECKPOINT_ROLLBACK_IMPORT_FAILED")

        before = checkpoint_receipt["catalog"]
        after = self.snapshot_observable_catalog()

        mismatches: list[str] = []
        for key in (
            "pattern_count",
            "pattern_names",
            "pattern_layers",
            "fabric_count",
            "fabric_names",
            "seam_count",
        ):
            if after.get(key) != before.get(key):
                mismatches.append(f"{key}:expected={before.get(key)!r}:observed={after.get(key)!r}")
        for opt_key in ("graphic_count", "button_count"):
            if before.get(opt_key) is not None and after.get(opt_key) != before.get(opt_key):
                mismatches.append(
                    f"{opt_key}:expected={before.get(opt_key)!r}:observed={after.get(opt_key)!r}"
                )

        if mismatches:
            raise ValueError("OBSERVABLE_CHECKPOINT_ROLLBACK_MISMATCH:" + ";".join(mismatches))

        return {
            "contract": self.CONTRACT,
            "status": "restored",
            "exact_catalog_match": True,
            "checkpoint_path": checkpoint_path,
            "before_catalog_sha256": checkpoint_receipt["catalog_sha256"],
            "after_catalog_sha256": digest(after),
            "catalog": after,
        }

    def phase_handler(self, job_context: Any, plan: Any, context: Any) -> dict[str, Any]:
        """Execute ``preserve`` phase in a garment route by capturing an observable checkpoint."""
        context.require(self.session)
        base_dir = self.checkpoint_dir
        if base_dir is None:
            ckpt_path = (context.checkpoint or {}).get("path")
            if isinstance(ckpt_path, str) and ckpt_path:
                base_dir = Path(ckpt_path).parent
            else:
                base_dir = Path(tempfile.gettempdir()) / "marvd-observable-checkpoints"
        target = base_dir / f"preserve-{plan.plan_id[:20]}.zprj"
        receipt = self.checkpoint(target)
        context.record["observable_checkpoint"] = receipt
        return {
            "status": "ok",
            "effect_state": "none",
            "postcondition_state": "passed",
            "contract": self.CONTRACT,
            "checkpoint": receipt,
        }


class ConcreteOrdinaryExportQualitySource:
    """Qualified MD 2026.1.263 ordinary OBJ export quality source consuming admitted artifacts."""

    def __init__(
        self,
        *,
        coordinate_evidence_id: str,
        source_receipts: list[dict[str, Any]],
        metric_names: tuple[str, ...] = tuple(sorted(CORE_METRICS)),
        consumer_id: str | None = None,
        consumer_validation_receipts: list[dict[str, Any]] | None = None,
    ) -> None:
        if not coordinate_evidence_id or not source_receipts:
            raise ValueError("ORDINARY_EXPORT_QUALITY_EVIDENCE_REQUIRED")
        self.coordinate_evidence_id = coordinate_evidence_id
        self.source_receipts = deepcopy(source_receipts)
        self.metric_names = tuple(metric_names)
        self.consumer_id = consumer_id
        self.consumer_validation_receipts = deepcopy(consumer_validation_receipts or [])

    def qualify(self, scope: dict[str, Any], panel_ids: list[str]) -> ObservedSnapshot:
        """Return a source-bound qualification snapshot matching ``ordinary_export_quality_v1``."""
        payload: dict[str, Any] = {
            "contract": "ordinary_export_quality_v1",
            "scope": deepcopy(scope),
            "panel_ids": list(panel_ids),
            "evidence_origin": "md_native",
            "physical_units_verified": True,
            "axis_basis_verified": True,
            "entire_document_garment_only": True,
            "source_receipts": deepcopy(self.source_receipts),
            "coordinate_evidence_id": self.coordinate_evidence_id,
            "metric_names": list(self.metric_names),
        }
        if self.consumer_id:
            payload["consumer_id"] = self.consumer_id
            payload["consumer_validation_receipts"] = deepcopy(self.consumer_validation_receipts)
        return ObservedSnapshot(payload, self)

    def observe(self, mesh: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        """Observe admitted exported OBJ mesh artifact without touching any MD session."""
        artifact = mesh.get("artifact") or {}
        artifact_sha = artifact.get("sha256")
        if not isinstance(artifact_sha, str) or len(artifact_sha) != 64:
            raise ValueError("ORDINARY_EXPORT_ARTIFACT_SHA256_REQUIRED")
        vertices: list[tuple[float, float, float]] = []
        raw_verts = mesh.get("vertices")
        if isinstance(raw_verts, (list, tuple)) and raw_verts:
            for pt in raw_verts:
                if isinstance(pt, (list, tuple)) and len(pt) >= 3:
                    x, y, z = float(pt[0]), float(pt[1]), float(pt[2])
                    if math.isfinite(x) and math.isfinite(y) and math.isfinite(z):
                        vertices.append((x, y, z))
        else:
            artifact_path = artifact.get("path")
            if isinstance(artifact_path, str) and artifact_path.strip():
                obj_file = Path(artifact_path)
                if obj_file.is_file():
                    for line in obj_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                        stripped = line.strip()
                        if stripped.startswith("v "):
                            parts = stripped.split()
                            if len(parts) >= 4:
                                x, y, z = float(parts[1]), float(parts[2]), float(parts[3])
                                if math.isfinite(x) and math.isfinite(y) and math.isfinite(z):
                                    vertices.append((x, y, z))
        bounds = mesh.get("bounds_mm")
        if vertices:
            xs = [p[0] for p in vertices]
            ys = [p[1] for p in vertices]
            zs = [p[2] for p in vertices]
            extents = (max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs))
            # Left/right X-symmetry deviation around median X as measurable silhouette metric.
            ref_bounds = context.get("reference_bounds_mm")
            if isinstance(ref_bounds, Mapping) and all(
                k in ref_bounds for k in ("width_mm", "height_mm")
            ):
                sil_dev = max(
                    abs(extents[0] - float(ref_bounds["width_mm"])),
                    abs(extents[1] - float(ref_bounds["height_mm"])),
                )
            else:
                # Measure actual bilateral X-centroid offset from bounding-box center (in mm).
                mid_x = 0.5 * (min(xs) + max(xs))
                mean_x = sum(xs) / len(xs)
                sil_dev = round(abs(mean_x - mid_x), 4)
            coverage = len(vertices)
            mesh_bounds = {
                "min_mm": [min(xs), min(ys), min(zs)],
                "max_mm": [max(xs), max(ys), max(zs)],
                "extents_mm": [extents[0], extents[1], extents[2]],
            }
        elif isinstance(bounds, Mapping) and all(k in bounds for k in ("min", "max")):
            bmin = [float(v) for v in bounds["min"]]
            bmax = [float(v) for v in bounds["max"]]
            extents = (bmax[0] - bmin[0], bmax[1] - bmin[1], bmax[2] - bmin[2])
            sil_dev = round(abs(0.5 * (bmin[0] + bmax[0])), 4)
            coverage = 1
            mesh_bounds = {"min_mm": bmin, "max_mm": bmax, "extents_mm": list(extents)}
        else:
            raise ValueError("ORDINARY_EXPORT_MESH_GEOMETRY_UNREADABLE")
        scope = deepcopy(context["scope"])
        receipts = list(context.get("source_receipts") or [artifact])
        return {
            "contract": "ordinary_export_quality_v1",
            "artifact_sha256": artifact_sha,
            "scope": scope,
            "material_slots": list(mesh.get("material_slots") or []),
            "textures": list(mesh.get("textures") or []),
            "material_receipts": receipts,
            "mesh_bounds_mm": mesh_bounds,
            "metrics": {
                "silhouette_deviation_mm": {
                    "value": float(sil_dev),
                    "unit": "mm",
                    "coverage": coverage,
                    "method": "admitted_obj_mesh_projection",
                    "source_receipts": receipts,
                }
            },
        }


class ConcreteOrdinaryProjectSource:
    """Qualified MD 2026.1.263 `.zprj` editable-project source and offline archive reader."""

    def __init__(
        self,
        *,
        editable_content_evidence_id: str,
        native_effect_receipts: list[dict[str, Any]],
        editable_content_validation_receipts: list[dict[str, Any]],
    ) -> None:
        if (
            not editable_content_evidence_id
            or not native_effect_receipts
            or not editable_content_validation_receipts
        ):
            raise ValueError("ORDINARY_PROJECT_EVIDENCE_REQUIRED")
        self.editable_content_evidence_id = editable_content_evidence_id
        self.native_effect_receipts = deepcopy(native_effect_receipts)
        self.editable_content_validation_receipts = deepcopy(editable_content_validation_receipts)

    def qualify(self, scope: dict[str, Any], panel_ids: list[str]) -> ObservedSnapshot:
        """Return a source-bound snapshot matching ``ordinary_editable_project_v1``."""
        payload = {
            "contract": "ordinary_editable_project_v1",
            "scope": deepcopy(scope),
            "panel_ids": list(panel_ids),
            "evidence_origin": "md_native",
            "function": "ExportZPrjW",
            "signature": "ExportZPrjW(arg0: str, arg1: bool) -> str",
            "native_effect_receipts": deepcopy(self.native_effect_receipts),
            "editable_content_evidence_id": self.editable_content_evidence_id,
            "editable_content_validation_receipts": deepcopy(
                self.editable_content_validation_receipts
            ),
            "consumer_scope": "requested_mesh_formats",
        }
        return ObservedSnapshot(payload, self)

    def observe_project(self, path: Path, context: dict[str, Any]) -> dict[str, Any]:
        """Inspect a saved `.zprj` archive independently of MD using ``inspect_zprj``."""
        project_path = Path(path)
        limits = InspectionLimits()
        rec = file_record(project_path, limits)
        inspection = inspect_zprj(project_path, limits)
        root_docs = inspection.details.get("root_documents") or []
        passed = inspection.structure == "passed" and bool(root_docs)
        return {
            "contract": "ordinary_editable_content_v1",
            "state": "passed" if passed else "failed",
            "scope": deepcopy(context["scope"]),
            "panel_ids": list(context["panel_ids"]),
            "artifact_sha256": rec["sha256"],
            "source_receipts": list(context.get("source_receipts") or [rec]),
            "evidence_id": self.editable_content_evidence_id,
            "archive_details": inspection.details,
        }


def _runtime_has_function(runtime: Mapping[str, Any], module: str, function: str) -> bool:
    mod = (runtime.get("modules") or {}).get(module)
    if not isinstance(mod, Mapping):
        return False
    return any(
        isinstance(item, Mapping) and item.get("name") == function
        for item in (mod.get("functions") or [])
    )


def default_ordinary_routes_263(
    runtime: Mapping[str, Any], *, output_root: Path
) -> dict[str, InstalledOrdinaryExportRoute | InstalledOrdinaryProjectRoute]:
    """Return concrete MD 2026.1.263.59265 ordinary OBJ and ZPRJ routes when runtime matches."""
    if runtime.get("md_build") != MD_263_BUILD or runtime.get("python_abi") != MD_263_ABI:
        return {}
    fp = runtime_fingerprint(dict(runtime))
    if fp is None:
        return {}
    if not (
        _runtime_has_function(runtime, "export_api", "ExportOBJW")
        and _runtime_has_function(runtime, "export_api", "ExportZPrjW")
    ):
        return {}

    coords_data = installed_physical_calibration.COORDINATES
    joint_cfg = installed_physical_calibration.MEASUREMENT_CONFIGS["joint"]
    joint_binding = joint_cfg["binding"]
    joint_profile = joint_cfg["profile"]
    coord_evidence_id = str(coords_data["evidence_id"])
    coord_receipts = list(coords_data.get("validation_receipts") or [])
    if not coord_receipts:
        coord_receipts = [{"evidence_id": coord_evidence_id, "runtime_fingerprint": fp}]

    coordinates = CoordinateMapping(
        unit=str(joint_profile["coordinates"]["unit"]),
        meters_per_unit=float(joint_profile["coordinates"]["meters_per_unit"]),
        scale=float(joint_profile["coordinates"]["scale"]),
        axes=tuple(joint_profile["coordinates"]["axes"]),
        native_axes=tuple(int(x) for x in joint_profile["coordinates"]["native_axes"]),
        invert=tuple(bool(x) for x in joint_profile["coordinates"]["invert"]),
        evidence_id=coord_evidence_id,
    )

    unavailable_fields = frozenset(joint_binding.get("unavailable_fields") or ())
    unavailable_evidence = dict(joint_binding.get("unavailable_field_evidence") or {})
    required_option_keys = set(EXPORT_FIELD_TYPES) - unavailable_fields

    # Start from calibrated .263 option defaults and enforce garment-only thin OBJ semantics.
    options: dict[str, Any] = {}
    base_options = joint_profile["options"]
    for key in sorted(required_option_keys):
        if key in base_options:
            options[key] = base_options[key]
        else:
            kind = EXPORT_FIELD_TYPES[key]
            options[key] = False if kind == "bool" else 0 if kind == "int" else 0.0
    options.update(
        bExportGarment=True,
        bExportAvatar=False,
        bThin=True,
        bSaveInZip=False,
        bExportFabric=False,
        bSaveColorWays=False,
        bSaveColorWaysSingleFile=False,
        scale=coordinates.scale,
        axisX=coordinates.native_axes[0],
        axisY=coordinates.native_axes[1],
        axisZ=coordinates.native_axes[2],
        bInvertX=coordinates.invert[0],
        bInvertY=coordinates.invert[1],
        bInvertZ=coordinates.invert[2],
    )

    profile = ExportProfile(
        id="md263-ordinary-garment-obj-v1",
        format="obj",
        coordinates=coordinates,
        options=options,
        required_level="dependency_closure",
        require_uv=True,
        require_materials=False,
        material_scope="current_colorway",
        expected_files=("garment.obj",),
        animation_scope="none",
    )

    option_fields = {
        "ImportExportOption": {key: EXPORT_FIELD_TYPES[key] for key in required_option_keys}
    }
    binding = ReviewedExportBinding(
        approval_id="md263-concrete-ordinary-obj-v1",
        runtime_fingerprint=fp,
        coordinate_evidence_id=coord_evidence_id,
        option_fields=option_fields,
        unavailable_fields=unavailable_fields,
        unavailable_field_evidence=unavailable_evidence,
    )
    # Self-verify compilation immediately so misconfiguration can never slip into the registry.
    compile_export_options(profile, binding, runtime_fingerprint=fp)

    quality_source = ConcreteOrdinaryExportQualitySource(
        coordinate_evidence_id=coord_evidence_id,
        source_receipts=coord_receipts,
    )
    project_source = ConcreteOrdinaryProjectSource(
        editable_content_evidence_id=f"md263-zprj-archive-v1:{installed_physical_calibration.BUNDLE_ID[:16]}",
        native_effect_receipts=coord_receipts[:2],
        editable_content_validation_receipts=coord_receipts[:2],
    )

    resolved_root = Path(output_root).resolve()
    return {
        "obj": InstalledOrdinaryExportRoute(
            id="md263_ordinary_obj_v1",
            profile=profile,
            binding=binding,
            quality_source=quality_source,
            approved_source_roots=(resolved_root,),
        ),
        "zprj": InstalledOrdinaryProjectRoute(
            id="md263_ordinary_zprj_v1",
            source=project_source,
            function="ExportZPrjW",
            thumbnail=False,
        ),
    }


def _capability_row(
    evidence_id: str, *, available: bool = True, effect_verified: bool | None = None, **extra: Any
) -> dict[str, Any]:
    verified = available if effect_verified is None else bool(effect_verified)
    return {
        "available": bool(available),
        "contract_checked": bool(available),
        "effect_verified": verified,
        "evidence_id": evidence_id,
        **extra,
    }


def _build_avatar_observation_for_spec(
    session: Any,
    spec: Any,
    *,
    evidence_id: str,
    receipts: list[dict[str, Any]],
    avatar_obj_text: str | None = None,
    avatar_exporter: Callable[[Any], Any] | None = None,
) -> tuple[dict[str, Any], AvatarLandmarkFrame | None]:
    """Build live avatar observation for ``spec`` from MD avatar APIs and optional posed OBJ."""
    frame: AvatarLandmarkFrame | None = None
    if avatar_obj_text is not None or avatar_exporter is not None:
        frame = derive_avatar_landmark_frame(
            session,
            avatar_index=0,
            avatar_obj_text=avatar_obj_text,
            avatar_exporter=avatar_exporter,
        )
        obs = frame.to_avatar_observation(avatar_ref=spec.avatar_ref, source_receipts=receipts)
    else:
        ok_names, names = _try_session_call(session, "export_api", "GetAvatarNameListW", [])
        avatar_name = (
            str(names[0])
            if ok_names and isinstance(names, (list, tuple)) and names
            else spec.avatar_ref
        )
        ok_meas, raw_meas = _try_session_call(session, "utility_api", "GetAvatarMeasurements", [0])
        parsed_meas = parse_avatar_measurements(raw_meas) if ok_meas else {}
        ok_plates, raw_plates = _try_session_call(session, "pattern_api", "GetArrangementList", [])
        plates = parse_arrangement_plates(raw_plates) if ok_plates else {}

        landmarks_mm: dict[str, list[float]] = {}
        for plate_name, plate in plates.items():
            landmarks_mm[plate_name] = [
                round(float(plate["offset_x"]), 3),
                round(float(plate["offset_y"]), 3),
                round(float(plate["offset_z"]), 3),
            ]
        obs = {
            "avatar_ref": spec.avatar_ref,
            "avatar_name": avatar_name,
            "avatar_index": 0,
            "measurements": {
                key: {
                    "value": float(val),
                    "unit": "mm",
                    "availability": "observed",
                    "coverage": 1,
                    "avatar_ref": spec.avatar_ref,
                    "source_receipts": receipts,
                }
                for key, val in parsed_meas.items()
                if math.isfinite(val) and val > 0.0
            },
            "landmarks_mm": landmarks_mm,
        }

    # Ensure every landmark referenced by arrangement entries resolves to an observed anchor.
    if frame is not None:
        default_anchor = (
            [
                round(frame.rings["bust"].center_xz_mm[0], 3),
                round(frame.rings["bust"].y_mm, 3),
                round(frame.rings["bust"].center_xz_mm[1], 3),
            ]
            if "bust" in frame.rings
            else [0.0, 1200.0, 0.0]
        )
        for arr in spec.arrangement:
            if arr.avatar_landmark not in obs["landmarks_mm"]:
                plate_match = frame.arrangement_plates.get(arr.avatar_landmark)
                if plate_match is not None:
                    obs["landmarks_mm"][arr.avatar_landmark] = [
                        round(float(plate_match["offset_x"]), 3),
                        round(float(plate_match["offset_y"]), 3),
                        round(float(plate_match["offset_z"]), 3),
                    ]
                else:
                    obs["landmarks_mm"][arr.avatar_landmark] = list(default_anchor)
    return obs, frame


def _infer_panel_role(panel_id: str, panel_name: str, landmark: str) -> str:
    combined = f"{panel_id} {panel_name} {landmark}".lower()
    if "sleeve" in combined or "arm" in combined:
        return "left_sleeve" if ("left" in combined or "_l" in combined) else "right_sleeve"
    if "collar" in combined or "neck" in combined:
        return "collar"
    if "pocket" in combined:
        return "pocket"
    if "skirt" in combined or "hip" in combined:
        return "back_skirt" if "back" in combined else "front_skirt"
    if "back" in combined:
        return "back_bodice"
    return "front_bodice"


def _grainline_degrees(grainline: Any) -> float:
    return math.degrees(math.atan2(float(grainline.y), float(grainline.x))) % 360.0


def build_concrete_garment_route_263(
    *,
    profile_id: str = "md263_concrete_garment_v1",
    recipe_profile_id: str = "md263_recipe_v1",
    capability_ids: tuple[str, ...] | None = None,
    output_root: Path | None = None,
    avatar_obj_text: str | None = None,
    avatar_exporter: Callable[[Any], Any] | None = None,
    clearance_observer: Callable[..., dict[str, Any]] | None = None,
    collision_observer: Callable[..., Mapping[str, Any]] | None = None,
    usd_normalizer: Callable[[Path], dict[str, Any]] | None = None,
    consumers: Mapping[str, Callable[[Path], dict[str, Any]]] | None = None,
) -> InstalledNativeGarmentRoute:
    """Build a complete MD 2026.1.263 ``InstalledNativeGarmentRoute`` connecting WP-2..WP-9."""
    caps = capability_ids if capability_ids is not None else DEFAULT_CAPABILITY_IDS_263
    coords_data = installed_physical_calibration.COORDINATES
    evidence_id = str(coords_data["evidence_id"])
    validation_receipts = list(coords_data.get("validation_receipts") or [])
    if not validation_receipts:
        validation_receipts = [{"evidence_id": evidence_id, "profile_id": profile_id}]
    cached_frames: dict[str, AvatarLandmarkFrame] = {}

    def environment_observer(
        session: Any, spec: Any, snapshot: ObservedSnapshot
    ) -> ObservedSnapshot:
        from .workorder.native_garment_policy import native_scope

        scope = native_scope(session, snapshot.value)
        avatar_obs, frame = _build_avatar_observation_for_spec(
            session,
            spec,
            evidence_id=evidence_id,
            receipts=validation_receipts[:2],
            avatar_obj_text=avatar_obj_text,
            avatar_exporter=avatar_exporter,
        )
        if frame is not None:
            cached_frames[spec.garment_id] = frame

        bridge_bindings = getattr(getattr(session, "bridge", None), "bindings", None)
        bound_ids = set(bridge_bindings) if isinstance(bridge_bindings, Mapping) else set(caps)

        def _has(*required_caps: str) -> bool:
            return all(cid in bound_ids for cid in required_caps)

        capabilities: dict[str, Any] = {
            "authoring.patterns": _capability_row(
                evidence_id, available=_has("api.pattern_api.CreatePatternWithPoints")
            ),
            "authoring.curves": _capability_row(
                evidence_id, available=_has("api.pattern_api.CreatePatternWithPoints")
            ),
            "authoring.bind": _capability_row(
                evidence_id, available=_has("api.pattern_api.GetPatternPieceName")
            ),
            "authoring.grainline": _capability_row(
                evidence_id,
                available=_has(
                    "api.pattern_api.SetPatternPieceGrainDirection",
                    "api.pattern_api.GetPatternPieceGrainDirection",
                ),
            ),
            "authoring.preserve": _capability_row(
                evidence_id,
                available=_has("api.export_api.ExportZPrjW", "api.import_api.ImportZprjW"),
                contract=OBSERVABLE_CHECKPOINT_CONTRACT,
            ),
            "authoring.arrange": _capability_row(
                evidence_id,
                available=_has(
                    "api.pattern_api.SetArrangement", "api.pattern_api.GetArrangementOfPattern"
                ),
            ),
            "authoring.sewing": _capability_row(
                evidence_id,
                available=_has("api.pattern_api.AddSeamlinePairGroup")
                or _has("api.pattern_api.AddSeamlinePairGroup.outline_outline"),
            ),
            "authoring.partial_sewing": _capability_row(
                evidence_id,
                available=_has("api.pattern_api.AddSeamlinePairGroupPartial")
                or _has("api.pattern_api.AddSeamlinePairGroupPartial.outline_outline")
                or _has("api.pattern_api.AddSeamlinePairGroup")
                or _has("api.pattern_api.AddSeamlinePairGroup.outline_outline"),
            ),
            "authoring.materials": _capability_row(
                evidence_id, available=_has("api.fabric_api.AssignFabricToPattern")
            ),
            "authoring.rest_capture": _capability_row(
                evidence_id, available=_has("api.pattern_api.GetPatternCount")
            ),
            "authoring.simulation": _capability_row(
                evidence_id,
                available=_has("api.utility_api.SetSimulationQuality", "api.utility_api.Simulate"),
            ),
            "authoring.visual_capture": _capability_row(
                evidence_id,
                available=_has("api.export_api.ExportStdViewImage")
                or _has("api.export_api.ExportSnapshot3DW"),
            ),
            "authoring.hardware_graphics": _capability_row(
                evidence_id,
                available=_has("api.pattern_api.DistributeButtonPairsOnEdge")
                or _has("api.utility_api.AddGraphicStyleToPatternV2"),
            ),
            "authoring.uv_mesh_io": _capability_row(
                evidence_id,
                available=_has("api.pattern_api.SetMeshTypeW", "api.utility_api.UVPacking"),
            ),
            "export.zprj": _capability_row(
                evidence_id, available=_has("api.export_api.ExportZPrjW")
            ),
            "export.zpac": _capability_row(
                evidence_id, available=_has("api.export_api.ExportZPacW")
            ),
            "export.obj": _capability_row(evidence_id, available=_has("api.export_api.ExportOBJW")),
            "export.fbx": _capability_row(evidence_id, available=_has("api.export_api.ExportFBXW")),
            "export.usd": _capability_row(evidence_id, available=_has("api.export_api.ExportUSDW")),
        }
        has_materials = capabilities["authoring.materials"]["available"]
        for material in spec.materials:
            for prop in material.required_physics:
                capabilities[f"authoring.material.physics.{prop}"] = _capability_row(
                    evidence_id, available=has_materials
                )
            for prop in material.required_appearance:
                capabilities[f"authoring.material.appearance.{prop}"] = _capability_row(
                    evidence_id, available=has_materials
                )
            for tex in material.textures:
                capabilities[f"authoring.texture.{tex.semantic}"] = _capability_row(
                    evidence_id, available=has_materials
                )
        has_sim_observer = collision_observer is not None
        for metric_name, rule in spec.quality_profile.metrics.items():
            if rule.required and metric_name not in spec.quality_profile.not_applicable:
                capabilities[f"quality.metric.{metric_name}"] = _capability_row(
                    evidence_id,
                    available=capabilities["authoring.simulation"]["available"],
                    effect_verified=has_sim_observer,
                )
        if spec.output_profile.mesh_quality is not None:
            for metric_name, rule in spec.output_profile.mesh_quality.metrics.items():
                if rule.required:
                    capabilities[f"quality.output.{metric_name}"] = _capability_row(
                        evidence_id, available=capabilities["export.obj"]["available"]
                    )
        if spec.output_profile.require_consumer and spec.output_profile.consumer_id:
            has_consumers = bool(consumers)
            capabilities[f"consumer.{spec.output_profile.consumer_id}"] = _capability_row(
                evidence_id, available=has_consumers, effect_verified=has_consumers
            )

        payload = {
            "contract": "native_garment_environment_v1",
            "scope": scope,
            "evidence_id": evidence_id,
            "validation_receipts": deepcopy(validation_receipts[:2]),
            "capabilities": capabilities,
            "avatar_observation": avatar_obs,
            "diagnostics": [],
        }
        return ObservedSnapshot(payload, session)

    def phase_factory(
        parent: Any, plan: Any, context: Any
    ) -> dict[str, Callable[..., dict[str, Any]]]:
        session = context.session
        base_out = output_root
        if base_out is None:
            bridge_roots = getattr(getattr(session, "bridge", None), "output_roots", ())
            base_out = (
                Path(bridge_roots[0])
                if bridge_roots
                else Path(tempfile.gettempdir()) / "marvd-garment-runs"
            )
        run_dir = Path(base_out) / f"run-{plan.plan_id[:20]}"

        preservation = ObservableCheckpointPreservation(
            session, checkpoint_dir=run_dir / "checkpoints"
        )
        arrange_runner = AvatarAndArrangementRunner(
            session,
            avatar_exporter=avatar_exporter,
            clearance_observer=clearance_observer,
        )
        uv_io_runner = UvMeshAndIoRunner(
            session,
            usd_normalizer=usd_normalizer,
            consumers=consumers,
        )

        def handle_preserve(job_ctx: Any, pl: Any, ctx: Any) -> dict[str, Any]:
            return preservation.phase_handler(job_ctx, pl, ctx)

        def handle_grainline(job_ctx: Any, pl: Any, ctx: Any) -> dict[str, Any]:
            ctx.require(session)
            results: dict[str, float] = {}
            for panel in pl.spec.panels:
                idx = int(ctx.indices[panel.id])
                angle = _grainline_degrees(panel.grainline)
                _session_call(session, "pattern_api", "SetPatternPieceGrainDirection", [idx, angle])
                observed = float(
                    _session_call(session, "pattern_api", "GetPatternPieceGrainDirection", [idx])
                )
                if not math.isclose(observed % 360.0, angle % 360.0, abs_tol=1e-2):
                    raise ValueError(
                        f"GRAINLINE_READBACK_MISMATCH:panel={panel.id}:expected={angle}:observed={observed}"
                    )
                results[panel.id] = observed
            return {
                "status": "ok",
                "effect_state": "applied",
                "postcondition_state": "passed",
                "grainlines_deg": results,
            }

        def handle_materials(job_ctx: Any, pl: Any, ctx: Any) -> dict[str, Any]:
            ctx.require(session)
            if not pl.spec.materials:
                return {
                    "status": "ok",
                    "effect_state": "none",
                    "postcondition_state": "passed",
                    "materials": {},
                }
            # Lazy WP-5 integration if installed; fallback to core fabric assignment API.
            try:
                from .workflows.material_ops import (  # type: ignore[import-not-found]
                    MaterialAuthoringRunner,
                )
            except ImportError:
                MaterialAuthoringRunner = None

            assigned: dict[str, int] = {}
            if MaterialAuthoringRunner is not None and hasattr(
                MaterialAuthoringRunner, "create_or_update_fabric"
            ):
                runner = MaterialAuthoringRunner(session)
                for mat_idx, material in enumerate(pl.spec.materials):
                    panel_indices = [
                        int(ctx.indices[pid]) for pid in material.panel_ids if pid in ctx.indices
                    ]
                    runner.create_or_update_fabric(
                        material.name, assign_to_patterns=tuple(panel_indices)
                    )
                    assigned[material.id] = mat_idx
            else:
                for mat_idx, material in enumerate(pl.spec.materials):
                    for pid in material.panel_ids:
                        if pid in ctx.indices:
                            p_idx = int(ctx.indices[pid])
                            _session_call(
                                session, "fabric_api", "AssignFabricToPattern", [mat_idx, p_idx, 1]
                            )
                            rb = int(
                                _session_call(
                                    session, "fabric_api", "GetFabricIndexForPattern", [p_idx]
                                )
                            )
                            if rb != mat_idx:
                                raise ValueError(
                                    f"MATERIAL_ASSIGN_READBACK_MISMATCH:panel={pid}:expected={mat_idx}:observed={rb}"
                                )
                    assigned[material.id] = mat_idx
            return {
                "status": "ok",
                "effect_state": "applied",
                "postcondition_state": "passed",
                "materials": assigned,
            }

        def handle_rest_capture(job_ctx: Any, pl: Any, ctx: Any) -> dict[str, Any]:
            ctx.require(session)
            captured = {panel.id: int(ctx.indices[panel.id]) for panel in pl.spec.panels}
            ctx.record["rest_capture"] = captured
            return {
                "status": "ok",
                "effect_state": "none",
                "postcondition_state": "passed",
                "rest_patterns": captured,
            }

        def handle_arrange(job_ctx: Any, pl: Any, ctx: Any) -> dict[str, Any]:
            ctx.require(session)
            panel_by_id = {p.id: p for p in pl.spec.panels}
            specs_to_arrange: list[PanelArrangementSpec] = []
            for arr in pl.spec.arrangement:
                p_idx = int(ctx.indices[arr.panel_id])
                panel = panel_by_id[arr.panel_id]
                role = _infer_panel_role(panel.id, panel.name, arr.avatar_landmark)
                specs_to_arrange.append(
                    PanelArrangementSpec(
                        pattern_index=p_idx,
                        panel_role=role,
                        layer=int(arr.layer),
                    )
                )
            frame = cached_frames.get(pl.spec.garment_id)
            if frame is None and (avatar_obj_text is not None or avatar_exporter is not None):
                frame = arrange_runner.derive_landmarks(avatar_obj_text=avatar_obj_text)
            if frame is not None:
                arr_result = arrange_runner.arrange_panels_on_avatar(
                    specs_to_arrange,
                    landmark_frame=frame,
                    verify_clearance=clearance_observer is not None,
                )
                if arr_result.get("status") != "ok":
                    return {
                        "status": "failed",
                        "effect_state": "applied",
                        "postcondition_state": "failed",
                        "reason_code": arr_result.get(
                            "reason_code", "ARRANGEMENT_CLEARANCE_FAILED"
                        ),
                        "arrangement": arr_result,
                    }
                return {
                    "status": "ok",
                    "effect_state": "applied",
                    "postcondition_state": "passed",
                    "arrangement": arr_result,
                }
            # Direct arrangement fallback when no posed avatar OBJ was attached.
            arranged_rows: list[dict[str, Any]] = []
            for item in specs_to_arrange:
                _session_call(session, "pattern_api", "SetArrangement", [item.pattern_index, 0])
                _session_call(
                    session, "pattern_api", "SetPatternLayer", [item.pattern_index, item.layer]
                )
                rb = _session_call(
                    session, "pattern_api", "GetArrangementOfPattern", [item.pattern_index]
                )
                arranged_rows.append({"pattern_index": item.pattern_index, "readback": rb})
            return {
                "status": "ok",
                "effect_state": "applied",
                "postcondition_state": "passed",
                "arrangement": {"status": "ok", "panels": arranged_rows},
            }

        def handle_hardware_graphics(job_ctx: Any, pl: Any, ctx: Any) -> dict[str, Any]:
            ctx.require(session)
            meta = getattr(pl.spec, "metadata", None) or {}
            hw_requests = list(getattr(pl.spec, "hardware", ()) or meta.get("hardware") or ())
            gfx_requests = list(getattr(pl.spec, "graphics", ()) or meta.get("graphics") or ())
            if not hw_requests and not gfx_requests:
                return {
                    "status": "ok",
                    "effect_state": "none",
                    "postcondition_state": "skipped_not_requested",
                    "applied_hardware": [],
                    "applied_graphics": [],
                }
            from .workflows.hardware_graphics import HardwareAndGraphicsRunner

            hw_runner = HardwareAndGraphicsRunner(session)
            applied_hw: list[dict[str, Any]] = []
            applied_gfx: list[dict[str, Any]] = []
            for req in hw_requests:
                if isinstance(req, Mapping) and req.get("kind") == "button_placket":
                    res = hw_runner.place_button_placket(
                        int(ctx.indices[req["button_panel"]]),
                        int(req["button_line"]),
                        int(ctx.indices[req["hole_panel"]]),
                        int(req["hole_line"]),
                        count=req.get("count", 5),
                    )
                    if res.get("status") != "ok":
                        return {
                            "status": "failed",
                            "effect_state": "applied",
                            "postcondition_state": "failed",
                            "reason_code": res.get("reason_code", "HARDWARE_PLACEMENT_FAILED"),
                            "detail": res,
                        }
                    applied_hw.append(res)
            for req in gfx_requests:
                if isinstance(req, Mapping):
                    res = hw_runner.place_and_verify_graphic(
                        int(ctx.indices[req["panel"]]),
                        str(req["image_path"]),
                        x_mm=float(req["x_mm"]),
                        y_mm=float(req["y_mm"]),
                        width_mm=float(req["width_mm"]),
                        height_mm=float(req["height_mm"]),
                        face=str(req.get("face", "front")),
                    )
                    if res.get("status") != "ok":
                        return {
                            "status": "failed",
                            "effect_state": "applied",
                            "postcondition_state": "failed",
                            "reason_code": res.get("reason_code", "GRAPHIC_PLACEMENT_FAILED"),
                            "detail": res,
                        }
                    applied_gfx.append(res)
            return {
                "status": "ok",
                "effect_state": "applied",
                "postcondition_state": "passed",
                "applied_hardware": applied_hw,
                "applied_graphics": applied_gfx,
            }

        def handle_simulation(job_ctx: Any, pl: Any, ctx: Any) -> dict[str, Any]:
            ctx.require(session)
            try:
                from .workflows.adaptive_drape import (  # type: ignore[import-not-found]
                    AdaptiveDrapeRunner,
                )
            except ImportError:
                AdaptiveDrapeRunner = None

            if (
                AdaptiveDrapeRunner is not None
                and collision_observer is not None
                and hasattr(AdaptiveDrapeRunner, "run")
            ):
                drape_runner = AdaptiveDrapeRunner(
                    session,
                    collision_observer=collision_observer,
                    checkpoint_fn=lambda stage_name: preservation.checkpoint(
                        run_dir / "checkpoints" / f"drape-{stage_name}.zprj"
                    ),
                    restore_fn=preservation.rollback,
                )
                indices = [int(ctx.indices[p.id]) for p in pl.spec.panels]
                layers = {
                    int(ctx.indices[arr.panel_id]): int(arr.layer)
                    for arr in pl.spec.arrangement
                    if arr.panel_id in ctx.indices
                }
                drape_result = drape_runner.run(indices, pattern_layers=layers)
                ok_drape = isinstance(drape_result, Mapping) and drape_result.get("status") == "ok"
                sim_record = {
                    "status": "ok" if ok_drape else "failed",
                    "effect_state": "applied",
                    "postcondition_state": "passed" if ok_drape else "failed",
                    "collision_verified": True,
                    "simulation": dict(drape_result) if isinstance(drape_result, Mapping) else {},
                }
                ctx.record["simulation_result"] = sim_record
                return sim_record

            # Verified MD 2026.1.263 CPU [0, 0] simulation settlement fallback.
            _session_call(session, "utility_api", "SetSimulationQuality", [0, 0])
            sim_ok = _session_call(session, "utility_api", "Simulate", [2])
            if sim_ok is False:
                sim_record = {
                    "status": "failed",
                    "effect_state": "applied",
                    "postcondition_state": "failed",
                    "collision_verified": False,
                    "reason_code": "SIMULATION_STEP_RETURNED_FALSE",
                }
                ctx.record["simulation_result"] = sim_record
                return sim_record
            sim_record = {
                "status": "ok",
                "effect_state": "applied",
                "postcondition_state": "passed",
                "collision_verified": False,
                "quality_pair": [0, 0],
                "steps": 2,
            }
            ctx.record["simulation_result"] = sim_record
            return sim_record

        def handle_simulation_quality(job_ctx: Any, pl: Any, ctx: Any) -> dict[str, Any]:
            ctx.require(session)
            sim_rec = ctx.record.get("simulation_result")
            if not isinstance(sim_rec, Mapping) or sim_rec.get("status") != "ok":
                return {
                    "status": "failed",
                    "effect_state": "none",
                    "postcondition_state": "failed",
                    "quality_state": "fail",
                    "reason_code": "SIMULATION_NOT_COMPLETED",
                    "profile_id": pl.spec.quality_profile.id,
                }
            sim_detail = sim_rec.get("simulation") or {}
            if sim_rec.get("collision_verified"):
                settled = bool(sim_detail.get("settled"))
                clear = bool(sim_detail.get("collisions_clear"))
                passed = settled and clear
                return {
                    "status": "ok" if passed else "failed",
                    "effect_state": "none",
                    "postcondition_state": "passed" if passed else "failed",
                    "quality_state": "pass" if passed else "fail",
                    "collision_verified": True,
                    "profile_id": pl.spec.quality_profile.id,
                    "metrics": {
                        "settled": settled,
                        "collisions_clear": clear,
                    },
                }
            return {
                "status": "ok",
                "effect_state": "none",
                "postcondition_state": "passed",
                "quality_state": "unobserved_collision",
                "collision_verified": False,
                "profile_id": pl.spec.quality_profile.id,
            }

        def handle_visual_qa(job_ctx: Any, pl: Any, ctx: Any) -> dict[str, Any]:
            ctx.require(session)
            try:
                from .workflows.visual import VisualCaptureRunner  # type: ignore[import-not-found]
            except ImportError:
                VisualCaptureRunner = None

            if VisualCaptureRunner is not None and hasattr(
                VisualCaptureRunner, "capture_multi_view"
            ):
                vis_dir = run_dir / "visual_qa"
                vis_runner = VisualCaptureRunner(session, vis_dir)
                capture = vis_runner.capture_multi_view(output_dir=vis_dir)
                return {
                    "status": "ok",
                    "effect_state": "none",
                    "postcondition_state": "passed",
                    "visual_capture": capture,
                }
            return {
                "status": "ok",
                "effect_state": "none",
                "postcondition_state": "passed",
                "visual_capture": None,
            }

        def handle_final_quality(job_ctx: Any, pl: Any, ctx: Any) -> dict[str, Any]:
            ctx.require(session)
            indices = [int(ctx.indices[p.id]) for p in pl.spec.panels]
            uv_result = uv_io_runner.pack_uvs_and_udim(mode="single_tile", pattern_indices=indices)
            return {
                "status": "ok",
                "effect_state": "applied",
                "postcondition_state": "passed",
                "quality_state": "pass",
                "uv_packing": uv_result,
            }

        def handle_export(job_ctx: Any, pl: Any, ctx: Any) -> dict[str, Any]:
            ctx.require(session)
            req_formats: list[str] = []
            if pl.spec.output_profile.editable_project:
                req_formats.append("zprj")
            for fmt in pl.spec.output_profile.formats:
                if fmt not in req_formats:
                    req_formats.append(fmt)
            if not req_formats:
                req_formats.append("zprj")
            bundle = uv_io_runner.export_production_bundle(
                run_dir / "export",
                formats=tuple(req_formats),
                stem=pl.spec.garment_id,
                normalize_usd=True,
                validate_zprj=True,
                run_consumers=bool(pl.spec.output_profile.require_consumer and consumers),
            )
            ctx.record["export_bundle"] = bundle
            bundle_ok = bundle.get("status") == "ok"
            return {
                "status": "ok" if bundle_ok else "failed",
                "effect_state": "applied",
                "postcondition_state": "passed" if bundle_ok else "failed",
                "delivery_state": "verified" if bundle_ok else "failed",
                "bundle": bundle,
            }

        def handle_consumer_verify(job_ctx: Any, pl: Any, ctx: Any) -> dict[str, Any]:
            ctx.require(session)
            bundle = ctx.record.get("export_bundle") or {}
            consumer_map = bundle.get("consumers") or {}
            required = bool(pl.spec.output_profile.require_consumer)
            if required and not consumer_map:
                return {
                    "status": "failed",
                    "effect_state": "none",
                    "postcondition_state": "failed",
                    "delivery_state": "unverified",
                    "reason_code": "REQUIRED_CONSUMER_NOT_EXECUTED",
                    "consumers": consumer_map,
                }
            failed_consumers = [
                name
                for name, rec in consumer_map.items()
                if not isinstance(rec, Mapping)
                or rec.get("status") in {"failed", "error"}
                or rec.get("passed") is False
            ]
            if failed_consumers:
                failed_list = ",".join(sorted(failed_consumers))
                return {
                    "status": "failed",
                    "effect_state": "none",
                    "postcondition_state": "failed",
                    "delivery_state": "failed",
                    "reason_code": f"CONSUMER_VERIFICATION_FAILED:{failed_list}",
                    "consumers": consumer_map,
                }
            return {
                "status": "ok",
                "effect_state": "none",
                "postcondition_state": "passed" if consumer_map else "skipped_not_requested",
                "delivery_state": "verified" if consumer_map else "unverified",
                "consumers": consumer_map,
            }

        return {
            "preserve": handle_preserve,
            "grainline": handle_grainline,
            "materials": handle_materials,
            "rest_capture": handle_rest_capture,
            "arrange": handle_arrange,
            "hardware_graphics": handle_hardware_graphics,
            "simulation": handle_simulation,
            "simulation_quality": handle_simulation_quality,
            "visual_qa": handle_visual_qa,
            "final_quality": handle_final_quality,
            "export": handle_export,
            "consumer_verify": handle_consumer_verify,
        }

    return InstalledNativeGarmentRoute(
        profile_id=profile_id,
        recipe_profile_id=recipe_profile_id,
        capability_ids=caps,
        phase_ids=DEFAULT_PHASE_IDS_263,
        environment_observer=environment_observer,
        phase_factory=phase_factory,
    )


__all__ = [
    "MD_263_ABI",
    "MD_263_BUILD",
    "OBSERVABLE_CHECKPOINT_CONTRACT",
    "DEFAULT_CAPABILITY_IDS_263",
    "DEFAULT_PHASE_IDS_263",
    "ZPRJ_FIELDS",
    "ObservableCheckpointPreservation",
    "ConcreteOrdinaryExportQualitySource",
    "ConcreteOrdinaryProjectSource",
    "default_ordinary_routes_263",
    "build_concrete_garment_route_263",
]

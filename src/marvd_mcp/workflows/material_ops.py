"""Orchestration workflows for WP-5 fabric catalog, .zfab physics, PBR materials & Substance."""

from __future__ import annotations

import json
import tempfile
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .. import fabric_physics
from ..adapters.material_ops import (
    MaterialOpsError,
    build_object_browser_context,
    build_property_editor_context,
    build_transform_options,
    diff_fabric_readback,
    validate_hex_color,
    validate_rgba,
    verify_zfab_archive,
)
from ..modal_hazards import modal_hazard
from ..shared.api_returns import evaluate_api_return

_MAP_CHANNEL_APIS: dict[str, tuple[str, str]] = {
    "base": ("SetBaseTextureMapImageGivenFilePathW", "GetBaseTextureMapImageFilePathW"),
    "diffuse": ("SetBaseTextureMapImageGivenFilePathW", "GetBaseTextureMapImageFilePathW"),
    "normal": ("SetNormalMapImageGivenFilePathW", "GetNormalMapImageFilePathW"),
    "roughness": ("SetRoughnessMapImageGivenFilePathW", "GetRoughnessMapImageFilePathW"),
    "metalness": ("SetMetalnessMapImageGivenFilePathW", "GetMetalnessMapImageFilePathW"),
    "opacity": ("SetOpacityMapImageGivenFilePathW", "GetOpacityMapImageFilePathW"),
    "displacement": (
        "SetDisplacementMapImageGivenFilePathW",
        "GetDisplacementMapImageFilePathW",
    ),
}


def _unwrap_response(response: Any, *, capability_id: str) -> Any:
    from ..shared.v4_unwrap import (
        V4ReceiptError,
        check_receipt_status,
        decode_wire_value,
        unwrap_session_result,
    )

    try:
        if isinstance(response, Mapping) and "value" in response and "result" not in response:
            check_receipt_status(response, capability_id=capability_id)
            return decode_wire_value(response["value"])
        return unwrap_session_result(response, capability_id=capability_id)
    except V4ReceiptError as exc:
        raise MaterialOpsError(
            exc.reason_code,
            f"{capability_id} failed: {exc.reason_code}",
            details={"capability_id": capability_id, "response": exc.receipt},
        ) from exc


class MaterialAuthoringRunner:
    """High-level WP-5 workflow runner for fabrics, `.zfab` physics, PBR maps & Substance."""

    def __init__(
        self,
        session: Any,
        *,
        staging_root: Path | str | None = None,
        timeout: float = 60.0,
    ) -> None:
        self.session = session
        self.staging_root = Path(staging_root) if staging_root is not None else None
        self.timeout = float(timeout)

    def _invoke(
        self,
        module: str,
        function: str,
        args: Sequence[Any] = (),
        kwargs: Mapping[str, Any] | None = None,
        *,
        capability_suffix: str | None = None,
        timeout: float | None = None,
    ) -> Any:
        arg_list = list(args)
        kw_dict = dict(kwargs or {})
        hazard = modal_hazard(module, function, arg_list, kw_dict)
        if hazard is not None:
            raise MaterialOpsError("MODAL_HAZARD_REFUSED", hazard)
        cap_id = f"api.{module}.{function}"
        if capability_suffix:
            cap_id = f"{cap_id}.{capability_suffix}"
        operation = {
            "capability_id": cap_id,
            "kind": "api",
            "module": module,
            "function": function,
            "workflow": None,
            "args": arg_list,
            "kwargs": kw_dict,
        }
        response = self.session.call(operation, timeout=timeout or self.timeout)
        return _unwrap_response(response, capability_id=cap_id)

    def _resolve_staging_dir(self, explicit_dir: Path | str | None = None) -> Path:
        if explicit_dir is not None:
            directory = Path(explicit_dir)
        elif self.staging_root is not None:
            directory = self.staging_root
        else:
            directory = Path(tempfile.mkdtemp(prefix="marvd-material-ops-"))
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def apply_fabric_physics_live(
        self,
        fabric_index: int,
        *,
        set_values: dict[str, float] | None = None,
        scale: dict[str, float] | None = None,
        staging_dir: Path | str | None = None,
        verify_reexport: bool = False,
    ) -> dict[str, Any]:
        """Patch fabric physics live via ExportZFabW -> fabric_physics -> ReplaceFabric."""
        if type(fabric_index) is not int or fabric_index < 0:
            raise MaterialOpsError(
                "INVALID_INDEX", f"fabric_index must be >= 0, got {fabric_index!r}"
            )
        if not set_values and not scale:
            raise MaterialOpsError(
                "EMPTY_PHYSICS_EDIT",
                "At least one of set_values or scale must be provided",
            )
        work_dir = self._resolve_staging_dir(staging_dir)
        token = uuid.uuid4().hex[:10]
        exported_path = work_dir / f"fabric_{fabric_index}_{token}_source.zfab"
        patched_path = work_dir / f"fabric_{fabric_index}_{token}_patched.zfab"

        returned_export = self._invoke(
            "fabric_api", "ExportZFabW", (str(exported_path), fabric_index)
        )
        if not isinstance(returned_export, str) or not returned_export.strip():
            raise MaterialOpsError(
                "ZFAB_EXPORT_FAILED",
                f"ExportZFabW returned empty path for fabric_index={fabric_index}",
            )
        source_file = Path(returned_export) if Path(returned_export).is_file() else exported_path
        verify_zfab_archive(source_file)

        edit_receipt = fabric_physics.write_physics(
            source_file,
            patched_path,
            set_values=set_values,
            scale=scale,
        )
        archive_check = verify_zfab_archive(patched_path)

        replaced = self._invoke("fabric_api", "ReplaceFabric", (fabric_index, str(patched_path)))
        if replaced is not True:
            raise MaterialOpsError(
                "REPLACE_FABRIC_FAILED",
                f"ReplaceFabric({fabric_index}, {patched_path}) returned {replaced!r}",
            )

        live_name = self._invoke("fabric_api", "GetFabricNameW", (fabric_index,))
        live_info = self._invoke("fabric_api", "GetFabricInfoW", (fabric_index,))

        reexport_fields: dict[str, float] | None = None
        if verify_reexport:
            verify_path = work_dir / f"fabric_{fabric_index}_{token}_verify.zfab"
            verify_returned = self._invoke(
                "fabric_api", "ExportZFabW", (str(verify_path), fabric_index)
            )
            verify_file = (
                Path(verify_returned)
                if isinstance(verify_returned, str) and Path(verify_returned).is_file()
                else verify_path
            )
            reexport_fields = fabric_physics.read_physics(verify_file)["fields"]
            diff = diff_fabric_readback(edit_receipt["after"], reexport_fields, tol=1e-3)
            if not diff["matched"]:
                raise MaterialOpsError(
                    "FABRIC_PHYSICS_READBACK_MISMATCH",
                    f"Re-exported .zfab physics drifted: {diff['mismatches']}",
                    details=diff,
                )

        return {
            "status": "ok",
            "fabric_index": fabric_index,
            "exported_path": str(source_file),
            "patched_path": str(patched_path),
            "before": edit_receipt["before"],
            "after": edit_receipt["after"],
            "native_keys_changed": edit_receipt["native_keys_changed"],
            "source_sha256": edit_receipt["source_sha256"],
            "target_sha256": edit_receipt["target_sha256"],
            "archive_verification": archive_check,
            "live_readback": {
                "name": live_name,
                "info": live_info,
                "reexported_physics": reexport_fields,
            },
        }

    def create_or_update_fabric(
        self,
        name: str,
        *,
        fabric_index: int | None = None,
        base_zfab: Path | str | None = None,
        physics_overrides: dict[str, float] | None = None,
        physics_scale: dict[str, float] | None = None,
        material_face: int = 0,
        base_color_rgba: Sequence[float] | None = None,
        base_color_hex: str | None = None,
        material_type: int | None = None,
        maps: Mapping[str, Path | str] | None = None,
        roughness_type: int | None = None,
        roughness_intensity: int | None = None,
        roughness_map_intensity: int | None = None,
        roughness_map_invert: bool | None = None,
        reflection_intensity: float | None = None,
        reflection_roughness: float | None = None,
        metalness: float | None = None,
        normal_intensity: float | None = None,
        opacity: float | None = None,
        texture_transform: Mapping[str, Any] | None = None,
        texture_map_target: str = "TEXTURE_MAP_BASE_COLOR",
        assign_to_patterns: Sequence[int] = (),
        assign_option: int = 1,
        staging_dir: Path | str | None = None,
        readback_tol: float = 1e-4,
    ) -> dict[str, Any]:
        """Create or update a fabric with optional `.zfab` physics, PBR maps/scalars & readback."""
        if type(name) is not str or not name.strip():
            raise MaterialOpsError("INVALID_FABRIC_NAME", "Fabric name must be a nonempty string")
        if material_face not in (0, 1, 2):
            raise MaterialOpsError(
                "INVALID_MATERIAL_SIDE", f"material_face must be 0, 1, or 2, got {material_face!r}"
            )
        if base_color_rgba is not None and base_color_hex is not None:
            raise MaterialOpsError(
                "AMBIGUOUS_BASE_COLOR",
                "Provide either base_color_rgba or base_color_hex, not both",
            )
        validated_rgba = validate_rgba(base_color_rgba) if base_color_rgba is not None else None
        validated_hex = validate_hex_color(base_color_hex) if base_color_hex is not None else None

        normalized_maps: dict[str, str] = {}
        for channel, map_path in (maps or {}).items():
            key = channel.lower()
            if key not in _MAP_CHANNEL_APIS:
                raise MaterialOpsError(
                    "UNKNOWN_TEXTURE_CHANNEL",
                    f"Unsupported map channel {channel!r}; known: {sorted(_MAP_CHANNEL_APIS)}",
                )
            path_str = str(map_path).strip()
            if not path_str:
                raise MaterialOpsError(
                    "EMPTY_TEXTURE_PATH", f"Texture path for channel {channel!r} cannot be empty"
                )
            normalized_maps[key] = path_str

        tx_envelope = (
            build_transform_options(**texture_transform) if texture_transform is not None else None
        )
        physics_receipt: dict[str, Any] | None = None
        archive_verification: dict[str, Any] | None = None

        # 1. Resolve, add, or replace the fabric slot (with optional .zfab physics patch).
        target_index = fabric_index
        if physics_overrides or physics_scale:
            work_dir = self._resolve_staging_dir(staging_dir)
            token = uuid.uuid4().hex[:10]
            patched_zfab = work_dir / f"fabric_staged_{token}.zfab"
            if base_zfab is not None:
                source_zfab = Path(base_zfab)
                verify_zfab_archive(source_zfab)
            else:
                if target_index is None:
                    looked_up = int(self._invoke("fabric_api", "GetFabricIndexW", (name,)))
                    if looked_up < 0:
                        raise MaterialOpsError(
                            "FABRIC_SOURCE_ZFAB_REQUIRED",
                            "physics_overrides requires base_zfab or an existing fabric_index",
                        )
                    target_index = looked_up
                exported_zfab = work_dir / f"fabric_export_{target_index}_{token}.zfab"
                ret = self._invoke("fabric_api", "ExportZFabW", (str(exported_zfab), target_index))
                source_zfab = (
                    Path(ret) if isinstance(ret, str) and Path(ret).is_file() else exported_zfab
                )
                verify_zfab_archive(source_zfab)

            physics_receipt = fabric_physics.write_physics(
                source_zfab,
                patched_zfab,
                set_values=physics_overrides,
                scale=physics_scale,
            )
            archive_verification = verify_zfab_archive(patched_zfab)
            if target_index is None:
                added = int(self._invoke("fabric_api", "AddFabricW", (str(patched_zfab),)))
                if added < 0:
                    raise MaterialOpsError("ADD_FABRIC_FAILED", f"AddFabricW returned {added}")
                target_index = added
            else:
                ok = self._invoke("fabric_api", "ReplaceFabric", (target_index, str(patched_zfab)))
                if ok is not True:
                    raise MaterialOpsError(
                        "REPLACE_FABRIC_FAILED", f"ReplaceFabric returned {ok!r}"
                    )
        elif base_zfab is not None:
            archive_verification = verify_zfab_archive(base_zfab)
            if target_index is None:
                added = int(self._invoke("fabric_api", "AddFabricW", (str(base_zfab),)))
                if added < 0:
                    raise MaterialOpsError("ADD_FABRIC_FAILED", f"AddFabricW returned {added}")
                target_index = added
            else:
                ok = self._invoke("fabric_api", "ReplaceFabric", (target_index, str(base_zfab)))
                if ok is not True:
                    raise MaterialOpsError(
                        "REPLACE_FABRIC_FAILED", f"ReplaceFabric returned {ok!r}"
                    )
        elif target_index is None:
            looked_up = int(self._invoke("fabric_api", "GetFabricIndexW", (name,)))
            if looked_up < 0:
                raise MaterialOpsError(
                    "FABRIC_NOT_FOUND",
                    f"Fabric {name!r} not found and no base_zfab or fabric_index supplied",
                )
            target_index = looked_up

        self._invoke("fabric_api", "SetFabricNameW", (target_index, name))

        # 2. Apply PBR color, material type, maps, scalar intensities & texture transform.
        expected: dict[str, Any] = {"name": name}
        if validated_rgba is not None:
            ok = self._invoke(
                "fabric_api",
                "SetFabricPBRMaterialBaseColor",
                (target_index, material_face, *validated_rgba),
                capability_suffix="rgba",
            )
            if ok is not True:
                raise MaterialOpsError("SET_BASE_COLOR_FAILED", f"Returned {ok!r}")
            expected["base_color_rgba"] = validated_rgba
        elif validated_hex is not None:
            ok = self._invoke(
                "fabric_api",
                "SetFabricPBRMaterialBaseColor",
                (target_index, material_face, validated_hex),
                capability_suffix="hex",
            )
            if ok is not True:
                raise MaterialOpsError("SET_BASE_COLOR_FAILED", f"Returned {ok!r}")

        if material_type is not None:
            self._invoke(
                "fabric_api", "SetMaterialType", (target_index, material_face, material_type)
            )
            expected["material_type"] = material_type

        if normalized_maps:
            expected["maps"] = {}
            for channel, path_str in normalized_maps.items():
                setter, _ = _MAP_CHANNEL_APIS[channel]
                self._invoke("fabric_api", setter, (path_str, target_index))
                expected["maps"][channel] = path_str

        if normal_intensity is not None:
            self._invoke(
                "fabric_api",
                "SetNormalMapIntensity",
                (target_index, material_face, float(normal_intensity)),
            )
            expected["normal_intensity"] = float(normal_intensity)
        if roughness_type is not None:
            self._invoke(
                "fabric_api", "SetRoughnessType", (target_index, material_face, roughness_type)
            )
            expected["roughness_type"] = roughness_type
        if roughness_intensity is not None:
            self._invoke(
                "fabric_api",
                "SetRoughnessValueIntensity",
                (target_index, material_face, roughness_intensity),
            )
            expected["roughness_intensity"] = roughness_intensity
        if roughness_map_intensity is not None:
            self._invoke(
                "fabric_api",
                "SetRoughnessValueMapIntensity",
                (target_index, material_face, roughness_map_intensity),
            )
            expected["roughness_map_intensity"] = roughness_map_intensity
        if roughness_map_invert is not None:
            self._invoke(
                "fabric_api",
                "SetRoughnessValueMapInvert",
                (target_index, material_face, roughness_map_invert),
            )
            expected["roughness_map_invert"] = roughness_map_invert
        if reflection_intensity is not None:
            self._invoke(
                "fabric_api",
                "SetReflectionIntensity",
                (target_index, material_face, float(reflection_intensity)),
            )
            expected["reflection_intensity"] = float(reflection_intensity)
        if reflection_roughness is not None:
            # Measured live on MD 2026.1.263: Get/SetReflectionRoughness uses 0..100 scale.
            rr_val = float(reflection_roughness)
            if not (0.0 <= rr_val <= 100.0):
                raise MaterialOpsError(
                    "INVALID_PBR_RANGE",
                    f"reflection_roughness must be within [0.0, 100.0] (MD .263 scale), "
                    f"got {reflection_roughness!r}",
                )
            self._invoke(
                "fabric_api",
                "SetReflectionRoughness",
                (target_index, material_face, rr_val),
            )
            expected["reflection_roughness"] = rr_val
        if metalness is not None:
            self._invoke(
                "fabric_api", "SetMetalness", (target_index, material_face, float(metalness))
            )
            expected["metalness"] = float(metalness)
        if opacity is not None:
            # Measured live on MD 2026.1.263: Get/SetOpacityIntensity uses 0..100 scale.
            op_val = float(opacity)
            if not (0.0 <= op_val <= 100.0):
                raise MaterialOpsError(
                    "INVALID_PBR_RANGE",
                    f"opacity must be within [0.0, 100.0] (MD .263 scale), got {opacity!r}",
                )
            self._invoke(
                "fabric_api", "SetOpacityIntensity", (target_index, material_face, op_val)
            )
            expected["opacity"] = op_val

        if tx_envelope is not None:
            ob_ctx = build_object_browser_context(object_type="OB_TYPE_FABRIC", colorway_index=0)
            pe_ctx = build_property_editor_context(
                map_type=texture_map_target, material_side=material_face
            )
            self._invoke(
                "utility_api",
                "SetMaterialTextureTransformations",
                (0, target_index, ob_ctx, pe_ctx, tx_envelope),
            )

        # 3. Assign fabric to target patterns.
        pattern_ids = [int(p) for p in assign_to_patterns]
        if pattern_ids:
            expected["pattern_assignments"] = {}
            for p_idx in pattern_ids:
                ok = self._invoke(
                    "fabric_api", "AssignFabricToPattern", (target_index, p_idx, assign_option)
                )
                if ok is not True:
                    raise MaterialOpsError(
                        "ASSIGN_FABRIC_FAILED",
                        f"AssignFabricToPattern({target_index}, {p_idx}, {assign_option}) "
                        f"returned {ok!r}",
                    )
                expected["pattern_assignments"][str(p_idx)] = target_index

        # 4. Complete readback verification of every mutated property.
        observed: dict[str, Any] = {
            "name": self._invoke("fabric_api", "GetFabricNameW", (target_index,))
        }
        if validated_rgba is not None:
            raw_rgba = self._invoke(
                "fabric_api", "GetFabricPBRMaterialBaseColor", (target_index, material_face)
            )
            observed["base_color_rgba"] = (
                tuple(raw_rgba) if isinstance(raw_rgba, (list, tuple)) else raw_rgba
            )
        if material_type is not None:
            observed["material_type"] = self._invoke(
                "fabric_api", "GetMaterialType", (target_index, material_face)
            )
        if normalized_maps:
            observed["maps"] = {}
            for channel in normalized_maps:
                _, getter = _MAP_CHANNEL_APIS[channel]
                observed["maps"][channel] = self._invoke("fabric_api", getter, (target_index,))
        if normal_intensity is not None:
            observed["normal_intensity"] = self._invoke(
                "fabric_api", "GetNormalMapIntensity", (target_index, material_face)
            )
        if roughness_type is not None:
            observed["roughness_type"] = self._invoke(
                "fabric_api", "GetRoughnessType", (target_index, material_face)
            )
        if roughness_intensity is not None:
            observed["roughness_intensity"] = self._invoke(
                "fabric_api", "GetRoughnessValueIntensity", (target_index, material_face)
            )
        if roughness_map_intensity is not None:
            observed["roughness_map_intensity"] = self._invoke(
                "fabric_api", "GetRoughnessValueMapIntensity", (target_index, material_face)
            )
        if roughness_map_invert is not None:
            observed["roughness_map_invert"] = self._invoke(
                "fabric_api", "IsRoughnessValueMapInvert", (target_index, material_face)
            )
        if reflection_intensity is not None:
            observed["reflection_intensity"] = self._invoke(
                "fabric_api", "GetReflectionIntensity", (target_index, material_face)
            )
        if reflection_roughness is not None:
            observed["reflection_roughness"] = self._invoke(
                "fabric_api", "GetReflectionRoughness", (target_index, material_face)
            )
        if metalness is not None:
            observed["metalness"] = self._invoke(
                "fabric_api", "GetMetalness", (target_index, material_face)
            )
        if opacity is not None:
            observed["opacity"] = self._invoke(
                "fabric_api", "GetOpacityIntensity", (target_index, material_face)
            )
        if pattern_ids:
            observed["pattern_assignments"] = {
                str(p_idx): self._invoke("fabric_api", "GetFabricIndexForPattern", (p_idx,))
                for p_idx in pattern_ids
            }

        readback_diff = diff_fabric_readback(expected, observed, tol=readback_tol)
        if not readback_diff["matched"]:
            raise MaterialOpsError(
                "FABRIC_READBACK_MISMATCH",
                f"Fabric readback mismatch on {len(readback_diff['mismatches'])} field(s)",
                details=readback_diff,
            )

        return {
            "status": "ok",
            "fabric_index": target_index,
            "name": name,
            "material_face": material_face,
            "physics": physics_receipt,
            "archive_verification": archive_verification,
            "observed": observed,
            "readback_diff": readback_diff,
        }

    def import_substance_material(
        self,
        fabric_index: int,
        sbsar_path: Path | str,
        *,
        face_type: str | None = None,
        preset: int | None = None,
        resolution: int | None = None,
        material_face: int = 0,
    ) -> dict[str, Any]:
        """Import a Substance `.sbsar` material onto a fabric slot with preset & resolution."""
        if type(fabric_index) is not int or fabric_index < 0:
            raise MaterialOpsError(
                "INVALID_INDEX", f"fabric_index must be >= 0, got {fabric_index!r}"
            )
        path_str = str(sbsar_path).strip()
        if not path_str or not path_str.lower().endswith(".sbsar"):
            raise MaterialOpsError(
                "INVALID_SUBSTANCE_PATH",
                f"Substance material path must end with .sbsar, got {path_str!r}",
            )
        if face_type is not None:
            ok = self._invoke(
                "fabric_api",
                "ImportSubstanceFileAsFaceTypeW",
                (fabric_index, path_str, face_type),
            )
        else:
            ok = self._invoke("fabric_api", "ImportSubstanceFileW", (fabric_index, path_str))
        if ok is not True:
            raise MaterialOpsError(
                "IMPORT_SUBSTANCE_FAILED",
                f"Substance import returned {ok!r} for {path_str}",
            )
        if preset is not None:
            self._invoke("fabric_api", "SetSubstancePreset", (fabric_index, material_face, preset))
        if resolution is not None:
            self._invoke(
                "fabric_api", "SetSubstanceResolution", (fabric_index, material_face, resolution)
            )
        return {
            "status": "ok",
            "fabric_index": fabric_index,
            "sbsar_path": path_str,
            "face_type": face_type,
            "preset": preset,
            "resolution": resolution,
            "fabric_name": self._invoke("fabric_api", "GetFabricNameW", (fabric_index,)),
            "fabric_info": self._invoke("fabric_api", "GetFabricInfoW", (fabric_index,)),
        }

    def create_zfab_package(
        self,
        output_zfab: Path | str,
        *,
        diffuse: Path | str,
        normal: Path | str = "",
        displacement: Path | str = "",
        opacity: Path | str = "",
        roughness: Path | str = "",
        metalness: Path | str = "",
    ) -> dict[str, Any]:
        """Package PBR maps into a `.zfab` archive using MD's exact 7-arg channel order."""
        out_path = Path(output_zfab)
        diffuse_str = str(diffuse).strip()
        if not diffuse_str:
            raise MaterialOpsError("MISSING_DIFFUSE_MAP", "diffuse texture path is required")
        # Exact MD .263 order: (filePath, base, normal, displacement, opacity, roughness, metalness)
        created = self._invoke(
            "fabric_api",
            "CreateZfabFromTextures",
            (
                str(out_path),
                diffuse_str,
                str(normal),
                str(displacement),
                str(opacity),
                str(roughness),
                str(metalness),
            ),
        )
        if created is not True:
            raise MaterialOpsError(
                "CREATE_ZFAB_FAILED", f"CreateZfabFromTextures returned {created!r}"
            )
        archive = verify_zfab_archive(out_path)
        return {
            "status": "ok",
            "output_zfab": str(out_path),
            "archive": archive,
        }

    def transform_aop_texture(
        self,
        fabric_index: int,
        *,
        aop_mode: int = 0,
        colorway_index: int = 0,
        style_chip_index: int = 0,
        material_side: int = 0,
        angle: float | None = None,
        aspect_ratio_fixed: bool | None = None,
        height_mm: float | None = None,
        height_percent: float | None = None,
        pos_x: float | None = None,
        pos_y: float | None = None,
        width_mm: float | None = None,
        width_percent: float | None = None,
    ) -> dict[str, Any]:
        """Transform all-over-print (AOP) texture on a fabric via ``TransformAOPOnFabric``."""
        tx_envelope = build_transform_options(
            angle=angle,
            aspect_ratio_fixed=aspect_ratio_fixed,
            height_mm=height_mm,
            height_percent=height_percent,
            pos_x=pos_x,
            pos_y=pos_y,
            width_mm=width_mm,
            width_percent=width_percent,
        )
        raw = self._invoke(
            "fabric_api",
            "TransformAOPOnFabric",
            (aop_mode, colorway_index, fabric_index, style_chip_index, tx_envelope, material_side),
        )
        evaluation = evaluate_api_return(raw, "JsonSuccessPayload")
        if evaluation["api_outcome"] != "success":
            raise MaterialOpsError(
                evaluation["reason_code"] or "TRANSFORM_AOP_FAILED",
                f"TransformAOPOnFabric reported failure: {raw!r}",
            )
        parsed = json.loads(raw)
        return {
            "status": "ok",
            "fabric_index": fabric_index,
            "transform": tx_envelope,
            "response": parsed,
        }

    def get_material_inventory(
        self,
        *,
        pattern_indices: Sequence[int] | None = None,
        current_colorway: bool = True,
    ) -> dict[str, Any]:
        """Collect complete fabric catalog inventory and optional per-pattern assignments."""
        count = int(self._invoke("fabric_api", "GetFabricCount", (current_colorway,)))
        current_index = int(self._invoke("fabric_api", "GetCurrentFabricIndex"))
        primary_index = int(self._invoke("fabric_api", "GetPrimaryFabric"))
        style_names = list(self._invoke("fabric_api", "GetFabricStyleNameList") or ())
        fabrics: list[dict[str, Any]] = []
        for idx in range(count):
            fabrics.append(
                {
                    "index": idx,
                    "name": self._invoke("fabric_api", "GetFabricNameW", (idx,)),
                    "length": self._invoke("fabric_api", "GetFabricLength", (idx,)),
                    "texture_mapping_type": self._invoke(
                        "fabric_api", "GetFabricTextureMappingType", (idx,)
                    ),
                    "information": self._invoke("fabric_api", "GetFabricInformationW", (idx,)),
                }
            )
        pattern_assignments: dict[int, int] = {}
        if pattern_indices is not None:
            for p_idx in pattern_indices:
                pattern_assignments[int(p_idx)] = int(
                    self._invoke("fabric_api", "GetFabricIndexForPattern", (int(p_idx),))
                )
        return {
            "status": "ok",
            "fabric_count": count,
            "current_fabric_index": current_index,
            "primary_fabric_index": primary_index,
            "style_names": style_names,
            "fabrics": fabrics,
            "pattern_assignments": pattern_assignments,
        }

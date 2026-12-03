"""WP-8 workflow runner for avatar/pose loading, landmark derivation, and 3D arrangement."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..adapters.avatar_landmarks import (
    AvatarLandmarkFrame,
    compute_clearance_arrangement,
    derive_avatar_landmark_frame,
    parse_avatar_measurements,
)


@dataclass(frozen=True)
class PanelArrangementSpec:
    """Target 3D arrangement instruction for one garment pattern piece."""

    pattern_index: int
    panel_role: str
    layer: int = 0
    clearance_mm: float = 18.0
    arrangement_index: int | None = None
    position_offset_mm: tuple[int, int, int] | None = None
    orientation_deg: int | None = None
    shape_style: str | None = None


def _coerce_panel_spec(item: PanelArrangementSpec | Mapping[str, Any]) -> PanelArrangementSpec:
    if isinstance(item, PanelArrangementSpec):
        return item
    if isinstance(item, Mapping):
        pos = item.get("position_offset_mm")
        pos_tuple = (int(pos[0]), int(pos[1]), int(pos[2])) if pos is not None else None
        return PanelArrangementSpec(
            pattern_index=int(item["pattern_index"]),
            panel_role=str(item["panel_role"]),
            layer=int(item.get("layer", 0)),
            clearance_mm=float(item.get("clearance_mm", 18.0)),
            arrangement_index=(
                int(item["arrangement_index"])
                if item.get("arrangement_index") is not None
                else None
            ),
            position_offset_mm=pos_tuple,
            orientation_deg=(
                int(item["orientation_deg"]) if item.get("orientation_deg") is not None else None
            ),
            shape_style=(str(item["shape_style"]) if item.get("shape_style") is not None else None),
        )
    raise ValueError("PANEL_ARRANGEMENT_SPEC_INVALID")


def _default_avatar_import_option(
    *, scale: float = 1.0, overrides: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "bAdd": False,
        "bAddArrangementPoints": True,
        "bAutoCreateFittingSuit": False,
        "bAutoTranslate": False,
        "bExportAvatar": True,
        "bExportGarment": False,
        "bInvertX": False,
        "bInvertY": False,
        "bInvertZ": False,
        "bMoveGarment": False,
        "bSaveInZip": False,
        "scale": float(scale),
        "axisX": 0,
        "axisY": 1,
        "axisZ": 2,
    }
    if overrides:
        fields.update(overrides)
    return {"$codec": "native", "type": "ImportExportOption", "fields": fields}


class AvatarAndArrangementRunner:
    """Orchestrates MD 2026.1.263 avatar loading, landmark derivation, and 3D panel arrangement."""

    def __init__(
        self,
        session: Any,
        *,
        avatar_exporter: Callable[[Any], Any] | None = None,
        clearance_observer: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        self.session = session
        self.avatar_exporter = avatar_exporter
        self.clearance_observer = clearance_observer

    def _call(
        self,
        module: str,
        function: str,
        args: list[Any],
        *,
        capability_suffix: str | None = None,
    ) -> Any:
        cap = f"api.{module}.{function}"
        if capability_suffix:
            cap = f"{cap}.{capability_suffix}"
        op = {
            "kind": "api",
            "capability_id": cap,
            "module": module,
            "function": function,
            "workflow": None,
            "args": args,
            "kwargs": {},
        }
        response = self.session.call(op)
        from ..shared.v4_unwrap import V4ReceiptError, unwrap_session_result

        try:
            return unwrap_session_result(response, capability_id=cap)
        except V4ReceiptError as exc:
            raise ValueError(exc.reason_code) from exc

    def load_avatar_and_pose(
        self,
        avatar_path: str | Path,
        *,
        pose_path: str | Path | None = None,
        measurement_path: str | Path | None = None,
        scale: float = 1.0,
        show: bool = True,
        avatar_index: int = 0,
        import_options: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Import avatar + optional pose/measurements and verify count, names, and measurements."""
        avatar_str = str(avatar_path).strip()
        if not avatar_str:
            raise ValueError("AVATAR_PATH_REQUIRED")

        option_payload = _default_avatar_import_option(scale=scale, overrides=import_options)
        ok = self._call("import_api", "ImportAvatar", [avatar_str, option_payload])
        if ok is False:
            raise ValueError("IMPORT_AVATAR_RETURNED_FALSE")

        pose_loaded = False
        if pose_path is not None:
            pose_str = str(pose_path).strip()
            if not pose_str:
                raise ValueError("POSE_PATH_EMPTY")
            pose_ok = self._call("import_api", "ImportPoseW", [pose_str, True, True])
            if pose_ok is False:
                raise ValueError("IMPORT_POSE_RETURNED_FALSE")
            pose_loaded = True

        measurement_loaded = False
        if measurement_path is not None:
            meas_str = str(measurement_path).strip()
            if not meas_str:
                raise ValueError("MEASUREMENT_PATH_EMPTY")
            meas_ok = self._call("import_api", "ImportMeasurement", [meas_str])
            if meas_ok is False:
                raise ValueError("IMPORT_MEASUREMENT_RETURNED_FALSE")
            measurement_loaded = True

        self._call("utility_api", "SetShowHideAvatar", [bool(show), int(avatar_index)])

        # Readback verification
        count = self._call("export_api", "GetAvatarCount", [])
        names = self._call("export_api", "GetAvatarNameListW", [])
        if type(count) is not int or count <= 0 or avatar_index >= count:
            raise ValueError("AVATAR_LOAD_NOT_OBSERVED")
        if not isinstance(names, (list, tuple)) or len(names) < count:
            raise ValueError("AVATAR_NAME_LIST_MISMATCH")

        visible = self._call("utility_api", "IsShowAvatar", [int(avatar_index)])
        if bool(visible) is not bool(show):
            raise ValueError("AVATAR_VISIBILITY_READBACK_MISMATCH")

        raw_measurements = self._call("utility_api", "GetAvatarMeasurements", [int(avatar_index)])
        measurements = parse_avatar_measurements(raw_measurements)

        return {
            "status": "ok",
            "avatar_path": avatar_str,
            "avatar_count": count,
            "avatar_index": avatar_index,
            "avatar_name": str(names[avatar_index]),
            "avatar_names": [str(n) for n in names],
            "visible": bool(visible),
            "pose_loaded": pose_loaded,
            "measurement_loaded": measurement_loaded,
            "measurements": measurements,
        }

    def derive_landmarks(
        self,
        *,
        avatar_index: int = 0,
        avatar_obj_text: str | None = None,
        avatar_exporter: Callable[[Any], Any] | None = None,
    ) -> AvatarLandmarkFrame:
        """Derive a live ``AvatarLandmarkFrame`` from MD metadata and posed avatar OBJ mesh."""
        return derive_avatar_landmark_frame(
            self.session,
            avatar_index=avatar_index,
            avatar_obj_text=avatar_obj_text,
            avatar_exporter=avatar_exporter or self.avatar_exporter,
        )

    def arrange_panels_on_avatar(
        self,
        panel_specs: Sequence[PanelArrangementSpec | Mapping[str, Any]],
        *,
        landmark_frame: AvatarLandmarkFrame | None = None,
        avatar_index: int = 0,
        avatar_obj_text: str | None = None,
        verify_clearance: bool = True,
        clearance_observer: Callable[..., dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Arrange panels on avatar plates with skin-clearing offsets, readback, and QA."""
        specs = [_coerce_panel_spec(item) for item in panel_specs]
        if not specs:
            raise ValueError("PANEL_ARRANGEMENT_SPECS_EMPTY")

        frame = landmark_frame
        if frame is None:
            frame = self.derive_landmarks(
                avatar_index=avatar_index, avatar_obj_text=avatar_obj_text
            )

        arranged: list[dict[str, Any]] = []
        for spec in specs:
            computed = compute_clearance_arrangement(
                frame, spec.panel_role, clearance_mm=spec.clearance_mm
            )
            arr_index = (
                spec.arrangement_index
                if spec.arrangement_index is not None
                else computed["arrangement_index"]
            )
            pos = (
                list(spec.position_offset_mm)
                if spec.position_offset_mm is not None
                else list(computed["native_position"])
            )
            orientation = (
                spec.orientation_deg
                if spec.orientation_deg is not None
                else int(computed["orientation_deg"])
            )
            shape = (
                spec.shape_style if spec.shape_style is not None else str(computed["shape_style"])
            )
            if shape not in {"Flat", "Curved"}:
                raise ValueError(f"ARRANGEMENT_SHAPE_INVALID:{shape}")
            layer = spec.layer if spec.layer is not None else int(computed["recommended_layer"])

            self._call("pattern_api", "SetArrangement", [spec.pattern_index, int(arr_index)])
            self._call(
                "pattern_api",
                "SetArrangementPosition",
                [spec.pattern_index, int(pos[0]), int(pos[1]), int(pos[2])],
            )
            self._call(
                "pattern_api",
                "SetArrangementOrientation",
                [spec.pattern_index, int(orientation)],
            )
            self._call("pattern_api", "SetArrangementShapeStyleW", [spec.pattern_index, shape])
            self._call("pattern_api", "SetPatternLayer", [spec.pattern_index, int(layer)])

            readback = self._call("pattern_api", "GetArrangementOfPattern", [spec.pattern_index])
            if not isinstance(readback, Mapping):
                raise ValueError("ARRANGEMENT_READBACK_INVALID")
            rb_index = readback.get("ArrangementIndex")
            if rb_index is not None and int(rb_index) != int(arr_index):
                raise ValueError(
                    f"ARRANGEMENT_INDEX_READBACK_MISMATCH:expected={arr_index}:observed={rb_index}"
                )
            rb_type = readback.get("ArrangementType")
            if rb_type is not None and str(rb_type) != shape:
                raise ValueError(
                    f"ARRANGEMENT_SHAPE_READBACK_MISMATCH:expected={shape}:observed={rb_type}"
                )

            arranged.append(
                {
                    "pattern_index": spec.pattern_index,
                    "panel_role": computed["panel_role"],
                    "arrangement_index": int(arr_index),
                    "arrangement_name": computed["arrangement_name"],
                    "position": [int(pos[0]), int(pos[1]), int(pos[2])],
                    "orientation_deg": int(orientation),
                    "shape_style": shape,
                    "layer": int(layer),
                    "clearance_mm": computed["clearance_mm"],
                    "world_anchor_mm": computed["world_anchor_mm"],
                    "readback": dict(readback),
                }
            )

        observer = clearance_observer or self.clearance_observer
        clearance_report: dict[str, Any] | None = None
        arrangement_clear: bool | None = None
        if verify_clearance and observer is not None:
            try:
                clearance_report = observer(self.session, arranged)
            except TypeError:
                clearance_report = observer()
            if not isinstance(clearance_report, Mapping):
                raise ValueError("CLEARANCE_OBSERVER_RESULT_INVALID")
            raw_clear = (
                clearance_report.get("clear")
                if "clear" in clearance_report
                else clearance_report.get("arrangement_clear")
            )
            arrangement_clear = raw_clear if isinstance(raw_clear, bool) else None
            if arrangement_clear is not True:
                return {
                    "status": "clearance_failed",
                    "reason_code": clearance_report.get("reason_code")
                    or "ARRANGEMENT_CLEARANCE_NOT_VERIFIED",
                    "avatar_name": frame.avatar_name,
                    "arranged_count": len(arranged),
                    "panels": arranged,
                    "arrangement_clear": arrangement_clear,
                    "clearance_report": dict(clearance_report),
                }

        return {
            "status": "ok",
            "avatar_name": frame.avatar_name,
            "arranged_count": len(arranged),
            "panels": arranged,
            "arrangement_clear": arrangement_clear,
            "clearance_report": dict(clearance_report) if clearance_report is not None else None,
        }

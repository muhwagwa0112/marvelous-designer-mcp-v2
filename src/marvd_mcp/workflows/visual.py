"""Visual capture, turntable, animation video & offline render orchestration (WP-2)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..adapters.visual import (
    build_pattern_snapshot_options,
    build_render_options,
    build_video_options,
    verify_image_artifact,
    verify_video_artifact,
)
from ..modal_hazards import modal_hazard
from ..policy.paths import is_within

# Measured live on MD 2026.1.219 and MD 2026.1.263.59265.
STD_VIEW_INDICES: dict[str, int] = {
    "top": 0,
    "three_quarter_left": 1,
    "three_quarter_a": 1,
    "front": 2,
    "three_quarter_right": 3,
    "three_quarter_b": 3,
    "left": 4,
    "side_a": 4,
    "bottom": 5,
    "right": 6,
    "side_b": 6,
    "scene": 7,
    "back": 8,
}

RENDER_QUALITY_PRESETS: dict[str, dict[str, Any]] = {
    "preview": {"m_LightQuality": 0, "m_MaterialQuality": 0, "m_NoiseThreshold": 0.08},
    "standard": {"m_LightQuality": 1, "m_MaterialQuality": 1, "m_NoiseThreshold": 0.05},
    "high": {"m_LightQuality": 2, "m_MaterialQuality": 2, "m_NoiseThreshold": 0.02},
}


def _api_operation(
    module: str,
    function: str,
    args: Sequence[Any],
    *,
    capability_suffix: str | None = None,
) -> dict[str, Any]:
    cap = f"api.{module}.{function}"
    if capability_suffix:
        cap = f"{cap}.{capability_suffix}"
    return {
        "kind": "api",
        "capability_id": cap,
        "module": module,
        "function": function,
        "workflow": None,
        "args": list(args),
        "kwargs": {},
    }


def _unwrap_receipt(receipt: Mapping[str, Any], *, capability_id: str) -> Any:
    if not isinstance(receipt, Mapping):
        raise ValueError(f"VISUAL_RECEIPT_INVALID:{capability_id}")
    from ..shared.v4_unwrap import V4ReceiptError, unwrap_session_result

    try:
        return unwrap_session_result(receipt, capability_id=capability_id)
    except V4ReceiptError as exc:
        raise ValueError(f"VISUAL_API_FAILED:{capability_id}:{exc.reason_code}") from exc


def _flatten_paths(value: Any) -> list[str]:
    result: list[str] = []
    stack: list[Any] = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, (list, tuple)):
            # Push reversed to preserve original left-to-right ordering.
            stack.extend(reversed(item))
        elif isinstance(item, str) and item.strip() and "\x00" not in item:
            result.append(item)
        else:
            raise ValueError(f"VISUAL_RETURN_PATH_INVALID:{item!r}")
    return result


class VisualCaptureRunner:
    """Executes verified visual captures, turntables, videos, and raytraced renders."""

    def __init__(
        self,
        session: Any,
        output_root: Path | str,
        *,
        max_render_time_ceiling: float = 120.0,
    ) -> None:
        if session is None or not callable(getattr(session, "call", None)):
            raise ValueError("VISUAL_SESSION_INVALID")
        self.session = session
        self.output_root = Path(output_root).resolve(strict=False)
        if (
            type(max_render_time_ceiling) not in (int, float)
            or not math.isfinite(float(max_render_time_ceiling))
            or float(max_render_time_ceiling) <= 0.0
        ):
            raise ValueError("VISUAL_MAX_RENDER_TIME_CEILING_INVALID")
        self.max_render_time_ceiling = float(max_render_time_ceiling)

    def _require_within_root(self, candidate: Path | str, *, label: str = "output") -> Path:
        raw = str(candidate)
        if not raw.strip() or "\x00" in raw:
            raise ValueError(f"VISUAL_PATH_EMPTY:{label}")
        path = Path(raw)
        if not path.is_absolute():
            path = self.output_root / path
        if ".." in path.parts:
            raise ValueError(f"VISUAL_PATH_TRAVERSAL_REFUSED:{label}")
        resolved = path.resolve(strict=False)
        if not is_within(resolved, self.output_root):
            raise ValueError(
                f"VISUAL_OUTPUT_OUTSIDE_ROOT:{label}:{resolved} not within {self.output_root}"
            )
        return resolved

    def _call(
        self,
        module: str,
        function: str,
        args: Sequence[Any],
        *,
        capability_suffix: str | None = None,
        timeout: float = 120.0,
    ) -> Any:
        if type(timeout) not in (int, float) or not math.isfinite(float(timeout)) or timeout <= 0:
            raise ValueError("VISUAL_TIMEOUT_INVALID")
        hazard = modal_hazard(module, function, list(args), {})
        if hazard is not None:
            raise ValueError(hazard)
        operation = _api_operation(module, function, args, capability_suffix=capability_suffix)
        receipt = self.session.call(operation, timeout=float(timeout))
        return _unwrap_receipt(receipt, capability_id=operation["capability_id"])

    def capture_multi_view(
        self,
        views: Sequence[str | int] = ("front", "back", "left", "right"),
        *,
        width: int = 1024,
        height: int = 1024,
        show_avatar: bool = True,
        output_dir: Path | str | None = None,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        """Capture standard camera views via ExportStdViewImage and verify every PNG."""
        if not views:
            raise ValueError("VISUAL_VIEWS_EMPTY")
        if type(width) is not int or width < 64 or type(height) is not int or height < 64:
            raise ValueError("VISUAL_DIMENSIONS_INVALID")
        target_dir = self._require_within_root(
            output_dir if output_dir is not None else self.output_root / "multi_view",
            label="output_dir",
        )
        target_dir.mkdir(parents=True, exist_ok=True)

        files: list[str] = []
        sha256_map: dict[str, str] = {}
        dimensions: dict[str, dict[str, int]] = {}
        artifacts: list[dict[str, Any]] = []
        resolved_views: list[str] = []

        for view in views:
            if isinstance(view, str):
                key = view.strip().lower()
                if key not in STD_VIEW_INDICES:
                    raise ValueError(f"VISUAL_UNKNOWN_VIEW:{view}")
                view_idx = STD_VIEW_INDICES[key]
                view_label = key
            elif type(view) is int and 0 <= view <= 32:
                view_idx = view
                view_label = f"view_{view}"
            else:
                raise ValueError(f"VISUAL_INVALID_VIEW_SPEC:{view!r}")

            out_path = self._require_within_root(target_dir / f"{view_label}.png", label=view_label)
            # Measured live on MD 2026.1.219/263: arg2 is framing scale (100), arg3=width,
            # arg4=height, arg5=transparent_bg flag. Passing 0 in arg4 fails to save.
            returned = self._call(
                "export_api",
                "ExportStdViewImage",
                [view_idx, str(out_path), 100, width, height, False],
                timeout=timeout,
            )
            emitted_candidate: Path | str = out_path
            if isinstance(returned, str) and returned.strip():
                text = returned.strip()
                if text.lower().startswith(("failed ", "failed:", "error:", "error ")):
                    raise ValueError(f"VISUAL_STD_VIEW_EXPORT_FAILED:{view_label}:{text}")
                if text.startswith("{"):
                    import json as _json

                    try:
                        payload = _json.loads(text)
                    except ValueError:
                        payload = None
                    if isinstance(payload, Mapping):
                        imgs = payload.get("images")
                        if (
                            isinstance(imgs, list)
                            and imgs
                            and isinstance(imgs[0], Mapping)
                            and isinstance(imgs[0].get("imagePath"), str)
                            and imgs[0]["imagePath"].strip()
                        ):
                            emitted_candidate = imgs[0]["imagePath"].strip()
                else:
                    emitted_candidate = text
            emitted = self._require_within_root(
                emitted_candidate,
                label=f"{view_label}_returned",
            )
            verified = verify_image_artifact(emitted, min_width=64, min_height=64)
            resolved_views.append(view_label)
            files.append(verified["path"])
            sha256_map[view_label] = verified["sha256"]
            dimensions[view_label] = {"width": verified["width"], "height": verified["height"]}
            artifacts.append({"view": view_label, **verified})

        return {
            "mode": "multi_view",
            "views": resolved_views,
            "files": files,
            "sha256": sha256_map,
            "dimensions": dimensions,
            "artifacts": artifacts,
        }

    def capture_snapshot_3d(
        self,
        output_path: Path | str,
        *,
        view_point: int | None = None,
        zoom_fit: bool = True,
        refresh: bool = True,
        min_width: int = 64,
        min_height: int = 64,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        """Capture 3D viewport snapshot via ExportSnapshot3DW and verify all emitted images."""
        target = self._require_within_root(output_path, label="snapshot_3d")
        target.parent.mkdir(parents=True, exist_ok=True)
        if view_point is not None:
            if type(view_point) is not int or not (0 <= view_point <= 32):
                raise ValueError("VISUAL_VIEW_POINT_INVALID")
            self._call("utility_api", "SetViewPoint", [view_point], timeout=timeout)
        if zoom_fit:
            self._call("utility_api", "SetZoomView", [], timeout=timeout)
        if refresh:
            self._call("utility_api", "Refresh3DWindow", [], timeout=timeout)

        returned = self._call("export_api", "ExportSnapshot3DW", [str(target)], timeout=timeout)
        raw_paths = _flatten_paths(returned)
        if not raw_paths:
            raise ValueError("VISUAL_SNAPSHOT_3D_EMPTY")

        files: list[str] = []
        sha256_map: dict[str, str] = {}
        dimensions: dict[str, dict[str, int]] = {}
        artifacts: list[dict[str, Any]] = []
        for raw_p in raw_paths:
            emitted = self._require_within_root(raw_p, label="snapshot_3d_returned")
            verified = verify_image_artifact(emitted, min_width=min_width, min_height=min_height)
            files.append(verified["path"])
            sha256_map[verified["path"]] = verified["sha256"]
            dimensions[verified["path"]] = {
                "width": verified["width"],
                "height": verified["height"],
            }
            artifacts.append(verified)

        return {
            "mode": "snapshot_3d",
            "files": files,
            "sha256": sha256_map,
            "dimensions": dimensions,
            "artifacts": artifacts,
        }

    def capture_pattern_2d(
        self,
        output_path: Path | str,
        *,
        width: int = 2048,
        height: int = 2048,
        show_annotations: bool = True,
        show_grainline: bool = True,
        show_line_length: bool = True,
        show_pattern_name: bool = True,
        show_fabric_texture: bool = True,
        show_internal_line: bool = True,
        snapshot_mode: int = 0,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        """Configure 2D snapshot options, export via ExportSnapshot2D, and verify PNGs."""
        if type(snapshot_mode) is not int or not (0 <= snapshot_mode <= 10):
            raise ValueError("VISUAL_SNAPSHOT_MODE_INVALID")
        target = self._require_within_root(output_path, label="snapshot_2d")
        target.parent.mkdir(parents=True, exist_ok=True)
        options = build_pattern_snapshot_options(
            width=width,
            height=height,
            show_annotations=show_annotations,
            show_grainline=show_grainline,
            show_line_length=show_line_length,
            show_pattern_name=show_pattern_name,
            show_fabric_texture=show_fabric_texture,
            show_internal_line=show_internal_line,
        )
        self._call(
            "utility_api",
            "SetPatternSnapShotImageOption",
            [options["image"], snapshot_mode],
            timeout=timeout,
        )
        self._call(
            "utility_api",
            "SetPatternSnapShotInformationOption",
            [options["information"], snapshot_mode],
            timeout=timeout,
        )
        self._call(
            "utility_api",
            "SetPatternSnapShotLineOption",
            [options["line"], snapshot_mode],
            timeout=timeout,
        )
        self._call(
            "utility_api",
            "SetPatternSnapShotSizeOption",
            [options["size"], snapshot_mode],
            timeout=timeout,
        )
        returned = self._call(
            "export_api", "ExportSnapshot2D", [str(target), snapshot_mode], timeout=timeout
        )
        raw_paths = _flatten_paths(returned)
        if not raw_paths and target.is_file():
            # Observed live on MD 2026.1.263: ExportSnapshot2D writes the PNG cleanly
            # to target on disk while returning an empty list.
            raw_paths = [str(target)]
        if not raw_paths:
            raise ValueError("VISUAL_SNAPSHOT_2D_EMPTY")

        files: list[str] = []
        sha256_map: dict[str, str] = {}
        dimensions: dict[str, dict[str, int]] = {}
        artifacts: list[dict[str, Any]] = []
        for raw_p in raw_paths:
            emitted = self._require_within_root(raw_p, label="snapshot_2d_returned")
            verified = verify_image_artifact(emitted, min_width=64, min_height=64)
            files.append(verified["path"])
            sha256_map[verified["path"]] = verified["sha256"]
            dimensions[verified["path"]] = {
                "width": verified["width"],
                "height": verified["height"],
            }
            artifacts.append(verified)

        return {
            "mode": "snapshot_2d",
            "files": files,
            "sha256": sha256_map,
            "dimensions": dimensions,
            "options": options,
            "artifacts": artifacts,
        }

    def capture_turntable(
        self,
        output_prefix: Path | str,
        *,
        count: int = 8,
        width: int = 1024,
        height: int = 1024,
        start_index: int = 0,
        fallback_to_std_views: bool = False,
        allow_1arg_native: bool = True,
        timeout: float = 180.0,
    ) -> dict[str, Any]:
        """Export turntable frames and prove every frame is valid and hash-distinct."""
        if type(count) is not int or not (1 <= count <= 360):
            raise ValueError("VISUAL_TURNTABLE_COUNT_INVALID")
        if type(width) is not int or width < 64 or type(height) is not int or height < 64:
            raise ValueError("VISUAL_DIMENSIONS_INVALID")
        if type(start_index) is not int or not (0 <= start_index <= 360):
            raise ValueError("VISUAL_TURNTABLE_START_INDEX_INVALID")

        prefix_path = self._require_within_root(output_prefix, label="turntable_prefix")
        prefix_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            returned = self._call(
                "export_api",
                "ExportTurntableImagesW",
                [str(prefix_path), count, width, height, start_index],
                timeout=timeout,
            )
            raw_paths = _flatten_paths(returned)
        except ValueError as exc:
            if "EMPTY_ARTIFACT_SET" not in str(exc):
                raise
            raw_paths = []

        turntable_source = "native_turntable"
        if not raw_paths and allow_1arg_native:
            # Measured live on MD Personal 2026.1.263: 5-arg ExportTurntableImagesW returns [],
            # whereas 1-arg ExportTurntableImages(count) natively renders N hash-distinct 360-deg
            # 2500x2500 PNG frames into MD's per-PID temp folder. Copy (and resize if requested)
            # into the caller's approved output_prefix directory.
            try:
                one_arg = self._call(
                    "export_api",
                    "ExportTurntableImages",
                    [count],
                    capability_suffix="by_count",
                    timeout=timeout,
                )
                emitted_1arg = _flatten_paths(one_arg)
            except Exception:
                emitted_1arg = []
            if len(emitted_1arg) == count:
                import shutil

                copied: list[str] = []
                stem = prefix_path.stem or "turntable"
                for idx, src_str in enumerate(emitted_1arg):
                    src_file = Path(src_str)
                    verified_src = verify_image_artifact(src_file, min_width=64, min_height=64)
                    dst_file = prefix_path.parent / f"{stem}_{start_index + idx:03d}.png"
                    if verified_src["width"] != width or verified_src["height"] != height:
                        from PIL import Image

                        with Image.open(src_file) as img:
                            resized = img.resize((width, height), Image.Resampling.LANCZOS)
                            resized.save(dst_file, format="PNG")
                    else:
                        shutil.copy2(src_file, dst_file)
                    copied.append(str(dst_file))
                raw_paths = copied
                turntable_source = "native_turntable_1arg"

        if not raw_paths and fallback_to_std_views and count <= 8:
            # Secondary fallback if both native turntable overloads are unavailable.
            std_views = [
                "front",
                "three_quarter_left",
                "left",
                "back",
                "right",
                "three_quarter_right",
                "top",
                "bottom",
            ][:count]
            mv = self.capture_multi_view(
                std_views,
                width=width,
                height=height,
                output_dir=prefix_path.parent,
                timeout=timeout,
            )
            raw_paths = list(mv["files"])
            turntable_source = "std_view_fallback"
        if len(raw_paths) != count:
            raise ValueError(
                f"TURNTABLE_FRAME_COUNT_MISMATCH: expected {count}, got {len(raw_paths)}"
            )

        files: list[str] = []
        sha256_map: dict[str, str] = {}
        dimensions: dict[str, dict[str, int]] = {}
        artifacts: list[dict[str, Any]] = []
        seen_hashes: dict[str, str] = {}

        for raw_p in raw_paths:
            emitted = self._require_within_root(raw_p, label="turntable_frame")
            verified = verify_image_artifact(emitted, min_width=64, min_height=64)
            digest_hex = verified["sha256"]
            if digest_hex in seen_hashes:
                raise ValueError(
                    "TURNTABLE_DUPLICATE_FRAMES: frame "
                    f"{verified['path']} is byte-identical to {seen_hashes[digest_hex]} "
                    f"(sha256={digest_hex})"
                )
            seen_hashes[digest_hex] = verified["path"]
            files.append(verified["path"])
            sha256_map[verified["path"]] = digest_hex
            dimensions[verified["path"]] = {
                "width": verified["width"],
                "height": verified["height"],
            }
            artifacts.append(verified)

        return {
            "mode": "turntable",
            "turntable_source": turntable_source,
            "count": count,
            "files": files,
            "sha256": sha256_map,
            "dimensions": dimensions,
            "distinct_frame_hashes": len(seen_hashes),
            "artifacts": artifacts,
        }

    def render_raytraced(
        self,
        output_path: Path | str,
        *,
        camera_index: int = 0,
        custom_view_name: str | None = None,
        zcmr_path: Path | str | None = None,
        colorway_index: int = 0,
        quality_preset: str = "preview",
        max_render_time: float = 30.0,
        render_overrides: Mapping[str, Any] | None = None,
        auto_zcmr_from_3d_window: bool = False,
        view_point: int | str | None = None,
        fallback_to_snapshot_3d: bool = False,
        timeout: float = 180.0,
    ) -> dict[str, Any]:
        """Configure bounded RenderPropertyOptions, run offline raytrace, verify output PNG."""
        if quality_preset not in RENDER_QUALITY_PRESETS:
            raise ValueError(f"VISUAL_UNKNOWN_QUALITY_PRESET:{quality_preset}")
        if type(colorway_index) is not int or colorway_index < 0:
            raise ValueError("VISUAL_COLORWAY_INDEX_INVALID")

        target = self._require_within_root(output_path, label="render_output")
        target.parent.mkdir(parents=True, exist_ok=True)

        merged_overrides: dict[str, Any] = dict(RENDER_QUALITY_PRESETS[quality_preset])
        merged_overrides["m_MaxRenderTime"] = float(max_render_time)
        if render_overrides:
            merged_overrides.update(render_overrides)
        render_options = build_render_options(
            merged_overrides, max_render_time_ceiling=self.max_render_time_ceiling
        )
        self._call("utility_api", "SetRenderingProperties", [render_options], timeout=timeout)

        render_source = "raytraced_custom_view"
        generated_zcmr: Path | None = None
        returned: Any = ""

        def _call_render(fn: str, args: list[Any], *, suffix: str | None = None) -> Any:
            try:
                return self._call("export_api", fn, args, capability_suffix=suffix, timeout=timeout)
            except ValueError as exc:
                if "EMPTY_RETURN_PATH" in str(exc):
                    return ""
                raise

        if zcmr_path is not None:
            cam_path = Path(zcmr_path)
            if not str(cam_path).strip():
                raise ValueError("VISUAL_ZCMR_PATH_EMPTY")
            render_source = "raytraced_zcmr"
            returned = _call_render(
                "ExportRenderingImageForZcmrFile",
                [str(target), str(cam_path), colorway_index],
            )
        elif custom_view_name is not None:
            if not isinstance(custom_view_name, str) or not custom_view_name.strip():
                raise ValueError("VISUAL_CUSTOM_VIEW_NAME_EMPTY")
            returned = _call_render(
                "ExportRenderingImageForCustomView",
                [str(target), custom_view_name, colorway_index],
                suffix="by_name",
            )
        else:
            if type(camera_index) is not int or camera_index < 0:
                raise ValueError("VISUAL_CAMERA_INDEX_INVALID")
            returned = _call_render(
                "ExportRenderingImageForCustomView",
                [str(target), camera_index, colorway_index],
            )

        if (
            not (isinstance(returned, str) and returned.strip())
            and not target.is_file()
            and auto_zcmr_from_3d_window
            and zcmr_path is None
            and custom_view_name is None
        ):
            if view_point is not None:
                vp_idx = (
                    STD_VIEW_INDICES[view_point]
                    if isinstance(view_point, str) and view_point in STD_VIEW_INDICES
                    else int(view_point)
                )
                self._call("utility_api", "SetViewPoint", [vp_idx], timeout=timeout)
                self._call("utility_api", "SetZoomView", [], timeout=timeout)
            auto_cam = target.parent / f".{target.stem}_auto.zcmr"
            gen_res = self._call(
                "export_api",
                "GenerateZcmrFrom3DWindow",
                [str(auto_cam), False],
                timeout=timeout,
            )
            gen_paths = _flatten_paths(gen_res)
            if gen_paths and Path(gen_paths[0]).is_file():
                generated_zcmr = Path(gen_paths[0])
                render_source = "raytraced_generated_zcmr"
                returned = _call_render(
                    "ExportRenderingImageForZcmrFile",
                    [str(target), str(generated_zcmr), colorway_index],
                )

        if not (isinstance(returned, str) and returned.strip()) and not target.is_file():
            if fallback_to_snapshot_3d:
                vp_int = (
                    STD_VIEW_INDICES[view_point]
                    if isinstance(view_point, str) and view_point in STD_VIEW_INDICES
                    else view_point
                )
                snap = self.capture_snapshot_3d(target, view_point=vp_int, timeout=timeout)
                first_file = snap["files"][0]
                return {
                    "mode": "render_raytraced",
                    "render_source": "viewport_snapshot_fallback",
                    "file": first_file,
                    "sha256": snap["sha256"][first_file],
                    "dimensions": snap["dimensions"][first_file],
                    "quality_preset": quality_preset,
                    "render_options": render_options,
                    "artifact": snap["artifacts"][0],
                }
            if generated_zcmr is not None or zcmr_path is not None:
                raise ValueError(
                    "VISUAL_RAYTRACE_UNAVAILABLE_IN_EDITION: ExportRenderingImageForZcmrFile "
                    "returned empty even with a valid .zcmr camera (MD Personal omits offline "
                    "V-Ray raytracing; pass fallback_to_snapshot_3d=True or use snapshot_3d/"
                    "multi_view)"
                )
            if zcmr_path is None:
                try:
                    cv_info = self._call(
                        "utility_api", "GetCustomViewInformationW", [], timeout=timeout
                    )
                except Exception:
                    cv_info = None
                if isinstance(cv_info, str) and cv_info.strip() in {"", "{}", "[]"}:
                    raise ValueError(
                        "VISUAL_CUSTOM_VIEW_NOT_FOUND: scene has no saved custom views "
                        "(GetCustomViewInformationW returned empty)"
                    )
            raise ValueError("VISUAL_RENDER_RETURNED_EMPTY_PATH")

        emitted = self._require_within_root(
            returned if isinstance(returned, str) and returned.strip() else target,
            label="render_returned",
        )
        verified = verify_image_artifact(emitted, min_width=64, min_height=64)
        return {
            "mode": "render_raytraced",
            "render_source": render_source,
            "file": verified["path"],
            "sha256": verified["sha256"],
            "dimensions": {"width": verified["width"], "height": verified["height"]},
            "quality_preset": quality_preset,
            "render_options": render_options,
            "artifact": verified,
        }

    def export_animation_video(
        self,
        output_path: Path | str,
        *,
        start_frame: int,
        end_frame: int,
        fps: int = 30,
        width: int = 1280,
        height: int = 720,
        validate_timeline: bool = False,
        timeout: float = 240.0,
    ) -> dict[str, Any]:
        """Export animation video via ExportAnimationVideoW and verify MP4/AVI container."""
        target = self._require_within_root(output_path, label="animation_video")
        target.parent.mkdir(parents=True, exist_ok=True)
        video_options = build_video_options(
            start_frame, end_frame, fps=fps, width=width, height=height
        )
        if validate_timeline:
            tl_start = self._call("utility_api", "GetStartAnimationFrame", [], timeout=timeout)
            tl_end = self._call("utility_api", "GetEndAnimationFrame", [], timeout=timeout)
            if (
                type(tl_start) in (int, float)
                and type(tl_end) in (int, float)
                and (start_frame < tl_start or end_frame > tl_end)
            ):
                raise ValueError(
                    f"VIDEO_FRAME_RANGE_OUTSIDE_TIMELINE: requested [{start_frame}, {end_frame}] "
                    f"outside timeline [{tl_start}, {tl_end}]"
                )
        returned = self._call(
            "export_api",
            "ExportAnimationVideoW",
            [str(target), video_options],
            timeout=timeout,
        )
        emitted = self._require_within_root(
            returned if isinstance(returned, str) and returned.strip() else target,
            label="animation_video_returned",
        )
        verified = verify_video_artifact(emitted)
        return {
            "mode": "animation_video",
            "file": verified["path"],
            "format": verified["format"],
            "size_bytes": verified["size_bytes"],
            "sha256": verified["sha256"],
            "video_options": video_options,
            "artifact": verified,
        }

    def set_display_style(
        self,
        *,
        rendering_style: int | None = None,
        quality_render: bool | None = None,
        schematic_render: bool | None = None,
        background_rgb: tuple[float, float, float] | None = None,
        crop_background: bool | None = None,
        garment_display: Mapping[int, bool] | None = None,
        environment_display: Mapping[int, bool] | None = None,
        refresh: bool = True,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        """Apply 3D viewport display/schematic/background styling and read back verifiable state."""
        applied: dict[str, Any] = {}
        readback: dict[str, Any] = {}

        if rendering_style is not None:
            if type(rendering_style) is not int or not (0 <= rendering_style <= 10):
                raise ValueError("VISUAL_RENDERING_STYLE_INVALID")
            self._call(
                "utility_api", "Set3DGarmentRenderingStyle", [rendering_style], timeout=timeout
            )
            observed = self._call("utility_api", "Get3DGarmentRenderingStyle", [], timeout=timeout)
            if observed != rendering_style:
                raise ValueError(
                    f"VISUAL_STYLE_READBACK_MISMATCH: expected {rendering_style}, got {observed}"
                )
            applied["rendering_style"] = rendering_style
            readback["rendering_style"] = observed

        if quality_render is not None:
            if type(quality_render) is not bool:
                raise ValueError("VISUAL_QUALITY_RENDER_TYPE_INVALID")
            self._call("utility_api", "SetQualityRender", [quality_render], timeout=timeout)
            observed = self._call("utility_api", "GetQualityRenderStatus", [], timeout=timeout)
            if observed != quality_render:
                raise ValueError(
                    f"VISUAL_QUALITY_RENDER_READBACK_MISMATCH: "
                    f"expected {quality_render}, got {observed}"
                )
            applied["quality_render"] = quality_render
            readback["quality_render"] = observed

        if schematic_render is not None:
            if type(schematic_render) is not bool:
                raise ValueError("VISUAL_SCHEMATIC_RENDER_TYPE_INVALID")
            self._call("utility_api", "SetSchematicRender", [schematic_render], timeout=timeout)
            observed = self._call("utility_api", "GetSchematicRender", [], timeout=timeout)
            if observed != schematic_render:
                raise ValueError(
                    f"VISUAL_SCHEMATIC_RENDER_READBACK_MISMATCH: "
                    f"expected {schematic_render}, got {observed}"
                )
            applied["schematic_render"] = schematic_render
            readback["schematic_render"] = observed

        if background_rgb is not None:
            if (
                not isinstance(background_rgb, (tuple, list))
                or len(background_rgb) != 3
                or any(
                    type(c) not in (int, float)
                    or not math.isfinite(float(c))
                    or not (0.0 <= float(c) <= 255.0)
                    for c in background_rgb
                )
            ):
                raise ValueError("VISUAL_BACKGROUND_RGB_INVALID")
            rgb = [float(c) for c in background_rgb]
            self._call("utility_api", "SetFormat3DBackground", rgb, timeout=timeout)
            applied["background_rgb"] = rgb

        if crop_background is not None:
            if type(crop_background) is not bool:
                raise ValueError("VISUAL_CROP_BACKGROUND_TYPE_INVALID")
            self._call("utility_api", "SetCropBackground", [crop_background], timeout=timeout)
            applied["crop_background"] = crop_background

        if garment_display:
            applied_garment: dict[int, bool] = {}
            for opt_idx, flag in garment_display.items():
                if type(opt_idx) is not int or not (0 <= opt_idx <= 64) or type(flag) is not bool:
                    raise ValueError("VISUAL_GARMENT_DISPLAY_OPTION_INVALID")
                self._call(
                    "utility_api", "SetGarmentDisplayProperties", [opt_idx, flag], timeout=timeout
                )
                applied_garment[opt_idx] = flag
            applied["garment_display"] = applied_garment

        if environment_display:
            applied_env: dict[int, bool] = {}
            for opt_idx, flag in environment_display.items():
                if type(opt_idx) is not int or not (0 <= opt_idx <= 64) or type(flag) is not bool:
                    raise ValueError("VISUAL_ENV_DISPLAY_OPTION_INVALID")
                self._call(
                    "utility_api",
                    "SetEnvironmentDisplayProperties",
                    [opt_idx, flag],
                    timeout=timeout,
                )
                applied_env[opt_idx] = flag
            applied["environment_display"] = applied_env

        if refresh and applied:
            self._call("utility_api", "Refresh3DWindow", [], timeout=timeout)

        return {"mode": "display_style", "applied": applied, "readback": readback}

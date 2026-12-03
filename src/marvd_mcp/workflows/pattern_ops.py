"""2D curved pattern creation, editing & topology-safe orchestration (WP-3)."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Literal

from ..adapters.pattern_ops import (
    parse_bbox_dict,
    plan_descending_deletion,
    resolve_pattern_ref,
    verify_cut_conservation,
    verify_unfold_area,
)
from ..modal_hazards import modal_hazard
from ..shared.codec import NativeCodec
from ..shared.curve_lowering import (
    SegmentSpec,
    lower_outline_to_md_points,
    verify_curved_outline_readback,
)

DuplicateMode = Literal[
    "copy",
    "copy_pos",
    "symmetry_with_sewing",
    "symmetry_no_sewing",
    "instance",
    "layer_clone_under",
    "layer_clone_over",
]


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
        raise ValueError(f"PATTERN_OPS_RECEIPT_INVALID:{capability_id}")
    from ..shared.v4_unwrap import V4ReceiptError, unwrap_session_result

    try:
        return unwrap_session_result(receipt, capability_id=capability_id)
    except V4ReceiptError as exc:
        raise ValueError(f"PATTERN_OPS_API_FAILED:{capability_id}:{exc.reason_code}") from exc


def _angular_diff_deg(a: float, b: float) -> float:
    diff = (a - b + 180.0) % 360.0 - 180.0
    return abs(diff)


class PatternTopologyRunner:
    """Executes verified 2D curved pattern creation, topology edits, and safe deletion."""

    def __init__(
        self,
        session: Any,
        *,
        checkpoint_callback: Callable[[str], Any] | None = None,
    ) -> None:
        if session is None or not callable(getattr(session, "call", None)):
            raise ValueError("PATTERN_OPS_SESSION_INVALID")
        self.session = session
        self.checkpoint_callback = checkpoint_callback

    def _call(
        self,
        module: str,
        function: str,
        args: Sequence[Any],
        *,
        capability_suffix: str | None = None,
        timeout: float = 60.0,
    ) -> Any:
        if type(timeout) not in (int, float) or not math.isfinite(float(timeout)) or timeout <= 0:
            raise ValueError("PATTERN_OPS_TIMEOUT_INVALID")
        hazard = modal_hazard(module, function, list(args), {})
        if hazard is not None:
            raise ValueError(hazard)
        operation = _api_operation(module, function, args, capability_suffix=capability_suffix)
        receipt = self.session.call(operation, timeout=float(timeout))
        return _unwrap_receipt(receipt, capability_id=operation["capability_id"])

    def _read_pattern_names(self, *, timeout: float = 60.0) -> list[str]:
        count = self._call("pattern_api", "GetPatternCount", [], timeout=timeout)
        if type(count) is not int or count < 0:
            raise ValueError(f"PATTERN_COUNT_INVALID:{count!r}")
        names: list[str] = []
        for idx in range(count):
            name = self._call("pattern_api", "GetPatternPieceName", [idx], timeout=timeout)
            if type(name) is not str:
                raise ValueError(f"PATTERN_NAME_READBACK_INVALID:{idx}:{name!r}")
            names.append(name)
        return names

    def create_curved_pattern(
        self,
        name: str,
        outline_segments: Sequence[SegmentSpec],
        *,
        internal_shapes: Sequence[Any] = (),
        grain_angle_deg: float | None = None,
        pos_2d: tuple[float, float] | None = None,
        classification: str | None = None,
        max_chord_error_mm: float = 0.25,
        curve_mode: Literal["bezier", "curve_points"] = "bezier",
        tolerance_mm: float = 0.5,
        area_rel_tol: float = 0.02,
        verify_line_lengths: bool = False,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        """Lower curved segments to MD points, create pattern + internals, verify geometry."""
        if not isinstance(name, str) or not name.strip():
            raise ValueError("PATTERN_NAME_REQUIRED")
        md_points = lower_outline_to_md_points(
            outline_segments,
            max_chord_error_mm=max_chord_error_mm,
            enforce_ccw=True,
            curve_mode=curve_mode,
            closed=True,
        )
        encoded_outline = NativeCodec().encode(md_points)
        pattern_index = self._call(
            "pattern_api", "CreatePatternWithPoints", [encoded_outline], timeout=timeout
        )
        if type(pattern_index) is not int or pattern_index < 0:
            raise ValueError(f"PATTERN_CREATE_INVALID_INDEX:{pattern_index!r}")

        self._call("pattern_api", "SetPatternPieceName", [pattern_index, name], timeout=timeout)
        observed_name = self._call(
            "pattern_api", "GetPatternPieceName", [pattern_index], timeout=timeout
        )
        if observed_name != name:
            raise ValueError(
                f"PATTERN_NAME_READBACK_MISMATCH: expected {name!r}, got {observed_name!r}"
            )

        internal_indices: list[int] = []
        for shape_spec in internal_shapes:
            if isinstance(shape_spec, Mapping):
                segs = shape_spec["segments"]
                is_closed = bool(shape_spec.get("closed", False))
            elif (
                isinstance(shape_spec, tuple)
                and len(shape_spec) == 2
                and isinstance(shape_spec[1], bool)
            ):
                segs, is_closed = shape_spec
            else:
                segs, is_closed = shape_spec, False
            shape_points = lower_outline_to_md_points(
                segs,
                max_chord_error_mm=max_chord_error_mm,
                enforce_ccw=is_closed,
                curve_mode=curve_mode,
                closed=is_closed,
            )
            encoded_shape = NativeCodec().encode(shape_points)
            shape_idx = self._call(
                "pattern_api",
                "CreateInternalShapeWithPoints",
                [pattern_index, encoded_shape, is_closed],
                timeout=timeout,
            )
            if type(shape_idx) is not int or shape_idx < 0:
                raise ValueError(f"INTERNAL_SHAPE_CREATE_INVALID_INDEX:{shape_idx!r}")
            internal_indices.append(shape_idx)

        if grain_angle_deg is not None:
            if type(grain_angle_deg) not in (int, float) or not math.isfinite(
                float(grain_angle_deg)
            ):
                raise ValueError("PATTERN_GRAIN_ANGLE_INVALID")
            self._call(
                "pattern_api",
                "SetPatternPieceGrainDirection",
                [pattern_index, float(grain_angle_deg)],
                timeout=timeout,
            )

        if pos_2d is not None:
            if (
                not isinstance(pos_2d, (tuple, list))
                or len(pos_2d) != 2
                or any(type(c) not in (int, float) or not math.isfinite(float(c)) for c in pos_2d)
            ):
                raise ValueError("PATTERN_POS_2D_INVALID")
            self._call(
                "pattern_api",
                "SetPatternPiecePos",
                [pattern_index, float(pos_2d[0]), float(pos_2d[1])],
                timeout=timeout,
            )

        if classification is not None:
            if not isinstance(classification, str):
                raise ValueError("PATTERN_CLASSIFICATION_INVALID")
            self._call(
                "pattern_api",
                "SetPatternPieceClassification",
                [pattern_index, classification],
                timeout=timeout,
            )

        observed_outline = self._call(
            "pattern_api", "GetPatternOutlinePoints", [pattern_index], timeout=timeout
        )
        if not observed_outline:
            # Observed live on MD 2026.1.263: newly created curved patterns can return []
            # from GetPatternOutlinePoints while GetPatternInputInformation returns the JSON.
            try:
                raw_info = self._call(
                    "pattern_api", "GetPatternInputInformation", [pattern_index], timeout=timeout
                )
            except Exception:
                raw_info = None
            if isinstance(raw_info, str) and raw_info.strip().startswith("{"):
                import json as _json

                try:
                    info_obj = _json.loads(raw_info)
                except ValueError:
                    info_obj = None
                if isinstance(info_obj, Mapping):
                    extracted: list[tuple[float, float]] = []
                    for shape in info_obj.get("ShapeList") or []:
                        if not isinstance(shape, Mapping):
                            continue
                        for line in shape.get("LineList") or []:
                            if not isinstance(line, Mapping):
                                continue
                            for pt in line.get("PointList") or []:
                                if isinstance(pt, Mapping) and "x" in pt and "y" in pt:
                                    extracted.append((float(pt["x"]), float(pt["y"])))
                    if extracted:
                        observed_outline = extracted
        observed_area = self._call(
            "pattern_api", "GetPatternPieceArea", [pattern_index], timeout=timeout
        )
        observed_lengths: list[float] | None = None
        if verify_line_lengths:
            observed_lengths = [
                float(
                    self._call(
                        "pattern_api", "GetLineLength", [pattern_index, line_i], timeout=timeout
                    )
                )
                for line_i in range(len(outline_segments))
            ]

        verification = verify_curved_outline_readback(
            outline_segments,
            observed_outline,
            observed_area=observed_area,
            observed_line_lengths=observed_lengths,
            tolerance_mm=tolerance_mm,
            area_rel_tol=area_rel_tol,
        )
        if not verification["passed"]:
            raise ValueError(
                "CURVED_OUTLINE_READBACK_MISMATCH: " + "; ".join(verification["failures"])
            )

        return {
            "pattern_index": pattern_index,
            "name": observed_name,
            "md_points": md_points,
            "internal_shape_indices": internal_indices,
            "observed_area": observed_area,
            "readback_verification": verification,
        }

    def duplicate_or_symmetry(
        self,
        pattern_ref: int | str,
        *,
        mode: DuplicateMode = "symmetry_with_sewing",
        offset_mm: tuple[float, float] = (300.0, 0.0),
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        """Duplicate, symmetry-clone, instance, or layer-clone a pattern with identity tracking."""
        if (
            not isinstance(offset_mm, (tuple, list))
            or len(offset_mm) != 2
            or any(type(v) not in (int, float) or not math.isfinite(float(v)) for v in offset_mm)
        ):
            raise ValueError("DUPLICATE_OFFSET_INVALID")
        dx, dy = float(offset_mm[0]), float(offset_mm[1])

        before_names = self._read_pattern_names(timeout=timeout)
        src_idx, src_name = resolve_pattern_ref(pattern_ref, before_names)

        returned_index: int | None = None
        if mode == "copy":
            ret = self._call(
                "pattern_api", "CopyPatternPieceMove", [src_idx, dx, dy], timeout=timeout
            )
            if type(ret) is not int or ret < 0:
                raise ValueError(f"COPY_PATTERN_INVALID_INDEX:{ret!r}")
            returned_index = ret
        elif mode == "copy_pos":
            ret = self._call(
                "pattern_api", "CopyPatternPiecePos", [src_idx, dx, dy], timeout=timeout
            )
            if type(ret) is not int or ret < 0:
                raise ValueError(f"COPY_PATTERN_POS_INVALID_INDEX:{ret!r}")
            returned_index = ret
        elif mode == "symmetry_with_sewing":
            self._call("pattern_api", "SymmetryPatternPiece", [src_idx, True], timeout=timeout)
        elif mode == "symmetry_no_sewing":
            self._call("pattern_api", "SymmetryPatternPiece", [src_idx, False], timeout=timeout)
        elif mode == "instance":
            self._call("pattern_api", "InstancePatternPiece", [src_idx], timeout=timeout)
        elif mode == "layer_clone_under":
            self._call(
                "pattern_api",
                "LayerClonePatternPieceMove",
                [src_idx, dx, dy, True],
                timeout=timeout,
            )
        elif mode == "layer_clone_over":
            self._call(
                "pattern_api",
                "LayerClonePatternPieceMove",
                [src_idx, dx, dy, False],
                timeout=timeout,
            )
        else:
            raise ValueError(f"DUPLICATE_MODE_UNSUPPORTED:{mode}")

        after_names = self._read_pattern_names(timeout=timeout)
        if len(after_names) <= len(before_names):
            raise ValueError(
                f"DUPLICATE_COUNT_DID_NOT_INCREASE: before={len(before_names)}, "
                f"after={len(after_names)}"
            )
        linked = self._call("pattern_api", "GetLinkedPatternIndex", [src_idx], timeout=timeout)
        linked_indices = [int(i) for i in linked] if isinstance(linked, list) else []

        if returned_index is not None:
            created_indices = [returned_index]
        else:
            created_indices = list(range(len(before_names), len(after_names)))

        created_map = {idx: after_names[idx] for idx in created_indices if idx < len(after_names)}
        return {
            "mode": mode,
            "source_index": src_idx,
            "source_name": src_name,
            "before_count": len(before_names),
            "after_count": len(after_names),
            "created_indices": created_indices,
            "created_patterns": created_map,
            "linked_indices": linked_indices,
            "invalidates_topology": True,
        }

    def unfold_half_pattern(
        self,
        pattern_ref: int | str,
        *,
        fold_line_index: int,
        symmetric_editing: bool = True,
        area_rel_tol: float = 0.02,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        """Unfold a half-pattern along ``fold_line_index`` and verify 2x area readback."""
        if type(fold_line_index) is not int or fold_line_index < 0:
            raise ValueError("UNFOLD_LINE_INDEX_INVALID")
        names = self._read_pattern_names(timeout=timeout)
        idx, name = resolve_pattern_ref(pattern_ref, names)
        before_area = self._call("pattern_api", "GetPatternPieceArea", [idx], timeout=timeout)

        ok = self._call(
            "pattern_api",
            "UnfoldPatternPiece",
            [idx, fold_line_index, bool(symmetric_editing)],
            timeout=timeout,
        )
        if ok is not True:
            raise ValueError(f"UNFOLD_PATTERN_FAILED:{name}:returned={ok!r}")

        after_area = self._call("pattern_api", "GetPatternPieceArea", [idx], timeout=timeout)
        area_check = verify_unfold_area(before_area, after_area, rel_tol=area_rel_tol)
        if not area_check["passed"]:
            raise ValueError(
                f"UNFOLD_AREA_VERIFICATION_FAILED:{name}:"
                f"before={area_check['before_area']},after={area_check['after_area']},"
                f"ratio={area_check['ratio']}"
            )
        return {
            "pattern_index": idx,
            "pattern_name": name,
            "fold_line_index": fold_line_index,
            "symmetric_editing": bool(symmetric_editing),
            "area_verification": area_check,
            "invalidates_topology": True,
        }

    def cut_and_sew_internal_line(
        self,
        pattern_ref: int | str,
        *,
        internal_shape_index: int,
        sew_cut_edges: bool = True,
        area_rel_tol: float = 0.02,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        """Cut a pattern along an internal shape and verify count +1 and area conservation."""
        if type(internal_shape_index) is not int or internal_shape_index < 0:
            raise ValueError("CUT_INTERNAL_SHAPE_INDEX_INVALID")
        before_names = self._read_pattern_names(timeout=timeout)
        idx, name = resolve_pattern_ref(pattern_ref, before_names)
        before_area = self._call("pattern_api", "GetPatternPieceArea", [idx], timeout=timeout)

        ok = self._call(
            "pattern_api",
            "CutPatternAlongInternalShapes",
            [idx, internal_shape_index, bool(sew_cut_edges)],
            timeout=timeout,
        )
        if ok is not True:
            raise ValueError(f"CUT_PATTERN_FAILED:{name}:returned={ok!r}")

        after_names = self._read_pattern_names(timeout=timeout)
        if len(after_names) != len(before_names) + 1:
            raise ValueError(
                f"CUT_PATTERN_COUNT_MISMATCH: expected {len(before_names) + 1}, "
                f"got {len(after_names)}"
            )
        new_idx = len(after_names) - 1
        split_indices = [idx, new_idx]
        after_areas = [
            float(self._call("pattern_api", "GetPatternPieceArea", [i], timeout=timeout))
            for i in split_indices
        ]
        conservation = verify_cut_conservation(before_area, after_areas, rel_tol=area_rel_tol)
        if not conservation["passed"]:
            raise ValueError(
                f"CUT_AREA_CONSERVATION_FAILED:{name}:before={before_area},"
                f"after_sum={conservation['after_area_sum']},rel_error={conservation['rel_error']}"
            )
        return {
            "source_index": idx,
            "source_name": name,
            "internal_shape_index": internal_shape_index,
            "sew_cut_edges": bool(sew_cut_edges),
            "result_indices": split_indices,
            "result_names": [after_names[i] for i in split_indices],
            "area_conservation": conservation,
            "invalidates_topology": True,
        }

    def merge_panels(
        self,
        pattern_a: int | str,
        pattern_b: int | str,
        *,
        verify_area_conservation: bool = True,
        area_rel_tol: float = 0.02,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        """Merge two sewn pattern pieces and verify count -1 and optional area conservation."""
        before_names = self._read_pattern_names(timeout=timeout)
        idx_a, name_a = resolve_pattern_ref(pattern_a, before_names)
        idx_b, name_b = resolve_pattern_ref(pattern_b, before_names)
        if idx_a == idx_b:
            raise ValueError("MERGE_SAME_PATTERN_REFUSED")

        area_a = float(self._call("pattern_api", "GetPatternPieceArea", [idx_a], timeout=timeout))
        area_b = float(self._call("pattern_api", "GetPatternPieceArea", [idx_b], timeout=timeout))

        ok = self._call("pattern_api", "MergeSewnPatterns", [idx_a, idx_b], timeout=timeout)
        if ok is not True:
            raise ValueError(f"MERGE_PATTERNS_FAILED:{name_a}+{name_b}:returned={ok!r}")

        after_names = self._read_pattern_names(timeout=timeout)
        if len(after_names) != len(before_names) - 1:
            raise ValueError(
                f"MERGE_PATTERN_COUNT_MISMATCH: expected {len(before_names) - 1}, "
                f"got {len(after_names)}"
            )

        merged_idx = min(idx_a, idx_b)
        if name_a in after_names:
            merged_idx = after_names.index(name_a)
        elif name_b in after_names:
            merged_idx = after_names.index(name_b)

        area_check: dict[str, Any] | None = None
        if verify_area_conservation:
            merged_area = float(
                self._call("pattern_api", "GetPatternPieceArea", [merged_idx], timeout=timeout)
            )
            expected_sum = area_a + area_b
            rel_err = abs(merged_area - expected_sum) / expected_sum
            area_check = {
                "passed": rel_err <= area_rel_tol,
                "before_areas": [area_a, area_b],
                "expected_area": expected_sum,
                "merged_area": merged_area,
                "rel_error": round(rel_err, 6),
                "rel_tol": area_rel_tol,
            }
            if not area_check["passed"]:
                raise ValueError(
                    f"MERGE_AREA_CONSERVATION_FAILED: expected={expected_sum}, "
                    f"merged={merged_area}, rel_error={rel_err:.4f}"
                )

        return {
            "merged_sources": [name_a, name_b],
            "merged_index": merged_idx,
            "merged_name": after_names[merged_idx],
            "before_count": len(before_names),
            "after_count": len(after_names),
            "area_conservation": area_check,
            "invalidates_topology": True,
        }

    def offset_internal_line(
        self,
        pattern_ref: int | str,
        *,
        line_index: int,
        count: int,
        distance_mm: float,
        reverse: bool = False,
        extend: bool = True,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        """Offset an outline edge as internal line(s) and read back internal shape info."""
        if type(line_index) is not int or line_index < 0:
            raise ValueError("OFFSET_LINE_INDEX_INVALID")
        if type(count) is not int or not (1 <= count <= 256):
            raise ValueError("OFFSET_LINE_COUNT_INVALID")
        if (
            type(distance_mm) not in (int, float)
            or not math.isfinite(float(distance_mm))
            or float(distance_mm) <= 0.0
        ):
            raise ValueError("OFFSET_DISTANCE_POSITIVE_REQUIRED")
        names = self._read_pattern_names(timeout=timeout)
        idx, name = resolve_pattern_ref(pattern_ref, names)
        self._call(
            "pattern_api",
            "OffsetAsInternalLine",
            [idx, line_index, count, float(distance_mm), bool(reverse), bool(extend)],
            timeout=timeout,
        )
        shapes = self._call("utility_api", "GetInternalShapeInformation", [idx], timeout=timeout)
        return {
            "pattern_index": idx,
            "pattern_name": name,
            "line_index": line_index,
            "count": count,
            "distance_mm": float(distance_mm),
            "internal_shapes": shapes if isinstance(shapes, list) else [],
        }

    def distribute_internal_lines(
        self,
        pattern_ref: int | str,
        *,
        line_indices: Sequence[int],
        count: int,
        straight_line: bool = True,
        perpendicular: bool = False,
        graduate_lengths: bool = False,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        """Distribute internal lines between segments via exact .263 API spelling."""
        if len(line_indices) < 2 or any(type(i) is not int or i < 0 for i in line_indices):
            raise ValueError("DISTRIBUTE_LINE_INDICES_INVALID")
        if type(count) is not int or not (1 <= count <= 256):
            raise ValueError("DISTRIBUTE_LINE_COUNT_INVALID")
        names = self._read_pattern_names(timeout=timeout)
        idx, name = resolve_pattern_ref(pattern_ref, names)
        self._call(
            "pattern_api",
            "DistribueInternalLinesbetweenSegments",
            [
                idx,
                list(line_indices),
                count,
                bool(straight_line),
                bool(perpendicular),
                bool(graduate_lengths),
            ],
            timeout=timeout,
        )
        shapes = self._call("utility_api", "GetInternalShapeInformation", [idx], timeout=timeout)
        return {
            "pattern_index": idx,
            "pattern_name": name,
            "line_indices": list(line_indices),
            "count": count,
            "internal_shapes": shapes if isinstance(shapes, list) else [],
        }

    def delete_patterns_safe(
        self,
        target_refs: Sequence[int | str],
        *,
        checkpoint_callback: Callable[[str], Any] | None = None,
        checkpoint_label: str = "before_delete_patterns",
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        """Checkpoint first, delete in strictly descending index order, verify remaining names."""
        ckpt_fn = checkpoint_callback or self.checkpoint_callback
        if ckpt_fn is None:
            session_ckpt = getattr(self.session, "checkpoint", None)
            if callable(session_ckpt):
                ckpt_fn = session_ckpt
        if ckpt_fn is None:
            raise ValueError(
                "DELETE_PATTERNS_CHECKPOINT_REQUIRED: supply checkpoint_callback before deletion"
            )

        current_names = self._read_pattern_names(timeout=timeout)
        plan = plan_descending_deletion(target_refs, current_names)
        checkpoint_receipt = ckpt_fn(checkpoint_label)

        for idx in plan["ordered_indices"]:
            self._call("pattern_api", "DeletePatternPiece", [idx], timeout=timeout)

        after_names = self._read_pattern_names(timeout=timeout)
        if after_names != plan["expected_remaining_names"]:
            raise ValueError(
                f"DELETE_PATTERNS_READBACK_MISMATCH: expected {plan['expected_remaining_names']}, "
                f"got {after_names}"
            )
        return {
            "checkpoint": checkpoint_receipt,
            "deleted_indices_descending": plan["ordered_indices"],
            "deleted_names": plan["ordered_names"],
            "remaining_names": after_names,
            "before_count": plan["before_count"],
            "after_count": len(after_names),
            "invalidates_topology": True,
        }

    def set_grainline(
        self,
        pattern_ref: int | str,
        angle_deg: float,
        *,
        tolerance_deg: float = 0.05,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        """Set pattern piece grainline angle in degrees and verify readback."""
        if type(angle_deg) not in (int, float) or not math.isfinite(float(angle_deg)):
            raise ValueError("GRAINLINE_ANGLE_INVALID")
        angle = float(angle_deg)
        if not (-360.0 <= angle <= 360.0):
            raise ValueError("GRAINLINE_ANGLE_OUT_OF_RANGE")
        names = self._read_pattern_names(timeout=timeout)
        idx, name = resolve_pattern_ref(pattern_ref, names)
        self._call("pattern_api", "SetPatternPieceGrainDirection", [idx, angle], timeout=timeout)
        observed = self._call(
            "pattern_api", "GetPatternPieceGrainDirection", [idx], timeout=timeout
        )
        if type(observed) not in (int, float) or not math.isfinite(float(observed)):
            raise ValueError(f"GRAINLINE_READBACK_INVALID:{observed!r}")
        if _angular_diff_deg(float(observed), angle) > tolerance_deg:
            raise ValueError(
                f"GRAINLINE_READBACK_MISMATCH: expected {angle} deg, got {observed} deg"
            )
        return {
            "pattern_index": idx,
            "pattern_name": name,
            "requested_angle_deg": angle,
            "observed_angle_deg": float(observed),
        }

    def inspect_pattern_geometry(
        self,
        pattern_ref: int | str,
        *,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        """Read full 2D geometry, area, bbox, pos, grainline, links, and internal shapes."""
        names = self._read_pattern_names(timeout=timeout)
        idx, name = resolve_pattern_ref(pattern_ref, names)
        outline_points = self._call(
            "pattern_api", "GetPatternOutlinePoints", [idx], timeout=timeout
        )
        area = self._call("pattern_api", "GetPatternPieceArea", [idx], timeout=timeout)
        raw_bbox = self._call("pattern_api", "GetBoundingBoxOfPattern", [idx], timeout=timeout)
        bbox = parse_bbox_dict(raw_bbox)
        pos = self._call("pattern_api", "GetPatternPiecePos", [idx], timeout=timeout)
        grain_deg = self._call(
            "pattern_api", "GetPatternPieceGrainDirection", [idx], timeout=timeout
        )
        classification = self._call(
            "pattern_api", "GetPatternPieceClassification", [idx], timeout=timeout
        )
        linked_indices = self._call("pattern_api", "GetLinkedPatternIndex", [idx], timeout=timeout)
        internal_shapes = self._call(
            "utility_api", "GetInternalShapeInformation", [idx], timeout=timeout
        )
        return {
            "pattern_index": idx,
            "pattern_name": name,
            "outline_points": outline_points,
            "area": float(area),
            "bbox": bbox,
            "pos_2d": list(pos) if isinstance(pos, (list, tuple)) else pos,
            "grainline_angle_deg": float(grain_deg),
            "classification": classification,
            "linked_indices": list(linked_indices) if isinstance(linked_indices, list) else [],
            "internal_shapes": internal_shapes if isinstance(internal_shapes, list) else [],
        }

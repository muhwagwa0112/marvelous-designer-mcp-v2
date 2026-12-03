"""Orchestration workflows for WP-4 partial/full sewing, connectivity, seamtaping & topstitching."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from ..adapters.sewing_ops import (
    SewingOpsError,
    build_topstitch_line_payload,
    decode_seamline_result,
    parse_connectivity_json,
    validate_partial_seam_request,
    validate_seamtaping_request,
    validate_topstitch_rgba,
)
from ..modal_hazards import modal_hazard
from ..shared.seam_cpx import decode_cpx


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
        raise SewingOpsError(
            exc.reason_code,
            f"{capability_id} failed: {exc.reason_code}",
            details={"capability_id": capability_id, "response": exc.receipt},
        ) from exc


class SewingAndTopstitchRunner:
    """High-level WP-4 workflow runner over a V4/authoring MD session."""

    def __init__(self, session: Any, *, timeout: float = 60.0) -> None:
        self.session = session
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
            raise SewingOpsError("MODAL_HAZARD_REFUSED", hazard)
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

    def _read_line_length(
        self, pattern_index: int, line_index: int, internal_index: int | None
    ) -> float:
        if internal_index is None:
            raw = self._invoke(
                "pattern_api",
                "GetLineLength",
                (pattern_index, line_index),
                capability_suffix="outline",
            )
        else:
            raw = self._invoke(
                "pattern_api",
                "GetLineLength",
                (pattern_index, internal_index, line_index),
                capability_suffix="internal",
            )
        if type(raw) not in (int, float) or not math.isfinite(float(raw)):
            raise SewingOpsError(
                "LINE_LENGTH_READBACK_INVALID",
                f"GetLineLength returned non-numeric value {raw!r}",
            )
        return float(raw)

    def sew_partial(
        self,
        pattern_a: int,
        line_a: int,
        interval_a: tuple[float, float] = (0.0, 1.0),
        rev_a: bool = False,
        *,
        pattern_b: int,
        line_b: int,
        interval_b: tuple[float, float] = (0.0, 1.0),
        rev_b: bool = False,
        internal_a: int | None = None,
        internal_b: int | None = None,
        allow_length_mismatch_ratio: float = 1.35,
        gather_or_ease: bool = False,
        read_line_lengths: bool = True,
        verify_connectivity: bool = True,
    ) -> dict[str, Any]:
        """Create a partial seamline pair group with pre-checks and connectivity readback."""
        # Validate indices, intervals, and self-sew BEFORE any native call.
        validate_partial_seam_request(
            pattern_a,
            line_a,
            interval_a,
            rev_a,
            pattern_b,
            line_b,
            interval_b,
            rev_b,
            internal_a=internal_a,
            internal_b=internal_b,
            allow_length_mismatch_ratio=allow_length_mismatch_ratio,
            gather_or_ease=gather_or_ease,
        )
        length_a: float | None = None
        length_b: float | None = None
        if read_line_lengths:
            length_a = self._read_line_length(pattern_a, line_a, internal_a)
            length_b = self._read_line_length(pattern_b, line_b, internal_b)
        plan = validate_partial_seam_request(
            pattern_a,
            line_a,
            interval_a,
            rev_a,
            pattern_b,
            line_b,
            interval_b,
            rev_b,
            internal_a=internal_a,
            internal_b=internal_b,
            length_a_mm=length_a,
            length_b_mm=length_b,
            allow_length_mismatch_ratio=allow_length_mismatch_ratio,
            gather_or_ease=gather_or_ease,
        )

        before_count = int(self._invoke("pattern_api", "GetSeamlinePairGroupCount"))
        raw_code = self._invoke(
            "pattern_api",
            "AddSeamlinePairGroupPartial",
            plan["partial_args"],
            capability_suffix=plan["overload"],
        )
        decoded = decode_seamline_result(raw_code)
        if not decoded["ok"]:
            raise SewingOpsError(
                decoded["reason_code"],
                f"AddSeamlinePairGroupPartial failed with {decoded['enum_name']} ({raw_code!r})",
                details={"result_code": raw_code, "overload": plan["overload"]},
            )
        after_count = int(self._invoke("pattern_api", "GetSeamlinePairGroupCount"))
        delta = after_count - before_count
        if delta < 1:
            raise SewingOpsError(
                "SEAM_COUNT_DID_NOT_INCREMENT",
                (
                    f"Seamline pair group count did not increment "
                    f"(before={before_count}, after={after_count})"
                ),
                details={"before_count": before_count, "after_count": after_count},
            )

        connectivity: dict[str, Any] | None = None
        shared_groups: list[int] = []
        if verify_connectivity:
            raw_conn = self._invoke(
                "pattern_api",
                "GetPatternGroupsBySeamlineConnectivity",
                (True, True),
            )
            connectivity = parse_connectivity_json(raw_conn)
            groups_a = set(
                self._invoke("pattern_api", "GetSeamlinePairGroupListInPattern", (pattern_a,)) or ()
            )
            groups_b = set(
                self._invoke("pattern_api", "GetSeamlinePairGroupListInPattern", (pattern_b,)) or ()
            )
            shared_groups = sorted(groups_a & groups_b)

        return {
            "status": "ok",
            "mode": "partial",
            "overload": plan["overload"],
            "swapped": plan["swapped"],
            "result_code": decoded["code"],
            "result_enum": decoded["enum_name"],
            "before_count": before_count,
            "after_count": after_count,
            "delta": delta,
            "effective_length_a_mm": plan["effective_length_a_mm"],
            "effective_length_b_mm": plan["effective_length_b_mm"],
            "arc_length_ratio": plan["arc_length_ratio"],
            "symmetric_ratio": plan["symmetric_ratio"],
            "warnings": plan["warnings"],
            "shared_seam_groups": shared_groups,
            "connectivity": connectivity,
        }

    def sew_full(
        self,
        pattern_a: int,
        line_a: int,
        rev_a: bool = False,
        *,
        pattern_b: int,
        line_b: int,
        rev_b: bool = False,
        internal_a: int | None = None,
        internal_b: int | None = None,
        allow_length_mismatch_ratio: float = 1.35,
        gather_or_ease: bool = False,
        read_line_lengths: bool = True,
        verify_connectivity: bool = True,
    ) -> dict[str, Any]:
        """Create a full-edge seamline pair group via ``AddSeamlinePairGroup``."""
        validate_partial_seam_request(
            pattern_a,
            line_a,
            (0.0, 1.0),
            rev_a,
            pattern_b,
            line_b,
            (0.0, 1.0),
            rev_b,
            internal_a=internal_a,
            internal_b=internal_b,
            allow_length_mismatch_ratio=allow_length_mismatch_ratio,
            gather_or_ease=gather_or_ease,
        )
        length_a: float | None = None
        length_b: float | None = None
        if read_line_lengths:
            length_a = self._read_line_length(pattern_a, line_a, internal_a)
            length_b = self._read_line_length(pattern_b, line_b, internal_b)
        plan = validate_partial_seam_request(
            pattern_a,
            line_a,
            (0.0, 1.0),
            rev_a,
            pattern_b,
            line_b,
            (0.0, 1.0),
            rev_b,
            internal_a=internal_a,
            internal_b=internal_b,
            length_a_mm=length_a,
            length_b_mm=length_b,
            allow_length_mismatch_ratio=allow_length_mismatch_ratio,
            gather_or_ease=gather_or_ease,
        )

        before_count = int(self._invoke("pattern_api", "GetSeamlinePairGroupCount"))
        ok = self._invoke(
            "pattern_api",
            "AddSeamlinePairGroup",
            plan["full_args"],
            capability_suffix=plan["overload"],
        )
        if ok is not True:
            raise SewingOpsError(
                "FULL_SEW_FAILED",
                f"AddSeamlinePairGroup returned {ok!r}",
                details={"overload": plan["overload"]},
            )
        after_count = int(self._invoke("pattern_api", "GetSeamlinePairGroupCount"))
        delta = after_count - before_count

        connectivity: dict[str, Any] | None = None
        shared_groups: list[int] = []
        if verify_connectivity:
            raw_conn = self._invoke(
                "pattern_api",
                "GetPatternGroupsBySeamlineConnectivity",
                (True, True),
            )
            connectivity = parse_connectivity_json(raw_conn)
            groups_a = set(
                self._invoke("pattern_api", "GetSeamlinePairGroupListInPattern", (pattern_a,)) or ()
            )
            groups_b = set(
                self._invoke("pattern_api", "GetSeamlinePairGroupListInPattern", (pattern_b,)) or ()
            )
            shared_groups = sorted(groups_a & groups_b)

        return {
            "status": "ok",
            "mode": "full",
            "overload": plan["overload"],
            "swapped": plan["swapped"],
            "before_count": before_count,
            "after_count": after_count,
            "delta": delta,
            "effective_length_a_mm": plan["effective_length_a_mm"],
            "effective_length_b_mm": plan["effective_length_b_mm"],
            "arc_length_ratio": plan["arc_length_ratio"],
            "symmetric_ratio": plan["symmetric_ratio"],
            "warnings": plan["warnings"],
            "shared_seam_groups": shared_groups,
            "connectivity": connectivity,
        }

    def inspect_seam_topology(
        self,
        *,
        pattern_indices: Sequence[int] | None = None,
        include_attachments: bool = True,
        include_components: bool = True,
        cpx_export_path: Path | str | None = None,
    ) -> dict[str, Any]:
        """Inspect seam groups and pattern connectivity without deprecated ``ExportPatternJSON``."""
        raw_conn = self._invoke(
            "pattern_api",
            "GetPatternGroupsBySeamlineConnectivity",
            (include_attachments, include_components),
        )
        parsed_conn = parse_connectivity_json(raw_conn)
        group_count = int(self._invoke("pattern_api", "GetSeamlinePairGroupCount"))
        groups: list[dict[str, Any]] = []
        for idx in range(group_count):
            name = str(self._invoke("pattern_api", "GetSeamlinePairGroupNameW", (idx,)))
            groups.append({"index": idx, "name": name})

        if pattern_indices is None:
            discovered: set[int] = set()
            for comp in parsed_conn["connected_components"]:
                discovered.update(comp["pattern_indices"])
            for iso in parsed_conn["isolated_panels"]:
                if iso["pattern_index"] is not None:
                    discovered.add(iso["pattern_index"])
            target_patterns = sorted(discovered)
        else:
            target_patterns = [int(i) for i in pattern_indices]

        pattern_seam_lists: dict[int, list[int]] = {}
        for p_idx in target_patterns:
            raw_list = self._invoke("pattern_api", "GetSeamlinePairGroupListInPattern", (p_idx,))
            pattern_seam_lists[p_idx] = [int(g) for g in (raw_list or ())]

        cpx_exported = False
        cpx_path_str: str | None = None
        seam_endpoints: list[dict[str, Any]] = []
        cpx_decode_note: str | None = None

        if cpx_export_path is not None:
            cpx_path = Path(cpx_export_path)
            cpx_path_str = str(cpx_path)
            exported = self._invoke("pattern_api", "ExportPatternCPX", (cpx_path_str,))
            if exported is not True:
                raise SewingOpsError(
                    "CPX_EXPORT_FAILED",
                    f"ExportPatternCPX returned {exported!r} for {cpx_path_str}",
                )
            cpx_exported = True
            if cpx_path.is_file():
                try:
                    cpx_data = decode_cpx(cpx_path.read_bytes())
                    seam_endpoints = list(cpx_data.get("SeamLinePairGroupList", []))
                except ValueError as exc:
                    cpx_decode_note = str(exc)

        return {
            "status": "ok",
            "uses_deprecated_pattern_json": False,
            "seam_group_count": group_count,
            "groups": groups,
            "pattern_seam_lists": pattern_seam_lists,
            "connected_components": parsed_conn["connected_components"],
            "isolated_panels": parsed_conn["isolated_panels"],
            "component_count": parsed_conn["component_count"],
            "isolated_count": parsed_conn["isolated_count"],
            "seam_groups_from_connectivity": parsed_conn["seam_groups"],
            "cpx_exported": cpx_exported,
            "cpx_path": cpx_path_str,
            "seam_endpoints": seam_endpoints,
            "cpx_decode_note": cpx_decode_note,
        }

    def apply_seamtaping(
        self,
        pattern_index: int,
        line_index: int,
        *,
        enabled: bool = True,
        width_mm: float | None = 10.0,
    ) -> dict[str, Any]:
        """Apply stay-tape seamtaping and width (using exact SDK ``Sametaping`` spelling)."""
        validated = validate_seamtaping_request(
            pattern_index, line_index, enabled=enabled, width_mm=width_mm
        )
        self._invoke(
            "pattern_api",
            "SetPatternPieceSeamtaping",
            (validated["pattern_index"], validated["line_index"], validated["enabled"]),
        )
        width_applied = False
        if validated["enabled"] and validated["width_mm"] is not None:
            self._invoke(
                "pattern_api",
                "SetPatternPieceSametapingWidth",
                (validated["pattern_index"], validated["line_index"], validated["width_mm"]),
            )
            width_applied = True
        return {
            "status": "ok",
            "pattern_index": validated["pattern_index"],
            "line_index": validated["line_index"],
            "enabled": validated["enabled"],
            "width_mm": validated["width_mm"] if width_applied else None,
            "width_applied": width_applied,
            "width_api": "SetPatternPieceSametapingWidth" if width_applied else None,
        }

    def configure_and_apply_topstitch(
        self,
        style_index: int,
        *,
        target: Literal["segment", "seamline", "internal_line"],
        pattern_index: int | None = None,
        line_index: int | None = None,
        seamline_group_index: int | None = None,
        start_ratio: float = 0.0,
        end_ratio: float = 1.0,
        internal_line_number: int | None = None,
        internal_start_xy: tuple[float, float] | None = None,
        internal_end_xy: tuple[float, float] | None = None,
        anchor_name: str = "CLOAPI_ANCHOR_CENTER",
        colorway_index: int = 0,
        stitch_line_index: int = 0,
        name: str | None = None,
        color_rgba: tuple[int, int, int, int] | None = None,
        color_name: str | None = None,
        number_of_lines: int | None = None,
        distance_mm: float | None = None,
        width_mm: float | None = None,
        offset_index: int | None = None,
        opacity: int | None = None,
        model_type: int | None = None,
        segment_stitch_index: int | None = None,
        z_offset_mm: float | None = None,
        curved: bool | None = None,
        curved_length: int | None = None,
        curved_right_angled: bool | None = None,
        extend_start: bool | None = None,
        extend_end: bool | None = None,
    ) -> dict[str, Any]:
        """Configure topstitch style attributes, apply to target, and verify readbacks."""
        if type(style_index) is not int or style_index < 0:
            raise SewingOpsError("INVALID_INDEX", f"style_index must be >= 0, got {style_index!r}")
        if target not in {"segment", "seamline", "internal_line"}:
            raise SewingOpsError("INVALID_TOPSTITCH_TARGET", f"Unsupported target {target!r}")
        if color_rgba is not None and color_name is not None:
            raise SewingOpsError(
                "AMBIGUOUS_TOPSTITCH_COLOR",
                "Provide either color_rgba or color_name, not both",
            )
        if color_rgba is not None:
            color_rgba = validate_topstitch_rgba(color_rgba)

        # Build internal-line payload upfront so invalid geometry/anchor fails before style edits.
        internal_payload: dict[str, Any] | None = None
        if target == "internal_line":
            if (
                pattern_index is None
                or internal_line_number is None
                or internal_start_xy is None
                or internal_end_xy is None
            ):
                raise SewingOpsError(
                    "MISSING_INTERNAL_LINE_ARGS",
                    "internal_line target requires pattern_index, internal_line_number, "
                    "internal_start_xy, and internal_end_xy",
                )
            internal_payload = build_topstitch_line_payload(
                internal_line_number, internal_start_xy, internal_end_xy, anchor_name
            )
        elif target == "segment":
            if pattern_index is None or line_index is None:
                raise SewingOpsError(
                    "MISSING_SEGMENT_ARGS",
                    "segment target requires pattern_index and line_index",
                )
        elif target == "seamline":
            if seamline_group_index is None:
                raise SewingOpsError(
                    "MISSING_SEAMLINE_ARGS",
                    "seamline target requires seamline_group_index",
                )
            if not (0.0 <= start_ratio < end_ratio <= 1.0):
                raise SewingOpsError(
                    "INVALID_PARTIAL_INTERVAL",
                    f"seamline topstitch interval must satisfy 0 <= start < end <= 1, "
                    f"got ({start_ratio}, {end_ratio})",
                )

        # 1. Configure style properties (always passing explicit colorway/line index).
        if name is not None:
            self._invoke("utility_api", "SetTopStitchName", (style_index, name))
        if model_type is not None:
            ok = self._invoke(
                "pattern_api", "SetTopstitchStyleModelType", (style_index, model_type)
            )
            if ok is not True:
                raise SewingOpsError("TOPSTITCH_MODEL_TYPE_FAILED", f"Returned {ok!r}")
        if color_rgba is not None:
            self._invoke(
                "utility_api",
                "SetTopStitchColor",
                (style_index, stitch_line_index, *color_rgba),
                capability_suffix="rgba",
            )
        elif color_name is not None:
            ok = self._invoke(
                "utility_api",
                "SetTopStitchColor",
                (style_index, stitch_line_index, color_name),
                capability_suffix="color_name",
            )
            if ok is not True:
                raise SewingOpsError("TOPSTITCH_COLOR_FAILED", f"Returned {ok!r}")
        if number_of_lines is not None:
            self._invoke(
                "utility_api",
                "SetTopStitchNumberOfLines",
                (style_index, colorway_index, number_of_lines),
            )
        if distance_mm is not None:
            self._invoke(
                "utility_api",
                "SetTopStitchDistanceValue",
                (style_index, colorway_index, float(distance_mm)),
            )
        if width_mm is not None:
            self._invoke(
                "utility_api",
                "SetTopStitchWidthValue",
                (style_index, colorway_index, float(width_mm)),
            )
        if offset_index is not None:
            self._invoke("utility_api", "SetTopStitchOffsetIndex", (style_index, offset_index))
        if opacity is not None:
            self._invoke(
                "utility_api",
                "SetTopStitchOpacity",
                (style_index, stitch_line_index, opacity),
            )

        # 2. Apply topstitch to target.
        if target == "segment":
            applied = self._invoke(
                "pattern_api", "AddSegmentTopstitch", (pattern_index, line_index, style_index)
            )
        elif target == "seamline":
            applied = self._invoke(
                "pattern_api",
                "AddSeamlineTopstitch",
                (seamline_group_index, float(start_ratio), float(end_ratio), style_index),
            )
        else:
            assert internal_payload is not None
            applied = self._invoke(
                "utility_api",
                "PlaceTopstitchOnInternalLine",
                (
                    colorway_index,
                    pattern_index,
                    style_index,
                    internal_payload["line"],
                    internal_payload["anchor"],
                ),
            )
        if applied is not True:
            raise SewingOpsError(
                "TOPSTITCH_APPLY_FAILED",
                f"Applying topstitch to target={target!r} returned {applied!r}",
            )

        # 3. Optional assigned-instance modifiers.
        if pattern_index is not None and segment_stitch_index is not None:
            if z_offset_mm is not None:
                self._invoke(
                    "pattern_api",
                    "SetPatternAssignedTopstitchZOffset",
                    (pattern_index, segment_stitch_index, float(z_offset_mm)),
                )
            if curved is not None:
                self._invoke(
                    "pattern_api",
                    "SetPatternAssignedTopstitchCurved",
                    (pattern_index, segment_stitch_index, curved),
                )
            if curved_length is not None:
                self._invoke(
                    "pattern_api",
                    "SetPatternAssignedTopstitchCurvedLength",
                    (pattern_index, segment_stitch_index, curved_length),
                )
            if curved_right_angled is not None:
                self._invoke(
                    "pattern_api",
                    "SetPatternAssignedTopstitchCurvedRightAngled",
                    (pattern_index, segment_stitch_index, curved_right_angled),
                )
            if extend_start is not None:
                self._invoke(
                    "pattern_api",
                    "SetPatternAssignedTopstitchExtendStart",
                    (pattern_index, segment_stitch_index, extend_start),
                )
            if extend_end is not None:
                self._invoke(
                    "pattern_api",
                    "SetPatternAssignedTopstitchExtendEnd",
                    (pattern_index, segment_stitch_index, extend_end),
                )

        # 4. Readback verification of modified style & assignment properties.
        readback: dict[str, Any] = {}
        mismatches: list[str] = []
        if number_of_lines is not None:
            obs = self._invoke(
                "utility_api", "GetTopStitchNumberOfLines", (style_index, colorway_index)
            )
            readback["number_of_lines"] = obs
            if obs != number_of_lines:
                hint = (
                    " (MD 2026.1.263 returns -1 for Texture-mode topstitch styles; "
                    "pass model_type=1 for OBJ-mode multi-line topstitches)"
                    if obs == -1
                    else ""
                )
                mismatches.append(f"number_of_lines: expected {number_of_lines}, got {obs}{hint}")
        if distance_mm is not None:
            obs = self._invoke(
                "utility_api", "GetTopStitchDistanceValue", (style_index, colorway_index)
            )
            readback["distance_mm"] = obs
            if type(obs) not in (int, float) or not math.isclose(obs, distance_mm, abs_tol=1e-3):
                mismatches.append(f"distance_mm: expected {distance_mm}, got {obs}")
        if width_mm is not None:
            obs = self._invoke(
                "utility_api", "GetTopStitchWidthValue", (style_index, colorway_index)
            )
            readback["width_mm"] = obs
            if type(obs) not in (int, float) or not math.isclose(obs, width_mm, abs_tol=1e-3):
                mismatches.append(f"width_mm: expected {width_mm}, got {obs}")
        if offset_index is not None:
            obs = self._invoke("utility_api", "GetTopStitchOffsetIndex", (style_index,))
            readback["offset_index"] = obs
            readback["offset_value_mm"] = self._invoke(
                "utility_api", "GetTopStitchOffsetValue", (style_index,)
            )
            if obs != offset_index:
                mismatches.append(f"offset_index: expected {offset_index}, got {obs}")
        if opacity is not None:
            obs = self._invoke(
                "utility_api", "GetTopStitchOpacity", (style_index, stitch_line_index)
            )
            readback["opacity"] = obs
            if obs != opacity:
                mismatches.append(f"opacity: expected {opacity}, got {obs}")
        if color_rgba is not None:
            obs_color = self._invoke(
                "utility_api", "GetTopStitchColor", (style_index, stitch_line_index)
            )
            readback["color"] = obs_color
        if pattern_index is not None:
            readback["assigned_topstitch"] = self._invoke(
                "pattern_api", "GetPatternAssignedTopstitch", (pattern_index,)
            )
            if segment_stitch_index is not None and z_offset_mm is not None:
                obs_z = self._invoke(
                    "pattern_api",
                    "GetPatternAssignedTopstitchZOffset",
                    (pattern_index, segment_stitch_index),
                )
                readback["z_offset_mm"] = obs_z
                if type(obs_z) not in (int, float) or not math.isclose(
                    obs_z, z_offset_mm, abs_tol=1e-3
                ):
                    mismatches.append(f"z_offset_mm: expected {z_offset_mm}, got {obs_z}")

        if mismatches:
            raise SewingOpsError(
                "TOPSTITCH_READBACK_MISMATCH",
                "; ".join(mismatches),
                details={"mismatches": mismatches, "readback": readback},
            )

        return {
            "status": "ok",
            "style_index": style_index,
            "target": target,
            "readback": readback,
        }

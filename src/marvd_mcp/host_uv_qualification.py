"""Measured contour/UV calculations and an installed current-native producer.

Geometry fits are candidates. Only an independently calibrated, exact-runtime
source may attach their results to the garment rest observer.
"""

import math
from copy import deepcopy

from . import uv_boundary_alignment as alignment
from .garment_rest import RestCaptureUnavailable, _source_paths
from .garment_uv_rest import GarmentUVRestObserver
from .host_measurement_capture import collect_read
from .presets.export_profiles import ExportError
from .scene.snapshots import ObservedSnapshot
from .shared import build_qualification as builds
from .shared.codec import canonical_bytes, digest, loads
from .shared.native_pattern_binding import _index, _number, _point, _rows
from .shared.protocol import ProtocolError


def _require(value, reason):
    if not value:
        raise RestCaptureUnavailable(reason)


def parse_linear_native_contour(raw, expected_name):
    payload = loads(raw) if type(raw) is str else loads(canonical_bytes(raw))
    rows = payload.get("Pattern InputInformation") if type(payload) is dict else None
    _require(
        type(rows) is list and len(rows) == 1 and type(rows[0]) is dict,
        "NATIVE_CONTOUR_SCHEMA_UNSUPPORTED",
    )
    pattern = rows[0]
    _require(pattern.get("Pattern name") == expected_name, "NATIVE_CONTOUR_TARGET_CHANGED")
    children = pattern.get("Children Information")
    _require(
        type(children) is list
        and len(children) == 2
        and type(children[0]) is dict
        and set(children[0]) == {"Children shape count"}
        and type(children[1]) is dict
        and children[1].get("Shape type") == "Base Line",
        "NATIVE_CONTOUR_LINEAR_BASE_ONLY",
    )
    base = children[1]
    points = _rows(base.get("PointList"), "Point count", "Point index")
    lines = _rows(base.get("LineList"), "Line count", "Line index")
    _require(3 <= len(points) <= 256 and len(lines) == len(points), "NATIVE_CONTOUR_LAYOUT_INVALID")
    _require(
        all(line.get("Line type") == "Straight type" for line in lines),
        "NATIVE_CONTOUR_CURVE_SOURCE_REQUIRED",
    )
    return {
        "shape_index": _index(base.get("Shape index")),
        "points_native": [
            list(_point([p.get("Point positionX"), p.get("Point positionY")])) for p in points
        ],
        "line_lengths_native": [_number(line.get("Line length")) for line in lines],
        "unit": None,
    }


def _boundary_result(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except alignment.UVBoundaryError as error:
        raise RestCaptureUnavailable(error.reason_code) from error


def ordered_uv_boundary(mesh):
    return _boundary_result(alignment.ordered_uv_boundary, mesh)


def affine_from_three(uv, xy):
    return _boundary_result(alignment.affine_from_three, uv, xy)


def transform2(matrix, point):
    return alignment.transform2(matrix, point)


def unique_boundary_transform(
    uv_boundary,
    native_mm_boundary,
    tolerance_mm,
    *,
    simplification_tolerance_uv=None,
    texture_coordinates=None,
    anchors=(),
    linear_rule=None,
):
    return _boundary_result(
        alignment.unique_boundary_transform,
        uv_boundary,
        native_mm_boundary,
        tolerance_mm,
        simplification_tolerance_uv=simplification_tolerance_uv,
        texture_coordinates=texture_coordinates,
        anchors=anchors,
        linear_rule=linear_rule,
    )


def current_uv_geometry_candidate(
    mesh,
    native_mm_boundary,
    tolerance_mm,
    *,
    source_paths_sha256,
    anchors=(),
    linear_rule=None,
    simplification_tolerance_uv=None,
):
    return _boundary_result(
        alignment.current_uv_geometry_candidate,
        mesh,
        native_mm_boundary,
        tolerance_mm,
        source_paths_sha256=source_paths_sha256,
        anchors=anchors,
        linear_rule=linear_rule,
        simplification_tolerance_uv=simplification_tolerance_uv,
    )


class NativeContourUVQualificationSource:
    """Installed callback: fresh parent-budgeted reads plus the current admitted OBJ.

    ``calibration`` is an installed source/session observation, never public JSON.
    Its unit binding and uv_native_mapping feature must already exist in the
    exact-build registry. A fit cannot create that independent calibration.
    """

    def __init__(self, session, measurement, plan, *, calibration):
        from .garment_observation import GarmentMeasurementObserver

        _require(
            type(measurement) is GarmentMeasurementObserver
            and measurement.session is session
            and isinstance(calibration, ObservedSnapshot)
            and calibration.source is session,
            "UV_INSTALLED_CALIBRATION_SOURCE_REQUIRED",
        )
        self.session, self.measurement, self.plan = session, measurement, plan
        self.calibration = deepcopy(calibration.value)

    def install(self):
        observer = GarmentUVRestObserver(
            self.session, self.measurement, qualification_observer=self
        )
        self.measurement.set_rest_source(observer)
        return observer

    def _calibration(self, scope):
        value = self.calibration
        _require(
            value.get("contract") == "native_uv_build_calibration_v1"
            and value.get("runtime_fingerprint") == scope["runtime_fingerprint"],
            "UV_BUILD_CALIBRATION_STALE",
        )
        unit = value.get("unit_binding")
        builds.validate_unit_binding(unit)
        _require(
            unit["executable_sha256"] == scope["instance"].get("executable_identity"),
            "UV_CALIBRATION_EXECUTABLE_CHANGED",
        )
        runtime = getattr(self.session, "_runtime_snapshot", None)
        _require(
            type(runtime) is dict
            and runtime.get("md_build") == unit["md_build"]
            and runtime.get("python_abi") == unit["python_abi"],
            "UV_CALIBRATION_RUNTIME_CHANGED",
        )
        signatures = builds.runtime_signatures(
            runtime, [("pattern_api", name) for name in builds.PATTERN_SIGNATURES]
        )
        builds.validate_unit_binding(unit, signatures=signatures)
        selected = builds.select_build_contract(
            "uv_native_mapping",
            executable_sha256=unit["executable_sha256"],
            md_build=unit["md_build"],
            python_abi=unit["python_abi"],
            source=builds.source_contract(),
            signatures=signatures,
        )
        _require(
            value.get("build_qualification") == selected["binding"], "UV_BUILD_CALIBRATION_CHANGED"
        )
        calibration = selected["calibration"]
        for key in ("validation_receipts", "transform_validation_receipts"):
            _require(
                type(calibration.get(key)) is list
                and calibration[key]
                and all(type(row) is dict and row for row in calibration[key]),
                "UV_INDEPENDENT_TRANSFORM_CALIBRATION_REQUIRED",
            )
        _require(
            calibration.get("orientation") in {"preserved", "mirrored"}
            and type(calibration.get("tolerance_mm")) in (float, int)
            and 0 < calibration["tolerance_mm"] <= 0.1,
            "UV_INDEPENDENT_TRANSFORM_CALIBRATION_REQUIRED",
        )
        return calibration, selected["evidence_id"], unit

    def _linear_rule(self, calibration):
        # This row comes from select_build_contract(), not self.calibration or
        # a caller's observation JSON. Exact profile binding includes options,
        # exporter binding and coordinate settings used by the current source.
        row = calibration.get("linear_rule")
        if row is None:
            return None
        profiles = {role: digest(config) for role, config in self.measurement.configs.items()}
        _require(
            type(row) is dict and row.get("measurement_profiles") == profiles,
            "UV_LINEAR_RULE_EXPORT_PROFILE_CHANGED",
        )
        receipts = row.get("validation_receipts")
        _require(
            type(receipts) is list
            and receipts
            and all(type(receipt) is dict and receipt for receipt in receipts),
            "UV_LINEAR_RULE_INDEPENDENT_REFERENCE_REQUIRED",
        )
        tolerance = row.get("tolerance_mm")
        _require(
            type(tolerance) in (int, float)
            and math.isfinite(tolerance)
            and 0 < tolerance <= calibration["tolerance_mm"],
            "UV_LINEAR_RULE_TOLERANCE_UNQUALIFIED",
        )
        return alignment.CalibratedLinearRule(
            row.get("uv_displacements"), row.get("native_displacements_mm"), tolerance
        )

    def __call__(self, context, observation=None):
        try:
            return self._observe(context, observation)
        except (RestCaptureUnavailable, ExportError, ProtocolError):
            raise
        except (ValueError, KeyError, TypeError, IndexError) as error:
            raise RestCaptureUnavailable(
                "UV_NATIVE_SOURCE_SCHEMA_UNSUPPORTED:" + str(error)[:160]
            ) from error

    def _observe(self, context, observation=None):
        context.require(self.session)
        _require(
            getattr(self.measurement, "_active_measurement_contract", None)
            in {"thin_unwelded_measurement_v1", "thin_unwelded_measurement_v2"},
            "UV_MEASUREMENT_PREFLIGHT_REQUIRED",
        )
        _, scope = self.measurement.current_scope(context)
        try:
            calibration, calibration_id, unit = self._calibration(scope)
        except ValueError as error:
            if isinstance(error, RestCaptureUnavailable):
                raise
            raise RestCaptureUnavailable(str(error)) from error
        if observation is not None:
            _require(
                self.measurement.admits(observation) and observation.get("scope") == scope,
                "UV_REST_SAMPLE_BINDING_REQUIRED",
            )
        patterns = {pattern.id: pattern for pattern in self.plan.recipe.patterns}
        _require(
            patterns and set(patterns) <= set(context.indices), "UV_NATIVE_PANEL_BINDING_REQUIRED"
        )
        if observation is not None:
            _require(set(patterns) == set(observation["garments"]), "UV_NATIVE_PANEL_SET_CHANGED")
        sample_id = (
            observation.get("sample_identities", {}).get("garment", {}).get("sample_id")
            if observation is not None
            else "pre_export"
        )
        if observation is not None and sample_id is None:
            sample_id = observation["artifacts"]["garment"]["sha256"]
        panels, receipts = {}, []
        tolerance = calibration["tolerance_mm"]
        linear_rule = self._linear_rule(calibration)
        from .shared.native_grainline import _observed_vector, installed_angle_bases

        angle_bases = [
            basis
            for basis in installed_angle_bases()
            if all(
                getattr(basis, key) == unit[key]
                for key in ("executable_sha256", "md_build", "python_abi")
            )
        ]
        _require(len(angle_bases) <= 1, "UV_NATIVE_GRAINLINE_CALIBRATION_AMBIGUOUS")
        for name, pattern in patterns.items():
            paths = _source_paths(pattern)
            outline = paths["outline"]
            _require(
                len(paths) == 1
                and outline["closed"] is True
                and all(not edge["controls_mm"] for edge in outline["edges"]),
                "UV_LINEAR_OUTLINE_SOURCE_REQUIRED",
            )
            index = context.indices[name]
            prefix = ("native_uv", self.plan.plan_id, sample_id, name)

            def read(function, args, label, prefix=prefix):
                result = collect_read(
                    self.session,
                    "pattern_api",
                    function,
                    args,
                    context=context,
                    key=(prefix, label),
                )
                receipts.append(
                    {
                        "request_id": result["request_id"],
                        "operation_sha256": digest(result["operation"]),
                        "receipt_sha256": digest(result["native_result"]),
                    }
                )
                return result["value"]

            native_name = read("GetPatternPieceName", [index], "name")
            _require(native_name == pattern.name, "UV_NATIVE_TARGET_CHANGED")
            raw = read("GetPatternInputInformation", [index], "contour")
            contour = parse_linear_native_contour(raw, native_name)
            points = contour["points_native"]  # Unit binding above only admits mm.
            expected = [edge["start_mm"] for edge in outline["edges"]]
            _require(len(points) == len(expected), "UV_NATIVE_SOURCE_PATH_CHANGED")
            matches = sum(
                all(
                    math.dist(points[i], expected[(shift + direction * i) % len(points)])
                    <= tolerance
                    for i in range(len(points))
                )
                for direction in (1, -1)
                for shift in range(len(points))
            )
            _require(matches == 1, "UV_NATIVE_SOURCE_PATH_CHANGED")
            for segment, length in enumerate(contour["line_lengths_native"]):
                direct = read("GetLineLength", [index, segment], ("length", segment))
                child = read(
                    "GetLineLength",
                    [index, contour["shape_index"], segment],
                    ("child_length", segment),
                )
                _require(
                    all(
                        type(v) in (int, float)
                        and math.isfinite(v)
                        and v > 0
                        and abs(v - length) <= tolerance
                        for v in (direct, child)
                    )
                    and abs(
                        length - math.dist(points[segment], points[(segment + 1) % len(points)])
                    )
                    <= tolerance,
                    "UV_NATIVE_LENGTH_READBACK_CHANGED",
                )
            confirmed = read("GetPatternInputInformation", [index], "confirm_contour")
            _require(digest(raw) == digest(confirmed), "UV_NATIVE_CONTOUR_CHANGED_DURING_READ")
            row = {
                "native_contours_mm": [points],
                "source_paths_sha256": digest(paths),
                "grainline": None,
                "validation_receipts": deepcopy(receipts),
            }
            if angle_bases:
                basis = angle_bases[0]
                grain_calibration = {
                    "zero_axis": list(basis.zero_axis),
                    "positive_rotation": basis.positive_rotation,
                    "period_degrees": basis.period_degrees,
                    "validation_receipts": list(basis.validation_receipts),
                }
                from .shared.native_grainline import SIGNATURES

                _require(
                    len(basis.zero_axis) == 2
                    and all(type(x) in (int, float) and math.isfinite(x) for x in basis.zero_axis)
                    and abs(math.hypot(*basis.zero_axis) - 1) <= 1e-12
                    and basis.positive_rotation in {"clockwise", "counterclockwise"}
                    and basis.period_degrees in (180, 360),
                    "UV_NATIVE_GRAINLINE_CALIBRATION_INVALID",
                )
                builds.validate_feature_binding(
                    "native_grainline_angle",
                    basis.build_qualification,
                    unit,
                    signatures=builds.runtime_signatures(
                        self.session._runtime_snapshot,
                        [
                            ("pattern_api", function)
                            for function in {**builds.PATTERN_SIGNATURES, **SIGNATURES}
                        ],
                    ),
                    calibration=grain_calibration,
                )
                angle = read("GetPatternPieceGrainDirection", [index], "grain_angle")
                _require(
                    type(angle) in (int, float) and math.isfinite(angle),
                    "UV_NATIVE_GRAINLINE_UNAVAILABLE",
                )
                row["grainline"] = {
                    "vector_rest2d": _observed_vector(angle, grain_calibration),
                    "validation_receipts": [
                        deepcopy(receipts[-1]),
                        {
                            "evidence_id": basis.evidence_id,
                            "independent_angle_receipts": list(basis.validation_receipts),
                        },
                    ],
                }
            if observation is not None:
                mesh = observation["garments"][name]
                target = mesh.get("native_target", {})
                _require(
                    target.get("native_index") == index
                    and target.get("native_name") == native_name,
                    "UV_NATIVE_TARGET_CHANGED",
                )
                candidate = current_uv_geometry_candidate(
                    mesh,
                    points,
                    tolerance,
                    source_paths_sha256=digest(paths),
                    linear_rule=linear_rule,
                )
                _require(
                    candidate["candidate"]["orientation"] == calibration["orientation"],
                    "UV_CURRENT_ORIENTATION_CHANGED",
                )
                grain = row["grainline"]
                row.update(
                    candidate["candidate"],
                    native_target=deepcopy(target),
                    boundary_validation={
                        key: candidate[key]
                        for key in (
                            "source_boundary_vt_indices",
                            "source_corner_vt_indices",
                            "source_boundary_vt_spans",
                            "native_boundary_point_spans",
                            "alignment_shift",
                            "alignment_direction",
                            "geometric_candidate_count",
                            "proposal_tolerance_uv",
                            "maximum_boundary_residual_mm",
                        )
                    },
                )
                row["boundary_validation"]["installed_linear_rule_sha256"] = (
                    digest(calibration["linear_rule"]) if linear_rule is not None else None
                )
                row["grainline"] = grain
            panels[name] = row
        _require(
            self.measurement.current_scope(context)[1] == scope,
            "UV_NATIVE_SCOPE_CHANGED_DURING_READ",
        )
        value = {
            "contract": "same_export_uv_rest_v2"
            if self.measurement._artifact_scope()
            else "same_export_uv_rest_v1",
            "scope": scope,
            "profiles": {role: digest(config) for role, config in self.measurement.configs.items()},
            "calibration_id": calibration_id,
            "panels": panels,
            "validation_receipts": [*deepcopy(calibration["validation_receipts"]), *receipts],
            "transform_validation_receipts": deepcopy(calibration["transform_validation_receipts"]),
        }
        if observation is not None:
            value.update(
                sample_artifact_sha256=observation["artifacts"]["garment"]["sha256"],
                sample_id=sample_id,
            )
        return ObservedSnapshot(value, self.session)

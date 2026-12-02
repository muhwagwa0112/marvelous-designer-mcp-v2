"""Pure math for an independently measured native cubic descriptor.

This file neither discovers a native grammar nor issues MD authority. A runtime
factory must first authenticate the descriptor against its exact installed build
record. No default VertexType, native unit, control order or closure is supplied.
"""

import hashlib
import json
import math
from copy import deepcopy
from fractions import Fraction


def require(value, reason):
    if not value:
        raise ValueError(reason)


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode("utf-8")
    ).hexdigest()


def finite(value):
    require(type(value) in (int, float) and math.isfinite(value), "CURVE_FINITE_NUMBER_REQUIRED")
    return float(value)


def point(value):
    require(isinstance(value, (tuple, list)) and len(value) == 2, "CURVE_POINT2_REQUIRED")
    return tuple(finite(item) for item in value)


def at(value, path):
    require(isinstance(path, (list, tuple)) and path, "CURVE_TYPED_NATIVE_PATH_REQUIRED")
    for key in path:
        require(
            (type(value) is dict and type(key) is str and key in value)
            or (type(value) is list and type(key) is int and 0 <= key < len(value)),
            "CURVE_NATIVE_READBACK_PATH_CHANGED",
        )
        value = value[key]
    return value


def affine(descriptor):
    value = descriptor["mm_from_native"]
    matrix = tuple(point(row) for row in value["matrix"])
    require(len(matrix) == 2, "CURVE_AFFINE2_REQUIRED")
    origin = point(value["translation_mm"])
    a, b = matrix[0]
    c, d = matrix[1]
    determinant = a * d - b * c
    size = max(abs(x) for row in matrix for x in row)
    require(size > 0 and abs(determinant) > 1e-12 * size * size, "CURVE_AFFINE_ILL_CONDITIONED")
    inverse = ((d / determinant, -b / determinant), (-c / determinant, a / determinant))
    return matrix, origin, inverse


def mul(matrix, vector):
    return tuple(sum(a * b for a, b in zip(row, vector, strict=True)) for row in matrix)


def validate_descriptor(descriptor):
    """Structural/numerical validation only; references are not authenticated here."""
    require(
        descriptor.get("contract") == "measured_native_cubic_points_v1"
        and type(descriptor.get("native_unit")) is str
        and descriptor.get("source_binding_sha256")
        and descriptor.get("independent_validation_refs"),
        "CURVE_MEASURED_DESCRIPTOR_REQUIRED",
    )
    affine(descriptor)
    require(
        finite(descriptor["coordinate_error_bound_mm"]) >= 0,
        "CURVE_COORDINATE_ERROR_BOUND_REQUIRED",
    )
    require(
        descriptor.get("join") in {"shared_endpoint_once", "complete_edges"}
        and descriptor.get("closed_end")
        in {"omit_duplicate_endpoint", "retain_duplicate_endpoint"},
        "CURVE_MEASURED_JOIN_AND_CLOSURE_REQUIRED",
    )
    for kind, names in (
        ("line", {"start", "end"}),
        ("cubic", {"start", "control1", "control2", "end"}),
    ):
        tokens = descriptor["tokens"][kind]
        require(
            type(tokens) is list
            and len(tokens) == len(names)
            and {row.get("role") for row in tokens} == names,
            "CURVE_DIRECT_CONTROL_TOKEN_GRAMMAR_REQUIRED",
        )
        require(
            tokens[0]["role"] == "start" and tokens[-1]["role"] == "end",
            "CURVE_FORWARD_ENDPOINT_GRAMMAR_REQUIRED",
        )
        require(
            tokens[0]["coordinate"] == tokens[-1]["coordinate"] == "absolute",
            "CURVE_ABSOLUTE_ENDPOINT_GRAMMAR_REQUIRED",
        )
        for token in tokens:
            # These are the actual compiler's permitted type codes. Their meaning
            # still comes solely from the measured descriptor; none is assigned here.
            require(
                type(token.get("native_type")) is int and token["native_type"] in {0, 2, 3},
                "CURVE_NATIVE_TYPE_OUTSIDE_COMPILER_CONTRACT",
            )
            require(
                token.get("coordinate") in {"absolute", "relative_to_start", "relative_to_end"},
                "CURVE_CONTROL_COORDINATE_CONVENTION_REQUIRED",
            )
    return descriptor


def cubic_controls(segment):
    """Existing geometry.model.Segment: 0=line, 1=quadratic, 2=cubic controls."""
    a, d = (segment.start.x, segment.start.y), (segment.end.x, segment.end.y)
    controls = tuple((p.x, p.y) for p in segment.controls)
    if len(controls) == 2:
        return tuple(map(point, (a, *controls, d)))
    if len(controls) == 1:
        q = controls[0]
        return (
            point(a),
            tuple(a[i] + 2 * (q[i] - a[i]) / 3 for i in range(2)),
            tuple(d[i] + 2 * (q[i] - d[i]) / 3 for i in range(2)),
            point(d),
        )
    require(not controls, "CURVE_UNSUPPORTED_DEGREE")
    return (
        point(a),
        tuple(a[i] + (d[i] - a[i]) / 3 for i in range(2)),
        tuple(a[i] + 2 * (d[i] - a[i]) / 3 for i in range(2)),
        point(d),
    )


class MeasuredPointCurveCodec:
    """Actual compile_pattern(curve_codec=...) signature, no host side effects.

    Only a measured direct endpoint/control grammar is accepted. A rational or
    interpolating native spline needs its own measured codec; this does not
    approximate it or reinterpret its tags as Bezier controls.
    """

    def __init__(self, descriptor):
        self.descriptor = deepcopy(validate_descriptor(descriptor))

    def __call__(self, contour, native_unit):
        d = self.descriptor
        require(native_unit == d["native_unit"], "CURVE_NATIVE_UNIT_BINDING_CHANGED")
        _, origin, inverse = affine(d)
        contour = contour.millimetres()
        result = []
        for segment in contour.segments:
            controls = cubic_controls(segment)
            roles = dict(zip(("start", "control1", "control2", "end"), controls, strict=True))
            native = {
                key: mul(inverse, tuple(value[i] - origin[i] for i in range(2)))
                for key, value in roles.items()
            }
            values = []
            kind = "cubic" if segment.controls else "line"
            for token in d["tokens"][kind]:
                value = native[token["role"]]
                coordinate = token["coordinate"]
                if coordinate != "absolute":
                    base = native["start" if coordinate == "relative_to_start" else "end"]
                    value = tuple(value[i] - base[i] for i in range(2))
                values.append((*value, token["native_type"]))
            if result and d["join"] == "shared_endpoint_once":
                require(result[-1] == values[0], "CURVE_SHARED_ENDPOINT_TOKEN_CONFLICT")
                values = values[1:]
            result.extend(values)
        if contour.closed and d["closed_end"] == "omit_duplicate_endpoint":
            require(result[0] == result[-1], "CURVE_CLOSED_ENDPOINT_TOKEN_CONFLICT")
            result.pop()
        return result


def decode_cubic_readback(raw, descriptor):
    """Read four ACTUAL control points from an installed, observed getter grammar.

    A polyline has no such native-kind/control proof and is rejected. The producer
    authenticates raw before passing it here and retains its request/receipt hash.
    """
    validate_descriptor(descriptor)
    schema = descriptor["readback"]
    require(
        at(raw, schema["kind_path"]) == schema["native_cubic_kind"],
        "CURVE_NATIVE_CUBIC_KIND_NOT_OBSERVED",
    )
    fields = schema["control_fields"]
    require(
        set(fields) == {"start", "control1", "control2", "end"},
        "CURVE_NATIVE_FOUR_CONTROL_FIELDS_REQUIRED",
    )
    native = {
        name: point((at(raw, row["x_path"]), at(raw, row["y_path"])))
        for name, row in fields.items()
    }
    require(
        fields["start"]["coordinate"] == fields["end"]["coordinate"] == "absolute",
        "CURVE_READBACK_ABSOLUTE_ENDPOINTS_REQUIRED",
    )
    for name in ("control1", "control2"):
        mode = fields[name]["coordinate"]
        require(
            mode in {"absolute", "relative_to_start", "relative_to_end"},
            "CURVE_NATIVE_HANDLE_CONVENTION_REQUIRED",
        )
        if mode != "absolute":
            base = native["start" if mode == "relative_to_start" else "end"]
            native[name] = tuple(native[name][i] + base[i] for i in range(2))
    matrix, origin, _ = affine(descriptor)
    controls = tuple(
        tuple(value[i] + origin[i] for i in range(2))
        for value in (
            mul(matrix, native[name]) for name in ("start", "control1", "control2", "end")
        )
    )
    direction = schema["parameter_direction"]
    require(direction in {"forward", "reverse"}, "CURVE_PARAMETER_DIRECTION_UNMEASURED")
    return controls if direction == "forward" else tuple(reversed(controls))


def split_half(controls):
    levels = [tuple(map(point, controls))]
    while len(levels[-1]) > 1:
        levels.append(
            tuple(
                tuple((a[i] + b[i]) / 2 for i in range(2))
                for a, b in zip(levels[-1], levels[-1][1:], strict=False)
            )
        )
    return tuple(level[0] for level in levels), tuple(level[-1] for level in reversed(levels))


def verify_cubic_readback(
    expected_controls, actual_controls, *, tolerance_mm, max_nodes=4096, max_depth=24
):
    """Bernstein convex-hull bound over the WHOLE same-parameter cubic interval.

    Subdivision only tightens the proof on the difference polynomial. It never
    replaces the requested cubic or constructs native polyline geometry.
    """
    tolerance = finite(tolerance_mm)
    require(
        tolerance >= 0
        and type(max_nodes) is int
        and max_nodes > 0
        and type(max_depth) is int
        and 0 <= max_depth <= 52,
        "CURVE_PROOF_BOUNDS_INVALID",
    )
    a, b = tuple(map(point, expected_controls)), tuple(map(point, actual_controls))
    require(len(a) == len(b) == 4, "CURVE_CUBIC_CONTROL_COUNT_REQUIRED")
    # A float's exact rational value avoids an underestimated error bound near
    # tolerance. This proves the decoded numerical model, not hidden SDK fields.
    difference = tuple(
        tuple(Fraction(x[i]) - Fraction(y[i]) for i in range(2)) for x, y in zip(a, b, strict=True)
    )
    tolerance_squared = Fraction(tolerance) ** 2

    def squared(p):
        return sum(v * v for v in p)

    def halves(values):
        levels = [values]
        while len(levels[-1]) > 1:
            levels.append(
                tuple(
                    tuple((p[i] + q[i]) / 2 for i in range(2))
                    for p, q in zip(levels[-1], levels[-1][1:], strict=False)
                )
            )
        return tuple(level[0] for level in levels), tuple(level[-1] for level in reversed(levels))

    stack, nodes, accepted_upper_squared = [(difference, 0)], 0, Fraction(0)
    while stack:
        if nodes >= max_nodes:
            return {"state": "inconclusive", "reason": "CURVE_PROOF_NODE_LIMIT", "nodes": nodes}
        controls, depth = stack.pop()
        nodes += 1
        upper = max(squared(p) for p in controls)
        if upper <= tolerance_squared:
            accepted_upper_squared = max(accepted_upper_squared, upper)
            continue
        left, right = halves(controls)
        witness = max(squared(controls[0]), squared(controls[-1]), squared(left[-1]))
        if witness > tolerance_squared:
            return {"state": "mismatch", "witness_squared_mm2": str(witness), "nodes": nodes}
        if depth >= max_depth:
            return {"state": "inconclusive", "reason": "CURVE_PROOF_DEPTH_LIMIT", "nodes": nodes}
        stack.extend(((right, depth + 1), (left, depth + 1)))
    return {
        "state": "matched",
        "whole_interval_error_upper_squared_mm2": str(accepted_upper_squared),
        "nodes": nodes,
        "representation": "cubic_polynomial",
        "native_authority_issued": False,
    }


class MeasuredCurveReadbackObserver:
    """Concrete existing-getter -> measured grammar -> typed observation adapter.

    ``inventory`` paths are installed paths actually observed in
    GetPatternInputInformation, not guessed native field names. This adapter
    cannot be installed if that getter lacks controls or explicit closedness.
    Point-table indirection is deliberately unsupported until its real grammar
    is supplied; a missing direct-control field never becomes a sampled curve.
    """

    def __init__(
        self,
        context,
        descriptor,
        *,
        stage_key,
        mapping_tolerance_mm,
        max_edges=512,
        max_sample_points=16384,
    ):
        require(
            type(stage_key) is tuple
            and stage_key
            and finite(mapping_tolerance_mm) > 0
            and type(max_edges) is int
            and max_edges > 0
            and type(max_sample_points) is int
            and max_sample_points > 0,
            "CURVE_READBACK_SCOPE_AND_BOUNDS_REQUIRED",
        )
        self.context, self.descriptor = context, deepcopy(validate_descriptor(descriptor))
        self.stage_key, self.tolerance = stage_key, float(mapping_tolerance_mm)
        self.max_edges, self.max_sample_points = max_edges, max_sample_points
        require(
            self.descriptor["coordinate_error_bound_mm"] <= self.tolerance / 8,
            "CURVE_COORDINATE_SOURCE_TOO_IMPRECISE_FOR_BINDING",
        )
        self.last_controls, self.source_receipts = [], []

    def _read(self, session, snapshot, row, function, args, key):
        from marvd_mcp.fabric_checkpoint import returned
        from marvd_mcp.shared.codec import digest

        capability = "api.pattern_api." + function
        if function == "GetLineLength" and len(args) == 3:
            capability += ".internal"
        operation = {
            "kind": "api",
            "capability_id": capability,
            "module": "pattern_api",
            "function": function,
            "workflow": None,
            "args": list(args),
            "kwargs": {},
        }
        binding = session.binding(operation)
        require(set(binding["effects"]) == {"scene_read"}, "CURVE_READBACK_GETTER_EFFECT_CHANGED")
        response = self.context.stages.call(
            (*self.stage_key, *key),
            operation,
            observed_preconditions=("scene_observed", "target_resolved"),
            target_preconditions=session.target_guard(row, snapshot.value),
        )
        require(
            response.get("transport_state") == "responded"
            and response.get("api_outcome") == "success"
            and response.get("native_started") is True
            and response.get("effect_state") in {None, "none"}
            and response.get("postcondition_state") not in {"failed", "unavailable"}
            and response.get("request_id"),
            "CURVE_READBACK_ORIGINAL_UNSETTLED",
        )
        self.source_receipts.append(
            {
                "request_id": response["request_id"],
                "native_result_sha256": digest(response),
                "operation": operation,
            }
        )
        return returned(response)

    @staticmethod
    def _rows(value, rows_path, count_path, skip):
        rows, count = at(value, rows_path), at(value, count_path)
        require(
            type(rows) is list
            and type(skip) is int
            and 0 <= skip <= 1
            and type(count) is int
            and 0 <= count <= 4096
            and len(rows[skip:]) == count
            and all(type(row) is dict for row in rows[skip:]),
            "CURVE_NATIVE_INVENTORY_COUNT_CHANGED",
        )
        return rows[skip:]

    def observe_pattern(self, session, snapshot, pattern_index):
        from marvd_mcp.geometry.binding import (
            NativeEdgeObservation,
            NativePathObservation,
            NativePatternObservation,
        )
        from marvd_mcp.geometry.model import Contour, Point, Segment
        from marvd_mcp.geometry.outline import flatten, signed_area
        from marvd_mcp.shared.codec import digest, loads

        self.context.require(session)
        require(
            session is self.context.session
            and snapshot.source is session
            and snapshot.value["instance"] == session.instance.to_dict()
            and snapshot.value["document_id"] == session.document_id
            and snapshot.value["topology_epoch"] == session.topology_epoch,
            "CURVE_READBACK_CURRENT_NATIVE_SCOPE_REQUIRED",
        )
        rows = [row for row in snapshot.value["patterns"] if row["index"] == pattern_index]
        require(len(rows) == 1, "CURVE_READBACK_TARGET_AMBIGUOUS")
        row, schema = rows[0], self.descriptor["inventory"]
        self.last_controls, self.source_receipts = [], []
        raw = self._read(
            session,
            snapshot,
            row,
            "GetPatternInputInformation",
            [pattern_index],
            ("input", pattern_index),
        )
        raw = loads(raw) if type(raw) is str else raw
        name = self._read(
            session, snapshot, row, "GetPatternPieceName", [pattern_index], ("name", pattern_index)
        )
        require(
            name == row["name"] == at(raw, schema["pattern_name_path"]),
            "CURVE_READBACK_PATTERN_NAME_CHANGED",
        )
        paths = self._rows(
            raw, schema["paths_path"], schema["paths_count_path"], schema["paths_header_rows"]
        )
        native_paths, seen_children, total_edges, total_points = [], set(), 0, 0
        linear = self.descriptor["line_readback"]
        matrix, origin, _ = affine(self.descriptor)

        def native_point(value, fields):
            p = point((at(value, fields["x_path"]), at(value, fields["y_path"])))
            transformed = mul(matrix, p)
            return tuple(transformed[i] + origin[i] for i in range(2))

        for path in paths:
            index = at(path, schema["native_shape_index_path"])
            require(type(index) is int and index >= 0, "CURVE_NATIVE_SHAPE_ADDRESS_UNOBSERVED")
            outer = at(path, schema["shape_kind_path"]) == schema["outer_shape_kind"]
            child = None if outer else index
            require(child not in seen_children, "CURVE_NATIVE_PATH_IDENTITY_AMBIGUOUS")
            seen_children.add(child)
            closed = at(path, schema["closed_path"])
            require(
                type(closed) is bool and (not outer or closed), "CURVE_NATIVE_CLOSEDNESS_UNOBSERVED"
            )
            edges = self._rows(
                path, schema["edges_path"], schema["edges_count_path"], schema["edges_header_rows"]
            )
            total_edges += len(edges)
            require(edges and total_edges <= self.max_edges, "CURVE_READBACK_EDGE_BUDGET")
            observations, segments, addresses = [], [], set()
            for edge in edges:
                edge_index = at(edge, schema["native_edge_index_path"])
                require(
                    type(edge_index) is int and edge_index >= 0 and edge_index not in addresses,
                    "CURVE_NATIVE_EDGE_ADDRESS_AMBIGUOUS",
                )
                addresses.add(edge_index)
                kind = at(edge, self.descriptor["readback"]["kind_path"])
                if kind == self.descriptor["readback"]["native_cubic_kind"]:
                    controls = decode_cubic_readback(edge, self.descriptor)
                    segment = Segment(
                        str(edge_index),
                        Point(*controls[0]),
                        Point(*controls[3]),
                        (Point(*controls[1]), Point(*controls[2])),
                    )
                    samples = flatten(
                        segment, self.tolerance / 8, max_segments=self.max_sample_points
                    )
                    sample_error = self.tolerance / 8 + self.descriptor["coordinate_error_bound_mm"]
                    observed_kind = "native_cubic"
                else:
                    require(
                        kind == linear["native_line_kind"], "CURVE_NATIVE_EDGE_KIND_UNSUPPORTED"
                    )
                    a, b = native_point(edge, linear["start"]), native_point(edge, linear["end"])
                    segment = Segment(str(edge_index), Point(*a), Point(*b))
                    controls, samples, sample_error = (
                        cubic_controls(segment),
                        (Point(*a), Point(*b)),
                        self.descriptor["coordinate_error_bound_mm"],
                    )
                    observed_kind = "native_line"
                total_points += len(samples)
                require(total_points <= self.max_sample_points, "CURVE_READBACK_SAMPLE_BUDGET")
                length = self._read(
                    session,
                    snapshot,
                    row,
                    "GetLineLength",
                    [pattern_index, index, edge_index],
                    ("length", pattern_index, index, edge_index),
                )
                scale = finite(self.descriptor["mm_per_native_line_length"])
                require(
                    scale > 0 and finite(length) > 0, "CURVE_NATIVE_LENGTH_UNIT_OR_VALUE_UNOBSERVED"
                )
                observations.append(
                    NativeEdgeObservation(
                        edge_index, tuple(samples), float(length) * scale, sample_error
                    )
                )
                segments.append(segment)
                self.last_controls.append(
                    {
                        "child_index": child,
                        "segment_index": edge_index,
                        "native_kind": observed_kind,
                        "controls_mm": [list(p) for p in controls],
                        "coordinate_error_bound_mm": self.descriptor["coordinate_error_bound_mm"],
                    }
                )
            for first, second in zip(segments, segments[1:], strict=False):
                require(
                    math.dist((first.end.x, first.end.y), (second.start.x, second.start.y))
                    <= self.tolerance / 8,
                    "CURVE_NATIVE_FORWARD_CONNECTIVITY_UNOBSERVED",
                )
            winding = None
            if closed:
                require(
                    math.dist(
                        (segments[-1].end.x, segments[-1].end.y),
                        (segments[0].start.x, segments[0].start.y),
                    )
                    <= self.tolerance / 8,
                    "CURVE_NATIVE_CLOSURE_MISMATCH",
                )
                area = signed_area(Contour(tuple(segments), "mm", True))
                require(area != 0, "CURVE_NATIVE_ZERO_AREA_PATH")
                winding = "ccw" if area > 0 else "cw"
            native_paths.append(NativePathObservation(child, closed, winding, tuple(observations)))
        require(None in seen_children, "CURVE_NATIVE_OUTLINE_MISSING")
        self.context.require(session)
        require(
            snapshot.value["topology_epoch"] == session.topology_epoch,
            "CURVE_TOPOLOGY_CHANGED_DURING_READ",
        )
        observation_id = "native-curve:" + digest(
            {
                "descriptor": self.descriptor,
                "controls": self.last_controls,
                "receipts": self.source_receipts,
            }
        )
        return NativePatternObservation(
            session,
            observation_id,
            digest(session.instance.to_dict()),
            session.document_id,
            session.topology_epoch,
            pattern_index,
            name,
            tuple(native_paths),
            True,
        )


def verify_bound_cubic_semantics(compiled_pattern, binding, native_control_records):
    """Call AFTER existing bind_native_edges; this is the exact semantic check."""
    controls = {(row["child_index"], row["segment_index"]): row for row in native_control_records}
    require(len(controls) == len(native_control_records), "CURVE_SEMANTIC_READBACK_DUPLICATE")
    result = []
    for path in compiled_pattern.paths:
        require(
            path.approximation_tolerance_mm is None,
            "CURVE_EXACT_ROUTE_CANNOT_CONSUME_POLYLINE_APPROXIMATION",
        )
        for edge in path.source.millimetres().segments:
            mapped = binding.edge(path.id, edge.id)
            native = controls[(mapped.child_index, mapped.segment_index)]
            if edge.controls:
                require(native["native_kind"] == "native_cubic", "CURVE_NATIVE_SEMANTICS_LOST")
            actual = (
                native["controls_mm"]
                if mapped.native_forward
                else list(reversed(native["controls_mm"]))
            )
            allowance = path.validation_tolerance_mm - finite(native["coordinate_error_bound_mm"])
            require(allowance >= 0, "CURVE_PHYSICAL_SOURCE_UNCERTAINTY_EXCEEDS_REQUIREMENT")
            proof = verify_cubic_readback(cubic_controls(edge), actual, tolerance_mm=allowance)
            require(
                proof["state"] == "matched",
                "CURVE_EXACT_READBACK_NOT_ESTABLISHED:" + proof["state"],
            )
            result.append(
                {
                    "shape_id": path.id,
                    "edge_id": edge.id,
                    "native_kind": native["native_kind"],
                    "proof": proof,
                }
            )
    return result

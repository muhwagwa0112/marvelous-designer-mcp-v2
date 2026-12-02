"""WP10 AC-065..069 acceptance specifications. Synthetic adapters are test-only."""

from __future__ import annotations

import json
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from marvd_mcp.adapters.pattern import PatternSpec, compile_pattern
from marvd_mcp.adapters.sewing import (
    DOCUMENTED_SIGNATURES,
    LengthPolicy,
    NativeSeamEnd,
    NativeSeamObservation,
    SeamInventory,
    SewingContract,
    SewTarget,
    compile_sewing,
    verify_sewing_targets,
)
from marvd_mcp.geometry import (
    Contour,
    EdgeBinding,
    GeometryError,
    NativeEdgeObservation,
    NativePathObservation,
    NativePatternObservation,
    PatternBinding,
    Point,
    Segment,
    bind_native_edges,
    contour_from_points,
    require_current,
    validate_outline,
)
from marvd_mcp.shared.codec import NativeCodec, digest
from marvd_mcp.workflows.recipes import EdgeTarget, Recipe, RecipeRunner, RecipeSeam


def square(size=10, *, unit="mm"):
    return contour_from_points([(0, 0), (size, 0), (size, size), (0, size)], unit=unit, closed=True)


@pytest.mark.parametrize(
    "points",
    [
        [(0, 0), (0, 0), (2, 2), (0, 2)],
        [(0, 0), (2, 2), (0, 2), (2, 0)],
        [(0, 0), (4, 0), (2, 0), (2, 2), (0, 2)],
        [(0, 0), (4, 0), (4, 4), (2, 0), (0, 4)],
        [(0, 0), (1, 0), (2, 0)],
    ],
)
def test_invalid_contours_fail_before_any_native_work(points):
    with pytest.raises(GeometryError):
        validate_outline(contour_from_points(points, unit="mm", closed=True))


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf"), True])
def test_nonfinite_and_boolean_coordinates_are_rejected(value):
    with pytest.raises(GeometryError):
        Point(value, 0)


def test_units_winding_area_and_explicit_closure():
    observed = validate_outline(square(2, unit="cm"))
    assert observed.area_mm2 == 400
    assert observed.winding == "ccw"
    assert observed.contour.segments[0].end == Point(20, 0)
    with pytest.raises(GeometryError, match="CLOSED_OUTLINE_REQUIRED"):
        validate_outline(replace(square(), closed=False))
    with pytest.raises(GeometryError, match="EXPLICIT_PHYSICAL_UNIT_REQUIRED"):
        square(unit="normalized")


def curved_shape():
    return Contour(
        (
            Segment("curve", Point(0, 0), Point(10, 0), (Point(2, -4), Point(8, -4))),
            Segment("right", Point(10, 0), Point(10, 10)),
            Segment("top", Point(10, 10), Point(0, 10)),
            Segment("left", Point(0, 10), Point(0, 0)),
        ),
        "mm",
        True,
    )


def test_curves_preserved_until_explicit_approximation():
    spec = PatternSpec("panel", "Panel", curved_shape())
    with pytest.raises(
        GeometryError, match="NATIVE_CURVE_CODEC_OR_EXPLICIT_APPROXIMATION_REQUIRED"
    ):
        compile_pattern(spec, native_unit="mm")
    compiled = compile_pattern(spec, native_unit="mm", approximation_tolerance_mm=0.05)
    shape = compiled.paths[0]
    assert shape.source.segments[0].controls == spec.outline.segments[0].controls
    assert shape.approximation_tolerance_mm == 0.05
    assert len(shape.execution.segments) > 4
    assert all(not edge.controls for edge in shape.execution.segments)
    assert shape.semantic_edges.count("curve") > 1


def test_point_payload_uses_real_tuple_codec_and_native_units():
    compiled = compile_pattern(PatternSpec("p", "P", square(20)), native_unit="cm")
    args = compiled.creation_operation()["args"]
    decoded = NativeCodec().decode(args[0])
    assert decoded == [(0.0, 0.0, 0), (2.0, 0.0, 0), (2.0, 2.0, 0), (0.0, 2.0, 0)]
    assert type(decoded[0]) is tuple


def topology(compiled, source, *, index=0, epoch=0):
    edges = tuple(
        NativeEdgeObservation(native_index, (edge.start, edge.end), 10)
        for native_index, edge in zip(
            (7, 2, 9, 4), compiled.paths[0].execution.segments, strict=False
        )
    )
    return NativePatternObservation(
        source,
        str(uuid4()),
        "instance",
        "document",
        epoch,
        index,
        compiled.name,
        (NativePathObservation(None, True, "ccw", tuple(reversed(edges))),),
        True,
    )


def test_binding_uses_geometry_not_native_order_and_accepts_index_zero():
    source = object()
    compiled = compile_pattern(PatternSpec("p", "P", square()), native_unit="mm")
    observed = topology(compiled, source)
    bound = bind_native_edges(
        compiled,
        observed,
        session=source,
        reference_id="managed",
        instance_key="instance",
        document_id="document",
        topology_epoch=0,
        tolerance_mm=0.01,
    )
    assert bound.pattern_index == 0
    assert bound.edge("outline", "edge:0").segment_index == 7
    assert bound.edge("outline", "edge:1").segment_index == 2
    with pytest.raises(GeometryError, match="TOPOLOGY_STALE"):
        require_current(bound, instance_key="instance", document_id="document", topology_epoch=1)


def test_incomplete_native_mapping_never_invents_an_edge():
    source = object()
    compiled = compile_pattern(PatternSpec("p", "P", square()), native_unit="mm")
    with pytest.raises(GeometryError, match="NATIVE_EDGE_MAP_UNOBSERVED"):
        bind_native_edges(
            compiled,
            replace(topology(compiled, source), complete=False),
            session=source,
            reference_id="managed",
            instance_key="instance",
            document_id="document",
            topology_epoch=0,
            tolerance_mm=0.01,
        )


def seam_fixture(child_a=None, child_b=None, *, length_a=10, length_b=10):
    source = object()

    def pattern(index, child, length):
        shape = "outline" if child is None else "internal"
        return PatternBinding(
            str(index),
            "instance",
            "document",
            3,
            index,
            "Panel",
            (EdgeBinding(shape, "edge", child, index + 5, True, length),),
            "observed",
        )

    a, b = pattern(0, child_a, length_a), pattern(1, child_b, length_b)
    first = SewTarget(a, a.edges[0].shape_id, "edge")
    second = SewTarget(b, b.edges[0].shape_id, "edge", True)
    before = SeamInventory(source, "before", "instance", "document", 3, (), True)
    contract = SewingContract(DOCUMENTED_SIGNATURES, "BooleanSuccess", "native-return-fixture")
    return source, first, second, before, contract


def sew_compile(fixture, policy=None):
    source, first, second, before, contract = fixture
    return compile_sewing(
        first,
        second,
        policy=policy or LengthPolicy("match", 0.03, "reject"),
        existing=before,
        contract=contract,
        session=source,
        instance_key="instance",
        document_id="document",
        topology_epoch=3,
    )


@pytest.mark.parametrize(
    "a,b,args",
    [
        (None, None, [0, 5, 1, 6, True, False]),
        (None, 0, [0, 5, 1, 0, 6, True, False]),
        (0, 2, [0, 0, 5, 1, 2, 6, True, False]),
        (0, None, [1, 6, 0, 0, 5, False, True]),
    ],
)
def test_three_documented_overloads_and_inner_first_swap(a, b, args):
    action = sew_compile(seam_fixture(a, b))
    assert action.operation["function"] == "AddSeamlinePairGroup"
    assert action.operation["args"] == args


def test_documented_signatures_match_repository_manifest():
    manifest = json.loads(
        (Path(__file__).parents[1] / "src/marvd_mcp/data/official_api_manifest.json").read_text(
            encoding="utf-8"
        )
    )
    function = next(
        row
        for row in manifest["modules"]["pattern_api"]["functions"]
        if row["name"] == "AddSeamlinePairGroup"
    )
    contract = SewingContract(tuple(function["signatures"]), "BooleanSuccess", "test-resolution")
    for overload in range(3):
        contract.require(overload)


def test_explicit_easing_accepts_intentional_length_difference():
    fixture = seam_fixture(length_a=10, length_b=15)
    with pytest.raises(GeometryError, match="SEWING_LENGTH_RATIO_EXCEEDED"):
        sew_compile(fixture)
    action = sew_compile(fixture, LengthPolicy("gather", 0.4, "reject"))
    assert action.mismatch_ratio == pytest.approx(1 / 3)
    assert action.intent == "gather"


def test_duplicate_policy_and_target_readback_not_counts():
    fixture = seam_fixture()
    source, first, second, before, contract = fixture
    action = sew_compile(fixture)
    unrelated = NativeSeamObservation(
        "new", NativeSeamEnd(4, None, 1, True), NativeSeamEnd(5, None, 2, False)
    )
    with pytest.raises(GeometryError, match="SEWING_TARGET_OR_DIRECTION_MISMATCH"):
        verify_sewing_targets(
            action, replace(before, observation_id="after", seams=(unrelated,)), session=source
        )
    actual = NativeSeamObservation("new", action.first, action.second)
    after = replace(before, observation_id="after", seams=(actual,))
    assert verify_sewing_targets(action, after, session=source) == actual
    with pytest.raises(GeometryError, match="DUPLICATE_SEAM"):
        sew_compile((source, first, second, after, contract))
    reused = sew_compile(
        (source, first, second, after, contract), LengthPolicy("match", 0.03, "reuse_identical")
    )
    assert reused.operation is None
    assert (
        verify_sewing_targets(reused, replace(after, observation_id="fresh"), session=source)
        == actual
    )


def test_unknown_seam_interval_cannot_be_reused_or_duplicated():
    fixture = seam_fixture()
    source, first, second, before, contract = fixture
    action = sew_compile(fixture)
    unknown = NativeSeamObservation(
        "existing",
        replace(action.first, normalized_arc_interval=None, interval_availability="unavailable"),
        action.second,
    )
    with pytest.raises(GeometryError, match="SEWING_RELATION_INTERVAL_UNOBSERVED"):
        sew_compile((source, first, second, replace(before, seams=(unknown,)), contract))


def test_partial_sewing_requires_verified_contract_and_binds_edge_local_intervals():
    fixture = seam_fixture()
    source, first, second, before, contract = fixture
    first = replace(first, normalized_arc_interval=(0.2, 0.5))
    second = replace(second, normalized_arc_interval=(0.1, 0.4))
    with pytest.raises(GeometryError, match="PARTIAL_SEWING_CONTRACT_UNRESOLVED"):
        sew_compile((source, first, second, before, contract))
    signatures = (
        "AddSeamlinePairGroupPartial(a:int,l:int,s:float,e:float,d:bool,b:int,m:int,t:float,u:float,f:bool)->int",
        "AddSeamlinePairGroupPartial(a:int,l:int,s:float,e:float,d:bool,b:int,c:int,m:int,t:float,u:float,f:bool)->int",
        "AddSeamlinePairGroupPartial(a:int,c:int,l:int,s:float,e:float,d:bool,b:int,k:int,m:int,t:float,u:float,f:bool)->int",
    )
    contract = replace(
        contract,
        partial_signatures=signatures,
        partial_return_rule="ZeroSuccess",
        partial_resolution_evidence_id="synthetic-partial-return-contract",
    )
    action = sew_compile((source, first, second, before, contract))
    assert action.return_rule == "ZeroSuccess"
    assert action.operation["function"] == "AddSeamlinePairGroupPartial"
    assert action.operation["args"] == [0, 5, 0.2, 0.5, True, 1, 6, 0.1, 0.4, False]
    changed = NativeSeamObservation(
        "new", replace(action.first, normalized_arc_interval=(0.0, 1.0)), action.second
    )
    with pytest.raises(GeometryError, match="SEWING_TARGET_OR_DIRECTION_MISMATCH"):
        verify_sewing_targets(
            action, replace(before, observation_id="after", seams=(changed,)), session=source
        )


class RecordingSession:
    """Test-only operation recorder; never installed or selected by production code."""

    evidence_origin = "synthetic"

    def __init__(self):
        self.topology_epoch = 0
        self.document_id = "document"
        self.instance = {
            "pid": 5,
            "process_created_at": "2030-01-01T00:00:00Z",
            "executable_identity": "a" * 64,
            "plugin_session_nonce": str(uuid4()),
        }
        self.patterns = []
        self.seams = []
        self.calls = []
        self.in_writer = False

    @staticmethod
    def new_id():
        return str(uuid4())

    @contextmanager
    def writer(self):
        assert not self.in_writer
        self.in_writer = True
        try:
            yield "test-owner"
        finally:
            self.in_writer = False

    def checkpoint(self, record):
        assert self.in_writer
        return {"valid": True, "effect_state": "applied", "evidence_origin": "synthetic"}

    def inspect(self):
        assert self.in_writer
        return SimpleNamespace(
            source=self,
            value={
                "instance": self.instance,
                "document_id": self.document_id,
                "topology_epoch": self.topology_epoch,
                "patterns": [{"index": i, "name": p["name"]} for i, p in enumerate(self.patterns)],
            },
        )

    def call(self, operation, **options):
        assert self.in_writer
        self.calls.append(operation)
        function, args = operation["function"], operation["args"]
        if function == "CreatePatternWithPoints":
            returned = len(self.patterns)
            self.patterns.append({"points": NativeCodec().decode(args[0]), "name": "new"})
        elif function == "SetPatternPieceName":
            self.patterns[args[0]]["name"] = args[1]
            returned = None
        elif function == "AddSeamlinePairGroup":
            assert len(args) == 6
            self.seams.append(
                NativeSeamObservation(
                    str(uuid4()),
                    NativeSeamEnd(args[0], None, args[1], args[4], (0.0, 1.0), "observed"),
                    NativeSeamEnd(args[2], None, args[3], args[5], (0.0, 1.0), "observed"),
                )
            )
            returned = True
        else:
            pytest.fail("Unexpected operation " + function)
        return {
            "transport_state": "responded",
            "api_outcome": "success",
            "effect_state": "applied",
            "native_started": True,
            "postcondition_state": "not_checked",
            "result": returned,
            "evidence_origin": "synthetic",
        }


def observe_pattern(session, snapshot, index):
    native = session.patterns[index]
    vertices = [Point(p[0], p[1]) for p in native["points"]]
    edges = tuple(
        NativeEdgeObservation(i, (a, b), 10)
        for i, (a, b) in enumerate(zip(vertices, vertices[1:] + vertices[:1], strict=False))
    )
    return NativePatternObservation(
        session,
        str(uuid4()),
        digest(session.instance),
        session.document_id,
        session.topology_epoch,
        index,
        native["name"],
        (NativePathObservation(None, True, "ccw", edges),),
        True,
    )


def observe_seams(session, snapshot):
    return SeamInventory(
        session,
        str(uuid4()),
        digest(session.instance),
        session.document_id,
        session.topology_epoch,
        tuple(session.seams),
        True,
    )


def recipe():
    return Recipe(
        "two-panels",
        (PatternSpec("a", "A", square()), PatternSpec("b", "B", square())),
        (
            RecipeSeam(
                "join",
                EdgeTarget("a", "edge:0"),
                EdgeTarget("b", "edge:0", reverse=True),
                LengthPolicy("match", 0.03, "reject"),
            ),
        ),
    )


def runner(session, pattern_observer=observe_pattern):
    return RecipeRunner(
        session,
        native_unit="mm",
        observe_pattern=pattern_observer,
        observe_seams=observe_seams,
        sewing_contract=SewingContract(
            DOCUMENTED_SIGNATURES, "BooleanSuccess", "synthetic-fixture"
        ),
    )


def test_recipe_executes_through_writer_and_common_call_with_index_zero():
    session = RecordingSession()
    completed = runner(session).run(recipe())
    assert completed["status"] == "completed"
    assert completed["created"][0]["native_index"] == 0
    assert completed["created"][0]["resolution"] == "resolved"
    assert completed["evidence_origin"] == "synthetic"
    assert [op["function"] for op in session.calls] == [
        "CreatePatternWithPoints",
        "SetPatternPieceName",
        "CreatePatternWithPoints",
        "SetPatternPieceName",
        "AddSeamlinePairGroup",
    ]
    assert len(completed["seams"]) == 1


def test_mapping_unobserved_after_creation_sends_zero_sewing_calls():
    session = RecordingSession()
    outcome = runner(session, lambda *_: None).run(recipe())
    assert outcome["status"] == "failed" and outcome["effect_state"] == "partial"
    assert outcome["reason_code"] == "NATIVE_EDGE_MAP_UNOBSERVED"
    assert len(outcome["created"]) == 2
    assert all(op["function"] != "AddSeamlinePairGroup" for op in session.calls)


def test_missing_observers_block_without_native_calls():
    session = RecordingSession()
    outcome = RecipeRunner(session, native_unit="mm").run(recipe())
    assert outcome["status"] == "precondition_failed"
    assert "NATIVE_EDGE_MAP_ADAPTER_REQUIRED" in outcome["blockers"]
    assert session.calls == []


def test_uncertain_native_stops_later_calls_and_preserves_unknown():
    session = RecordingSession()

    def uncertain(operation, **kwargs):
        session.calls.append(operation)
        return {"transport_state": "uncertain", "api_outcome": "unknown", "effect_state": "unknown"}

    session.call = uncertain
    outcome = runner(session).run(recipe())
    assert outcome["status"] == "unknown_outcome" and outcome["effect_state"] == "unknown"
    assert len(session.calls) == 1


def tool_payload():
    return {
        "schema_version": 1,
        "id": "tool-recipe",
        "patterns": [
            {
                "id": "panel",
                "name": "Panel",
                "outline": {
                    "unit": "mm",
                    "closed": True,
                    "points": [[0, 0], [10, 0], [10, 10], [0, 10]],
                },
            }
        ],
        "seams": [],
    }


def test_production_payload_converter_preserves_semantic_edges():
    from marvd_mcp.workflows.recipes import recipe_from_payload

    converted = recipe_from_payload(tool_payload())
    assert converted.patterns[0].outline.segments[0].id == "edge:0"
    assert converted.patterns[0].outline.segments[0].end == Point(10, 0)
    session = RecordingSession()
    assert runner(session).run_payload(tool_payload())["status"] == "completed"


@pytest.mark.parametrize("field", ["native_index", "instance", "approval", "source", "parser"])
def test_tool_payload_cannot_supply_native_authority_or_observation(field):
    from marvd_mcp.workflows.recipes import recipe_from_payload

    with pytest.raises(GeometryError, match="RECIPE_PAYLOAD_FIELDS_INVALID"):
        recipe_from_payload({**tool_payload(), field: "caller-claim"})


def test_payload_curve_controls_remain_curves():
    from marvd_mcp.workflows.recipes import recipe_from_payload

    payload = tool_payload()
    payload["patterns"][0]["outline"] = {
        "unit": "mm",
        "closed": True,
        "segments": [
            {
                "id": edge.id,
                "start": [edge.start.x, edge.start.y],
                "end": [edge.end.x, edge.end.y],
                "controls": [[point.x, point.y] for point in edge.controls],
            }
            for edge in curved_shape().segments
        ],
    }
    converted = recipe_from_payload(payload)
    assert len(converted.patterns[0].outline.segments[0].controls) == 2
    with pytest.raises(
        GeometryError, match="NATIVE_CURVE_CODEC_OR_EXPLICIT_APPROXIMATION_REQUIRED"
    ):
        compile_pattern(converted.patterns[0], native_unit="mm")


def test_native_observer_calls_real_session_port_and_stamps_trusted_source():
    from marvd_mcp.geometry.observation import (
        NativeTopologyObserver,
        ParsedPatternTopology,
        ParsedSeamRelations,
    )

    session = RecordingSession()
    session.patterns.append(
        {"name": "Panel", "points": [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)]}
    )

    class FixtureParser:
        def parse_pattern(self, raw, *, pattern_index, context):
            assert raw == "opaque actual-getter fixture"
            assert context.native_unit == "mm"
            parsed = observe_pattern(session, None, pattern_index)
            return ParsedPatternTopology(pattern_index, parsed.name, parsed.paths, True)

        def parse_seams(self, raw, *, context):
            assert raw == "opaque actual-getter fixture"
            return ParsedSeamRelations((), True)

    def read(operation, **options):
        session.calls.append(operation)
        return {
            "request_id": str(uuid4()),
            "transport_state": "responded",
            "api_outcome": "success",
            "native_started": True,
            "effect_state": "none",
            "postcondition_state": "not_applicable",
            "result": "opaque actual-getter fixture",
        }

    session.call = read
    observer = NativeTopologyObserver(
        session,
        parser=FixtureParser(),
        parser_id="synthetic-parser",
        runtime_fingerprint="a" * 64,
        native_unit="mm",
    )
    with session.writer():
        snapshot = session.inspect()
        snapshot.value["runtime_fingerprint"] = "a" * 64
        pattern = observer.observe_pattern(session, snapshot, 0)
        seams = observer.observe_seams(session, snapshot)
        assert pattern.source is session and pattern.pattern_index == 0
        assert seams.source is session and seams.seams == ()
        assert [operation["function"] for operation in session.calls] == [
            "GetPatternInformation",
            "GetAllStitchProperty",
        ]
        with pytest.raises(GeometryError, match="UNTRUSTED_TOPOLOGY_OBSERVATION_SOURCE"):
            observer.observe_pattern(object(), snapshot, 0)
        snapshot.value["runtime_fingerprint"] = "b" * 64
        with pytest.raises(GeometryError, match="TOPOLOGY_PARSER_RUNTIME_MISMATCH"):
            observer.observe_pattern(session, snapshot, 0)

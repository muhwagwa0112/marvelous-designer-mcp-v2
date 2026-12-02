"""Focused dimension guard/absolute-readback regressions; scripted native ports only."""

import json
import math
import sys
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from marvd_mcp.pattern_dimension import (
    dimension_fixture_recipe,
    edit_owned_dimensions,
    pattern_dimension_bindings,
)
from marvd_mcp.shared.codec import NativeCodec, digest
from marvd_mcp.shared.pattern_dimension import point_geometry, prepare_point_move


def documents(points, index=1, name="Owned"):
    lengths = [math.dist(p, points[(i + 1) % 4]) for i, p in enumerate(points)]
    raw = {
        "Pattern InputInformation": [
            {
                "Pattern index": "0",
                "Pattern name": name,
                "PointList": [{"Point count": "4"}]
                + [
                    {"Point index": str(i), "Point positionX": p[0], "Point positionY": p[1]}
                    for i, p in enumerate(points)
                ],
                "LineList": [{"Line count": "4"}]
                + [
                    {"Line index": str(i), "Line type": "Straight type", "Line length": n}
                    for i, n in enumerate(lengths)
                ],
                "Children Information": [
                    {"Children shape count": "2"},
                    {"Shape index": "0", "Shape type": "Base Line", "Shape name": name},
                ],
            }
        ]
    }
    lines = {
        "patternIndex": index,
        "patternName": name,
        "status": "success",
        "lineCount": 4,
        "lines": [
            {
                "lineIndex": i,
                "start": {"x": p[0], "y": p[1]},
                "end": {"x": points[(i + 1) % 4][0], "y": points[(i + 1) % 4][1]},
                "length": lengths[i],
            }
            for i, p in enumerate(points)
        ],
    }
    return json.dumps(raw), json.dumps(lines)


@pytest.fixture
def native():
    points = [[0.0, 0.0], [90.0, 0.0], [90.0, 140.0], [0.0, 140.0]]
    state = {
        "points": points,
        "fabric": 0,
        "other": "unchanged",
        "members": ["seam"],
        "name": "Owned",
    }
    pattern = SimpleNamespace(
        GetPatternCount=lambda: 2,
        GetPatternPieceName=lambda i: "Existing" if i == 0 else state["name"],
        GetPatternInputInformation=lambda i: (
            state["other"] if i == 0 else documents(state["points"], name=state["name"])[0]
        ),
        GetPatternLineInfo=lambda i: documents(state["points"], name=state["name"])[1],
        GetSeamlinePairGroupCount=lambda: 1,
        GetSeamlinePairGroupListInPattern=lambda i: state["members"],
    )
    fabric = SimpleNamespace(GetFabricIndexForPattern=lambda i: state["fabric"])
    guard = {
        "pattern": {"index": 1, "name": "Owned"},
        "pattern_input_sha256": digest(pattern.GetPatternInputInformation(1)),
    }
    op = {
        "kind": "api",
        "module": "pattern_api",
        "function": "MovePatternPoint",
        "args": [1, 1, 100.0, 0.0],
        "kwargs": {},
    }
    return state, guard, op, lambda module: pattern if module == "pattern_api" else fabric


def test_absolute_move_requires_readback_not_none_return(native):
    state, guard, op, load = native
    observe = prepare_point_move(op, guard, load)
    assert observe(None)["matched"] is False
    state["points"][1] = [100.0, 0.0]
    result = observe(None)
    assert result["matched"] is True and result["observation"]["point_index"] == 1
    assert result["observation"]["after"]["points"][1] == [100.0, 0.0]
    assert observe(True)["matched"] is False


@pytest.mark.parametrize(
    "position,value",
    [
        (0, True),
        (1, False),
        (1, -1),
        (1, 4),
        (2, True),
        (2, float("nan")),
        (3, float("inf")),
        (2, 1e7),
    ],
)
def test_invalid_coordinates_and_indices_refused_before_mutation(native, position, value):
    state, guard, op, load = native
    original = deepcopy(state)
    op["args"][position] = value
    with pytest.raises(ValueError):
        prepare_point_move(op, guard, load)
    assert state == original


@pytest.mark.parametrize("change", ["other_point", "fabric", "other_pattern", "seam", "name"])
def test_same_call_invariants_refuse_collateral_effects(native, change):
    state, guard, op, load = native
    observe = prepare_point_move(op, guard, load)
    state["points"][1] = [100.0, 0.0]
    if change == "other_point":
        state["points"][2] = [91.0, 140.0]
    elif change == "fabric":
        state["fabric"] = 1
    elif change == "other_pattern":
        state["other"] = "changed"
    elif change == "seam":
        state["members"] = ["foreign-seam"]
    else:
        state["name"] = "Foreign"
    if change == "name":
        with pytest.raises(ValueError):
            observe(None)
    else:
        assert observe(None)["matched"] is False


def test_stale_geometry_and_crossing_target_refused(native):
    state, guard, op, load = native
    state["points"][1][0] = 89.0
    with pytest.raises(ValueError, match="GEOMETRY_STALE"):
        prepare_point_move(op, guard, load)
    guard["pattern_input_sha256"] = digest(load("pattern_api").GetPatternInputInformation(1))
    op["args"][2:] = [0.0, 140.0]
    with pytest.raises(ValueError):
        prepare_point_move(op, guard, load)


def test_point_line_schema_correlation_not_local_pattern_ordinal(native):
    state, _, _, _ = native
    raw, lines = documents(state["points"])
    assert point_geometry(raw, lines, 1, "Owned")["pattern_index"] == 1
    wrong = json.loads(lines)
    wrong["lines"][0]["start"]["x"] = 12
    with pytest.raises(ValueError, match="POINT_LINE_CORRELATION"):
        point_geometry(raw, wrong, 1, "Owned")
    wrong = json.loads(raw)
    wrong["Pattern InputInformation"][0]["PointList"][2]["Point index"] = "0"
    with pytest.raises(ValueError, match="INDICES_INVALID"):
        point_geometry(wrong, lines, 1, "Owned")


def recipe():
    return {
        "schema_version": 1,
        "id": "two",
        "patterns": [
            {
                "id": name,
                "name": name,
                "outline": {
                    "unit": "mm",
                    "closed": True,
                    "points": [[x, 0], [x + 100, 0], [x + 100, 150], [x, 150]],
                },
            }
            for name, x in (("front", 0), ("back", 200))
        ],
    }


def test_real_bounded_workflow_moves_two_created_panels_to_declared_dimensions(monkeypatch):
    from marvd_mcp import pattern_dimension as implementation

    initial, targets = dimension_fixture_recipe(recipe())
    assert initial["patterns"][0]["outline"]["points"][2] == [90.0, 140.0]
    state = {
        1: initial["patterns"][0]["outline"]["points"],
        2: initial["patterns"][1]["outline"]["points"],
    }
    calls = []

    def inspect(session, ref):
        index = int(ref)
        raw, lines = documents(state[index], index, "Owned" + ref)
        return {
            "unit_binding": {"unit": "mm"},
            "raw_responses": {"input_information": raw, "line_information": lines},
            "geometry": {"name": "Owned" + ref},
            "native_receipts": [],
        }

    monkeypatch.setattr("marvd_mcp.geometry_inspection.inspect_pattern_geometry", inspect)

    def call(op, **kwargs):
        index, point, x, y = op["args"]
        calls.append(op)
        state[index][point] = [x, y]
        return {
            "request_id": str(uuid4()),
            "transport_state": "responded",
            "api_outcome": "success",
            "postcondition_state": "passed",
            "effect_state": "applied",
            "result": NativeCodec().encode({"native_return": None}),
        }

    session = SimpleNamespace(
        bridge=SimpleNamespace(bindings={implementation.CAPABILITY: {}}), call_recipe_operation=call
    )
    created = [
        {"pattern_id": name, "native_index": i, "ref": str(i)}
        for name, i in (("front", 1), ("back", 2))
    ]
    result = edit_owned_dimensions(
        session, created, targets, {"snapshot": {"patterns": [{"index": 0}]}}
    )
    assert len(result["moves"]) == 6 and len(calls) == 6
    assert state[1] == [[0.0, 0.0], [100.0, 0.0], [100.0, 150.0], [0.0, 150.0]]
    assert state[2] == [[200.0, 0.0], [300.0, 0.0], [300.0, 150.0], [200.0, 150.0]]
    with pytest.raises(ValueError, match="EXISTING_PATTERN_REFUSED"):
        edit_owned_dimensions(session, created, targets, {"snapshot": {"patterns": [{"index": 1}]}})


def test_binding_uses_recorded_native_signature_and_rejects_drift():
    root = Path(__file__).resolve().parents[1]
    assert Path(__import__('marvd_mcp').__file__).resolve().is_relative_to(root / "src")
    official = json.loads(
        (root / "src/marvd_mcp/data/official_api_manifest.json").read_text(encoding="utf-8")
    )
    raw = json.loads(
        (root / "docs/remaining_work_20260923/native/stages/read.json").read_text(encoding="utf-8")
    )

    def find(value):
        if isinstance(value, dict):
            if {"md_build", "python_abi", "modules", "option_types", "plugin_hash"} <= value.keys():
                return value
            for child in value.values():
                found = find(child)
                if found:
                    return found
        if isinstance(value, list):
            for child in value:
                found = find(child)
                if found:
                    return found

    runtime = find(raw)
    binding = pattern_dimension_bindings(official, runtime)["api.pattern_api.MovePatternPoint"]
    assert (
        binding["return_rule"] == "VoidReadback"
        and binding["postcondition_adapter"] == "pattern_point_absolute_moved"
    )
    wrong = deepcopy(runtime)
    next(
        r for r in wrong["modules"]["pattern_api"]["functions"] if r["name"] == "MovePatternPoint"
    )["signatures"] = ["MovePatternPoint(arg0: int, arg1: int, arg2: float, arg3: float) -> bool"]
    with pytest.raises(ValueError, match="RUNTIME_SIGNATURE_CHANGED"):
        pattern_dimension_bindings(official, wrong)


def test_plugin_checks_owner_target_and_signed_geometry_guard(native, monkeypatch, tmp_path):
    import importlib.util

    state, guard, operation, load = native
    spec = importlib.util.spec_from_file_location(
        "marvd_mcp.dimension_plugin_test",
        Path(__file__).resolve().parents[1] / "plugin/marvd_mcp_v3.py",
    )
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)
    for module in ("pattern_api", "fabric_api"):
        monkeypatch.setitem(sys.modules, module, load(module))
    guard["project_path"] = str(tmp_path / "owned.zprj")
    operation.update(
        capability_id="api.pattern_api.MovePatternPoint", kwargs={"__marvd_guard_v3": guard}
    )
    binding = {
        "effects": ["scene_read", "scene_write"],
        "required_postconditions": ["pattern_point_absolute_moved"],
    }
    helpers = {
        "_scene_snapshot": lambda: {"project_path": guard["project_path"]},
        "_workflow": lambda *a: [{"index": 1, "name": "Owned", "fabric_index": 0}],
    }
    plugin._assert_execution_guard({"operation": operation}, binding, helpers)
    observe = plugin._prepare_postcondition(operation, binding, {}, execution_guard=guard)
    state["points"][1] = [100.0, 0.0]
    assert observe(None)["matched"]
    with pytest.raises(ValueError, match="DIMENSION_GEOMETRY_STALE"):
        plugin._assert_execution_guard({"operation": operation}, binding, helpers)
    operation["kwargs"] = {"__marvd_guard_v3": {"project_path": guard["project_path"]}}
    with pytest.raises(ValueError, match="TARGET_PRECONDITION_REQUIRED"):
        plugin._assert_execution_guard({"operation": operation}, binding, helpers)


def test_native_session_requires_owned_checkpoint_and_attaches_geometry_guard(tmp_path, native):
    from contextlib import nullcontext

    from marvd_mcp.atomic import sha256_file
    from marvd_mcp.native_runtime import NativeSession
    from marvd_mcp.pattern_dimension import SIGNATURE

    state, _, operation, load = native
    directory = tmp_path / "checkpoints"
    directory.mkdir()
    path = directory / "own.zprj"
    path.write_bytes(b"scripted checkpoint")
    cp = {
        "path": str(path),
        "sha256": sha256_file(path),
        "instance": {"pid": 1},
        "document_id": "doc",
        "valid": True,
    }
    rows = {"patterns": [{"index": 1, "name": "Owned"}]}
    calls = []

    def call(op, **kwargs):
        calls.append((op, kwargs))
        if op["function"] == "GetPatternInputInformation":
            return {
                "transport_state": "responded",
                "api_outcome": "success",
                "postcondition_state": "not_applicable",
                "effect_state": "none",
                "result": NativeCodec().encode(
                    {"native_return": load("pattern_api").GetPatternInputInformation(1)}
                ),
            }
        return {"submitted": True}

    session = SimpleNamespace(
        instance=SimpleNamespace(to_dict=lambda: {"pid": 1}),
        document_id="doc",
        bridge=SimpleNamespace(root=tmp_path),
        binding=lambda op: {"signature": SIGNATURE},
        writer=lambda: nullcontext(),
        inspect=lambda: SimpleNamespace(value=rows),
        target_guard=lambda row, snapshot: {
            "pattern": {"index": row["index"], "name": row["name"]}
        },
        call=call,
    )
    operation.update(capability_id="api.pattern_api.MovePatternPoint", workflow=None)
    assert NativeSession.call_recipe_operation(session, operation, checkpoint=cp, timeout=120)[
        "submitted"
    ]
    assert calls[-1][1]["target_preconditions"]["pattern_input_sha256"] == digest(
        load("pattern_api").GetPatternInputInformation(1)
    )
    count = len(calls)
    with pytest.raises(ValueError, match="CHECKPOINT_DOCUMENT_MISMATCH"):
        NativeSession.call_recipe_operation(
            session, operation, checkpoint={**cp, "document_id": "foreign"}, timeout=120
        )
    with pytest.raises(ValueError, match="CHECKPOINT_STALE"):
        NativeSession.call_recipe_operation(
            session, operation, checkpoint={**cp, "sha256": "0" * 64}, timeout=120
        )
    assert len(calls) == count
    with pytest.raises(ValueError, match='DIMENSION_GEOMETRY_STALE'):
        NativeSession.call_recipe_operation(
            session, operation, checkpoint=cp, timeout=120, expected_input_sha256='0' * 64
        )
    assert len(calls) == count + 1 and calls[-1][0]['function'] == 'GetPatternInputInformation'


def test_partial_point_move_is_not_retried(monkeypatch):
    initial, targets = dimension_fixture_recipe(recipe())
    points = initial["patterns"][0]["outline"]["points"]
    raw, lines = documents(points)
    monkeypatch.setattr(
        "marvd_mcp.geometry_inspection.inspect_pattern_geometry",
        lambda *a: {
            "unit_binding": {"unit": "mm"},
            "raw_responses": {"input_information": raw, "line_information": lines},
            "geometry": {"name": "Owned"},
            "native_receipts": [],
        },
    )
    calls = []

    def uncertain(op, **kwargs):
        calls.append(op)
        raise TimeoutError("REQUEST_UNCERTAIN")

    session = SimpleNamespace(
        bridge=SimpleNamespace(bindings={"api.pattern_api.MovePatternPoint": {}}),
        call_recipe_operation=uncertain,
    )
    created = [
        {"pattern_id": name, "native_index": i, "ref": str(i)}
        for name, i in (("front", 1), ("back", 2))
    ]
    with pytest.raises(TimeoutError):
        edit_owned_dimensions(session, created, targets, {"snapshot": {"patterns": []}})
    assert len(calls) == 1

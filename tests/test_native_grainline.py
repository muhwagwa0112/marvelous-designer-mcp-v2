"""One focused offline native-route integration; no MD effect qualification."""

import ast
import hashlib
import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from marvd_mcp.shared import build_qualification as builds
from marvd_mcp.shared import native_grainline as grain
from marvd_mcp.shared import native_pattern_binding as binding
from marvd_mcp.shared.workflow_results import normalize_workflow_result


def test_semantic_grainline_requires_source_basis_and_verifies_once_under_budget(
    tmp_path, monkeypatch
):
    image = tmp_path / "synthetic.exe"
    image.write_bytes(b"offline grainline image")
    checksum = hashlib.sha256(image.read_bytes()).hexdigest()
    records = builds.installed_build_contracts()
    monkeypatch.setattr(
        builds,
        "installed_build_contracts",
        lambda: tuple(
            replace(row, executable_sha256=checksum) if row.feature == "pattern_2d_linear" else row
            for row in records
        ),
    )
    points, lengths = [(0, 0), (10, 0), (10, 20), (0, 20)], [10, 20, 10, 20]
    names, calls, state = ["Front"], [], {"angle": 0.0, "bad_readback": False}
    identity = {
        "instance": {"pid": 7},
        "document_id": "doc",
        "document_epoch": 2,
        "plugin_generation": "offline",
    }

    def count():
        calls.append("count")
        return len(names)

    def name(index):
        calls.append("name")
        return names[index]

    def information(index):
        calls.append("geometry")
        return json.dumps(
            {
                "Pattern InputInformation": [
                    {
                        "Pattern name": names[index],
                        "fGrainlineAngle": state["angle"],
                        "Children Information": [
                            {"Children shape count": 1},
                            {
                                "Shape type": "Base Line",
                                "Shape index": 0,
                                "PointList": [{"Point count": 4}]
                                + [
                                    {
                                        "Point index": i,
                                        "Point positionX": p[0],
                                        "Point positionY": p[1],
                                    }
                                    for i, p in enumerate(points)
                                ],
                                "LineList": [{"Line count": 4}]
                                + [
                                    {
                                        "Line index": i,
                                        "Line type": "Straight type",
                                        "Line length": value,
                                    }
                                    for i, value in enumerate(lengths)
                                ],
                            },
                        ],
                    }
                ]
            }
        )

    def length(*args):
        calls.append("length")
        return lengths[args[-1]]

    def get_angle(index):
        calls.append("get_angle")
        return state["angle"] + (10 if state["bad_readback"] else 0)

    def set_angle(index, value):
        calls.append("set_angle")
        assert names[index] == "Front"
        state["angle"] = value

    api = SimpleNamespace(
        GetPatternCount=count,
        GetPatternPieceName=name,
        GetPatternInputInformation=information,
        GetLineLength=length,
        GetPatternPieceGrainDirection=get_angle,
        SetPatternPieceGrainDirection=set_angle,
    )
    for method, docs in {**binding.SIGNATURES, **grain.SIGNATURES}.items():
        getattr(api, method).__doc__ = "\n".join(sorted(docs))
    pattern_contract = binding.qualify(
        api, image, md_build="2026.1.149.58486", python_abi="cpython-311"
    )
    assert pattern_contract["available"]
    design = {
        "pattern_index": 0,
        "panel_id": "front",
        "name": "Front",
        "paths": [
            {
                "id": "outline",
                "closed": True,
                "edges": [
                    {"id": str(i), "start_mm": list(point), "end_mm": list(points[(i + 1) % 4])}
                    for i, point in enumerate(points)
                ],
            }
        ],
    }
    prior = binding.observe(
        design, api, contract=pattern_contract, source=lambda: deepcopy(identity)
    )["binding"]
    calls.clear()
    # Installed .263 basis must never qualify an uncalibrated synthetic .149 runtime.
    assert (
        grain.qualify(api, pattern_contract)["reason_code"]
        == "NATIVE_GRAINLINE_RUNTIME_UNQUALIFIED"
    )
    monkeypatch.setattr(grain, "installed_angle_bases", lambda: ())
    assert (
        grain.qualify(api, pattern_contract)["reason_code"]
        == "NATIVE_GRAINLINE_ANGLE_BASIS_UNQUALIFIED"
    )
    unavailable = grain.execute(
        {"binding": prior, "vector": [0.0, 1.0], "_native_call_budget": 32},
        api,
        pattern_contract=pattern_contract,
        source=lambda: deepcopy(identity),
    )
    assert unavailable["native_started"] is False and calls == []

    # Independently installed synthetic test evidence, never a workflow argument.
    basis = grain.NativeAngleBasis(
        checksum,
        "2026.1.149.58486",
        "cpython-311",
        (0.0, 1.0),
        "clockwise",
        360.0,
        "offline-independent-angle-calibration",
        ("offline-axis-and-rotation-receipt",),
    )
    monkeypatch.setattr(grain, "installed_angle_bases", lambda: (basis,))
    qualified = grain.qualify(api, pattern_contract)
    assert (
        qualified["available"]
        and qualified["contract_checked"]
        and not qualified["effect_verified"]
    )
    wrong_runtime = deepcopy(pattern_contract)
    wrong_runtime["unit_binding"]["python_abi"] = "cpython-312"
    assert not grain.qualify(api, wrong_runtime)["available"]

    plugin = Path(__file__).resolve().parents[1] / "plugin" / "marvd_mcp_dispatcher.py"
    function = next(
        node
        for node in ast.parse(plugin.read_text(encoding="utf-8")).body
        if isinstance(node, ast.FunctionDef) and node.name == "_workflow"
    )
    namespace = {
        "Any": object,
        "_shared_module": lambda module: {"native_grainline": grain}[module],
        "_guarded_import": lambda _: api,
        "_pattern_binding_contract": lambda: pattern_contract,
        "_pattern_binding_source": lambda: deepcopy(identity),
    }
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(plugin), "exec"), namespace)

    def execute(limit=32, **extra):
        return namespace["_workflow"](
            "set_semantic_grainline",
            {"binding": prior, "vector": [1.0, 0.0], "_native_call_budget": limit, **extra},
        )

    succeeded = execute()
    assert succeeded["status"] == "ok", (
        succeeded.get("reason_code"),
        succeeded.get("error"),
        calls,
    )
    assert state["angle"] == 90.0  # Actual synthetic zero=+Y and clockwise basis.
    assert len(calls) == 32 and calls.count("set_angle") == calls.count("get_angle") == 1
    assert succeeded["grainline"]["observed_vector"][0] == 1.0
    assert succeeded["native_call_budget"]["used"] == 32
    assert (
        normalize_workflow_result(grain.WORKFLOW, succeeded, native_started=True)["effect_state"]
        == "applied"
    )
    assert succeeded["binding"]["native_geometry_sha256"] != prior["native_geometry_sha256"]

    state.update(angle=0.0, bad_readback=False)
    calls.clear()
    stopped = execute(31)
    assert stopped["status"] == "precondition_failed" and "set_angle" not in calls
    assert stopped["native_call_budget"]["used"] == len(calls) == 16
    calls.clear()
    assert execute(0)["native_started"] is False and calls == []
    assert execute(32, angle_basis={})["status"] == "precondition_failed" and calls == []
    names[:] = ["Other", "Front"]
    stale = execute(64)
    assert stale["status"] == "precondition_failed" and "set_angle" not in calls
    names[:] = ["Front"]
    calls.clear()
    state["bad_readback"] = True
    unknown = execute()
    assert unknown["status"] == "unknown_outcome" and unknown["effect_state"] == "unknown"
    assert calls.count("set_angle") == 1 and unknown["automatic_retry_allowed"] is False
    assert unknown["native_call_budget"]["used"] == len(calls) == 18

    # The actual compiler emits the semantic workflow, preserving vector-only
    # input and immutable binding references, with explicit source prerequisites.
    from marvd_mcp.adapters.pattern import PatternSpec
    from marvd_mcp.geometry.model import contour_from_points
    from marvd_mcp.workflows.garment_operations import compile_recipe_authoring
    from marvd_mcp.workflows.recipes import Recipe

    recipe = Recipe(
        "grain",
        (PatternSpec("front", "Front", contour_from_points(points, unit="mm", closed=True)),),
    )
    ids = [
        "workflow.create_semantic_pattern",
        "workflow.observe_pattern_binding",
        "workflow." + grain.WORKFLOW,
        *[
            "api.pattern_api." + method
            for method in {**binding.SIGNATURES, **binding.CREATION_SIGNATURES, **grain.SIGNATURES}
        ],
    ]
    evidence = {
        identifier: {
            "available": True,
            "contract_checked": True,
            "effect_verified": True,
            "evidence_id": "offline-compiler-only",
        }
        for identifier in ids
    }
    lowered = compile_recipe_authoring(
        recipe,
        native_unit="mm",
        capability_ids=ids,
        capabilities=evidence,
        binding_contract=pattern_contract,
        native_call_budget=100,
        grainlines={"front": [1.0, 0.0]},
        grainline_contract=qualified,
    )
    assert lowered.ready, lowered.unsupported_features
    operation = lowered.plan["operations"][-1]
    assert operation["workflow"] == grain.WORKFLOW and operation["kwargs"]["vector"] == [1.0, 0.0]
    assert set(operation["kwargs"]) == {"binding", "vector", "_native_call_budget"}
    assert operation["kwargs"]["binding"]["$stage_ref"]["path"] == ["binding"]

"""One offline native-route integration; no current MD placement qualification."""

import ast
import hashlib
import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from marvd_mcp.shared import build_qualification as builds
from marvd_mcp.shared import native_pattern_binding as binding
from marvd_mcp.shared import native_semantic_arrangement as arrangement
from marvd_mcp.shared.codec import canonical_bytes, digest
from marvd_mcp.shared.workflow_results import normalize_workflow_result


def test_arrangement_metadata_uses_installed_frame_and_reserved_readback(tmp_path, monkeypatch):
    image = tmp_path / "synthetic.exe"
    image.write_bytes(b"offline arrangement image")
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
    identity = {
        "instance": {"pid": 7},
        "document_id": "doc",
        "document_epoch": 2,
        "plugin_generation": "offline",
    }
    points, lengths = [(0, 0), (10, 0), (10, 20), (0, 20)], [10, 20, 10, 20]
    names, avatars, calls = ["Front"], ["Body"], []
    catalog = [
        {
            "ArrangementIndex": "3",
            "ArrangementName": "Chest",
            "ArrangementOffsetX": "0",
            "ArrangementOffsetY": "0",
            "ArrangementOffsetZ": "0",
            "ArrangementOrientation": "0",
            "ArrangementType": "Flat",
        }
    ]
    properties = {"Body height": "synthetic-current-avatar"}
    state = {"metadata": deepcopy(catalog[0]), "layer": 0, "bad": False}

    def information(index):
        return json.dumps(
            {
                "Pattern InputInformation": [
                    {
                        "Pattern name": names[index],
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

    def set_arrangement(index, selected):
        assert index == 0 and selected == 3
        state["metadata"] = deepcopy(catalog[0])

    def set_position(index, x, y, z):
        for key, value in zip(
            ("ArrangementOffsetX", "ArrangementOffsetY", "ArrangementOffsetZ"),
            (x, y, z),
            strict=False,
        ):
            state["metadata"][key] = str(value)

    def registered(name, function, docs):
        def call(*args):
            calls.append((name, args))
            return function(*args)

        call.__doc__ = "\n".join(sorted(docs))
        return call

    functions = {
        "GetPatternCount": lambda: len(names),
        "GetPatternPieceName": lambda index: names[index],
        "GetPatternInputInformation": information,
        "GetLineLength": lambda *args: lengths[args[-1]],
        "GetArrangementList": lambda: deepcopy(catalog),
        "GetArrangementOfPattern": lambda index: deepcopy(state["metadata"]),
        "GetPatternLayer": lambda index: state["layer"] + int(state["bad"]),
        "SetArrangement": set_arrangement,
        "SetArrangementOrientation": lambda index, value: state["metadata"].__setitem__(
            "ArrangementOrientation", str(value)
        ),
        "SetArrangementPosition": set_position,
        "SetArrangementShapeStyle": lambda index, value: state["metadata"].__setitem__(
            "ArrangementType", value
        ),
        "SetPatternLayer": lambda index, value: state.__setitem__("layer", value),
    }
    signatures = {**binding.SIGNATURES, **arrangement.PATTERN_SIGNATURES}
    pattern = SimpleNamespace(
        **{
            name: registered(name, function, signatures[name])
            for name, function in functions.items()
        }
    )
    export = SimpleNamespace(
        **{
            name: registered(name, function, arrangement.EXPORT_SIGNATURES[name])
            for name, function in {
                "GetAvatarCount": lambda: len(avatars),
                "GetAvatarNameList": lambda: list(avatars),
            }.items()
        }
    )
    utility = SimpleNamespace(
        GetAvatarProperties=registered(
            "GetAvatarProperties",
            lambda index: deepcopy(properties),
            arrangement.UTILITY_SIGNATURES["GetAvatarProperties"],
        )
    )
    modules = {"pattern_api": pattern, "export_api": export, "utility_api": utility}

    def source():
        return deepcopy(identity)

    contract = binding.qualify(
        pattern, image, md_build="2026.1.149.58486", python_abi="cpython-311"
    )
    assert contract["available"]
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
    prior = binding.observe(design, pattern, contract=contract, source=source)["binding"]
    placement = {
        "avatar_ref": "Body",
        "avatar_landmark": "chest",
        "offset_mm": [10, 20, 30],
        "rotation_degrees": [0, 0, 90],
        "layer": 2,
    }
    calls.clear()
    assert not arrangement.qualify(modules.__getitem__, contract, source)["available"]
    assert (
        arrangement.execute(
            {"binding": prior, "placement": placement},
            modules.__getitem__,
            pattern_contract=contract,
            source=source,
        )["native_started"]
        is False
    )
    assert calls == []
    landmarks = {
        "chest": {
            "position_mm": [0, 1000, 0],
            "world_axes": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
            "offset_to_native": [[0, 1, 0], [1, 0, 0], [0, 0, 1]],
            "arrangement_index": 3,
            "arrangement_name": "Chest",
            "shape": "Flat",
        }
    }
    frame = arrangement.InstalledLandmarkFrame(
        checksum,
        "2026.1.149.58486",
        "cpython-311",
        digest(identity),
        "Body",
        0,
        digest(properties),
        digest(catalog),
        canonical_bytes(landmarks).decode(),
        10.0,
        90.0,
        -1,
        360,
        "offline-independent-landmark-and-offset-calibration",
        ("offline-owner-frame-and-position-receipt",),
    )
    monkeypatch.setattr(arrangement, "installed_landmark_frames", lambda: (frame,))
    qualified = arrangement.qualify(modules.__getitem__, contract, source)
    assert qualified["available"] and not qualified["effect_verified"]
    observed = arrangement.observe(
        {"_native_call_budget": 4}, modules.__getitem__, pattern_contract=contract, source=source
    )
    assert observed["status"] == "ok" and len(calls) == 4
    assert (
        normalize_workflow_result(arrangement.READ_WORKFLOW, observed, native_started=True)[
            "postcondition_state"
        ]
        == "passed"
    )
    calls.clear()
    plugin = Path(__file__).resolve().parents[1] / "plugin" / "marvd_mcp_dispatcher.py"
    function = next(
        node
        for node in ast.parse(plugin.read_text(encoding="utf-8")).body
        if isinstance(node, ast.FunctionDef) and node.name == "_workflow"
    )
    namespace = {
        "Any": object,
        "_shared_module": lambda name: {"native_semantic_arrangement": arrangement}[name],
        "_guarded_import": modules.__getitem__,
        "_pattern_binding_contract": lambda: contract,
        "_pattern_binding_source": source,
    }
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(plugin), "exec"), namespace)

    def execute(limit=48, **extra):
        return namespace["_workflow"](
            arrangement.WORKFLOW,
            {"binding": prior, "placement": placement, "_native_call_budget": limit, **extra},
        )

    result = execute()
    assert result["status"] == "ok", (result, calls)
    assert len(calls) == result["native_call_budget"]["used"] == 48
    assert ("SetArrangementPosition", (0, 2, 1, 3)) in calls
    assert ("SetArrangementOrientation", (0, 0)) in calls
    assert [args[1] for name, args in calls if name == "SetArrangementShapeStyle"] == [
        "Curved",
        "Flat",
    ]
    assert result["layer"] == 2 and result["expected_world_position_mm"] == [10.0, 1020.0, 30.0]
    assert result["placement_verified"] is False and result["realized_3d_state"] == "unverified"
    assert result["full_placement_postcondition"] == "unavailable"
    normalized = normalize_workflow_result(arrangement.WORKFLOW, result, native_started=True)
    assert (
        normalized["effect_state"] == "applied"
        and normalized["success_scope"] == "arrangement_metadata_readback"
    )
    calls.clear()
    insufficient = execute(47)
    assert insufficient["status"] == "precondition_failed" and not any(
        name.startswith("Set") for name, _ in calls
    )
    assert len(calls) == insufficient["native_call_budget"]["used"] == 22
    calls.clear()
    assert execute(0)["native_started"] is False and calls == []
    assert execute(48, qualification={})["status"] == "precondition_failed" and calls == []
    avatars[:] = ["Other", "Body"]
    assert execute()["status"] == "precondition_failed" and not any(
        name.startswith("Set") for name, _ in calls
    )
    avatars[:] = ["Body"]
    calls.clear()
    state["bad"] = True
    unknown = execute()
    assert unknown["status"] == "unknown_outcome" and unknown["effect_state"] == "unknown"
    assert unknown["automatic_retry_allowed"] is False
    assert sum(name == "SetArrangement" for name, _ in calls) == 1

    from marvd_mcp.adapters.pattern import PatternSpec
    from marvd_mcp.geometry.model import contour_from_points
    from marvd_mcp.workflows.garment_operations import compile_recipe_authoring
    from marvd_mcp.workflows.recipes import Recipe

    recipe = Recipe(
        "arrange",
        (PatternSpec("front", "Front", contour_from_points(points, unit="mm", closed=True)),),
    )
    ids = [
        "workflow.create_semantic_pattern",
        "workflow.observe_pattern_binding",
        "workflow." + arrangement.WORKFLOW,
        *["api.pattern_api." + method for method in binding.CREATION_SIGNATURES],
        *[
            "api." + module + "." + method
            for module, methods in arrangement.REQUIRED_METHODS.items()
            for method in methods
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
        binding_contract=contract,
        native_call_budget=200,
        placements={"front": placement},
        arrangement_contract=qualified,
        arrangement_observation=observed["observation"],
    )
    assert lowered.ready, lowered.unsupported_features
    operation = lowered.plan["operations"][-1]
    assert (
        operation["workflow"] == arrangement.WORKFLOW
        and operation["kwargs"]["placement"] == placement
    )
    assert set(operation["kwargs"]) == {"binding", "placement", "_native_call_budget"}
    assert operation["kwargs"]["binding"]["$stage_ref"]["path"] == ["binding"]
    unsupported = deepcopy(placement)
    unsupported["rotation_degrees"][0] = 1
    refused = compile_recipe_authoring(
        recipe,
        native_unit="mm",
        capability_ids=ids,
        capabilities=evidence,
        binding_contract=contract,
        placements={"front": unsupported},
        arrangement_contract=qualified,
        arrangement_observation=observed["observation"],
    )
    assert not refused.ready and all(
        row["workflow"] != arrangement.WORKFLOW for row in refused.plan["operations"]
    )

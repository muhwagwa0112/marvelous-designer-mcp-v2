import ast
import hashlib
import json
import math
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from marvd_mcp.shared import build_qualification as builds
from marvd_mcp.shared import native_pattern_binding as binding
from marvd_mcp.shared import native_semantic_sewing as sewing
from marvd_mcp.shared.workflow_results import normalize_workflow_result


def test_semantic_sew_reads_real_fixture_relations_reuses_duplicate_and_retains_unknown(
    tmp_path, monkeypatch
):
    fixture = (
        Path(__file__).parent
        / "fixtures"
        / "host-evidence"
        / "sewing-probe-7e042c5e-4c0e-40c2-a10a-f16be7128b49"
    )
    before = json.loads((fixture / "patterns-before.json").read_text(encoding="utf-8-sig"))
    after = json.loads((fixture / "patterns-after.json").read_text(encoding="utf-8-sig"))
    shapes = before["PatternList"]
    source = {
        "instance": {"pid": 17},
        "document_id": "doc",
        "document_epoch": 1,
        "plugin_generation": "generation",
    }
    image = tmp_path / "qualified-image.exe"
    image.write_bytes(b"synthetic qualified sewing image")
    # Install synthetic source-owned fixture records; production exact identity
    # and signature qualification stays intact. A second 2D unit calibration
    # deliberately does not install a seam observation backend for that build.
    checksum = hashlib.sha256(image.read_bytes()).hexdigest()
    records = tuple(
        replace(row, executable_sha256=checksum) for row in builds.installed_build_contracts()
    )
    current_pattern = replace(
        next(row for row in records if row.feature == "pattern_2d_linear"),
        md_build="2026.1.237.58920",
        legacy=False,
    )
    monkeypatch.setattr(builds, "installed_build_contracts", lambda: (*records, current_pattern))
    state = {"sewn": False, "mode": "ok", "adds": []}

    def information(index):
        shape = shapes[index]
        lines = shape["ShapeInfo"]["LineList"]
        points = [line["PointList"][0]["Position"] for line in lines]
        rows = [
            {"Point index": i, "Point positionX": p["x"], "Point positionY": p["y"]}
            for i, p in enumerate(points)
        ]
        lengths = [
            math.dist(
                (points[i]["x"], points[i]["y"]),
                (points[(i + 1) % len(points)]["x"], points[(i + 1) % len(points)]["y"]),
            )
            for i in range(len(points))
        ]
        return {
            "Pattern InputInformation": [
                {
                    "Pattern name": shape["Name"],
                    "Children Information": [
                        {"Children shape count": 1},
                        {
                            "Shape type": "Base Line",
                            "Shape index": 0,
                            "PointList": [{"Point count": len(points)}, *rows],
                            "LineList": [
                                {"Line count": len(lines)},
                                *[
                                    {
                                        "Line index": i,
                                        "Line type": "Straight type",
                                        "Line length": length,
                                    }
                                    for i, length in enumerate(lengths)
                                ],
                            ],
                        },
                    ],
                }
            ]
        }

    def length(*args):
        return information(args[0])["Pattern InputInformation"][0]["Children Information"][1][
            "LineList"
        ][args[-1] + 1]["Line length"]

    def export(path):
        document = deepcopy(after if state["sewn"] else before)
        if state["mode"] == "wrong_direction" and state["sewn"]:
            end = document["SeamLinePairGroupList"][0]["PairList"][0]["Second"]
            end["Direction"] = True
            end["LengthParam"] = {"fStart": 0.69999999, "fEnd": 1.0}
        Path(path).write_text(json.dumps(document), encoding="utf-8")
        return True

    def add(*args):
        state["adds"].append(args)
        state["sewn"] = True
        return state["mode"] != "false"

    api = SimpleNamespace(
        GetPatternCount=lambda: len(shapes),
        GetPatternPieceName=lambda i: shapes[i]["Name"],
        GetPatternInputInformation=information,
        GetLineLength=length,
        GetSeamlinePairGroupCount=lambda: int(state["sewn"]),
        ExportPatternJSON=export,
        AddSeamlinePairGroup=add,
    )
    for name, signatures in {**binding.SIGNATURES, **sewing.SIGNATURES}.items():
        getattr(api, name).__doc__ = "\n".join(sorted(signatures))
    pattern_contract = binding.qualify(
        api, image, md_build="2026.1.149.58486", python_abi="cpython-311"
    )
    contract = sewing.qualify(api, pattern_contract)
    assert contract["available"] is True and contract["partial_available"] is False
    assert contract["effect_verified"] is False
    assert contract["relation_observation"]["backend"] == "pattern_json_md149_v1"
    current_contract = binding.qualify(
        api, image, md_build=current_pattern.md_build, python_abi="cpython-311"
    )
    assert current_contract["available"] is True
    unavailable = sewing.qualify(api, current_contract)
    assert unavailable["available"] is False
    assert unavailable["reason_code"].startswith("SEAM_RELATION_BACKEND_UNAVAILABLE:")
    assert unavailable["relation_observation"] == {
        "available": False,
        "endpoints": False,
        "intervals": False,
        "directions": False,
    }
    untouched = tmp_path / "must-not-export"
    with pytest.raises(ValueError, match="SEAM_RELATION_BACKEND_UNAVAILABLE"):
        sewing._inventory(
            api, current_contract, lambda: pytest.fail("source read entered"), untouched
        )
    assert not untouched.exists() and state["adds"] == []
    from marvd_mcp.geometry.model import GeometryError
    from marvd_mcp.geometry.seam_inventory import SeamInventoryObserver

    runtime = {
        "md_build": current_pattern.md_build,
        "python_abi": "cpython-311",
        "build_source_contract": builds.source_contract(),
        "modules": {
            "pattern_api": {
                "functions": [
                    {"name": name, "signatures": sorted(docs)}
                    for name, docs in builds.SEAM_JSON_SIGNATURES.items()
                ]
            }
        },
    }
    session = SimpleNamespace(
        instance={"executable_identity": checksum},
        _runtime_snapshot=runtime,
        topology_epoch=0,
        call=lambda *args, **kwargs: pytest.fail("SDK entered without relation source"),
    )
    snapshot = SimpleNamespace(
        value={"topology_epoch": 0, "document_id": "current", "patterns": []}
    )
    with pytest.raises(GeometryError, match="SEAM_RELATION_BACKEND_UNAVAILABLE"):
        SeamInventoryObserver().observe_seams(session, snapshot)
    session._runtime_snapshot = {**runtime, "md_build": builds.LEGACY_BUILD}
    assert SeamInventoryObserver()._backend(session)["backend"] == "pattern_json_md149_v1"
    bindings = []
    for index, shape in enumerate(shapes):
        observed = binding.observe(
            {
                "pattern_index": index,
                "panel_id": str(index),
                "name": shape["Name"],
                "paths": sewing._paths(shape),
            },
            api,
            contract=pattern_contract,
            source=lambda: source,
        )
        assert observed["status"] == "ok"
        bindings.append(observed["binding"])
    kwargs = {
        "bindings": bindings,
        "seam": {
            "id": "side",
            "first": {
                "pattern_id": "0",
                "shape_id": "outline",
                "edge_id": shapes[0]["ShapeInfo"]["LineList"][1]["ID"],
                "reverse": False,
                "normalized_arc_interval": [0.0, 1.0],
            },
            "second": {
                "pattern_id": "1",
                "shape_id": "outline",
                "edge_id": shapes[1]["ShapeInfo"]["LineList"][3]["ID"],
                "reverse": True,
                "normalized_arc_interval": [0.0, 1.0],
            },
            "policy": {
                "intent": "match",
                "max_mismatch_ratio": 0.0,
                "duplicate_policy": "reuse_identical",
            },
        },
    }
    plugin = Path(__file__).resolve().parents[1] / "plugin" / "marvd_mcp_dispatcher.py"
    function = next(
        node
        for node in ast.parse(plugin.read_text(encoding="utf-8")).body
        if isinstance(node, ast.FunctionDef) and node.name == "_workflow"
    )
    namespace = {
        "Any": object,
        "STATE_ROOT": tmp_path,
        "_shared_module": lambda name: sewing if name == "native_semantic_sewing" else binding,
        "_guarded_import": lambda _: api,
        "_pattern_binding_contract": lambda: pattern_contract,
        "_pattern_binding_source": lambda: source,
    }
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(plugin), "exec"), namespace)

    def run(value):
        return namespace["_workflow"]("semantic_sew", value)

    result = run(kwargs)
    assert result["status"] == "ok", result
    assert state["adds"] == [(0, 1, 1, 3, True, False)]
    assert result["postcondition_state"] == "passed" and result["reused"] is False
    assert result["after_inventory"]["backend"]["schema"] == "SeamLinePairGroupList_md149_v1"
    normalized = normalize_workflow_result("semantic_sew", result, native_started=True)
    assert normalized["status"] == "ok" and normalized["effect_state"] == "applied"
    observed_second = result["after_inventory"]["seams"][0]["second"]
    assert observed_second["raw_shape_interval"] == [1.0, 0.69999999]
    assert observed_second["raw_traversal_forward"] is False
    assert (
        observed_second["normalized_arc_interval"] == [0.0, 1.0]
        and observed_second["forward"] is False
    )
    assert len(result["native_calls"]) == 115
    state.update(sewn=False, adds=[])
    refused = run({**kwargs, "_native_call_budget": 114})
    assert refused["status"] == "precondition_failed" and state["adds"] == []
    assert refused["reason_code"] == "NATIVE_CALL_BUDGET_INSUFFICIENT"
    assert refused["native_call_budget"]["used"] == 73  # Both targets + full before inventory.
    exact = run({**kwargs, "_native_call_budget": 115})
    assert exact["status"] == "ok" and len(state["adds"]) == 1
    assert (
        exact["native_call_budget"]["used"] == 115 and exact["native_call_budget"]["remaining"] == 0
    )
    assert len(exact["native_calls"]) == 115
    reused = run(kwargs)
    assert reused["status"] == "ok" and reused["reused"] is True and len(state["adds"]) == 1
    normalized = normalize_workflow_result("semantic_sew", reused, native_started=True)
    assert (
        normalized["status"] == "ok"
        and normalized["effect_state"] == "none"
        and normalized["changed"] is False
    )
    partial = deepcopy(kwargs)
    partial["seam"]["first"]["normalized_arc_interval"] = [0.1, 0.9]
    assert run(partial)["reason_code"] == "PARTIAL_SEWING_NATIVE_EFFECT_UNQUALIFIED"
    assert len(state["adds"]) == 1
    stale = deepcopy(kwargs)
    stale["bindings"][0]["document_epoch"] = 0
    assert run(stale)["reason_code"] == "SEMANTIC_SEWING_BINDING_STALE" and len(state["adds"]) == 1
    for mode in ("false", "wrong_direction"):
        state.update(mode=mode, sewn=False, adds=[])
        unknown = run(kwargs)
        assert unknown["status"] == "unknown_outcome" and unknown["effect_state"] == "unknown"
        assert len(state["adds"]) == 1 and unknown["cleanup"] == "not_attempted"
        assert unknown["automatic_retry_allowed"] is False
        mutation = [
            call for call in unknown["native_calls"] if call["function"] == "AddSeamlinePairGroup"
        ]
        assert len(mutation) == 1 and mutation[0]["value"] is (mode != "false")

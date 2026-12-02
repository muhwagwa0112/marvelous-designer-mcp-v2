"""Narrow parent-context partial restoration boundary; no native MD execution."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from marvd_mcp.contracts.registry import runtime_fingerprint
from marvd_mcp.native_preservation import _SIGNATURES, NativePreservationStateAdapter
from marvd_mcp.reimport_preservation import PreservationUnavailable, capture_diagnostics
from marvd_mcp.scene.snapshots import ObservedSnapshot
from marvd_mcp.shared.codec import NativeCodec, digest


def adapter_boundary():
    runtime = {
        "md_build": "2026.1.149.58486",
        "python_abi": "cpython-311",
        "plugin_hash": "installed-source",
        "option_types": [],
        "modules": {},
    }
    for (module, name), signature in _SIGNATURES.items():
        runtime["modules"].setdefault(module, {"functions": []})["functions"].append(
            {"name": name, "signatures": [signature]}
        )
    fingerprint = runtime_fingerprint(runtime)
    state = {
        "order": ["Front", "Back"],
        "layers": {"Front": 2, "Back": 4},
        "assignments": {"Front": 0, "Back": 0},
        "material": {"styleChipList": [{"color": "red"}]},
        "writes": [],
        "journal": [],
    }

    class Session:
        _runtime_snapshot = runtime
        instance = SimpleNamespace(
            executable_identity="97854b7ca3a79f075e3ba2ed7fffde517cf9de983baff80b4a53afd003b878de"
        )

        def binding(self, op):
            key = op["module"], op["function"]
            return {
                "signature": _SIGNATURES[key],
                "runtime_fingerprint": fingerprint,
                "return_rule": "VoidReadback" if key[1] == "SetPatternLayer" else "GetterValue",
                "required_postconditions": ["pattern_layer_matches"],
            }

        def inspect(self):
            patterns = []
            for index, name in enumerate(state["order"]):
                information = {
                    "Pattern InputInformation": [
                        {
                            "Pattern index": index,
                            "Pattern name": name,
                            "Children Information": [
                                {"Children shape count": 1},
                                {
                                    "Shape type": "Base Line",
                                    "Shape index": "0",
                                    "PointList": [
                                        {"Point count": 2},
                                        {
                                            "Point index": 0,
                                            "Point positionX": len(name),
                                            "Point positionY": 0,
                                        },
                                        {
                                            "Point index": 1,
                                            "Point positionX": len(name),
                                            "Point positionY": 10,
                                        },
                                    ],
                                    "LineList": [
                                        {"Line count": 1},
                                        {
                                            "Line index": 0,
                                            "Line type": "Straight type",
                                            "Line length": 10,
                                        },
                                    ],
                                },
                            ],
                        }
                    ]
                }
                patterns.append(
                    {
                        "index": index,
                        "name": name,
                        "information": information,
                        "fabric_index": state["assignments"][name],
                        "resolution": "resolved",
                    }
                )
            return ObservedSnapshot(
                {
                    "instance": {"pid": 1},
                    "document_id": "doc",
                    "runtime_fingerprint": fingerprint,
                    "patterns": patterns,
                    "fabrics": [{"index": 0, "name": "Cotton"}],
                },
                self,
            )

        def target_guard(self, row, snapshot):
            return {"pattern": {"index": row["index"], "name": row["name"]}}

    session = Session()

    def call(key, op, **options):
        state["journal"].append((key, deepcopy(op), options))
        fn, args = op["function"], op["args"]
        if fn == "GetFabricCount":
            assert args == [False]
            value = 1
        elif fn == "GetFabricNameW":
            value = "Cotton"
        elif fn == "GetFabricInfo":
            value = deepcopy(state["material"])
        else:
            name = state["order"][args[0]]
            assert options["target_preconditions"]["pattern"]["name"] == name
            if fn == "SetPatternLayer":
                state["writes"].append((name, args[0], args[1]))
                state["layers"][name] = args[1]
                value = None
            elif fn == "GetPatternLayer":
                value = state["layers"][name]
            else:
                value = state["assignments"][name]
        return {
            "transport_state": "responded",
            "api_outcome": "success",
            "postcondition_state": "passed",
            "effect_state": "applied" if fn == "SetPatternLayer" else "none",
            "result": NativeCodec().encode(value),
        }

    context = SimpleNamespace(
        session=session,
        writer_lease=object(),
        checkpoint={"valid": True},
        stages=SimpleNamespace(execution_id="parent", call=call),
        identity=(digest({"pid": 1}), "doc"),
        require=lambda s: None,
        record={},
    )
    return NativePreservationStateAdapter(context), state


def test_partial_layer_restore_rebinds_indices_and_refuses_material_or_assignment_loss():
    adapter, state = adapter_boundary()
    captured = adapter.capture()
    state["order"].reverse()
    state["layers"]["Front"] = 9
    result = adapter.restore_layers(captured)
    assert state["writes"] == [("Front", 1, 2)]
    assert result["panel_indices"] == {"Front": 1, "Back": 0}
    assert result["full_reimport_supported"] is False
    assert len({row[0] for row in state["journal"]}) == len(state["journal"])
    assert all(row[0][0] == "parent" for row in state["journal"])

    state["writes"].clear()
    state["material"]["styleChipList"] = []
    with pytest.raises(PreservationUnavailable, match="SEMANTIC_REBIND"):
        adapter.restore_layers(captured)
    assert state["writes"] == []
    state["material"] = captured.value["materials"][0]["properties"]
    state["assignments"]["Front"] = True  # bool is not a native fabric index
    with pytest.raises(PreservationUnavailable, match="PANEL_STATE_INVALID"):
        adapter.restore_layers(captured)
    assert state["writes"] == []
    diagnostics = capture_diagnostics(SimpleNamespace(preservation_state_adapter=adapter))
    assert diagnostics["capture_available"] and diagnostics["layer_restore_available"]
    assert not diagnostics["assignment_restore_available"]
    assert not diagnostics["full_reimport_supported"]
    runtime = adapter.session._runtime_snapshot
    runtime["md_build"] = "unqualified-build"
    assert not adapter.capture_diagnostics()["capture_available"]


def test_partial_layer_unknown_receipt_poison_survives_new_adapter_and_blocks_replay():
    adapter, state = adapter_boundary()
    captured = adapter.capture()
    state["layers"]["Front"] = 9
    actual_call = adapter.context.stages.call

    def lose_response(key, op, **options):
        result = actual_call(key, op, **options)
        if op["function"] == "SetPatternLayer":
            result["transport_state"] = "unknown"
            result["effect_state"] = "unknown"
        return result

    adapter.context.stages.call = lose_response
    with pytest.raises(ValueError, match="OUTCOME_UNSETTLED"):
        adapter.restore_layers(captured)
    assert state["writes"] == [("Front", 0, 2)]
    record = adapter.context.record["native_partial_preservation"]
    assert record["effect_state"] == "unknown"
    assert record["attempts"][0]["setter_receipt"]["effect_state"] == "unknown"
    for candidate in (adapter, NativePreservationStateAdapter(adapter.context)):
        with pytest.raises(PreservationUnavailable, match="UNKNOWN_NO_REPLAY"):
            candidate.capture()
        with pytest.raises(PreservationUnavailable, match="UNKNOWN_NO_REPLAY"):
            candidate.restore_layers(captured)
        assert candidate.capture_diagnostics()["effect_state"] == "unknown"
    assert state["writes"] == [("Front", 0, 2)]

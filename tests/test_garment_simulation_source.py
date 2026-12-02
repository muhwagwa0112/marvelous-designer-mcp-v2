from types import SimpleNamespace

import pytest

from marvd_mcp.contracts import runtime_fingerprint
from marvd_mcp.garment_simulation import _READS, _WRITES, OwnedSimulationSource
from marvd_mcp.shared.cloth_coordinates import full_cloth_observation
from marvd_mcp.shared.codec import NativeCodec, digest
from marvd_mcp.workflows.recipes import StageExecutionContext
from marvd_mcp.workflows.simulation import adaptive_simulation_phase


def test_parent_owned_native_slices_preserve_unknown_and_raw_position_limits(simulation_contract):
    runtime = {
        "md_build": "2026.1.149.58486",
        "python_abi": "cpython-311",
        "plugin_hash": "installed",
        "option_types": [],
        "modules": {},
    }
    descriptors = list(_READS.values()) + list(_WRITES.values())
    for module, function, signature in descriptors:
        runtime["modules"].setdefault(module, {"functions": []})["functions"].append(
            {"name": function, "signatures": [signature]}
        )
    bindings = {}
    for module, function, signature in descriptors:
        write = function in {row[1] for row in _WRITES.values()}
        binding = {
            "kind": "api",
            "module": module,
            "function": function,
            "workflow": None,
            "signature": signature,
            "runtime_fingerprint": runtime_fingerprint(runtime),
            "effects": ["scene_write" if write else "scene_read"],
            "preconditions": [],
        }
        if function == "Simulate":
            binding.update(
                return_rule="BooleanSuccess",
                postcondition_adapter="fixed_steps_completed",
                max_call_steps=10,
            )
        if function == "GetClothPositions":
            binding["required_postconditions"] = ["cloth_positions_sampled"]
        if function == "SetSimulationQuality":
            binding.update(
                return_rule="VoidReadback",
                postcondition_adapter="cpu_simulation_quality_matches",
                preconditions=["owned_fixture_checkpoint"],
            )
        binding["contract_sha256"] = digest(binding)
        bindings[f"api.{module}.{function}"] = binding
    session = SimpleNamespace(
        bridge=SimpleNamespace(bindings=bindings),
        instance=SimpleNamespace(to_dict=lambda: {"executable_identity": "a" * 64}),
        document_id="owned",
        document_generation=3,
        _runtime_snapshot=runtime,
    )
    calls, unknown = [], False

    def call(key, operation, **options):
        calls.append((key, operation))
        if unknown:
            return {"transport_state": "uncertain", "effect_state": "unknown"}
        function = operation["function"]
        value = {
            "native_return": True,
            "postcondition": {
                "adapter": "fixed_steps_completed",
                "observation_level": "native_completion_contract",
                "completed_steps": operation["args"][0],
            },
        }
        if function == "GetClothPositions":
            value = {
                "native_return": None,
                "postcondition": full_cloth_observation([1, 2, 3], [1, 2, 3]),
            }
        return {
            "transport_state": "responded",
            "api_outcome": "success",
            "postcondition_state": "passed",
            "effect_state": "none" if function.startswith("Get") else "applied",
            "native_started": True,
            "evidence_origin": "md_native",
            "request_id": str(len(calls)),
            "result": NativeCodec().encode(value),
        }

    context = StageExecutionContext(
        session, SimpleNamespace(call=call), object(), {"valid": True}, (), {}, ("owned", "3")
    )
    simulation_contract(session, runtime)
    source = OwnedSimulationSource(context, runtime)
    with pytest.raises(ValueError, match='QUALITY_MAPPING_UNQUALIFIED'):
        source.configure_quality(1, 0, native_call_budget=10)
    # All default physical gaps are diagnosed before even a getter is sent.
    phase = adaptive_simulation_phase(convergence={}, slice_steps=5, max_steps=10)
    stopped = phase(None, None, context)
    assert stopped["effect_state"] == "none" and stopped["completed_steps"] == 0 and calls == []
    assert context.references["owned_simulation_source"].session is session
    with pytest.raises(ValueError, match="PARENT_PRECONDITION_UNAVAILABLE"):
        source.configure_quality(2, 0, native_call_budget=10)
    assert calls == []  # A garment checkpoint never impersonates a fixture grant.
    sample = source.sample_positions(native_call_budget=2)
    assert sample["positions_native"] == ((1, 2, 3),)
    assert sample["source"] is session and not sample["absolute_units_verified"]
    assert not sample["temporal_vertex_identity_verified"] and not sample["topology_verified"]
    source.simulate_slice(5, native_call_budget=1)
    assert source.state["completed_steps"] == 5 and source.native_call_count() == 3
    unknown = True
    with pytest.raises(ValueError, match="OUTCOME_UNCONFIRMED"):
        source.simulate_slice(5, native_call_budget=1)
    assert source.state["completed_steps"] == 5
    with pytest.raises(ValueError, match="UNKNOWN_OBSERVE_ONLY"):
        source.simulate_slice(5, native_call_budget=1)
    assert len(calls) == 3 and len({key for key, _ in calls}) == 3
    assert [op["function"] for _, op in calls] == ["GetClothPositions", "Simulate", "Simulate"]

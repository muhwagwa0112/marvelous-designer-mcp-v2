"""Exercise selected getter contracts/callers with scripted APIs, never live MD."""

from contextlib import nullcontext
from types import SimpleNamespace

import pytest
import test_candidate_profile_v4
from test_final_policy import missing_consumers, runtime

from scripts import prepare_final_policy as policy

# Shared pytest fixtures, registered in this module under their own names.
plugin = test_candidate_profile_v4.plugin


def observed_runtime():
    from marvd_mcp.simulation_inspection import _READS

    value = runtime()

    def add(module, function, signatures):
        rows = value["modules"].setdefault(module, {"functions": []})["functions"]
        rows[:] = [row for row in rows if row["name"] != function]
        rows.append({"name": function, "signatures": signatures})

    for module, function, signature in _READS:
        add(
            module,
            function,
            [signature]
            if function != "GetArrangementOfPattern"
            else [
                "GetArrangementOfPattern(*args, **kwargs)",
                "1. GetArrangementOfPattern() -> List[Dict[str, str]]",
                "2. GetArrangementOfPattern(arg0: int) -> Dict[str, str]",
                "3. GetArrangementOfPattern(arg0: str) -> Dict[str, str]",
            ],
        )
    add("pattern_api", "GetPatternLineInfo", ["GetPatternLineInfo(arg0: int) -> str"])
    add(
        "pattern_api",
        "GetLineLength",
        [
            "GetLineLength(*args, **kwargs)",
            "1. GetLineLength(arg0: int, arg1: int) -> float",
            "2. GetLineLength(arg0: int, arg1: int, arg2: int) -> float",
        ],
    )
    add(
        "pattern_api",
        "CreateInternalShapeWithPoints",
        [
            "CreateInternalShapeWithPoints(arg0: int, arg1: List[Tuple[float, float, int]], "
            "arg2: bool) -> int"
        ],
    )
    add(
        "utility_api",
        "GetInternalShapeInformation",
        ["GetInternalShapeInformation(arg0: int) -> List[Marvelous::CloApiInternalShape]"],
    )
    return value


@pytest.mark.parametrize(
    "script_name",
    ["live_animation_probe_v3", "live_recording_lifecycle_v3", "live_cloth_sampling_probe_v3"],
)
def test_merged_getter_observes_scene_then_dispatches_normalized_contract(
    tmp_path, plugin, script_name
):
    import importlib

    from marvd_mcp.shared.codec import digest

    bindings = policy.build_policy(observed_runtime(), tmp_path, missing_consumers())["bindings"]
    key = "api.utility_api.GetCurrentAnimationFrame"
    binding = bindings[key]
    assert binding["preconditions"] == ["scene_observed"]
    assert binding["contract_sha256"] == digest(
        {k: v for k, v in binding.items() if k != "contract_sha256"}
    )
    order = []

    class Session:
        bridge = SimpleNamespace(bindings=bindings)

        def writer(self):
            return nullcontext()

        def inspect(self):
            order.append("inspect")
            return SimpleNamespace(value={"observed": True})

        def call(self, operation, **kwargs):
            order.append("dispatch")
            assert (
                operation["capability_id"] == key
                and "scene_observed" in kwargs["observed_preconditions"]
            )
            normalized = plugin._normalize_native_value(operation, binding, -3.4e38)
            assert plugin._normalize_native_value(operation, binding, 12.25) == 12.25
            return normalized

    result = importlib.import_module("scripts." + script_name).call(
        Session(), "GetCurrentAnimationFrame", []
    )
    assert order == ["inspect", "dispatch"] and result["state"] == "invalid_sentinel"


def test_failed_scene_observation_cannot_dispatch_frame_getter(tmp_path):
    from scripts.live_animation_probe_v3 import call

    bindings = policy.build_policy(observed_runtime(), tmp_path, missing_consumers())["bindings"]

    class Session:
        bridge = SimpleNamespace(bindings=bindings)

        def writer(self):
            return nullcontext()

        def inspect(self):
            raise ValueError("scene unavailable")

        def call(self, *a, **k):
            pytest.fail("must not dispatch")

    with pytest.raises(ValueError, match="scene unavailable"):
        call(Session(), "GetCurrentAnimationFrame", [], ("scene_observed",))


def test_internal_inspector_selects_three_argument_alias(tmp_path, monkeypatch):
    from marvd_mcp import internal_records_inspection as inspector
    from marvd_mcp.docs_api import parse_signature
    from marvd_mcp.internal_shape_probe import INTERNAL_LINE_LENGTH_CAPABILITY

    bindings = policy.build_policy(observed_runtime(), tmp_path, missing_consumers())["bindings"]
    assert (
        len(parse_signature(bindings["api.pattern_api.GetLineLength"]["signature"]).parameters) == 2
    )
    assert (
        len(parse_signature(bindings[INTERNAL_LINE_LENGTH_CAPABILITY]["signature"]).parameters) == 3
    )
    snapshot = {
        "patterns_count": 1,
        "topology_epoch": 0,
        "runtime_fingerprint": bindings[INTERNAL_LINE_LENGTH_CAPABILITY]["runtime_fingerprint"],
        "patterns": [
            {
                "ref": "target",
                "resolution": "resolved",
                "topology_epoch": 0,
                "index": 4,
                "name": "pattern",
                "position_2d": [0, 0],
            }
        ],
    }
    correlation = {
        "paths": [{"child_index": 2, "edges": [{"segment_index": 3, "length_mm": 5.0}]}],
        "unresolved": [],
        "all_listed_inner_shapes_matched": True,
    }
    monkeypatch.setattr(inspector, "correlate_internal_paths", lambda *a, **k: correlation)
    monkeypatch.setattr(inspector, "observed_pattern_unit", lambda *a: {"unit": "mm"})
    monkeypatch.setattr(inspector, "snapshot_hash", lambda value: "unchanged")
    monkeypatch.setattr(inspector, "returned", lambda result: result["decoded"])
    calls = []

    class Session:
        bridge = SimpleNamespace(bindings=bindings)
        _runtime_snapshot = observed_runtime()
        instance = SimpleNamespace()

        def writer(self):
            return nullcontext()

        def inspect(self):
            return SimpleNamespace(value=snapshot)

        def operation(self, name, kwargs):
            return {"function": name, "kwargs": kwargs}

        def call(self, operation, **kwargs):
            calls.append(operation)
            if operation["function"] == "GetLineLength":
                assert operation["capability_id"] == INTERNAL_LINE_LENGTH_CAPABILITY
                assert operation["args"] == [4, 2, 3]
                return {"decoded": 5.0}
            return {"decoded": {}}

    result = inspector.inspect_internal_records(Session(), "target")
    assert result["correlation"]["paths"][0]["native_length_call_verified"] is True
    assert sum(op["function"] == "GetLineLength" for op in calls) == 1

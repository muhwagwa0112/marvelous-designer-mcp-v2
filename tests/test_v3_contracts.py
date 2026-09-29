"""WP03/04 acceptance fixtures. Synthetic only; never import or probe MD."""

from uuid import uuid4

import pytest

from marvd_mcp.contracts import (
    ApprovedBinding,
    ContractError,
    ContractRegistry,
    bind_overload,
    reconcile_contract,
    reviewed_builtin_bindings,
    runtime_fingerprint,
)
from marvd_mcp.contracts.return_rules import evaluate_api_return
from marvd_mcp.docs_api import parse_module_blocks, parse_option_fields, parse_signature
from marvd_mcp.results import evaluate_result, invoke_once
from marvd_mcp.shared.codec import (
    CodecError,
    NativeCodec,
    NativeField,
    NativeType,
    canonical_bytes,
    digest,
    loads,
    sign,
    verify,
)


def _manifest(raw="SetName(index: int, name: str) -> None"):
    return {
        "source": "synthetic",
        "modules": {
            "pattern_api": {
                "functions": [{"name": "SetName", "signatures": [raw], "doc": "synthetic"}]
            }
        },
    }


def _runtime(manifest):
    return {
        **manifest,
        "md_build": "synthetic-build",
        "python_abi": "synthetic-abi",
        "plugin_hash": "a" * 64,
        "option_types": [{"name": "Example", "fields": ["path"]}],
    }


def _resolved():
    official = _manifest()
    runtime = _runtime(official)
    binding = ApprovedBinding(
        "SetName(index: int, name: str) -> None",
        frozenset({"scene_read", "scene_write"}),
        "VoidReadback",
        "synthetic-review",
        runtime_fingerprint(runtime),
        required_postconditions=("name_matches",),
        modal_behavior="none",
        thread_affinity="md_main",
    )
    registry = ContractRegistry(
        official, runtime, approved_bindings={"api.pattern_api.SetName": (binding,)}
    )
    return registry.get("api.pattern_api.SetName"), binding, official, runtime


def test_ac014_nested_types_and_quoted_default_preserved():
    signature = parse_signature(
        'Create(points: list[tuple[float,float]], labels: map[str,list[int]], '
        'title: str = "한,글") -> tuple[int, bool]'
    )
    assert signature.status == "parsed"
    points = signature.parameters[0].type
    assert points.name == "list"
    assert [item.name for item in points.arguments[0].arguments] == ["float", "float"]
    assert signature.parameters[1].type.arguments[1].arguments[0].name == "int"
    assert signature.parameters[2].default_raw == '"한,글"'
    assert canonical_bytes(signature.to_dict())


def test_ac015_overloads_and_unknowns_keep_provenance():
    html = (
        '<h2 id="pattern_api">PATTERN_API</h2><pre>def A(x: int) -> int\n'
        'def A(x: list[tuple[float,float]]) -> bool\ndef A(x: QWidget *) -> None</pre>'
    )
    function = parse_module_blocks(html, source="fixture", collected_at="synthetic")["pattern_api"][
        "functions"
    ][0]
    assert len(function["signatures"]) == 3
    assert function["overloads"][2]["status"] == "unknown"
    assert "QWidget *" in function["overloads"][2]["raw"]
    assert all(o["provenance"]["sha256"] for o in function["overloads"])


def test_ac016_sewing_conflict_not_resolved_by_bool_signature():
    contract = reconcile_contract(
        "api.pattern_api.AddSeamlinePairGroup",
        [{"signatures": ["AddSeamlinePairGroup(a: int) -> bool"]}],
    )
    assert contract.contract_state == "conflict"
    assert "SEAM_RETURN_BOOL_VS_NAME" in contract.conflicts
    assert contract.return_rule == "Unresolved"


def test_ac017_docs_only_is_unprobed():
    contract = ContractRegistry(_manifest()).get("api.pattern_api.SetName")
    assert contract.runtime_presence == "unprobed"
    assert contract.adapter_state == "missing"
    assert contract.verification_level == "none"


def test_ac018_scenario_calls_are_not_executed_or_signatures():
    modules = parse_module_blocks(
        '<pre>pattern_api.ExampleOnly("한글")\nraise RuntimeError()</pre>',
        source="fixture",
        source_kind="scenario",
    )
    function = modules["pattern_api"]["functions"][0]
    assert function["name"] == "ExampleOnly"
    assert function["signatures"] == []
    assert function["provenance"][0]["kind"] == "scenario"


def test_ac019_option_drift_invalidates_binding_without_upgrading_evidence():
    contract, binding, official, runtime = _resolved()
    assert contract.contract_state == "resolved"
    assert contract.verification_level == "none"
    runtime["option_types"][0]["fields"].append("new_field")
    changed = ContractRegistry(
        official, runtime, approved_bindings={contract.capability_id: (binding,)}
    ).get(contract.capability_id)
    assert changed.contract_state == "candidate"
    assert "BINDING_STALE" in changed.overloads[0].blockers
    with pytest.raises(ContractError):
        bind_overload(changed, [0, "한글"])


@pytest.mark.parametrize("value", [False, 0, [], {}, ""])
def test_ac020_getter_values_are_not_truth_tests(value):
    assert evaluate_api_return(value, "GetterValue").api_outcome == "success"


def test_ac021_index_zero_is_valid_and_bool_is_not_index():
    assert evaluate_api_return(0, "NonNegativeIndex").api_outcome == "success"
    assert evaluate_api_return(True, "NonNegativeIndex").api_outcome == "unknown"
    assert evaluate_api_return(-1, "NonNegativeIndex").api_outcome == "failed"


def test_ac022_boolean_argument_cannot_be_an_index():
    contract, *_ = _resolved()
    with pytest.raises(ContractError) as failure:
        bind_overload(contract, [True, "name"])
    assert failure.value.reason_code == "ARGUMENT_INVALID"


def test_ac023_false_mutation_failure_preserves_unknown_effect():
    result = evaluate_result(
        request_id=str(uuid4()),
        rule="BooleanSuccess",
        value=False,
        effects=frozenset({"scene_write"}),
        evidence_origin="synthetic",
    )
    assert result.api_outcome == "failed"
    assert result.effect_state == "unknown"
    assert result.to_v2()["ok"] is False
    assert result.to_v2()["changed"] is None
    assert evaluate_api_return("", "NonEmptyPath").api_outcome == "failed"


def test_ac024_void_readback_mismatch_or_absence_cannot_complete():
    args = dict(
        request_id=str(uuid4()),
        rule="VoidReadback",
        effects=frozenset({"scene_write"}),
        required_postconditions=("name_matches",),
        evidence_origin="synthetic",
    )
    absent = evaluate_result(**args)
    mismatch = evaluate_result(**args, observations={"name_matches": False})
    observed = evaluate_result(**args, observations={"name_matches": True})
    assert not absent.completed and absent.api_outcome == "unknown"
    assert absent.to_v2()["status"] == "unknown_outcome"
    assert absent.to_v2()["changed"] is None
    assert mismatch.postcondition_state == "failed" and not mismatch.completed
    assert mismatch.to_v2()["status"] == "error"
    assert observed.completed and observed.effect_state == "applied"
    assert observed.to_v2()["status"] == "ok"


def test_readback_runs_in_same_invocation_before_completed_result():
    contract, *_ = _resolved()
    bound = bind_overload(contract, [0, "새이름"])
    events = []
    scene = {"name": "old"}

    def native(index, name):
        events.append("native")
        scene["name"] = name

    def readback():
        events.append("readback")
        return {"name_matches": scene["name"] == "새이름"}

    result = invoke_once(
        bound, native, request_id=str(uuid4()), evidence_origin="synthetic", observe=readback
    )
    events.append("receipt")
    assert events == ["native", "readback", "receipt"]
    assert result.completed


@pytest.mark.parametrize(
    "data", ['{"a":1,"a":2}', 'NaN', 'Infinity', '1e999', '[' * 66 + '0' + ']' * 66, '"\\ud800"']
)
def test_ac025_invalid_wire_rejected(data):
    with pytest.raises(CodecError):
        loads(data)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), {1: "key"}, object(), (1, 2)])
def test_ac025_no_implicit_string_coercion(value):
    with pytest.raises(CodecError):
        canonical_bytes(value)


def test_canonical_fixture_signature_exclusion_and_tampering():
    value = {"z": [False, 0], "a": "한글"}
    assert canonical_bytes(value) == '{"a":"한글","z":[false,0]}'.encode()
    assert loads(canonical_bytes(value)) == value
    signed = {**value, "signature": sign(value, b"fixture-secret")}
    assert verify(signed, b"fixture-secret")
    assert sign(signed, b"fixture-secret") == signed["signature"]
    assert digest(signed) != digest(value)
    assert not verify({**signed, "a": "changed"}, b"fixture-secret")
    assert not verify(signed, b"wrong")


def test_ac026_native_typeerror_invokes_exactly_once():
    contract, *_ = _resolved()
    bound = bind_overload(contract, [0, "새이름"])
    calls = []

    def native(*args):
        calls.append(args)
        raise TypeError("entered mutation then failed")

    result = invoke_once(bound, native, request_id=str(uuid4()), evidence_origin="synthetic")
    assert calls == [(0, "새이름")]
    assert result.api_outcome == "failed" and result.effect_state == "unknown"
    assert not result.completed


def test_allowlisted_option_roundtrip_never_probes_unregistered_properties():
    creations = []

    class Option:
        def __init__(self):
            creations.append(1)
            self.path = ""

        @property
        def must_not_read(self):
            raise AssertionError("unregistered property was read")

    def validate_path(value):
        if type(value) is not str:
            raise CodecError("string required")

    codec = NativeCodec(
        (
            NativeType(
                "Option",
                Option,
                (
                    NativeField(
                        "path",
                        lambda obj: obj.path,
                        validate_path,
                        lambda obj, value: setattr(obj, "path", value),
                        required=True,
                    ),
                ),
                Option,
            ),
        )
    )
    assert creations == []
    value = Option()
    value.path = "D:/옷/셔츠.zprj"
    wire = codec.encode(value)
    restored = codec.decode(loads(canonical_bytes(wire)))
    assert restored.path == value.path
    before = len(creations)
    with pytest.raises(CodecError):
        codec.decode({**wire, "fields": {"unknown": 1}})
    assert len(creations) == before
    assert codec.decode(codec.encode(("한글", {0: False}))) == ("한글", {0: False})
    with pytest.raises(CodecError):
        codec.decode(codec.encode(object()))


def test_option_documented_default_is_not_a_runtime_observation():
    options = parse_option_fields(
        '<h4 id="Option">Option</h4><pre>path: str = "문서"\nodd syntax ???</pre>',
        source="synthetic",
    )
    assert options[0]["fields"][0]["documented_default"] == '"문서"'
    assert options[0]["fields"][0]["runtime_default_observed"] is False
    assert options[0]["unknown_blocks"][0]["raw"] == "odd syntax ???"


def test_builtin_fabric_readback_is_explicit_and_does_not_claim_verification():
    raw = "GetFabricIndexForPattern ( patternIndex : int ) -> int"
    official = {
        "modules": {
            "fabric_api": {"functions": [{"name": "GetFabricIndexForPattern", "signatures": [raw]}]}
        }
    }
    runtime = _runtime(official)
    bindings = reviewed_builtin_bindings(
        official, runtime_fingerprint=runtime_fingerprint(runtime), approval_id="synthetic-review"
    )
    contract = ContractRegistry(official, runtime, approved_bindings=bindings).get(
        "api.fabric_api.GetFabricIndexForPattern"
    )
    bound = bind_overload(contract, [0], preconditions={"target_resolved": True})
    assert bound.overload.binding.return_rule == "GetterValue"
    assert bound.overload.binding.effects == frozenset({"scene_read"})
    assert contract.verification_level == "none"

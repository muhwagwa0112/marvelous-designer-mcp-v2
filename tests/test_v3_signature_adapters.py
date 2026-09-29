"""Reviewed signature pairs: pure binding only, no native calls or constructors."""

import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest

from marvd_mcp.contracts import (
    ContractError,
    ContractRegistry,
    bind_overload,
    reviewed_builtin_bindings,
    runtime_fingerprint,
    signature_key,
    validate_type,
)
from marvd_mcp.docs_api import parse_signature, parse_type
from marvd_mcp.native_profiles import build_profile_bindings

CAPABILITY = "api.pattern_api.SetPatternPieceName"
DOCUMENTED = "SetPatternPieceName (_patternIndex: int, _patternName: str) -> None"
NATIVE = "SetPatternPieceName(arg0: int, arg1: str) -> None"


def manifests():
    official = {
        "modules": {
            "pattern_api": {
                "functions": [
                    {
                        "name": "SetPatternPieceName",
                        "signatures": [DOCUMENTED],
                        "provenance": [{"source": "official-test-fixture"}],
                    }
                ]
            }
        }
    }
    runtime = deepcopy(official)
    runtime.update(
        md_build="2026.1.149.58486", python_abi="cpython-311", plugin_hash="a" * 64, option_types=[]
    )
    runtime["modules"]["pattern_api"]["functions"][0] = {
        "name": "SetPatternPieceName",
        "signatures": [NATIVE],
    }
    return official, runtime


def approved(official, runtime):
    return reviewed_builtin_bindings(
        official,
        runtime=runtime,
        runtime_fingerprint=runtime_fingerprint(runtime),
        approval_id="test-review",
    )


def test_pair_preserves_originals_and_exact_native_binding():
    official, runtime = manifests()
    contract = ContractRegistry(
        official, runtime, approved_bindings=approved(official, runtime)
    ).get(CAPABILITY)
    assert signature_key(parse_signature(DOCUMENTED)) != signature_key(parse_signature(NATIVE))
    assert contract.contract_state == "resolved"
    assert contract.verification_level == "none"
    (overload,) = contract.overloads
    assert overload.signature.raw == NATIVE
    assert overload.documented_signatures[0].raw == DOCUMENTED
    assert overload.binding.documented_signature == DOCUMENTED
    assert {p["kind"] for p in overload.provenance} >= {
        "documentation",
        "runtime",
        "reviewed_signature_adapter",
    }
    assert overload.binding.runtime_fingerprint == runtime_fingerprint(runtime)
    call = bind_overload(
        contract,
        kwargs={"_patternIndex": 2, "_patternName": "named"},
        preconditions={"target_resolved": True},
    )
    assert call.args == (2, "named") and call.kwargs == {}
    assert call.arguments == {"arg0": 2, "arg1": "named"}
    with pytest.raises(ContractError):
        bind_overload(contract, kwargs={"arg0": 2, "_patternIndex": 2, "arg1": "named"})
    with pytest.raises(ContractError):
        bind_overload(contract, [-1, "named"], preconditions={"target_resolved": True})


@pytest.mark.parametrize(
    "difference",
    [
        "SetPatternPieceName(arg0: int, arg1: str) -> bool",
        "SetPatternPieceName(arg0: bool, arg1: str) -> None",
        "SetPatternPieceName(arg1: int, arg0: str) -> None",
        "SetPatternPieceName(arg0: int, arg1: str = 'default') -> None",
        "SetPatternPieceName(arg0: int, arg1: Marvelous::Unknown) -> None",
    ],
)
def test_unsupported_difference_is_still_a_conflict(difference):
    official, runtime = manifests()
    runtime["modules"]["pattern_api"]["functions"][0]["signatures"] = [difference]
    contract = ContractRegistry(
        official, runtime, approved_bindings=approved(official, runtime)
    ).get(CAPABILITY)
    assert "RUNTIME_SIGNATURE_DRIFT" in contract.blockers


def test_extra_overload_and_stale_fingerprint_remain_blocked():
    official, runtime = manifests()
    bindings = approved(official, runtime)
    changed = deepcopy(runtime)
    changed["plugin_hash"] = "b" * 64
    contract = ContractRegistry(official, changed, approved_bindings=bindings).get(CAPABILITY)
    assert contract.contract_state != "resolved"
    runtime["modules"]["pattern_api"]["functions"][0]["signatures"].append(
        "SetPatternPieceName(arg0: str, arg1: str) -> None"
    )
    contract = ContractRegistry(
        official, runtime, approved_bindings=approved(official, runtime)
    ).get(CAPABILITY)
    assert "RUNTIME_SIGNATURE_DRIFT" in contract.blockers


def test_caller_alias_metadata_cannot_approve_a_pair():
    official, runtime = manifests()
    runtime["signature_adapters"] = {CAPABILITY: {"approved": True}}
    assert ContractRegistry(official, runtime).get(CAPABILITY).contract_state == "conflict"
    bindings = approved(official, runtime)
    bindings[CAPABILITY] = (
        replace(bindings[CAPABILITY][0], argument_aliases=(("anything", "arg0"),)),
    )
    assert (
        ContractRegistry(official, runtime, approved_bindings=bindings)
        .get(CAPABILITY)
        .contract_state
        == "conflict"
    )


def test_unreviewed_build_does_not_inherit_positional_approval():
    official, runtime = manifests()
    runtime["md_build"] = "unreviewed-build"
    bindings = approved(official, runtime)
    assert bindings[CAPABILITY][0].signature_adapter_id is None
    assert (
        ContractRegistry(official, runtime, approved_bindings=bindings)
        .get(CAPABILITY)
        .contract_state
        == "conflict"
    )


def test_cpp_option_alias_is_lossless_and_codec_gated():
    raw = "ImportZprjW(arg0: str, arg1: Marvelous::ImportZPRJOption) -> bool"
    signature = parse_signature(raw)
    assert signature.status == "parsed" and signature.raw == raw
    spec = signature.parameters[1].type
    assert spec.name == "Marvelous::ImportZPRJOption"
    value = {"$codec": "native", "type": "ImportZPRJOption", "fields": {}}
    validate_type(value, spec, ("ImportZPRJOption",))
    with pytest.raises(ContractError):
        validate_type(value, spec)
    assert parse_type("Marvelous::UnreviewedOption").status == "unknown"
    with pytest.raises(ContractError):
        validate_type({**value, "type": "Marvelous::ImportZPRJOption"}, spec, ("ImportZPRJOption",))


def test_the_alembic_option_alias_parses_and_stays_gated_by_the_codec():
    raw = "ImportAlembic(arg0: str, arg1: Marvelous::ImportAlembicOption) -> bool"
    signature = parse_signature(raw)
    assert signature.status == "parsed" and signature.raw == raw
    spec = signature.parameters[1].type
    assert spec.name == "Marvelous::ImportAlembicOption"
    defaults = {"$codec": "native", "type": "ImportAlembicOption", "fields": {}}
    validate_type(defaults, spec, ("ImportAlembicOption",))
    # An alias only lets the name parse: a binding that does not declare the type is refused.
    with pytest.raises(ContractError):
        validate_type(defaults, spec)
    assert parse_type("Marvelous::UnreviewedAlembicOption").status == "unknown"


def test_recovered_manifest_first_edit_save_restore_routes():
    root = Path(__file__).resolve().parents[1]
    fixture = root / "artifacts/host-fixtures/current-runtime-manifest.json"
    if not fixture.exists():
        pytest.skip("Recovered host observation is not distributed with source")
    runtime = json.loads(fixture.read_text(encoding="utf-8-sig"))
    official = json.loads(
        (root / "src/marvd_mcp/data/official_api_manifest.json").read_text(encoding="utf-8-sig")
    )
    bindings = build_profile_bindings(official, runtime, profile_id="first_edit")
    for capability in (
        CAPABILITY,
        "api.fabric_api.AssignFabricToPattern",
        "api.export_api.ExportZPrjW",
        "api.import_api.ImportZprjW",
    ):
        binding = bindings[capability]
        observed = [
            raw
            for entry in runtime["modules"][binding["module"]]["functions"]
            if entry["name"] == binding["function"]
            for raw in entry["signatures"]
        ]
        assert binding["signature"] in observed
        assert binding["signature_adapter_id"]
        assert binding["documented_signature"] != binding["signature"]
        assert binding["runtime_fingerprint"] == runtime_fingerprint(runtime)
    restore = bindings["api.import_api.ImportZprjW"]
    assert restore["paths"] == [{"position": 0, "name": "arg0", "direction": "input"}]
    assert "ImportZPRJOption" in restore["option_fields"]
    for workflow in ("workflow.checkpoint", "workflow.save_project"):
        assert (
            bindings[workflow]["native_signature"]
            == bindings["api.export_api.ExportZPrjW"]["signature"]
        )

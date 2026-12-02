"""Offline final compilation/admission contracts only; no SDK, installation or MD."""

import json
from copy import deepcopy

import pytest
import test_candidate_profile_v4
import test_final_policy
from test_final_policy import missing_consumers, runtime
from test_final_policy_contracts import observed_runtime

from marvd_mcp.config import OFFICIAL_MANIFEST_PATH
from marvd_mcp.contracts import runtime_fingerprint
from marvd_mcp.shared.codec import digest, loads
from scripts import prepare_final_policy as policy

# Shared pytest fixtures, registered in this module under their own names.
plugin = test_candidate_profile_v4.plugin
sealed_policy = test_final_policy.sealed_policy


def complete_contract_runtime():
    """Explicit synthetic signature catalog, not claimed as a native observation."""
    value = observed_runtime()
    official = loads(OFFICIAL_MANIFEST_PATH.read_bytes())
    selected = {
        "pattern_api": {"GetPatternCount", "GetPatternPieceName", "SetPatternPieceName"},
        "fabric_api": {"GetFabricIndexForPattern", "AssignFabricToPattern"},
        "import_api": {"ImportZprjW"},
        "export_api": {"ExportZPrjW"},
        # The final profile has required NewProject since b220ef6 (project_operations).
        "utility_api": {"NewProject"},
    }
    for module, names in selected.items():
        rows = value["modules"].setdefault(module, {"functions": []})["functions"]
        rows[:] = [row for row in rows if row["name"] not in names]
        rows.extend(
            deepcopy(row)
            for row in official["modules"][module]["functions"]
            if row["name"] in names
        )
    value["option_types"] = [{"name": "ImportZPRJOption", "fields": []}]
    return value


def request_for(capability, binding):
    return {
        "operation": {
            "capability_id": capability,
            **{key: binding[key] for key in ("kind", "module", "function", "workflow")},
            "args": [],
            "kwargs": {},
        },
        "contract_sha256": binding["contract_sha256"],
    }


@pytest.mark.parametrize("with_qt", [False, True])
def test_final_union_workflows_pass_actual_plugin_admission_without_sdk(tmp_path, plugin, with_qt):
    built = policy.build_policy(
        complete_contract_runtime(), tmp_path, missing_consumers(), with_qt=with_qt
    )
    bindings = built["bindings"]
    required = {
        "workflow." + name
        for name in ("runtime_manifest", "scene_info", "list_patterns", "list_fabrics")
    }
    qt_reads = {
        "workflow." + name
        for name in ("qt_snapshot", "qt_animation_state", "qt_action_state", "qt_object_meta")
    }
    if with_qt:
        required.update(qt_reads)
        assert all(bindings[name]["effects"] == ["scene_read"] for name in qt_reads)
    else:
        assert qt_reads.isdisjoint(bindings)
    assert required <= bindings.keys(), built["inventory"]["unresolved"]
    for capability in required:
        binding = bindings[capability]
        assert (
            plugin._binding(request_for(capability, binding), bindings, "final-candidate")
            is binding
        )
    assert {binding["profile_id"] for binding in bindings.values()} == {"final-candidate"}
    for binding in bindings.values():
        assert binding["contract_sha256"] == digest(
            {k: v for k, v in binding.items() if k != "contract_sha256"}
        )


@pytest.mark.parametrize("foreign", ["final", "animation-final", "candidate"])
def test_actual_plugin_rejects_foreign_namespace_even_with_matching_hash(tmp_path, plugin, foreign):
    bindings = policy.build_policy(complete_contract_runtime(), tmp_path, missing_consumers())[
        "bindings"
    ]
    key = "workflow.scene_info"
    value = {**bindings[key], "profile_id": foreign}
    value["contract_sha256"] = digest({k: v for k, v in value.items() if k != "contract_sha256"})
    with pytest.raises(ValueError, match="CAPABILITY_NOT_APPROVED"):
        plugin._binding(request_for(key, value), {key: value}, "final-candidate")


def test_raw_builder_provenance_and_reviewed_merge_semantics_retained(tmp_path, plugin):
    from scripts import register_candidate as builders

    value = complete_contract_runtime()
    built = policy.build_policy(value, tmp_path, missing_consumers())
    rows = {row["id"]: row for row in built["inventory"]["rows"]}
    raw = builders.animation_bindings(value, profile_id="animation-final")
    assert rows["animation_bindings"]["profile_id"] == "animation-final"
    assert rows["animation_bindings"]["builder_bindings"] == raw
    base = builders.build_profile_bindings(
        loads(OFFICIAL_MANIFEST_PATH.read_bytes()), value, profile_id="final"
    )
    assert rows["build_profile_bindings"]["builder_bindings"] == base
    assert (
        builders.animation_bindings(value, profile_id="final-candidate") == {}
    )  # unchanged builder gate
    assert {b["profile_id"] for b in base.values()} == {"final"}
    for key in (
        "api.utility_api.GetStartAnimationFrame",
        "api.utility_api.GetEndAnimationFrame",
        "api.utility_api.GetCurrentAnimationFrame",
    ):
        merged = policy._merge_reviewed_frame_getter(
            key, rows["simulation_observation_bindings"]["builder_bindings"][key], raw[key]
        )
        compiled = built["bindings"][key]
        assert {
            k: v for k, v in compiled.items() if k not in {"profile_id", "contract_sha256"}
        } == {k: v for k, v in merged.items() if k not in {"profile_id", "contract_sha256"}}
        assert compiled["preconditions"] == ["scene_observed"]
        assert compiled["runtime_fingerprint"] == runtime_fingerprint(value)
        assert (
            plugin._binding(request_for(key, compiled), built["bindings"], "final-candidate")
            is compiled
        )
    key = "api.utility_api.SetStartAnimationFrame"
    compiled = built["bindings"][key]
    assert set(compiled) == set(raw[key])  # no provenance/unknown fields in runtime binding
    assert {k: v for k, v in compiled.items() if k not in {"profile_id", "contract_sha256"}} == {
        k: v for k, v in raw[key].items() if k not in {"profile_id", "contract_sha256"}
    }
    workflow = "workflow.scene_info"
    with pytest.raises(ValueError, match="CONTRACT_HASH_MISMATCH"):
        plugin._binding(request_for(workflow, base[workflow]), built["bindings"], "final-candidate")


def test_sealed_loader_never_normalizes_a_rehashed_foreign_namespace(sealed_policy, tmp_path):
    root, build = sealed_policy
    path = root / "bindings.json"
    original = path.read_bytes()
    admitted = policy.load_sealed_policy(root, build, runtime(), tmp_path / "private")
    assert path.read_bytes() == original
    assert admitted["bindings"] == json.loads(original)
    value = json.loads(original)
    key = next(iter(value))
    value[key]["profile_id"] = "animation-final"
    value[key]["contract_sha256"] = digest(
        {k: v for k, v in value[key].items() if k != "contract_sha256"}
    )
    path.write_text(json.dumps(value), encoding="utf-8")
    build["bindings_sha256"] = policy._hash(path)
    with pytest.raises(ValueError, match="SEALED_AUTHORITY_INPUT_SEMANTICS_CHANGED"):
        policy.load_sealed_policy(root, build, runtime(), tmp_path / "private")
    assert json.loads(path.read_text())[key]["profile_id"] == "animation-final"


def test_unsealed_final_builder_refuses_candidate_fallback_before_bundle_creation(
    tmp_path, monkeypatch
):
    from marvd_mcp import bundle

    monkeypatch.setattr(
        bundle, "_source_files", lambda *a, **k: pytest.fail("must refuse before bundle creation")
    )
    with pytest.raises(ValueError, match="FINAL_BINDING_PROFILE_MISMATCH:workflow.scene_info"):
        bundle.install_plugin_bundle(
            tmp_path / "bundles",
            sidecar_path=tmp_path / "bridge-v3.json",
            state_root=tmp_path / "state",
            artifact_roots=[tmp_path / "out"],
            secret_ref="file:unused",
            profile_id="final-candidate",
            profile_version=4,
            authority_root=tmp_path / "authority",
            native_bindings={"workflow.scene_info": {"profile_id": "candidate"}},
        )
    assert list(tmp_path.iterdir()) == []


def test_current_project_io_is_independent_of_readonly_and_checks_typed_load_options(tmp_path):
    from marvd_mcp.adapters.project import ZPRJ_FIELDS
    from marvd_mcp.contracts.builtins import PROJECT_IO_BUILD

    runtime_data = complete_contract_runtime()
    runtime_data["md_build"] = PROJECT_IO_BUILD
    signatures = {
        "GetPatternPieceName": "GetPatternPieceName(arg0: int) -> str",
        "GetFabricIndexForPattern": "GetFabricIndexForPattern(arg0: int) -> int",
        "ImportZprjW": "ImportZprjW(arg0: str, arg1: Marvelous::ImportZPRJOption) -> bool",
        "ExportZPrjW": "ExportZPrjW(arg0: str, arg1: bool) -> str",
    }
    for module in runtime_data["modules"].values():
        for row in module["functions"]:
            if row["name"] in signatures:
                row["signatures"] = [signatures[row["name"]]]
    fields = [
        dict(
            name=name,
            runtime_type=kind,
            default_observed=True,
            value=False if kind == "bool" else 0.0,
        )
        for name, kind in ZPRJ_FIELDS.items()
    ]
    runtime_data["option_types"] = [dict(name="ImportZPRJOption", error=None, fields=fields)]
    result = policy.build_policy(runtime_data, tmp_path, missing_consumers())
    save = result["bindings"]["api.export_api.ExportZPrjW"]
    assert save["signature"] == signatures["ExportZPrjW"]
    assert save["signature_adapter_id"] == "md2026.1.263.59265-cpython311-positional-v1"
    assert save["paths"] == [dict(position=0, name="arg0", direction="output")]
    assert result["bindings"]["api.import_api.ImportZprjW"]["option_fields"] == {
        "ImportZPRJOption": ZPRJ_FIELDS
    }
    assert "project_archive" in result["domain_profiles"]["export"]
    assert "api.pattern_api.SetPatternPieceName" not in result["bindings"]
    fields[0]["value"] = "incorrect"
    changed = policy.build_policy(runtime_data, tmp_path, missing_consumers())
    assert "api.pattern_api.GetPatternPieceName" in changed["bindings"]
    assert "workflow.save_project" not in changed["bindings"]
    assert any(
        r["reason_code"] == "PROJECT_LOAD_OPTION_SCHEMA_UNOBSERVED"
        for r in changed["inventory"]["unresolved"]
    )

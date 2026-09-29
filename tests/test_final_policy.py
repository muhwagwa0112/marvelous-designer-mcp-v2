"""Policy preparation and sealed installation integration; no native MD execution."""

import hashlib
import json
from pathlib import Path

import pytest

from scripts import prepare_final_policy as policy


def runtime():
    from marvd_mcp.animation_bindings import (
        CLOTH_POSITIONS,
        FRAME_SETTERS,
        GETTERS,
        LAYER_RANGE,
        RECORDING_CALLS,
    )
    from marvd_mcp.sewing_bindings import OVERLOADS, PATTERN_JSON_EXPORT

    return {
        "md_build": "2026.1.149.58486",
        "python_abi": "cpython-311",
        "plugin_hash": "a" * 64,
        "modules": {
            "utility_api": {
                "functions": [
                    {"name": name, "signatures": [signature]}
                    for name, signature in (
                        *GETTERS,
                        LAYER_RANGE,
                        *FRAME_SETTERS,
                        *RECORDING_CALLS,
                        CLOTH_POSITIONS,
                    )
                ]
            },
            "pattern_api": {
                "functions": [
                    {
                        "name": "AddSeamlinePairGroup",
                        "signatures": [
                            f"{index}. {signature}"
                            for index, (_, signature) in enumerate(OVERLOADS, 1)
                        ],
                    },
                    {"name": "ExportPatternJSON", "signatures": [PATTERN_JSON_EXPORT[1]]},
                ]
            },
        },
        "option_types": [],
    }


def missing_consumers():
    return {
        "consumers": {
            name: {"state": "missing", "reason_code": "CONSUMER_MISSING"}
            for name in ("blender", "openusd")
        },
        "missing": ["blender", "openusd"],
    }


def test_explicit_animation_and_sewing_builders_keep_scope(tmp_path):
    from marvd_mcp.evidence import PROFILE_CASES

    built = policy.build_policy(runtime(), tmp_path / "not-created", missing_consumers())
    assert not (tmp_path / "not-created").exists()
    bindings = built["bindings"]
    assert bindings["api.utility_api.SetStartAnimationFrame"]["profile_id"] == "final-candidate"
    assert "api.pattern_api.AddSeamlinePairGroup" in bindings
    inventory = built["inventory"]
    assert set(inventory["registered_profiles"]) == set(PROFILE_CASES)
    assert set(inventory["required_domains"]) == set(policy.DOMAINS)
    sewing = next(row for row in inventory["rows"] if row["id"] == "sewing_bindings")
    assert sewing["capabilities"] == ["pattern_sewing"] and sewing["status"] == "resolved"
    assert any(row["domain"] == "simulation" for row in inventory["unresolved"])
    assert built["domain_profiles"]["simulation"] == {}
    assert built["domain_profiles"]["animation"] == {}


def test_signature_mismatch_is_unresolved_not_fake_profile(tmp_path):
    observed = runtime()
    observed["modules"]["utility_api"]["functions"][0]["signatures"] = ["unexpected() -> bool"]
    built = policy.build_policy(observed, tmp_path, missing_consumers())
    row = next(row for row in built["inventory"]["rows"] if row["id"] == "animation_bindings")
    assert row["status"] == "unresolved" and "SIGNATURE_UNRESOLVED" in row["reason_code"]
    assert not any(key.startswith("api.utility_api.SetStartAnimation") for key in built["bindings"])


def test_prepare_generates_owned_files_and_real_bounded_consumer_metadata(tmp_path, monkeypatch):
    from scripts import register_candidate

    monkeypatch.setattr(
        register_candidate, "register", lambda *a: pytest.fail("registration forbidden")
    )
    monkeypatch.setattr(
        policy, "discover_fixture_assets", lambda: isolated_missing_assets(tmp_path)
    )
    source = tmp_path / "provided-runtime.json"
    original = json.dumps(runtime()).encode()
    source.write_bytes(original)
    result = policy.prepare_policy(source, tmp_path / "prepared")
    root = Path(result["output_root"])
    assert source.read_bytes() == original
    assert (root / "runtime.json").read_bytes() == original
    assert result["registration_performed"] is False and result["native_executed_now"] is False
    assert result["artifact_roots"] == [str(root / "fixture-authority/outputs")]
    assert (root / "fixture-authority/outputs/fixtures/motion.bvh").is_file()
    assert (root / "fixture-authority/outputs/fixtures/patterns.obj").is_file()
    for ref in result["external_inputs"]:
        data = (root / ref["path"]).read_bytes()
        assert ref["size"] == len(data) and ref["sha256"] == hashlib.sha256(data).hexdigest()
    consumers = json.loads(Path(result["paths"]["consumer_identities"]).read_text())
    for record in consumers["consumers"].values():
        if record["state"] == "found":
            assert record["version"] and record["exit_code"] == 0
            assert record["executable_sha256"] == policy._hash(record["executable"])
        else:
            assert record["reason_code"]
    with pytest.raises(FileExistsError):
        policy.prepare_policy(source, root)


@pytest.fixture
def sealed_policy(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "_consumers", missing_consumers)
    monkeypatch.setattr(
        policy, "discover_fixture_assets", lambda: isolated_missing_assets(tmp_path)
    )
    source = tmp_path / "runtime-source.json"
    source.write_text(json.dumps(runtime()))
    result = policy.prepare_policy(source, tmp_path / "execution-inputs")
    root = Path(result["output_root"])
    build = {
        "bindings_sha256": policy._hash(root / "bindings.json"),
        "domain_profiles_sha256": policy._hash(root / "domain-profiles.json"),
    }
    return root, build


def test_sealed_expanded_policy_is_preserved(sealed_policy, tmp_path):
    root, build = sealed_policy
    admitted = policy.load_sealed_policy(
        root,
        build,
        runtime(),
        tmp_path / "private",
        required_binding_ids=["api.utility_api.SetStartAnimationFrame"],
    )
    assert admitted["bindings"] == json.loads((root / "bindings.json").read_text())
    assert admitted["artifact_roots"] == [root / "fixture-authority/outputs"]
    assert set(admitted["domain_profiles"]) == set(policy.DOMAINS)


@pytest.mark.parametrize("tamper", ["bytes", "semantics", "private_overlap", "baseline"])
def test_sealed_policy_refuses_tamper_and_overlapping_roots(sealed_policy, tmp_path, tamper):
    root, build = sealed_policy
    required = []
    private = tmp_path / "private"
    if tamper in {"bytes", "semantics"}:
        path = root / "bindings.json"
        data = json.loads(path.read_text())
        data["invented.capability"] = {"effects": ["scene_write"]}
        path.write_text(json.dumps(data))
        if tamper == "semantics":
            build["bindings_sha256"] = policy._hash(path)
    elif tamper == "private_overlap":
        private = root / "fixture-authority/outputs/deployment"
    else:
        required = ["missing.required.binding"]
    with pytest.raises(ValueError):
        policy.load_sealed_policy(root, build, runtime(), private, required_binding_ids=required)


_discover_assets = policy.discover_fixture_assets


def isolated_missing_assets(root):
    return _discover_assets(
        repo=root / "empty-repo", md_executables=[], public_documents=root / "public"
    )


@pytest.fixture
def asset_tree(tmp_path, monkeypatch):
    exe = tmp_path / "Program Files/Marvelous Designer Personal/MarvelousDesigner_Personal.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"synthetic-executable-metadata-only")
    preset = exe.parent / "Preset/Fold3D/folding fabric.zfab"
    preset.parent.mkdir(parents=True)
    preset.write_bytes(b"fabric-a")
    repo = tmp_path / "approved-repo"
    library = repo / "artifacts/host-fixtures/checkpoint-fabrics"
    for name, content in (("01-duplicate", b"fabric-a"), ("02", b"fabric-b"), ("03", b"fabric-c")):
        source = library / name / "0.zfab"
        source.parent.mkdir(parents=True)
        source.write_bytes(content)
    public = tmp_path / "Public Documents"
    avatar = public / policy.BUILTIN_AVATARS[0]
    avatar.parent.mkdir(parents=True)
    avatar.write_bytes(b"synthetic-built-in-avatar")
    (avatar.parent / "user-avatar.avt").write_bytes(b"not-allowlisted")
    # Final preparation selects a pinned rich capture; generic legacy discovery stays unchanged.
    rich = library / 'rich/1.zfab'
    rich.parent.mkdir()
    rich.write_bytes(b'fabric-rich')
    properties = {'rollWidth': 44.0, 'styleChipList': [{'materialFront': {'roughness': 0.5}}]}
    capture = rich.parent / 'capture.json'
    capture.write_text(
        json.dumps(
            {
                'complete': True,
                'entries': [
                    {
                        'index': 1,
                        'name': 'Fusible (Common)',
                        'path': str(rich),
                        'sha256': policy._hash(rich),
                        'information': properties,
                        'properties': properties,
                    }
                ],
            }
        )
    )
    selection = {
        'schema_version': 1,
        'kind': 'historical_expected_inputs_not_native_evidence',
        'asset_root_id': 'approved-checkpoint-fabrics',
        'first': {
            'path': 'rich/1.zfab',
            'sha256': policy._hash(rich),
            'name': 'Fusible (Common)',
            'capture_path': 'rich/capture.json',
            'capture_sha256': policy._hash(capture),
            'capture_index': 1,
        },
        'remaining': [
            {'path': name + '/0.zfab', 'sha256': policy._hash(library / name / '0.zfab')}
            for name in ('02', '03')
        ],
    }
    monkeypatch.setattr(
        'marvd_mcp.qualification.fabric_inputs.selection_manifest', lambda: selection
    )
    return repo, exe, public


def test_asset_discovery_selects_distinct_sources_and_builtin_allowlist(asset_tree):
    repo, exe, public = asset_tree
    result = policy.discover_fixture_assets(
        repo=repo, md_executables=[exe], public_documents=public
    )
    fabrics = result["fabric_assets"]
    assert fabrics["status"] == "resolved" and fabrics["distinct_count"] == 3
    assert len({entry["sha256"] for entry in fabrics["entries"]}) == 3
    assert any(row["status"] == "duplicate_content" for row in result["observations"])
    assert result["avatar_asset"]["path"].endswith("FV2.1_Mia.avt")
    assert result["avatar_asset"]["expected_source"] == "installed_md_builtin_avatar_allowlist"
    roots = {root["id"]: Path(root["path"]) for root in result["asset_roots"]}
    for ref in result["asset_dependencies"]:
        assert policy._hash(roots[ref["asset_root_id"]] / ref["path"]) == ref["sha256"]


def test_asset_discovery_absence_and_duplicates_remain_unresolved(asset_tree):
    repo, exe, public = asset_tree
    for path in (repo / "artifacts/host-fixtures/checkpoint-fabrics").glob("*/0.zfab"):
        path.write_bytes(b"fabric-a")
    (public / policy.BUILTIN_AVATARS[0]).unlink()
    result = policy.discover_fixture_assets(
        repo=repo, md_executables=[exe], public_documents=public
    )
    assert result["fabric_assets"]["distinct_count"] == 1
    assert result["fabric_assets"]["status"] == "unresolved"
    assert result["avatar_asset"]["reason_code"] == "BUILTIN_AVATAR_NOT_FOUND"
    assert not any("user-avatar.avt" in row["path"] for row in result["observations"])


def test_prepare_asset_copies_and_inventory_are_hash_bound(asset_tree, tmp_path, monkeypatch):
    repo, exe, public = asset_tree
    discovery = policy.discover_fixture_assets(
        repo=repo, md_executables=[exe], public_documents=public
    )
    monkeypatch.setattr(policy, "discover_fixture_assets", lambda: discovery)
    monkeypatch.setattr(policy, "_consumers", missing_consumers)
    source = tmp_path / "runtime.json"
    source.write_text(json.dumps(runtime()))
    result = policy.prepare_policy(source, tmp_path / "prepared-assets")
    root = Path(result["output_root"])
    declaration = json.loads(Path(result["paths"]["fixture_declaration"]).read_text())
    for entry in [*declaration["fabric_assets"]["entries"], declaration["avatar_asset"]]:
        assert Path(entry["path"]).is_relative_to(root / "fixture-authority/outputs")
        assert Path(entry["source_path"]).read_bytes() == Path(entry["path"]).read_bytes()
        assert policy._hash(entry["path"]) == entry["sha256"]
        assert any(ref["sha256"] == entry["sha256"] for ref in result["external_inputs"])
    assert not any(
        row["id"] in {"owned_fabric_assets", "owned_avatar_asset"} for row in result["unresolved"]
    )
    build = {
        "bindings_sha256": policy._hash(root / "bindings.json"),
        "domain_profiles_sha256": policy._hash(root / "domain-profiles.json"),
    }
    policy.load_sealed_policy(root, build, runtime(), tmp_path / "private")
    Path(declaration["avatar_asset"]["path"]).write_bytes(b"tampered-copy")
    with pytest.raises(ValueError, match="SEALED_FIXTURE_ASSET_CHANGED"):
        policy.load_sealed_policy(root, build, runtime(), tmp_path / "private")


def test_context_envelope_signature_excludes_outer_metadata_and_secret(tmp_path):
    from uuid import uuid4

    from marvd_mcp.qualification.native_evidence import NativeValidationContext
    from marvd_mcp.shared.codec import verify
    from marvd_mcp.shared.protocol import InstanceIdentity
    from scripts import run_native_host_cases as driver

    secret = b"isolated-context-signing-test-secret"
    instance = InstanceIdentity(1234, "2026-09-26T00:00:00+00:00", "a" * 64, str(uuid4()))
    context = NativeValidationContext(
        "context-test",
        "candidate",
        "b" * 40,
        "runtime",
        instance,
        "authority",
        secret,
        "c" * 64,
        "d" * 64,
        {"RW-051": ("e" * 64,)},
        {"RW-051": {"job_id": "actual-job"}},
    )
    driver.configure(driver.DriverConfig(policy.REPO, tmp_path, context.run_id))
    ref, path = driver._write_validation_context(context)
    raw = path.read_bytes()
    record = json.loads(raw)
    assert ref["sha256"] == hashlib.sha256(raw).hexdigest() and ref["size"] == len(raw)
    assert (driver.NATIVE_ROOT / ref["path"]) == path
    assert secret not in raw and "secret" not in record["context_envelope"]["context"]
    assert record["context_envelope"]["context"]["case_expectations"] == {
        "RW-051": {"job_id": "actual-job"}
    }
    record["status"] = "outer-metadata-changed"
    assert verify(record["context_envelope"], secret)
    record["context_envelope"]["context"]["candidate_id"] = "tampered"
    assert not verify(record["context_envelope"], secret)


def test_advanced_family_attempts_preserve_supported_profiles_and_fail_independently(tmp_path):
    from marvd_mcp.advanced_primitive_profiles import FAMILIES

    observed = runtime()
    for family in FAMILIES.values():
        for capability, (types, returns, _) in family.items():
            module, function = capability.split(".")
            observed["modules"].setdefault(module, {"functions": []})["functions"].append(
                {
                    "name": function,
                    "signatures": [
                        function
                        + "("
                        + ", ".join(f"arg{i}: {kind}" for i, kind in enumerate(types))
                        + ") -> "
                        + returns
                    ],
                }
            )
    # One unsupported ABI must not erase the other required families or existing UI profiles.
    next(
        row for row in observed["modules"]["import_api"]["functions"] if row["name"] == "ImportTrim"
    )["signatures"] = ["ImportTrim(arg0: str, arg1: int) -> None"]
    compiled = policy.build_policy(observed, tmp_path, missing_consumers())
    rows = {row["id"]: row for row in compiled["inventory"]["rows"]}
    assert rows["advanced_primitive_bindings.graphic"]["status"] == "resolved"
    assert rows["advanced_primitive_bindings.stitch"]["status"] == "resolved"
    assert rows["advanced_primitive_bindings.trim"]["status"] == "unresolved"
    assert rows["advanced_primitive_bindings.trim"]["required"] is True
    assert "RUNTIME_SIGNATURE_CHANGED" in rows["advanced_primitive_bindings.trim"]["reason_code"]
    assert "api.utility_api.AddGraphicStyleToPattern" in compiled["bindings"]
    assert "api.pattern_api.AddSegmentTopstitch" in compiled["bindings"]
    assert "api.utility_api.SetStartAnimationFrame" in compiled["bindings"]
    assert set(compiled["domain_profiles"]["advanced"]) == {
        "animation_editor_open",
        "animation_record_on",
        "animation_record_off",
    }


def test_advanced_owned_assets_are_sealed_external_inputs(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "_consumers", missing_consumers)
    monkeypatch.setattr(
        policy, "discover_fixture_assets", lambda: isolated_missing_assets(tmp_path)
    )
    source = tmp_path / "runtime.json"
    source.write_text(json.dumps(runtime()))
    result = policy.prepare_policy(source, tmp_path / "prepared-advanced")
    root = Path(result["output_root"])
    declaration = json.loads(Path(result["paths"]["fixture_declaration"]).read_bytes())
    assets = declaration["advanced_assets"]
    assert set(assets) == {"graphic", "trim"}
    for asset in assets.values():
        path = Path(asset["path"])
        assert path.is_relative_to(root / "fixture-authority/outputs/fixtures/advanced-primitives")
        assert asset["native_verified"] is False and policy._hash(path) == asset["sha256"]
        assert any(
            ref["path"] == path.relative_to(root).as_posix() and ref["sha256"] == asset["sha256"]
            for ref in result["external_inputs"]
        )
    build = {
        "bindings_sha256": policy._hash(root / "bindings.json"),
        "domain_profiles_sha256": policy._hash(root / "domain-profiles.json"),
    }
    policy.load_sealed_policy(root, build, runtime(), tmp_path / "private")
    Path(assets["graphic"]["path"]).write_bytes(b"changed-png")
    with pytest.raises(ValueError, match="SEALED_ADVANCED_ASSET_CHANGED"):
        policy.load_sealed_policy(root, build, runtime(), tmp_path / "private")


def test_captured_routes_become_advanced_profiles_and_document_only_routes_stay_unresolved(
    tmp_path,
):
    from tests.test_reviewed_route import capture

    captures = {
        "routes": [
            capture(),
            capture(profile="native_retopology", kind="retopology", output_extension=".obj"),
        ]
    }
    built = policy.build_policy(
        runtime(), tmp_path, missing_consumers(), {"route_captures": captures}
    )
    assert (
        built["domain_profiles"]["advanced"]["animation_cache_export_abc"]["contract"]["ui_action"]
        == "reviewed_route"
    )
    rows = {
        row["id"]: row
        for row in built["inventory"]["rows"]
        if row["id"].startswith("reviewed_route.")
    }
    assert rows["reviewed_route.animation_cache_export_abc"]["status"] == "resolved"
    assert (
        rows["reviewed_route.native_retopology"]["reason_code"]
        == "ROUTE_SEMANTIC_OBSERVER_UNAVAILABLE"
    )
    invalid = policy.build_policy(
        runtime(),
        tmp_path,
        missing_consumers(),
        {"route_captures": {"routes": [capture(captured={})]}},
    )
    assert any(
        row["id"] == "reviewed_route.captures" and "PROVENANCE" in row["reason_code"]
        for row in invalid["inventory"]["rows"]
    )

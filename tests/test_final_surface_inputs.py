"""F09 input assembly from immutable receipts and owned byte fixtures; no native run."""

import hashlib
import json
from pathlib import Path

import pytest


@pytest.fixture
def sealed_driver(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import native_surface_inputs
    from native_driver_support import write_attempt

    sealed = tmp_path / "sealed"
    driver = tmp_path / "runs/run-1"
    authority = tmp_path / "authority"

    def put(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def asset(path, raw):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return {"path": str(path), "sha256": hashlib.sha256(raw).hexdigest()}

    native = asset(tmp_path / "owned/fixture.zprj", b"synthetic-native-fixture")
    deploy = put(tmp_path / "deployment.json", {"synthetic": "candidate"})
    runtime = put(
        sealed / "NATIVE_RUNTIME_MANIFEST.json",
        {
            "candidate_id": "candidate",
            "deployment": {"sha256": hashlib.sha256(deploy.read_bytes()).hexdigest()},
        },
    )
    launch = put(tmp_path / "launch.json", {"candidate_id": "candidate", "pid": 123})
    put(authority / "installation_policy.json", {"policy_id": "owned-policy"})
    put(
        authority / "fixtures/owned/manifest.json",
        {
            "canonical_path": native["path"],
            "sha256": native["sha256"],
            "staging_root": str(tmp_path / "owned"),
        },
    )
    put(sealed / "SOURCE_MANIFEST.json", {"files": []})
    put(sealed / "EXECUTION_INPUT_MANIFEST.json", {"files": []})
    for stage, payload in (
        ("install", {"authority_root": str(authority), "deployment_path": str(deploy)}),
        (
            "launch",
            {
                "status": "owned",
                "candidate_id": "candidate",
                "pid": 123,
                "launch_receipt_path": str(launch),
            },
        ),
        (
            "fixture",
            {
                "status": "completed",
                "request": {"payload": {"fixture_ref": "owned"}},
                "fixture": {"artifact": native},
            },
        ),
    ):
        write_attempt(driver, "run-1", stage, payload)
    root = sealed / "execution-inputs"
    fabrics = [asset(root / f"outputs/fabric-{i}.zfab", str(i).encode()) for i in range(3)]
    avatar = asset(root / "outputs/avatar.avt", b"synthetic-avatar")
    motion = asset(root / "outputs/motion.bvh", b"synthetic-motion")
    declaration = {
        "profile": {
            "native_unit": "mm",
            "patterns": [
                {"id": name, "name": name, "width_mm": 100, "height_mm": 150, "fabric_index": i}
                for i, name in enumerate(("front", "back"))
            ],
        },
        "fabric_assets": {"entries": fabrics},
        "avatar_asset": {"status": "resolved", **avatar},
        "generated_fixture_manifest": {"files": {"motion.bvh": motion["sha256"]}},
        "motion_path": motion["path"],
    }
    declaration_path = put(root / "fixture-declaration.json", declaration)
    put(
        root / "bindings.json",
        {
            "api.utility_api.Simulate": {
                "postcondition_adapter": "fixed_steps_completed",
                "max_call_steps": 16,
            }
        },
    )
    put(
        root / "domain-profiles.json",
        {
            "recipe": {"outline_recipe": {}},
            "export": {"obj_export": {}, "project_archive": {}},
            "advanced": {},
            "simulation": {},
            "animation": {},
        },
    )
    return native_surface_inputs, sealed, driver, runtime, declaration_path, put


def test_f09_builds_inputs_without_caller_authored_profiles(sealed_driver):
    module, sealed, driver, runtime, _, _ = sealed_driver
    result = module.inputs_from_native_run(Path.cwd(), sealed, driver, runtime)
    assert (
        result["execution_policy_id"] == "owned-policy" and result["owned_fixture_ref"] == "owned"
    )
    assert result["pid"] == 123 and len(result["owned_assets"]["fabrics"]) == 3
    assert result["profiles"]["arrangement"]["profile_id"] == "final.arrangement"
    assert result["profiles"]["simulation"]["profile_id"] == "final.simulation"
    assert "surface_proof" not in result and Path(result["report_paths"]["inputs"]).is_file()
    from marvd_mcp.domain_services import parse_recipe

    assert len(parse_recipe(result["profiles"]["sewing"]["payload"]["recipe"]).seams) == 1
    assert any(r["scenario"] == "animation" for r in result["unresolved_scenarios"])


def test_missing_avatar_is_unresolved_not_invented_or_optional(sealed_driver):
    module, sealed, driver, runtime, path, put = sealed_driver
    declaration = json.loads(path.read_text())
    declaration["avatar_asset"] = {
        "status": "unresolved",
        "reason_code": "BUILTIN_AVATAR_NOT_FOUND",
    }
    put(path, declaration)
    result = module.inputs_from_native_run(Path.cwd(), sealed, driver, runtime)
    assert "avatar" not in result["owned_assets"] and "arrangement" not in result["profiles"]
    assert "sewing" in result["profiles"]
    assert all(r["required"] is True for r in result["unresolved_scenarios"])


def test_declared_asset_drift_refused(sealed_driver):
    module, sealed, driver, runtime, path, _ = sealed_driver
    declaration = json.loads(path.read_text())
    Path(declaration["fabric_assets"]["entries"][0]["path"]).write_bytes(b"changed")
    with pytest.raises(ValueError, match="ASSET_CHANGED"):
        module.inputs_from_native_run(Path.cwd(), sealed, driver, runtime)

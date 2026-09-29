"""Prepared/sealed fixtures through real broker policy APIs; never MD or live state."""

import json
import uuid
from copy import deepcopy
from pathlib import Path

import pytest
import test_final_policy
from test_final_policy import runtime

from marvd_mcp.qualification.fixture_layout import final_fixture_layout, verify_source_files
from marvd_mcp.qualification.fixtures import generate_owned_fixture_set
from marvd_mcp.workorder.policy import (
    PACKAGE_ID,
    PolicyDenied,
    load_fixture_manifest,
    load_installation_policy,
    record_owned_fixture,
    resolve_execution_policy,
    revalidate_policy_grant,
)
from scripts import prepare_final_policy as policy

# Shared pytest fixtures, registered in this module under their own names.
sealed_policy = test_final_policy.sealed_policy


@pytest.fixture
def owned(sealed_policy, tmp_path):
    inputs, build = sealed_policy
    admitted = policy.load_sealed_policy(inputs, build, runtime(), tmp_path / "private")
    layout = admitted["fixture_layout"]
    authority, staging = Path(layout["authority_root"]), Path(layout["staging_root"])
    generate_owned_fixture_set(staging)
    verify_source_files(staging, admitted["fixture_source_files"])
    manifest = {
        "work_order_id": PACKAGE_ID,
        "owner": "cdwo",
        "staging_root": str(staging),
        "canonical_path": str(staging / "patterns.obj"),
        "sha256": admitted["fixture_source_files"]["patterns.obj"],
        "files": admitted["fixture_source_files"],
    }
    record_owned_fixture(authority, layout["fixture_ref"], manifest)
    request = {
        "owned_fixture_ref": layout["fixture_ref"],
        "execution_policy_id": load_installation_policy(authority)["policy_id"],
        "document_session_ref": str(uuid.uuid4()) + ":0",
        "output_path": str(staging / "future.zprj"),
    }
    return inputs, build, admitted, authority, staging, manifest, request


def resolve(authority, request):
    return resolve_execution_policy(
        job_kind="qualification.fixture",
        request=request,
        installation_policy=load_installation_policy(authority),
        fixture_manifest=load_fixture_manifest(authority, request["owned_fixture_ref"]),
    )


def test_sealed_layout_real_registration_future_resolution_and_claim(owned):
    inputs, _, admitted, authority, staging, manifest, request = owned
    assert authority == inputs / "fixture-authority"
    assert staging.is_relative_to(authority)
    assert admitted["artifact_roots"] == [authority / "outputs"]
    registered = authority / "fixtures" / "cdwo-source" / "manifest.json"
    assert registered.is_file() and not registered.is_relative_to(authority / "outputs")
    grant = resolve(authority, request)
    result = revalidate_policy_grant(
        grant.as_dict(), root=authority, observed_session_ref=request["document_session_ref"]
    )
    assert result["source"]["status"] == "resolved" and result["session_confirmed"]
    assert result["allowed_output_roots"] == [str(staging)]
    assert not any(authority.is_relative_to(Path(root)) for root in result["allowed_output_roots"])


@pytest.mark.parametrize(
    "destination", ["private", "user-documents", "foreign-task", "sibling-prefix"]
)
def test_registration_does_not_admit_any_external_root(owned, tmp_path, destination):
    _, _, _, authority, staging, manifest, _ = owned
    other = (
        Path(str(authority) + "-other")
        if destination == "sibling-prefix"
        else tmp_path / destination
    )
    forged = {**manifest, "staging_root": str(other), "canonical_path": str(other / "patterns.obj")}
    with pytest.raises(ValueError, match="FIXTURE_STAGING_ESCAPES_ROOT"):
        record_owned_fixture(authority, "forged", forged)
    assert load_fixture_manifest(authority, "forged") is None


@pytest.mark.parametrize(
    "name", ["jobs.sqlite3", "secret.bin", "installation_policy.json", "other.zprj"]
)
def test_outputs_cannot_reach_broker_metadata_or_parent(owned, name):
    _, _, _, authority, _, _, request = owned
    with pytest.raises(PolicyDenied, match="OUTPUT_PATH_PROTECTED|OUTPUT_ROOT_NOT_ALLOWED"):
        resolve(authority, {**request, "output_path": str(authority / name)})


@pytest.mark.parametrize("field", ["staging_root", "canonical_path", "sha256"])
def test_forged_registered_manifest_is_rejected(owned, tmp_path, field):
    _, _, _, authority, _, manifest, request = owned
    path = authority / "fixtures/cdwo-source/manifest.json"
    modified = {
        **manifest,
        field: "0" * 64 if field == "sha256" else str(tmp_path / "user-documents"),
    }
    path.write_text(json.dumps(modified))
    with pytest.raises(PolicyDenied, match="FIXTURE_MANIFEST_MISMATCH"):
        resolve(authority, request)


def test_tampered_source_fails_future_resolve_and_claim(owned):
    _, _, _, authority, staging, _, request = owned
    grant = resolve(authority, request)
    (staging / "patterns.obj").write_bytes(b"changed")
    with pytest.raises(PolicyDenied, match="FIXTURE_SOURCE_REJECTED"):
        resolve(authority, request)
    with pytest.raises(PolicyDenied, match="FIXTURE_SOURCE_REJECTED"):
        revalidate_policy_grant(grant.as_dict(), root=authority)


def test_client_cannot_claim_external_authority_or_staging(owned, tmp_path):
    _, _, _, authority, _, _, request = owned
    for field in ("authority_root", "staging_root", "allowed_output_roots"):
        with pytest.raises(PolicyDenied, match="REQUEST_FIELD_UNEXPECTED"):
            resolve(authority, {**request, field: str(tmp_path / "user-documents")})


@pytest.mark.parametrize(
    "change", ["foreign-root", "widen-output", "staging-escape", "hash", "bytes", "private-overlap"]
)
def test_sealed_layout_and_generator_bytes_cannot_be_retargeted(sealed_policy, tmp_path, change):
    root, build = sealed_policy
    path = root / "fixture-declaration.json"
    declaration = json.loads(path.read_text())
    layout = declaration["fixture_layout"]
    private = tmp_path / "private"
    if change == "foreign-root":
        declaration["fixture_layout"] = final_fixture_layout(tmp_path / "user-documents")
        declaration["artifact_roots"] = [declaration["fixture_layout"]["artifact_root"]]
    elif change == "widen-output":
        declaration["artifact_roots"] = [layout["authority_root"]]
    elif change == "staging-escape":
        layout["staging_root"] = str(tmp_path / "private")
    elif change == "hash":
        declaration["generated_fixture_manifest"]["files"]["patterns.obj"] = "0" * 64
    elif change == "bytes":
        (Path(declaration["fixture_root"]) / "patterns.obj").write_bytes(b"changed")
    else:
        private = Path(layout["authority_root"]) / "state"
    path.write_text(json.dumps(declaration))
    with pytest.raises(
        ValueError, match="LAYOUT_MISMATCH|HASH_MISMATCH|SOURCE_CHANGED|PRIVATE_ROOT_OVERLAP"
    ):
        policy.load_sealed_policy(root, build, runtime(), private)


def test_driver_prepare_uses_admitted_layout_and_real_broker_registration(
    sealed_policy, tmp_path, monkeypatch
):
    from test_final_native_driver import load_driver

    root, build = sealed_policy
    admitted = policy.load_sealed_policy(root, build, runtime(), tmp_path / "private")
    driver = load_driver()
    installation = {
        "authority_root": admitted["fixture_layout"]["authority_root"],
        "artifact_roots": list(map(str, admitted["artifact_roots"])),
        "fixture_layout": admitted["fixture_layout"],
        "fixture_source_files": admitted["fixture_source_files"],
    }
    monkeypatch.setattr(driver, "_install", lambda: deepcopy(installation))
    monkeypatch.setattr(driver, "_fabric_assets", lambda: [])
    monkeypatch.setattr(driver, "NATIVE_ROOT", tmp_path)
    monkeypatch.setattr(driver, "write_receipt", lambda *a, **k: None)
    result = driver.stage_prepare()
    authority = Path(installation["authority_root"])
    assert result["staging_root"] == admitted["fixture_layout"]["staging_root"]
    assert (
        load_fixture_manifest(authority, "cdwo-source")["files"] == admitted["fixture_source_files"]
    )
    request = {
        "owned_fixture_ref": "cdwo-source",
        "execution_policy_id": result["policy_id"],
        "output_path": str(Path(result["staging_root"]) / "next.zprj"),
    }
    assert resolve(authority, request).mutation
    installation["fixture_layout"]["staging_root"] = str(tmp_path / "user-documents")
    with pytest.raises(ValueError, match="FINAL_FIXTURE_LAYOUT_MISMATCH"):
        driver._staging_root()

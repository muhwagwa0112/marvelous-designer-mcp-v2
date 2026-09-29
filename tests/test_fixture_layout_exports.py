"""Pinned export selection and independent artifact-only layouts; no installation or MD."""

import json
import zipfile
from pathlib import Path

import pytest

from marvd_mcp.qualification.evidence_export import context_input_closure, export_evidence
from marvd_mcp.qualification.fixture_layout import (
    artifact_only_install_layout,
    final_fixture_layout,
    provision_fixture_authority,
)
from marvd_mcp.qualification.source_identity import content_digest, file_reference
from scripts.closeout_sealed_inputs import (
    declared_fixture_authority,
    require_public_fixture_sources,
    sealed_input_sources,
)


def seal(root, names):
    refs = [file_reference(root / name, root) for name in names]
    (root / "EXECUTION_INPUT_MANIFEST.json").write_text(
        json.dumps({"files": refs, "content_sha256": content_digest(refs)})
    )


@pytest.fixture
def sealed(tmp_path):
    root = tmp_path / "run"
    layout = final_fixture_layout(root / "execution-inputs")
    rows = {
        "execution-inputs/bindings.json": b'{"binding":"unchanged"}',
        "execution-inputs/fixture-declaration.json": json.dumps(
            {"fixture_layout": layout}
        ).encode(),
        "execution-inputs/fixture-authority/outputs/fixtures/patterns.obj": b"pinned OBJ bytes",
        "execution-inputs/fixture-authority/outputs/fixtures/assets/a.zfab": b"pinned asset bytes",
        "surface-inventory/SURFACE_MATRIX.json": b'{"rows":[]}',
    }
    for name, raw in rows.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    seal(root, rows)
    return root, rows, Path(layout["authority_root"])


def test_both_export_consumers_use_exact_seal_selection():
    from scripts import closeout_history, closeout_package

    assert closeout_package.sealed_input_sources is sealed_input_sources
    assert closeout_history.sealed_input_sources is sealed_input_sources


def test_live_controls_never_enter_selected_inputs_or_public_zip(sealed, tmp_path):
    root, rows, authority = sealed
    controls = [
        "jobs.sqlite3",
        "secret.bin",
        "broker.json",
        "auth/nonce.json",
        "installation_policy.json",
        "fixtures/cdwo-source/manifest.json",
        "outputs/fixtures/cdwo-source/staging/fixture-manifest.json",
    ]
    for name in controls:
        path = authority / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"DO_NOT_EXPORT_RUNTIME_CONTROL")
    selected = sealed_input_sources(root)
    assert set(selected) == set(rows)
    assert declared_fixture_authority(root) == authority
    require_public_fixture_sources(selected)
    destination = tmp_path / "public"
    export_evidence(
        sources=selected,
        dependencies={},
        destination=destination,
        run_id="offline",
        candidate_id="offline",
    )
    for name, original in rows.items():
        assert (destination / name).read_bytes() == original
        assert (root / name).read_bytes() == original
    archive_path = tmp_path / "public.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        for path in destination.rglob("*"):
            if path.is_file():
                archive.write(path, path.relative_to(destination).as_posix())
    with zipfile.ZipFile(archive_path) as archive:
        assert all(
            b"DO_NOT_EXPORT_RUNTIME_CONTROL" not in archive.read(name)
            for name in archive.namelist()
        )


@pytest.mark.parametrize("mutation", ["bytes", "missing", "manifest-digest"])
def test_pinned_input_failure_is_explicit_not_ignored(sealed, mutation):
    root, rows, _ = sealed
    path = root / "execution-inputs/bindings.json"
    if mutation == "bytes":
        path.write_bytes(b"changed")
    elif mutation == "missing":
        path.unlink()
    else:
        path = root / "EXECUTION_INPUT_MANIFEST.json"
        record = json.loads(path.read_text())
        record["content_sha256"] = "0" * 64
        path.write_text(json.dumps(record))
    with pytest.raises((ValueError, FileNotFoundError)):
        sealed_input_sources(root)


@pytest.mark.parametrize(
    "name",
    [
        "jobs.sqlite3",
        "auth/nonce.json",
        "fixtures/ref/manifest.json",
        "outputs/fixtures/cdwo-source/staging/fixture-manifest.json",
    ],
)
def test_even_explicit_control_file_refs_cannot_be_sealed(sealed, name):
    root, rows, authority = sealed
    path = authority / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"control")
    seal(root, [*rows, path.relative_to(root).as_posix()])
    with pytest.raises(ValueError, match="MUTABLE_FIXTURE_AUTHORITY_CANNOT_BE_SEALED"):
        sealed_input_sources(root)


def test_explicit_public_native_artifact_closure_survives_but_control_ref_refuses(sealed):
    root, _, authority = sealed
    artifact = authority / "outputs/fixtures/cdwo-source/staging/result.obj"
    artifact.parent.mkdir(parents=True)
    artifact.write_bytes(b"declared artifact")

    def closure(path):
        ref = file_reference(path, root)
        ref["path"] = str(path)
        return context_input_closure(
            {
                "context_envelope": {
                    "context": {
                        "case_expectations": {
                            "offline-test-only": {"producer_inputs": {"artifact": ref}}
                        }
                    }
                }
            },
            allowed_root=root,
        )[0]

    sources = closure(artifact)
    assert artifact in sources.values()
    require_public_fixture_sources(sources)
    control = authority / "broker.json"
    control.write_bytes(b'{}')
    with pytest.raises(ValueError, match="PRIVATE_FIXTURE_AUTHORITY_EXPORT_REFUSED"):
        require_public_fixture_sources(closure(control))


def test_declared_authority_cannot_point_at_foreign_directory(sealed, tmp_path):
    root, rows, _ = sealed
    path = root / "execution-inputs/fixture-declaration.json"
    value = json.loads(path.read_text())
    value["fixture_layout"]["authority_root"] = str(tmp_path)
    path.write_text(json.dumps(value))
    seal(root, rows)
    with pytest.raises(ValueError, match="DECLARED_FIXTURE_AUTHORITY_MISMATCH"):
        declared_fixture_authority(root)


def test_clean_relocated_and_delivered_layouts_never_share_mutable_roots(tmp_path):
    layouts = [
        artifact_only_install_layout(tmp_path / name)
        for name in ("clean", "relocated path", "delivered")
    ]
    assert len({row["authority_root"] for row in layouts}) == 3
    assert len({row["artifact_root"] for row in layouts}) == 3
    for layout in layouts:
        assert Path(layout["artifact_root"]).parent == Path(layout["authority_root"])
        assert layout["native_job_compatible"] is False
        assert layout["native_job_reason"] == "FRESH_NATIVE_POLICY_SEAL_AND_QUALIFICATION_REQUIRED"
    assert not list(tmp_path.iterdir())  # helper is pure; no installation performed


def test_explicit_authority_acl_requires_readback_and_rejects_active_root(tmp_path, monkeypatch):
    import marvd_mcp.install_v3 as installer

    layout = artifact_only_install_layout(tmp_path / "fresh")
    calls = []
    monkeypatch.setattr(installer, "_protect_state", lambda path: calls.append(path) or False)
    with pytest.raises(ValueError, match="FIXTURE_AUTHORITY_ACL_NOT_CONFIRMED"):
        provision_fixture_authority(layout)
    authority = Path(layout["authority_root"])
    assert calls == [authority]
    (authority / "jobs.sqlite3").write_bytes(b"existing broker")
    with pytest.raises(ValueError, match="FIXTURE_AUTHORITY_ALREADY_ACTIVE"):
        provision_fixture_authority(layout)
    assert calls == [authority]  # never changes an active broker's ACL

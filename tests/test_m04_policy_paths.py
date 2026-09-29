"""M04 acceptance cases RW-029..RW-034: effective fixture and authority path checks (D13 / 04.4).

Every case runs the real policy code against real files in a temporary broker root: the sibling of
an allowed root, an escaping fixture ref, changed fixture bytes under an unchanged manifest, an
empty manifest, an empty allow-list and a protected output target. Nothing here is a stub: the
refusals are the resolver's own reason codes and the bytes on disk are measured before and after.
"""

import hashlib
import json
import os
from pathlib import Path

import pytest

from marvd_mcp.broker.ownership import validate_policy_grant
from marvd_mcp.policy.fixture_refs import (
    manifest_digest,
    verify_fixture_files,
    verify_fixture_source,
)
from marvd_mcp.policy.paths import containment_state, is_within
from marvd_mcp.workorder.policy import (
    JOB_KINDS,
    PolicyDenied,
    document_session_ref,
    load_fixture_manifest,
    load_installation_policy,
    record_owned_fixture,
    resolve_execution_policy,
    revalidate_policy_grant,
)

PACKAGE = "MD-MCP-CDWO-20260922-r1"
DOCUMENT_ID = "6b3f0b4a-2f7c-4c9e-9a1d-1f0b6f7a2d31"
SESSION_REF = document_session_ref(DOCUMENT_ID, 3)


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def tree_state(root: Path) -> dict[str, str]:
    """Every file digest and directory name under root: the measured '0 modifications' baseline."""
    state = {}
    for path in sorted(Path(root).rglob("*")):
        relative = str(path.relative_to(root))
        state[relative + ("/" if path.is_dir() else "")] = (
            "dir" if path.is_dir() else sha256_bytes(path.read_bytes())
        )
    return state


def owned_fixture(
    root: Path,
    *,
    ref: str = "cdwo-fixture",
    payload: bytes = b"fixture-payload",
    files: dict[str, str] | None = None,
) -> tuple[str, dict, Path]:
    """Record one owned fixture the way the broker does: real file, real digest, real manifest."""
    staging = Path(root) / "fixtures" / ref
    staging.mkdir(parents=True, exist_ok=True)
    source = staging / "fixture.zprj"
    source.write_bytes(payload)
    manifest = {
        "work_order_id": PACKAGE,
        "owner": "cdwo",
        "canonical_path": str(source.resolve()),
        "sha256": sha256_bytes(source.read_bytes()),
        "staging_root": str(staging.resolve()),
        "generation": 1,
    }
    if files is not None:
        manifest["files"] = files
    record_owned_fixture(root, ref, manifest)
    return ref, manifest, source


def granted_request(root: Path, ref: str, *, output_path, session: str | None = None) -> dict:
    request = {
        "edits": [],
        "owned_fixture_ref": ref,
        "output_path": str(output_path),
        "execution_policy_id": load_installation_policy(root)["policy_id"],
    }
    if session is not None:
        request["document_session_ref"] = session
    return request


def resolve(
    root: Path, job_kind: str, request: dict, *, installation=None, fixture_manifest="auto"
):
    policy = installation if installation is not None else load_installation_policy(root)
    if fixture_manifest == "auto":
        ref = request.get("owned_fixture_ref")
        fixture_manifest = load_fixture_manifest(root, ref) if isinstance(ref, str) else None
    return resolve_execution_policy(
        job_kind=job_kind,
        request=request,
        installation_policy=policy,
        fixture_manifest=fixture_manifest,
    )


def test_rw_029_sibling_root_is_rejected(tmp_path):
    """An allowed root admits itself, never its sibling: containment is by path components."""
    allowed = tmp_path / "allowed"
    sibling = tmp_path / "allowed-other"
    allowed.mkdir()
    sibling.mkdir()
    ref, manifest, _ = owned_fixture(tmp_path)
    installation = {
        **load_installation_policy(tmp_path),
        "allowed_output_roots": [str(allowed.resolve())],
    }
    # The old implementation compared string prefixes, which admits exactly this sibling.
    assert str(sibling.resolve()).startswith(str(allowed.resolve()))
    assert containment_state(str(sibling / "out.zprj"), str(allowed)) == "outside"
    assert is_within(str(sibling / "out.zprj"), str(allowed)) is False
    with pytest.raises(PolicyDenied) as denied:
        resolve(
            tmp_path,
            "domain.plan",
            granted_request(tmp_path, ref, output_path=sibling / "out.zprj"),
            installation=installation,
        )
    assert denied.value.reason_code == "OUTPUT_ROOT_NOT_ALLOWED"
    with pytest.raises(PolicyDenied) as edited:
        resolve(
            tmp_path,
            "domain.plan",
            {
                **granted_request(tmp_path, ref, output_path=allowed / "out.zprj"),
                "edits": [{"output_path": str(sibling / "edited.zprj")}],
            },
            installation=installation,
        )
    assert edited.value.reason_code == "OUTPUT_ROOT_NOT_ALLOWED"
    grant = resolve(
        tmp_path,
        "domain.plan",
        granted_request(tmp_path, ref, output_path=allowed / "sub" / "out.zprj"),
        installation=installation,
    )
    assert grant.allowed_output_roots == (str(manifest["staging_root"]), str(allowed.resolve()))


def test_rw_030_fixture_ref_escape_is_refused_before_any_read(tmp_path):
    """A ref that would leave the fixture directory is refused before a manifest read or write."""
    root = tmp_path / "broker"
    (root / "fixtures").mkdir(parents=True)
    escape = root / "escape"
    escape.mkdir()
    decoy = {
        "work_order_id": PACKAGE,
        "owner": "cdwo",
        "canonical_path": str(escape / "x.zprj"),
        "sha256": "a" * 64,
        "staging_root": str(escape),
        "generation": 1,
    }
    # fixtures/../escape/manifest.json is what a naive join would read for the ref "../escape".
    (escape / "manifest.json").write_text(json.dumps(decoy), encoding="utf-8")
    absolute = root / "fixtures" / "absolute"
    absolute.mkdir()
    (absolute / "manifest.json").write_text(json.dumps(decoy), encoding="utf-8")
    ref, _, _ = owned_fixture(root)
    assert isinstance(load_fixture_manifest(root, ref), dict)
    policy_id = load_installation_policy(root)["policy_id"]
    before = tree_state(root)
    escaping = {
        "../escape": "FIXTURE_REF_SEPARATOR",
        "..": "FIXTURE_REF_TRAVERSAL",
        ".": "FIXTURE_REF_TRAVERSAL",
        "escape/../escape": "FIXTURE_REF_SEPARATOR",
        "C:\\escape": "FIXTURE_REF_DRIVE_OR_ADS",
        "..\\escape": "FIXTURE_REF_SEPARATOR",
        r"\\server\share\x": "FIXTURE_REF_SEPARATOR",
        "ref:stream": "FIXTURE_REF_DRIVE_OR_ADS",
        "sub/ref": "FIXTURE_REF_SEPARATOR",
        "/absolute/ref": "FIXTURE_REF_SEPARATOR",
        "x" * 65: "FIXTURE_REF_TOO_LONG",
        "abc.": "FIXTURE_REF_INVALID",
    }
    for ref_candidate, code in escaping.items():
        assert load_fixture_manifest(root, ref_candidate) is None
        with pytest.raises(PolicyDenied) as denied:
            resolve(
                root,
                "domain.plan",
                {"edits": [], "owned_fixture_ref": ref_candidate, "execution_policy_id": policy_id},
            )
        assert denied.value.reason_code == "FIXTURE_REF_INVALID:" + code
    with pytest.raises(PolicyDenied) as empty_ref:
        resolve(
            root,
            "domain.plan",
            {"edits": [], "owned_fixture_ref": "", "execution_policy_id": policy_id},
        )
    assert empty_ref.value.reason_code == "FIXTURE_REF_REQUIRED"
    for absolute_ref in (str(absolute), str(escape)):
        with pytest.raises(PolicyDenied) as absolute_denied:
            resolve(
                root,
                "domain.plan",
                {"edits": [], "owned_fixture_ref": absolute_ref, "execution_policy_id": policy_id},
            )
        assert absolute_denied.value.reason_code.startswith("FIXTURE_REF_INVALID:")
    assert load_fixture_manifest(root, str(absolute)) is None
    with pytest.raises(ValueError):
        record_owned_fixture(root, "../escape", decoy)
    with pytest.raises(ValueError):
        record_owned_fixture(root, str(absolute), decoy)
    assert tree_state(root) == before


def test_rw_031_tampered_fixture_bytes_refuse_resolution_and_grant(tmp_path):
    """The manifest is unchanged but the bytes are not: resolution and revalidation both refuse."""
    ref, manifest, source = owned_fixture(tmp_path)
    installation = load_installation_policy(tmp_path)
    request = granted_request(
        tmp_path, ref, output_path=Path(manifest["staging_root"]) / "out.zprj"
    )
    grant = resolve(tmp_path, "domain.plan", request, installation=installation)
    recorded = grant.as_dict()
    manifest_path = Path(manifest["staging_root"]) / "manifest.json"
    manifest_bytes = manifest_path.read_bytes()
    tampered = b"fixture-payload-tampered"
    source.write_bytes(tampered)
    assert manifest_path.read_bytes() == manifest_bytes  # only the source changed
    with pytest.raises(PolicyDenied) as denied:
        resolve(tmp_path, "domain.plan", request, installation=installation)
    assert denied.value.reason_code == "FIXTURE_SOURCE_REJECTED:FIXTURE_FILE_HASH_MISMATCH"
    with pytest.raises(PolicyDenied) as stale:
        revalidate_policy_grant(recorded, root=tmp_path, observed_session_ref=None)
    assert stale.value.reason_code == "FIXTURE_SOURCE_REJECTED:FIXTURE_FILE_HASH_MISMATCH"
    report = verify_fixture_source(
        manifest["staging_root"],
        canonical_path=manifest["canonical_path"],
        sha256=manifest["sha256"],
    )
    assert report["status"] == "rejected"
    measured = report["mismatched"][manifest["canonical_path"]]
    assert measured == {"expected": manifest["sha256"], "observed": sha256_bytes(tampered)}
    # The manifest file set is checked the same way (the qualification fixture manifest shape).
    staging = tmp_path / "fixtures" / "cdwo-files"
    staging.mkdir(parents=True)
    listing = staging / "patterns.obj"
    listing.write_bytes(b"object-bytes")
    files_manifest = {
        "work_order_id": PACKAGE,
        "owner": "cdwo",
        "canonical_path": str(listing.resolve()),
        "sha256": sha256_bytes(b"object-bytes"),
        "staging_root": str(staging.resolve()),
        "generation": 1,
        "files": {"patterns.obj": sha256_bytes(b"object-bytes")},
    }
    record_owned_fixture(tmp_path, "cdwo-files", files_manifest)
    listing.write_bytes(b"other-bytes")
    with pytest.raises(PolicyDenied) as listed:
        resolve(
            tmp_path,
            "domain.plan",
            granted_request(tmp_path, "cdwo-files", output_path=staging / "out.zprj"),
        )
    assert listed.value.reason_code == "FIXTURE_SOURCE_REJECTED:FIXTURE_FILE_HASH_MISMATCH"


def test_rw_032_empty_or_incomplete_manifest_is_never_resolved(tmp_path):
    """An empty file set or an absent required file is a refusal, not an empty success."""
    ref_empty, manifest_empty, _ = owned_fixture(tmp_path, ref="cdwo-empty", files={})
    with pytest.raises(PolicyDenied) as empty:
        resolve(
            tmp_path,
            "domain.plan",
            granted_request(
                tmp_path, ref_empty, output_path=Path(manifest_empty["staging_root"]) / "out.zprj"
            ),
        )
    assert empty.value.reason_code == "FIXTURE_SOURCE_REJECTED:FIXTURE_FILES_REQUIRED"
    ref_missing, manifest_missing, _ = owned_fixture(
        tmp_path, ref="cdwo-missing", files={"patterns.obj": "0" * 64}
    )
    with pytest.raises(PolicyDenied) as missing:
        resolve(
            tmp_path,
            "domain.plan",
            granted_request(
                tmp_path,
                ref_missing,
                output_path=Path(manifest_missing["staging_root"]) / "out.zprj",
            ),
        )
    assert missing.value.reason_code == "FIXTURE_SOURCE_REJECTED:FIXTURE_FILE_MISSING"
    staging = Path(manifest_empty["staging_root"])
    empty_report = verify_fixture_files(staging, {})
    assert empty_report["status"] == "rejected"
    assert empty_report["reason_codes"] == ["FIXTURE_FILES_REQUIRED"]
    missing_report = verify_fixture_files(staging, {"patterns.obj": "0" * 64})
    assert missing_report["status"] == "rejected"
    assert missing_report["missing"] == ["patterns.obj"]
    assert verify_fixture_source(staging)["status"] == "not_observed"


def test_rw_033_empty_allow_lists_stay_deny_all(tmp_path):
    """allowed_job_kinds=[] and allowed_output_roots=[] admit nothing; they never fall back."""
    ref, manifest, _ = owned_fixture(tmp_path)
    installation = load_installation_policy(tmp_path)
    assert (
        resolve(tmp_path, "domain.read", {"workflows": []}, installation=installation).mutation
        is False
    )
    deny_all = {**installation, "allowed_job_kinds": []}
    for kind in JOB_KINDS:
        with pytest.raises(PolicyDenied) as denied:
            resolve(tmp_path, kind, {"workflows": []}, installation=deny_all)
        assert denied.value.reason_code == "JOB_KIND_NOT_ALLOWED"
    request = granted_request(
        tmp_path, ref, output_path=Path(manifest["staging_root"]) / "out.zprj"
    )
    grant = resolve(tmp_path, "domain.plan", request, installation=installation)
    with pytest.raises(PolicyDenied) as denied_grant:
        revalidate_policy_grant(grant.as_dict(), root=tmp_path, installation_policy=deny_all)
    assert denied_grant.value.reason_code == "JOB_KIND_NOT_ALLOWED"
    no_roots = {**installation, "allowed_output_roots": []}
    assert resolve(
        tmp_path, "domain.plan", request, installation=no_roots
    ).allowed_output_roots == (str(manifest["staging_root"]),)
    outside = tmp_path / "out"
    outside.mkdir()
    with pytest.raises(PolicyDenied) as denied_root:
        resolve(
            tmp_path,
            "domain.plan",
            granted_request(tmp_path, ref, output_path=outside / "out.zprj"),
            installation=no_roots,
        )
    assert denied_root.value.reason_code == "OUTPUT_ROOT_NOT_ALLOWED"


def test_rw_034_protected_state_key_db_and_config_are_refused_unchanged(tmp_path):
    """State secret, job database, configuration and credentials are refused and never touched."""
    root = tmp_path / "broker"
    root.mkdir()
    protected = {
        "state_key": root / "secret.bin",
        "database": root / "jobs.sqlite3",
        "config": root / "config.toml",
        "credentials": root / "credentials.json",
    }
    for path in protected.values():
        path.write_bytes(b"protected-" + path.name.encode())
    (root / "secrets").mkdir()
    protected["directory"] = root / "secrets" / "out.zprj"
    ref, manifest, _ = owned_fixture(root)
    installation = load_installation_policy(root)
    request = granted_request(root, ref, output_path=Path(manifest["staging_root"]) / "ok.zprj")
    before = tree_state(root)
    for kind, path in protected.items():
        with pytest.raises(PolicyDenied) as named_root:
            resolve(
                root,
                "domain.plan",
                request,
                installation={**installation, "allowed_output_roots": [str(path)]},
            )
        assert named_root.value.reason_code == "INSTALLATION_POLICY_PROTECTED_ROOT:" + kind
        for variant in (
            {**request, "output_path": str(path)},
            {**request, "edits": [{"output_path": str(path)}]},
            {**request, "output_path": str(root / "sub" / ".." / path.relative_to(root))},
        ):
            with pytest.raises(PolicyDenied) as target:
                resolve(root, "domain.plan", variant, installation=installation)
            assert target.value.reason_code == "OUTPUT_PATH_PROTECTED:" + kind
    assert tree_state(root) == before
    bare = tmp_path / "bare"
    bare.mkdir()
    grant = {
        "policy_id": installation["policy_id"],
        "job_kind": "domain.plan",
        "profile": "candidate",
        "mutation": True,
        "fixture_ref": ref,
        "fixture_manifest_sha256": manifest_digest(manifest),
        "document_session_ref": SESSION_REF,
        "allowed_output_roots": [str(manifest["staging_root"])],
    }
    with pytest.raises(PolicyDenied) as uninstalled:
        revalidate_policy_grant(grant, root=bare)
    assert uninstalled.value.reason_code == "INSTALLATION_POLICY_REQUIRED"
    assert list(bare.iterdir()) == []  # claim time never installs a default policy


def test_grant_admission_binds_the_owned_fixture_and_document_session(tmp_path):
    """Admission needs the installed policy, the manifest, verified bytes and the live session."""
    ref, manifest, source = owned_fixture(tmp_path)
    installation = load_installation_policy(tmp_path)
    request = granted_request(
        tmp_path, ref, session=SESSION_REF, output_path=Path(manifest["staging_root"]) / "out.zprj"
    )
    grant = resolve(tmp_path, "domain.plan", request, installation=installation).as_dict()
    assert grant["document_session_ref"] == SESSION_REF
    shape_only = validate_policy_grant(grant)
    assert len(shape_only) == 64
    with pytest.raises(ValueError) as incomplete:
        validate_policy_grant(grant, require_context=True)
    assert str(incomplete.value) == "POLICY_GRANT_ADMISSION_CONTEXT_REQUIRED"
    verified = verify_fixture_source(
        manifest["staging_root"],
        canonical_path=manifest["canonical_path"],
        sha256=manifest["sha256"],
    )
    assert verified["status"] == "resolved"
    admitted = validate_policy_grant(
        grant,
        installation_policy=installation,
        fixture_manifest=manifest,
        fixture_source=verified,
        observed_session_ref=SESSION_REF,
        require_context=True,
    )
    assert admitted == shape_only
    with pytest.raises(ValueError) as session:
        validate_policy_grant(
            grant,
            installation_policy=installation,
            fixture_manifest=manifest,
            fixture_source=verified,
            observed_session_ref=document_session_ref(DOCUMENT_ID, 4),
        )
    assert str(session.value) == "POLICY_GRANT_SESSION_MISMATCH"
    with pytest.raises(ValueError) as roots:
        validate_policy_grant(
            {**grant, "allowed_output_roots": [str(tmp_path / "elsewhere")]},
            installation_policy=installation,
            fixture_manifest=manifest,
            fixture_source=verified,
            observed_session_ref=SESSION_REF,
        )
    assert str(roots.value) == "POLICY_GRANT_ROOTS_MISMATCH"
    with pytest.raises(ValueError) as denied_kind:
        validate_policy_grant(
            grant,
            installation_policy={**installation, "allowed_job_kinds": []},
            fixture_manifest=manifest,
            fixture_source=verified,
            observed_session_ref=SESSION_REF,
        )
    assert str(denied_kind.value) == "POLICY_GRANT_JOB_KIND_NOT_ALLOWED"
    with pytest.raises(ValueError) as stale_manifest:
        validate_policy_grant(
            grant,
            installation_policy=installation,
            fixture_manifest={**manifest, "sha256": "b" * 64},
            observed_session_ref=SESSION_REF,
        )
    assert str(stale_manifest.value) == "POLICY_GRANT_MANIFEST_MISMATCH:sha256"
    with pytest.raises(ValueError) as escaped_ref:
        validate_policy_grant({**grant, "fixture_ref": "../escape"})
    assert str(escaped_ref.value) == "POLICY_GRANT_FIXTURE_REF_INVALID"
    source.write_bytes(b"tampered-after-verification")
    stale_source = verify_fixture_source(
        manifest["staging_root"],
        canonical_path=manifest["canonical_path"],
        sha256=manifest["sha256"],
    )
    assert stale_source["status"] == "rejected"
    with pytest.raises(ValueError) as not_verified:
        validate_policy_grant(
            grant,
            installation_policy=installation,
            fixture_manifest=manifest,
            fixture_source=stale_source,
            observed_session_ref=SESSION_REF,
        )
    assert str(not_verified.value) == "POLICY_GRANT_SOURCE_NOT_VERIFIED"


def test_fixture_source_keeps_unobservable_host_facts_out_of_resolved(tmp_path):
    """Windows facts inspected elsewhere are syntax only: not_observed, never a silent pass."""
    windows_root = "C:\\stage\\cdwo-fixture"
    windows_source = windows_root + "\\fixture.zprj"
    report = verify_fixture_source(
        windows_root, canonical_path=windows_source, sha256="a" * 64, host_check=False
    )
    assert report["status"] == "not_observed"
    assert report["host_state"] == "not_observed"
    assert report["verified"] == {}
    assert "FIXTURE_HOST_FACTS_NOT_OBSERVED" in report["reason_codes"]
    if os.name != "nt":
        assert (
            verify_fixture_source(windows_root, canonical_path=windows_source, sha256="a" * 64)[
                "status"
            ]
            == "not_observed"
        )

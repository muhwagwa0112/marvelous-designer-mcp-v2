"""Bind an installer-registered project copy to the live managed document before edits."""

from pathlib import Path

from ..shared.fence import physical_instance_key
from ..state.db import InstanceBusy
from ..workorder.policy import (
    PolicyDenied,
    document_session_ref,
    load_fixture_manifest,
    revalidate_policy_grant,
)
from .documents import normalize_path
from .store import JobStore


class FixtureDocumentRefused(ValueError):
    pass


ORDINARY_POLICY_TYPES = frozenset({"native_garment_v1", "ordinary_authoring_v1"})


def require_ordinary_document(job, bridge, *, pid=None, session=None):
    """Verify signed grant, authority root, live instance, session, and protected original."""
    import time

    from ..security import verify_mapping
    from ..shared.codec import digest
    from .authoring import validate_v4_authoring_grant

    policy = job.get("policy") or {}
    policy_type = policy.get("policy_type")
    if policy_type not in ORDINARY_POLICY_TYPES:
        raise FixtureDocumentRefused("ORDINARY_POLICY_TYPE_INVALID")
    store = job.get("_store")
    if (
        isinstance(store, JobStore)
        and Path(bridge.verify_authority_root()).resolve() != Path(store.root).resolve()
    ):
        raise FixtureDocumentRefused("ORDINARY_BROKER_ROOT_MISMATCH")
    scope = policy.get("scope")
    if type(scope) is not dict:
        raise FixtureDocumentRefused("ORDINARY_POLICY_SCOPE_REQUIRED")
    if (
        scope.get("config_sha256") != bridge.config_sha256
        or scope.get("document_id") is None
        or type(scope.get("document_generation")) is not int
    ):
        raise FixtureDocumentRefused("ORDINARY_POLICY_SCOPE_MISMATCH")
    expected_instance = scope.get("instance")
    if type(expected_instance) is not dict or not expected_instance:
        raise FixtureDocumentRefused("ORDINARY_INSTANCE_REQUIRED")
    session = session if session is not None else bridge.session(pid)
    try:
        snapshot = session.inspect().value
    except InstanceBusy as error:
        raise FixtureDocumentRefused("INSTANCE_BUSY") from error
    observation = snapshot.get("document_observation") or {}
    if snapshot.get("document_id") != scope.get("document_id") or observation.get(
        "document_generation"
    ) != scope.get("document_generation"):
        raise FixtureDocumentRefused("ORDINARY_DOCUMENT_GENERATION_STALE")
    if expected_instance != session.instance.to_dict():
        raise FixtureDocumentRefused("ORDINARY_INSTANCE_MISMATCH")
    if policy_type == "ordinary_authoring_v1":
        try:
            validate_v4_authoring_grant(
                policy,
                bridge=bridge,
                observed_document_id=snapshot.get("document_id"),
                observed_generation=observation.get("document_generation"),
            )
        except (ValueError, OSError) as error:
            raise FixtureDocumentRefused(str(error)) from error
    else:
        secret = getattr(bridge, "secret", None)
        if secret is None:
            secret = (Path(bridge.root) / "secret.bin").read_bytes()
        if (
            not verify_mapping(policy, secret)
            or type(policy.get("expires_at")) not in (int, float)
            or policy["expires_at"] <= time.time()
            or scope.get("contracts_sha256") != digest(bridge.bindings)
        ):
            raise FixtureDocumentRefused("NATIVE_GARMENT_GRANT_REJECTED")
    protected = policy.get("protected_original")
    if isinstance(protected, str) and protected:
        active_path = observation.get("active_path")
        if (
            isinstance(active_path, str)
            and active_path
            and active_path != "NULL"
            and normalize_path(active_path) == normalize_path(protected)
            and policy.get("allow_in_place_overwrite") is not True
        ):
            raise FixtureDocumentRefused("PROTECTED_ORIGINAL_OVERWRITE_REFUSED")
    return snapshot


def require_project_document(job, bridge, *, pid=None, session=None):
    policy = job.get('policy') or {}
    if policy.get('policy_type') in ORDINARY_POLICY_TYPES and not policy.get('fixture_ref'):
        return require_ordinary_document(job, bridge, pid=pid, session=session)
    reference = policy.get('fixture_ref')
    if not reference:
        return
    store = job.get('_store')
    if not isinstance(store, JobStore):
        raise FixtureDocumentRefused('BROKER_JOB_STORE_REQUIRED')
    root = store.root
    manifest = load_fixture_manifest(root, reference)
    if manifest is None:
        raise FixtureDocumentRefused('FIXTURE_MANIFEST_REQUIRED')
    if manifest.get('registration_kind') != 'project_copy':
        return  # Existing non-project recipes retain their own native fixture admission.
    if Path(bridge.verify_authority_root()).resolve() != Path(root).resolve():
        raise FixtureDocumentRefused('FIXTURE_BROKER_ROOT_MISMATCH')
    try:
        revalidate_policy_grant(policy, root=root, fixture_manifest=manifest)
    except PolicyDenied as error:
        raise FixtureDocumentRefused(error.reason_code) from error
    if (
        Path(manifest['deployment_path']).resolve() != bridge.deployment_path.resolve()
        or manifest['config_sha256'] != bridge.config_sha256
        or manifest['bundle_id'] != bridge.deployment['bundle_id']
    ):
        raise FixtureDocumentRefused('FIXTURE_DEPLOYMENT_MISMATCH')
    session = session if session is not None else bridge.session(pid)
    try:
        snapshot = session.inspect().value
    except InstanceBusy as error:
        raise FixtureDocumentRefused('INSTANCE_BUSY') from error
    observation = snapshot.get('document_observation') or {}
    try:
        revalidate_policy_grant(
            policy,
            root=root,
            fixture_manifest=manifest,
            observed_session_ref=document_session_ref(
                snapshot['document_id'], observation['document_generation']
            ),
        )
    except PolicyDenied as error:
        raise FixtureDocumentRefused(error.reason_code) from error
    registry = session._document_registry()
    if registry is None:
        raise FixtureDocumentRefused('FIXTURE_DOCUMENT_IDENTITY_UNAVAILABLE')
    document = registry.session(snapshot['document_id'])
    if (
        not document
        or not document.get('confirmed')
        or document['instance_process_key'] != physical_instance_key(session.instance)
        or document['plugin_nonce'] != session.instance.plugin_session_nonce
        or normalize_path(manifest['canonical_path']) not in document['aliases']
    ):
        raise FixtureDocumentRefused('FIXTURE_DOCUMENT_NOT_LOADED')

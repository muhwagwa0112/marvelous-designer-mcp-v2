"""Local installer registration of an owned project copy; never an MCP approval endpoint."""

from __future__ import annotations

import hashlib
import os
import uuid
import zipfile
from pathlib import Path

from .atomic import atomic_write_json, sha256_file
from .lock import InterProcessLock
from .policy.fixture_refs import validate_fixture_ref
from .shared.bootstrap import verify_bundle
from .shared.codec import loads
from .shared.config_codec import compute_config_digest, load_bridge_config
from .workorder.policy import (
    INSTALLATION_POLICY_FILE,
    allowed_output_roots_for,
    load_installation_policy,
    record_owned_fixture,
)


def register_project_copy(
    deployment_path: Path,
    source: Path,
    reference: str,
    *,
    allow_installed_outputs: bool = False,
    broker_root: Path | None = None,
) -> dict:
    reference = validate_fixture_ref(reference)
    selected = Path(deployment_path).resolve(strict=True)
    deployment = loads(selected.read_bytes())
    anchor = Path(deployment.get('deployment_path') or selected).resolve(strict=True)
    if loads(anchor.read_bytes()) != deployment:
        raise ValueError('DEPLOYMENT_ANCHOR_CHANGED')
    config = load_bridge_config(deployment['sidecar_path'])
    if compute_config_digest(config) != deployment['config_sha256']:
        raise ValueError('DEPLOYMENT_CONFIG_MISMATCH')
    manifest = verify_bundle(Path(deployment['wrapper_path']).parent, deployment['bundle_id'])
    if config['plugin_bundle_sha256'] != deployment['bundle_id']:
        raise ValueError('DEPLOYMENT_BUNDLE_MISMATCH')
    if config['server_bundle_sha256'] != manifest['server_bundle_sha256']:
        raise ValueError('DEPLOYMENT_SERVER_MISMATCH')
    installation_root = anchor.parent.parent.parent
    root = Path(deployment.get('broker_root') or '')
    if not root.is_absolute() or root.resolve() != (installation_root / 'broker').resolve():
        raise ValueError('INSTALLATION_BROKER_ROOT_MISMATCH')
    root = root.resolve()
    if broker_root is not None and Path(broker_root).resolve() != root:
        raise ValueError('INSTALLATION_BROKER_ROOT_MISMATCH')
    source = Path(source).resolve(strict=True)
    if not source.is_file() or source.suffix.lower() != '.zprj' or not zipfile.is_zipfile(source):
        raise ValueError('PROJECT_FIXTURE_REQUIRED')
    before = sha256_file(source)
    staging = root / 'staging' / reference
    if staging.resolve() != staging.absolute() or not staging.resolve().is_relative_to(root):
        raise ValueError('FIXTURE_STAGING_REPARSE_REFUSED')
    target = staging / 'source.zprj'
    with InterProcessLock('fixture-registration', directory=root / 'locks'):
        policy = load_installation_policy(root)
        roots = list(allowed_output_roots_for(policy))
        if allow_installed_outputs:
            for value in config['artifact_roots']:
                output = Path(value).resolve()
                if not output.is_relative_to(installation_root) or output.is_relative_to(root):
                    raise ValueError('INSTALLED_OUTPUT_SCOPE_INVALID')
                if str(output) not in roots:
                    roots.append(str(output))
            allowed_output_roots_for(dict(policy, allowed_output_roots=roots))
        old = (policy.get('fixtures') or {}).get(reference)
        if old and (
            old.get('sha256') != before or Path(old.get('canonical_path', '')).resolve() != target
        ):
            raise ValueError('EXISTING_FIXTURE_REGISTRATION_CHANGED')
        if target.exists() and (
            not target.is_file() or target.is_symlink() or sha256_file(target) != before
        ):
            raise ValueError('EXISTING_FIXTURE_COPY_CHANGED')
        if not target.exists():
            staging.mkdir(parents=True, exist_ok=True)
            temporary = staging / ('.copy-' + uuid.uuid4().hex)
            try:
                copied = hashlib.sha256()
                with source.open('rb') as incoming, temporary.open('xb') as outgoing:
                    for block in iter(lambda: incoming.read(1024 * 1024), b''):
                        outgoing.write(block)
                        copied.update(block)
                    outgoing.flush()
                    os.fsync(outgoing.fileno())
                if copied.hexdigest() != before or sha256_file(source) != before:
                    raise ValueError('FIXTURE_SOURCE_CHANGED_DURING_COPY')
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
        entry = {
            'work_order_id': policy['work_order_id'],
            'owner': 'cdwo',
            'canonical_path': str(target),
            'sha256': before,
            'staging_root': str(staging),
            'source_path': str(source),
            'source_sha256': before,
            'registration_kind': 'project_copy',
            'deployment_path': str(anchor),
            'config_sha256': deployment['config_sha256'],
            'bundle_id': deployment['bundle_id'],
        }
        if sha256_file(source) != before:
            raise ValueError('FIXTURE_SOURCE_CHANGED_DURING_REGISTRATION')
        record_owned_fixture(root, reference, entry)
        policy = load_installation_policy(root)
        if allow_installed_outputs:
            candidate = dict(policy, allowed_output_roots=roots)
            allowed_output_roots_for(candidate)
            atomic_write_json(root / INSTALLATION_POLICY_FILE, candidate)
            policy = candidate
        return {
            'fixture_ref': reference,
            'execution_policy_id': policy['policy_id'],
            'canonical_path': str(target),
            'sha256': before,
            'allowed_output_roots': list(allowed_output_roots_for(policy)),
            'source_unchanged': sha256_file(source) == before,
            'native_called': False,
        }

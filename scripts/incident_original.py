"""Read or settle one authenticated original request without acquiring a live MD session."""

from __future__ import annotations

import json
import time
from pathlib import Path

from marvd_mcp.artifacts.paths import checked_path
from marvd_mcp.atomic import sha256_file
from marvd_mcp.broker.request_settlement import _original, inspect_request, settle_request
from marvd_mcp.ipc_v4 import CommandPaths, DispatcherClientV4
from marvd_mcp.shared.bootstrap import verify_bundle
from marvd_mcp.shared.codec import loads
from marvd_mcp.shared.config_codec import compute_config_digest, load_bridge_config, read_secret
from marvd_mcp.shared.protocol import InstanceIdentity
from marvd_mcp.state.db import StateDatabase
from marvd_mcp.state.execution import ExecutionStore


def original_context(args, *, writable=False):
    registry = json.loads(args.source_registry.read_text(encoding='utf-8'))
    source = registry['runs'][args.source_run_id]
    root = Path(source['run_root']).resolve(strict=True)
    reference = source['install_ref']
    installation_path = checked_path(root / reference['path'], (root,))
    if sha256_file(installation_path) != reference['sha256']:
        raise ValueError('ORIGINAL_INSTALL_REFERENCE_CHANGED')
    installation = loads(installation_path.read_bytes())
    if (
        installation.get('run_id') != args.source_run_id
        or installation.get('status') != 'installed'
    ):
        raise ValueError('ORIGINAL_INSTALL_SCOPE_MISMATCH')
    # Verify the pinned original, not whichever newer attempt happens to be latest.
    deployment = checked_path(
        Path(installation['deployment_path']), (Path(source['private_root']).resolve(),)
    )
    record = loads(deployment.read_bytes())
    for key in ('bundle_id', 'wrapper_path', 'wrapper_sha256', 'sidecar_path'):
        if record[key] != installation[key]:
            raise ValueError('ORIGINAL_DEPLOYMENT_SCOPE_MISMATCH')
    bundle = Path(record['wrapper_path']).parent
    verify_bundle(bundle, record['bundle_id'])
    if sha256_file(Path(record['wrapper_path'])) != record['wrapper_sha256']:
        raise ValueError('ORIGINAL_WRAPPER_CHANGED')
    config = load_bridge_config(record['sidecar_path'])
    if Path(config['state_root']).resolve() != Path(installation['state_root']).resolve():
        raise ValueError('ORIGINAL_STATE_ROOT_CHANGED')
    secret = read_secret(config)
    bindings = loads((bundle / 'native_bindings.json').read_bytes())
    database_path = Path(config['state_root']) / 'state-v3.sqlite3'
    if not database_path.is_file():
        raise FileNotFoundError(database_path)
    execution = ExecutionStore(StateDatabase(database_path, clock=time.time, read_only=True))
    command = execution.command(args.request_id)
    if command is None:
        raise LookupError('ORIGINAL_REQUEST_MISSING')
    wire = loads(bytes(command['raw_bytes']))
    identity = InstanceIdentity.from_mapping(wire['instance'])
    authority = Path(installation['authority_root']).resolve(strict=True)
    client = DispatcherClientV4(
        CommandPaths(Path(config['state_root']) / 'queue', identity),
        execution,
        secret=secret,
        broker_id=command['broker_id'],
        epoch=command['epoch'],
        authority_root=str(authority),
        trigger=None,
        clock=time.time,
        monotonic=time.monotonic,
        sleep=time.sleep,
    )
    _, _, parsed = _original(client, args.request_id)
    binding = bindings.get(parsed.request_view['operation']['capability_id'])
    if (
        binding is None
        or binding['contract_sha256'] != parsed.request_view['contract_sha256']
        or compute_config_digest(config) != parsed.request_view['config_sha256']
    ):
        raise ValueError('ORIGINAL_BINDING_OR_CONFIG_CHANGED')
    if writable:
        client.execution = ExecutionStore(StateDatabase(database_path, clock=time.time))
    return client, binding, compute_config_digest(config), installation


def inspect_original(args):
    client, _, _, _ = original_context(args)
    return inspect_request(dispatcher=client, ownership=None, request_id=args.request_id)


def settle_original(args):
    from marvd_mcp.broker.ownership import OwnershipStore
    from marvd_mcp.broker.store import JobStore

    client, binding, config_hash, _ = original_context(args, writable=True)
    if not (Path(client.authority_root) / 'jobs.sqlite3').is_file():
        raise FileNotFoundError('ORIGINAL_JOB_STORE_MISSING')
    ownership = OwnershipStore(JobStore(Path(client.authority_root)))
    # The facade authenticates the original sealed read-only API/workflow binding.
    return settle_request(
        dispatcher=client,
        ownership=ownership,
        request_id=args.request_id,
        allow_revoke_issued=binding.get('effects') == ['scene_read'],
        binding=binding,
        config_sha256=config_hash,
    )

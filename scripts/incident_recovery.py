"""Bounded incident runner. Requires existing owned installation/launch records; never qualifies."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys
import time
from uuid import uuid4

from native_driver_support import latest_attempt, write_attempt, sealed_runtime_identity

INCIDENT = 'MD-MCP-INCIDENT-20260927-r1'


def ledger(args):
    path = args.package_root / 'tools' / 'incident_budget.py'
    spec = importlib.util.spec_from_file_location('incident_budget', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    policy = json.loads((args.package_root / 'data' / 'BUDGET.json').read_text(encoding='utf-8'))
    return module.Ledger(module.ledger_path(args.repo, INCIDENT), policy)


def owned_context(args):
    """Re-use original driver records and broker lineage, with no bootstrap or UI input."""
    from native_driver_broker import ServiceAcquisition
    from marvd_mcp.native_runtime import NativeBridge
    from marvd_mcp.qualification.host_runner import acquire_owned_host
    install = json.loads(latest_attempt(args.run_root, INCIDENT, 'install').read_text(encoding='utf-8'))
    launch = json.loads(latest_attempt(args.run_root, INCIDENT, 'launch').read_text(encoding='utf-8'))
    if Path(install['deployment_path']).resolve() != args.deployment.resolve():
        raise ValueError('INCIDENT_DEPLOYMENT_MISMATCH')
    receipt = json.loads(Path(launch['launch_receipt_path']).read_text(encoding='utf-8'))
    selected = acquire_owned_host(launch=receipt)
    if selected['status'] != 'owned' or receipt['candidate_id'] != launch['candidate_id']:
        raise ValueError('INCIDENT_OWNED_PROCESS_REQUIRED')
    acquisition = ServiceAcquisition(args.run_root, INCIDENT)
    service = acquisition.recorded()
    if service is None:
        raise ValueError('INCIDENT_ORIGINAL_BROKER_REQUIRED')
    from marvd_mcp.broker.client import BrokerClient, require_service_identity
    descriptor = BrokerClient(acquisition.root).live()
    if descriptor is None:
        raise ValueError('INCIDENT_ORIGINAL_BROKER_REQUIRED')
    require_service_identity(descriptor, {'descriptor': service['service'], 'process': service['process']})
    acquisition._revalidate_lineage(service)
    sealed = sealed_runtime_identity(args.run_root / 'SEALED_RUNTIME.json', repo=args.repo, deployment=args.deployment)
    if sealed['candidate_id'] != launch['candidate_id']:
        raise ValueError('INCIDENT_CANDIDATE_CHANGED')
    os.environ['MARVD_BROKER_ROOT'] = str(acquisition.root)
    os.environ['MARVD_BROKER_AUTOSTART'] = '0'
    bridge = NativeBridge(args.deployment)
    if bridge.server_bundle_drift or bridge.kernel_logic_drift:
        raise ValueError('INCIDENT_CANDIDATE_CHANGED')
    from marvd_mcp.shared.bootstrap import bootstrap_probe
    receipt = bootstrap_probe(bridge.deployment['sidecar_path'], pid=launch['pid'],
        wrapper_path=bridge.deployment['wrapper_path'], bundle_id=bridge.deployment['bundle_id'],
        expected_wrapper_sha256=bridge.deployment['wrapper_sha256'])
    bridge._incident_context = {'incident_id': INCIDENT, 'candidate_id': sealed['candidate_id'],
        'source_commit': sealed['source_commit'], 'source_content_sha256': sealed['source_content_manifest_sha256'],
        'instance': receipt['instance'], 'config_sha256': bridge.config_sha256,
        'server_bundle_sha256': bridge.server_bundle_sha256}
    bridge._incident_service = {'descriptor': service['service'], 'process': service['process']}
    return install, launch, bridge


def observe_job(client, job_id):
    deadline = time.monotonic() + 300
    while True:
        row = client.status(job_id)
        if row.get('state') in {'completed', 'failed', 'unknown', 'cancelled'} or time.monotonic() >= deadline:
            return row
        time.sleep(min(0.25, max(0, deadline - time.monotonic())))


def run(args):
    from marvd_mcp.atomic import atomic_write_json
    if args.command == 'inventory':
        from marvd_mcp.qualification.source_identity import source_manifest
        result = {'source': source_manifest(args.repo), 'native_calls': 0, 'budget': ledger(args).status()}
        atomic_write_json(args.run_root / 'INCIDENT_INVENTORY.json', result)
        return result
    if args.command == 'report':
        return json.loads((args.run_root / 'INCIDENT_REPORT.json').read_text(encoding='utf-8'))
    control = ledger(args)
    status = control.status()
    if status['status'] != 'ACTIVE' or status['wall_budget_exhausted']:
        raise ValueError('INCIDENT_CLOSED_OR_EXPIRED')
    install, launch, bridge = owned_context(args)
    from marvd_mcp.broker.client import BrokerClient
    client = BrokerClient(Path(install['authority_root']), expected_service=bridge._incident_service)
    if client.live() is None:
        raise ValueError('INCIDENT_BROKER_UNAVAILABLE')
    base = {'deployment': str(args.deployment), 'pid': launch['pid']}
    if args.command == 'settle':
        # Original instance only: obtaining a new session would bootstrap, so use stored wire.
        from marvd_mcp.state.execution import ExecutionStore
        from marvd_mcp.shared.codec import loads
        from marvd_mcp.shared.protocol import InstanceIdentity
        from marvd_mcp.ipc_v4 import CommandPaths, DispatcherClientV4
        from marvd_mcp.broker.ownership import OwnershipStore
        from marvd_mcp.broker.store import JobStore
        from marvd_mcp.broker.request_settlement import inspect_request
        execution = ExecutionStore(bridge.database)
        row = execution.command(args.request_id)
        if row is None:
            raise ValueError('ORIGINAL_REQUEST_MISSING')
        wire = loads(bytes(row['raw_bytes']))
        identity = InstanceIdentity.from_mapping(wire['instance'])
        dispatcher = DispatcherClientV4(CommandPaths(bridge.root / 'queue', identity), execution,
            secret=bridge.secret, broker_id=row['broker_id'], epoch=row['epoch'],
            authority_root=str(bridge.verify_authority_root()), trigger=None,
            clock=time.time, monotonic=time.monotonic, sleep=time.sleep)
        return inspect_request(dispatcher=dispatcher,
            ownership=OwnershipStore(JobStore(dispatcher.authority_root)), request_id=args.request_id)
    if args.command == 'probe':
        if args.campaign != status['used']['transport_campaigns'] + 1 or any(a.get('outcome') in {None, 'uncertain'} for a in status['actions']):
            raise ValueError('INCIDENT_CAMPAIGN_ORDER_OR_UNSETTLED_ACTION')
        count = (1, 1, 5)[args.campaign - 1]
        action = 'campaign-' + str(args.campaign)
        control.reserve(action, {'transport_campaigns': 1, 'transport_probe_requests': count})
        results = []
        try:
            from marvd_mcp.shared.protocol import signed
            atomic_write_json(bridge.verify_authority_root() / 'incident-context.json',
                              signed(bridge._incident_context, bridge.secret))
            for _ in range(count):
                # No inspection payload: the existing read runner issues exactly this workflow.
                job_id = str(uuid4())
                job = client.request('submit', {'kind': 'domain.read', 'request': {**base, 'workflows': ['scene_info'], 'max_calls': 1}, 'job_id': job_id}, ensure=False)
                write_attempt(args.run_root, INCIDENT, action + '-submit', {'job': job, 'job_id': job_id})
                row = observe_job(client, job_id)
                results.append(row)
                if row.get('state') != 'completed':
                    break
            good = len(results) == count and all(r.get('state') == 'completed' for r in results)
            control.finish(action, 'completed' if good else 'uncertain')
        except BaseException:
            control.finish(action, 'uncertain')
            raise
        result = {'campaign': args.campaign, 'candidate_id': launch['candidate_id'], 'jobs': results,
                  'passed': good, 'native_receipts_not_yet_exported': True}
        write_attempt(args.run_root, INCIDENT, action, result)
        return result
    # A job completion counter is not the five authentic receipts needed to admit mutations.
    from marvd_mcp.workflows.fixture_stages import require_final_probes
    require_final_probes(args.run_root, bridge, launch)
    if args.command == 'fixture-create-saved':
        request = json.loads(args.fixture_spec.read_text(encoding='utf-8'))
        payload = request.pop('payload')
        request.update(base, domain='qualification', profile_id='candidate', payload={
            'action': 'run_stage', 'fixture_execution_id': str(uuid4()), 'stage': 'create_and_save',
            'previous_stage_ref': None, 'create_payload': payload})
        action, charges = 'fixture-create-saved', {'fixture_create_jobs': 1, 'intentional_boundary_detaches': 1}
    else:
        from marvd_mcp.shared.codec import loads, verify
        from marvd_mcp.artifacts.paths import checked_path
        from marvd_mcp.atomic import sha256_file
        from marvd_mcp.broker.store import JobStore
        ref = loads(args.stage_ref.read_bytes())
        authority = Path(install['authority_root']).resolve()
        path = checked_path(Path(ref['path']), (authority / 'fixture-stages',))
        if sha256_file(path) != ref['sha256']:
            raise ValueError('STAGE_HASH_CHANGED')
        stage = loads(path.read_bytes())
        if not verify(stage, bridge.secret) or stage.get('kind') != 'fixture_stage_completed' or stage['value']['stage'] != 'SAVED':
            raise ValueError('INCIDENT_SAVED_BOUNDARY_REQUIRED')
        value = stage['value']
        original = JobStore(authority).status(value['origin']['job_id'])
        request = dict(original['request'])
        request.update(base, payload={'action': 'resume_stages',
            'fixture_execution_id': value['fixture_execution_id'], 'previous_stage_ref': ref})
        action, charges = 'fixture-resume', {'fixture_resume_jobs': 1}
    control.reserve(action, charges)
    job_id = str(uuid4())
    try:
        submitted = client.request('submit', {'kind': 'qualification.fixture', 'request': request, 'job_id': job_id}, ensure=False)
        write_attempt(args.run_root, INCIDENT, action + '-submit', {'job_id': job_id, 'job': submitted})
        result = observe_job(client, job_id)
        control.finish(action, 'completed' if result.get('state') == 'completed' else 'uncertain')
        write_attempt(args.run_root, INCIDENT, action, result)
        return result
    except BaseException:
        control.finish(action, 'uncertain')
        raise


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    commands = result.add_subparsers(dest='command', required=True)
    for name in ('inventory', 'settle', 'probe', 'fixture-create-saved', 'fixture-resume', 'report'):
        command = commands.add_parser(name)
        for arg in ('repo', 'run-root', 'package-root'):
            command.add_argument('--' + arg, type=Path, required=True)
        if name not in {'inventory', 'report'}:
            command.add_argument('--deployment', type=Path, required=True)
        if name == 'settle':
            command.add_argument('--request-id', required=True)
        if name == 'probe':
            command.add_argument('--campaign', type=int, choices=(1, 2, 3), required=True)
        if name == 'fixture-create-saved':
            command.add_argument('--fixture-spec', type=Path, required=True)
        if name == 'fixture-resume':
            command.add_argument('--stage-ref', type=Path, required=True)
    return result


if __name__ == '__main__':
    try:
        print(json.dumps(run(parser().parse_args()), ensure_ascii=False, indent=2))
    except (ValueError, OSError, LookupError) as error:
        print(json.dumps({'status': 'HALTED_PROTECTED_STATE', 'error_type': type(error).__name__,
                          'reason': str(error), 'product_ready': False}))
        sys.exit(2)

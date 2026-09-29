"""Independent short-lived fixture submitter. It never observes completion or calls MD."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from native_driver_support import write_attempt

SCRIPTS = Path(__file__).resolve().parent


def submit_and_exit(intent_path, deployment_path, run_root, run_id):
    from marvd_mcp.artifacts.paths import checked_path
    from marvd_mcp.broker.client import BrokerClient
    from marvd_mcp.native_runtime import NativeBridge
    from marvd_mcp.shared.bootstrap import observe_process_identity
    from marvd_mcp.shared.codec import loads, verify

    bridge = NativeBridge(deployment_path)
    intent_path = checked_path(
        intent_path.resolve(), (bridge.authority_root / 'incident-submitters',)
    )
    intent = loads(intent_path.read_bytes())
    if (
        not verify(intent, bridge.secret)
        or intent.get('kind') != 'fixture_submit_intent'
        or intent['deployment'] != str(deployment_path.resolve())
        or intent['run_id'] != run_id
        or intent['run_root'] != str(run_root.resolve())
        or intent['server_bundle_sha256'] != bridge.server_bundle_sha256
        or bridge.server_bundle_drift
        or bridge.kernel_logic_drift
    ):
        raise ValueError('SUBMITTER_INTENT_IDENTITY_INVALID')
    request = intent['request']
    if request.get('domain') != 'qualification' or request.get('payload', {}).get('action') not in {
        'run_stage',
        'resume_stages',
    }:
        raise ValueError('SUBMITTER_FIXTURE_REQUEST_REQUIRED')
    os.environ['MARVD_BROKER_ROOT'] = str(bridge.authority_root)
    os.environ['MARVD_BROKER_AUTOSTART'] = '0'
    client = BrokerClient(bridge.authority_root, expected_service=intent['service'])
    before = client.live()
    if before is None:
        raise ValueError('SUBMITTER_BROKER_NOT_LIVE')
    process = observe_process_identity(os.getpid())
    submitted = client.request(
        'submit',
        {'kind': 'qualification.fixture', 'request': request, 'job_id': intent['job_id']},
        ensure=False,
    )
    if submitted.get('job_id') != intent['job_id']:
        raise ValueError('SUBMITTER_JOB_NOT_ACCEPTED')
    record = {
        'job_id': intent['job_id'],
        'submitted': submitted,
        'submitter': process,
        'submitted_at_epoch': time.time(),
        'broker_before': before,
        'broker_after': client.live(),
        'completion_observed': False,
    }
    import psutil

    from marvd_mcp.atomic import sha256_file
    from marvd_mcp.shared.protocol import signed

    proof = signed(
        {
            'kind': 'owned_fixture_submitter_observation',
            'job_id': intent['job_id'],
            'intent_sha256': sha256_file(intent_path),
            'process': process,
            'parent_pid': psutil.Process(os.getpid()).ppid(),
            'submitted_at_epoch': record['submitted_at_epoch'],
        },
        bridge.secret,
    )
    path = write_attempt(
        run_root, run_id, 'independent-fixture-submit', {**record, 'child_proof': proof}
    )
    print(json.dumps({'job_id': intent['job_id'], 'receipt': str(path)}))
    return 0


def submit_detached(*, bridge, request, job_id, run_root, run_id, python):
    from marvd_mcp.atomic import atomic_write_json
    from marvd_mcp.shared.bootstrap import observe_process_identity
    from marvd_mcp.shared.protocol import signed

    root = bridge.verify_authority_root() / 'incident-submitters'
    root.mkdir(parents=True, exist_ok=True)
    intent = {
        'kind': 'fixture_submit_intent',
        'job_id': job_id,
        'request': request,
        'run_root': str(run_root.resolve()),
        'run_id': run_id,
        'deployment': str(bridge.deployment_path),
        'service': bridge._incident_service,
        'server_bundle_sha256': bridge.server_bundle_sha256,
    }
    intent_path = root / (job_id + '.json')
    if intent_path.exists():
        raise ValueError('SUBMITTER_INTENT_ALREADY_EXISTS_NO_RESUBMIT')
    atomic_write_json(intent_path, signed(intent, bridge.secret))
    argv = [
        str(python),
        '-I',
        str(Path(__file__).resolve()),
        '--intent',
        str(intent_path),
        '--deployment',
        str(bridge.deployment_path),
        '--run-root',
        str(run_root),
        '--run-id',
        run_id,
    ]
    kwargs = {
        'stdout': subprocess.PIPE,
        'stderr': subprocess.PIPE,
        'text': True,
        'encoding': 'utf-8',
    }
    if os.name == 'nt':
        kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW
    started = time.time()
    child = subprocess.Popen(argv, **kwargs)
    identity, identity_error = None, None
    try:
        try:
            identity = observe_process_identity(child.pid)
        except (OSError, LookupError, ValueError) as error:
            identity_error = type(error).__name__
        stdout, stderr = child.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        write_attempt(
            run_root,
            run_id,
            'submitter-observation-timeout',
            {
                'job_id': job_id,
                'submitter': identity,
                'handle_pid': child.pid,
                'completion_unknown': True,
                'new_submission_allowed': False,
            },
        )
        raise ValueError('SUBMITTER_UNCERTAIN_DO_NOT_RESUBMIT') from None
    record = {
        'job_id': job_id,
        'submitter': identity,
        'identity_observation_error': identity_error,
        'popen_pid': child.pid,
        'returncode': child.returncode,
        'started_at_epoch': started,
        'exit_observed_at_epoch': time.time(),
        'observer': observe_process_identity(os.getpid()),
        'stdout': stdout,
        'stderr': stderr,
        'native_process_terminated': False,
    }
    write_attempt(run_root, run_id, 'independent-submitter-exit', record)
    if child.returncode != 0:
        raise ValueError('INDEPENDENT_SUBMITTER_FAILED')
    answer = json.loads(stdout)
    if answer['job_id'] != job_id:
        raise ValueError('SUBMITTER_JOB_ID_MISMATCH')
    from marvd_mcp.artifacts.paths import checked_path
    from marvd_mcp.atomic import sha256_file
    from marvd_mcp.shared.codec import loads, verify

    receipt_path = checked_path(Path(answer['receipt']), (run_root.resolve(),))
    submitted = loads(receipt_path.read_bytes())
    proof = submitted['child_proof']
    if (
        not verify(proof, bridge.secret)
        or proof['kind'] != 'owned_fixture_submitter_observation'
        or proof['job_id'] != job_id
        or proof['intent_sha256'] != sha256_file(intent_path)
        or (proof['process']['pid'] != child.pid and proof['parent_pid'] != child.pid)
    ):
        raise ValueError('SUBMITTER_SELF_IDENTITY_UNVERIFIED')
    record['child_proof'] = proof
    write_attempt(run_root, run_id, 'independent-submitter-observed', record)
    return record


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--intent', type=Path, required=True)
    parser.add_argument('--deployment', type=Path, required=True)
    parser.add_argument('--run-root', type=Path, required=True)
    parser.add_argument('--run-id', required=True)
    args = parser.parse_args()
    raise SystemExit(submit_and_exit(args.intent, args.deployment, args.run_root, args.run_id))

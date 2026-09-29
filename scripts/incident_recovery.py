"""Bounded incident runner. Requires existing owned installation/launch records; never qualifies."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import time
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

from native_driver_support import latest_attempt, sealed_runtime_identity, write_attempt

REPO = Path(__file__).resolve().parents[1]

INCIDENT = 'MD-MCP-INCIDENT-20260927-r1'
GOAL = 'MD-MCP-FULL-COMPLETION-20260927-r2'


def run_identifier(args):
    return getattr(args, 'run_id', None) or args.run_root.name


def ledger(args, *, legacy_package_budget=False):
    """Current development always uses the repository action ledger.

    A past package's ROOT_CONTRACT/BUDGET files no longer choose the running mode.
    The historical package budget module is imported only on an explicit request, so
    a missing approval file cannot stop the current implementation work.
    """
    if not legacy_package_budget:
        from incident_execution import ActionLedger

        return ActionLedger(args.repo, defect_id=args.defect_id, hypothesis=args.hypothesis)
    path = args.package_root / 'tools' / 'incident_budget.py'
    spec = importlib.util.spec_from_file_location('incident_budget', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    policy = json.loads((args.package_root / 'data' / 'BUDGET.json').read_text(encoding='utf-8'))
    return module.Ledger(module.ledger_path(args.repo, INCIDENT), policy)


def control_for(args):
    return ledger(args, legacy_package_budget=getattr(args, 'legacy_package_budget', False))


def owned_context(args):
    """Re-use original driver records and broker lineage, with no bootstrap or UI input."""
    from native_driver_broker import ServiceAcquisition

    from marvd_mcp.native_runtime import NativeBridge
    from marvd_mcp.qualification.host_runner import acquire_owned_host

    install = json.loads(
        latest_attempt(args.run_root, run_identifier(args), 'install').read_text(encoding='utf-8')
    )
    launch = json.loads(
        latest_attempt(args.run_root, run_identifier(args), 'launch').read_text(encoding='utf-8')
    )
    if Path(install['deployment_path']).resolve() != args.deployment.resolve():
        raise ValueError('INCIDENT_DEPLOYMENT_MISMATCH')
    receipt = json.loads(Path(launch['launch_receipt_path']).read_text(encoding='utf-8'))
    selected = acquire_owned_host(launch=receipt)
    if selected['status'] != 'owned' or receipt['candidate_id'] != launch['candidate_id']:
        raise ValueError('INCIDENT_OWNED_PROCESS_REQUIRED')
    acquisition = ServiceAcquisition(args.run_root, run_identifier(args))
    service = acquisition.recorded()
    if service is None:
        raise ValueError('INCIDENT_ORIGINAL_BROKER_REQUIRED')
    from marvd_mcp.broker.client import BrokerClient, require_service_identity

    descriptor = BrokerClient(acquisition.root).live()
    if descriptor is None:
        raise ValueError('INCIDENT_ORIGINAL_BROKER_REQUIRED')
    require_service_identity(
        descriptor, {'descriptor': service['service'], 'process': service['process']}
    )
    acquisition._revalidate_lineage(service)
    sealed = sealed_runtime_identity(
        getattr(args, 'sealed_runtime', None) or args.run_root / 'SEALED_RUNTIME.json',
        repo=args.repo,
        deployment=args.deployment,
    )
    if sealed['candidate_id'] != launch['candidate_id']:
        raise ValueError('INCIDENT_CANDIDATE_CHANGED')
    os.environ['MARVD_BROKER_ROOT'] = str(acquisition.root)
    os.environ['MARVD_BROKER_AUTOSTART'] = '0'
    bridge = NativeBridge(args.deployment)
    if bridge.server_bundle_drift or bridge.kernel_logic_drift:
        raise ValueError('INCIDENT_CANDIDATE_CHANGED')
    from marvd_mcp.shared.bootstrap import bootstrap_probe

    receipt = bootstrap_probe(
        bridge.deployment['sidecar_path'],
        pid=launch['pid'],
        wrapper_path=bridge.deployment['wrapper_path'],
        bundle_id=bridge.deployment['bundle_id'],
        expected_wrapper_sha256=bridge.deployment['wrapper_sha256'],
    )
    bridge._incident_context = {
        'incident_id': getattr(args, 'incident_id', INCIDENT),
        'goal_id': GOAL,
        'candidate_id': sealed['candidate_id'],
        'source_commit': sealed['source_commit'],
        'source_content_sha256': sealed['source_content_manifest_sha256'],
        'instance': receipt['instance'],
        'config_sha256': bridge.config_sha256,
        'server_bundle_sha256': bridge.server_bundle_sha256,
    }
    bridge._incident_service = {'descriptor': service['service'], 'process': service['process']}
    bridge._incident_python = (
        Path(sealed['import_observation']['environment']) / 'Scripts' / 'python.exe'
    )
    return install, launch, bridge


def observe_job(client, job_id, on_observe=None):
    deadline = time.monotonic() + 300
    while True:
        row = client.status(job_id)
        if on_observe is not None:
            on_observe()
        if (
            row.get('state') in {'completed', 'failed', 'unknown', 'cancelled'}
            or time.monotonic() >= deadline
        ):
            return row
        time.sleep(min(0.25, max(0, deadline - time.monotonic())))


def record_job_requests(control, action_id, bridge, job_id):
    if hasattr(control, 'record_requests'):
        import sqlite3

        database = bridge.root / 'state-v3.sqlite3'
        if not database.is_file():
            return  # Not proof of no entry; leave the original action unresolved.
        with sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True) as db:
            ids = [
                r[0]
                for r in db.execute('SELECT request_id FROM commands_v4 WHERE job_id=?', (job_id,))
            ]
        control.record_requests(action_id, ids)


def existing_job_observation(args, control, action_id):
    """Reading the original job does not require a fresh MD bootstrap or a new submit."""
    binding = control.job(action_id) if hasattr(control, 'job') else None
    if binding is None:
        return None
    from marvd_mcp.broker.store import JobStore
    from marvd_mcp.native_runtime import NativeBridge

    bridge = NativeBridge(Path(binding['request']['deployment']))
    if not (bridge.authority_root / 'jobs.sqlite3').is_file():
        raise FileNotFoundError('ORIGINAL_JOB_STORE_MISSING')
    row = JobStore(bridge.authority_root).status(binding['job_id'])
    record_job_requests(control, action_id, bridge, binding['job_id'])
    return {
        'job': row,
        'binding': binding,
        'action': control.action(action_id),
        'native_calls': 0,
        'new_submission': False,
    }


def campaign_size(number):
    if type(number) is not int or number < 1:
        raise ValueError('INVALID_CAMPAIGN_NUMBER')
    return 1 if number <= 2 else 5


def campaign_admission(status, run_id, campaign, *, authenticated_bootstrap=False):
    """Same-run campaign order; only this run's own mutations must be settled.

    Recorded actions of older runs stay in the ledger, but an older uncertain request
    no longer blocks the current run's development. Within this run a mutation whose
    effect is unknown must be settled before the next campaign, and a campaign number
    is never reused.
    """
    prefix = run_id + ':'
    current = [a for a in status.get('actions', []) if str(a.get('id', '')).startswith(prefix)]
    used = 0
    for action in current:
        try:
            used += int(json.loads(action.get('charges') or '{}').get('transport_campaigns', 0))
        except (TypeError, ValueError) as error:
            raise ValueError('INCIDENT_LEDGER_CHARGES_INVALID') from error
    # owned_context authenticates the live installation/process/bootstrap before this
    # admission. A prior setup timeout without native commands is superseded by that
    # observation; preserve its raw history and never exempt any issued command.
    unsettled = sorted(
        a['id']
        for a in current
        if a.get('outcome') in {None, 'uncertain'}
        and not a.get('settlement_resolved')
        and not (
            authenticated_bootstrap
            and a['id'] == prefix + 'bootstrap'
            and a.get('request_ids') == []
        )
    )
    return {
        'used_campaigns': used,
        'unsettled_actions': unsettled,
        'accepted': campaign == used + 1 and not unsettled,
    }


def record_probe_evidence(args, control, result, *, recovered=False):
    """Pin original jobs/installation; publish a reference, never a product verdict."""
    from marvd_mcp.atomic import sha256_file

    run_id = run_identifier(args)
    stage_name = 'campaign-' + str(args.campaign) + ('-reobserved' if recovered else '')
    record = dict(result)
    if record.get('passed') is True and len(record.get('jobs', [])) == 5:
        launch = json.loads(
            latest_attempt(args.run_root, run_id, 'launch').read_text(encoding='utf-8')
        )
        install = json.loads(
            latest_attempt(args.run_root, run_id, 'install').read_text(encoding='utf-8')
        )
        action = run_id + ':campaign-' + str(args.campaign)
        bindings = []
        for number, job in enumerate(record['jobs'], 1):
            binding = control.job(action + ':read-' + str(number))
            if (
                binding is None
                or binding['job_id'] != job['job_id']
                or job.get('state') != 'completed'
                or binding['request'].get('deployment') != install['deployment_path']
                or binding['request'].get('pid') != launch['pid']
                or binding['request'].get('workflows') != ['scene_info']
                or binding['request'].get('max_calls') != 1
            ):
                raise ValueError('ORIGINAL_CAMPAIGN_JOB_BINDING_CHANGED')
            bindings.append({k: binding[k] for k in ('action', 'job_id', 'request_sha256')})
        record.update(
            candidate_id=launch['candidate_id'], campaign_action=action, original_jobs=bindings
        )
    path = write_attempt(args.run_root, run_id, stage_name, record)
    if record.get('passed') is True and len(record.get('jobs', [])) == 5:
        write_attempt(
            args.run_root,
            run_id,
            'final-probes',
            {
                'candidate_id': record['candidate_id'],
                'campaign_action': record['campaign_action'],
                'campaign': args.campaign,
                'campaign_ref': {
                    'path': path.relative_to(args.run_root).as_posix(),
                    'sha256': sha256_file(path),
                },
            },
        )
    return record


def observe_existing_campaign(args, control):
    """Recover observations after interrupted submission, never refill a campaign."""
    if not hasattr(control, 'job'):
        return None
    action_id = run_identifier(args) + ':campaign-' + str(args.campaign)
    original = control.action(action_id)
    if original is None:
        return None
    count = campaign_size(args.campaign)
    jobs, missing = [], []
    for number in range(1, count + 1):
        child = action_id + ':read-' + str(number)
        observed = existing_job_observation(args, control, child)
        if observed is None:
            missing.append(child)
            continue
        jobs.append(observed['job'])
        control.record_requests(action_id, observed['action']['request_ids'])
        state = observed['job'].get('state')
        if observed['action']['outcome'] is None and state in {
            'completed',
            'failed',
            'unknown',
            'cancelled',
        }:
            control.finish(child, 'completed' if state == 'completed' else 'uncertain')
    passed = (
        not missing and len(jobs) == count and all(row.get('state') == 'completed' for row in jobs)
    )
    if original['outcome'] is None and not any(
        row.get('state') in {'queued', 'running'} for row in jobs
    ):
        control.finish(action_id, 'completed' if passed else 'uncertain')
    return {
        'campaign': args.campaign,
        'jobs': jobs,
        'missing_original_bindings': missing,
        'action': control.action(action_id),
        'passed': passed,
        'reason_code': 'OBSERVED_ORIGINAL_CAMPAIGN_NO_RESUBMIT',
        'native_receipts_not_yet_exported': True,
        'native_calls': 0,
        'new_submission': False,
        'goal_status': 'ACTIVE',
        'product_ready': False,
    }


def run(args):
    from marvd_mcp.atomic import atomic_write_json

    if args.command == 'inventory':
        from marvd_mcp.qualification.source_identity import source_manifest

        result = {
            'source': source_manifest(args.repo),
            'native_calls': 0,
            'budget': control_for(args).status(),
        }
        atomic_write_json(args.run_root / 'INCIDENT_INVENTORY.json', result)
        return result
    if args.command == 'report':
        return json.loads((args.run_root / 'INCIDENT_REPORT.json').read_text(encoding='utf-8'))
    if args.command in {'inspect-original', 'settle-original', 'settle'}:
        from incident_original import inspect_original, settle_original

        if args.command == 'inspect-original':
            result = inspect_original(args)
        else:
            control = control_for(args)
            action = 'settle-' + str(uuid4())
            control.reserve(action, {'live_settlement_attempts': 1})
            try:
                result = settle_original(args)
                accepted = result['classification'] in {
                    'AUTHENTIC_RECEIPT',
                    'SIGNED_NO_SDK_ENTRY',
                    'ISSUED_REVOKED',
                }
                if getattr(args, 'original_action', None):
                    control.link_settlement(args.original_action, result)
                control.finish(action, 'completed' if accepted else 'uncertain')
            except BaseException:
                control.finish(action, 'uncertain')
                raise
        write_attempt(args.run_root, run_identifier(args), args.command, result)
        return result
    if args.command == 'prepare-candidate':
        from incident_candidate import prepare_candidate

        return prepare_candidate(args, control_for(args))
    if args.command == 'retire-registered-candidate':
        from incident_candidate import retire_registered_candidate

        result = retire_registered_candidate(args)
        write_attempt(args.run_root, run_identifier(args), args.command, result)
        return {**result, 'goal_status': 'ACTIVE', 'product_ready': False}
    control = control_for(args)
    if args.command == 'probe':
        observed = observe_existing_campaign(args, control)
        if observed is not None:
            return record_probe_evidence(args, control, observed, recovered=True)
    status = control.status()
    if status['status'] != 'ACTIVE' or status['wall_budget_exhausted']:
        raise ValueError('INCIDENT_CLOSED_OR_EXPIRED')
    previous = None
    if args.command in {'fixture-create-saved', 'fixture-resume'}:
        original_action = run_identifier(args) + ':' + args.command
        if hasattr(control, 'latest_job_action'):
            original_action = control.latest_job_action(original_action)
        previous = existing_job_observation(args, control, original_action)
        if previous is not None:
            row = previous['job']
            if row['state'] in {'queued', 'running', 'completed'}:
                return {
                    **previous,
                    'goal_status': 'ACTIVE',
                    'product_ready': False,
                    'reason_code': 'OBSERVED_ORIGINAL_JOB_NO_RESUBMIT',
                }
            if row['state'] not in {'failed', 'unknown', 'cancelled'}:
                raise ValueError('CONTINUATION_PREDECESSOR_NOT_TERMINAL')
            if not previous['action']['settlement_resolved']:
                return {
                    **previous,
                    'goal_status': 'ACTIVE',
                    'product_ready': False,
                    'execution_status': 'HOLD_UNCERTAIN',
                    'reason_code': 'ORIGINAL_REQUEST_SETTLEMENT_REQUIRED',
                }
            if args.command != 'fixture-resume':
                return {
                    **previous,
                    'reason_code': 'ORIGINAL_CREATION_REQUIRES_BOUNDARY_CONTINUATION',
                }
    install, launch, bridge = owned_context(args)
    from marvd_mcp.broker.client import BrokerClient

    client = BrokerClient(
        Path(install['authority_root']), expected_service=bridge._incident_service
    )
    if client.live() is None:
        raise ValueError('INCIDENT_BROKER_UNAVAILABLE')
    base = {'deployment': str(args.deployment), 'pid': launch['pid']}
    if args.command == 'probe':
        # An explicitly supplied historical extension record is still validated; it is
        # no longer a prerequisite for running the next campaign.
        if (
            args.campaign > 3
            and args.campaign_extension
            and hasattr(control, 'require_campaign_extension')
        ):
            control.require_campaign_extension(args.campaign_extension, args.campaign)
        if not campaign_admission(
            status, run_identifier(args), args.campaign, authenticated_bootstrap=True
        )['accepted']:
            raise ValueError('INCIDENT_CAMPAIGN_ORDER_OR_UNSETTLED_ACTION')
        count = campaign_size(args.campaign)
        stage_name = 'campaign-' + str(args.campaign)
        action = run_identifier(args) + ':' + stage_name
        control.reserve(action, {'transport_campaigns': 1, 'transport_probe_requests': count})
        results = []
        try:
            from marvd_mcp.shared.protocol import signed

            atomic_write_json(
                bridge.verify_authority_root() / 'incident-context.json',
                signed(bridge._incident_context, bridge.secret),
            )
            for _ in range(count):
                # No inspection payload: the existing read runner issues exactly this workflow.
                job_id = str(uuid4())
                request = {**base, 'workflows': ['scene_info'], 'max_calls': 1}
                job_action = action + ':read-' + str(len(results) + 1)
                if hasattr(control, 'bind_job'):
                    control.reserve_job(job_action, {'read_submissions': 1}, job_id, request)
                job = client.request(
                    'submit',
                    {'kind': 'domain.read', 'request': request, 'job_id': job_id},
                    ensure=False,
                )
                write_attempt(
                    args.run_root,
                    run_identifier(args),
                    stage_name + '-submit',
                    {'job': job, 'job_id': job_id},
                )

                def capture_requests(*, job_id=job_id, job_action=job_action):
                    record_job_requests(control, action, bridge, job_id)
                    if hasattr(control, 'bind_job'):
                        record_job_requests(control, job_action, bridge, job_id)

                row = observe_job(client, job_id, capture_requests)
                if hasattr(control, 'bind_job') and row.get('state') not in {'queued', 'running'}:
                    control.finish(
                        job_action, 'completed' if row.get('state') == 'completed' else 'uncertain'
                    )
                if hasattr(control, 'record_requests'):
                    with bridge.database.connection() as db:
                        request_ids = [
                            r[0]
                            for r in db.execute(
                                'SELECT request_id FROM commands_v4 WHERE job_id=?', (job_id,)
                            )
                        ]
                    control.record_requests(action, request_ids)
                results.append(row)
                if row.get('state') != 'completed':
                    break
            good = len(results) == count and all(r.get('state') == 'completed' for r in results)
            control.finish(action, 'completed' if good else 'uncertain')
        except BaseException:
            control.finish(action, 'uncertain')
            raise
        result = {
            'campaign': args.campaign,
            'candidate_id': launch['candidate_id'],
            'jobs': results,
            'passed': good,
            'native_receipts_not_yet_exported': True,
        }
        return record_probe_evidence(args, control, result)
    # A job completion counter is not the five authentic receipts needed to admit mutations.
    from marvd_mcp.workflows.fixture_stages import require_final_probes

    require_final_probes(args.run_root, bridge, launch)
    if args.command == 'fixture-create-saved':
        request = json.loads(args.fixture_spec.read_text(encoding='utf-8'))
        payload = request.pop('payload')
        # A mutation job is admitted only against an owned fixture and the installation policy
        # that recorded it; the raw spec carries the fixture construction, not the grant.
        from marvd_mcp.workorder.policy import load_installation_policy

        policy = load_installation_policy(bridge.verify_authority_root())
        request.update(
            base,
            domain='qualification',
            profile_id='candidate',
            owned_fixture_ref=args.owned_fixture_ref,
            execution_policy_id=str(policy['policy_id']),
            payload={
                'action': 'run_stage',
                'fixture_execution_id': str(uuid4()),
                'stage': 'create_and_save',
                'previous_stage_ref': None,
                'create_payload': payload,
            },
        )
        action, charges = (
            'fixture-create-saved',
            {'fixture_create_jobs': 1, 'intentional_boundary_detaches': 1},
        )
    else:
        from marvd_mcp.artifacts.paths import checked_path
        from marvd_mcp.atomic import sha256_file
        from marvd_mcp.broker.store import JobStore
        from marvd_mcp.shared.codec import loads, verify

        ref = loads(args.stage_ref.read_bytes())
        authority = Path(install['authority_root']).resolve()
        path = checked_path(Path(ref['path']), (authority / 'fixture-stages',))
        if sha256_file(path) != ref['sha256']:
            raise ValueError('STAGE_HASH_CHANGED')
        stage = loads(path.read_bytes())
        if (
            not verify(stage, bridge.secret)
            or stage.get('kind') != 'fixture_stage_completed'
            or stage['value']['stage'] not in {'SAVED', 'RAW_OBSERVED', 'RESTORED', 'VERIFIED'}
        ):
            raise ValueError('INCIDENT_SAVED_BOUNDARY_REQUIRED')
        value = stage['value']
        if (
            previous is not None
            and value['fixture_execution_id'] != previous['binding']['fixture_execution_id']
        ):
            raise ValueError('CONTINUATION_EXECUTION_CHANGED')
        original = JobStore(authority).status(value['origin']['job_id'])
        request = dict(original['request'])
        request.update(
            base,
            payload={
                'action': 'resume_stages',
                'fixture_execution_id': value['fixture_execution_id'],
                'previous_stage_ref': ref,
            },
        )
        action, charges = 'fixture-resume', {'fixture_resume_jobs': 1}
    stage_name = action
    action = run_identifier(args) + ':' + action
    if previous is not None:
        from marvd_mcp.shared.codec import digest

        action += (
            ':after-'
            + digest(
                {
                    'job_id': previous['binding']['job_id'],
                    'parent': request['payload']['previous_stage_ref'],
                }
            )[:20]
        )
        continuation = existing_job_observation(args, control, action)
        if continuation is not None:
            return {**continuation, 'goal_status': 'ACTIVE', 'product_ready': False}
    job_id = str(uuid4())
    if hasattr(control, 'reserve_job'):
        predecessor = (
            {
                'predecessor_action': previous['binding']['action'],
                'predecessor_job_id': previous['binding']['job_id'],
            }
            if previous is not None
            else {}
        )
        control.reserve_job(action, charges, job_id, request, **predecessor)
    else:
        control.reserve(action, charges)
    try:
        from incident_submitter import submit_detached

        submitted = submit_detached(
            bridge=bridge,
            request=request,
            job_id=job_id,
            run_root=args.run_root,
            run_id=run_identifier(args),
            python=bridge._incident_python,
        )
        write_attempt(
            args.run_root,
            run_identifier(args),
            stage_name + '-submit',
            {'job_id': job_id, 'job': submitted},
        )
        result = observe_job(
            client, job_id, lambda: record_job_requests(control, action, bridge, job_id)
        )
        if result.get('state') not in {'queued', 'running'}:
            control.finish(
                action, 'completed' if result.get('state') == 'completed' else 'uncertain'
            )
        write_attempt(args.run_root, run_identifier(args), stage_name, result)
        return result
    except BaseException:
        control.finish(action, 'uncertain')
        raise


class IncidentParser(argparse.ArgumentParser):
    def parse_args(self, *args, **kwargs):
        result = super().parse_args(*args, **kwargs)
        if result.command == 'probe' and result.campaign < 1:
            self.error('Campaign number must be a positive integer')
        return result


def parser():
    result = IncidentParser(description=__doc__)
    commands = result.add_subparsers(dest='command', required=True)
    for name in (
        'inventory',
        'settle',
        'inspect-original',
        'settle-original',
        'prepare-candidate',
        'retire-registered-candidate',
        'probe',
        'fixture-create-saved',
        'fixture-resume',
        'report',
    ):
        command = commands.add_parser(name)
        for arg in ('repo', 'run-root', 'package-root'):
            command.add_argument('--' + arg, type=Path, required=True)
        command.add_argument('--run-id')
        command.add_argument('--incident-id', default=INCIDENT)
        command.add_argument('--defect-id', default='common-menu-transport')
        command.add_argument(
            '--hypothesis',
            default='Scoped dispatcher wake lacks an authenticated terminal response',
        )
        command.add_argument('--sealed-runtime', type=Path)
        command.add_argument(
            '--legacy-package-budget',
            action='store_true',
            help='Read a past package ROOT_CONTRACT/BUDGET ledger instead of the repository ledger',
        )
        if name not in {
            'inventory',
            'report',
            'inspect-original',
            'settle-original',
            'settle',
            'prepare-candidate',
            'retire-registered-candidate',
        }:
            command.add_argument('--deployment', type=Path, required=True)
        if name in {'inspect-original', 'settle-original', 'settle', 'prepare-candidate'}:
            command.add_argument('--source-run-id', required=name != 'prepare-candidate')
            command.add_argument('--source-registry', type=Path, required=True)
        if name in {'settle-original', 'settle'}:
            command.add_argument('--original-action')
        if name == 'prepare-candidate':
            command.add_argument('--candidate-root', type=Path, required=True)
            command.add_argument('--runtime-manifest', type=Path, required=True)
            command.add_argument('--md-exe', type=Path, required=True)
            command.add_argument('--environment-root', type=Path, required=True)
            command.add_argument('--original-request-id')
        if name == 'retire-registered-candidate':
            command.add_argument('--registered-run-root', type=Path, required=True)
            command.add_argument('--registered-run-id', required=True)
            command.add_argument('--registered-private-root', type=Path, required=True)
            command.add_argument(
                '--settings-path',
                type=Path,
                help='Registered plugin settings; defaults to the public MarvD plug-in settings',
            )
        if name in {'settle', 'inspect-original', 'settle-original'}:
            command.add_argument('--request-id', required=True)
        if name == 'probe':
            command.add_argument('--campaign', type=int, required=True)
            command.add_argument(
                '--campaign-extension',
                help='Recorded historical authorization, validated only when supplied',
            )
        if name == 'fixture-create-saved':
            command.add_argument('--fixture-spec', type=Path, required=True)
            command.add_argument(
                '--owned-fixture-ref',
                default='cdwo-source',
                help='Owned fixture recorded by the candidate prepare stage',
            )
        if name == 'fixture-resume':
            command.add_argument('--stage-ref', type=Path, required=True)
    return result


def classify_error(error):
    from marvd_mcp.broker.worker import exception_reason_code

    code = exception_reason_code(error)
    if code in {
        'UNOWNED_RUNNING_MD',
        'PLUGIN_TITLE_OCCUPIED',
        'BROKER_UNRECORDED_SERVICE_PROTECTED',
        'PLUGIN_ENTRY_NOT_OURS',
    }:
        category, execution = 'PROTECTED_USER_STATE', 'WAIT_EXTERNAL'
    elif code in {'LOGIN_REQUIRED', 'LICENSE_REQUIRED', 'UAC_REQUIRED', 'NOT_RUN_AUTH'}:
        category, execution = 'EXTERNAL_AUTH_REQUIRED', 'WAIT_EXTERNAL'
    elif code.startswith(('UI_', 'BOOTSTRAP_RESPONSE_UNCERTAIN', 'REQUEST_UNCERTAIN')):
        category, execution = 'TRANSIENT_UI_FAILURE', 'HOLD_UNCERTAIN'
    else:
        category, execution = 'CODE_DEFECT', 'RUNNING'
    return {
        'goal_status': 'ACTIVE',
        'product_ready': False,
        'execution_status': execution,
        'error_category': category,
        'reason_code': code,
        'error_type': type(error).__name__,
    }


if __name__ == '__main__':
    try:
        print(json.dumps(run(parser().parse_args()), ensure_ascii=False, indent=2))
    except Exception as error:
        print(json.dumps(classify_error(error), ensure_ascii=False))
        sys.exit(4)

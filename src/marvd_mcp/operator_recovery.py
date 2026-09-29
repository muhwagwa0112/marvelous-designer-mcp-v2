"""Retire a recovered v3 session using explicit operator-owned recovery evidence.

Administrative CLI, not an MCP tool. It performs only fixed native reads, never
replays the failed mutation or reimports a checkpoint. The legacy readback route
is labelled honestly; this does not qualify the v3 rollback workflow.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path
from uuid import uuid4

from .shared.codec import digest, loads, verify
from .shared.protocol import InstanceIdentity
from .state.compensation import record_compensation, retire_compensated_instance
from .state.coordinator import InstanceCoordinator
from .state.db import StateConflict, StateDatabase


def collect_live_observation(engine, instance, recovery, journey):
    from .shared.bootstrap import observe_process_identity

    def check_identity():
        actual = observe_process_identity(instance.pid)
        if any(
            actual[key] != instance.to_dict()[key]
            for key in ('pid', 'process_created_at', 'executable_identity')
        ):
            raise StateConflict('RECOVERY_PROCESS_CHANGED')

    def confirmed(result):
        if result.get('status') != 'ok':
            raise StateConflict('RECOVERY_READBACK_FAILED')
        return result['result']

    check_identity()
    imports = [
        entry
        for entry in recovery['operations']
        if entry.get('capability_id') == 'api.import_api.ImportZprjW'
    ]
    if len(imports) != 1 or confirmed(imports[0]) is not True:
        raise StateConflict('RECOVERY_RESTORE_RETURN_UNCONFIRMED')
    checkpoint = Path(recovery['checkpoint_path']).resolve(strict=True)
    if checkpoint != Path(journey['original_checkpoint']['path']).resolve(strict=True):
        raise StateConflict('RECOVERY_CHECKPOINT_CHANGED')
    checkpoint_hash = hashlib.sha256(checkpoint.read_bytes()).hexdigest()
    if (
        checkpoint_hash != recovery['checkpoint_sha256']
        or checkpoint_hash != journey['original_checkpoint']['sha256']
    ):
        raise StateConflict('RECOVERY_CHECKPOINT_CHANGED')
    original = Path(journey['original_path']).resolve(strict=True)
    if hashlib.sha256(original.read_bytes()).hexdigest() != journey['original_sha256']:
        raise StateConflict('RECOVERY_ORIGINAL_FILE_CHANGED')
    scene_receipt = engine.workflow('scene_info', {}, pid=instance.pid, timeout=30)
    scene = confirmed(scene_receipt)
    fabric_receipt = engine.api_invoke(
        'fabric_api', 'GetFabricCount', [False], pid=instance.pid, timeout=30, checkpoint=False
    )
    avatar_receipt = engine.api_invoke(
        'export_api', 'GetAvatarCount', [], pid=instance.pid, timeout=30, checkpoint=False
    )
    fabric, avatars = confirmed(fabric_receipt), confirmed(avatar_receipt)
    check_identity()
    return {
        'observed_at': time.time(),
        'instance': instance.to_dict(),
        'evidence_origin': 'legacy_native_readback_for_operator_recovery',
        'checkpoint_path': recovery['checkpoint_path'],
        'checkpoint_sha256': checkpoint_hash,
        'original_file_preserved': True,
        'restore_returned_true': True,
        'active_path_matches': Path(scene['project_path']).resolve() == checkpoint,
        'pattern_count': scene['pattern_count'],
        'global_fabric_count': fabric,
        'avatar_count': avatars,
        'operations': [scene_receipt, fabric_receipt, avatar_receipt],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--deployment', type=Path, required=True)
    parser.add_argument('--journey', type=Path, required=True)
    parser.add_argument('--recovery-report', type=Path, required=True)
    parser.add_argument('--request-id', required=True)
    parser.add_argument(
        '--acknowledge-operator-recovery',
        action='store_true',
        required=True,
        help=(
            'Operator decision to retire this recovered session; never approval to replay its '
            'requests'
        ),
    )
    args = parser.parse_args()
    from .bootstrap import create_windows_runtime
    from .engine import Engine
    from .shared.config_codec import load_bridge_config, read_secret

    deployment = loads(args.deployment.read_bytes())
    config = load_bridge_config(deployment['sidecar_path'])
    secret = read_secret(config)
    recovery = loads(args.recovery_report.read_bytes())
    journey = loads(args.journey.read_bytes())
    database = StateDatabase(Path(config['state_root']) / 'state-v3.sqlite3', clock=time.time)
    coordinator = InstanceCoordinator(database)
    request = coordinator.get_request(args.request_id)
    instance = InstanceIdentity.from_mapping(request['payload']['instance'])
    if journey['original_checkpoint']['instance'] != instance.to_dict():
        raise StateConflict('RECOVERY_JOURNEY_INSTANCE_MISMATCH')
    # Validate every fixed scope and final native return before selecting MD.
    checkpoint_id = journey['original_checkpoint']['result']['request_id']
    with database.connection() as db:
        prior = db.execute(
            'SELECT payload FROM recovery_decisions WHERE request_id=?', (args.request_id,)
        ).fetchone()
    if prior is None:
        decision = record_compensation(
            coordinator,
            request_id=args.request_id,
            instance=instance,
            owner_token=request['owner_token'],
            checkpoint_request_id=checkpoint_id,
            decision_id=str(uuid4()),
            approval_id=str(uuid4()),
            operator_evidence=recovery,
            secret=secret,
        )
    else:
        decision = loads(bytes(prior['payload']))
        if (
            not verify(decision, secret)
            or decision['operator_evidence'] != recovery
            or decision['checkpoint_request_id'] != checkpoint_id
            or decision['original_receipt_sha256'] != digest(request['receipt'])
            or decision['instance'] != instance.to_dict()
        ):
            raise StateConflict('RECOVERY_RESUME_SCOPE_MISMATCH')
    engine = Engine(create_windows_runtime())
    try:
        observation = collect_live_observation(engine, instance, recovery, journey)
    finally:
        engine.close()
    retirement = retire_compensated_instance(
        coordinator,
        instance=instance,
        owner_token=request['owner_token'],
        decision=decision,
        live_observation=observation,
        secret=secret,
    )
    print(json.dumps(retirement, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

"""Signed same-installation, same-process fixture boundaries, not a recovery engine."""

from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from uuid import UUID

from ..artifacts.paths import checked_path
from ..atomic import atomic_write_json, sha256_file
from ..broker.checkpoint_authority import dispatcher_for, persist_envelope, require
from ..broker.no_entry_settlement import _authenticated_stored
from ..broker.store import JobStore
from ..shared.codec import digest, loads, verify

STAGES = ('SAVED', 'RAW_OBSERVED', 'RESTORED', 'VERIFIED')
ACTIONS = ('create_and_save', 'raw_observe', 'restore_catalog', 'verify')


def candidate_identity(bridge, recipe):
    from ..bundle import compute_server_bundle_digest

    actual = compute_server_bundle_digest()
    require(
        actual == bridge.server_bundle_sha256 == bridge.config['server_bundle_sha256'],
        'STAGE_CANDIDATE_CHANGED',
    )
    result = {
        'server_bundle_sha256': actual,
        'plugin_bundle_id': bridge.deployment['bundle_id'],
        'plugin_manifest_sha256': digest(bridge.manifest),
        'bindings_sha256': digest(bridge.bindings),
        'recipe_sha256': digest(recipe),
        'config_sha256': bridge.config_sha256,
    }
    context = getattr(bridge, '_incident_context', None)
    if context is not None:
        result['sealed_source'] = {
            k: context[k] for k in ('candidate_id', 'source_commit', 'source_content_sha256')
        }
    return result


def preflight_stage_payload(bridge, payload, pid, profile):
    """Authenticate the parent before session acquisition can perform implicit bootstrap UI."""
    root = bridge.verify_authority_root()
    control_path = checked_path(root / 'incident-context.json', (root,))
    control = loads(control_path.read_bytes())
    require(
        verify(control, bridge.secret)
        and control.get('incident_id') == 'MD-MCP-INCIDENT-20260927-r1'
        and control.get('config_sha256') == bridge.config_sha256
        and control.get('server_bundle_sha256') == bridge.server_bundle_sha256
        and control.get('instance', {}).get('pid') == pid,
        'INCIDENT_CONTEXT_INVALID',
    )
    from ..shared.bootstrap import bootstrap_probe

    observed = bootstrap_probe(
        bridge.deployment['sidecar_path'],
        pid=pid,
        wrapper_path=bridge.deployment['wrapper_path'],
        bundle_id=bridge.deployment['bundle_id'],
        expected_wrapper_sha256=bridge.deployment['wrapper_sha256'],
    )
    require(observed['instance'] == control['instance'], 'STAGE_INSTANCE_CHANGED')
    bridge._incident_context = control
    if payload.get('stage') == 'create_and_save':
        require(payload['previous_stage_ref'] is None, 'STAGE_PARENT_INVALID')
        return
    execution_id = str(UUID(payload['fixture_execution_id']))
    ref = payload['previous_stage_ref']
    stage_root = root / 'fixture-stages' / execution_id
    path = checked_path(Path(ref['path']), (stage_root,))
    require(sha256_file(path) == ref['sha256'], 'STAGE_HASH_CHANGED')
    envelope = loads(path.read_bytes())
    require(
        verify(envelope, bridge.secret) and envelope['kind'] == 'fixture_stage_completed',
        'STAGE_SIGNATURE_INVALID',
    )
    parent = envelope['value']
    require(
        parent['fixture_execution_id'] == execution_id
        and parent['instance'] == observed['instance'],
        'STAGE_INSTANCE_CHANGED',
    )
    require(
        parent['candidate']
        == candidate_identity(bridge, bridge.domain_profiles['qualification'][profile]),
        'STAGE_CANDIDATE_CHANGED',
    )


def require_final_probes(run_root, bridge, launch):
    """Authenticate five distinct final-candidate scene reads, not a job-success counter."""
    import time

    from ..ipc_v4 import CommandPaths, DispatcherClientV4
    from ..shared.protocol import InstanceIdentity
    from ..state.execution import ExecutionStore

    root = Path(run_root).resolve()
    reference_path = root / 'stages/final-probes/latest.json'
    pointer = loads(
        (
            reference_path if reference_path.exists() else root / 'stages/campaign-3/latest.json'
        ).read_bytes()
    )
    path = checked_path(root / pointer['path'], (root,))
    require(sha256_file(path) == pointer['sha256'], 'INCIDENT_CAMPAIGN_CHANGED')
    campaign = loads(path.read_bytes())
    reference = None
    if reference_path.exists():
        reference = campaign
        require(
            reference['candidate_id'] == launch['candidate_id']
            and reference['stage'] == 'final-probes',
            'INCIDENT_CAMPAIGN_REFERENCE_CHANGED',
        )
        campaign_path = checked_path(root / reference['campaign_ref']['path'], (root,))
        require(
            sha256_file(campaign_path) == reference['campaign_ref']['sha256'],
            'INCIDENT_CAMPAIGN_CHANGED',
        )
        campaign = loads(campaign_path.read_bytes())
        action = campaign['run_id'] + ':campaign-' + str(reference['campaign'])
        require(
            campaign['campaign'] == reference['campaign']
            and campaign['campaign_action'] == reference['campaign_action'] == action
            and campaign['run_id'] == reference['run_id']
            and len(campaign['original_jobs']) == 5,
            'INCIDENT_CAMPAIGN_REFERENCE_CHANGED',
        )
    require(
        campaign['candidate_id'] == launch['candidate_id']
        and campaign.get('passed') is True
        and len(campaign['jobs']) == 5,
        'INCIDENT_FINAL_FIVE_REQUIRED',
    )
    ids, instances = set(), set()
    execution = ExecutionStore(bridge.database)
    for number, job in enumerate(campaign['jobs'], 1):
        if reference is not None:
            import sqlite3

            binding = campaign['original_jobs'][number - 1]
            require(
                binding['job_id'] == job['job_id']
                and binding['action'] == action + ':read-' + str(number),
                'INCIDENT_PROBE_JOB_BINDING_CHANGED',
            )
            database = Path(bridge.verify_authority_root()) / 'jobs.sqlite3'
            with sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True) as jobs:
                original = jobs.execute(
                    'SELECT state,request_json FROM jobs WHERE id=?', (job['job_id'],)
                ).fetchone()
            require(
                original is not None
                and original[0] == 'completed'
                and digest(loads(original[1])) == binding['request_sha256'],
                'INCIDENT_PROBE_JOB_BINDING_CHANGED',
            )
        with bridge.database.connection() as db:
            rows = db.execute(
                'SELECT * FROM commands_v4 WHERE job_id=?', (job['job_id'],)
            ).fetchall()
            require(len(rows) == 1, 'INCIDENT_PROBE_FANOUT')
            row = rows[0]
            wire = loads(bytes(row['raw_bytes']))
            identity = InstanceIdentity.from_mapping(wire['instance'])
            require(
                identity.pid == launch['pid']
                and identity.process_created_at == launch['creation_time']
                and identity.executable_identity == launch['md_exe_sha256'],
                'INCIDENT_PROBE_INSTANCE_CHANGED',
            )
            current = getattr(bridge, '_incident_context', None)
            require(
                current is not None and identity.to_dict() == current['instance'],
                'INCIDENT_PROBE_INSTANCE_CHANGED',
            )
            client = DispatcherClientV4(
                CommandPaths(bridge.root / 'queue', identity),
                execution,
                secret=bridge.secret,
                broker_id=row['broker_id'],
                epoch=row['epoch'],
                authority_root=str(bridge.verify_authority_root()),
                trigger=None,
                clock=time.time,
                monotonic=time.monotonic,
                sleep=time.sleep,
            )
            receipt, _ = _authenticated_stored(db, client, row)
            require(
                wire['operation']
                == {
                    'kind': 'workflow',
                    'capability_id': 'workflow.scene_info',
                    'workflow': 'scene_info',
                    'module': None,
                    'function': None,
                    'args': [],
                    'kwargs': {},
                },
                'INCIDENT_EXACT_PROBE_REQUIRED',
            )
            require(
                receipt['api_outcome'] == 'success'
                and receipt['effect_state'] == 'none'
                and receipt['config_sha256'] == bridge.config_sha256,
                'INCIDENT_PROBE_NOT_SUCCESSFUL',
            )
            ids.add(receipt['request_id'])
            instances.add(identity.key)
    require(
        len(ids) == 5 and len(instances) == 1, 'INCIDENT_DISTINCT_SAME_INSTANCE_PROBES_REQUIRED'
    )


class FixtureStages:
    def __init__(self, session, recipe, execution_id):
        require(str(UUID(execution_id)) == execution_id, 'STAGE_EXECUTION_ID_INVALID')
        self.session, self.recipe, self.execution_id = session, recipe, execution_id
        self.client = dispatcher_for(session)
        self.store = JobStore(self.client.authority_root)
        self.root = self.store.root / 'fixture-stages' / execution_id
        checked_path(self.root.absolute(), (self.store.root.resolve(),), must_exist=False)
        self.root.mkdir(parents=True, exist_ok=True)

    def identity(self):
        return candidate_identity(self.session.bridge, self.recipe)

    def _write(self, kind, value):
        return persist_envelope(self.root, kind, value, self.client.secret)

    def _load(self, ref, kind):
        require(
            type(ref) is dict
            and set(ref) <= {'path', 'sha256', 'size'}
            and {'path', 'sha256'} <= set(ref),
            'STAGE_REF_INVALID',
        )
        path = checked_path(Path(ref['path']).absolute(), (self.root.resolve(),))
        require(sha256_file(path) == ref['sha256'], 'STAGE_HASH_CHANGED')
        envelope = loads(path.read_bytes())
        require(
            verify(envelope, self.client.secret) and envelope['kind'] == kind,
            'STAGE_SIGNATURE_INVALID',
        )
        value = envelope['value']
        require(value['fixture_execution_id'] == self.execution_id, 'STAGE_EXECUTION_MISMATCH')
        require(value['candidate'] == self.identity(), 'STAGE_CANDIDATE_CHANGED')
        require(value['instance'] == self.session.instance.to_dict(), 'STAGE_INSTANCE_CHANGED')
        return value

    def _base(self):
        return {
            'fixture_execution_id': self.execution_id,
            'candidate': self.identity(),
            'instance': self.session.instance.to_dict(),
            'document_id': self.session.document_id,
            'document_generation': self.session.document_generation,
            'origin': dict(self.session.bridge.job_context or {}),
        }

    def admit(self, parent):
        from ..broker.ownership import OwnershipStore
        from ..shared.bootstrap import observe_process_identity

        current = observe_process_identity(self.session.instance.pid)
        require(
            all(
                current[k] == parent['instance'][k]
                for k in ('pid', 'process_created_at', 'executable_identity')
            ),
            'STAGE_INSTANCE_CHANGED',
        )
        context = self.session.bridge.job_context or {}
        owner = OwnershipStore(self.store).state(self.session.instance.key)
        require(
            owner
            and owner['broker_instance_id'] == context.get('broker_instance_id')
            and owner['leadership_epoch'] == context.get('broker_epoch')
            and owner['native_state'] == 'idle',
            'STAGE_LEADERSHIP_OR_NATIVE_UNKNOWN',
        )
        anchored = set()
        for path in self.root.glob('*.json'):
            if path.name.endswith('.index.json'):
                continue
            envelope = loads(path.read_bytes())
            if envelope.get('kind') == 'fixture_primitive':
                value = self._load(
                    {'path': str(path), 'sha256': sha256_file(path)}, 'fixture_primitive'
                )
                anchored.add(value['request_id'])
        boundary_time = max(
            self.client.execution.command(pin['request_id'])['created_at']
            for pin in parent['native_receipts']
        )
        with self.client.execution.database.connection() as db:
            rows = db.execute(
                'SELECT * FROM commands_v4 WHERE instance_process_key=?',
                (self.session.instance.key,),
            ).fetchall()
            for row in rows:
                require(row['state'] in {'receipted', 'revoked'}, 'STAGE_REQUEST_UNCERTAIN')
                if row['state'] == 'receipted':
                    _authenticated_stored(db, self.client, row)
                    wire = loads(bytes(row['raw_bytes']))
                    binding = self.session.bridge.bindings.get(wire['operation']['capability_id'])
                    if row['created_at'] > boundary_time:
                        require(binding is not None, 'STAGE_BINDING_MISSING')
                        require(
                            set(binding['effects']) <= {'scene_read'}
                            or row['request_id'] in anchored,
                            'STAGE_UNRELATED_MUTATION',
                        )
                else:
                    from ..broker.request_settlement import inspect_request

                    status = inspect_request(
                        dispatcher=self.client, ownership=None, request_id=row['request_id']
                    )
                    require(
                        status['classification'] == 'ISSUED_REVOKED', 'STAGE_REVOCATION_UNVERIFIED'
                    )
        if not getattr(self.session, 'document_bound', True):
            # This is the next phase's one live binding observation, never part of SAVED.
            scene = self.session.read('scene_info')
            active_path = scene.get('project_path')
            require(
                isinstance(active_path, str)
                and Path(active_path).is_absolute()
                and Path(active_path).resolve()
                == Path(parent['record']['artifact']['path']).resolve(),
                'STAGE_ACTIVE_PATH_CHANGED',
            )
            self.session.bind_document_path(scene['project_path'])
            self.session._active_path, self.session._path_observed = scene['project_path'], True
        require(self.session.document_id == parent['document_id'], 'STAGE_DOCUMENT_CHANGED')
        generation = parent['document_generation']
        if self.session.document_generation != generation:
            import_ref = self.primitive_ref((self.execution_id, 'RAW_OBSERVED', 'import'))
            require(
                parent['stage'] == 'SAVED'
                and import_ref is not None
                and self.session.document_generation == generation + 1,
                'STAGE_GENERATION_CHANGED',
            )
            intent = self._load(import_ref, 'fixture_primitive')
            self._authenticate({'request_id': intent['request_id']})

    def substep(self, key, value=None):
        found = []
        for path in self.root.glob('*.json'):
            if path.name.endswith('.index.json'):
                continue
            envelope = loads(path.read_bytes())
            if (
                envelope.get('kind') == 'fixture_substep'
                and envelope.get('value', {}).get('key') == key
            ):
                ref = {'path': str(path), 'sha256': sha256_file(path)}
                found.append(self._load(ref, 'fixture_substep')['result'])
        require(len(found) <= 1, 'STAGE_SUBSTEP_CONFLICT')
        if found:
            require(value is None or value == found[0], 'STAGE_SUBSTEP_CHANGED')
            return found[0]
        if value is not None:
            self._write('fixture_substep', {**self._base(), 'key': key, 'result': value})
        return value

    def rebind_saved_document(self, record):
        """Recover Save As bookkeeping from its original command, without a scene read."""
        from ..broker.request_settlement import _original
        from ..shared.fence import physical_instance_key

        ref = self.primitive_ref((self.execution_id, 'SAVED', 'save'))
        require(ref is not None, 'STAGE_SAVE_REQUEST_UNAVAILABLE')
        intent = self._load(ref, 'fixture_primitive')
        command, _, _ = _original(self.client, intent['request_id'])
        _, saved = self._authenticate({'request_id': intent['request_id']})
        self._saved_artifact(record, saved)
        require(
            command['document_id'] == intent['document_id']
            and command['document_generation'] == intent['document_generation'],
            'STAGE_SAVE_DOCUMENT_MISMATCH',
        )
        registry = self.session._document_registry()
        require(registry is not None, 'STAGE_DOCUMENT_REGISTRY_REQUIRED')
        original = registry.session(command['document_id'])
        require(
            original
            and original['confirmed'] == 1
            and original['instance_process_key'] == physical_instance_key(self.session.instance)
            and original['plugin_nonce'] == self.session.instance.plugin_session_nonce
            and original['generation'] == command['document_generation'],
            'STAGE_SAVE_DOCUMENT_MISMATCH',
        )
        if self.session.document_bound:
            require(
                self.session.document_id == command['document_id']
                and self.session.document_generation == command['document_generation'],
                'STAGE_DOCUMENT_CHANGED',
            )
        self.session.document_id = command['document_id']
        self.session.document_generation = command['document_generation']
        self.session.document_session = original
        self.session.document_bound = True
        # save_as preserves the generation; repeating its alias projection cannot import.
        self.session.record_document_transition('save_as', observed_path=record['artifact']['path'])

    def _saved_artifact(self, record, saved):
        from ..broker.request_settlement import _original

        _, _, parsed = _original(self.client, saved['request_id'])
        op = dict(parsed.request_view['operation'])
        require(
            op['capability_id'] == 'workflow.save_project'
            and Path(op['kwargs']['path']).resolve() == Path(record['artifact']['path']).resolve(),
            'STAGE_SAVE_COMMAND_MISMATCH',
        )
        require(
            any(
                a.get('sha256') == record['artifact']['sha256']
                and Path(a['path']).resolve() == Path(record['artifact']['path']).resolve()
                for a in saved['artifacts']
            ),
            'STAGE_SAVE_ARTIFACT_NOT_SIGNED',
        )
        require(
            type(record['artifact'].get('size')) is int
            and record['artifact']['size'] == Path(record['artifact']['path']).stat().st_size,
            'STAGE_SAVE_ARTIFACT_SIZE_CHANGED',
        )

    def _semantics(self, value, parent):
        """Admission uses the fixture's existing measured comparisons, not the stage label."""
        from .fixture import FixtureRunner
        from .fixture_stage_evidence import StageEvidence

        evidence = StageEvidence(self)
        stage, record = value['stage'], value['record']
        _, saved = self._authenticate(record['save_result']['result'])
        self._saved_artifact(record, saved)
        evidence.catalog(record, saved['request_id'])
        if parent is not None:
            require(value['document_id'] == parent['document_id'], 'STAGE_DOCUMENT_CHANGED')
            for field in (
                'artifact',
                'fabric_assets',
                'fabric_checkpoint',
                'checkpoint',
                'checkpoint_registration',
                'save_result',
                'declared',
                'patterns',
                'fabrics',
            ):
                require(record[field] == parent['record'][field], 'STAGE_SAVED_CONTEXT_CHANGED')
            if stage != 'RAW_OBSERVED':
                for field in (
                    'reopen',
                    'raw_snapshot',
                    'catalog_after_reopen',
                    'raw_reopen_observation',
                    'source_sha256_after_raw_reopen',
                ):
                    require(
                        record[field] == parent['record'][field], 'STAGE_RAW_OBSERVATION_CHANGED'
                    )
                require(
                    value['document_generation'] == parent['document_generation'],
                    'STAGE_GENERATION_CHANGED',
                )
            else:
                require(
                    value['document_generation'] == parent['document_generation'] + 1,
                    'STAGE_IMPORT_TRANSITION_UNCONFIRMED',
                )
        runner = FixtureRunner(self.session, self.recipe)
        require(
            record['declared']
            == {
                'patterns': runner.patterns,
                'fabrics': runner.fabrics,
                'native_unit': runner.native_unit,
            },
            'STAGE_DECLARATION_CHANGED',
        )
        require(
            len(record['patterns']) == len(runner.patterns)
            and len(record['fabrics']) == len(runner.fabrics),
            'STAGE_CREATION_TARGETS_MISSING',
        )
        pattern_indices = [row.get('native_index') for row in record['patterns']]
        fabric_indices = [row.get('native_index') for row in record['fabrics']]
        require(
            all(type(i) is int and i >= 0 for i in pattern_indices + fabric_indices)
            and len(set(pattern_indices)) == len(pattern_indices)
            and len(set(fabric_indices)) == len(fabric_indices),
            'STAGE_CREATION_TARGETS_INVALID',
        )
        for actual, declared in zip(record['patterns'], runner.patterns, strict=False):
            require(
                all(actual.get(k) == v for k, v in declared.items()),
                'STAGE_PATTERN_DECLARATION_CHANGED',
            )
        require(
            [(e['declared_index'], e['name']) for e in record['fabrics']]
            == [(e['index'], e['name']) for e in runner.fabrics],
            'STAGE_FABRIC_DECLARATION_CHANGED',
        )
        require(
            [(e['index'], e['name']) for e in record['fabric_checkpoint']['entries']]
            == [(e['native_index'], e['name']) for e in record['fabrics']],
            'STAGE_CAPTURE_CATALOG_MISMATCH',
        )
        if stage == 'SAVED':
            from ..broker.request_settlement import _original

            command, _, _ = _original(self.client, saved['request_id'])
            require(
                value['document_id'] == command['document_id']
                and value['document_generation'] == command['document_generation'],
                'STAGE_SAVE_DOCUMENT_MISMATCH',
            )
            prepared = self.substep('save_prepared')
            require(
                prepared is not None and prepared['operations'], 'STAGE_CREATION_HISTORY_REQUIRED'
            )
            require(
                all(record[k] == v for k, v in prepared['record'].items()),
                'STAGE_SAVED_CONTEXT_CHANGED',
            )
            operations = evidence.creation_history(
                prepared,
                saved['request_id'],
                {runner._creation_operation(p)['capability_id'] for p in runner.patterns},
            )
            from .fixture import returned

            for target, declared in zip(record['patterns'], runner.patterns, strict=False):
                created = [
                    (op, result, sequence)
                    for op, result, sequence in operations
                    if op == runner._creation_operation(declared)
                    and type(returned(result)) is int
                    and returned(result) == target['native_index']
                ]
                require(len(created) == 1, 'STAGE_PATTERN_CREATION_UNPROVEN')
                named = [
                    (op, sequence)
                    for op, _, sequence in operations
                    if op['capability_id'] == 'api.pattern_api.SetPatternPieceName'
                    and len(op['args']) == 2
                    and op['args'][0] == target['native_index']
                ]
                require(
                    named
                    and named[-1][0]
                    == runner._api(
                        'pattern_api',
                        'SetPatternPieceName',
                        [target['native_index'], declared['name']],
                    )
                    and named[-1][1] > created[0][2],
                    'STAGE_PATTERN_NAME_UNPROVEN',
                )
                assigned = [
                    (op, sequence)
                    for op, _, sequence in operations
                    if op['capability_id'] == 'api.fabric_api.AssignFabricToPattern'
                    and len(op['args']) == 3
                    and op['args'][1] == target['native_index']
                ]
                material = next(
                    e for e in record['fabrics'] if e['declared_index'] == declared['fabric_index']
                )
                require(
                    assigned
                    and assigned[-1][0]['args']
                    == [material['native_index'], target['native_index'], 1]
                    and assigned[-1][1] > created[0][2],
                    'STAGE_PATTERN_ASSIGNMENT_UNPROVEN',
                )
            for entry in record['fabric_checkpoint']['entries']:
                for field in ('information_receipt', 'export_receipt'):
                    self._authenticate(entry[field])
                    original, _, _ = _original(self.client, entry[field]['request_id'])
                    require(
                        original['document_id'] == command['document_id']
                        and original['job_id'] == command['job_id'],
                        'STAGE_CAPTURE_HISTORY_MISMATCH',
                    )
            return
        raw = record['raw_reopen_observation']
        from ..adapters.project import compile_open_project

        key = (self.execution_id, 'RAW_OBSERVED', 'import')
        require(self.primitive_ref(key) is not None, 'STAGE_IMPORT_REQUEST_UNAVAILABLE')
        with self.primitive(key, compile_open_project(record['artifact']['path'])) as imported:
            require(imported is not None, 'STAGE_IMPORT_REQUEST_UNAVAILABLE')
        require(
            record['reopen']['valid'] is True
            and record['source_sha256_after_raw_reopen'] == record['artifact']['sha256']
            and record['catalog_after_reopen'] == raw,
            'STAGE_RAW_OBSERVATION_INVALID',
        )
        require(
            raw['instance'] == value['instance']
            and raw['document_id'] == value['document_id']
            and raw['document_observation']['document_generation'] == value['document_generation'],
            'STAGE_RAW_IDENTITY_CHANGED',
        )
        raw_checks = runner._checks(
            {
                **record,
                'readback': raw,
                'source_sha256_after_reopen': record['source_sha256_after_raw_reopen'],
            },
            expect=None,
        )
        catalog_checks = {
            'declared_fabrics_present',
            'declared_fabric_catalog_complete',
            'exact_declared_catalog_size',
            'unused_fabric_unassigned',
        }
        require(
            all(v is True for k, v in raw_checks.items() if k not in catalog_checks),
            'STAGE_RAW_SEMANTICS_FAILED',
        )
        import_sequence = evidence.read(imported['request_id'])[4]
        raw_owner = value if stage == 'RAW_OBSERVED' else parent
        if raw_owner['stage'] == 'RESTORED':
            raw_owner = self.load(raw_owner['parent_stage_ref'], expected='RAW_OBSERVED')
        evidence.snapshot(raw, raw_owner, after=import_sequence)
        if stage == 'RAW_OBSERVED':
            return
        require(
            record['readback'] == record['restored_reopen_observation']
            and record['supplemented_fabrics']['status'] == 'completed',
            'STAGE_RESTORE_INCOMPLETE',
        )
        restored_owner = value if stage == 'RESTORED' else parent
        boundary = max(evidence.read(pin['request_id'])[4] for pin in raw_owner['native_receipts'])
        for receipt in record['supplemented_fabrics']['receipts']:
            _, observed, command, operation, sequence = evidence.read(receipt['request_id'])
            require(
                command['document_id'] == restored_owner['document_id']
                and command['document_generation'] == restored_owner['document_generation']
                and operation['capability_id']
                in {
                    'api.fabric_api.AddFabric',
                    'api.fabric_api.SetFabricNameW',
                    'api.fabric_api.GetFabricInfo',
                },
                'STAGE_RESTORE_RECEIPT_SCOPE_MISMATCH',
            )
            require(sequence > boundary, 'STAGE_RESTORE_RECEIPT_ORDER_INVALID')
        evidence.snapshot(record['restored_reopen_observation'], restored_owner, after=boundary)
        checked = deepcopy(record)
        require(runner.verify(checked)['status'] == 'ok', 'STAGE_RESTORED_SEMANTICS_FAILED')
        if stage == 'VERIFIED':
            for field in ('checks', 'raw_checks', 'raw_catalog_checks', 'restored_checks'):
                require(record[field] == checked[field], 'STAGE_CHECKS_CHANGED')
            for field in (
                'readback',
                'restored_reopen_observation',
                'supplemented_fabrics',
                'source_sha256_after_reopen',
            ):
                require(
                    record[field] == parent['record'][field], 'STAGE_RESTORED_OBSERVATION_CHANGED'
                )

    def _authenticate(self, result):
        rid = result.get('request_id')
        require(isinstance(rid, str), 'STAGE_NATIVE_RECEIPT_REQUIRED')
        observed = self.client.observe(rid)
        require(observed.get('transport_state') == 'responded', 'STAGE_REQUEST_UNCERTAIN')
        with self.client.execution.database.connection() as db:
            receipt, sha = _authenticated_stored(
                db, self.client, self.client.execution.command(rid)
            )
        require(
            receipt['api_outcome'] == 'success'
            and receipt['effect_state'] in {'none', 'applied'}
            and receipt['postcondition_state'] in {'passed', 'not_applicable'},
            'STAGE_REQUEST_UNSUCCESSFUL',
        )
        return {'request_id': rid, 'sha256': sha}, observed

    def _files(self, record):
        refs = [record['artifact'], *record['fabric_assets']]
        catalog = record['fabric_checkpoint']
        from ..fabric_checkpoint import FabricCatalogCheckpoint

        FabricCatalogCheckpoint(self.session).validate(catalog)
        capture = Path(catalog['directory']) / 'capture.json'
        checked_path(
            capture.absolute(), tuple(Path(p).resolve() for p in self.session.bridge.output_roots)
        )
        refs += [{'path': e['path'], 'sha256': e['sha256']} for e in catalog['entries']]
        checkpoint = record['checkpoint']
        refs.append({'path': checkpoint['path'], 'sha256': checkpoint['sha256']})
        registration = record['checkpoint_registration']
        registration_path = checked_path(
            Path(registration['path']), (self.store.root / 'fixture-checkpoints',)
        )
        require(
            sha256_file(registration_path) == registration['sha256'],
            'STAGE_CHECKPOINT_REGISTRATION_CHANGED',
        )
        original = loads(registration_path.read_bytes())
        require(
            verify(original, self.client.secret)
            and original['kind'] == 'fixture_checkpoint_registered_before_mutation'
            and original['value']['checkpoint'] == checkpoint
            and original['value']['instance'] == self.session.instance.to_dict(),
            'STAGE_CHECKPOINT_PROVENANCE_INVALID',
        )
        roots = tuple(Path(p).resolve() for p in self.session.bridge.output_roots) + (
            self.session.bridge.root.resolve(),
        )
        for ref in refs:
            path = checked_path(Path(ref['path']).absolute(), roots)
            require(sha256_file(path) == ref['sha256'], 'STAGE_ARTIFACT_CHANGED')
        return refs

    def load(self, ref, *, expected=None):
        value = self._load(ref, 'fixture_stage_completed')
        ordinal = value['stage_ordinal']
        require(
            type(ordinal) is int and 0 <= ordinal < 4 and value['stage'] == STAGES[ordinal],
            'STAGE_ORDINAL_INVALID',
        )
        if expected is not None:
            require(value['stage'] == expected, 'STAGE_ORDER_INVALID')
        parent = value['parent_stage_ref']
        require((parent is None) == (ordinal == 0), 'STAGE_PARENT_INVALID')
        parent_value = (
            self.load(parent, expected=STAGES[ordinal - 1]) if parent is not None else None
        )
        self._files(value['record'])
        for pin in value['native_receipts']:
            actual, _ = self._authenticate({'request_id': pin['request_id']})
            require(actual == pin, 'STAGE_RECEIPT_CHANGED')
        self._semantics(value, parent_value)
        self._project(ref, value)
        return value

    def _project(self, ref, value):
        # The immutable signed file is authoritative; this index/event can be rebuilt.
        atomic_write_json(self.root / (value['stage'] + '.index.json'), ref)
        job = value['origin']['job_id']
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                rows = db.execute(
                    "SELECT detail_json FROM events WHERE job_id=? AND "
                    "kind='fixture_stage_completed'",
                    (job,),
                ).fetchall()
                if not any(loads(r[0]).get('sha256') == ref['sha256'] for r in rows):
                    self.store._event(db, job, 'fixture_stage_completed', ref)
                db.execute('COMMIT')
            except BaseException:
                db.execute('ROLLBACK')
                raise

    def existing(self, stage):
        # Find signed originals even after a file->index projection interruption.
        found = []
        for path in self.root.glob('*.json'):
            if path.name.endswith('.index.json'):
                continue
            envelope = loads(path.read_bytes())
            if (
                envelope.get('kind') == 'fixture_stage_completed'
                and envelope.get('value', {}).get('stage') == stage
            ):
                ref = {'path': str(path), 'sha256': sha256_file(path), 'size': path.stat().st_size}
                self.load(ref, expected=stage)
                found.append(ref)
        require(len(found) <= 1, 'STAGE_CONFLICTING_BOUNDARIES')
        return found[0] if found else None

    def complete(self, stage, record, *, parent=None, operations=()):
        previous = self.existing(stage)
        if previous is not None:
            value = self.load(previous, expected=stage)
            require(
                value['parent_stage_ref'] == parent and value['record'] == record,
                'STAGE_COMPLETION_CHANGED',
            )
            return previous
        ordinal = STAGES.index(stage)
        parent_value = None
        if ordinal:
            parent_value = self.load(parent, expected=STAGES[ordinal - 1])
        else:
            require(parent is None, 'STAGE_PARENT_INVALID')
        pins = [self._authenticate(row['result'])[0] for row in operations]
        for entry in record['fabric_checkpoint']['entries']:
            for field in ('information_receipt', 'export_receipt'):
                pins.append(self._authenticate(entry[field])[0])
        # Snapshot/geometry readers also issue commands through the same current job.
        # Authenticate their real receipts instead of trusting a host success summary.
        context = self.session.bridge.job_context or {}
        with self.client.execution.database.connection() as db:
            rows = db.execute(
                'SELECT * FROM commands_v4 WHERE job_id=?', (context['job_id'],)
            ).fetchall()
            for row in rows:
                receipt, sha = _authenticated_stored(db, self.client, row)
                require(receipt['api_outcome'] == 'success', 'STAGE_REQUEST_UNSUCCESSFUL')
                pins.append({'request_id': receipt['request_id'], 'sha256': sha})
        save_pin, saved = self._authenticate(record['save_result']['result'])
        self._saved_artifact(record, saved)
        pins.append(save_pin)
        self._files(record)
        value = {
            **self._base(),
            'stage': stage,
            'stage_ordinal': ordinal,
            'parent_stage_ref': parent,
            'record': record,
            'native_receipts': pins,
            'fixture_complete': stage == 'VERIFIED',
        }
        self._semantics(value, parent_value)
        ref = self._write('fixture_stage_completed', value)
        self._project(ref, value)
        return ref

    @contextmanager
    def primitive(self, key, operation):
        """Pin the original request BEFORE publish. A missing terminal is never replayed."""
        filename = self.root / ('primitive-' + digest(list(key)) + '.index.json')
        ref = self.primitive_ref(key)
        if ref is not None:
            intent = self._load(ref, 'fixture_primitive')
            require(intent['operation'] == operation, 'STAGE_PRIMITIVE_CHANGED')
            from ..broker.request_settlement import _original

            if self.client.execution.command(intent['request_id']) is None:
                require(
                    self.client.execution.permit(intent['request_id']) is None
                    and not self.client.paths.file('commands', intent['request_id']).exists()
                    and not self.client.paths.file('receipts', intent['request_id']).exists()
                    and not self.client.paths.file('markers', intent['request_id']).exists(),
                    'STAGE_PRIMITIVE_PUBLISH_UNCERTAIN',
                )
                raise ValueError('STAGE_PRIMITIVE_INTENT_UNPUBLISHED')
            _, _, parsed = _original(self.client, intent['request_id'])
            from ..shared.command_v4 import LEGACY_COMMAND_VERSION
            from ..shared.protocol import signed

            original = signed(
                {**parsed.request_view, 'protocol_version': LEGACY_COMMAND_VERSION},
                self.client.secret,
            )
            require(
                digest(original) == intent['signed_request_sha256'],
                'STAGE_PRIMITIVE_REQUEST_CHANGED',
            )
            actual = dict(parsed.request_view['operation'])
            actual['kwargs'] = {
                k: v for k, v in actual['kwargs'].items() if k != '__marvd_guard_v3'
            }
            require(actual == operation, 'STAGE_PRIMITIVE_COMMAND_MISMATCH')
            from ..broker.request_settlement import inspect_request

            settlement = inspect_request(
                dispatcher=self.client, ownership=None, request_id=intent['request_id']
            )
            require(
                settlement['classification'] == 'AUTHENTIC_RECEIPT',
                'STAGE_REQUEST_UNCERTAIN:' + settlement['classification'],
            )
            _, result = self._authenticate({'request_id': intent['request_id']})
            yield result
            return
        require(
            getattr(self.session, '_fixture_request_anchor', None) is None, 'STAGE_PRIMITIVE_NESTED'
        )

        def anchor(request):
            actual = request['operation']
            if actual['capability_id'] != operation['capability_id']:
                return
            actual = {
                **actual,
                'kwargs': {k: v for k, v in actual['kwargs'].items() if k != '__marvd_guard_v3'},
            }
            require(actual == operation, 'STAGE_PRIMITIVE_COMMAND_MISMATCH')
            require(self.primitive_ref(key) is None, 'STAGE_PRIMITIVE_ALREADY_ISSUED')
            ref = self._write(
                'fixture_primitive',
                {
                    **self._base(),
                    'key': list(key),
                    'operation': operation,
                    'request_id': request['request_id'],
                    'signed_request_sha256': digest(request),
                },
            )
            atomic_write_json(filename, ref)

        self.session._fixture_request_anchor = anchor
        try:
            yield None
        finally:
            self.session._fixture_request_anchor = None

    def primitive_ref(self, key):
        found = []
        for path in self.root.glob('*.json'):
            if path.name.endswith('.index.json'):
                continue
            envelope = loads(path.read_bytes())
            if envelope.get('kind') == 'fixture_primitive' and envelope.get('value', {}).get(
                'key'
            ) == list(key):
                ref = {'path': str(path), 'sha256': sha256_file(path)}
                self._load(ref, 'fixture_primitive')
                found.append(ref)
        require(len(found) <= 1, 'STAGE_PRIMITIVE_CONFLICT')
        return found[0] if found else None

    def call(self, key, operation, **options):
        with self.primitive(key, operation) as cached:
            return cached if cached is not None else self.session.call(operation, **options)

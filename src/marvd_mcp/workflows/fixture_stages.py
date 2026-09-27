"""Signed same-installation, same-process fixture boundaries, not a recovery engine."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from uuid import UUID

from ..atomic import atomic_write_json, sha256_file
from ..artifacts.paths import checked_path
from ..shared.codec import digest, loads, verify
from ..broker.checkpoint_authority import dispatcher_for, persist_envelope, require
from ..broker.no_entry_settlement import _authenticated_stored
from ..broker.store import JobStore

STAGES = ('SAVED', 'RAW_OBSERVED', 'RESTORED', 'VERIFIED')
ACTIONS = ('create_and_save', 'raw_observe', 'restore_catalog', 'verify')


def candidate_identity(bridge, recipe):
    from ..bundle import compute_server_bundle_digest
    actual = compute_server_bundle_digest()
    require(actual == bridge.server_bundle_sha256 == bridge.config['server_bundle_sha256'],
            'STAGE_CANDIDATE_CHANGED')
    result = {'server_bundle_sha256': actual, 'plugin_bundle_id': bridge.deployment['bundle_id'],
              'plugin_manifest_sha256': digest(bridge.manifest),
              'bindings_sha256': digest(bridge.bindings), 'recipe_sha256': digest(recipe),
              'config_sha256': bridge.config_sha256}
    context = getattr(bridge, '_incident_context', None)
    if context is not None:
        result['sealed_source'] = {k: context[k] for k in ('candidate_id', 'source_commit', 'source_content_sha256')}
    return result


def preflight_stage_payload(bridge, payload, pid, profile):
    """Authenticate the parent before session acquisition can perform implicit bootstrap UI."""
    root = bridge.verify_authority_root()
    control_path = checked_path(root / 'incident-context.json', (root,))
    control = loads(control_path.read_bytes())
    require(verify(control, bridge.secret) and control.get('incident_id') == 'MD-MCP-INCIDENT-20260927-r1'
        and control.get('config_sha256') == bridge.config_sha256
        and control.get('server_bundle_sha256') == bridge.server_bundle_sha256
        and control.get('instance', {}).get('pid') == pid, 'INCIDENT_CONTEXT_INVALID')
    from ..shared.bootstrap import bootstrap_probe
    observed = bootstrap_probe(bridge.deployment['sidecar_path'], pid=pid,
        wrapper_path=bridge.deployment['wrapper_path'], bundle_id=bridge.deployment['bundle_id'],
        expected_wrapper_sha256=bridge.deployment['wrapper_sha256'])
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
    require(verify(envelope, bridge.secret) and envelope['kind'] == 'fixture_stage_completed', 'STAGE_SIGNATURE_INVALID')
    parent = envelope['value']
    require(parent['fixture_execution_id'] == execution_id and parent['instance'] == observed['instance'], 'STAGE_INSTANCE_CHANGED')
    require(parent['candidate'] == candidate_identity(bridge, bridge.domain_profiles['qualification'][profile]),
            'STAGE_CANDIDATE_CHANGED')


def require_final_probes(run_root, bridge, launch):
    """Authenticate five distinct final-candidate scene reads, not a job-success counter."""
    from ..shared.protocol import InstanceIdentity
    from ..ipc_v4 import CommandPaths, DispatcherClientV4
    from ..state.execution import ExecutionStore
    import time
    root = Path(run_root).resolve()
    pointer = loads((root / 'stages/campaign-3/latest.json').read_bytes())
    path = checked_path(root / pointer['path'], (root,))
    require(sha256_file(path) == pointer['sha256'], 'INCIDENT_CAMPAIGN_CHANGED')
    campaign = loads(path.read_bytes())
    require(campaign['candidate_id'] == launch['candidate_id'] and campaign.get('passed') is True
            and len(campaign['jobs']) == 5, 'INCIDENT_FINAL_FIVE_REQUIRED')
    ids, instances = set(), set()
    execution = ExecutionStore(bridge.database)
    for job in campaign['jobs']:
        with bridge.database.connection() as db:
            rows = db.execute('SELECT * FROM commands_v4 WHERE job_id=?', (job['job_id'],)).fetchall()
            require(len(rows) == 1, 'INCIDENT_PROBE_FANOUT')
            row = rows[0]
            wire = loads(bytes(row['raw_bytes']))
            identity = InstanceIdentity.from_mapping(wire['instance'])
            require(identity.pid == launch['pid'] and identity.process_created_at == launch['creation_time']
                    and identity.executable_identity == launch['md_exe_sha256'], 'INCIDENT_PROBE_INSTANCE_CHANGED')
            client = DispatcherClientV4(CommandPaths(bridge.root / 'queue', identity), execution,
                secret=bridge.secret, broker_id=row['broker_id'], epoch=row['epoch'],
                authority_root=str(bridge.verify_authority_root()), trigger=None,
                clock=time.time, monotonic=time.monotonic, sleep=time.sleep)
            receipt, _ = _authenticated_stored(db, client, row)
            require(wire['operation'] == {'kind': 'workflow', 'capability_id': 'workflow.scene_info',
                'workflow': 'scene_info', 'module': None, 'function': None, 'args': [], 'kwargs': {}},
                'INCIDENT_EXACT_PROBE_REQUIRED')
            require(receipt['api_outcome'] == 'success' and receipt['effect_state'] == 'none'
                and receipt['config_sha256'] == bridge.config_sha256, 'INCIDENT_PROBE_NOT_SUCCESSFUL')
            ids.add(receipt['request_id'])
            instances.add(identity.key)
    require(len(ids) == 5 and len(instances) == 1, 'INCIDENT_DISTINCT_SAME_INSTANCE_PROBES_REQUIRED')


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
        require(type(ref) is dict and set(ref) <= {'path', 'sha256', 'size'}
                and {'path', 'sha256'} <= set(ref), 'STAGE_REF_INVALID')
        path = checked_path(Path(ref['path']).absolute(), (self.root.resolve(),))
        require(sha256_file(path) == ref['sha256'], 'STAGE_HASH_CHANGED')
        envelope = loads(path.read_bytes())
        require(verify(envelope, self.client.secret) and envelope['kind'] == kind, 'STAGE_SIGNATURE_INVALID')
        value = envelope['value']
        require(value['fixture_execution_id'] == self.execution_id, 'STAGE_EXECUTION_MISMATCH')
        require(value['candidate'] == self.identity(), 'STAGE_CANDIDATE_CHANGED')
        require(value['instance'] == self.session.instance.to_dict(), 'STAGE_INSTANCE_CHANGED')
        return value

    def _base(self):
        return {'fixture_execution_id': self.execution_id, 'candidate': self.identity(),
                'instance': self.session.instance.to_dict(),
                'document_id': self.session.document_id,
                'document_generation': self.session.document_generation,
                'origin': dict(self.session.bridge.job_context or {})}

    def admit(self, parent):
        from ..shared.bootstrap import observe_process_identity
        from ..broker.ownership import OwnershipStore
        current = observe_process_identity(self.session.instance.pid)
        require(all(current[k] == parent['instance'][k] for k in
                    ('pid', 'process_created_at', 'executable_identity')), 'STAGE_INSTANCE_CHANGED')
        context = self.session.bridge.job_context or {}
        owner = OwnershipStore(self.store).state(self.session.instance.key)
        require(owner and owner['broker_instance_id'] == context.get('broker_instance_id')
                and owner['leadership_epoch'] == context.get('broker_epoch')
                and owner['native_state'] == 'idle', 'STAGE_LEADERSHIP_OR_NATIVE_UNKNOWN')
        anchored = set()
        for path in self.root.glob('*.json'):
            if path.name.endswith('.index.json'):
                continue
            envelope = loads(path.read_bytes())
            if envelope.get('kind') == 'fixture_primitive':
                value = self._load({'path': str(path), 'sha256': sha256_file(path)}, 'fixture_primitive')
                anchored.add(value['request_id'])
        boundary_time = max(self.client.execution.command(pin['request_id'])['created_at']
                            for pin in parent['native_receipts'])
        with self.client.execution.database.connection() as db:
            rows = db.execute('SELECT * FROM commands_v4 WHERE instance_process_key=?',
                              (self.session.instance.key,)).fetchall()
            for row in rows:
                require(row['state'] in {'receipted', 'revoked'}, 'STAGE_REQUEST_UNCERTAIN')
                if row['state'] == 'receipted':
                    _authenticated_stored(db, self.client, row)
                    wire = loads(bytes(row['raw_bytes']))
                    binding = self.session.bridge.bindings.get(wire['operation']['capability_id'])
                    if row['created_at'] > boundary_time:
                        require(binding is not None, 'STAGE_BINDING_MISSING')
                        require(set(binding['effects']) <= {'scene_read'} or row['request_id'] in anchored,
                                'STAGE_UNRELATED_MUTATION')
                else:
                    from ..broker.request_settlement import inspect_request
                    status = inspect_request(dispatcher=self.client, ownership=None, request_id=row['request_id'])
                    require(status['classification'] == 'ISSUED_REVOKED', 'STAGE_REVOCATION_UNVERIFIED')
        if not getattr(self.session, 'document_bound', True):
            # This is the next phase's one live binding observation, never part of SAVED.
            scene = self.session.read('scene_info')
            require(scene.get('project_path') == parent['record']['artifact']['path'], 'STAGE_ACTIVE_PATH_CHANGED')
            self.session.bind_document_path(scene['project_path'])
            self.session._active_path, self.session._path_observed = scene['project_path'], True
        require(self.session.document_id == parent['document_id'], 'STAGE_DOCUMENT_CHANGED')
        generation = parent['document_generation']
        if self.session.document_generation != generation:
            import_ref = self.primitive_ref((self.execution_id, 'RAW_OBSERVED', 'import'))
            require(parent['stage'] == 'SAVED' and import_ref is not None
                    and self.session.document_generation == generation + 1, 'STAGE_GENERATION_CHANGED')
            intent = self._load(import_ref, 'fixture_primitive')
            self._authenticate({'request_id': intent['request_id']})

    def substep(self, key, value=None):
        found = []
        for path in self.root.glob('*.json'):
            if path.name.endswith('.index.json'):
                continue
            envelope = loads(path.read_bytes())
            if envelope.get('kind') == 'fixture_substep' and envelope.get('value', {}).get('key') == key:
                ref = {'path': str(path), 'sha256': sha256_file(path)}
                found.append(self._load(ref, 'fixture_substep')['result'])
        require(len(found) <= 1, 'STAGE_SUBSTEP_CONFLICT')
        if found:
            return found[0]
        if value is not None:
            self._write('fixture_substep', {**self._base(), 'key': key, 'result': value})
        return value

    def _authenticate(self, result):
        rid = result.get('request_id')
        require(isinstance(rid, str), 'STAGE_NATIVE_RECEIPT_REQUIRED')
        observed = self.client.observe(rid)
        require(observed.get('transport_state') == 'responded', 'STAGE_REQUEST_UNCERTAIN')
        with self.client.execution.database.connection() as db:
            receipt, sha = _authenticated_stored(db, self.client, self.client.execution.command(rid))
        require(receipt['api_outcome'] == 'success' and receipt['effect_state'] in {'none', 'applied'}
                and receipt['postcondition_state'] in {'passed', 'not_applicable'}, 'STAGE_REQUEST_UNSUCCESSFUL')
        return {'request_id': rid, 'sha256': sha}, observed

    def _files(self, record):
        refs = [record['artifact'], *record['fabric_assets']]
        catalog = record['fabric_checkpoint']
        from ..fabric_checkpoint import FabricCatalogCheckpoint
        FabricCatalogCheckpoint(self.session).validate(catalog)
        capture = Path(catalog['directory']) / 'capture.json'
        checked_path(capture.absolute(), tuple(Path(p).resolve() for p in self.session.bridge.output_roots))
        refs += [{'path': e['path'], 'sha256': e['sha256']} for e in catalog['entries']]
        checkpoint = record['checkpoint']
        refs.append({'path': checkpoint['path'], 'sha256': checkpoint['sha256']})
        registration = record['checkpoint_registration']
        registration_path = checked_path(Path(registration['path']), (self.store.root / 'fixture-checkpoints',))
        require(sha256_file(registration_path) == registration['sha256'], 'STAGE_CHECKPOINT_REGISTRATION_CHANGED')
        original = loads(registration_path.read_bytes())
        require(verify(original, self.client.secret)
                and original['kind'] == 'fixture_checkpoint_registered_before_mutation'
                and original['value']['checkpoint'] == checkpoint
                and original['value']['instance'] == self.session.instance.to_dict(), 'STAGE_CHECKPOINT_PROVENANCE_INVALID')
        roots = tuple(Path(p).resolve() for p in self.session.bridge.output_roots) + (self.session.bridge.root.resolve(),)
        for ref in refs:
            path = checked_path(Path(ref['path']).absolute(), roots)
            require(sha256_file(path) == ref['sha256'], 'STAGE_ARTIFACT_CHANGED')
        return refs

    def load(self, ref, *, expected=None):
        value = self._load(ref, 'fixture_stage_completed')
        ordinal = value['stage_ordinal']
        require(type(ordinal) is int and 0 <= ordinal < 4 and value['stage'] == STAGES[ordinal], 'STAGE_ORDINAL_INVALID')
        if expected is not None:
            require(value['stage'] == expected, 'STAGE_ORDER_INVALID')
        parent = value['parent_stage_ref']
        require((parent is None) == (ordinal == 0), 'STAGE_PARENT_INVALID')
        if parent is not None:
            self.load(parent, expected=STAGES[ordinal - 1])
        self._files(value['record'])
        for pin in value['native_receipts']:
            actual, _ = self._authenticate({'request_id': pin['request_id']})
            require(actual == pin, 'STAGE_RECEIPT_CHANGED')
        self._project(ref, value)
        return value

    def _project(self, ref, value):
        # The immutable signed file is authoritative; this index/event can be rebuilt.
        atomic_write_json(self.root / (value['stage'] + '.index.json'), ref)
        job = value['origin']['job_id']
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                rows = db.execute("SELECT detail_json FROM events WHERE job_id=? AND kind='fixture_stage_completed'", (job,)).fetchall()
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
            if envelope.get('kind') == 'fixture_stage_completed' and envelope.get('value', {}).get('stage') == stage:
                ref = {'path': str(path), 'sha256': sha256_file(path), 'size': path.stat().st_size}
                self.load(ref, expected=stage)
                found.append(ref)
        require(len(found) <= 1, 'STAGE_CONFLICTING_BOUNDARIES')
        return found[0] if found else None

    def complete(self, stage, record, *, parent=None, operations=()):
        previous = self.existing(stage)
        if previous is not None:
            return previous
        ordinal = STAGES.index(stage)
        if ordinal:
            self.load(parent, expected=STAGES[ordinal - 1])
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
            rows = db.execute('SELECT * FROM commands_v4 WHERE job_id=?', (context['job_id'],)).fetchall()
            for row in rows:
                receipt, sha = _authenticated_stored(db, self.client, row)
                require(receipt['api_outcome'] == 'success', 'STAGE_REQUEST_UNSUCCESSFUL')
                pins.append({'request_id': receipt['request_id'], 'sha256': sha})
        save_pin, saved = self._authenticate(record['save_result']['result'])
        require(any(a.get('sha256') == record['artifact']['sha256']
                    and Path(a['path']).resolve() == Path(record['artifact']['path']).resolve()
                    for a in saved['artifacts']), 'STAGE_SAVE_ARTIFACT_NOT_SIGNED')
        pins.append(save_pin)
        self._files(record)
        value = {**self._base(), 'stage': stage, 'stage_ordinal': ordinal,
                 'parent_stage_ref': parent, 'record': record, 'native_receipts': pins,
                 'fixture_complete': stage == 'VERIFIED'}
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
            _, _, parsed = _original(self.client, intent['request_id'])
            actual = dict(parsed.request_view['operation'])
            actual['kwargs'] = {k: v for k, v in actual['kwargs'].items() if k != '__marvd_guard_v3'}
            require(actual == operation, 'STAGE_PRIMITIVE_COMMAND_MISMATCH')
            _, result = self._authenticate({'request_id': intent['request_id']})
            yield result
            return
        require(getattr(self.session, '_fixture_request_anchor', None) is None, 'STAGE_PRIMITIVE_NESTED')
        def anchor(request):
            actual = request['operation']
            if actual['capability_id'] != operation['capability_id']:
                return
            require(not filename.exists(), 'STAGE_PRIMITIVE_ALREADY_ISSUED')
            ref = self._write('fixture_primitive', {**self._base(), 'key': list(key),
                'operation': operation, 'request_id': request['request_id'],
                'signed_request_sha256': digest(request)})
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
            if envelope.get('kind') == 'fixture_primitive' and envelope.get('value', {}).get('key') == list(key):
                ref = {'path': str(path), 'sha256': sha256_file(path)}
                self._load(ref, 'fixture_primitive')
                found.append(ref)
        require(len(found) <= 1, 'STAGE_PRIMITIVE_CONFLICT')
        return found[0] if found else None

    def call(self, key, operation, **options):
        with self.primitive(key, operation) as cached:
            return cached if cached is not None else self.session.call(operation, **options)

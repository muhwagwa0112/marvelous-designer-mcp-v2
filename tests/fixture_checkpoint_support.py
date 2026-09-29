"""Full offline v4 checkpoint contract for the existing scripted fixture job.

Only SDK IO is scripted. Production plugin readbacks/evaluation, transport signing,
stores, checkpoint capture and durable registration remain real.
"""

import hashlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from test_fabric_replace_readback import bindings as fixture_bindings
from test_ipc_v4 import SECRET, Harness

from marvd_mcp.broker.ownership import OwnershipStore, validate_policy_grant
from marvd_mcp.fabric_checkpoint import FabricCatalogCheckpoint
from marvd_mcp.shared.codec import NativeCodec, digest, verify
from marvd_mcp.shared.protocol import signed


class FixtureCheckpointTransport:
    def __init__(self, session, bridge, store, monkeypatch):
        self.session, self.bridge, self.store = session, bridge, store
        self.h = Harness(bridge.root, authority=str(store.root))
        store.claim_epoch()
        OwnershipStore(store).claim_leadership(
            self.h.identity.key, broker_instance_id=self.h.broker_id, epoch=1
        )
        session.instance = self.h.identity
        bridge.database, bridge.secret = self.h.database, SECRET
        bridge.config_sha256, bridge.session_id = 'c' * 64, str(uuid4())
        bridge.deployment = {
            'bundle_id': 'b' * 64
        }  # synthetic offline tuple, not an installed candidate
        bridge.verify_authority_root = lambda: store.root
        bridge.bindings = fixture_bindings()
        for name in ('list_fabrics', 'checkpoint'):
            binding = {
                'profile_id': 'test',
                'kind': 'workflow',
                'module': None,
                'function': None,
                'workflow': name,
                'effects': ['scene_read', 'file_write'] if name == 'checkpoint' else ['scene_read'],
                'return_rule': 'NonEmptyPath' if name == 'checkpoint' else 'GetterValue',
                'required_postconditions': ['artifact_presence'] if name == 'checkpoint' else [],
            }
            binding['contract_sha256'] = digest(binding)
            bridge.bindings['workflow.' + name] = binding
        path = Path(__file__).resolve().parents[1] / 'plugin/marvd_mcp_v3.py'
        spec = importlib.util.spec_from_file_location('marvd_mcp.fixture_integration_plugin', path)
        self.plugin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.plugin)
        self.active_path = None
        self.replace_changes = True
        self.drift_before_replace = False
        self.registration_before_replace = None
        self.properties = {'default': {'rollWidth': 44.0, 'styleChipList': []}}
        fabric = SimpleNamespace(
            GetFabricCount=lambda current: len(session.fabrics),
            GetFabricNameW=lambda index: session.fabrics[index]['name'],
            GetFabricInfo=lambda index: json.dumps(self.properties[session.fabrics[index]['name']]),
        )
        utility = SimpleNamespace(GetProjectFilePathW=lambda: self.active_path)
        original = self.plugin.importlib.import_module
        monkeypatch.setattr(
            self.plugin.importlib,
            'import_module',
            lambda name, *a, **k: (
                fabric
                if name == 'fabric_api'
                else utility
                if name == 'utility_api'
                else original(name, *a, **k)
            ),
        )
        self.fabric = fabric

    def emit(self, operation, callback, guard=None):
        h, bridge, session = self.h, self.bridge, self.session
        context = bridge.job_context
        binding = bridge.bindings[operation['capability_id']]
        guarded = (
            {**operation, 'kwargs': {**operation['kwargs'], '__marvd_guard_v3': guard}}
            if guard
            else operation
        )
        request = signed(
            {
                **h.request(),
                'session_id': bridge.session_id,
                'document_id': session.document_id,
                'contract_sha256': binding['contract_sha256'],
                'operation': guarded,
            },
            SECRET,
        )
        self.plugin._binding(request, bridge.bindings, 'test')
        observe = self.plugin._prepare_postcondition(
            operation,
            binding,
            {'artifact_roots': list(map(str, bridge.output_roots)), 'state_root': str(bridge.root)},
            execution_guard=guard,
        )

        def trigger(request_id, budget):
            with h.port.claim(request_id) as claimed:
                result = self.plugin._evaluate_call(
                    request, binding, callback, observe, NativeCodec()
                )
                result['evidence_origin'] = 'scripted'
                h.port.write_receipt(claimed, result)

        h.port.contract_sha256 = binding['contract_sha256']
        h.client.trigger = trigger
        permit = str(uuid4())
        return h.client.publish(
            request,
            fence_fields={
                'job_id': context['job_id'],
                'step_id': operation['capability_id'],
                'permit_id': permit,
                'document_generation': session.document_generation,
            },
            policy_hash=validate_policy_grant(context['policy_grant']),
            document_id=session.document_id,
            document_generation=session.document_generation,
            instance_process_key=session.instance.key,
            plugin_nonce=session.instance.plugin_session_nonce,
            job_id=context['job_id'],
            step_id=operation['capability_id'],
            permit_id=permit,
            timeout=5,
        )

    def call(self, operation, guard):
        function, args = operation['function'], operation['args']
        if function == 'ReplaceFabric' and self.drift_before_replace:
            Path(args[1]).write_bytes(b'changed after fixture source pin')

        def sdk():
            if function == 'GetFabricInfo':
                return self.fabric.GetFabricInfo(args[0])
            if function == 'ExportZFabW':
                path, index = Path(args[0]), args[1]
                name = self.session.fabrics[index]['name']
                path.write_text(json.dumps({'name': name, 'information': self.properties[name]}))
                return str(path)
            assert function == 'ReplaceFabric'
            records = list((self.store.root / 'fixture-checkpoints').glob('*.json'))
            assert len(records) == 1, 'mutation reached before durable checkpoint registration'
            envelope = json.loads(records[0].read_bytes())
            assert verify(envelope, SECRET)
            assert len(self.session.patterns) == 2
            assert all(
                row['fabric_index'] == args[0] and row['name'] for row in self.session.patterns
            )
            self.registration_before_replace = envelope
            assert (
                guard['fabric_source_sha256']
                == hashlib.sha256(Path(args[1]).read_bytes()).hexdigest()
            )
            if self.replace_changes:
                asset = Path(args[1]).read_bytes()
                if asset.startswith(b'{'):
                    source = json.loads(asset)
                    name = Path(args[1]).stem
                    self.session.fabrics[args[0]]['name'] = name
                    self.properties[name] = source['information']
                else:
                    self.properties[self.session.fabrics[args[0]]['name']]['rollWidth'] = 60.0
            return True

        return self.emit(operation, sdk, guard)

    def checkpoint(self):
        session, bridge = self.session, self.bridge
        snapshot = session.inspect().value
        self.emit(
            {
                'kind': 'workflow',
                'module': None,
                'function': None,
                'workflow': 'list_fabrics',
                'capability_id': 'workflow.list_fabrics',
                'args': [],
                'kwargs': {},
            },
            lambda: list(session.fabrics),
        )
        checkpoint_id = str(uuid4())
        catalog = FabricCatalogCheckpoint(session).capture(snapshot, checkpoint_id)
        path = bridge.root / 'checkpoints' / (checkpoint_id + '.zprj')
        path.parent.mkdir(parents=True, exist_ok=True)

        def sdk():
            path.write_bytes(b'scripted checkpoint bytes')
            self.active_path = str(path)
            return str(path)

        result = self.emit(
            {
                'kind': 'workflow',
                'module': None,
                'function': None,
                'workflow': 'checkpoint',
                'capability_id': 'workflow.checkpoint',
                'args': [],
                'kwargs': {'path': str(path)},
            },
            sdk,
        )
        return {
            'valid': True,
            'path': str(path),
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
            'document_id': session.document_id,
            'effect_state': result['effect_state'],
            'result': result,
            'instance': session.instance.to_dict(),
            'snapshot': snapshot,
            'fabric_catalog': catalog,
        }

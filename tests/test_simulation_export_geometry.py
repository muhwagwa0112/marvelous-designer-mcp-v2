"""Offline scripted SDK, actual signed v4 queue/export/parser; never native evidence."""

import hashlib
import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_ipc_v4 import SECRET, Harness, scripted_result

from marvd_mcp.artifacts.mesh_observation import read_obj_geometry
from marvd_mcp.domain_runtime import build_domain_factories
from marvd_mcp.presets.export_profiles import EXPORT_FIELD_TYPES, ExportError
from marvd_mcp.presets.simulation_profiles import SimulationProfile
from marvd_mcp.scene.snapshots import ObservedSnapshot
from marvd_mcp.shared.codec import NativeCodec, canonical_bytes
from marvd_mcp.shared.protocol import signed
from marvd_mcp.simulation_geometry import REMAINING, NativeObjGeometryObserver
from marvd_mcp.workflows.simulation import run_step_chunks

OBJ = 'o cloth\nv 0 0 0\nv 100 0 0\nv 0 150 0\nv 0 0 2\nf 1 2 3\nf -4 -2 -1\n'


class Session:
    evidence_origin = 'scripted'

    def __init__(self, tmp_path):
        self.h = Harness(tmp_path)
        (tmp_path / "outputs").mkdir()
        self.instance = self.h.identity
        self.document_id, self.document_generation = 'fixture-document', 3
        self.original_path = None
        self.fault = None
        self.calls = []
        options = {
            key: False if kind == 'bool' else 0 if kind == 'int' else 1.0
            for key, kind in EXPORT_FIELD_TYPES.items()
        }
        options.update(bExportGarment=True, bThin=True, scale=1.0, axisX=0, axisY=1, axisZ=2)
        self.config = {
            'profile': {
                'id': 'obj',
                'format': 'obj',
                'coordinates': {
                    'unit': 'declared-only',
                    'meters_per_unit': 0.001,
                    'scale': 1.0,
                    'axes': ['X', 'Y', 'Z'],
                    'native_axes': [0, 1, 2],
                    'invert': [False] * 3,
                    'evidence_id': 'not-calibrated',
                },
                'options': options,
                'required_level': 'structure',
                'require_uv': False,
                'require_materials': False,
                'material_scope': 'current_colorway',
                'expected_files': ['cloth.obj'],
            },
            'binding': {
                'approval_id': 'scripted-review',
                'runtime_fingerprint': 'a' * 64,
                'coordinate_evidence_id': 'not-calibrated',
                'option_fields': {'ImportExportOption': EXPORT_FIELD_TYPES},
            },
            'output_root': str(tmp_path / 'outputs'),
        }
        self.bridge = SimpleNamespace(
            root=tmp_path,
            secret=SECRET,
            session_id=str(uuid4()),
            config_sha256='c' * 64,
            verify_authority_root=lambda: self.h.authority,
            output_roots=[tmp_path / 'outputs'],
            format_inspectors={},
            observation_adapters={},
            domain_profiles={'export': {'obj': self.config}},
            bindings={
                cap: {'contract_sha256': 'd' * 64, 'runtime_fingerprint': 'a' * 64}
                for cap in ['api.export_api.ExportOBJW', 'api.utility_api.Simulate']
            },
            job_context={
                'job_id': str(uuid4()),
                'broker_instance_id': self.h.broker_id,
                'broker_epoch': 1,
            },
        )

    new_id = staticmethod(lambda: str(uuid4()))

    @contextmanager
    def writer(self):
        yield

    def inspect(self):
        return ObservedSnapshot(
            {
                'document_id': self.document_id,
                'runtime_fingerprint': 'a' * 64,
                'topology_epoch': 0,
                'patterns': [],
                'fabrics': [],
            },
            self,
        )

    def read(self, kind):
        # Existing export factory computes the runtime fingerprint; patched to this
        # fixture's fixed synthetic runtime identity in the environment fixture.
        return {}

    def call(self, operation, **kwargs):
        self.calls.append(operation)
        base = self.h.request()
        request = signed(
            {**base, 'session_id': self.bridge.session_id, 'operation': operation}, SECRET
        )
        job = self.bridge.job_context
        fields = {
            'job_id': job['job_id'],
            'step_id': operation['capability_id'],
            'permit_id': str(uuid4()),
            'document_generation': 3,
        }

        def trigger(request_id, budget):
            with self.h.port.claim(request_id) as claimed:
                result = scripted_result(request_id)
                if operation['function'] == 'ExportOBJW':
                    path = Path(operation['args'][0])
                    path.write_text(OBJ if self.fault != 'nonfinite' else OBJ.replace('100', 'nan'))
                    checksum = hashlib.sha256(path.read_bytes()).hexdigest()
                    result['result'] = NativeCodec().encode([str(path)])
                    result['artifacts'] = [
                        {
                            'path': str(path),
                            'verification_level': 'presence',
                            'sha256': '0' * 64 if self.fault == 'forgedhash' else checksum,
                        }
                    ]
                else:
                    result['result'] = NativeCodec().encode(
                        {
                            'native_return': True,
                            'postcondition': {
                                'adapter': 'fixed_steps_completed',
                                'completed_steps': operation['kwargs']['_steps'],
                                'observation_level': 'native_completion_contract',
                            },
                        }
                    )
                self.h.port.write_receipt(claimed, result)

        self.h.client.trigger = trigger
        result = self.h.publish(request, fence_fields=fields)
        if self.fault == 'receipt_signature' and operation['function'] == 'ExportOBJW':
            path = self.h.paths.file('receipts', result['request_id'])
            receipt = json.loads(path.read_bytes())
            receipt['signature'] = '0' * 64
            path.write_bytes(canonical_bytes(receipt))
        return result


@pytest.fixture
def setup(tmp_path, monkeypatch):
    session = Session(tmp_path)
    monkeypatch.setattr('marvd_mcp.domain_runtime.runtime_fingerprint', lambda runtime: 'a' * 64)
    export = build_domain_factories(session.bridge)['export'](session, 'obj')
    return session, NativeObjGeometryObserver(session, export, profile_config=session.config)


def test_real_export_queue_parser_complete_geometry_and_no_physical_promotion(setup):
    from copy import deepcopy

    from marvd_mcp.garment_sample_identity import (
        require_same_artifact_sample,
        same_artifact_sample,
        validate_artifact_sample,
    )

    session, observer = setup
    sample = observer(None)
    mesh = sample.evidence['mesh']
    assert mesh['vertices'] == [[0, 0, 0], [100, 0, 0], [0, 150, 0], [0, 0, 2]]
    assert mesh['faces'] == [[0, 1, 2], [0, 2, 3]] and mesh['extents'] == [100, 150, 2]
    assert mesh['finite'] and sample.source is session
    assert sample.evidence['evidence_origin'] == 'scripted'
    assert sample.evidence['collisions_clear'] is None and sample.evidence['remaining'] == list(
        REMAINING
    )
    ref = sample.evidence['export_request']
    assert Path(ref['receipt']['path']).is_file() and ref['command_sha256']
    assert len(session.calls) == 1
    with pytest.raises(ExportError, match='PHYSICAL_UNITS_AXES_UNQUALIFIED'):
        sample.physical_geometry()
    identity = validate_artifact_sample(sample.evidence['sample_identity'])
    assert identity['export_request']['request_id'] == ref['request_id']
    assert identity['artifact']['sha256'] == mesh['artifact']['sha256']
    assert identity['document_instance'] == sample.evidence['scope']['document_instance']
    assert identity['document_instance']['native_document_lifetime_verified'] is False
    generation = identity['correspondence_generation']
    assert (
        generation['generation'] == 0
        and generation['scope'] == 'managed_correspondence_invalidation'
    )
    assert (
        generation['physical_mesh_epoch_verified'] is False
        and generation['complete_remesh_detection'] is False
    )
    assert identity['claim_scope'] == 'serialized_artifact_geometry'
    assert identity['capture_consistency'] == 'unqualified'
    assert (
        identity['native_atomic_capture_verified'] is False and identity['native_revision'] is None
    )
    assert identity['live_repair_authority'] is False
    assert same_artifact_sample(identity, deepcopy(identity))
    second = observer(None)
    other = second.evidence['sample_identity']
    assert len(session.calls) == 2
    assert other['artifact']['sha256'] == identity['artifact']['sha256']
    assert (
        other['acquisition_id'] != identity['acquisition_id']
        and other['sample_id'] != identity['sample_id']
    )
    assert not same_artifact_sample(identity, other)
    with pytest.raises(ValueError, match='SEPARATE_EXPORTS_ARE_NOT_ONE_ARTIFACT_SAMPLE'):
        require_same_artifact_sample(identity, other)
    with pytest.raises(ValueError, match='ARTIFACT_SAMPLE_V2_REQUIRED'):
        validate_artifact_sample({'schema_version': 1, 'sample_id': identity['sample_id']})


def test_parent_measurement_stage_refuses_missing_qualification_and_scripted_native_spoof(
    tmp_path, monkeypatch
):
    """Negative real queue/export integration; the SDK and qualification are scripted."""
    from copy import deepcopy

    from marvd_mcp.garment_observation import GarmentMeasurementObserver
    from marvd_mcp.garment_quality import canonical_vertices
    from marvd_mcp.shared.codec import digest
    from marvd_mcp.workflows.recipes import StageExecutionContext

    session = Session(tmp_path)
    # A mislabeled host object must not upgrade the authenticated scripted result.
    session.evidence_origin = 'md_native'
    snapshot = {
        'document_id': session.document_id,
        'instance': session.instance.to_dict(),
        'runtime_fingerprint': 'a' * 64,
        'provenance': 'native_observation',
        'topology_epoch': 0,
        'document_epoch': 3,
        'mesh_epoch': 2,
        'fabrics': [],
        'patterns': [
            {
                'ref': 'native-panel',
                'index': 0,
                'name': 'AvatarMisleadingName',
                'resolution': 'resolved',
            }
        ],
        'avatars': [
            {'ref': 'native-avatar', 'index': 0, 'name': 'avatar', 'resolution': 'resolved'}
        ],
    }
    monkeypatch.setattr(session, 'inspect', lambda: ObservedSnapshot(deepcopy(snapshot), session))
    monkeypatch.setattr(
        session, 'writer', lambda: (_ for _ in ()).throw(AssertionError('nested writer'))
    )
    stage_calls = []

    def stage_call(key, operation, **options):
        context.require(session)
        stage_calls.append(key)
        return session.call(operation, **options)

    context = StageExecutionContext(
        session,
        SimpleNamespace(call=stage_call),
        object(),
        {'valid': True},
        (),
        {'operations': [], 'effect_state': 'none'},
        (digest(snapshot['instance']), session.document_id),
        indices={'panel': 0},
    )
    configs = {}
    for role in ('garment', 'avatar'):
        config = deepcopy(session.config)
        config['profile']['coordinates']['unit'] = 'mm'
        config['profile']['options'].update(
            bExportGarment=role == 'garment',
            bExportAvatar=role == 'avatar',
            bIncludeHiddenObject=True,
        )
        configs[role] = config
    observer = GarmentMeasurementObserver(
        session, garment_config=configs['garment'], avatar_config=configs['avatar']
    )
    job = SimpleNamespace(recipe_runner=SimpleNamespace(session=session))
    plan = SimpleNamespace(
        plan_id='negative-stage',
        spec=SimpleNamespace(panels=[SimpleNamespace(id='panel')], avatar_ref='avatar'),
    )
    missing = observer.phase_handler(job, plan, context)
    assert missing['reason_code'] == 'MEASUREMENT_COORDINATE_AND_SELECTION_QUALIFICATION_REQUIRED'
    assert (
        missing['effect_state'] == 'none'
        and missing['native_started'] is False
        and not session.calls
    )
    _, scope = observer._snapshot(context)
    # This shape is deliberately supplied by test code, never an installed qualifier.
    witness = [{'evidence_id': 'negative-test-not-physical-qualification'}]
    qualification = {
        'contract': 'thin_unwelded_measurement_v1',
        'scope': scope,
        'profiles': {role: digest(config) for role, config in configs.items()},
        'evidence_id': 'negative-test',
        'validation_receipts': witness,
        'coordinates': {
            'route': 'independent_meter_reference_3d',
            'units': 'mm',
            'axis_transform': [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
            'basis': 'right_handed_x_right_y_forward_z_up',
            'physical_units_verified': True,
            'axis_basis_verified': True,
            'evidence_id': 'negative-test',
            'validation_receipts': witness,
        },
        'roles': {
            role: {
                'targets': [
                    {
                        'target_id': target,
                        'native_ref': native,
                        'native_index': 0,
                        'native_name': name,
                        'selected': True,
                    }
                ],
                'mapping_route': 'whole_single_native_target',
                'native_export_scope': 'full_native_role_catalog',
                'coverage': 'entire_export_faces',
                'selection_validation_receipts': witness,
                'unwelded_validation_receipts': witness,
            }
            for role, target, native, name in (
                ('garment', 'panel', 'native-panel', 'AvatarMisleadingName'),
                ('avatar', 'avatar', 'native-avatar', 'avatar'),
            )
        },
    }
    observer.qualification = ObservedSnapshot(qualification, session)
    rejected = observer.phase_handler(job, plan, context)
    assert rejected['reason_code'] == 'MEASUREMENT_AUTHENTICATED_NATIVE_EVIDENCE_REQUIRED'
    assert rejected['quality_state'] == 'unknown' and rejected['status'] == 'unverified'
    assert rejected['effect_state'] == 'applied' and rejected['native_started'] is True
    assert len(stage_calls) == len(session.calls) == 1  # No second export or retry after refusal.
    assert stage_calls[0][-1] == 'garment'
    assert observer.records[0]['export']['evidence_origin'] == 'md_native'
    # The signed receipt wins over the spoofed session-level label above.
    assert observer.records[0]['export']['native_result']['evidence_origin'] == 'scripted'
    session.fault = 'receipt_signature'
    plan.plan_id = 'negative-tampered-receipt'
    tampered = observer.phase_handler(job, plan, context)
    assert tampered['status'] == 'unknown_outcome' and tampered['effect_state'] == 'unknown'
    assert tampered['native_started'] is None and 'SIGNATURE_INVALID' in tampered['reason_code']
    assert len(stage_calls) == len(session.calls) == 2
    # Pure partitioning of parsed test bytes does not establish native authority.
    # Misleading labels still follow the explicit qualified mapping, not prefixes.
    path = tmp_path / 'partition-input.obj'
    path.write_text(
        'o AvatarMisleadingName\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n'
        'o GarmentMisleadingName\nv 2 0 0\nv 3 0 0\nv 2 1 0\nf 4 5 6\n'
    )
    selection = {
        'mapping_route': 'qualified_native_obj_scopes',
        'targets': [
            {
                'target_id': 'panel',
                'selected': True,
                'obj_scope': {'object': 'AvatarMisleadingName', 'groups': []},
            },
            {
                'target_id': 'unselected',
                'selected': False,
                'obj_scope': {'object': 'GarmentMisleadingName', 'groups': []},
            },
        ],
    }
    coordinates = {
        **qualification['coordinates'],
        'units': 'cm',
        'axis_transform': [[1, 0, 0], [0, 0, 1], [0, 1, 0]],
    }
    partitions = observer._partition(read_obj_geometry(path), coordinates, selection)
    assert set(partitions) == {'panel'} and partitions['panel']['source_face_indices'] == [0]
    assert partitions['panel']['vertices'] == [[0, 0, 0], [10, 0, 0], [0, 0, 10]]
    assert (
        canonical_vertices(
            partitions['panel']['vertices'], partitions['panel']['coordinate_provenance']
        )
        == partitions['panel']['vertices']
    )
    assert (
        partitions['panel']['index_scope']
        == 'single_export_indices_not_temporal_or_rest_correspondence'
    )
    assert observer.admits(partitions) is False
    assert observer.admits({'identity_verified': True}) is False


@pytest.mark.parametrize(
    'fault',
    [
        'forgedhash',
        'nonfinite',
        'receipt_signature',
        'foreign_job',
        'foreign_document',
        'profile_scope',
        'receipt_hash',
        'options',
    ],
)
def test_untrusted_export_observation_refused(setup, fault):
    session, observer = setup
    session.fault = fault
    original = observer.export

    def export(payload):
        result = original(payload)
        if fault == 'foreign_job':
            session.bridge.job_context['job_id'] = str(uuid4())
        if fault == 'foreign_document':
            session.document_id = 'foreign-document'
        if fault == 'receipt_hash':
            result['native_result']['receipt_ref']['receipt_hash'] = '0' * 64
        if fault == 'options':
            observer.options[0]['fields']['scale'] = 2.0
        return result

    observer.export = export
    if fault == 'profile_scope':
        observer.config['binding']['runtime_fingerprint'] = 'b' * 64
    reason = {
        'forgedhash': 'ARTIFACT_HASH_MISMATCH',
        'nonfinite': 'EXPORT_BUNDLE_INCOMPLETE',
        'receipt_signature': 'SIGNATURE_INVALID',
        'foreign_job': 'RECEIPT_SCOPE_MISMATCH',
        'foreign_document': 'DOCUMENT_CHANGED',
        'profile_scope': 'PROFILE_SCOPE_MISMATCH',
        'receipt_hash': 'RECEIPT_HASH_MISMATCH',
        'options': 'EXPORT_OPTIONS_MISMATCH',
    }[fault]
    with pytest.raises(ValueError, match=reason):
        observer(None)
    assert len(session.calls) == (0 if fault == 'profile_scope' else 1)


@pytest.mark.parametrize('mode', ['fixed_steps', 'observed_settling'])
def test_simulation_collects_baseline_and_request_bound_mesh_without_settling(setup, mode):
    session, observer = setup
    profile = SimulationProfile(
        'one',
        'preview',
        mode,
        1,
        1,
        1,
        5,
        **(
            {'settling_metric': 'max_vertex_displacement_m', 'settling_threshold_m': 0.001}
            if mode == 'observed_settling'
            else {}
        ),
    )
    bindings = SimpleNamespace(
        operation=lambda role, values: {
            'kind': 'api',
            'capability_id': 'api.utility_api.Simulate',
            'module': 'utility_api',
            'function': 'Simulate',
            'workflow': None,
            'args': [],
            'kwargs': {'_steps': values['steps']},
        }
    )
    result = run_step_chunks(session, bindings, profile, [1], geometry_observer=observer)
    assert result['completed_steps'] == 1 and len(result['geometry_samples']) == 2
    assert (
        result['geometry_samples'][1]['simulation_request']['request_id']
        == result['attempted_chunks'][0]['result']['request_id']
    )
    assert result['settled'] is None
    assert result['status'] == ('completed' if mode == 'fixed_steps' else 'budget_exhausted')
    if mode == 'observed_settling':
        assert result['settling_state'] == 'export_geometry_only'


def test_simulation_export_failure_stops_before_solver(setup):
    session, observer = setup
    session.fault = 'forgedhash'
    p = SimulationProfile('one', 'preview', 'fixed_steps', 1, 1, 1, 5)
    result = run_step_chunks(session, None, p, [1], geometry_observer=observer)
    assert result['status'] == 'failed' and result['completed_steps'] == 0
    assert result['reason_code'] == 'SIMULATION_GEOMETRY_ARTIFACT_HASH_MISMATCH'
    assert len(result['geometry_exports']) == 1 and len(session.calls) == 1


def test_parser_rejects_nonfinite_and_bounds(tmp_path):
    path = tmp_path / 'cloth.obj'
    path.write_text(OBJ)
    with pytest.raises(ExportError, match='VERTEX_LIMIT'):
        read_obj_geometry(path, max_vertices=3)
    path.write_text(OBJ.replace('150', 'inf'))
    with pytest.raises(ExportError, match='NONFINITE'):
        read_obj_geometry(path)


def test_installed_domain_factory_builds_working_observer(setup, monkeypatch):
    session, _ = setup
    from test_v3_simulation import binding_map

    from marvd_mcp.workflows.simulation import SimulationRunner

    roles = binding_map()
    session.bridge.domain_profiles['simulation'] = {
        'bounded': {
            'roles': {},
            'arrangement_observer': 'existing-arrangement',
            'geometry_observer': {'kind': 'native_obj_export', 'export_profile_id': 'obj'},
            'runtime': {
                'runtime_fingerprint': roles.runtime_fingerprint,
                'backend': 'current',
                'evidence_id': 'scripted',
            },
            'profile': {
                'id': 'bounded',
                'purpose': 'preview',
                'mode': 'fixed_steps',
                'total_steps': 1,
                'chunk_steps': 1,
                'max_call_steps': 1,
                'timeout': 5,
            },
        }
    }
    session.bridge.observation_adapters['existing-arrangement'] = lambda *args: None
    monkeypatch.setattr('marvd_mcp.adapters.simulation.NativeBindingMap', lambda *args: roles)
    made = []

    def capture(*args, **kwargs):
        runner = SimulationRunner(*args, **kwargs)
        made.append(runner)
        return runner

    monkeypatch.setattr('marvd_mcp.workflows.simulation.SimulationRunner', capture)
    build_domain_factories(session.bridge)['simulation'](session, 'bounded')
    sample = made[0].geometry_observer(None)
    assert sample.evidence['mesh']['vertex_count'] == 4


def test_request_from_wrong_capability_refused_before_export(setup):
    session, observer = setup
    first = observer(None)
    with pytest.raises(ExportError, match='RECEIPT_SCOPE_MISMATCH'):
        observer(first.evidence['export_request']['request_id'])
    assert len(session.calls) == 1


def test_cancel_before_export_and_legacy_fixed_observer_unchanged(setup):
    session, observer = setup
    p = SimulationProfile('one', 'preview', 'fixed_steps', 1, 1, 1, 5)
    cancelled = run_step_chunks(
        session, None, p, [1], geometry_observer=observer, cancel=lambda: True
    )
    assert cancelled['status'] == 'cancelled' and not session.calls
    from test_v3_simulation import ScriptedSession, binding_map

    legacy = ScriptedSession()

    def forbidden(request_id):
        raise AssertionError('legacy fixed-steps observer must not be called')

    result = run_step_chunks(legacy, binding_map(), p, [1], geometry_observer=forbidden)
    assert result['completed_steps'] == 1 and result['status'] == 'completed'

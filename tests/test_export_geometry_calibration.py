"""Actual geometry calculations over scripted signed exports; no native qualification."""

from copy import deepcopy
from pathlib import Path

import pytest
import test_simulation_export_geometry as transport

from marvd_mcp.domain_runtime import build_domain_factories
from marvd_mcp.export_geometry_calibration import compare_export_frames
from marvd_mcp.presets.export_profiles import ExportError
from marvd_mcp.simulation_geometry import NativeObjGeometryObserver

# Shared pytest fixtures, registered in this module under their own names.
setup = transport.setup

POINTS = [[1, 2, 3], [101, 2, 3], [1, 152, 3], [1, 2, 23]]
FACES = [[0, 1, 2], [0, 2, 3], [0, 3, 1], [1, 3, 2]]
OPTIONS = dict(
    scale=1.0,
    axisX=0,
    axisY=1,
    axisZ=2,
    bInvertX=False,
    bInvertY=False,
    bInvertZ=False,
    bExportGarment=True,
)
TARGET = {**OPTIONS, 'scale': 2.0, 'axisX': 2, 'axisY': 0, 'axisZ': 1, 'bInvertX': True}


def mesh(points=POINTS):
    return {'vertices': deepcopy(points), 'faces': deepcopy(FACES)}


def transform(value, options, reorder=False):
    result = deepcopy(value)
    result['vertices'] = [
        [
            point[options['axis' + axis]]
            * options['scale']
            * (-1 if options['bInvert' + axis] else 1)
            for axis in 'XYZ'
        ]
        for point in value['vertices']
    ]
    if reorder:
        result['vertices'] = list(reversed(result['vertices']))
        result['faces'] = [
            [len(value['vertices']) - 1 - i for i in reversed(face)] for face in value['faces']
        ]
    return result


def obj(value):
    return (
        '\n'.join(
            ['v ' + ' '.join(map(str, v)) for v in value['vertices']]
            + ['f ' + ' '.join(str(i + 1) for i in face) for face in value['faces']]
        )
        + '\n'
    )


def test_relative_transform_measured_with_reordered_vertices_not_physical_ids():
    observed = compare_export_frames(mesh(), transform(mesh(), TARGET, True), OPTIONS, TARGET)
    assert observed['reference_to_target_indices'] == [3, 2, 1, 0]
    assert observed['permutation'] == [2, 0, 1] and observed['factors'] == [-2, 2, 2]
    assert observed['max_coordinate_error'] == 0
    assert not any(
        observed[k]
        for k in (
            'absolute_units_verified',
            'world_axes_verified',
            'temporal_correspondence_verified',
            'collision_verified',
            'continuity_verified',
        )
    )


@pytest.mark.parametrize(
    'fault,reason',
    [
        ('duplicate', 'CORRESPONDENCE'),
        ('planar', '3D_EXCITATION'),
        ('tilted_plane', 'NONCOPLANAR'),
        ('symmetric', 'AXIS_SYMMETRY'),
        ('nonfinite', 'VERTICES_INVALID'),
        ('missing', 'VERTEX_COUNT'),
        ('topology', 'TOPOLOGY'),
        ('options', 'NONFRAME_OPTIONS'),
        ('no_change', 'NO_FRAME_EXCITATION'),
        ('wrong_transform', 'CORRESPONDENCE'),
    ],
)
def test_calibration_refuses_unsupported_geometry_and_claims(fault, reason):
    reference = mesh()
    target_options = dict(TARGET)
    if fault == 'duplicate':
        reference['vertices'].append(list(reference['vertices'][0]))
    if fault == 'planar':
        for row in reference['vertices']:
            row[2] = 3
    if fault == 'tilted_plane':
        reference['vertices'] = [[1, 2, 8], [101, 2, 208], [1, 152, 458], [41, 42, 208]]
    if fault == 'symmetric':
        reference['vertices'] = [[1, 1, 1], [2, 1, 1], [1, 2, 1], [1, 1, 2]]
    if fault == 'options':
        target_options['bExportGarment'] = False
    if fault == 'no_change':
        target_options = dict(OPTIONS)
    target = transform(reference, target_options)
    if fault == 'nonfinite':
        target['vertices'][0][0] = float('nan')
    if fault == 'missing':
        target['vertices'].pop()
    if fault == 'topology':
        target['faces'].pop()
    if fault == 'wrong_transform':
        target['vertices'][0][0] += 1
    with pytest.raises(ExportError, match=reason):
        compare_export_frames(reference, target, OPTIONS, target_options)


def configured(setup, monkeypatch, *, avatar=False):
    session, _ = setup
    reference_config = deepcopy(session.config)
    target_config = deepcopy(session.config)
    for config, options in ((reference_config, OPTIONS), (target_config, TARGET)):
        config['profile']['options'].update(options)
        config['profile']['options'].update(bExportAvatar=avatar, bExportGarment=not avatar)
        config['profile']['coordinates'].update(
            scale=options['scale'],
            native_axes=[options['axis' + a] for a in 'XYZ'],
            invert=[options['bInvert' + a] for a in 'XYZ'],
        )
    session.bridge.domain_profiles['export'].update(ref=reference_config, target=target_config)
    original = session.call

    def call(operation, **kwargs):
        if operation['function'] == 'ExportOBJW':
            options = operation['args'][1]['fields']
            monkeypatch.setattr(
                transport, 'OBJ', obj(transform(mesh(), options, reorder=options['scale'] == 2.0))
            )
        return original(operation, **kwargs)

    session.call = call
    factories = build_domain_factories(session.bridge)
    kind = 'avatar' if avatar else 'garment'
    reference = NativeObjGeometryObserver(
        session,
        factories['export'](session, 'ref'),
        profile_config=reference_config,
        target_kind=kind,
    )
    target = NativeObjGeometryObserver(
        session,
        factories['export'](session, 'target'),
        profile_config=target_config,
        target_kind=kind,
        calibration_reference=reference,
    )
    return session, reference, target


@pytest.mark.parametrize('avatar', [False, True])
def test_signed_acquisition_connector_and_physical_refusal(setup, monkeypatch, avatar):
    session, reference, target = configured(setup, monkeypatch, avatar=avatar)
    sample = target(None)
    calibration = target.calibration
    assert len(session.calls) == 2 and len(target.records) == 2
    assert calibration['state'] == 'relative_frame_measured' and calibration['target_kind'] == (
        'avatar' if avatar else 'garment'
    )
    assert calibration['reference']['receipt_hash'] and calibration['target']['receipt_hash']
    assert calibration['evidence_origin'] == 'scripted'
    assert (
        not calibration['absolute_units_verified']
        and not calibration['loaded_avatar_pose_verified']
    )
    with pytest.raises(ExportError, match='PHYSICAL_UNITS_AXES_UNQUALIFIED'):
        sample.physical_geometry()


def test_no_arbitrary_metadata_calibration_or_cross_target_adoption(setup, monkeypatch):
    session, reference, target = configured(setup, monkeypatch)
    with pytest.raises(ExportError, match='SESSION_OR_TARGET_MISMATCH'):
        target.calibrate({'verified': True, 'meters_per_unit': 0.001})
    reference.target_kind = 'avatar'
    with pytest.raises(ExportError, match='SESSION_OR_TARGET_MISMATCH'):
        target.calibrate(reference)
    assert not session.calls


def test_source_drift_during_second_export_refused(setup, monkeypatch):
    session, reference, target = configured(setup, monkeypatch)
    original = target.export

    def export(payload):
        result = original(payload)
        path = Path(reference.records[-1]['geometry']['mesh']['artifact']['path'])
        path.write_text(obj(transform(mesh(), TARGET)))
        return result

    target.export = export
    with pytest.raises(ExportError, match='ACQUISITION_CHANGED'):
        target(None)
    assert target.calibration is None and len(session.calls) == 2


def test_calibration_is_emitted_in_simulation_report_without_settling(setup, monkeypatch):
    from types import SimpleNamespace

    from marvd_mcp.presets.simulation_profiles import SimulationProfile
    from marvd_mcp.workflows.simulation import run_step_chunks

    session, _, target = configured(setup, monkeypatch)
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
    p = SimulationProfile(
        'one',
        'preview',
        'observed_settling',
        1,
        1,
        1,
        5,
        settling_metric='max_vertex_displacement_m',
        settling_threshold_m=0.001,
    )
    report = run_step_chunks(session, bindings, p, [1], geometry_observer=target)
    assert report['completed_steps'] == 1 and report['settled'] is None
    assert report['export_coordinate_calibration']['state'] == 'relative_frame_measured'
    assert len(session.calls) == 4  # two baseline exports, one solver call, one after export
    assert report['settling_state'] == 'export_geometry_only'

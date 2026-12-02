"""Real OBJ parsing and numeric rest mapping; no live MD qualification."""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from test_garment_compiler import observations, specimen

from marvd_mcp.artifacts.mesh_observation import read_obj_geometry
from marvd_mcp.artifacts.paths import InspectionLimits
from marvd_mcp.garment_observation import GarmentMeasurementObserver
from marvd_mcp.garment_quality import acquire_rest_correspondence, evaluate
from marvd_mcp.garment_rest import RestCaptureUnavailable, _source_paths
from marvd_mcp.garment_uv_rest import GarmentUVRestObserver, map_uv_panel, material_positions
from marvd_mcp.scene.snapshots import ObservedSnapshot
from marvd_mcp.settling_observation import ConvergenceTracker
from marvd_mcp.shared.codec import digest
from marvd_mcp.simulation_geometry import _geometry_evidence_digest
from marvd_mcp.workflows.garment import compile_garment_spec


def panel(tmp_path):
    path = tmp_path / 'surface.obj'
    path.write_text(
        'o Front\nv 0 0 0\nv 10 0 0\nv 10 10 0\nv 0 10 0\n'
        'vt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nvt 0 0\n'
        'vn 0 1 0\nf 1/1/1 2/2/1 3/3/1\nf 1/5/1 3/3/1 4/4/1\n'
    )
    raw = read_obj_geometry(path, require_uv=True)
    selection = {
        'mapping_route': 'whole_single_native_target',
        'targets': [{'target_id': 'front', 'selected': True, 'native_ref': 'front-ref'}],
    }
    coordinates = {
        'units': 'mm',
        'axis_transform': [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        'basis': 'right_handed_x_right_y_forward_z_up',
    }
    mesh = GarmentMeasurementObserver._partition(raw, coordinates, selection)['front']
    proof = {
        'uv_to_pattern_mm': [[10, 0, 0], [0, 10, 0]],
        'orientation': 'preserved',
        'native_contours_mm': [[[0, 0], [10, 0], [10, 10], [0, 10]]],
        'tolerance_mm': 0.001,
        'source_paths_sha256': 'observed-paths',
        'native_target': mesh['native_target'],
        'validation_receipts': [{'native_geometry': 'test-boundary'}],
        'grainline': {
            'vector_rest2d': [0, 1],
            'validation_receipts': [{'native_grain': 'test-boundary'}],
        },
    }
    return mesh, proof


def test_same_file_corners_feed_installed_rest_source_and_artifact_bound_quality(tmp_path):
    mesh, row = panel(tmp_path)
    assert (
        len(mesh['texture_coordinates']) == 5
    )  # A v index does not collapse its independent vt indices.
    assert mesh['face_corners'][0][0] == [0, 0, 0]
    assert mesh['face_corners'][1][0] == [0, 4, 0]
    assert mesh['source_normals'] == mesh['normals'] == [[0, 1, 0]]
    raw_mesh = read_obj_geometry(mesh['source_artifact']['path'], require_uv=True)
    rotated = GarmentMeasurementObserver._partition(
        raw_mesh,
        {'units': 'cm', 'axis_transform': [[1, 0, 0], [0, 0, -1], [0, 1, 0]]},
        {'mapping_route': 'whole_single_native_target', 'targets': [mesh['native_target']]},
    )['front']
    assert rotated['normals'] == [[0, 0, 1]]  # A direction rotates without unit scaling.
    assert rotated['source_normals'] == [[0, 1, 0]]
    assert mesh['uv_semantics_qualified'] is False
    capabilities, avatar = observations()
    plan = compile_garment_spec(specimen(), capabilities, avatar)
    row['source_paths_sha256'] = digest(_source_paths(plan.recipe.patterns[0]))
    session = SimpleNamespace(evidence_origin='md_native')
    measurement = object.__new__(GarmentMeasurementObserver)
    measurement.session, measurement.configs, measurement.limits = (
        session,
        {'garment': {}, 'avatar': {}},
        InspectionLimits(),
    )
    scope = {
        'document_id': 'document',
        'document_epoch': 1,
        'mesh_epoch': 2,
        'instance': {'pid': 123},
        'runtime_fingerprint': 'current-build',
    }
    measurement._snapshot = lambda _: ({}, deepcopy(scope))
    raw = {
        'scope': scope,
        'measurement_profiles': {k: digest(v) for k, v in measurement.configs.items()},
        'garments': {'front': mesh},
        'avatar_required': False,
        'identity_verified': True,
        'document_id': 'document',
        'document_epoch': 1,
        'mesh_epoch': 2,
        'build_key': 'current-build',
        'source_receipts': [{'export': 'test-boundary'}],
        'artifacts': {'garment': mesh['source_artifact']},
        'remaining': ['REST_CORRESPONDENCE_UNAVAILABLE'],
    }
    measurement._admitted_observation = raw
    measurement._admitted_sha256 = _geometry_evidence_digest(raw, measurement.limits)
    qualification = {
        'contract': 'same_export_uv_rest_v1',
        'scope': scope,
        'profiles': raw['measurement_profiles'],
        'calibration_id': 'independent-test-calibration',
        'validation_receipts': [{'qualification': 'test-boundary'}],
        'transform_validation_receipts': [{'uv_to_native_mm': 'test-boundary'}],
        'panels': {'front': row},
        'sample_artifact_sha256': mesh['source_artifact']['sha256'],
    }
    source = GarmentUVRestObserver(
        session,
        measurement,
        qualification_observer=lambda context, observation: ObservedSnapshot(
            deepcopy(qualification), session
        ),
    )
    measurement.set_rest_source(source)
    context = SimpleNamespace(require=lambda _: None)
    source.capture(context, plan)
    result = measurement.attach_correspondence(raw, context=context, plan=plan)
    rest, reason = acquire_rest_correspondence(result)
    assert reason is None and rest['claim_scope'] == 'serialized_artifact_geometry'
    assert rest['live_revision_verified'] is False
    assert result['garments']['front']['grainline'] == [0, 1]
    profile = {
        'id': 'explicit-test',
        'metrics': {'warp_strain_p95': {'unit': 'ratio', 'min': -0.001, 'max': 0.001}},
    }
    quality = evaluate(result, profile)
    assert quality['quality_state'] == 'pass'
    changed = deepcopy(result)
    changed['artifacts']['garment']['sha256'] = '0' * 64
    assert acquire_rest_correspondence(changed)[1] == 'REST_SOURCE_ARTIFACT_CHANGED'
    qualification['sample_artifact_sha256'] = '0' * 64
    with pytest.raises(RestCaptureUnavailable, match='SAMPLE_BINDING'):
        source.current(raw, context=context)
    qualification['sample_artifact_sha256'] = mesh['source_artifact']['sha256']
    del qualification['panels']['front']['grainline']
    result = source.attach(raw, context=context)
    assert 'grainline' not in result['garments']['front']  # UV axis cannot supply material grain.
    assert evaluate(result, profile)['quality_state'] == 'unknown'


def test_uv_geometry_refuses_bad_scale_mirror_coverage_overlap_and_remaps_material_samples(
    tmp_path,
):
    mesh, proof = panel(tmp_path)
    rest = map_uv_panel(mesh, proof)
    for modify, reason in (
        (lambda q: q['uv_to_pattern_mm'][0].__setitem__(0, 20), 'OUTSIDE|BOUNDARY'),
        (lambda q: q['uv_to_pattern_mm'][0].__setitem__(0, -10), 'ORIENTATION'),
    ):
        wrong = deepcopy(proof)
        modify(wrong)
        with pytest.raises(RestCaptureUnavailable, match=reason):
            map_uv_panel(mesh, wrong)
    missing = deepcopy(mesh)
    missing['face_corners'][0][0][1] = None
    with pytest.raises(RestCaptureUnavailable, match='CORNER_INDEX'):
        map_uv_panel(missing, proof)
    hole = deepcopy(mesh)
    hole['faces'].pop()
    hole['face_corners'].pop()
    with pytest.raises(RestCaptureUnavailable, match='COVERAGE'):
        map_uv_panel(hole, proof)
    overlap = deepcopy(mesh)
    overlap['faces'].append(overlap['faces'][0])
    overlap['face_corners'].append(overlap['face_corners'][0])
    with pytest.raises(RestCaptureUnavailable, match='OVERLAPPING'):
        map_uv_panel(overlap, proof)
    points = [[2, 2], [8, 7]]
    initial = material_positions(mesh, rest, points)
    remeshed = deepcopy(mesh)
    remeshed['vertices'] = [
        [0, 10, 0.01],
        [10, 10, 0.01],
        [10, 0, 0.01],
        [0, 0, 0.01],
        [5, 5, 0.01],
    ]
    remeshed['faces'] = [[3, 2, 4], [2, 1, 4], [1, 0, 4], [0, 3, 4]]
    remeshed['texture_coordinates'] = [[0, 1], [1, 1], [1, 0], [0, 0], [0.5, 0.5]]
    remeshed['face_corners'] = [[[i, i, None] for i in face] for face in remeshed['faces']]
    fresh_rest = map_uv_panel(
        remeshed, proof
    )  # New corresponding UV/geometry proof is still required upstream.
    current = material_positions(remeshed, fresh_rest, points)
    assert initial == [[2, 2, 0], [8, 7, 0]]
    for actual, expected in zip(current, [[2, 2, 0.01], [8, 7, 0.01]], strict=True):
        assert actual == pytest.approx(expected)
    tracker = ConvergenceTracker(
        {
            'minimum_interval_seconds': 1,
            'displacement_mm': 0.1,
            'metric_deltas': {'warp_strain_p95': 0.01},
            'consecutive': 2,
        }
    )
    domain = digest(points)

    def sample(n, positions, topology):
        return {
            'convergence': {
                'positions_mm': positions,
                'topology_sha256': topology,
                'temporal_identity_route': 'qualified_material_coordinates_v1',
                'material_sample_domain_sha256': domain,
                'temporal_correspondence_sha256': domain,
                'source_receipts': [{'export': n}],
                'sample_id': str(n),
                'document_id': 'd',
                'document_epoch': 1,
                'completed_steps': n,
                'observed_monotonic': n,
            },
            'quality': {
                'metrics': [
                    {
                        'name': 'warp_strain_p95',
                        'value': 0,
                        'availability': 'observed',
                        'coverage': 1,
                        'source_receipts': [{'strain': n}],
                    }
                ]
            },
        }

    assert (
        tracker.append(sample(1, initial, 'two-triangles'))['reason_code']
        == 'CONVERGENCE_BASELINE_ONLY'
    )
    assert tracker.append(sample(2, current, 'four-triangles'))['displacement_mm'] == pytest.approx(
        0.01
    )
    assert tracker.append(sample(3, current, 'four-triangles'))['converged'] is True
    tampered = sample(4, current, 'four-triangles')
    tampered['convergence']['material_sample_domain_sha256'] = 'different-material-positions'
    assert tracker.append(tampered)['converged'] is None


def test_material_lookup_retains_all_samples_on_a_larger_tessellation():
    # 2,048 faces/samples exceed the old quadratic comparison cap. The spatial
    # lookup still checks all material samples and ambiguous boundary matches.
    vertices, faces, triangles, points = [], [], [], []
    for x in range(32):
        for y in range(32):
            start = len(vertices)
            square = [[x, y], [x + 1, y], [x + 1, y + 1], [x, y + 1]]
            vertices.extend([p + [0.02] for p in square])
            for ids in ((0, 1, 2), (0, 2, 3)):
                faces.append([start + i for i in ids])
                triangle = [square[i] for i in ids]
                triangles.append(triangle)
                points.append([sum(p[k] for p in triangle) / 3 for k in range(2)])
    positions = material_positions(
        {'vertices': vertices, 'faces': faces}, {'face_rest2d': triangles}, points
    )
    assert len(positions) == 2048
    assert all(
        actual == pytest.approx(point + [0.02])
        for actual, point in zip(positions, points, strict=True)
    )


def test_v2_signed_exports_measure_same_file_without_fictional_native_epochs(tmp_path, monkeypatch):
    import test_simulation_export_geometry as boundary

    from marvd_mcp.shared.protocol import signed
    from marvd_mcp.workflows.recipes import StageExecutionContext

    result = boundary.scripted_result
    monkeypatch.setattr(
        boundary,
        'scripted_result',
        lambda request_id: {**result(request_id), 'evidence_origin': 'md_native'},
    )
    session = boundary.Session(tmp_path)
    session.evidence_origin = 'md_native'
    snapshot = {
        'document_id': session.document_id,
        'instance': session.instance.to_dict(),
        'runtime_fingerprint': 'a' * 64,
        'provenance': 'native_observation',
        'topology_epoch': 1,
        'patterns': [{'ref': 'front-ref', 'index': 0, 'name': 'Front', 'resolution': 'resolved'}],
        'avatars': [{'ref': 'avatar-ref', 'index': 0, 'name': 'Avatar', 'resolution': 'resolved'}],
    }
    session.inspect = lambda: ObservedSnapshot(deepcopy(snapshot), session)
    session.writer = lambda: (_ for _ in ()).throw(AssertionError('nested writer'))
    request, active = session.h.request, {}
    session.h.request = lambda: signed(
        {**request(), 'contract_sha256': active['contract']}, boundary.SECRET
    )
    calls = []

    def call(key, operation, **options):
        calls.append(key)
        active['contract'] = session.bridge.bindings[operation['capability_id']]['contract_sha256']
        session.h.port.contract_sha256 = active['contract']
        monkeypatch.setattr(
            boundary,
            'OBJ',
            'o Surface\nv 0 0 0\nv 10 0 0\nv 10 10 0\nv 0 10 0\n'
            'vt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nf 1/1 2/2 3/3\nf 1/1 3/3 4/4\n',
        )
        return session.call(operation, **options)

    context = StageExecutionContext(
        session,
        SimpleNamespace(call=call),
        object(),
        {'valid': True},
        (),
        {},
        (digest(snapshot['instance']), session.document_id),
        indices={'front': 0},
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
    measurement = GarmentMeasurementObserver(
        session, garment_config=configs['garment'], avatar_config=configs['avatar']
    )
    with pytest.raises(ValueError, match='NATIVE_EPOCH'):
        measurement._snapshot(context)
    _, scope = measurement._snapshot(context, artifact_scope=True)
    receipt = [{'offline_source_boundary': 'not installed host calibration'}]
    qualification = {
        'contract': 'thin_unwelded_measurement_v2',
        'scope': scope,
        'claim_scope': 'serialized_artifact_geometry',
        'live_repair_authority': False,
        'profiles': {k: digest(v) for k, v in configs.items()},
        'evidence_id': 'offline-v2',
        'validation_receipts': receipt,
        'coordinates': {
            'route': 'independent_meter_reference_3d',
            'physical_units_verified': True,
            'axis_basis_verified': True,
            'units': 'mm',
            'axis_transform': [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
            'basis': 'right_handed_x_right_y_forward_z_up',
            'validation_receipts': receipt,
            'evidence_id': 'offline',
        },
        'roles': {
            role: {
                'targets': [
                    {
                        'target_id': name,
                        'native_index': 0,
                        'native_ref': name + '-ref',
                        'native_name': name.title(),
                        'selected': True,
                    }
                ],
                'mapping_route': 'whole_single_native_target',
                'native_export_scope': 'full_native_role_catalog',
                'coverage': 'entire_export_faces',
                'selection_validation_receipts': receipt,
                'unwelded_validation_receipts': receipt,
            }
            for role, name in (('garment', 'front'), ('avatar', 'avatar'))
        },
    }
    measurement.qualification_observer = lambda ctx: ObservedSnapshot(
        deepcopy(qualification), session
    )
    plan = compile_garment_spec(specimen(), *observations())
    row = {
        'uv_to_pattern_mm': [[10, 0, 0], [0, 10, 0]],
        'orientation': 'preserved',
        'native_contours_mm': [[[0, 0], [10, 0], [10, 10], [0, 10]]],
        'tolerance_mm': 0.001,
        'source_paths_sha256': digest(_source_paths(plan.recipe.patterns[0])),
        'native_target': qualification['roles']['garment']['targets'][0],
        'validation_receipts': receipt,
        'grainline': {'vector_rest2d': [0, 1], 'validation_receipts': receipt},
    }

    def rest_proof(ctx, observation):
        return ObservedSnapshot(
            {
                'contract': 'same_export_uv_rest_v2',
                'scope': scope,
                'profiles': qualification['profiles'],
                'calibration_id': 'offline-calibration',
                'validation_receipts': receipt,
                'transform_validation_receipts': receipt,
                'panels': {'front': row},
                'sample_artifact_sha256': None
                if observation is None
                else observation['artifacts']['garment']['sha256'],
                'sample_id': None
                if observation is None
                else observation['sample_identities']['garment']['sample_id'],
            },
            session,
        )

    rest = GarmentUVRestObserver(session, measurement, qualification_observer=rest_proof)
    measurement.set_rest_source(rest)
    captured = rest.phase_handler(SimpleNamespace(garment_observer=measurement), plan, context)
    assert captured['status'] == 'ok' and calls == []
    raw = measurement.observe(context, expected_panels=['front'], avatar_ref='avatar')
    observation = measurement.attach_correspondence(raw, context=context, plan=plan)
    assert observation['document_epoch'] is None and observation['mesh_epoch'] is None
    assert (
        observation['sample_identities']['garment']['sample_id']
        != observation['sample_identities']['avatar']['sample_id']
    )
    profile = {
        'id': 'artifact-only',
        'metrics': {'warp_strain_p95': {'unit': 'ratio', 'max': 0.001}},
    }
    quality = evaluate(observation, profile)
    assert (
        quality['quality_state'] == 'pass'
        and quality['claim_scope'] == 'serialized_artifact_geometry'
    )
    assert quality['live_repair_authority'] is False
    profile['metrics']['thin_surface_collision'] = {'unit': 'boolean', 'max': 0}
    quality = evaluate(observation, profile)
    collision = next(m for m in quality['metrics'] if m['name'] == 'thin_surface_collision')
    assert (
        collision['verdict'] == 'unknown'
        and collision['reason_code'] == 'SEPARATE_EXPORTS_ARE_NOT_ONE_ARTIFACT_SAMPLE'
    )
    assert quality['quality_state'] == 'unknown'
    stale = deepcopy(observation)
    stale['rest_correspondence']['sample_id'] = stale['sample_identities']['avatar']['sample_id']
    assert acquire_rest_correspondence(stale)[1] == 'REST_ACQUISITION_BINDING_REQUIRED'
    assert len(calls) == 2

"""Real OpenUSD parser on authored fixtures; this is not MD recording evidence."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

pytest.importorskip('pxr.Sdf')
from pxr import Gf, Sdf, Vt

from marvd_mcp.adapters.animation import compile_animation_range, verify_time_samples
from marvd_mcp.adapters.usd_cache import UsdExportCacheReader
from marvd_mcp.artifacts.usd_cache import read_usd_cache
from marvd_mcp.presets.export_profiles import ExportError
from marvd_mcp.presets.simulation_profiles import SimulationError


def fixture(path, times=(0, 1, 2), rate=24):
    layer = Sdf.Layer.CreateNew(str(path))
    if rate is not None:
        layer.timeCodesPerSecond = rate
    prim = Sdf.CreatePrimInLayer(layer, '/Cloth')
    prim.specifier, prim.typeName = Sdf.SpecifierDef, 'Mesh'
    points = Sdf.AttributeSpec(prim, 'points', Sdf.ValueTypeNames.Point3fArray)
    Sdf.AttributeSpec(prim, 'faceVertexCounts', Sdf.ValueTypeNames.IntArray).default = Vt.IntArray(
        [3]
    )
    Sdf.AttributeSpec(prim, 'faceVertexIndices', Sdf.ValueTypeNames.IntArray).default = Vt.IntArray(
        [0, 1, 2]
    )
    for time in times:
        layer.SetTimeSample(
            points.path,
            time,
            Vt.Vec3fArray([Gf.Vec3f(0, 0, time), Gf.Vec3f(1, 0, time), Gf.Vec3f(0, 1, time)]),
        )
    layer.Save()
    return layer


@pytest.mark.parametrize('suffix', ['usda', 'usdc'])
def test_authored_samples_flow_to_existing_continuity_verifier(tmp_path, suffix):
    path = tmp_path / ('cache.' + suffix)
    fixture(path)
    session = SimpleNamespace(bridge=SimpleNamespace(output_roots=(tmp_path,)))
    recording_id, stop_id = str(uuid4()), str(uuid4())
    observation = UsdExportCacheReader(session, mesh_paths=['/Cloth'])(path, recording_id, stop_id)
    result = verify_time_samples(
        compile_animation_range(0, 2, fps=24),
        observation,
        source=session,
        recording_id=recording_id,
        stop_request_id=stop_id,
        topology_policy='fixed',
    )
    assert result['complete'] is True
    assert observation.time_samples_seconds == (0, 1 / 24, 2 / 24)
    assert len(set(observation.topology_hashes)) == 1


def test_authored_gap_is_not_filled_with_interpolation(tmp_path):
    path = tmp_path / 'gap.usda'
    fixture(path, times=(0, 2))
    session = SimpleNamespace(bridge=SimpleNamespace(output_roots=(tmp_path,)))
    recording_id, stop_id = str(uuid4()), str(uuid4())
    observed = UsdExportCacheReader(session, mesh_paths=['/Cloth'])(path, recording_id, stop_id)
    assert observed.recorded_frame_count == 2
    with pytest.raises(SimulationError, match='CACHE_GAP_OR_RANGE_MISMATCH'):
        verify_time_samples(
            compile_animation_range(0, 2, fps=24),
            observed,
            source=session,
            recording_id=recording_id,
            stop_request_id=stop_id,
            topology_policy='fixed',
        )


@pytest.mark.parametrize(
    'change,reason',
    [
        ('shrink', 'USD_CACHE_FACE_INDEX_OUT_OF_RANGE'),
        ('nonfinite', 'USD_CACHE_POINTS_INVALID'),
    ],
)
def test_static_topology_reuse_still_checks_later_point_samples(tmp_path, change, reason):
    path = tmp_path / 'later-invalid.usda'
    layer = fixture(path)
    values = [Gf.Vec3f(0, 0, 2), Gf.Vec3f(1, 0, 2), Gf.Vec3f(0, 1, 2)]
    if change == 'shrink':
        values.pop()
    else:
        values[0] = Gf.Vec3f(float('nan'), 0, 2)
    layer.SetTimeSample(Sdf.Path('/Cloth.points'), 2, Vt.Vec3fArray(values))
    layer.Save()
    with pytest.raises(ExportError, match=reason):
        read_usd_cache(path, mesh_paths=('/Cloth',))


def test_rate_must_be_authored_and_external_layers_are_not_composed(tmp_path):
    path = tmp_path / 'no-rate.usda'
    layer = fixture(path, rate=None)
    with pytest.raises(ExportError):
        read_usd_cache(path, mesh_paths=('/Cloth',))
    layer.timeCodesPerSecond = 24
    layer.subLayerPaths = ['missing-layer.usda']
    layer.Save()
    with pytest.raises(ExportError):
        read_usd_cache(path, mesh_paths=('/Cloth',))


def test_a_static_pose_repeated_over_time_is_not_a_cache_animation(tmp_path):
    """R03 negative 1: valid schedule and topology, one pose at every time sample."""
    moving, static = tmp_path / 'moving.usda', tmp_path / 'static.usda'
    fixture(moving)
    layer = Sdf.Layer.CreateNew(str(static))
    layer.timeCodesPerSecond = 24
    prim = Sdf.CreatePrimInLayer(layer, '/Cloth')
    prim.specifier, prim.typeName = Sdf.SpecifierDef, 'Mesh'
    points = Sdf.AttributeSpec(prim, 'points', Sdf.ValueTypeNames.Point3fArray)
    Sdf.AttributeSpec(prim, 'faceVertexCounts', Sdf.ValueTypeNames.IntArray).default = Vt.IntArray(
        [3]
    )
    Sdf.AttributeSpec(prim, 'faceVertexIndices', Sdf.ValueTypeNames.IntArray).default = Vt.IntArray(
        [0, 1, 2]
    )
    for time in (0, 1, 2):
        layer.SetTimeSample(
            points.path,
            time,
            Vt.Vec3fArray([Gf.Vec3f(0, 0, 0), Gf.Vec3f(1, 0, 0), Gf.Vec3f(0, 1, 0)]),
        )
    layer.Save()
    measured = read_usd_cache(moving, mesh_paths=('/Cloth',))['motion']['/Cloth']
    assert measured['distinct_point_samples'] == 3 and measured['max_point_delta_from_first'] == 2.0
    assert (
        read_usd_cache(static, mesh_paths=('/Cloth',))['motion']['/Cloth']['distinct_point_samples']
        == 1
    )
    session = SimpleNamespace(bridge=SimpleNamespace(output_roots=(tmp_path,)))
    with pytest.raises(ValueError, match='USD_CACHE_ANIMATION_STATIC'):
        UsdExportCacheReader(session, mesh_paths=['/Cloth'])(static, str(uuid4()), str(uuid4()))

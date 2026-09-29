"""Raw OBJ acquisition from real files; labels/UVs carry no native identity claim."""

import hashlib
from dataclasses import replace

import pytest
import test_simulation_export_geometry as scripted

from marvd_mcp.artifacts.formats import inspect_obj
from marvd_mcp.artifacts.mesh_observation import read_obj_geometry
from marvd_mcp.artifacts.paths import InspectionLimits
from marvd_mcp.presets.export_profiles import ExportError

# Shared pytest fixtures, registered in this module under their own names.
setup = scripted.setup

OBJ = '''mtllib cloth.mtl
o panel-A
g front left
v 0 0 0
v 1 0 0
v 0 1 0
v 0 0 1
vt 0 0
vt 1 0
vt 0 1
vt 0.5 0.5 0.25
vn 0 0 1
usemtl fabric-A
f -4/-4/-1 -3/-3/-1 -2/-2/-1
o panel-B
g back seam
usemtl fabric-B
f 1/4/1 3/3/1 4/2/1
g
f 1/1/1 4/4/1 2/2/1
'''


def write(tmp_path, text=OBJ):
    path = tmp_path / 'cloth.obj'
    path.write_text(text, encoding='utf-8')
    return path


def test_complete_corners_scopes_and_seam_indices_are_preserved(tmp_path):
    path = write(tmp_path)
    value = read_obj_geometry(path, require_uv=True)
    assert value['artifact']['sha256'] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert len(value['vertices']) == 4 and len(value['texture_coordinates']) == 4
    assert value['texture_coordinates'][3] == [0.5, 0.5, 0.25] and value['normals'] == [[0, 0, 1]]
    assert value['face_corners'][0] == [[0, 0, 0], [1, 1, 0], [2, 2, 0]]
    # Same position at a UV seam keeps distinct corner-UV references, never welded.
    assert value['face_corners'][1][0] == [0, 3, 0]
    assert value['face_scopes'] == [
        {'object': 'panel-A', 'groups': ['front', 'left'], 'material': 'fabric-A'},
        {'object': 'panel-B', 'groups': ['back', 'seam'], 'material': 'fabric-B'},
        {'object': 'panel-B', 'groups': [], 'material': 'fabric-B'},
    ]
    assert value['material_libraries'] == ['cloth.mtl']
    assert {'record': 'g', 'values': [], 'face_offset': 2} in value['scope_records']
    assert not value['uv_semantics_qualified'] and not value['native_pattern_binding_verified']
    assert 'raw_geometry' not in inspect_obj(path, InspectionLimits()).details


@pytest.mark.parametrize(
    'corner', ['0/1/1', '1/0/1', '1/5/1', '1/-5/1', '1/1/2', '5/1/1', '1/1/', '1///1']
)
def test_malformed_or_out_of_range_refs_refused(tmp_path, corner):
    path = write(tmp_path, OBJ.replace('-4/-4/-1', corner))
    with pytest.raises(ExportError, match='OBJ_FACE_INDEX'):
        read_obj_geometry(path)


@pytest.mark.parametrize('text', ['vt nan 0', 'vt 0 inf', 'vn 0 0 -inf', 'v nan 0 0'])
def test_all_coordinate_channels_must_be_finite(tmp_path, text):
    with pytest.raises(ExportError, match='NONFINITE'):
        read_obj_geometry(write(tmp_path, text + '\n' + OBJ))


def test_absent_uv_and_normal_are_explicit_and_required_uv_refuses(tmp_path):
    path = write(tmp_path, 'v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n')
    raw = read_obj_geometry(path)
    assert raw['face_corners'] == [[[0, None, None], [1, None, None], [2, None, None]]]
    assert not raw['all_faces_have_uv']
    with pytest.raises(ExportError, match='REQUIRED_UV_MISSING'):
        read_obj_geometry(path, require_uv=True)


def test_uv_negative_indices_resolve_at_each_face_not_end_of_file(tmp_path):
    path = write(tmp_path, OBJ + 'vt 77\n')
    raw = read_obj_geometry(path)
    assert raw['face_corners'][0][0][1] == 0
    assert raw['texture_coordinates'][-1] == [77]


@pytest.mark.parametrize(
    'kwargs',
    [
        {'max_vertices': 3},
        {'max_texcoords': 3},
        {'max_normals': 0},
        {'max_faces': 2},
        {'max_face_corners': 8},
        {'limits': replace(InspectionLimits(), max_total_bytes=10)},
        {'limits': replace(InspectionLimits(), max_text_bytes=10)},
        {'limits': replace(InspectionLimits(), max_records=4)},
        {'limits': replace(InspectionLimits(), max_line_bytes=4)},
    ],
)
def test_existing_and_added_limits_fail_closed(tmp_path, kwargs):
    with pytest.raises(ExportError):
        read_obj_geometry(write(tmp_path), **kwargs)


def test_file_drift_during_shared_parser_is_rejected(tmp_path, monkeypatch):
    from marvd_mcp.artifacts import formats

    path = write(tmp_path)
    original = formats.text_lines

    def changing(source, limits):
        yield from original(source, limits)
        source.write_text(OBJ.replace('vt 1 0', 'vt 2 0'), encoding='utf-8')

    monkeypatch.setattr(formats, 'text_lines', changing)
    with pytest.raises(ExportError, match='CHANGED_DURING_INSPECTION'):
        read_obj_geometry(path)


def test_signed_export_observer_exposes_original_uv_and_corner_data(setup, monkeypatch):
    session, observer = setup
    # Material closure is not this fixture's concern; keep complete OBJ UV/scope records.
    text = (
        '\n'.join(line for line in OBJ.splitlines() if not line.startswith(('mtllib', 'usemtl')))
        + '\n'
    )
    monkeypatch.setattr(scripted, 'OBJ', text)
    sample = observer(None)
    assert sample.evidence['mesh']['face_corners'][1][0] == [0, 3, 0]
    assert sample.evidence['mesh']['face_scopes'][0]['groups'] == ['front', 'left']
    assert sample.evidence['export_request']['receipt_hash'] and len(session.calls) == 1


def test_observer_requires_uv_when_installed_profile_requires_it(setup):
    session, observer = setup
    observer.profile = replace(observer.profile, require_uv=True)
    with pytest.raises(ExportError, match='REQUIRED_UV_MISSING'):
        observer(None)


@pytest.mark.parametrize('mode', ['items', 'bytes'])
def test_repeated_large_scope_is_bounded_not_amplified_per_face(tmp_path, mode):
    text = 'v 0 0 0\nv 1 0 0\nv 0 1 0\n'
    if mode == 'items':
        text += 'g a b c d e f g h i j\n' + 'f 1 2 3\n' * 4
        kwargs = {'max_face_corners': 12}
    else:
        text += 'g ' + ('name' * 100) + '\n' + 'f 1 2 3\n' * 4
        kwargs = {'limits': replace(InspectionLimits(), max_text_bytes=1000)}
    with pytest.raises(ExportError, match='SCOPE_LIMIT'):
        read_obj_geometry(write(tmp_path, text), **kwargs)

"""Fixed Blender-side motion-source measurement (run by MotionSourceSampler only).

Reads one FBX exactly as authored (no axis reinterpretation, animation enabled) and reports
the armature/bone inventory, the imported rest pose, the action's own frame range and fps and
pose samples of the measured rig. Nothing here claims how Marvelous Designer loads the file;
the parent compares these source facts with the loaded motion it observes separately.
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from fractions import Fraction
from pathlib import Path

SAMPLE_COUNT = 3


class _Refusal(Exception):
    """A measured property of the source; reported in the response, not as a crash."""


def _import_motion(bpy, source):
    # Animation stays enabled: a motion source without its action is not a motion source.
    bpy.ops.import_scene.fbx(
        filepath=str(source),
        global_scale=1.0,
        use_manual_orientation=False,
        use_anim=True,
        use_image_search=False,
        use_subsurf=False,
        use_custom_normals=False,
        ignore_leaf_bones=False,
        bake_space_transform=False,
        automatic_bone_orientation=False,
    )


def _flatten_matrix(matrix):
    return [float(value) for row in matrix for value in row]


def _fps(scene):
    rate = Fraction(int(scene.render.fps), int(scene.render.fps_base or 1))
    if rate <= 0:
        raise ValueError('MOTION_SOURCE_FPS_UNOBSERVED')
    return rate


def _sample_frames(start, end, count):
    if end <= start:
        raise ValueError('MOTION_SOURCE_RANGE_EMPTY')
    if count < 2:
        raise ValueError('MOTION_SOURCE_SAMPLE_COUNT_INVALID')
    span = end - start
    frames = sorted({int(round(start + span * index / (count - 1))) for index in range(count)})
    if len(frames) != count:
        return list(range(int(start), int(end) + 1))
    return frames


def _pose_rows(bpy, armature, frames):
    scene = bpy.context.scene
    bones = sorted(bone.name for bone in armature.data.bones)
    samples = []
    for frame in frames:
        scene.frame_set(frame)
        bpy.context.view_layer.update()
        poses = []
        for name in bones:
            pose = armature.pose.bones[name]
            location, rotation, scale = pose.matrix.decompose()
            values = (
                [float(location[axis]) for axis in range(3)]
                + [float(rotation[axis]) for axis in range(4)]
                + [float(scale[axis]) for axis in range(3)]
            )
            if any(not math.isfinite(value) for value in values):
                raise ValueError('MOTION_SOURCE_POSE_NONFINITE')
            poses.append({'bone': name, 'matrix': _flatten_matrix(pose.matrix), 'values': values})
        samples.append({'frame': frame, 'poses': poses})
    return bones, samples


def _distinct(samples):
    """Whether the sampled poses actually differ over the action's own range."""
    baseline = samples[0]['poses']
    for sample in samples[1:]:
        for before, after in zip(baseline, sample['poses'], strict=False):
            if before['bone'] != after['bone']:
                raise ValueError('MOTION_SOURCE_BONE_ORDER_UNSTABLE')
            if any(
                abs(a - b) > 1e-6 for a, b in zip(before['matrix'], after['matrix'], strict=False)
            ):
                return True
    return False


def main():
    import bpy

    arguments = sys.argv[sys.argv.index('--') + 1 :]
    if len(arguments) != 2:
        raise ValueError('Two measurement file paths required')
    request_path, response_path = map(Path, arguments)
    request = json.loads(request_path.read_text(encoding='utf-8'))
    source = Path(request['source'])
    before_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    if before_hash != request['source_sha256'] or source.suffix.lower() != '.' + request['format']:
        raise ValueError('MOTION_SOURCE_INPUT_CHANGED')
    if request['format'] != 'fbx':
        raise ValueError('MOTION_SOURCE_FORMAT_UNSUPPORTED')
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _import_motion(bpy, source)
    # File units are read from FBX metadata, not inferred from a person's size or
    # from armature matrices (which can carry an additional object transform).
    from io_scene_fbx import parse_fbx

    tree, _ = parse_fbx.parse(str(source))
    unit_values = [
        row.props[4]
        for settings in tree.elems
        if settings.id == b'GlobalSettings'
        for properties in settings.elems
        if properties.id == b'Properties70'
        for row in properties.elems
        if row.id == b'P' and len(row.props) >= 5 and row.props[0] == b'UnitScaleFactor'
    ]
    file_unit_cm = unit_values[0] if len(unit_values) == 1 else None
    # A source that cannot carry a motion is a measured refusal, so the parent can name it.
    try:
        armatures = [obj for obj in bpy.context.scene.objects if obj.type == 'ARMATURE']
        if not armatures:
            raise _Refusal('MOTION_SOURCE_NO_ARMATURE')
        if len(armatures) != 1:
            raise _Refusal('MOTION_SOURCE_ARMATURE_AMBIGUOUS')
        armature = armatures[0]
        animation = armature.animation_data
        action = animation.action if animation is not None else None
        if action is None:
            if (request.get('mode') or 'clip') != 'pose':
                raise _Refusal('MOTION_SOURCE_NO_ACTION')
            # Pose mode reads the rig's own current pose(s): a host export of a loaded motion
            # carries the pose without necessarily carrying an action to play it back.
            frames = [
                int(value) for value in (request.get('frames') or [bpy.context.scene.frame_current])
            ]
            if not frames or len(set(frames)) != len(frames):
                raise _Refusal('MOTION_SOURCE_POSE_FRAME_INVALID')
            start = end = None
        else:
            start, end = (float(value) for value in action.frame_range)
            frames = _sample_frames(start, end, int(request.get('sample_count') or SAMPLE_COUNT))
        rate = _fps(bpy.context.scene)
        bones, samples = _pose_rows(bpy, armature, frames)
    except _Refusal as stop:
        if hashlib.sha256(source.read_bytes()).hexdigest() != before_hash:
            raise ValueError('MOTION_SOURCE_INPUT_CHANGED') from None
        refusal = {
            'nonce': request['nonce'],
            'source_sha256': before_hash,
            'format': 'fbx',
            'blender_version': bpy.app.version_string,
            'refusal': str(stop),
            'measurement_scope': 'source_property_refusal_before_any_motion_fact',
        }
        with response_path.open('x', encoding='utf-8') as stream:
            json.dump(
                refusal, stream, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True
            )
        return
    rest = [
        {
            'bone': bone.name,
            'parent': bone.parent.name if bone.parent else None,
            'matrix_local': _flatten_matrix(bone.matrix_local),
        }
        for bone in sorted(armature.data.bones, key=lambda bone: bone.name)
    ]
    bpy.context.scene.frame_set(frames[0])
    graph = bpy.context.evaluated_depsgraph_get()
    unit_length = float(bpy.context.scene.unit_settings.scale_length)
    minimum, maximum, vertex_count, surface_area = [math.inf] * 3, [-math.inf] * 3, 0, 0.0
    for obj in bpy.context.scene.objects:
        if obj.type != 'MESH':
            continue
        evaluated = obj.evaluated_get(graph)
        vertex_count += len(evaluated.data.vertices)
        if vertex_count > 250_000:
            raise ValueError('MOTION_SOURCE_MESH_VERTEX_LIMIT')
        points = []
        for vertex in evaluated.data.vertices:
            point = evaluated.matrix_world @ vertex.co
            points.append(tuple(float(v) * unit_length for v in point))
            for axis in range(3):
                value = float(point[axis]) * unit_length
                if not math.isfinite(value):
                    raise ValueError('MOTION_SOURCE_WORLD_COORDINATE_NONFINITE')
                minimum[axis], maximum[axis] = min(minimum[axis], value), max(maximum[axis], value)
        evaluated.data.calc_loop_triangles()
        for triangle in evaluated.data.loop_triangles:
            a, b, c = (points[i] for i in triangle.vertices)
            u, v = [b[i] - a[i] for i in range(3)], [c[i] - a[i] for i in range(3)]
            cross = (
                u[1] * v[2] - u[2] * v[1],
                u[2] * v[0] - u[0] * v[2],
                u[0] * v[1] - u[1] * v[0],
            )
            surface_area += math.sqrt(sum(value * value for value in cross)) / 2
    world_geometry = (
        None
        if not vertex_count
        else {
            'frame': frames[0],
            'vertex_count': vertex_count,
            'minimum_m': minimum,
            'maximum_m': maximum,
            'extents_m': [b - a for a, b in zip(minimum, maximum, strict=False)],
            'surface_area_m2': surface_area,
            'scope': 'Blender FBX importer world coordinates times scene unit scale; Z-up',
        }
    )
    if hashlib.sha256(source.read_bytes()).hexdigest() != before_hash:
        raise ValueError('MOTION_SOURCE_INPUT_CHANGED')
    result = {
        'nonce': request['nonce'],
        'source_sha256': before_hash,
        'format': 'fbx',
        'blender_version': bpy.app.version_string,
        'import_axes': 'auto_detected_by_importer',
        'file_unit_cm': file_unit_cm,
        'world_geometry': world_geometry,
        'mode': request.get('mode') or 'clip',
        'armature': armature.name,
        'bone_count': len(bones),
        'bones': bones,
        'rest': rest,
        'action': action.name if action is not None else None,
        'frame_start': start,
        'frame_end': end,
        'fps_numerator': rate.numerator,
        'fps_denominator': rate.denominator,
        'sample_frames': [sample['frame'] for sample in samples],
        'sample_seconds': [float(Fraction(sample['frame']) / rate) for sample in samples],
        'samples': samples,
        'distinct_pose': _distinct(samples),
        'measurement_scope': 'imported_armature_rest_pose_and_sampled_armature_space_pose_matrices',
        'animation_scope': 'action_frame_range_and_scene_fps_only_no_curve_interpolation_claim',
    }
    with response_path.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True)


main()

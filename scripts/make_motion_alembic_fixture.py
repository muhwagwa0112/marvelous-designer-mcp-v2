"""Owned short motion fixture in Alembic, the animation-carrying format this runtime exports.

Measured 2026-09-29: MD's ImportFBXW loads the FBX mesh and rig as an avatar but leaves no
animation anywhere observable (empty animation list, sentinel layer ranges, frame independent
pose and mesh exports, recording that creates no layer). Alembic is the one format this runtime
imports (ImportAlembic) and exports (ExportAlembicW) that carries animation samples, so the same
fixed rig (root/mid/tip) is also written as .abc. `--static` omits the keys and `--constant`
keys one pose, exactly like the FBX fixture, so the source-side refusals stay comparable.
"""
import math
import sys
from pathlib import Path

import bpy
from mathutils import Quaternion, Vector


def _keyed(rig, bone_name, axis, amplitude, frames):
    pose_bone = rig.pose.bones[bone_name]
    pose_bone.rotation_mode = 'QUATERNION'
    direction = Vector((1.0 if index == axis else 0.0 for index in range(3)))
    for frame in (0, frames // 2, frames):
        angle = amplitude * math.sin(math.pi * frame / frames)
        pose_bone.rotation_quaternion = Quaternion((1.0, *direction)).copy()
        pose_bone.rotation_quaternion.rotate(Quaternion(direction, angle))
        pose_bone.keyframe_insert('rotation_quaternion', frame=frame)
        pose_bone.keyframe_insert('location', frame=frame)


def _mesh_only(output, frames, constant):
    """Baked mesh cache: no armature at all, so the archive is a garment cache, not a rig."""
    import bpy

    bpy.ops.mesh.primitive_plane_add(size=0.2, location=(0.0, 0.0, 0.1))
    mesh = bpy.context.active_object
    mesh.name = 'MotionSheet'
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.subdivide(number_cuts=4)
    bpy.ops.object.mode_set(mode='OBJECT')
    base = [vertex.co.copy() for vertex in mesh.data.vertices]
    mesh.shape_key_add(name='base', from_mix=False)
    bend = mesh.shape_key_add(name='bend', from_mix=False)
    for index, vertex in enumerate(mesh.data.vertices):
        height = max(0.0, base[index].z)
        angle = 0.6 * (height / 0.2) if constant is False else 0.0
        point = base[index].copy()
        point.y += math.sin(angle) * (height + 0.02)
        point.z = 0.02 + math.cos(angle) * (height + 0.02)
        bend.data[index].co = point
    bend.value = 0.0
    bend.keyframe_insert('value', frame=0)
    bend.value = 0.0 if constant else 1.0
    bend.keyframe_insert('value', frame=frames // 2)
    bend.value = 0.0
    bend.keyframe_insert('value', frame=frames)
    bpy.context.view_layer.objects.active = mesh
    bpy.ops.wm.alembic_export(filepath=str(output), start=0, end=frames,
                              export_hair=False, export_particles=False)
    print('WROTE', output, 'mesh-only', 'constant' if constant else 'keyed')


def main():
    flags = {'--static', '--constant', '--mesh-only'}
    arguments = [value for value in sys.argv[sys.argv.index('--') + 1:] if value not in flags]
    output = Path(arguments[0])
    frames = int(arguments[1]) if len(arguments) > 1 else 24
    static = '--static' in sys.argv
    constant = '--constant' in sys.argv
    if '--mesh-only' in sys.argv:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.render.fps = 24
        scene.render.fps_base = 1.0
        scene.frame_start, scene.frame_end = 0, frames
        _mesh_only(output, frames, constant)
        return
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = 24
    scene.render.fps_base = 1.0
    scene.frame_start, scene.frame_end = 0, frames
    armature = bpy.data.armatures.new('MotionRig')
    rig = bpy.data.objects.new('MotionRig', armature)
    scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    previous = None
    for index, name in enumerate(('root', 'mid', 'tip')):
        bone = armature.edit_bones.new(name)
        bone.head = (0.0, 0.0, 0.1 * index)
        bone.tail = (0.0, 0.0, 0.1 * (index + 1))
        bone.parent = previous
        previous = bone
    bpy.ops.object.mode_set(mode='OBJECT')
    if not static:
        for bone_name, axis, amplitude in (('root', 2, 0.0), ('mid', 0, 0.6), ('tip', 1, 0.35)):
            _keyed(rig, bone_name, axis, 0.0 if constant else amplitude, frames)
    bpy.ops.mesh.primitive_plane_add(size=0.2, location=(0.0, 0.0, 0.1))
    mesh = bpy.context.active_object
    mesh.name = 'MotionSheet'
    subdivision = mesh.modifiers.new('Subdivision', 'SUBSURF')
    subdivision.levels = 3
    bpy.ops.object.select_all(action='DESELECT')
    mesh.select_set(True)
    rig.select_set(True)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.parent_set(type='ARMATURE_AUTO')
    bpy.ops.wm.alembic_export(filepath=str(output), start=0, end=frames,
                              export_hair=False, export_particles=False)
    print('WROTE', output, 'static' if static else ('constant' if constant else 'keyed'))


main()

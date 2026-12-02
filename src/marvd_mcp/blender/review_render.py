"""Quick review renders of an MD OBJ export: blender -b -P review_render.py -- <obj> <prefix>"""

import json
import sys
from pathlib import Path

import bpy
from mathutils import Vector

args = sys.argv[sys.argv.index('--') + 1 :]
obj, prefix = Path(args[0]), args[1]
manifest = {}
if '--manifest' in args:
    index = args.index('--manifest')
    manifest = json.loads(Path(args[index + 1]).read_text(encoding='utf-8'))
    del args[index : index + 2]
out = obj.parent
scene = bpy.context.scene
for o in list(scene.objects):
    bpy.data.objects.remove(o, do_unlink=True)
scene.render.engine = 'BLENDER_EEVEE_NEXT'
scene.render.resolution_x, scene.render.resolution_y = 800, 1000
scene.view_settings.view_transform = 'Standard'
scene.world = bpy.data.worlds.new('w')
scene.world.use_nodes = True
bg = scene.world.node_tree.nodes['Background']
bg.inputs['Color'].default_value = (0.9, 0.9, 0.9, 1)
bg.inputs['Strength'].default_value = 0.35
bpy.ops.wm.obj_import(filepath=str(obj), forward_axis='NEGATIVE_Z', up_axis='Y')
lo = Vector((1e9,) * 3)
hi = -lo
for o in scene.objects:
    if o.type != 'MESH':
        continue
    for m in o.material_slots:
        if m.material:
            m.material.use_backface_culling = False
    for c in o.bound_box:
        w = o.matrix_world @ Vector(c)
        lo = Vector(map(min, lo, w))
        hi = Vector(map(max, hi, w))
center = (lo + hi) / 2
if not all(hi[i] > lo[i] for i in range(3)):
    raise ValueError('REVIEW_TARGET_BOUNDS_UNAVAILABLE')
print('BOUNDS', tuple(lo), tuple(hi))
for name, pos, power in [
    ('Key', (-2, -3, 3), 300),
    ('Fill', (2.5, -2, 1.5), 120),
    ('Rim', (1, 3, 3), 200),
]:
    light = bpy.data.lights.new(name, 'AREA')
    light.energy = power
    light.size = 3
    ob = bpy.data.objects.new(name, light)
    scene.collection.objects.link(ob)
    ob.location = pos
    ob.rotation_euler = (center - ob.location).to_track_quat('-Z', 'Y').to_euler()
cam = bpy.data.cameras.new('cam')
cam.type = 'ORTHO'
ob = bpy.data.objects.new('cam', cam)
scene.collection.objects.link(ob)
scene.camera = ob
views = {
    'front': Vector((0, -6, 0)),
    'back': Vector((0, 6, 0)),
    'side': Vector((6, 0, 0)),
    'tq': Vector((3.5, -5, 1)),
}
crops = {'full': (center, max(hi.z - lo.z, (hi.x - lo.x) * 0.8) * 1.05)}
for name, bounds in manifest.get('regions', {}).items():
    # Region boxes come from observed landmarks/defects in the imported Blender frame.
    if not bounds.get('source_receipts'):
        raise ValueError('REVIEW_REGION_PROVENANCE_REQUIRED')
    lower, upper = Vector(bounds['min']), Vector(bounds['max'])
    if any(upper[i] <= lower[i] for i in range(3)):
        raise ValueError('REVIEW_REGION_BOUNDS_INVALID')
    crops[name] = ((lower + upper) / 2, max(upper - lower) * 1.1)
want = args[2:] or manifest.get('views') or ['front:full', 'side:full']
for spec in want:
    v, c = spec.split(':')
    if c not in crops:
        raise ValueError('REVIEW_LANDMARK_OR_DEFECT_ROI_REQUIRED: ' + c)
    target, scale = crops[c]
    cam.ortho_scale = scale
    ob.location = target + views[v]
    ob.rotation_euler = (target - ob.location).to_track_quat('-Z', 'Y').to_euler()
    scene.render.filepath = str(out / f'{prefix}_{v}_{c}.png')
    bpy.ops.render.render(write_still=True)

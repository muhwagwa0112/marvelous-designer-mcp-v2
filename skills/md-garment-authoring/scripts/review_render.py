"""Quick review renders of an MD OBJ export: blender -b -P review_render.py -- <obj> <prefix>"""
import bpy, math, sys
from pathlib import Path
from mathutils import Vector

args = sys.argv[sys.argv.index('--') + 1:]
obj, prefix = Path(args[0]), args[1]
out = obj.parent
scene = bpy.context.scene
for o in list(scene.objects):
    bpy.data.objects.remove(o, do_unlink=True)
scene.render.engine = 'BLENDER_EEVEE_NEXT'
scene.render.resolution_x, scene.render.resolution_y = 800, 1000
scene.view_settings.view_transform = 'Standard'
scene.world = bpy.data.worlds.new('w'); scene.world.use_nodes = True
bg = scene.world.node_tree.nodes['Background']
bg.inputs['Color'].default_value = (.9, .9, .9, 1); bg.inputs['Strength'].default_value = .35
bpy.ops.wm.obj_import(filepath=str(obj), forward_axis='NEGATIVE_Z', up_axis='Y')
lo = Vector((1e9,) * 3); hi = -lo
for o in scene.objects:
    if o.type != 'MESH':
        continue
    for m in o.material_slots:
        if m.material:
            m.material.use_backface_culling = False
    for c in o.bound_box:
        w = o.matrix_world @ Vector(c)
        lo = Vector(map(min, lo, w)); hi = Vector(map(max, hi, w))
center = (lo + hi) / 2
print('BOUNDS', tuple(lo), tuple(hi))
for name, pos, power in [('Key', (-2, -3, 3), 300), ('Fill', (2.5, -2, 1.5), 120), ('Rim', (1, 3, 3), 200)]:
    l = bpy.data.lights.new(name, 'AREA'); l.energy = power; l.size = 3
    ob = bpy.data.objects.new(name, l); scene.collection.objects.link(ob); ob.location = pos
    ob.rotation_euler = (center - ob.location).to_track_quat('-Z', 'Y').to_euler()
cam = bpy.data.cameras.new('cam'); cam.type = 'ORTHO'
ob = bpy.data.objects.new('cam', cam); scene.collection.objects.link(ob); scene.camera = ob
views = {'front': Vector((0, -6, 0)), 'back': Vector((0, 6, 0)), 'side': Vector((6, 0, 0)), 'tq': Vector((3.5, -5, 1))}
crops = {'full': (center, max(hi.z - lo.z, (hi.x - lo.x) * .8) * 1.05),
         'wrist': (Vector((0.55, 0, 1.52)), 0.45),
         'torso': (Vector((0, 0, 1.36)), 0.6), 'hips': (Vector((0, 0, 0.98)), 0.6), 'feet': (Vector((0, 0, 0.18)), 0.45), 'legs': (Vector((0, 0, 0.55)), 1.0), 'armpit': (Vector((0.22, 0, 1.42)), 0.42), 'shoulders': (Vector((0, 0, 1.42)), 0.75), 'body': (Vector((0, 0, 1.05)), 1.3),
         'upper': (Vector((center.x, center.y, lo.z + (hi.z - lo.z) * .7)), (hi.z - lo.z) * .5)}
want = args[2:] or ['front:full', 'side:full', 'back:full', 'front:upper']
for spec in want:
    v, c = spec.split(':')
    target, scale = crops[c]
    cam.ortho_scale = scale
    ob.location = target + views[v]
    ob.rotation_euler = (target - ob.location).to_track_quat('-Z', 'Y').to_euler()
    scene.render.filepath = str(out / f'{prefix}_{v}_{c}.png')
    bpy.ops.render.render(write_still=True)





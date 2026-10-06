"""Slice an avatar OBJ (meters, Y-up export) and write a body-measurement profile JSON.
blender -b -P measure_avatar.py -- <avatar.obj> <out.json>"""
import bpy, bmesh, json, math, sys
from mathutils import Vector

args = sys.argv[sys.argv.index('--') + 1:]
for o in list(bpy.context.scene.objects):
    bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.wm.obj_import(filepath=args[0], forward_axis='NEGATIVE_Z', up_axis='Y')
meshes = [o for o in bpy.context.scene.objects if o.type == 'MESH']
names = [o.name for o in meshes]
# keep only the skin body (largest mesh) for slicing
body = max(meshes, key=lambda o: len(o.data.vertices))
verts = [body.matrix_world @ v.co for v in body.data.vertices]
bm = bmesh.new(); bm.from_mesh(body.data); bm.transform(body.matrix_world)


def hull_len(pts):
    pts = sorted(set((round(p[0], 4), round(p[1], 4)) for p in pts))
    if len(pts) < 3:
        return 0.0
    def cross(o, a, b): return (a[0]-o[0])*(b[1]-o[1]) - (a[1]-o[1])*(b[0]-o[0])
    lo, up = [], []
    for p in pts:
        while len(lo) >= 2 and cross(lo[-2], lo[-1], p) <= 0: lo.pop()
        lo.append(p)
    for p in reversed(pts):
        while len(up) >= 2 and cross(up[-2], up[-1], p) <= 0: up.pop()
        up.append(p)
    h = lo[:-1] + up[:-1]
    return sum(math.dist(h[i], h[(i+1) % len(h)]) for i in range(len(h)))


def section(z, xmin=-9, xmax=9):
    """Points where mesh edges cross plane z, as (x, y) where y = depth (front negative)."""
    out = []
    for e in bm.edges:
        a, b = e.verts[0].co, e.verts[1].co
        if (a.z - z) * (b.z - z) < 0:
            t = (z - a.z) / (b.z - a.z); p = a.lerp(b, t)
            if xmin <= p.x <= xmax:
                out.append((p.x, p.y))
    return out


zs = [v.z for v in verts]
H = max(zs)
prof = {'height': H, 'objects': names, 'torso': [], 'leg_L': [], 'arm_L': []}
for k in range(0, int(H * 100) + 1, 1):
    z = k / 100
    full = section(z)
    if not full:
        continue
    xs = [p[0] for p in full]; ys = [p[1] for p in full]
    row = {'z': z, 'xmin': min(xs), 'xmax': max(xs), 'ymin': min(ys), 'ymax': max(ys)}
    torso = section(z, -0.22, 0.22)
    if torso:
        row['circ_hull'] = hull_len(torso)
    leg = section(z, 0.0, 0.3)
    if leg and z < 0.9:
        row['leg_circ'] = hull_len(leg); row['leg_x'] = (min(p[0] for p in leg) + max(p[0] for p in leg)) / 2
    prof['torso'].append(row)
# arm: slice along x for the wearer-left arm (positive x side, T-pose)
for k in range(15, 90):
    x = k / 100; pts = []
    for e in bm.edges:
        a, b = e.verts[0].co, e.verts[1].co
        if (a.x - x) * (b.x - x) < 0 and min(a.z, b.z) > 1.0:
            t = (x - a.x) / (b.x - a.x); p = a.lerp(b, t); pts.append((p.y, p.z))
    if pts:
        prof['arm_L'].append({'x': x, 'circ': hull_len(pts), 'zmin': min(p[1] for p in pts), 'zmax': max(p[1] for p in pts),
                              'ymin': min(p[0] for p in pts), 'ymax': max(p[0] for p in pts)})
json.dump(prof, open(args[1], 'w'), indent=1)
print('MEASURED', H, names)

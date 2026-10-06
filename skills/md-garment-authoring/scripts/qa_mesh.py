"""Garment QA on an MD OBJ export (garment + avatar), run inside Blender:

    blender -b -P qa_mesh.py -- <export.obj> <patterns.json> <out_prefix> [render]

patterns.json: list of garment pattern names (everything else in the OBJ is avatar).
Writes <out_prefix>_qa.json and, with `render`, heat-map PNGs (<out_prefix>_qa_<view>.png):
red = stretched > 8 %, blue = compressed/crumpled < -8 %, magenta = inside the avatar.

Per pattern it reports:
  stretch_p50 / stretch_p95 / stretched_pct   linear edge stretch vs the 2D pattern (UV)
  penetration_pct, gap_p50_mm, gap_p90_mm     signed distance to the avatar surface
  wrinkle_deg                                  mean dihedral angle between neighbour faces
  backface_pct                                 faces near the body whose normal points inward
  open_chains                                  free boundary chains (not on another pattern):
                                               every one must be an intended opening; short
                                               chains with small `near_mm` are seam holes.
MD writes 2D pattern coordinates as UVs at 25.4/4.5 mm per unit (measured, MD 2026.1).
"""
import bpy, bmesh, json, math, sys
from collections import defaultdict
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

UV_MM = 25.4 / 4.5

args = sys.argv[sys.argv.index('--') + 1:]
obj_path, names_path, prefix = args[0], args[1], args[2]
want_render = 'render' in args[3:]
with open(names_path, encoding='utf-8') as fh:
    garment_names = set(json.load(fh))

for o in list(bpy.context.scene.objects):
    bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.wm.obj_import(filepath=obj_path, forward_axis='NEGATIVE_Z', up_axis='Y',
                      use_split_objects=True, use_split_groups=True)
objs = [o for o in bpy.context.scene.objects if o.type == 'MESH']


def clean(n):
    return n.split('.')[0] if n[-4:-3] == '.' and n[-3:].isdigit() else n


garments = [o for o in objs if clean(o.name) in garment_names or clean(o.name).replace('_', ' ') in garment_names]
avatar = [o for o in objs if o not in garments]

# avatar BVH in world space
abm = bmesh.new()
for o in avatar:
    tmp = bmesh.new(); tmp.from_mesh(o.data); tmp.transform(o.matrix_world)
    me = bpy.data.meshes.new('tmp'); tmp.to_mesh(me); abm.from_mesh(me); bpy.data.meshes.remove(me); tmp.free()
abm.normal_update()
bvh = BVHTree.FromBMesh(abm) if avatar else None

# boundary vertex index per pattern for the hole test
bounds = {}
meshes = {}
for o in garments:
    bm = bmesh.new(); bm.from_mesh(o.data); bm.transform(o.matrix_world); bm.normal_update()
    bm.verts.ensure_lookup_table()
    meshes[o] = bm
    bounds[o] = [v for v in bm.verts if v.is_boundary]
all_boundary = []          # dense samples along every boundary edge (vertex spacing ~ particle distance)
for o, bm in meshes.items():
    for e in bm.edges:
        if e.is_boundary:
            a, b = e.verts[0].co, e.verts[1].co
            n = max(1, int((a - b).length / 0.002))
            for k in range(n + 1):
                all_boundary.append((o, a.lerp(b, k / n)))
SEAM_GAP = 0.008           # m; sewn seams sit 4-7 mm apart in MD exports (collision thickness on both sides)
trees = {}
for o in meshes:
    pts = [co for q, co in all_boundary if q is o]
    tree = KDTree(max(1, len(pts)))
    for i, co in enumerate(pts):
        tree.insert(co, i)
    tree.balance()
    trees[o] = (tree, len(pts))


def pct(xs, q):
    if not xs:
        return None
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


report = {}
colors = {}
for o, bm in meshes.items():
    name = clean(o.name)
    uv = bm.loops.layers.uv.active
    stretch = []
    vstretch = defaultdict(list)
    if uv:
        for f in bm.faces:
            ls = list(f.loops)
            for a, b in zip(ls, ls[1:] + ls[:1]):
                d3 = (a.vert.co - b.vert.co).length * 1000
                d2 = (a[uv].uv - b[uv].uv).length * UV_MM
                if d2 > 0.5:
                    s = d3 / d2 - 1
                    stretch.append(s)
                    vstretch[a.vert.index].append(s)
    gaps, pen, back, near = [], 0, 0, 0
    vgap = {}
    if bvh:
        for v in bm.verts:
            loc, nrm, _, dist = bvh.find_nearest(v.co)
            if loc is None:
                continue
            signed = (v.co - loc).dot(nrm)
            gmm = math.copysign(dist, signed) * 1000
            vgap[v.index] = gmm
            gaps.append(gmm)
            if gmm < -1.0:
                pen += 1
        for f in bm.faces:
            c = f.calc_center_median()
            loc, nrm, _, dist = bvh.find_nearest(c)
            if loc is not None and dist < 0.025:
                near += 1
                if f.normal.dot(nrm) < 0:
                    back += 1
    dihed = [e.calc_face_angle() for e in bm.edges if len(e.link_faces) == 2]
    # free boundary chains
    free = set()
    nearest_other = {}
    for v in bounds[o]:
        best = None
        for q, (tree, n) in trees.items():
            if q is o or not n:
                continue
            d = tree.find(v.co)[2]
            if best is None or d < best:
                best = d
        if best is None or best > SEAM_GAP:
            free.add(v.index)
            nearest_other[v.index] = (best or 1.0) * 1000
    edges = [e for e in bm.edges if e.is_boundary and e.verts[0].index in free and e.verts[1].index in free]
    adj = defaultdict(list)
    for e in edges:
        a, b = e.verts
        adj[a.index].append((b.index, e.calc_length()))
        adj[b.index].append((a.index, e.calc_length()))
    seen, chains = set(), []
    for start in list(adj):
        if start in seen:
            continue
        stack, comp, length = [start], [], 0.0
        while stack:
            k = stack.pop()
            if k in seen:
                continue
            seen.add(k); comp.append(k)
            for j, L in adj[k]:
                if j not in seen:
                    stack.append(j); length += L
        if length * 1000 < 15:
            continue
        cen = sum((bm.verts[k].co for k in comp), Vector()) / len(comp)
        chains.append({'length_mm': round(length * 1000), 'center_m': [round(c, 3) for c in cen],
                       'near_mm': round(sorted(nearest_other.get(k, 1000) for k in comp)[len(comp) // 2], 1)})
    report[name] = {
        'faces': len(bm.faces),
        'stretch_p50': round(pct(stretch, .5) or 0, 3), 'stretch_p95': round(pct(stretch, .95) or 0, 3),
        'stretched_pct': round(100 * sum(1 for s in stretch if s > .08) / max(1, len(stretch)), 1),
        'compressed_pct': round(100 * sum(1 for s in stretch if s < -.08) / max(1, len(stretch)), 1),
        'penetration_pct': round(100 * pen / max(1, len(bm.verts)), 1),
        'gap_p50_mm': round(pct(gaps, .5) or 0, 1), 'gap_p90_mm': round(pct(gaps, .9) or 0, 1),
        'wrinkle_deg': round(math.degrees(sum(dihed) / max(1, len(dihed))), 2),
        'backface_pct': round(100 * back / max(1, near), 1) if near else None,
        'open_chains': sorted(chains, key=lambda c: -c['length_mm']),
    }
    if want_render:
        cols = {}
        for v in bm.verts:
            s = sum(vstretch[v.index]) / len(vstretch[v.index]) if vstretch[v.index] else 0
            g = vgap.get(v.index, 10)
            if g < -1.0:
                cols[v.index] = (1, 0, 1, 1)
            elif s > .08:
                k = min(1, (s - .08) / .15); cols[v.index] = (1, 1 - k, 1 - k, 1)
            elif s < -.08:
                k = min(1, (-s - .08) / .15); cols[v.index] = (1 - k, 1 - k, 1, 1)
            else:
                cols[v.index] = (.85, .85, .85, 1)
        colors[o] = cols

out = prefix + '_qa.json'
with open(out, 'w', encoding='utf-8') as fh:
    json.dump(report, fh, indent=1)
print('QA WRITTEN', out)

if want_render:
    scene = bpy.context.scene
    scene.render.engine = 'BLENDER_EEVEE_NEXT'
    scene.render.resolution_x, scene.render.resolution_y = 700, 900
    scene.view_settings.view_transform = 'Standard'
    mat = bpy.data.materials.new('qa'); mat.use_nodes = True
    nt = mat.node_tree; bsdf = nt.nodes['Principled BSDF']
    attr = nt.nodes.new('ShaderNodeVertexColor'); attr.layer_name = 'qa'
    nt.links.new(attr.outputs['Color'], bsdf.inputs['Base Color'])
    skin = bpy.data.materials.new('skin'); skin.diffuse_color = (.35, .3, .28, 1)
    lo, hi = Vector((1e9,) * 3), Vector((-1e9,) * 3)
    for o in objs:
        for c in o.bound_box:
            w = o.matrix_world @ Vector(c); lo = Vector(map(min, lo, w)); hi = Vector(map(max, hi, w))
        if o in colors:
            me = o.data
            layer = me.color_attributes.new('qa', 'FLOAT_COLOR', 'POINT')
            for i, c in colors[o].items():
                layer.data[i].color = c
            me.materials.clear(); me.materials.append(mat)
        else:
            o.data.materials.clear(); o.data.materials.append(skin)
    scene.world = bpy.data.worlds.new('w'); scene.world.use_nodes = True
    background = scene.world.node_tree.nodes['Background']
    background.inputs['Color'].default_value = (0.8, 0.8, 0.8, 1)  # default is near black
    background.inputs['Strength'].default_value = 1.0
    center = (lo + hi) / 2
    cam = bpy.data.cameras.new('cam'); cam.type = 'ORTHO'; cam.ortho_scale = max(hi.z - lo.z, hi.x - lo.x) * 1.05
    co = bpy.data.objects.new('cam', cam); scene.collection.objects.link(co); scene.camera = co
    for view, d in (('front', Vector((0, -6, 0))), ('back', Vector((0, 6, 0))), ('side', Vector((6, 0, 0)))):
        co.location = center + d
        co.rotation_euler = (center - co.location).to_track_quat('-Z', 'Y').to_euler()
        scene.render.filepath = f'{prefix}_qa_{view}.png'
        bpy.ops.render.render(write_still=True)

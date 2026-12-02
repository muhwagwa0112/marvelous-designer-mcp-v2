"""Core QA wrapper: blender -b -P qa_mesh.py -- scene.obj manifest.json prefix [render].

The admitted manifest supplies explicit face_roles, coordinate_provenance,
avatar_ref, observation epochs/receipts/rest mapping and quality_profile.
Legacy names-only input cannot establish avatar, material or rest correspondence.
"""

import json
import sys
from pathlib import Path

checkout = Path(__file__).resolve().parents[2]
if checkout.is_dir():
    sys.path.insert(0, str(checkout))


def main(args):
    from marvd_mcp.garment_quality import evaluate, observe_obj

    obj_path, manifest_path, prefix = args[:3]
    manifest = json.loads(Path(manifest_path).read_text(encoding='utf-8'))
    observation = None
    if not isinstance(manifest, dict):
        report = evaluate({'garments': {}, 'avatar_required': True})
        report['errors'].append('OBSERVATION_MANIFEST_REQUIRED_NAMES_ARE_NOT_ROLE_EVIDENCE')
    else:
        observation = dict(manifest.get('observation', {}))
        try:
            observed = observe_obj(
                obj_path,
                coordinate_provenance=manifest.get('coordinate_provenance'),
                face_roles=manifest.get('face_roles'),
            )
            garments, avatars = {}, {}
            for (role, target), faces in observed['groups'].items():
                used = sorted({index for face in faces for index in face})
                remap = {index: local for local, index in enumerate(used)}
                mesh = {
                    'vertices': [observed['vertices'][i] for i in used],
                    'faces': [[remap[i] for i in face] for face in faces],
                }
                if role in ('garment', 'layer'):
                    mesh['grainline'] = manifest.get('grainlines', {}).get(target)
                    garments[target] = mesh
                elif role == 'avatar':
                    avatars[target] = mesh
            observation['garments'] = garments
            observation['avatar'] = avatars.get(manifest.get('avatar_ref'))
            observation['expected_panels'] = manifest.get('expected_panels', list(garments))
            report = evaluate(observation, manifest.get('quality_profile'))
            report['artifact'] = observed['geometry']['artifact']
        except (ValueError, KeyError, TypeError, OSError) as error:
            report = evaluate({'garments': {}, 'avatar_required': True})
            report['errors'].append(str(error))
    path = Path(prefix + '_qa.json')
    path.write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
    print('QA WRITTEN', path, report['quality_state'])
    if 'render' in args[3:]:
        render_quality(obj_path, prefix, report, observation)
    return report


def render_quality(obj_path, prefix, report, observation):
    import bpy
    from mathutils import Vector

    from marvd_mcp.garment_quality import _region_faces

    for obj in list(bpy.context.scene.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    if observation and observation.get('garments'):
        # Construct the admitted arrays in canonical Z-up metres, preserving exact
        # source face indices for colouring rather than guessing importer order.
        rows = [('garment', name, mesh) for name, mesh in observation['garments'].items()]
        if observation.get('avatar'):
            rows.append(('avatar', 'avatar', observation['avatar']))
        face_data = report.get('observations', {}).get('strain_faces', {})
        # Use the admitted metric thresholds, with their exact region mapping.
        # Raw profiles include nullable bounds and cannot establish per-face scope.
        rules, regions = {}, {}
        for metric in report.get('metrics', []):
            if (
                metric.get('verdict') not in ('pass', 'fail')
                or metric.get('availability') != 'observed'
            ):
                continue
            if metric.get('name') not in ('warp_strain_p95', 'weft_strain_p95', 'shear_deg_p95'):
                continue
            region = metric.get('region')
            if region is not None and region not in regions:
                try:
                    regions[region] = _region_faces(observation, region)
                except (ValueError, TypeError, KeyError, AttributeError):
                    regions[region] = {}
            rules[metric['name'].removesuffix('_p95')] = (metric.get('threshold') or {}, region)
        for _role, name, mesh in rows:
            data = bpy.data.meshes.new(name)
            data.from_pydata(
                [tuple(x / 1000 for x in v) for v in mesh['vertices']], [], mesh['faces']
            )
            obj = bpy.data.objects.new(name, data)
            bpy.context.scene.collection.objects.link(obj)
            layer = data.color_attributes.new('quality', 'FLOAT_COLOR', 'CORNER')
            by_face = {row['face']: row for row in face_data.get(name, [])}
            for face in data.polygons:
                colour = (0.35, 0.35, 0.35, 1)
                sample = by_face.get(face.index)
                if sample:
                    for key, (rule, region) in rules.items():
                        if region is not None and face.index not in regions[region].get(
                            name, set()
                        ):
                            continue
                        value = sample[key]
                        if rule.get('max') is not None and value > rule['max']:
                            colour = (1, 0.05, 0.05, 1)
                        elif rule.get('min') is not None and value < rule['min']:
                            colour = (0.05, 0.05, 1, 1)
                for index in face.loop_indices:
                    layer.data[index].color = colour
            material = bpy.data.materials.new(name + '_quality')
            material.use_nodes = True
            attr = material.node_tree.nodes.new('ShaderNodeVertexColor')
            attr.layer_name = 'quality'
            material.node_tree.links.new(
                attr.outputs['Color'],
                material.node_tree.nodes['Principled BSDF'].inputs['Base Color'],
            )
            data.materials.append(material)
    else:
        bpy.ops.wm.obj_import(filepath=obj_path, forward_axis='NEGATIVE_Z', up_axis='Y')
    meshes = [obj for obj in bpy.context.scene.objects if obj.type == 'MESH']
    if not meshes:
        return
    material = bpy.data.materials.new('quality_unknown')
    material.diffuse_color = (0.35, 0.35, 0.35, 1)  # Unavailable data is grey, never a green pass.
    coords = []
    for obj in meshes:
        if not observation or not observation.get('garments'):
            obj.data.materials.clear()
            obj.data.materials.append(material)
        coords.extend(obj.matrix_world @ Vector(corner) for corner in obj.bound_box)
    low = Vector(tuple(min(v[i] for v in coords) for i in range(3)))
    high = Vector(tuple(max(v[i] for v in coords) for i in range(3)))
    center = (low + high) / 2
    scene = bpy.context.scene
    scene.render.engine = 'BLENDER_EEVEE_NEXT'
    scene.render.resolution_x, scene.render.resolution_y = 700, 900
    scene.world = bpy.data.worlds.new('quality_world')
    scene.world.color = (0.7, 0.7, 0.7)
    camera = bpy.data.cameras.new('quality_camera')
    camera.type, camera.ortho_scale = 'ORTHO', max(high - low) * 1.1
    obj = bpy.data.objects.new('quality_camera', camera)
    scene.collection.objects.link(obj)
    scene.camera = obj
    distance = max(max(high - low) * 2, 0.1)
    for view, direction in (('front', Vector((0, -1, 0))), ('side', Vector((1, 0, 0)))):
        obj.location = center + direction * distance
        obj.rotation_euler = (center - obj.location).to_track_quat('-Z', 'Y').to_euler()
        scene.render.filepath = f'{prefix}_qa_{view}.png'
        bpy.ops.render.render(write_still=True)


if __name__ == '__main__':
    main(sys.argv[sys.argv.index('--') + 1 :])

"""Fixed Blender-side OBJ measurement program (run by blender_consumer only)."""

from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path


def main():
    import bpy

    arguments = sys.argv[sys.argv.index('--') + 1 :]
    if len(arguments) != 2:
        raise ValueError('Two measurement file paths required')
    request_path, response_path = map(Path, arguments)
    request = json.loads(request_path.read_text(encoding='utf-8'))
    source = Path(request['source'])
    input_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    if input_hash != request['source_sha256'] or source.suffix.lower() != '.obj':
        raise ValueError('CONSUMER_INPUT_CHANGED')
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.unit_settings.system = 'METRIC'
    bpy.context.scene.unit_settings.scale_length = 1.0
    bpy.ops.wm.obj_import(
        filepath=str(source),
        global_scale=1.0,
        forward_axis=request['import_axes']['forward'],
        up_axis=request['import_axes']['up'],
        use_split_objects=True,
        use_split_groups=False,
    )
    meshes = {obj.name: obj for obj in bpy.context.scene.objects if obj.type == 'MESH'}
    if not meshes:
        raise ValueError('CONSUMER_NO_MESH')

    def point(selector):
        obj = meshes[selector['object']]
        vertex = selector['vertex']
        if type(vertex) is not int or not 0 <= vertex < len(obj.data.vertices):
            raise ValueError('CONSUMER_VERTEX_MISSING')
        coordinate = obj.matrix_world @ obj.data.vertices[vertex].co
        values = [float(value) for value in coordinate]
        if not all(math.isfinite(value) for value in values):
            raise ValueError('CONSUMER_POSITION_NONFINITE')
        return values

    def vector(pair):
        start, end = [point(selector) for selector in pair]
        return [b - a for a, b in zip(start, end, strict=False)]

    reference = vector(request['landmarks']['reference_pair'])
    basis = [vector(pair) for pair in request['landmarks']['basis_pairs']]
    length = (
        math.sqrt(sum(value * value for value in reference))
        * bpy.context.scene.unit_settings.scale_length
    )
    material_observations = []
    expected_materials = request.get('materials')
    material_match = None if expected_materials is None else True
    if expected_materials is not None:
        for expected in expected_materials:
            obj = meshes[expected['object']]
            face = obj.data.polygons[expected['polygon']]
            material = (
                obj.data.materials[face.material_index]
                if face.material_index < len(obj.data.materials)
                else None
            )
            nodes = (
                [node for node in material.node_tree.nodes if node.type == 'BSDF_PRINCIPLED']
                if material and material.use_nodes
                else []
            )
            observed = {
                'object': obj.name,
                'polygon': expected['polygon'],
                'name': material.name if material else None,
            }
            if len(nodes) == 1:
                node = nodes[0]
                observed.update(
                    base_color=list(node.inputs['Base Color'].default_value),
                    roughness=float(node.inputs['Roughness'].default_value),
                    metallic=float(node.inputs['Metallic'].default_value),
                )
            material_match &= observed['name'] == expected['name']
            for field in ('base_color', 'roughness', 'metallic'):
                values = observed.get(field)
                wanted = expected[field]
                if values is None:
                    material_match = False
                    continue
                left = values if isinstance(values, list) else [values]
                right = wanted if isinstance(wanted, list) else [wanted]
                material_match &= len(left) == len(right) and all(
                    math.isfinite(float(a)) and abs(a - b) <= expected['tolerance']
                    for a, b in zip(left, right, strict=False)
                )
            material_observations.append(observed)
    if hashlib.sha256(source.read_bytes()).hexdigest() != input_hash:
        raise ValueError('CONSUMER_INPUT_CHANGED')
    result = {
        'nonce': request['nonce'],
        'source_sha256': input_hash,
        'blender_version': bpy.app.version_string,
        'measurements': {
            'length_m': length,
            'basis_vectors': basis,
            'materials_match': material_match,
        },
        'material_scope': 'selected_faces_and_principled_base_color_roughness_metallic_only',
        'materials': material_observations,
        'mesh_inventory': [
            {'name': name, 'vertices': len(obj.data.vertices), 'polygons': len(obj.data.polygons)}
            for name, obj in meshes.items()
        ],
        'import_axes': request['import_axes'],
        'scene_meters_per_unit': bpy.context.scene.unit_settings.scale_length,
    }
    with response_path.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, ensure_ascii=False, allow_nan=False, indent=2)


if __name__ == '__main__':
    main()

"""Fixed Blender-side mesh-import measurement (run by MeshImportConsumer only).

Imports one FBX or OBJ with explicit orientation axes and reports world-space AABB
extents, mesh inventory, UV-layer presence and material slot names. No unit or axis
meaning is asserted here; the parent compares these measurements to a trusted
expectation.
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path


def _import_mesh(bpy, source, request):
    axes = request['import_axes']
    if request['format'] == 'fbx':
        bpy.ops.import_scene.fbx(
            filepath=str(source),
            global_scale=1.0,
            use_manual_orientation=True,
            axis_forward=axes['forward'],
            axis_up=axes['up'],
            use_anim=False,
            use_image_search=False,
            use_subsurf=False,
            use_custom_normals=False,
            ignore_leaf_bones=True,
            bake_space_transform=False,
            automatic_bone_orientation=False,
        )
    elif request['format'] == 'obj':
        bpy.ops.wm.obj_import(
            filepath=str(source),
            global_scale=1.0,
            forward_axis=axes['forward'],
            up_axis=axes['up'],
            use_split_objects=True,
            use_split_groups=request.get('split_groups', False),
            validate_meshes=True,
        )
    else:
        raise ValueError('CONSUMER_FORMAT_UNSUPPORTED')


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
        raise ValueError('CONSUMER_INPUT_CHANGED')
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.unit_settings.system = 'METRIC'
    bpy.context.scene.unit_settings.scale_length = 1.0
    _import_mesh(bpy, source, request)
    meshes = {obj.name: obj for obj in bpy.context.scene.objects if obj.type == 'MESH'}
    if not meshes:
        raise ValueError('CONSUMER_NO_MESH')
    normalize_uv = request.get('normalize_uv') is True
    inventory = []
    for name, obj in meshes.items():
        corners = [obj.matrix_world @ vertex.co for vertex in obj.data.vertices]
        if not corners:
            raise ValueError('CONSUMER_EMPTY_MESH')
        minimum = [min(float(corner[axis]) for corner in corners) for axis in range(3)]
        maximum = [max(float(corner[axis]) for corner in corners) for axis in range(3)]
        if any(not math.isfinite(value) for value in minimum + maximum):
            raise ValueError('CONSUMER_POSITION_NONFINITE')
        material_values = []
        for material in obj.data.materials:
            entry = {'name': material.name if material is not None else None}
            nodes = (
                [node for node in material.node_tree.nodes if node.type == 'BSDF_PRINCIPLED']
                if material is not None and material.use_nodes
                else []
            )
            if len(nodes) == 1:
                node = nodes[0]
                entry.update(
                    base_color=[float(value) for value in node.inputs['Base Color'].default_value],
                    roughness=float(node.inputs['Roughness'].default_value),
                    metallic=float(node.inputs['Metallic'].default_value),
                )
            material_values.append(entry)
        uv_summary = {'layers': len(obj.data.uv_layers)}
        if obj.data.uv_layers:
            uv = obj.data.uv_layers[0].data
            us = [float(item.uv[0]) for item in uv]
            vs = [float(item.uv[1]) for item in uv]
            if us and vs and all(math.isfinite(value) for value in us + vs):
                raw_min, raw_max = [min(us), min(vs)], [max(us), max(vs)]
                uv_summary.update(
                    uv_min=raw_min,
                    uv_max=raw_max,
                    loop_count=len(us),
                    uv_raw_min=raw_min,
                    uv_raw_max=raw_max,
                )
                if normalize_uv:
                    # Consumer-side adaptation: map this mesh's own UV bounding box to
                    # [0,1]. No garment size or unit is assumed, and degenerate axes
                    # are left untouched rather than scaled by zero.
                    span = [raw_max[axis] - raw_min[axis] for axis in range(2)]
                    for item in uv:
                        item.uv = (
                            0.0 if span[0] == 0 else (float(item.uv[0]) - raw_min[0]) / span[0],
                            0.0 if span[1] == 0 else (float(item.uv[1]) - raw_min[1]) / span[1],
                        )
                    us = [float(item.uv[0]) for item in uv]
                    vs = [float(item.uv[1]) for item in uv]
                    uv_summary.update(
                        uv_normalized_by_consumer=True,
                        uv_min=[min(us), min(vs)],
                        uv_max=[max(us), max(vs)],
                    )
                else:
                    uv_summary.update(uv_normalized_by_consumer=False)
        inventory.append(
            {
                'name': name,
                'vertices': len(obj.data.vertices),
                'polygons': len(obj.data.polygons),
                'uv_layers': len(obj.data.uv_layers),
                'materials': [
                    material.name for material in obj.data.materials if material is not None
                ],
                'aabb_min': minimum,
                'aabb_max': maximum,
                'dimensions': [b - a for a, b in zip(minimum, maximum, strict=False)],
                'material_values': material_values,
                'uv': uv_summary,
            }
        )
    inventory.sort(
        key=lambda row: (
            round(row['dimensions'][0], 6),
            round(row['dimensions'][1], 6),
            round(row['dimensions'][2], 6),
            row['vertices'],
            row['name'],
        )
    )
    if hashlib.sha256(source.read_bytes()).hexdigest() != before_hash:
        raise ValueError('CONSUMER_INPUT_CHANGED')
    result = {
        'nonce': request['nonce'],
        'source_sha256': before_hash,
        'format': request['format'],
        'blender_version': bpy.app.version_string,
        'import_axes': request['import_axes'],
        'scene_meters_per_unit': bpy.context.scene.unit_settings.scale_length,
        'mesh_count': len(inventory),
        'meshes': inventory,
        'measurement_scope': 'world_space_aabb_extents_of_imported_meshes',
        'uv_presence_scope': 'layer_present_only_no_uv_value_check',
        'material_scope': 'imported_slot_names_only',
    }
    with response_path.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, ensure_ascii=False, allow_nan=False, indent=2)


main()

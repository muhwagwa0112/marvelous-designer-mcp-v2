"""Fixed Blender-side FBX element/geometry measurement program.

Run only by BlenderFbxInspector: blender --background --factory-startup --
--disable-autoexec --python <this file> -- <request.json> <response.json>
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path


def _digest_mapping(directory):
    root = Path(directory).resolve()
    rows = {}
    for path in sorted(root.rglob('*.py')):
        if path.is_file():
            rows[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    encoded = json.dumps(rows, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode(
        'utf-8'
    )
    return hashlib.sha256(encoded).hexdigest(), root


def _array(value):
    return value.props[0] if value.props else None


def _asset_path(value):
    if type(value) is bytes:
        return value.decode('utf-8', errors='strict')
    if type(value) is str:
        return value
    raise ValueError('FBX_ASSET_PATH_TYPE_INVALID')


def inspect_tree(root, limits):
    """Bounded walk of parse_fbx FBXElem nodes; returns primitive summary rows."""
    max_elements = limits['max_elements']
    max_vertices = limits['max_vertices']
    max_polygon_indices = limits['max_polygon_indices']
    mesh_rows, asset_paths, asset_path_aliases = [], [], []
    redundant_relative = set()
    seen = 0
    total_vertices = 0
    total_polygon_indices = 0
    stack = [root]
    while stack:
        element = stack.pop()
        seen += 1
        if seen > max_elements:
            raise ValueError('FBX_ELEMENT_LIMIT')
        name = element.id
        full_paths = [
            _asset_path(_array(child))
            for child in element.elems
            if child.id in {b'FileName', b'Filename'} and _array(child) is not None
        ]
        for child in element.elems:
            if child.id != b'RelativeFilename' or _array(child) is None:
                continue
            relative = _asset_path(_array(child))
            for full in full_paths:
                normalized = full.replace('\\', '/')
                if (
                    len(normalized) > 3
                    and normalized[0].isalpha()
                    and normalized[1:3] == ':/'
                    and relative.replace('\\', '/') == normalized[3:]
                ):
                    # MD also writes the absolute path with its drive removed
                    # into RelativeFilename. This same-object alias is not a
                    # second dependency; retain the full path for normal scope,
                    # traversal and existence validation in the parent.
                    redundant_relative.add(id(child))
                    asset_path_aliases.append(
                        {
                            'relative': relative,
                            'absolute': full,
                            'kind': 'drive_stripped_same_object_alias',
                        }
                    )
                    break
        if name == b'Geometry' and element.props and element.props[-1] == b'Mesh':
            geometry_id = element.props[0] if element.props and len(element.props) >= 1 else None
            vertices = polygon_indices = None
            for child in element.elems:
                if child.id == b'Vertices':
                    vertices = _array(child)
                elif child.id == b'PolygonVertexIndex':
                    polygon_indices = _array(child)
            if vertices is None or polygon_indices is None:
                raise ValueError('FBX_MESH_ARRAYS_MISSING')
            if len(vertices) % 3 or len(vertices) == 0:
                raise ValueError('FBX_VERTEX_ARRAY_INVALID')
            count = len(vertices) // 3
            total_vertices += count
            if total_vertices > max_vertices:
                raise ValueError('FBX_VERTEX_LIMIT')
            bounds = [[math.inf] * 3, [-math.inf] * 3]
            for index in range(0, len(vertices), 3):
                for axis in range(3):
                    value = float(vertices[index + axis])
                    if not math.isfinite(value):
                        raise ValueError('FBX_VERTEX_NONFINITE')
                    if value < bounds[0][axis]:
                        bounds[0][axis] = value
                    if value > bounds[1][axis]:
                        bounds[1][axis] = value
            polygons = []
            current = []
            for raw in polygon_indices:
                value = int(raw)
                if value < 0:
                    current.append(-value - 1)
                    polygons.append(current)
                    current = []
                else:
                    current.append(value)
                if len(current) > 1_000_000:
                    raise ValueError('FBX_POLYGON_LIMIT')
            if current:
                raise ValueError('FBX_POLYGON_NOT_TERMINATED')
            total_polygon_indices += len(polygon_indices)
            if total_polygon_indices > max_polygon_indices:
                raise ValueError('FBX_POLYGON_INDEX_LIMIT')
            for polygon in polygons:
                if len(polygon) < 3:
                    raise ValueError('FBX_POLYGON_ARITY_INVALID')
                if len(set(polygon)) != len(polygon):
                    raise ValueError('FBX_POLYGON_DEGENERATE')
                for vertex in polygon:
                    if not 0 <= vertex < count:
                        raise ValueError('FBX_POLYGON_INDEX_OUT_OF_RANGE')
            mesh_rows.append(
                {
                    'geometry_id': geometry_id,
                    'vertex_count': count,
                    'polygon_count': len(polygons),
                    'bounds': bounds,
                }
            )
        elif name in {b'FileName', b'Filename', b'RelativeFilename'}:
            value = _array(element)
            if value is not None and id(element) not in redundant_relative:
                path = _asset_path(value)
                if path:
                    asset_paths.append(path)
        for child in element.elems:
            stack.append(child)
    if not mesh_rows:
        raise ValueError('FBX_NO_MESH')
    return {
        'meshes': mesh_rows,
        'total_elements': seen,
        'asset_paths': asset_paths,
        'asset_path_aliases': asset_path_aliases,
        'vertex_count': total_vertices,
        'polygon_index_count': total_polygon_indices,
    }


def _main():
    arguments = sys.argv[sys.argv.index('--') + 1 :]
    if len(arguments) != 2:
        raise ValueError('two JSON paths required')
    request_path, response_path = map(Path, arguments)
    request = json.loads(request_path.read_text(encoding='utf-8'))
    source = Path(request['source'])
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    if source_hash != request['source_sha256']:
        raise ValueError('FBX_INPUT_CHANGED')
    addon_hash, addon_root = _digest_mapping(request['addon_path'])
    if addon_hash != request['addon_sha256']:
        raise ValueError('FBX_ADDON_CHANGED')
    limits = request['limits']
    if source.stat().st_size > limits['max_file_bytes']:
        raise ValueError('FBX_FILE_LIMIT')
    sys.path.insert(0, str(addon_root.parent))
    from io_scene_fbx import parse_fbx

    if not Path(parse_fbx.__file__).resolve().is_relative_to(addon_root):
        raise ValueError('FBX_PARSER_PATH_MISMATCH')
    root, fbx_version = parse_fbx.parse(str(source))
    summary = inspect_tree(root, limits)
    if hashlib.sha256(source.read_bytes()).hexdigest() != source_hash:
        raise ValueError('FBX_INPUT_CHANGED')
    import bpy

    result = {
        'nonce': request['nonce'],
        'source_sha256': source_hash,
        'blender_version': bpy.app.version_string,
        'fbx_version': fbx_version,
        'parser_path': str(Path(parse_fbx.__file__).resolve()),
        'limits': limits,
        **summary,
    }
    with response_path.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, ensure_ascii=False, allow_nan=False, indent=2)


_main()

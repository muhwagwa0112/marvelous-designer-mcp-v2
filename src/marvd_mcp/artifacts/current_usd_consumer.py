"""Compare static OpenUSD meshes with independently acquired native OBJ groups.

The installed exporter calibration supplies the common coordinate frame. This
consumer does not derive expectations from USD, qualify new physical units,
identify physical vertices, or certify shaders/normals/simulation.
"""

from __future__ import annotations

import math
from collections import Counter
from itertools import product
from pathlib import Path

from ..presets.export_profiles import ExportError
from .paths import InspectionLimits, file_record
from .usd_cache import _inspect_specs

LIMITS = InspectionLimits(max_records=2_000_000)
MAX_POINTS = 250_000
MAX_FACES = 500_000
MAX_CORNERS = 2_000_000
MAX_MESHES = 512
TOLERANCE = 1e-6  # Existing current-OBJ consumer precision, in calibrated export coordinates.


def require(condition, reason):
    if not condition:
        raise ExportError(reason)


def obj_meshes(mesh):
    """Preserve complete group geometry; no component-count/pattern-count guess."""
    grouped = {}
    require(len(mesh['faces']) == len(mesh['face_scopes']), 'CURRENT_USD_OBJ_SCOPE_INVALID')
    for face, scope in zip(mesh['faces'], mesh['face_scopes'], strict=True):
        names = scope['groups']
        require(len(names) == 1 and bool(names[0]), 'CURRENT_USD_OBJ_GROUP_REQUIRED')
        row = grouped.setdefault(names[0], {'indices': set(), 'faces': []})
        row['indices'].update(face)
        row['faces'].append(face)
    require(0 < len(grouped) <= MAX_MESHES, 'CURRENT_USD_OBJ_MESH_LIMIT')
    require(
        set().union(*(row['indices'] for row in grouped.values()))
        == set(range(len(mesh['vertices']))),
        'CURRENT_USD_OBJ_UNUSED_VERTICES',
    )
    result = {}
    for name, row in grouped.items():
        indices = sorted(row['indices'])
        remap = {index: position for position, index in enumerate(indices)}
        result[name] = {
            'vertices': [mesh['vertices'][index] for index in indices],
            'faces': [[remap[index] for index in face] for face in row['faces']],
        }
    return result


def _cycles(faces, mapping):
    result = []
    for face in faces:
        require(3 <= len(face) <= 1024 and len(set(face)) == len(face), 'CURRENT_USD_FACE_INVALID')
        values = [mapping[index] for index in face]
        require(len(set(values)) == len(values), 'CURRENT_USD_MAPPED_FACE_DEGENERATE')
        start = values.index(min(values))
        forward = values[start:] + values[:start]
        reverse = [forward[0], *reversed(forward[1:])]
        result.append(tuple(min(forward, reverse)))
    return Counter(result)


def _match(reference, target, *, allow_vertex_splits=False):
    before, after = reference['vertices'], target['vertices']
    if (
        len(after) < len(before)
        or (not allow_vertex_splits and len(before) != len(after))
        or len(reference['faces']) != len(target['faces'])
    ):
        return None
    if any(
        abs(operation(point[axis] for point in before) - operation(point[axis] for point in after))
        > TOLERANCE
        for axis in range(3)
        for operation in (min, max)
    ):
        return None
    grid = {}
    for index, point in enumerate(before):
        cell = tuple(math.floor(value / TOLERANCE) for value in point)
        bucket = grid.setdefault(cell, [])
        bucket.append(index)
        require(len(bucket) <= 64, 'CURRENT_USD_VERTEX_CORRESPONDENCE_AMBIGUOUS')
    mapping, used, maximum = [], set(), 0.0
    for point in after:
        cell = tuple(math.floor(value / TOLERANCE) for value in point)
        candidates = [
            index
            for delta in product((-1, 0, 1), repeat=3)
            for index in grid.get(tuple(a + b for a, b in zip(cell, delta, strict=True)), ())
            if max(abs(a - b) for a, b in zip(before[index], point, strict=True)) <= TOLERANCE
        ]
        if len(candidates) != 1 or (not allow_vertex_splits and candidates[0] in used):
            return None
        index = candidates[0]
        mapping.append(index)
        used.add(index)
        maximum = max(maximum, max(abs(a - b) for a, b in zip(before[index], point, strict=True)))
    # USD may duplicate an OBJ vertex at an internal guide boundary. Every
    # duplicate still needs exactly one positional source; every source vertex
    # must be represented. No vertex or polygon may disappear through mapping.
    if used != set(range(len(before))):
        return None
    if _cycles(reference['faces'], list(range(len(before)))) != _cycles(target['faces'], mapping):
        return None
    return maximum


def compare_meshes(reference, target, *, named=False, allow_vertex_splits=False):
    """Compare full polygon multisets; permit explicit USD-only split indices.

    Named OBJ stability keeps a bijection. Split mode proves polygon geometry
    after positional mapping, never equality of vertex-index connectivity.
    """
    require(
        type(allow_vertex_splits) is bool and not (named and allow_vertex_splits),
        'CURRENT_USD_VERTEX_SPLIT_SCOPE_INVALID',
    )
    require(len(reference) == len(target) and bool(reference), 'CURRENT_USD_MESH_COUNT_MISMATCH')
    if named:
        require(set(reference) == set(target), 'CURRENT_USD_SOURCE_GROUPS_CHANGED')
    remaining = set(reference)
    comparisons = []
    for name, mesh in sorted(target.items()):
        matches = []
        for candidate in sorted(remaining):
            if named and candidate != name:
                continue
            error = _match(reference[candidate], mesh, allow_vertex_splits=allow_vertex_splits)
            if error is not None:
                matches.append((candidate, error))
        # Overlapping identical groups or coincident vertices do not establish
        # a unique independent correspondence. Do not invent a name mapping.
        require(len(matches) == 1, 'CURRENT_USD_GEOMETRY_MISMATCH_OR_AMBIGUOUS')
        source, error = matches[0]
        remaining.remove(source)
        comparisons.append(
            {
                'source_group': source,
                'target_mesh': name,
                'vertices': len(mesh['vertices']),
                'polygons': len(mesh['faces']),
                'source_vertices': len(reference[source]['vertices']),
                'target_vertices': len(mesh['vertices']),
                'split_copies': len(mesh['vertices']) - len(reference[source]['vertices']),
                'maximum_coordinate_error': error,
            }
        )
    source_vertices = sum(len(row['vertices']) for row in reference.values())
    target_vertices = sum(len(row['vertices']) for row in target.values())
    return {
        'passed': True,
        'mesh_count': len(reference),
        'total_vertices': source_vertices,
        'total_source_vertices': source_vertices,
        'total_target_vertices': target_vertices,
        'split_copies': target_vertices - source_vertices,
        'allow_vertex_splits': allow_vertex_splits,
        'vertex_index_connectivity_verified': False,
        'meshes': comparisons,
        'tolerance': TOLERANCE,
        'scope': 'complete_authored_polygon_geometry_in_preserved_calibrated_export_coordinates',
        'winding_normals_shaders_verified': False,
        'physical_vertex_identity_verified': False,
        'new_absolute_unit_calibration': False,
    }


def read_static_usd(path: Path, *, expected_meters_per_unit: float, garment_path: str):
    """Inspect composition first, then evaluate only local static transforms."""
    from pxr import Gf, Sdf, Usd, UsdGeom

    before = file_record(path, LIMITS)
    layer = Sdf.Layer.OpenAsAnonymous(str(path))
    require(layer is not None and not layer.subLayerPaths, 'CURRENT_USD_LOCAL_LAYER_REQUIRED')
    require(layer.pseudoRoot.HasInfo('metersPerUnit'), 'CURRENT_USD_EXPLICIT_UNIT_REQUIRED')
    meters = layer.pseudoRoot.GetInfo('metersPerUnit')
    require(
        type(meters) in (int, float)
        and math.isfinite(meters)
        and meters == expected_meters_per_unit,
        'CURRENT_USD_STAGE_UNIT_MISMATCH',
    )
    # No dependencies are resolved here. The normal ExportRunner already checks
    # closure; the Sdf walk independently refuses all composition and animation.
    _inspect_specs(layer, (), LIMITS, 0, allow_local_material_connections=True)
    authored_meshes = set()
    stack = list(layer.rootPrims)
    while stack:
        prim = stack.pop()
        if prim.typeName == 'Mesh':
            authored_meshes.add(str(prim.path))
        stack.extend(prim.nameChildren.values())
    require(0 < len(authored_meshes) <= MAX_MESHES, 'CURRENT_USD_MESH_LIMIT')
    stage = Usd.Stage.Open(layer, load=Usd.Stage.LoadNone)
    require(stage is not None, 'CURRENT_USD_STAGE_UNAVAILABLE')
    meshes = {}
    points_budget, face_budget, corner_budget = MAX_POINTS, MAX_FACES, MAX_CORNERS
    for prim in stage.Traverse():
        require(
            not prim.IsInstance() and not prim.IsA(UsdGeom.PointInstancer),
            'CURRENT_USD_INSTANCING_UNSUPPORTED',
        )
        for attribute in prim.GetAttributes():
            require(attribute.GetNumTimeSamples() == 0, 'CURRENT_USD_STATIC_GEOMETRY_REQUIRED')
        if not prim.IsA(UsdGeom.Mesh):
            require(not prim.IsA(UsdGeom.Boundable), 'CURRENT_USD_NON_MESH_GEOMETRY_UNSUPPORTED')
            continue
        require(
            len(meshes) < MAX_MESHES and prim.GetPath().HasPrefix(Sdf.Path(garment_path)),
            'CURRENT_USD_GARMENT_SCOPE_MISMATCH',
        )
        mesh = UsdGeom.Mesh(prim)
        points = mesh.GetPointsAttr().Get()
        counts = mesh.GetFaceVertexCountsAttr().Get()
        indices = mesh.GetFaceVertexIndicesAttr().Get()
        require(
            points is not None and counts is not None and indices is not None,
            'CURRENT_USD_GEOMETRY_MISSING',
        )
        points_budget -= len(points)
        face_budget -= len(counts)
        corner_budget -= len(indices)
        require(
            len(points) > 0
            and len(counts) > 0
            and min(points_budget, face_budget, corner_budget) >= 0,
            'CURRENT_USD_GEOMETRY_LIMIT',
        )
        require(
            all(type(count) is int and 3 <= count <= 1024 for count in counts)
            and sum(counts) == len(indices)
            and all(type(index) is int and 0 <= index < len(points) for index in indices),
            'CURRENT_USD_TOPOLOGY_INVALID',
        )
        require(not mesh.GetHoleIndicesAttr().Get(), 'CURRENT_USD_HOLES_UNSUPPORTED')
        transform = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
        vertices = [list(transform.Transform(Gf.Vec3d(*point))) for point in points]
        require(
            all(
                len(point) == 3 and all(math.isfinite(value) for value in point)
                for point in vertices
            ),
            'CURRENT_USD_NONFINITE_GEOMETRY',
        )
        faces, offset = [], 0
        for count in counts:
            faces.append(list(indices[offset : offset + count]))
            offset += count
        require(set(indices) == set(range(len(points))), 'CURRENT_USD_UNUSED_VERTICES')
        meshes[str(prim.GetPath())] = {'vertices': vertices, 'faces': faces}
    require(set(meshes) == authored_meshes, 'CURRENT_USD_AUTHORED_MESH_SCOPE_MISMATCH')
    require(file_record(path, LIMITS) == before, 'CURRENT_USD_ARTIFACT_CHANGED')
    return meshes, {
        'artifact': before,
        'reader': 'OpenUSD',
        'version': '.'.join(map(str, Usd.GetVersion())),
        'meters_per_unit': float(meters),
        'up_axis': str(UsdGeom.GetStageUpAxis(stage)),
        'scope': 'local_static_meshes_with_world_transforms_no_external_composition',
    }

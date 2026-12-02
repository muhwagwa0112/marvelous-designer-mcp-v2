"""Fixed Blender worker: actual import, retopology, skinning, export.

Run only by generated_output_sources with --background --factory-startup
--disable-autoexec --python this_file -- request.json response.json. This worker
reports measurements; it never emits a `production_ready` or native receipt.
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from collections import defaultdict
from pathlib import Path


def require(value, reason):
    if not value:
        raise ValueError(reason)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def invoke(operator, options):
    """The actual installed binary's RNA, not a remembered version, is final."""
    properties = set(operator.get_rna_type().properties.keys()) - {"rna_type"}
    require(set(options) <= properties, "INSTALLED_BLENDER_OPERATOR_OPTIONS_UNAVAILABLE")
    result = operator(**options)
    require(result == {"FINISHED"}, "BLENDER_OPERATOR_NOT_FINISHED")


def import_file(bpy, source, options):
    table = {
        "obj": bpy.ops.wm.obj_import,
        "fbx": bpy.ops.import_scene.fbx,
        "usd": bpy.ops.wm.usd_import,
        "gltf": bpy.ops.import_scene.gltf,
    }
    require(
        source["format"] in table and sha(source["path"]) == source["sha256"],
        "DERIVED_SOURCE_CHANGED",
    )
    require("filepath" not in options, "DERIVED_IMPORT_PATH_IS_FROZEN")
    invoke(table[source["format"]], {**options, "filepath": source["path"]})


def _select(bpy, objects):
    for obj in bpy.context.scene.objects:
        obj.select_set(False)
    for obj in objects:
        obj.select_set(True)
    require(objects, "DERIVED_EMPTY_OBJECT_SELECTION")
    bpy.context.view_layer.objects.active = objects[0]


def _triangles(obj):
    obj.data.calc_loop_triangles()
    return list(obj.data.loop_triangles)


def _barycentric(point, a, b, c):
    v0, v1, v2 = b - a, c - a, point - a
    d00, d01, d11, d20, d21 = v0.dot(v0), v0.dot(v1), v1.dot(v1), v2.dot(v0), v2.dot(v1)
    denominator = d00 * d11 - d01 * d01
    require(abs(denominator) > 1e-24, "DERIVED_SOURCE_TRIANGLE_DEGENERATE")
    v = (d11 * d20 - d01 * d21) / denominator
    w = (d00 * d21 - d01 * d20) / denominator
    values = [1 - v - w, v, w]
    require(
        min(values) >= -1e-6 and max(values) <= 1 + 1e-6, "DERIVED_BARYCENTRIC_PROJECTION_INVALID"
    )
    values = [max(0.0, x) for x in values]
    total = sum(values)
    return [x / total for x in values]


def _surface(obj):
    from mathutils.bvhtree import BVHTree

    triangles = _triangles(obj)
    vertices = [obj.matrix_world @ v.co for v in obj.data.vertices]
    return (
        vertices,
        triangles,
        BVHTree.FromPolygons(vertices, [list(t.vertices) for t in triangles], all_triangles=True),
    )


def _transfer_surface(reference, target, *, maximum_distance):
    """Reproject vertices and interpolate each original face-corner UV."""
    vertices, triangles, tree = _surface(reference)
    uv = reference.data.uv_layers.active
    require(uv is not None, "DERIVED_SOURCE_UV_REQUIRED")
    inverse = target.matrix_world.inverted()
    for vertex in target.data.vertices:
        point, _, index, distance = tree.find_nearest(target.matrix_world @ vertex.co)
        require(
            point is not None and distance <= maximum_distance, "DERIVED_SURFACE_PROJECTION_TOO_FAR"
        )
        vertex.co = inverse @ point
    target.data.update()
    if target.data.uv_layers.active is None:
        target.data.uv_layers.new(name=uv.name)
    target_uv = target.data.uv_layers.active
    target.data.materials.clear()
    for material in reference.data.materials:
        target.data.materials.append(material)
    records = []
    for polygon in target.data.polygons:
        centre = target.matrix_world @ polygon.center
        _, _, nearest, _ = tree.find_nearest(centre)
        polygon.material_index = reference.data.polygons[
            triangles[nearest].polygon_index
        ].material_index
        for loop_index in polygon.loop_indices:
            vertex = target.data.vertices[target.data.loops[loop_index].vertex_index]
            point, _, triangle_index, _ = tree.find_nearest(target.matrix_world @ vertex.co)
            tri = triangles[triangle_index]
            weights = _barycentric(point, *[vertices[i] for i in tri.vertices])
            mapped = [
                sum(w * uv.data[li].uv[axis] for w, li in zip(weights, tri.loops, strict=True))
                for axis in range(2)
            ]
            # A geometric tie may lie on a UV seam. Never choose one arbitrary
            # nearest triangle when those candidates assign different UVs.
            for alternate, _, alternate_index, _distance in tree.find_nearest_range(point, 1e-10):
                alternative = triangles[alternate_index]
                other = _barycentric(alternate, *[vertices[i] for i in alternative.vertices])
                values = [
                    sum(
                        w * uv.data[li].uv[axis]
                        for w, li in zip(other, alternative.loops, strict=True)
                    )
                    for axis in range(2)
                ]
                require(math.dist(values, mapped) <= 1e-8, "DERIVED_UV_PROJECTION_AMBIGUOUS")
            target_uv.data[loop_index].uv = mapped
            records.append(
                {
                    "target_loop": loop_index,
                    "target_vertex": vertex.index,
                    "source_triangle": list(tri.vertices),
                    "source_uv": [list(uv.data[li].uv) for li in tri.loops],
                    "source_positions": [list(vertices[i]) for i in tri.vertices],
                    "weights": weights,
                    "projected_position": list(point),
                    "output_uv": list(target_uv.data[loop_index].uv),
                }
            )
    target.data.update()
    return records


def retopologize(bpy, objects, config):
    """Run the actual installed QuadriFlow, separately per semantic component.

    A multi-material component must already be split by the profile's native
    export scope; otherwise material-boundary preservation is not asserted.
    """
    result = []
    require(type(config["target_faces_by_object"]) is dict, "DERIVED_EXPLICIT_FACE_BUDGET_REQUIRED")
    require(
        set(config["target_faces_by_object"]) == {o.name for o in objects},
        "DERIVED_TARGET_FACE_OBJECT_SET_CHANGED",
    )
    for obj in objects:
        used = {poly.material_index for poly in obj.data.polygons}
        require(len(used) <= 1, "DERIVED_MATERIAL_BOUNDARY_SPLIT_REQUIRED")
        reference = obj.copy()
        reference.data = obj.data.copy()
        bpy.context.collection.objects.link(reference)
        reference.hide_render = True
        _select(bpy, [obj])
        count = config["target_faces_by_object"][obj.name]
        require(
            type(count) is int and 4 <= count <= config["max_faces"], "DERIVED_FACE_BUDGET_INVALID"
        )
        invoke(
            bpy.ops.object.quadriflow_remesh,
            {
                "mode": "FACES",
                "target_faces": count,
                "use_preserve_boundary": True,
                "use_preserve_sharp": True,
                "use_mesh_symmetry": False,
                "seed": config["seed"],
            },
        )
        transfers = _transfer_surface(
            reference, obj, maximum_distance=config["max_projection_distance_blender_units"]
        )
        result.append(
            {
                "object": obj.name,
                "before_faces": len(reference.data.polygons),
                "after_faces": len(obj.data.polygons),
                "uv_transfer": transfers,
            }
        )
        bpy.data.objects.remove(reference, do_unlink=True)
    return result


def _load_rig(bpy, config):
    asset = config["asset"]
    require(
        sha(asset["path"]) == asset["sha256"] and Path(asset["path"]).suffix.lower() == ".blend",
        "DERIVED_APPROVED_RIG_ASSET_CHANGED",
    )
    names = [config["armature_object"], config["weighted_body_object"]]
    with bpy.data.libraries.load(asset["path"], link=False) as (source, target):
        require(set(names) <= set(source.objects), "DERIVED_RIG_OBJECTS_MISSING")
        target.objects = names
    loaded = {o.name: o for o in target.objects}
    for obj in loaded.values():
        bpy.context.collection.objects.link(obj)
    armature, body = loaded[names[0]], loaded[names[1]]
    require(armature.type == "ARMATURE" and body.type == "MESH", "DERIVED_RIG_OBJECT_TYPES_CHANGED")
    require(
        {bone.name for bone in armature.data.bones} == set(config["bones"]),
        "DERIVED_RIG_BONE_SET_CHANGED",
    )
    body.hide_render = True
    return armature, body


def skin(bpy, objects, config):
    """Barycentric transfer from the approved weighted body's bind-pose mesh."""
    armature, body = _load_rig(bpy, config)
    vertices, triangles, tree = _surface(body)
    allowed = set(config["bones"])
    source_groups = {group.index: group.name for group in body.vertex_groups}
    references = []
    for obj in objects:
        obj.vertex_groups.clear()
        groups = {
            name: obj.vertex_groups.get(name) or obj.vertex_groups.new(name=name)
            for name in allowed
        }
        for vertex in obj.data.vertices:
            point, _, index, distance = tree.find_nearest(obj.matrix_world @ vertex.co)
            require(
                point is not None and distance <= config["max_transfer_distance_blender_units"],
                "DERIVED_SKIN_SOURCE_TOO_FAR",
            )
            triangle = triangles[index]
            bary = _barycentric(point, *[vertices[i] for i in triangle.vertices])
            weights = defaultdict(float)
            for ratio, vi in zip(bary, triangle.vertices, strict=True):
                for weight in body.data.vertices[vi].groups:
                    name = source_groups[weight.group]
                    if name in allowed:
                        weights[name] += ratio * weight.weight
            ordered = sorted(weights.items(), key=lambda pair: (-pair[1], pair[0]))[
                : config["max_influences"]
            ]
            total = sum(value for _, value in ordered)
            require(total > 0, "DERIVED_SKIN_SOURCE_UNWEIGHTED")
            for name, weight in ordered:
                groups[name].add([vertex.index], weight / total, "REPLACE")
            references.append(
                {
                    "object": obj.name,
                    "vertex": vertex.index,
                    "body_triangle": list(triangle.vertices),
                    "barycentric": bary,
                    "distance": distance,
                }
            )
        modifier = obj.modifiers.new("generated_approved_armature", "ARMATURE")
        modifier.object = armature
        modifier.use_vertex_groups = True
    return armature, body, references


def snapshot(bpy, objects):
    """Raw world-space vertices, exact face-corner attributes and bone weights."""
    vertices, faces, uvs, corners, scopes, normals, weights = [], [], [], [], [], [], []
    objects_out, materials, triangles_out, triangle_corners, triangle_scopes = [], set(), [], [], []
    for obj in sorted(objects, key=lambda o: o.name):
        base, first = len(vertices), len(faces)
        normal_matrix = obj.matrix_world.to_3x3().inverted().transposed()
        vertices.extend([list(obj.matrix_world @ v.co) for v in obj.data.vertices])
        names = {group.index: group.name for group in obj.vertex_groups}
        weights.extend([{names[g.group]: g.weight for g in v.groups} for v in obj.data.vertices])
        uv = obj.data.uv_layers.active
        for polygon in obj.data.polygons:
            face, detail = [], []
            for loop_index in polygon.loop_indices:
                loop = obj.data.loops[loop_index]
                face.append(base + loop.vertex_index)
                uv_index = None
                if uv is not None:
                    uv_index = len(uvs)
                    uvs.append(list(uv.data[loop_index].uv))
                require(
                    len(obj.data.corner_normals) == len(obj.data.loops),
                    "WORKER_CORNER_NORMAL_SOURCE_UNAVAILABLE",
                )
                normal = normal_matrix @ obj.data.corner_normals[loop_index].vector
                normal.normalize()
                normal_index = len(normals)
                normals.append(list(normal))
                detail.append([base + loop.vertex_index, uv_index, normal_index])
            faces.append(face)
            corners.append(detail)
            material = (
                obj.data.materials[polygon.material_index].name if obj.data.materials else None
            )
            if material is not None:
                materials.add(material)
            scopes.append({"object": obj.name, "groups": [obj.name], "material": material})
        # Blender's actual polygon tessellation is retained separately. Output
        # face_count keeps original polygons; cloth metrics use real triangles.
        local_loop_corners = {
            loop: corners[first + poly.index][position]
            for poly in obj.data.polygons
            for position, loop in enumerate(poly.loop_indices)
        }
        for triangle in _triangles(obj):
            triangles_out.append([base + index for index in triangle.vertices])
            triangle_corners.append([list(local_loop_corners[index]) for index in triangle.loops])
            triangle_scopes.append(dict(scopes[first + triangle.polygon_index]))
        objects_out.append(
            {
                "name": obj.name,
                "first_face": first,
                "face_count": len(faces) - first,
                "first_vertex": base,
                "vertex_count": len(obj.data.vertices),
            }
        )
    return {
        "vertices": vertices,
        "faces": faces,
        "texture_coordinates": uvs,
        "normals": normals,
        "face_corners": corners,
        "face_scopes": scopes,
        "vertex_weights": weights,
        "objects": objects_out,
        "material_slots": sorted(materials),
        "triangles": triangles_out,
        "triangle_corners": triangle_corners,
        "triangle_scopes": triangle_scopes,
    }


def pose_samples(bpy, objects, armature, poses):
    from mathutils import Matrix

    output = {}
    original = {bone.name: bone.matrix_basis.copy() for bone in armature.pose.bones}
    try:
        for identifier, pose in poses.items():
            require(set(pose) == set(original), "DERIVED_POSE_BONE_COVERAGE_CHANGED")
            for name, matrix in pose.items():
                armature.pose.bones[name].matrix_basis = Matrix(matrix)
            bpy.context.view_layer.update()
            graph = bpy.context.evaluated_depsgraph_get()
            positions = []
            for obj in sorted(objects, key=lambda o: o.name):
                evaluated = obj.evaluated_get(graph)
                mesh = evaluated.to_mesh()
                try:
                    require(
                        len(mesh.vertices) == len(obj.data.vertices),
                        "DERIVED_POSE_CHANGED_TOPOLOGY",
                    )
                    positions.extend([list(evaluated.matrix_world @ v.co) for v in mesh.vertices])
                finally:
                    evaluated.to_mesh_clear()
            output[identifier] = positions
    finally:
        for name, matrix in original.items():
            armature.pose.bones[name].matrix_basis = matrix
        bpy.context.view_layer.update()
    return output


def export_file(bpy, objects, armature, output):
    format = output["format"]
    require(not (armature is not None and format == "obj"), "OBJ_CANNOT_DELIVER_REQUESTED_SKINNING")
    table = {
        "obj": bpy.ops.wm.obj_export,
        "fbx": bpy.ops.export_scene.fbx,
        "usd": bpy.ops.wm.usd_export,
        "gltf": bpy.ops.export_scene.gltf,
    }
    options = dict(output["options"])
    require("filepath" not in options and format in table, "DERIVED_EXPORT_OPTIONS_CHANGED")
    path = Path(output["path"])
    require(not path.exists(), "DERIVED_OUTPUT_ALREADY_EXISTS_OBSERVE_ONLY")
    _select(bpy, objects + ([armature] if armature is not None else []))
    invoke(table[format], {**options, "filepath": str(path)})
    require(path.is_file() and path.stat().st_size > 0, "DERIVED_EXPORT_FILE_MISSING")
    return {"path": str(path), "sha256": sha(path), "bytes": path.stat().st_size}


def material_evidence(bpy, objects, artifact):
    values = []
    used = {
        slot.material.name: slot.material
        for obj in objects
        for slot in obj.material_slots
        if slot.material
    }
    for name, material in sorted(used.items()):
        nodes = []
        links = []
        if material.use_nodes:
            for node in material.node_tree.nodes:
                row = {"id": node.name, "type": node.type}
                if node.type == "NORMAL_MAP":
                    row["space"] = node.space
                if node.type == "TEX_IMAGE" and node.image is not None:
                    image = node.image
                    if image.packed_file is not None:
                        image_record = {
                            "kind": "embedded",
                            "sha256": hashlib.sha256(bytes(image.packed_file.data)).hexdigest(),
                            "container": artifact,
                        }
                    else:
                        path = Path(bpy.path.abspath(image.filepath))
                        require(path.is_file(), "WORKER_TEXTURE_FILE_MISSING")
                        image_record = {"kind": "file", "path": str(path), "sha256": sha(path)}
                    row["image"] = {**image_record, "color_space": image.colorspace_settings.name}
                nodes.append(row)
            links = [
                {
                    "from_node": link.from_node.name,
                    "from_socket": link.from_socket.name,
                    "to_node": link.to_node.name,
                    "to_socket": link.to_socket.name,
                }
                for link in material.node_tree.links
            ]
        values.append({"slot": name, "nodes": nodes, "links": links})
    return values


def main():
    import bpy

    args = sys.argv[sys.argv.index("--") + 1 :]
    require(len(args) == 2, "WORKER_REQUEST_AND_RESPONSE_REQUIRED")
    request_path, response_path = map(Path, args)
    request = json.loads(request_path.read_bytes())
    require(request["contract"] == "generated_blender_mesh_v1", "WORKER_REQUEST_CONTRACT_CHANGED")
    # --factory-startup may create a default cube. Only this disposable process
    # is cleared; no user Blender process or file is opened or modified.
    for original in list(bpy.data.objects):
        bpy.data.objects.remove(original, do_unlink=True)
    import_file(bpy, request["source"], request["import_options"])
    objects = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    require(
        objects and sum(len(o.data.vertices) for o in objects) <= request["max_vertices"],
        "WORKER_GEOMETRY_LIMIT",
    )
    reference = snapshot(bpy, objects)
    retopo = []
    armature = body = None
    transfer = []
    if request["mode"] == "derive":
        if request.get("retopology") is not None:
            retopo = retopologize(bpy, objects, request["retopology"])
        if request.get("skinning") is not None:
            armature, body, transfer = skin(bpy, objects, request["skinning"])
    else:
        require(request["mode"] == "inspect", "WORKER_MODE_INVALID")
        armatures = [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]
        require(len(armatures) <= 1, "WORKER_SKELETON_AMBIGUOUS")
        armature = armatures[0] if armatures else None
    geometry = snapshot(bpy, objects)
    bones = (
        []
        if armature is None
        else [
            {
                "name": b.name,
                "parent": None if b.parent is None else b.parent.name,
                "matrix_local": [list(row) for row in b.matrix_local],
            }
            for b in armature.data.bones
        ]
    )
    poses = pose_samples(bpy, objects, armature, request["poses"]) if armature is not None else {}
    artifact = (
        export_file(bpy, objects, armature, request["output"])
        if request["mode"] == "derive"
        else request["source"]
    )
    require(
        sha(request["source"]["path"]) == request["source"]["sha256"],
        "WORKER_SOURCE_CHANGED_DURING_OPERATION",
    )
    response = {
        "contract": request["contract"],
        "nonce": request["nonce"],
        "request_sha256": sha(request_path),
        "source_sha256": request["source"]["sha256"],
        "blender_version": bpy.app.version_string,
        "scene_meters_per_unit": bpy.context.scene.unit_settings.scale_length,
        "reference_geometry": reference,
        "geometry": geometry,
        "skeleton": bones,
        "poses": poses,
        "retopology": retopo,
        "weight_transfer": transfer,
        "artifact": artifact,
        "materials": material_evidence(bpy, objects, artifact),
    }
    with response_path.open("x", encoding="utf-8") as stream:
        json.dump(response, stream, sort_keys=True, separators=(",", ":"), allow_nan=False)


if __name__ == "__main__":
    main()

"""Fixed Blender collector for the 026e31f input-completion package.

Install beside the existing generated_mesh_worker.py. Run only in a new
--background --factory-startup --disable-autoexec Blender process. This module
does not run on import and does not emit registry records or verification flags.
All semantic landmark names, exact file choices and operator options are inputs.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import sys
from pathlib import Path


def require(value, reason):
    if not value:
        raise ValueError(reason)


def sha(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def file_source(value):
    path = Path(value["path"]).resolve(strict=True)
    require(path.is_file() and sha(path) == value["sha256"], "HOST_INPUT_ASSET_CHANGED")
    return {
        "path": str(path),
        "sha256": value["sha256"],
        "bytes": path.stat().st_size,
        "format": value["format"],
    }


def _plain(value):
    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is float:
        require(math.isfinite(value), "HOST_INPUT_NONFINITE_RNA_VALUE")
        return value
    return [_plain(item) for item in value]


def _operator(bpy, key):
    # The same operators used by the existing fixed worker. No eval or callable
    # comes from input JSON; each dotted name is resolved against actual bpy.
    paths = {
        "import:obj": ("wm", "obj_import"),
        "import:fbx": ("import_scene", "fbx"),
        "import:usd": ("wm", "usd_import"),
        "import:gltf": ("import_scene", "gltf"),
        "export:obj": ("wm", "obj_export"),
        "export:fbx": ("export_scene", "fbx"),
        "export:usd": ("wm", "usd_export"),
        "export:gltf": ("export_scene", "gltf"),
        "retopology:quadriflow": ("object", "quadriflow_remesh"),
    }
    require(key in paths, "HOST_INPUT_OPERATOR_NOT_IN_FIXED_TABLE")
    module, name = paths[key]
    return getattr(getattr(bpy.ops, module), name)


def operator_capture(bpy, key, options):
    """Read actual property metadata; never choose axis/scale enum defaults."""
    require(type(options) is dict and "filepath" not in options, "HOST_INPUT_OPTIONS_INVALID")
    try:
        rna = _operator(bpy, key).get_rna_type()
    except (AttributeError, RuntimeError) as error:
        return {
            "availability": "missing",
            "operator": key,
            "reason": type(error).__name__,
            "supplied_options": options,
        }
    properties = {}
    for name in rna.properties:
        if name == "rna_type":
            continue
        item = rna.properties[name]
        row = {"identifier": name, "type": item.type}
        for attribute in (
            "subtype",
            "is_readonly",
            "is_required",
            "array_length",
            "hard_min",
            "hard_max",
            "default",
        ):
            if hasattr(item, attribute):
                value = getattr(item, attribute)
                if (type(value) in (str, bool, int, float) or value is None) and (
                    type(value) is not float or math.isfinite(value)
                ):
                    row[attribute] = value
        if hasattr(item, "default_array"):
            row["default_array"] = _plain(item.default_array)
        if item.type == "ENUM":
            row["enum_items"] = [entry.identifier for entry in item.enum_items if entry.identifier]
        properties[name] = row
    missing = sorted(set(options) - set(properties))
    for name in set(options) & set(properties):
        row, value = properties[name], options[name]
        require(not row.get("is_readonly"), "HOST_INPUT_OPERATOR_PROPERTY_READONLY:" + name)
        if row["type"] == "ENUM":
            values = value if type(value) is list else [value]
            if any(item not in row["enum_items"] for item in values):
                missing.append(name + ":enum_value_unavailable")
    return {
        "availability": "observed" if not missing else "missing",
        "operator": key,
        "properties": properties,
        "supplied_options": options,
        "missing": missing,
    }


def _worker(expected_sha256):
    path = Path(__file__).with_name("generated_mesh_worker.py").resolve(strict=True)
    require(sha(path) == expected_sha256, "HOST_INPUT_FIXED_WORKER_CHANGED")
    spec = importlib.util.spec_from_file_location("_marvd_fixed_mesh_worker", path)
    require(spec is not None and spec.loader is not None, "HOST_INPUT_WORKER_LOADER_UNAVAILABLE")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, {"path": str(path), "sha256": expected_sha256}


def _clear_disposable_scene(bpy):
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)


def _append_rig(bpy, source, selection):
    """The existing worker's library append path, without pre-invented bones."""
    require(source["format"] == "blend", "HOST_INPUT_RIG_BLEND_REQUIRED")
    names = [selection["armature_object"]]
    if selection.get("weighted_body_object"):
        names.append(selection["weighted_body_object"])
    require(len(set(names)) == len(names), "HOST_INPUT_RIG_OBJECT_SELECTION_AMBIGUOUS")
    with bpy.data.libraries.load(source["path"], link=False) as (available, appended):
        inventory = list(available.objects)
        require(set(names) <= set(inventory), "HOST_INPUT_SELECTED_RIG_OBJECT_MISSING")
        appended.objects = names
    objects = {obj.name: obj for obj in appended.objects}
    require(set(objects) == set(names), "HOST_INPUT_APPENDED_OBJECT_NAMES_CHANGED")
    for obj in objects.values():
        bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.update()
    armature = objects[names[0]]
    require(armature.type == "ARMATURE", "HOST_INPUT_ARMATURE_TYPE_CHANGED")
    body = objects.get(selection.get("weighted_body_object"))
    require(body is None or body.type == "MESH", "HOST_INPUT_WEIGHTED_BODY_TYPE_CHANGED")
    return armature, body, inventory


def rig_capture(armature):
    bones = {}
    for bone in armature.data.bones:
        world = armature.matrix_world @ bone.matrix_local
        bones[bone.name] = {
            "parent": None if bone.parent is None else bone.parent.name,
            "matrix_local": [list(row) for row in bone.matrix_local],
            "matrix_world": [list(row) for row in world],
            "origin_world": [world[axis][3] for axis in range(3)],
        }
    pose = {bone.name: [list(row) for row in bone.matrix_basis] for bone in armature.pose.bones}
    # matrix_basis cannot describe an unrecorded IK/constraint/driver evaluator.
    dependencies = [
        {"bone": bone.name, "constraint_count": len(bone.constraints)}
        for bone in armature.pose.bones
        if len(bone.constraints)
    ]
    if len(armature.constraints):
        dependencies.append(
            {"object": armature.name, "constraint_count": len(armature.constraints)}
        )
    animation = armature.animation_data
    if animation is not None and len(animation.drivers):
        dependencies.append({"object": armature.name, "driver_count": len(animation.drivers)})
    return {
        "armature_object": armature.name,
        "bones": bones,
        "pose_matrix_basis": pose,
        "matrix_world": [list(row) for row in armature.matrix_world],
        "unreplayed_pose_dependencies": dependencies,
    }


def landmark_capture(worker, objects, definitions):
    """An authored semantic label selects an actual triangle, never a guessed one."""
    require(type(definitions) is dict and len(definitions) <= 256, "HOST_INPUT_LANDMARK_LIMIT")
    catalog = {obj.name: obj for obj in objects}
    rows = {}
    for name, definition in definitions.items():
        require(
            type(name) is str and name and definition["object"] in catalog,
            "HOST_INPUT_LANDMARK_OBJECT_REQUIRED",
        )
        obj = catalog[definition["object"]]
        triangles = worker._triangles(obj)
        index, weights = definition["triangle_index"], definition["weights"]
        require(
            type(index) is int
            and 0 <= index < len(triangles)
            and len(weights) == 3
            and all(type(w) in (int, float) and math.isfinite(w) and 0 <= w <= 1 for w in weights)
            and abs(sum(weights) - 1.0) <= 1e-12,
            "HOST_INPUT_LANDMARK_TRIANGLE_OR_WEIGHTS_INVALID",
        )
        triangle = triangles[index]
        points = [list(obj.matrix_world @ obj.data.vertices[i].co) for i in triangle.vertices]
        rows[name] = {
            "object": obj.name,
            "triangle_index": index,
            "vertex_indices_in_blender_object": list(triangle.vertices),
            "vertices_world": points,
            "weights": list(weights),
            "position_world": [
                sum(w * p[axis] for w, p in zip(weights, points, strict=True)) for axis in range(3)
            ],
            "semantic_annotation": definition.get("semantic_annotation"),
        }
    return rows


def _geometry(worker, bpy, objects, maximum):
    require(
        objects and sum(len(obj.data.vertices) for obj in objects) <= maximum,
        "HOST_INPUT_GEOMETRY_LIMIT",
    )
    return worker.snapshot(bpy, objects)


def capture(bpy, request, directory):
    require(
        request["contract"] == "md_host_input_capture_v1", "HOST_INPUT_CAPTURE_CONTRACT_CHANGED"
    )
    limits = request["limits"]
    require(
        type(limits["max_vertices"]) is int
        and 0 < limits["max_vertices"] <= 2_000_000
        and type(limits["max_objects"]) is int
        and 0 < limits["max_objects"] <= 4096,
        "HOST_INPUT_FINITE_LIMITS_REQUIRED",
    )
    worker, worker_record = _worker(request["expected_worker_sha256"])
    binary = Path(bpy.app.binary_path).resolve(strict=True)
    report = {
        "contract": request["contract"],
        "state": "raw_capture",
        "source_missing": [],
        "blender": {
            "executable": str(binary),
            "executable_sha256": sha(binary),
            "blender_version": bpy.app.version_string,
            "worker": worker_record,
        },
        "operators": {
            key: operator_capture(bpy, key, options)
            for key, options in request.get("operators", {}).items()
        },
    }
    if request["kind"] == "operators":
        return report
    source = file_source(request["source"])
    report["source"] = source
    _clear_disposable_scene(bpy)
    armature = body = None
    if request["kind"] in {"rig", "pose"}:
        armature, body, inventory = _append_rig(bpy, source, request["rig_selection"])
        report["library_object_names"] = inventory
        report["rig"] = rig_capture(armature)
        if report["rig"]["unreplayed_pose_dependencies"]:
            report["source_missing"].append("baked_pose_without_unreplayed_constraints_or_drivers")
        objects = [] if body is None else [body]
    else:
        require(request["kind"] == "mesh", "HOST_INPUT_CAPTURE_KIND_UNSUPPORTED")
        entry = operator_capture(bpy, "import:" + source["format"], request["import_options"])
        report["operators"][entry["operator"]] = entry
        require(
            entry["availability"] == "observed", "HOST_INPUT_IMPORT_OPERATOR_OPTIONS_UNAVAILABLE"
        )
        worker.import_file(bpy, source, request["import_options"])
        objects = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
        rigs = [obj for obj in bpy.context.scene.objects if obj.type == "ARMATURE"]
        report["armature_count"] = len(rigs)
        if len(rigs) == 1:
            armature = rigs[0]
            report["rig"] = rig_capture(armature)
        elif len(rigs) > 1:
            report["source_missing"].append("unambiguous_imported_armature_selection")
    require(len(objects) <= limits["max_objects"], "HOST_INPUT_OBJECT_LIMIT")
    report["scene_meters_per_unit"] = bpy.context.scene.unit_settings.scale_length
    if objects:
        report["geometry"] = _geometry(worker, bpy, objects, limits["max_vertices"])
        report["materials"] = worker.material_evidence(bpy, objects, source)
        report["landmarks"] = landmark_capture(worker, objects, request.get("landmarks", {}))
        report["objects"] = [
            {
                "name": obj.name,
                "matrix_world": [list(row) for row in obj.matrix_world],
                "modifiers": [{"type": item.type, "name": item.name} for item in obj.modifiers],
            }
            for obj in sorted(objects, key=lambda obj: obj.name)
        ]
    else:
        report["source_missing"].append("weighted_body_object_and_mesh")
    roundtrip = request.get("roundtrip")
    if roundtrip is not None:
        require(objects, "HOST_INPUT_ROUNDTRIP_MESH_REQUIRED")
        filename = roundtrip["filename"]
        require(
            Path(filename).name == filename and filename not in {"", ".", ".."},
            "HOST_INPUT_ROUNDTRIP_FILENAME_INVALID",
        )
        for mode in ("export", "import"):
            key = mode + ":" + roundtrip["format"]
            entry = operator_capture(bpy, key, roundtrip[mode + "_options"])
            report["operators"][key] = entry
            require(
                entry["availability"] == "observed", "HOST_INPUT_ROUNDTRIP_OPERATOR_UNAVAILABLE"
            )
        artifact = worker.export_file(
            bpy,
            objects,
            armature,
            {
                "format": roundtrip["format"],
                "path": str(directory / filename),
                "options": roundtrip["export_options"],
            },
        )
        report["roundtrip"] = {
            "artifact": artifact,
            "format": roundtrip["format"],
            "export_options": roundtrip["export_options"],
            "import_options": roundtrip["import_options"],
            "readback_scope": "fresh_Blender_capture_process_required",
        }
        # The production importer starts in a fresh process. Re-importing here
        # would retain data blocks and could rename materials/rigs, so the
        # emitted artifact is read in a separate invocation of this same script.
        report["source_missing"].append("roundtrip_artifact_fresh_process_readback")
    require(
        sha(source["path"]) == source["sha256"]
        and sha(binary) == report["blender"]["executable_sha256"],
        "HOST_INPUT_SOURCE_OR_EXECUTABLE_CHANGED_DURING_CAPTURE",
    )
    return report


def main():
    import bpy

    args = sys.argv[sys.argv.index("--") + 1 :]
    require(len(args) == 2, "HOST_INPUT_REQUEST_AND_FRESH_DIRECTORY_REQUIRED")
    request_path, directory = Path(args[0]).resolve(strict=True), Path(args[1]).resolve()
    raw = request_path.read_bytes()
    require(0 < len(raw) <= 4 * 1024 * 1024, "HOST_INPUT_REQUEST_SIZE_LIMIT")
    request = json.loads(raw)
    directory.mkdir(parents=True, exist_ok=False)
    report = capture(bpy, request, directory)
    report["request"] = request
    report["request_sha256"] = hashlib.sha256(raw).hexdigest()
    report["collector"] = {"path": str(Path(__file__).resolve()), "sha256": sha(__file__)}
    encoded = json.dumps(report, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    maximum = request["limits"]["max_report_bytes"]
    require(
        type(maximum) is int and 0 < maximum <= 512 * 1024 * 1024 and len(encoded) <= maximum,
        "HOST_INPUT_REPORT_SIZE_LIMIT",
    )
    with (directory / "request.json").open("xb") as stream:
        stream.write(raw)
    with (directory / "capture.json").open("xb") as stream:
        stream.write(encoded)


if __name__ == "__main__":
    main()

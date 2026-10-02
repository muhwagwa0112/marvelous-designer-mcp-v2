"""Blender-side measurement of an Alembic cache over time (run by alembic_time_samples).

Imports the archive into an empty factory scene, then evaluates every imported mesh through the
depsgraph at spread frames of the imported frame range. Evaluation goes through the
MeshSequenceCache modifier Blender attaches to animated meshes, so a cache whose object has no
animation_data still reports its real per-frame geometry. Writes one JSON response; never saves.
"""

import hashlib
import json
import sys


def _digest(rows):
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode("utf-8")).hexdigest()


def main():
    import bpy

    request_path, response_path = sys.argv[sys.argv.index("--") + 1 :][:2]
    with open(request_path, encoding="utf-8") as stream:
        request = json.load(stream)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    plan = request.get("frame_plan")
    if plan is not None:
        bpy.context.scene.render.fps = plan["fps_numerator"]
        bpy.context.scene.render.fps_base = plan["fps_denominator"]
    bpy.ops.wm.alembic_import(
        filepath=request["source"], set_frame_range=True, as_background_job=False
    )
    scene = bpy.context.scene
    fps = scene.render.fps / scene.render.fps_base
    start, end = int(scene.frame_start), int(scene.frame_end)
    count = max(2, min(int(request["sample_count"]), end - start + 1 if end >= start else 2))
    frames = sorted({round(start + (end - start) * index / (count - 1)) for index in range(count)})
    if plan is not None:
        if start > plan["start_frame"] or end < plan["end_frame"]:
            raise ValueError("ALEMBIC_REQUESTED_RANGE_OUTSIDE_ARCHIVE")
        frames = list(plan["frames"])
    meshes = [obj for obj in scene.objects if obj.type == "MESH"]
    samples, first = [], {}
    for frame in frames:
        scene.frame_set(frame)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        objects = {}
        for obj in meshes:
            evaluated = obj.evaluated_get(depsgraph)
            mesh = evaluated.to_mesh()
            rows = [[round(c, 6) for c in vertex.co] for vertex in mesh.vertices]
            faces = [list(polygon.vertices) for polygon in mesh.polygons]
            evaluated.to_mesh_clear()
            entry = {
                "vertex_count": len(rows),
                "face_count": len(faces),
                "points_sha256": _digest(rows),
                "topology_sha256": _digest(faces),
            }
            base = first.setdefault(obj.name, rows)
            entry["max_delta_from_first"] = (
                max(
                    (
                        abs(a - b)
                        for r, s in zip(rows, base, strict=False)
                        for a, b in zip(r, s, strict=False)
                    ),
                    default=0.0,
                )
                if len(rows) == len(base)
                else None
            )
            objects[obj.name] = entry
        samples.append({"frame": frame, "seconds": (frame - start) / fps, "objects": objects})
    response = {
        "nonce": request["nonce"],
        "source_sha256": request["source_sha256"],
        "blender_version": bpy.app.version_string,
        "fps": fps,
        "frame_start": start,
        "frame_end": end,
        "mesh_objects": [obj.name for obj in meshes],
        "modifiers": {obj.name: [m.type for m in obj.modifiers] for obj in meshes},
        "animation_data": {obj.name: obj.animation_data is not None for obj in meshes},
        "samples": samples,
    }
    with open(response_path, "w", encoding="utf-8") as stream:
        json.dump(response, stream)


main()

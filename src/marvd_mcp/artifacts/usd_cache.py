"""Read local authored mesh samples using optional OpenUSD 25.11 Sdf APIs.

No stage, composition, interpolation, transforms or external assets are evaluated.
The caller authorizes the filesystem path. File hashes detect ordinary changes,
not adversarial replacement. Sdf parses the layer before Python can bound its
specs/arrays; these limits are not a native parser memory sandbox.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import replace
from pathlib import Path

from ..presets.export_profiles import ExportError
from .paths import InspectionLimits, file_record

_DEFAULT_LIMITS = InspectionLimits()

__all__ = ["read_usd_cache"]

_LAYER_METADATA = frozenset(
    {
        "comment",
        "documentation",
        "defaultPrim",
        "startTimeCode",
        "endTimeCode",
        "timeCodesPerSecond",
        "framesPerSecond",
        "metersPerUnit",
        "upAxis",
        "primChildren",
    }
)
_COMPOSITION_FIELDS = frozenset(
    {
        "references",
        "payload",
        "payloads",
        "inheritPaths",
        "specializes",
        "relocates",
        "variantSelection",
        "variantSelections",
        "variantSetNames",
        "variantChildren",
        "variantSetChildren",
        "instanceable",
    }
)


def _digest(value) -> str:
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
        ).encode("utf-8")
    ).hexdigest()


def _positive_limit(value) -> None:
    if type(value) is not int or value <= 0:
        raise ExportError("USD_CACHE_LIMIT_INVALID")


def _schedule(layer, attr, max_samples: int) -> list[float]:
    times = layer.ListTimeSamplesForPath(attr.path)
    if len(times) > max_samples:
        raise ExportError("USD_CACHE_SAMPLE_LIMIT", str(attr.path))
    result = sorted(float(time) for time in times)
    if any(not math.isfinite(time) for time in result) or any(
        b <= a for a, b in zip(result, result[1:], strict=False)
    ):
        raise ExportError("USD_CACHE_TIME_INVALID", str(attr.path))
    return result


def _local_metadata(layer) -> dict:
    if layer.subLayerPaths:
        raise ExportError("USD_CACHE_SUBLAYERS_UNSUPPORTED")
    root = layer.pseudoRoot
    keys = set(root.ListInfoKeys())
    unsupported = keys - _LAYER_METADATA
    if unsupported:
        raise ExportError("USD_CACHE_LAYER_METADATA_UNSUPPORTED", ", ".join(sorted(unsupported)))
    if not layer.HasTimeCodesPerSecond():
        raise ExportError("USD_CACHE_TIME_CODES_PER_SECOND_REQUIRED")
    rate = float(layer.timeCodesPerSecond)
    if not math.isfinite(rate) or rate <= 0:
        raise ExportError("USD_CACHE_TIME_CODES_PER_SECOND_INVALID")
    metadata = {"timeCodesPerSecond": rate}
    for key in ("startTimeCode", "endTimeCode", "framesPerSecond", "metersPerUnit"):
        if key in keys:
            value = root.GetInfo(key)
            if (
                type(value) not in (int, float)
                or not math.isfinite(value)
                or key in {"framesPerSecond", "metersPerUnit"}
                and value <= 0
            ):
                raise ExportError("USD_CACHE_LAYER_METADATA_INVALID", key)
            metadata[key] = float(value)
    if "upAxis" in keys:
        axis = str(root.GetInfo("upAxis"))
        if axis not in {"Y", "Z"}:
            raise ExportError("USD_CACHE_LAYER_METADATA_INVALID", "upAxis")
        metadata["upAxis"] = axis
    return metadata


def _local_material_connection(layer, prim, prop, maximum):
    """Admit inert, local shading links; never resolve or evaluate their values."""

    def material(node):
        for _ in range(256):
            if node is None:
                return None
            if node.typeName == 'Material':
                return node.path
            node = node.nameParent
        return None

    if (
        prim.typeName not in ('Material', 'Shader')
        or type(prop).__name__ != 'AttributeSpec'
        or not str(prop.name).startswith(('inputs:', 'outputs:'))
    ):
        return False
    scope = material(prim)
    links = prop.GetInfo('connectionPaths')
    if scope is None or not links.isExplicit:
        return False
    paths = list(links.explicitItems)
    if not paths or len(paths) > maximum:
        return False
    for path in paths:
        if (
            not path.IsAbsolutePath()
            or not path.IsPropertyPath()
            or path.ContainsPrimVariantSelection()
            or not path.HasPrefix(scope)
        ):
            return False
        target = layer.GetPropertyAtPath(path)
        if (
            target is None
            or type(target).__name__ != 'AttributeSpec'
            or target.owner.typeName not in ('Material', 'Shader')
            or material(target.owner) != scope
            or not str(target.name).startswith(('inputs:', 'outputs:'))
        ):
            return False
    return True


def _inspect_specs(
    layer,
    requested: tuple[str, ...],
    limits: InspectionLimits,
    max_samples: int,
    allow_local_material_connections=False,
) -> dict:
    """Bounded iterative traversal, including unrequested branches for hazards."""
    found = {}
    wanted = set(requested)
    records = 0
    stack = [iter(layer.rootPrims)]
    while stack:
        prim = next(stack[-1], None)
        if prim is None:
            stack.pop()
            continue
        records += 1
        if records > limits.max_records:
            raise ExportError("USD_CACHE_SPEC_LIMIT")
        fields = set(prim.ListInfoKeys())
        if (
            fields & _COMPOSITION_FIELDS
            or prim.variantSets
            or any(key.startswith("clip") for key in fields)
        ):
            raise ExportError("USD_CACHE_COMPOSITION_UNSUPPORTED", str(prim.path))
        if "active" in fields and not prim.GetInfo("active"):
            raise ExportError("USD_CACHE_INACTIVE_PRIM_UNSUPPORTED", str(prim.path))
        # Geometry connections remain forbidden. Native MD exports may include
        # local shading graphs even when material export is disabled; callers
        # can admit only those inert links, without composing a stage.
        for prop in prim.properties.values():
            records += 1
            if records > limits.max_records:
                raise ExportError("USD_CACHE_SPEC_LIMIT")
            if "connectionPaths" in prop.ListInfoKeys():
                if not (
                    allow_local_material_connections
                    and _local_material_connection(layer, prim, prop, limits.max_records - records)
                ):
                    raise ExportError("USD_CACHE_CONNECTIONS_UNSUPPORTED", str(prop.path))
                records += len(prop.GetInfo('connectionPaths').explicitItems)
        for attr in prim.attributes.values():
            name = str(attr.name)
            if name.startswith("clips:"):
                raise ExportError("USD_CACHE_CLIPS_UNSUPPORTED", str(attr.path))
            if (name == "xformOpOrder" or name.startswith("xformOp:")) and _schedule(
                layer, attr, max_samples
            ):
                raise ExportError("USD_CACHE_ANIMATED_TRANSFORM_UNSUPPORTED", str(attr.path))
        name = str(prim.path)
        if name in wanted:
            if prim.typeName != "Mesh":
                raise ExportError("USD_CACHE_PRIM_NOT_MESH", name)
            found[name] = prim
        stack.append(iter(prim.nameChildren.values()))
    for name in requested:
        if name not in found:
            raise ExportError("USD_CACHE_MESH_MISSING", name)
    return found


def _attribute(prim, name: str):
    attr = prim.attributes.get(name)
    if attr is None:
        raise ExportError("USD_CACHE_ATTRIBUTE_MISSING", f"{prim.path}.{name}")
    return attr


def _mesh_samples(
    layer, prim, max_samples: int, max_points: int, budget: list[int], motion: dict | None = None
) -> tuple[list[float], list[str]]:
    points = _attribute(prim, "points")
    counts = _attribute(prim, "faceVertexCounts")
    indices = _attribute(prim, "faceVertexIndices")
    if (
        str(points.typeName) not in {"point3f[]", "float3[]", "double3[]", "half3[]"}
        or str(counts.typeName) != "int[]"
        or str(indices.typeName) != "int[]"
    ):
        raise ExportError("USD_CACHE_ATTRIBUTE_TYPE_UNSUPPORTED", str(prim.path))
    times = _schedule(layer, points, max_samples)
    if not times:
        raise ExportError("USD_CACHE_AUTHORED_POINTS_SAMPLES_REQUIRED", str(prim.path))
    count_times = _schedule(layer, counts, max_samples)
    index_times = _schedule(layer, indices, max_samples)
    static_topology = not count_times and not index_times
    if static_topology:
        if not counts.HasDefaultValue() or not indices.HasDefaultValue():
            raise ExportError("USD_CACHE_TOPOLOGY_DEFAULTS_REQUIRED", str(prim.path))
    elif count_times != times or index_times != times:
        raise ExportError("USD_CACHE_TOPOLOGY_SCHEDULE_UNSUPPORTED", str(prim.path))
    hashes, first = [], None
    topology_point_count, topology_hash = None, None
    for time in times:
        vertices = layer.QueryTimeSample(points.path, time)
        face_counts = (
            counts.default if static_topology else layer.QueryTimeSample(counts.path, time)
        )
        face_indices = (
            indices.default if static_topology else layer.QueryTimeSample(indices.path, time)
        )
        # A value block or absent value must never turn into a default/held value.
        if any(
            value is None or not hasattr(value, "__len__")
            for value in (vertices, face_counts, face_indices)
        ):
            raise ExportError("USD_CACHE_SAMPLE_VALUE_INVALID", str(prim.path))
        point_count = len(vertices)
        if not 0 < point_count <= max_points:
            raise ExportError("USD_CACHE_POINT_LIMIT_OR_EMPTY", str(prim.path))
        reuse_topology = static_topology and topology_point_count == point_count
        budget[0] -= 3 * point_count + (
            0 if reuse_topology else len(face_counts) + len(face_indices)
        )
        if budget[0] < 0:
            raise ExportError("USD_CACHE_TOTAL_VALUES_LIMIT")
        for point in vertices:
            if len(point) != 3 or any(not math.isfinite(float(value)) for value in point):
                raise ExportError("USD_CACHE_POINTS_INVALID", str(prim.path))
        if not reuse_topology:
            if any(type(count) is not int or count < 3 for count in face_counts):
                raise ExportError("USD_CACHE_FACE_COUNTS_INVALID", str(prim.path))
            if sum(face_counts) != len(face_indices):
                raise ExportError("USD_CACHE_FACE_INDEX_COUNT_MISMATCH", str(prim.path))
            if any(
                type(index) is not int or not 0 <= index < point_count for index in face_indices
            ):
                raise ExportError("USD_CACHE_FACE_INDEX_OUT_OF_RANGE", str(prim.path))
            topology_hash = _digest(
                {
                    "schema": "usd-authored-polygon-topology-v1",
                    "point_count": point_count,
                    "face_vertex_counts": list(face_counts),
                    "face_vertex_indices": list(face_indices),
                }
            )
            topology_point_count = point_count
        hashes.append(topology_hash)
        if motion is not None:
            # R03: a structurally valid cache that repeats one pose is not an animation cache.
            rows = [tuple(float(value) for value in point) for point in vertices]
            motion.setdefault("point_hashes", []).append(_digest(rows))
            if first is None:
                first = rows
            elif len(rows) == len(first):
                delta = max(
                    abs(a - b)
                    for row, base in zip(rows, first, strict=False)
                    for a, b in zip(row, base, strict=False)
                )
                motion["max_point_delta_from_first"] = max(
                    motion.get("max_point_delta_from_first", 0.0), delta
                )
    return times, hashes


def read_usd_cache(
    path,
    *,
    mesh_paths: tuple[str, ...],
    limits=_DEFAULT_LIMITS,
    max_samples=10000,
    max_points=1000000,
    max_total_values=10000000,
    allow_local_material_connections=False,
) -> dict:
    """Return JSON primitives for exactly the requested explicit Mesh prims.

    max_samples bounds each authored schedule; max_points bounds each mesh's
    sample. max_total_values counts inspected XYZ scalars and topology integers.
    Authored static topology is validated once for each change in point count;
    its validated hash is reused when the point count is unchanged.
    Every authored point sample is still inspected in full across all
    requested mesh samples. max_records
    bounds traversed prim/property specs and requested paths; file/total byte
    limits bound the source file. Text/line limits do not apply to native Sdf.
    Topology hashes are aligned with actual, possibly nonconsecutive times.
    recorded_frame_count means authored sample count, not native recording proof.
    """
    if not isinstance(limits, InspectionLimits):
        raise ExportError("USD_CACHE_LIMIT_INVALID")
    if type(allow_local_material_connections) is not bool:
        raise ExportError('USD_CACHE_MATERIAL_CONNECTION_MODE_INVALID')
    for value in (
        max_samples,
        max_points,
        max_total_values,
        limits.max_file_bytes,
        limits.max_total_bytes,
        limits.max_records,
        limits.max_files,
    ):
        _positive_limit(value)
    if (
        type(mesh_paths) is not tuple
        or not mesh_paths
        or len(mesh_paths) > limits.max_records
        or any(type(name) is not str or not name for name in mesh_paths)
        or len(set(mesh_paths)) != len(mesh_paths)
    ):
        raise ExportError("USD_CACHE_EXPLICIT_UNIQUE_MESH_PATHS_REQUIRED")
    try:
        from pxr import Sdf
    except (ImportError, OSError) as exc:
        raise ExportError(
            "USD_CACHE_OPENUSD_DEPENDENCY_UNAVAILABLE",
            "Optional OpenUSD 25.11 Python binding pxr.Sdf is required: " + str(exc),
        ) from exc
    try:
        for name in mesh_paths:
            sdf_path = Sdf.Path(name)
            if (
                not sdf_path.IsAbsolutePath()
                or not sdf_path.IsPrimPath()
                or sdf_path.ContainsPrimVariantSelection()
                or str(sdf_path) != name
            ):
                raise ExportError("USD_CACHE_MESH_PATH_INVALID", name)
        source = Path(path)
        if source.suffix.lower() not in {".usd", ".usda", ".usdc"}:
            raise ExportError("USD_CACHE_FILE_FORMAT_UNSUPPORTED", source.suffix)
        file_limits = replace(
            limits, max_file_bytes=min(limits.max_file_bytes, limits.max_total_bytes)
        )
        before = file_record(source, file_limits)
        layer = Sdf.Layer.OpenAsAnonymous(str(source))
        if layer is None:
            raise ExportError("USD_CACHE_LAYER_OPEN_FAILED", str(source))
        metadata = _local_metadata(layer)
        prims = _inspect_specs(
            layer, mesh_paths, limits, max_samples, allow_local_material_connections
        )
        if allow_local_material_connections:
            metadata['material_connection_scope'] = 'local_shading_links_only_not_evaluated'
        budget = [max_total_values]
        common_times = None
        per_mesh = {}
        motion = {}
        for name in mesh_paths:
            mesh_motion = motion.setdefault(name, {})
            times, hashes = _mesh_samples(
                layer, prims[name], max_samples, max_points, budget, mesh_motion
            )
            if common_times is not None and times != common_times:
                raise ExportError("USD_CACHE_MESH_SAMPLE_SCHEDULE_MISMATCH", name)
            common_times = times
            per_mesh[name] = hashes
        seconds = [time / metadata["timeCodesPerSecond"] for time in common_times]
        if any(not math.isfinite(time) for time in seconds) or any(
            b <= a for a, b in zip(seconds, seconds[1:], strict=False)
        ):
            raise ExportError("USD_CACHE_SECONDS_INVALID")
        topology_hashes = [
            _digest(
                {
                    "schema": "usd-authored-mesh-set-topology-v1",
                    "meshes": {name: per_mesh[name][index] for name in sorted(per_mesh)},
                }
            )
            for index in range(len(common_times))
        ]
        after = file_record(source, file_limits)
        if before != after:
            raise ExportError("ARTIFACT_CHANGED_DURING_INSPECTION")
        result = {
            "cache_sha256": before["sha256"],
            "mesh_paths": list(mesh_paths),
            "time_samples_seconds": seconds,
            "authored_time_codes": common_times,
            "topology_hashes": topology_hashes,
            "mesh_topology_hashes": per_mesh,
            "recorded_frame_count": len(common_times),
            "motion": {
                name: {
                    "distinct_point_samples": len(set(value.get("point_hashes", []))),
                    "max_point_delta_from_first": value.get("max_point_delta_from_first", 0.0),
                    "scope": "authored mesh-local points, same index against the first sample",
                }
                for name, value in sorted(motion.items())
            },
            "metadata": {
                "source_scope": "authored_local_layer_mesh_samples",
                "reader": "pxr.Sdf.Layer.OpenAsAnonymous",
                "stage_metadata": metadata,
                "time_scope": "authored_time_code_divided_by_explicit_timeCodesPerSecond",
                "time_origin": "time_code_zero_no_startTimeCode_subtraction",
                "coordinate_scope": "authored_mesh_local_points_transforms_not_applied",
                "topology_scope": "ordered_polygon_counts_indices_and_point_count_only",
                "recorded_frame_count_scope": "authored_sample_count_not_native_recording_proof",
                "reference_scope": "single_local_layer_no_composition_or_external_resolution",
                "native_recording_verified": False,
                "consumer_world_coordinates_verified": False,
                "composition_evaluated": False,
                "interpolation_applied": False,
                "inspected_scalar_values": max_total_values - budget[0],
            },
        }
        result["evidence_id"] = "usd-authored-cache-v1:" + _digest(result)
        return result
    except ExportError:
        raise
    except Exception as exc:
        # Sdf/Tf parse and conversion failures must remain visible to the caller.
        raise ExportError("USD_CACHE_READ_FAILED", f"{type(exc).__name__}: {exc}") from exc

"""Concrete installed consumers and SDK-free original-file readers.

Deploy as marvd_mcp.generated_consumer_sources. Configuration is the same
installed profile configuration used by domain_runtime.export_factory; JSON
cannot install a callable. The caller authenticates the containing signed
finalizer parent before calling authenticate_consumer_journal.
"""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from marvd_mcp.artifacts.paths import InspectionLimits, checked_path, file_record
from marvd_mcp.generated_candidates import EvidenceRejected
from marvd_mcp.shared.codec import canonical_bytes, digest


def _require(value, reason):
    if not value:
        raise EvidenceRejected(reason)


def _json(path, *, roots, maximum=64 * 1024 * 1024):
    path = checked_path(Path(path), tuple(Path(p) for p in roots))
    _require(
        path.is_file() and 0 < path.stat().st_size <= maximum,
        "GENERATED_CONSUMER_ORIGINAL_FILE_MISSING_OR_OVERSIZED",
    )
    raw = path.read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def build_consumer(bridge, config, *, format, consumer_id, session=None, selection=None):
    """Actual base-137 constructor arguments; no subprocess is started here."""
    from marvd_mcp.artifacts.blender_consumer import BlenderObjConsumer
    from marvd_mcp.artifacts.mesh_import_consumer import MeshImportConsumer
    from marvd_mcp.artifacts.usd_mesh_consumer import UsdMeshConsumer

    _require(type(config) is dict, "GENERATED_INSTALLED_CONSUMER_CONFIG_REQUIRED")
    args = deepcopy(config)
    kind = args.pop("kind")
    root = bridge.root / "consumer-evidence"
    if kind == "blender_generated_gltf" and format == "gltf":
        return GeneratedGltfConsumer(
            bridge, config, consumer_id=consumer_id, session=session, selection=selection
        )
    if kind == "blender_obj" and format == "obj":
        return BlenderObjConsumer(consumer_id=consumer_id, evidence_root=root, **args)
    if kind == "blender_mesh_import" and args.pop("format", None) == format:
        _require(format in {"obj", "fbx"}, "GENERATED_CONSUMER_FORMAT_UNSUPPORTED")
        return MeshImportConsumer(
            format=format, consumer_id=consumer_id, evidence_root=root, **args
        )
    if kind == "usd_mesh_extents" and format == "usd":
        return UsdMeshConsumer(consumer_id=consumer_id, evidence_root=root, **args)
    raise EvidenceRejected("GENERATED_INSTALLED_CONSUMER_FORMAT_MISMATCH:" + format)


class ConsumerRouter:
    """One concrete requested consumer per output format, selected by profile."""

    def __init__(self, bridge, configs, *, consumer_id, formats, session=None, selection=None):
        _require(set(configs) == set(formats), "GENERATED_CONSUMER_FORMAT_COVERAGE_REQUIRED")
        self.consumers = {
            fmt: build_consumer(
                bridge,
                configs[fmt],
                format=fmt,
                consumer_id=consumer_id,
                session=session,
                selection=selection,
            )
            for fmt in formats
        }

    def __call__(self, path, context):
        format = context["profile"]["format"]
        _require(format in self.consumers, "GENERATED_UNREQUESTED_CONSUMER_FORMAT")
        return self.consumers[format](path, context)


def _gltf_request(config, source):
    _require(
        config.get("kind") == "blender_generated_gltf" and config.get("format") == "gltf",
        "GENERATED_GLTF_CONSUMER_CONFIGURATION_CHANGED",
    )
    _require(
        type(config.get("max_vertices")) is int and config["max_vertices"] > 0,
        "GENERATED_GLTF_CONSUMER_VERTEX_BOUND_REQUIRED",
    )
    _require(
        type(config.get("import_options")) is dict and type(config.get("poses")) is dict,
        "GENERATED_GLTF_CONSUMER_IMPORT_CONFIGURATION_REQUIRED",
    )
    return {
        "mode": "inspect",
        "source": {**deepcopy(source), "format": "gltf"},
        "import_options": deepcopy(config["import_options"]),
        "max_vertices": config["max_vertices"],
        "poses": deepcopy(config["poses"]),
    }


def _gltf_measurements(response, config):
    """Recompute extents from generated_mesh_worker.snapshot's real world vertices.

    Decoded coordinates are installed and qualified for this importer. The
    worker's scene scale is retained as an observation, never multiplied again
    or used as a substitute for that coordinate mapping.
    """
    from marvd_mcp.garment_quality import canonical_vertices

    geometry = response["geometry"]
    _require(
        type(geometry.get("vertices")) is list
        and 0 < len(geometry["vertices"]) <= config["max_vertices"],
        "GENERATED_GLTF_DECODED_VERTEX_LIMIT",
    )
    points = canonical_vertices(geometry["vertices"], config["decoded_coordinates"])
    objects, scopes, faces = geometry["objects"], geometry["face_scopes"], geometry["faces"]
    _require(
        type(objects) is list and objects and len(scopes) == len(faces),
        "GENERATED_GLTF_OBJECT_LAYOUT_INVALID",
    )
    meshes, names, next_vertex, next_face = [], set(), 0, 0
    for row in objects:
        name = row["name"]
        first, count, face_first, face_count = (
            row[key] for key in ("first_vertex", "vertex_count", "first_face", "face_count")
        )
        _require(
            type(name) is str
            and name
            and name not in names
            and all(type(value) is int for value in (first, count, face_first, face_count))
            and first == next_vertex
            and face_first == next_face
            and count > 0
            and face_count >= 0
            and first + count <= len(points)
            and face_first + face_count <= len(faces),
            "GENERATED_GLTF_OBJECT_VERTEX_OR_FACE_RANGE_CHANGED",
        )
        names.add(name)
        material_names = set()
        for face, scope in zip(
            faces[face_first : face_first + face_count],
            scopes[face_first : face_first + face_count],
            strict=True,
        ):
            _require(
                scope.get("object") == name
                and len(face) >= 3
                and all(type(index) is int and first <= index < first + count for index in face),
                "GENERATED_GLTF_OBJECT_FACE_BINDING_CHANGED",
            )
            material = scope.get("material")
            if material is not None:
                _require(type(material) is str and material, "GENERATED_GLTF_MATERIAL_NAME_INVALID")
                material_names.add(material)
        actual = points[first : first + count]
        minimum = [min(point[axis] for point in actual) for axis in range(3)]
        maximum = [max(point[axis] for point in actual) for axis in range(3)]
        meshes.append(
            {
                "name": name,
                "vertices": count,
                "dimensions": [b - a for a, b in zip(minimum, maximum, strict=True)],
                "aabb_min": minimum,
                "aabb_max": maximum,
                "materials": sorted(material_names),
            }
        )
        next_vertex, next_face = first + count, face_first + face_count
    _require(
        next_vertex == len(points) and next_face == len(faces),
        "GENERATED_GLTF_OBJECT_GEOMETRY_COVERAGE_CHANGED",
    )
    return {
        "format": "gltf",
        "mesh_count": len(meshes),
        "meshes": meshes,
        "coordinate_space": "canonical_mm",
        "import_axes": deepcopy(config["decoded_coordinates"]["axis_transform"]),
        "scene_meters_per_unit": response["scene_meters_per_unit"],
    }


class GeneratedGltfConsumer:
    """One actual, journaled glTF import through the installed mesh worker."""

    def __init__(self, bridge, config, *, consumer_id, session, selection):
        _require(
            session is not None
            and session.bridge is bridge
            and type(selection) is dict
            and selection.get("finalize_action_id"),
            "GENERATED_GLTF_PARENT_CONTEXT_REQUIRED",
        )
        self.bridge, self.session = bridge, session
        self.config, self.selection = deepcopy(config), deepcopy(selection)
        self.consumer_id = consumer_id

    def __call__(self, path, context):
        from marvd_mcp.artifacts.consumer import (
            compare_consumer_measurements,
            validate_consumer_expectation,
        )
        from marvd_mcp.generated_output_sources import run_blender_once

        _require(
            context.get("profile", {}).get("format") == "gltf"
            and (context.get("consumer_expectation") or {}).get("kind") == "gltf_mesh_extents",
            "GENERATED_GLTF_EXPECTATION_REQUIRED",
        )
        validate_consumer_expectation(context["consumer_expectation"])
        source = checked_path(Path(path), tuple(self.bridge.output_roots))
        original = file_record(source, InspectionLimits())
        response, receipt = run_blender_once(
            self.session,
            self.selection,
            key="consumer:gltf",
            request=_gltf_request(self.config, original),
            installed=self.config["blender"],
        )
        _require(
            file_record(source, InspectionLimits()) == original,
            "GENERATED_GLTF_INPUT_CHANGED_DURING_IMPORT",
        )
        evidence_path = checked_path(
            Path(receipt["response_path"]), tuple(self.bridge.output_roots)
        )
        observation = {
            "consumer_id": self.consumer_id,
            "evidence_id": receipt["request_id"],
            "evidence_origin": "installed_blender_process",
            "state": "passed",
            "measurements": _gltf_measurements(response, self.config),
            "consumer_version": response["blender_version"],
            "evidence_path": str(evidence_path),
            "response_sha256": file_record(evidence_path, InspectionLimits())["sha256"],
            "process_receipt": deepcopy(receipt),
            "material_scope": "decoded_face_material_presence_only",
        }
        comparison = compare_consumer_measurements(
            observation,
            context["consumer_expectation"],
            require_materials=bool(context["profile"].get("require_materials", False)),
        )
        return {
            **observation,
            "comparison": comparison,
            "state": "passed" if comparison["passed"] else "failed",
        }


def _authenticate_gltf(bridge, config, journal, source, *, session, selection):
    """Pure original reader: no process start, new import or native SDK call."""
    from marvd_mcp.generated_output_sources import read_blender_original

    _require(
        session is not None and session.bridge is bridge and type(selection) is dict,
        "GENERATED_GLTF_PARENT_CONTEXT_REQUIRED",
    )
    response, receipt = read_blender_original(
        session, key="consumer:gltf", installed=config["blender"]
    )
    identifier = str(
        uuid5(
            NAMESPACE_URL,
            "marvd:generated-external:" + selection["finalize_action_id"] + ":consumer:gltf",
        )
    )
    expected = {
        **_gltf_request(config, journal["input"]),
        "contract": "generated_blender_mesh_v1",
        "nonce": identifier,
    }
    path = checked_path(Path(receipt["response_path"]), tuple(bridge.output_roots))
    request, _ = _json(path.parent / "request.json", roots=tuple(bridge.output_roots))
    observed = journal["observation"]
    _require(
        canonical_bytes(request) == canonical_bytes(expected)
        and receipt["request_id"] == observed["evidence_id"] == identifier
        and receipt == observed["process_receipt"]
        and Path(observed["evidence_path"]).resolve() == path.resolve()
        and observed["response_sha256"] == file_record(path, InspectionLimits())["sha256"]
        and response["source_sha256"] == journal["input"]["sha256"]
        and response["blender_version"] == observed["consumer_version"]
        and Path(request["source"]["path"]).resolve() == source.resolve(),
        "GENERATED_GLTF_ORIGINAL_PROCESS_BINDING_CHANGED",
    )
    return _gltf_measurements(response, config)


def _blender_projection(response, request, context, *, kind):
    if kind == "blender_obj":
        return deepcopy(response["measurements"])
    measured = {
        "format": response["format"],
        "mesh_count": response["mesh_count"],
        "meshes": deepcopy(response["meshes"]),
        "import_axes": deepcopy(response["import_axes"]),
        "scene_meters_per_unit": response["scene_meters_per_unit"],
    }
    if (context.get("consumer_expectation") or {}).get("kind") == "obj_group_meshes":
        from marvd_mcp.artifacts.obj_groups import source_groups

        _require(
            request["format"] == "obj" and request["split_groups"] is True,
            "GENERATED_CONSUMER_GROUP_ROUTE_CHANGED",
        )
        measured["source_groups"] = source_groups(Path(request["source"]))
        measured["source_pattern_fabrics"] = deepcopy(context.get("source_pattern_fabrics"))
    return measured


def authenticate_consumer_journal(bridge, config, format, journal, *, session=None, selection=None):
    """Read original request/response; never start Blender or re-import a mesh.

    `journal` must come from the already authenticated original parent. A passed
    result needs both its exact source file and exact consumer response. Known
    non-passing results remain non-passing; they are never retried by this reader.
    """
    _require(journal.get("state") == "settled", "GENERATED_CONSUMER_UNKNOWN_OBSERVE_ONLY")
    observed, context = journal["observation"], journal["context"]
    _require(
        observed.get("consumer_id") == journal["consumer_id"]
        and journal["expectation_sha256"] == digest(context.get("consumer_expectation")),
        "GENERATED_CONSUMER_ORIGINAL_CONTEXT_CHANGED",
    )
    source = checked_path(Path(journal["input"]["path"]), tuple(bridge.output_roots))
    _require(
        file_record(source, InspectionLimits()) == journal["input"],
        "GENERATED_CONSUMER_ORIGINAL_INPUT_CHANGED",
    )
    if observed.get("state") != "passed":
        _require(
            observed.get("state") in {"failed", "unavailable", "not_tested"},
            "GENERATED_CONSUMER_RESULT_STATE_INVALID",
        )
        return deepcopy(observed)
    if config["kind"] == "blender_generated_gltf":
        _require(
            format == "gltf"
            and context.get("profile", {}).get("format") == "gltf"
            and (context.get("consumer_expectation") or {}).get("kind") == "gltf_mesh_extents",
            "GENERATED_GLTF_ORIGINAL_FORMAT_CHANGED",
        )
        measured = _authenticate_gltf(
            bridge, config, journal, source, session=session, selection=selection
        )
        _require(
            canonical_bytes(measured) == canonical_bytes(observed["measurements"]),
            "GENERATED_CONSUMER_RECONSTRUCTED_MEASUREMENT_CHANGED",
        )
        from marvd_mcp.artifacts.consumer import compare_consumer_measurements

        comparison = compare_consumer_measurements(
            observed,
            context["consumer_expectation"],
            require_materials=bool(context.get("profile", {}).get("require_materials", False)),
        )
        return {
            **deepcopy(observed),
            "comparison": comparison,
            "state": "passed" if comparison["passed"] else "failed",
        }
    root = bridge.root / "consumer-evidence"
    path = checked_path(Path(observed["evidence_path"]), (root,))
    _require(
        path.parent.name == observed["evidence_id"], "GENERATED_CONSUMER_EVIDENCE_LOCATOR_CHANGED"
    )
    response, checksum = _json(path, roots=(root,))
    _require(
        checksum == observed["response_sha256"], "GENERATED_CONSUMER_ORIGINAL_RESPONSE_CHANGED"
    )
    kind = config["kind"]
    if kind in {"blender_obj", "blender_mesh_import"}:
        request, _ = _json(path.parent / "request.json", roots=(root,))
        _require(
            response["nonce"] == request["nonce"] == observed["evidence_id"]
            and Path(request["source"]).resolve() == source.resolve()
            and request["source_sha256"] == response["source_sha256"] == journal["input"]["sha256"]
            and response["blender_version"] == observed["consumer_version"],
            "GENERATED_CONSUMER_ORIGINAL_PROCESS_BINDING_CHANGED",
        )
        # Constructor owns the configuration projection. Reading configuration
        # does not execute the consumer and avoids a second ad-hoc field list.
        consumer = build_consumer(bridge, config, format=format, consumer_id=journal["consumer_id"])
        expected = getattr(consumer, "configuration", None)
        if callable(expected):
            expected = expected()
        if type(expected) is dict:
            _require(
                all(request.get(k) == v for k, v in expected.items()),
                "GENERATED_CONSUMER_INSTALLED_CONFIGURATION_CHANGED",
            )
        measured = _blender_projection(response, request, context, kind=kind)
    elif kind == "usd_mesh_extents":
        _require(
            Path(response["source"]).resolve() == source.resolve()
            and response["source_sha256"] == journal["input"]["sha256"]
            and response["consumer_id"] == journal["consumer_id"]
            and response["evidence_id"] == observed["evidence_id"]
            and response["consumer_version"] == observed["consumer_version"],
            "GENERATED_USD_CONSUMER_ORIGINAL_BINDING_CHANGED",
        )
        measured = {
            "format": "usd",
            "mesh_count": len(response["meshes"]),
            "meshes": deepcopy(response["meshes"]),
            "import_axes": None,
            "scene_meters_per_unit": response["scene_meters_per_unit"],
        }
    else:
        raise EvidenceRejected("GENERATED_CONSUMER_READER_NOT_INSTALLED:" + kind)
    _require(
        canonical_bytes(measured) == canonical_bytes(observed["measurements"]),
        "GENERATED_CONSUMER_RECONSTRUCTED_MEASUREMENT_CHANGED",
    )
    from marvd_mcp.artifacts.consumer import compare_consumer_measurements

    comparison = compare_consumer_measurements(
        observed,
        context["consumer_expectation"],
        require_materials=bool(context.get("profile", {}).get("require_materials", False)),
    )
    return {
        **deepcopy(observed),
        "comparison": comparison,
        "state": "passed" if comparison["passed"] else "failed",
    }

"""Frozen external delivery over an authenticated native OBJ sample.

This is an internal generated-finalizer route, not a native glTF API. Original
editable ZPRJ bytes never change. Every process has a one-shot signed parent
journal, every result is reconstructed from original files without executing it.
"""

from __future__ import annotations

import json
import math
import struct
from copy import deepcopy
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from marvd_mcp.artifacts.paths import InspectionLimits, checked_path, file_record, relative_name
from marvd_mcp.generated_candidates import EvidenceRejected
from marvd_mcp.shared.codec import canonical_bytes, digest, loads


def require(value, reason):
    if not value:
        raise EvidenceRejected(reason)


@dataclass(frozen=True)
class DerivedCoordinates:
    meters_per_unit: float
    evidence_id: str


@dataclass(frozen=True)
class DerivedProfile:
    """New internal profile; never accepted by the native ExportProfile parser."""

    id: str
    format: str
    coordinates: DerivedCoordinates
    options: dict
    expected_files: tuple
    required_level: str
    require_uv: bool
    require_materials: bool
    material_scope: str
    consumer_id: str | None
    consumer_expectation: dict | None
    quality: object
    animation_scope: str = "none"


def _settings(session, selection):
    rows = [
        v
        for v in session.bridge.domain_profiles.get("generated_finalizer", {}).values()
        if v.get("source_id") == "generated_native_semantics_v1"
        and digest(v["output_profile"]) == selection["output_profile_sha256"]
    ]
    require(len(rows) == 1, "DERIVED_INSTALLED_PROFILE_NOT_UNIQUE")
    return rows[0]


def prepare_derived_outputs(session, selection, output, config, *, seed_operation):
    """Freeze native seed + external code/options before any finalizer grant."""
    from marvd_mcp.generated_delivery_completion import PreparedOutputs
    from marvd_mcp.shared.call_binding import normalize_call
    from marvd_mcp.workflows.export import _json_value

    require(
        digest(output.model_dump(mode="json")) == selection["output_profile_sha256"]
        and list(output.formats) == selection["requested_formats"]
        and output.editable_project is True
        and output.require_consumer == selection["require_consumer"]
        and output.consumer_id == selection["consumer_id"],
        "DERIVED_SELECTION_CHANGED",
    )
    require(output.mesh_quality is not None, "DERIVED_FINAL_QUALITY_REQUIRED")
    quality = output.mesh_quality.to_runtime_profile()
    require(quality.skinned == output.skinned, "DERIVED_SKIN_REQUIREMENT_CHANGED")
    require(
        not (output.skinned and "obj" in output.formats), "OBJ_CANNOT_DELIVER_REQUESTED_SKINNING"
    )
    roots = tuple(Path(p) for p in selection["worker_scope"]["output_roots"])
    root = checked_path(Path(config["output_root"]), roots)
    settings, profiles, entries = config["observation"], {}, {}
    native = session.bridge.bindings.get(seed_operation["capability_id"])
    require(
        type(native) is dict
        and seed_operation["module"] == "export_api"
        and seed_operation["function"] == "ExportOBJW",
        "DERIVED_EXACT_NATIVE_SEED_REQUIRED",
    )
    seed = {
        "operation": normalize_call(seed_operation, native),
        "native_binding_sha256": digest(native),
    }
    blender = settings["blender"]
    require(
        blender["executable_sha256"] and blender["worker_sha256"] and blender["blender_version"],
        "DERIVED_INSTALLED_EXECUTABLE_REQUIRED",
    )
    require(
        settings["processor_coordinates"]
        == {"units": "m", "axis_transform": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]},
        "DERIVED_CANONICAL_METRE_PROCESSOR_REQUIRED",
    )
    for fmt in output.formats:
        row = deepcopy(config["derived_profiles"][fmt])
        require(
            fmt in {"obj", "fbx", "usd", "gltf"} and row["format"] == fmt,
            "DERIVED_REQUESTED_FORMAT_UNSUPPORTED",
        )
        names = tuple(relative_name(x) for x in row["expected_files"])
        require(names and len(set(names)) == len(names), "DERIVED_EXPECTED_FILES_REQUIRED")
        suffixes = {
            "obj": {'.obj'},
            "fbx": {'.fbx'},
            "usd": {'.usd', '.usda', '.usdc'},
            "gltf": {'.gltf', '.glb'},
        }
        require(Path(names[0]).suffix.lower() in suffixes[fmt], "DERIVED_PRIMARY_EXTENSION_CHANGED")
        require(
            "filepath" not in row["export_options"] and row["validation_receipts"],
            "DERIVED_OPERATOR_OPTIONS_NOT_QUALIFIED",
        )
        selected_key = {
            "obj": "export_selected_objects",
            "fbx": "use_selection",
            "usd": "selected_objects_only",
            "gltf": "use_selection",
        }[fmt]
        require(
            row["export_options"].get(selected_key) is True,
            "DERIVED_SELECTED_GARMENT_EXPORT_REQUIRED",
        )
        require(
            set(row["poses"]) == set(quality.deformation_poses), "DERIVED_POSE_REQUIREMENTS_CHANGED"
        )
        require(
            bool(row.get("retopology")) == bool(output.retopology)
            and bool(row.get("skinning")) == bool(output.skinned),
            "DERIVED_PROCESSING_REQUIREMENTS_CHANGED",
        )
        if output.skinned:
            require(
                row["skinning"]["target_skeleton"] == quality.target_skeleton,
                "DERIVED_TARGET_SKELETON_CHANGED",
            )
        level = "consumer" if output.require_consumer else "dependency_closure"
        profile = DerivedProfile(
            row["id"],
            fmt,
            DerivedCoordinates(row["meters_per_unit"], row["coordinate_evidence_id"]),
            row["export_options"],
            names,
            level,
            True,
            row["require_materials"],
            "current_colorway",
            output.consumer_id if output.require_consumer else None,
            row["consumer_expectation"] if output.require_consumer else None,
            quality,
        )
        require(
            math.isfinite(profile.coordinates.meters_per_unit)
            and profile.coordinates.meters_per_unit > 0,
            "DERIVED_COORDINATE_SCALE_INVALID",
        )
        if output.require_consumer:
            from marvd_mcp.artifacts.consumer import validate_consumer_expectation

            validate_consumer_expectation(profile.consumer_expectation)
        export_id = str(
            uuid5(
                NAMESPACE_URL,
                "marvd:generated-final-export:" + selection["finalize_action_id"] + ":" + fmt,
            )
        )
        destination = root / ("export-" + export_id) / names[0]
        source_directory = root / ("derived-source-" + selection["finalize_action_id"] + "-" + fmt)
        # No caller supplied command or module is executable: only the fixed
        # generated_mesh_worker reads these installed operator arguments.
        entries[fmt] = {
            "delivery_kind": "derived_mesh_v1",
            "export_id": export_id,
            "filename": names[0],
            "artifact_path": str(destination),
            "source_path": str(source_directory / "garment.obj"),
            "processor": row,
            "processor_sha256": digest(row),
            "installed_observation_sha256": digest(settings),
            "seed_operation_sha256": digest(seed),
            "profile_sha256": digest(_json_value(asdict(profile))),
            "consumer_id": profile.consumer_id,
            "required_level": level,
        }
        profiles[fmt] = profile
    plan = {
        "contract": "generated_final_output_plan_v1",
        "status": "ready",
        **{
            k: deepcopy(selection[k])
            for k in (
                "finalize_action_id",
                "selected_project_sha256",
                "worker_scope_sha256",
                "output_profile_sha256",
                "quality_profile_sha256",
                "requested_formats",
                "require_consumer",
                "consumer_id",
            )
        },
        "runtime_fingerprint": native["runtime_fingerprint"],
        "output_root": str(root),
        "exports": entries,
        "semantic_reads": [],
        "observation_operations": [],
        "derived_seed": seed,
    }
    return PreparedOutputs(canonical_bytes(plan).decode("utf-8"), profiles, {})


def validate_derived_entry(row, plan, selection, *, root):
    require(
        row["delivery_kind"] == "derived_mesh_v1"
        and row["artifact_path"] == str(root / ("export-" + row["export_id"]) / row["filename"])
        and digest(row["processor"]) == row["processor_sha256"]
        and row["seed_operation_sha256"] == digest(plan["derived_seed"]),
        "DERIVED_FROZEN_ENTRY_CHANGED",
    )
    expected = (
        root
        / ("derived-source-" + selection["finalize_action_id"] + "-" + row["processor"]["format"])
        / "garment.obj"
    )
    require(row["source_path"] == str(expected), "DERIVED_SOURCE_SCOPE_CHANGED")


def _quoted(value):
    value = str(value).replace("\\", "/")
    require(
        not any(c in value for c in ('"', '\n', '\r', '\x00')), "DERIVED_OBJ_TOKEN_UNREPRESENTABLE"
    )
    return '"' + value + '"'


def _source_bytes(session, observed):
    """Serialize only authenticated garment partitions; retain real materials."""
    from marvd_mcp.artifacts.formats import inspect_obj
    from marvd_mcp.garment_quality import canonical_vertices

    limits = InspectionLimits()
    sample = observed["joint_sample"]
    raw_path = checked_path(
        Path(sample["mesh"]["artifact"]["path"]), tuple(session.bridge.output_roots)
    )
    require(
        file_record(raw_path, limits) == sample["mesh"]["artifact"], "DERIVED_NATIVE_SOURCE_CHANGED"
    )
    bundle = sample["export_bundle"]
    verification = bundle["verification"]
    require(
        bundle["artifact_complete"] is True and verification["artifact_complete"] is True,
        "DERIVED_NATIVE_SOURCE_CLOSURE_UNVERIFIED",
    )
    roots = (
        Path(verification["staging"]),
        *(Path(p) for p in verification["approved_source_roots"]),
    )
    files = {}
    for record in verification["files"]:
        path = checked_path(Path(record["path"]), roots)
        current = file_record(path, limits)
        require(
            all(current[k] == record[k] for k in ("path", "sha256", "bytes", "mtime_ns")),
            "DERIVED_SOURCE_DEPENDENCY_CHANGED",
        )
        files[str(path)] = current
    parsed = inspect_obj(raw_path, limits)
    edges = [edge for edge in verification["references"] if edge["from"] == str(raw_path)]
    require(
        {e["reference"] for e in edges} == set(parsed.references),
        "DERIVED_SOURCE_MTL_CLOSURE_CHANGED",
    )
    mtls = [files[e["to"]] for e in edges]
    lines = ["# authenticated generated garment slice; canonical metres\n"]
    lines.extend("mtllib " + _quoted(row["path"]) + "\n" for row in mtls)
    mapping, components = {}, {}
    vo = to = no = 0
    coordinates = observed["quality_input"]["coordinate_provenance"]
    # GarmentMeasurementObserver._partition has already transformed both
    # positions and corner normals into this exact canonical basis.
    for panel, part in sorted(observed["quality_input"]["garments"].items()):
        groups = {}
        for i, scope in enumerate(part["face_scopes"]):
            groups.setdefault(scope.get("material"), []).append(i)
        for material, face_indices in sorted(groups.items(), key=lambda x: str(x[0])):
            label = "generated_" + digest([panel, material])[:24]
            mapping[label] = panel
            components[label] = {
                "panel_id": panel,
                "material": material,
                "source_face_indices": [part["source_face_indices"][i] for i in face_indices],
            }
            lines.append("o " + label + "\n")
            if material is not None:
                lines.append("usemtl " + _quoted(material) + "\n")
            require(
                material is not None or not mtls, "DERIVED_PARTIAL_MATERIAL_ASSIGNMENT_UNRESOLVED"
            )
            used = sorted({v for i in face_indices for v in part["faces"][i]})
            remap = {v: vo + j + 1 for j, v in enumerate(used)}
            for v in used:
                lines.append(
                    "v "
                    + " ".join(format(float(x) / 1000, '.17g') for x in part["vertices"][v])
                    + "\n"
                )
            for i in face_indices:
                corners = []
                for v, t, n in part["face_corners"][i]:
                    require(
                        t is not None and n is not None, "DERIVED_SOURCE_CORNER_ATTRIBUTES_REQUIRED"
                    )
                    uv = part["texture_coordinates"][t]
                    normal = canonical_vertices(
                        [part["normals"][n]],
                        {"units": "mm", "axis_transform": coordinates["axis_transform"]},
                    )[0]
                    length = math.hypot(*normal)
                    require(length > 0, "DERIVED_SOURCE_NORMAL_DEGENERATE")
                    to += 1
                    no += 1
                    lines.append("vt " + " ".join(format(float(x), '.17g') for x in uv) + "\n")
                    lines.append(
                        "vn " + " ".join(format(float(x) / length, '.17g') for x in normal) + "\n"
                    )
                    corners.append(f"{remap[v]}/{to}/{no}")
                lines.append("f " + " ".join(corners) + "\n")
            vo += len(used)
    require(mapping, "DERIVED_SOURCE_GARMENT_EMPTY")
    return ''.join(lines).encode('utf-8'), mapping, components, list(files.values())


def authenticate_source_slice(session, selection, observed, format, retained=None, *, write=False):
    """Original joint sample -> deterministic bytes, never guessed object IDs."""
    from marvd_mcp.generated_output_sources import _original_parent

    plan = _original_parent(session)["policy_grant"]["generated_output_plan"]
    row = plan["exports"][format]
    payload, mapping, components, dependencies = _source_bytes(session, observed)
    path = checked_path(
        Path(row["source_path"]), tuple(session.bridge.output_roots), must_exist=False
    )
    if write:
        require(not path.parent.exists(), "DERIVED_SOURCE_ALREADY_EXISTS_OBSERVE_ONLY")
        path.parent.mkdir(parents=True, exist_ok=False)
        with path.open("xb") as stream:
            stream.write(payload)
    require(path.read_bytes() == payload, "DERIVED_SOURCE_SLICE_BYTES_CHANGED")
    result = {
        "contract": "authenticated_generated_source_slice_v1",
        "artifact": file_record(path, InspectionLimits()),
        "source_joint_artifact": deepcopy(observed["joint_sample"]["mesh"]["artifact"]),
        "source_sample_id": observed["joint_sample"]["sample_identity"]["sample_id"],
        "source_export_request": deepcopy(observed["joint_sample"]["export_request"]),
        "object_to_panel": mapping,
        "components": components,
        "dependencies": dependencies,
        "coordinate_space": "canonical_metres",
        "label_policy": "derived_panel_material_sha256_v1",
        "plan_sha256": digest(plan),
        "operation_scope": "external_file_only_no_native_mutation",
    }
    if retained is not None:
        require(
            canonical_bytes(retained) == canonical_bytes(result),
            "DERIVED_SOURCE_SLICE_RECORD_CHANGED",
        )
    return result


def _derive_request(entry, source, settings):
    row = deepcopy(entry["processor"])
    retopo = row.get("retopology")
    if retopo:
        # Config budgets are keyed by semantic panel/material identity, not by a
        # guessed native index or Blender's collision-renamed object labels.
        requested = retopo.pop("target_faces_by_component")
        expected = {
            digest([v["panel_id"], v["material"]]): name for name, v in source["components"].items()
        }
        require(set(requested) == set(expected), "DERIVED_FACE_BUDGET_COMPONENT_COVERAGE_CHANGED")
        retopo["target_faces_by_object"] = {
            expected[key]: value for key, value in requested.items()
        }
    skinning = row.get("skinning")
    return {
        "mode": "derive",
        "source": {**source["artifact"], "format": "obj"},
        "import_options": row["source_import_options"],
        "max_vertices": settings["max_vertices"],
        "poses": row["poses"],
        "retopology": retopo,
        "skinning": skinning,
        "output": {
            "format": row["format"],
            "path": entry["artifact_path"],
            "options": row["export_options"],
        },
    }


def inspect_gltf(path, limits):
    """Bounded actual GLB/glTF container/reference validation, no SDK calls.

    Geometry is additionally decoded by the installed Blender worker. Unsupported
    compression/extensions remain unavailable; they are never certified closed.
    """
    from marvd_mcp.artifacts.formats import FormatInspection

    try:
        record = file_record(path, limits)
        require(record["bytes"] <= limits.max_text_bytes, "GLTF_CONTAINER_LIMIT")
        raw = path.read_bytes()
        binary = None
        if path.suffix.lower() == '.glb':
            require(len(raw) >= 20 and raw[:4] == b'glTF', "GLB_HEADER_INVALID")
            version, length = struct.unpack_from('<II', raw, 4)
            require(version == 2 and length == len(raw), "GLB_HEADER_INVALID")
            chunks = []
            cursor = 12
            while cursor < len(raw):
                require(cursor + 8 <= len(raw), "GLB_CHUNK_INVALID")
                size, kind = struct.unpack_from('<II', raw, cursor)
                cursor += 8
                require(size % 4 == 0 and cursor + size <= len(raw), "GLB_CHUNK_INVALID")
                chunks.append((kind, raw[cursor : cursor + size]))
                cursor += size
            require(
                len(chunks) in (1, 2)
                and chunks[0][0] == 0x4E4F534A
                and (len(chunks) == 1 or chunks[1][0] == 0x004E4942),
                "GLB_CHUNK_ORDER_INVALID",
            )
            value = json.loads(chunks[0][1])
            binary = chunks[1][1] if len(chunks) == 2 else None
        else:
            value = json.loads(raw)
        require(
            value['asset']['version'] == '2.0' and not value.get('extensionsRequired'),
            "GLTF_REQUIRED_EXTENSION_UNSUPPORTED",
        )
        require(not value.get('extensionsUsed'), "GLTF_EXTENSION_REQUIRES_EXPLICIT_DECODER")
        references = []
        lengths = []
        for index, buffer in enumerate(value.get('buffers', [])):
            n = buffer['byteLength']
            require(type(n) is int and n > 0, "GLTF_BUFFER_INVALID")
            uri = buffer.get('uri')
            if uri is None:
                require(
                    index == 0 and binary is not None and n <= len(binary) <= n + 3,
                    "GLTF_BINARY_BUFFER_INVALID",
                )
            else:
                require(
                    type(uri) is str and not uri.startswith('data:'), "GLTF_DATA_URI_UNSUPPORTED"
                )
                from marvd_mcp.artifacts.paths import resolve_reference

                target = resolve_reference(path, uri, (path.parent,))
                require(file_record(target, limits)['bytes'] >= n, "GLTF_EXTERNAL_BUFFER_TRUNCATED")
                references.append(uri)
            lengths.append(n)
        views = value.get('bufferViews', [])
        for v in views:
            require(
                type(v.get('buffer')) is int
                and 0 <= v['buffer'] < len(lengths)
                and type(v.get('byteLength')) is int
                and v['byteLength'] > 0
                and v.get('byteOffset', 0) >= 0
                and v.get('byteOffset', 0) + v['byteLength'] <= lengths[v['buffer']],
                "GLTF_BUFFER_VIEW_INVALID",
            )
        accessors = value.get('accessors', [])
        sizes = {5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4}
        widths = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT4': 16}
        for a in accessors:
            require(
                'sparse' not in a
                and a.get('bufferView') in range(len(views))
                and a.get('componentType') in sizes
                and a.get('type') in widths
                and type(a.get('count')) is int
                and a['count'] > 0,
                "GLTF_ACCESSOR_UNSUPPORTED",
            )
            v = views[a['bufferView']]
            width = sizes[a['componentType']] * widths[a['type']]
            stride = v.get('byteStride', width)
            require(
                stride >= width
                and a.get('byteOffset', 0) >= 0
                and a.get('byteOffset', 0) + (a['count'] - 1) * stride + width <= v['byteLength'],
                "GLTF_ACCESSOR_OUT_OF_RANGE",
            )
        primitives = [p for m in value.get('meshes', []) for p in m.get('primitives', [])]
        require(primitives and len(primitives) <= limits.max_records, "GLTF_MESH_MISSING_OR_LIMIT")
        for p in primitives:
            require(
                p.get('mode', 4) == 4
                and not p.get('extensions')
                and not p.get('targets')
                and p['attributes'].get('POSITION') in range(len(accessors)),
                "GLTF_PRIMITIVE_UNSUPPORTED",
            )
            for idx in [*p['attributes'].values(), *([p['indices']] if 'indices' in p else [])]:
                require(
                    type(idx) is int and idx in range(len(accessors)),
                    "GLTF_ACCESSOR_REFERENCE_INVALID",
                )
        for image in value.get('images', []):
            if 'uri' in image:
                require(not image['uri'].startswith('data:'), "GLTF_IMAGE_DATA_URI_UNSUPPORTED")
                references.append(image['uri'])
            else:
                require(
                    image.get('bufferView') in range(len(views))
                    and image.get('mimeType') in {'image/png', 'image/jpeg'},
                    "GLTF_EMBEDDED_IMAGE_INVALID",
                )
        # The importer and texture decoder inspect actual semantic attributes;
        # these flags certify only complete declared coverage, never quality.
        return FormatInspection(
            'passed',
            tuple(dict.fromkeys(references)),
            details={
                'uv_scope_verified': all('TEXCOORD_0' in p['attributes'] for p in primitives),
                'material_scope_verified': all(
                    type(p.get('material')) is int
                    and p['material'] in range(len(value.get('materials', [])))
                    for p in primitives
                ),
                'container_sha256': record['sha256'],
                'scope': 'gltf2_container_indices_references_plus_actual_import_required',
            },
        )
    except (KeyError, TypeError, ValueError, IndexError, struct.error) as exc:
        return FormatInspection(
            'unavailable',
            reference_state='unavailable',
            reason_code='GLTF_SOURCE_UNSUPPORTED:' + str(exc),
        )


def run_derived_export(
    session,
    selection,
    prepared,
    format,
    collected,
    *,
    quality_observer,
    garment_quality_observer,
    consumer,
    inspectors,
    approved_source_roots,
    **_,
):
    from marvd_mcp.artifacts.staging import create_staging_dir, publish_completion_manifest
    from marvd_mcp.artifacts.verification import verify_bundle
    from marvd_mcp.generated_delivery_completion import _delivery, update_parent
    from marvd_mcp.generated_output_sources import run_blender_once
    from marvd_mcp.workflows.export import _json_value
    from marvd_mcp.workorder.generated_finalizer_policy import validated_grant

    plan = prepared.plan()
    entry = plan['exports'][format]
    profile = prepared.profiles[format]
    config = _settings(session, selection)
    settings = config['observation']
    grant = validated_grant(session)
    require(
        grant is not None and entry['installed_observation_sha256'] == digest(settings),
        "DERIVED_CURRENT_GRANT_OR_SETTINGS_CHANGED",
    )
    source = authenticate_source_slice(session, selection, collected, format, write=True)

    def retain(payload):
        rows = _delivery(payload).setdefault('derived_sources', {})
        require(format not in rows, "DERIVED_SOURCE_ALREADY_RECORDED")
        rows[format] = deepcopy(source)

    update_parent(session, grant, retain)
    area = create_staging_dir(
        Path(plan['output_root']), entry['export_id'], profile_digest=entry['profile_sha256']
    )
    response, receipt = run_blender_once(
        session,
        selection,
        key='derive:' + format,
        request=_derive_request(entry, source, settings),
        installed=settings['blender'],
    )
    require(response['artifact']['path'] == entry['artifact_path'], "DERIVED_OUTPUT_PATH_CHANGED")
    context = {
        'profile': _json_value(asdict(profile)),
        'consumer_expectation': deepcopy(profile.consumer_expectation),
        'source_pattern_fabrics': deepcopy(collected.get('source_pattern_fabrics')),
    }
    verification = verify_bundle(
        area,
        [entry['artifact_path']],
        format=format,
        expected_files=profile.expected_files,
        required_level=profile.required_level,
        require_uv=profile.require_uv,
        require_materials=profile.require_materials,
        approved_source_roots=tuple(approved_source_roots),
        inspectors={**inspectors, 'gltf': inspect_gltf},
        consumer=consumer,
        consumer_id=profile.consumer_id,
        consumer_context=context,
        quality_profile=profile.quality,
        quality_observer=quality_observer,
        garment_quality_observer=garment_quality_observer,
    )
    metadata = {
        'evidence_origin': 'derived_blender_from_authenticated_native_obj_v1',
        'external_receipt': receipt,
        'source_slice_sha256': digest(source),
        'output_plan_sha256': digest(plan),
        'profile': _json_value(asdict(profile)),
        'runtime_fingerprint': plan['runtime_fingerprint'],
    }
    manifest = (
        publish_completion_manifest(area, verification, metadata=metadata)
        if verification['complete']
        else None
    )
    return {
        'delivery_kind': 'derived_mesh_v1',
        'complete': verification['complete'],
        'artifact_complete': verification['artifact_complete'],
        'quality_complete': bool((verification.get('quality') or {}).get('complete')),
        'quality': verification.get('quality'),
        'garment_quality': verification.get('garment_quality'),
        'consumer_state': verification['levels']['consumer'],
        'verification': verification,
        'export_id': area.export_id,
        'staging_path': str(area.path),
        'completion_manifest': str(manifest) if manifest else None,
        'external_receipt': receipt,
        'source_slice_sha256': digest(source),
        'effect_state': 'applied',
        'evidence_origin': metadata['evidence_origin'],
    }


def authenticate_derived_export(session, selection, plan, format, exported, retained, observed):
    """No SDK/process: authentic parent -> original response -> actual file set."""
    from marvd_mcp.generated_output_sources import read_blender_original

    settings = _settings(session, selection)['observation']
    entry = plan['exports'][format]
    require(entry['installed_observation_sha256'] == digest(settings), "DERIVED_SETTINGS_CHANGED")
    source = authenticate_source_slice(
        session, selection, observed, format, retained['derived_sources'][format], write=False
    )
    response, receipt = read_blender_original(
        session, key='derive:' + format, installed=settings['blender']
    )
    require(
        receipt == exported['external_receipt']
        and digest(source) == exported['source_slice_sha256']
        and response['artifact']['path'] == entry['artifact_path'],
        "DERIVED_ORIGINAL_PROCESS_CHANGED",
    )
    verification = exported['verification']
    root = Path(plan['output_root'])
    staging = root / ('export-' + entry['export_id'])
    require(
        verification['staging'] == str(staging) and verification['export_id'] == entry['export_id'],
        "DERIVED_ORIGINAL_STAGING_CHANGED",
    )
    roots = (staging, *(Path(p) for p in verification['approved_source_roots']))
    for row in verification['files']:
        current = file_record(checked_path(Path(row['path']), roots), InspectionLimits())
        require(
            all(current[k] == row[k] for k in ('path', 'sha256', 'bytes', 'mtime_ns')),
            "DERIVED_ORIGINAL_FILE_CHANGED",
        )
    if exported['complete']:
        path = checked_path(Path(exported['completion_manifest']), (staging,))
        require(
            path == staging / 'completion.json'
            and path.stat().st_size <= InspectionLimits().max_text_bytes,
            "DERIVED_ORIGINAL_MANIFEST_SCOPE_CHANGED",
        )
        manifest = loads(path.read_bytes())
        metadata = manifest['metadata']
        require(
            manifest['complete'] is True
            and manifest['export_id'] == entry['export_id']
            and manifest['verification'] == verification
            and metadata['external_receipt'] == receipt
            and metadata['source_slice_sha256'] == digest(source)
            and metadata['output_plan_sha256'] == digest(plan)
            and metadata['evidence_origin'] == 'derived_blender_from_authenticated_native_obj_v1'
            and digest(metadata['profile']) == entry['profile_sha256'],
            "DERIVED_ORIGINAL_MANIFEST_CHANGED",
        )
    return exported

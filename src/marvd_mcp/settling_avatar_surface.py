"""Final garment/body surface observation from three signed native OBJ exports."""

from collections import Counter
from copy import deepcopy
from pathlib import Path

from .geometry.surface_clearance import measure_surface_clearance
from .installed_measurement_provider import load_installed_calibration
from .native_retopology import _partition_mesh
from .presets.export_profiles import ReviewedExportBinding, profile_from_mapping
from .scene.snapshots import snapshot_hash
from .shared import installed_physical_calibration
from .simulation_geometry import NativeObjGeometryObserver
from .workflows.export import ExportRunner


def _triangles(mesh):
    """Retain multiplicity and cyclic winding; native OBJ indices are local to each file."""
    result = Counter()
    for face in mesh['faces']:
        if len(face) != 3:
            raise ValueError('AVATAR_SURFACE_TRIANGLES_REQUIRED')
        corners = tuple(tuple(mesh['vertices'][i]) for i in face)
        result[min(corners, corners[1:] + corners[:1], corners[2:] + corners[:2])] += 1
    return result


def require_avatar_surface_calibration(session, runtime_fingerprint):
    installed = installed_physical_calibration
    if (
        session.bridge.profile_version != 4
        or installed.MEASUREMENT_CONFIGS['joint']['binding']['runtime_fingerprint']
        != runtime_fingerprint
    ):
        raise ValueError('AVATAR_SURFACE_CALIBRATION_RUNTIME_MISMATCH')
    load_installed_calibration(session, installed.MEASUREMENT_CONFIGS, installed)


def observe_final_avatar_surface(session, *, simulation_request_id, output_root, cancel, records):
    meshes, sources = {}, {}
    document = None
    for role in ('garment', 'avatar', 'joint'):
        if cancel():
            raise ValueError('AVATAR_SURFACE_OBSERVATION_CANCELLED')
        config = deepcopy(installed_physical_calibration.MEASUREMENT_CONFIGS['joint'])
        config['output_root'] = str(output_root)
        config['profile']['options'].update(
            bExportGarment=role != 'avatar', bExportAvatar=role != 'garment'
        )
        profile = profile_from_mapping(config['profile'])
        values = dict(config['binding'])
        for key in ('inactive_fields', 'unavailable_fields'):
            values[key] = frozenset(values.get(key, ()))
        binding = ReviewedExportBinding(**values)
        exporter = ExportRunner(
            session,
            output_root=Path(output_root),
            binding=binding,
            runtime_fingerprint=binding.runtime_fingerprint,
        )

        def export(_, exporter=exporter, profile=profile, role=role):
            try:
                return exporter.run(profile, filename=profile.expected_files[0], timeout=120)
            except Exception:
                records.append(
                    {
                        'role': role,
                        'export': {'effect_state': 'unknown', 'native_inflight_possible': True},
                    }
                )
                raise

        observer = NativeObjGeometryObserver(
            session,
            export,
            profile_config=config,
            target_kind=role,
        )
        try:
            evidence = observer(simulation_request_id).evidence
        finally:
            # Preserve the native outcome on failure without duplicating the mesh in the broker.
            for row in observer.records:
                records.append({'role': role, 'export': row['export']})
        if document is not None and evidence['scope'] != document:
            raise ValueError('AVATAR_SURFACE_DOCUMENT_CHANGED')
        document = evidence['scope']
        meshes[role] = evidence['mesh']
        sources[role] = {
            'artifact': evidence['mesh']['artifact'],
            'export_request': evidence['export_request'],
            'export_profile_sha256': evidence['export_profile_sha256'],
        }
    if _triangles(meshes['joint']) != _triangles(meshes['garment']) + _triangles(meshes['avatar']):
        raise ValueError('AVATAR_SURFACE_JOINT_GEOMETRY_MISMATCH')
    result = measure_surface_clearance({'garment': meshes['garment']}, meshes['avatar'])
    # Body-only clearance remains usable when separate native panel ownership is ambiguous.
    snapshot = session.inspect()
    if (
        snapshot.source is not session
        or snapshot_hash(snapshot.value) != document['snapshot_sha256']
    ):
        raise ValueError('AVATAR_SURFACE_SNAPSHOT_CHANGED')
    try:
        partitions = _partition_mesh(meshes['garment'], snapshot.value)
    except ValueError as error:
        including_panels = {'clear': None, 'reason_code': str(error)}
    else:
        including_panels = measure_surface_clearance(partitions, meshes['avatar'])
    return {
        'simulation_request_id': simulation_request_id,
        'scope': 'all thin garment triangles against the exported avatar surface and interior',
        'document': document,
        'sources': sources,
        'observation': result,
        'including_inter_panel_surfaces': including_panels,
    }

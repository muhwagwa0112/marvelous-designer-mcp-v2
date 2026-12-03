"""Final garment/body surface observation from three signed native OBJ exports."""

from collections import Counter
from copy import deepcopy
from pathlib import Path

from .geometry.surface_clearance import measure_self_collision, measure_surface_clearance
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
        per_panel_self = {'clear': None, 'reason_code': str(error), 'panels': {}}
    else:
        including_panels = measure_surface_clearance(partitions, meshes['avatar'])
        panel_checks = {name: measure_self_collision(panel) for name, panel in partitions.items()}
        if any(check.get('clear') is False for check in panel_checks.values()):
            first_fail = next(
                (name, check) for name, check in panel_checks.items() if check.get('clear') is False
            )
            per_panel_self = {
                'clear': False,
                'reason_code': first_fail[1].get('reason_code') or 'CLOTH_SELF_INTERSECTION',
                'panel': first_fail[0],
                'panels': panel_checks,
            }
        elif panel_checks and all(check.get('clear') is True for check in panel_checks.values()):
            per_panel_self = {
                'clear': True,
                'reason_code': None,
                'panels': panel_checks,
            }
        else:
            first_amb = next(
                (
                    (name, check)
                    for name, check in panel_checks.items()
                    if check.get('clear') is not True
                ),
                (None, {}),
            )
            per_panel_self = {
                'clear': None,
                'reason_code': first_amb[1].get('reason_code') or 'SELF_COLLISION_UNAVAILABLE',
                'panel': first_amb[0],
                'panels': panel_checks,
            }
    return {
        'simulation_request_id': simulation_request_id,
        'scope': 'all thin garment triangles against the exported avatar surface and interior',
        'document': document,
        'sources': sources,
        'observation': result,
        'including_inter_panel_surfaces': including_panels,
        'per_panel_self_collision': per_panel_self,
    }


class SignedSettlingCollisionObserver:
    """Three-export avatar, inter-panel, and per-panel self-collision observer for settling.

    Strictly three-valued: ``clear`` is True only when body clearance, inter-panel surface
    clearance (allowing sewn shared boundaries), and every individual panel's intra-panel
    self-collision check all return True; False if any returns False; None otherwise.
    """

    def __init__(self, session, *, runtime_fingerprint, output_root):
        self.session = session
        self.runtime_fingerprint = runtime_fingerprint
        self.output_root = Path(output_root)
        self.records = []

    def preflight(self):
        require_avatar_surface_calibration(self.session, self.runtime_fingerprint)

    def __call__(self, simulation_request_id, *, cancel=lambda: False):
        if type(simulation_request_id) is not str or not simulation_request_id:
            raise ValueError('COLLISION_OBSERVATION_REQUEST_ID_REQUIRED')
        surface = observe_final_avatar_surface(
            self.session,
            simulation_request_id=simulation_request_id,
            output_root=self.output_root,
            cancel=cancel,
            records=self.records,
        )
        checks = (
            ('body', surface.get('observation') or {}),
            ('inter_panel', surface.get('including_inter_panel_surfaces') or {}),
            ('per_panel_self', surface.get('per_panel_self_collision') or {}),
        )
        failing = [(name, item) for name, item in checks if item.get('clear') is False]
        if failing:
            clear = False
            reason_code = failing[0][1].get('reason_code') or 'COLLISION_DETECTED'
        elif all(item.get('clear') is True for _, item in checks):
            clear = True
            reason_code = None
        else:
            unresolved = [(name, item) for name, item in checks if item.get('clear') is not True]
            clear = None
            reason_code = (
                unresolved[0][1].get('reason_code') if unresolved else None
            ) or 'COLLISION_OBSERVATION_UNAVAILABLE'
        return {
            'clear': clear,
            'reason_code': reason_code,
            'simulation_request_id': simulation_request_id,
            'scope': 'signed_three_export_avatar_inter_panel_and_per_panel_self_collision',
            'avatar_surface': surface,
        }

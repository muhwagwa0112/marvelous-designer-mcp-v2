"""Initial placement from a matched FBX avatar and authenticated native OBJ exports."""

from pathlib import Path

from .adapters.avatar import METERS_PER_UNIT, ArrangementObservation, validate_source_files
from .geometry.surface_clearance import measure_surface_clearance
from .native_retopology import _partition_mesh
from .presets.simulation_profiles import SimulationError
from .scene.snapshots import snapshot_hash
from .shared.codec import digest


def _require(value, reason):
    if not value:
        raise SimulationError(reason)


def _bounds(mesh):
    points = mesh['vertices']
    _require(bool(points), 'ARRANGEMENT_EMPTY_EXPORTED_MESH')
    return {
        'min': [min(p[i] for p in points) for i in range(3)],
        'max': [max(p[i] for p in points) for i in range(3)],
    }


def _separated(a, b):
    # Strict separation is sufficient. Intersecting bounds are inconclusive,
    # never a substitute for a triangle collision test or a clearance tolerance.
    return any(a['max'][i] < b['min'][i] or b['max'][i] < a['min'][i] for i in range(3))


class NativeMotionArrangementObserver:
    def __init__(self, session, garment, avatar):
        self.session, self.garment, self.avatar = session, garment, avatar
        self.bound = None
        self.last = None
        fields = ('scale', 'axisX', 'axisY', 'axisZ', 'bInvertX', 'bInvertY', 'bInvertZ')
        _require(
            all(garment.profile.options.get(k) == avatar.profile.options.get(k) for k in fields),
            'ARRANGEMENT_EXPORT_COORDINATE_MISMATCH',
        )

    def bind_loaded_motion(self, avatar, motion, loaded):
        validate_source_files(avatar)
        motion.validate_file()
        detail = loaded.get('observation') or {}
        provenance = detail.get('provenance') or {}
        comparison = detail.get('comparison') or {}
        _require(
            loaded.get('loaded_verified') is True and comparison.get('matches') is True,
            'ARRANGEMENT_MATCHED_MOTION_REQUIRED',
        )
        _require(
            comparison.get('world_unit_class_verified') is True,
            'ARRANGEMENT_IMPORTED_WORLD_UNIT_UNVERIFIED',
        )
        _require(
            Path(avatar.path).resolve() == Path(motion.path).resolve()
            and avatar.source_sha256 == motion.source_sha256
            and avatar.pose_sha256 == motion.rest_pose_sha256 == motion.source_sha256
            and provenance.get('rest_pose_source') == 'native_matched_motion_source_bind_pose',
            'ARRANGEMENT_SELF_CONTAINED_FBX_SOURCE_REQUIRED',
        )
        unit_cm = provenance.get('source_file_unit_cm')
        _require(
            type(unit_cm) in (int, float)
            and unit_cm > 0
            and unit_cm / 100 == METERS_PER_UNIT[avatar.unit],
            'ARRANGEMENT_SOURCE_UNIT_UNOBSERVED_OR_MISMATCHED',
        )
        receipt = loaded['result']
        actual = self.session.reconcile(receipt['request_id'])
        _require(
            actual == receipt and actual.get('effect_state') == 'applied',
            'ARRANGEMENT_IMPORT_RECEIPT_MISMATCH',
        )
        if self.session.bridge.profile_version == 4:
            transport = self.session._native_budget_observer()
            request = transport.authenticated_request(receipt['request_id'])
            signed_receipt = transport.authenticated_receipt(
                receipt['request_id'], expected_request=request
            )
            _require(
                signed_receipt
                and digest(signed_receipt) == receipt['receipt_ref']['receipt_hash']
                and signed_receipt['job_id'] == self.session.bridge.job_context['job_id'],
                'ARRANGEMENT_IMPORT_RECEIPT_MISMATCH',
            )
        else:
            request = self.session.coordinator.get_request(receipt['request_id'])['payload']
        operation = request['operation']
        _require(
            operation['capability_id'] == 'api.import_api.ImportFBXW'
            and Path(operation['args'][0]).resolve() == Path(motion.path).resolve(),
            'ARRANGEMENT_IMPORT_SOURCE_MISMATCH',
        )
        options = operation['args'][1]['fields']
        _require(
            options.get('scale') == avatar.scale * unit_cm * 10, 'ARRANGEMENT_SOURCE_SCALE_MISMATCH'
        )
        self.bound = {
            'avatar': avatar,
            'motion': motion,
            'import_request_id': receipt['request_id'],
            'motion_evidence_id': loaded['evidence_id'],
            'document_id': self.session.document_id,
            'document_generation': self.session.document_generation,
            'instance': self.session.instance.to_dict(),
        }

    def __call__(self, snapshot):
        s, bound = self.session, self.bound
        _require(bound is not None, 'ARRANGEMENT_MATCHED_MOTION_REQUIRED')
        _require(
            snapshot.source is s
            and bound['document_id'] == s.document_id
            and bound['document_generation'] == s.document_generation
            and bound['instance'] == s.instance.to_dict(),
            'ARRANGEMENT_IMPORT_SCOPE_CHANGED',
        )
        validate_source_files(bound['avatar'])
        bound['motion'].validate_file()
        garment, avatar = self.garment(None), self.avatar(None)
        seal = snapshot_hash(snapshot.value)
        _require(
            all(
                x.source is s and x.evidence['scope']['snapshot_sha256'] == seal
                for x in (garment, avatar)
            ),
            'ARRANGEMENT_EXPORT_SCOPE_CHANGED',
        )
        panels = _partition_mesh(garment.evidence['mesh'], snapshot.value)
        bounds = {name: _bounds(mesh) for name, mesh in panels.items()}
        body = _bounds(avatar.evidence['mesh'])
        names = list(bounds)
        pairs = [
            {'panels': [name, 'avatar'], 'separated': _separated(box, body)}
            for name, box in bounds.items()
        ]
        pairs += [
            {'panels': [a, b], 'separated': _separated(bounds[a], bounds[b])}
            for i, a in enumerate(names)
            for b in names[i + 1 :]
        ]
        clearance = measure_surface_clearance(panels, avatar.evidence['mesh'])
        separated = clearance['clear'] is True
        at_origin = all(
            all(value == 0 for value in box[side])
            for box in bounds.values()
            for side in ('min', 'max')
        )
        self.last = {
            'scope': 'thin_surface_and_avatar_interior_check_in_identical_export_coordinates',
            'snapshot_sha256': seal,
            'import_request_id': bound['import_request_id'],
            'motion_evidence_id': bound['motion_evidence_id'],
            'garment_evidence_id': garment.evidence['evidence_id'],
            'avatar_evidence_id': avatar.evidence['evidence_id'],
            'panels': bounds,
            'avatar': body,
            'pairs': pairs,
            'surface_clearance': clearance,
            'physical_clearance_verified': False,
            'fit_verified': False,
        }
        source = bound['avatar']
        return ArrangementObservation(
            source=s,
            snapshot_sha256=seal,
            avatar_sha256=source.source_sha256,
            pose_sha256=source.pose_sha256,
            unit=source.unit,
            scale=source.scale,
            pattern_refs=tuple(p['ref'] for p in snapshot.value['patterns']),
            placed_3d=bool(bounds) and not at_origin,
            overlaps_clear=True if separated else None,
            all_at_origin=at_origin,
            evidence_id=digest(self.last),
        )

"""Explicit offline USD compatibility derivative; never rewrites native exports.

Keeps the derivative beside its source so relative asset paths retain their
meaning. Only local, right-handed triangle meshes with normals that can be
geometrically associated at every authored sample are eligible. No native
receipt, geometry qualification, or downstream consumer result is promoted.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from tempfile import mkstemp
from uuid import uuid4

from .paths import InspectionLimits, checked_path, file_record
from .usd_cache import _inspect_specs
from .usd_normals import ASSOCIATION_TOLERANCE, prove_point_normals, require

POLICY = 'geometrically_proven_point_normals_to_face_corners_v1'
_LIMITS = InspectionLimits()
_MAX_SAMPLES = 100_000
_MAX_VALUES = 100_000_000


def normalize_usd_normals(
    source: Path, *, expected_sha256: str | None = None, cancel=lambda: False
) -> dict:
    """Create an explicit compatibility copy and return its embedded provenance.

    Each mismatched normal array is checked against its own geometry, including
    default values and every time sample. Aligned schedules are required; no
    interpolation or nearest-sample substitution is used in the proof.
    """
    try:
        from pxr import Sdf, Vt
    except (ImportError, OSError) as error:
        from ..presets.export_profiles import ExportError

        raise ExportError('USD_NORMALS_OPENUSD_UNAVAILABLE', str(error)) from error

    require(not cancel(), 'CANCELLED')
    source = Path(source)
    require(
        source.is_absolute() and not str(source).startswith(('\\\\', '//')),
        'LOCAL_ABSOLUTE_SOURCE_REQUIRED',
    )
    source = checked_path(source, (source.parent.resolve(),))
    require(source.suffix.lower() in {'.usd', '.usda', '.usdc'}, 'FORMAT_UNSUPPORTED')
    original = file_record(source, _LIMITS)
    require(
        expected_sha256 is None or original['sha256'] == expected_sha256, 'NATIVE_ARTIFACT_CHANGED'
    )
    layer = Sdf.Layer.OpenAsAnonymous(str(source))
    require(layer is not None and not layer.subLayerPaths, 'LOCAL_LAYER_REQUIRED')
    _inspect_specs(layer, (), _LIMITS, _MAX_SAMPLES, allow_local_material_connections=True)
    meshes, stack = [], list(layer.rootPrims)
    while stack:
        prim = stack.pop()
        if prim.typeName == 'Mesh':
            meshes.append(prim)
        stack.extend(prim.nameChildren.values())
    require(0 < len(meshes) <= 512, 'MESH_LIMIT')
    rows, total_values, changed = [], 0, False
    for prim in sorted(meshes, key=lambda prim: str(prim.path)):
        attrs = prim.attributes
        require(
            not any(attr.name.startswith('primvars:normals') for attr in attrs.values()),
            'NORMAL_PRIMVAR_UNSUPPORTED',
            str(prim.path),
        )
        required = ('points', 'faceVertexCounts', 'faceVertexIndices', 'normals')
        require(all(name in attrs for name in required), 'ATTRIBUTES_REQUIRED', str(prim.path))
        points, counts, indices, normals = (attrs[name] for name in required)
        require(
            tuple(str(attr.typeName) for attr in (points, counts, indices, normals))
            == ('point3f[]', 'int[]', 'int[]', 'normal3f[]'),
            'ATTRIBUTE_TYPES_UNSUPPORTED',
        )
        schedules = [
            list(layer.ListTimeSamplesForPath(attr.path))
            for attr in (points, counts, indices, normals)
        ]
        times = schedules[0]
        require(
            len(times) <= _MAX_SAMPLES
            and all(math.isfinite(t) for t in times)
            and schedules[3] == times
            and all(schedule in ([], times) for schedule in schedules[1:3]),
            'SAMPLE_SCHEDULE_UNSUPPORTED',
            str(prim.path),
        )
        defaults = [attr.HasDefaultValue() for attr in (points, counts, indices, normals)]
        require(
            defaults[0] == defaults[3]
            and (bool(times) or defaults[0])
            and (not defaults[0] or all(defaults))
            and all(
                schedule or default for schedule, default in zip(schedules, defaults, strict=True)
            ),
            'DEFAULTS_UNSUPPORTED',
            str(prim.path),
        )
        for name, allowed in (('orientation', ('rightHanded',)), ('holeIndices', ([],))):
            attr = attrs.get(name)
            if attr is not None:
                require(
                    not layer.ListTimeSamplesForPath(attr.path) and attr.HasDefaultValue(),
                    'GEOMETRY_SEMANTICS_UNSUPPORTED',
                    str(attr.path),
                )
                value = attr.default
                require(
                    (not value if name == 'holeIndices' else value in allowed),
                    'GEOMETRY_SEMANTICS_UNSUPPORTED',
                    str(attr.path),
                )
        interpolation = (
            normals.GetInfo('interpolation') if normals.HasInfo('interpolation') else 'vertex'
        )
        require(interpolation in ('vertex', 'faceVarying'), 'INTERPOLATION_UNSUPPORTED')
        row = {
            'mesh': str(prim.path),
            'source_interpolation': interpolation,
            'output_interpolation': interpolation,
            'time_samples': times,
            'default_checked': defaults[0],
            'samples_checked': 0,
            'expanded_samples': 0,
            'maximum_direction_component_error': 0.0,
            'point_count_range': [],
            'corner_count_range': [],
            'output_normal_count_range': [],
        }
        mode = None
        expanded_default, expanded_samples = None, {}
        for time in ([None] if defaults[0] else []) + times:
            require(not cancel(), 'CANCELLED')
            values = [
                attr.default
                if time is None or not schedule
                else layer.QueryTimeSample(attr.path, time)
                for attr, schedule in zip(
                    (points, counts, indices, normals), schedules, strict=True
                )
            ]
            p, c, ix, n = values
            require(all(value is not None for value in values), 'SAMPLE_MISSING')
            total_values += len(p) + len(c) + len(ix) + len(n)
            require(total_values <= _MAX_VALUES, 'TOTAL_VALUES_LIMIT')
            require(
                0 < len(p) <= 250_000
                and 0 < len(c) <= 500_000
                and len(ix) <= 2_000_000
                and all(3 <= count <= 1024 for count in c)
                and sum(c) == len(ix)
                and all(0 <= index < len(p) for index in ix),
                'TOPOLOGY_INVALID',
            )
            require(
                all(
                    len(value) == 3 and all(math.isfinite(x) for x in value)
                    for array in (p, n)
                    for value in array
                ),
                'NONFINITE_VALUE',
            )
            expected = len(ix) if interpolation == 'faceVarying' else len(p)
            mismatch = len(n) != expected
            require(mode is None or mode == mismatch, 'MIXED_NORMAL_ASSOCIATION')
            mode = mismatch
            if mismatch:
                require(interpolation == 'faceVarying', 'CARDINALITY_UNSUPPORTED')
                error = prove_point_normals(p, c, ix, n)
                expanded = Vt.Vec3fArray([n[index] for index in ix])
                require(len(expanded) == len(ix), 'OUTPUT_CARDINALITY_MISMATCH')
                # Every output corner is assigned through the exact authored
                # point index; no sorting, welding, vector fitting or relabeling.
                if time is None:
                    expanded_default = expanded
                else:
                    expanded_samples[time] = expanded
                row['expanded_samples'] += 1
                row['maximum_direction_component_error'] = max(
                    row['maximum_direction_component_error'], error
                )
                changed = True
            row['samples_checked'] += 1
            for key, count in (
                ('point_count_range', len(p)),
                ('corner_count_range', len(ix)),
                ('output_normal_count_range', len(ix) if mismatch else len(n)),
            ):
                previous = row[key]
                row[key] = (
                    [min(previous[0], count), max(previous[1], count)]
                    if previous
                    else [count, count]
                )
        if expanded_default is not None:
            normals.default = expanded_default
        if expanded_samples:
            # SetInfo routes Python dictionaries through a string-keyed
            # converter; author numeric time keys through the typed Sdf API.
            with Sdf.ChangeBlock():
                for time, expanded in expanded_samples.items():
                    require(not cancel(), 'CANCELLED')
                    layer.SetTimeSample(normals.path, time, expanded)
        row['association'] = (
            'area_weighted_incident_triangle_normals_at_each_point'
            if mode
            else 'authored_interpolation_cardinality_only'
        )
        rows.append(row)
    require(changed, 'NO_ELIGIBLE_MISMATCH')
    provenance = {
        'policy': POLICY,
        'evidence_origin': 'host_derived_usd',
        'source_artifact': original,
        'native_receipt_upgraded': False,
        'native_normal_identity_claimed': False,
        'consumer_import_verified': False,
        'association_tolerance': ASSOCIATION_TOLERANCE,
        'association_scope': 'geometric_direction_agreement_not_unique_physical_identity',
        'meshes': rows,
    }
    metadata = dict(layer.customLayerData)
    require('marvdNormalCompatibility' not in metadata, 'ALREADY_DERIVED')
    metadata['marvdNormalCompatibility'] = json.dumps(provenance, sort_keys=True, allow_nan=False)
    layer.customLayerData = metadata
    target = source.with_name(source.stem + '.normals-compatible-' + uuid4().hex + '.usdc')
    descriptor, temporary_name = mkstemp(prefix='.usd-normals-', suffix='.usdc', dir=source.parent)
    os.close(descriptor)
    temporary = Path(temporary_name)
    target_created = False
    try:
        require(not cancel(), 'CANCELLED')
        require(layer.Export(str(temporary)), 'WRITE_FAILED')
        file_record(temporary, _LIMITS)
        require(file_record(source, _LIMITS) == original, 'SOURCE_CHANGED')
        # Exclusive creation also protects against a concurrent filename collision.
        with temporary.open('rb') as reader, target.open('xb') as writer:
            target_created = True
            while chunk := reader.read(1024 * 1024):
                writer.write(chunk)
            writer.flush()
            os.fsync(writer.fileno())
        artifact = file_record(target, _LIMITS)
        require(file_record(source, _LIMITS) == original, 'SOURCE_CHANGED')
        require(not cancel(), 'CANCELLED')
    except BaseException:
        if target_created:
            target.unlink(missing_ok=True)
        raise
    finally:
        temporary.unlink(missing_ok=True)
    return {
        'status': 'completed',
        'native_artifact_path': str(source),
        'compatibility_artifact_path': str(target),
        'compatibility_artifact': artifact,
        'provenance': provenance,
    }


def with_usd_normals_compatibility(
    native_export: dict, source: Path, *, cancel=lambda: False
) -> dict:
    """Opt-in decoration; keep native result/verification and raw paths intact."""
    if native_export.get('complete') is not True:
        return native_export
    try:
        native = native_export.get('usd_export', native_export)
        files = native.get('verification', {}).get('files', [])
        matches = [row for row in files if row.get('path') == str(source)]
        require(
            len(matches) == 1 and bool(matches[0].get('sha256')), 'NATIVE_ARTIFACT_HASH_REQUIRED'
        )
        derivative = normalize_usd_normals(
            source, expected_sha256=matches[0]['sha256'], cancel=cancel
        )
    except Exception as error:
        # The requested derivative failed, even if the separate native export
        # succeeded. Never replace its signed receipt or upgrade its evidence.
        cancelled = getattr(error, 'reason_code', None) == 'USD_NORMALS_CANCELLED'
        status = 'cancelled' if cancelled else 'failed'
        return {
            **native_export,
            'status': status,
            'complete': False,
            'native_export': native_export,
            'reason_code': getattr(error, 'reason_code', 'USD_NORMALS_NORMALIZATION_FAILED'),
            'usd_normals_compatibility': {
                'status': status,
                'exception_type': type(error).__name__,
                'exception_detail': str(error)[:240],
            },
        }
    return {
        **native_export,
        'native_export': native_export,
        'usd_normals_compatibility': derivative,
    }

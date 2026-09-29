"""Owned fresh-export MTL normalization with original bytes kept outside the bundle."""

import os

from ..atomic import atomic_write_bytes, sha256_file
from ..presets.export_profiles import ExportError
from ..shared.codec import canonical_bytes
from .mtl_normalization import normalize_identical_mtl
from .staging import inventory, validate_staging


def normalize_staged_materials(area, limits):
    validate_staging(area)
    plans, total = [], 0
    for path in inventory(area, limits):
        if path.suffix.lower() != '.mtl':
            continue
        with path.open('rb') as stream:
            source = stream.read(min(limits.max_file_bytes, limits.max_text_bytes) + 1)
        total += len(source)
        if total > limits.max_text_bytes:
            raise ExportError('MTL_NORMALIZATION_TOTAL_LIMIT')
        normalized, report = normalize_identical_mtl(
            source, max_bytes=min(limits.max_file_bytes, limits.max_text_bytes)
        )
        if report['changed']:
            plans.append((path, source, normalized, report))
    result = {
        'policy': 'remove_exactly_identical_material_definitions_only',
        'files': [],
        'changed': bool(plans),
    }
    if not plans:
        return result
    evidence = area.path.parent / ('export-source-' + area.export_id)
    evidence.mkdir(exist_ok=False)
    # Every candidate was parsed before the first mutation; conflicting definitions
    # fail without rewriting an MTL. Backups exist durably before replacements.
    for path, source, _normalized, report in plans:
        relative = path.relative_to(area.path)
        backup = evidence / relative
        backup.parent.mkdir(parents=True, exist_ok=True)
        with backup.open('xb') as stream:
            stream.write(source)
            stream.flush()
            os.fsync(stream.fileno())
        result['files'].append({**report, 'path': str(path), 'source_backup': str(backup)})
    with (evidence / 'normalization.json').open('xb') as stream:
        stream.write(canonical_bytes(result))
        stream.flush()
        os.fsync(stream.fileno())
    for path, source, normalized, _report in plans:
        import hashlib

        if sha256_file(path) != hashlib.sha256(source).hexdigest():
            raise ExportError('MTL_CHANGED_BEFORE_NORMALIZATION')
        atomic_write_bytes(path, normalized)
    return result

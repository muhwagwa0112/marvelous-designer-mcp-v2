"""Same-call observable fabric property change; not full ZFAB/material equivalence."""

import hashlib
import re
from copy import deepcopy
from pathlib import Path

from .bootstrap import file_digest
from .codec import digest, loads

ADAPTER = "fabric_material_properties_changed"
PATH_STEM_NAME_BASIS = "source_path_stem_candidate_preimage_not_native_name_observation"


def validate_source_expectation(expected, source):
    """Validate unsigned historical data as pinned expected input, never native proof."""
    required = {
        'kind',
        'native_verified',
        'asset_path',
        'asset_sha256',
        'name',
        'properties',
        'capture_ref',
        'capture_index',
    }
    if (
        not isinstance(expected, dict)
        or set(expected) not in (required, required | {'target_name', 'target_name_basis'})
        or expected['kind'] != 'historical_capture_expected_input'
        or expected['native_verified'] is not False
        or Path(expected['asset_path']).resolve() != Path(source).resolve()
        or not isinstance(expected['name'], str)
        or not expected['name']
    ):
        raise ValueError('FABRIC_SOURCE_EXPECTATION_INVALID')
    if 'target_name' in expected and (
        expected['target_name'] != Path(source).stem
        or expected['target_name_basis'] != PATH_STEM_NAME_BASIS
    ):
        raise ValueError('FABRIC_SOURCE_TARGET_NAME_INVALID')
    ref = expected['capture_ref']
    if type(ref) is not dict or set(ref) != {'path', 'size', 'sha256'}:
        raise ValueError('FABRIC_SOURCE_CAPTURE_REF_INVALID')
    capture = Path(ref['path'])
    if (
        not capture.is_absolute()
        or not capture.is_file()
        or capture.stat().st_size > 2 * 1024 * 1024
    ):
        raise ValueError('FABRIC_SOURCE_CAPTURE_INVALID')
    for part in (capture, *capture.parents):
        if part.is_symlink() or getattr(part.lstat(), 'st_file_attributes', 0) & 0x400:
            raise ValueError('FABRIC_SOURCE_CAPTURE_REPARSE')
    raw = capture.read_bytes()
    if len(raw) != ref['size'] or hashlib.sha256(raw).hexdigest() != ref['sha256']:
        raise ValueError('FABRIC_SOURCE_CAPTURE_CHANGED')
    record = loads(raw)
    entries = [
        entry
        for entry in record.get('entries', [])
        if entry.get('index') == expected['capture_index']
    ]
    if record.get('complete') is not True or len(entries) != 1:
        raise ValueError('FABRIC_SOURCE_CAPTURE_ENTRY_INVALID')
    entry = entries[0]
    properties = material_properties(entry['information'])
    rich = any(
        isinstance(chip.get(face), dict) and chip[face]
        for chip in properties['styleChipList']
        for face in ('materialFront', 'materialBack', 'materialSide')
    )
    if (
        not rich
        or properties != entry.get('properties')
        or properties != expected['properties']
        or entry.get('name') != expected['name']
        or entry.get('sha256') != expected['asset_sha256']
        or file_digest(Path(source)) != expected['asset_sha256']
    ):
        raise ValueError('FABRIC_SOURCE_EXPECTATION_MISMATCH_OR_EMPTY')
    digest(properties)
    return deepcopy(expected)


def material_properties(raw):
    """Existing observed GetFabricInfo projection; omit only IDs/generated previews."""
    value = loads(raw) if isinstance(raw, str) else deepcopy(raw)
    if not isinstance(value, dict) or type(value.get('styleChipList')) is not list:
        raise ValueError('FABRIC_INFORMATION_SCHEMA_UNSUPPORTED')
    for chip in value['styleChipList']:
        if not isinstance(chip, dict):
            raise ValueError('FABRIC_INFORMATION_SCHEMA_UNSUPPORTED')
        chip.pop('id', None)
        chip.pop('thumbnail', None)
        for face in ('materialFront', 'materialBack', 'materialSide'):
            if face in chip:
                if not isinstance(chip[face], dict):
                    raise ValueError('FABRIC_INFORMATION_SCHEMA_UNSUPPORTED')
                chip[face].pop('id', None)
    return value


def prepare_replace_readback(operation, guard, load_module):
    if (operation.get('kind'), operation.get('module'), operation.get('function')) != (
        'api',
        'fabric_api',
        'ReplaceFabric',
    ):
        raise ValueError('READBACK_CONTRACT_MISMATCH')
    args = operation.get('args', [])
    if len(args) != 2 or type(args[0]) is not int or args[0] < 0 or type(args[1]) is not str:
        raise ValueError('FABRIC_REPLACE_ARGUMENT_INVALID')
    index, filename = args
    source = Path(filename)
    if not source.is_absolute() or source.suffix.lower() != '.zfab' or not source.is_file():
        raise ValueError('FABRIC_REPLACE_SOURCE_INVALID')
    for part in (source, *source.parents):
        if part.is_symlink() or getattr(part.lstat(), 'st_file_attributes', 0) & 0x400:
            raise ValueError('FABRIC_REPLACE_SOURCE_REPARSE')
    expected_hash = (guard or {}).get('fabric_source_sha256')
    if type(expected_hash) is not str or re.fullmatch(r'[0-9a-f]{64}', expected_hash) is None:
        raise ValueError('FABRIC_REPLACE_SOURCE_HASH_REQUIRED')
    if file_digest(source) != expected_hash:
        raise ValueError('FABRIC_REPLACE_SOURCE_CHANGED')
    expectation = (guard or {}).get('fabric_source_expectation')
    if expectation is not None:
        expectation = validate_source_expectation(expectation, source)
        if expectation['asset_sha256'] != expected_hash:
            raise ValueError('FABRIC_SOURCE_GUARD_HASH_MISMATCH')
    module = load_module('fabric_api')
    name = getattr(module, 'GetFabricNameW', None) or module.GetFabricName

    def catalog():
        count = module.GetFabricCount(False)
        if type(count) is not int or not 1 <= count <= 256:
            raise ValueError('FABRIC_READBACK_CATALOG_UNOBSERVED')
        rows = [{'index': i, 'name': name(i)} for i in range(count)]
        names = [row['name'] for row in rows]
        if any(type(n) is not str or not n for n in names) or len(set(names)) != count:
            raise ValueError('FABRIC_READBACK_CATALOG_AMBIGUOUS')
        return rows

    def snapshot():
        rows = catalog()
        properties = [material_properties(module.GetFabricInfo(row['index'])) for row in rows]
        digest(properties)  # strict serializable observation, no NaN/unsupported value
        if catalog() != rows:
            raise ValueError('FABRIC_READBACK_CATALOG_CHANGED_DURING_OBSERVATION')
        return rows, properties

    before_catalog, before = snapshot()
    if (
        index >= len(before_catalog)
        or (guard or {}).get('fabric') != before_catalog[index]
        or (guard or {}).get('fabric_catalog_sha256') != digest(before_catalog)
    ):
        raise ValueError('FABRIC_TARGET_STALE')

    def readback(value):
        after_catalog, after = snapshot()
        after_hash = file_digest(source)
        same_catalog = after_catalog == before_catalog
        target_changed = index < len(after) and before[index] != after[index]
        others_preserved = len(after) == len(before) and all(
            old == after[i] for i, old in enumerate(before) if i != index
        )
        source_preserved = after_hash == expected_hash
        expected_matched, expected_name_matched, reference_preserved = None, None, True
        catalog_preserved = same_catalog
        if expectation is not None:
            expected_matched = index < len(after) and after[index] == expectation['properties']
            expected_name_matched = index < len(after_catalog) and after_catalog[index][
                'name'
            ] == expectation.get('target_name', expectation['name'])
            catalog_preserved = len(after_catalog) == len(before_catalog) and all(
                row == after_catalog[i] for i, row in enumerate(before_catalog) if i != index
            )
            reference_preserved = (
                file_digest(Path(expectation['capture_ref']['path']))
                == expectation['capture_ref']['sha256']
            )
        matched = (
            value is True
            and target_changed
            and catalog_preserved
            and others_preserved
            and source_preserved
        )
        if expectation is not None:
            matched = matched and expected_matched and expected_name_matched and reference_preserved
        return {
            'matched': matched,
            'changed': before != after or not same_catalog,
            'observation': {
                'adapter': ADAPTER,
                'target': before_catalog[index],
                'target_after': after_catalog[index] if index < len(after_catalog) else None,
                'expected_target_name': expectation.get('target_name', expectation['name'])
                if expectation
                else None,
                'expected_target_name_basis': expectation.get(
                    'target_name_basis', 'historical_capture_name'
                )
                if expectation
                else None,
                'source_sha256_before': expected_hash,
                'source_sha256_after': after_hash,
                'source_preserved': source_preserved,
                'catalog_preserved': same_catalog,
                'non_target_catalog_preserved': catalog_preserved,
                'declared_projection_matched': expected_matched,
                'expected_target_name_matched': expected_name_matched,
                'expected_input_ref_preserved': reference_preserved,
                'expected_input_kind': expectation['kind'] if expectation else None,
                'expected_input_capture_ref': expectation['capture_ref'] if expectation else None,
                'catalog_sha256_before': digest(before_catalog),
                'catalog_sha256_after': digest(after_catalog),
                'other_fabrics_properties_preserved': others_preserved,
                'before': before[index],
                'after': after[index] if index < len(after) else None,
                'target_properties_changed': target_changed,
                'verification_scope': (
                    'declared GetFabricInfo projection/name matched with genuine change; '
                    'non-target catalog/projections and count preserved'
                    if expectation
                    else (
                        'same-call GetFabricInfo projected target change; source bytes and full '
                        'catalog/non-target projections preserved'
                    )
                ),
                'source_material_equivalence_verified': False,
                'hidden_properties_verified': False,
                'texture_identity_verified': False,
            },
            'artifacts': [],
        }

    return readback

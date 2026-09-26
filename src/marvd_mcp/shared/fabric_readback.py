"""Same-call observable fabric property change; not full ZFAB/material equivalence."""
from copy import deepcopy
from pathlib import Path
import re

from .bootstrap import file_digest
from .codec import digest, loads

ADAPTER = "fabric_material_properties_changed"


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
            'api', 'fabric_api', 'ReplaceFabric'):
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
    if (index >= len(before_catalog) or (guard or {}).get('fabric') != before_catalog[index]
            or (guard or {}).get('fabric_catalog_sha256') != digest(before_catalog)):
        raise ValueError('FABRIC_TARGET_STALE')

    def readback(value):
        after_catalog, after = snapshot()
        after_hash = file_digest(source)
        same_catalog = after_catalog == before_catalog
        target_changed = index < len(after) and before[index] != after[index]
        others_preserved = len(after) == len(before) and all(
            old == after[i] for i, old in enumerate(before) if i != index)
        source_preserved = after_hash == expected_hash
        return {'matched': value is True and target_changed and same_catalog and others_preserved and source_preserved,
                'changed': before != after or not same_catalog,
                'observation': {'adapter': ADAPTER, 'target': before_catalog[index],
                    'source_sha256_before': expected_hash, 'source_sha256_after': after_hash,
                    'source_preserved': source_preserved, 'catalog_preserved': same_catalog,
                    'catalog_sha256_before': digest(before_catalog), 'catalog_sha256_after': digest(after_catalog),
                    'other_fabrics_properties_preserved': others_preserved,
                    'before': before[index], 'after': after[index] if index < len(after) else None,
                    'target_properties_changed': target_changed,
                    'verification_scope': 'same-call GetFabricInfo projected target change; source bytes and full catalog/non-target projections preserved',
                    'source_material_equivalence_verified': False, 'hidden_properties_verified': False,
                    'texture_identity_verified': False}, 'artifacts': []}
    return readback

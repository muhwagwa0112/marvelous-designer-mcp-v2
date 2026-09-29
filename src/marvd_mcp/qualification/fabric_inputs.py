"""Explicit final fabric inputs: historical unsigned capture is expectation, never proof."""

import json
from copy import deepcopy
from pathlib import Path, PurePosixPath

from ..shared.bootstrap import file_digest
from ..shared.fabric_readback import material_properties, validate_source_expectation
from .fixture_layout import require_plain_path


def selection_manifest():
    return json.loads(
        (Path(__file__).resolve().parents[1] / 'data/final_fabric_selection.json').read_text()
    )


def _source(root, relative):
    if (
        type(relative) is not str
        or '\\' in relative
        or ':' in relative
        or PurePosixPath(relative).is_absolute()
        or any(p in {'', '.', '..'} for p in relative.split('/'))
    ):
        raise ValueError('FINAL_FABRIC_SELECTION_PATH_INVALID')
    path = require_plain_path(Path(root).resolve() / relative)
    if not path.is_file():
        raise ValueError('FINAL_FABRIC_SELECTION_SOURCE_MISSING')
    return path


def select_declared_fabrics(discovery):
    result = deepcopy(discovery)
    selection = selection_manifest()
    result['fabric_selection'] = selection
    try:
        roots = [r for r in result['asset_roots'] if r['id'] == selection['asset_root_id']]
        if len(roots) != 1 or len(selection['remaining']) != 2:
            raise ValueError('FINAL_FABRIC_SELECTION_INVALID')
        root = roots[0]
        entries = []
        for selected in [selection['first'], *selection['remaining']]:
            path = _source(root['path'], selected['path'])
            if file_digest(path) != selected['sha256']:
                raise ValueError('FINAL_FABRIC_SELECTION_ASSET_CHANGED')
            entries.append(
                {
                    'path': str(path),
                    'source_path': str(path),
                    'size': path.stat().st_size,
                    'sha256': selected['sha256'],
                    'asset_root_id': root['id'],
                    'source_relative_path': selected['path'],
                    'expected_source': 'explicit_approved_asset_selection',
                    'native_verified': False,
                }
            )
        if len({e['sha256'] for e in entries}) != 3:
            raise ValueError('FINAL_FABRIC_SELECTION_NOT_DISTINCT')
        first = selection['first']
        capture = _source(root['path'], first['capture_path'])
        if (
            file_digest(capture) != first['capture_sha256']
            or capture.stat().st_size > 2 * 1024 * 1024
        ):
            raise ValueError('FINAL_FABRIC_SELECTION_CAPTURE_CHANGED')
        document = json.loads(capture.read_text(encoding='utf-8'))
        matches = [
            entry
            for entry in document.get('entries', [])
            if entry.get('index') == first['capture_index']
        ]
        if len(matches) != 1:
            raise ValueError('FINAL_FABRIC_SELECTION_CAPTURE_ENTRY_INVALID')
        expected = {
            'kind': 'historical_capture_expected_input',
            'native_verified': False,
            'asset_path': entries[0]['path'],
            'asset_sha256': first['sha256'],
            'name': first['name'],
            'capture_index': first['capture_index'],
            'properties': material_properties(matches[0]['information']),
            'capture_ref': {
                'path': str(capture),
                'size': capture.stat().st_size,
                'sha256': first['capture_sha256'],
            },
        }
        entries[0]['expected_input'] = validate_source_expectation(expected, entries[0]['path'])
        result['fabric_assets'] = {
            'status': 'resolved',
            'reason_code': None,
            'distinct_count': 3,
            'entries': entries,
            'native_verified': False,
        }
        result['asset_dependencies'] = [
            d
            for d in result['asset_dependencies']
            if d['asset_root_id'] != root['id'] and not d['path'].lower().endswith('.zfab')
        ]
        result['asset_dependencies'] += [
            {
                'asset_root_id': root['id'],
                'path': e['source_relative_path'],
                'size': e['size'],
                'sha256': e['sha256'],
                'expected_source': e['expected_source'],
            }
            for e in entries
        ]
        result['asset_dependencies'].append(
            {
                'asset_root_id': root['id'],
                'path': first['capture_path'],
                'size': capture.stat().st_size,
                'sha256': first['capture_sha256'],
                'expected_source': 'historical_unsigned_expected_input',
            }
        )
    except (OSError, ValueError, KeyError, TypeError) as error:
        result['fabric_assets'] = {
            'status': 'unresolved',
            'reason_code': str(error),
            'distinct_count': 0,
            'entries': [],
            'native_verified': False,
        }
    return result


def verify_declared_fabrics(declaration, outputs):
    selection = selection_manifest()
    if declaration.get('fabric_selection') != selection:
        raise ValueError('SEALED_FABRIC_SELECTION_CHANGED')
    assets = declaration['fabric_assets']
    if assets['status'] != 'resolved':
        return None
    entries = assets['entries']
    selected = [selection['first'], *selection['remaining']]
    if len(entries) != 3 or [e['sha256'] for e in entries] != [e['sha256'] for e in selected]:
        raise ValueError('SEALED_FABRIC_SELECTION_ASSETS_CHANGED')
    for entry in entries:
        expected_path = Path(outputs) / 'fixtures/assets' / (entry['sha256'] + '.zfab')
        if (
            Path(entry['path']) != expected_path
            or file_digest(require_plain_path(expected_path)) != entry['sha256']
        ):
            raise ValueError('SEALED_FABRIC_SELECTION_ASSETS_CHANGED')
    expected = entries[0]['expected_input']
    first = selection['first']
    capture = Path(outputs) / 'fixtures/assets' / ('capture-' + first['capture_sha256'] + '.json')
    from ..shared.fabric_readback import PATH_STEM_NAME_BASIS

    if (
        expected.get('target_name') != Path(entries[0]['path']).stem
        or expected.get('target_name_basis') != PATH_STEM_NAME_BASIS
        or expected['capture_ref']['sha256'] != first['capture_sha256']
        or Path(expected['capture_ref']['path']) != capture
        or expected['name'] != first['name']
        or expected['capture_index'] != first['capture_index']
    ):
        raise ValueError('SEALED_FABRIC_EXPECTATION_CHANGED')
    return validate_source_expectation(expected, entries[0]['path'])

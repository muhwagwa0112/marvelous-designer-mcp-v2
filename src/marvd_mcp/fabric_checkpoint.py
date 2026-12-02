"""Supplement ZPRJ with every global fabric entry, including unused fabrics.

All native work goes through the session's signed, prepared, guarded call path.
Files are immutable checkpoint inputs. Names must be unique in this first adapter;
ambiguous catalogs fail before the project import, never silently lose entries.
"""

from __future__ import annotations

from pathlib import Path

from .atomic import sha256_file
from .shared.codec import NativeCodec, digest, loads
from .shared.fabric_readback import material_properties


def bare_style_slot(properties) -> bool:
    """Whether an observed fabric reports no style chip at all - a slot without its material.

    Measured 2026-09-28 on this installed runtime: the checkpoint's own exported copy
    re-adds with ``styleChipList`` empty while the checkpoint recorded a populated chip from
    the original asset, so a re-added entry is recorded as unverified instead of being
    claimed equal or refused outright.
    """
    chips = properties.get('styleChipList') if isinstance(properties, dict) else None
    return isinstance(chips, list) and not any(chip for chip in chips)


REQUIRED_BINDINGS = {
    'api.fabric_api.ExportZFabW',
    'api.fabric_api.GetFabricInfo',
    'api.fabric_api.AddFabric',
    'api.fabric_api.SetFabricNameW',
}


def operation(function, args):
    return {
        'kind': 'api',
        'capability_id': 'api.fabric_api.' + function,
        'module': 'fabric_api',
        'function': function,
        'workflow': None,
        'args': args,
        'kwargs': {},
    }


def returned(result):
    if (
        result.get('transport_state') != 'responded'
        or result.get('api_outcome') != 'success'
        or result.get('postcondition_state') not in {'passed', 'not_applicable'}
        or result.get('effect_state') not in {'none', 'applied'}
    ):
        error = ValueError('FABRIC_CHECKPOINT_NATIVE_OUTCOME_UNSETTLED')
        from .read_failure_diagnostics import attach_read_failure

        attach_read_failure(error, result, None)
        raise error
    value = NativeCodec().decode(result['result'])
    return value['native_return'] if isinstance(value, dict) and 'native_return' in value else value


def checked_catalog(rows):
    names = [row.get('name') for row in rows]
    indices = [row.get('index') for row in rows]
    if (
        any(type(name) is not str or not name.strip() for name in names)
        or len(set(names)) != len(names)
        or len(set(indices)) != len(indices)
        or any(type(index) is not int or index < 0 for index in indices)
        or any(row.get('field_errors') for row in rows)
    ):
        raise ValueError('FABRIC_CHECKPOINT_CATALOG_AMBIGUOUS')
    return rows


def fabric_guard(row, rows):
    return {
        'fabric': {'index': row['index'], 'name': row['name']},
        'fabric_catalog_sha256': digest(
            [{'index': item['index'], 'name': item['name']} for item in rows]
        ),
    }


class FabricCatalogCheckpoint:
    def __init__(self, session):
        self.session = session

    def require_bindings(self):
        missing = REQUIRED_BINDINGS - self.session.bridge.bindings.keys()
        if missing:
            raise ValueError('FABRIC_CHECKPOINT_BINDINGS_MISSING:' + ','.join(sorted(missing)))

    def capture(self, snapshot, checkpoint_id, *, stages=None):
        self.require_bindings()
        rows = checked_catalog(snapshot['fabrics'])
        directory = self.session.bridge.output_roots[0] / 'checkpoint-fabrics' / checkpoint_id
        directory.mkdir(parents=True, exist_ok=False)
        record = {
            'schema_version': 1,
            'entries': [],
            'complete': False,
            'observation_scope': 'global_catalog_names_and_GetFabricInfo_properties',
            'asset_scope': 'native_ZFab_export_all_entries',
            'directory': str(directory),
        }
        from .atomic import atomic_write_json

        def persist():
            atomic_write_json(directory / 'capture.json', record)

        persist()

        def read(function, args, key):
            if stages is None:
                return self.session.call(operation(function, args))
            return stages.call(
                (stages.execution_id, 'SAVED', 'capture_read', key), operation(function, args)
            )

        def catalog_read(index):
            if stages is None:
                return self.session.read('list_fabrics')
            return returned(
                stages.call(
                    (stages.execution_id, 'SAVED', 'capture_catalog', index),
                    self.session.operation('list_fabrics'),
                )
            )

        for row in rows:
            info_receipt = read('GetFabricInfo', [row['index']], row['index'])
            info = returned(info_receipt)
            properties = material_properties(info)
            path = directory / (str(row['index']) + '.zfab')
            export_op = operation('ExportZFabW', [str(path), row['index']])
            if stages is None:
                export = self.session.call(export_op, target_preconditions=fabric_guard(row, rows))
            else:
                export = stages.call(
                    (stages.execution_id, 'SAVED', 'capture', row['index'], str(path)),
                    export_op,
                    target_preconditions=fabric_guard(row, rows),
                )
            # Persist the native return before filesystem validation can fail.
            entry = {
                'index': row['index'],
                'name': row['name'],
                'path': str(path),
                'information': info,
                'properties': properties,
                'information_receipt': info_receipt,
                'export_receipt': export,
            }
            record['entries'].append(entry)
            persist()
            if (
                Path(returned(export)).resolve() != path.resolve()
                or not path.is_file()
                or path.stat().st_size <= 0
            ):
                raise ValueError('FABRIC_CHECKPOINT_EXPORT_INVALID')
            entry['sha256'] = sha256_file(path)
            if catalog_read(row['index']) != [
                {
                    k: v
                    for k, v in item.items()
                    if k
                    not in {
                        'ref',
                        'observed_index',
                        'topology_epoch',
                        'identity_epoch',
                        'resolution',
                    }
                }
                for item in rows
            ]:
                raise ValueError('FABRIC_CATALOG_CHANGED_DURING_CAPTURE')
            persist()
        record['complete'] = True
        persist()
        return record

    def validate(self, record):
        self.require_bindings()
        if record.get('complete') is not True or record.get('schema_version') != 1:
            raise ValueError('FABRIC_CHECKPOINT_INCOMPLETE')
        checked_catalog(record['entries'])
        directory = Path(record['directory']).resolve(strict=True)
        if not any(
            directory.is_relative_to(root.resolve()) for root in self.session.bridge.output_roots
        ):
            raise ValueError('FABRIC_CHECKPOINT_ROOT_MISMATCH')
        # Compare the caller's copy with the capture persisted by this runtime.
        # This is local checkpoint integrity, not portable native authentication.
        captured = loads((directory / 'capture.json').read_bytes())
        if digest(captured) != digest(record):
            raise ValueError('FABRIC_CHECKPOINT_RECORD_CHANGED')
        for entry in record['entries']:
            path = Path(entry['path']).resolve(strict=True)
            if path.parent != directory or sha256_file(path) != entry['sha256']:
                raise ValueError('FABRIC_CHECKPOINT_ASSET_CHANGED')

    def restore_missing(self, record, *, stages=None):
        self.validate(record)
        expected_names = {item['name'] for item in record['entries']}
        unfinished_added_indices = set()
        if stages is not None:
            for ordinal, entry in enumerate(record['entries']):
                key = (stages.execution_id, 'RESTORED', entry['sha256'], 'AddFabric', ordinal)
                if stages.primitive_ref(key) is not None:
                    with stages.primitive(key, operation('AddFabric', [entry['path']])) as prior:
                        index = returned(prior)
                        if type(index) is not int or index < 0 or index in unfinished_added_indices:
                            raise ValueError('FABRIC_RESTORE_INDEX_INVALID')
                        unfinished_added_indices.add(index)
        rows = checked_catalog(self.session.read('list_fabrics'))
        if any(
            row['name'] not in expected_names and row['index'] not in unfinished_added_indices
            for row in rows
        ):
            raise ValueError('FABRIC_RESTORE_UNEXPECTED_ENTRY')
        mapping, receipts, unverified = {}, [], []
        from .atomic import atomic_write_json

        progress = {'kind': 'fabric_catalog_restore', 'status': 'running', 'receipts': receipts}
        progress_path = Path(record['directory']) / ('restore-' + self.session.new_id() + '.json')

        def persist():
            atomic_write_json(progress_path, progress)

        persist()

        def call(entry, ordinal, function, args, **options):
            op = operation(function, args)
            if stages is None:
                return self.session.call(op, **options)
            return stages.call(
                (stages.execution_id, "RESTORED", entry['sha256'], function, ordinal),
                op,
                **options,
            )

        for ordinal, entry in enumerate(record['entries']):
            matches = [row for row in rows if row['name'] == entry['name']]
            prior_add = (
                stages is not None
                and stages.primitive_ref(
                    (stages.execution_id, 'RESTORED', entry['sha256'], 'AddFabric', ordinal)
                )
                is not None
            )
            if not matches or prior_add:
                added = call(
                    entry,
                    ordinal,
                    'AddFabric',
                    [entry['path']],
                    observed_preconditions=('owned_fixture_checkpoint',),
                )
                receipts.append(added)
                persist()
                index = returned(added)
                if type(index) is not int or index < 0:
                    raise ValueError('FABRIC_RESTORE_INDEX_INVALID')
                rows = checked_catalog(self.session.read('list_fabrics'))
                selected = [row for row in rows if row['index'] == index]
                if len(selected) != 1:
                    raise ValueError('FABRIC_RESTORE_INDEX_UNOBSERVED')
                row = selected[0]
                if matches and matches[0]['index'] != index:
                    raise ValueError('FABRIC_RESTORE_MAPPING_AMBIGUOUS')
                if stages is not None:
                    # A recorded AddFabric index alone is not material identity.
                    source_info = self.session.call(operation('GetFabricInfo', [index]))
                    receipts.append(source_info)
                    persist()
                    observed = material_properties(returned(source_info))
                    if observed != entry['properties']:
                        if bare_style_slot(observed) and not bare_style_slot(entry['properties']):
                            unverified.append(
                                {
                                    'index': index,
                                    'name': entry['name'],
                                    'reason_code': 'FABRIC_STYLE_CHIP_UNVERIFIED_AFTER_RESTORE',
                                }
                            )
                        else:
                            raise ValueError('FABRIC_RESTORE_PROPERTIES_MISMATCH')
                prior_rename = (
                    stages is not None
                    and stages.primitive_ref(
                        (
                            stages.execution_id,
                            'RESTORED',
                            entry['sha256'],
                            'SetFabricNameW',
                            ordinal,
                        )
                    )
                    is not None
                )
                if row['name'] != entry['name'] or prior_rename:
                    renamed = call(
                        entry,
                        ordinal,
                        'SetFabricNameW',
                        [index, entry['name']],
                        target_preconditions=fabric_guard(row, rows),
                    )
                    receipts.append(renamed)
                    persist()
                    returned(renamed)
                    rows = checked_catalog(self.session.read('list_fabrics'))
                matches = [
                    row for row in rows if row['index'] == index and row['name'] == entry['name']
                ]
            if len(matches) != 1:
                raise ValueError('FABRIC_RESTORE_MAPPING_AMBIGUOUS')
            index = matches[0]['index']
            readback = self.session.call(operation('GetFabricInfo', [index]))
            receipts.append(readback)
            persist()
            observed = material_properties(returned(readback))
            if observed != entry['properties']:
                if bare_style_slot(observed) and not bare_style_slot(entry['properties']):
                    if not any(row['index'] == index for row in unverified):
                        unverified.append(
                            {
                                'index': index,
                                'name': entry['name'],
                                'reason_code': 'FABRIC_STYLE_CHIP_UNVERIFIED_AFTER_RESTORE',
                            }
                        )
                else:
                    raise ValueError('FABRIC_RESTORE_PROPERTIES_MISMATCH')
            mapping[entry['index']] = index
        if len(rows) != len(record['entries']) or len(set(mapping.values())) != len(mapping):
            raise ValueError('FABRIC_RESTORE_CATALOG_MISMATCH')
        progress.update(
            status='completed',
            index_map={str(key): value for key, value in mapping.items()},
            catalog_observed=True,
            hidden_properties_verified=False,
            material_unverified=unverified,
        )
        persist()
        return progress

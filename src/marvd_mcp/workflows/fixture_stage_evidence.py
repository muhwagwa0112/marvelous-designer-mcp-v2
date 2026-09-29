"""Bind stored fixture measurements to original native operations; no SDK calls."""

from __future__ import annotations

from pathlib import Path

from ..adapters.md2026_geometry import parse_observed_geometry
from ..broker.checkpoint_authority import require
from ..broker.request_settlement import _original
from ..fabric_checkpoint import material_properties, returned
from ..geometry_probe import observed_pattern_unit
from ..shared.codec import digest
from .fixture_observation import dimensions_from_geometry


class StageEvidence:
    def __init__(self, stages):
        self.stages = stages
        self.client = stages.client
        self._cache = {}

    def read(self, request_id):
        if request_id in self._cache:
            return self._cache[request_id]
        pin, observed = self.stages._authenticate({'request_id': request_id})
        command, _, parsed = _original(self.client, request_id)
        require(
            parsed.request_view['config_sha256'] == self.stages.session.bridge.config_sha256,
            'STAGE_RECEIPT_CANDIDATE_CONFIG_CHANGED',
        )
        issued = [
            e['seq'] for e in self.client.execution.events(request_id) if e['kind'] == 'issued'
        ]
        require(len(issued) == 1, 'STAGE_REQUEST_ORDER_UNAVAILABLE')
        result = pin, observed, command, dict(parsed.request_view['operation']), issued[0]
        self._cache[request_id] = result
        return result

    def bound(self, request_id, *, owner, capability, args=None, after=0):
        pin, observed, command, operation, sequence = self.read(request_id)
        require(pin in owner['native_receipts'], 'STAGE_MEASUREMENT_RECEIPT_OUTSIDE_BOUNDARY')
        require(
            operation['capability_id'] == capability
            and (args is None or operation['args'] == args),
            'STAGE_MEASUREMENT_OPERATION_MISMATCH',
        )
        require(
            command['document_id'] == owner['document_id']
            and command['document_generation'] == owner['document_generation'],
            'STAGE_MEASUREMENT_DOCUMENT_GENERATION_MISMATCH',
        )
        require(
            observed['native_entry_state'] == 'returned'
            and observed['native_started'] is True
            and observed['transport_meta']['return_kind'] == 'synchronous'
            and sequence > after,
            'STAGE_MEASUREMENT_ORDER_OR_ENTRY_INVALID',
        )
        return observed, operation, sequence

    def catalog(self, record, save_request_id):
        _, _, save_command, _, save_sequence = self.read(save_request_id)
        for entry in record['fabric_checkpoint']['entries']:
            rows = {}
            for field, capability, args in (
                ('information_receipt', 'api.fabric_api.GetFabricInfo', [entry['index']]),
                ('export_receipt', 'api.fabric_api.ExportZFabW', [entry['path'], entry['index']]),
            ):
                _, observed, command, operation, sequence = self.read(entry[field]['request_id'])
                require(
                    operation['capability_id'] == capability and operation['args'] == args,
                    'STAGE_CAPTURE_OPERATION_MISMATCH',
                )
                require(
                    all(
                        command[k] == save_command[k]
                        for k in ('job_id', 'document_id', 'document_generation')
                    )
                    and sequence < save_sequence,
                    'STAGE_CAPTURE_SCOPE_OR_ORDER_MISMATCH',
                )
                rows[field] = observed
            information = returned(rows['information_receipt'])
            require(
                digest(information) == digest(entry['information'])
                and digest(material_properties(information)) == digest(entry['properties']),
                'STAGE_CAPTURE_INFORMATION_CHANGED',
            )
            exported = rows['export_receipt']
            require(
                Path(returned(exported)).resolve() == Path(entry['path']).resolve(),
                'STAGE_CAPTURE_EXPORT_PATH_CHANGED',
            )
            require(
                any(
                    Path(a['path']).resolve() == Path(entry['path']).resolve()
                    and a.get('sha256') == entry['sha256']
                    for a in exported['artifacts']
                ),
                'STAGE_CAPTURE_EXPORT_BYTES_UNPROVEN',
            )

    def creation_history(self, prepared, save_request_id, creation_capabilities):
        """Use original issued order and detect omitted target mutations before Save."""
        _, _, saved, _, save_sequence = self.read(save_request_id)
        relevant = set(creation_capabilities) | {
            'api.pattern_api.SetPatternPieceName',
            'api.fabric_api.AssignFabricToPattern',
            'api.fabric_api.SetFabricNameW',
            'api.fabric_api.AddFabric',
            'api.fabric_api.ReplaceFabric',
        }
        operations, referenced = [], set()
        for row in prepared['operations']:
            request_id = row['result']['request_id']
            require(request_id not in referenced, 'STAGE_CREATION_HISTORY_DUPLICATE')
            referenced.add(request_id)
            _, observed, original, operation, sequence = self.read(request_id)
            require(
                all(
                    original[k] == saved[k]
                    for k in ('job_id', 'document_id', 'document_generation')
                )
                and operation['capability_id'] == row['capability_id'],
                'STAGE_CREATION_HISTORY_MISMATCH',
            )
            require(sequence < save_sequence, 'STAGE_CREATION_AFTER_SAVE')
            operation = {
                **operation,
                'kwargs': {k: v for k, v in operation['kwargs'].items() if k != '__marvd_guard_v3'},
            }
            operations.append((operation, observed, sequence))
        with self.client.execution.database.connection() as db:
            rows = db.execute(
                'SELECT c.request_id FROM commands_v4 c JOIN execution_events_v4 e '
                "ON c.request_id=e.request_id WHERE c.job_id=? AND e.kind='issued' AND e.seq<?",
                (saved['job_id'], save_sequence),
            ).fetchall()
        for row in rows:
            request_id = row['request_id']
            _, _, parsed = _original(self.client, request_id)
            if parsed.request_view['operation']['capability_id'] in relevant:
                # Authenticate the original even when the submitted projection omits it.
                self.read(request_id)
                require(request_id in referenced, 'STAGE_CREATION_HISTORY_INCOMPLETE')
        return sorted(operations, key=lambda item: item[2])

    def _unit(self, owner, before):
        runtime = []
        for pin in owner['native_receipts']:
            _, observed, _, operation, sequence = self.read(pin['request_id'])
            if operation['capability_id'] == 'workflow.runtime_manifest' and sequence < before:
                runtime.append((sequence, returned(observed)))
        require(runtime, 'STAGE_UNIT_RUNTIME_RECEIPT_REQUIRED')
        return observed_pattern_unit(
            max(runtime, key=lambda row: row[0])[1], self.client.paths.instance
        )

    def geometry(self, pattern, owner, *, after):
        measured = pattern['dimensions']
        references = measured['native_receipts']
        expected = (
            'GetPatternInputInformation',
            'GetPatternLineInfo',
            'GetPatternInputInformation',
        )
        require(
            type(references) is list and len(references) == len(expected),
            'STAGE_GEOMETRY_READ_SET_INVALID',
        )
        raw, sequences = [], []
        for ref, function in zip(references, expected, strict=False):
            observed, _, sequence = self.bound(
                ref['request_id'],
                owner=owner,
                capability='api.pattern_api.' + function,
                args=[pattern['index']],
                after=after,
            )
            require(observed['effect_state'] == 'none', 'STAGE_GEOMETRY_READ_EFFECT_INVALID')
            raw.append(returned(observed))
            sequences.append(sequence)
        require(
            sequences == sorted(set(sequences)) and digest(raw[0]) == digest(raw[2]),
            'STAGE_GEOMETRY_CONFIRMATION_CHANGED',
        )
        geometry = parse_observed_geometry(
            raw[0], raw[1], pattern_index=pattern['index'], expected_name=pattern['name']
        )
        computed = dimensions_from_geometry(
            {
                'geometry': geometry,
                'unit_binding': self._unit(owner, sequences[0]),
                'native_receipts': references,
            }
        )
        fields = ('width_mm', 'height_mm', 'vertices_mm', 'area_mm2', 'unit_binding')
        require(
            digest({k: computed[k] for k in fields}) == digest({k: measured[k] for k in fields}),
            'STAGE_GEOMETRY_PROJECTION_CHANGED',
        )

    def snapshot(self, observation, owner, *, after):
        require(
            observation['instance'] == owner['instance']
            and observation['document_id'] == owner['document_id']
            and observation['document_observation']['document_generation']
            == owner['document_generation'],
            'STAGE_OBSERVATION_SCOPE_CHANGED',
        )
        for capability, field, keys in (
            ('workflow.list_patterns', 'patterns', ('index', 'name', 'fabric_index', 'area')),
            ('workflow.list_fabrics', 'fabrics', ('index', 'name')),
        ):
            expected = [{key: row.get(key) for key in keys} for row in observation[field]]
            matches = []
            for pin in owner['native_receipts']:
                _, _, command, operation, sequence = self.read(pin['request_id'])
                if (
                    operation['capability_id'] != capability
                    or sequence <= after
                    or command['document_id'] != owner['document_id']
                    or command['document_generation'] != owner['document_generation']
                ):
                    continue
                result, _, _ = self.bound(
                    pin['request_id'], owner=owner, capability=capability, after=after
                )
                rows = returned(result)
                if (
                    type(rows) is list
                    and all(type(row) is dict for row in rows)
                    and digest([{key: row.get(key) for key in keys} for row in rows])
                    == digest(expected)
                ):
                    matches.append(pin['request_id'])
            require(matches, 'STAGE_CATALOG_OR_PATTERN_PROJECTION_UNPROVEN')
        require(
            type(observation['pattern_count']) is int
            and observation['pattern_count'] == len(observation['patterns'])
            and type(observation['fabric_count']) is int
            and observation['fabric_count'] == len(observation['fabrics']),
            'STAGE_OBSERVATION_COUNT_CHANGED',
        )
        for pattern in observation['patterns']:
            self.geometry(pattern, owner, after=after)

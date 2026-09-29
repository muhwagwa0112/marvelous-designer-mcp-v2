"""Real Blender mesh-import consumer for an exported FBX or OBJ.

Measures only world-space AABB extents, mesh inventory, UV-layer presence and
material slot names. The trusted expectation decides whether the numbers are
acceptable; this adapter never declares physical units or axis meaning itself.
"""

import math
import os
import subprocess
from pathlib import Path
from uuid import uuid4

from ..atomic import sha256_file
from ..shared.codec import canonical_bytes, loads
from ..shared.protocol import sha256

AXIS_ENUMS = {
    'fbx': {'X', 'Y', 'Z', '-X', '-Y', '-Z'},
    'obj': {'X', 'Y', 'Z', 'NEGATIVE_X', 'NEGATIVE_Y', 'NEGATIVE_Z'},
}


class MeshImportConsumer:
    def __init__(
        self,
        *,
        format: str,
        executable: str,
        executable_sha256: str,
        consumer_id: str,
        evidence_root: Path,
        import_axes: dict,
        timeout: float = 60,
        normalize_uv: bool = False,
        split_groups: bool = False,
    ):
        sha256(executable_sha256)
        if format not in AXIS_ENUMS:
            raise ValueError('CONSUMER_FORMAT_UNSUPPORTED')
        if (
            not consumer_id
            or type(timeout) not in (int, float)
            or not math.isfinite(timeout)
            or not 0 < timeout <= 120
        ):
            raise ValueError('CONSUMER_CONFIGURATION_INVALID')
        axes = AXIS_ENUMS[format]
        if (
            type(import_axes) is not dict
            or set(import_axes) != {'forward', 'up'}
            or any(value not in axes for value in import_axes.values())
            or import_axes['forward'].split('_')[-1].lstrip('-')
            == import_axes['up'].split('_')[-1].lstrip('-')
        ):
            raise ValueError('CONSUMER_IMPORT_AXES_INVALID')
        self.format = format
        self.executable = Path(executable).resolve()
        self.expected_executable_hash = executable_sha256
        self.consumer_id, self.evidence_root, self.timeout = (
            consumer_id,
            Path(evidence_root),
            timeout,
        )
        if type(normalize_uv) is not bool or type(split_groups) is not bool:
            raise ValueError('CONSUMER_UV_POLICY_INVALID')
        self.configuration = loads(
            canonical_bytes(
                {
                    'format': format,
                    'import_axes': import_axes,
                    'normalize_uv': normalize_uv,
                    'split_groups': split_groups,
                }
            )
        )

    def __call__(self, source: Path, context: dict) -> dict:
        identifier = str(uuid4())
        base = {
            'consumer_id': self.consumer_id,
            'evidence_id': identifier,
            'evidence_origin': 'installed_blender_process',
            'state': 'unavailable',
        }
        if (
            not self.executable.is_file()
            or sha256_file(self.executable) != self.expected_executable_hash
        ):
            return {**base, 'reason_code': 'CONSUMER_EXECUTABLE_CHANGED_OR_MISSING'}
        source = Path(source).resolve(strict=True)
        if source.suffix.lower() != '.' + self.format:
            return {**base, 'reason_code': 'CONSUMER_FORMAT_UNSUPPORTED'}
        directory = self.evidence_root / identifier
        directory.mkdir(parents=True, exist_ok=False)
        request_path, response_path = directory / 'request.json', directory / 'response.json'
        before_hash = sha256_file(source)
        group_context = {}
        if (context.get('consumer_expectation') or {}).get('kind') == 'obj_group_meshes':
            if self.format != 'obj' or not self.configuration['split_groups']:
                raise ValueError('OBJ_GROUP_CONSUMER_CONFIGURATION_INVALID')
            from .obj_groups import source_groups

            group_context = {
                'source_groups': source_groups(source),
                'source_pattern_fabrics': context.get('source_pattern_fabrics'),
            }
        request = {
            **self.configuration,
            'nonce': identifier,
            'source': str(source),
            'source_sha256': before_hash,
        }
        request_path.write_bytes(canonical_bytes(request))
        script = Path(__file__).with_name('mesh_import_measure.py')
        command = [
            str(self.executable),
            '--background',
            '--factory-startup',
            '--disable-autoexec',
            '--python-exit-code',
            '23',
            '--python',
            str(script),
            '--',
            str(request_path),
            str(response_path),
        ]
        try:
            with (directory / 'process.log').open('wb') as log:
                completed = subprocess.run(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=self.timeout,
                    check=False,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
                )
            if completed.returncode != 0 or not response_path.is_file():
                return {
                    **base,
                    'state': 'failed',
                    'reason_code': 'CONSUMER_PROCESS_FAILED',
                    'evidence_path': str(directory),
                }
            with response_path.open('rb') as stream:
                response = loads(stream.read(4 * 1024 * 1024 + 1))
            if (
                response.get('nonce') != identifier
                or response.get('source_sha256') != before_hash
                or response.get('format') != self.format
                or not response.get('meshes')
                or sha256_file(source) != before_hash
            ):
                return {
                    **base,
                    'state': 'failed',
                    'reason_code': 'CONSUMER_INPUT_OR_RESPONSE_CHANGED',
                }
            return {
                **base,
                'state': 'passed',
                'measurements': {
                    'format': response['format'],
                    'mesh_count': response['mesh_count'],
                    'meshes': response['meshes'],
                    'import_axes': response['import_axes'],
                    'scene_meters_per_unit': response['scene_meters_per_unit'],
                    **group_context,
                },
                'evidence_path': str(response_path),
                'response_sha256': sha256_file(response_path),
                'consumer_version': response['blender_version'],
                'material_scope': response['material_scope'],
                'expectation_comparison_pending': True,
            }
        except subprocess.TimeoutExpired:
            return {
                **base,
                'state': 'failed',
                'reason_code': 'CONSUMER_TIMEOUT',
                'evidence_path': str(directory),
            }

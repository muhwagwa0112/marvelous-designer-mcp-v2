"""Bounded real Blender OBJ consumer with installer-owned measurement landmarks."""

from __future__ import annotations

import math
import os
import subprocess
from pathlib import Path
from uuid import uuid4

from ..atomic import sha256_file
from ..shared.codec import canonical_bytes, loads
from ..shared.protocol import sha256


class BlenderObjConsumer:
    """No expected length/basis enters the child: it measures actual imported data.

    Landmarks and importer axes are trusted installation configuration, never raw
    tool input. A real calibrated fixture is needed to choose those landmarks.
    This adapter cannot turn an arbitrary garment into coordinate calibration.
    """

    def __init__(
        self,
        *,
        executable: str,
        executable_sha256: str,
        consumer_id: str,
        evidence_root: Path,
        landmarks: dict,
        import_axes: dict,
        materials: list | None = None,
        timeout: float = 60,
    ):
        self.executable = Path(executable).resolve()
        sha256(executable_sha256)
        if (
            not consumer_id
            or type(timeout) not in (int, float)
            or not math.isfinite(timeout)
            or not 0 < timeout <= 120
        ):
            raise ValueError('CONSUMER_CONFIGURATION_INVALID')
        if (
            set(landmarks) != {'reference_pair', 'basis_pairs'}
            or len(landmarks['basis_pairs']) != 3
        ):
            raise ValueError('CONSUMER_LANDMARKS_INVALID')
        for pair in [landmarks['reference_pair'], *landmarks['basis_pairs']]:
            if type(pair) is not list or len(pair) != 2:
                raise ValueError('CONSUMER_LANDMARKS_INVALID')
            for item in pair:
                if (
                    type(item) is not dict
                    or set(item) != {'object', 'vertex'}
                    or type(item['object']) is not str
                    or not item['object']
                    or type(item['vertex']) is not int
                    or item['vertex'] < 0
                ):
                    raise ValueError('CONSUMER_LANDMARKS_INVALID')
        axes = {'X', 'Y', 'Z', 'NEGATIVE_X', 'NEGATIVE_Y', 'NEGATIVE_Z'}
        if (
            set(import_axes) != {'forward', 'up'}
            or any(value not in axes for value in import_axes.values())
            or import_axes['forward'].split('_')[-1] == import_axes['up'].split('_')[-1]
        ):
            raise ValueError('CONSUMER_IMPORT_AXES_INVALID')
        if materials is not None:
            if type(materials) is not list or not materials:
                raise ValueError('CONSUMER_MATERIAL_EXPECTATIONS_INVALID')
            for item in materials:
                if (
                    set(item)
                    != {
                        'object',
                        'polygon',
                        'name',
                        'base_color',
                        'roughness',
                        'metallic',
                        'tolerance',
                    }
                    or type(item['polygon']) is not int
                    or item['polygon'] < 0
                    or type(item['object']) is not str
                    or not item['object']
                    or type(item['name']) is not str
                    or not item['name']
                    or type(item['base_color']) is not list
                    or len(item['base_color']) != 4
                ):
                    raise ValueError('CONSUMER_MATERIAL_EXPECTATIONS_INVALID')
                numbers = [
                    *item['base_color'],
                    item['roughness'],
                    item['metallic'],
                    item['tolerance'],
                ]
                if (
                    any(
                        type(value) not in (int, float) or not math.isfinite(value)
                        for value in numbers
                    )
                    or item['tolerance'] < 0
                ):
                    raise ValueError('CONSUMER_MATERIAL_EXPECTATIONS_INVALID')
        self.expected_executable_hash = executable_sha256
        self.consumer_id, self.evidence_root, self.timeout = (
            consumer_id,
            Path(evidence_root),
            timeout,
        )
        self.configuration = loads(
            canonical_bytes(
                {'landmarks': landmarks, 'import_axes': import_axes, 'materials': materials}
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
        if source.suffix.lower() != '.obj':
            return {**base, 'reason_code': 'CONSUMER_FORMAT_UNSUPPORTED'}
        directory = self.evidence_root / identifier
        directory.mkdir(parents=True, exist_ok=False)
        request_path, response_path = directory / 'request.json', directory / 'response.json'
        before_hash = sha256_file(source)
        request = {
            **self.configuration,
            'nonce': identifier,
            'source': str(source),
            'source_sha256': before_hash,
        }
        request_path.write_bytes(canonical_bytes(request))
        script = Path(__file__).with_name('blender_measure.py')
        command = [
            str(self.executable),
            '--background',
            '--factory-startup',
            '--disable-autoexec',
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
                response['nonce'] != identifier
                or response['source_sha256'] != before_hash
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
                'measurements': response['measurements'],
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

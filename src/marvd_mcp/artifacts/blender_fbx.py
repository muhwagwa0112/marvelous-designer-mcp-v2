"""Optional bounded Blender FBX parser process; structure is separate from reference closure."""

import hashlib
import math
import os
import subprocess
from pathlib import Path
from uuid import uuid4

from ..atomic import sha256_file
from ..shared.codec import canonical_bytes, loads
from ..shared.protocol import sha256
from .formats import FormatInspection
from .paths import file_record


def addon_digest(directory):
    root = Path(directory).resolve(strict=True)
    return hashlib.sha256(
        canonical_bytes(
            {
                path.relative_to(root).as_posix(): sha256_file(path)
                for path in sorted(root.rglob('*.py'))
                if path.is_file()
            }
        )
    ).hexdigest()


class BlenderFbxInspector:
    def __init__(
        self, *, executable, executable_sha256, addon_path, addon_sha256, evidence_root, timeout=60
    ):
        sha256(executable_sha256)
        sha256(addon_sha256)
        if (
            type(timeout) not in (int, float)
            or not math.isfinite(timeout)
            or not 0 < timeout <= 120
        ):
            raise ValueError('FBX_INSPECTION_TIMEOUT_INVALID')
        self.executable, self.addon = Path(executable).resolve(), Path(addon_path).resolve()
        self.executable_hash, self.addon_hash = executable_sha256, addon_sha256
        self.evidence_root, self.timeout = Path(evidence_root).resolve(), timeout

    def __call__(self, path, limits):
        if (
            not self.executable.is_file()
            or not self.addon.is_dir()
            or sha256_file(self.executable) != self.executable_hash
            or addon_digest(self.addon) != self.addon_hash
        ):
            return FormatInspection(
                'unavailable',
                reference_state='unavailable',
                reason_code='FBX_PARSER_DEPENDENCY_CHANGED',
            )
        source = Path(path).absolute()
        before = file_record(source, limits)
        if source.suffix.lower() != '.fbx':
            return FormatInspection('failed', reason_code='FBX_FORMAT_REQUIRED')
        nonce = str(uuid4())
        folder = self.evidence_root / nonce
        folder.mkdir(parents=True, exist_ok=False)
        request_file, response_file = folder / 'request.json', folder / 'response.json'
        request = {
            'nonce': nonce,
            'source': str(source),
            'source_sha256': before['sha256'],
            'addon_path': str(self.addon),
            'addon_sha256': self.addon_hash,
            'limits': {
                'max_file_bytes': min(limits.max_file_bytes, limits.max_total_bytes),
                'max_elements': limits.max_records,
                'max_vertices': 1_000_000,
                'max_polygon_indices': 3_000_000,
            },
        }
        request_file.write_bytes(canonical_bytes(request))
        command = [
            str(self.executable),
            '--background',
            '--factory-startup',
            '--disable-autoexec',
            '--python-exit-code',
            '23',
            '--python',
            str(Path(__file__).with_name('blender_fbx_measure.py')),
            '--',
            str(request_file),
            str(response_file),
        ]
        try:
            with (folder / 'process.log').open('wb') as stream:
                child = subprocess.run(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                    timeout=self.timeout,
                    check=False,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
                )
            if child.returncode != 0 or not response_file.is_file():
                return FormatInspection(
                    'failed',
                    reason_code='FBX_PARSER_PROCESS_FAILED',
                    details={'evidence_path': str(folder)},
                )
            with response_file.open('rb') as stream:
                result = loads(stream.read(4 * 1024 * 1024 + 1))
            if (
                result.get('nonce') != nonce
                or result.get('source_sha256') != before['sha256']
                or file_record(source, limits) != before
                or not result.get('meshes')
                or sha256_file(self.executable) != self.executable_hash
                or addon_digest(self.addon) != self.addon_hash
            ):
                return FormatInspection('failed', reason_code='FBX_INSPECTION_SCOPE_CHANGED')
            # The child enumerates every FileName/Filename/RelativeFilename property in the
            # element tree, so the returned set is the file's external-asset set for
            # this format. Resolution against approved roots stays with verify_bundle.
            references = tuple(dict.fromkeys(result.get('asset_paths') or ()))
            return FormatInspection(
                'passed',
                references,
                reference_state='passed',
                details={
                    **result,
                    'evidence_path': str(response_file),
                    'response_sha256': sha256_file(response_file),
                    'reference_scan': (
                        'all_FileName_Filename_and_RelativeFilename_properties_in_element_tree'
                    ),
                    'embedded_media_scope': 'not_extracted_or_enumerated',
                    'uv_scope_verified': False,
                    'material_scope_verified': False,
                    'world_transforms_verified': False,
                },
            )
        except subprocess.TimeoutExpired:
            return FormatInspection(
                'unavailable',
                reference_state='unavailable',
                reason_code='FBX_PARSER_TIMEOUT',
                details={'evidence_path': str(folder)},
            )

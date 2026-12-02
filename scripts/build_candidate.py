"""Build an immutable source snapshot and locked external Python environment.

No MD/UI activity, registration, tests, publication or existing-file replacement.
"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

# This builder also runs under python -I before installing the candidate wheel.
# Use the checkout's authoritative manifest implementation, not an older wheel.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from marvd_mcp.artifacts.paths import checked_path
from marvd_mcp.qualification.source_identity import (
    content_digest,
    file_reference,
    require_same_content,
    source_manifest,
)


def write_source_snapshot(root: Path, snapshot: Path, manifest: dict):
    """Copy precisely the original manifest's bytes; retain provenance separately.

    Selection belongs exclusively to source_manifest (Git inventory plus its report
    allowlist). No extension/folder policy or repository fabrication lives here.
    """
    root = root.resolve(strict=True)
    require_same_content(manifest, source_manifest(root))
    reserved = {'input-inventory.json', 'original-source-manifest.json'}
    if any(row['path'] in reserved for row in manifest['files']):
        raise ValueError('SOURCE_SNAPSHOT_METADATA_PATH_COLLISION')
    snapshot = checked_path(snapshot.absolute(), (snapshot.parent.resolve(),), must_exist=False)
    snapshot.mkdir(parents=True, exist_ok=False)
    copied = []
    for record in manifest['files']:
        source = checked_path(root / record['path'], (root,))
        data = source.read_bytes()
        if len(data) != record['size'] or hashlib.sha256(data).hexdigest() != record['sha256']:
            raise ValueError('SOURCE_CHANGED_DURING_SNAPSHOT:' + record['path'])
        target = snapshot / record['path']
        target.parent.mkdir(parents=True, exist_ok=True)
        target = checked_path(target, (snapshot,), must_exist=False)
        with target.open('xb') as output:
            output.write(data)
        copied.append(file_reference(target, snapshot))
    require_same_content(manifest, {'files': copied, 'content_sha256': content_digest(copied)})
    require_same_content(manifest, source_manifest(root))
    inventory = {row['path']: row['sha256'] for row in manifest['files']}
    for name, value in (
        ('input-inventory.json', inventory),
        ('original-source-manifest.json', manifest),
    ):
        with (snapshot / name).open('x', encoding='utf-8') as output:
            json.dump(value, output, indent=2)
    return inventory


def build(label: str, environment_root: Path, extras=()):
    if re.fullmatch(r'[a-z][a-z0-9-]{0,30}', label) is None:
        raise ValueError('Use a short lowercase candidate label')
    root = Path(__file__).resolve().parents[1]
    extras = sorted(set(extras))
    if set(extras) - {'usd', 'qt'}:
        raise ValueError('Unsupported candidate extra')
    manifest = source_manifest(root)
    inventory = {row['path']: row['sha256'] for row in manifest['files']}
    key = hashlib.sha256(
        json.dumps({'files': inventory, 'extras': extras}, sort_keys=True).encode()
    ).hexdigest()[:10]
    snapshot = root / 'artifacts' / (label + '-build-' + key)
    environment = environment_root.resolve() / ('MarvD-v3-' + label + '-' + key)
    if snapshot.exists() or environment.exists() or environment.is_relative_to(root):
        raise ValueError('Candidate must be fresh and environment outside the checkout')
    write_source_snapshot(root, snapshot, manifest)
    extra_options = [argument for extra in extras for argument in ('--extra', extra)]
    commands = [
        (['uv', 'build'], 'build.log'),
        (
            [
                'uv',
                'export',
                '--frozen',
                '--no-dev',
                '--no-emit-project',
                '--no-hashes',
                '--output-file',
                'constraints.txt',
                *extra_options,
            ],
            'constraints.log',
        ),
        (['uv', 'venv', '--python', sys.executable, str(environment)], 'environment.log'),
    ]
    for command, log in commands:
        with (snapshot / log).open('wb') as output:
            subprocess.run(
                command, cwd=snapshot, stdout=output, stderr=subprocess.STDOUT, check=True
            )
    wheels = list((snapshot / 'dist').glob('*.whl'))
    if len(wheels) != 1:
        raise ValueError('Expected one built wheel')
    python = environment / 'Scripts' / 'python.exe'
    package = (
        f"marvd-mcp[{','.join(extras)}] @ {wheels[0].resolve().as_uri()}"
        if extras
        else str(wheels[0])
    )
    with (snapshot / 'install.log').open('wb') as output:
        subprocess.run(
            [
                'uv',
                'pip',
                'install',
                '--python',
                str(python),
                '--constraint',
                str(snapshot / 'constraints.txt'),
                package,
            ],
            cwd=snapshot,
            stdout=output,
            stderr=subprocess.STDOUT,
            check=True,
        )
    result = {
        'snapshot': str(snapshot),
        'python': str(python),
        'wheel': str(wheels[0]),
        'wheel_sha256': hashlib.sha256(wheels[0].read_bytes()).hexdigest(),
        'extras': extras,
        'registration_performed': False,
    }
    observation = subprocess.run(
        [
            str(python),
            '-I',
            '-c',
            'import json,sys,marvd_mcp; '
            'print(json.dumps({"module_path":marvd_mcp.__file__,"environment":sys.prefix}))',
        ],
        cwd=environment,
        capture_output=True,
        text=True,
        check=True,
    )
    imported = json.loads(observation.stdout)
    if not Path(imported['module_path']).resolve().is_relative_to(environment):
        raise ValueError('SOURCE_CHECKOUT_IMPORT_REFUSED')
    result['import_observation'] = {**imported, 'installed': True}
    (snapshot / 'build-result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    (root / 'artifacts' / 'next-candidate-path.txt').write_text(str(snapshot), encoding='utf-8')
    print(json.dumps(result))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('label')
    parser.add_argument('--environment-root', type=Path, required=True)
    parser.add_argument('--extra', choices=('usd', 'qt'), action='append', default=[])
    args = parser.parse_args()
    build(args.label, args.environment_root, args.extra)

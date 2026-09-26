"""Build an immutable source snapshot and locked external Python environment.

No MD/UI activity, registration, tests, publication or existing-file replacement.
"""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path


def build(label: str, environment_root: Path, extras=()):
    if re.fullmatch(r'[a-z][a-z0-9-]{0,30}', label) is None:
        raise ValueError('Use a short lowercase candidate label')
    root = Path(__file__).resolve().parents[1]
    extras = sorted(set(extras))
    if set(extras) - {'usd'}:
        raise ValueError('Unsupported candidate extra')
    files = sorted([p for p in (root / 'src').rglob('*')
                    if p.is_file() and p.suffix in {'.py', '.json'} and '__pycache__' not in p.parts]
                   + list((root / 'plugin').glob('*.py'))
                   + [root / name for name in ('pyproject.toml', 'uv.lock', 'README.md', 'LICENSE', '.gitignore')])
    # The snapshot must carry the exact execution contracts and runners too.
    files = sorted(set(files) | {p for folder in ('scripts', 'tests', 'docs')
        for p in (root / folder).rglob('*') if p.is_file()
        and '__pycache__' not in p.parts and p.suffix in {'.py', '.json', '.md', '.toml'}})
    inventory = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    key = hashlib.sha256(json.dumps({'files': inventory, 'extras': extras}, sort_keys=True).encode()).hexdigest()[:10]
    snapshot = root / 'artifacts' / (label + '-build-' + key)
    environment = environment_root.resolve() / ('MarvD-v3-' + label + '-' + key)
    if snapshot.exists() or environment.exists() or environment.is_relative_to(root):
        raise ValueError('Candidate must be fresh and environment outside the checkout')
    snapshot.mkdir()
    for path in files:
        target = snapshot / path.relative_to(root)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    (snapshot / 'input-inventory.json').write_text(json.dumps(inventory, indent=2), encoding='utf-8')
    extra_options = [argument for extra in extras for argument in ('--extra', extra)]
    commands = [(['uv', 'build', '--frozen'], 'build.log'),
                (['uv', 'export', '--frozen', '--no-dev', '--no-emit-project', '--no-hashes',
                  '--output-file', 'constraints.txt', *extra_options], 'constraints.log'),
                (['uv', 'venv', '--python', sys.executable, str(environment)], 'environment.log')]
    for command, log in commands:
        with (snapshot / log).open('wb') as output:
            subprocess.run(command, cwd=snapshot, stdout=output, stderr=subprocess.STDOUT, check=True)
    wheels = list((snapshot / 'dist').glob('*.whl'))
    if len(wheels) != 1:
        raise ValueError('Expected one built wheel')
    python = environment / 'Scripts' / 'python.exe'
    package = (f"marvd-mcp[{','.join(extras)}] @ {wheels[0].resolve().as_uri()}" if extras else str(wheels[0]))
    with (snapshot / 'install.log').open('wb') as output:
        subprocess.run(['uv', 'pip', 'install', '--python', str(python), '--constraint',
                        str(snapshot / 'constraints.txt'), package],
                       cwd=snapshot, stdout=output, stderr=subprocess.STDOUT, check=True)
    result = {'snapshot': str(snapshot), 'python': str(python), 'wheel': str(wheels[0]),
              'wheel_sha256': hashlib.sha256(wheels[0].read_bytes()).hexdigest(),
              'extras': extras, 'registration_performed': False}
    observation = subprocess.run([str(python), '-I', '-c',
        'import json,sys,marvd_mcp; print(json.dumps({"module_path":marvd_mcp.__file__,"environment":sys.prefix}))'],
        cwd=environment, capture_output=True, text=True, check=True)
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
    parser.add_argument('--extra', choices=('usd',), action='append', default=[])
    args = parser.parse_args()
    build(args.label, args.environment_root, args.extra)

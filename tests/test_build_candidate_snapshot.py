"""Real temp Git manifests and byte-exact snapshots; no uv/build/install invocation."""

import hashlib
import json
import subprocess

import pytest

from marvd_mcp.qualification.source_identity import (
    GENERATED_REPORTS,
    content_digest,
    source_manifest,
)
from scripts import build_candidate as builder


def git(root, *args):
    return subprocess.run(
        ['git', '-C', str(root), *args], check=True, capture_output=True, text=True
    )


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / 'repo'
    root.mkdir()
    git(root, 'init', '-q')
    files = {
        '.gitignore': b'/artifacts/\n/private/\n.venv/\n*.key\n',
        'pyproject.toml': b'[project]\nname="fixture"\nversion="1"\n',
        'uv.lock': b'version=1\n',
        'src/pkg/module.py': b'VALUE = 1\r\n',
        'EXECUTION_NOTES.md': b'original root execution notes\r\n',
        'EXECUTION_HANDOFF.md': b'root authority handoff\n',
        'examples/job.json': b'{"scope":"example"}\n',
        'src/INTEGRATION.md': b'integration authority\n',
        'artifacts/incidents/original.bin': bytes(range(256)),
        'tests/test_example.py': b'def test_one(): pass\n',
    }
    for name in GENERATED_REPORTS:
        files[name] = b'generated report, deliberately excluded\n'
    for name, data in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    git(root, '-c', 'core.autocrlf=false', 'add', '.')
    git(root, 'add', '-f', 'artifacts/incidents/original.bin')
    git(
        root,
        '-c',
        'user.name=SnapshotTest',
        '-c',
        'user.email=snapshot@example.invalid',
        'commit',
        '-qm',
        'source',
    )
    for name in ['private/secret.json', 'artifacts/private.key', '.venv/secret.json']:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b'PRIVATE DO NOT COPY')
    (root / 'new-untracked.dat').write_bytes(b'nonignored new source\x00')
    # Working bytes, deliberately distinct from the commit. No Git fake/reset.
    (root / 'src/pkg/module.py').write_bytes(b'VALUE = 2\r\n')
    return root


def test_snapshot_exact_manifest_inventory_and_bytes_including_five_previously_omitted_classes(
    repo, tmp_path
):
    manifest = source_manifest(repo)
    snapshot = tmp_path / 'fresh-artifacts' / 'snapshot'
    assert manifest['working_tree_dirty'] is True
    inventory = builder.write_source_snapshot(repo, snapshot, manifest)
    expected = {row['path'] for row in manifest['files']}
    actual = {p.relative_to(snapshot).as_posix() for p in snapshot.rglob('*') if p.is_file()}
    assert actual == expected | {'input-inventory.json', 'original-source-manifest.json'}
    assert {
        'EXECUTION_NOTES.md',
        'EXECUTION_HANDOFF.md',
        'examples/job.json',
        'src/INTEGRATION.md',
        'artifacts/incidents/original.bin',
    } <= expected
    for row in manifest['files']:
        source = (repo / row['path']).read_bytes()
        copied = (snapshot / row['path']).read_bytes()
        assert copied == source and len(copied) == row['size']
        assert hashlib.sha256(copied).hexdigest() == row['sha256'] == inventory[row['path']]
    assert (snapshot / 'src/pkg/module.py').read_bytes() == b'VALUE = 2\r\n'
    assert not (expected & GENERATED_REPORTS)
    assert not any('secret' in name or name == 'artifacts/private.key' for name in actual)
    assert json.loads((snapshot / 'original-source-manifest.json').read_text()) == manifest
    assert json.loads((snapshot / 'input-inventory.json').read_text()) == inventory
    assert not (snapshot / '.git').exists()
    from scripts.native_driver_support import snapshot_matches

    assert snapshot_matches(snapshot, repo)
    (snapshot / 'examples/job.json').write_bytes(b'tampered copy')
    assert not snapshot_matches(snapshot, repo)


def test_snapshot_refuses_stale_manifest_and_preserves_existing_destination(repo, tmp_path):
    manifest = source_manifest(repo)
    (repo / 'examples/job.json').write_bytes(b'changed')
    with pytest.raises(ValueError, match='RESEAL_REQUIRED'):
        builder.write_source_snapshot(repo, tmp_path / 'stale', manifest)
    assert not (tmp_path / 'stale').exists()


def test_snapshot_admission_pins_the_product_runtime_not_the_tooling(repo, tmp_path):
    """Tooling and documents may move on while the same sealed candidate stays admissible."""
    from scripts.native_driver_support import snapshot_matches

    manifest = source_manifest(repo)
    snapshot = tmp_path / 'snapshot'
    builder.write_source_snapshot(repo, snapshot, manifest)
    assert snapshot_matches(snapshot, repo)
    (repo / 'EXECUTION_NOTES.md').write_bytes(b'progress moved on\n')
    (repo / 'tests/test_example.py').write_bytes(b'def test_two(): pass\n')
    assert snapshot_matches(snapshot, repo)
    assert not snapshot_matches(snapshot, repo / 'missing-repo')
    (repo / 'src/pkg/module.py').write_bytes(b'VALUE = 3\r\n')
    assert not snapshot_matches(snapshot, repo)
    snapshot = tmp_path / 'existing'
    snapshot.mkdir()
    marker = snapshot / 'keep'
    marker.write_bytes(b'preserve')
    with pytest.raises(FileExistsError):
        builder.write_source_snapshot(repo, snapshot, source_manifest(repo))
    assert marker.read_bytes() == b'preserve'


def test_change_during_copy_refuses_publication(repo, tmp_path, monkeypatch):
    manifest = source_manifest(repo)
    snapshot = tmp_path / 'snapshot'
    original = builder.file_reference
    changed = False

    def changing(path, root):
        nonlocal changed
        row = original(path, root)
        if not changed:
            changed = True
            (repo / 'new-untracked.dat').write_bytes(b'changed during snapshot')
        return row

    monkeypatch.setattr(builder, 'file_reference', changing)
    with pytest.raises(ValueError, match='SOURCE_CHANGED_DURING_SNAPSHOT|RESEAL_REQUIRED'):
        builder.write_source_snapshot(repo, snapshot, manifest)
    assert not (snapshot / 'input-inventory.json').exists()


def test_forged_path_manifest_cannot_select_another_file(repo, tmp_path):
    manifest = source_manifest(repo)
    manifest['files'][0]['path'] = '../outside.key'
    manifest['content_sha256'] = content_digest(manifest['files'])
    with pytest.raises(ValueError, match='RESEAL_REQUIRED'):
        builder.write_source_snapshot(repo, tmp_path / 'snapshot', manifest)


def test_nonignored_source_symlink_still_refused(repo, tmp_path):
    target = tmp_path / 'outside'
    target.write_bytes(b'outside')
    try:
        (repo / 'source-link').symlink_to(target)
    except OSError as error:
        pytest.skip('OS symlink creation unavailable: ' + str(error))
    with pytest.raises(ValueError, match='SOURCE_LINK_REFUSED'):
        source_manifest(repo)

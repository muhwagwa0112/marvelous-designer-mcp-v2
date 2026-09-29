"""Load only the two hash-pinned recovery modules into an existing installed runtime.

No sys.path/PYTHONPATH changes, package replacement, SDK calls, or constructor side effects.
Import this file by absolute filename using the ORIGINAL installed interpreter (-I -B).
"""

import hashlib
import importlib
import importlib.util
import json
import sqlite3
import sys
from contextlib import contextmanager
from copy import copy
from pathlib import Path

MODULES = ('marvd_mcp.broker.checkpoint_authority', 'marvd_mcp.broker.fixture_recovery')


def load_extension(extension_root, *, manifest_sha256, installed_package_root):
    root = Path(extension_root).resolve(strict=True)
    raw = (root / 'extension_manifest.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != manifest_sha256:
        raise ValueError('HOST_EXTENSION_MANIFEST_HASH_MISMATCH')
    manifest = json.loads(raw)
    if tuple(row['module'] for row in manifest['modules']) != MODULES:
        raise ValueError('HOST_EXTENSION_MODULE_ALLOWLIST_MISMATCH')
    package = importlib.import_module('marvd_mcp')
    installed = Path(installed_package_root).resolve(strict=True)
    if Path(package.__file__).resolve().parent != installed:
        raise ValueError('ORIGINAL_INSTALLED_PACKAGE_REQUIRED')
    # Import dependencies from the original package before installing the additive helpers.
    native = importlib.import_module('marvd_mcp.native_runtime')
    broker = importlib.import_module('marvd_mcp.broker')
    identity = (package, native, native.NativeSession, native.NativeBridge)
    original_path = tuple(sys.path)
    prepared = []
    for row in manifest['modules']:
        path = (root / row['file']).resolve(strict=True)
        if path.parent != root or path.is_symlink():
            raise ValueError('HOST_EXTENSION_PATH_ESCAPE')
        code = path.read_bytes()
        if len(code) != row['size'] or hashlib.sha256(code).hexdigest() != row['sha256']:
            raise ValueError('HOST_EXTENSION_MODULE_HASH_MISMATCH')
        if row['module'] in sys.modules:
            raise ValueError('HOST_EXTENSION_ALREADY_LOADED_USE_EXISTING_HANDLE')
        prepared.append((row, path, compile(code, str(path), 'exec')))
    loaded = []
    try:
        for row, path, code in prepared:
            spec = importlib.util.spec_from_file_location(row['module'], path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[row['module']] = module
            loaded.append(row['module'])
            # Execute the same bytes that were hashed, not a second loader filesystem read.
            exec(code, module.__dict__)
            setattr(broker, row['module'].rsplit('.', 1)[1], module)
        if (
            tuple(sys.path) != original_path
            or sys.modules['marvd_mcp'] is not identity[0]
            or sys.modules['marvd_mcp.native_runtime'] is not identity[1]
            or native.NativeSession is not identity[2]
            or native.NativeBridge is not identity[3]
        ):
            raise ValueError('ORIGINAL_RUNTIME_IDENTITY_CHANGED')
        # Refuse any other marvd_mcp module originating outside the old package.
        for name, module in tuple(sys.modules.items()):
            path = getattr(module, '__file__', None)
            if (
                name.startswith('marvd_mcp.')
                and name not in MODULES
                and path
                and not Path(path).resolve().is_relative_to(installed)
            ):
                raise ValueError('NON_ORIGINAL_DEPENDENCY:' + name)
        return sys.modules[MODULES[-1]], {
            'manifest_sha256': manifest_sha256,
            'modules': manifest['modules'],
            'installed_package_root': str(installed),
            'interpreter': sys.executable,
            'native_runtime_path': native.__file__,
            'native_runtime_sha256': hashlib.sha256(Path(native.__file__).read_bytes()).hexdigest(),
            'loader_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        }
    except BaseException:
        for name in reversed(loaded):
            sys.modules.pop(name, None)
            attr = name.rsplit('.', 1)[1]
            if hasattr(broker, attr):
                delattr(broker, attr)
        raise


@contextmanager
def _readonly_connection(path):
    db = sqlite3.connect(
        Path(path).resolve(strict=True).as_uri() + '?mode=ro', uri=True, isolation_level=None
    )
    db.row_factory = sqlite3.Row
    try:
        db.execute('PRAGMA query_only=ON')
        yield db
    finally:
        db.close()


def prepare_readonly(
    module,
    *,
    session,
    client,
    ownership,
    original_job_id,
    checkpoint_request_id,
    cancellation_ref=None,
):
    """Read-only views use the ORIGINAL classes/secret; original objects are never patched.

    No NativeBridge/StateDatabase/JobStore constructors, bootstrap refresh, SDK or grant issuance.
    SQLite mode=ro reads current WAL; it does not use immutable=1 (which could hide live WAL).
    As with ordinary SQLite read-only access, existing WAL/SHM read locks may be coordinated.
    Admission is diagnostic only: execution must revalidate under its own InstanceGuard.
    """
    if module is not sys.modules.get(MODULES[-1]):
        raise ValueError('LOADED_EXTENSION_HANDLE_REQUIRED')
    from marvd_mcp.native_runtime import NativeSession

    if not isinstance(session, NativeSession) or session.bridge._database is None:
        raise ValueError('EXISTING_ORIGINAL_SESSION_DATABASE_REQUIRED')
    database = copy(session.bridge._database)
    database.connection = lambda: _readonly_connection(database.path)
    bridge = copy(session.bridge)
    bridge._database = database
    observed_session = copy(session)
    observed_session.bridge = bridge
    store = copy(ownership.store)
    store.connect = lambda: _readonly_connection(store.path)
    observed_ownership = copy(ownership)
    observed_ownership.store = store
    arguments = dict(
        session=observed_session,
        client=client,
        ownership=observed_ownership,
        original_job_id=original_job_id,
        checkpoint_request_id=checkpoint_request_id,
    )
    if cancellation_ref is not None:
        return module.prepare_raw_fixture_resume(**arguments, cancellation_ref=cancellation_ref)
    return module.prepare_raw_fixture_recovery(**arguments)

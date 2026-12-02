"""Select binding files without importing Qt; load bindings only inside the MD plugin.

The bundle owner copies the selected files beneath one dependency root. Qt DLLs,
plugins and a second QApplication are deliberately absent from this integration.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

QT_VERSION = '6.10.3'
QT_FILE_VERSION = '6.10.3.0'
QT_REQUIREMENTS = ('PySide6-Essentials==6.10.3', 'shiboken6==6.10.3')
HOST_QT_DLLS = ('Qt6Core.dll', 'Qt6Gui.dll', 'Qt6Widgets.dll')
MSVC_DLLS = ('msvcp140.dll', 'msvcp140_2.dll', 'vcruntime140.dll', 'vcruntime140_1.dll')
PACKAGE_FILES = {
    'PySide6': (
        '__init__.py',
        '_config.py',
        '_git_pyside_version.py',
        'QtCore.pyd',
        'QtGui.pyd',
        'QtWidgets.pyd',
        'pyside6.abi3.dll',
        'support/__init__.py',
        'support/deprecated.py',
    ),
    'shiboken6': (
        '__init__.py',
        '_config.py',
        '_git_shiboken_module_version.py',
        'Shiboken.pyd',
        'shiboken6.abi3.dll',
    ),
}
# Exact aliases published by the 6.10.3 embedded signature loader. Their
# __file__ values are ZIP member names, not paths relative to the MD executable.
_EMBEDDED_SUPPORT_FILES = {
    'PySide6.support.feature': 'shibokensupport/feature.py',
    'PySide6.support.signature': 'shibokensupport/signature/__init__.py',
    'PySide6.support.signature.lib': 'shibokensupport/signature/lib/__init__.py',
    **{
        'PySide6.support.signature.' + name: 'shibokensupport/signature/' + name + '.py'
        for name in ('mapping', 'errorhandler', 'layout', 'parser', 'importhandler')
    },
    **{
        'PySide6.support.signature.lib.' + name: 'shibokensupport/signature/lib/' + name + '.py'
        for name in ('enum_sig', 'pyi_generator', 'tool')
    },
}
_LOADED_BINDINGS = {}


class QtDependencyError(RuntimeError):
    def __init__(self, reason_code):
        self.reason_code = reason_code
        super().__init__(reason_code)


def qt_dependency_requirements():
    """Code-owned requirements for packaging; this function never imports bindings."""
    return {
        'requirements': list(QT_REQUIREMENTS),
        'wheel_tag': 'cp39-abi3-win_amd64',
        'host_python': 'CPython 3.11 x64',
        'host_qt_version': QT_FILE_VERSION,
        'host_qt_dlls': list(HOST_QT_DLLS),
        'msvc_dlls': list(MSVC_DLLS),
        'python_stable_abi_dll': 'python3.dll',
        'python_stable_abi_target': 'python311.dll',
        'exclude': ['Qt6*.dll', 'plugins/', 'qml/', 'openssl/'],
        'dependency_root': 'extracted binding-only files; not the entire wheel directory',
        'load_scope': 'MD plugin process and existing QApplication only',
        'stdlib_imports': [
            'zipfile',
            'base64',
            'marshal',
            'io',
            'contextlib',
            'textwrap',
            'traceback',
            'types',
            'struct',
            're',
            'tempfile',
            'keyword',
            'functools',
            'typing',
            'ctypes',
            'zlib',
            'ast',
            'inspect',
            'enum',
            'pathlib',
            'datetime',
            'fractions',
        ],
    }


def _package_version(path):
    # Parse the wheel's literal version without executing its package initializer.
    import ast

    for node in ast.parse(path.read_text(encoding='utf-8')).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == '__version__' for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise QtDependencyError('QT_DEPENDENCY_VERSION_MISSING:' + str(path))


def _require_package_files(root):
    for package, names in PACKAGE_FILES.items():
        for name in names:
            path = root / package / name
            if not path.is_file() or not path.resolve().is_relative_to(root):
                raise QtDependencyError('QT_DEPENDENCY_FILE_MISSING:' + package + '/' + name)
        if _package_version(root / package / '__init__.py') != QT_VERSION:
            raise QtDependencyError('QT_DEPENDENCY_VERSION_MISMATCH:' + package)


def select_qt_dependency_files(site_packages, *, python_stable_abi_dll=None):
    """Return bundle-relative paths -> source files, without loading any DLL.

    Optional python_stable_abi_dll is the parent's selected CPython 3.11 ABI shim.
    All Windows Qt DLLs and Qt plugins stay with the MD installation. Package
    metadata/licenses are retained alongside the selected unmodified wheel files.
    """
    root = Path(site_packages).resolve(strict=True)
    _require_package_files(root)
    selected = {}
    for package, names in PACKAGE_FILES.items():
        for name in names + MSVC_DLLS:
            path = root / package / name
            if not path.is_file() or not path.resolve().is_relative_to(root):
                raise QtDependencyError('QT_DEPENDENCY_FILE_MISSING:' + package + '/' + name)
            selected[package + '/' + name] = path
    for distribution in ('pyside6_essentials', 'shiboken6'):
        metadata = root / (distribution + '-' + QT_VERSION + '.dist-info')
        for name in ('METADATA', 'WHEEL'):
            path = metadata / name
            if not path.is_file():
                raise QtDependencyError('QT_DEPENDENCY_METADATA_MISSING:' + str(path))
            selected[path.relative_to(root).as_posix()] = path
        for path in sorted((metadata / 'licenses').rglob('*')):
            if path.is_file() and path.resolve().is_relative_to(root):
                selected[path.relative_to(root).as_posix()] = path
    if python_stable_abi_dll is not None:
        path = Path(python_stable_abi_dll).resolve(strict=True)
        from .shared.bootstrap import executable_version_resource

        version = executable_version_resource(path)
        if path.name.lower() != 'python3.dll' or not (version or '').startswith('3.11.'):
            raise QtDependencyError('QT_PYTHON_STABLE_ABI_DLL_MISMATCH')
        selected['python3.dll'] = path
    return selected


def _windows_host(host_executable):
    # Load Windows system APIs, never Qt, before establishing the process boundary.
    if os.name != 'nt' or sys.implementation.name != 'cpython':
        raise QtDependencyError('QT_MD_WINDOWS_PROCESS_REQUIRED')
    if sys.version_info[:2] != (3, 11) or sys.maxsize != 2**63 - 1:
        raise QtDependencyError('QT_MD_PYTHON_311_X64_REQUIRED')
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel.GetModuleHandleW.restype = wintypes.HMODULE
    kernel.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
    kernel.GetModuleFileNameW.restype = wintypes.DWORD

    def module_path(name):
        handle = None if name is None else kernel.GetModuleHandleW(name)
        if name is not None and not handle:
            raise QtDependencyError('QT_HOST_DLL_NOT_LOADED:' + name)
        buffer = ctypes.create_unicode_buffer(32768)
        length = kernel.GetModuleFileNameW(handle, buffer, len(buffer))
        if not 0 < length < len(buffer):
            raise QtDependencyError('QT_HOST_MODULE_PATH_UNAVAILABLE')
        return Path(buffer.value).resolve(strict=True)

    actual = module_path(None)
    if actual.name.lower() != 'marvelousdesigner_personal.exe':
        raise QtDependencyError('QT_MD_PLUGIN_PROCESS_REQUIRED')
    if host_executable is not None and actual != Path(host_executable).resolve(strict=True):
        raise QtDependencyError('QT_MD_EXECUTABLE_MISMATCH')
    from .shared.bootstrap import executable_version_resource

    paths = {name: module_path(name) for name in HOST_QT_DLLS}
    for name, path in paths.items():
        if not path.is_relative_to(actual.parent):
            raise QtDependencyError('QT_HOST_DLL_LOCATION_MISMATCH:' + name)
        if executable_version_resource(path) != QT_FILE_VERSION:
            raise QtDependencyError('QT_HOST_DLL_VERSION_MISMATCH:' + name)
    module_path('python311.dll')
    return actual, paths, kernel, module_path


class LoadedQtBinding:
    """Plugin-owned lifetime for binding modules and DLL directory handles."""

    def __init__(self, root, executable, qt_paths, handles):
        self.root = root
        self.executable = executable
        self.qt_paths = qt_paths
        self.dll_directory_handles = handles
        self.qt_core = None
        self.qt_gui = None
        self.qt_widgets = None
        self.shiboken = None
        self.python_stable_abi_handle = None


def _verified_qt_files(root):
    from .shared.bootstrap import MAX_BOOTSTRAP_BYTES, verify_bundle
    from .shared.codec import digest, loads
    from .shared.windows_paths import local_io_root

    bundle = root.parent.parent
    if root != bundle / 'dependencies' / 'qt' or (
        len(bundle.name) != 67
        or not bundle.name.startswith('v3-')
        or any(char not in '0123456789abcdef' for char in bundle.name[3:])
    ):
        raise QtDependencyError('QT_BINDING_REUSE_IMMUTABLE_BUNDLE_REQUIRED')
    with (bundle / 'manifest.json').open('rb') as stream:
        raw = stream.read(MAX_BOOTSTRAP_BYTES + 1)
    if len(raw) > MAX_BOOTSTRAP_BYTES:
        raise QtDependencyError('QT_BINDING_REUSE_MANIFEST_TOO_LARGE')
    # Bundle revisions have different code hashes. Authenticate each complete
    # bundle against its own canonical manifest, then compare selected Qt bytes.
    manifest = verify_bundle(bundle, digest(loads(raw)))
    prefix = 'dependencies/qt/'
    files = {
        name[len(prefix) :]: expected
        for name, expected in manifest['files'].items()
        if name.startswith(prefix)
    }
    required = {
        package + '/' + name
        for package, names in PACKAGE_FILES.items()
        for name in names + MSVC_DLLS
    }
    io_root = local_io_root(root)
    if not required.issubset(files) or any(
        not (io_root / name).resolve(strict=True).is_relative_to(io_root) for name in files
    ):
        raise QtDependencyError('QT_BINDING_REUSE_MANIFEST_FILES_MISMATCH')
    return files


def _require_embedded_support_module(name, module, root, selected, dll_paths, trusted_loaders):
    import base64
    import io
    import types
    import zipfile

    from .shared.bootstrap import file_digest

    def reject():
        raise QtDependencyError('QT_BINDING_EMBEDDED_MODULE_ORIGIN_MISMATCH:' + name)

    filename = _EMBEDDED_SUPPORT_FILES[name]
    original_name = (
        filename[:-12] if filename.endswith('/__init__.py') else filename[:-3]
    ).replace('/', '.')
    spec = getattr(module, '__spec__', None)
    loader = getattr(module, '__loader__', None)
    bootstrap = sys.modules.get('signature_bootstrap')
    if (
        getattr(module, '__file__', None) != filename
        or getattr(module, '__name__', None) != original_name
        or sys.modules.get(original_name) is not module
        or getattr(spec, 'name', None) != name
        or getattr(spec, 'loader', None) is not loader
        or getattr(spec, 'origin', None) is not None
        or getattr(spec, 'has_location', True)
        or getattr(module, '__path__', ())
        or bootstrap is None
        or type(loader) is not getattr(bootstrap, 'EmbeddableZipImporter', None)
    ):
        reject()
    if loader not in trusted_loaders:
        native_path = root / 'shiboken6' / 'Shiboken.pyd'
        dll_path = root / 'shiboken6' / 'shiboken6.abi3.dll'
        native = sys.modules.get('shiboken6.Shiboken')
        if (
            getattr(native, '__file__', None) is None
            or Path(native.__file__).resolve(strict=True) != native_path
            or dll_paths.get('shiboken6/shiboken6.abi3.dll') != dll_path
            or file_digest(native_path) != selected['shiboken6/Shiboken.pyd']
            or file_digest(dll_path) != selected['shiboken6/shiboken6.abi3.dll']
        ):
            reject()
        raw = dll_path.read_bytes()
        # Compile, but never execute, the bootstrap source embedded in the
        # manifest-verified native library to authenticate the actual loader code.
        sources = [
            part
            for part in raw.split(b'\0')
            if part.startswith(b'# Copyright') and b'class EmbeddableZipImporter:' in part
        ]
        if len(sources) != 1:
            reject()
        code = compile(sources[0], 'signature_bootstrap.py', 'exec', dont_inherit=True)
        classes = [
            part
            for part in code.co_consts
            if isinstance(part, types.CodeType) and part.co_name == 'EmbeddableZipImporter'
        ]
        if len(classes) != 1:
            reject()
        for expected in classes[0].co_consts:
            if isinstance(expected, types.CodeType):
                function = vars(type(loader)).get(expected.co_name)
                if (
                    not isinstance(function, types.FunctionType)
                    or function.__code__ != expected
                    or function.__globals__ is not vars(bootstrap)
                ):
                    reject()
        # Native bootstrap provides these exact NUL-terminated base64 strings.
        # Anchor the loader's in-memory archive to them rather than trusting
        # an arbitrary ZIP or a class with only a plausible name/filename.
        sequence = vars(bootstrap).get('zipstring_sequence')
        if not isinstance(sequence, (list, tuple)) or not sequence:
            reject()
        position = 0
        for text in sequence:
            if not isinstance(text, str):
                reject()
            chunk = b'\0' + text.encode('ascii') + b'\0'
            offset = raw.find(chunk, position)
            if offset < 0:
                reject()
            position = offset + len(chunk) - 1
        archive = getattr(loader, 'zfile', None)
        if (
            type(archive) is not zipfile.ZipFile
            or type(archive.fp) is not io.BytesIO
            or archive.fp.getvalue() != base64.b64decode(''.join(sequence))
        ):
            reject()
        trusted_loaders.add(loader)
    if getattr(loader, '_mod2path', {}).get(original_name) != filename:
        reject()


def _existing_binding_root(root, kernel, module_path):
    from .shared.bootstrap import file_digest

    roots = set()
    for package in PACKAGE_FILES:
        existing = sys.modules.get(package)
        if existing is None:
            continue
        path = getattr(existing, '__file__', None)
        if path is None or getattr(existing, '__version__', None) != QT_VERSION:
            raise QtDependencyError('QT_BINDING_ALREADY_LOADED_FROM_OTHER_ROOT:' + package)
        path = Path(path).resolve(strict=True)
        if path.name != '__init__.py' or path.parent.name != package:
            raise QtDependencyError('QT_BINDING_ALREADY_LOADED_FROM_OTHER_ROOT:' + package)
        roots.add(path.parent.parent)
    dll_paths = {}
    for package, name in (('PySide6', 'pyside6.abi3.dll'), ('shiboken6', 'shiboken6.abi3.dll')):
        if kernel.GetModuleHandleW(name):
            path = module_path(name)
            if path != path.parent.parent / package / name:
                raise QtDependencyError('QT_BINDING_DLL_ALREADY_LOADED_FROM_OTHER_ROOT:' + name)
            roots.add(path.parent.parent)
            dll_paths[package + '/' + name] = path
    if len(roots) > 1:
        raise QtDependencyError('QT_BINDING_LOADED_ROOTS_MISMATCH')
    existing_root = next(iter(roots), root)
    selected = None
    if existing_root != root:
        # The caller's verified bundle store is the trust boundary. A matching
        # wheel installed elsewhere is never an eligible reuse source.
        if existing_root.parent.parent.parent != root.parent.parent.parent:
            raise QtDependencyError('QT_BINDING_REUSE_BUNDLE_STORE_MISMATCH')
        selected = _verified_qt_files(root)
        if _verified_qt_files(existing_root) != selected:
            raise QtDependencyError('QT_BINDING_REUSE_DEPENDENCY_DIGEST_MISMATCH')
        _require_package_files(existing_root)
        for name, path in dll_paths.items():
            if file_digest(path) != selected[name]:
                raise QtDependencyError('QT_BINDING_REUSE_DLL_DIGEST_MISMATCH:' + name)
    if selected is None and any(name in sys.modules for name in _EMBEDDED_SUPPORT_FILES):
        selected = _verified_qt_files(existing_root)
    trusted_loaders = set()
    for name, module in tuple(sys.modules.items()):
        if name.split('.', 1)[0] not in PACKAGE_FILES or module is None:
            continue
        path = getattr(module, '__file__', None)
        if name in _EMBEDDED_SUPPORT_FILES and path == _EMBEDDED_SUPPORT_FILES[name]:
            _require_embedded_support_module(
                name, module, existing_root, selected, dll_paths, trusted_loaders
            )
            continue
        if path is not None:
            path = Path(path).resolve(strict=True)
            if not path.is_relative_to(existing_root):
                raise QtDependencyError('QT_BINDING_MODULE_LOCATION_MISMATCH:' + name)
            relative = path.relative_to(existing_root).as_posix()
            if selected is not None and (
                relative not in selected or file_digest(path) != selected[relative]
            ):
                raise QtDependencyError('QT_BINDING_REUSE_MODULE_DIGEST_MISMATCH:' + name)
        if any(
            not Path(path).resolve(strict=True).is_relative_to(existing_root)
            for path in getattr(module, '__path__', ())
        ):
            raise QtDependencyError('QT_BINDING_MODULE_LOCATION_MISMATCH:' + name)
    return existing_root


def load_qt_binding(dependency_root, *, host_executable=None):
    """Attach exact binding versions to already-loaded MD Qt, on its main thread.

    The caller supplies a manifest-verified dependency root, never a request field.
    Keep the returned binding alive for the entire resident plugin lifetime.
    """
    import threading

    if threading.current_thread() is not threading.main_thread():
        raise QtDependencyError('QT_MD_MAIN_THREAD_REQUIRED')
    executable, qt_paths, kernel, module_path = _windows_host(host_executable)
    root = Path(dependency_root).resolve(strict=True)
    key = (os.getpid(), root, executable)
    if key in _LOADED_BINDINGS:
        return _LOADED_BINDINGS[key]
    _require_package_files(root)
    if any((root / 'PySide6').glob('Qt6*.dll')) or any(
        (root / 'PySide6' / name).exists() for name in ('plugins', 'qml', 'openssl')
    ):
        raise QtDependencyError('QT_BINDING_ONLY_DEPENDENCY_ROOT_REQUIRED')
    requested_root = root
    root = _existing_binding_root(root, kernel, module_path)
    if root != requested_root and (
        any((root / 'PySide6').glob('Qt6*.dll'))
        or any((root / 'PySide6' / name).exists() for name in ('plugins', 'qml', 'openssl'))
    ):
        raise QtDependencyError('QT_BINDING_ONLY_DEPENDENCY_ROOT_REQUIRED')
    from .shared.bootstrap import executable_version_resource

    stable_abi_path = None
    if kernel.GetModuleHandleW('python3.dll'):
        if not (executable_version_resource(module_path('python3.dll')) or '').startswith('3.11.'):
            raise QtDependencyError('QT_LOADED_PYTHON_STABLE_ABI_DLL_MISMATCH')
    else:
        shims = [root / 'python3.dll', executable.parent / 'python3.dll']
        stable_abi_path = next(
            (
                path
                for path in shims
                if path.is_file() and (executable_version_resource(path) or '').startswith('3.11.')
            ),
            None,
        )
        if stable_abi_path is None:
            raise QtDependencyError('QT_PYTHON_STABLE_ABI_DLL_REQUIRED:python3.dll')
    directories = dict.fromkeys(
        [root, root / 'PySide6', root / 'shiboken6', executable.parent]
        + [path.parent for path in qt_paths.values()]
    )
    handles = [os.add_dll_directory(str(path)) for path in directories]
    binding = LoadedQtBinding(root, executable, qt_paths, handles)
    # Preserve handles even if an import fails after partially loading native modules.
    _LOADED_BINDINGS[key] = binding
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    original_path = os.environ.get('PATH')
    try:
        import importlib

        if stable_abi_path is not None:
            import ctypes

            # Resolve the chosen ABI shim by full path before any .pyd can search
            # for another python3.dll in the host or binding directories.
            binding.python_stable_abi_handle = ctypes.WinDLL(str(stable_abi_path), winmode=0x1100)
        shiboken_package = importlib.import_module('shiboken6')
        pyside_package = importlib.import_module('PySide6')
        if shiboken_package.__version__ != QT_VERSION or pyside_package.__version__ != QT_VERSION:
            raise QtDependencyError('QT_BINDING_IMPORTED_VERSION_MISMATCH')
        binding.shiboken = importlib.import_module('shiboken6.Shiboken')
        binding.qt_core = importlib.import_module('PySide6.QtCore')
        binding.qt_gui = importlib.import_module('PySide6.QtGui')
        binding.qt_widgets = importlib.import_module('PySide6.QtWidgets')
        if binding.qt_core.qVersion() != QT_VERSION:
            raise QtDependencyError('QT_IMPORTED_RUNTIME_VERSION_MISMATCH')
        if {name: module_path(name) for name in HOST_QT_DLLS} != qt_paths:
            raise QtDependencyError('QT_HOST_DLL_CHANGED_DURING_IMPORT')
    except Exception:
        _LOADED_BINDINGS.pop(key, None)
        # DLLs cannot safely be unloaded here. Retain handles for a later clean retry.
        _FAILED_IMPORT_HANDLES.extend(handles)
        raise
    finally:
        if original_path is None:
            os.environ.pop('PATH', None)
        else:
            os.environ['PATH'] = original_path
    return binding


_FAILED_IMPORT_HANDLES = []

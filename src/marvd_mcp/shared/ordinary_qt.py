"""Installation-owned Qt binding declaration for the ordinary resident plugin."""
from pathlib import Path
import hashlib
import importlib
import importlib.util
import re
import sys

from .bootstrap import verify_bundle
from .codec import digest, loads, verify

CONTRACT = "ordinary_qt_binding_install_v1"
FILENAME = "ordinary-qt-binding.json"


def _loader(expected_sha256):
    package = Path(__file__).resolve().parent.parent
    source = package / "qt_dependencies.py"
    if hashlib.sha256(source.read_bytes()).hexdigest() != expected_sha256:
        raise ValueError("ORDINARY_QT_LOADER_SOURCE_CHANGED")
    name = "_marvd_ordinary_qt_" + digest({"root": str(package), "source": expected_sha256})[:16]
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, package / "__init__.py",
                                                      submodule_search_locations=[str(package)])
        if spec is None or spec.loader is None:
            raise ImportError("ORDINARY_QT_LOADER_PACKAGE_UNAVAILABLE")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            sys.modules.pop(name, None)
            raise
    module = importlib.import_module(name + ".qt_dependencies")
    if (Path(module.__file__).resolve() != source
            or hashlib.sha256(source.read_bytes()).hexdigest() != expected_sha256):
        raise ValueError("ORDINARY_QT_LOADER_SOURCE_CHANGED")
    return module


def verify_declaration(value, *, runtime_root):
    """Check exact immutable manifest and binding-only files without loading Qt."""
    if (type(value) is not dict or set(value) != {"contract", "runtime_root", "bundle_root",
            "bundle_id", "loader_sha256", "signature"}
            or value.get("contract") != CONTRACT
            or value.get("runtime_root") != str(Path(runtime_root).resolve())):
        raise ValueError("ORDINARY_QT_INSTALL_DECLARATION_INVALID")
    bundle = Path(value["bundle_root"]).resolve(strict=True)
    if str(bundle) != value["bundle_root"] or re.fullmatch(r"v3-[0-9a-f]{64}", bundle.name) is None:
        raise ValueError("ORDINARY_QT_IMMUTABLE_BUNDLE_REQUIRED")
    manifest = verify_bundle(bundle, value["bundle_id"])
    loader = _loader(value["loader_sha256"])
    dependency = bundle / "dependencies" / "qt"
    required = {"dependencies/qt/" + package + "/" + name
                for package, names in loader.PACKAGE_FILES.items()
                for name in names + loader.MSVC_DLLS}
    if not required <= set(manifest["files"]):
        raise ValueError("ORDINARY_QT_MANIFEST_BINDING_FILES_REQUIRED")
    loader._require_package_files(dependency)
    if any((dependency / "PySide6").glob("Qt6*.dll")) or any(
            (dependency / "PySide6" / name).exists() for name in ("plugins", "qml", "openssl")):
        raise ValueError("ORDINARY_QT_BINDING_ONLY_DEPENDENCY_REQUIRED")
    return loader, dependency


def load_installed_binding(runtime_root):
    """Load only the signed installation's exact dependency, on MD's GUI thread."""
    root = Path(runtime_root).resolve()
    value = loads((root / FILENAME).read_bytes())
    secret = (root / "secret.bin").read_bytes()
    if len(secret) < 32 or not verify(value, secret):
        raise ValueError("ORDINARY_QT_INSTALL_SIGNATURE_INVALID")
    loader, dependency = verify_declaration(value, runtime_root=root)
    # This existing loader checks actual MD executable, Python ABI, loaded host
    # DLL origins/versions, imported qVersion and already-loaded module origins.
    binding = loader.load_qt_binding(dependency, host_executable=sys.executable)
    return binding, {"contract": CONTRACT, "bundle_id": value["bundle_id"],
                     "loader_sha256": value["loader_sha256"],
                     "qt_version": loader.QT_VERSION,
                     "dependency_root": str(binding.root)}

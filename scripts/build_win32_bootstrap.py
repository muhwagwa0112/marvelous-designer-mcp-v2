"""Build the installer-bound MD Python 3.11 x64 hook product. No activation/checks."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from marvd_mcp.bundle import _wrapper_source
from marvd_mcp.native_bootstrap import _private_directory, _sid
from marvd_mcp.shared.bootstrap import file_digest, verify_bundle, verify_registered_wrapper
from marvd_mcp.shared.codec import canonical_bytes, digest
from marvd_mcp.shared.config_codec import compute_config_digest, load_bridge_config

VS = Path(r"C:\Program Files\Microsoft Visual Studio\18\Community")
MSVC = VS / "VC/Tools/MSVC/14.50.35717"


def build_native_bootstrap(*, wrapper_path: Path, sidecar_path: Path,
    registration_path: Path, executable_path: Path, output_root: Path,
    qt_sdk_path: Path | None = None, owned_recovery_process: dict | None = None) -> Path:
    """Installer-only binding of an exact registered generated wrapper, never code input."""
    import win32security
    wrapper, sidecar, registration, executable = (
        Path(path).resolve(strict=True) for path in
        (wrapper_path, sidecar_path, registration_path, executable_path))
    if wrapper.name != "dispatch_v3.py" or executable.name.lower() != "marvelousdesigner_personal.exe":
        raise ValueError("INSTALLER_GENERATED_WRAPPER_AND_MD_PERSONAL_REQUIRED")
    config = load_bridge_config(sidecar)
    bundle_id = config["plugin_bundle_sha256"]
    verify_bundle(wrapper.parent, bundle_id)
    verify_registered_wrapper(registration, wrapper, file_digest(wrapper))
    if wrapper.read_bytes() != _wrapper_source(sidecar, bundle_id):
        raise ValueError("APPROVED_GENERATED_WRAPPER_REQUIRED")
    source = REPO / "plugin/win32_bootstrap.cpp"
    python = executable.parent / "python311.dll"
    binding = {
        "wrapper_path": str(wrapper), "wrapper_sha256": file_digest(wrapper),
        "sidecar_path": str(sidecar), "sidecar_sha256": file_digest(sidecar),
        "manifest_path": str(wrapper.parent / "manifest.json"),
        "manifest_sha256": file_digest(wrapper.parent / "manifest.json"),
        "bundle_id": bundle_id, "config_sha256": compute_config_digest(config),
        "executable_path": str(executable), "executable_sha256": file_digest(executable),
        "python_dll_path": str(python), "python_dll_sha256": file_digest(python),
        "registration_path": str(registration),
        "owner_sid": win32security.ConvertSidToStringSid(_sid()),
        "source_sha256": file_digest(source),
    }
    if qt_sdk_path is not None:
        from marvd_mcp.shared.bootstrap import executable_version_resource

        qt_sdk_path = Path(qt_sdk_path).resolve(strict=True)
        for name in ('Core', 'Gui', 'Widgets'):
            if not (qt_sdk_path / 'lib' / ('Qt6' + name + '.lib')).is_file():
                raise ValueError('QT_SDK_IMPORT_LIBRARY_MISSING:' + name)
            sdk_dll = qt_sdk_path / 'bin' / ('Qt6' + name + '.dll')
            host_dll = executable.parent / ('Qt6' + name + '.dll')
            if (executable_version_resource(sdk_dll) != '6.10.3.0'
                    or executable_version_resource(host_dll) != '6.10.3.0'):
                raise ValueError('QT_SDK_HOST_VERSION_MISMATCH:' + name)
            binding['qt_' + name.lower() + '_path'] = str(host_dll)
            binding['qt_' + name.lower() + '_sha256'] = file_digest(host_dll)
        binding['qt_startup'] = True
    if owned_recovery_process is not None:
        from marvd_mcp.shared.bootstrap import observe_process_identity
        from marvd_mcp.shared.pump_protocol import process_start_time

        if (qt_sdk_path is None or type(owned_recovery_process) is not dict
                or set(owned_recovery_process) != {'pid', 'created_filetime'}
                or type(owned_recovery_process['pid']) is not int
                or type(owned_recovery_process['created_filetime']) is not int):
            raise ValueError('OWNED_RECOVERY_PROCESS_SCOPE_REQUIRED')
        identity = observe_process_identity(owned_recovery_process['pid'])
        if (identity['executable_identity'] != binding['executable_sha256']
                or process_start_time(identity['pid']) != owned_recovery_process['created_filetime']):
            raise ValueError('OWNED_RECOVERY_PROCESS_CHANGED')
        binding['owned_recovery_process'] = dict(owned_recovery_process)
    binding_id = digest(binding)
    output_root = Path(output_root).resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    product = output_root / (binding_id[:16] + "-" + uuid.uuid4().hex[:8])
    _private_directory(product)
    constants = {
        "MD_PATH": (binding["executable_path"], True), "MD_HASH": (binding["executable_sha256"], False),
        "PYTHON_PATH": (binding["python_dll_path"], True), "PYTHON_HASH": (binding["python_dll_sha256"], False),
        "WRAPPER_PATH": (str(wrapper), True), "WRAPPER_UTF8": (str(wrapper), False),
        "WRAPPER_JSON": (json.dumps(str(wrapper), ensure_ascii=False), False),
        "WRAPPER_HASH": (binding["wrapper_sha256"], False),
        "MANIFEST_PATH": (binding["manifest_path"], True), "MANIFEST_HASH": (binding["manifest_sha256"], False),
        "SIDECAR_PATH": (str(sidecar), True), "SIDECAR_HASH": (binding["sidecar_sha256"], False),
        "SECRET_PATH": (config["secret_ref"][5:], True), "BUNDLE_ID": (bundle_id, False),
        "CONFIG_HASH": (binding["config_sha256"], False), "OWNER_SID": (binding["owner_sid"], True),
        "BINDING_ID": (binding_id, False), "BINDING_WIDE": (binding_id, True),
    }
    if qt_sdk_path is not None:
        from marvd_mcp.bundle import PLUGIN_TITLE

        constants['PLUGIN_TITLE'] = (PLUGIN_TITLE, True)
        for name in ('Core', 'Gui', 'Widgets'):
            constants['QT_' + name.upper() + '_PATH'] = (binding['qt_' + name.lower() + '_path'], True)
            constants['QT_' + name.upper() + '_HASH'] = (binding['qt_' + name.lower() + '_sha256'], False)
    header = "#pragma once\n" + "\n".join(
        f"constexpr {'wchar_t' if wide else 'char'} {name}[] = " +
        ("L" if wide else "") + json.dumps(value, ensure_ascii=False) + ";"
        for name, (value, wide) in constants.items()) + "\n"
    if owned_recovery_process is not None:
        header += (f"constexpr DWORD OWNED_RECOVERY_PID = {owned_recovery_process['pid']};\n"
                   f"constexpr std::uint64_t OWNED_RECOVERY_CREATED = {owned_recovery_process['created_filetime']}ULL;\n")
    (product / "bootstrap_binding.h").write_text(header, encoding="utf-8")
    env = dict(os.environ)
    sdk = Path(r"C:\Program Files (x86)\Windows Kits\10")
    sdk_version = "10.0.26100.0"
    env["PATH"] = str(MSVC / "bin/Hostx64/x64") + os.pathsep + env.get("PATH", "")
    env["INCLUDE"] = os.pathsep.join(str(path) for path in [MSVC / "include",
        *[sdk / "Include" / sdk_version / name for name in ("ucrt", "shared", "um")]])
    env["LIB"] = os.pathsep.join(str(path) for path in [MSVC / "lib/x64",
        *[sdk / "Lib" / sdk_version / name / "x64" for name in ("ucrt", "um")]])
    dll = product / "marvd_win32_bootstrap.dll"
    qt_compile, qt_link = [], []
    if qt_sdk_path is not None:
        # Qt's optional version DATA import cannot be delayed. Runtime SDK
        # versions and the actual loaded host DLL bytes are pinned above/in C++.
        qt_compile = ['/DMARVD_WITH_QT_STARTUP', '/DQT_NO_VERSION_TAGGING',
                      '/Zc:__cplusplus', '/permissive-', '/I' + str(qt_sdk_path / 'include'),
                      *['/I' + str(qt_sdk_path / 'include' / ('Qt' + name))
                        for name in ('Core', 'Gui', 'Widgets')]]
        qt_link = ['/LIBPATH:' + str(qt_sdk_path / 'lib'), 'delayimp.lib',
                   *['Qt6' + name + '.lib' for name in ('Core', 'Gui', 'Widgets')],
                   *['/DELAYLOAD:Qt6' + name + '.dll' for name in ('Core', 'Gui', 'Widgets')]]
    if owned_recovery_process is not None:
        qt_compile.append('/DMARVD_OWNED_RECOVERY')
    built = subprocess.run([str(MSVC / "bin/Hostx64/x64/cl.exe"), "/nologo", "/LD", "/std:c++17",
        "/EHsc", "/O2", "/MD" if qt_sdk_path else "/MT", "/utf-8", "/DUNICODE", "/D_UNICODE", "/I" + str(product),
        *qt_compile,
        "/Fo" + str(product / "win32_bootstrap.obj"), str(source), "/link",
        "/OUT:" + str(dll), "/IMPLIB:" + str(product / "marvd_win32_bootstrap.lib"),
        "/MACHINE:X64", "/INCREMENTAL:NO", "bcrypt.lib", "advapi32.lib", "user32.lib", "kernel32.lib", *qt_link],
        cwd=product, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, errors='replace')
    if built.returncode:
        raise RuntimeError('NATIVE_BOOTSTRAP_BUILD_FAILED\n' + built.stdout[:6000])
    record = {"schema_version": 1, "binding_id": binding_id, "binding": binding,
        "dll_path": str(dll), "dll_sha256": file_digest(dll)}
    path = product / "native-bootstrap.json"
    with path.open("xb") as stream:
        stream.write(canonical_bytes(record))
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wrapper", type=Path, required=True)
    parser.add_argument("--sidecar", type=Path, required=True)
    parser.add_argument("--registration", type=Path,
        default=Path(r"C:\Users\Public\Documents\MarvelousDesigner\Plugins\pluginSettings.json"))
    parser.add_argument("--executable", type=Path,
        default=Path(r"C:\Program Files\Marvelous Designer Personal\MarvelousDesigner_Personal.exe"))
    parser.add_argument("--output", type=Path, default=REPO / "build/native-bootstrap")
    parser.add_argument('--qt-sdk', type=Path)
    args = parser.parse_args()
    path = build_native_bootstrap(wrapper_path=args.wrapper, sidecar_path=args.sidecar,
        registration_path=args.registration, executable_path=args.executable, output_root=args.output,
        qt_sdk_path=args.qt_sdk)
    print("Product DLL: " + str(path.parent / "marvd_win32_bootstrap.dll"))
    print("Installer binding: " + str(path))


if __name__ == "__main__":
    main()

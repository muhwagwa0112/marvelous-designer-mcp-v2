"""Build the installer-bound MD Python 3.11 x64 hook product. No activation/checks."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from marvd_mcp.bundle import _wrapper_source  # noqa: E402
from marvd_mcp.native_bootstrap import _private_directory, _sid  # noqa: E402
from marvd_mcp.shared.bootstrap import (  # noqa: E402
    bundle_title,
    file_digest,
    verify_bundle,
    verify_registered_wrapper,
)
from marvd_mcp.shared.codec import canonical_bytes, digest  # noqa: E402
from marvd_mcp.shared.config_codec import compute_config_digest, load_bridge_config  # noqa: E402


def _version(path: Path) -> tuple[int, ...]:
    return (
        tuple(int(part) for part in path.name.split('.'))
        if re.fullmatch(r'\d+(?:\.\d+)+', path.name)
        else ()
    )


def _msvc_tools(explicit: Path | None = None) -> Path:
    """Select an installed x64 MSVC v14 toolset; never install or activate VS."""
    override = explicit or os.environ.get('MARVD_MSVC_TOOLS') or os.environ.get('VCTOOLSINSTALLDIR')

    def usable(path: Path) -> bool:
        # Qt 6.10's MSVC 2022 SDK needs v143 or a newer binary-compatible v14 toolset.
        return (14, 30) <= _version(path) < (15,) and all(
            (path / name).is_file()
            for name in (
                'bin/Hostx64/x64/cl.exe',
                'bin/Hostx64/x64/link.exe',
                'include/vector',
                'lib/x64/libcmt.lib',
                'lib/x64/msvcrt.lib',
                'lib/x64/delayimp.lib',
            )
        )

    if override:
        selected = Path(override).resolve()
        if usable(selected):
            return selected
        raise ValueError(
            'MSVC_TOOLSET_INVALID: '
            + str(selected)
            + '; set --msvc-tools, MARVD_MSVC_TOOLS or VCToolsInstallDir to an installed '
            'VC/Tools/MSVC/14.3x-or-newer v14 directory with x64 C++ tools and libraries'
        )
    vswhere = shutil.which('vswhere') or str(
        Path(os.environ.get('PROGRAMFILES(X86)', r'C:\Program Files (x86)'))
        / 'Microsoft Visual Studio/Installer/vswhere.exe'
    )
    if not Path(vswhere).is_file():
        raise FileNotFoundError(
            'MSVC_DISCOVERY_UNAVAILABLE: install Visual Studio C++ Build Tools with '
            'vswhere, or supply --msvc-tools / MARVD_MSVC_TOOLS / VCToolsInstallDir'
        )
    discovered = subprocess.run(
        [
            vswhere,
            '-products',
            '*',
            '-requires',
            'Microsoft.VisualStudio.Component.VC.Tools.x86.x64',
            '-format',
            'json',
            '-utf8',
        ],
        capture_output=True,
        text=True,
        encoding='utf-8-sig',
    )
    if discovered.returncode:
        raise RuntimeError(
            'MSVC_DISCOVERY_FAILED: vswhere returned '
            + str(discovered.returncode)
            + ': '
            + discovered.stderr.strip()
        )
    try:
        installations = json.loads(discovered.stdout)
        candidates = [
            toolset
            for installation in installations
            for toolset in (Path(installation['installationPath']) / 'VC/Tools/MSVC').glob('*')
            if usable(toolset)
        ]
    except (ValueError, KeyError, TypeError) as error:
        raise RuntimeError('MSVC_DISCOVERY_FAILED: invalid vswhere installation data') from error
    if not candidates:
        raise FileNotFoundError(
            'MSVC_TOOLSET_MISSING: install MSVC v143 or newer v14 x64 C++ build tools, '
            'or select an existing toolset with --msvc-tools'
        )
    return max(candidates, key=lambda path: (_version(path), str(path))).resolve()


def _windows_sdk() -> tuple[Path, str]:
    sdk = Path(
        os.environ.get('WINDOWSSDKDIR')
        or str(
            Path(os.environ.get('PROGRAMFILES(X86)', r'C:\Program Files (x86)')) / 'Windows Kits/10'
        )
    ).resolve()
    version = os.environ.get('WINDOWSSDKVERSION', '').strip('\\/')
    candidates = (
        [sdk / 'Include' / version]
        if version
        else sorted((sdk / 'Include').glob('*'), key=_version, reverse=True)
    )
    for include in candidates:
        if _version(include) < (10, 0):
            continue
        if all(
            (include / name).is_file()
            for name in ('ucrt/stdio.h', 'shared/sdkddkver.h', 'um/Windows.h')
        ) and all(
            (sdk / 'Lib' / include.name / name).is_file()
            for name in (
                'ucrt/x64/ucrt.lib',
                'um/x64/kernel32.lib',
                'um/x64/user32.lib',
                'um/x64/advapi32.lib',
                'um/x64/bcrypt.lib',
            )
        ):
            return sdk, include.name
    raise FileNotFoundError(
        'WINDOWS_SDK_MISSING: install the Windows 10/11 SDK with x64 libraries, or set '
        'WindowsSdkDir and WindowsSDKVersion to a complete installed SDK (' + str(sdk) + ')'
    )


def build_native_bootstrap(
    *,
    wrapper_path: Path,
    sidecar_path: Path,
    registration_path: Path,
    executable_path: Path,
    output_root: Path,
    qt_sdk_path: Path | None = None,
    owned_recovery_process: dict | None = None,
    msvc_tools_path: Path | None = None,
) -> Path:
    """Installer-only binding of an exact registered generated wrapper, never code input."""
    import win32security

    wrapper, sidecar, registration, executable = (
        Path(path).resolve(strict=True)
        for path in (wrapper_path, sidecar_path, registration_path, executable_path)
    )
    if (
        wrapper.name != "dispatch_v3.py"
        or executable.name.lower() != "marvelousdesigner_personal.exe"
    ):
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
        "wrapper_path": str(wrapper),
        "wrapper_sha256": file_digest(wrapper),
        "sidecar_path": str(sidecar),
        "sidecar_sha256": file_digest(sidecar),
        "manifest_path": str(wrapper.parent / "manifest.json"),
        "manifest_sha256": file_digest(wrapper.parent / "manifest.json"),
        "bundle_id": bundle_id,
        "config_sha256": compute_config_digest(config),
        "executable_path": str(executable),
        "executable_sha256": file_digest(executable),
        "python_dll_path": str(python),
        "python_dll_sha256": file_digest(python),
        "registration_path": str(registration),
        "owner_sid": win32security.ConvertSidToStringSid(_sid()),
        "plugin_title": bundle_title(wrapper.parent),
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
            if (
                executable_version_resource(sdk_dll) != '6.10.3.0'
                or executable_version_resource(host_dll) != '6.10.3.0'
            ):
                raise ValueError('QT_SDK_HOST_VERSION_MISMATCH:' + name)
            binding['qt_' + name.lower() + '_path'] = str(host_dll)
            binding['qt_' + name.lower() + '_sha256'] = file_digest(host_dll)
        binding['qt_startup'] = True
    if owned_recovery_process is not None:
        from marvd_mcp.shared.bootstrap import observe_process_identity
        from marvd_mcp.shared.pump_protocol import process_start_time

        if (
            qt_sdk_path is None
            or type(owned_recovery_process) is not dict
            or set(owned_recovery_process) != {'pid', 'created_filetime'}
            or type(owned_recovery_process['pid']) is not int
            or type(owned_recovery_process['created_filetime']) is not int
        ):
            raise ValueError('OWNED_RECOVERY_PROCESS_SCOPE_REQUIRED')
        identity = observe_process_identity(owned_recovery_process['pid'])
        if (
            identity['executable_identity'] != binding['executable_sha256']
            or process_start_time(identity['pid']) != owned_recovery_process['created_filetime']
        ):
            raise ValueError('OWNED_RECOVERY_PROCESS_CHANGED')
        binding['owned_recovery_process'] = dict(owned_recovery_process)
    msvc = _msvc_tools(msvc_tools_path)
    sdk, sdk_version = _windows_sdk()
    binding_id = digest(binding)
    output_root = Path(output_root).resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    product = output_root / (binding_id[:16] + "-" + uuid.uuid4().hex[:8])
    _private_directory(product)
    constants = {
        "MD_PATH": (binding["executable_path"], True),
        "MD_HASH": (binding["executable_sha256"], False),
        "PYTHON_PATH": (binding["python_dll_path"], True),
        "PYTHON_HASH": (binding["python_dll_sha256"], False),
        "WRAPPER_PATH": (str(wrapper), True),
        "WRAPPER_UTF8": (str(wrapper), False),
        "WRAPPER_JSON": (json.dumps(str(wrapper), ensure_ascii=False), False),
        "WRAPPER_HASH": (binding["wrapper_sha256"], False),
        "MANIFEST_PATH": (binding["manifest_path"], True),
        "MANIFEST_HASH": (binding["manifest_sha256"], False),
        "SIDECAR_PATH": (str(sidecar), True),
        "SIDECAR_HASH": (binding["sidecar_sha256"], False),
        "SECRET_PATH": (config["secret_ref"][5:], True),
        "BUNDLE_ID": (bundle_id, False),
        "CONFIG_HASH": (binding["config_sha256"], False),
        "OWNER_SID": (binding["owner_sid"], True),
        "BINDING_ID": (binding_id, False),
        "BINDING_WIDE": (binding_id, True),
    }
    if qt_sdk_path is not None:
        constants['PLUGIN_TITLE'] = (binding['plugin_title'], True)
        for name in ('Core', 'Gui', 'Widgets'):
            constants['QT_' + name.upper() + '_PATH'] = (
                binding['qt_' + name.lower() + '_path'],
                True,
            )
            constants['QT_' + name.upper() + '_HASH'] = (
                binding['qt_' + name.lower() + '_sha256'],
                False,
            )
    header = (
        "#pragma once\n"
        + "\n".join(
            f"constexpr {'wchar_t' if wide else 'char'} {name}[] = "
            + ("L" if wide else "")
            + json.dumps(value, ensure_ascii=False)
            + ";"
            for name, (value, wide) in constants.items()
        )
        + "\n"
    )
    if owned_recovery_process is not None:
        header += (
            f"constexpr DWORD OWNED_RECOVERY_PID = {owned_recovery_process['pid']};\n"
            "constexpr std::uint64_t OWNED_RECOVERY_CREATED = "
            f"{owned_recovery_process['created_filetime']}ULL;\n"
        )
    (product / "bootstrap_binding.h").write_text(header, encoding="utf-8")
    env = dict(os.environ)
    env["PATH"] = str(msvc / "bin/Hostx64/x64") + os.pathsep + env.get("PATH", "")
    env["INCLUDE"] = os.pathsep.join(
        str(path)
        for path in [
            msvc / "include",
            *[sdk / "Include" / sdk_version / name for name in ("ucrt", "shared", "um")],
        ]
    )
    env["LIB"] = os.pathsep.join(
        str(path)
        for path in [
            msvc / "lib/x64",
            *[sdk / "Lib" / sdk_version / name / "x64" for name in ("ucrt", "um")],
        ]
    )
    dll = product / "marvd_win32_bootstrap.dll"
    qt_compile, qt_link = [], []
    if qt_sdk_path is not None:
        # Qt's optional version DATA import cannot be delayed. Runtime SDK
        # versions and the actual loaded host DLL bytes are pinned above/in C++.
        qt_compile = [
            '/DMARVD_WITH_QT_STARTUP',
            '/DQT_NO_VERSION_TAGGING',
            '/Zc:__cplusplus',
            '/permissive-',
            '/I' + str(qt_sdk_path / 'include'),
            *[
                '/I' + str(qt_sdk_path / 'include' / ('Qt' + name))
                for name in ('Core', 'Gui', 'Widgets')
            ],
        ]
        qt_link = [
            '/LIBPATH:' + str(qt_sdk_path / 'lib'),
            'delayimp.lib',
            *['Qt6' + name + '.lib' for name in ('Core', 'Gui', 'Widgets')],
            *['/DELAYLOAD:Qt6' + name + '.dll' for name in ('Core', 'Gui', 'Widgets')],
        ]
    if owned_recovery_process is not None:
        qt_compile.append('/DMARVD_OWNED_RECOVERY')
    built = subprocess.run(
        [
            str(msvc / "bin/Hostx64/x64/cl.exe"),
            "/nologo",
            "/LD",
            "/std:c++17",
            "/EHsc",
            "/O2",
            "/MD" if qt_sdk_path else "/MT",
            "/utf-8",
            "/DUNICODE",
            "/D_UNICODE",
            "/I" + str(product),
            *qt_compile,
            "/Fo" + str(product / "win32_bootstrap.obj"),
            str(source),
            "/link",
            "/OUT:" + str(dll),
            "/IMPLIB:" + str(product / "marvd_win32_bootstrap.lib"),
            "/MACHINE:X64",
            "/INCREMENTAL:NO",
            "bcrypt.lib",
            "advapi32.lib",
            "user32.lib",
            "kernel32.lib",
            *qt_link,
        ],
        cwd=product,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors='replace',
    )
    if built.returncode:
        raise RuntimeError('NATIVE_BOOTSTRAP_BUILD_FAILED\n' + built.stdout[:6000])
    record = {
        "schema_version": 1,
        "binding_id": binding_id,
        "binding": binding,
        "dll_path": str(dll),
        "dll_sha256": file_digest(dll),
    }
    path = product / "native-bootstrap.json"
    with path.open("xb") as stream:
        stream.write(canonical_bytes(record))
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wrapper", type=Path, required=True)
    parser.add_argument("--sidecar", type=Path, required=True)
    parser.add_argument(
        "--registration",
        type=Path,
        default=Path(r"C:\Users\Public\Documents\MarvelousDesigner\Plugins\pluginSettings.json"),
    )
    parser.add_argument(
        "--executable",
        type=Path,
        default=Path(
            r"C:\Program Files\Marvelous Designer Personal\MarvelousDesigner_Personal.exe"
        ),
    )
    parser.add_argument("--output", type=Path, default=REPO / "build/native-bootstrap")
    parser.add_argument('--qt-sdk', type=Path)
    parser.add_argument(
        '--msvc-tools',
        type=Path,
        help='existing VC/Tools/MSVC/<version> directory; otherwise use environment or vswhere',
    )
    args = parser.parse_args()
    path = build_native_bootstrap(
        wrapper_path=args.wrapper,
        sidecar_path=args.sidecar,
        registration_path=args.registration,
        executable_path=args.executable,
        output_root=args.output,
        qt_sdk_path=args.qt_sdk,
        msvc_tools_path=args.msvc_tools,
    )
    print("Product DLL: " + str(path.parent / "marvd_win32_bootstrap.dll"))
    print("Installer binding: " + str(path))


if __name__ == "__main__":
    main()

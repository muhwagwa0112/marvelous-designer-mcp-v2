"""Reproducible interactive-desktop smoke for NativeBootstrap V4.1 on MD 2026.1.263.

Requires running from an interactive ``WinSta0\\Default`` desktop session (refuses
isolated ``exebox-*`` desktops immediately with ``NATIVE_BOOTSTRAP_DESKTOP_ISOLATED``).
Backs up ``pluginSettings.json``, builds a disposable V4.1 candidate in a temporary
folder, launches an owned MD instance, runs ``NativeBootstrap.start()``, writes a
signed receipt JSON, closes MD, and restores ``pluginSettings.json`` byte-for-byte.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from marvd_mcp.config import MD_EXE, PUBLIC_PLUGIN_SETTINGS  # noqa: E402
from marvd_mcp.shared.codec import digest  # noqa: E402
from marvd_mcp.shared.desktop import is_isolated_desktop  # noqa: E402


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_preconditions(
    *,
    runtime_manifest: Path,
    qt_bundle: Path,
    qt_sdk: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    from marvd_mcp.contracts import runtime_fingerprint

    isolated, desktop = is_isolated_desktop()
    manifest_fp: str | None = None
    if runtime_manifest.is_file():
        try:
            raw = json.loads(runtime_manifest.read_text(encoding="utf-8"))
            candidate = (
                raw.get("structuredContent", {}).get("result")
                if isinstance(raw, dict) and isinstance(raw.get("structuredContent"), dict)
                else raw
            )
            manifest_fp = runtime_fingerprint(candidate)
        except Exception:
            manifest_fp = None
    qt_sdk_ok = qt_sdk is None or (qt_sdk / "lib" / "Qt6Core.lib").is_file()
    info = {
        "desktop_name": desktop,
        "isolated_desktop": isolated,
        "md_exe_exists": MD_EXE.is_file(),
        "plugin_settings_exists": PUBLIC_PLUGIN_SETTINGS.is_file(),
        "runtime_manifest_exists": runtime_manifest.is_file(),
        "runtime_fingerprint_valid": manifest_fp is not None,
        "qt_bundle_exists": qt_bundle.is_dir(),
        "qt_sdk_exists": qt_sdk_ok,
        "dry_run": dry_run,
    }
    if isolated:
        info["status"] = "blocked_isolated_desktop"
        info["reason_code"] = f"NATIVE_BOOTSTRAP_DESKTOP_ISOLATED:{desktop}"
    elif not all(
        (
            info["md_exe_exists"],
            info["plugin_settings_exists"],
            info["runtime_manifest_exists"],
            info["runtime_fingerprint_valid"],
            info["qt_bundle_exists"],
            info["qt_sdk_exists"],
        )
    ):
        info["status"] = "precondition_failed"
        info["reason_code"] = (
            "RUNTIME_FINGERPRINT_UNRESOLVED"
            if info["runtime_manifest_exists"] and not info["runtime_fingerprint_valid"]
            else "NATIVE_BOOTSTRAP_PREREQUISITE_MISSING"
        )
    else:
        info["status"] = "ready"
        info["reason_code"] = None
    return info


def run_smoke(
    *,
    runtime_manifest: Path,
    qt_bundle: Path,
    qt_sdk: Path | None = None,
    receipt_out: Path,
    timeout_seconds: float = 25.0,
    dry_run: bool = False,
) -> dict[str, Any]:
    pre = check_preconditions(
        runtime_manifest=runtime_manifest, qt_bundle=qt_bundle, qt_sdk=qt_sdk, dry_run=dry_run
    )
    if dry_run or pre["status"] != "ready":
        return pre

    from marvd_mcp.native_bootstrap import NativeBootstrap
    from marvd_mcp.process import find_md_instances
    from marvd_mcp.shared.bootstrap import observe_process_identity
    from scripts.install_background_bridge import install

    if find_md_instances():
        return {
            "status": "precondition_failed",
            "reason_code": "MD_MUST_BE_CLOSED_BEFORE_BOOTSTRAP_SMOKE",
        }

    original_plugin_bytes = PUBLIC_PLUGIN_SETTINGS.read_bytes()
    original_sha256 = _sha256_bytes(original_plugin_bytes)
    tmp_root = Path(tempfile.mkdtemp(prefix="marvd-bootstrap-smoke-"))
    proc: subprocess.Popen[bytes] | None = None
    try:
        manifest_raw = json.loads(runtime_manifest.read_text(encoding="utf-8"))
        runtime_data = (
            manifest_raw.get("structuredContent", {}).get("result")
            if isinstance(manifest_raw.get("structuredContent"), dict)
            else manifest_raw
        )
        installed = install(
            destination=tmp_root,
            qt_dependencies=qt_bundle,
            executable=MD_EXE,
            registration=PUBLIC_PLUGIN_SETTINGS,
            runtime=runtime_data,
            qt_sdk_path=qt_sdk,
            plugin_title="MarvD NativeBootstrap Smoke Candidate",
        )
        binding_path = Path(installed["native_bootstrap_binding"])
        proc = subprocess.Popen([str(MD_EXE)], cwd=str(MD_EXE.parent))
        pid = proc.pid

        import re

        import win32gui
        import win32process

        hwnd = 0
        deadline = time.monotonic() + 60.0
        while time.monotonic() < deadline and proc.poll() is None:
            found: list[int] = []

            def collect(h: int, _extra: Any, bucket: list[int] = found) -> None:
                if (
                    win32process.GetWindowThreadProcessId(h)[1] == pid
                    and win32gui.IsWindowVisible(h)
                    and not win32gui.GetWindow(h, 4)
                    and re.fullmatch(r"Qt[0-9]+QWindowIcon", win32gui.GetClassName(h))
                ):
                    bucket.append(h)

            win32gui.EnumWindows(collect, None)
            if (
                len(found) == 1
                and win32gui.IsWindowEnabled(found[0])
                and "Marvelous Designer" in (win32gui.GetWindowText(found[0]) or "")
            ):
                hwnd = found[0]
                time.sleep(2.0)
                break
            time.sleep(0.5)

        if not hwnd:
            return {
                "status": "failed",
                "reason_code": "NATIVE_BOOTSTRAP_OWNER_WINDOW_TIMEOUT",
                "pid": pid,
            }

        loader = NativeBootstrap(binding_path)
        boot = loader.start(
            owned_process=observe_process_identity(pid),
            gui_hwnd=hwnd,
            timeout_seconds=timeout_seconds,
        )
        loader.close()
        result = {
            "contract": "native_bootstrap_v4_1_smoke_v1",
            "status": "ok" if boot.get("state") == "bootstrapped" else "failed",
            "desktop_name": pre["desktop_name"],
            "pid": pid,
            "gui_hwnd": hwnd,
            "bootstrap_result": boot,
            "plugin_settings_original_sha256": original_sha256,
        }
        result["receipt_sha256"] = digest(result)
        receipt_out.parent.mkdir(parents=True, exist_ok=True)
        receipt_out.write_text(
            json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return result
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        PUBLIC_PLUGIN_SETTINGS.write_bytes(original_plugin_bytes)
        restored_sha256 = _sha256_bytes(PUBLIC_PLUGIN_SETTINGS.read_bytes())
        if restored_sha256 != original_sha256:
            raise RuntimeError("PLUGIN_SETTINGS_RESTORE_SHA256_MISMATCH")
        shutil.rmtree(tmp_root, ignore_errors=True)


def main() -> int:
    local_app_data = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    parser = argparse.ArgumentParser(description="NativeBootstrap V4.1 interactive desktop smoke")
    parser.add_argument(
        "--runtime-manifest",
        type=Path,
        default=(
            local_app_data
            / "MarvD"
            / "live-verify-20261203"
            / "wp0"
            / "policy-test"
            / "runtime.json"
        ),
    )
    parser.add_argument(
        "--qt-bundle",
        type=Path,
        default=local_app_data
        / "MarvD"
        / "MCP"
        / "v2"
        / "bundles"
        / "v3-dad055cf80289f4c35d37c74702ba2b0cbcbfbd7e8ff6721a3af79d6cb71f9e7"
        / "dependencies"
        / "qt",
    )
    parser.add_argument(
        "--qt-sdk",
        type=Path,
        default=local_app_data
        / "MarvD"
        / "MCP"
        / "background-goal"
        / "qt-sdk"
        / "6.10.3"
        / "msvc2022_64",
    )
    parser.add_argument(
        "--receipt-out",
        type=Path,
        default=(
            local_app_data
            / "MarvD"
            / "live-verify-20261203"
            / "native_bootstrap_smoke_receipt.json"
        ),
    )
    parser.add_argument("--timeout", type=float, default=25.0)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    report = run_smoke(
        runtime_manifest=args.runtime_manifest,
        qt_bundle=args.qt_bundle,
        qt_sdk=args.qt_sdk,
        receipt_out=args.receipt_out,
        timeout_seconds=args.timeout,
        dry_run=args.dry_run,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report.get("status") in {"ok", "ready"} else 2


if __name__ == "__main__":
    raise SystemExit(main())

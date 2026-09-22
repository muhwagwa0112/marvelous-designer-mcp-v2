"""Auto-bootstrap the v3 dispatcher whenever Marvelous Designer starts.

Polls for MD processes, and for every instance without a signed bootstrap receipt it focuses the
main window and delivers the reviewed dispatcher trigger through the bounded UI worker. No manual
plugin click is required afterwards.
"""
import argparse
import ctypes
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.config import PUBLIC_PLUGIN_SETTINGS
from marvd_mcp.shared.bootstrap import (BootstrapMismatch, bootstrap_receipt_path,
                                        retire_expired_bootstrap_intent)
from marvd_mcp.shared.config_codec import load_bridge_config, read_secret
from marvd_mcp.shared.codec import loads
from marvd_mcp.ui_worker import UIWorkerClient

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.EnumWindows.argtypes = [ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM),
                               wintypes.LPARAM]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]


def md_pids(exe_name="MarvelousDesigner_Personal"):
    completed = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {exe_name}.exe", "/FO", "CSV",
                                "/NH"], capture_output=True, text=True, errors="replace")
    pids = []
    for line in completed.stdout.splitlines():
        parts = [field.strip('"') for field in line.split('","')]
        if len(parts) >= 2 and parts[1].isdigit():
            pids.append(int(parts[1]))
    return pids


def focus_main_window(pid) -> int | None:
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def collect(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return len(found) < 8

    user32.EnumWindows(collect, 0)
    for hwnd in found:
        user32.ShowWindow(hwnd, 9)
        user32.SetForegroundWindow(hwnd)
    return found[0] if found else None


RETRYABLE = {"UI_FOCUS_MISMATCH", "UI_WORKER_TIMEOUT", "USER_INPUT_REQUIRED"}


def bootstrap(deployment, pid, timeout=25.0, attempts=3):
    """Focus, deliver the reviewed trigger, and let transient window states retry."""
    config = load_bridge_config(deployment["sidecar_path"])
    secret = read_secret(config)
    receipt = bootstrap_receipt_path(deployment["sidecar_path"], pid)
    result = {"reason_code": "not_attempted"}
    for attempt in range(attempts):
        try:
            retire_expired_bootstrap_intent(deployment["sidecar_path"], pid=pid, secret=secret)
        except BootstrapMismatch:
            # A live intent from an earlier attempt stays untouched; wait for the next cycle.
            return {"reason_code": "INTENT_STILL_LIVE"}
        except Exception:  # noqa: BLE001 - keep watching
            pass
        focus_main_window(pid)
        time.sleep(2.0)
        client = UIWorkerClient(pid, timeout=timeout)
        try:
            result = client.bootstrap_dispatcher(
                sidecar_path=deployment["sidecar_path"], wrapper_path=deployment["wrapper_path"],
                bundle_id=deployment["bundle_id"],
                expected_wrapper_sha256=deployment["wrapper_sha256"],
                registration_path=PUBLIC_PLUGIN_SETTINGS)
        except Exception as error:  # noqa: BLE001 - classify and maybe retry
            result = {"reason_code": type(error).__name__, "detail": str(error)[:120]}
        if receipt.is_file():
            return result
        if result.get("reason_code") not in RETRYABLE:
            return result
        time.sleep(4.0)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment", type=Path, required=True)
    parser.add_argument("--interval", type=float, default=10.0)
    parser.add_argument("--log", type=Path, default=REPO / "artifacts/host-fixtures/md-v3-autostart.log")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    deployment = loads(args.deployment.read_bytes())

    def note(message):
        with args.log.open("a", encoding="utf-8") as stream:
            stream.write(f"{time.strftime('%H:%M:%S')} {message}\n")

    note("watcher started")
    while True:
        for pid in md_pids():
            receipt = bootstrap_receipt_path(deployment["sidecar_path"], pid)
            if receipt.is_file():
                continue
            result = bootstrap(deployment, pid)
            settled = receipt.is_file()
            note(f"pid={pid} trigger={result.get('reason_code')} receipt={settled}")
        if args.once:
            return
        time.sleep(max(2.0, args.interval))


if __name__ == "__main__":
    main()

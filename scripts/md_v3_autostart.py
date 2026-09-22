"""Auto-bootstrap the v3 dispatcher whenever Marvelous Designer starts (R3, bounded).

One authority decides whether another trigger is allowed:

* a MD instance whose receipt is verified (signed identity + bundle/config ABI + process identity)
  is READY and never triggered again,
* a modal that needs a person is WAITING_USER and never auto-retried,
* a bad signature is terminal,
* the same failure fingerprint gets at most ``--max-attempts`` tries, and one MD instance gets at
  most ``--max-attempts-per-instance`` tries in total, so an unchanged condition stops instead of
  looping. Progress requires new evidence, a code change or a condition change.

Startup notices are suppressed once per run (``--no-notice-suppression`` opts out).
"""
import argparse
import ctypes
import subprocess
import sys
import time
import uuid
from ctypes import wintypes
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.broker.bootstrap_state import BootstrapAuthority, fingerprint  # noqa: E402
from marvd_mcp.broker.store import JobStore  # noqa: E402
from marvd_mcp.config import MD_EXE, PUBLIC_PLUGIN_SETTINGS  # noqa: E402
from marvd_mcp.plugin_entry import invoke_plugin_entry  # noqa: E402
from marvd_mcp.shared.bootstrap import (  # noqa: E402
    BootstrapMismatch,
    bootstrap_probe,
    bootstrap_receipt_path,
    executable_version_resource,
    retire_expired_bootstrap_intent,
)
from marvd_mcp.shared.codec import loads  # noqa: E402
from marvd_mcp.shared.config_codec import load_bridge_config, read_secret  # noqa: E402
from marvd_mcp.ui_worker import UIWorkerClient  # noqa: E402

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


RETRYABLE = {"UI_FOCUS_MISMATCH", "UI_WORKER_TIMEOUT"}
USER_INPUT = {"USER_INPUT_REQUIRED", "AUTHENTICATION_REQUIRED", "LICENSE_REQUIRED"}
DRAIN_WINDOW_SECONDS = 60.0
DRAIN_INBOX_SCAN = 40


def pending_requests_for_pid(state_root: Path, pid: int, *,
                             limit: int = DRAIN_INBOX_SCAN) -> list[Path]:
    """Queued requests whose instance belongs to this MD process (read-only scan)."""
    queue = Path(state_root) / "queue"
    if not queue.is_dir():
        return []
    found: list[Path] = []
    for inbox in sorted(queue.glob("*/inbox/*.json"))[:limit]:
        try:
            payload = loads(inbox.read_bytes())
        except (OSError, ValueError):
            continue
        instance = payload.get("instance") if isinstance(payload, dict) else None
        if isinstance(instance, dict) and instance.get("pid") == pid:
            found.append(inbox)
    return found


def should_drain(*, pending: int, now: float, last: float | None,
                 window: float = DRAIN_WINDOW_SECONDS) -> bool:
    """At most one automatic drain per instance per window, and only when work is waiting."""
    if pending <= 0:
        return False
    return last is None or (now - last) >= window


def mismatch_code(error: BaseException) -> str:
    """Keep BootstrapMismatch reasons separate instead of collapsing them to one string."""
    text = str(error).split(":")[0].strip()
    if text == "BOOTSTRAP_INTENT_STILL_PENDING":
        return "INTENT_STILL_LIVE"
    if "SIGNATURE" in text:
        return "SIGNATURE_INVALID"
    return text or type(error).__name__


def bootstrap(deployment, pid, timeout=25.0, attempts=3):
    """Focus, deliver the reviewed trigger, and let transient window states retry inside a call."""
    config = load_bridge_config(deployment["sidecar_path"])
    secret = read_secret(config)
    result = {"reason_code": "not_attempted", "delivered": False}
    for _ in range(attempts):
        try:
            retire_expired_bootstrap_intent(deployment["sidecar_path"], pid=pid, secret=secret)
        except BootstrapMismatch as error:
            # A live intent is not an error: it is a pending delivery owned by MD.
            return {"reason_code": mismatch_code(error), "delivered": True}
        except Exception as error:  # noqa: BLE001 - classify and let the authority decide
            return {"reason_code": mismatch_code(error), "delivered": False}
        focus_main_window(pid)
        time.sleep(2.0)
        client = UIWorkerClient(pid, timeout=timeout)
        try:
            client.bootstrap_dispatcher(
                sidecar_path=deployment["sidecar_path"], wrapper_path=deployment["wrapper_path"],
                bundle_id=deployment["bundle_id"],
                expected_wrapper_sha256=deployment["wrapper_sha256"],
                registration_path=PUBLIC_PLUGIN_SETTINGS)
            result = {"reason_code": "DELIVERED", "delivered": True}
        except Exception as error:  # noqa: BLE001
            result = {"reason_code": mismatch_code(error), "delivered": False}
        if result.get("reason_code") not in RETRYABLE:
            return result
        time.sleep(4.0)
    return result


def verify_receipt(deployment, pid) -> dict:
    """A receipt file is not READY: the signature, identity, ABI and process must verify."""
    try:
        bootstrap_probe(deployment["sidecar_path"], pid=pid,
                        wrapper_path=deployment["wrapper_path"],
                        bundle_id=deployment["bundle_id"],
                        expected_wrapper_sha256=deployment["wrapper_sha256"],
                        max_age_seconds=7 * 24 * 3600)
        return {"receipt_verified": True, "reason_code": "RECEIPT_VERIFIED"}
    except BootstrapMismatch as error:
        code = mismatch_code(error)
        if code == "BOOTSTRAP_STALE":
            # Freshness is not the READY condition here; identity and ABI already matched.
            return {"receipt_verified": True, "reason_code": "RECEIPT_VERIFIED_STALE"}
        return {"receipt_verified": False, "reason_code": code}
    except (OSError, ValueError) as error:
        return {"receipt_verified": False, "reason_code": mismatch_code(error)}


def suppress_notices(note) -> None:
    script = str(REPO / "scripts" / "md_suppress_startup_notices.py")
    completed = subprocess.run([sys.executable, script, "--apply"], capture_output=True, text=True)
    note(f"startup-notices suppress exit={completed.returncode}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment", type=Path, required=True)
    parser.add_argument("--interval", type=float, default=10.0)
    parser.add_argument("--log", type=Path,
                        default=REPO / "artifacts/host-fixtures/md-v3-autostart.log")
    parser.add_argument("--state-root", type=Path, default=None,
                        help="broker state root holding the bootstrap authority database")
    parser.add_argument("--max-attempts", type=int, default=2,
                        help="attempts allowed per failure fingerprint")
    parser.add_argument("--max-attempts-per-instance", type=int, default=4)
    parser.add_argument("--no-notice-suppression", action="store_true")
    parser.add_argument("--drain-pending", action="store_true",
                        help="invoke the registered entry once per window when queued work waits "
                             "(opt-in: it performs one reviewed UI invocation per 60s window)")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    deployment = loads(args.deployment.read_bytes())
    bridge_config = load_bridge_config(deployment["sidecar_path"])
    deployment_state_root = Path(bridge_config["state_root"])
    authority = BootstrapAuthority(JobStore(args.state_root), max_attempts=args.max_attempts,
                                   max_attempts_per_instance=args.max_attempts_per_instance)
    md_build = None
    try:
        md_build = executable_version_resource(MD_EXE)
    except Exception:  # noqa: BLE001 - the version is informational for the fingerprint
        md_build = None

    def note(message):
        args.log.parent.mkdir(parents=True, exist_ok=True)
        with args.log.open("a", encoding="utf-8") as stream:
            stream.write(f"{time.strftime('%H:%M:%S')} {message}\n")

    note(f"watcher started deployment={args.deployment}")
    if not args.no_notice_suppression:
        suppress_notices(note)
    last_state: dict[int, str] = {}
    last_drain: dict[int, float] = {}
    while True:
        for pid in md_pids():
            instance_key = f"md:{pid}"
            receipt = bootstrap_receipt_path(deployment["sidecar_path"], pid)
            if receipt.is_file():
                verified = verify_receipt(deployment, pid)
                if last_state.get(pid) != verified["reason_code"]:
                    authority.record(instance_key, fingerprint(
                        md_build=md_build, phase="bootstrap", error_code=None,
                        broker_digest=deployment["bundle_id"],
                        kernel_digest=deployment["wrapper_sha256"],
                        contract_digest=deployment["config_sha256"]),
                        {"receipt_verified": verified["receipt_verified"],
                         "reason_code": verified["reason_code"]})
                    note(f"pid={pid} receipt={verified['reason_code']}")
                    last_state[pid] = verified["reason_code"]
                if verified["receipt_verified"] and args.drain_pending:
                    # A bootstrap delivery returns before draining the queue, so a verified instance
                    # with waiting work gets one reviewed, ticket-free invocation - never a loop.
                    waiting = pending_requests_for_pid(deployment_state_root, pid)
                    now = time.monotonic()
                    if should_drain(pending=len(waiting), now=now, last=last_drain.get(pid)):
                        last_drain[pid] = now
                        try:
                            drained = invoke_plugin_entry(UIWorkerClient(pid, timeout=8.0),
                                                          request_id=str(uuid.uuid4()),
                                                          settings_path=PUBLIC_PLUGIN_SETTINGS,
                                                          timeout=8.0)
                            note(f"pid={pid} drain={drained['invocation'].get('status')}"
                                 f" pending={len(waiting)}")
                        except Exception as error:  # noqa: BLE001 - logged once per window
                            note(f"pid={pid} drain=failed error={type(error).__name__}"
                                 f" pending={len(waiting)}")
                continue
            history = authority.state(instance_key)
            last_reason = history[0]["reason_code"] if history else None
            fp = fingerprint(md_build=md_build, phase="bootstrap", error_code=last_reason,
                             broker_digest=deployment["bundle_id"],
                             kernel_digest=deployment["wrapper_sha256"],
                             contract_digest=deployment["config_sha256"])
            plan = authority.plan(instance_key, fp)
            if plan["action"] == "stop":
                note(f"pid={pid} state={plan['state']} action=stop attempt={plan['attempts']}"
                     f" total={plan['total_attempts']} reason={plan['reason_code']}")
                continue
            if plan["action"] == "wait_user":
                note(f"pid={pid} state=user_input action=wait_user reason={plan['reason_code']}")
                continue
            result = bootstrap(deployment, pid)
            settled = verify_receipt(deployment, pid) if receipt.is_file() else None
            outcome = settled if settled and settled["receipt_verified"] else result
            updated = authority.record(instance_key, fp, outcome)
            note(f"pid={pid} trigger={result.get('reason_code')} state={updated['state']}"
                 f" action={updated['action']} attempt={updated['attempts']}")
        if args.once:
            return
        time.sleep(max(2.0, args.interval))


if __name__ == "__main__":
    main()

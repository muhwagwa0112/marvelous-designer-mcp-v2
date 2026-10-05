"""Initial startup only, through an installer-bound x64 hook product.

No UIA, menu/foreground input, general Python evaluator, or automatic retry.
The signed challenge is held against deletion until the wrapper has produced
its authenticated receipt; its expected sharing-violation cleanup is completed
by this observer. A timeout never grants another wake.
"""

from __future__ import annotations

import ctypes
import math
import os
import sqlite3
import time
from ctypes import wintypes
from pathlib import Path

from .shared.bootstrap import (
    BootstrapMismatch,
    bootstrap_probe,
    bootstrap_receipt_path,
    bootstrap_trigger_path,
    file_digest,
    observe_process_identity,
    prepare_bootstrap_trigger,
    verify_bundle,
    verify_registered_wrapper,
)
from .shared.codec import digest, loads, verify
from .shared.config_codec import compute_config_digest, load_bridge_config, read_secret
from .shared.protocol import InstanceIdentity, timestamp
from .shared.pump_protocol import process_start_time

REASONS = {
    0: "OK",
    1: "TRIGGER_CLEANUP_REQUIRED",
    10: "HOST_MISMATCH",
    11: "CONTROL_NOT_OWNER_ONLY",
    12: "GUI_THREAD_MISMATCH",
    13: "TICKET_INVALID",
    14: "PYTHON_DLL_UNAVAILABLE",
    15: "PYTHON_NOT_INITIALIZED",
    16: "PYTHON_ABI_MISMATCH",
    17: "PYTHON_API_UNAVAILABLE",
    18: "PYTHON_MAIN_THREAD_REQUIRED",
    19: "WRAPPER_HASH_MISMATCH",
    20: "WRAPPER_RAISED",
    21: "DELIVERY_EXPIRED",
    22: "PENDING",
    23: "BUSY",
    24: "WIN32_FAILED",
    25: 'QT_ACTION_UNAVAILABLE',
    26: 'QT_HOST_MISMATCH',
    27: 'QT_ACTION_AMBIGUOUS',
    28: 'OWNED_RECOVERY_DISCARD_REFUSED',
    29: 'OWNED_RECOVERY_MODAL_UNOBSERVED',
    30: 'OWNED_RECOVERY_NATIVE_WINDOW_UNOBSERVED',
    31: 'OWNED_RECOVERY_CAPTION_UNOBSERVED',
    32: 'OWNED_RECOVERY_NO_BUTTON_UNOBSERVED',
    33: 'OWNED_RECOVERY_POST_DECISION_PENDING',
}
_ACTIVE = set()  # Retain DLL/locks after an uncertain timeout, until observe/close.


class _Status(ctypes.Structure):
    _fields_ = [(name, wintypes.DWORD) for name in ("size", "state", "code", "winerror")]


def _sid():
    import win32api
    import win32security

    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), 8)
    try:
        return win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    finally:
        token.Close()


def _owner_only(path):
    import win32security as security

    sd = security.GetNamedSecurityInfo(
        str(path),
        security.SE_FILE_OBJECT,
        security.OWNER_SECURITY_INFORMATION | security.DACL_SECURITY_INFORMATION,
    )
    acl = sd.GetSecurityDescriptorDacl()
    sid = _sid()
    if sd.GetSecurityDescriptorOwner() != sid or acl is None or acl.GetAceCount() != 1:
        raise BootstrapMismatch("CONTROL_NOT_OWNER_ONLY")
    ace = acl.GetAce(0)
    if ace[0][0] != security.ACCESS_ALLOWED_ACE_TYPE or ace[2] != sid:
        raise BootstrapMismatch("CONTROL_NOT_OWNER_ONLY")


def _private_directory(path):
    """Create helper-owned control storage; never repair an existing ACL."""
    import win32security as security

    path = Path(path)
    if path.exists():
        _owner_only(path)
        return
    sid = security.ConvertSidToStringSid(_sid())
    sd = security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        f"O:{sid}D:P(A;OICI;FA;;;{sid})", security.SDDL_REVISION_1
    )
    raw = bytes(sd)
    descriptor = ctypes.create_string_buffer(raw)

    class Attributes(ctypes.Structure):
        _fields_ = [
            ("length", wintypes.DWORD),
            ("descriptor", ctypes.c_void_p),
            ("inherit", wintypes.BOOL),
        ]

    attributes = Attributes(ctypes.sizeof(Attributes), ctypes.addressof(descriptor), False)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateDirectoryW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(Attributes)]
    kernel.CreateDirectoryW.restype = wintypes.BOOL
    if (
        not kernel.CreateDirectoryW(str(path), ctypes.byref(attributes))
        and ctypes.get_last_error() != 183
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    _owner_only(path)


def _idle(root, *, process=None, secret=None):
    """Refuse this physical process's work; retain all other instance history."""

    def belongs_to_process(raw):
        if process is None:
            return True
        try:
            if len(raw) > 4 * 1024 * 1024:
                raise ValueError('oversized command')
            envelope = loads(raw)
            if envelope.get('protocol_version') not in (3, 4) or not verify(envelope, secret):
                raise ValueError('unauthenticated command')
            instance = InstanceIdentity.from_mapping(envelope['instance'])
            return instance.pid == process['pid'] and timestamp(
                instance.process_created_at
            ) == timestamp(process['process_created_at'])
        except (ValueError, TypeError, KeyError, AttributeError) as error:
            raise BootstrapMismatch('QUEUED_NATIVE_WORK_IDENTITY_UNPROVEN') from error

    queue = root / "queue"
    if queue.exists():
        for directory, children, files in os.walk(queue, followlinks=False):
            if any((Path(directory) / child).is_symlink() for child in children):
                raise BootstrapMismatch("QUEUE_PATH_UNTRUSTED")
            if Path(directory).name in {"inbox", "processing", "commands"}:
                for name in files:
                    path = Path(directory) / name
                    if path.is_symlink() or path.stat().st_size > 4 * 1024 * 1024:
                        raise BootstrapMismatch('QUEUE_PATH_UNTRUSTED')
                    if belongs_to_process(path.read_bytes()):
                        raise BootstrapMismatch("QUEUED_NATIVE_WORK_PRESENT")
    database = root / "state-v3.sqlite3"
    if database.exists():
        with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=0) as db:
            tables = {
                row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            for table, payload, states in (
                ("requests", "payload", "'dispatching','claimed','native_started','unknown'"),
                ("commands_v4", "raw_bytes", "'issued','entering','unknown'"),
            ):
                if table in tables:
                    for (raw,) in db.execute(
                        f"SELECT {payload} FROM {table} WHERE state IN ({states})"
                    ):
                        if belongs_to_process(raw):
                            raise BootstrapMismatch("UNCERTAIN_NATIVE_WORK_PRESENT")


class NativeBootstrap:
    """NativeBootstrap(binding_path).start(owned_process=..., gui_hwnd=...).

    binding_path is the product builder's owner-only installer binding. The caller
    supplies an already-owned kernel identity, never just an inferred/reused PID.
    observe() continues observation only; close() removes this temporary hook.
    """

    def __init__(self, binding_path: str | Path):
        if os.name != "nt" or ctypes.sizeof(ctypes.c_void_p) != 8:
            raise BootstrapMismatch("WINDOWS_X64_REQUIRED")
        path = Path(binding_path).resolve(strict=True)
        _owner_only(path.parent)
        _owner_only(path)
        record = loads(path.read_bytes())
        if set(record) != {"schema_version", "binding_id", "binding", "dll_path", "dll_sha256"}:
            raise BootstrapMismatch("INSTALLER_BINDING_INVALID")
        self.binding = b = record["binding"]
        if record["schema_version"] != 1 or digest(b) != record["binding_id"]:
            raise BootstrapMismatch("INSTALLER_BINDING_INVALID")
        import win32security

        if b["owner_sid"] != win32security.ConvertSidToStringSid(_sid()):
            raise BootstrapMismatch("CONTROL_NOT_OWNER_ONLY")
        dll = Path(record["dll_path"]).resolve(strict=True)
        if dll.parent != path.parent:
            raise BootstrapMismatch("INSTALLER_BINDING_INVALID")
        _owner_only(dll)
        if file_digest(dll) != record["dll_sha256"]:
            raise BootstrapMismatch("NATIVE_DLL_HASH_MISMATCH")
        self.dll = ctypes.WinDLL(str(dll), use_last_error=True, winmode=0x1100)
        self.dll.MarvDBootstrapBinding.argtypes = []
        self.dll.MarvDBootstrapBinding.restype = ctypes.c_char_p
        if self.dll.MarvDBootstrapBinding().decode("ascii") != record["binding_id"]:
            raise BootstrapMismatch("NATIVE_DLL_BINDING_MISMATCH")
        self.dll.MarvDBootstrapBegin.argtypes = [
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HWND,
            ctypes.c_uint64,
            wintypes.DWORD,
        ]
        self.dll.MarvDBootstrapBegin.restype = wintypes.DWORD
        self.dll.MarvDBootstrapObserve.argtypes = [ctypes.POINTER(_Status)]
        self.dll.MarvDBootstrapObserve.restype = wintypes.DWORD
        self.dll.MarvDBootstrapClose.argtypes = []
        self.dll.MarvDBootstrapClose.restype = wintypes.DWORD
        self.attempted = self.active = False
        self.result = None

    def _installation(self):
        b = self.binding
        for field in ("wrapper", "sidecar", "manifest", "executable", "python_dll"):
            if file_digest(Path(b[field + "_path"])) != b[field + "_sha256"]:
                raise BootstrapMismatch("INSTALLER_BINDING_CHANGED:" + field)
        if b.get('qt_startup'):
            for name in ('core', 'gui', 'widgets'):
                if file_digest(Path(b['qt_' + name + '_path'])) != b['qt_' + name + '_sha256']:
                    raise BootstrapMismatch('INSTALLER_BINDING_CHANGED:qt_' + name)
        if Path(b["executable_path"]).name.lower() != "marvelousdesigner_personal.exe":
            raise BootstrapMismatch("HOST_MISMATCH")
        verify_bundle(Path(b["wrapper_path"]).parent, b["bundle_id"])
        verify_registered_wrapper(b["registration_path"], b["wrapper_path"], b["wrapper_sha256"])
        config = load_bridge_config(b["sidecar_path"])
        if compute_config_digest(config) != b["config_sha256"]:
            raise BootstrapMismatch("INSTALLER_BINDING_CHANGED:config")
        return config

    def start(self, *, owned_process: dict, gui_hwnd: int, timeout_seconds: float = 15):
        if self.attempted:
            raise BootstrapMismatch("NATIVE_BOOTSTRAP_REPLAY_FORBIDDEN")
        if type(gui_hwnd) is not int or gui_hwnd <= 0:
            raise ValueError("A concrete owned MD GUI HWND is required")
        if (
            isinstance(timeout_seconds, bool)
            or not math.isfinite(timeout_seconds)
            or not 0 < timeout_seconds <= 30
        ):
            raise ValueError("Startup timeout must be within 30 seconds")
        self.config = self._installation()
        b = self.binding
        pid = owned_process["pid"]
        observed = observe_process_identity(pid)
        for key in ("pid", "process_created_at", "executable_identity", "executable_path"):
            if observed[key] != owned_process.get(key):
                raise BootstrapMismatch("OWNED_PROCESS_IDENTITY_MISMATCH")
        if (
            observed["executable_path"] != b["executable_path"]
            or observed["executable_identity"] != b["executable_sha256"]
        ):
            raise BootstrapMismatch("HOST_MISMATCH")
        self.process = observed
        self.root = Path(self.config["state_root"])
        _idle(self.root, process=self.process, secret=read_secret(self.config))
        if (
            bootstrap_receipt_path(b["sidecar_path"], pid).exists()
            or (self.root / "pumps" / f"{pid}.json").exists()
        ):
            raise BootstrapMismatch("INITIAL_BOOTSTRAP_ONLY")
        user = ctypes.WinDLL("user32", use_last_error=True)
        user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user.GetWindowThreadProcessId.restype = wintypes.DWORD
        owner = wintypes.DWORD()
        tid = user.GetWindowThreadProcessId(gui_hwnd, ctypes.byref(owner))
        if not tid or owner.value != pid:
            raise BootstrapMismatch("GUI_THREAD_MISMATCH")
        control_directory = bootstrap_trigger_path(b["sidecar_path"], pid).parent
        _private_directory(control_directory)
        self.attempted = True
        self.ticket = prepare_bootstrap_trigger(
            b["sidecar_path"],
            process=observed,
            wrapper_path=b["wrapper_path"],
            bundle_id=b["bundle_id"],
            expected_wrapper_sha256=b["wrapper_sha256"],
            registration_path=b["registration_path"],
            lifetime_seconds=60,
        )
        self.trigger = bootstrap_trigger_path(b["sidecar_path"], pid)
        _owner_only(self.trigger)
        self.ticket_hash = file_digest(self.trigger)
        _idle(self.root, process=self.process, secret=read_secret(self.config))
        code = self.dll.MarvDBootstrapBegin(
            pid, tid, gui_hwnd, process_start_time(pid), max(1, int(timeout_seconds * 1000))
        )
        if code != 22:
            return {
                "state": "unavailable",
                "reason_code": REASONS.get(code, "UNKNOWN_NATIVE_STATUS"),
                "winerror": ctypes.get_last_error(),
                "receipt": None,
            }
        self.active = True
        _ACTIVE.add(self)
        return self.observe(timeout_seconds=timeout_seconds)

    def observe(self, *, timeout_seconds: float = 0):
        if self.result is not None:
            return self.result
        if not self.active:
            raise BootstrapMismatch("NO_NATIVE_BOOTSTRAP_DELIVERY")
        if (
            isinstance(timeout_seconds, bool)
            or not math.isfinite(timeout_seconds)
            or not 0 <= timeout_seconds <= 30
        ):
            raise ValueError("Observation timeout must be within 30 seconds")
        deadline = time.monotonic() + timeout_seconds
        while True:
            status = _Status(ctypes.sizeof(_Status), 0, 0, 0)
            code = self.dll.MarvDBootstrapObserve(ctypes.byref(status))
            if code != 0:
                raise BootstrapMismatch(REASONS.get(code, "UNKNOWN_NATIVE_STATUS"))
            if status.state == 2:
                result = {
                    "state": "unavailable",
                    "reason_code": REASONS.get(status.code, "UNKNOWN_NATIVE_STATUS"),
                    "winerror": status.winerror,
                    "receipt": None,
                }
                if status.code in (0, 1):
                    b = self.binding
                    self._installation()
                    _idle(self.root, process=self.process, secret=read_secret(self.config))
                    try:
                        receipt = bootstrap_probe(
                            b["sidecar_path"],
                            pid=self.process["pid"],
                            wrapper_path=b["wrapper_path"],
                            bundle_id=b["bundle_id"],
                            observed_process=observe_process_identity(self.process["pid"]),
                            expected_challenge=self.ticket["challenge"],
                            expected_wrapper_sha256=b["wrapper_sha256"],
                        )
                    except FileNotFoundError:
                        # MD can cache an older plugin registration until restart.
                        # A returned QAction is not proof that our wrapper ran.
                        # Preserve its challenge and never issue another wake.
                        self.close()
                        self.result = {
                            "state": "uncertain",
                            "reason_code": "NATIVE_BOOTSTRAP_RECEIPT_MISSING",
                            "receipt": None,
                            "replay_allowed": False,
                            "observer_active": self.active,
                        }
                        return self.result
                    if file_digest(self.trigger) != self.ticket_hash:
                        raise BootstrapMismatch("BOOTSTRAP_INTENT_CHANGED")
                    self.close()
                    self.trigger.unlink()  # Only our authenticated, completed challenge.
                    result = {
                        "state": "bootstrapped",
                        "reason_code": "OK",
                        "native_reason_code": REASONS[status.code],
                        "receipt": receipt,
                    }
                else:
                    self.close()  # Keep the signed failed intent; never retry it.
                self.result = result
                return result
            if time.monotonic() >= deadline:
                self.close()  # Cancel an undelivered wake; retain locks for an executing callback.
                return {
                    "state": "uncertain",
                    "reason_code": "NATIVE_BOOTSTRAP_TIMEOUT",
                    "receipt": None,
                    "replay_allowed": False,
                    "observer_active": self.active,
                }
            time.sleep(min(0.05, max(0, deadline - time.monotonic())))

    def close(self):
        if not self.active:
            return True
        code = self.dll.MarvDBootstrapClose()
        if code == 0:
            self.active = False
            _ACTIVE.discard(self)
        elif code != 23:
            raise BootstrapMismatch(REASONS.get(code, "UNKNOWN_NATIVE_STATUS"))
        return not self.active

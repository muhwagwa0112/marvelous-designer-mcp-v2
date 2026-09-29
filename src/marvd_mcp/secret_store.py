"""Current-user Windows DPAPI opaque handles. Importing performs no IO or key access."""

from __future__ import annotations

import base64
import os
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from .shared.codec import canonical_bytes, loads
from .shared.protocol import positive_seconds, strict_uuid

MAX_SECRET_BYTES = 64 * 1024


class SecretStoreError(ValueError):
    pass


def _dpapi(data: bytes, *, decrypt: bool) -> bytes:
    if os.name != "nt":
        raise SecretStoreError("WINDOWS_DPAPI_REQUIRED")
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel.LocalFree.restype = wintypes.HLOCAL
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    output = Blob()
    entropy_bytes = b"MarvD.MCP.v3.opaque-secret.v1"
    entropy_buffer = ctypes.create_string_buffer(entropy_bytes)
    entropy = Blob(len(entropy_bytes), ctypes.cast(entropy_buffer, ctypes.POINTER(ctypes.c_ubyte)))
    if decrypt:
        function = crypt.CryptUnprotectData
        function.argtypes = [
            ctypes.POINTER(Blob),
            ctypes.c_void_p,
            ctypes.POINTER(Blob),
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(Blob),
        ]
        args = (
            ctypes.byref(source),
            None,
            ctypes.byref(entropy),
            None,
            None,
            1,
            ctypes.byref(output),
        )
    else:
        function = crypt.CryptProtectData
        function.argtypes = [
            ctypes.POINTER(Blob),
            wintypes.LPCWSTR,
            ctypes.POINTER(Blob),
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(Blob),
        ]
        args = (
            ctypes.byref(source),
            "MarvD v3",
            ctypes.byref(entropy),
            None,
            None,
            1,
            ctypes.byref(output),
        )
    function.restype = wintypes.BOOL
    if not function(*args):
        raise SecretStoreError("DPAPI_OPERATION_FAILED")
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        if output.data:
            ctypes.memset(output.data, 0, output.size)
            kernel.LocalFree(ctypes.cast(output.data, wintypes.HLOCAL))
        ctypes.memset(buffer, 0, len(data))


def protect_current_user_path(path: Path) -> None:
    """Protected DACL: current process user and SYSTEM, no inherited broad ACL."""
    if os.name != "nt":
        raise SecretStoreError("WINDOWS_ACL_REQUIRED")
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel.LocalFree.restype = wintypes.HLOCAL
    advapi.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi.OpenProcessToken.restype = wintypes.BOOL
    advapi.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi.GetTokenInformation.restype = wintypes.BOOL
    advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    advapi.ConvertSidToStringSidW.restype = wintypes.BOOL
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
    ]
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    advapi.SetFileSecurityW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
    advapi.SetFileSecurityW.restype = wintypes.BOOL
    token, descriptor, sid_string = wintypes.HANDLE(), ctypes.c_void_p(), wintypes.LPWSTR()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        raise SecretStoreError("CURRENT_USER_TOKEN_UNAVAILABLE")
    try:
        length = wintypes.DWORD()
        advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(length))
        buffer = ctypes.create_string_buffer(length.value)
        if not advapi.GetTokenInformation(token, 1, buffer, length, ctypes.byref(length)):
            raise SecretStoreError("CURRENT_USER_SID_UNAVAILABLE")
        sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
        if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(sid_string)):
            raise SecretStoreError("CURRENT_USER_SID_UNAVAILABLE")
        sddl = "D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;" + sid_string.value + ")"
        if not advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, 1, ctypes.byref(descriptor), None
        ):
            raise SecretStoreError("SECRET_DACL_INVALID")
        if not advapi.SetFileSecurityW(str(path), 0x80000004, descriptor):
            raise SecretStoreError("SECRET_DACL_APPLY_FAILED")
    finally:
        if descriptor.value:
            kernel.LocalFree(descriptor)
        if sid_string:
            kernel.LocalFree(ctypes.cast(sid_string, wintypes.HLOCAL))
        kernel.CloseHandle(token)


class DPAPISecretStore:
    """Plaintext stays in transient execution memory, never ordinary persisted state.

    Injected protect/unprotect/ACL functions are explicit test/host seams; production
    defaults fail on non-Windows. They are never selected from a tool payload.
    """

    def __init__(
        self,
        root: Path,
        *,
        clock: Callable[[], float] = time.time,
        protect: Callable[[bytes], bytes] | None = None,
        unprotect: Callable[[bytes], bytes] | None = None,
        restrict: Callable[[Path], None] = protect_current_user_path,
    ):
        root = Path(root)
        if not root.is_absolute() or root.name != "secrets-v3" or root.parent.name != "v3":
            raise SecretStoreError("ISOLATED_V3_SECRET_ROOT_REQUIRED")
        self.root = root.resolve()
        self.clock, self.protect, self.unprotect = (
            clock,
            protect or (lambda raw: _dpapi(raw, decrypt=False)),
            unprotect or (lambda raw: _dpapi(raw, decrypt=True)),
        )
        self.restrict = restrict

    def _path(self, handle: str) -> Path:
        prefix = "secret://marvd-v3/"
        if not isinstance(handle, str) or not handle.startswith(prefix):
            raise SecretStoreError("SECRET_HANDLE_INVALID")
        identity = strict_uuid(handle[len(prefix) :])
        path = self.root / (identity + ".dpapi")
        if path.is_symlink() or path.resolve().parent != self.root:
            raise SecretStoreError("SECRET_PATH_ESCAPES_ROOT")
        return path

    def put(self, secret: bytes, *, ttl: float) -> dict:
        if type(secret) is not bytes or not 1 <= len(secret) <= MAX_SECRET_BYTES:
            raise SecretStoreError("SECRET_SIZE_INVALID")
        expires = self.clock() + positive_seconds(ttl)
        identity = str(uuid.uuid4())
        handle = "secret://marvd-v3/" + identity
        plaintext = canonical_bytes(
            {
                "schema_version": 1,
                "id": identity,
                "expires_at": expires,
                "value": base64.b64encode(secret).decode("ascii"),
            }
        )
        encrypted = self.protect(plaintext)
        if type(encrypted) is not bytes or not encrypted or len(encrypted) > 256 * 1024:
            raise SecretStoreError("SECRET_PROTECTION_FAILED")
        self.root.mkdir(parents=True, exist_ok=True)
        self.restrict(self.root)
        path = self._path(handle)
        with path.open("xb") as stream:
            self.restrict(path)
            stream.write(encrypted)
            stream.flush()
            os.fsync(stream.fileno())
        return {"handle": handle, "expires_at": expires}

    def _read(self, handle: str) -> dict:
        with self._path(handle).open("rb") as stream:
            encrypted = stream.read(256 * 1024 + 1)
        if len(encrypted) > 256 * 1024:
            raise SecretStoreError("SECRET_BLOB_TOO_LARGE")
        value = loads(self.unprotect(encrypted))
        if (
            not isinstance(value, dict)
            or set(value) != {"schema_version", "id", "expires_at", "value"}
            or value["schema_version"] != 1
            or handle != "secret://marvd-v3/" + value["id"]
        ):
            raise SecretStoreError("SECRET_BLOB_IDENTITY_MISMATCH")
        positive_seconds(value["expires_at"])
        if self.clock() >= value["expires_at"]:
            raise SecretStoreError("SECRET_EXPIRED")
        return value

    def describe(self, handle: str) -> dict:
        value = self._read(handle)
        return {"handle": handle, "expires_at": value["expires_at"]}

    def resolve(self, handle: str) -> bytes:
        value = self._read(handle)
        secret = base64.b64decode(value["value"], validate=True)
        if not 1 <= len(secret) <= MAX_SECRET_BYTES:
            raise SecretStoreError("SECRET_SIZE_INVALID")
        return secret

    def revoke(self, handle: str) -> None:
        self._path(handle).unlink(missing_ok=True)

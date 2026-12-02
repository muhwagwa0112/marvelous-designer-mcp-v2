"""Out-of-band, authenticated host bootstrap; no queue, install or key side effects."""

from __future__ import annotations

import hashlib
import os
import platform
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .codec import canonical_bytes, digest, loads, sign, verify
from .config_codec import absolute_path, compute_config_digest, load_bridge_config, read_secret
from .windows_paths import local_io_root

MAX_BOOTSTRAP_BYTES = 128 * 1024
LEGACY_PROFILE_VERSION = 3
CANDIDATE_PROFILE_VERSION = 4
CANDIDATE_PROFILE_TITLE = "MarvD MCP Candidate CDWO"
FINAL_CANDIDATE_PROFILE_TITLE = "MarvD MCP Final Candidate"
CANDIDATE_ACCEPTED_VERSIONS = (CANDIDATE_PROFILE_VERSION,)
LEGACY_PLUGIN_TITLE = "MarvD MCP Dispatcher v3"
PROFILE_FIELDS = frozenset({"version", "accepted_command_versions", "authority_root", "title"})


class BootstrapMismatch(ValueError):
    def __init__(self, reason: str, observed: dict[str, Any] | None = None):
        super().__init__(reason)
        self.reason_code = reason
        # Only authenticated receipts may be attached to a mismatch.
        self.observed = observed


def file_digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def atomic_record(path: Path, value: dict[str, Any]) -> None:
    raw = canonical_bytes(value)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name("." + path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def bootstrap_receipt_path(sidecar_path: str | Path, pid: int) -> Path:
    if type(pid) is not int or pid <= 0:
        raise ValueError("A concrete PID is required")
    sidecar = absolute_path(str(sidecar_path))
    return sidecar.parent / (sidecar.name + ".bootstrap") / (str(pid) + ".json")


def bootstrap_trigger_path(sidecar_path: str | Path, pid: int) -> Path:
    receipt = bootstrap_receipt_path(sidecar_path, pid)
    return receipt.with_name(str(pid) + ".bootstrap-request.json")


def verify_registered_wrapper(
    registration_path: str | Path,
    wrapper_path: str | Path,
    expected_sha256: str,
    plugin_title: str | None = None,
) -> None:
    """Read the host registry; never refresh or rewrite MD settings.

    The entry title is the one the wrapper's own bundle declares - the verified profile record of
    the candidate bundle, or the legacy title for a bundle without a profile record - so a candidate
    install is registered and checked under its own title instead of a hardcoded one.
    """
    with absolute_path(str(registration_path)).open("rb") as stream:
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise BootstrapMismatch("PLUGIN_REGISTRY_TOO_LARGE")
    # MD's own settings can carry a UTF-8 BOM.
    registry = loads(raw.decode("utf-8-sig"))
    entries = registry.get("plugins", []) if isinstance(registry, dict) else []
    title = plugin_title or bundle_title(Path(absolute_path(str(wrapper_path))).parent)
    matches = [
        entry
        for entry in entries
        if isinstance(entry, dict) and entry.get("m_PlugInTitle") == title
    ]
    wrapper = absolute_path(str(wrapper_path))
    if len(matches) != 1 or absolute_path(matches[0].get("m_SourcePath")) != wrapper:
        raise BootstrapMismatch("REGISTERED_WRAPPER_MISMATCH")
    if matches[0].get("m_SourceType") != "script" or file_digest(wrapper) != expected_sha256:
        raise BootstrapMismatch("REGISTERED_WRAPPER_HASH_MISMATCH")


def bundle_title(bundle_root: str | Path) -> str:
    """The registered entry title one bundle declares: its profile record, else the legacy title.

    ``verify_bundle`` authenticates that manifest digest separately before this is used for a
    decision; a bundle without a readable manifest is treated as the legacy host, never as a
    candidate that failed to declare itself.
    """
    manifest_path = Path(bundle_root) / "manifest.json"
    try:
        manifest = loads(manifest_path.read_bytes())
    except (OSError, ValueError):
        return LEGACY_PLUGIN_TITLE
    try:
        return bundled_profile(manifest).get("title") or LEGACY_PLUGIN_TITLE
    except BootstrapMismatch:
        return LEGACY_PLUGIN_TITLE


def prepare_bootstrap_trigger(
    sidecar_path: str | Path,
    *,
    process: dict[str, Any],
    wrapper_path: str | Path,
    bundle_id: str,
    expected_wrapper_sha256: str,
    registration_path: str | Path,
    lifetime_seconds: float = 30,
) -> dict[str, Any]:
    """Explicit bootstrap input preparation, distinct from the read-only probe.

    No plugin nonce is invented. The plugin echoes this signed challenge in its
    receipt and returns without looking at any inbox. Pending intents are never
    overwritten; a timed-out trigger is an uncertain delivery, not a retry grant.
    """
    import math

    if (
        isinstance(lifetime_seconds, bool)
        or not math.isfinite(lifetime_seconds)
        or not 0 < lifetime_seconds <= 60
    ):
        raise ValueError("Invalid bootstrap trigger lifetime")
    pid = process["pid"]
    config = load_bridge_config(sidecar_path)
    wrapper = absolute_path(str(wrapper_path))
    verify_bundle(wrapper.parent, bundle_id)
    verify_registered_wrapper(registration_path, wrapper, expected_wrapper_sha256)
    if config["plugin_bundle_sha256"] != bundle_id:
        raise BootstrapMismatch("BOOTSTRAP_BUNDLE_MISMATCH")
    identity = {key: process[key] for key in ("pid", "process_created_at", "executable_identity")}
    # Validate kernel identity without inventing a plugin session nonce.
    from .protocol import sha256, timestamp

    if type(pid) is not int or pid <= 0:
        raise ValueError("Invalid process PID")
    timestamp(identity["process_created_at"])
    sha256(identity["executable_identity"])
    ticket = {
        "schema_version": 1,
        "kind": "bootstrap_only",
        "challenge": str(uuid.uuid4()),
        "process": identity,
        "wrapper_path": str(wrapper),
        "wrapper_sha256": expected_wrapper_sha256,
        "bundle_id": bundle_id,
        "config_sha256": compute_config_digest(config),
        "expires_at": (datetime.now(UTC) + timedelta(seconds=lifetime_seconds)).isoformat(),
    }
    ticket["signature"] = sign(ticket, read_secret(config))
    path = bootstrap_trigger_path(sidecar_path, pid)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name("." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(canonical_bytes(ticket))
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, path)  # Atomic exclusive publication; no stale overwrite.
        except FileExistsError as collision:
            # The path belongs to a live intent: that is a pending delivery owned by MD, never a
            # retry grant, and it is reported as the same refusal the other readers raise.
            raise BootstrapMismatch("BOOTSTRAP_INTENT_STILL_PENDING") from collision
    finally:
        temporary.unlink(missing_ok=True)
    return ticket


def retire_expired_bootstrap_intent(
    sidecar_path: str | Path, *, pid: int, secret: bytes, now: float | None = None
) -> dict[str, Any] | None:
    """Archive an expired signed intent beside itself; never consume a live grant.

    A pending intent inside its lifetime is a live single-use challenge and is never
    renamed. Once expired, read_bootstrap_trigger already refuses it, so archiving
    cannot hide a possible delivery; it only frees the exclusive publication path,
    which previously required abandoning the whole deployment namespace.
    """
    from .protocol import timestamp

    path = bootstrap_trigger_path(sidecar_path, pid)
    if not path.is_file():
        return None
    with path.open("rb") as stream:
        raw = stream.read(MAX_BOOTSTRAP_BYTES + 1)
    if len(raw) > MAX_BOOTSTRAP_BYTES:
        raise BootstrapMismatch("BOOTSTRAP_INTENT_TOO_LARGE")
    ticket = loads(raw)
    if not isinstance(ticket, dict) or not verify(ticket, secret):
        raise BootstrapMismatch("BOOTSTRAP_INTENT_SIGNATURE_INVALID")
    expires_at = timestamp(ticket.get("expires_at"))
    moment = datetime.now(UTC).timestamp() if now is None else now
    if expires_at > moment:
        raise BootstrapMismatch("BOOTSTRAP_INTENT_STILL_PENDING")
    archived = path.with_name(
        path.name[: -len(".json")] + ".expired-" + str(uuid.uuid4()) + ".json"
    )
    if archived.exists():
        raise BootstrapMismatch("BOOTSTRAP_ARCHIVE_COLLISION")
    os.replace(path, archived)
    return {
        "path": str(path),
        "archived_path": str(archived),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw),
        "challenge": ticket.get("challenge"),
        "expires_at": ticket.get("expires_at"),
        "archived_at": moment,
        "expired": True,
        "consumed": False,
        "replay_allowed": False,
    }


def read_bootstrap_trigger(
    sidecar_path: str | Path,
    *,
    config: dict[str, Any],
    process: dict[str, Any],
    wrapper_path: str | Path,
    bundle_id: str,
    secret: bytes,
) -> dict[str, Any] | None:
    """Read the pending intent; an expired intent is refused, never retried."""
    path = bootstrap_trigger_path(sidecar_path, process["pid"])
    if not path.exists():
        return None
    with path.open("rb") as stream:
        raw = stream.read(MAX_BOOTSTRAP_BYTES + 1)
    if len(raw) > MAX_BOOTSTRAP_BYTES:
        raise BootstrapMismatch("BOOTSTRAP_INTENT_TOO_LARGE")
    ticket = loads(raw)
    if not isinstance(ticket, dict) or not verify(ticket, secret):
        raise BootstrapMismatch("BOOTSTRAP_INTENT_SIGNATURE_INVALID")
    expected = {
        "schema_version": 1,
        "kind": "bootstrap_only",
        "bundle_id": bundle_id,
        "config_sha256": compute_config_digest(config),
        "process": {
            key: process[key] for key in ("pid", "process_created_at", "executable_identity")
        },
        "wrapper_path": str(absolute_path(str(wrapper_path))),
        "wrapper_sha256": file_digest(absolute_path(str(wrapper_path))),
    }
    if set(ticket) != set(expected) | {"challenge", "expires_at", "signature"}:
        raise BootstrapMismatch("BOOTSTRAP_INTENT_FIELDS_INVALID")
    if any(ticket.get(key) != value for key, value in expected.items()):
        raise BootstrapMismatch("BOOTSTRAP_INTENT_MISMATCH")
    from .protocol import strict_uuid, timestamp

    strict_uuid(ticket["challenge"])
    if timestamp(ticket["expires_at"]) <= datetime.now(UTC).timestamp():
        raise BootstrapMismatch("BOOTSTRAP_INTENT_EXPIRED")
    return ticket


def observe_process_identity(pid: int) -> dict[str, Any]:
    """Windows kernel creation time and executable content hash; never PID substitutes."""
    if os.name != "nt":
        raise OSError("Windows process identity requires the Windows host")
    if type(pid) is not int or pid <= 0:
        raise ValueError("Invalid PID")
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel.GetProcessTimes.restype = wintypes.BOOL
    kernel.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        creation, exit_time, kernel_time, user_time = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(
            handle,
            ctypes.byref(creation),
            ctypes.byref(exit_time),
            ctypes.byref(kernel_time),
            ctypes.byref(user_time),
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        size = wintypes.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        ticks = (creation.dwHighDateTime << 32) | creation.dwLowDateTime
        created = datetime(1601, 1, 1, tzinfo=UTC) + timedelta(microseconds=ticks // 10)
        return {
            "pid": pid,
            "process_created_at": created.isoformat(),
            "executable_identity": file_digest(Path(buffer.value)),
            "executable_version": executable_version_resource(Path(buffer.value)),
            "executable_path": str(Path(buffer.value).resolve()),
        }
    finally:
        kernel.CloseHandle(handle)


def executable_version_resource(path: Path) -> str | None:
    """Read the actual Windows binary's fixed version using stdlib ctypes."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    version = ctypes.WinDLL("version", use_last_error=True)
    version.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    version.GetFileVersionInfoSizeW.restype = wintypes.DWORD
    version.GetFileVersionInfoW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
    ]
    version.GetFileVersionInfoW.restype = wintypes.BOOL
    version.VerQueryValueW.argtypes = [
        ctypes.c_void_p,
        wintypes.LPCWSTR,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.UINT),
    ]
    version.VerQueryValueW.restype = wintypes.BOOL
    handle = wintypes.DWORD()
    size = version.GetFileVersionInfoSizeW(str(path), ctypes.byref(handle))
    if not size:
        return None
    data = ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(str(path), 0, size, data):
        return None
    pointer, length = ctypes.c_void_p(), wintypes.UINT()
    if (
        not version.VerQueryValueW(data, "\\", ctypes.byref(pointer), ctypes.byref(length))
        or length.value < 52
    ):
        return None
    fields = ctypes.cast(pointer, ctypes.POINTER(wintypes.DWORD * 13)).contents
    if fields[0] != 0xFEEF04BD:
        return None
    return ".".join(
        str(value)
        for value in (fields[2] >> 16, fields[2] & 65535, fields[3] >> 16, fields[3] & 65535)
    )


def validate_instance(instance: Any) -> dict[str, Any]:
    fields = {"pid", "process_created_at", "executable_identity", "plugin_session_nonce"}
    if not isinstance(instance, dict) or set(instance) != fields:
        raise ValueError("Full plugin instance identity is required")
    if type(instance["pid"]) is not int or instance["pid"] <= 0:
        raise ValueError("Invalid PID")
    created = datetime.fromisoformat(instance["process_created_at"].replace("Z", "+00:00"))
    if created.tzinfo is None:
        raise ValueError("Creation time must carry timezone")
    if not re.fullmatch(r"[0-9a-f]{64}", instance["executable_identity"]):
        raise ValueError("Invalid executable digest")
    if str(uuid.UUID(instance["plugin_session_nonce"])) != instance["plugin_session_nonce"]:
        raise ValueError("Invalid plugin nonce")
    return dict(instance)


def bundled_profile(manifest: Any) -> dict[str, Any]:
    """Explicit install-profile branch on the verified bundle manifest (04.A, 04.F).

    A manifest without a profile record is the legacy v3 host. A candidate manifest records
    version=4, the accepted command versions and the installation authority root the kernel must
    match, so no incoming request can select either.
    """
    if not isinstance(manifest, dict):
        raise BootstrapMismatch("BUNDLE_MANIFEST_INVALID")
    profile = manifest.get("profile")
    if profile is None:
        return {
            "version": LEGACY_PROFILE_VERSION,
            "accepted_versions": (LEGACY_PROFILE_VERSION,),
            "authority_root": None,
            "title": None,
        }
    if not isinstance(profile, dict) or set(profile) != PROFILE_FIELDS:
        raise BootstrapMismatch("BUNDLE_PROFILE_INVALID")
    versions = profile["accepted_command_versions"]
    if not isinstance(versions, list) or not versions:
        raise BootstrapMismatch("BUNDLE_PROFILE_INVALID")
    if profile["version"] == CANDIDATE_PROFILE_VERSION:
        if (
            tuple(versions) != CANDIDATE_ACCEPTED_VERSIONS
            or profile["title"] not in {CANDIDATE_PROFILE_TITLE, FINAL_CANDIDATE_PROFILE_TITLE}
            or not isinstance(profile["authority_root"], str)
            or not profile["authority_root"].strip()
        ):
            raise BootstrapMismatch("BUNDLE_PROFILE_INVALID")
        return {
            "version": CANDIDATE_PROFILE_VERSION,
            "accepted_versions": tuple(versions),
            "authority_root": profile["authority_root"],
            "title": profile["title"],
        }
    if profile["version"] == LEGACY_PROFILE_VERSION and tuple(versions) == (
        LEGACY_PROFILE_VERSION,
    ):
        return {
            "version": LEGACY_PROFILE_VERSION,
            "accepted_versions": tuple(versions),
            "authority_root": None,
            "title": profile["title"],
        }
    raise BootstrapMismatch("BUNDLE_PROFILE_VERSION_UNSUPPORTED")


def verify_bundle(bundle_root: str | Path, bundle_id: str) -> dict[str, Any]:
    root = local_io_root(absolute_path(str(bundle_root)))
    with (root / "manifest.json").open("rb") as stream:
        raw = stream.read(MAX_BOOTSTRAP_BYTES + 1)
    if len(raw) > MAX_BOOTSTRAP_BYTES:
        raise BootstrapMismatch("BUNDLE_MANIFEST_TOO_LARGE")
    manifest = loads(raw)
    if not isinstance(manifest, dict) or digest(manifest) != bundle_id:
        raise BootstrapMismatch("BUNDLE_DIGEST_MISMATCH")
    if manifest.get("schema_version") != 1 or manifest.get("protocol_version") != 3:
        raise BootstrapMismatch("BUNDLE_PROTOCOL_MISMATCH")
    files = manifest.get("files")
    required = {
        "marvd_mcp_v3.py",
        "marvd_mcp_dispatcher.py",
        "shared/codec.py",
        "shared/config_codec.py",
        "shared/bootstrap.py",
        "shared/protocol.py",
        "ipc_v3.py",
        "state/db.py",
        "state/coordinator.py",
        "state/prepared.py",
        "results.py",
        "contracts/model.py",
        "contracts/return_rules.py",
        "docs_api/types.py",
        "native_bindings.json",
    }
    if not isinstance(files, dict) or not required.issubset(files):
        raise BootstrapMismatch("BUNDLE_FILES_MISSING")
    for relative, expected in files.items():
        target = (root / relative).resolve()
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise BootstrapMismatch("BUNDLE_FILE_DIGEST_INVALID")
        if root not in target.parents or file_digest(target) != expected:
            raise BootstrapMismatch("BUNDLE_FILE_MISMATCH")
    return manifest


def write_bootstrap_receipt(
    sidecar_path: str | Path,
    *,
    config: dict[str, Any],
    instance: dict[str, Any],
    wrapper_path: str | Path,
    bundle_id: str,
    md_build: Any,
    secret: bytes,
    challenge: str | None = None,
) -> dict[str, Any]:
    """Called by the actual plugin session, after identity and bundle verification."""
    validate_instance(instance)
    wrapper = absolute_path(str(wrapper_path))
    receipt = {
        "schema_version": 1,
        "protocol_version": 3,
        "sidecar_path": str(absolute_path(str(sidecar_path))),
        "state_root": config["state_root"],
        "queue_root": str(Path(config["state_root"]) / "queue"),
        "config_sha256": compute_config_digest(config),
        "bundle_id": bundle_id,
        "state_database": str(Path(config["state_root"]) / "state-v3.sqlite3"),
        "plugin_bundle_sha256": config["plugin_bundle_sha256"],
        "server_bundle_sha256": config["server_bundle_sha256"],
        "shared_codec_sha256": config["shared_codec_sha256"],
        "wrapper_path": str(wrapper),
        "wrapper_sha256": file_digest(wrapper),
        "python_version": platform.python_version(),
        "md_build": md_build,
        "instance": instance,
        "observed_at": datetime.now(UTC).isoformat(),
        "registration_verified": False,
        "bootstrap_challenge": challenge,
    }
    receipt["signature"] = sign(receipt, secret)
    atomic_record(bootstrap_receipt_path(sidecar_path, instance["pid"]), receipt)
    return receipt


def bootstrap_probe(
    sidecar_path: str | Path,
    *,
    pid: int,
    wrapper_path: str | Path,
    bundle_id: str,
    expected_instance: dict[str, Any] | None = None,
    max_age_seconds: float = 120,
    allow_development_overrides: bool = False,
    observed_process: dict[str, Any] | None = None,
    expected_challenge: str | None = None,
    expected_wrapper_sha256: str | None = None,
) -> dict[str, Any]:
    """Read a signed receipt independently of the queue. Does not trigger MD.

    Caller must additionally verify plugin registration and perform a signed runtime
    probe. ``observed_process`` is a host-adapter seam, never caller wire input.
    """
    import math

    if (
        isinstance(max_age_seconds, bool)
        or not math.isfinite(max_age_seconds)
        or max_age_seconds <= 0
    ):
        raise ValueError("Invalid receipt freshness bound")
    config = load_bridge_config(
        sidecar_path, allow_development_overrides=allow_development_overrides
    )
    secret = read_secret(config)
    with bootstrap_receipt_path(sidecar_path, pid).open("rb") as stream:
        raw = stream.read(MAX_BOOTSTRAP_BYTES + 1)
    if len(raw) > MAX_BOOTSTRAP_BYTES:
        raise BootstrapMismatch("BOOTSTRAP_TOO_LARGE")
    receipt = loads(raw)
    if not isinstance(receipt, dict) or not verify(receipt, secret):
        raise BootstrapMismatch("BOOTSTRAP_SIGNATURE_INVALID")
    expected = {
        "schema_version": 1,
        "protocol_version": 3,
        "sidecar_path": str(absolute_path(str(sidecar_path))),
        "state_root": config["state_root"],
        "queue_root": str(Path(config["state_root"]) / "queue"),
        "config_sha256": compute_config_digest(config),
        "bundle_id": bundle_id,
        "state_database": str(Path(config["state_root"]) / "state-v3.sqlite3"),
        "plugin_bundle_sha256": config["plugin_bundle_sha256"],
        "server_bundle_sha256": config["server_bundle_sha256"],
        "shared_codec_sha256": config["shared_codec_sha256"],
        "wrapper_path": str(absolute_path(str(wrapper_path))),
        "wrapper_sha256": file_digest(absolute_path(str(wrapper_path))),
    }
    if any(receipt.get(key) != value for key, value in expected.items()):
        raise BootstrapMismatch("BOOTSTRAP_CONFIG_OR_BUNDLE_MISMATCH", receipt)
    if expected_wrapper_sha256 is not None and receipt["wrapper_sha256"] != expected_wrapper_sha256:
        raise BootstrapMismatch("BOOTSTRAP_WRAPPER_HASH_MISMATCH", receipt)
    if expected_challenge is not None and receipt.get("bootstrap_challenge") != expected_challenge:
        raise BootstrapMismatch("BOOTSTRAP_CHALLENGE_MISMATCH", receipt)
    validate_instance(receipt.get("instance"))
    if receipt["instance"]["pid"] != pid or (
        expected_instance is not None and receipt["instance"] != expected_instance
    ):
        raise BootstrapMismatch("BOOTSTRAP_INSTANCE_MISMATCH", receipt)
    observed = observed_process if observed_process is not None else observe_process_identity(pid)
    if any(
        receipt["instance"][key] != observed.get(key)
        for key in ("pid", "process_created_at", "executable_identity")
    ):
        raise BootstrapMismatch("BOOTSTRAP_PROCESS_MISMATCH", receipt)
    timestamp = datetime.fromisoformat(receipt["observed_at"].replace("Z", "+00:00"))
    if timestamp.tzinfo is None:
        raise BootstrapMismatch("BOOTSTRAP_TIME_INVALID", receipt)
    age = (datetime.now(UTC) - timestamp).total_seconds()
    resident = None
    if age > max_age_seconds:
        from .pump_protocol import pump_path, read_pump

        resident = read_pump(
            pump_path(Path(config["state_root"]), pid),
            secret=secret,
            identity=receipt["instance"],
            bundle_id=bundle_id,
        )
    if age < -5 or (age > max_age_seconds and resident is None):
        raise BootstrapMismatch("BOOTSTRAP_STALE", receipt)
    verify_bundle(Path(wrapper_path).resolve().parent, bundle_id)
    return receipt

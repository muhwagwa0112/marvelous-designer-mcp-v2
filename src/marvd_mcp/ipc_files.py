"""Common queue file mechanics shared by the v3 and v4 transports (N02 / 04.F).

Both protocols publish immutable envelopes with an atomic no-clobber link, read them strictly and
quarantine anything they refuse instead of deleting it. Only these mechanics are shared: the v3
contract stays exactly as it is and the v4 contract never falls back to it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from .shared.codec import canonical_bytes
from .shared.command_v4 import parse_strict_json
from .shared.protocol import InstanceIdentity, ProtocolError, strict_uuid

DEFAULT_MAX_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True)
class QueuePaths:
    """root must be the bootstrapped, dedicated queue root (never the v2 root)."""

    root: Path
    instance: InstanceIdentity

    def __post_init__(self):
        object.__setattr__(self, "root", Path(self.root).resolve())
        if not isinstance(self.instance, InstanceIdentity):
            raise ValueError("Full instance identity required")

    @property
    def base(self) -> Path:
        return self.root / self.instance.key

    @property
    def inbox(self) -> Path:
        return self.base / "inbox"

    @property
    def processing(self) -> Path:
        return self.base / "processing"

    @property
    def responses(self) -> Path:
        return self.base / "responses"

    @property
    def markers(self) -> Path:
        return self.base / "markers"

    @property
    def quarantine(self) -> Path:
        return self.base / "quarantine"

    def ensure(self) -> None:
        for directory in (
            self.inbox,
            self.processing,
            self.responses,
            self.markers,
            self.quarantine,
        ):
            directory.mkdir(parents=True, exist_ok=True)
            if not directory.resolve().is_relative_to(self.root):
                raise ProtocolError("Queue directory escapes configured root")

    def file(self, area: str, request_id: str, suffix: str = ".json") -> Path:
        strict_uuid(request_id)
        if area not in {"inbox", "processing", "responses", "markers", "quarantine"}:
            raise ProtocolError("Unknown queue area")
        if suffix not in {".json", ".claimed.json", ".native_started.json"}:
            raise ProtocolError("Invalid marker suffix")
        path = getattr(self, area) / (request_id + suffix)
        if path.is_symlink() or not path.resolve().is_relative_to(self.root):
            raise ProtocolError("Queue path escapes configured root")
        return path


def sync_directory(directory: Path) -> None:
    # POSIX directory durability when available; Windows file bytes use fsync.
    if hasattr(os, "O_DIRECTORY"):
        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def publish(path: Path, value: dict[str, Any], *, max_bytes: int = DEFAULT_MAX_BYTES) -> None:
    """Atomic no-clobber publication of one immutable envelope."""
    data = canonical_bytes(value)
    if len(data) > max_bytes:
        raise ProtocolError("Envelope exceeds size limit")
    temporary = path.parent / ("." + str(uuid4()) + ".tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
        sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def read_envelope(path: Path, *, max_bytes: int = DEFAULT_MAX_BYTES) -> dict[str, Any]:
    """Strict read: symlinks, oversize, duplicate keys and non-finite numbers are refused."""
    if path.is_symlink():
        raise ProtocolError("Symlink envelope rejected")
    with path.open("rb") as stream:
        data = stream.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ProtocolError("Envelope exceeds size limit")
    return dict(parse_strict_json(data))


def compare_bytes(path: Path, value: dict[str, Any]) -> bool:
    """True when the published file is byte-identical to the envelope we would write."""
    return path.is_file() and path.read_bytes() == canonical_bytes(value)


def quarantine(root: Path, path: Path) -> Path:
    """Move a rejected file aside, preserving its bytes and never overwriting a rejection."""
    target = root / (path.name + "." + str(uuid4()) + ".rejected")
    target.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            os.link(path, target)
        except FileNotFoundError:
            # The source vanished between the check and the link: another invocation already moved
            # it aside. The goal of this call (the file is out of its original area) is met, and a
            # cleanup must not abort the work that was running.
            return target
        path.unlink()
        sync_directory(target.parent)
    return target

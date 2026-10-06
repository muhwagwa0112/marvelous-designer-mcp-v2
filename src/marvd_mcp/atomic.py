from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

# Windows refuses to replace or open a file while another handle has it open (a
# sharing violation, surfaced as PermissionError). Job and state files are read by
# pollers in other threads and processes, so both sides retry briefly instead of
# failing; otherwise a worker's status write is lost and its job stays queued.
SHARING_RETRY_SECONDS = 5.0


def _retry_sharing(operation):
    deadline = time.monotonic() + SHARING_RETRY_SECONDS
    delay = 0.002
    while True:
        try:
            return operation()
        except PermissionError:
            if os.name != "nt" or time.monotonic() >= deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.05)


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")


def atomic_write_bytes(path: Path, data: bytes, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, mode)
        _retry_sharing(lambda: os.replace(temp_path, path))
    finally:
        temp_path.unlink(missing_ok=True)


def atomic_write_json(path: Path, value: Any) -> None:
    atomic_write_bytes(path, canonical_json_bytes(value))


def read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    try:
        text = _retry_sharing(lambda: path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    return json.loads(text)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

"""Instance-bound runtime discovery; presence is never an effect receipt."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .shared.codec import canonical_bytes

WRAPPER_SCHEMA = 1


def digest(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def file_digest(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def plugin_build_digest(dispatcher: Path, shared: Path) -> str:
    return digest(
        {
            "dispatcher": file_digest(dispatcher),
            "shared": {
                p.name: file_digest(p)
                for p in sorted(shared.glob("*"))
                if p.suffix == ".py" or p.name == "installed_physical_calibration.json"
            },
        }
    )


def stamp_manifest(manifest: dict, identity: dict) -> dict:
    if not isinstance(manifest.get("modules"), dict):
        raise ValueError("RUNTIME_CATALOG_MODULES_REQUIRED")
    result = dict(manifest)
    result["runtime_cache"] = {
        "schema": WRAPPER_SCHEMA,
        "identity": dict(identity),
        "catalog_sha256": digest(manifest["modules"]),
    }
    return result


def matches_manifest(manifest: Any, identity: dict) -> bool:
    if not isinstance(manifest, dict) or not isinstance(manifest.get("modules"), dict):
        return False
    cache = manifest.get("runtime_cache", {})
    return bool(
        isinstance(cache, dict)
        and cache.get("schema") == WRAPPER_SCHEMA
        and cache.get("identity") == identity
        and cache.get("catalog_sha256") == digest(manifest["modules"])
    )

"""Strict, stdlib-only v3 sidecar contract. Reading never provisions state or keys."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .codec import canonical_bytes, digest, loads

MAX_CONFIG_BYTES = 64 * 1024
CONFIG_FIELDS = frozenset(
    {
        "schema_version",
        "protocol_version",
        "profile_id",
        "state_root",
        "artifact_roots",
        "secret_ref",
        "server_bundle_sha256",
        "plugin_bundle_sha256",
        "shared_codec_sha256",
    }
)


def absolute_path(value: Any) -> Path:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("Expected a nonempty absolute host path")
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("Relative paths and parent traversal are forbidden")
    return path.resolve()


def validate_bridge_config(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != CONFIG_FIELDS:
        raise ValueError("Invalid bridge sidecar fields")
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise ValueError("Unsupported config schema")
    if type(value["protocol_version"]) is not int or value["protocol_version"] != 3:
        raise ValueError("Only protocol 3 is accepted")
    profile = value["profile_id"]
    if not isinstance(profile, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", profile):
        raise ValueError("Invalid capability profile")
    result = dict(value)
    state = absolute_path(value["state_root"])
    # Namespace isolation is part of this bounded installation format.
    if state.name.lower() != "v3":
        raise ValueError("State root must end in v3; legacy state is never reused")
    result["state_root"] = str(state)
    roots = value["artifact_roots"]
    if not isinstance(roots, list) or not roots:
        raise ValueError("At least one artifact root is required")
    normalized = [absolute_path(item) for item in roots]
    if len(set(normalized)) != len(normalized):
        raise ValueError("Duplicate artifact roots")
    for root in normalized:
        if root == state or root in state.parents or state in root.parents:
            raise ValueError("Artifact roots must not overlap internal state")
    result["artifact_roots"] = sorted(str(item) for item in normalized)
    reference = value["secret_ref"]
    if not isinstance(reference, str) or not reference.startswith("file:"):
        raise ValueError(
            "This host bridge requires an installer-provisioned file: secret reference"
        )
    key = absolute_path(reference[5:])
    if key != state / "secret-v3.bin":
        raise ValueError("Key must be the distinct v3 state/secret-v3.bin")
    result["secret_ref"] = "file:" + str(key)
    for name in ("server_bundle_sha256", "plugin_bundle_sha256", "shared_codec_sha256"):
        if not isinstance(value[name], str) or not re.fullmatch(r"[0-9a-f]{64}", value[name]):
            raise ValueError("Invalid bundle digest")
    canonical_bytes(result)
    return result


def load_bridge_config(
    path: str | Path,
    *,
    allow_development_overrides: bool = False,
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    sidecar = absolute_path(str(path))
    with sidecar.open("rb") as handle:
        raw = handle.read(MAX_CONFIG_BYTES + 1)
    if len(raw) > MAX_CONFIG_BYTES:
        raise ValueError("Sidecar exceeds size limit")
    config = validate_bridge_config(loads(raw))
    environment = os.environ if environ is None else environ
    for variable in ("MARVD_MCP_STATE", "MARVD_MCP_V3_STATE"):
        if variable in environment:
            if not allow_development_overrides:
                raise ValueError("Development environment overrides require explicit opt-in")
            if absolute_path(environment[variable]) != Path(config["state_root"]):
                raise ValueError("Environment conflicts with signed sidecar configuration")
    return config


def compute_config_digest(config: Mapping[str, Any]) -> str:
    return digest(validate_bridge_config(dict(config)))


def read_secret(config: Mapping[str, Any]) -> bytes:
    """Read the preprovisioned key; never create, repair or regenerate it."""
    normalized = validate_bridge_config(dict(config))
    path = Path(normalized["secret_ref"][5:])
    with path.open("rb") as handle:
        secret = handle.read(4097)
    if not 32 <= len(secret) <= 4096:
        raise ValueError("Invalid v3 key size")
    return secret

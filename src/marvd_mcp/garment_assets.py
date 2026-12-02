"""Observe explicitly declared garment source bytes without importing into MD.

Hashes establish the input file version only. They establish neither material
appearance/physics semantics nor native assignment or consumer equivalence.
"""

from __future__ import annotations

import hashlib
import stat
from pathlib import Path

MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024 * 1024
MAX_FILES = 1024


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _observe(path, *, remaining):
    supplied = Path(path)
    if not supplied.is_absolute():
        raise ValueError("GARMENT_ASSET_ABSOLUTE_PATH_REQUIRED")
    resolved = supplied.resolve(strict=True)
    before = resolved.stat()
    if not stat.S_ISREG(before.st_mode) or before.st_size <= 0:
        raise ValueError("GARMENT_ASSET_NONEMPTY_REGULAR_FILE_REQUIRED")
    limit = min(MAX_FILE_BYTES, remaining)
    if before.st_size > limit:
        raise ValueError("GARMENT_ASSET_OBSERVATION_SIZE_LIMIT")
    checksum, size = hashlib.sha256(), 0
    with resolved.open("rb") as stream:
        import os

        opened = os.fstat(stream.fileno())
        if _identity(opened) != _identity(before):
            raise ValueError("GARMENT_ASSET_CHANGED_DURING_OBSERVATION")
        while block := stream.read(min(1024 * 1024, limit - size + 1)):
            size += len(block)
            if size > limit:
                raise ValueError("GARMENT_ASSET_OBSERVATION_SIZE_LIMIT")
            checksum.update(block)
        if _identity(os.fstat(stream.fileno())) != _identity(before):
            raise ValueError("GARMENT_ASSET_CHANGED_DURING_OBSERVATION")
    if (
        size != before.st_size
        or _identity(resolved.stat()) != _identity(before)
        or supplied.resolve(strict=True) != resolved
    ):
        raise ValueError("GARMENT_ASSET_CHANGED_DURING_OBSERVATION")
    return {"resolved_path": str(resolved), "size": size, "sha256": checksum.hexdigest()}


def observe_garment_assets(spec):
    """Read every declared material/texture version before a cached plan is reused.

    No fallback assets, path relocation, native calls, or writes. A future native
    adapter must hold/recheck these versions when it actually consumes the files.
    """
    assets, diagnostics, observed = [], [], {}
    remaining = MAX_TOTAL_BYTES
    count = sum(1 + len(material.textures) for material in spec.materials)
    if count > MAX_FILES:
        return {
            "assets": [],
            "diagnostics": [
                {
                    "feature": "materials.sources",
                    "target": spec.garment_id,
                    "reason_code": "GARMENT_ASSET_OBSERVATION_COUNT_LIMIT",
                }
            ],
        }
    for material in spec.materials:
        declarations = [("material", material.asset_path, material.asset_sha256, None)]
        declarations.extend(
            ("texture", texture.path, texture.sha256, texture) for texture in material.textures
        )
        for role, path, expected, texture in declarations:
            row = {
                "material_id": material.id,
                "role": role,
                "path": path,
                "expected_sha256": expected,
                "availability": "unavailable",
                "native_verified": False,
                "validation_scope": "declared_source_bytes_only",
            }
            if texture is not None:
                row.update(
                    semantic=texture.semantic,
                    color_space=texture.color_space,
                    tangent_convention=texture.tangent_convention,
                )
            try:
                # Same literal source path is read once per observation, even
                # when multiple panels/materials declare the same bytes.
                if path not in observed:
                    value = _observe(path, remaining=remaining)
                    observed[path] = value
                    remaining -= value["size"]
                row.update(observed[path], availability="observed")
                if row["sha256"] != expected:
                    raise ValueError("GARMENT_ASSET_SOURCE_HASH_CHANGED")
                row["declared_hash_matched"] = True
            except (ValueError, OSError, RuntimeError) as error:
                reason = (
                    str(error)
                    if isinstance(error, ValueError)
                    else (
                        "GARMENT_ASSET_SOURCE_MISSING"
                        if isinstance(error, FileNotFoundError)
                        else "GARMENT_ASSET_SOURCE_UNREADABLE"
                    )
                )
                row.update(reason_code=reason, declared_hash_matched=False)
                diagnostics.append(
                    {
                        "feature": "materials." + role + ".source",
                        "target": material.id,
                        "reason_code": reason,
                        "path": path,
                    }
                )
            assets.append(row)
    return {"assets": assets, "diagnostics": diagnostics}

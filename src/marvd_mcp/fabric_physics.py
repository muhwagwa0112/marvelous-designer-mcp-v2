"""Read and write the physical properties stored inside MD fabric files (.zfab).

The MD Python API has no setters for fabric physics (bending, stretch, buckling, density,
thickness ...), and exporting a library (CLO-SET) fabric to .jfab opens a blocking dialog.
A .zfab is an optional header followed by a ZIP whose *.fab entry is a flat run of
`name` + little-endian float32 records with no separator: the byte after a name is the first
byte of its float and is often an ASCII letter, so names must be matched exactly (longest
first) rather than with a "next byte is not a letter" rule. Files carry up to three property
blocks; edits apply to every block. Measured on MD 2026.1 presets.
"""

from __future__ import annotations

import hashlib
import io
import math
import os
import struct
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from .lock import InterProcessLock

# friendly field -> native keys (V2 presets carry v1 and *_v2 sets; MD reads the *_v2 ones)
FIELDS: dict[str, tuple[str, ...]] = {
    "bending_weft": ("fBuK", "fBuK_v2"),
    "bending_warp": ("fBvK", "fBvK_v2"),
    "bending_bias": ("fBhK", "fBLeftShearK", "fBLeftShearK_v2", "fBRightShearK_v2"),
    "stretch_weft": ("fSuK",),
    "stretch_warp": ("fSvK",),
    "shear": ("fHK", "fLeftShearK", "fLeftShearK_v2", "fRightShearK_v2"),
    "buckling_ratio": ("fBuLR", "fBvLR", "fBhLR", "fBLeftShearLR"),
    "buckling_stiffness": (
        "fBucklingStiffnessU",
        "fBucklingStiffnessV",
        "fBucklingStiffnessH",
        "fBucklingStiffnessLeftShear",
    ),
    "thickness_mm": ("fThickness",),
    "density_gsm": ("fDensity",),  # stored as g/mm^2; exposed as g/m^2
    "friction": ("fFriction",),
    "internal_damping": ("fIDS",),
}
SCALABLE = {
    "bending_weft",
    "bending_warp",
    "bending_bias",
    "stretch_weft",
    "stretch_warp",
    "shear",
    "density_gsm",
}
GROUPS = {  # scale shortcuts
    "bending": ("bending_weft", "bending_warp", "bending_bias"),
    "stretch": ("stretch_weft", "stretch_warp", "shear"),
}
ALL_KEYS = tuple(sorted({key for keys in FIELDS.values() for key in keys}, key=len, reverse=True))
# Longer unrelated keys present in CLO/MD .fab payloads whose prefix overlaps ALL_KEYS.
_EXCLUDED_LONGER_KEYS = ("fThicknessDensity",)
DENSITY_SCALE = 1e6
PHYSICS_SCHEMA = "clo-fab-v11-v2-records"
_CORE_KEYS = {"fBuK", "fBvK", "fSuK", "fSvK", "fHK", "fThickness", "fDensity"}


def _positions(data: bytes, key: str) -> list[int]:
    """Offsets of the float after `key`, skipping places where a longer known key starts."""
    raw = key.encode()
    longer = [
        other.encode()
        for other in (*ALL_KEYS, *_EXCLUDED_LONGER_KEYS)
        if other != key and other.startswith(key)
    ]
    found, index = [], data.find(raw)
    while index != -1:
        if not any(data.startswith(item, index) for item in longer):
            found.append(index + len(raw))
        index = data.find(raw, index + 1)
    return found


def _open_fab(raw: bytes, label: object) -> tuple[bytes, zipfile.ZipFile, str]:
    start = raw.find(b"PK\x03\x04")
    if start < 0:
        raise ValueError(f"{label} is not a zfab (no zip payload)")
    archive = zipfile.ZipFile(io.BytesIO(raw))
    names = [name for name in archive.namelist() if name.endswith(".fab")]
    if len(names) != 1:
        archive.close()
        raise ValueError(f"{label} must contain exactly one .fab entry, found {names}")
    return raw[:start], archive, names[0]


def _fab(path: Path) -> tuple[bytes, zipfile.ZipFile, str]:
    return _open_fab(path.read_bytes(), path)


def _raw_physics(data: bytes) -> dict[str, list[float]]:
    raw = {}
    for key in ALL_KEYS:
        positions = _positions(data, key)
        if any(position + 4 > len(data) for position in positions):
            raise ValueError("FABRIC_PHYSICS_RECORD_TRUNCATED:" + key)
        if positions:
            raw[key] = [struct.unpack_from("<f", data, position)[0] for position in positions]
    return raw


def _require_schema(prefix: bytes, data: bytes, raw: dict) -> None:
    # This is the measured bundled V2 preset format, not a general binary parser.
    # Unknown headers/versions/layouts remain readable but cannot be patched.
    if (
        len(prefix) < 20
        or prefix[:16] != b" FAB        CLO "
        or struct.unpack_from("<I", prefix, 16)[0] != 11
        or not raw.keys() >= _CORE_KEYS
        or not {"fBuK_v2", "fBvK_v2"} <= raw.keys()
        or any(
            not 1 <= len(values) <= (4 if key == "fDensity" else 3)
            for key, values in raw.items()
        )
    ):
        raise ValueError("FABRIC_PHYSICS_SCHEMA_UNAVAILABLE")
    if any(position + 4 > len(data) for key in raw for position in _positions(data, key)):
        raise ValueError("FABRIC_PHYSICS_SCHEMA_UNAVAILABLE")


def read_physics(path: str | Path) -> dict[str, Any]:
    """Friendly physics fields (first block) plus every block's raw values per native key."""
    _prefix, archive, fab = _fab(Path(path))
    with archive:
        data = archive.read(fab)
    raw = _raw_physics(data)
    return {"fields": _friendly_fields(raw), "raw": raw}


def _friendly_fields(raw: dict[str, list[float]]) -> dict[str, float]:
    fields = {}
    for name, keys in FIELDS.items():
        values = [raw[key][0] for key in keys if raw.get(key)]
        if values:
            value = values[-1]  # *_v2 key when present
            fields[name] = value * DENSITY_SCALE if name == "density_gsm" else value
    return fields


def _number(value: object, label: str) -> float:
    if type(value) not in (int, float):
        raise ValueError(label + " must be a finite number")
    try:
        numeric = float(value)
    except (ValueError, OverflowError) as error:
        raise ValueError(label + " must be a finite number") from error
    if not math.isfinite(numeric):
        raise ValueError(label + " must be a finite number")
    return numeric


def _physical_value(field: str, value: object) -> float:
    numeric = _number(value, field)
    if field in {"buckling_ratio", "buckling_stiffness"}:
        if not 0 <= numeric <= 1:
            raise ValueError(field + " is a fraction 0..1")
    elif numeric < 0:
        raise ValueError(field + " must be non-negative")
    try:
        packed = struct.unpack("<f", struct.pack("<f", numeric))[0]
    except (struct.error, OverflowError) as error:
        raise ValueError(field + " cannot be represented as finite float32") from error
    if not math.isfinite(packed) or (numeric != 0 and packed == 0):
        raise ValueError(field + " cannot be represented as finite nonzero float32")
    return numeric


def plan_edit(
    current: dict[str, list[float]],
    set_values: dict[str, float] | None,
    scale: dict[str, float] | None,
) -> dict[str, float]:
    """Native key -> new value. set_values uses friendly fields; scale multiplies scalable
    fields (or the groups 'bending' / 'stretch')."""
    out: dict[str, float] = {}
    for field, keys in FIELDS.items():
        for key in keys:
            for value in current.get(key, []):
                _physical_value(field, value)
    for name, factor in (scale or {}).items():
        factor = _number(factor, "scale factor")
        if factor < 0:
            raise ValueError("scale factor must be non-negative")
        names = GROUPS.get(name, (name,))
        for field in names:
            if field not in SCALABLE:
                raise ValueError(
                    f"cannot scale {field}; scalable: {sorted(SCALABLE | set(GROUPS))}"
                )
            for key in FIELDS[field]:
                if current.get(key):
                    product = current[key][0] * factor
                    if current[key][0] != 0 and factor != 0 and product == 0:
                        raise ValueError(field + " underflows during scaling")
                    out[key] = _physical_value(field, product)
    for name, value in (set_values or {}).items():
        if name not in FIELDS:
            raise ValueError(f"unknown physics field {name}; known: {sorted(FIELDS)}")
        value = _number(value, name)
        native = value / DENSITY_SCALE if name == "density_gsm" else value
        if value != 0 and native == 0:
            raise ValueError(name + " underflows during unit conversion")
        native = _physical_value(name, native)
        for key in FIELDS[name]:
            if current.get(key):
                out[key] = native
    if not out:
        raise ValueError("nothing to change: no requested field exists in this fabric")
    return out


def write_physics(
    source: str | Path,
    target: str | Path,
    set_values: dict[str, float] | None = None,
    scale: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Write a copy of `source` with edited physics to `target`; returns before/after fields."""
    source, target = Path(source).resolve(), Path(target).resolve()
    if source == target or (target.exists() and source.samefile(target)):
        raise ValueError("FABRIC_SOURCE_OVERWRITE_REFUSED: choose a variant target")
    source_bytes = source.read_bytes()
    source_hash = hashlib.sha256(source_bytes).hexdigest()
    expected_target = hashlib.sha256(target.read_bytes()).hexdigest() if target.exists() else None
    prefix, archive, fab = _open_fab(source_bytes, source)
    data = archive.read(fab)
    raw = _raw_physics(data)
    try:
        _require_schema(prefix, data, raw)
        values = plan_edit(raw, set_values, scale)
    except BaseException:
        archive.close()
        raise
    before = {"fields": _friendly_fields(raw), "raw": raw}
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_name = "fabric-" + hashlib.sha256(os.path.normcase(str(target)).encode()).hexdigest()
    temporary = None
    try:
        with archive, InterProcessLock(lock_name, directory=target.parent / ".marvd-locks"):
            with tempfile.NamedTemporaryFile(
                mode="w+b",
                prefix=f".{target.name}.",
                suffix=".tmp",
                dir=target.parent,
                delete=False,
            ) as handle:
                temporary = Path(handle.name)
                handle.write(prefix)
                with zipfile.ZipFile(handle, "w", zipfile.ZIP_DEFLATED) as out:
                    for info in archive.infolist():
                        data = archive.read(info.filename)
                        if info.filename == fab:
                            edited = bytearray(data)
                            for key, value in values.items():
                                for position in _positions(data, key):
                                    edited[position : position + 4] = struct.pack("<f", value)
                            data = bytes(edited)
                        out.writestr(info, data)
                handle.flush()
                os.fsync(handle.fileno())
            after = read_physics(temporary)
            target_hash = hashlib.sha256(temporary.read_bytes()).hexdigest()
            if hashlib.sha256(source.read_bytes()).hexdigest() != source_hash:
                raise ValueError("FABRIC_SOURCE_CHANGED")
            observed_target = (
                hashlib.sha256(target.read_bytes()).hexdigest() if target.exists() else None
            )
            if observed_target != expected_target:
                raise ValueError("FABRIC_TARGET_CHANGED")
            temporary.replace(target)
            temporary = None
    finally:
        archive.close()
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {
        "source": str(source),
        "target": str(target),
        "before": before["fields"],
        "after": after["fields"],
        "native_keys_changed": sorted(values),
        "source_sha256": source_hash,
        "target_sha256": target_hash,
        "physics_schema": PHYSICS_SCHEMA,
    }

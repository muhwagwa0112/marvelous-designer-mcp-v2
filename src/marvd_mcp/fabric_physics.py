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

import struct
import zipfile
from pathlib import Path
from typing import Any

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
DENSITY_SCALE = 1e6


def _positions(data: bytes, key: str) -> list[int]:
    """Offsets of the float after `key`, skipping places where a longer known key starts."""
    raw = key.encode()
    longer = [other.encode() for other in ALL_KEYS if other != key and other.startswith(key)]
    found, index = [], data.find(raw)
    while index != -1:
        if not any(data.startswith(item, index) for item in longer):
            found.append(index + len(raw))
        index = data.find(raw, index + 1)
    return found


def _fab(path: Path) -> tuple[bytes, zipfile.ZipFile, str]:
    raw = path.read_bytes()
    start = raw.find(b"PK\x03\x04")
    if start < 0:
        raise ValueError(f"{path} is not a zfab (no zip payload)")
    archive = zipfile.ZipFile(path)
    names = [name for name in archive.namelist() if name.endswith(".fab")]
    if len(names) != 1:
        raise ValueError(f"{path} must contain exactly one .fab entry, found {names}")
    return raw[:start], archive, names[0]


def read_physics(path: str | Path) -> dict[str, Any]:
    """Friendly physics fields (first block) plus every block's raw values per native key."""
    _prefix, archive, fab = _fab(Path(path))
    with archive:
        data = archive.read(fab)
    raw = {
        key: [struct.unpack("<f", data[p : p + 4])[0] for p in _positions(data, key)]
        for key in ALL_KEYS
    }
    fields = {}
    for name, keys in FIELDS.items():
        values = [raw[key][0] for key in keys if raw.get(key)]
        if values:
            value = values[-1]  # *_v2 key when present
            fields[name] = value * DENSITY_SCALE if name == "density_gsm" else value
    return {"fields": fields, "raw": {k: v for k, v in raw.items() if v}}


def plan_edit(
    current: dict[str, list[float]],
    set_values: dict[str, float] | None,
    scale: dict[str, float] | None,
) -> dict[str, float]:
    """Native key -> new value. set_values uses friendly fields; scale multiplies scalable
    fields (or the groups 'bending' / 'stretch')."""
    out: dict[str, float] = {}
    for name, factor in (scale or {}).items():
        names = GROUPS.get(name, (name,))
        for field in names:
            if field not in SCALABLE:
                raise ValueError(
                    f"cannot scale {field}; scalable: {sorted(SCALABLE | set(GROUPS))}"
                )
            for key in FIELDS[field]:
                if current.get(key):
                    out[key] = current[key][0] * float(factor)
    for name, value in (set_values or {}).items():
        if name not in FIELDS:
            raise ValueError(f"unknown physics field {name}; known: {sorted(FIELDS)}")
        native = float(value) / DENSITY_SCALE if name == "density_gsm" else float(value)
        if name in {"buckling_ratio", "buckling_stiffness"} and not 0.0 <= native <= 1.0:
            raise ValueError(f"{name} is a fraction 0..1")
        if name in {"thickness_mm", "density_gsm", "friction"} and native < 0:
            raise ValueError(f"{name} must be non-negative")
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
    source, target = Path(source), Path(target)
    before = read_physics(source)
    values = plan_edit(before["raw"], set_values, scale)
    prefix, archive, fab = _fab(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.tmp")
    with archive, open(temporary, "wb") as handle:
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
    temporary.replace(target)
    after = read_physics(target)
    return {
        "source": str(source),
        "target": str(target),
        "before": before["fields"],
        "after": after["fields"],
        "native_keys_changed": sorted(values),
    }

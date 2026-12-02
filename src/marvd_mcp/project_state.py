"""Read per-pattern simulation state from a saved MD project (.zprj / .zpac), without MD.

The Python API has no getter for freeze, pressure or active state (and tack/pressure have no
setter at all), but a saved project stores them. Layout (measured on MD 2026.1.149):
a .zprj is a header + ZIP holding `<name>.zpac`; a .zpac is a header + ZIP holding a binary
`<name>.pac` of typed `name + value` records (float32 / int32 little-endian, bool = 1 byte).
Each pattern has one property block starting at `fPressure`, followed by `fLu`, `fLv`,
`iLayer`, `bActive`, `bSolidified`, `bFreeze`, `fAdditionalCollisionThickness`; the pattern's
`qsName ... qsTrimTypeUTF8` record is the nearest one *before* its block. Validated 53/53 on
a scene with known frozen/solidified/layer/collision settings. Read-only by design.
"""

from __future__ import annotations

import bisect
import io
import re
import struct
import zipfile
from pathlib import Path
from typing import Any

FIELDS: tuple[tuple[str, str, str], ...] = (
    ("pressure", "fPressure", "f"),
    ("shrinkage_weft_pct", "fLu", "f%"),
    ("shrinkage_warp_pct", "fLv", "f%"),
    ("layer", "iLayer", "i"),
    ("active", "bActive", "b"),
    ("solidified", "bSolidified", "b"),
    ("frozen", "bFreeze", "b"),
    ("collision_thickness_mm", "fAdditionalCollisionThickness", "f"),
)
_NAME = re.compile(rb"qsName((?:(?!qsName).){1,400}?)qsTrimTypeUTF8", re.S)
MAX_PAC_BYTES = 1 << 30


def _zip_payload(raw: bytes, what: str) -> zipfile.ZipFile:
    start = raw.find(b"PK\x03\x04")
    if start < 0:
        raise ValueError(f"{what} has no ZIP payload")
    return zipfile.ZipFile(io.BytesIO(raw[start:]))


def read_pac(path: str | Path) -> bytes:
    path = Path(path)
    raw = path.read_bytes()
    archive = _zip_payload(raw, path.name)
    names = archive.namelist()
    if path.suffix.lower() == ".zprj":
        zpac = next((n for n in names if n.lower().endswith(".zpac")), None)
        if zpac is None:
            raise ValueError("project has no .zpac garment package")
        archive = _zip_payload(archive.read(zpac), zpac)
        names = archive.namelist()
    pac = next((n for n in names if n.lower().endswith(".pac")), None)
    if pac is None:
        raise ValueError("garment package has no .pac")
    info = archive.getinfo(pac)
    if info.file_size > MAX_PAC_BYTES:
        raise ValueError("garment data is unexpectedly large")
    return archive.read(pac)


def parse_pattern_state(pac: bytes) -> list[dict[str, Any]]:
    """Ordered per-pattern state (pattern index order)."""
    starts = [m.start() for m in re.finditer(rb"fPressure", pac)]
    names = [(m.start(), m.group(1).decode("utf-8", "replace")) for m in _NAME.finditer(pac)]
    positions = [p for p, _ in names]
    rows = []
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(pac)
        at = bisect.bisect_left(positions, start)
        row: dict[str, Any] = {"index": index, "name": names[at - 1][1] if at else None}
        cursor = start
        for field, key, kind in FIELDS:
            found = pac.find(key.encode(), cursor, min(end, start + 512))
            if found < 0:
                row[field] = None
                continue
            value = found + len(key)
            if kind.startswith("f"):
                number = struct.unpack("<f", pac[value : value + 4])[0]
                row[field] = round(number * 100, 3) if kind == "f%" else round(number, 4)
            elif kind == "i":
                row[field] = struct.unpack("<i", pac[value : value + 4])[0]
            else:
                row[field] = bool(pac[value])
            cursor = found
        rows.append(row)
    return rows


def project_state(path: str | Path, name_prefix: str = "") -> dict[str, Any]:
    rows = parse_pattern_state(read_pac(path))
    selected = [r for r in rows if (r["name"] or "").startswith(name_prefix)]
    return {
        "path": str(path),
        "pattern_count": len(rows),
        "patterns": selected,
        "fields": [field for field, _key, _kind in FIELDS],
        "evidence": "saved_project_bytes",
        "note": "State as saved; unsaved changes in the open scene are not included.",
    }

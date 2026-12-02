"""Per-pattern state read from saved projects (.zprj -> .zpac -> .pac)."""

from __future__ import annotations

import io
import struct
import zipfile
from pathlib import Path

import pytest

from marvd_mcp.project_state import parse_pattern_state, project_state


def pattern_block(
    name: str,
    *,
    pressure=0.0,
    shrink=1.0,
    layer=0,
    active=True,
    solid=False,
    frozen=False,
    collision=2.5,
) -> bytes:
    return (
        b"Element\x0b"
        + b"qsName"
        + name.encode()
        + b"qsTrimTypeUTF8None"
        + b"listPoint\x00\x00\x00\x00"
        + b"fPressure"
        + struct.pack("<f", pressure)
        + b"fLu"
        + struct.pack("<f", shrink)
        + b"fLv"
        + struct.pack("<f", 1.0)
        + b"iLayer"
        + struct.pack("<i", layer)
        + b"bActive"
        + bytes([active])
        + b"bSolidified"
        + bytes([solid])
        + b"bFreeze"
        + bytes([frozen])
        + b"fAdditionalCollisionThickness"
        + struct.pack("<f", collision)
        + b"fSolidifyIntensity"
        + struct.pack("<f", 0.0)
    )


def project(tmp_path: Path, pac: bytes) -> Path:
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as z:
        z.writestr("scene.pac", pac)
    outer = io.BytesIO()
    with zipfile.ZipFile(outer, "w") as z:
        z.writestr("scene.zpac", b" ZPAC       CLO " + inner.getvalue())
        z.writestr("scene.smp", b"x")
    path = tmp_path / "scene.zprj"
    path.write_bytes(b" ZPRJ       CLO " + outer.getvalue())
    return path


def test_blocks_map_to_the_preceding_name(tmp_path):
    pac = (
        b"header qsNameFabric AqsTrimTypeUTF8None"  # a non-pattern record before the patterns
        + pattern_block("Top / Front", frozen=True, layer=0)
        + pattern_block("Skirt / Front", layer=1, collision=1.5, shrink=0.95)
        + pattern_block("Boot / L sole wall", solid=True, pressure=10.0)
    )
    rows = parse_pattern_state(pac)
    assert [r["name"] for r in rows] == ["Top / Front", "Skirt / Front", "Boot / L sole wall"]
    assert rows[0]["frozen"] is True and rows[1]["layer"] == 1
    assert rows[1]["collision_thickness_mm"] == pytest.approx(1.5)
    assert rows[1]["shrinkage_weft_pct"] == pytest.approx(95.0)
    assert rows[2]["solidified"] is True and rows[2]["pressure"] == pytest.approx(10.0)
    state = project_state(project(tmp_path, pac), name_prefix="Skirt")
    assert state["pattern_count"] == 3
    assert [p["name"] for p in state["patterns"]] == ["Skirt / Front"]


def test_not_a_project_is_refused(tmp_path):
    bogus = tmp_path / "x.zprj"
    bogus.write_bytes(b"not a zip")
    with pytest.raises(ValueError):
        project_state(bogus)


REAL = Path(
    "C:/Users/lufth/.codex/worktrees/92af/MarvD/garment_work/rebuild_03/Necoha_R3_boots2.zprj"
)


@pytest.mark.skipif(not REAL.is_file(), reason="measured Necoha project not present")
def test_measured_project_matches_known_settings():
    rows = {r["name"]: r for r in project_state(REAL)["patterns"]}
    assert rows["Top / Front bust panel"]["frozen"] is True  # garments frozen before boots
    assert rows["Boot / L sole wall back"]["solidified"] is True
    assert rows["Boot / L ivory vamp"]["frozen"] is False
    assert rows["Skirt / Belt front"]["layer"] == 2
    assert rows["Jacket / L front hem band"]["collision_thickness_mm"] == pytest.approx(2.0)

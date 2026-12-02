import hashlib
from types import SimpleNamespace

from marvd_mcp import garment_assets


def test_declared_asset_versions_are_fresh_and_do_not_claim_native_material_semantics(
    tmp_path, monkeypatch
):
    source, texture = tmp_path / "cloth.zfab", tmp_path / "albedo.png"
    source.write_bytes(b"declared material source")
    texture.write_bytes(b"declared texture source")
    material = SimpleNamespace(
        id="cloth",
        asset_path=str(source),
        asset_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        textures=[
            SimpleNamespace(
                path=str(texture),
                sha256=hashlib.sha256(texture.read_bytes()).hexdigest(),
                semantic="albedo",
                color_space="srgb",
                tangent_convention=None,
            )
        ],
    )
    spec = SimpleNamespace(garment_id="garment", materials=[material])
    result = garment_assets.observe_garment_assets(spec)
    assert result["diagnostics"] == []
    assert all(
        row["declared_hash_matched"] and not row["native_verified"] for row in result["assets"]
    )
    source.write_bytes(b"replaced source at the same path")
    texture.unlink()
    changed = garment_assets.observe_garment_assets(spec)
    assert {row["reason_code"] for row in changed["diagnostics"]} == {
        "GARMENT_ASSET_SOURCE_HASH_CHANGED",
        "GARMENT_ASSET_SOURCE_MISSING",
    }
    monkeypatch.setattr(garment_assets, "MAX_FILE_BYTES", 3)
    limited = garment_assets.observe_garment_assets(spec)
    assert limited["diagnostics"][0]["reason_code"] == "GARMENT_ASSET_OBSERVATION_SIZE_LIMIT"
    material.asset_path = "cloth.zfab"
    assert garment_assets.observe_garment_assets(spec)["diagnostics"][0]["reason_code"] == (
        "GARMENT_ASSET_ABSOLUTE_PATH_REQUIRED"
    )

import hashlib

import pytest

from marvd_mcp.artifacts.mtl_normalization import normalize_identical_mtl
from marvd_mcp.presets.export_profiles import ExportError


def test_repeated_definitions_preserve_first_materials_and_texture_references():
    first = (
        b'\xef\xbb\xbf# export\r\nNEWMTL "Cloth Blue"\r\n'
        b'Kd 1 0.5 0\r\nmap_Kd "textures\\blue cloth.png" # diffuse\r\n'
    )
    other = b'newmtl Buttons\nmap_Kd textures/buttons.png\n'
    duplicate = b'newmtl Cloth Blue\n  Kd   1 0.5 0 # same\nmap_Kd \'textures\\blue cloth.png\'\n'
    data = first + duplicate + b'# keep this comment\n\n' + other + duplicate

    normalized, report = normalize_identical_mtl(data)

    assert normalized == first + b'# keep this comment\n\n' + other
    assert report["removed_duplicate_names"] == ["Cloth Blue"]
    assert report["removed_duplicate_count"] == 2
    assert report["changed"] is True
    assert report["original_sha256"] == hashlib.sha256(data).hexdigest()
    assert report["normalized_sha256"] == hashlib.sha256(normalized).hexdigest()
    assert report["semantic_scope"] == (
        "same_name_exact_ordered_directive_tokens_only_not_mtl_validation"
    )


@pytest.mark.parametrize(
    "different",
    [
        b'Kd 1.0 0 0\nmap_Kd textures/a.png\n',
        b'map_Kd textures/a.png\nKd 1 0 0\n',
        b'Kd 1 0 0\nmap_Kd textures/b.png\n',
        b'kd 1 0 0\nmap_Kd textures/a.png\n',
        b'Kd 1 0 0\nmap_Kd textures/a.png\nunknown_extension value\n',
    ],
)
def test_conflicting_definition_raises_even_after_identical_duplicates(different):
    block = b'newmtl Cloth\nKd 1 0 0\nmap_Kd textures/a.png\n'
    data = block * 2 + b'newmtl Cloth\n' + different
    with pytest.raises(ExportError, match="MTL_CONFLICTING_MATERIAL"):
        normalize_identical_mtl(data)
    assert data == block * 2 + b'newmtl Cloth\n' + different


@pytest.mark.parametrize(
    "data",
    [
        b'# unique\r\nnewmtl Cloth\r\nmap_Kd "textures\\a b.png"\r\nnewmtl cloth\nKd 1 1 1',
        b'newmtl A\nunknown_extension "keep me"\nKd not_a_number\n'
        b'map_Kd -unknown ../unresolved.png\n',
        b'\xef\xbb\xbfnewmtl "A B"\rKd 1 0 0\r# trailing comment',
    ],
)
def test_unique_bytes_are_unchanged_and_semantics_left_to_verifier(data):
    normalized, report = normalize_identical_mtl(data, max_bytes=len(data))
    assert normalized == data
    assert report["changed"] is False
    assert report["removed_duplicate_names"] == []
    assert report["removed_duplicate_count"] == 0
    assert report["original_sha256"] == report["normalized_sha256"]

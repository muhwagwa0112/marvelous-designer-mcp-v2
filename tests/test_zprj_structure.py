"""Small synthetic containers, not native project-reopen or semantic evidence."""

import io
import json
import stat
import struct
import zipfile

import pytest

from marvd_mcp.artifacts.formats import FormatInspection
from marvd_mcp.artifacts.paths import InspectionLimits
from marvd_mcp.artifacts.zprj import inspect_zprj
from marvd_mcp.presets.export_profiles import ExportError


def _archive(tmp_path, extras=(), *, pair=True, compression=zipfile.ZIP_STORED):
    path = tmp_path / "renamed.zprj"
    with zipfile.ZipFile(path, "w", compression=compression) as archive:
        if pair:
            archive.writestr("arranged-fixture.xml", b"opaque document bytes")
            archive.writestr("arranged-fixture.zpac", b"opaque embedded archive")
        for name, content in extras:
            archive.writestr(name, content)
    return path


def test_observed_layout_structure_does_not_certify_references(tmp_path):
    names = [
        "img_3dwindow_bg.png",
        "arranged-fixture.osw",
        "arranged-fixture.cmt",
        "arranged-fixture.cmp",
        "arranged-fixture.cpt",
        "arranged-fixture_0.avt",
        "arranged-fixture.smp",
        "displaysettings.json",
        "snapshotoptionsettings.json",
        "fitmapsettings.json",
        "clofiles.json",
    ]
    path = _archive(tmp_path, [(name, b"opaque") for name in names])
    before = path.read_bytes()
    result = inspect_zprj(path, InspectionLimits())
    assert isinstance(result, FormatInspection)
    assert result.structure == "passed"
    assert result.reference_state == "unavailable"
    assert result.references == ()
    assert result.reason_code == "ZPRJ_EMBEDDED_REFERENCE_SEMANTICS_UNQUALIFIED"
    assert result.details["scope"] == "archive_crc_and_member_layout_only"
    assert result.details["entry_count"] == 13
    assert result.details["root_documents"] == ["arranged-fixture.xml"]
    assert path.read_bytes() == before
    assert list(tmp_path.iterdir()) == [path]


def _zpac(members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as inner:
        for name, content in members:
            inner.writestr(name, content)
    return b" ZPAC   " + b"\x00" * 16 + buffer.getvalue()


def test_observed_container_and_manifest_are_enumerated(tmp_path):
    """Live MD2026 layout: ZPAC magic + container header + nested ZIP + clofiles.json."""
    manifest = json.dumps(
        {
            "arranged-fixture.xml": "C:/tmp/arranged-fixture.xml",
            "arranged-fixture.zpac": "C:/tmp/arranged-fixture.zpac",
        }
    )
    path = _archive(
        tmp_path,
        [
            ("arranged-fixture.xml", b"opaque document bytes"),
            ("clofiles.json", manifest.encode("utf-8")),
            (
                "arranged-fixture.zpac",
                _zpac([("arranged-fixture.pac", b"p" * 32), ("seam_texture.png", b"t" * 16)]),
            ),
        ],
        pair=False,
    )
    result = inspect_zprj(path, InspectionLimits())
    assert result.structure == "passed"
    assert result.reference_state == "passed"
    assert result.reason_code is None
    assert set(result.references) == {
        "arranged-fixture.xml",
        "arranged-fixture.zpac",
        "arranged-fixture.zpac:arranged-fixture.pac",
        "arranged-fixture.zpac:seam_texture.png",
    }
    assert result.details["manifest_entries"] == 2
    assert result.details["embedded_members"] == {"arranged-fixture.zpac": 2}
    assert result.details["semantics"] == "unqualified"


def test_manifest_reference_missing_fails_closed(tmp_path):
    manifest = json.dumps(
        {"arranged-fixture.xml": "C:/tmp/arranged-fixture.xml", "absent.png": "C:/tmp/absent.png"}
    )
    path = _archive(tmp_path, [("clofiles.json", manifest.encode("utf-8"))])
    result = inspect_zprj(path, InspectionLimits())
    assert result.reference_state == "failed"
    assert result.reason_code == "ZPRJ_EMBEDDED_REFERENCE_MISSING"
    assert result.details["missing_references"] == ["absent.png"]


@pytest.mark.parametrize(
    "name",
    [
        "../escape",
        "sub/../../escape",
        r"..\escape",
        "/absolute",
        "C:/absolute",
        "C:relative",
        r"\\host\file",
    ],
)
def test_unsafe_member_paths_rejected(tmp_path, name):
    with pytest.raises(ExportError, match="ARTIFACT_TRAVERSAL_OR_INVALID_NAME"):
        inspect_zprj(_archive(tmp_path, [(name, b"x")]), InspectionLimits())


@pytest.mark.parametrize("name", ["arranged-fixture.xml", "ARRANGED-FIXTURE.XML"])
def test_duplicate_or_case_colliding_members_rejected(tmp_path, name):
    if name == "arranged-fixture.xml":
        with pytest.warns(UserWarning, match="Duplicate name"):
            path = _archive(tmp_path, [(name, b"x")])
    else:
        path = _archive(tmp_path, [(name, b"x")])
    with pytest.raises(ExportError, match="ZPRJ_DUPLICATE_MEMBER"):
        inspect_zprj(path, InspectionLimits())


@pytest.mark.parametrize("kind", [stat.S_IFLNK, stat.S_IFIFO, stat.S_IFCHR, stat.S_IFSOCK])
def test_special_members_rejected(tmp_path, kind):
    member = zipfile.ZipInfo("special")
    member.create_system = 3
    member.external_attr = (kind | 0o600) << 16
    with pytest.raises(ExportError, match="ZPRJ_SPECIAL_MEMBER"):
        inspect_zprj(_archive(tmp_path, [(member, b"x")]), InspectionLimits())


@pytest.mark.parametrize(
    "entries",
    [
        [],
        [("other.xml", b"x"), ("different.zpac", b"x")],
        [("sub/doc.xml", b"x"), ("sub/doc.zpac", b"x")],
    ],
)
def test_root_pair_required(tmp_path, entries):
    with pytest.raises(ExportError, match="ZPRJ_ROOT_DOCUMENT_PAIR_MISSING"):
        inspect_zprj(_archive(tmp_path, entries, pair=False), InspectionLimits())


def test_malformed_archive_maps_zip_exception(tmp_path):
    path = tmp_path / "broken.zprj"
    path.write_bytes(b"not a ZIP")
    with pytest.raises(ExportError, match="ZPRJ_ARCHIVE_INVALID") as caught:
        inspect_zprj(path, InspectionLimits())
    assert isinstance(caught.value.__cause__, zipfile.BadZipFile)


def test_crc_checked_for_non_document_member(tmp_path):
    path = _archive(tmp_path, [("thumbnail.png", b"unique-image-payload")])
    path.write_bytes(path.read_bytes().replace(b"unique-image-payload", b"broken-image-payload"))
    with pytest.raises(ExportError, match="ZPRJ_ARCHIVE_INVALID") as caught:
        inspect_zprj(path, InspectionLimits())
    assert isinstance(caught.value.__cause__, zipfile.BadZipFile)


def test_deflated_multichunk_member_is_streamed(tmp_path):
    payload = b"x" * (128 * 1024 + 7)
    path = _archive(tmp_path, [("embedded.avt", payload)], compression=zipfile.ZIP_DEFLATED)
    result = inspect_zprj(path, InspectionLimits())
    assert result.structure == "passed"
    assert result.details["uncompressed_bytes"] == (
        len(payload) + len(b"opaque document bytes") + len(b"opaque embedded archive")
    )


def test_encrypted_flag_rejected(tmp_path):
    path = _archive(tmp_path)
    data = bytearray(path.read_bytes())
    central = data.index(b"PK\x01\x02")
    struct.pack_into("<H", data, central + 8, 1)
    path.write_bytes(data)
    with pytest.raises(ExportError, match="ZPRJ_ENCRYPTED_MEMBER"):
        inspect_zprj(path, InspectionLimits())


@pytest.mark.parametrize(
    "limits,reason",
    [
        (InspectionLimits(max_files=1), "ZPRJ_ENTRY_LIMIT"),
        (InspectionLimits(max_file_bytes=32), "ZPRJ_COMPRESSED_INPUT_LIMIT"),
        (InspectionLimits(max_file_bytes=1024), "ZPRJ_MEMBER_SIZE_LIMIT"),
        (InspectionLimits(max_file_bytes=8192, max_total_bytes=2048), "ZPRJ_TOTAL_SIZE_LIMIT"),
    ],
)
def test_small_resource_limits(tmp_path, limits, reason):
    path = _archive(tmp_path, [("large", b"x" * 4096)], compression=zipfile.ZIP_DEFLATED)
    with pytest.raises(ExportError, match=reason):
        inspect_zprj(path, limits)

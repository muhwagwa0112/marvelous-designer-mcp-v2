"""Alembic container inspection: measured magic, refusals and bundle levels."""

from uuid import uuid4

import pytest

from marvd_mcp.artifacts.alembic_format import AlembicContainerInspector
from marvd_mcp.artifacts.paths import InspectionLimits
from marvd_mcp.artifacts.staging import create_staging_dir
from marvd_mcp.artifacts.verification import verify_bundle
from marvd_mcp.presets.export_profiles import ExportError

OGAWA = b"Ogawa\xff\x00\x01" + bytes(9)
HDF5 = b"\x89HDF\r\n\x1a\n" + bytes(8)


def test_measured_containers_are_identified(tmp_path):
    inspector = AlembicContainerInspector()
    ogawa = tmp_path / "ogawa.abc"
    ogawa.write_bytes(OGAWA + b"payload")
    hdf5 = tmp_path / "hdf5.abc"
    hdf5.write_bytes(HDF5 + b"payload")
    first = inspector(ogawa, InspectionLimits())
    assert first.structure == "passed" and first.details["container"] == "ogawa"
    assert first.details["header_hex"] == OGAWA[:8].hex() and first.references == ()
    assert first.reference_state == "passed"
    assert inspector(hdf5, InspectionLimits()).details["container"] == "hdf5"


def test_unrecognized_or_empty_archives_are_refused(tmp_path):
    inspector = AlembicContainerInspector()
    other = tmp_path / "other.abc"
    other.write_bytes(b"not an alembic archive")
    empty = tmp_path / "empty.abc"
    empty.write_bytes(b"")
    with pytest.raises(ExportError, match="ALEMBIC_CONTAINER_UNRECOGNIZED"):
        inspector(other, InspectionLimits())
    with pytest.raises(ExportError, match="ALEMBIC_ARTIFACT_MISSING_OR_TOO_LARGE"):
        inspector(empty, InspectionLimits())


def test_an_exported_abc_bundle_reaches_dependency_closure(tmp_path):
    area = create_staging_dir(tmp_path, str(uuid4()), profile_digest="a" * 64)
    target = area.path / "motion.abc"
    target.write_bytes(OGAWA + b"payload")
    inspector = AlembicContainerInspector()
    report = verify_bundle(
        area,
        [str(target)],
        format="alembic",
        expected_files=("motion.abc",),
        required_level="dependency_closure",
        inspectors={"alembic": inspector, "abc": inspector},
    )
    assert report["levels"] == {
        "presence": "passed",
        "structure": "passed",
        "dependency_closure": "passed",
        "consumer": "not_tested",
    }
    assert report["complete"] is True
    assert report["format_details"][str(target)]["details"]["container"] == "ogawa"


def test_without_the_inspector_the_same_bundle_is_incomplete(tmp_path):
    area = create_staging_dir(tmp_path, str(uuid4()), profile_digest="a" * 64)
    target = area.path / "motion.abc"
    target.write_bytes(OGAWA + b"payload")
    report = verify_bundle(
        area,
        [str(target)],
        format="alembic",
        expected_files=("motion.abc",),
        required_level="dependency_closure",
    )
    assert report["levels"]["structure"] == "unavailable" and report["complete"] is False

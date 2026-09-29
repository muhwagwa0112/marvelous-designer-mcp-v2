"""Identify the container of an exported Alembic cache; no scene interpretation.

The export pipeline verifies structure before it publishes a bundle, so an .abc export needs an
inspector of its own. This one reads the archive header only and names the container it was
written with. Measured 2026-09-28 on this host: a Blender-written archive begins with the Ogawa
header (b"Ogawa" 0xff 0x00 0x01) and the HDF5 backend writes the HDF5 signature instead. Object
names, hierarchy, frame samples and the recorded cache are read by the pinned readers of the
observation that needs them and are never inferred from the container here.
"""

from pathlib import Path

from ..presets.export_profiles import ExportError
from .formats import FormatInspection
from .paths import InspectionLimits

OGAWA_MAGIC = b"Ogawa\xff\x00\x01"
HDF5_MAGIC = b"\x89HDF\r\n\x1a\n"
HEADER_BYTES = 16


class AlembicContainerInspector:
    """Container-level structure check for one exported Alembic archive."""

    def __call__(self, path: Path, limits: InspectionLimits) -> FormatInspection:
        size = path.stat().st_size
        if size <= 0 or size > limits.max_file_bytes:
            raise ExportError("ALEMBIC_ARTIFACT_MISSING_OR_TOO_LARGE")
        with path.open("rb") as stream:
            header = stream.read(HEADER_BYTES)
        if header.startswith(OGAWA_MAGIC):
            container = "ogawa"
        elif header.startswith(HDF5_MAGIC):
            container = "hdf5"
        else:
            raise ExportError("ALEMBIC_CONTAINER_UNRECOGNIZED")
        return FormatInspection(
            "passed",
            (),
            details={
                "parser": "alembic_container_header",
                "container": container,
                "header_hex": header[:8].hex(),
                "bytes": size,
                "scope": (
                    "container header of the exported archive; object names, hierarchy and "
                    "frame samples are not interpreted here"
                ),
            },
        )

"""Read only the physical calibration data shipped beside this installed module."""

from pathlib import Path

from .build_qualification import InstalledBuildContract
from .codec import digest, loads

_data = loads(Path(__file__).with_suffix(".json").read_bytes())
BUNDLE_ID = digest(_data)
BUILD_RECORDS = tuple(
    InstalledBuildContract(
        **{
            **row,
            "signatures": tuple(
                (module, name, tuple(overloads)) for module, name, overloads in row["signatures"]
            ),
        }
    )
    for row in _data["records"]
)
MEASUREMENT_CONFIGS = _data["measurement_configs"]
COORDINATES = _data["coordinates"]
SOURCE_EVIDENCE = _data["source_evidence"]

for _name in (
    "LANDMARK_TEMPLATES",
    "ARRANGEMENT_PROJECTION",
    "PHASE_DESCRIPTORS",
    "AVATAR_PROFILES",
    "SIMULATION",
    "CAPABILITY_RECORDS",
):
    if _name in _data["source_tables"]:
        globals()[_name] = _data["source_tables"][_name]

"""Exact installed source selection; synthetic SDK only, no MD qualification."""

import hashlib
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from marvd_mcp.shared import build_qualification as builds
from marvd_mcp.shared import native_grainline as grain
from marvd_mcp.shared import native_pattern_binding as pattern
from marvd_mcp.shared import native_semantic_arrangement as arrangement
from marvd_mcp.shared.codec import canonical_bytes


def test_exact_build_source_registry_drives_native_unit_and_independent_angle_contract(
    tmp_path, monkeypatch
):
    original = builds.installed_build_contracts()
    historical = next(row for row in original if row.feature == "pattern_2d_linear")
    identity = dict(
        executable_sha256=historical.executable_sha256,
        md_build=historical.md_build,
        python_abi=historical.python_abi,
    )
    assert builds.select_build_contract("pattern_2d_linear", **identity)["legacy"] is True
    with pytest.raises(ValueError, match="BUILD_SOURCE_UNQUALIFIED:pattern_2d_linear"):
        builds.select_build_contract(
            "pattern_2d_linear", **{**identity, "md_build": "2026.1.237.58920"}
        )

    image = tmp_path / "synthetic.exe"
    image.write_bytes(b"offline-new-build-with-installed-calibration")
    checksum = hashlib.sha256(image.read_bytes()).hexdigest()
    installed = replace(
        historical,
        executable_sha256=checksum,
        md_build="offline-build-2",
        evidence_id="offline-linear-unit-receipt",
        legacy=False,
    )
    records = [*original, installed]
    monkeypatch.setattr(builds, "installed_build_contracts", lambda: tuple(records))
    identity = dict(
        executable_sha256=checksum, md_build=installed.md_build, python_abi=installed.python_abi
    )
    with pytest.raises(ValueError, match="BUILD_SOURCE_IMPLEMENTATION_UNQUALIFIED"):
        builds.select_build_contract("pattern_2d_linear", **identity)
    with pytest.raises(ValueError, match="BUILD_SOURCE_IMPLEMENTATION_CHANGED"):
        builds.select_build_contract(
            "pattern_2d_linear",
            **identity,
            source={**builds.source_contract(), "source_version": "changed"},
        )
    calls = []
    api = SimpleNamespace()
    for name, docs in {**pattern.SIGNATURES, **grain.SIGNATURES}.items():

        def method(*args):
            calls.append(args)
            raise AssertionError("Qualification must not invoke the SDK")

        method.__doc__ = "\n".join(sorted(docs))
        setattr(api, name, method)
    contract = pattern.qualify(
        api, image, md_build=installed.md_build, python_abi=installed.python_abi
    )
    assert (
        contract["available"] is True
        and pattern._unit(contract)["evidence_id"] == installed.evidence_id
    )
    unit = contract["unit_binding"]
    runtime = {
        "modules": {
            "pattern_api": {
                "functions": [
                    {"name": name, "doc": getattr(api, name).__doc__} for name in pattern.SIGNATURES
                ]
            }
        }
    }
    builds.validate_unit_binding(
        unit,
        signatures=builds.runtime_signatures(
            runtime, [("pattern_api", name) for name in pattern.SIGNATURES]
        ),
    )
    from marvd_mcp.geometry_probe import observed_pattern_unit

    current_manifest = {
        **deepcopy(runtime),
        'md_build': installed.md_build,
        'python_abi': installed.python_abi,
        'build_source_contract': builds.source_contract(),
    }
    process = SimpleNamespace(executable_identity=checksum)
    # Real recipe factory's unit entry point must reach the installed build too.
    assert observed_pattern_unit(current_manifest, process) == unit
    without_source = {
        key: value for key, value in current_manifest.items() if key != 'build_source_contract'
    }
    with pytest.raises(ValueError, match='BUILD_SOURCE_IMPLEMENTATION_UNQUALIFIED'):
        observed_pattern_unit(without_source, process)
    changed_manifest = deepcopy(current_manifest)
    changed_manifest['modules']['pattern_api']['functions'][0]['doc'] += (
        '\nGetPatternCount(arg0: int) -> int'
    )
    with pytest.raises(ValueError, match='BUILD_SOURCE_SIGNATURE_CHANGED'):
        observed_pattern_unit(changed_manifest, process)
    stable = deepcopy(unit["build_qualification"])
    assert grain.qualify(api, contract)["reason_code"] in {
        "NATIVE_GRAINLINE_ANGLE_BASIS_UNQUALIFIED",
        "NATIVE_GRAINLINE_RUNTIME_UNQUALIFIED",
    }
    assert not any(
        frame.md_build == installed.md_build for frame in arrangement.installed_landmark_frames()
    )
    angle = replace(
        installed,
        feature="native_grainline_angle",
        evidence_id="offline-angle-receipt",
        signatures=builds.signature_rows(
            {
                ("pattern_api", name): docs
                for name, docs in {**pattern.SIGNATURES, **grain.SIGNATURES}.items()
            }
        ),
        calibration_json=canonical_bytes(
            {
                "zero_axis": [1.0, 0.0],
                "positive_rotation": "counterclockwise",
                "period_degrees": 360.0,
                "validation_receipts": ["offline-asymmetric-direction-readback"],
            }
        ).decode(),
    )
    records.append(angle)
    qualified_angle = grain.qualify(api, contract)
    assert qualified_angle["available"] is True and qualified_angle["effect_verified"] is False
    assert (
        pattern._unit(contract)["build_qualification"] == stable
    )  # unrelated feature does not invalidate units
    assert (
        qualified_angle["angle_basis"]["build_qualification"]["feature"] == "native_grainline_angle"
    )
    records[-1] = replace(
        angle,
        calibration_json=canonical_bytes(
            {
                "zero_axis": [1.0, 0.0],
                "positive_rotation": "counterclockwise",
                "period_degrees": 360.0,
                "validation_receipts": ["offline-asymmetric-direction-readback"],
            }
        ).decode(),
    )
    mismatched_calibration = replace(
        next(b for b in grain.installed_angle_bases() if b.md_build == installed.md_build),
        positive_rotation="clockwise",
    )
    with monkeypatch.context() as scoped:
        scoped.setattr(grain, "installed_angle_bases", lambda: (mismatched_calibration,))
        assert (
            grain.qualify(api, contract)["reason_code"]
            == "BUILD_SOURCE_FEATURE_CALIBRATION_CHANGED:native_grainline_angle"
        )
    centimeter = replace(
        installed,
        md_build="offline-cm",
        calibration_json=canonical_bytes(
            {"unit": "cm", "meters_per_native_unit": 0.01, "native_3d_basis_verified": False}
        ).decode(),
    )
    records.append(centimeter)
    assert (
        pattern.qualify(api, image, md_build="offline-cm", python_abi=installed.python_abi)[
            "reason_code"
        ]
        == "PATTERN_UNIT_COORDINATE_MAPPING_UNSUPPORTED"
    )
    changed = deepcopy(contract)
    changed["unit_binding"]["build_qualification"]["source"]["dispatcher_version"] = "changed"
    with pytest.raises(ValueError, match="BUILD_SOURCE_IMPLEMENTATION_CHANGED"):
        pattern._unit(changed)
    for kwargs in (
        {"md_build": "other-build", "python_abi": installed.python_abi},
        {"md_build": installed.md_build, "python_abi": "cpython-312"},
    ):
        assert pattern.qualify(api, image, **kwargs)["available"] is False
    api.GetLineLength.__doc__ += "\nGetLineLength(arg0: str) -> float"
    assert (
        pattern.qualify(api, image, md_build=installed.md_build, python_abi=installed.python_abi)[
            "reason_code"
        ]
        == "BUILD_SOURCE_SIGNATURE_CHANGED:pattern_2d_linear"
    )
    assert calls == []

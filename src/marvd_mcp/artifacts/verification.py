"""Observed bundle verification; four levels never collapse into one truthy status."""

from __future__ import annotations

import math
import os
from collections.abc import Callable
from pathlib import Path

from ..presets.export_profiles import LEVELS, ExportError
from ..shared.codec import canonical_bytes
from .consumer import compare_consumer_measurements
from .formats import FormatInspection, OpenUSDInspector, inspect_mtl, inspect_obj
from .paths import (
    InspectionLimits,
    checked_path,
    file_record,
    relative_name,
    resolve_reference,
    within,
)
from .staging import StagingArea, inventory, validate_staging
from .zprj import inspect_zprj

_DEFAULT_LIMITS = InspectionLimits()

FormatInspector = Callable[[Path, InspectionLimits], FormatInspection]
ConsumerInspector = Callable[[Path, dict], dict]


def verify_bundle(
    area: StagingArea,
    returned_files: list[str],
    *,
    format: str,
    expected_files: tuple[str, ...],
    required_level: str,
    require_uv: bool = False,
    require_materials: bool = False,
    approved_source_roots: tuple[Path, ...] = (),
    inspectors: dict[str, FormatInspector] | None = None,
    consumer: ConsumerInspector | None = None,
    consumer_id: str | None = None,
    consumer_context: dict | None = None,
    quality_profile=None,
    quality_observer: Callable | None = None,
    garment_quality_observer: Callable | None = None,
    limits: InspectionLimits = _DEFAULT_LIMITS,
) -> dict:
    """Inspect actual files only. expected_files[0] is the returned primary artifact.

    Consumer adapter receives the primary path and explicit units/axes/tolerances
    context. It must report state, consumer_id, evidence_id and measurements.
    External assets are read-only and must stay within approved source roots.
    """
    if required_level not in LEVELS or not expected_files:
        raise ExportError("BUNDLE_REQUIREMENTS_INVALID")
    source_roots = tuple(Path(os.path.abspath(root)) for root in approved_source_roots)
    roots = (area.path, *source_roots)
    report = {
        "schema_version": 1,
        "export_id": area.export_id,
        "staging": str(area.path),
        "complete": False,
        "required_level": required_level,
        "levels": {
            "presence": "not_checked",
            "structure": "not_checked",
            "dependency_closure": "not_checked",
            "consumer": "not_tested",
        },
        "files": [],
        "references": [],
        "format_details": {},
        "issues": [],
        "approved_source_roots": [str(root) for root in source_roots],
        "case_policy": "exact",
        "consumer": None,
        "artifact_complete": False,
        "quality": None,
    }
    active_level = "presence"
    try:
        validate_staging(area)
        if (
            type(returned_files) is not list
            or not returned_files
            or any(type(value) is not str or not value for value in returned_files)
            or len(returned_files) > limits.max_files
        ):
            raise ExportError("EXPORT_RETURNED_FILES_INVALID")
        expected = [area.path / relative_name(name) for name in expected_files]
        returned = []
        for value in returned_files:
            path = Path(value)
            if not path.is_absolute():
                path = area.path / relative_name(value)
            if ".." in path.parts:
                raise ExportError("ARTIFACT_TRAVERSAL_OR_INVALID_NAME")
            returned.append(checked_path(path, (area.path,)))
        if len(set(returned)) != len(returned):
            raise ExportError("DUPLICATE_RETURNED_ARTIFACT")
        if expected[0] not in returned:
            raise ExportError("EXPECTED_PRIMARY_NOT_RETURNED")
        staged_files = inventory(area, limits)
        for path in expected:
            checked_path(path, (area.path,))
            if path not in staged_files:
                raise ExportError("EXPECTED_ARTIFACT_MISSING", path.name)
        records = {}
        total_bytes = 0

        def record(path: Path) -> None:
            nonlocal total_bytes
            if path in records:
                return
            if len(records) >= limits.max_files:
                raise ExportError("ARTIFACT_FILE_COUNT_LIMIT")
            observed = file_record(path, limits)
            total_bytes += observed["bytes"]
            if total_bytes > limits.max_total_bytes:
                raise ExportError("ARTIFACT_TOTAL_BYTES_LIMIT")
            observed.update(
                scope="staging" if within(path, area.path) else "approved_source",
                verification_level="presence",
            )
            records[path] = observed
            report["files"].append(observed)

        for path in staged_files:
            record(path)
        if any(path not in records for path in returned):
            raise ExportError("RETURNED_ARTIFACT_NOT_A_BUNDLE_FILE")
        report["levels"]["presence"] = "passed"
        active_level = "structure"
        parsers = {
            "obj": inspect_obj,
            "mtl": inspect_mtl,
            "usd": OpenUSDInspector(),
            "usda": OpenUSDInspector(),
            "usdc": OpenUSDInspector(),
            "zprj": inspect_zprj,
            **(inspectors or {}),
        }
        pending = [(expected[0], format)]
        # Additional returned geometry/layers also need inspection, not just the primary.
        for path in staged_files:
            suffix = path.suffix.lower().lstrip(".")
            if path != expected[0] and suffix in {
                "obj",
                "mtl",
                "usd",
                "usda",
                "usdc",
                "fbx",
                "abc",
                "zprj",
            }:
                pending.append((path, suffix))
        inspections: dict[Path, FormatInspection] = {}
        missing_parser = False
        missing_references = False
        while pending:
            path, kind = pending.pop()
            if path in inspections:
                continue
            parser = parsers.get(kind)
            result = (
                parser(path, limits)
                if parser
                else FormatInspection(
                    "unavailable",
                    reference_state="unavailable",
                    reason_code="FORMAT_INSPECTOR_UNAVAILABLE",
                )
            )
            if not isinstance(result, FormatInspection):
                raise ExportError("FORMAT_INSPECTOR_CONTRACT_INVALID")
            if result.reference_scope not in {"filesystem", "embedded_archive"}:
                raise ExportError("FORMAT_REFERENCE_SCOPE_INVALID")
            if result.reference_scope == "embedded_archive" and kind != "zprj":
                raise ExportError("FORMAT_REFERENCE_SCOPE_INVALID")
            inspections[path] = result
            report["format_details"][str(path)] = {
                "structure": result.structure,
                "reference_state": result.reference_state,
                "reference_scope": result.reference_scope,
                "details": result.details,
            }
            if result.structure == "unavailable":
                missing_parser = True
                report["issues"].append(
                    {
                        "level": active_level,
                        "reason_code": result.reason_code or "FORMAT_INSPECTOR_UNAVAILABLE",
                    }
                )
                continue
            if result.structure != "passed":
                raise ExportError(result.reason_code or "ARTIFACT_STRUCTURE_INVALID")
            if result.reference_state == 'unavailable':
                missing_references = True
                report['issues'].append(
                    {
                        'level': 'dependency_closure',
                        'reason_code': result.reason_code or 'ARTIFACT_REFERENCES_UNAVAILABLE',
                    }
                )
            elif result.reference_state != 'passed':
                active_level = 'dependency_closure'
                raise ExportError(result.reason_code or 'ARTIFACT_REFERENCES_INVALID')
            if path == expected[0]:
                report["levels"]["structure"] = "passed"
                if format not in {"obj"}:
                    if require_uv and result.details.get("uv_scope_verified") is not True:
                        raise ExportError("FORMAT_UV_SCOPE_UNVERIFIED")
                    if (
                        require_materials
                        and result.details.get("material_scope_verified") is not True
                    ):
                        raise ExportError("FORMAT_MATERIAL_SCOPE_UNVERIFIED")
            records[path]["verification_level"] = "structure"
            active_level = "dependency_closure"
            for reference in result.references:
                if result.reference_scope == "embedded_archive":
                    # The ZPRJ reader has checked these members and nested ZIP
                    # CRCs inside this exact archive. They are not sibling files
                    # and must never be resolved as host filesystem paths.
                    report["references"].append(
                        {
                            "from": str(path),
                            "reference": reference,
                            "to": str(path),
                            "scope": "embedded_archive",
                            "container_sha256": records[path]["sha256"],
                        }
                    )
                    if len(report["references"]) > limits.max_records:
                        raise ExportError("ARTIFACT_REFERENCE_COUNT_LIMIT")
                    continue
                target = resolve_reference(path, reference, roots)
                record(target)
                report["references"].append(
                    {"from": str(path), "reference": reference, "to": str(target), "case": "exact"}
                )
                if len(report["references"]) > limits.max_records:
                    raise ExportError("ARTIFACT_REFERENCE_COUNT_LIMIT")
                target_kind = target.suffix.lower().lstrip(".")
                if kind == "obj" and target_kind != "mtl":
                    raise ExportError("OBJ_MTLLIB_FORMAT_MISMATCH")
                if target_kind in {
                    "obj",
                    "mtl",
                    "usd",
                    "usda",
                    "usdc",
                    "usdz",
                    "fbx",
                    "abc",
                    "zprj",
                }:
                    pending.append((target, target_kind))
            active_level = "structure"
        for path, result in inspections.items():
            if path.suffix.lower() == ".obj" and result.structure == "passed":
                details = result.details
                if require_uv and not details.get("all_faces_have_uv"):
                    raise ExportError("OBJ_REQUIRED_UV_MISSING")
                if require_materials and (
                    not details.get("all_faces_have_material") or not result.references
                ):
                    raise ExportError("OBJ_REQUIRED_MATERIAL_MISSING")
                declared = set()
                for edge in report["references"]:
                    if edge["from"] == str(path):
                        material_result = inspections.get(Path(edge["to"]))
                        if material_result:
                            names = set(material_result.details.get("materials", []))
                            if declared & names:
                                raise ExportError("MTL_MATERIAL_NAME_AMBIGUOUS")
                            declared.update(names)
                active_level = "dependency_closure"
                if set(details.get("used_materials", [])) - declared:
                    raise ExportError("OBJ_MATERIAL_UNDEFINED")
                active_level = "structure"
        report["levels"]["structure"] = "unavailable" if missing_parser else "passed"
        report["levels"]["dependency_closure"] = (
            "unavailable" if missing_parser or missing_references else "passed"
        )
        if not missing_parser and not missing_references:
            for path in inspections:
                records[path]["verification_level"] = "dependency_closure"
        active_level = "consumer"
        if consumer is not None and not missing_parser and not missing_references:
            observation = consumer(expected[0], consumer_context or {})
            canonical_bytes(observation)
            if (
                type(observation) is not dict
                or observation.get("consumer_id") != consumer_id
                or observation.get("state") not in {"passed", "failed", "unavailable", "not_tested"}
            ):
                raise ExportError("CONSUMER_RESULT_INVALID")
            if observation["state"] == "passed" and (
                not observation.get("evidence_id") or not observation.get("measurements")
            ):
                raise ExportError("CONSUMER_MEASUREMENT_REQUIRED")
            if observation["state"] == "passed":
                expectation = (consumer_context or {}).get("consumer_expectation")
                comparison = compare_consumer_measurements(
                    observation, expectation, require_materials=require_materials
                )
                observation = {
                    **observation,
                    "comparison": comparison,
                    "state": "passed" if comparison["passed"] else "failed",
                }
            report["consumer"] = observation
            report["levels"]["consumer"] = observation["state"]
        if required_level == "consumer" and consumer is None:
            report["consumer"] = {
                "state": "unavailable",
                "consumer_id": consumer_id,
                "reason_code": "CONSUMER_UNAVAILABLE",
            }
            report["levels"]["consumer"] = "unavailable"
        if required_level == "consumer" and report["levels"]["consumer"] != "passed":
            report["issues"].append({"level": "consumer", "reason_code": "CONSUMER_UNVERIFIED"})
        required = LEVELS[: LEVELS.index(required_level) + 1]
        report["complete"] = all(report["levels"][level] == "passed" for level in required)
        # A measured failure is never ignored by a lower requested level.
        if any(state == "failed" for state in report["levels"].values()):
            report["complete"] = False
        report["artifact_complete"] = all(
            report["levels"][level] == "passed"
            for level in ("presence", "structure", "dependency_closure")
        )
        from ..output_quality import evaluate_output

        active_level = "quality"
        mesh, observation = {}, {}
        if quality_profile is not None and format == "obj" and report["artifact_complete"]:
            from .mesh_observation import read_obj_geometry

            mesh = read_obj_geometry(expected[0], limits=limits)
            current = records[expected[0]]
            if any(
                mesh["artifact"][key] != current[key] for key in ("sha256", "bytes", "mtime_ns")
            ):
                raise ExportError("OUTPUT_QUALITY_ARTIFACT_CHANGED")
            mapping = (consumer_context or {}).get("profile", {}).get("coordinates", {})
            scale = mapping.get("meters_per_unit")
            if type(scale) not in (int, float) or not math.isfinite(scale) or scale <= 0:
                raise ExportError("OUTPUT_QUALITY_COORDINATES_REQUIRED")
            mesh["vertices"] = [[x * scale * 1000 for x in point] for point in mesh["vertices"]]
            mesh["coordinate_space"] = "canonical_mm"
            if quality_observer is not None:
                observation = quality_observer(
                    mesh, {**(consumer_context or {}), "verification": report}
                )
                if not isinstance(observation, dict):
                    raise ExportError("OUTPUT_QUALITY_OBSERVER_INVALID")
                decoded = observation.get("geometry")
                if decoded is not None:
                    if (
                        not isinstance(decoded, dict)
                        or decoded.get("artifact", {}).get("sha256")
                        != records[expected[0]]["sha256"]
                        or decoded.get("coordinate_space") != "canonical_mm"
                    ):
                        raise ExportError("OUTPUT_QUALITY_ARTIFACT_CHANGED")
                    mesh = decoded
        elif (
            quality_profile is not None
            and quality_observer is not None
            and report["artifact_complete"]
        ):
            # Trusted format adapter must bind decoded geometry to the actual primary hash.
            observation = quality_observer(
                None, {**(consumer_context or {}), "verification": report}
            )
            if not isinstance(observation, dict):
                raise ExportError("OUTPUT_QUALITY_OBSERVER_INVALID")
            mesh = observation.get("geometry", {})
            if mesh.get("artifact", {}).get("sha256") != records[expected[0]]["sha256"]:
                raise ExportError("OUTPUT_QUALITY_ARTIFACT_CHANGED")
        report["quality"] = evaluate_output(
            mesh, quality_profile, observation=observation, verification=report
        )
        if garment_quality_observer is not None:
            # Installed delivery code evaluates the same decoded primary file;
            # this report is part of verification before a manifest can exist.
            garment_quality = garment_quality_observer(mesh, observation, consumer_context or {})
            if type(garment_quality) is not dict or garment_quality.get("quality_state") not in {
                "pass",
                "fail",
                "unknown",
            }:
                raise ExportError("GARMENT_FINAL_QUALITY_OBSERVER_INVALID")
            report["garment_quality"] = garment_quality
            if garment_quality["quality_state"] != "pass":
                report["complete"] = False
                report["issues"].append(
                    {
                        "level": "quality",
                        "reason_code": "GARMENT_FINAL_QUALITY_FAILED"
                        if garment_quality["quality_state"] == "fail"
                        else "GARMENT_FINAL_QUALITY_UNAVAILABLE",
                    }
                )
        if quality_profile is not None and not report["quality"]["complete"]:
            report["complete"] = False
            report["issues"].append(
                {
                    "level": "quality",
                    "reason_code": "OUTPUT_QUALITY_UNVERIFIED"
                    if report["quality"]["state"] == "unverified"
                    else "OUTPUT_QUALITY_FAILED",
                }
            )
    except (ExportError, OSError, UnicodeError, ValueError) as exc:
        report["levels"][active_level] = "failed"
        report["issues"].append(
            {
                "level": active_level,
                "reason_code": exc.reason_code
                if isinstance(exc, ExportError)
                else "ARTIFACT_INSPECTION_FAILED",
            }
        )
        report["complete"] = False
    return report

"""Deterministic client handoff to the existing strict garment compiler."""

import hashlib
from copy import deepcopy
from pathlib import Path

from pydantic import Field

from .garment_prepare_profiles import PROFILE_ID, resolve_profile
from .garment_specs import GarmentSpecV1, SpecModel
from .shared.codec import canonical_bytes, digest


class PrepareInput(SpecModel):
    prepare_version: int = Field(ge=1, le=1)
    design: dict
    profile_id: str | None = None
    goals: dict = Field(default_factory=dict)
    budget: dict | None = None
    draft_id: str | None = None
    panel_details: dict[str, dict] = Field(default_factory=dict)
    seam_details: dict[str, dict] = Field(default_factory=dict)


def _contour(points, closed):
    from .pattern_drafts import _scaled_logical

    path = _scaled_logical(points, closed=closed)
    return {
        "closed": closed,
        "segments": [
            {
                "id": f"e{index}",
                "kind": "cubic" if edge.controls else "line",
                "start": {"x": edge.start.x, "y": edge.start.y},
                "end": {"x": edge.end.x, "y": edge.end.y},
                "controls": [{"x": p.x, "y": p.y} for p in edge.controls],
            }
            for index, edge in enumerate(path.segments)
        ],
    }


def _rectangle(panel):
    if set(panel) != {"template", "id", "name", "width_mm", "height_mm", "grainline"}:
        raise ValueError("GARMENT_RECTANGLE_FIELDS_INVALID")
    width, height = panel["width_mm"], panel["height_mm"]
    if (
        type(width) not in (float, int)
        or type(height) not in (float, int)
        or width <= 0
        or height <= 0
    ):
        raise ValueError("GARMENT_RECTANGLE_DIMENSIONS_INVALID")
    return {
        "id": panel["id"],
        "name": panel["name"],
        "grainline": panel["grainline"],
        "outline": _contour(
            [[0.0, 0.0, 0], [width, 0.0, 0], [width, height, 0], [0.0, height, 0]], True
        ),
    }


def _asset_hash(path):
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(str(source))
    sha = hashlib.sha256()
    with source.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    return str(source), sha.hexdigest()


def normalize_prepare_input(engine, value):
    """Return (strict spec, signed-retention provenance, unresolved actions).

    The envelope is explicit. Ordinary GarmentSpecV1 inputs are still validated
    exactly as before; none of these defaults relax their public schema.
    """
    if not isinstance(value, dict) or "prepare_version" not in value:
        return GarmentSpecV1.model_validate(value), None, []
    request = PrepareInput.model_validate(value)
    canonical_bytes(value)  # finite/depth/node limits before geometry or file IO
    design, blockers = deepcopy(request.design), []
    for field in ("panels", "seams", "materials"):
        if field in design and (
            type(design[field]) is not list or any(type(row) is not dict for row in design[field])
        ):
            raise ValueError("GARMENT_PREPARE_DESIGN_ROWS_INVALID")
    forbidden = {
        "quality_profile",
        "output_profile",
        "budget",
        "template_assumptions",
    } & design.keys()
    if forbidden:
        raise ValueError("GARMENT_PREPARE_DESIGN_PROFILE_FIELDS_FORBIDDEN")
    source = {"kind": "deterministic_design", "design_sha256": digest(design)}
    if request.draft_id is not None:
        if {"panels", "seams"} & design.keys():
            raise ValueError("GARMENT_STORED_DRAFT_GEOMETRY_OVERRIDE_FORBIDDEN")
        draft = engine.pattern_drafts.load(request.draft_id)
        record = engine.pattern_drafts.record(request.draft_id)
        try:
            scaled = engine.pattern_drafts.load_scaled(request.draft_id)
        except (ValueError, LookupError, OSError):
            if draft.units != "mm":
                return (
                    None,
                    None,
                    [
                        {
                            "feature": "draft.scale",
                            "target": request.draft_id,
                            "reason_code": "GARMENT_DRAFT_SCALE_REQUIRED",
                            "next_action": (
                                'Preview the existing draft with observed avatar measurements or'
                                ' explicit panel dimensions; normalized image coordinates are '
                                'not millimetres.'
                            ),
                        }
                    ],
                )
            from .pattern_drafts import scale_draft

            scaled = scale_draft(draft, {})
        source = {
            "kind": "stored_pattern_draft",
            "draft_id": request.draft_id,
            "analysis_sha256": digest(draft.model_dump(mode="json")),
            "scaled_sha256": digest(scaled),
            "source_sha256": record["normalized_sha256"],
        }
        panel_ids = {panel["id"] for panel in scaled["panels"]}
        seam_names = {seam["name"] for seam in scaled["seams"]}
        if set(request.panel_details) - panel_ids or set(request.seam_details) - seam_names:
            raise ValueError("GARMENT_DRAFT_DETAIL_TARGET_UNKNOWN")
        design["panels"], design["seams"] = [], []
        for panel in scaled["panels"]:
            details = deepcopy(request.panel_details.get(panel["id"], {}))
            if set(details) - {"grainline", "notches", "source_constraints"}:
                raise ValueError("GARMENT_DRAFT_PANEL_DETAILS_INVALID")
            if "grainline" not in details:
                blockers.append(
                    {
                        "feature": "draft.grainline",
                        "target": panel["id"],
                        "reason_code": "GARMENT_DRAFT_SEMANTICS_REQUIRED",
                        "next_action": (
                            'Specify the intended material grain direction for this panel; image'
                            ' axes are not grainline evidence.'
                        ),
                    }
                )
                continue
            design["panels"].append(
                {
                    "id": panel["id"],
                    "name": panel["name"],
                    "outline": _contour(panel["points"], True),
                    **details,
                    "internal_shapes": [
                        {
                            "id": f"internal-{i}",
                            "kind": line["kind"],
                            "contour": _contour(line["points"], line["closed"]),
                        }
                        for i, line in enumerate(panel["internal_lines"])
                    ],
                }
            )
        for index, seam in enumerate(scaled["seams"]):
            details = deepcopy(request.seam_details.get(seam["name"], {}))
            if set(details) - {"intent", "max_mismatch_ratio", "duplicate_policy"}:
                raise ValueError("GARMENT_DRAFT_SEAM_DETAILS_INVALID")
            if (
                seam.get("allowed_length_ratio") not in (None, [1.0, 1.0], (1.0, 1.0))
                and not details
            ):
                blockers.append(
                    {
                        "feature": "draft.seam",
                        "target": seam["name"],
                        "reason_code": "GARMENT_DRAFT_SEMANTICS_REQUIRED",
                        "next_action": (
                            'Specify match/ease/gather intent and allowed mismatch for this '
                            'unequal seam; no ease is inferred.'
                        ),
                    }
                )
                continue
            ends = {
                side: {
                    "panel_id": seam[side]["panel_id"],
                    "shape_id": "outline",
                    "edge_id": f"e{seam[side]['segment_index']}",
                    "arc_start": 0.0,
                    "arc_end": 1.0,
                    "reverse": seam[side]["reversed"],
                }
                for side in ("first", "second")
            }
            design["seams"].append(
                {
                    "id": f"seam-{index}",
                    **ends,
                    "intent": "match",
                    "max_mismatch_ratio": 0.0,
                    "duplicate_policy": "reject",
                    **details,
                }
            )
    else:
        if request.panel_details or request.seam_details:
            raise ValueError("GARMENT_DRAFT_REFERENCE_REQUIRED_FOR_DETAILS")
        design["panels"] = [
            _rectangle(panel) if panel.get("template") == "rectangle_mm_v1" else panel
            for panel in design.get("panels", [])
        ]
    for material in design.get("materials", []):
        if (
            type(material.get("asset_path")) is not str
            or type(material.get("textures", [])) is not list
            or any(
                type(row) is not dict or type(row.get("path")) is not str
                for row in material.get("textures", [])
            )
        ):
            raise ValueError("GARMENT_PREPARE_ASSET_REFERENCE_INVALID")
        for item, path_key, hash_key in [
            (material, "asset_path", "asset_sha256"),
            *((texture, "path", "sha256") for texture in material.get("textures", [])),
        ]:
            try:
                path, sha = _asset_hash(item[path_key])
            except FileNotFoundError:
                blockers.append(
                    {
                        "feature": "material.asset",
                        "target": item[path_key],
                        "reason_code": "GARMENT_ASSET_MISSING",
                    }
                )
                continue
            if hash_key in item and item[hash_key] != sha:
                blockers.append(
                    {
                        "feature": "material.asset",
                        "target": path,
                        "reason_code": "GARMENT_ASSET_SOURCE_HASH_CHANGED",
                    }
                )
            item[path_key], item[hash_key] = path, sha
    resolved, profile_blockers = resolve_profile(request.profile_id, request.goals, request.budget)
    blockers.extend(profile_blockers)
    if blockers:
        return None, None, blockers
    profiles, provenance = resolved
    design = {
        "spec_version": 1,
        "coordinate_system": "mm_x_right_y_up",
        "measurement_bindings": [],
        "seams": [],
        "intended_openings": [],
        "materials": [],
        "arrangement": [],
        "folds": [],
        "repair_parameters": [],
        **design,
        **profiles,
        "template_assumptions": [
            "prepare_source_v1:" + digest({"source": source, "profile": provenance})
        ],
    }
    return GarmentSpecV1.model_validate(design), {"source": source, "profile": provenance}, []


def input_handoff():
    return {
        "prepare_version": 1,
        "input_schema": PrepareInput.model_json_schema(),
        "available_profiles": [
            {
                "id": PROFILE_ID,
                "output": "editable_project",
                "supported_goals": ["collision_free", "fit"],
                "unsupported_without_source_profile": [
                    "material_strain_limits",
                    "mesh_output_quality",
                ],
            }
        ],
        "image_analysis_tool": "md_pattern_from_image",
        "image_analysis_action": "analyze",
        "design_note": (
            'Use the existing multimodal client; supply design semantics only, never '
            'native IDs, hashes or adapter receipts.'
        ),
    }

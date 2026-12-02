"""Contracts for a trusted, fully observed scene-replacing pattern import.

The legacy pattern JSON format does not carry a complete material or 3D scene.
No default adapter claims it can restore those missing values. Installed runtime
adapters must capture and verify the actual preservation scope before admission.
"""

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass

from .shared.codec import digest

PRESERVATION_SCOPES = frozenset(
    {
        "global_material_catalog",
        "material_physics",
        "material_appearance",
        "textures",
        "panel_assignments",
        "internal_shapes",
        "folds",
        "seams",
        "arrangement",
        "layers",
        "avatar",
        "trim",
        "graphic",
        "current_3d",
    }
)


class PreservationUnavailable(ValueError):
    def __init__(self, message, *, diagnostics=None):
        super().__init__(message)
        self.diagnostics = diagnostics


def capture_diagnostics(md):
    """Expose installed concrete partial routes without admitting full reimport.

    Wire dictionaries and caller-supplied capability flags cannot install an adapter.
    No capture, native mutation or checkpoint is performed by this preflight helper.
    """
    from .native_preservation import NativePreservationStateAdapter

    adapter = getattr(md, "preservation_state_adapter", None)
    if isinstance(adapter, NativePreservationStateAdapter):
        return adapter.capture_diagnostics()
    return {
        "full_reimport_supported": False,
        "capture_available": False,
        "current_partial_scope": [],
        "layer_restore_available": False,
        "assignment_restore_available": False,
        "catalog_asset_restore_available": False,
        "blockers": [
            "PARENT_NATIVE_PRESERVATION_CONTEXT_UNAVAILABLE",
            "ZFAB_READD_STYLE_CHIP_LOSS_OBSERVED",
            "MATERIAL_HIDDEN_PHYSICS_AND_TEXTURE_IDENTITY_UNOBSERVED",
            "COLORWAY_APPLICABILITY_UNOBSERVED",
            "SELECTIVE_CURRENT_3D_RESTORE_AND_READBACK_UNAVAILABLE",
        ],
    }


@dataclass(frozen=True)
class PreparedReimport:
    plan_id: str
    document_id: str
    document_epoch: int
    mesh_epoch: int
    payload_sha256: str
    checkpoint_id: str
    verified_capabilities: frozenset
    source_identity_sha256: str


@dataclass(frozen=True)
class VerifiedReimport:
    document_id: str
    document_epoch: int
    mesh_epoch: int
    postconditions: dict
    panel_indices: dict
    internal_indices: dict
    fabric_indices: dict
    source_identity_sha256: str


class ReimportPreservationAdapter(ABC):
    """Trusted Python integration, never an approved flag from a wire request.

    prepare must reject absent current-3D/material capture or restoration routes,
    including unrelated objects and unused materials. It captures one checkpoint.
    guard checks the current document and protected state immediately before entry.
    restore rebinds every locator and verifies actual values, including fold/seam
    targets and drape geometry; arrangement alone does not verify current 3D.
    """

    @abstractmethod
    async def prepare(self, md, document, panels, fabrics):
        raise NotImplementedError

    @abstractmethod
    async def guard(self, md, prepared):
        raise NotImplementedError

    @abstractmethod
    async def restore(self, md, prepared, imported_document):
        raise NotImplementedError


async def prepare_reimport(md, document, panels, fabrics):
    adapter = getattr(md, "reimport_adapter", None)
    if not isinstance(adapter, ReimportPreservationAdapter):
        raise PreservationUnavailable(
            "REIMPORT_PRESERVATION_UNAVAILABLE: this runtime cannot capture, restore and "
            "verify the complete material catalog and current 3D scene; use in-place sewing/edits",
            diagnostics=capture_diagnostics(md),
        )
    prepared = await adapter.prepare(md, document, panels, fabrics)
    if (
        not isinstance(prepared, PreparedReimport)
        or prepared.verified_capabilities != PRESERVATION_SCOPES
        or prepared.payload_sha256 != digest(document)
        or not prepared.plan_id
        or not prepared.document_id
        or not prepared.checkpoint_id
        or type(prepared.document_epoch) is not int
        or prepared.document_epoch < 0
        or type(prepared.mesh_epoch) is not int
        or prepared.mesh_epoch < 0
        or len(prepared.source_identity_sha256) != 64
    ):
        raise PreservationUnavailable("REIMPORT_PRESERVATION_CAPTURE_INCOMPLETE")
    return adapter, prepared


def validate_reimport_readback(prepared, verified, panels, fabric_keys):
    names = [panel.name for panel in panels]
    if (
        not isinstance(verified, VerifiedReimport)
        or verified.document_id != prepared.document_id
        or type(verified.document_epoch) is not int
        or type(verified.mesh_epoch) is not int
        or verified.document_epoch <= prepared.document_epoch
        or verified.mesh_epoch <= prepared.mesh_epoch
        or verified.source_identity_sha256 != prepared.source_identity_sha256
        or set(verified.postconditions) != PRESERVATION_SCOPES
        or any(value != "passed" for value in verified.postconditions.values())
        or len(names) != len(set(names))
        or set(verified.panel_indices) != set(names)
        or set(verified.internal_indices) != set(names)
        or set(verified.fabric_indices) != set(fabric_keys)
    ):
        raise PreservationUnavailable("REIMPORT_PRESERVATION_READBACK_UNCONFIRMED")
    indices = list(verified.panel_indices.values())
    if any(type(index) is not int or index < 0 for index in indices) or len(set(indices)) != len(
        indices
    ):
        raise PreservationUnavailable("REIMPORT_PANEL_REBIND_AMBIGUOUS")
    for panel in panels:
        children = verified.internal_indices[panel.name]
        if set(children) != {entry[0] for entry in panel.internals}:
            raise PreservationUnavailable("REIMPORT_INTERNAL_REBIND_INCOMPLETE")
        values = list(children.values())
        if any(type(index) is not int or index < 0 for index in values) or len(set(values)) != len(
            values
        ):
            raise PreservationUnavailable("REIMPORT_INTERNAL_REBIND_AMBIGUOUS")
    if any(type(index) is not int or index < 0 for index in verified.fabric_indices.values()):
        raise PreservationUnavailable("REIMPORT_FABRIC_REBIND_UNCONFIRMED")
    return verified


def semantic_rebind(sources, observed):
    """Bind unique names plus source signatures; native indices never provide identity."""
    result, used = {}, set()
    for source in sources:
        semantic_id = source["semantic_id"]
        if (
            type(semantic_id) is not str
            or not semantic_id
            or type(source.get("name")) is not str
            or not source["name"]
            or type(source.get("source_signature")) is not str
            or not source["source_signature"]
        ):
            raise PreservationUnavailable("REIMPORT_SOURCE_IDENTITY_MISSING")
        matches = [
            row
            for row in observed
            if row.get("name") == source["name"]
            and row.get("source_signature") == source["source_signature"]
        ]
        if semantic_id in result or len(matches) != 1:
            raise PreservationUnavailable("REIMPORT_SEMANTIC_REBIND_AMBIGUOUS:" + semantic_id)
        locator = matches[0].get("native_index")
        if type(locator) is not int or locator < 0 or locator in used:
            raise PreservationUnavailable("REIMPORT_NATIVE_LOCATOR_AMBIGUOUS:" + semantic_id)
        result[semantic_id] = locator
        used.add(locator)
    return result


def unique_geometry_entry(candidates, expected, *, closed=False, tolerance_mm=0.05):
    """Unique ordered line/control geometry match; distance alone never binds a shape.

    Closed shapes allow a rotated start vertex, but preserve traversal. This is
    intentionally unavailable for layouts with extra or missing control points.
    """
    expected = [tuple(point) for point in expected]
    if (
        len(expected) < 2
        or not math.isfinite(tolerance_mm)
        or tolerance_mm <= 0
        or any(len(point) != 2 or not all(math.isfinite(x) for x in point) for point in expected)
    ):
        raise PreservationUnavailable("FOLD_SOURCE_GEOMETRY_INVALID")
    if closed and expected[0] == expected[-1]:
        expected = expected[:-1]
    matches = []
    for entry in candidates:
        points = []
        try:
            for line in entry["LineList"]:
                for row in line["PointList"]:
                    point = (float(row["Position"]["x"]), float(row["Position"]["y"]))
                    if not points or point != points[-1]:
                        points.append(point)
        except (ValueError, TypeError, KeyError):
            continue
        if closed and points and points[0] == points[-1]:
            points = points[:-1]
        if len(points) != len(expected):
            continue
        offsets = range(len(points)) if closed else (0,)
        distance = min(
            max(
                math.dist(expected[i], points[(i + offset) % len(points)])
                for i in range(len(points))
            )
            for offset in offsets
        )
        if math.isfinite(distance) and distance <= tolerance_mm:
            matches.append(entry)
    if len(matches) != 1:
        raise PreservationUnavailable("FOLD_GEOMETRY_BINDING_AMBIGUOUS_OR_UNAVAILABLE")
    return matches[0]

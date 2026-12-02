"""Versioned garment input. These are design values, never native handles or grants."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Number = Annotated[float, Field(allow_inf_nan=False)]
Identifier = Annotated[str, Field(min_length=1, max_length=256, pattern=r"^[A-Za-z0-9_.:-]+$")]
Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class SpecModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)


class Point2(SpecModel):
    x: Number
    y: Number


class GarmentSegment(SpecModel):
    id: Identifier
    kind: Literal["line", "cubic", "host_sampled"]
    start: Point2
    end: Point2
    controls: list[Point2] = Field(default_factory=list, max_length=2)
    sampling_adapter: Identifier | None = None

    @model_validator(mode="after")
    def layout(self):
        if len(self.controls) != (2 if self.kind == "cubic" else 0):
            raise ValueError("SEGMENT_CONTROL_LAYOUT_INVALID")
        if self.kind == "host_sampled" and self.sampling_adapter is None:
            raise ValueError("HOST_SAMPLING_ADAPTER_REQUIRED")
        return self


class GarmentContour(SpecModel):
    segments: list[GarmentSegment] = Field(min_length=1, max_length=4096)
    closed: bool


class GarmentInternal(SpecModel):
    id: Identifier
    kind: Literal["internal", "dart", "fold", "placement"]
    contour: GarmentContour


class GarmentNotch(SpecModel):
    id: Identifier
    edge_id: Identifier
    arc_ratio: Number = Field(ge=0, le=1)


class PanelConstraint(SpecModel):
    dimension: Literal["width", "height"]
    target_mm: Number = Field(gt=0)
    tolerance_mm: Number = Field(gt=0)


class GarmentPanel(SpecModel):
    id: Identifier
    name: Annotated[str, Field(min_length=1, max_length=256)]
    outline: GarmentContour
    internal_shapes: list[GarmentInternal] = Field(default_factory=list, max_length=64)
    notches: list[GarmentNotch] = Field(default_factory=list, max_length=256)
    grainline: Point2
    source_constraints: list[PanelConstraint] = Field(default_factory=list)

    @model_validator(mode="after")
    def identity(self):
        if not self.outline.closed:
            raise ValueError("PANEL_OUTLINE_MUST_BE_CLOSED")
        if self.grainline.x == 0 and self.grainline.y == 0:
            raise ValueError("GRAINLINE_DIRECTION_REQUIRED")
        shapes = [shape.id for shape in self.internal_shapes]
        if len(set(shapes)) != len(shapes) or "outline" in shapes:
            raise ValueError("PANEL_SHAPE_IDS_INVALID")
        for contour in [self.outline, *(shape.contour for shape in self.internal_shapes)]:
            ids = [edge.id for edge in contour.segments]
            if len(set(ids)) != len(ids):
                raise ValueError("PANEL_EDGE_IDS_INVALID")
        if len({notch.id for notch in self.notches}) != len(self.notches):
            raise ValueError("PANEL_NOTCH_IDS_INVALID")
        if any(
            notch.edge_id not in {edge.id for edge in self.outline.segments}
            for notch in self.notches
        ):
            raise ValueError("PANEL_NOTCH_EDGE_UNKNOWN")
        return self


class MeasurementBinding(SpecModel):
    measurement_id: Identifier
    panel_id: Identifier
    dimension: Literal["width", "height"]
    ratio: Number = Field(gt=0)
    ease_mm: Number
    tolerance_mm: Number = Field(gt=0)
    scale_min: Number = Field(gt=0)
    scale_max: Number = Field(gt=0)

    @model_validator(mode="after")
    def bounds(self):
        if self.scale_min > self.scale_max:
            raise ValueError("MEASUREMENT_SCALE_BOUNDS_INVALID")
        return self


class GarmentSeamEnd(SpecModel):
    panel_id: Identifier
    shape_id: Identifier
    edge_id: Identifier
    arc_start: Number = Field(ge=0, lt=1)
    arc_end: Number = Field(gt=0, le=1)
    reverse: bool

    @model_validator(mode="after")
    def interval(self):
        if self.arc_start >= self.arc_end:
            raise ValueError("SEAM_INTERVAL_INVALID")
        return self


class GarmentSeam(SpecModel):
    id: Identifier
    first: GarmentSeamEnd
    second: GarmentSeamEnd
    intent: Literal["match", "ease", "gather"]
    max_mismatch_ratio: Number = Field(ge=0, lt=1)
    duplicate_policy: Literal["reject", "reuse_identical", "allow_parallel"]


class GarmentOpening(SpecModel):
    id: Identifier
    endpoint: GarmentSeamEnd


class TextureReference(SpecModel):
    path: str = Field(min_length=1)
    sha256: Hash
    semantic: Literal["albedo", "roughness", "normal", "metallic", "opacity", "displacement"]
    color_space: Literal["srgb", "linear", "data"]
    tangent_convention: Literal["directx", "opengl"] | None = None


class GarmentMaterial(SpecModel):
    id: Identifier
    asset_path: str = Field(min_length=1)
    asset_sha256: Hash
    panel_ids: list[Identifier] = Field(min_length=1)
    face: Literal["front", "back", "both", "side"]
    required_physics: list[Identifier]
    required_appearance: list[Identifier]
    textures: list[TextureReference] = Field(default_factory=list)


class GarmentArrangement(SpecModel):
    panel_id: Identifier
    avatar_landmark: Identifier
    offset_mm: list[Number] = Field(min_length=3, max_length=3)
    rotation_degrees: list[Number] = Field(min_length=3, max_length=3)
    layer: int = Field(ge=0)
    strengthen: bool
    release_strengthen_before_final: bool


class GarmentFold(SpecModel):
    id: Identifier
    kind: Literal["internal", "seam"]
    panel_id: Identifier | None = None
    target_id: Identifier
    angle_degrees: Number
    strength: Number = Field(ge=0)


class GarmentSurfaceMeasurement(SpecModel):
    """Dimensions of explicitly selected surfaces in canonical 3D mm coordinates."""

    kind: Literal["extent", "section_circumference"]
    panel_ids: list[Identifier] = Field(min_length=1, max_length=128)
    axis: int = Field(ge=0, le=2)
    coordinate_mm: Number | None = None
    contour_index: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def method_arguments(self):
        from .garment_fit import validate_measurement

        validate_measurement(self.model_dump(mode="json"))
        return self


class MetricRule(SpecModel):
    unit: str = Field(min_length=1)
    min: Number | None = None
    max: Number | None = None
    required: bool
    minimum_coverage: Number = Field(ge=0, le=1)
    region: Identifier | None = None
    sample_min: Number | None = None
    sample_max: Number | None = None
    measurement: GarmentSurfaceMeasurement | None = None

    @model_validator(mode="after")
    def threshold(self):
        if self.measurement is not None and (
            self.sample_min is not None or self.sample_max is not None
        ):
            raise ValueError("FIT_SAMPLE_THRESHOLDS_FORBIDDEN")
        if self.min is None and self.max is None:
            raise ValueError("QUALITY_THRESHOLD_REQUIRED")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("QUALITY_THRESHOLD_INTERVAL_INVALID")
        if (
            self.sample_min is not None
            and self.sample_max is not None
            and self.sample_min > self.sample_max
        ):
            raise ValueError("QUALITY_SAMPLE_THRESHOLD_INTERVAL_INVALID")
        return self


class GarmentQualityProfile(SpecModel):
    id: Identifier
    metrics: dict[Identifier, MetricRule] = Field(min_length=1)
    not_applicable: list[Identifier] = Field(default_factory=list)

    @model_validator(mode="after")
    def measurement_contracts(self):
        for name, rule in self.metrics.items():
            if rule.measurement is not None and (not name.startswith("fit.") or rule.unit != "mm"):
                raise ValueError("FIT_METRIC_NAME_AND_MM_UNIT_REQUIRED")
        return self


class FinalMeshMetricRule(SpecModel):
    unit: str = Field(min_length=1)
    min: Number | None = None
    max: Number | None = None
    required: bool


class OutputTextureRequirement(SpecModel):
    slot: str = Field(min_length=1)
    channel: Literal["albedo", "roughness", "normal", "metalness", "opacity"]
    color_space: Literal["sRGB", "linear", "data"]
    tangent_convention: str | None


class GarmentMeshQualitySpec(SpecModel):
    """Explicit final-output thresholds; no defaults manufacture a passing mesh."""

    id: Identifier
    metrics: dict[Identifier, FinalMeshMetricRule] = Field(min_length=1)
    skinned: bool = False
    intentional_uv_stacks: list[Annotated[list[str], Field(min_length=2, max_length=2)]] = Field(
        default_factory=list
    )
    uv_domain: list[Number] = Field(
        default_factory=lambda: [0.0, 0.0, 1.0, 1.0], min_length=4, max_length=4
    )
    material_slots: list[str] = Field(default_factory=list)
    texture_requirements: list[OutputTextureRequirement] = Field(default_factory=list)
    target_skeleton: str | None = None
    deformation_poses: list[str] = Field(default_factory=list)
    render_thickness_mm: Number | None = Field(default=None, ge=0)
    simulation_collision_thickness_mm: Number | None = Field(default=None, ge=0)

    def to_runtime_profile(self):
        from .output_quality import profile_from_mapping

        value = self.model_dump(mode="json")
        value["metrics"] = {
            name: rule.model_dump(mode="json", exclude_none=True)
            for name, rule in self.metrics.items()
        }
        return profile_from_mapping(value)

    @model_validator(mode="after")
    def runtime_contract(self):
        self.to_runtime_profile()
        return self


class GarmentOutputProfile(SpecModel):
    id: Identifier
    editable_project: bool
    formats: list[Literal["obj", "fbx", "usd", "gltf"]]
    consumer_id: Identifier | None
    require_consumer: bool
    retopology: bool
    skinned: bool
    mesh_quality: GarmentMeshQualitySpec | None = None

    @model_validator(mode="after")
    def requested_output(self):
        if not self.editable_project or len(set(self.formats)) != len(self.formats):
            raise ValueError("EDITABLE_PROJECT_AND_UNIQUE_OUTPUTS_REQUIRED")
        if self.require_consumer and self.consumer_id is None:
            raise ValueError("OUTPUT_CONSUMER_REQUIRED")
        if self.mesh_quality is not None and self.mesh_quality.skinned != self.skinned:
            raise ValueError("OUTPUT_SKINNING_QUALITY_PROFILE_MISMATCH")
        return self


class RepairParameter(SpecModel):
    panel_id: Identifier
    parameter: Identifier
    min: Number
    max: Number

    @model_validator(mode="after")
    def bounded(self):
        if self.min > self.max:
            raise ValueError("REPAIR_BOUNDS_INVALID")
        return self


class GarmentBudget(SpecModel):
    seconds: Number = Field(gt=0)
    native_calls: int = Field(gt=0)
    repairs: int = Field(ge=0)


class GarmentExecutionScope(SpecModel):
    """Requested lifecycle only. Native ownership evidence is never public input."""

    mode: Literal["existing_document", "owned_project", "generated_candidate"] = "existing_document"
    output_root: str | None = None

    @model_validator(mode="after")
    def absolute_root(self):
        if self.mode == "generated_candidate" and self.output_root is None:
            raise ValueError("GARMENT_GENERATED_OUTPUT_ROOT_REQUIRED")
        if self.output_root is not None:
            from pathlib import Path

            if not self.output_root or not Path(self.output_root).is_absolute():
                raise ValueError("GARMENT_EXECUTION_OUTPUT_ROOT_MUST_BE_ABSOLUTE")
        return self


class GarmentSpecV1(SpecModel):
    spec_version: Literal[1]
    garment_id: Identifier
    avatar_ref: Identifier
    coordinate_system: Literal["mm_x_right_y_up"]
    measurement_bindings: list[MeasurementBinding]
    panels: list[GarmentPanel] = Field(min_length=1, max_length=128)
    seams: list[GarmentSeam] = Field(max_length=1024)
    intended_openings: list[GarmentOpening]
    materials: list[GarmentMaterial]
    arrangement: list[GarmentArrangement]
    folds: list[GarmentFold]
    quality_profile: GarmentQualityProfile
    output_profile: GarmentOutputProfile
    repair_parameters: list[RepairParameter]
    budget: GarmentBudget
    template_assumptions: list[str]
    execution_scope: GarmentExecutionScope = Field(default_factory=GarmentExecutionScope)

    @model_validator(mode="after")
    def references(self):
        panels = {panel.id: panel for panel in self.panels}
        if len(panels) != len(self.panels) or len({s.id for s in self.seams}) != len(self.seams):
            raise ValueError("GARMENT_DUPLICATE_SEMANTIC_ID")
        for items in (self.materials, self.folds, self.intended_openings):
            if len({item.id for item in items}) != len(items):
                raise ValueError("GARMENT_DUPLICATE_SEMANTIC_ID")
        if len({item.panel_id for item in self.arrangement}) != len(self.arrangement):
            raise ValueError("GARMENT_ARRANGEMENT_DUPLICATE")
        if len({(item.panel_id, item.parameter) for item in self.repair_parameters}) != len(
            self.repair_parameters
        ):
            raise ValueError("GARMENT_REPAIR_PARAMETER_DUPLICATE")
        if any(
            name not in self.quality_profile.metrics for name in self.quality_profile.not_applicable
        ):
            raise ValueError("QUALITY_NOT_APPLICABLE_METRIC_UNKNOWN")
        for item in [*self.measurement_bindings, *self.arrangement, *self.repair_parameters]:
            if item.panel_id not in panels:
                raise ValueError("GARMENT_PANEL_REF_UNKNOWN")
        for material in self.materials:
            if any(panel_id not in panels for panel_id in material.panel_ids):
                raise ValueError("GARMENT_MATERIAL_PANEL_UNKNOWN")
        for rule in self.quality_profile.metrics.values():
            if rule.measurement is not None and not set(rule.measurement.panel_ids) <= set(panels):
                raise ValueError("GARMENT_FIT_PANEL_UNKNOWN")
        endpoints = [end for seam in self.seams for end in (seam.first, seam.second)]
        endpoints += [opening.endpoint for opening in self.intended_openings]
        for end in endpoints:
            panel = panels.get(end.panel_id)
            paths = (
                {"outline": panel.outline, **{s.id: s.contour for s in panel.internal_shapes}}
                if panel
                else {}
            )
            contour = paths.get(end.shape_id)
            if contour is None or end.edge_id not in {edge.id for edge in contour.segments}:
                raise ValueError("GARMENT_SEAM_EDGE_UNKNOWN")
        seam_ids = {seam.id for seam in self.seams}
        for fold in self.folds:
            if fold.kind == "seam":
                if fold.target_id not in seam_ids:
                    raise ValueError("GARMENT_FOLD_SEAM_UNKNOWN")
            elif fold.panel_id not in panels or fold.target_id not in {
                shape.id for shape in panels[fold.panel_id].internal_shapes
            }:
                raise ValueError("GARMENT_FOLD_INTERNAL_UNKNOWN")
        return self

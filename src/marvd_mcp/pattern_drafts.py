from __future__ import annotations

import hashlib
import math
import uuid
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageOps
from pydantic import ValidationError

from .atomic import atomic_write_json, read_json
from .config import DRAFTS_DIR
from .geometry.curve_codec import BEZIER, POLYLINE, STRAIGHT, TypedPoint, contour
from .geometry.model import GeometryError, GeometryTolerance, Point
from .geometry.outline import arc_length, flatten, segment_bounds, validate_path
from .models import DraftPanel, DraftPoint, PatternDraftV1

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
MAX_IMAGE_BYTES = 25 * 1024 * 1024
MAX_IMAGE_EDGE = 8192
EASE = {"close": 0.02, "regular": 0.06, "loose": 0.12}
REQUIRED_MEASUREMENTS = {"bust_mm", "waist_mm", "hip_mm", "height_mm"}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _segments(
    points: list[tuple[float, float]],
) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    return list(zip(points, points[1:] + points[:1], strict=True))


def _orientation(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _intersects(
    first: tuple[tuple[float, float], tuple[float, float]],
    second: tuple[tuple[float, float], tuple[float, float]],
) -> bool:
    a, b = first
    c, d = second
    return (
        _orientation(a, b, c) * _orientation(a, b, d) < 0
        and _orientation(c, d, a) * _orientation(c, d, b) < 0
    )


def polygon_area(points: list[tuple[float, float]]) -> float:
    return abs(
        sum(
            points[index][0] * points[(index + 1) % len(points)][1]
            - points[(index + 1) % len(points)][0] * points[index][1]
            for index in range(len(points))
        )
        / 2.0
    )


def validate_panel(panel: DraftPanel) -> list[str]:
    try:
        span = max(
            max(p.x for p in panel.outline) - min(p.x for p in panel.outline),
            max(p.y for p in panel.outline) - min(p.y for p in panel.outline),
            1e-6,
        )
        tolerance = GeometryTolerance(
            length_mm=span * 1e-9, area_mm2=span * span * 1e-9, curve_validation_mm=span * 1e-5
        )
        validate_path(_logical(panel.outline, closed=True), tolerance=tolerance)
        for line in panel.internal_lines:
            validate_path(_logical(line.points, closed=line.closed), tolerance=tolerance)
        return []
    except GeometryError as error:
        message = {
            "ZERO_AREA": "outline area is zero",
            "SELF_INTERSECTION_OR_TOUCH": "outline self-intersects",
        }.get(error.reason_code, error.reason_code)
        return [f"{panel.id}: {message}"]


def _logical(points, *, closed=True):
    kinds = {0: STRAIGHT, 2: POLYLINE, 3: BEZIER}
    typed = tuple(TypedPoint(kinds[point.point_type], Point(point.x, point.y)) for point in points)
    return contour(typed, closed=closed)


def _scaled_logical(points, *, closed=True):
    return _logical([DraftPoint(x=p[0], y=p[1], point_type=p[2]) for p in points], closed=closed)


def validate_draft(draft: PatternDraftV1) -> list[str]:
    errors: list[str] = []
    panel_ids = {panel.id for panel in draft.panels}
    if len(panel_ids) != len(draft.panels):
        errors.append("panel ids must be unique")
    for panel in draft.panels:
        errors.extend(validate_panel(panel))
    for seam in draft.seams:
        for endpoint in (seam.first, seam.second):
            panel = next((item for item in draft.panels if item.id == endpoint.panel_id), None)
            if panel is None:
                errors.append(f"{seam.name}: unknown panel {endpoint.panel_id}")
            else:
                try:
                    count = len(_logical(panel.outline).segments)
                    if endpoint.segment_index >= count:
                        errors.append(f"{seam.name}: segment index is outside {endpoint.panel_id}")
                except GeometryError:
                    pass  # The panel error already records its unresolved curve.
        if seam.allowed_length_ratio is not None:
            lo, hi = seam.allowed_length_ratio
            if not (math.isfinite(lo) and math.isfinite(hi) and 0 < lo <= hi):
                errors.append(
                    f"{seam.name}: allowed_length_ratio must be positive finite [min,max]"
                )
    return errors


def _bounds(points: list[DraftPoint]) -> tuple[float, float, float, float]:
    bounds = [segment_bounds(segment) for segment in _logical(points).segments]
    return (
        min(b[0] for b in bounds),
        min(b[1] for b in bounds),
        max(b[2] for b in bounds),
        max(b[3] for b in bounds),
    )


def _measurement_width(panel: DraftPanel, measurements: dict[str, float]) -> float:
    if panel.target_width_mm:
        return panel.target_width_mm
    if panel.body_anchor == "free":
        raise ValueError(f"{panel.id}: free panels require target_width_mm")
    if panel.body_anchor == "shoulder":
        raise ValueError(
            f"{panel.id}: shoulder requires an explicit target_width_mm or measurement constraint"
        )
    key = f"{panel.body_anchor}_mm"
    return measurements[key] * panel.circumference_fraction * (1.0 + EASE[panel.ease_class])


def _scale_points(
    points: list[DraftPoint],
    *,
    left: float,
    top: float,
    scale_x: float,
    scale_y: float,
    offset_x: float,
) -> list[list[float | int]]:
    return [
        [
            offset_x + (point.x - left) * scale_x,
            (point.y - top) * scale_y,
            point.point_type,
        ]
        for point in points
    ]


def scale_draft(draft: PatternDraftV1, measurements: dict[str, float]) -> dict[str, Any]:
    errors = validate_draft(draft)
    if errors:
        raise ValueError("; ".join(errors))
    uses_avatar_scale = draft.units != "mm" and any(
        panel.target_width_mm is None and panel.body_anchor != "free" for panel in draft.panels
    )
    required = REQUIRED_MEASUREMENTS if uses_avatar_scale else set()
    missing = sorted(required - measurements.keys())
    if missing:
        raise ValueError(f"avatar measurements are missing: {', '.join(missing)}")
    if any(
        not math.isfinite(float(measurements[key])) or float(measurements[key]) <= 0
        for key in REQUIRED_MEASUREMENTS & measurements.keys()
    ):
        raise ValueError("avatar measurements must be positive millimetre values")
    panels: list[dict[str, Any]] = []
    cursor_x = 0.0
    for panel in draft.panels:
        left, top, right, bottom = _bounds(panel.outline)
        source_width = right - left
        source_height = bottom - top
        if source_width <= 0 or source_height <= 0:
            raise ValueError(f"{panel.id}: outline bounds are invalid")
        if draft.units == "mm":
            width = source_width
            height = source_height
        else:
            width = _measurement_width(panel, measurements)
            height = panel.target_height_mm or width * source_height / source_width
        scale_x = width / source_width
        scale_y = height / source_height

        internal_lines = [
            {
                "name": line.name,
                "kind": line.kind,
                "closed": line.closed,
                "points": _scale_points(
                    line.points,
                    left=left,
                    top=top,
                    scale_x=scale_x,
                    scale_y=scale_y,
                    offset_x=cursor_x,
                ),
            }
            for line in panel.internal_lines
        ]
        panels.append(
            {
                "id": panel.id,
                "name": panel.name,
                "points": _scale_points(
                    panel.outline,
                    left=left,
                    top=top,
                    scale_x=scale_x,
                    scale_y=scale_y,
                    offset_x=cursor_x,
                ),
                "internal_lines": internal_lines,
                "width_mm": width,
                "height_mm": height,
                "confidence": panel.confidence,
                "source": panel.source,
            }
        )
        cursor_x += width + 100.0
    scaled = {
        "version": 1,
        "garment_type": draft.garment_type,
        "source_sha256": draft.source_sha256,
        "panels": panels,
        "seams": [seam.model_dump(mode="json") for seam in draft.seams],
        "measurements": measurements,
        "warnings": draft.warnings,
    }
    by_id = {panel["id"]: panel for panel in panels}
    for seam in draft.seams:
        lengths = []
        for endpoint in (seam.first, seam.second):
            path = _scaled_logical(by_id[endpoint.panel_id]["points"])
            lengths.append(arc_length(path.segments[endpoint.segment_index]))
        if min(lengths) <= 1e-9:
            raise ValueError(f"{seam.name}: seam length is zero")
        ratio = lengths[0] / lengths[1]
        lo, hi = seam.allowed_length_ratio or (1.0, 1.0)
        # 0.002 mm is the two arc-length approximation bounds, not design ease.
        numerical = 0.002 / min(lengths)
        if ratio < lo - numerical or ratio > hi + numerical:
            raise ValueError(
                f"{seam.name}: seam length mismatch; ratio {ratio:.6g} outside [{lo}, {hi}]"
            )
    scaled["curve_contract"] = "logical_line_cubic_v1"
    scaled["requires_curve_binding"] = any(
        point[2] != 0 for panel in panels for point in panel["points"]
    ) or any(
        point[2] != 0
        for panel in panels
        for line in panel["internal_lines"]
        for point in line["points"]
    )
    return scaled


class PatternDraftStore:
    def __init__(self, root: Path = DRAFTS_DIR) -> None:
        self.root = root

    def _dir(self, draft_id: str) -> Path:
        if not draft_id or any(char not in "0123456789abcdef-" for char in draft_id.lower()):
            raise ValueError("invalid draft id")
        return self.root / draft_id

    def create_request(self, image_path: str, provider: str) -> dict[str, Any]:
        requested = Path(image_path).expanduser()
        if not requested.is_absolute():
            raise ValueError("image_path must be absolute")
        source = requested.resolve()
        if not source.is_file() or source.suffix.lower() not in IMAGE_SUFFIXES:
            raise ValueError("image_path must be an existing supported image")
        if source.stat().st_size > MAX_IMAGE_BYTES:
            raise ValueError("image exceeds the 25 MiB input limit")
        with Image.open(source) as image:
            normalized = ImageOps.exif_transpose(image).convert("RGBA")
            width, height = normalized.size
        if max(width, height) > MAX_IMAGE_EDGE:
            raise ValueError("image dimensions exceed the 8192 pixel edge limit")
        draft_id = str(uuid.uuid4())
        directory = self._dir(draft_id)
        directory.mkdir(parents=True, exist_ok=False)
        normalized_path = directory / "input.png"
        normalized.save(normalized_path)
        record = {
            "draft_id": draft_id,
            "status": "awaiting_analysis",
            "provider": provider,
            "source_image": str(source),
            "normalized_image": str(normalized_path),
            "source_sha256": _sha256(source),
            "normalized_sha256": _sha256(normalized_path),
            "width": width,
            "height": height,
        }
        atomic_write_json(directory / "record.json", record)
        return record

    def accept(self, draft_id: str, value: dict[str, Any]) -> PatternDraftV1:
        directory = self._dir(draft_id)
        record = read_json(directory / "record.json", {}) or {}
        if not record:
            raise LookupError(f"unknown draft: {draft_id}")
        payload = dict(value)
        payload["source_image"] = record["normalized_image"]
        payload["source_sha256"] = record["normalized_sha256"]
        try:
            draft = PatternDraftV1.model_validate(payload)
        except ValidationError as error:
            raise ValueError(str(error)) from error
        errors = validate_draft(draft)
        if errors:
            raise ValueError("; ".join(errors))
        atomic_write_json(directory / "draft.json", draft.model_dump(mode="json"))
        record.update(status="analyzed", garment_type=draft.garment_type)
        record.pop("scaled_sha256", None)
        record.pop("preview_draft_sha256", None)
        atomic_write_json(directory / "record.json", record)
        return draft

    def load(self, draft_id: str) -> PatternDraftV1:
        value = read_json(self._dir(draft_id) / "draft.json", None)
        if not isinstance(value, dict):
            raise LookupError(f"draft has no accepted analysis: {draft_id}")
        return PatternDraftV1.model_validate(value)

    def record(self, draft_id: str) -> dict[str, Any]:
        value = read_json(self._dir(draft_id) / "record.json", None)
        if not isinstance(value, dict):
            raise LookupError(f"unknown draft: {draft_id}")
        return value

    def save_scaled(self, draft_id: str, scaled: dict[str, Any]) -> Path:
        path = self._dir(draft_id) / "scaled.json"
        atomic_write_json(path, scaled)
        record = self.record(draft_id)
        record.update(
            status="previewed",
            scaled_sha256=_sha256(path),
            preview_draft_sha256=_sha256(self._dir(draft_id) / "draft.json"),
        )
        atomic_write_json(self._dir(draft_id) / "record.json", record)
        return path

    def load_scaled(self, draft_id: str) -> dict[str, Any]:
        record = self.record(draft_id)
        directory = self._dir(draft_id)
        if (
            record.get("status") != "previewed"
            or record.get("preview_draft_sha256") != _sha256(directory / "draft.json")
            or not (directory / "scaled.json").is_file()
            or record.get("scaled_sha256") != _sha256(directory / "scaled.json")
        ):
            raise ValueError("Preview is missing or stale; regenerate it before commit")
        value = read_json(self._dir(draft_id) / "scaled.json", None)
        if not isinstance(value, dict):
            raise LookupError("preview must be generated before commit")
        return value

    def mark_committed(self, draft_id: str, result: dict[str, Any]) -> None:
        record = self.record(draft_id)
        record.update(status="committed", commit=result)
        atomic_write_json(self._dir(draft_id) / "record.json", record)

    def preview(self, draft_id: str, scaled: dict[str, Any]) -> list[dict[str, Any]]:
        directory = self._dir(draft_id)
        paths_by_panel = []
        for panel in scaled["panels"]:
            paths_by_panel.append(
                (
                    _scaled_logical(panel["points"]),
                    [
                        _scaled_logical(line["points"], closed=line["closed"])
                        for line in panel["internal_lines"]
                    ],
                )
            )
        all_bounds = [
            segment_bounds(edge)
            for outline, internals in paths_by_panel
            for path in (outline, *internals)
            for edge in path.segments
        ]
        min_x, min_y = min(b[0] for b in all_bounds), min(b[1] for b in all_bounds)
        max_x, max_y = max(b[2] for b in all_bounds), max(b[3] for b in all_bounds)
        padding_mm = 10.0
        width_mm = max_x - min_x + 2 * padding_mm
        height_mm = max_y - min_y + 2 * padding_mm

        def project(point):
            # MD coordinates are Cartesian (+Y up); SVG/raster coordinates are +Y down.
            return float(point[0]) - min_x + padding_mm, max_y - float(point[1]) + padding_mm

        def svg_path_data(path):
            def pair(point):
                x, y = project((point.x, point.y))
                return f"{x:.6f},{y:.6f}"

            commands = ["M " + pair(path.segments[0].start)]
            for edge in path.segments:
                if edge.controls:
                    commands.append("C " + " ".join(pair(p) for p in (*edge.controls, edge.end)))
                else:
                    commands.append("L " + pair(edge.end))
            if path.closed:
                commands.append("Z")
            return " ".join(commands)

        def raster_points(path):
            points = [point for edge in path.segments for point in flatten(edge, 0.05)[:-1]]
            points.append(path.segments[-1].end)
            return [
                (x * scale, y * scale) for x, y in (project((point.x, point.y)) for point in points)
            ]

        svg_path = directory / "preview.svg"
        paths = []
        for panel, (outline, internals) in zip(scaled["panels"], paths_by_panel, strict=True):
            stroke = "#d97706" if float(panel["confidence"]) < 0.6 else "black"
            paths.append(
                f'<path d="{svg_path_data(outline)}" fill="none" '
                f'stroke="{stroke}" stroke-width="1" />'
            )
            for path in internals:
                paths.append(
                    f'<path d="{svg_path_data(path)}" fill="none" stroke="#2563eb" '
                    'stroke-width="1" stroke-dasharray="4 2" />'
                )
        svg_path.write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width_mm:.3f} {height_mm:.3f}">'
            + "".join(paths)
            + "</svg>",
            encoding="utf-8",
        )
        scale = min(1600 / width_mm, 900 / height_mm)
        image = Image.new(
            "RGB", (math.ceil(width_mm * scale), math.ceil(height_mm * scale)), "white"
        )
        draw = ImageDraw.Draw(image)
        for panel, (outline, internals) in zip(scaled["panels"], paths_by_panel, strict=True):
            points = raster_points(outline)
            color = "#d97706" if float(panel["confidence"]) < 0.6 else "black"
            draw.polygon(points, outline=color)
            for path in internals:
                internal = raster_points(path)
                draw.line(internal, fill="#2563eb", width=2)
        png_path = directory / "preview.png"
        image.save(png_path)
        return [
            {"type": "image", "path": str(png_path), "sha256": _sha256(png_path)},
            {"type": "svg", "path": str(svg_path), "sha256": _sha256(svg_path)},
        ]


def analysis_schema() -> dict[str, Any]:
    return PatternDraftV1.model_json_schema()

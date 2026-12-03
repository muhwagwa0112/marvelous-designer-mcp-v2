"""Real 3D avatar landmark derivation and skin-clearing arrangement computation (WP-8).

Parses posed avatar OBJ geometry (Y-up MD millimeter coordinates) and combines it with
live ``GetAvatarNameListW``, ``GetAvatarProperties``, ``GetAvatarMeasurements``, and
``GetArrangementList`` readbacks to compute empirical anatomical rings and skin-clearing
3D arrangement offsets before simulation.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ANATOMICAL_HEIGHT_FRACTIONS: dict[str, float] = {
    "ankle": 0.06,
    "knee": 0.28,
    "crotch": 0.45,
    "hip": 0.52,
    "waist": 0.62,
    "bust": 0.72,
    "shoulder": 0.82,
    "neck": 0.85,
}

# Slices where hanging arms in A/T-pose can sit outside the torso cluster in X.
_TORSO_PRUNE_RINGS = frozenset({"hip", "waist", "bust", "neck"})

_UNIT_TO_MM: dict[str, float] = {
    "mm": 1.0,
    "millimeter": 1.0,
    "millimeters": 1.0,
    "cm": 10.0,
    "centimeter": 10.0,
    "centimeters": 10.0,
    "m": 1000.0,
    "meter": 1000.0,
    "meters": 1000.0,
    "in": 25.4,
    "inch": 25.4,
    "inches": 25.4,
}


@dataclass(frozen=True)
class LandmarkRing:
    """Horizontal cross-section ring extracted from an avatar mesh in MD Y-up mm coordinates."""

    name: str
    y_mm: float
    center_xz_mm: tuple[float, float]
    radius_x_mm: float
    radius_z_mm: float
    circumference_mm: float


@dataclass(frozen=True)
class AvatarLandmarkFrame:
    """Live anatomical landmark frame derived from MD avatar metadata and posed OBJ geometry."""

    avatar_name: str
    avatar_index: int
    height_mm: float
    y_min_mm: float
    y_max_mm: float
    measurements: dict[str, float]
    rings: dict[str, LandmarkRing]
    arrangement_plates: dict[str, dict[str, Any]]

    def to_avatar_observation(
        self,
        *,
        avatar_ref: str | None = None,
        source_receipts: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Project this frame into the ``avatar_observation`` schema used by GarmentSpec."""
        ref = avatar_ref or self.avatar_name
        receipts = source_receipts or [
            {"source": "avatar_landmarks_v1", "avatar_name": self.avatar_name}
        ]
        landmarks_mm: dict[str, list[float]] = {}
        for name, ring in self.rings.items():
            cx, cz = ring.center_xz_mm
            landmarks_mm[name] = [round(cx, 3), round(ring.y_mm, 3), round(cz, 3)]
            landmarks_mm[f"{name}_front"] = [
                round(cx, 3),
                round(ring.y_mm, 3),
                round(cz + ring.radius_z_mm, 3),
            ]
            landmarks_mm[f"{name}_back"] = [
                round(cx, 3),
                round(ring.y_mm, 3),
                round(cz - ring.radius_z_mm, 3),
            ]
        if "bust" in self.rings:
            bust = self.rings["bust"]
            landmarks_mm.setdefault(
                "chest_front",
                [
                    round(bust.center_xz_mm[0], 3),
                    round(bust.y_mm, 3),
                    round(bust.center_xz_mm[1] + bust.radius_z_mm, 3),
                ],
            )
            landmarks_mm.setdefault(
                "chest_back",
                [
                    round(bust.center_xz_mm[0], 3),
                    round(bust.y_mm, 3),
                    round(bust.center_xz_mm[1] - bust.radius_z_mm, 3),
                ],
            )
        if "shoulder" in self.rings:
            sh = self.rings["shoulder"]
            landmarks_mm.setdefault(
                "left_shoulder",
                [
                    round(sh.center_xz_mm[0] - sh.radius_x_mm, 3),
                    round(sh.y_mm, 3),
                    round(sh.center_xz_mm[1], 3),
                ],
            )
            landmarks_mm.setdefault(
                "right_shoulder",
                [
                    round(sh.center_xz_mm[0] + sh.radius_x_mm, 3),
                    round(sh.y_mm, 3),
                    round(sh.center_xz_mm[1], 3),
                ],
            )
        observed_measurements = {
            key: {
                "value": float(val),
                "unit": "mm",
                "availability": "observed",
                "coverage": 1,
                "avatar_ref": ref,
                "source_receipts": receipts,
            }
            for key, val in self.measurements.items()
            if math.isfinite(val) and val > 0.0
        }
        return {
            "avatar_ref": ref,
            "avatar_name": self.avatar_name,
            "avatar_index": self.avatar_index,
            "height_mm": round(self.height_mm, 3),
            "y_min_mm": round(self.y_min_mm, 3),
            "y_max_mm": round(self.y_max_mm, 3),
            "measurements": observed_measurements,
            "landmarks_mm": landmarks_mm,
        }


def _parse_obj_vertices(obj_text: str) -> list[tuple[float, float, float]]:
    if not isinstance(obj_text, str) or not obj_text.strip():
        raise ValueError("AVATAR_OBJ_EMPTY")
    vertices: list[tuple[float, float, float]] = []
    for raw_line in obj_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("v ") or line.startswith("v\t"):
            parts = line.split()
            if len(parts) < 4:
                continue
            try:
                x, y, z = float(parts[1]), float(parts[2]), float(parts[3])
            except ValueError as exc:
                raise ValueError("AVATAR_OBJ_VERTEX_INVALID") from exc
            if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                raise ValueError("AVATAR_OBJ_VERTEX_NONFINITE")
            vertices.append((x, y, z))
    if len(vertices) < 3:
        raise ValueError("AVATAR_OBJ_EMPTY")
    return vertices


def _convex_hull_2d(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    unique = sorted(set(points))
    if len(unique) <= 2:
        return unique

    def cross(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[float, float]] = []
    for p in unique:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0.0:
            lower.pop()
        lower.append(p)
    upper: list[tuple[float, float]] = []
    for p in reversed(unique):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0.0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _ellipse_circumference(rx: float, rz: float) -> float:
    if rx <= 0.0 and rz <= 0.0:
        return 0.0
    a, b = max(rx, rz), min(rx, rz)
    if b <= 0.0:
        return 4.0 * a
    term = math.sqrt(max(0.0, (3.0 * a + b) * (a + 3.0 * b)))
    return math.pi * (3.0 * (a + b) - term)


def _prune_detached_arms_in_x(
    slice_pts: list[tuple[float, float, float]], *, gap_threshold_mm: float
) -> list[tuple[float, float, float]]:
    """Keep the central X cluster around median X when arms are detached by a clear air gap."""
    if len(slice_pts) < 6:
        return slice_pts
    ordered = sorted(slice_pts, key=lambda p: p[0])
    xs = [p[0] for p in ordered]
    median_x = xs[len(xs) // 2]

    clusters: list[list[tuple[float, float, float]]] = [[ordered[0]]]
    for pt in ordered[1:]:
        if pt[0] - clusters[-1][-1][0] > gap_threshold_mm:
            clusters.append([pt])
        else:
            clusters[-1].append(pt)
    if len(clusters) == 1:
        return slice_pts

    # Choose the cluster containing or nearest to the torso centerline (median X).
    def cluster_dist(cluster: list[tuple[float, float, float]]) -> float:
        lo, hi = cluster[0][0], cluster[-1][0]
        if lo <= median_x <= hi:
            return 0.0
        return min(abs(median_x - lo), abs(median_x - hi))

    central = min(clusters, key=lambda c: (cluster_dist(c), -len(c)))
    return central if len(central) >= 3 else slice_pts


def extract_avatar_mesh_extents(
    obj_text: str,
) -> tuple[float, float, float, dict[str, LandmarkRing]]:
    """Parse OBJ vertices and return ``(y_min_mm, y_max_mm, height_mm, rings)``."""
    vertices = _parse_obj_vertices(obj_text)
    ys = [v[1] for v in vertices]
    y_min = min(ys)
    y_max = max(ys)
    height = y_max - y_min
    if not math.isfinite(height) or height <= 1e-6:
        raise ValueError("AVATAR_OBJ_ZERO_HEIGHT")

    gap_threshold = max(height * 0.045, 55.0)
    rings: dict[str, LandmarkRing] = {}
    for name, fraction in ANATOMICAL_HEIGHT_FRACTIONS.items():
        y_target = y_min + fraction * height
        slice_pts: list[tuple[float, float, float]] = []
        for mult in (0.02, 0.035, 0.06, 0.1):
            band = max(height * mult, 12.0)
            slice_pts = [v for v in vertices if abs(v[1] - y_target) <= band]
            if len(slice_pts) >= 4:
                break
        if len(slice_pts) < 3:
            # Coarse fallback: take nearest vertices in Y so sparse synthetic meshes work cleanly.
            nearest_k = min(len(vertices), max(4, min(16, len(vertices))))
            slice_pts = sorted(vertices, key=lambda v: abs(v[1] - y_target))[:nearest_k]

        if name in _TORSO_PRUNE_RINGS:
            slice_pts = _prune_detached_arms_in_x(slice_pts, gap_threshold_mm=gap_threshold)

        xs = [p[0] for p in slice_pts]
        zs = [p[2] for p in slice_pts]
        min_x, max_x = min(xs), max(xs)
        min_z, max_z = min(zs), max(zs)
        cx = 0.5 * (min_x + max_x)
        cz = 0.5 * (min_z + max_z)
        rx = 0.5 * (max_x - min_x)
        rz = 0.5 * (max_z - min_z)

        hull = _convex_hull_2d([(p[0], p[2]) for p in slice_pts])
        if len(hull) >= 3:
            perim = 0.0
            for i in range(len(hull)):
                a = hull[i]
                b = hull[(i + 1) % len(hull)]
                perim += math.hypot(b[0] - a[0], b[1] - a[1])
            circumference = perim
        else:
            circumference = _ellipse_circumference(rx, rz)

        rings[name] = LandmarkRing(
            name=name,
            y_mm=y_target,
            center_xz_mm=(cx, cz),
            radius_x_mm=rx,
            radius_z_mm=rz,
            circumference_mm=circumference,
        )
    return y_min, y_max, height, rings


def extract_avatar_mesh_slices(obj_text: str) -> dict[str, LandmarkRing]:
    """Parse OBJ vertices (Y-up mm) and extract horizontal anatomical LandmarkRings."""
    _, _, _, rings = extract_avatar_mesh_extents(obj_text)
    return rings


def _unwrap_dto(item: Any) -> dict[str, Any]:
    from ..shared.v4_unwrap import decode_wire_value

    item = decode_wire_value(item)
    if isinstance(item, Mapping):
        if item.get("$codec") == "native" and isinstance(item.get("fields"), Mapping):
            return dict(item["fields"])
        return dict(item)
    return {
        attr: getattr(item, attr)
        for attr in (
            "measurementName",
            "measurementType",
            "value",
            "surfaceLength",
            "basicLength",
            "unit",
        )
        if hasattr(item, attr)
    }


def parse_avatar_measurements(raw_measurements: Any) -> dict[str, float]:
    """Convert ``GetAvatarMeasurements`` DTO records into ``{name: value_mm}``."""
    from ..shared.v4_unwrap import decode_wire_value

    raw_measurements = decode_wire_value(raw_measurements)
    if raw_measurements is None:
        return {}
    if isinstance(raw_measurements, Mapping):
        result: dict[str, float] = {}
        for k, v in raw_measurements.items():
            if isinstance(k, str) and type(v) in (int, float) and math.isfinite(float(v)):
                result[k.strip()] = float(v)
        return result
    if not isinstance(raw_measurements, (list, tuple)):
        return {}

    parsed: dict[str, float] = {}
    for item in raw_measurements:
        fields = _unwrap_dto(item)
        name = fields.get("measurementName")
        if not isinstance(name, str) or not name.strip():
            continue
        unit_raw = str(fields.get("unit") or "mm").strip().lower()
        factor = _UNIT_TO_MM.get(unit_raw, 1.0)
        chosen: float | None = None
        for key in ("value", "surfaceLength", "basicLength"):
            raw_val = fields.get(key)
            if type(raw_val) in (int, float) and math.isfinite(float(raw_val)):
                candidate = float(raw_val)
                if candidate > 0.0:
                    chosen = candidate * factor
                    break
        if chosen is not None:
            parsed[name.strip()] = chosen
    return parsed


def parse_arrangement_plates(raw_plates: Any) -> dict[str, dict[str, Any]]:
    """Normalize ``GetArrangementList()`` rows into a lookup keyed by plate name."""
    if not isinstance(raw_plates, (list, tuple)):
        return {}
    plates: dict[str, dict[str, Any]] = {}
    for row in raw_plates:
        if not isinstance(row, Mapping):
            continue
        name = str(row.get("ArrangementName") or row.get("name") or "").strip()
        if not name:
            continue
        raw_idx = row.get("ArrangementIndex", row.get("index"))
        try:
            index = int(raw_idx)
        except (TypeError, ValueError):
            continue
        plates[name] = {
            "index": index,
            "name": name,
            "offset_x": float(row.get("ArrangementOffsetX", 0.0)),
            "offset_y": float(row.get("ArrangementOffsetY", 0.0)),
            "offset_z": float(row.get("ArrangementOffsetZ", 0.0)),
            "orientation": float(row.get("ArrangementOrientation", 0.0)),
            "arrangement_type": str(row.get("ArrangementType") or "Curved"),
            "raw": dict(row),
        }
    return plates


# Semantic role profiles: (ring_name, plate_keywords, direction_xyz, orientation_deg, shape, layer)
_ROLE_PROFILES: dict[
    str, tuple[str, tuple[str, ...], tuple[float, float, float], int, str, int]
] = {
    "front_bodice": (
        "bust",
        ("front_center", "torso_front", "chest_front", "body_front", "front"),
        (0.0, 0.0, 1.0),
        0,
        "Curved",
        0,
    ),
    "back_bodice": (
        "bust",
        ("back_center", "torso_back", "chest_back", "body_back", "back"),
        (0.0, 0.0, -1.0),
        180,
        "Curved",
        0,
    ),
    "left_sleeve": (
        "shoulder",
        ("upper_arm_l", "arm_l", "left_arm", "sleeve_l", "left_sleeve"),
        (-1.0, 0.0, 0.0),
        0,
        "Curved",
        0,
    ),
    "right_sleeve": (
        "shoulder",
        ("upper_arm_r", "arm_r", "right_arm", "sleeve_r", "right_sleeve"),
        (1.0, 0.0, 0.0),
        0,
        "Curved",
        0,
    ),
    "left_cuff": (
        "waist",
        ("lower_arm_l", "wrist_l", "forearm_l", "upper_arm_l", "arm_l"),
        (-1.0, 0.0, 0.0),
        0,
        "Curved",
        0,
    ),
    "right_cuff": (
        "waist",
        ("lower_arm_r", "wrist_r", "forearm_r", "upper_arm_r", "arm_r"),
        (1.0, 0.0, 0.0),
        0,
        "Curved",
        0,
    ),
    "front_skirt": (
        "hip",
        ("hip_front", "pelvis_front", "skirt_front", "front_lower", "leg_front", "front_center"),
        (0.0, 0.0, 1.0),
        0,
        "Curved",
        0,
    ),
    "back_skirt": (
        "hip",
        ("hip_back", "pelvis_back", "skirt_back", "back_lower", "leg_back", "back_center"),
        (0.0, 0.0, -1.0),
        180,
        "Curved",
        0,
    ),
    "front_leg_left": (
        "knee",
        ("leg_front_l", "thigh_front_l", "hip_front", "front_center"),
        (0.0, 0.0, 1.0),
        0,
        "Curved",
        0,
    ),
    "front_leg_right": (
        "knee",
        ("leg_front_r", "thigh_front_r", "hip_front", "front_center"),
        (0.0, 0.0, 1.0),
        0,
        "Curved",
        0,
    ),
    "back_leg_left": (
        "knee",
        ("leg_back_l", "thigh_back_l", "hip_back", "back_center"),
        (0.0, 0.0, -1.0),
        180,
        "Curved",
        0,
    ),
    "back_leg_right": (
        "knee",
        ("leg_back_r", "thigh_back_r", "hip_back", "back_center"),
        (0.0, 0.0, -1.0),
        180,
        "Curved",
        0,
    ),
    "collar": (
        "neck",
        ("neck_back", "neck", "collar", "back_center"),
        (0.0, 0.0, -1.0),
        0,
        "Curved",
        1,
    ),
    "collar_stand": (
        "neck",
        ("neck_back", "neck", "collar", "back_center"),
        (0.0, 0.0, -1.0),
        0,
        "Curved",
        1,
    ),
    "waistband": (
        "waist",
        ("waist_front", "waist", "front_center"),
        (0.0, 0.0, 1.0),
        0,
        "Curved",
        1,
    ),
    "pocket": (
        "bust",
        ("chest_front", "front_center", "torso_front", "front"),
        (0.0, 0.0, 1.0),
        0,
        "Flat",
        1,
    ),
    "placket": (
        "bust",
        ("front_center", "torso_front", "chest_front", "front"),
        (0.0, 0.0, 1.0),
        0,
        "Flat",
        1,
    ),
    "yoke": (
        "shoulder",
        ("back_center", "shoulder_back", "torso_back", "back"),
        (0.0, 0.0, -1.0),
        180,
        "Curved",
        0,
    ),
}

_ROLE_ALIASES: dict[str, str] = {
    "front": "front_bodice",
    "bodice_front": "front_bodice",
    "shirt_front": "front_bodice",
    "front_torso": "front_bodice",
    "front_panel": "front_bodice",
    "back": "back_bodice",
    "bodice_back": "back_bodice",
    "shirt_back": "back_bodice",
    "back_torso": "back_bodice",
    "back_panel": "back_bodice",
    "sleeve_left": "left_sleeve",
    "sleeve_l": "left_sleeve",
    "upper_arm_l": "left_sleeve",
    "sleeve_right": "right_sleeve",
    "sleeve_r": "right_sleeve",
    "upper_arm_r": "right_sleeve",
    "cuff_l": "left_cuff",
    "cuff_r": "right_cuff",
    "skirt_front": "front_skirt",
    "skirt_back": "back_skirt",
    "front_hip": "front_skirt",
    "back_hip": "back_skirt",
    "front_pocket": "pocket",
    "patch_pocket": "pocket",
    "neckband": "collar",
    "yoke_back": "yoke",
}


def _match_plate(
    plates: Mapping[str, dict[str, Any]], keywords: tuple[str, ...], raw_role: str
) -> dict[str, Any]:
    if not plates:
        raise ValueError("AVATAR_ARRANGEMENT_PLATES_EMPTY")
    lower_map = {name.lower(): plate for name, plate in plates.items()}
    # Exact match to plate name first.
    if raw_role.lower() in lower_map:
        return lower_map[raw_role.lower()]
    for kw in keywords:
        if kw in lower_map:
            return lower_map[kw]
    for kw in keywords:
        for lname, plate in lower_map.items():
            if kw in lname:
                return plate
    # Fallback: pick first plate deterministically only if role was already recognized.
    first_key = sorted(plates)[0]
    return plates[first_key]


def compute_clearance_arrangement(
    frame: AvatarLandmarkFrame,
    panel_role: str,
    *,
    clearance_mm: float = 18.0,
) -> dict[str, Any]:
    """Map a semantic panel role to an MD arrangement plate + empirical skin-clearing offset."""
    if not isinstance(panel_role, str) or not panel_role.strip():
        raise ValueError("PANEL_ROLE_REQUIRED")
    if (
        type(clearance_mm) not in (int, float)
        or not math.isfinite(clearance_mm)
        or clearance_mm <= 0
    ):
        raise ValueError("CLEARANCE_MM_INVALID")
    if not frame.arrangement_plates:
        raise ValueError("AVATAR_ARRANGEMENT_PLATES_EMPTY")

    key = panel_role.strip().lower().replace("-", "_").replace(" ", "_")
    canonical_role = _ROLE_ALIASES.get(key, key)

    if canonical_role in _ROLE_PROFILES:
        ring_name, keywords, direction, orientation_deg, shape_style, layer = _ROLE_PROFILES[
            canonical_role
        ]
    elif key in {name.lower() for name in frame.arrangement_plates}:
        ring_name, keywords, direction, orientation_deg, shape_style, layer = (
            "bust",
            (key,),
            (0.0, 0.0, 1.0),
            0,
            "Curved",
            0,
        )
    else:
        raise ValueError(f"UNSUPPORTED_PANEL_ROLE:{panel_role}")

    ring = frame.rings.get(ring_name) or next(iter(frame.rings.values()), None)
    if ring is None:
        raise ValueError("AVATAR_LANDMARK_RINGS_EMPTY")

    plate = _match_plate(frame.arrangement_plates, keywords, panel_role)
    dx_dir, dy_dir, dz_dir = direction
    effective_clearance = float(clearance_mm) + (6.0 if layer > 0 else 0.0)

    # Radial offset ensures garment panel sits strictly outside the avatar surface cross-section.
    radial_x = ring.radius_x_mm + effective_clearance
    radial_z = ring.radius_z_mm + effective_clearance
    cx, cz = ring.center_xz_mm

    world_anchor = [
        round(cx + dx_dir * radial_x, 3),
        round(ring.y_mm + dy_dir * effective_clearance, 3),
        round(cz + dz_dir * radial_z, 3),
    ]
    # Native MD arrangement offset delta relative to the plate's radial normal.
    native_offset = [
        round(dx_dir * effective_clearance),
        round(dy_dir * effective_clearance),
        round(dz_dir * effective_clearance),
    ]
    offset_mm = [
        round(dx_dir * effective_clearance, 3),
        round(dy_dir * effective_clearance, 3),
        round(dz_dir * effective_clearance, 3),
    ]

    return {
        "panel_role": canonical_role,
        "requested_role": panel_role,
        "ring_name": ring.name,
        "ring_y_mm": round(ring.y_mm, 3),
        "ring_radius_x_mm": round(ring.radius_x_mm, 3),
        "ring_radius_z_mm": round(ring.radius_z_mm, 3),
        "arrangement_index": int(plate["index"]),
        "arrangement_name": str(plate["name"]),
        "offset_mm": offset_mm,
        "native_position": native_offset,
        "world_anchor_mm": world_anchor,
        "orientation_deg": int(orientation_deg),
        "shape_style": shape_style,
        "clearance_mm": round(effective_clearance, 3),
        "recommended_layer": int(layer),
    }


def _session_call_value(
    session: Any, module: str, function: str, args: list[Any] | None = None
) -> Any:
    """Invoke a read-only native call across V4 NativeSession or mock session objects."""
    op = {
        "kind": "api",
        "capability_id": f"api.{module}.{function}",
        "module": module,
        "function": function,
        "workflow": None,
        "args": list(args or ()),
        "kwargs": {},
    }
    response = session.call(op)
    if isinstance(response, Mapping) and "result" in response:
        if response.get("api_outcome") in {"failed", "error"} or response.get("status") == "failed":
            raise ValueError(
                response.get("reason_code") or f"AVATAR_API_CALL_FAILED:{module}.{function}"
            )
        val = response["result"]
        if isinstance(val, Mapping) and val.get("$codec") in {"map", "tuple"}:
            from ..shared.codec import NativeCodec

            val = NativeCodec().decode(val)
        if isinstance(val, Mapping) and "native_return" in val:
            return val["native_return"]
        return val
    return response


def _resolve_obj_text(
    session: Any,
    *,
    avatar_obj_text: str | None,
    avatar_exporter: Callable[[Any], Any] | None,
) -> str:
    if avatar_obj_text is not None:
        return avatar_obj_text
    if avatar_exporter is None:
        raise ValueError("AVATAR_OBJ_SOURCE_REQUIRED")
    exported = avatar_exporter(session)
    if isinstance(exported, Path):
        return exported.read_text(encoding="utf-8")
    if isinstance(exported, str):
        stripped = exported.strip()
        if "\n" not in stripped and Path(stripped).is_file():
            return Path(stripped).read_text(encoding="utf-8")
        return exported
    raise ValueError("AVATAR_EXPORTER_RESULT_INVALID")


def derive_avatar_landmark_frame(
    session: Any,
    *,
    avatar_index: int = 0,
    avatar_obj_text: str | None = None,
    avatar_exporter: Callable[[Any], Any] | None = None,
) -> AvatarLandmarkFrame:
    """Query live MD avatar metadata + posed avatar OBJ mesh and return ``AvatarLandmarkFrame``."""
    if type(avatar_index) is not int or avatar_index < 0:
        raise ValueError("AVATAR_INDEX_INVALID")

    names = _session_call_value(session, "export_api", "GetAvatarNameListW", [])
    if not isinstance(names, (list, tuple)) or avatar_index >= len(names):
        raise ValueError("AVATAR_NOT_FOUND")
    avatar_name = str(names[avatar_index])

    # Read avatar properties (validated present; retained for diagnostics/property verification).
    _session_call_value(session, "utility_api", "GetAvatarProperties", [avatar_index])
    raw_measurements = _session_call_value(
        session, "utility_api", "GetAvatarMeasurements", [avatar_index]
    )
    raw_plates = _session_call_value(session, "pattern_api", "GetArrangementList", [])

    obj_text = _resolve_obj_text(
        session, avatar_obj_text=avatar_obj_text, avatar_exporter=avatar_exporter
    )
    y_min, y_max, height, rings = extract_avatar_mesh_extents(obj_text)
    measurements = parse_avatar_measurements(raw_measurements)
    arrangement_plates = parse_arrangement_plates(raw_plates)

    return AvatarLandmarkFrame(
        avatar_name=avatar_name,
        avatar_index=avatar_index,
        height_mm=height,
        y_min_mm=y_min,
        y_max_mm=y_max,
        measurements=measurements,
        rings=rings,
        arrangement_plates=arrangement_plates,
    )

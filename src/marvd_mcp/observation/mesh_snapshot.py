"""Observe a mesh through its exported file, without claiming solver quality (R6).

When no 3D getter exists, the reviewed fallback is to read an export the host actually produced and
report what the file says: vertex count, face count, bounding box and a content digest. That is a
*snapshot*, not a physics observation - collision accuracy, convergence and fit quality stay
explicitly unclaimed (``quality_claim: none``), and unsupported formats return the prerequisite
instead of an invented result.

Motion exports are read the same way: a BVH is parsed from its own HIERARCHY text, so the declared
channel layout (6 + 3 * (4 - 1) = 15 for a three-child root) is derived from the file and every
frame row is checked against it. The root OFFSET is applied to the root translation exactly once,
and joint mapping into an application stays unclaimed.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

MAX_BYTES = 64 * 1024 * 1024
SUPPORTED = {".obj": "wavefront_obj", ".json": "mesh_json"}
BVH_JOINT_KEYWORDS = ("ROOT", "JOINT")
BVH_TRANSLATION_SUFFIX = "position"


def _parse_usd_ascii(text: str) -> dict[str, Any]:
    """Structural USD ascii read: how many time samples and points are present, nothing more."""
    import re

    block = re.search(r"timeSamples\s*=\s*\{([^}]*)\}", text, re.S)
    if block:
        # Sample keys of a points.timeSamples block; the arrays themselves carry no colon.
        times = re.findall(r"([^,\s{}]+)\s*:", block.group(1))
    else:
        samples = re.search(r"timeSamples\s*=\s*\[([^\]]*)\]", text)
        times = (
            [item.strip() for item in samples.group(1).split(",") if item.strip()]
            if samples
            else []
        )
    points = re.findall(r"point3f\[\]\s+points", text)
    return {
        "time_samples": len(times),
        "point_arrays": len(points),
        "first_time": times[0] if times else None,
        "last_time": times[-1] if times else None,
    }


@dataclass(frozen=True)
class BvhJoint:
    """One parsed joint: the channel tuple is what the file declares, not what a writer assumes."""

    name: str
    parent: str | None
    depth: int
    offset: tuple[float, float, float]
    channels: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "joint": self.name,
            "parent": self.parent,
            "depth": self.depth,
            "offset": list(self.offset),
            "channels": list(self.channels),
        }


@dataclass(frozen=True)
class BvhMotion:
    """A parsed BVH. The channel count comes from the hierarchy; every frame row is checked."""

    joints: tuple[BvhJoint, ...]
    frames: int
    frame_time: float
    rows: tuple[tuple[float, ...], ...]

    @property
    def joint_count(self) -> int:
        return len(self.joints)

    @property
    def total_channels(self) -> int:
        return sum(len(joint.channels) for joint in self.joints)

    @property
    def fps(self) -> float:
        return 1.0 / self.frame_time if self.frame_time else 0.0

    @property
    def duration_seconds(self) -> float:
        return (self.frames - 1) * self.frame_time if self.frames else 0.0

    @property
    def frame_times(self) -> tuple[float, ...]:
        return tuple(round(index * self.frame_time, 6) for index in range(self.frames))

    @property
    def root(self) -> BvhJoint:
        return self.joints[0]

    def root_translations(self) -> tuple[tuple[float, float, float], ...]:
        """Root translation channels as a vector per frame, in BVH X/Y/Z order."""
        return _translation_vectors(self)

    def root_world_positions(self) -> tuple[tuple[float, float, float], ...]:
        """Root OFFSET plus the translation channel, applied exactly once per frame."""
        offset = self.root.offset
        positions = []
        for translation in self.root_translations():
            positions.append(tuple(offset[axis] + translation[axis] for axis in range(3)))
        return tuple(positions)

    def to_dict(self) -> dict[str, Any]:
        translations = self.root_translations()
        positions = self.root_world_positions()
        axes = list(zip(*translations, strict=False)) if translations else []
        return {
            "joints": [joint.name for joint in self.joints],
            "joint_count": self.joint_count,
            "joint_hierarchy": [joint.to_dict() for joint in self.joints],
            "channels_per_joint": [len(joint.channels) for joint in self.joints],
            "channel_names": [name for joint in self.joints for name in joint.channels],
            "total_channels": self.total_channels,
            "frames": self.frames,
            "frame_time_seconds": self.frame_time,
            "fps": round(self.fps, 6),
            "first_sample_seconds": self.frame_times[0] if self.frames else None,
            "last_sample_seconds": self.frame_times[-1] if self.frames else None,
            "duration_seconds": round(self.duration_seconds, 6),
            "root_offset_mm": list(self.root.offset),
            "root_translation_min_mm": [min(axis) for axis in axes],
            "root_translation_max_mm": [max(axis) for axis in axes],
            "root_world_first_mm": list(positions[0]) if positions else None,
            "root_world_last_mm": list(positions[-1]) if positions else None,
            "root_offset_applied": "once_per_frame",
        }


def _translation_vectors(motion: BvhMotion) -> tuple[tuple[float, float, float], ...]:
    """Translation channels of the root joint, resolved by channel name rather than by index."""
    joint = motion.root
    axes = {index: _channel_axis(channel) for index, channel in enumerate(joint.channels)}
    translation_axes = {index: axis for index, axis in axes.items() if axis is not None}
    vectors = []
    for row in motion.rows:
        vector = [0.0, 0.0, 0.0]
        for channel_index, axis in translation_axes.items():
            vector[axis] = row[channel_index]
        vectors.append(tuple(vector))
    return tuple(vectors)


def _channel_axis(channel: str) -> int | None:
    """Axis of a translation channel such as Xposition; rotation channels are not positions."""
    if not channel.endswith(BVH_TRANSLATION_SUFFIX):
        return None
    return "XYZ".index(channel[0].upper())


def _skip_block(lines: list[str], index: int) -> int:
    """Index just past the brace block that starts at or after ``index``."""
    while index < len(lines) and lines[index] != "{":
        index += 1
    nesting = 0
    while index < len(lines):
        if lines[index] == "{":
            nesting += 1
        elif lines[index] == "}":
            nesting -= 1
            if nesting == 0:
                return index + 1
        index += 1
    raise ValueError("BVH_BLOCK_UNTERMINATED")


def parse_bvh(text: str) -> BvhMotion:
    """Parse a BVH from its text: the hierarchy declares the layout, every frame must match it."""
    lines = [line.strip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    if not lines or lines[0].upper() != "HIERARCHY":
        raise ValueError("BVH_HIERARCHY_INVALID")
    joints: list[BvhJoint] = []
    open_owners: list[str] = []
    scope_depths: list[int] = []
    scope_depth = 0
    pending_joint = False
    motion_index: int | None = None
    index = 1
    while index < len(lines):
        line = lines[index]
        index += 1
        if line.upper() == "MOTION":
            motion_index = index - 1
            break
        if line.upper() == "END SITE":
            index = _skip_block(lines, index)
            continue
        if line == "{":
            scope_depth += 1
            if pending_joint:
                scope_depths.append(scope_depth)
                open_owners.append(joints[-1].name)
                pending_joint = False
            continue
        if line == "}":
            if scope_depths and scope_depths[-1] == scope_depth:
                scope_depths.pop()
                open_owners.pop()
            scope_depth -= 1
            continue
        keyword, _, rest = line.partition(" ")
        keyword = keyword.upper()
        if keyword in BVH_JOINT_KEYWORDS:
            name = rest.strip()
            if not name:
                raise ValueError("BVH_JOINT_NAME_MISSING")
            parent = open_owners[-1] if open_owners else None
            joints.append(
                BvhJoint(
                    name=name,
                    parent=parent,
                    depth=len(open_owners) + 1,
                    offset=(0.0, 0.0, 0.0),
                    channels=(),
                )
            )
            pending_joint = True
            continue
        if keyword == "CHANNELS":
            parts = rest.split()
            try:
                declared = int(parts[0])
            except (IndexError, ValueError) as error:
                raise ValueError("BVH_CHANNELS_INVALID") from error
            names = tuple(parts[1:])
            if not joints or len(names) != declared:
                raise ValueError("BVH_CHANNELS_INVALID")
            joints[-1] = replace(joints[-1], channels=names)
            continue
        if keyword == "OFFSET":
            try:
                values = tuple(float(value) for value in rest.split())
            except ValueError as error:
                raise ValueError("BVH_OFFSET_INVALID") from error
            if len(values) != 3 or not joints:
                raise ValueError("BVH_OFFSET_INVALID")
            joints[-1] = replace(joints[-1], offset=values)
            continue
    if motion_index is None:
        raise ValueError("BVH_MOTION_MISSING")
    if not joints or any(not joint.channels for joint in joints):
        raise ValueError("BVH_CHANNELS_MISSING")
    declared_channels = sum(len(joint.channels) for joint in joints)
    frames, frame_time, index = _motion_header(lines, motion_index)
    rows: list[tuple[float, ...]] = []
    for frame in range(frames):
        if index >= len(lines):
            raise ValueError(f"BVH_FRAME_COUNT_MISMATCH: {frames} frames declared, {frame} found")
        try:
            values = tuple(float(value) for value in lines[index].split())
        except ValueError as error:
            raise ValueError(f"BVH_MOTION_ROW_INVALID: frame {frame}") from error
        index += 1
        if len(values) != declared_channels:
            raise ValueError(
                f"BVH_CHANNEL_ROW_MISMATCH: frame {frame} carries {len(values)} "
                f"values, the hierarchy declares {declared_channels}"
            )
        rows.append(values)
    if index != len(lines):
        raise ValueError("BVH_FRAME_COUNT_MISMATCH: more motion rows than declared")
    return BvhMotion(joints=tuple(joints), frames=frames, frame_time=frame_time, rows=tuple(rows))


def _motion_header(lines: list[str], motion_index: int) -> tuple[int, float, int]:
    """Read the Frames and Frame Time lines after MOTION; returns (frames, time, next index)."""
    frames: int | None = None
    frame_time: float | None = None
    index = motion_index + 1
    while index < len(lines):
        head, _, rest = lines[index].partition(":")
        keyword = head.strip().upper()
        if keyword == "FRAMES":
            try:
                frames = int(rest.strip())
            except ValueError as error:
                raise ValueError("BVH_MOTION_HEADER_INVALID") from error
        elif keyword == "FRAME TIME":
            try:
                frame_time = float(rest.strip())
            except ValueError as error:
                raise ValueError("BVH_MOTION_HEADER_INVALID") from error
        else:
            break
        index += 1
    if frames is None or frame_time is None or frame_time <= 0 or frames < 1:
        raise ValueError("BVH_MOTION_HEADER_INVALID")
    return frames, frame_time, index


def observe_motion_bvh(
    path: str | Path, *, consumer_available: bool = False, native_mapping_observed: bool = False
) -> MeshSnapshot:
    """Read a BVH export and report its real structure; application mapping is not claimed."""
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError("MOTION_FILE_MISSING")
    size = source.stat().st_size
    if size > MAX_BYTES:
        raise ValueError("MOTION_FILE_TOO_LARGE")
    motion = parse_bvh(source.read_text(encoding="utf-8"))
    return MeshSnapshot(
        {
            "kind": "motion_bvh",
            "source": str(source),
            "format": "bvh",
            "bytes": size,
            "sha256": _digest(source),
            "observation": motion.to_dict(),
            "structure_only": not consumer_available,
            "consumer_verified": bool(consumer_available),
            "quality_claim": "none",
            "native_mapping": ("observed_by_caller" if native_mapping_observed else "not_claimed"),
            "limitation": (
                "BVH structure only: joint mapping into an application, "
                "cloth behaviour and solver quality are not observed"
            ),
        }
    )


def observe_export_proxy(
    path: str | Path, *, consumer_available: bool = False, native_fit_observed: bool = False
) -> dict[str, Any]:
    """Observe an exported proxy (OBJ/USD ascii) without claiming solver quality (CD-066..068).

    The numbers come from the file that the host produced. A missing consumer means the structure
    is inspected only; native fit and collision accuracy stay explicitly unclaimed either way.
    """
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError("EXPORT_PROXY_MISSING")
    suffix = source.suffix.lower()
    if suffix not in {".obj", ".usda", ".usd", ".json"}:
        raise ValueError("EXPORT_PROXY_FORMAT_UNSUPPORTED")
    text = source.read_text(encoding="utf-8", errors="replace")
    if suffix == ".obj":
        observation = _parse_obj(text)
    elif suffix in {".usda", ".usd"}:
        observation = _parse_usd_ascii(text)
    else:
        observation = _parse_mesh_json(text)
    return {
        "kind": "export_proxy",
        "source": str(source),
        "format": suffix.lstrip("."),
        "sha256": _digest(source),
        "observation": observation,
        "structure_only": not consumer_available,
        "consumer_verified": bool(consumer_available),
        "quality_claim": "none",
        "native_fit": "observed_by_caller" if native_fit_observed else "not_claimed",
        "collision_accuracy": "not_claimed",
        "scope": (
            "proxy export structure only; solver convergence, collision accuracy and fit "
            "quality are neither measured nor assumed here"
        ),
    }


@dataclass(frozen=True)
class MeshSnapshot:
    value: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return json.loads(json.dumps(self.value))


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(65536):
            digest.update(block)
    return digest.hexdigest()


def _parse_obj(text: str) -> dict[str, Any]:
    vertices: list[tuple[float, float, float]] = []
    faces = 0
    for line in text.splitlines():
        if line.startswith("v "):
            parts = line.split()
            if len(parts) < 4:
                raise ValueError("MESH_OBJ_VERTEX_INVALID")
            try:
                vertices.append((float(parts[1]), float(parts[2]), float(parts[3])))
            except ValueError as error:
                raise ValueError("MESH_OBJ_VERTEX_INVALID") from error
        elif line.startswith("f "):
            faces += 1
    if not vertices:
        raise ValueError("MESH_OBJ_EMPTY")
    axes = list(zip(*vertices, strict=False))
    extents = {
        name: {"min": min(axis), "max": max(axis), "size": max(axis) - min(axis)}
        for name, axis in zip("xyz", axes, strict=False)
    }
    return {
        "vertices": len(vertices),
        "faces": faces,
        "extents": extents,
        "center": [round(sum(axis) / len(axis), 6) for axis in axes],
    }


def _parse_mesh_json(text: str) -> dict[str, Any]:
    payload = json.loads(text)
    if not isinstance(payload, dict) or "points" not in payload:
        raise ValueError("MESH_JSON_INVALID")
    points = payload["points"]
    if not isinstance(points, list) or not points:
        raise ValueError("MESH_JSON_EMPTY")
    coordinates = []
    for row in points:
        if isinstance(row, dict):
            try:
                coordinates.append((float(row["x"]), float(row["y"]), float(row["z"])))
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError("MESH_JSON_POINT_INVALID") from error
        elif isinstance(row, (list, tuple)) and len(row) >= 3:
            coordinates.append((float(row[0]), float(row[1]), float(row[2])))
        else:
            raise ValueError("MESH_JSON_POINT_INVALID")
    axes = list(zip(*coordinates, strict=False))
    extents = {
        name: {"min": min(axis), "max": max(axis), "size": max(axis) - min(axis)}
        for name, axis in zip("xyz", axes, strict=False)
    }
    return {
        "vertices": len(coordinates),
        "faces": payload.get("faces"),
        "extents": extents,
        "center": [round(sum(axis) / len(axis), 6) for axis in axes],
    }


def observe_mesh(path: str | Path, *, max_bytes: int = MAX_BYTES) -> MeshSnapshot:
    """Read one exported mesh and report file-level geometry. Never a solver-quality claim."""
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError("MESH_FILE_MISSING")
    size = source.stat().st_size
    if size > max_bytes:
        raise ValueError("MESH_FILE_TOO_LARGE")
    kind = SUPPORTED.get(source.suffix.lower())
    base = {
        "schema_version": 1,
        "source": str(source),
        "format": kind or "unsupported",
        "bytes": size,
        "sha256": _digest(source),
        "quality_claim": "none",
        "limitation": (
            "export-based snapshot: extents and counts only; collision, "
            "convergence and fit quality are not observed here"
        ),
    }
    if kind is None:
        base["field_errors"] = {"format": "UNSUPPORTED_FORMAT"}
        base["prerequisite"] = "export OBJ or reviewed mesh JSON"
        return MeshSnapshot(base)
    text = source.read_text(encoding="utf-8", errors="strict")
    geometry = _parse_obj(text) if kind == "wavefront_obj" else _parse_mesh_json(text)
    base.update(geometry)
    base["field_errors"] = {}
    return MeshSnapshot(base)

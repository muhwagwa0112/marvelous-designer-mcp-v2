"""Deterministic own-fixture generation (N09).

A fixture is never requested from a person: the manifest is searched inside the owned roots with a
bounded budget, and whatever is missing is generated deterministically from the work-order seed so
the same seed produces the same geometry and motion bytes (CD-063/064). Conditions that genuinely
need a native host are separated from the generated part and recorded as a scope outcome
(CD-065), and generation never modifies an existing source file (CD-069).

The motion and USD parts are layout-driven (M05/D14): the BVH channel layout is derived from the
joint hierarchy the writer emits, every frame row must carry exactly the declared number of values,
the root offset is applied once instead of twice, and the authored USD cache is qualified by
reopening it with the real OpenUSD parser instead of matching text. A generated OBJ stays
reference geometry: it is never reported as an MD pattern or .zprj success.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SEED = 20260922
PATTERN_MM = (100.0, 150.0)
MOTION_JOINTS = 4
MOTION_FPS = 30
MOTION_FRAMES = 61
MOTION_DURATION = (MOTION_FRAMES - 1) / MOTION_FPS
MANIFEST_NAME = "fixture-manifest.json"
MAX_MANIFEST_FILES = 200
MAX_MANIFEST_DEPTH = 4
GENERATED_FILES = ("patterns.obj", "motion.bvh", "cache-validator.usda")

# Motion (BVH) shape: this hierarchy is the only source of the channel layout.
MOTION_ROOT_NAME = "Hips"
MOTION_ROOT_CHANNELS = (
    "Xposition",
    "Yposition",
    "Zposition",
    "Zrotation",
    "Xrotation",
    "Yrotation",
)
MOTION_JOINT_CHANNELS = ("Zrotation", "Xrotation", "Yrotation")
MOTION_ROOT_OFFSET_MM = (0.0, 900.0, 0.0)
MOTION_JOINT_OFFSET_MM = (0.0, -300.0, 0.0)
MOTION_END_SITE_OFFSET_MM = (0.0, -150.0, 0.0)
# The root channel translation is a displacement from the declared OFFSET, so the 900 mm root
# height is carried once (OFFSET) and never added a second time by a frame row.
MOTION_SWAY_MM = 20.0
MOTION_BOB_MM = 5.0

# USD cache shape: the stage unit is one millimetre with metersPerUnit 0.001.
USD_PRIM_ROOT = "Cloth"
USD_PRIM_MESH = "Proxy"
USD_PRIM_PATH = f"/{USD_PRIM_ROOT}/{USD_PRIM_MESH}"
USD_UP_AXIS = "Y"
USD_METERS_PER_UNIT = 0.001
USD_MESH_VERTICES = ((0.0, 0.0, 0.0), (100.0, 0.0, 0.0), (100.0, 150.0, 0.0), (0.0, 150.0, 0.0))
USD_MESH_FACE_VERTEX_COUNTS = (3, 3)
USD_MESH_FACE_VERTEX_INDICES = (0, 1, 2, 0, 2, 3)
GENERATOR_SOURCE = "src/marvd_mcp/qualification/fixtures.py"


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(65536):
            digest.update(block)
    return digest.hexdigest()


def discover_fixture_manifest(
    root: str | Path, *, max_files: int = MAX_MANIFEST_FILES, max_depth: int = MAX_MANIFEST_DEPTH
) -> dict[str, Any] | None:
    """Bounded manifest search; a budget hit is reported, never resolved by asking a person."""
    base = Path(root)
    if not base.exists():
        return None
    seen = 0
    for path in sorted(base.rglob(MANIFEST_NAME)):
        seen += 1
        if seen > max_files:
            raise ValueError("FIXTURE_SEARCH_LIMIT_REACHED")
        relative = path.relative_to(base)
        if len(relative.parts) - 1 > max_depth:
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("FIXTURE_MANIFEST_INVALID")
        return {"path": str(path), "manifest": payload}
    if seen >= max_files:
        raise ValueError("FIXTURE_SEARCH_LIMIT_REACHED")
    return None


def resolve_fixture_automatically(
    root: str | Path,
    *,
    seed: int = SEED,
    max_files: int = MAX_MANIFEST_FILES,
    max_depth: int = MAX_MANIFEST_DEPTH,
) -> dict[str, Any]:
    """Resolve an owned fixture from its manifest, or state that it must be generated."""
    try:
        found = discover_fixture_manifest(root, max_files=max_files, max_depth=max_depth)
    except ValueError as error:
        return {
            "status": "NOT_RUN",
            "reason_code": str(error),
            "scope": "own_fixture_generation",
            "native_calls": 0,
        }
    if found is None:
        return {
            "status": "generate",
            "reason_code": "FIXTURE_MANIFEST_ABSENT",
            "seed": int(seed),
            "scope": "own_fixture_generation",
            "native_calls": 0,
        }
    manifest = found["manifest"]
    files = manifest.get("files") or {}
    present = {
        name: sha
        for name, sha in files.items()
        if isinstance(sha, str) and (Path(found["path"]).parent / name).is_file()
    }
    missing = sorted(set(files) - set(present))
    if missing:
        return {
            "status": "generate",
            "reason_code": "FIXTURE_FILES_MISSING",
            "seed": int(seed),
            "manifest": found["path"],
            "missing": missing,
            "native_calls": 0,
        }
    return {"status": "resolved", "manifest": found["path"], "files": present, "native_calls": 0}


def pattern_geometry(seed: int = SEED) -> list[dict[str, Any]]:
    """Two 100x150 mm patterns with deterministic vertices and a preserved fabric assignment."""
    width, height = PATTERN_MM
    patterns: list[dict[str, Any]] = []
    for index, name in enumerate(("front-bodice", "back-bodice")):
        offset = float(index) * 20.0
        vertices = [
            (round(offset + x, 6), round(y, 6), 0.0)
            for x, y in ((0.0, 0.0), (width, 0.0), (width, height), (0.0, height))
        ]
        patterns.append(
            {
                "index": index,
                "name": name,
                "unit": "mm",
                "width_mm": width,
                "height_mm": height,
                "vertices": vertices,
                "fabric": {
                    "index": index,
                    "name": f"CDWO fabric {index + 1}",
                    "preserve": "assignment_and_properties",
                },
                "seed": int(seed),
            }
        )
    return patterns


def _pattern_obj(patterns: Iterable[dict[str, Any]]) -> str:
    lines = ["# CDWO own fixture - two patterns, millimetres", "o cdwo-patterns"]
    offset = 0
    for pattern in patterns:
        lines.append("g {}".format(pattern["name"]))
        for x, y, z in pattern["vertices"]:
            lines.append(f"v {x:.6f} {y:.6f} {z:.6f}")
        lines.append(f"f {offset + 1} {offset + 2} {offset + 3}")
        lines.append(f"f {offset + 1} {offset + 3} {offset + 4}")
        offset += len(pattern["vertices"])
    return "\n".join(lines) + "\n"


def digest_bytes(data: bytes) -> str:
    """Digest of bytes that are not on disk yet, so a manifest can hash before writing."""
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class MotionJoint:
    """One BVH joint; its channel tuple is the layout every writer and reader must follow."""

    name: str
    parent: str | None
    offset_mm: tuple[float, float, float]
    channels: tuple[str, ...]
    end_site_mm: tuple[float, float, float] | None = None


def motion_hierarchy(*, joints: int = MOTION_JOINTS) -> tuple[MotionJoint, ...]:
    """Root plus (joints - 1) child joints. The hierarchy, not a constant, defines the layout."""
    if not 2 <= int(joints) <= 64:
        raise ValueError("MOTION_JOINT_COUNT_INVALID")
    hierarchy = [MotionJoint(MOTION_ROOT_NAME, None, MOTION_ROOT_OFFSET_MM, MOTION_ROOT_CHANNELS)]
    hierarchy.extend(
        MotionJoint(
            f"Joint{index}",
            MOTION_ROOT_NAME,
            MOTION_JOINT_OFFSET_MM,
            MOTION_JOINT_CHANNELS,
            MOTION_END_SITE_OFFSET_MM,
        )
        for index in range(1, int(joints))
    )
    return tuple(hierarchy)


def motion_channel_layout(*, joints: int = MOTION_JOINTS) -> dict[str, Any]:
    """The declared layout: 6 + 3 * (4 - 1) = 15 channels for the default four-joint fixture."""
    hierarchy = motion_hierarchy(joints=joints)
    root, children = hierarchy[0], hierarchy[1:]
    child_channels = len(children[0].channels) if children else 0
    declared = len(root.channels) + child_channels * len(children)
    counted = sum(len(joint.channels) for joint in hierarchy)
    if declared != counted:
        raise ValueError("MOTION_CHANNEL_LAYOUT_INCONSISTENT")
    return {
        "source": "hierarchy_channel_declarations",
        "root": root.name,
        "joint_names": [joint.name for joint in hierarchy],
        "joint_count": len(hierarchy),
        "child_joint_count": len(children),
        "channels_per_joint": [len(joint.channels) for joint in hierarchy],
        "channel_names": [name for joint in hierarchy for name in joint.channels],
        "total_channels": counted,
        "root_offset_mm": list(root.offset_mm),
        "root_offset_applied": "once_per_frame",
        "formula": f"{len(root.channels)} + {child_channels} * ({len(hierarchy)} - 1)",
    }


def motion_frame_times(*, fps: int = MOTION_FPS, frames: int = MOTION_FRAMES) -> list[float]:
    """Sample times in seconds: 61 samples from 0.0 to 2.0 seconds at the fixture rate."""
    if fps <= 0 or frames < 1:
        raise ValueError("MOTION_TIME_AXIS_INVALID")
    return [round(frame / float(fps), 6) for frame in range(frames)]


def _offset_text(offset: tuple[float, float, float]) -> str:
    return " ".join(f"{value:.6f}" for value in offset)


def motion_frames(
    *, seed: int = SEED, joints: int = MOTION_JOINTS, frames: int = MOTION_FRAMES
) -> list[list[float]]:
    """Deterministic per-frame channel values, exactly one value per declared channel."""
    layout = motion_channel_layout(joints=joints)
    hierarchy = motion_hierarchy(joints=joints)
    # The seed enters as a phase offset: it changes the bytes without displacing the root.
    seed_phase = float(seed % 1000) / 1000.0
    rows: list[list[float]] = []
    for frame in range(frames):
        phase = 2.0 * math.pi * frame / max(1, frames - 1) + seed_phase
        row: list[float] = []
        for index, joint in enumerate(hierarchy):
            if joint.parent is None:
                # Translation channels are a displacement from the declared OFFSET, never a
                # second copy of the root height.
                row.extend(
                    [
                        round(MOTION_SWAY_MM * math.sin(phase), 6),
                        round(-MOTION_BOB_MM * (1.0 - math.cos(phase)), 6),
                        0.0,
                        round(6.0 * math.sin(phase), 6),
                        0.0,
                        0.0,
                    ]
                )
                continue
            swing = index * math.pi / 2.0
            row.extend(
                [
                    round(30.0 * math.sin(phase + swing), 6),
                    round(5.0 * math.cos(phase + swing), 6),
                    0.0,
                ]
            )
        if len(row) != layout["total_channels"]:
            raise ValueError("MOTION_CHANNEL_LAYOUT_MISMATCH")
        rows.append(row)
    return rows


def motion_bvh(
    *,
    seed: int = SEED,
    joints: int = MOTION_JOINTS,
    fps: int = MOTION_FPS,
    frames: int = MOTION_FRAMES,
) -> str:
    """A layout-driven BVH: 4 joints, 15 channels, 30 fps, 61 samples over two seconds."""
    if fps <= 0:
        raise ValueError("MOTION_FPS_INVALID")
    hierarchy = motion_hierarchy(joints=joints)
    root, children = hierarchy[0], hierarchy[1:]
    lines = [
        "HIERARCHY",
        f"ROOT {root.name}",
        "{",
        "  OFFSET " + _offset_text(root.offset_mm),
        "  CHANNELS {} {}".format(len(root.channels), " ".join(root.channels)),
    ]
    for joint in children:
        end_site = joint.end_site_mm or MOTION_END_SITE_OFFSET_MM
        lines.extend(
            [
                f"  JOINT {joint.name}",
                "  {",
                "    OFFSET " + _offset_text(joint.offset_mm),
                "    CHANNELS {} {}".format(len(joint.channels), " ".join(joint.channels)),
                "    End Site",
                "    {",
                "      OFFSET " + _offset_text(end_site),
                "    }",
                "  }",
            ]
        )
    lines.extend(["}", "MOTION", f"Frames: {frames}", f"Frame Time: {1.0 / float(fps):.6f}"])
    lines.extend(
        " ".join(f"{value:.6f}" for value in row)
        for row in motion_frames(seed=seed, joints=joints, frames=frames)
    )
    return "\n".join(lines) + "\n"


def cache_validator_usda(
    *, seed: int = SEED, fps: int = MOTION_FPS, frames: int = MOTION_FRAMES
) -> str:
    """A structural USD cache: 4 vertices, 2 triangles, one point array per time sample."""
    if fps <= 0 or frames < 1:
        raise ValueError("MOTION_TIME_AXIS_INVALID")
    seed_phase = float(seed % 1000) / 1000.0
    samples = []
    for frame in range(frames):
        phase = 2.0 * math.pi * frame / max(1, frames - 1) + seed_phase
        points = ", ".join(
            "({:.6f}, {:.6f}, {:.6f})".format(*point) for point in _usd_points_sample(phase)
        )
        samples.append(f"            {frame}: [{points}],")
    counts = ", ".join(str(value) for value in USD_MESH_FACE_VERTEX_COUNTS)
    indices = ", ".join(str(value) for value in USD_MESH_FACE_VERTEX_INDICES)
    lines = [
        "#usda 1.0",
        "(",
        "    doc = \"CDWO synthetic cache validator; stage unit is one millimetre\"",
        f"    defaultPrim = \"{USD_PRIM_ROOT}\"",
        "    startTimeCode = 0",
        f"    endTimeCode = {frames - 1}",
        f"    timeCodesPerSecond = {fps}",
        f"    framesPerSecond = {fps}",
        f"    metersPerUnit = {USD_METERS_PER_UNIT}",
        f"    upAxis = \"{USD_UP_AXIS}\"",
        ")",
        "",
        f"def Xform \"{USD_PRIM_ROOT}\"",
        "{",
        f"    def Mesh \"{USD_PRIM_MESH}\"",
        "    {",
        f"        int[] faceVertexCounts = [{counts}]",
        f"        int[] faceVertexIndices = [{indices}]",
        "        point3f[] points.timeSamples = {",
        *samples,
        "        }",
        "    }",
        "}",
        "",
    ]
    return "\n".join(lines)


def _usd_points_sample(phase: float) -> list[tuple[float, float, float]]:
    """Four millimetre corners with a deterministic lift, one array per time sample."""
    lift = 8.0 * math.sin(phase)
    return [
        (x, y, round(z + lift * index / float(len(USD_MESH_VERTICES)), 6))
        for index, (x, y, z) in enumerate(USD_MESH_VERTICES)
    ]


def generate_owned_fixture_set(
    root: str | Path, *, seed: int = SEED, overwrite: bool = False
) -> dict[str, Any]:
    """Write the generated fixture set and its manifest; existing sources are never rewritten."""
    base = Path(root)
    base.mkdir(parents=True, exist_ok=True)
    payloads = fixture_payloads(seed=seed)
    written: list[str] = []
    preserved: list[str] = []
    for name in GENERATED_FILES:
        path = base / name
        if path.exists() and not overwrite:
            preserved.append(name)
            continue
        path.write_bytes(payloads[name])
        written.append(name)
    manifest = fixture_manifest(
        seed=seed,
        files={name: digest_bytes(payloads[name]) for name in GENERATED_FILES},
        written=written,
        preserved=preserved,
        receipts=fixture_parser_receipts(base),
    )
    (base / MANIFEST_NAME).write_text(
        json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
    )
    return manifest


def fixture_payloads(*, seed: int = SEED) -> dict[str, bytes]:
    """The exact bytes of the fixture set, so a caller can hash them before writing anything."""
    return {
        "patterns.obj": _pattern_obj(pattern_geometry(seed)).encode("utf-8"),
        "motion.bvh": motion_bvh(seed=seed).encode("utf-8"),
        "cache-validator.usda": cache_validator_usda(seed=seed).encode("utf-8"),
    }


def generator_source_digest() -> str:
    """Digest of the generator module itself: a manifest records which writer made the bytes."""
    return file_digest(Path(__file__))


def fixture_content_id(*, seed: int = SEED, files: Mapping[str, str] | None = None) -> str:
    """Content address of a fixture set: seed, generator source and every file digest."""
    digests = (
        dict(files)
        if files is not None
        else {name: digest_bytes(data) for name, data in fixture_payloads(seed=seed).items()}
    )
    descriptor = {
        "seed": int(seed),
        "generator_sha256": generator_source_digest(),
        "files": dict(sorted(digests.items())),
    }
    address = digest_bytes(json.dumps(descriptor, sort_keys=True).encode("utf-8"))
    return "cdwo-fixture-" + address[:16]


def fixture_provenance() -> dict[str, Any]:
    """What the generated set is and is not: an OBJ is neither an MD pattern nor a .zprj."""
    return {
        "artifact": "generated_reference_geometry_and_synthetic_motion",
        "md_pattern_created": False,
        "fabric_assignment_created": False,
        "zprj_created": False,
        "native_calls": 0,
        "native_steps_remaining": ["pattern_creation", "fabric_assignment", "zprj_export"],
        "obj_role": "wavefront_reference_geometry_only",
        "scope": (
            "files on disk only: an exported OBJ, a synthetic BVH and a structural "
            "USD cache are not Marvelous Designer patterns or a saved .zprj document"
        ),
    }


def fixture_manifest(
    *,
    seed: int = SEED,
    files: Mapping[str, str] | None = None,
    written: Iterable[str] = (),
    preserved: Iterable[str] = (),
    receipts: Mapping[str, Any] | None = None,
    content_id: str | None = None,
) -> dict[str, Any]:
    """Required files, byte hashes, generator hash, seed/units/FPS and parser receipts."""
    digests = (
        dict(files)
        if files is not None
        else {name: digest_bytes(data) for name, data in fixture_payloads(seed=seed).items()}
    )
    return {
        "schema_version": 1,
        "kind": "cdwo_own_fixture_set",
        "seed": int(seed),
        "unit": "mm",
        "units": {
            "length": "mm",
            "up_axis": USD_UP_AXIS,
            "meters_per_unit": USD_METERS_PER_UNIT,
            "time_unit": "seconds",
        },
        "fps": MOTION_FPS,
        "patterns": [
            {
                "name": pattern["name"],
                "width_mm": pattern["width_mm"],
                "height_mm": pattern["height_mm"],
                "fabric": pattern["fabric"],
            }
            for pattern in pattern_geometry(seed)
        ],
        "motion": {
            "joints": MOTION_JOINTS,
            "fps": MOTION_FPS,
            "frames": MOTION_FRAMES,
            "duration_seconds": round(MOTION_DURATION, 6),
        },
        "motion_layout": motion_channel_layout(),
        "required_files": list(GENERATED_FILES),
        "files": {name: digest for name, digest in sorted(digests.items())},
        "generator": {"path": GENERATOR_SOURCE, "sha256": generator_source_digest()},
        "content_id": content_id or fixture_content_id(seed=seed, files=digests),
        "parser_receipts": dict(receipts or {}),
        "provenance": fixture_provenance(),
        "native_calls": 0,
        "native_scope": {
            "solver_quality": "not_claimed",
            "avatar_mapping": "NOT_RUN_ENVIRONMENT",
            "bvh_mapping": "synthetic_only",
        },
        "written": sorted(written),
        "preserved": sorted(preserved),
    }


def validate_usda_cache(
    path: str | Path,
    *,
    frames: int = MOTION_FRAMES,
    vertices: int = len(USD_MESH_VERTICES),
    triangles: int = len(USD_MESH_FACE_VERTEX_COUNTS),
) -> dict[str, Any]:
    """Reopen the authored USD cache with the real OpenUSD parser; text matching is not proof."""
    source = Path(path)
    receipt: dict[str, Any] = {
        "parser": "openusd",
        "path": str(source),
        "reopened": False,
        "state": "unavailable",
        "reason_code": "OPENUSD_UNAVAILABLE",
    }
    try:
        from pxr import Tf, Usd, UsdGeom
    except ImportError:
        return receipt
    if not source.is_file():
        return {**receipt, "state": "failed", "reason_code": "USD_CACHE_MISSING"}
    mark = Tf.Error.Mark()
    try:
        stage = Usd.Stage.Open(str(source))
    except Exception as error:  # pxr reports a stage it cannot open as an exception
        mark.Clear()
        return {
            **receipt,
            "state": "failed",
            "reason_code": "USD_STAGE_OPEN_FAILED",
            "error": str(error),
        }
    errors = [str(error) for error in mark.GetErrors()]
    mark.Clear()
    if stage is None:
        return {**receipt, "state": "failed", "reason_code": "USD_STAGE_OPEN_FAILED"}
    layer = stage.GetRootLayer()
    mesh = UsdGeom.Mesh(stage.GetPrimAtPath(USD_PRIM_PATH))
    points = mesh.GetPointsAttr()
    time_codes = [float(code) for code in points.GetTimeSamples()]
    sample = points.Get(time_codes[0]) if time_codes else None
    counts = mesh.GetFaceVertexCountsAttr().Get()
    indices = mesh.GetFaceVertexIndicesAttr().Get()
    rate = float(layer.timeCodesPerSecond)
    start = float(layer.startTimeCode)
    end = float(layer.endTimeCode)
    observed: dict[str, Any] = {
        "stage_errors": errors,
        "default_prim": layer.defaultPrim,
        "mesh_path": str(mesh.GetPath()),
        "mesh_type": str(mesh.GetPrim().GetTypeName()),
        "time_samples": len(time_codes),
        "first_time_code": time_codes[0] if time_codes else None,
        "last_time_code": time_codes[-1] if time_codes else None,
        "first_sample_seconds": (time_codes[0] / rate) if time_codes and rate else None,
        "last_sample_seconds": (time_codes[-1] / rate) if time_codes and rate else None,
        "vertices_per_sample": len(sample) if sample is not None else 0,
        "face_vertex_counts": [int(value) for value in counts] if counts is not None else [],
        "face_vertex_indices": [int(value) for value in indices] if indices is not None else [],
        "start_time_code": start,
        "end_time_code": end,
        "time_codes_per_second": rate,
        "frames_per_second": float(layer.framesPerSecond),
        "meters_per_unit": float(UsdGeom.GetStageMetersPerUnit(stage)),
        "up_axis": str(UsdGeom.GetStageUpAxis(stage)),
        "usd_version": ".".join(str(part) for part in Usd.GetVersion()),
    }
    observed["triangle_count"] = sum(1 for value in observed["face_vertex_counts"] if value == 3)
    observed["duration_seconds"] = (end - start) / rate if rate else None
    failures = []
    if errors:
        failures.append("USD_STAGE_ERRORS")
    if observed["time_samples"] != frames:
        failures.append("USD_SAMPLE_COUNT_MISMATCH")
    if observed["vertices_per_sample"] != vertices:
        failures.append("USD_VERTEX_COUNT_MISMATCH")
    if observed["triangle_count"] != triangles:
        failures.append("USD_FACE_COUNT_MISMATCH")
    if observed["meters_per_unit"] != USD_METERS_PER_UNIT:
        failures.append("USD_METERS_PER_UNIT_MISMATCH")
    if observed["up_axis"] != USD_UP_AXIS:
        failures.append("USD_UP_AXIS_MISMATCH")
    return {
        **receipt,
        "reopened": True,
        "state": "validated" if not failures else "failed",
        "reason_code": failures[0] if failures else None,
        "failures": failures,
        "expected": {
            "frames": frames,
            "vertices_per_sample": vertices,
            "triangles": triangles,
            "meters_per_unit": USD_METERS_PER_UNIT,
            "up_axis": USD_UP_AXIS,
        },
        **observed,
    }


def validate_motion_bvh(
    path: str | Path, *, frames: int = MOTION_FRAMES, fps: int = MOTION_FPS
) -> dict[str, Any]:
    """Reopen a generated BVH with the layout-driven reader; a substring scan proves nothing."""
    from ..observation.mesh_snapshot import parse_bvh

    source = Path(path)
    receipt: dict[str, Any] = {
        "parser": "marvd_mcp.observation.mesh_snapshot.parse_bvh",
        "path": str(source),
        "reopened": False,
        "state": "failed",
        "reason_code": None,
    }
    try:
        motion = parse_bvh(source.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return {**receipt, "reason_code": str(error) or type(error).__name__}
    observed = motion.to_dict()
    failures = []
    if observed["frames"] != frames:
        failures.append("BVH_FRAME_COUNT_MISMATCH")
    if observed["total_channels"] != motion_channel_layout()["total_channels"]:
        failures.append("BVH_CHANNEL_LAYOUT_MISMATCH")
    if abs(observed["duration_seconds"] - round((frames - 1) / float(fps), 6)) > 1e-3:
        failures.append("BVH_DURATION_MISMATCH")
    return {
        **receipt,
        "reopened": True,
        "state": "validated" if not failures else "failed",
        "reason_code": failures[0] if failures else None,
        "failures": failures,
        "expected": {
            "frames": frames,
            "fps": fps,
            "duration_seconds": round((frames - 1) / float(fps), 6),
        },
        **observed,
    }


def fixture_parser_receipts(root: str | Path) -> dict[str, Any]:
    """Reopen every generated file with a real parser: OpenUSD for USD, readers for BVH/OBJ."""
    from ..observation.mesh_snapshot import observe_mesh

    base = Path(root)
    receipts: dict[str, Any] = {
        "usda": validate_usda_cache(base / "cache-validator.usda"),
        "bvh": validate_motion_bvh(base / "motion.bvh"),
    }
    reader = "marvd_mcp.observation.mesh_snapshot.observe_mesh"
    try:
        snapshot = observe_mesh(base / "patterns.obj").as_dict()
        receipts["obj"] = {
            "parser": reader,
            "state": "validated",
            "vertices": snapshot["vertices"],
            "faces": snapshot["faces"],
            "sha256": snapshot["sha256"],
            "quality_claim": snapshot["quality_claim"],
        }
    except (OSError, ValueError) as error:
        receipts["obj"] = {
            "parser": reader,
            "state": "failed",
            "reason_code": str(error) or type(error).__name__,
        }
    return receipts

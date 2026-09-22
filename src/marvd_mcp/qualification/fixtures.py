"""Deterministic own-fixture generation (N09).

A fixture is never requested from a person: the manifest is searched inside the owned roots with a
bounded budget, and whatever is missing is generated deterministically from the work-order seed so
the same seed produces the same geometry and motion bytes (CD-063/064). Conditions that genuinely
need a native host are separated from the generated part and recorded as a scope outcome
(CD-065), and generation never modifies an existing source file (CD-069).
"""
from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable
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


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(65536):
            digest.update(block)
    return digest.hexdigest()


def discover_fixture_manifest(root: str | Path, *, max_files: int = MAX_MANIFEST_FILES,
                              max_depth: int = MAX_MANIFEST_DEPTH) -> dict[str, Any] | None:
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


def resolve_fixture_automatically(root: str | Path, *, seed: int = SEED,
                                  max_files: int = MAX_MANIFEST_FILES,
                                  max_depth: int = MAX_MANIFEST_DEPTH) -> dict[str, Any]:
    """Resolve an owned fixture from its manifest, or state that it must be generated."""
    try:
        found = discover_fixture_manifest(root, max_files=max_files, max_depth=max_depth)
    except ValueError as error:
        return {"status": "NOT_RUN", "reason_code": str(error),
                "scope": "own_fixture_generation", "native_calls": 0}
    if found is None:
        return {"status": "generate", "reason_code": "FIXTURE_MANIFEST_ABSENT", "seed": int(seed),
                "scope": "own_fixture_generation", "native_calls": 0}
    manifest = found["manifest"]
    files = manifest.get("files") or {}
    present = {name: sha for name, sha in files.items()
               if isinstance(sha, str) and (Path(found["path"]).parent / name).is_file()}
    missing = sorted(set(files) - set(present))
    if missing:
        return {"status": "generate", "reason_code": "FIXTURE_FILES_MISSING", "seed": int(seed),
                "manifest": found["path"], "missing": missing, "native_calls": 0}
    return {"status": "resolved", "manifest": found["path"], "files": present, "native_calls": 0}


def pattern_geometry(seed: int = SEED) -> list[dict[str, Any]]:
    """Two 100x150 mm patterns with deterministic vertices and a preserved fabric assignment."""
    width, height = PATTERN_MM
    patterns: list[dict[str, Any]] = []
    for index, name in enumerate(("front-bodice", "back-bodice")):
        offset = float(index) * 20.0
        vertices = [(round(offset + x, 6), round(y, 6), 0.0)
                    for x, y in ((0.0, 0.0), (width, 0.0), (width, height), (0.0, height))]
        patterns.append({"index": index, "name": name, "unit": "mm", "width_mm": width,
                         "height_mm": height, "vertices": vertices,
                         "fabric": {"index": index, "name": f"CDWO fabric {index + 1}",
                                    "preserve": "assignment_and_properties"},
                         "seed": int(seed)})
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


def motion_frames(*, seed: int = SEED, joints: int = MOTION_JOINTS,
                  frames: int = MOTION_FRAMES) -> list[list[float]]:
    """Deterministic per-frame channel values: four joints, one walk cycle over the fixture."""
    rows: list[list[float]] = []
    for frame in range(frames):
        phase = 2.0 * math.pi * frame / max(1, frames - 1)
        row: list[float] = [float(seed % 1000), 900.0, round(20.0 * math.sin(phase), 6),
                            0.0, 0.0, 0.0]
        for joint in range(joints):
            angle = 30.0 * math.sin(phase + joint * math.pi / 2.0)
            swing = 5.0 * math.cos(phase + joint * math.pi / 2.0)
            row.extend([round(angle, 6), round(swing, 6), 0.0])
        rows.append(row)
    return rows


def motion_bvh(*, seed: int = SEED, joints: int = MOTION_JOINTS, fps: int = MOTION_FPS,
               frames: int = MOTION_FRAMES) -> str:
    """A four-joint, 30 fps, 61-frame BVH: motion no longer waits for a user-provided source."""
    lines = ["HIERARCHY", "ROOT Hips", "{",
             "  OFFSET 0.000000 900.000000 0.000000",
             "  CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation"]
    for joint in range(1, joints):
        lines.extend([f"  JOINT Joint{joint}", "  {",
                      "    OFFSET 0.000000 -300.000000 0.000000",
                      "    CHANNELS 3 Zrotation Xrotation Yrotation", "    End Site", "    {",
                      "      OFFSET 0.000000 -150.000000 0.000000", "    }", "  }"])
    lines.extend(["}", "MOTION", f"Frames: {frames}",
                  f"Frame Time: {1.0 / float(fps):.6f}"])
    for row in motion_frames(seed=seed, joints=joints, frames=frames):
        lines.append(" ".join(f"{value:.6f}" for value in row))
    return "\n".join(lines) + "\n"


def cache_validator_usda(*, seed: int = SEED, fps: int = MOTION_FPS,
                         frames: int = MOTION_FRAMES) -> str:
    """A synthetic USD ascii cache with one time sample per frame (structural validator only)."""
    times = ["%.6f" % (frame / float(fps)) for frame in range(frames)]
    points = [f"({10.0 * math.cos(i / 5.0):.6f}, {0.0:.6f}, {0.0:.6f})" for i in range(frames)]
    body = ",\n      ".join(f"{time}: {point}" for time, point in zip(times, points, strict=False))
    return ("#usda 1.0\n"
            "(doc = \"CDWO synthetic cache validator; no solver claim\",\n"
            " defaultPrim = \"Cloth\")\n\n"
            "def Xform \"Cloth\"\n{{\n"
            "  def Mesh \"Proxy\"\n  {{\n"
            "    double[] timeSamples = [{}]\n"
            "    point3f[] points.timeSamples = {{\n      {}\n    }}\n"
            "  }}\n}}\n".format(", ".join(times), body))


def generate_owned_fixture_set(root: str | Path, *, seed: int = SEED,
                               overwrite: bool = False) -> dict[str, Any]:
    """Write the generated fixture set and its manifest; existing sources are never rewritten."""
    base = Path(root)
    base.mkdir(parents=True, exist_ok=True)
    payloads = {"patterns.obj": _pattern_obj(pattern_geometry(seed)),
                "motion.bvh": motion_bvh(seed=seed),
                "cache-validator.usda": cache_validator_usda(seed=seed)}
    written: list[str] = []
    preserved: list[str] = []
    for name, text in payloads.items():
        path = base / name
        if path.exists() and not overwrite:
            preserved.append(name)
            continue
        path.write_text(text, encoding="utf-8", newline="\n")
        written.append(name)
    manifest = {
        "schema_version": 1,
        "kind": "cdwo_own_fixture_set",
        "seed": int(seed),
        "unit": "mm",
        "patterns": [{"name": pattern["name"], "width_mm": pattern["width_mm"],
                      "height_mm": pattern["height_mm"], "fabric": pattern["fabric"]}
                     for pattern in pattern_geometry(seed)],
        "motion": {"joints": MOTION_JOINTS, "fps": MOTION_FPS, "frames": MOTION_FRAMES,
                   "duration_seconds": round(MOTION_DURATION, 6)},
        "native_scope": {"solver_quality": "not_claimed",
                         "avatar_mapping": "NOT_RUN_ENVIRONMENT",
                         "bvh_mapping": "synthetic_only"},
        "files": {name: file_digest(base / name) for name in GENERATED_FILES},
        "written": written,
        "preserved": preserved,
    }
    (base / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2, sort_keys=True),
                                      encoding="utf-8")
    return manifest


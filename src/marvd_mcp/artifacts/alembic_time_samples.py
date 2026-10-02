"""R03: read an exported Alembic cache over time in the pinned Blender, and judge its motion.

The container inspector only names the archive format. This reader imports the archive into an
empty Blender scene and evaluates its meshes at spread frames (alembic_time_measure.py). The
decision stays here, on the host: at least two frames, one fixed topology per object, and a
change of the evaluated geometry across frames. A structurally valid archive that repeats one
pose is reported as static, never as an animation cache; object animation_data is recorded but
does not decide anything (an Alembic cache animates through its MeshSequenceCache modifier).
"""

import math
import os
import subprocess
from pathlib import Path
from uuid import uuid4

from ..atomic import sha256_file
from ..shared.codec import canonical_bytes, loads
from ..shared.protocol import sha256

SAMPLE_COUNT = 5


def evaluate_alembic_response(response, *, nonce, source_sha256):
    """Host-side judgement of one Blender measurement; raises on anything not a moving cache."""
    if (
        type(response) is not dict
        or response.get("nonce") != nonce
        or response.get("source_sha256") != source_sha256
    ):
        raise ValueError("ALEMBIC_SAMPLER_RESPONSE_SCOPE_MISMATCH")
    fps = response.get("fps")
    if type(fps) not in (int, float) or not math.isfinite(fps) or fps <= 0:
        raise ValueError("ALEMBIC_SAMPLER_TIMEBASE_INVALID")
    samples = response.get("samples") or []
    if len(samples) < 2 or len({s["frame"] for s in samples}) != len(samples):
        raise ValueError("ALEMBIC_TIME_SAMPLES_TOO_FEW")
    objects = response.get("mesh_objects") or []
    if not objects:
        raise ValueError("ALEMBIC_MESH_OBJECTS_MISSING")
    per_object = {}
    for name in objects:
        rows = [sample["objects"].get(name) for sample in samples]
        if any(row is None or not row["vertex_count"] for row in rows):
            raise ValueError("ALEMBIC_OBJECT_SAMPLE_MISSING:" + name)
        if len({row["topology_sha256"] for row in rows}) != 1:
            raise ValueError("ALEMBIC_TOPOLOGY_CHANGED:" + name)
        deltas = [row["max_delta_from_first"] for row in rows[1:]]
        per_object[name] = {
            "distinct_point_samples": len({row["points_sha256"] for row in rows}),
            "max_delta_from_first": max(deltas) if all(d is not None for d in deltas) else None,
            "vertex_count": rows[0]["vertex_count"],
        }
    moving = [name for name, value in per_object.items() if value["distinct_point_samples"] > 1]
    if not moving:
        raise ValueError("ALEMBIC_CACHE_ANIMATION_STATIC")
    return {
        "fps": fps,
        "frame_start": response["frame_start"],
        "frame_end": response["frame_end"],
        "sample_frames": [s["frame"] for s in samples],
        "sample_seconds": [s["seconds"] for s in samples],
        "objects": per_object,
        "moving_objects": moving,
        "blender_version": response.get("blender_version"),
        "animation_data": response.get("animation_data"),
        "modifiers": response.get("modifiers"),
        "scope": (
            "Blender-evaluated mesh-local vertices at the sampled frames of the imported range"
        ),
    }


class AlembicTimeSampleReader:
    """One pinned Blender process per archive; no native authority is involved."""

    def __init__(
        self,
        *,
        executable,
        executable_sha256,
        evidence_root,
        timeout=180,
        sample_count=SAMPLE_COUNT,
        frame_plan=None,
    ):
        sha256(executable_sha256)
        if type(sample_count) is not int or sample_count < 2 or not 0 < float(timeout) <= 600:
            raise ValueError("ALEMBIC_SAMPLER_CONFIGURATION_INVALID")
        self.executable, self.expected = Path(executable).resolve(), executable_sha256.lower()
        self.evidence_root, self.timeout, self.sample_count = (
            Path(evidence_root),
            float(timeout),
            sample_count,
        )
        self.frame_plan = frame_plan

    def __call__(self, source):
        identifier = str(uuid4())
        base = {
            "evidence_id": identifier,
            "evidence_origin": "installed_blender_process",
            "state": "unavailable",
        }
        if not self.executable.is_file() or sha256_file(self.executable) != self.expected:
            return {**base, "reason_code": "ALEMBIC_SAMPLER_EXECUTABLE_CHANGED_OR_MISSING"}
        source = Path(source).resolve(strict=True)
        if source.suffix.lower() != ".abc":
            return {**base, "reason_code": "ALEMBIC_SAMPLER_FORMAT_UNSUPPORTED"}
        before = sha256_file(source)
        directory = self.evidence_root / identifier
        directory.mkdir(parents=True, exist_ok=False)
        request_path, response_path = directory / "request.json", directory / "response.json"
        if self.frame_plan is not None and not 1 <= len(self.frame_plan["frames"]) <= 4096:
            return {**base, "reason_code": "ALEMBIC_REQUESTED_SAMPLE_LIMIT"}
        request_path.write_bytes(
            canonical_bytes(
                {
                    "nonce": identifier,
                    "source": str(source),
                    "source_sha256": before,
                    "sample_count": self.sample_count,
                    "frame_plan": self.frame_plan,
                }
            )
        )
        script = Path(__file__).with_name("alembic_time_measure.py")
        command = [
            str(self.executable),
            "--background",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "23",
            "--python",
            str(script),
            "--",
            str(request_path),
            str(response_path),
        ]
        try:
            with (directory / "process.log").open("wb") as log:
                completed = subprocess.run(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=self.timeout,
                    check=False,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
        except subprocess.TimeoutExpired:
            return {
                **base,
                "state": "failed",
                "reason_code": "ALEMBIC_SAMPLER_TIMEOUT",
                "evidence_path": str(directory),
            }
        if completed.returncode != 0 or not response_path.is_file():
            return {
                **base,
                "state": "failed",
                "reason_code": "ALEMBIC_SAMPLER_PROCESS_FAILED",
                "evidence_path": str(directory),
            }
        if sha256_file(source) != before:
            return {**base, "state": "failed", "reason_code": "ALEMBIC_SAMPLER_INPUT_CHANGED"}
        try:
            measurements = evaluate_alembic_response(
                loads(response_path.read_bytes()), nonce=identifier, source_sha256=before
            )
        except ValueError as error:
            return {
                **base,
                "state": "failed",
                "reason_code": str(error),
                "evidence_path": str(directory),
                "response_path": str(response_path),
            }
        return {
            **base,
            "state": "passed",
            "reason_code": None,
            "source_sha256": before,
            "measurements": measurements,
            "evidence_path": str(directory),
            "response_sha256": sha256_file(response_path),
        }

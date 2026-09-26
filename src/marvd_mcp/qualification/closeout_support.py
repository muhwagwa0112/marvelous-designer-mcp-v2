"""Project scoped, previously measured offline results onto unchanged final inputs."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .evidence_export import contained_file
from .source_identity import file_reference


def import_lock_stress(repo: Path, measured: Path, destination: Path):
    """Readback is not a fresh stress run; all failed attempts remain in the source."""

    def read(path):
        return json.loads(path.read_text(encoding="utf-8"))

    before, after = read(measured / "source-before.json"), read(measured / "source-after.json")
    if before != after:
        raise ValueError("STRESS_SOURCE_CHANGED_DURING_RUN")
    for name, identity in before.items():
        current = file_reference(repo / name, repo)
        if any(current[key] != identity[key] for key in ("sha256", "size")):
            raise ValueError("STRESS_RELEVANT_SOURCE_CHANGED:" + name)
    hashes = read(measured / "artifact-hashes.json")
    for name, ref in hashes.items():
        source = contained_file(measured, name)
        data = source.read_bytes()
        if len(data) != ref["size"] or hashlib.sha256(data).hexdigest() != ref["sha256"]:
            raise ValueError("STRESS_EVIDENCE_CHANGED:" + name)
    summary = read(measured / "summary.json")
    samples = summary["samples"]
    if (
        summary.get("requested_runs") != 100
        or len(samples) != 100
        or len({sample["root"] for sample in samples}) != 100
        or summary.get("failed_runs") != 0
        or summary.get("retries") != 0
        or any(sample.get("passed") is not True for sample in samples)
    ):
        raise ValueError("HUNDRED_INDEPENDENT_SAMPLES_NOT_PASSED")
    for sample in samples:
        for mode in ("production", "private"):
            record = read(measured / sample["root"] / mode / "result.json")
            if (
                record.get("passed") is not True
                or record.get("overlap_detected") is not (mode == "private")
                or (mode == "production" and record.get("timeout_no_acquire_or_click") is not True)
            ):
                raise ValueError("STRESS_SAMPLE_RESULT_MISMATCH")
    import shutil

    shutil.copytree(measured, destination)
    return {
        "cases": ["FC-053", "FC-054", "FC-055", "FC-056"],
        "relevant_source_projection_verified": True,
        "execution_origin": "recorded_replay",
        "stress_executed_now": False,
        "native_executed_now": False,
        "samples": 100,
    }

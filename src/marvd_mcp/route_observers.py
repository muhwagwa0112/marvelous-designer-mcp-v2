"""Host semantic observers for reviewed UI routes (R02/R03/R04).

A route's worker reply is delivery evidence only. For a routed cache export the effect lives on
disk: the observer reads the file the broker validated for this request, outside MD, and judges
it by its evaluated time samples (Alembic through the pinned Blender reader, USD through the
native Sdf reader). It never clicks, never confirms a dialog and never submits a native request
while the UI request is still in flight.

Routes whose effect lives only inside the document (Joint Animation import, native
retopology) have no host-side observer here: their profiles stay blocked until one exists,
rather than reporting a completed edit from a closed dialog.
"""

from __future__ import annotations

import uuid
import math
from pathlib import Path

from .adapters.advanced import SemanticObservation

CACHE_EXPORT_OBSERVER = "routed_cache_export_v1"
CACHE_EXPORT_PRECONDITIONS = "routed_cache_export_v1_preconditions"
CACHE_EXPORT_PRECONDITION = "cache_export_target_absent"
# Keyed by lower-case suffix; each reader takes a path and returns
# {'state', 'reason_code', 'measurements'}.
TIME_SAMPLE_READERS = "time_sample_readers"


def _output_argument(contract) -> str:
    outputs = [
        spec["name"] for spec in contract.binding.get("paths", ()) if spec["direction"] == "output"
    ]
    if len(outputs) != 1:
        raise ValueError("ROUTED_CACHE_EXPORT_OUTPUT_REQUIRED")
    return outputs[0]


def cache_export_preconditions(session, contract, values) -> tuple:
    """The target must not exist yet, so a file after the route is this route's file."""
    target = Path(values[_output_argument(contract)])
    return () if target.exists() else (CACHE_EXPORT_PRECONDITION,)


def _usd_reader(path: Path, mesh_paths: tuple) -> dict:
    """USD needs the installer-bound mesh prims (binding 'cache_mesh_paths'); none are guessed."""
    from .artifacts.usd_cache import read_usd_cache

    try:
        value = read_usd_cache(path, mesh_paths=mesh_paths)
    except Exception as error:  # noqa: BLE001 - every reader refusal is a failed measurement
        return {
            "state": "failed",
            "reason_code": str(getattr(error, "reason_code", error)) or type(error).__name__,
        }
    return {"state": "passed", "reason_code": None, "measurements": value}


def _alembic_reader(session):
    """The pinned Blender consumer the OBJ export profile already qualified, or nothing."""
    from .artifacts.alembic_time_samples import AlembicTimeSampleReader

    profiles = getattr(session.bridge, "domain_profiles", None) or {}
    consumer = ((profiles.get("export") or {}).get("obj_export") or {}).get("consumer") or {}
    executable, digest = consumer.get("executable"), consumer.get("executable_sha256")
    if (
        not isinstance(executable, str)
        or not isinstance(digest, str)
        or not Path(executable).is_file()
    ):
        return None
    return AlembicTimeSampleReader(
        executable=executable,
        executable_sha256=digest,
        evidence_root=Path(session.bridge.output_roots[0]) / "route-cache-samples",
    )


def _reader(session, contract, suffix: str):
    readers = getattr(session.bridge, TIME_SAMPLE_READERS, None) or {}
    if suffix in readers:
        return readers[suffix]
    if suffix == ".abc":
        reader = _alembic_reader(session)
        if reader is not None and contract.binding.get("cache_range"):
            reader.frame_plan = _range_plan(contract)
        return reader
    if suffix in {".usd", ".usdc", ".usda"}:
        mesh_paths = tuple(contract.binding.get("cache_mesh_paths") or ())
        return (lambda path: _usd_reader(path, mesh_paths)) if mesh_paths else None
    return None


def _range_plan(contract) -> dict | None:
    from .adapters.animation import compile_animation_range

    value = contract.binding.get("cache_range")
    return compile_animation_range(**value) if value is not None else None


def _range_matches(plan: dict, measured: dict) -> dict:
    """Require every requested sample, with its declared frame-zero time origin."""
    samples = measured.get("time_samples_seconds")
    rate = (measured.get("metadata") or {}).get("stage_metadata", {}).get("timeCodesPerSecond")
    if samples is None and "sample_frames" in measured:
        rate = measured.get("fps")
        samples = [frame / rate for frame in measured["sample_frames"]] if rate else []
    expected = plan["time_samples_seconds"]
    expected_rate = plan["fps_numerator"] / plan["fps_denominator"]
    valid = (
        type(samples) in (list, tuple)
        and len(samples) == len(expected)
        and type(rate) in (int, float)
        and math.isfinite(rate)
        and abs(rate - expected_rate) <= 1e-9
        and all(
            type(actual) in (int, float)
            and math.isfinite(actual)
            and abs(actual - wanted) <= 1e-6
            for actual, wanted in zip(samples, expected, strict=True)
        )
    )
    return {
        "passed": valid,
        "expected": plan,
        "observed_samples_seconds": samples,
        "observed_fps": rate,
        "reason_code": None if valid else "CACHE_REQUESTED_SAMPLE_SCHEDULE_MISMATCH",
    }


def cache_export_observed(session, contract, values, request_id, delivery) -> SemanticObservation:
    """A routed export passed only if its validated target now holds a time-varying cache."""
    target = Path(values[_output_argument(contract)])
    delivered = isinstance(delivery, dict) and delivery.get("route_completed") is True
    present = target.is_file() and target.stat().st_size > 0
    measurements = {
        "cache_target": str(target),
        "cache_present": present,
        "cache_bytes": target.stat().st_size if present else 0,
        "route_completed": delivered,
        "route_failed_step": delivery.get("failed_step") if isinstance(delivery, dict) else None,
        "delivery_reason_code": delivery.get("reason_code") if isinstance(delivery, dict) else None,
        "observation_transport": "host file read of the broker-validated route output",
    }
    passed = False
    if present:
        from .atomic import sha256_file

        measurements["cache_sha256"] = sha256_file(target)
        reader = _reader(session, contract, target.suffix.lower())
        if reader is None:
            measurements["time_sample_reason_code"] = "CACHE_TIME_SAMPLE_READER_UNAVAILABLE"
        else:
            measured = reader(target)
            measurements["time_sample_state"] = measured.get("state")
            measurements["time_sample_reason_code"] = measured.get("reason_code")
            measurements["time_samples"] = measured.get("measurements")
            passed = measured.get("state") == "passed"
            plan = _range_plan(contract)
            if passed and plan is not None:
                matched = _range_matches(plan, measured.get("measurements") or {})
                measurements["requested_range"] = matched
                passed = matched["passed"]
            # File presence and a reader result are correlated with this exact
            # completed route, rather than an earlier export to the same name.
            measurements["export_request_id"] = request_id
            if sha256_file(target) != measurements["cache_sha256"]:
                passed = False
                measurements["time_sample_reason_code"] = "CACHE_CHANGED_DURING_OBSERVATION"
    passed = passed and delivered
    return SemanticObservation(
        source=session,
        request_id=request_id,
        postcondition=contract.postcondition,
        passed=passed,
        effect_state="applied" if present else "unknown",
        measurements=measurements,
        evidence_id=str(uuid.uuid4()),
    )

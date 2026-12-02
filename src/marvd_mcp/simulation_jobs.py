"""Explicit multi-call draping jobs; raw Simulate calls are never silently split.

Each dispatch runs a time-budgeted slice inside MD (`simulate_for`: Simulate calls of at most
10 steps until ~1.5 s), so a 200-step drape is a handful of round trips instead of 20, while
every native call stays as short as before and cancellation is checked between slices. A
dispatcher that predates `simulate_for` is driven one chunk per dispatch as before.
"""

from __future__ import annotations

import math

from .shared.simulation_limits import MAX_NATIVE_SIMULATION_STEPS

SLICE_BUDGET_MS = 1500


def submit_simulation(
    engine,
    executor,
    *,
    steps,
    chunk_steps=MAX_NATIVE_SIMULATION_STEPS,
    pid=None,
    timeout_per_chunk=120.0,
    create_job=None,
    checkpoint=False,
):
    if engine.context.bridge is not None or engine.context.mode != "windows_legacy":
        return {
            "status": "precondition_failed",
            "reason_code": "AUTHORING_RUNTIME_REQUIRED",
            "error": "Use the installed domain simulation workflow for a qualified deployment",
        }
    if type(steps) is not int or not 1 <= steps <= 100000:
        return {"status": "precondition_failed", "reason_code": "SIMULATION_STEPS_INVALID"}
    if type(chunk_steps) is not int or not 1 <= chunk_steps <= MAX_NATIVE_SIMULATION_STEPS:
        return {"status": "precondition_failed", "reason_code": "SIMULATION_CHUNK_INVALID"}
    if (
        type(timeout_per_chunk) not in (int, float)
        or not math.isfinite(timeout_per_chunk)
        or timeout_per_chunk <= 0
    ):
        return {"status": "precondition_failed", "reason_code": "SIMULATION_TIMEOUT_INVALID"}
    try:
        target = engine._dispatcher(pid).pid
        from .shared.pump_protocol import process_start_time

        started = process_start_time(target)
    except (OSError, ValueError, RuntimeError, LookupError) as error:
        return {"status": "precondition_failed", "error": str(error)}
    job = (create_job or engine.jobs.create)("workflow.simulation_chunks")
    job.result = {
        "requested_steps": steps,
        "completed_steps": 0,
        "chunk_steps": chunk_steps,
        "pid": target,
        "process_start_time": started,
        "checkpoint": bool(checkpoint),
        "scope": "separate native solver calls; continuous solver history is not asserted",
    }
    engine.jobs.put(job)
    try:
        executor.submit(_run, engine, job.id, target, started, timeout_per_chunk)
    except RuntimeError as error:
        engine.jobs.complete(
            job.id, {"status": "error", "effect_state": "none", "error": str(error)}
        )
        return {"status": "precondition_failed", "error": str(error)}
    return {"status": "working", "job": job.model_dump(mode="json")}


def _slice(engine, pid, progress, timeout, sliced):
    """One dispatch. Returns (result, steps_done, ok, sliced_still_supported)."""
    remaining = progress["requested_steps"] - progress["completed_steps"]
    if sliced:
        result = engine.workflow(
            "simulate_for",
            {"steps": remaining, "chunk": progress["chunk_steps"], "budget_ms": SLICE_BUDGET_MS},
            pid=pid,
            timeout=timeout,
            checkpoint=False,
        )
        if result.get("status") != "ok" and "Unknown workflow" in str(result.get("error", "")):
            return result, 0, None, False  # old dispatcher: nothing ran; use single chunks
        value = result.get("result") if isinstance(result.get("result"), dict) else {}
        if result.get("status") == "unknown_outcome":
            return result, 0, False, True
        done = value.get("steps_done")
        # No numeric coercion: bool, strings, floats and out-of-range counts are
        # untrusted evidence and must never advance or restart the solver.
        if type(done) is not int or not 0 <= done <= remaining:
            if result.get("status") not in {"precondition_failed", "unavailable_dependency"}:
                result = {
                    **result,
                    "status": "unknown_outcome",
                    "effect_state": "unknown",
                    "reason_code": "SIMULATION_PROGRESS_INVALID",
                }
            return result, 0, False, True
        if value.get("ok") is True and done == 0:
            result = {
                **result,
                "status": "error",
                "effect_state": "unknown",
                "reason_code": "SIMULATION_NO_PROGRESS",
            }
            return result, 0, False, True
        if type(value.get("ok")) is not bool:
            result = {
                **result,
                "status": "unknown_outcome",
                "effect_state": "unknown",
                "reason_code": "SIMULATION_PROGRESS_INVALID",
            }
            return result, 0, False, True
        # A failed slice can still contain a confirmed prefix; it is preserved
        # without replaying the unconfirmed final native call.
        return result, done, result.get("status") == "ok" and value["ok"], True
    pending = min(progress["chunk_steps"], remaining)
    result = engine.api_invoke(
        "utility_api", "Simulate", [pending], pid=pid, timeout=timeout, checkpoint=False
    )
    ok = result.get("status") == "ok" and result.get("result") is True
    return result, pending if ok else 0, ok, False


def _run(engine, job_id, pid, started, timeout):
    from .shared.pump_protocol import process_start_time

    if not engine.jobs.begin(job_id):
        return
    progress = dict(engine.jobs.get(job_id).result)
    pending = 0
    credited_requests = set(progress.get("credited_request_ids", []))
    sliced = callable(getattr(engine, "workflow", None))
    try:
        if progress.get("checkpoint"):
            checkpoint = engine._automatic_checkpoint(pid, timeout)
            if checkpoint.get("status") != "ok":
                engine.jobs.complete(
                    job_id,
                    {
                        **progress,
                        "status": "error",
                        "effect_state": "none",
                        "reason_code": "SIMULATION_CHECKPOINT_FAILED",
                        "error": checkpoint.get("error"),
                    },
                )
                return
        while progress["completed_steps"] < progress["requested_steps"]:
            if engine.jobs.get(job_id).cancel_requested:
                engine.jobs.complete(
                    job_id,
                    {
                        **progress,
                        "status": "cancelled",
                        "effect_state": "partial" if progress["completed_steps"] else "none",
                    },
                )
                return
            if process_start_time(pid) != started:
                engine.jobs.complete(
                    job_id,
                    {**progress, "status": "error", "reason_code": "SIMULATION_PROCESS_CHANGED"},
                )
                return
            remaining = progress["requested_steps"] - progress["completed_steps"]
            # Steps this dispatch may run: a slice may run all that remain, a single native
            # call at most one chunk. A late response can never credit more than this.
            pending = remaining if sliced else min(progress["chunk_steps"], remaining)
            # A previous chunk's receipt must never be correlated with this uncertain chunk.
            progress.pop("native_result", None)
            result, done, ok, sliced = _slice(engine, pid, progress, timeout, sliced)
            if ok is None:
                pending = 0
                continue  # retry the same steps through single chunks
            progress["native_result"] = result
            request_id = result.get("request_id")
            if request_id and request_id in credited_requests:
                engine.jobs.complete(
                    job_id,
                    {
                        **progress,
                        "status": "unknown_outcome",
                        "effect_state": "unknown",
                        "pending_chunk_steps": pending,
                        "reason_code": "SIMULATION_DUPLICATE_RECEIPT",
                    },
                )
                return
            value = result.get("result") if isinstance(result.get("result"), dict) else {}
            if "viewport_refresh" in result or "viewport_refresh" in value:
                progress["viewport_refresh"] = result.get("viewport_refresh") or value.get(
                    "viewport_refresh"
                )
            progress["completed_steps"] += done
            if request_id and done:
                credited_requests.add(request_id)
                progress["credited_request_ids"] = sorted(credited_requests)
            job = engine.jobs.get(job_id)
            job.request_id = result.get("request_id")
            job.result = dict(progress)
            engine.jobs.put(job)
            if not ok:
                effect = result.get("effect_state", "unknown")
                if effect == "none" and progress["completed_steps"]:
                    effect = "partial"  # Earlier confirmed slices remain applied.
                engine.jobs.complete(
                    job_id,
                    {
                        **progress,
                        "status": result.get("status") if result.get("status") != "ok" else "error",
                        "pending_chunk_steps": pending
                        if result.get("status") == "unknown_outcome"
                        else 0,
                        "effect_state": effect,
                        "reason_code": result.get("reason_code", "SIMULATION_CHUNK_UNCONFIRMED"),
                    },
                )
                return
            pending = 0
        engine.jobs.complete(
            job_id,
            {
                **progress,
                "status": "ok",
                "effect_state": "applied",
                "phase": "completed_steps",
                "success_scope": "native_solver_steps_returned",
                "remaining_steps": 0,
            },
        )
    except Exception as error:
        engine.jobs.complete(
            job_id,
            {
                **progress,
                "status": "unknown_outcome" if pending else "error",
                "pending_chunk_steps": pending,
                "error": str(error),
                "effect_state": "unknown"
                if pending
                else "partial"
                if progress["completed_steps"]
                else "none",
            },
        )

"""Explicit multi-call draping jobs; raw Simulate calls are never silently split."""

from __future__ import annotations

import math

from .shared.simulation_limits import MAX_NATIVE_SIMULATION_STEPS


def submit_simulation(
    engine, executor, *, steps, chunk_steps=5, pid=None, timeout_per_chunk=120.0, create_job=None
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


def _run(engine, job_id, pid, started, timeout):
    from .shared.pump_protocol import process_start_time

    if not engine.jobs.start(job_id):
        return
    progress = dict(engine.jobs.get(job_id).result)
    pending = 0
    try:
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
            pending = min(
                progress["chunk_steps"], progress["requested_steps"] - progress["completed_steps"]
            )
            # A previous chunk's receipt must never be correlated with this uncertain chunk.
            progress.pop("native_result", None)
            result = engine.api_invoke(
                "utility_api",
                "Simulate",
                [pending],
                pid=pid,
                timeout=timeout,
                checkpoint=progress["completed_steps"] == 0,
            )
            progress["native_result"] = result
            if "viewport_refresh" in result:
                progress["viewport_refresh"] = result["viewport_refresh"]
            job = engine.jobs.get(job_id)
            job.request_id = result.get("request_id")
            job.result = dict(progress)
            engine.jobs.put(job)
            if result.get("status") != "ok" or result.get("result") is not True:
                effect = result.get("effect_state", "unknown")
                if effect == "none" and progress["completed_steps"]:
                    effect = "partial"  # Earlier confirmed chunks remain applied.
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
            progress["completed_steps"] += pending
            pending = 0
            job = engine.jobs.get(job_id)
            job.result = dict(progress)
            engine.jobs.put(job)
        engine.jobs.complete(job_id, {**progress, "status": "ok", "effect_state": "applied"})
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

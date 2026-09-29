"""Worker slice: durable claim, settlement, cancel semantics and the policy gate (LR09 shape)."""

import hashlib

from marvd_mcp.broker import JobStore
from marvd_mcp.broker.worker import JobWorker
from marvd_mcp.workorder.policy import load_installation_policy, record_owned_fixture


def granted_request(store, request: dict, *, ref: str = "cdwo-fixture") -> dict:
    """Give a mutation job the broker-owned grant the work order requires (D038)."""
    staging = store.root / "fixtures" / ref
    staging.mkdir(parents=True, exist_ok=True)
    fixture = staging / "fixture.zprj"
    fixture.write_bytes(b"fixture-payload")
    manifest = {
        "work_order_id": "MD-MCP-CDWO-20260922-r1",
        "owner": "cdwo",
        "canonical_path": str(fixture.resolve()),
        "sha256": hashlib.sha256(fixture.read_bytes()).hexdigest(),
        "staging_root": str(staging.resolve()),
        "generation": 1,
    }
    record_owned_fixture(store.root, ref, manifest)
    policy = load_installation_policy(store.root)
    return {
        **request,
        "execution_policy_id": policy["policy_id"],
        "owned_fixture_ref": ref,
        "output_path": str(staging / "edit_result.zprj"),
    }


def test_worker_runs_job_and_records_result(tmp_path):
    store = JobStore(tmp_path)
    calls = []
    worker = JobWorker(store, runner=lambda job: calls.append(job["job_id"]) or {"status": "ok"})
    job = store.submit("domain.read", {"workflows": ["scene_info"]})
    settled = worker.run_once()
    assert settled["job_id"] == job["job_id"] and settled["state"] == "completed"
    assert settled["result"] == {"status": "ok"} and calls == [job["job_id"]]
    kinds = [row["kind"] for row in store.events(job["job_id"])]
    assert kinds == ["submitted", "started", "state"]
    assert worker.run_once() is None


def test_cancel_before_start_never_calls_runner(tmp_path):
    store = JobStore(tmp_path)
    calls = []
    worker = JobWorker(store, runner=lambda job: calls.append(job) or {"status": "ok"})
    job = store.submit("domain.read", {"workflows": ["scene_info"]})
    store.cancel(job["job_id"])
    settled = worker.run_once()
    assert settled["state"] == "cancelled" and calls == []
    assert settled["result"] is None


def test_cancel_during_run_keeps_the_real_result(tmp_path):
    store = JobStore(tmp_path)

    def runner(job):
        store.cancel(job["job_id"])  # remote cancel arrives while native work runs
        return {"status": "ok", "observed": "native_finished"}

    job = store.submit("domain.read", {"workflows": ["scene_info"]})
    settled = JobWorker(store, runner=runner).run_once()
    assert settled["state"] == "completed"  # never reported as cancelled (LR09)
    assert settled["result"]["observed"] == "native_finished"
    detail = [row for row in store.events(job["job_id"]) if row["kind"] == "state"][-1]["detail"]
    assert detail["detail"]["cancel_requested_during_run"] is True


def test_two_workers_claim_each_job_exactly_once(tmp_path):
    first, second = JobStore(tmp_path), JobStore(tmp_path)
    seen = []
    workers = [
        JobWorker(first, runner=lambda job: seen.append(job["job_id"]) or {"status": "ok"}),
        JobWorker(second, runner=lambda job: seen.append(job["job_id"]) or {"status": "ok"}),
    ]
    jobs = [
        first.submit("domain.read", {"workflows": ["scene_info"]})["job_id"] for index in range(2)
    ]
    settled = [workers[0].run_once(), workers[1].run_once()]
    assert sorted(row["job_id"] for row in settled) == sorted(jobs)
    assert len(seen) == 2 and sorted(seen) == sorted(jobs)
    assert workers[0].run_once() is None


def test_runner_failure_is_recorded_without_dying(tmp_path):
    """An exception after the runner started is unknown until the journal proves the effect.

    (CD-041)
    """
    store = JobStore(tmp_path)

    def runner(job):
        raise RuntimeError("INSTANCE_BUSY: existing writer requires explicit release")

    job = store.submit("domain.read", {"workflows": ["scene_info"]})
    settled = JobWorker(store, runner=runner).run_once()
    assert settled["state"] == "unknown"
    assert settled["result"]["error"] == "RuntimeError"
    assert settled["result"]["classification"] == "exception_after_submission"
    assert settled["result"]["effect_state"] == "unknown"
    assert settled["result"]["reason_code"] == "RuntimeError"
    assert store.status(job["job_id"])["state"] == "unknown"


def test_a_result_cancelled_at_a_boundary_settles_as_cancelled(tmp_path):
    """Cancellation that reached the work is reported as cancelled, not as a quiet completion."""
    store = JobStore(tmp_path)
    job = store.submit("domain.read", {})
    settled = JobWorker(
        store,
        runner=lambda _job: {
            "status": "cancelled",
            "reason_code": "CANCEL_AT_BOUNDARY",
            "calls": 0,
        },
    ).run_once()
    assert settled["job_id"] == job["job_id"] and settled["state"] == "cancelled"
    assert settled["result"]["reason_code"] == "CANCEL_AT_BOUNDARY"


def test_default_runner_wires_the_domain_service(tmp_path, monkeypatch):
    """Production wiring: the worker builds the runtime and calls run_domain, not a stub."""
    from marvd_mcp import bootstrap, domain_services

    recorded = {}

    class Bridge:
        def job(self, context):
            recorded["job_context"] = context
            return self

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return None

    class Runtime:
        bridge = Bridge()

        def close(self):
            recorded["closed"] = True

    def fake_runtime(deployment, **kwargs):
        recorded["deployment"] = str(deployment)
        return Runtime()

    def fake_run_domain(context, domain, profile_id, payload, pid, *, cancel=lambda: False):
        recorded.update(
            domain=domain, profile_id=profile_id, payload=payload, pid=pid, context=context
        )
        # The reviewed domain record shape: a completion claim carries its own entry, verified
        # phase and effect, which is what the broker's mutation contract requires (M03 D-M03.5).
        return {
            "status": "ok",
            "domain": domain,
            "mutations": 1,
            "phase": "verified_targets",
            "effect_state": "applied",
        }

    monkeypatch.setattr(bootstrap, "create_v3_runtime", fake_runtime)
    monkeypatch.setattr(domain_services, "run_domain", fake_run_domain)
    store = JobStore(tmp_path)
    request = granted_request(
        store,
        {
            "deployment": str(tmp_path / "deployment.json"),
            "domain": "recipe",
            "profile_id": "outline_recipe",
            "payload": {"recipe": {}},
            "pid": 4242,
        },
    )
    store.submit("domain.recipe", request)
    settled = JobWorker(store).run_once()
    assert settled["state"] == "completed"
    assert recorded["domain"] == "recipe" and recorded["pid"] == 4242
    assert recorded["payload"] == {"recipe": {}} and recorded["closed"] is True


def test_mutation_without_a_grant_is_refused_after_claim(tmp_path):
    """D038: a request value never creates authority; the denial is recorded, not asked about."""
    store = JobStore(tmp_path)
    job = store.submit(
        "domain.plan", {"edits": [{"kind": "rename", "pattern_index": 0, "name": "X"}]}
    )
    settled = JobWorker(store, runner=lambda _job: {"status": "ok"}).run_once()
    assert settled["job_id"] == job["job_id"] and settled["state"] == "failed"
    assert settled["result"]["reason_code"] == "FIXTURE_REF_REQUIRED"
    assert settled["result"]["phase"] == "policy"


def test_deprecated_authority_flag_is_refused(tmp_path):
    store = JobStore(tmp_path)
    store.submit("domain.read", {"workflows": ["scene_info"], "allow_local_edits": True})
    settled = JobWorker(store, runner=lambda _job: {"status": "ok"}).run_once()
    assert settled["state"] == "failed"
    assert settled["result"]["reason_code"] == "DEPRECATED_AUTHORITY_FIELD"

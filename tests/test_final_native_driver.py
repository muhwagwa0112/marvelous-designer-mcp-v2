"""F02/F05 offline regressions. These tests never execute Marvelous Designer."""

import importlib.util
import json
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import test_final_native_evidence
from native_driver_support import DriverConfig, latest_attempt, reap_child, write_attempt

ROOT = Path(__file__).resolve().parents[1]

# Shared pytest fixture, registered in this module under the name its tests request.
native_record = test_final_native_evidence.record


def load_driver():
    spec = importlib.util.spec_from_file_location(
        "final_driver_under_test", ROOT / "scripts/run_native_host_cases.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_portable_import_and_plan_without_localappdata(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    driver = load_driver()
    repo = tmp_path / "다른 repo"
    assert (
        driver.main(
            [
                "build",
                "--repo",
                str(repo),
                "--output-root",
                str(tmp_path / "결과"),
                "--run-id",
                "portable",
                "--plan-only",
            ]
        )
        == 0
    )
    plan = json.loads(capsys.readouterr().out)
    assert plan["repo"] == str(repo.resolve())
    assert plan["native_executed_now"] is False
    assert driver.CONFIG.child_args()[:2] == ["--repo", str(repo.resolve())]


def test_attempts_preserve_failure_and_success(tmp_path):
    first = write_attempt(tmp_path, "run", "fixture", {"status": "completed"})
    original = first.read_bytes()
    second = write_attempt(tmp_path, "run", "fixture", {"status": "stopped"})
    assert first != second and first.read_bytes() == original
    assert latest_attempt(tmp_path, "run", "fixture") == second
    assert len(list((tmp_path / "stages/fixture").glob("*/receipt.json"))) == 2
    second.write_bytes(b"tamper")
    with pytest.raises(ValueError, match="HASH"):
        latest_attempt(tmp_path, "run", "fixture")


def test_fail_never_overrides_failure_with_pass_payload(tmp_path):
    driver = load_driver()
    driver.configure(DriverConfig(ROOT, tmp_path, "run"))
    passed = driver.write_receipt("case", {"status": "completed"})
    with pytest.raises(SystemExit):
        driver.fail("case", "FAILED", status="completed")
    assert json.loads(passed.read_text())["status"] == "completed"
    assert driver._stage("case")["status"] == "stopped"


def test_cleanup_real_owned_child_after_exception(tmp_path):
    child = subprocess.Popen(
        [
            sys.executable,
            "-u",
            "-c",
            "import sys,time; print('ready',flush=True); "
            "print('error-log',file=sys.stderr,flush=True); time.sleep(30)",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert child.stdout.readline().strip() == "ready"
    try:
        raise RuntimeError("queue failure")
    except RuntimeError:
        cleanup = reap_child(child, timeout=2)
    assert cleanup["reaped"] and "error-log" in cleanup["stderr"]


def test_timeout_kills_and_reaps_without_masking_error():
    calls = []

    class Child:
        pid = 123
        returncode = None

        def poll(self):
            return None

        def terminate(self):
            calls.append("terminate")

        def kill(self):
            calls.append("kill")

        def communicate(self, timeout):
            calls.append("communicate")
            if "kill" not in calls:
                raise subprocess.TimeoutExpired("publisher", timeout)
            self.returncode = -9
            return "stdout", "stderr"

    result = reap_child(Child(), timeout=0.01)
    assert calls == ["terminate", "communicate", "kill", "communicate"]
    assert result["reaped"] and result["cleanup_errors"] and result["stderr"] == "stderr"


@pytest.fixture
def recovery(tmp_path):
    from test_recovery_proof_v4 import BROKER, Harness

    harness = Harness(tmp_path)
    request = str(uuid.uuid4())
    harness.v4_command(request)
    launch = {
        "pid": harness.identity.pid,
        "creation_time": harness.identity.process_created_at,
        "md_exe_sha256": harness.identity.executable_identity,
    }
    publisher = {
        "pid": 45678,
        "reaped": True,
        "returncode": -1,
        "publisher_instance_id": BROKER,
        "job_id": harness.job_id,
    }
    return harness, request, launch, publisher


def release(h, launch, publisher, alive=False):
    from marvd_mcp.broker.recovery import release_settled_driver_orphan

    return release_settled_driver_orphan(
        coordinator=h.coordinator,
        ownership=h.ownership,
        identity=h.identity,
        launch=launch,
        publisher=publisher,
        paths=None,
        process_alive=lambda pid: alive,
    )


def test_v4_only_unsettled_refuses_release(recovery):
    h, request, launch, publisher = recovery
    from marvd_mcp.broker.recovery import RecoveryBlocked

    with pytest.raises(RecoveryBlocked, match="SCOPED_UNION_UNSETTLED"):
        release(h, launch, publisher)
    assert h.coordinator.inventory()["writers"]


@pytest.mark.parametrize("wrong", ["live", "generation", "exe", "broker", "job"])
def test_orphan_owner_scope_refusals(recovery, wrong):
    h, request, launch, publisher = recovery
    h.v4_receipt(request)
    from marvd_mcp.broker.recovery import RecoveryBlocked

    if wrong == "generation":
        launch["creation_time"] = "different"
    if wrong == "exe":
        launch["md_exe_sha256"] = "f" * 64
    if wrong == "broker":
        publisher["publisher_instance_id"] = str(uuid.uuid4())
    if wrong == "job":
        publisher["job_id"] = str(uuid.uuid4())
    with pytest.raises(RecoveryBlocked):
        release(h, launch, publisher, alive=wrong == "live")
    assert h.coordinator.inventory()["writers"]


def test_settled_exact_orphan_releases(recovery):
    h, request, launch, publisher = recovery
    h.v4_receipt(request)
    assert release(h, launch, publisher)["status"] == "released"
    assert not h.coordinator.inventory()["writers"]
    assert h.execution.receipt(request) is not None


@pytest.mark.parametrize(
    "function,capability,expected",
    [
        ("GetPatternPieceName", "rename", False),
        ("SetPatternPieceName", "rename", True),
        ("ExportZPrjW", "save", True),
        ("SetPatternPieceName", "save", False),
    ],
)
def test_projection_fault_selects_mutation_after_persistence(
    tmp_path, monkeypatch, function, capability, expected
):
    import native_driver_faults
    from native_driver_faults import install_projection_barrier

    from marvd_mcp.ipc_v4 import DispatcherClientV4

    answer = {"native_entry_state": "returned", "receipt_ref": {"receipt_hash": "a" * 64}}
    sequence = []
    monkeypatch.setattr(
        DispatcherClientV4, "observe", lambda self, rid: sequence.append("authenticated") or answer
    )
    monkeypatch.setattr(
        native_driver_faults.time,
        "sleep",
        lambda _: (_ for _ in ()).throw(InterruptedError("driver kills")),
    )
    command = {
        "job_id": "job",
        "broker_id": "broker",
        "raw_bytes": json.dumps(
            {
                "operation": {
                    "function": function,
                    "capability_id": "api."
                    + ("export_api." if function == "ExportZPrjW" else "pattern_api.")
                    + function,
                }
            }
        ).encode(),
    }
    client = SimpleNamespace(
        execution=SimpleNamespace(
            command=lambda _: command,
            receipt=lambda _: sequence.append("persisted") or {"receipt": True},
        )
    )
    path = tmp_path / "barrier.json"
    original = install_projection_barrier(
        job_id="job", capability=capability, barrier=path, broker_id="broker"
    )
    try:
        if expected:
            with pytest.raises(InterruptedError):
                DispatcherClientV4.observe(client, "request")
            assert sequence == ["authenticated", "persisted"]
            assert json.loads(path.read_text())["request_id"] == "request"
        else:
            assert DispatcherClientV4.observe(client, "request") == answer
            assert not path.exists()
    finally:
        DispatcherClientV4.observe = original


def test_entry_counter_uses_actual_entry_events(recovery, monkeypatch):
    h, request, _, _ = recovery
    driver = load_driver()
    monkeypatch.setattr(driver, "_state_database_path", lambda: h.database.path)
    # Concrete event journal, distinct from unchanged command count.
    with h.database.transaction() as db:
        db.execute(
            "INSERT INTO execution_events_v4(request_id,at,kind) VALUES(?,1,'entered')", (request,)
        )
    before = driver._entry_counts(h.job_id)
    with h.database.transaction() as db:
        db.execute(
            "INSERT INTO execution_events_v4(request_id,at,kind) VALUES(?,2,'entered')", (request,)
        )
    assert before[request] == 1 and driver._entry_counts(h.job_id)[request] == 2


def test_reopen_propagates_fabric_checkpoint(tmp_path, monkeypatch):
    driver = load_driver()
    checkpoint = {"catalog": "captured-native"}
    monkeypatch.setattr(driver, "_staging_root", lambda: tmp_path)
    monkeypatch.setattr(
        driver,
        "_stage",
        lambda name: (
            {
                "fixture": {
                    "fabric_checkpoint": checkpoint,
                    "readback": {"fabrics": [{"name": driver.FABRIC_NAMES[1], "index": 1}]},
                }
            }
            if name == "fixture"
            else {"fabric_assets": []}
        ),
    )
    monkeypatch.setattr(driver, "_mutation_request", lambda **fields: fields)

    def submit(kind, request):
        assert request["payload"]["fabric_checkpoint"] is checkpoint
        raise InterruptedError("stop before native submission")

    monkeypatch.setattr(driver, "_submit", submit)
    with pytest.raises(InterruptedError):
        driver.stage_readback()


def test_actual_stdio_sdk_initialize_list_call_disconnect(tmp_path, monkeypatch):
    """Real pipes and actual server in offline mode; no broker mutation/native claim."""
    import asyncio
    import os

    import mcp
    from native_driver_faults import stdio_calls

    parameters = mcp.StdioServerParameters

    def offline_parameters(**kwargs):
        # md_broker_submit is on the compat surface; the default core mode hides it offline.
        kwargs["args"] = [
            "-m",
            "marvd_mcp",
            "--offline",
            "--tool-mode",
            "compat",
            "--state-root",
            str(tmp_path),
        ]
        return parameters(**kwargs)

    monkeypatch.setattr(mcp, "StdioServerParameters", offline_parameters)
    transcript = asyncio.run(
        stdio_calls(
            python=sys.executable,
            deployment=tmp_path / "unused",
            environment=dict(os.environ),
            calls=[("md_status", {})],
        )
    )
    assert transcript["transport"] == "stdio" and transcript["connection_closed"] is True
    assert transcript["initialize"]["protocolVersion"]
    assert any(tool["name"] == "md_broker_submit" for tool in transcript["tools"]["tools"])
    assert len(transcript["results"]) == 1


def test_record_requires_sealed_context_and_does_not_guess_pass(tmp_path):
    driver = load_driver()
    driver.configure(DriverConfig(ROOT, tmp_path, "run"))
    result = driver.stage_record(SimpleNamespace(validation_context=None))
    assert result["status"] == "unqualified" and not result["native_run"]["cases"]
    assert driver._stage("record")["reason_code"] == "SEALED_VALIDATION_CONTEXT_REQUIRED"


def test_attempt_dependency_keeps_exact_previous_bytes(tmp_path):
    driver = load_driver()
    driver.configure(DriverConfig(ROOT, tmp_path, "run"))
    first = driver.write_receipt("prepare", {"status": "prepared", "candidate_id": "candidate"})
    driver._stage("prepare")
    second = driver.write_receipt("fixture", {"status": "stopped"})
    dependency = json.loads(second.read_text())["dependencies"][0]
    assert dependency["sha256"] == driver.sha256_file(first)
    assert dependency["candidate_id"] == "candidate" and dependency["run_id"] == "run"


def test_existing_candidate_registration_preserved(tmp_path):
    driver = load_driver()
    from marvd_mcp.shared.bootstrap import CANDIDATE_PROFILE_TITLE

    settings = tmp_path / "settings.json"
    data = json.dumps(
        {
            "plugins": [
                {"m_PlugInTitle": CANDIDATE_PROFILE_TITLE, "m_SourcePath": str(tmp_path / "old.py")}
            ]
        }
    ).encode()
    settings.write_bytes(data)
    result = driver._register_entry(
        bundle_root=tmp_path,
        wrapper_path=tmp_path / "new.py",
        settings_path=settings,
        anchor=tmp_path / "anchor",
        title=CANDIDATE_PROFILE_TITLE,
    )
    assert result["reason_code"] == "PLUGIN_TITLE_OCCUPIED"
    assert settings.read_bytes() == data and not (tmp_path / "anchor").exists()


def test_unknown_without_receipt_remains_blocked(recovery):
    h, request, _, _ = recovery
    from marvd_mcp.broker.recovery import RecoveryBlocked

    with h.database.transaction() as db:
        db.execute("UPDATE commands_v4 SET state='entering' WHERE request_id=?", (request,))
        db.execute("UPDATE permits_v4 SET state='entered' WHERE request_id=?", (request,))
    before = (
        h.execution.command(request),
        h.execution.permit(request),
        h.execution.receipt(request),
    )
    plan = h.plan()
    assert plan.classification == "effect_unresolved"
    with pytest.raises(RecoveryBlocked, match="EFFECT_UNRESOLVED"):
        h.apply(plan)
    assert (
        h.execution.command(request),
        h.execution.permit(request),
        h.execution.receipt(request),
    ) == before


def test_v2_producer_authenticates_original_native_bytes(native_record, tmp_path):
    from native_driver_evidence import produce_case

    from marvd_mcp.qualification.native_evidence import validate_native_run

    payload, context, source, _ = native_record
    root = source.parent
    row = next(r for r in payload["cases"] if r["case_id"] == "RW-052")
    refs = {r["role"]: root / r["path"] for r in row["evidence"]}
    output = tmp_path / "portable"
    produced = produce_case(
        case_id="RW-052",
        context=context,
        export_root=output,
        command_paths=[refs["command"]],
        receipt_paths=[refs["native_receipt"]],
        observations={
            role: path for role, path in refs.items() if role not in {"command", "native_receipt"}
        },
    )
    assert produced["passed"] is True
    for role in ("command", "native_receipt"):
        exported = next(r for r in produced["evidence"] if r["role"] == role)
        assert Path(exported["path"]).suffix == ".json"
        assert (output / exported["path"]).read_bytes() == refs[role].read_bytes()
    payload["cases"] = [produced]
    from native_driver_evidence import finalize_case_context

    context = finalize_case_context(context, payload["cases"])
    assert validate_native_run(payload, export_root=output, context=context).integrity_verified


def test_record_auto_produces_v2_from_measured_stages(native_record, tmp_path, monkeypatch):
    import marvd_mcp.ipc_v4
    from marvd_mcp.qualification.native_evidence import validate_native_run

    payload, context, source, _ = native_record
    row = next(r for r in payload["cases"] if r["case_id"] == "RW-051")
    refs = {r["role"]: source.parent / r["path"] for r in row["evidence"]}
    axes = json.loads(refs["launch"].read_bytes())
    observation = json.loads(refs["client_observation"].read_bytes())
    driver = load_driver()
    driver.configure(DriverConfig(ROOT, tmp_path / "auto", context.run_id))
    stages = {
        "preflight": {"instances": []},
        "launch": {**axes, "md_exe_sha256": axes["exe_sha256"], "observed_instances": []},
        "bootstrap": {
            "process": {
                "pid": axes["pid"],
                "process_created_at": axes["creation_time"],
                "executable_identity": axes["exe_sha256"],
            }
        },
        "rw-051-disconnect": {
            "run_id": context.run_id,
            "job_id": "measured-job",
            "client_observation": observation,
            "artifact": {},
        },
    }
    monkeypatch.setattr(driver, "_stage_or_none", lambda name: stages.get(name, {}))
    monkeypatch.setattr(
        driver, "_install", lambda: {"state_root": str(tmp_path), "authority_root": str(tmp_path)}
    )
    monkeypatch.setattr(
        driver, "_v4_rows", lambda job: {"receipt_request_ids": [observation["request_id"]]}
    )
    paths = SimpleNamespace(
        file=lambda area, rid: refs["command" if area == "commands" else "native_receipt"]
    )
    monkeypatch.setattr(marvd_mcp.ipc_v4, "CommandPaths", lambda *args: paths)
    result = driver.stage_record(SimpleNamespace(case_records=None), context=context)
    assert result["status"] == "recorded"
    assert [r["case_id"] for r in result["native_run"]["cases"]] == ["RW-051"]
    assert len(result["native_run"]["unqualified_cases"]) == 4
    from native_driver_evidence import finalize_case_context

    captured = finalize_case_context(context, result["native_run"]["cases"])
    assert validate_native_run(
        Path(result["native_run_path"]), export_root=driver.NATIVE_ROOT, context=captured
    ).integrity_verified


def test_save_fault_ignores_other_artifact():
    from native_driver_faults import mutation_matches

    operation = {
        "capability_id": "workflow.save_project",
        "function": None,
        "kwargs": {"path": "owned-checkpoint.zprj"},
    }
    assert not mutation_matches(operation, "save", "final-copy.zprj")
    operation["kwargs"]["path"] = "final-copy.zprj"
    assert mutation_matches(operation, "save", "final-copy.zprj")


@pytest.fixture
def snapshot_pair(tmp_path):
    import hashlib

    repo, snapshot = tmp_path / "repo", tmp_path / "snapshot"
    files = {
        name: "content"
        for name in (
            "pyproject.toml",
            "uv.lock",
            "README.md",
            "LICENSE",
            ".gitignore",
            "src/pkg.py",
            "scripts/run.py",
            "tests/test_x.py",
            "docs/authority.json",
        )
    }
    inventory = {}
    for name, data in files.items():
        for root in (repo, snapshot):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(data, encoding="utf-8")
        inventory[name] = hashlib.sha256(data.encode()).hexdigest()
    (snapshot / "input-inventory.json").write_text(json.dumps(inventory), encoding="utf-8")
    import subprocess

    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "snapshot-source",
        ],
        check=True,
        capture_output=True,
    )
    return repo, snapshot


@pytest.mark.parametrize("changed", ["scripts/run.py", "tests/test_x.py", "docs/authority.json"])
def test_tooling_and_documents_may_move_on_while_the_candidate_is_prepared(snapshot_pair, changed):
    """9eb2ccc: only the product runtime pins a sealed candidate; the delta stays recorded."""
    from native_driver_support import snapshot_matches

    repo, snapshot = snapshot_pair
    assert snapshot_matches(snapshot, repo)
    (repo / changed).write_text("changed", encoding="utf-8")
    assert snapshot_matches(snapshot, repo)


@pytest.mark.parametrize(
    "change", ["repo_runtime", "snapshot_runtime", "snapshot_tooling", "runtime_added"]
)
def test_snapshot_refuses_runtime_or_copied_byte_changes(snapshot_pair, change):
    from native_driver_support import snapshot_matches

    repo, snapshot = snapshot_pair
    target = {
        "repo_runtime": repo / "src/pkg.py",
        "snapshot_runtime": snapshot / "src/pkg.py",
        "snapshot_tooling": snapshot / "scripts/run.py",
        "runtime_added": repo / "src/new.py",
    }[change]
    target.write_text("changed", encoding="utf-8")
    if change == "runtime_added":
        import subprocess

        subprocess.run(
            ["git", "-C", str(repo), "add", "src/new.py"], check=True, capture_output=True
        )
    assert not snapshot_matches(snapshot, repo)


def test_driver_build_reuses_explicit_result_and_external_environment(
    snapshot_pair, tmp_path, monkeypatch
):
    import hashlib

    repo, snapshot = snapshot_pair
    driver = load_driver()
    wheel = snapshot / "candidate.whl"
    wheel.write_bytes(b"test-only-wheel-identity")
    build_result = snapshot / "build-result.json"
    build_result.write_text(
        json.dumps(
            {
                "snapshot": str(snapshot),
                "python": sys.executable,
                "wheel": str(wheel),
                "wheel_sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
            }
        )
    )
    driver.configure(DriverConfig(repo, repo / "artifacts", "run", build_result=build_result))
    assert not driver.CANDIDATE_ENVIRONMENT_ROOT.is_relative_to(repo)
    original_run = driver.subprocess.run

    def no_build(command, *args, **kwargs):
        if command[0] != "git":
            pytest.fail("must not build/install or run a candidate")
        return original_run(command, *args, **kwargs)

    monkeypatch.setattr(driver.subprocess, "run", no_build)
    result = driver.stage_build(force=False, label="unused")
    assert result["rebuild_performed"] is False and result["snapshot"] == str(snapshot)
    assert driver._candidate_snapshot() == snapshot


def test_install_protected_slot_stops_before_build(tmp_path, monkeypatch):
    from marvd_mcp import config
    from marvd_mcp.shared.bootstrap import FINAL_CANDIDATE_PROFILE_TITLE

    driver = load_driver()
    driver.configure(DriverConfig(ROOT, tmp_path, "run"))
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"plugins": [{"m_PlugInTitle": FINAL_CANDIDATE_PROFILE_TITLE}]}))
    monkeypatch.setattr(config, "PUBLIC_PLUGIN_SETTINGS", settings)
    monkeypatch.setattr(driver, "stage_build", lambda **k: pytest.fail("private build forbidden"))
    with pytest.raises(SystemExit):
        driver.stage_install(previous=None, runtime_manifest=tmp_path / "unused")
    receipt = driver._stage("install")
    assert receipt["reason_code"] == "NOT_RUN_PROTECTED_STATE"
    assert receipt["private_deployment_created"] is False


def test_fixture_producer_uses_real_sequence_and_reindexed_fabrics(tmp_path):
    import hashlib

    from native_driver_evidence import fixture_observations

    entries = []
    for name in ("a", "b", "unused"):
        path = tmp_path / (name + ".zfab")
        path.write_bytes(name.encode())
        entries.append(
            {
                "name": name,
                "path": str(path),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
        )
    raw = {
        "patterns": [
            {
                "name": "renamed",
                "fabric_index": 7,
                "dimensions": {"width_mm": 100, "height_mm": 150},
            }
        ],
        "fabrics": [{"name": "b", "index": 7}],
    }
    fixture = {
        "path": str(tmp_path / "owned.zprj"),
        "raw_reopen_observation": raw,
        "restored_reopen_observation": {
            "fabrics": [{"name": name, "index": n} for n, name in enumerate(("a", "b", "unused"))]
        },
        "fabric_checkpoint": {"entries": entries},
        "raw_receipt_ids": ["raw1", "raw2"],
        "supplement_receipt_ids": ["supplement"],
        "observation_order": ["raw", "supplement"],
        "sha256": "a" * 64,
        "sha256_after_reopen": "a" * 64,
    }
    stage = {
        "settled": {"row": {"result": {"fixture": fixture}}},
        "request": {"payload": {"expect": {"patterns": [{"name": "renamed", "fabric_name": "b"}]}}},
    }
    result, assets = fixture_observations(
        stage,
        [
            {"request_id": rid, "native_entry_sequence": seq}
            for rid, seq in (("raw1", 30), ("raw2", 33), ("supplement", 41))
        ],
    )
    assert result["raw_observation_sequence"] == 33 and result["first_supplement_sequence"] == 41
    assert result["expected_patterns"][0]["fabric_index"] == 7
    assert len({f["sha256"] for f in result["restored_reopen_observation"]["fabrics"]}) == 3


def test_sealed_runtime_rejects_different_installation(tmp_path, monkeypatch):
    import hashlib

    from native_driver_support import sealed_runtime_identity

    from marvd_mcp.qualification import source_identity

    root = tmp_path / "seal"
    root.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "source.py").write_bytes(b"source")
    files = [{"path": "source.py", "size": 6, "sha256": hashlib.sha256(b"source").hexdigest()}]
    source = {
        "files": files,
        "content_sha256": source_identity.content_digest(files),
        "source_commit": "a" * 40,
    }
    monkeypatch.setattr(source_identity, "source_manifest", lambda _: source)
    (root / "SOURCE_MANIFEST.json").write_text(json.dumps(source))
    (root / "EXECUTION_INPUT_MANIFEST.json").write_text(json.dumps(source))
    # Non-runtime sealed inputs are verified against the build snapshot the candidate came from.
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "source.py").write_bytes(b"source")
    (root / "CANDIDATE_BUILD.json").write_text(json.dumps({"snapshot": str(snapshot)}))
    record = {
        "schema_version": 1,
        "source_commit": source["source_commit"],
        "source_content_manifest_sha256": source["content_sha256"],
        "execution_inputs_sha256": source["content_sha256"],
        "lockfile_sha256": "b" * 64,
        "runtime_fingerprint": "observed",
        "import_observation": {"installed": True},
    }
    for name in ("wheel", "bundle", "deployment"):
        (root / name).write_bytes(name.encode())
        record[name] = {
            "path": name,
            "size": len(name),
            "sha256": hashlib.sha256(name.encode()).hexdigest(),
        }
    record["candidate_id"] = source_identity.content_digest(record)
    manifest = root / "RUNTIME_MANIFEST.json"
    manifest.write_text(json.dumps(record))
    assert (
        sealed_runtime_identity(manifest, repo=repo, deployment=root / "deployment")["candidate_id"]
        == record["candidate_id"]
    )
    with pytest.raises(ValueError, match="DIFFERENT_INSTALLATION"):
        sealed_runtime_identity(manifest, repo=repo, deployment=tmp_path / "another-install")


def test_private_installation_is_outside_native_artifacts(tmp_path):
    driver = load_driver()
    driver.configure(DriverConfig(ROOT, tmp_path, "run"))
    assert not driver.DEPLOYMENT_DESTINATION.is_relative_to(driver.NATIVE_ROOT)
    assert tmp_path / "private/run" == driver.DEPLOYMENT_DESTINATION


def test_producer_passes_trusted_expectations(native_record, tmp_path):
    from native_driver_evidence import produce_case

    from marvd_mcp.qualification.native_evidence import validate_native_run

    payload, context, source, _ = native_record
    row = next(r for r in payload['cases'] if r['case_id'] == 'RW-049')
    receipts = [r for r in row['evidence'] if r['role'] == 'native_receipt']
    observations = {
        r['role']: source.parent / r['path']
        for r in row['evidence']
        if r['role'] not in {'command', 'native_receipt', 'asset'}
    }
    produced = produce_case(
        case_id='RW-049',
        context=context,
        export_root=tmp_path / 'export',
        command_paths=[source.parent / r['command_path'] for r in receipts],
        receipt_paths=[source.parent / r['path'] for r in receipts],
        observations=observations,
        asset_paths=[source.parent / r['path'] for r in row['evidence'] if r['role'] == 'asset'],
        artifact_roots=[source.parent],
    )
    payload['cases'] = [produced]
    from native_driver_evidence import finalize_case_context

    context = finalize_case_context(context, payload['cases'])
    assert validate_native_run(payload, export_root=tmp_path / 'export', context=context)


@pytest.fixture
def measured_fixture(native_record, tmp_path):
    import copy
    import hashlib
    from dataclasses import replace

    from marvd_mcp.shared.codec import NativeCodec
    from marvd_mcp.shared.command_v4 import make_receipt_v4, parse_command
    from marvd_mcp.shared.protocol import signed

    payload, original, source, _ = native_record
    context = replace(original, command_sha256_by_case={}, case_expectations={})
    row = next(r for r in payload['cases'] if r['case_id'] == 'RW-049')
    commands = {}
    receipts = {}
    sequence = {}
    for ref in row['evidence']:
        if ref['role'] != 'native_receipt':
            continue
        cmd = json.loads((source.parent / ref['command_path']).read_bytes())
        receipt = json.loads((source.parent / ref['path']).read_bytes())
        rid = cmd['request_id']
        commands[rid] = cmd
        receipts[rid] = receipt
        sequence[rid] = 1 + len(sequence)
    base = next(iter(commands.values()))
    base_receipt = next(iter(receipts.values()))

    def extra(workflow, value, seq, operation=None):
        cmd = copy.deepcopy(base)
        rid = str(uuid.uuid4())
        cmd['request_id'] = rid
        cmd['fence']['request_id'] = rid
        cmd['fence']['permit_id'] = str(uuid.uuid4())
        cmd['operation'] = operation or dict(
            kind='workflow',
            capability_id='workflow.' + workflow,
            module=None,
            function=None,
            workflow=workflow,
            args=[],
            kwargs={},
        )
        cmd = signed(cmd, context.secret)
        parsed = parse_command(
            cmd,
            context.secret,
            instance=context.instance,
            authority_root=context.authority_root,
            authorize_entry=False,
        )
        result = copy.deepcopy(base_receipt['operation_result'])
        result.update(request_id=rid, result=NativeCodec().encode(value))
        receipt = make_receipt_v4(
            parsed,
            result,
            secret=context.secret,
            native_entry_state='returned',
            physical_instance_key=context.instance.key,
            plugin_nonce=context.instance.plugin_session_nonce,
            document_id='doc',
        )
        commands[rid] = cmd
        receipts[rid] = receipt
        sequence[rid] = seq
        return rid

    pattern_rows = [
        dict(index=i, name=name, fabric_index=i) for i, name in enumerate(('renamed', 'back'))
    ]
    fabric_rows = [dict(index=i, name='fabric' + str(i)) for i in range(3)]
    extra('list_patterns', pattern_rows, 10)
    extra('list_fabrics', fabric_rows, 11)
    raw_ids = []
    for index in (0, 1):
        inp = next(
            rid
            for rid, c in commands.items()
            if c['operation']['function'] == 'GetPatternInputInformation'
            and c['operation']['args'] == [index]
        )
        line = next(
            rid
            for rid, c in commands.items()
            if c['operation']['function'] == 'GetPatternLineInfo'
            and c['operation']['args'] == [index]
        )
        sequence[inp] = 20 + index * 10
        sequence[line] = 21 + index * 10
        confirm = extra(
            None,
            NativeCodec().decode(receipts[inp]['operation_result']['result']),
            22 + index * 10,
            copy.deepcopy(commands[inp]['operation']),
        )
        raw_ids.extend([inp, line, confirm])
    supplement = extra(
        None,
        2,
        40,
        dict(
            kind='api',
            capability_id='api.fabric_api.AddFabric',
            module='fabric_api',
            function='AddFabric',
            workflow=None,
            args=['fabric2.zfab'],
            kwargs={},
        ),
    )
    extra('list_fabrics', fabric_rows, 50)

    def reference(name, value, raw=False):
        path = tmp_path / name
        data = value if raw else json.dumps(value).encode()
        path.write_bytes(data)
        return dict(path=str(path), sha256=hashlib.sha256(data).hexdigest())

    profile = dict(
        native_unit='mm',
        patterns=[
            dict(name='front', fabric_index=0, width_mm=100, height_mm=150),
            dict(name='back', fabric_index=1, width_mm=100, height_mm=150),
        ],
        fabrics=fabric_rows,
    )
    entries = [
        dict(name='fabric' + str(i), **reference('fabric' + str(i) + '.zfab', bytes([i]), True))
        for i in range(3)
    ]
    original_ref = reference('original-owned.zprj', b'original project', True)
    source_ref = reference('owned.zprj', b'edited copy', True)
    journey_artifact = dict(
        path=source_ref['path'],
        sha256=source_ref['sha256'],
        source=original_ref['path'],
        source_sha256_before=original_ref['sha256'],
        source_sha256_after=original_ref['sha256'],
    )
    inputs = dict(
        run_id=context.run_id,
        candidate_id=context.candidate_id,
        fixture_profile=reference('sealed-profile.json', profile),
        approved_edit_request=reference(
            'approved-request.json',
            dict(edits=[dict(kind='rename', pattern_name='front', name='renamed')]),
        ),
        original_source=original_ref,
        reopen_artifact=source_ref,
        journey_artifact=reference('journey-artifact.json', journey_artifact),
        fabric_checkpoint=reference('sealed-checkpoint.json', dict(entries=entries)),
        unit_binding=reference('sealed-unit.json', dict(unit='mm', meters_per_native_unit=0.001)),
    )
    fixture = dict(
        path=source_ref['path'],
        sha256=source_ref['sha256'],
        sha256_after_reopen=source_ref['sha256'],
        raw_reopen_observation=dict(
            patterns=[
                dict(**p, dimensions=dict(width_mm=100.0, height_mm=150.0)) for p in pattern_rows
            ],
            fabrics=fabric_rows,
        ),
        restored_reopen_observation=dict(fabrics=fabric_rows),
        fabric_checkpoint=dict(entries=entries),
        raw_receipt_ids=raw_ids,
        supplement_receipt_ids=[supplement],
        observation_order=['raw', 'supplement'],
    )
    axes = dict(
        pid=context.instance.pid,
        creation_time=context.instance.process_created_at,
        exe_sha256=context.instance.executable_identity,
        candidate_id=context.candidate_id,
    )
    stages = {
        'rw-049-journey': {'artifact': journey_artifact},
        'preflight': {'instances': []},
        'launch': dict(**axes, md_exe_sha256=axes['exe_sha256'], observed_instances=[]),
        'bootstrap': {'process': context.instance.to_dict()},
        'rw-049-readback': dict(
            run_id=context.run_id,
            job_id='job',
            request={
                'payload': {
                    'expect': {
                        'patterns': [
                            dict(name=p['name'], fabric_name='fabric' + str(i))
                            for i, p in enumerate(pattern_rows)
                        ]
                    }
                }
            },
            settled={'row': {'result': {'fixture': fixture}}},
        ),
    }
    queue = tmp_path / 'queue'
    queue.mkdir()
    for rid in commands:
        (queue / (rid + '-command.json')).write_text(json.dumps(commands[rid]))
        (queue / (rid + '-receipt.json')).write_text(json.dumps(receipts[rid]))
    paths = SimpleNamespace(
        file=lambda area, rid: (
            queue / (rid + ('-command.json' if area == 'commands' else '-receipt.json'))
        )
    )
    rows = dict(
        receipt_request_ids=list(receipts),
        commands=[dict(request_id=rid, native_entry_sequence=seq) for rid, seq in sequence.items()],
    )
    return payload, context, stages, paths, rows, inputs


def test_producer_measured_fixture_builds_selectors_from_sealed_inputs(measured_fixture, tmp_path):
    from native_driver_evidence import measured_cases

    from marvd_mcp.qualification.native_evidence import validate_native_run

    payload, context, stages, paths, rows, inputs = measured_fixture
    cases, unqualified, bound = measured_cases(
        context=context,
        export_root=tmp_path / 'out',
        stages=stages,
        queue_paths=paths,
        job_rows=lambda _: rows,
        artifact_roots=[tmp_path],
        expectation_inputs={'RW-049': inputs},
    )
    assert [r['case_id'] for r in cases] == ['RW-049'], unqualified
    assert cases[0]['passed'] is True
    assert bound.case_expectations['RW-049']['expected_patterns'][0]['name'] == 'renamed'
    payload['cases'] = cases
    assert validate_native_run(payload, export_root=tmp_path / 'out', context=bound)


@pytest.mark.parametrize(
    'fault',
    [
        'missing_seal',
        'changed_seal',
        'unsigned_expected',
        'missing_signed_read',
        'early_supplement',
    ],
)
def test_producer_unqualified_on_incomplete_or_forged_fixture(measured_fixture, tmp_path, fault):
    from native_driver_evidence import measured_cases

    payload, context, stages, paths, rows, inputs = measured_fixture
    if fault == 'missing_seal':
        inputs = None
    if fault == 'changed_seal':
        Path(inputs['fixture_profile']['path']).write_text('{}')
    if fault == 'unsigned_expected':
        stages['rw-049-readback']['request']['payload']['expect']['patterns'][0]['name'] = 'forged'
    if fault == 'missing_signed_read':
        rows['commands'] = [r for r in rows['commands'] if r['native_entry_sequence'] != 10]
    if fault == 'early_supplement':
        for r in rows['commands']:
            if r['native_entry_sequence'] == 40:
                r['native_entry_sequence'] = 15
    cases, unqualified, _ = measured_cases(
        context=context,
        export_root=tmp_path / 'out',
        stages=stages,
        queue_paths=paths,
        job_rows=lambda _: rows,
        artifact_roots=[tmp_path],
        expectation_inputs={'RW-049': inputs},
    )
    assert not cases
    assert any(r['case_id'] == 'RW-049' and r['status'] == 'unqualified' for r in unqualified)


@pytest.fixture
def restore_producer_input(native_record, tmp_path):
    import copy
    import hashlib
    from dataclasses import replace

    from marvd_mcp.scene import collect_snapshot
    from marvd_mcp.shared.codec import NativeCodec
    from marvd_mcp.shared.command_v4 import make_receipt_v4, parse_command
    from marvd_mcp.shared.protocol import signed

    payload, base_context, source, _ = native_record
    context = replace(base_context, case_expectations={}, command_sha256_by_case={})
    first = payload['cases'][0]
    cmdref = next(r for r in first['evidence'] if r['role'] == 'command')
    base = json.loads((source.parent / cmdref['path']).read_bytes())
    rc = json.loads(
        (
            source.parent
            / next(r for r in first['evidence'] if r['role'] == 'native_receipt')['path']
        ).read_bytes()
    )
    doc = str(uuid.uuid4())
    pattern_uuid = str(uuid.uuid4())
    before_patterns = [
        dict(index=0, name='front', fabric_index=0, information={'uuid': pattern_uuid, 'id': 0})
    ]
    before_fabrics = [dict(index=0, name='cotton')]
    after_patterns = [
        dict(index=2, name='front', fabric_index=7, information={'uuid': pattern_uuid, 'id': 2})
    ]
    after_fabrics = [dict(index=7, name='cotton')]

    def snapshot(patterns, fabrics):
        value = collect_snapshot(
            document_id=doc,
            instance=context.instance.to_dict(),
            runtime_fingerprint=context.runtime_fingerprint,
            read=lambda kind: patterns if kind == 'list_patterns' else fabrics,
            observed_at='observed',
            source=object(),
        ).value
        value['document_observation'] = dict(
            original_path='before.zprj',
            active_path='restored.zprj',
            dirty=None,
            dirty_observed=False,
            document_id=doc,
            document_generation=99,
            artifact_id='host-generated',
            identity_limitation=(
                'managed session identity; same-path native reopen has no observed generation API'
            ),
            manual_reopen_detected=False,
            guard_scope='path+dirty-unobserved',
        )
        return value

    before = snapshot(before_patterns, before_fabrics)
    after = snapshot(after_patterns, after_fabrics)
    queue = tmp_path / 'restore-queue'
    queue.mkdir()
    rows = []
    for seq, (workflow, value) in enumerate(
        (
            ('scene_info', {'project_path': 'restored.zprj'}),
            ('list_patterns', after_patterns),
            ('list_fabrics', after_fabrics),
        ),
        1,
    ):
        cmd = copy.deepcopy(base)
        rid = str(uuid.uuid4())
        cmd.update(request_id=rid, document_id=doc)
        cmd['fence']['request_id'] = rid
        cmd['fence']['permit_id'] = str(uuid.uuid4())
        cmd['operation'] = dict(
            kind='workflow',
            capability_id='workflow.' + workflow,
            workflow=workflow,
            module=None,
            function=None,
            args=[],
            kwargs={},
        )
        cmd = signed(cmd, context.secret)
        parsed = parse_command(
            cmd,
            context.secret,
            instance=context.instance,
            authority_root=context.authority_root,
            authorize_entry=False,
        )
        result = copy.deepcopy(rc['operation_result'])
        result.update(
            request_id=rid,
            result=NativeCodec().encode(value),
            postcondition_state='not_applicable',
            effect_state='none',
        )
        receipt = make_receipt_v4(
            parsed,
            result,
            secret=context.secret,
            native_entry_state='returned',
            physical_instance_key=context.instance.key,
            plugin_nonce=context.instance.plugin_session_nonce,
            document_id=doc,
        )
        (queue / (rid + '-command.json')).write_text(json.dumps(cmd))
        (queue / (rid + '-receipt.json')).write_text(json.dumps(receipt))
        rows.append(dict(request_id=rid, native_entry_sequence=seq))

    def ref(name, value, raw=False):
        data = value if raw else json.dumps(value).encode()
        path = tmp_path / name
        path.write_bytes(data)
        return dict(path=str(path), sha256=hashlib.sha256(data).hexdigest())

    project = ref('restore-owned.zprj', b'owned source', True)
    inputs = dict(
        run_id=context.run_id,
        candidate_id=context.candidate_id,
        source=project,
        checkpoint=ref('verified-plan.json', dict(plan_id='plan', snapshot=before)),
        restore_map=ref('restore-map.json', {'0': 7}),
    )
    axes = dict(
        pid=context.instance.pid,
        creation_time=context.instance.process_created_at,
        md_exe_sha256=context.instance.executable_identity,
        candidate_id=context.candidate_id,
        observed_instances=[],
    )
    stage = dict(
        run_id=context.run_id,
        job_id='job',
        plan_id='plan',
        source_path=project['path'],
        settled={'row': {'result': {'restore_observed_after': after}}},
        readback_observation=dict(
            source_sha256_before=project['sha256'],
            source_sha256_after=project['sha256'],
            restore_phase='verified',
        ),
    )
    stages = {
        'preflight': {'instances': []},
        'launch': axes,
        'bootstrap': {'process': context.instance.to_dict()},
        'rw-050-restore': stage,
    }
    paths = SimpleNamespace(
        file=lambda area, rid: (
            queue / (rid + ('-command.json' if area == 'commands' else '-receipt.json'))
        )
    )
    return (
        payload,
        context,
        stages,
        paths,
        dict(commands=rows, receipt_request_ids=[r['request_id'] for r in rows]),
        inputs,
    )


def test_producer_rw050_full_signed_snapshot_positive(restore_producer_input, tmp_path):
    from native_driver_evidence import measured_cases

    from marvd_mcp.qualification.native_evidence import validate_native_run

    payload, context, stages, paths, rows, inputs = restore_producer_input
    cases, unqualified, bound = measured_cases(
        context=context,
        export_root=tmp_path / 'restore-out',
        stages=stages,
        queue_paths=paths,
        job_rows=lambda _: rows,
        artifact_roots=[tmp_path],
        expectation_inputs={'RW-050': inputs},
    )
    assert [r['case_id'] for r in cases] == ['RW-050'], unqualified
    assert cases[0]['passed'] is True
    payload['cases'] = cases
    assert validate_native_run(payload, export_root=tmp_path / 'restore-out', context=bound)
    assert 'snapshot' in bound.case_expectations['RW-050']['reads']['scene_after']


@pytest.mark.parametrize(
    'fault',
    [
        'unsigned_row',
        'unsigned_identity',
        'unsigned_path',
        'missing_scene',
        'checkpoint_runtime',
        'missing_full_snapshot',
    ],
)
def test_producer_rw050_signed_snapshot_refusals(restore_producer_input, tmp_path, fault):
    from native_driver_evidence import measured_cases

    payload, context, stages, paths, rows, inputs = restore_producer_input
    after = stages['rw-050-restore']['settled']['row']['result']['restore_observed_after']
    if fault == 'unsigned_row':
        after['patterns'][0]['name'] = 'forged'
    if fault == 'unsigned_identity':
        after['instance']['pid'] += 1
    if fault == 'unsigned_path':
        after['document_observation']['active_path'] = 'foreign.zprj'
    if fault == 'missing_scene':
        rows['commands'] = rows['commands'][1:]
    if fault == 'checkpoint_runtime':
        import hashlib

        p = Path(inputs['checkpoint']['path'])
        obj = json.loads(p.read_text())
        obj['snapshot']['runtime_fingerprint'] = 'foreign'
        p.write_text(json.dumps(obj))
        inputs['checkpoint']['sha256'] = hashlib.sha256(p.read_bytes()).hexdigest()
    if fault == 'missing_full_snapshot':
        del stages['rw-050-restore']['settled']['row']['result']['restore_observed_after']
    cases, unqualified, _ = measured_cases(
        context=context,
        export_root=tmp_path / 'restore-out',
        stages=stages,
        queue_paths=paths,
        job_rows=lambda _: rows,
        artifact_roots=[tmp_path],
        expectation_inputs={'RW-050': inputs},
    )
    assert not cases
    assert any(r['case_id'] == 'RW-050' for r in unqualified)


@pytest.mark.parametrize(
    'fault', ['original_changed', 'original_observation_changed', 'edit_changed']
)
def test_producer_distinct_original_and_edit_anchors(measured_fixture, tmp_path, fault):
    from native_driver_evidence import measured_cases

    payload, context, stages, paths, rows, inputs = measured_fixture
    if fault == 'original_changed':
        Path(inputs['original_source']['path']).write_bytes(b'modified original')
    if fault == 'original_observation_changed':
        stages['rw-049-journey']['artifact']['source_sha256_after'] = '0' * 64
    if fault == 'edit_changed':
        stages['rw-049-readback']['settled']['row']['result']['fixture']['sha256_after_reopen'] = (
            '0' * 64
        )
    cases, unqualified, _ = measured_cases(
        context=context,
        export_root=tmp_path / 'anchors-out',
        stages=stages,
        queue_paths=paths,
        job_rows=lambda _: rows,
        artifact_roots=[tmp_path],
        expectation_inputs={'RW-049': inputs},
    )
    assert not cases or cases[0]['passed'] is False


def test_producer_automatic_anchor_builder_uses_runtime_unit(
    measured_fixture, tmp_path, monkeypatch
):
    import hashlib
    from dataclasses import replace

    from native_driver_evidence import build_expectation_inputs

    import marvd_mcp.geometry_probe as probe
    from marvd_mcp.contracts import runtime_fingerprint

    _, context, stages, _, _, inputs = measured_fixture

    def ref(name, obj):
        p = tmp_path / name
        raw = json.dumps(obj).encode()
        p.write_bytes(raw)
        return {'path': str(p), 'sha256': hashlib.sha256(raw).hexdigest()}

    runtime = {
        'md_build': 'test',
        'python_abi': 'test',
        'plugin_hash': 'test',
        'modules': {},
        'option_types': [],
    }
    context = replace(context, runtime_fingerprint=runtime_fingerprint(runtime))
    calls = []

    def observed(r, i):
        calls.append((r, i))
        return {'unit': 'mm', 'meters_per_native_unit': 0.001, 'evidence_id': 'test-only-observer'}

    monkeypatch.setattr(probe, 'observed_pattern_unit', observed)
    fixture = {
        'run_id': context.run_id,
        'fixture': {
            'artifact': inputs['original_source'],
            'fabric_checkpoint': json.loads(Path(inputs['fabric_checkpoint']['path']).read_bytes()),
        },
    }
    journey = {
        'run_id': context.run_id,
        'request': json.loads(Path(inputs['approved_edit_request']['path']).read_bytes()),
        'artifact': stages['rw-049-journey']['artifact'],
    }
    result = build_expectation_inputs(
        context=context,
        stage_refs={
            'fixture': ref('fixture-stage.json', fixture),
            'rw-049-journey': ref('journey-stage.json', journey),
        },
        domain_profiles_ref=ref(
            'domains.json',
            {
                'qualification': {
                    'candidate': json.loads(Path(inputs['fixture_profile']['path']).read_bytes())
                }
            },
        ),
        runtime_manifest_ref=ref('runtime.json', runtime),
        export_root=tmp_path / 'units',
    )
    bound = result['RW-049']
    assert bound['original_source']['sha256'] != bound['reopen_artifact']['sha256']
    assert bound['approved_edit_request']['pointer'] == '/request'
    assert len(calls) == 1 and calls[0][1] == context.instance
    assert (
        hashlib.sha256(Path(bound['unit_binding']['path']).read_bytes()).hexdigest()
        == bound['unit_binding']['sha256']
    )


def test_producer_rw052_preserves_unknown_job_projection(native_record, tmp_path):
    from native_driver_evidence import measured_cases

    from marvd_mcp.qualification.native_evidence import validate_native_run

    payload, context, source, _ = native_record
    row = next(r for r in payload['cases'] if r['case_id'] == 'RW-052')
    refs = {r['role']: source.parent / r['path'] for r in row['evidence']}
    restart = json.loads(refs['restart_observation'].read_bytes())
    receipt = json.loads(refs['native_receipt'].read_bytes())
    axes = json.loads(refs['launch'].read_bytes())
    stages = {
        'preflight': {'instances': []},
        'launch': {**axes, 'md_exe_sha256': axes['exe_sha256'], 'observed_instances': []},
        'bootstrap': {'process': context.instance.to_dict()},
        'rw-052-late-receipt': dict(
            run_id=context.run_id,
            job_id=receipt['job_id'],
            before_restart={
                'request_id': receipt['request_id'],
                'job_record': {'job_id': receipt['job_id'], 'state': 'running', 'result': None},
            },
            job_state_after_restart='unknown',
            job_result_after_restart=None,
            restart_observation=restart,
            readback_observation=json.loads(refs['readback'].read_bytes()),
        ),
    }
    paths = SimpleNamespace(
        file=lambda area, rid: refs['command' if area == 'commands' else 'native_receipt']
    )
    cases, unqualified, bound = measured_cases(
        context=context,
        export_root=tmp_path / 'late-export',
        stages=stages,
        queue_paths=paths,
        job_rows=lambda _: dict(receipt_request_ids=[receipt['request_id']], commands=[]),
        artifact_roots=[tmp_path],
    )
    assert [r['case_id'] for r in cases] == ['RW-052'], unqualified
    assert cases[0]['passed'] is True and cases[0]['actual']['job_verdict_unchanged'] is True
    ref = next(r for r in cases[0]['evidence'] if r['role'] == 'restart_observation')
    captured = json.loads((tmp_path / 'late-export' / ref['path']).read_bytes())
    assert captured['reads'][0]['raw_job']['state'] == 'unknown'
    assert captured['job_before_restart']['state'] == 'running'
    payload['cases'] = cases
    validate_native_run(payload, export_root=tmp_path / 'late-export', context=bound)

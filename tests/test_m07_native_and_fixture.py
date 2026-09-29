"""M07 native layer regressions: broker job contexts, the owned-fixture seam and host discovery.

Everything here is scripted transport (no MD process is contacted); what is measured is the wiring
the native run depends on - that a candidate-profile job reaches native with the broker job context,
that a successful fixture job leaves a registered owned fixture behind, that the reviewed UI seam
targets the candidate title its own bundle declares, and that host discovery survives a psutil build
without ``Process.session_id``.
"""

from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from marvd_mcp.broker.store import JobStore
from marvd_mcp.broker.worker import (
    JobExecutionContext,
    JobWorker,
    job_binding,
    read_runner,
)
from marvd_mcp.qualification import host_runner
from marvd_mcp.qualification.host_runner import discover_host, select_owned_host
from marvd_mcp.scene import ObservedSnapshot
from marvd_mcp.shared.bootstrap import CANDIDATE_PROFILE_TITLE
from marvd_mcp.shared.codec import NativeCodec, digest
from marvd_mcp.ui_worker import (
    PLUGIN_TITLE,
    UIWorkerClient,
    declared_entry_title,
)
from marvd_mcp.workorder.policy import (
    load_fixture_manifest,
    load_installation_policy,
    record_owned_fixture,
    resolve_execution_policy,
)


class ContextRecorder:
    """Records every job context that is bound while a session call runs."""

    def __init__(self):
        self.bound: list[dict] = []
        self.depth = 0
        self.bridge = None

    @contextmanager
    def job(self, value):
        self.bound.append(dict(value))
        self.depth += 1
        previous = getattr(self.bridge, "job_context", None) if self.bridge is not None else None
        if self.bridge is not None:
            self.bridge.job_context = dict(value)  # exactly what NativeBridge.job does
        try:
            yield value
        finally:
            self.depth -= 1
            if self.bridge is not None:
                self.bridge.job_context = previous


class CandidateReadSession:
    """A candidate-profile session: without the broker job context every call is refused (04.F)."""

    evidence_origin = "scripted"

    def __init__(self, recorder: ContextRecorder):
        self.recorder = recorder
        self.calls: list[str] = []

    def read(self, workflow, kwargs=None):
        if not self.recorder.depth:
            raise ValueError("JOB_CONTEXT_REQUIRED:" + workflow)
        self.calls.append(workflow)
        values = {
            "scene_info": {"project_path": "D:/fixture/owned.zprj"},
            "runtime_manifest": {"md_build": "scripted"},
            "list_patterns": [{"index": 0, "name": "front-bodice"}],
            "list_fabrics": [{"index": 0, "name": "CDWO fabric 1"}],
        }
        if workflow not in values:
            raise ValueError("WORKFLOW_UNAVAILABLE")
        return deepcopy(values[workflow])


def test_candidate_read_job_reaches_native_inside_the_broker_job_context(monkeypatch):
    """Regression: read_runner used to open its session without the job context (RW-049)."""
    recorder = ContextRecorder()
    session = CandidateReadSession(recorder)
    bridge = SimpleNamespace(
        root=Path("D:/fixture/state"),
        secret=b"s" * 32,
        job=recorder.job,
        session=lambda pid=None: session,
        job_context=None,
    )
    recorder.bridge = bridge
    runtime = SimpleNamespace(bridge=bridge, closed=False)

    def close():
        runtime.closed = True

    runtime.close = close
    monkeypatch.setattr(
        "marvd_mcp.bootstrap.create_v3_runtime", lambda deployment, **kwargs: runtime
    )
    grant = {
        "policy_id": "policy-1",
        "job_kind": "domain.read",
        "profile": "candidate",
        "mutation": False,
        "fixture_ref": None,
        "fixture_manifest_sha256": None,
        "document_session_ref": None,
        "allowed_output_roots": [],
    }
    job_id = str(uuid4())
    job = {
        "job_id": job_id,
        "kind": "domain.read",
        "request": {
            "deployment": "D:/fixture/deployment.json",
            "pid": 4242,
            "workflows": ["scene_info", "runtime_manifest", "list_patterns", "list_fabrics"],
        },
        "context": JobExecutionContext(
            job_id=job_id,
            kind="domain.read",
            step_id=None,
            broker_epoch=3,
            broker_instance_id="broker-1",
            policy_grant=grant,
        ),
    }
    result = read_runner(job)
    assert result["status"] == "ok", result
    assert session.calls == ["scene_info", "runtime_manifest", "list_patterns", "list_fabrics"]
    assert recorder.bound == [job_binding(job)]  # the broker's own binding, not a copy
    assert recorder.bound[0]["job_id"] == job_id and recorder.bound[0]["broker_epoch"] == 3
    assert runtime.closed is True  # the broker still closes its own runtime


class ScriptedCandidateSession:
    """Scripted candidate-profile session for the fixture job: real envelopes, no MD."""

    evidence_origin = "scripted"

    def __init__(self, recorder: ContextRecorder, staging: Path):
        self.recorder = recorder
        self.staging = staging
        self.document_id = str(uuid4())
        self.document_generation = 1
        self.instance = SimpleNamespace(key="instance-key", to_dict=lambda: {"pid": 99})
        self.bridge = None  # bound by the test after construction
        self.patterns: list[dict] = []
        self.fabrics: list[dict] = [{"index": 0, "name": "default"}]
        self.calls: list[dict] = []
        self.written: Path | None = None

    # -- observation ---------------------------------------------------------
    def inspect(self):
        value = {
            "document_id": self.document_id,
            "topology_epoch": 0,
            "patterns": deepcopy(self.patterns),
            "fabrics": deepcopy(self.fabrics),
            "instance": self.instance.to_dict(),
            "document_observation": {"document_generation": self.document_generation},
        }
        for row in value["patterns"]:
            row["ref"] = str(row["index"])
        return ObservedSnapshot(value, self)

    def read(self, workflow):
        assert workflow == "list_fabrics"
        return deepcopy(self.fabrics)

    def new_id(self):
        return str(uuid4())

    def target_guard(self, pattern, snapshot, fabric=None):
        # The reviewed capsule of NativeSession.target_guard: a fabric-only call carries no pattern
        # row at all, and a pattern call carries the exact row the call targets.
        guard = {"pattern": {"index": pattern["index"], "name": pattern["name"]}} if pattern else {}
        if fabric is not None:
            guard["fabric"] = {"index": fabric["index"], "name": fabric["name"]}
            guard["fabric_catalog_sha256"] = digest(
                [{"index": row["index"], "name": row.get("name")} for row in snapshot["fabrics"]]
            )
        return guard

    def approval_scope(self, intent, snapshot):
        return {
            "intent": intent["plan_sha256"],
            "instance": self.instance.to_dict(),
            "document_id": self.document_id,
            "output_path": intent.get("output_path"),
        }

    def authorize(self, scope):
        if scope["document_id"] != self.document_id:
            raise ValueError("APPROVAL_STALE")

    def authorize_restore(self, record):
        if not self.bridge.restore_grant:
            raise ValueError("LOCAL_RESTORE_POLICY_REQUIRED")
        self.authorized_grant = record

    @contextmanager
    def writer(self, record=None):
        yield None

    def checkpoint(self, record, timeout=120.0):
        return self.test_transport.checkpoint()

    def _accept_native_project_path(self, result):
        return None

    def record_document_transition(self, kind, *, observed_path=None, previous_path=None):
        self.document_generation += 1
        return {"kind": kind, "generation": self.document_generation}

    # -- native -----------------------------------------------------------------
    def call(
        self,
        operation,
        *,
        timeout=120.0,
        internal_checkpoint=False,
        internal_restore=False,
        observed_preconditions=(),
        target_preconditions=None,
        job_context=None,
        step_id=None,
    ):
        if not self.recorder.depth:
            raise ValueError("JOB_CONTEXT_REQUIRED")
        self.calls.append(
            {
                "capability_id": operation["capability_id"],
                "args": deepcopy(operation.get("args")),
                "internal_restore": bool(internal_restore),
            }
        )
        function = operation.get("function") or operation.get("workflow")
        if function in {"ReplaceFabric", "GetFabricInfo", "ExportZFabW"}:
            return self.test_transport.call(operation, target_preconditions)
        native_return = None
        if function == "AddFabric":
            index = len(self.fabrics)
            asset = Path(operation["args"][0]).read_bytes()
            name = json.loads(asset).get("name", "") if asset.startswith(b"{") else ""
            self.fabrics.append({"index": index, "name": name})
            value = json.loads(asset) if asset.startswith(b"{") else {}
            self.test_transport.properties[name] = value.get(
                'information', {'rollWidth': 44.0, 'styleChipList': []}
            )
            native_return = index
        elif function == "SetFabricNameW":
            index, name = operation["args"]
            old_name = self.fabrics[index]['name']
            self.test_transport.properties[name] = self.test_transport.properties.pop(old_name)
            self.fabrics = [
                dict(row, name=name) if row["index"] == index else row for row in self.fabrics
            ]
        elif function == "CreatePatternWithPoints":
            records = list((self.test_transport.store.root / 'fixture-checkpoints').glob('*.json'))
            assert len(records) == 1, 'first mutation before durable checkpoint registration'
            index = len(self.patterns)
            # 100x150 mm in the native unit, which is what the readback area has to measure.
            self.patterns.append(
                {"index": index, "name": "", "fabric_index": None, "area": 15000.0}
            )
            native_return = index
        elif function == "SetPatternPieceName":
            index, name = operation["args"]
            self.patterns = [
                dict(row, name=name) if row["index"] == index else row for row in self.patterns
            ]
        elif function == "AssignFabricToPattern":
            fabric_index, pattern_index, _ = operation["args"]
            self.patterns = [
                dict(row, fabric_index=fabric_index) if row["index"] == pattern_index else row
                for row in self.patterns
            ]
        elif internal_restore or function == "ImportZprjW":
            # A reopen really reads the file the job saved, and the host delivers only the fabrics
            # the patterns reference: unreferenced entries are dropped and the catalog is
            # renumbered (measured on the MD host 2026-09-22 and 2026-09-23).
            assert self.written is not None and self.written.is_file()
            self._import_saved_copy()
        return {
            "transport_state": "responded",
            "api_outcome": "success",
            "postcondition_state": "passed",
            "effect_state": "applied",
            "native_started": True,
            "reason_code": None,
            "request_id": str(uuid4()),
            "result": NativeCodec().encode({"native_return": native_return}),
        }

    def save_copy(self, path):
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"zprj:" + str(len(self.patterns)).encode())
        self.written = target
        return {"valid": True, "path": str(target), "result": {}, "reopen_verified": False}

    def _import_saved_copy(self) -> None:
        """What the host does to the catalog on import: referenced fabrics only, renumbered."""
        referenced: list[int] = []
        for row in self.patterns:
            index = row.get("fabric_index")
            if isinstance(index, int) and index not in referenced:
                referenced.append(index)
        mapping = {index: position for position, index in enumerate(referenced)}
        self.fabrics = [
            dict(self.fabrics[index], index=position) for position, index in enumerate(referenced)
        ]
        self.patterns = [
            dict(row, fabric_index=mapping.get(row.get("fabric_index"), 0)) for row in self.patterns
        ]
        self.document_id = str(uuid4())


FIXTURE_PROFILE = {
    "native_unit": "mm",
    "timeout_per_call": 60.0,
    "unused_fabric_name": "CDWO fabric 3",
    "patterns": [
        {
            "id": "front",
            "name": "front-bodice",
            "width_mm": 100.0,
            "height_mm": 150.0,
            "fabric_index": 0,
        },
        {
            "id": "back",
            "name": "back-bodice",
            "width_mm": 100.0,
            "height_mm": 150.0,
            "fabric_index": 1,
        },
    ],
    "fabrics": [
        {"index": 0, "name": "CDWO fabric 1"},
        {"index": 1, "name": "CDWO fabric 2"},
        {"index": 2, "name": "CDWO fabric 3"},
    ],
}


def fixture_worker(tmp_path, monkeypatch):
    """A real broker root, a real fixture registration and a scripted candidate session."""
    root = tmp_path / "authority"
    store = JobStore(root)
    staging = root / "fixtures" / "cdwo-source" / "staging"
    staging.mkdir(parents=True, exist_ok=True)
    source = staging / "patterns.obj"
    source.write_bytes(b"reference geometry")
    record_owned_fixture(
        root,
        "cdwo-source",
        {
            "work_order_id": "MD-MCP-CDWO-20260922-r1",
            "owner": "cdwo",
            "canonical_path": str(source.resolve()),
            "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "staging_root": str(staging.resolve()),
        },
    )
    recorder = ContextRecorder()
    session = ScriptedCandidateSession(recorder, staging)
    bridge = SimpleNamespace(
        root=tmp_path / "state",
        secret=b"s" * 32,
        job=recorder.job,
        session=lambda pid=None: session,
        job_context=None,
        allow_local_edits=True,
        restore_grant=None,
        artifact_roots=[staging],
        profile={"title": CANDIDATE_PROFILE_TITLE, "version": 4},
        domain_profiles={"qualification": {"candidate": deepcopy(FIXTURE_PROFILE)}},
        output_roots=[staging],
        bindings=dict.fromkeys(
            __import__(
                'marvd_mcp.fabric_checkpoint', fromlist=['REQUIRED_BINDINGS']
            ).REQUIRED_BINDINGS
        ),
    )
    session.bridge = bridge
    recorder.bridge = bridge
    from fixture_checkpoint_support import FixtureCheckpointTransport

    session.test_transport = FixtureCheckpointTransport(session, bridge, store, monkeypatch)
    runtime = SimpleNamespace(
        bridge=bridge,
        close=lambda: None,
        domain_factories={"qualification": _fixture_factory(bridge)},
    )
    monkeypatch.setattr(
        "marvd_mcp.bootstrap.create_v3_runtime", lambda deployment, **kwargs: runtime
    )
    return store, session, staging


def _fixture_factory(bridge):
    from marvd_mcp.workflows.fixture import FixtureRunner

    def factory(session, profile_id):
        config = bridge.domain_profiles["qualification"][profile_id]
        return FixtureRunner(session, config).handler()

    return factory


@pytest.mark.parametrize(
    'replacement',
    [
        'change',
        'unchanged',
        'source_drift',
        'declared_change',
        'declared_unchanged',
        'declared_source_drift',
        'pre_name',
        'pre_assignment',
        'pre_count',
    ],
)
def test_fixture_job_registers_the_artifact_the_broker_hashed(tmp_path, monkeypatch, replacement):
    """The M07 seam: a successful fixture job leaves an owned fixture the next job can bind."""
    store, session, staging = fixture_worker(tmp_path, monkeypatch)
    session.test_transport.replace_changes = not replacement.endswith('unchanged')
    session.test_transport.drift_before_replace = replacement.endswith('source_drift')
    if replacement.startswith('pre_'):
        original_call = session.call
        assigned = []

        def corrupted(operation, **kwargs):
            result = original_call(operation, **kwargs)
            if operation.get('function') == 'AssignFabricToPattern':
                assigned.append(operation)
                if len(assigned) == 2:
                    if replacement == 'pre_name':
                        session.patterns[0]['name'] = 'foreign'
                    if replacement == 'pre_assignment':
                        session.patterns[0]['fabric_index'] = 99
                    if replacement == 'pre_count':
                        session.patterns.append(dict(session.patterns[0], index=2))
            return result

        session.call = corrupted
    policy = load_installation_policy(store.root)
    assets = [tmp_path / f"fabric-{i}.zfab" for i in range(3)]
    for i, asset in enumerate(assets):
        asset.write_bytes(f"scripted-fabric-{i}".encode())
    if replacement.startswith('declared_'):
        properties = {'rollWidth': 44.0, 'styleChipList': [{'materialFront': {'roughness': 0.8}}]}
        assets[0].write_text(json.dumps({'name': 'Fusible (Common)', 'information': properties}))
        checksum = hashlib.sha256(assets[0].read_bytes()).hexdigest()
        capture = tmp_path / 'historical-capture.json'
        capture.write_text(
            json.dumps(
                {
                    'complete': True,
                    'entries': [
                        {
                            'index': 1,
                            'name': 'Fusible (Common)',
                            'sha256': checksum,
                            'information': properties,
                            'properties': properties,
                        }
                    ],
                }
            )
        )
        session.bridge.domain_profiles['qualification']['candidate'].update(
            require_declared_fabric_source=True,
            first_fabric_source={
                'kind': 'historical_capture_expected_input',
                'native_verified': False,
                'asset_path': str(assets[0]),
                'asset_sha256': checksum,
                'name': 'Fusible (Common)',
                'target_name': assets[0].stem,
                'target_name_basis': (
                    'source_path_stem_candidate_preimage_not_native_name_observation'
                ),
                'properties': properties,
                'capture_index': 1,
                'capture_ref': {
                    'path': str(capture),
                    'sha256': hashlib.sha256(capture.read_bytes()).hexdigest(),
                    'size': capture.stat().st_size,
                },
            },
        )

    def geometry_observation(session, reference):
        points = [[0, 0], [100, 0], [100, 150], [0, 150]]
        return {
            "geometry": {
                "outline_complete": True,
                "outline": {
                    "area_mm2": 15000,
                    "edges": [
                        {"start_mm": p, "end_mm": points[(i + 1) % 4]} for i, p in enumerate(points)
                    ],
                },
            },
            "unit_binding": {"unit": "mm", "meters_per_native_unit": 0.001},
            "native_receipts": [{"origin": "scripted_transport"}],
        }

    monkeypatch.setattr(
        'marvd_mcp.geometry_inspection.inspect_pattern_geometry', geometry_observation
    )
    request = {
        "deployment": str(tmp_path / "deployment.json"),
        "pid": session.instance.pid,
        "domain": "qualification",
        "profile_id": "candidate",
        "owned_fixture_ref": "cdwo-source",
        "execution_policy_id": policy["policy_id"],
        "payload": {
            "action": "create",
            "fixture_ref": "cdwo-owned",
            "staging_root": str(staging),
            "filename": "cdwo-owned.zprj",
            "fabric_assets": [str(asset) for asset in assets],
        },
    }
    job_id = str(uuid4())
    origin = resolve_execution_policy(
        job_kind="qualification.fixture",
        request=request,
        installation_policy=policy,
        fixture_manifest=load_fixture_manifest(store.root, "cdwo-source"),
    )
    assert origin.mutation is True and origin.fixture_ref == "cdwo-source"
    store.submit("qualification.fixture", request, job_id=job_id)
    worker = JobWorker(store, broker_instance_id=session.test_transport.h.broker_id)
    settled = worker.run_once()
    if replacement not in {'change', 'declared_change'}:
        assert settled['state'] != 'completed'
        assert any(
            event['kind'] == 'fixture_checkpoint_registered' for event in store.events(job_id)
        )
        assert not any(
            call['capability_id'] == 'api.fabric_api.AddFabric' for call in session.calls
        )
        if replacement.startswith('pre_'):
            assert not any(
                call['capability_id'] == 'api.fabric_api.ReplaceFabric' for call in session.calls
            )
            assert 'FIXTURE_PRE_REPLACE_' in json.dumps(settled)
        elif replacement.endswith('unchanged'):
            assert session.test_transport.registration_before_replace is not None
            from marvd_mcp.broker.checkpoint_authority import authenticated_history

            receipt = authenticated_history(session.test_transport.h.client)[-1]['receipt']
            assert (
                NativeCodec().decode(receipt['operation_result']['result'])['native_return'] is True
            )
            assert (
                receipt['effect_state'] == 'unknown' and receipt['postcondition_state'] == 'failed'
            )
        else:
            assert session.test_transport.registration_before_replace is None
            assert 'FABRIC_REPLACE_SOURCE_CHANGED' in json.dumps(settled)
        return
    assert settled["state"] == "completed", (settled["state"], settled.get("result"))
    result = settled["result"]
    assert result["fixture"]["action"] == "create"
    pre = result['fixture']['pre_replace_patterns']
    assert len(pre) == 2 and {row['fabric_index'] for row in pre} == {0}
    assert {row['name'] for row in pre} == {p['name'] for p in FIXTURE_PROFILE['patterns']}
    functions = [row['capability_id'].split('.')[-1] for row in session.calls]
    boundary = functions.index('ReplaceFabric')
    assert functions[:boundary].count('CreatePatternWithPoints') == 2
    assert functions[:boundary].count('AssignFabricToPattern') == 2
    original = session.test_transport.registration_before_replace
    assert original['kind'] == 'fixture_checkpoint_registered_before_mutation'
    checkpoint = original['value']['checkpoint']
    assert checkpoint['result']['artifacts'][0]['sha256'] == checkpoint['sha256']
    assert checkpoint['fabric_catalog']['entries'][0]['export_receipt']['artifacts'][0]['sha256']
    assert any(event['kind'] == 'fixture_checkpoint_registered' for event in store.events(job_id))
    assert result["failed_checks"] == []
    assert result["fixture"]["raw_reopen_observation"]["fabric_count"] == 2
    assert result["fixture"]["raw_catalog_checks"]["unused_fabric_unassigned"] is False
    assert result["fixture"]["restored_checks"]["unused_fabric_unassigned"] is True
    assert result["fixture"]["checks"]["declared_pattern_dimensions"] is True
    assert result["fixture"]["restored_reopen_observation"]["fabric_count"] == 3
    assert result["fixture"]["checks"]["two_distinct_fabrics_assigned"] is True
    assert result["fixture"]["checks"]["unused_fabric_unassigned"] is True
    registration = result["fixture_registration"]
    assert registration["status"] == "registered" and registration["fixture_ref"] == "cdwo-owned"
    manifest = load_fixture_manifest(store.root, "cdwo-owned")
    produced = staging / "cdwo-owned.zprj"
    assert manifest["sha256"] == hashlib.sha256(produced.read_bytes()).hexdigest()
    assert manifest["canonical_path"] == str(produced.resolve())
    assert manifest["owner"] == "cdwo"
    # The reopen the job performed is a real import of the saved bytes, under a broker grant.
    assert session.bridge.restore_grant is not None
    assert any(call["internal_restore"] for call in session.calls)
    assert session.written == produced
    # And the plan job the M07 journey runs next now resolves against that owned fixture.
    plan_request = {
        **request,
        "domain": "plan",
        "profile_id": "candidate",
        "owned_fixture_ref": "cdwo-owned",
        "output_path": str(staging / "edit-result.zprj"),
    }
    plan_request.pop("payload")
    grant = resolve_execution_policy(
        job_kind="domain.plan",
        request=plan_request,
        installation_policy=load_installation_policy(store.root),
        fixture_manifest=load_fixture_manifest(store.root, "cdwo-owned"),
    )
    assert grant.mutation is True and grant.fixture_ref == "cdwo-owned"
    assert str(staging.resolve()) in grant.allowed_output_roots


def test_fixture_artifact_outside_the_grant_is_never_registered(tmp_path, monkeypatch):
    """A job cannot register a file the grant did not allow it to write."""
    from marvd_mcp.broker.worker import record_created_fixture

    store = JobStore(tmp_path / "authority")
    outside = tmp_path / "elsewhere.zprj"
    outside.write_bytes(b"not ours")
    result = {
        "status": "ok",
        "fixture": {
            "action": "create",
            "fixture_ref": "cdwo-owned",
            "staging_root": str(tmp_path / "fixtures"),
            "target": str(outside),
        },
    }
    registration = record_created_fixture(
        kind="qualification.fixture",
        request={},
        result=result,
        root=store.root,
        policy={"allowed_output_roots": [str(tmp_path / "granted")]},
    )
    assert registration["status"] == "not_registered"
    assert registration["reason_code"] == "FIXTURE_ARTIFACT_OUTSIDE_GRANT"
    assert load_fixture_manifest(store.root, "cdwo-owned") is None


def test_fixture_registration_comes_from_the_verified_creation_stage(tmp_path):
    """Regression (M07): the registration gate is the verified creation, not the job verdict.

    A readback check that failed after the artifact was saved and reopened used to leave the file
    unregistered, so every later job was refused with FIXTURE_NOT_OWNED. What registers the fixture
    is the evidence the broker can verify itself: the artifact inside the granted root, hashed
    here, and the reopen of exactly those bytes confirmed - the job own checks are recorded.
    """
    from marvd_mcp.broker.worker import record_created_fixture

    store = JobStore(tmp_path / "authority")
    staging = tmp_path / "authority" / "fixtures" / "cdwo-source" / "staging"
    staging.mkdir(parents=True)
    produced = staging / "cdwo-owned.zprj"
    produced.write_bytes(b"zprj bytes")
    sha256 = hashlib.sha256(produced.read_bytes()).hexdigest()
    fixture = {
        "action": "create",
        "fixture_ref": "cdwo-owned",
        "staging_root": str(staging),
        "target": str(produced),
        "artifact": {"path": str(produced), "sha256": sha256},
        "reopen": {
            "valid": True,
            "sha256": sha256,
            "grant_id": "grant-1",
            "document_transition": {"generation": 3},
        },
        "readback": {"document_id": "doc-1", "pattern_count": 2, "fabric_count": 2},
        "checks": {"declared_fabric_catalog_complete": False},
        "patterns": [{"index": 0, "name": "front-bodice"}],
        "fabrics": [{"declared_index": 0, "name": "CDWO fabric 1"}],
    }
    registration = record_created_fixture(
        kind="qualification.fixture",
        request={},
        result={"status": "failed", "fixture": fixture},
        root=store.root,
        job_id="job-1",
        policy={"allowed_output_roots": [str(staging)]},
    )
    assert registration["status"] == "registered", registration
    manifest = load_fixture_manifest(store.root, "cdwo-owned")
    assert manifest["sha256"] == sha256
    assert manifest["native"]["registration_basis"] == "verified_creation_stage"
    assert manifest["native"]["created_by_job"] == "job-1"
    assert manifest["native"]["document_session"]["document_generation"] == 3
    assert manifest["native"]["failed_checks"] == ["declared_fabric_catalog_complete"]
    # A create that never reached a confirmed reopen of those bytes registers nothing at all.
    elsewhere = JobStore(tmp_path / "other-authority")
    refused = record_created_fixture(
        kind="qualification.fixture",
        request={},
        result={"status": "ok", "fixture": {**fixture, "reopen": {"valid": False}}},
        root=elsewhere.root,
        job_id="job-2",
        policy={"allowed_output_roots": [str(staging)]},
    )
    assert refused["reason_code"] == "FIXTURE_CREATION_NOT_VERIFIED_BY_REOPEN", refused
    assert load_fixture_manifest(elsewhere.root, "cdwo-owned") is None
    # And unchanged bytes are required: a file that no longer hashes to the value the creation
    # step recorded is not the artifact that was created, so it is not (re-)registered either.
    produced.write_bytes(b"tampered")
    tampered = record_created_fixture(
        kind="qualification.fixture",
        request={},
        result={"status": "failed", "fixture": fixture},
        root=store.root,
        job_id="job-3",
        policy={"allowed_output_roots": [str(staging)]},
    )
    assert tampered["reason_code"] == "FIXTURE_ARTIFACT_CHANGED_SINCE_CREATE", tampered


class FakeProcess:
    """The psutil 7.2.2 shape: no Process.session_id attribute at all."""

    def __init__(self, pid, exe):
        self.pid = pid
        self.info = {
            "pid": pid,
            "name": "MarvelousDesigner_Personal.exe",
            "exe": str(exe),
            "create_time": 1_700_000_000.0,
        }


def test_discover_host_survives_a_process_row_without_a_session_id(tmp_path, monkeypatch):
    """Regression: psutil 7.2.2 has no Process.session_id, which used to raise AttributeError."""
    exe = tmp_path / "MarvelousDesigner_Personal.exe"
    exe.write_bytes(b"md")
    process = FakeProcess(4242, exe)
    monkeypatch.setattr(
        "marvd_mcp.shared.bootstrap.observe_process_identity",
        lambda pid: {
            "pid": pid,
            "process_created_at": "2023-11-14T22:13:20+00:00",
            "executable_identity": hashlib.sha256(b"md").hexdigest(),
            "executable_path": str(exe),
        },
    )
    monkeypatch.setattr("psutil.process_iter", lambda fields: [process])
    monkeypatch.setattr(host_runner, "kernel32_session_id", lambda pid: 4)
    observation = discover_host(receipt_root=tmp_path)
    row = observation["instances"][0]
    assert row["session_id"] == 4  # the kernel32 fallback, not a crash
    assert row["pid"] == 4242 and row["exe_sha256"] == hashlib.sha256(b"md").hexdigest()
    assert row["creation_time"].startswith("2023-11-")
    # Without any reader at all the value degrades to None and discovery still returns the rows.
    monkeypatch.setattr(host_runner, "kernel32_session_id", lambda pid: None)
    degraded = discover_host(receipt_root=tmp_path)["instances"][0]
    assert degraded["session_id"] is None and degraded["pid"] == 4242


def test_ownership_axes_ignore_the_session_id(tmp_path, monkeypatch):
    """pid, creation time and exe hash decide ownership; the session id never does."""
    exe = tmp_path / "MarvelousDesigner_Personal.exe"
    exe.write_bytes(b"md")
    monkeypatch.setattr(
        "marvd_mcp.shared.bootstrap.observe_process_identity",
        lambda pid: {
            "pid": pid,
            "process_created_at": "2023-11-14T22:13:20+00:00",
            "executable_identity": hashlib.sha256(b"md").hexdigest(),
            "executable_path": str(exe),
        },
    )
    monkeypatch.setattr("psutil.process_iter", lambda fields: [FakeProcess(4242, exe)])
    monkeypatch.setattr(host_runner, "kernel32_session_id", lambda pid: 4)
    receipt_root = tmp_path / "candidate"
    observation = discover_host(receipt_root=receipt_root)
    row = observation["instances"][0]
    receipt = {
        "pid": row["pid"],
        "creation_time": row["creation_time"],
        "exe_sha256": row["exe_sha256"],
        "receipt_id": "receipt-1",
        "candidate_id": "candidate-1",
    }
    owned = select_owned_host([row], [receipt])
    assert owned["status"] == "owned" and owned["pid"] == 4242
    without_session = select_owned_host([{**row, "session_id": None}], [receipt])
    assert without_session["status"] == "owned"
    stale = select_owned_host([{**row, "creation_time": "1999-01-01T00:00:00+00:00"}], [receipt])
    assert stale["status"] == "NOT_RUN_PROTECTED_STATE"


CANDIDATE_MANIFEST = {
    "schema_version": 1,
    "protocol_version": 3,
    "profile": {
        "version": 4,
        "accepted_command_versions": [4],
        "authority_root": "D:/authority",
        "title": CANDIDATE_PROFILE_TITLE,
    },
}


def test_ui_seam_accepts_the_candidate_title_and_refuses_unknown_titles():
    """Regression: the reviewed click used to refuse every title but the legacy one (RW-049)."""
    client = UIWorkerClient(4242, plugin_title=CANDIDATE_PROFILE_TITLE, timeout=1.0)
    assert client.plugin_title == CANDIDATE_PROFILE_TITLE
    legacy = UIWorkerClient(4242)
    assert legacy.plugin_title == PLUGIN_TITLE
    with pytest.raises(ValueError, match="UI_PLUGIN_TITLE_UNSUPPORTED"):
        UIWorkerClient(4242, plugin_title="Some Other Menu Title")


def test_ui_seam_binds_the_title_to_the_verified_bundle_profile():
    """The candidate title is only honoured for a bundle whose own profile declares it."""
    assert (
        declared_entry_title(CANDIDATE_MANIFEST, CANDIDATE_PROFILE_TITLE) == CANDIDATE_PROFILE_TITLE
    )
    legacy_manifest = {"schema_version": 1, "protocol_version": 3}
    assert declared_entry_title(legacy_manifest, PLUGIN_TITLE) == PLUGIN_TITLE
    with pytest.raises(Exception, match="UI_PLUGIN_TITLE_PROFILE_MISMATCH"):
        declared_entry_title(CANDIDATE_MANIFEST, PLUGIN_TITLE)
    with pytest.raises(Exception, match="UI_PLUGIN_TITLE_PROFILE_MISMATCH"):
        declared_entry_title(legacy_manifest, CANDIDATE_PROFILE_TITLE)

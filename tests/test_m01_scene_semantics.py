"""M01: one semantic projection, document lifetimes and restore comparison (RW-007..RW-012).

The scene hash describes the scene, not the moment it was read: two reads of an unchanged
document seal and compare equal, while a real name/fabric/coordinate/epoch change moves the hash
and stops a step before it reaches native. Managed Save As keeps the live document; a managed
reopen advances its generation and invalidates earlier approvals.
"""

from __future__ import annotations

import sys
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO / "tests"))

from test_broker_plan_job import ScriptedBackend, edits  # noqa: E402

from marvd_mcp.broker import JobStore  # noqa: E402
from marvd_mcp.native_runtime import NativeSession  # noqa: E402
from marvd_mcp.scene import ObservedSnapshot, resolve_ref  # noqa: E402
from marvd_mcp.scene.restoration import compare_restored_snapshot  # noqa: E402
from marvd_mcp.scene.snapshots import (  # noqa: E402
    comparison_scope,
    metadata_view,
    semantic_projection,
    snapshot_hash,
)
from marvd_mcp.shared.protocol import InstanceIdentity  # noqa: E402
from marvd_mcp.workflows.runner import WorkflowRunner  # noqa: E402


class TickingBackend(ScriptedBackend):
    """The same scripted seam, but every observation carries its own metadata and time."""

    def __init__(self):
        super().__init__()
        self.ticks = 0

    def _decorate(self, value):
        self.ticks += 1
        value["observed_at"] = f"2026-09-23T00:00:{self.ticks:02d}+00:00"
        value["document_observation"] = {
            "document_id": self.document_id,
            "document_generation": 0,
            "active_path": "D:/fixture/current.zprj",
            "dirty": None,
            "dirty_observed": False,
            "artifact_id": "artifact-1",
            "guard_scope": "path+dirty-unobserved",
        }
        value["expected_state"] = {
            "document_id": self.document_id,
            "document_generation": 0,
            "topology_epoch": value.get("topology_epoch", 0),
            "semantic_hash": "stale-by-design",
            "observed_at": value["observed_at"],
        }
        return value

    def inspect(self):
        return ObservedSnapshot(self._decorate(deepcopy(self.state)), self)

    def approval_scope(self, intent, snapshot):
        from marvd_mcp.shared.codec import digest

        return {
            "intent": intent["plan_sha256"],
            "snapshot": snapshot_hash(snapshot),
            "document_id": self.document_id,
            "scope": digest({}),
        }


def _identity(pid: int) -> InstanceIdentity:
    return InstanceIdentity(pid, "2026-09-23T00:00:00+00:00", "a" * 64, str(uuid4()))


def _session(tmp_path, *, profile_version: int = 4) -> NativeSession:
    store = JobStore(tmp_path / "broker")
    session = object.__new__(NativeSession)
    session.bridge = SimpleNamespace(profile_version=profile_version, authority_root=store.root)
    session.instance = _identity(4242)
    session.document_id = str(uuid4())
    session.document_bound = False
    session.document_generation = 0
    session.document_session = None
    session._document_registry_cache = None
    session._active_path = None
    session._path_observed = False
    session.original_path = None
    session.topology_epoch = 0
    session._fabric_catalog = {}
    session._fabric_epochs = {}
    session.expected_state = {}
    return session


def test_rw_007_an_unchanged_scene_re_read_keeps_the_same_seal(tmp_path):
    backend = TickingBackend()
    runner = WorkflowRunner(backend, tmp_path / "plans", b"s" * 32)
    first = backend.inspect().value
    second = backend.inspect().value
    assert first["observed_at"] != second["observed_at"]  # the clocks differ
    assert snapshot_hash(first) == snapshot_hash(second)
    assert semantic_projection(first) == semantic_projection(second)
    assert metadata_view(first) != metadata_view(second)  # metadata really did move
    sealed = runner.seal_plan(edits(), output_path=None)
    assert sealed["status"] == "ready"
    # The apply re-inspects after the seal: a timestamp-only change must not fake TARGET_STALE.
    record = runner.apply_plan(sealed["plan_id"], approval_sha256=sealed["approval_sha256"])
    assert record["status"] == "completed", record.get("reason_code")
    assert backend.state["patterns"][0]["name"] == "Bodice"


def test_rw_008_a_real_change_moves_the_hash_and_is_refused_before_native(tmp_path):
    backend = TickingBackend()
    baseline = backend.inspect().value
    baseline_hash = snapshot_hash(baseline)
    for mutate, label in (
        ("name", "renamed"),
        ("fabric", "fabric"),
        ("epoch", "epoch"),
        ("topology_epoch", "topology"),
    ):
        changed = deepcopy(baseline)
        if mutate == "name":
            changed["patterns"][0]["name"] = "Back"
        elif mutate == "fabric":
            changed["patterns"][0]["fabric_index"] = 1
        elif mutate == "epoch":
            changed["patterns"][0]["identity_epoch"] = 3
        else:
            changed["topology_epoch"] = baseline["topology_epoch"] + 1
        assert snapshot_hash(changed) != baseline_hash, label
    # An old-epoch target reference cannot be resolved any more.
    stale = deepcopy(baseline)
    stale["topology_epoch"] += 1
    with pytest.raises(ValueError, match="TARGET_STALE"):
        resolve_ref(stale, baseline["patterns"][0]["ref"])
    assert comparison_scope(baseline)["unobserved_fields"]["patterns"]


def test_rw_009_a_second_step_resolves_against_the_new_name(tmp_path):
    backend = TickingBackend()
    runner = WorkflowRunner(backend, tmp_path / "plans", b"s" * 32)
    sealed = runner.seal_plan(edits(), output_path=None)
    record = runner.apply_plan(sealed["plan_id"], approval_sha256=sealed["approval_sha256"])
    assert record["status"] == "completed"
    assert [row["action"]["kind"] for row in backend.calls] == ["rename", "assign_fabric"]
    assert backend.calls[1]["expected_before"] == {"name": "Bodice", "fabric_index": 0}
    # Changing the fabric identity between steps stops the plan instead of assigning a stale one.
    backend2 = TickingBackend()
    runner2 = WorkflowRunner(backend2, tmp_path / "plans2", b"s" * 32)
    sealed2 = runner2.seal_plan(edits(), output_path=None)
    original = backend2.execute_step

    def mutating(step, snapshot):
        outcome = original(step, snapshot)
        backend2.state["fabrics"][0]["identity_epoch"] = 9
        return outcome

    backend2.execute_step = mutating
    record2 = runner2.apply_plan(sealed2["plan_id"], approval_sha256=sealed2["approval_sha256"])
    assert record2["status"] == "failed" and record2["reason_code"] == "FABRIC_TARGET_STALE"
    assert len(backend2.calls) == 1


def test_rw_010_a_managed_save_copy_keeps_the_document_and_moves_no_hash(tmp_path):
    session = _session(tmp_path)
    path = tmp_path / "live.zprj"
    bound = session.bind_document_path(str(path))
    document_id, generation = session.document_id, session.document_generation
    assert bound["document_id"] == document_id
    saved_path = tmp_path / "saved-as.zprj"
    transition = session.record_document_transition("save_as", observed_path=str(saved_path))
    assert transition["kind"] == "save_as" and transition["invalidates_refs"] is False
    assert session.document_id == document_id  # same live document
    assert session.document_generation == generation  # save-as is not a new document
    assert session.topology_epoch == 0
    registry = session._document_registry()
    assert (
        sorted(registry.aliases_for(document_id))
        == sorted([str(path).lower(), str(saved_path).lower()])
        or len(registry.aliases_for(document_id)) == 2
    )
    # The path association is metadata: it is visible to the reader and absent from the hash.
    before = {
        "document_id": document_id,
        "document_generation": generation,
        "observed_at": "2026-09-23T00:00:00+00:00",
        "patterns": [],
        "fabrics": [],
        "document_observation": {"active_path": str(path), "artifact_id": "artifact-1"},
    }
    after = deepcopy(before)
    after["document_observation"] = {"active_path": str(saved_path), "artifact_id": "artifact-2"}
    after["observed_at"] = "2026-09-23T00:01:00+00:00"
    assert snapshot_hash(before) == snapshot_hash(after)


def test_rw_011_a_managed_reopen_advances_the_generation_and_invalidates_refs(tmp_path):
    session = _session(tmp_path)
    path = tmp_path / "live.zprj"
    session.bind_document_path(str(path))
    generation = session.document_generation
    old_ref = "pattern-ref-before-reopen"
    transition = session.record_document_transition("reopen_confirmed", observed_path=str(path))
    assert transition["generation"] == generation + 1
    assert session.document_generation == generation + 1
    assert transition["invalidates_refs"] is True
    assert session.topology_epoch == 1
    reopened = {
        "document_id": session.document_id,
        "document_generation": session.document_generation,
        "document_observation": {
            "active_path": str(path),
            "document_generation": session.document_generation,
        },
        "patterns": [
            {
                "ref": old_ref,
                "index": 0,
                "name": "Front",
                "topology_epoch": session.topology_epoch,
                "resolution": "resolved",
            }
        ],
        "fabrics": [],
    }
    before = deepcopy(reopened)
    before["document_generation"] = generation
    before["document_observation"]["document_generation"] = generation
    # The approval that was taken against the pre-reopen generation no longer describes the scene.
    assert snapshot_hash(before) != snapshot_hash(reopened)
    with pytest.raises(ValueError, match="TARGET_STALE"):
        resolve_ref(
            {**reopened, "patterns": [{**reopened["patterns"][0], "topology_epoch": 0}]}, old_ref
        )


def test_rw_012_restore_comparison_is_semantic_not_positional():
    def snapshot(
        *,
        name="Front",
        fabric=0,
        order=("Silk", "Cotton"),
        epoch=0,
        observed="2026-09-23T00:00:00+00:00",
    ):
        return {
            "document_id": "doc-1",
            "instance": {"pid": 1, "nonce": "n"},
            "runtime_fingerprint": "fp",
            "observed_at": observed,
            "topology_epoch": epoch,
            "patterns": [
                {
                    "ref": "p0",
                    "index": 0,
                    "name": name,
                    "fabric_index": fabric,
                    "identity_epoch": epoch,
                    "resolution": "resolved",
                    "topology_epoch": epoch,
                    "information": {"uuid": "11111111-1111-1111-1111-111111111111", "id": 7},
                }
            ],
            "fabrics": [
                {
                    "ref": name.lower(),
                    "index": index,
                    "name": name,
                    "identity_epoch": 0,
                    "resolution": "resolved",
                }
                for index, name in enumerate(order)
            ],
        }

    expected = snapshot()
    # The restored catalog lists the same fabrics in another order: the assignment is preserved by
    # the caller-verified index map, not by the index number itself.
    restored = snapshot(
        fabric=1, order=("Cotton", "Silk"), epoch=4, observed="2026-09-23T02:00:00+00:00"
    )
    comparison = compare_restored_snapshot(expected, restored, {0: 1, 1: 0})
    assert comparison["matches"] is True, comparison["mismatches"]
    # The observation time, the generation counter and the ref bookkeeping are not attributes.
    assert snapshot_hash(expected) != snapshot_hash(restored)  # epochs are semantic
    renamed = snapshot(name="Not Front", fabric=1, order=("Cotton", "Silk"), epoch=4)
    assert compare_restored_snapshot(expected, renamed, {0: 1, 1: 0})["matches"] is False


def test_rw_012_a_rollback_is_not_blocked_by_observation_time(tmp_path):
    backend = TickingBackend()

    def checkpoint(record):
        return {"valid": True, "fixture_only": True, "snapshot": deepcopy(backend.state)}

    backend.checkpoint = checkpoint
    backend.authorize_restore = lambda record: None

    def restore(checkpoint_record):
        backend.state = deepcopy(checkpoint_record["snapshot"])
        return {"valid": True, "result": {"effect_state": "applied"}}

    backend.restore = restore
    runner = WorkflowRunner(backend, tmp_path / "plans", b"s" * 32)
    sealed = runner.seal_plan(edits(), output_path=None)
    record = runner.apply_plan(sealed["plan_id"], approval_sha256=sealed["approval_sha256"])
    assert record["status"] == "completed"
    backend.inspect()  # another read with a new timestamp
    rolled_back = runner.request_rollback(sealed["plan_id"])
    assert rolled_back["status"] == "rolled_back", rolled_back.get("restore_reason_code")
    assert backend.state["patterns"][0]["name"] == "Front"

"""N07: artifact identity vs live document sessions (CD-052..CD-056).

Everything here is a scripted/file/DB integration: no MD process is contacted and no native call
is made.
"""
from __future__ import annotations

import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.broker.documents import (  # noqa: E402
    DocumentSessionRegistry,
    artifact_id,
    normalize_path,
    observe_document_transition,
    windows_syntax_path,
)
from marvd_mcp.broker.store import JobStore  # noqa: E402
from marvd_mcp.shared.fence import physical_instance_key  # noqa: E402
from marvd_mcp.shared.protocol import InstanceIdentity  # noqa: E402


def _identity(pid: int, nonce: str | None = None) -> InstanceIdentity:
    return InstanceIdentity(pid, "2026-09-23T00:00:00+00:00", "e" * 64, nonce or str(uuid.uuid4()))


def test_cd052_same_path_two_instances_share_the_artifact_but_not_the_document(tmp_path):
    store = JobStore(tmp_path / "broker")
    registry = DocumentSessionRegistry(store)
    path = tmp_path / "fabric.zprj"
    artifact = artifact_id(path)
    first = _identity(3101)
    second = _identity(3102)
    key_a = physical_instance_key(first, sid="S-1-5-21-1", session_id=1)
    key_b = physical_instance_key(second, sid="S-1-5-21-1", session_id=1)
    session_a = registry.identify(instance_process_key=key_a, artifact=artifact, path=path,
                                  plugin_nonce=first.plugin_session_nonce,
                                  session_confirmed=True)
    session_b = registry.identify(instance_process_key=key_b, artifact=artifact, path=path,
                                  plugin_nonce=second.plugin_session_nonce,
                                  session_confirmed=True)
    assert artifact_id(path) == artifact                     # one file, one artifact
    assert session_a["document_id"] != session_b["document_id"]   # two live documents
    assert session_a["artifact_id"] == session_b["artifact_id"] == artifact
    assert {row["artifact_id"] for row in registry.artifacts()} == {artifact}


def test_cd053_a_confirmed_restart_reuses_the_document_id(tmp_path):
    store = JobStore(tmp_path / "broker")
    registry = DocumentSessionRegistry(store)
    path = tmp_path / "fabric.zprj"
    artifact = artifact_id(path)
    identity = _identity(3103)
    key = physical_instance_key(identity, sid="S-1-5-21-1", session_id=1)
    first = registry.identify(instance_process_key=key, artifact=artifact, path=path,
                              plugin_nonce=identity.plugin_session_nonce, session_confirmed=True)
    # The broker restarts (new registry instance, same physical process and plugin nonce).
    restarted = DocumentSessionRegistry(JobStore(store.root))
    same = restarted.identify(instance_process_key=key, artifact=artifact, path=path,
                              plugin_nonce=identity.plugin_session_nonce, session_confirmed=True)
    assert same["document_id"] == first["document_id"]
    assert same["generation"] == first["generation"]
    # An unverified session is renewed instead of trusted.
    unverified_key = physical_instance_key(_identity(3104), sid="S-1-5-21-1", session_id=1)
    registry.identify(instance_process_key=unverified_key, artifact=artifact, path=path,
                      session_confirmed=False)
    renewed = registry.identify(instance_process_key=unverified_key, artifact=artifact, path=path,
                                plugin_nonce=str(uuid.uuid4()), session_confirmed=True)
    assert renewed["state"] == "renewed" and renewed["confirmed"] is True
    assert renewed["document_id"] not in {first["document_id"]}


def test_cd054_a_confirmed_reopen_bumps_the_generation_and_invalidates_refs(tmp_path):
    store = JobStore(tmp_path / "broker")
    registry = DocumentSessionRegistry(store)
    path = tmp_path / "fabric.zprj"
    artifact = artifact_id(path)
    identity = _identity(3105)
    key = physical_instance_key(identity, sid="S-1-5-21-1", session_id=1)
    session = registry.identify(instance_process_key=key, artifact=artifact, path=path,
                                plugin_nonce=identity.plugin_session_nonce,
                                session_confirmed=True)
    transition = observe_document_transition(document_id=session["document_id"],
                                            generation=session["generation"],
                                            kind="reopen_confirmed", previous_path=path,
                                            observed_path=path)
    assert transition["generation"] == session["generation"] + 1
    assert transition["invalidates_refs"] is True and transition["detected"] is True
    updated = registry.mark_transition(session["document_id"], kind="reopen_confirmed",
                                      generation=transition["generation"])
    assert updated["generation"] == 1 and updated["state"] == "reopen_confirmed"
    again = registry.identify(instance_process_key=key, artifact=artifact, path=path,
                              plugin_nonce=identity.plugin_session_nonce,
                              session_confirmed=True,
                              observed_generation=transition["generation"])
    assert again["document_id"] == session["document_id"]
    assert again["generation"] == transition["generation"]


def test_cd055_save_as_keeps_the_document_and_adds_an_alias(tmp_path):
    store = JobStore(tmp_path / "broker")
    registry = DocumentSessionRegistry(store)
    original = tmp_path / "fabric.zprj"
    moved = tmp_path / "fabric-v2.zprj"
    artifact = artifact_id(original)
    identity = _identity(3106)
    key = physical_instance_key(identity, sid="S-1-5-21-1", session_id=1)
    session = registry.identify(instance_process_key=key, artifact=artifact, path=original,
                                plugin_nonce=identity.plugin_session_nonce, session_confirmed=True)
    transition = observe_document_transition(document_id=session["document_id"],
                                             generation=session["generation"], kind="save_as",
                                             previous_path=original, observed_path=moved)
    assert transition["invalidates_refs"] is False
    assert transition["document_id"] == session["document_id"]
    assert transition["generation"] == session["generation"]
    aliased = registry.add_alias(session["document_id"], moved)
    assert aliased["document_id"] == session["document_id"]
    assert set(aliased["aliases"]) == {normalize_path(original), normalize_path(moved)}
    # The same live document observed at its own other path keeps the identity: a Save-As (and a
    # broker checkpoint save) must not move the document id, because every reference sealed before
    # the save is derived from it (measured 2026-09-24: the plan checkpoint invalidated its own
    # sealed plan and the first step failed with TARGET_AMBIGUOUS_OR_UNRESOLVED).
    moved_artifact = artifact_id(moved)
    reopened = registry.identify(instance_process_key=key, artifact=moved_artifact, path=moved,
                                 plugin_nonce=identity.plugin_session_nonce, session_confirmed=True)
    assert reopened["document_id"] == session["document_id"]
    assert reopened["generation"] == session["generation"]
    # But the same path open in another physical MD process stays a different document (CD-052).
    other_key = physical_instance_key(_identity(3107), sid="S-1-5-21-1", session_id=1)
    other = registry.identify(instance_process_key=other_key, artifact=moved_artifact, path=moved,
                              session_confirmed=True)
    assert other["document_id"] != session["document_id"]


def test_cd056_a_manual_same_path_reopen_is_reported_as_undetected(tmp_path):
    transition = observe_document_transition(document_id=str(uuid.uuid4()), generation=2,
                                             kind="manual_reopen_unknown",
                                             previous_path=r"C:\work\a.zprj",
                                             observed_path=r"C:\work\a.zprj")
    assert transition["detected"] is False
    assert transition["invalidates_refs"] is False
    assert transition["guard_scope"] == "path_only"
    assert "no native getter" in transition["observation_limit"]
    # A foreign Windows path is normalized syntactically, without claiming host existence.
    assert windows_syntax_path("C:/Work//forms/../bodice.zprj") == \
        "c:\\work\\bodice.zprj"
    assert normalize_path(r"C:\Work\bodice.zprj") == normalize_path(r"c:/work/bodice.zprj")


def test_cd052_the_runtime_binds_the_broker_issued_document(tmp_path):
    """NativeSession.bind_document_path uses the registry on the candidate profile (N07)."""
    from marvd_mcp.native_runtime import NativeSession

    store = JobStore(tmp_path / "broker")
    path = tmp_path / "fabric.zprj"

    def session_for(identity):
        session = object.__new__(NativeSession)
        session.bridge = SimpleNamespace(profile_version=4, authority_root=store.root)
        session.instance = identity
        session.document_id = str(uuid.uuid4())
        session.document_bound = False
        session.document_generation = 0
        session.document_session = None
        session._document_registry_cache = None
        session._active_path = None
        session._path_observed = False
        session.original_path = None
        session.topology_epoch = 0
        return session

    first = session_for(_identity(3107))
    bound = first.bind_document_path(str(path))
    assert bound["artifact_id"] == artifact_id(path)
    assert bound["document_id"] == first.document_id
    assert first.document_session["document_id"] == first.document_id
    second = session_for(_identity(3108))
    other = second.bind_document_path(str(path))
    assert other["artifact_id"] == bound["artifact_id"]
    assert other["document_id"] != bound["document_id"]

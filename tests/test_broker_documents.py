"""Document identity is derived from the path, not minted per client (R5)."""
import os
from uuid import UUID, uuid5

import pytest

from marvd_mcp.broker import JobStore
from marvd_mcp.broker.documents import DOCUMENT_NAMESPACE, DocumentRegistry, document_identity


def test_identity_is_stable_across_callers_and_spellings(tmp_path):
    document = tmp_path / "fixture.zprj"
    document.write_bytes(b"zprj")
    first = document_identity(document)
    assert first == document_identity(str(document))
    assert first == document_identity(document.as_posix())
    assert first == document_identity(os.path.normcase(str(document)))
    assert first != document_identity(tmp_path / "other.zprj")
    assert UUID(first).version == 5            # derived, not random
    assert document_identity(document) == str(uuid5(DOCUMENT_NAMESPACE,
                                                    "marvd-document:" + os.path.normcase(
                                                        str(document.resolve()))))
    with pytest.raises(ValueError):
        document_identity("")


def test_registry_records_first_and_last_seen(tmp_path):
    store = JobStore(tmp_path / "broker")
    registry = DocumentRegistry(store)
    document = tmp_path / "fixture.zprj"
    document.write_bytes(b"zprj")
    first = registry.identify(document)
    store.clock = lambda: first["first_seen"] + 60.0
    second = registry.identify(document)
    assert second["document_id"] == first["document_id"]
    assert second["first_seen"] == first["first_seen"]
    assert second["last_seen"] > first["last_seen"]
    assert registry.paths_for(first["document_id"]) == [first["path"]]
    assert registry.all()[0]["document_id"] == first["document_id"]
    assert registry.get(tmp_path / "unknown.zprj") is None


def test_registry_refuses_a_rewritten_identity(tmp_path):
    store = JobStore(tmp_path / "broker")
    registry = DocumentRegistry(store)
    document = tmp_path / "fixture.zprj"
    document.write_bytes(b"zprj")
    record = registry.identify(document)
    with store.connect() as db:
        db.execute("UPDATE documents SET document_id=? WHERE path=?",
                   ("11111111-2222-3333-4444-555555555555", record["path"]))
    with pytest.raises(ValueError, match="DOCUMENT_IDENTITY_CONFLICT"):
        registry.identify(document)


def test_two_instances_of_one_document_share_the_identity(tmp_path):
    """A second broker process (fresh registry) derives the same identity from the path."""
    document = tmp_path / "fixture.zprj"
    document.write_bytes(b"zprj")
    first = DocumentRegistry(JobStore(tmp_path / "broker-a")).identify(document)
    second = DocumentRegistry(JobStore(tmp_path / "broker-b")).identify(document)
    assert first["document_id"] == second["document_id"]

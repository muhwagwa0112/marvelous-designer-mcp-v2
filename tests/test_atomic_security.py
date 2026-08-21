from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from marvd_mcp.atomic import atomic_write_json, canonical_json_bytes, read_json
from marvd_mcp.security import ConfirmationStore, sign_mapping, verify_mapping


def test_atomic_json_round_trip(tmp_path):
    path = tmp_path / "value.json"
    value = {"한글": [1, 2, 3], "nested": {"ok": True}}
    atomic_write_json(path, value)
    assert read_json(path) == value
    assert b" " not in canonical_json_bytes(value)


def test_mapping_signature_rejects_tampering():
    secret = b"s" * 32
    value = {"request_id": "abc", "payload": {"x": 1}, "signature": ""}
    value["signature"] = sign_mapping(value, secret)
    assert verify_mapping(value, secret)
    value["payload"]["x"] = 2
    assert not verify_mapping(value, secret)


def test_confirmation_is_bound_and_one_time(tmp_path):
    store = ConfirmationStore(path=tmp_path / "confirmations.json", secret=b"c" * 32)
    arguments = {"path": r"D:\output.zprj", "overwrite": True}
    confirmation = store.issue("api.export_api.ExportZPrjW", arguments, "overwrite project")
    assert not store.consume(confirmation.token, "wrong", arguments)
    assert not store.consume(confirmation.token, "api.export_api.ExportZPrjW", {"path": "x"})
    assert store.consume(confirmation.token, "api.export_api.ExportZPrjW", arguments)
    assert not store.consume(confirmation.token, "api.export_api.ExportZPrjW", arguments)


def test_confirmation_has_single_winner_under_concurrency(tmp_path):
    store = ConfirmationStore(path=tmp_path / "confirmations.json", secret=b"q" * 32)
    arguments = {"pattern": 7}
    confirmation = store.issue("api.pattern_api.DeletePatternPiece", arguments, "delete")

    def consume() -> bool:
        return store.consume(
            confirmation.token,
            "api.pattern_api.DeletePatternPiece",
            arguments,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: consume(), range(2)))
    assert sorted(results) == [False, True]

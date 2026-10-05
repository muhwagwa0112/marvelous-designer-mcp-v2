from __future__ import annotations

import uuid
from pathlib import Path

from .atomic import atomic_write_json, read_json
from .config import TRANSACTIONS_PATH
from .lock import InterProcessLock
from .models import TransactionRecord


class TransactionStore:
    def __init__(self, path: Path = TRANSACTIONS_PATH) -> None:
        self.path = path

    def _load(self) -> dict[str, dict]:
        return read_json(self.path, {}) or {}

    def _save(self, value: dict[str, dict]) -> None:
        atomic_write_json(self.path, value)

    def begin(
        self,
        checkpoint_path: str | None,
        scene_fingerprint: str | None,
        *,
        target_pid: int | None = None,
        process_start_time: int | None = None,
    ) -> TransactionRecord:
        with InterProcessLock("transactions", directory=self.path.parent / "locks"):
            transactions = self._load()
            if any(item.get("status") == "active" for item in transactions.values()):
                raise RuntimeError("An active Marvelous Designer transaction already exists")
            transaction = TransactionRecord(
                id=str(uuid.uuid4()),
                checkpoint_path=checkpoint_path,
                scene_fingerprint=scene_fingerprint,
                target_pid=target_pid,
                process_start_time=process_start_time,
            )
            transactions[transaction.id] = transaction.model_dump(mode="json")
            self._save(transactions)
        return transaction

    def get(self, transaction_id: str) -> TransactionRecord:
        value = self._load().get(transaction_id)
        if not value:
            raise LookupError(f"Unknown transaction: {transaction_id}")
        return TransactionRecord.model_validate(value)

    def active(self) -> TransactionRecord | None:
        for value in self._load().values():
            if value.get("status") == "active":
                return TransactionRecord.model_validate(value)
        return None

    def set_status(self, transaction_id: str, status: str) -> TransactionRecord:
        if status not in {"committed", "rolled_back", "interrupted"}:
            raise ValueError("Unsupported transaction terminal status")
        with InterProcessLock("transactions", directory=self.path.parent / "locks"):
            transactions = self._load()
            value = transactions.get(transaction_id)
            if not value:
                raise LookupError(f"Unknown transaction: {transaction_id}")
            transaction = TransactionRecord.model_validate(value)
            if transaction.status != "active":
                raise ValueError(f"Transaction is already {transaction.status}")
            transaction.status = status  # type: ignore[assignment]
            transactions[transaction_id] = transaction.model_dump(mode="json")
            self._save(transactions)
        return transaction

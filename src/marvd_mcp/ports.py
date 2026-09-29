"""Side-effect boundaries shared by live and explicitly supplied test runtimes."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol


class DispatcherPort(Protocol):
    def submit(self, operation: Any, risk: Any, **options: Any) -> dict[str, Any]: ...


class InstanceProvider(Protocol):
    def __call__(self) -> list[dict[str, Any]]: ...


class ArtifactInspector(Protocol):
    def __call__(self, path: Path) -> dict[str, Any]: ...


class Clock(Protocol):
    def monotonic(self) -> float: ...
    def time(self) -> float: ...


class IdGenerator(Protocol):
    def __call__(self) -> str: ...


class StateRepository(Protocol):
    def get(self, key: str) -> dict[str, Any]: ...
    def put(self, value: Any) -> None: ...

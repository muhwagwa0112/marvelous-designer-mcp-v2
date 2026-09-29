"""Explicit runtime selection; constructing a context performs no IO."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .ports import ArtifactInspector, Clock, DispatcherPort, IdGenerator, InstanceProvider


def _new_id() -> str:
    return str(uuid.uuid4())


def _unavailable(*args: Any, **kwargs: Any) -> Any:
    raise RuntimeError("LIVE_RUNTIME_UNAVAILABLE: select an explicit Windows bridge runtime")


def _no_instances() -> list[dict[str, Any]]:
    return []


def _offline_dependencies() -> dict[str, Any]:
    return {"runtime": {"available": False, "reason": "offline planning runtime"}}


def inspect_local_artifact(path: Path) -> dict[str, Any]:
    stat = path.stat()
    return {
        "path": str(path),
        "exists": True,
        "is_file": path.is_file(),
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "identity": [stat.st_dev, stat.st_ino],
        "level": "presence",
    }


@dataclass
class RuntimeContext:
    state_root: Path
    output_roots: tuple[Path, ...] = ()
    mode: str = "offline"
    dispatcher_factory: Callable[[int | None], DispatcherPort] = _unavailable
    ui_factory: Callable[[int | None], Any] = _unavailable
    instances: InstanceProvider = _no_instances
    dependencies: Callable[[], dict[str, Any]] = _offline_dependencies
    launch: Callable[[], dict[str, Any]] = _unavailable
    artifact_inspector: ArtifactInspector = inspect_local_artifact
    clock: Clock = time
    new_id: IdGenerator = _new_id
    registry: Any = None
    confirmations: Any = None
    transactions: Any = None
    jobs: Any = None
    bridge: Any = None
    domain_factories: dict[str, Callable[..., Any]] = field(default_factory=dict)
    closers: list[Callable[[], Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.state_root = Path(self.state_root)
        self.output_roots = tuple(Path(path) for path in self.output_roots)

    def close(self) -> None:
        while self.closers:
            self.closers.pop()()

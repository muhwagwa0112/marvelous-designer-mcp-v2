from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import REPO_ROOT, STATE_ROOT

OUTPUT_PREFIXES = ("Export", "Save", "Generate", "CreateZ")


@dataclass(frozen=True)
class PathDecision:
    output_path: Path | None
    requires_confirmation: bool
    reason: str | None = None
    error: str | None = None


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def analyze_output_path(
    function: str,
    args: list[Any],
    kwargs: dict[str, Any],
) -> PathDecision:
    if not function.startswith(OUTPUT_PREFIXES):
        return PathDecision(None, False)
    candidates = [item for item in args if isinstance(item, str)]
    candidates.extend(
        value
        for key, value in kwargs.items()
        if isinstance(value, str) and ("path" in key.lower() or "file" in key.lower())
    )
    if not candidates:
        return PathDecision(None, False)
    raw = Path(candidates[0]).expanduser()
    if not raw.is_absolute():
        return PathDecision(None, False, error="Output paths must be absolute")
    path = raw.resolve(strict=False)
    allowed_roots = (
        (REPO_ROOT / "artifacts").resolve(strict=False),
        STATE_ROOT.resolve(strict=False),
    )
    outside_default_roots = not any(_inside(path, root) for root in allowed_roots)
    if path.exists():
        return PathDecision(path, True, reason=f"Output path already exists: {path}")
    if outside_default_roots:
        return PathDecision(
            path,
            True,
            reason=f"Output path is outside guarded roots: {path}",
        )
    return PathDecision(path, False)

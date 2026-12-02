from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import REPO_ROOT, STATE_ROOT

OUTPUT_PREFIXES = ("Export", "Save", "Generate", "CreateZ")


def is_output_call(function: str) -> bool:
    return function.startswith(OUTPUT_PREFIXES) or function == "ConvertPatternJSONToCPX"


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


def trusted_roots() -> tuple[Path, ...]:
    """Folders the user opted into for unconfirmed outputs (MARVD_MCP_TRUSTED_ROOTS).

    os.pathsep-separated absolute folders, e.g. a garment project directory. Exports and
    saves inside them (including overwrites of earlier outputs) need no confirmation round
    trip; everything else keeps the default policy. Relative entries are ignored.
    """
    raw = os.environ.get("MARVD_MCP_TRUSTED_ROOTS", "")
    roots = []
    for item in raw.split(os.pathsep):
        item = item.strip()
        if item and Path(item).expanduser().is_absolute():
            roots.append(Path(item).expanduser().resolve(strict=False))
    return tuple(roots)


def analyze_output_path(
    function: str,
    args: list[Any],
    kwargs: dict[str, Any],
    *,
    roots: tuple[Path, ...] = (),
) -> PathDecision:
    """roots: the running context's own guarded roots (its state root and output roots),
    which differ from the import-time defaults when the server runs with --state-root."""
    if not is_output_call(function):
        return PathDecision(None, False)
    if function == "ConvertPatternJSONToCPX":
        # arg0 is the source JSON, never the output destination.
        from .shared.pattern_exchange import raw_exchange_paths

        try:
            destination = raw_exchange_paths(function, args, kwargs)[1]
        except ValueError as error:
            return PathDecision(None, False, error=str(error))
        if type(destination) is not str or not destination:
            return PathDecision(None, False, error="Output path must be a literal absolute path")
        candidates = [destination]
    else:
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
    if any(_inside(path, root) for root in trusted_roots()):
        return PathDecision(path, False, reason="inside a user-trusted output root")
    allowed_roots = (
        (REPO_ROOT / "artifacts").resolve(strict=False),
        STATE_ROOT.resolve(strict=False),
        *(Path(root).resolve(strict=False) for root in roots),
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

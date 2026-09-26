"""Verify a moved export in a process that cannot open its original evidence files."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from marvd_mcp.qualification.evidence_export import verify_index  # noqa: E402
from marvd_mcp.shared.command_v4 import parse_strict_json  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--blocked-root", type=Path, required=True)
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    blocked = args.blocked_root.resolve(strict=True)
    index = parse_strict_json((root / "EVIDENCE_INDEX.json").read_bytes())
    originals = {str(Path(p).resolve()).casefold() for p in index["original_path_map"]}
    tooling_roots = (
        Path(sys.prefix).resolve(),
        Path(sys.base_prefix).resolve(),
        Path(__file__).resolve().parents[1] / "src",
    )
    denied = []

    def guard(event, values):
        if event != "open" or not values or not isinstance(values[0], (str, bytes)):
            return
        path = Path(values[0].decode() if isinstance(values[0], bytes) else values[0]).resolve()
        if path.is_relative_to(root):
            return
        if (
            path.is_relative_to(blocked)
            or str(path).casefold() in originals
            or not any(path.is_relative_to(allowed) for allowed in tooling_roots)
        ):
            denied.append(str(path))
            raise PermissionError("ORIGINAL_EVIDENCE_ACCESS_BLOCKED")

    sys.addaudithook(guard)
    try:
        (blocked / "original-access-negative-control.json").read_bytes()
    except PermissionError:
        negative_control = True
    else:
        raise ValueError("ORIGINAL_ACCESS_GUARD_INACTIVE")
    result = verify_index(root, index)
    result.update(
        original_access_negative_control=negative_control,
        original_evidence_files_blocked=len(originals),
        original_access_attempts_during_verification=len(denied) - 1,
    )
    if result["original_access_attempts_during_verification"]:
        raise ValueError("VERIFIER_DEPENDS_ON_ORIGINAL_EVIDENCE")
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

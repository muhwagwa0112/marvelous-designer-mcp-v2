"""Stage an isolated copy of an owned fixture for the resume-time edit slice (R5 preparation).

The work order allows host tests on self-created or licensed copies; it forbids mutating the user's
original document. This copies an *owned* fixture into a staging directory, verifies the copy hash
against the source, and writes a manifest that records exactly what was copied and that the source
was not touched. Nothing here opens Marvelous Designer.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.atomic import sha256_file  # noqa: E402

DEFAULT_SOURCE = (
    REPO
    / "artifacts"
    / "host-fixtures"
    / "fa-7b20db97-b365-492c-a96f-a996b9f66555"
    / "fixture.zprj"
)
DEFAULT_AVATAR = REPO / "artifacts" / "host-fixtures" / "stock-mannequin-avatar.avt"


def stage_copy(source: Path, destination: Path) -> dict:
    if not source.is_file():
        raise FileNotFoundError(f"FIXTURE_SOURCE_MISSING:{source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    before, after = sha256_file(source), sha256_file(destination)
    if before != after:
        raise ValueError("FIXTURE_COPY_MISMATCH")
    if before == sha256_file(source) and sha256_file(source) != before:
        raise ValueError("FIXTURE_SOURCE_CHANGED")
    return {
        "source": str(source),
        "source_sha256": before,
        "copy": str(destination),
        "copy_sha256": after,
        "bytes": destination.stat().st_size,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--avatar", type=Path, default=DEFAULT_AVATAR)
    parser.add_argument(
        "--stage", type=Path, default=REPO / "artifacts" / "fixture-isolated-2026-09-22"
    )
    args = parser.parse_args(argv)
    fixture = stage_copy(args.source.resolve(), args.stage / "fixture.zprj")
    avatar = (
        stage_copy(args.avatar.resolve(), args.stage / "avatar.avt")
        if args.avatar.is_file()
        else None
    )
    manifest = {
        "schema_version": 1,
        "created_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "purpose": "isolated copy for the resume-time domain.plan edit slice",
        "isolated_copy": True,
        "user_originals_touched": False,
        "fixture": fixture,
        "avatar": avatar,
        "bindings": "artifacts/host-fixtures/first-edit-fixture-bindings.json",
        "note": (
            "copies only; the source fixtures stay untouched and the copy is the only document "
            "the plan may edit"
        ),
    }
    path = args.stage / "manifest.json"
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    print(
        json.dumps(
            {
                "manifest": str(path),
                "fixture_sha256": fixture["copy_sha256"][:16],
                "avatar": bool(avatar),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

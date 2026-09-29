"""Measure already-exported files with the real consumer tools available on this host.

No MD instance, no native call, no probe: this reads export artifacts that were produced earlier
and answers "what can a consumer actually see in them?". USD goes through the OpenUSD library,
OBJ/FBX through the installed Blender in background mode, and OBJ additionally through the
export-based mesh snapshot. Every result keeps ``quality_claim: none`` - geometry presence and
extents are not solver quality, and nothing here is a new native observation.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.artifacts.mesh_import_consumer import MeshImportConsumer  # noqa: E402
from marvd_mcp.artifacts.usd_mesh_consumer import UsdMeshConsumer  # noqa: E402
from marvd_mcp.atomic import sha256_file  # noqa: E402
from marvd_mcp.observation import observe_mesh  # noqa: E402

BLENDER = Path(r"C:/Program Files/Blender Foundation/Blender 4.5/blender.exe")
CONSUMER_AXES = {"fbx": {"forward": "-Z", "up": "Y"}, "obj": {"forward": "NEGATIVE_Z", "up": "Y"}}
SUFFIXES = {".usd": "usd", ".usda": "usd", ".usdc": "usd", ".obj": "obj", ".fbx": "fbx"}


def discover(roots: list[Path], *, limit: int) -> list[Path]:
    found: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if path.is_file() and path.suffix.lower() in SUFFIXES:
                found.append(path)
            if len(found) >= limit:
                return found
    return found


def measure_usd(path: Path, evidence_root: Path) -> dict:
    consumer = UsdMeshConsumer(consumer_id="installed-openusd", evidence_root=evidence_root)
    return consumer(path, {})


def measure_mesh(path: Path, evidence_root: Path, fmt: str) -> dict:
    if not BLENDER.is_file():
        return {"state": "unavailable", "reason_code": "CONSUMER_EXECUTABLE_MISSING"}
    consumer = MeshImportConsumer(
        format=fmt,
        executable=str(BLENDER),
        executable_sha256=sha256_file(BLENDER),
        consumer_id=f"installed-blender-4.5-{fmt}",
        evidence_root=evidence_root,
        import_axes=CONSUMER_AXES[fmt],
    )
    return consumer(path, {})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        action="append",
        type=Path,
        default=None,
        help="directory to search (repeatable); default: artifacts/host-fixtures",
    )
    parser.add_argument("--limit", type=int, default=6)
    parser.add_argument(
        "--evidence-root", type=Path, default=REPO / "artifacts" / "consumer-evidence"
    )
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    roots = (
        [Path(root) for root in args.root] if args.root else [REPO / "artifacts" / "host-fixtures"]
    )
    files = discover(roots, limit=max(1, args.limit))
    results = []
    for path in files:
        fmt = SUFFIXES[path.suffix.lower()]
        entry = {
            "source": str(path),
            "format": fmt,
            "sha256": sha256_file(path),
            "quality_claim": "none",
        }
        if fmt == "usd":
            entry["consumer"] = measure_usd(path, args.evidence_root / "usd")
        else:
            entry["consumer"] = measure_mesh(path, args.evidence_root / fmt, fmt)
            if fmt == "obj":
                try:
                    snapshot = observe_mesh(path).as_dict()
                    entry["mesh_snapshot"] = {
                        key: snapshot[key]
                        for key in ("vertices", "faces", "extents", "sha256", "quality_claim")
                    }
                except (OSError, ValueError) as error:
                    entry["mesh_snapshot"] = {"error": type(error).__name__}
        results.append(entry)
    passed = [row for row in results if row["consumer"].get("state") == "passed"]
    report = {
        "schema_version": 1,
        "generated_at": stamp,
        "scope": "existing export artifacts only; no MD instance and no native call",
        "blender": str(BLENDER),
        "blender_present": BLENDER.is_file(),
        "files": results,
        "measured": len(passed),
        "attempted": len(results),
        "quality_claim": "none",
        "unverified": [
            "solver quality",
            "world-space transform composition beyond mesh AABB",
            "material semantics beyond direct binding presence",
        ],
    }
    out = args.out or REPO / "docs" / "verification" / f"consumer-observation-{stamp}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(
        json.dumps(
            {
                "report": str(out),
                "attempted": len(results),
                "measured": len(passed),
                "states": [
                    {
                        "source": Path(row["source"]).name,
                        "state": row["consumer"].get("state"),
                        "reason": row["consumer"].get("reason_code"),
                    }
                    for row in results
                ],
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Generate the CDWO own-fixture set into a content-addressed fixture directory (N09/M05).

The corrected generator is wired here: payload bytes come from
``marvd_mcp.qualification.fixtures``, a file is reused only when its content hash matches, and
anything else is written into a new directory named after the content id (seed + generator source
+ every file digest). The manifest records the required files, their byte hashes, the generator
source hash, the seed, units and FPS, the parser receipts (OpenUSD reopen for the USD cache, the
layout-driven reader for the BVH) and the consumer probe receipts discovered on this host. Native
parts (patterns, fabrics, zprj) stay unclaimed: the command writes files and says so.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.qualification.consumers import consumer_receipts  # noqa: E402
from marvd_mcp.qualification.fixtures import (  # noqa: E402
    GENERATED_FILES,
    MANIFEST_NAME,
    SEED,
    digest_bytes,
    file_digest,
    fixture_content_id,
    fixture_manifest,
    fixture_parser_receipts,
    fixture_payloads,
)


def _write_bytes(path: Path, data: bytes) -> None:
    """Replace a file with exactly these bytes: same directory, then one rename."""
    staging = path.with_name(path.name + ".staging")
    staging.write_bytes(data)
    os.replace(staging, path)


def publish_fixture_set(
    root: str | Path, *, seed: int = SEED, overwrite: bool = False, probe_consumers: bool = True
) -> dict[str, Any]:
    """Write the fixture set into root/<content id> and return the publication receipt.

    A file whose bytes already hash to the expected value is reused untouched. A file under the
    same content id with different bytes is tampering or corruption, not a new version: it is
    reported instead of being silently rewritten, and a different seed or generator lands in a
    different content-addressed directory rather than overwriting this one.
    """
    payloads = fixture_payloads(seed=seed)
    digests = {name: digest_bytes(payloads[name]) for name in GENERATED_FILES}
    content_id = fixture_content_id(seed=seed, files=digests)
    target = Path(root) / content_id
    target.mkdir(parents=True, exist_ok=True)
    reused: list[str] = []
    written: list[str] = []
    replaced: list[str] = []
    for name in GENERATED_FILES:
        path = target / name
        if path.is_file():
            observed = file_digest(path)
            if observed == digests[name]:
                reused.append(name)
                continue
            if not overwrite:
                return {
                    "status": "tampered",
                    "reason_code": "FIXTURE_CONTENT_HASH_MISMATCH",
                    "content_id": content_id,
                    "directory": str(target),
                    "file": str(path),
                    "expected_sha256": digests[name],
                    "observed_sha256": observed,
                    "native_calls": 0,
                }
            replaced.append(name)
        _write_bytes(path, payloads[name])
        written.append(name)
    manifest = fixture_manifest(
        seed=seed,
        files=digests,
        written=written,
        preserved=reused,
        receipts=fixture_parser_receipts(target),
        content_id=content_id,
    )
    if probe_consumers:
        manifest["consumer_receipts"] = consumer_receipts()
    manifest_path = target / MANIFEST_NAME
    _write_bytes(manifest_path, json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8"))
    return {
        "status": "written" if written else "reused",
        "content_id": content_id,
        "directory": str(target),
        "manifest_path": str(manifest_path),
        "required_files": list(GENERATED_FILES),
        "files": digests,
        "written": written,
        "reused": reused,
        "replaced": replaced,
        "manifest": manifest,
        "native_calls": 0,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="owned fixture root")
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="rewrite a file whose bytes do not match the generated content",
    )
    parser.add_argument(
        "--no-consumers", action="store_true", help="skip the Blender/OpenUSD probe receipts"
    )
    args = parser.parse_args(argv)
    receipt = publish_fixture_set(
        args.root, seed=args.seed, overwrite=args.overwrite, probe_consumers=not args.no_consumers
    )
    print(json.dumps(receipt, indent=2, sort_keys=True))
    return 0 if receipt["status"] in {"written", "reused"} else 2


if __name__ == "__main__":
    raise SystemExit(main())

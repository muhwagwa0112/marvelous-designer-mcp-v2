"""Generate the CDWO own-fixture set deterministically; never asks for a fixture (N09).

The command writes only into the given owned root, prints the manifest it wrote, and preserves any
existing generated file unless --overwrite is passed. Native-only parts (avatar mapping, solver
quality) are recorded in the manifest as scope outcomes instead of being requested from a person.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.qualification.fixtures import SEED, generate_owned_fixture_set  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="owned fixture root")
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--overwrite", action="store_true",
                        help="rewrite existing generated files (sources are never touched)")
    args = parser.parse_args(argv)
    manifest = generate_owned_fixture_set(args.root, seed=args.seed, overwrite=args.overwrite)
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

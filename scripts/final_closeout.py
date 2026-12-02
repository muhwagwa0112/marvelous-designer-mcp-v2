"""Prepare candidates, preserve checkpoints, deliver locally, or dispatch an external release."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO))
from scripts.closeout_common import cases_from_suite as cases_from_suite  # noqa: E402
from scripts.closeout_inventory import inventory  # noqa: E402
from scripts.closeout_package import package  # noqa: E402
from scripts.closeout_qualify import qualify  # noqa: E402
from scripts.closeout_release import release, release_local  # noqa: E402
from scripts.closeout_seal import seal  # noqa: E402


class CloseoutParser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(4, f"{self.prog}: invalid input: {message}\n")


def main(argv=None, *, release_controller=None, authorize_controller=None):
    parser = CloseoutParser(description=__doc__)
    parser.add_argument(
        "action", choices=("inventory", "seal", "qualify", "package", "checkpoint", "release")
    )
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument(
        "--environment-root", type=Path, default=REPO.parent / "MarvD-final-environments"
    )
    parser.add_argument("--runtime-manifest", type=Path)
    parser.add_argument(
        "--qt-deployment",
        type=Path,
        help="Observed v4 deployment supplying the exact Qt runtime files",
    )
    parser.add_argument(
        "--with-qt",
        action="store_true",
        help="Include the locked Qt bindings in the sealed candidate",
    )
    parser.add_argument("--execute-owned-native", action="store_true")
    parser.add_argument("--task-results", type=Path)
    parser.add_argument(
        "--submission",
        type=Path,
        help="Full-completion FINAL_SUBMISSION.json; release only, never an approval",
    )
    parser.add_argument(
        "--evidence-root", type=Path, help="Full-completion evidence root; release only"
    )
    parser.add_argument(
        "--external-dispatch",
        action="store_true",
        help=(
            "Require the injected external supervisor; without it release records a local delivery"
        ),
    )
    parser.add_argument(
        "--history-handoff",
        type=Path,
        help="Package a bounded historical delivery without promoting old runs",
    )
    parser.add_argument(
        "--work-order-root",
        type=Path,
        help="Original work-order helpers for requested structural validation",
    )
    parser.add_argument(
        "--candidate-root",
        type=Path,
        help="Newly sealed and installed candidate for historical packaging",
    )
    parser.add_argument(
        "--extra-public-history",
        type=Path,
        help="Hash-bound allowlist of additional public history; never live replay",
    )
    parser.add_argument(
        "--stress-root",
        type=Path,
        help="existing 100-run evidence; reused only when relevant source bytes match",
    )
    args = parser.parse_args(argv)
    if args.with_qt and args.action != "seal":
        parser.error("--with-qt is seal-only")
    if args.with_qt != bool(args.qt_deployment):
        parser.error("--with-qt and --qt-deployment must be supplied together")
    if args.action == "release" and (args.submission is None or args.evidence_root is None):
        parser.error("release requires --submission and --evidence-root")
    if args.action != "release" and (args.submission is not None or args.evidence_root is not None):
        parser.error("--submission and --evidence-root are release-only")
    args.output_root = args.output_root.resolve()
    args.output_root.mkdir(parents=True, exist_ok=True)
    try:
        if args.action == "release":
            # Local delivery is the default path and needs no external service: it
            # binds the submission bytes and reports the locally computed readiness.
            # An injected controller, or an explicit external request, keeps the
            # dispatch path and its external-authorization requirements.
            if (
                args.external_dispatch
                or release_controller is not None
                or authorize_controller is not None
            ):
                return release(
                    args, controller=release_controller, authorize_controller=authorize_controller
                )
            return release_local(args)
        return {
            "inventory": inventory,
            "seal": seal,
            "qualify": qualify,
            "package": package,
            "checkpoint": package,
        }[args.action](args)
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
        print(
            json.dumps(
                {
                    "status": "FAILED",
                    "error": str(exc),
                    "goal_status": "ACTIVE",
                    "product_ready": False,
                }
            )
        )
        return 4


if __name__ == "__main__":
    raise SystemExit(main())

"""Thin CLI over the broker control plane (never starts MD work by itself)."""

from __future__ import annotations

import argparse
import json
import sys

from .broker import control
from .broker.named_pipe import BrokerUnavailable


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="marvd-mcp", description=__doc__)
    parser.add_argument("--root", help="broker state root (default: per-user LOCALAPPDATA)")
    sub = parser.add_subparsers(dest="command", required=True)
    submit = sub.add_parser("submit", help="store a job durably")
    submit.add_argument("--kind", required=True)
    submit.add_argument("--request", default="{}", help="job request as JSON")
    submit.add_argument("--job-id")
    for name in ("status", "cancel"):
        child = sub.add_parser(name)
        child.add_argument("job_id")
    events = sub.add_parser("events")
    events.add_argument("job_id")
    events.add_argument("--after", type=int, default=0)
    worker = sub.add_parser("worker", help="run queued broker jobs (one instance at a time)")
    worker.add_argument("--once", action="store_true", help="process at most one job and exit")
    worker.add_argument("--max-jobs", type=int, default=None)
    worker.add_argument("--poll-seconds", type=float, default=0.5)
    broker_serve = sub.add_parser(
        "broker-serve", help="run the resident broker (pipe + sequential worker)"
    )
    broker_serve.add_argument("--poll-seconds", type=float, default=0.25)
    broker_serve.add_argument("--expected-user-sid", help=argparse.SUPPRESS)
    broker_serve.add_argument("--expected-session-id", type=int, help=argparse.SUPPRESS)
    sub.add_parser("broker-status", help="report the live broker for this state root, if any")
    sub.add_parser("broker-stop", help="ask the live broker to stop")
    register = sub.add_parser("register-fixture", help="register an operator-selected project copy")
    register.add_argument("--deployment", required=True)
    register.add_argument("--project", required=True)
    register.add_argument("--ref", required=True)
    register.add_argument("--allow-installed-outputs", action="store_true")
    usd_normals = sub.add_parser(
        "normalize-usd-normals",
        help="create an explicit USD compatibility copy, preserving the native source",
    )
    usd_normals.add_argument("source", help="absolute path to the existing local USD export")
    args = parser.parse_args(argv)
    root = args.root
    from pathlib import Path

    root_path = Path(root) if root else None
    try:
        if args.command == "normalize-usd-normals":
            from .artifacts.usd_normalization import normalize_usd_normals

            result = normalize_usd_normals(Path(args.source))
        elif args.command == "register-fixture":
            from .fixture_installation import register_project_copy

            result = register_project_copy(
                Path(args.deployment),
                Path(args.project),
                args.ref,
                allow_installed_outputs=args.allow_installed_outputs,
                broker_root=root_path,
            )
        elif args.command == "submit":
            result = control.submit(
                args.kind, json.loads(args.request), job_id=args.job_id, root=root_path
            )
        elif args.command == "status":
            result = control.status(args.job_id, root=root_path)
        elif args.command == "events":
            result = control.events(args.job_id, after=args.after, root=root_path)
        elif args.command == "worker":
            from .broker.store import JobStore
            from .broker.worker import JobWorker

            job_worker = JobWorker(JobStore(root_path))
            if args.once:
                settled = job_worker.run_once()
                result = settled or {"status": "idle"}
            else:
                job_worker.loop(poll_seconds=args.poll_seconds, max_jobs=args.max_jobs)
                result = {"status": "stopped"}
        elif args.command == "broker-serve":
            if args.expected_user_sid is not None or args.expected_session_id is not None:
                if (
                    not args.expected_user_sid
                    or args.expected_session_id is None
                    or args.expected_session_id < 0
                ):
                    raise ValueError("BROKER_WMI_IDENTITY_REQUIRED")
                from .broker.store import broker_root
                from .broker.wmi_launch import prepare_broker_process

                prepare_broker_process(
                    root_path or broker_root(), args.expected_user_sid, args.expected_session_id
                )
            from .broker.service import BrokerService

            service = BrokerService(root_path, poll_seconds=args.poll_seconds)
            try:
                result = service.serve_forever()
            except TimeoutError:
                result = {
                    "status": "already_running",
                    "reason_code": "broker_already_running",
                    "root": str(service.root),
                }
        elif args.command == "broker-status":
            from .broker.client import BrokerClient

            client = BrokerClient(root_path)
            live = client.live()
            result = (
                {"status": "ok", **live}
                if live
                else {"status": "not_running", "root": str(client.root)}
            )
        elif args.command == "broker-stop":
            from .broker.client import BrokerClient

            client = BrokerClient(root_path)
            result = (
                client.shutdown()
                if client.live()
                else {"status": "not_running", "root": str(client.root)}
            )
        else:
            result = control.cancel(args.job_id, root=root_path)
    except (ValueError, LookupError, BrokerUnavailable) as error:
        print(json.dumps({"error": str(error)}))
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

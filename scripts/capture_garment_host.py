"""Collect current MD read-only inputs through the existing MCP server.

This is an executable preparation aid. It does not install a calibration, create
an ownership grant, launch MD, edit a document, export a project, or retry a call.
Run it on the MD Windows host from an environment with this repository installed.
Raw MCP envelopes remain inputs for the server's existing receipt validators;
their file hashes are not native signatures or physical qualification.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import subprocess
import sys
import tempfile
import traceback
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SOURCE_PATHS = (
    "scripts/run_completion_server.py",
    "src/marvd_mcp/server.py",
    "src/marvd_mcp/shared/build_qualification.py",
    "src/marvd_mcp/shared/workflow_results.py",
    "plugin/marvd_mcp_dispatcher.py",
    "plugin/marvd_mcp_v3.py",
)
READ_WORKFLOWS = (
    "runtime_manifest",
    "scene_info",
    "list_patterns",
    "list_fabrics",
    "arrangement_context",
)


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def json_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2) + "\n"
    ).encode("utf-8")


def write_new(path: Path, value: Any) -> dict[str, Any]:
    payload = json_bytes(value)
    with path.open("xb") as stream:
        stream.write(payload)
        stream.flush()
        import os

        os.fsync(stream.fileno())
    return {"path": path.name, "bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}


def source_observation(repo: Path) -> dict[str, Any]:
    files: dict[str, str] = {}
    for relative in SOURCE_PATHS:
        path = repo / relative
        if not path.is_file():
            raise ValueError("REPOSITORY_SOURCE_MISSING:" + relative)
        files[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        head = result.stdout.strip() if result.returncode == 0 else None
        head_observation = "observed" if head else "git_head_unavailable"
    except (OSError, subprocess.TimeoutExpired) as error:
        head = None
        head_observation = type(error).__name__
    return {
        "checkout_head": head,
        "head_observation": head_observation,
        "file_sha256": files,
        "running_dispatcher_matches_checkout": "unverified",
    }


def capture_calls(pid: int, native_timeout: float) -> list[dict[str, Any]]:
    if type(pid) is not int or pid <= 0:
        raise ValueError("POSITIVE_MD_PID_REQUIRED")
    return [{"tool": "md_status", "arguments": {}, "label": "connection"}] + [
        {
            "tool": "md_read",
            "label": workflow,
            "arguments": {"workflow": workflow, "pid": pid, "timeout": native_timeout},
        }
        for workflow in READ_WORKFLOWS
    ]


def decode_result(envelope: dict[str, Any]) -> dict[str, Any] | None:
    value = envelope.get("structuredContent")
    if isinstance(value, dict):
        return value
    for item in envelope.get("content", []):
        if item.get("type") == "text":
            try:
                value = json.loads(item["text"])
            except (KeyError, TypeError, ValueError):
                continue
            if isinstance(value, dict):
                return value
    return None


def continuation_reason(call: dict[str, Any], envelope: dict[str, Any]) -> str | None:
    if envelope.get("isError") is True:
        return "MCP_TOOL_REPORTED_ERROR"
    value = decode_result(envelope)
    if value is None:
        return "MCP_OBJECT_RESULT_REQUIRED"
    if call["tool"] == "md_read":
        # CommonResult.ResultStatus.OK is the only settled success accepted here.
        # A pending/unknown response stays in the saved envelope; it is not retried.
        if value.get("status") != "ok":
            return str(
                value.get("reason_code")
                or value.get("error")
                or value.get("status")
                or "READ_STATUS_UNAVAILABLE"
            )
        if value.get("changed") is True:
            return "READ_REPORTED_DOCUMENT_CHANGE"
    return None


async def collect(args: argparse.Namespace) -> tuple[Path, dict[str, Any]]:
    repo = args.repo.expanduser().resolve(strict=True)
    if not (repo / "pyproject.toml").is_file() or not (repo / "src/marvd_mcp/server.py").is_file():
        raise ValueError("MARVD_REPOSITORY_ROOT_REQUIRED")
    output = args.output_dir.expanduser().resolve()
    if output == repo or repo in output.parents:
        raise ValueError("CAPTURE_OUTPUT_MUST_BE_OUTSIDE_REPOSITORY")
    if output.exists():
        raise ValueError("FRESH_CAPTURE_DIRECTORY_REQUIRED")
    if not 1 <= args.timeout <= 60:
        raise ValueError("CAPTURE_TIMEOUT_MUST_BE_1_TO_60_SECONDS")
    calls = capture_calls(args.pid, args.timeout)
    provenance = source_observation(repo)
    deployment = args.deployment.expanduser().resolve(strict=True) if args.deployment else None
    output.mkdir(parents=True, exist_ok=False)
    started = {
        "capture_format": "md_readonly_capture_v1",
        "capture_id": str(uuid4()),
        "started_at": utc_now(),
        "requested_pid": args.pid,
        "checkout": provenance,
        "deployment": str(deployment) if deployment else None,
        "mode": "deployment_readonly" if deployment else "authoring_readonly",
        "calls": calls,
        "claim_scope": "raw_mcp_read_responses",
        "ownership_verified": False,
        "physical_calibration_verified": False,
        "source_registration_performed": False,
    }
    write_new(output / "capture_started.json", started)
    arguments = [str(repo / "scripts/run_completion_server.py"), "--tool-mode", "compat"]
    if deployment:
        arguments.extend(["--deployment", str(deployment)])
    else:
        arguments.extend(["--runtime", "authoring"])
    parameters = StdioServerParameters(command=sys.executable, args=arguments, cwd=str(repo))
    completed: list[dict[str, Any]] = []
    pending: str | None = None
    stop_reason: str | None = None
    transport_failure: dict[str, Any] | None = None
    stderr_tail = None
    try:
        with tempfile.TemporaryFile(mode="w+b") as stderr:
            try:
                async with (
                    stdio_client(parameters, errlog=stderr) as (read_stream, write_stream),
                    ClientSession(
                        read_stream,
                        write_stream,
                        read_timeout_seconds=timedelta(seconds=args.timeout + 5),
                    ) as session,
                ):
                    await session.initialize()
                    for index, call in enumerate(calls):
                        prefix = f"{index:02d}-{call['label']}"
                        pending = prefix
                        request_file = write_new(
                            output / (prefix + ".request.json"),
                            {
                                "capture_id": started["capture_id"],
                                "sent_at": utc_now(),
                                "tool": call["tool"],
                                "arguments": call["arguments"],
                            },
                        )
                        result = await session.call_tool(call["tool"], call["arguments"])
                        envelope = result.model_dump(mode="json", by_alias=True, exclude_none=True)
                        response_file = write_new(output / (prefix + ".response.json"), envelope)
                        value = decode_result(envelope)
                        completed.append(
                            {
                                "label": call["label"],
                                "request": request_file,
                                "response": response_file,
                                "response_request_id": value.get("request_id")
                                if isinstance(value, dict)
                                else None,
                                "received_at": utc_now(),
                            }
                        )
                        pending = None
                        stop_reason = continuation_reason(call, envelope)
                        if stop_reason is not None:
                            break
            except Exception:
                size = stderr.seek(0, 2)
                stderr.seek(max(0, size - 8192))
                stderr_tail = stderr.read().decode("utf-8", "replace")
                raise
    except Exception as error:
        # Persist the actual failure, including an unacknowledged read. Do not
        # start a second transport, launch MD, change runtime, or resubmit.
        transport_failure = {
            "type": type(error).__name__,
            "detail": "".join(traceback.format_exception(error))[-8192:],
        }
        if stderr_tail is not None:
            transport_failure["server_stderr_tail"] = stderr_tail
        stop_reason = "CAPTURE_TRANSPORT_OR_PERSISTENCE_FAILURE"
    finished = {
        **{
            key: started[key]
            for key in (
                "capture_format",
                "capture_id",
                "requested_pid",
                "claim_scope",
                "ownership_verified",
                "physical_calibration_verified",
                "source_registration_performed",
            )
        },
        "finished_at": utc_now(),
        "capture_state": "collected" if stop_reason is None else "stopped",
        "completed_responses": completed,
        "unacknowledged_step": pending,
        "stop_reason": stop_reason,
        "transport_failure": transport_failure,
        "automatic_retry_performed": False,
        "artifacts_are_native_receipt_authority": False,
        "note": (
            'Resolve signed request IDs through the existing runtime before using any '
            'response as native evidence.'
        ),
    }
    manifest = output / "capture_finished.json"
    write_new(manifest, finished)
    return manifest, finished


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            'Collect six existing read-only MCP tool responses once; make no calibration '
            'or ownership claim.'
        )
    )
    parser.add_argument(
        "--repo", required=True, type=Path, help="Local checkout with its installed dependencies"
    )
    parser.add_argument(
        "--pid", required=True, type=int, help="Currently observed MD PID, never a historical PID"
    )
    parser.add_argument(
        "--output-dir", required=True, type=Path, help="New directory outside the checkout"
    )
    parser.add_argument(
        "--deployment",
        type=Path,
        help="Existing v3 deployment for reads; omission selects authoring",
    )
    parser.add_argument(
        "--timeout", type=float, default=30.0, help="Per-read native timeout, 1 to 60 seconds"
    )
    args = parser.parse_args()
    manifest, result = asyncio.run(collect(args))
    print(
        json.dumps(
            {
                "capture_state": result["capture_state"],
                "manifest": str(manifest),
                "stop_reason": result["stop_reason"],
            },
            ensure_ascii=False,
        )
    )
    return 0 if result["capture_state"] == "collected" else 2


if __name__ == "__main__":
    raise SystemExit(main())

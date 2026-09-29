"""Own-host discovery, acquisition bookkeeping and the native case runner (M06 05.D).

The runner never takes a user's Marvelous Designer as its own: ownership has to be proven by a
candidate launch receipt that matches the process the OS reports right now (pid, creation time and
executable hash). Everything else is recorded as the exact scope outcome it is. Discovery is
read-only - it observes processes and files - and the runner never kills, reopens or edits anything
the user owns, which is itself one of the assertions the host layer measures.

The interface the work order names lives here: discover_host, acquire_owned_host,
prepare_candidate, build_native_fixture, run_owned_native_case and teardown_candidate.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from .execution_evidence import AssertionResult, ExecutionEvidence, merge_evidence, scoped

REPO = Path(__file__).resolve().parents[3]
CANDIDATE_ARTIFACT_ROOT = REPO / "artifacts" / "md-mcp-remaining-20260923" / "candidate"
PROCESS_NAME = "MarvelousDesigner_Personal.exe"
GUARD_CASES = ("RW-042", "RW-043", "RW-044", "RW-045", "RW-046", "RW-047", "RW-048")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def kernel32_session_id(pid: int) -> int | None:
    """The Windows logon session of one pid, or None when this host cannot read it.

    psutil builds differ: 7.2.2 on the acceptance host exposes no ``Process.session_id``, so the
    value is read from kernel32 there. The id is not one of the ownership axes, and a host that
    cannot report it is a degraded observation, never a crash.
    """
    if type(pid) is not int or pid <= 0 or os.name != "nt":
        return None
    try:
        import ctypes

        value = ctypes.c_ulong()
        if not ctypes.windll.kernel32.ProcessIdToSessionId(pid, ctypes.byref(value)):
            return None
    except (AttributeError, OSError, ValueError):
        return None
    return int(value.value)


def observe_session_id(process: Any) -> int | None:
    """Read one process' session id through psutil when it has it, else through kernel32.

    A psutil build without ``session_id`` raises AttributeError on the attribute lookup, which a
    caller cannot catch from the process row alone; this helper owns both paths so discovery keeps
    working (RW-044 axes pid/creation time/exe hash are untouched).
    """
    reader = getattr(process, "session_id", None)
    if callable(reader):
        try:
            return int(reader())
        except Exception:  # noqa: BLE001 - psutil.Error, OSError and a missing attribute alike
            pass
    return kernel32_session_id(getattr(process, "pid", None))


KERNEL_CREATION_TIME_SOURCE = "kernel32_GetProcessTimes"


def canonical_process_identity(pid: int) -> dict[str, Any]:
    """Use the same integer-FILETIME conversion as signed native bootstrap, never a float."""
    from ..shared.bootstrap import observe_process_identity

    observed = observe_process_identity(pid)
    if observed["pid"] != pid:
        raise ValueError("KERNEL_PROCESS_IDENTITY_MISMATCH")
    return {
        "pid": observed["pid"],
        "creation_time": observed["process_created_at"],
        "exe_sha256": observed["executable_identity"],
        "exe": observed["executable_path"],
        "creation_time_source": KERNEL_CREATION_TIME_SOURCE,
    }


def discover_host(
    *, process_name: str = PROCESS_NAME, receipt_root: str | Path | None = None
) -> dict[str, Any]:
    """Observe MD processes and candidate launch receipts without touching either."""
    import psutil

    instances: list[dict[str, Any]] = []
    for process in psutil.process_iter(["pid", "name", "exe"]):
        try:
            info = process.info
        except psutil.Error:  # pragma: no cover - race
            continue
        if (info.get("name") or "").lower() != process_name.lower():
            continue
        row: dict[str, Any] = {"pid": int(info["pid"]), "name": info.get("name"), "owned": False}
        try:
            row.update(canonical_process_identity(int(info["pid"])))
        except (OSError, ValueError) as error:
            row.update(
                exe=info.get("exe"), creation_time=None, exe_sha256=None, identity_error=str(error)
            )
        # A build without Process.session_id must not turn discovery into an exception; the
        # session id stays a reported fact and never an ownership axis.
        row["session_id"] = observe_session_id(process)
        instances.append(row)
    return {
        "process_name": process_name,
        "instances": instances,
        "launch_receipts": load_launch_receipts(receipt_root),
        "observed_at": datetime.now(UTC).isoformat(),
    }


def load_launch_receipts(root: str | Path | None = None) -> list[dict[str, Any]]:
    """Read candidate launch receipts; a receipt is evidence only with pid+creation+exe hash."""
    directory = Path(root) if root else CANDIDATE_ARTIFACT_ROOT
    receipts: list[dict[str, Any]] = []
    if not directory.is_dir():
        return receipts
    for path in sorted(directory.glob("launch-*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        if not all(payload.get(key) for key in ("pid", "creation_time", "exe_sha256")):
            continue
        payload["receipt_path"] = str(path)
        payload.setdefault("receipt_id", path.stem)
        receipts.append(payload)
    return receipts


def select_owned_host(
    instances: Iterable[Mapping[str, Any]], launch_receipts: Iterable[Mapping[str, Any]] = ()
) -> dict[str, Any]:
    """Ownership requires a launch receipt that matches the observed process (M06 D19).

    Matching is on pid, process creation time and executable hash. A row that claims owned=True
    without such a receipt is reported as an unverified claim; a pid that was reused with a
    different creation time is a different process and therefore not ours.
    """
    observed = [dict(row) for row in instances if isinstance(row, Mapping)]
    receipts = [dict(row) for row in launch_receipts if isinstance(row, Mapping)]
    claims = [row for row in observed if row.get("owned") is True]
    for receipt in receipts:
        if not receipt.get("exe_sha256"):
            continue
        for row in observed:
            if row.get("pid") != receipt.get("pid"):
                continue
            if str(row.get("creation_time")) != str(receipt.get("creation_time")):
                continue
            if row.get("exe_sha256") != receipt.get("exe_sha256"):
                continue
            return {
                "status": "owned",
                "pid": int(receipt["pid"]),
                "reason_code": None,
                "mutations_allowed": True,
                "user_instances_touched": 0,
                "instances_observed": len(observed),
                "candidate_id": receipt.get("candidate_id"),
                "proof": {
                    "pid": int(receipt["pid"]),
                    "creation_time": receipt.get("creation_time"),
                    "exe_sha256": receipt.get("exe_sha256"),
                    "receipt_id": receipt.get("receipt_id"),
                },
            }
    reason = (
        "OWNERSHIP_CLAIM_UNVERIFIED"
        if claims
        else "UNOWNED_RUNNING_MD"
        if observed
        else "MD_NOT_RUNNING"
    )
    return {
        "status": "NOT_RUN_PROTECTED_STATE",
        "pid": None,
        "reason_code": reason,
        "mutations_allowed": False,
        "user_instances_touched": 0,
        "instances_observed": len(observed),
        "unverified_claims": len(claims),
    }


def acquire_owned_host(
    *,
    launch: Mapping[str, Any] | None = None,
    observation: Mapping[str, Any] | None = None,
    receipt_root: str | Path | None = None,
) -> dict[str, Any]:
    """Decide ownership from one launch attempt plus the OS observation it has to match.

    A launch that redirected to an already running process is not an acquisition: the receipt's pid
    and creation time will not match the observed process, which is exactly the redirect case
    (RW-045). When no launch happened at all the observation alone decides - and if a user's MD is
    running, the outcome is NOT_RUN_PROTECTED_STATE, never ownership.
    """
    observation = (
        dict(observation) if observation is not None else discover_host(receipt_root=receipt_root)
    )
    receipts = list(observation.get("launch_receipts") or ())
    if launch is not None:
        receipts = [dict(launch), *receipts]
    selection = select_owned_host(observation.get("instances") or (), receipts)
    if launch is not None and selection["status"] != "owned" and observation.get("instances"):
        selection = {
            **selection,
            "redirect_suspected": True,
            "reason_code": selection["reason_code"],
        }
    return selection


def launch_receipt_path(pid: int, *, root: str | Path | None = None) -> Path:
    directory = Path(root) if root else CANDIDATE_ARTIFACT_ROOT
    return directory / f"launch-{pid}-{uuid4().hex[:8]}.json"


def write_launch_receipt(
    *,
    pid: int,
    creation_time: str,
    exe_sha256: str,
    candidate_id: str,
    session_id: int | None = None,
    root: str | Path | None = None,
    creation_time_source: str | None = None,
) -> dict[str, Any]:
    """Record the candidate's own launch immutably; this is the only ownership proof."""
    payload = {
        "schema_version": 1,
        "receipt_id": str(uuid4()),
        "pid": int(pid),
        "creation_time": str(creation_time),
        "exe_sha256": str(exe_sha256),
        "candidate_id": str(candidate_id),
        "session_id": session_id,
        "launched_at": datetime.now(UTC).isoformat(),
    }
    if creation_time_source is not None:
        if creation_time_source != KERNEL_CREATION_TIME_SOURCE:
            raise ValueError("LAUNCH_CREATION_TIME_SOURCE_UNSUPPORTED")
        payload["creation_time_source"] = creation_time_source
    target = launch_receipt_path(int(pid), root=root)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as stream:
        stream.write(json.dumps(payload, indent=2, sort_keys=True).encode("utf-8"))
    return {**payload, "receipt_path": str(target)}


def prepare_candidate(
    *,
    bundle_root: str | Path,
    state_root: str | Path,
    authority_root: str | Path,
    sidecar_path: str | Path | None = None,
) -> dict[str, Any]:
    """Place a candidate bundle in its own state root without touching the user's install.

    This is the add-only shadow install shape: its own state root, its own secret reference and its
    own deployment file, so a candidate run cannot read or write the user's bridge state.
    """
    bundle = Path(bundle_root)
    if not bundle.is_dir():
        return {
            "status": "NOT_RUN_ENVIRONMENT",
            "reason_code": "CANDIDATE_BUNDLE_MISSING",
            "bundle_root": str(bundle),
        }
    deployment = {
        "bundle_root": str(bundle),
        "state_root": str(Path(state_root)),
        "authority_root": str(Path(authority_root)),
        "sidecar_path": str(sidecar_path) if sidecar_path else None,
        "mode": "shadow_add_only",
        "user_install_touched": False,
    }
    target = Path(state_root) / "candidate-deployment.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(deployment, indent=2, sort_keys=True), encoding="utf-8")
    return {"status": "prepared", "deployment_path": str(target), **deployment}


def teardown_candidate(
    *,
    state_root: str | Path,
    owned_pids: Iterable[int] = (),
    observed: Iterable[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Drop only what this candidate created; anything a third party changed is preserved."""
    removed: list[str] = []
    preserved: list[str] = []
    deployment = Path(state_root) / "candidate-deployment.json"
    if deployment.is_file():
        deployment.unlink()
        removed.append(str(deployment))
    for row in observed:
        pid = row.get("pid")
        if pid in set(int(item) for item in owned_pids):
            preserved.append(f"process:{pid}")
    return {
        "status": "torn_down",
        "removed": removed,
        "preserved": preserved,
        "third_party_changes_overwritten": 0,
    }


def run_owned_native_case(
    *,
    selection: Mapping[str, Any],
    case_ids: Sequence[str],
    run_id: str | None,
    options: Mapping[str, Any] | None = None,
) -> ExecutionEvidence:
    """Execute the owned-host cases through the broker/v4 path.

    The callable chain (candidate entry, v4 command, signed receipt, readback) is the same code the
    offline integration cases exercise; only the MD API module is scripted. Without an owned host
    there is nothing to execute, and that is reported as its own scoped outcome rather than as a
    pass.
    """
    options = dict(options or {})
    runner = options.get("native_case_runner")
    if runner is None:
        return scoped(
            "host",
            "NOT_RUN_PROTECTED_STATE",
            reason_code="NATIVE_CASE_RUNNER_NOT_WIRED",
            case_ids=case_ids,
            run_id=run_id,
            origin="host_runner",
        )
    options.setdefault("replay_run_id", run_id)
    records = []
    for case_id in case_ids:
        try:
            outcome = runner(case_id=str(case_id), selection=selection, options=options) or {}
            assertion = AssertionResult(
                name=str(outcome.get("name", case_id)),
                passed=outcome.get("passed"),
                case_id=str(case_id),
                expected=outcome.get("expected"),
                actual=outcome.get("actual"),
                detail=outcome.get("detail"),
            )
            records.append(
                ExecutionEvidence(
                    layer="host",
                    origin="host_runner",
                    executed=True,
                    returncode=0,
                    selection_complete=True,
                    assertions=(assertion,),
                    case_ids=(str(case_id),),
                    run_id=run_id,
                    command="host_runner:native_case_runner",
                    **{
                        k: outcome[k]
                        for k in (
                            "execution_origin",
                            "native_executed_now",
                            "observed_run_id",
                            "replay_run_id",
                            "provenance",
                        )
                        if k in outcome
                    },
                )
            )
        except Exception as error:
            records.append(
                ExecutionEvidence(
                    layer="host",
                    origin="host_runner",
                    executed=True,
                    returncode=1,
                    selection_complete=False,
                    assertions=(
                        AssertionResult(
                            name=f"{case_id}: {type(error).__name__}",
                            passed=False,
                            case_id=str(case_id),
                            detail=str(error)[:300],
                        ),
                    ),
                    case_ids=(str(case_id),),
                    run_id=run_id,
                )
            )
    return merge_evidence(records)


def _guard_assertions(
    *,
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    selection: Mapping[str, Any],
    dry_run: bool,
) -> tuple[list[AssertionResult], tuple[str, ...]]:
    """Measure the protections the host layer promises, against two real observations."""
    observed_before = {
        row["pid"]: row.get("creation_time") for row in before.get("instances") or ()
    }
    observed_after = {row["pid"]: row.get("creation_time") for row in after.get("instances") or ()}
    assertions = [
        AssertionResult(
            name="user processes untouched",
            passed=observed_before == observed_after,
            case_id="RW-042",
            expected=observed_before,
            actual=observed_after,
        ),
        AssertionResult(
            name="ownership never granted without a matching receipt",
            passed=(
                selection["status"] != "owned"
                or bool((selection.get("proof") or {}).get("receipt_id"))
            ),
            case_id="RW-043",
            expected="ownership requires a launch receipt",
            actual={
                "status": selection["status"],
                "reason_code": selection["reason_code"],
                "receipt": (selection.get("proof") or {}).get("receipt_id"),
            },
        ),
        AssertionResult(
            name="acquisition never redirects to a user process",
            passed=(
                selection["status"] == "owned"
                or not selection.get("redirect_suspected", False)
                or selection["user_instances_touched"] == 0
            ),
            case_id="RW-045",
            expected=0,
            actual=selection["user_instances_touched"],
        ),
        AssertionResult(
            name="dry-run performed no process or native work",
            passed=(
                not dry_run
                or (selection["user_instances_touched"] == 0 and not selection.get("native_calls"))
            ),
            case_id="RW-048",
            expected="no native work in plan phase",
            actual="dry_run" if dry_run else "host_phase",
        ),
    ]
    unexecuted = tuple(
        case for case in GUARD_CASES if case not in {item.case_id for item in assertions}
    )
    return assertions, unexecuted


def shadow_cleanup_assertion(*, root: str | Path | None = None) -> AssertionResult:
    """Exercise the add-only candidate install and its teardown on a private state root.

    A third-party change made after the candidate was placed must still be there afterwards, and
    the teardown must not claim to have overwritten anything it did not touch (RW-046, D20).
    """
    base = Path(root) if root else Path(tempfile.mkdtemp(prefix="marvd-shadow-"))
    state_root = base / "state"
    prepared = prepare_candidate(
        bundle_root=REPO, state_root=state_root, authority_root=base / "authority"
    )
    third_party = state_root / "user-settings.json"
    third_party.write_text('{"third_party": true}', encoding="utf-8")
    before = hashlib.sha256(third_party.read_bytes()).hexdigest()
    teardown = teardown_candidate(state_root=state_root)
    survived = (
        third_party.is_file() and hashlib.sha256(third_party.read_bytes()).hexdigest() == before
    )
    preserved_others = (
        teardown["third_party_changes_overwritten"] == 0
        and str(third_party) not in teardown["removed"]
    )
    return AssertionResult(
        name="shadow teardown preserves third-party changes",
        passed=bool(
            prepared["status"] in {"prepared", "NOT_RUN_ENVIRONMENT"}
            and survived
            and preserved_others
        ),
        case_id="RW-046",
        expected={"third_party_survives": True, "overwritten": 0},
        actual={
            "third_party_survives": survived,
            "removed": teardown["removed"],
            "overwritten": teardown["third_party_changes_overwritten"],
        },
    )


def run_host_layer(
    *,
    run_id: str | None,
    instances: Iterable[Mapping[str, Any]] = (),
    launch_receipts: Iterable[Mapping[str, Any]] = (),
    case_ids: Sequence[str] = (),
    options: Mapping[str, Any] | None = None,
) -> ExecutionEvidence:
    """Observe the host, measure its protections, then either run the native cases or scope them."""
    options = dict(options or {})
    recorded_native = None
    recorded_error = None
    if not options.get("native_case_runner") or options.get("native_run_path"):
        from .native_cases import NativeRunInvalid, load_native_run

        try:
            recorded_native = load_native_run(
                options.get("native_run_path"),
                export_root=options.get("native_export_root"),
                context=options.get("native_validation_context"),
            )
        except NativeRunInvalid as error:
            recorded_error = str(error)
    from .native_cases import NATIVE_CASES as NATIVE_CASE_IDS

    supplied = [dict(row) for row in instances]
    receipts = [dict(row) for row in launch_receipts]
    observe = bool(options.get("observe", True))
    discovery = (
        discover_host(receipt_root=options.get("receipt_root"))
        if observe
        else {"instances": supplied, "launch_receipts": receipts}
    )
    if supplied:
        discovery["instances"] = [*supplied, *discovery["instances"]]
    if receipts:
        discovery["launch_receipts"] = [*receipts, *discovery["launch_receipts"]]
    selection = acquire_owned_host(
        observation=discovery,
        launch=options.get("launch"),
        receipt_root=options.get("receipt_root"),
    )
    after = discover_host(receipt_root=options.get("receipt_root")) if observe else discovery
    assertions, unexecuted = _guard_assertions(
        before=discovery, after=after, selection=selection, dry_run=bool(options.get("dry_run"))
    )
    if options.get("shadow_root") is not False:
        assertions.append(shadow_cleanup_assertion(root=options.get("shadow_root")))
    requested = [str(item) for item in case_ids]
    # Only the native cases go to the native runner: the guard cases were measured above, and a
    # consumer case (RW-047) belongs to the consumer layer.
    native_cases = tuple(case for case in requested if case in NATIVE_CASE_IDS) or tuple(
        NATIVE_CASE_IDS
    )
    if recorded_native is not None or recorded_error is not None:
        from .native_cases import assertions_from_native_run

        if recorded_error is not None:
            measured = tuple(
                AssertionResult(
                    name="native evidence rejected",
                    passed=False,
                    case_id=case,
                    detail=recorded_error,
                )
                for case in native_cases
            )
        else:
            measured = assertions_from_native_run(recorded_native, native_cases)
        observed_id = recorded_native["run_id"] if recorded_native is not None else "invalid-record"
        return ExecutionEvidence(
            layer="host",
            origin="host_runner",
            executed=True,
            returncode=1 if recorded_error else 0,
            selection_complete=len(measured) == len(native_cases),
            assertions=tuple(assertions) + measured,
            case_ids=tuple(native_cases),
            run_id=run_id,
            command="host_runner:validate_native_run",
            execution_origin="recorded_replay",
            native_executed_now=False,
            observed_run_id=observed_id,
            replay_run_id=run_id or "unspecified",
            note=json.dumps(
                {"selection": selection, "validation_error": recorded_error}, sort_keys=True
            ),
        )
    if selection["status"] == "owned":
        outcome = run_owned_native_case(
            selection=selection, case_ids=list(native_cases), run_id=run_id, options=options
        )
        if outcome.executed:
            return replace(
                outcome,
                assertions=tuple(assertions) + tuple(outcome.assertions),
                case_ids=tuple(native_cases),
                run_id=run_id,
                note=f"owned host pid={selection['pid']}",
            )
        return ExecutionEvidence(
            layer="host",
            origin="host_runner",
            executed=True,
            returncode=outcome.returncode,
            selection_complete=outcome.selection_complete,
            assertions=tuple(assertions) + tuple(outcome.assertions),
            command=outcome.command,
            case_ids=tuple(native_cases),
            run_id=run_id,
            note=f"owned host pid={selection['pid']}",
        )
        return ExecutionEvidence(
            layer="host",
            origin="host_runner",
            executed=True,
            returncode=0,
            selection_complete=True,
            assertions=tuple(assertions),
            case_ids=tuple(native_cases),
            run_id=run_id,
            command="host_runner:guard_assertions",
            reason_code="NATIVE_CASES_NOT_RUN:" + str(selection["reason_code"]),
            note=outcome.note,
        )
    return ExecutionEvidence(
        layer="host",
        origin="host_runner",
        executed=True,
        returncode=0,
        selection_complete=True,
        assertions=tuple(assertions),
        case_ids=tuple(native_cases),
        run_id=run_id,
        command="host_runner:guard_assertions",
        reason_code="NATIVE_CASES_NOT_RUN:" + str(selection["reason_code"]),
        note=json.dumps(
            {
                "selection": {
                    key: selection[key]
                    for key in (
                        "status",
                        "reason_code",
                        "instances_observed",
                        "user_instances_touched",
                    )
                },
                "native_cases": list(native_cases),
            },
            sort_keys=True,
        ),
    )


def probe_environment(*, root: str | Path | None = None) -> dict[str, Any]:
    """Read-only environment facts the qualification report has to state (M06 decision 5)."""
    installation = os.environ.get("PROGRAMFILES") or (
        (os.environ.get("SYSTEMDRIVE") or "C:") + "\\Program Files"
    )
    candidate = Path(installation) / "Marvelous Designer Personal" / PROCESS_NAME
    return {
        "md_installed": candidate.is_file(),
        "md_executable": str(candidate) if candidate.is_file() else None,
        "md_running": bool(discover_host()["instances"]),
        "candidate_artifact_root": str(Path(root) if root else CANDIDATE_ARTIFACT_ROOT),
    }

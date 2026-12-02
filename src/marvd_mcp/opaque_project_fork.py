"""exact saved-artifact copies and one approved fork-open attempt.

Copying opaque ZPRJ bytes does not prove the live unsaved document was captured,
external dependency closure, or semantic full roundtrip. No original process is
closed and no original document is imported/restored by this module.
"""

import hashlib
import json
import os
from copy import deepcopy
from pathlib import Path, PurePosixPath
from uuid import UUID


def require(value, reason):
    if not value:
        raise ValueError(reason)


def canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def sha(path, *, max_bytes):
    result, size = hashlib.sha256(), 0
    with Path(path).open("rb") as stream:
        while block := stream.read(1024 * 1024):
            size += len(block)
            require(size <= max_bytes, "OPAQUE_ARTIFACT_BYTE_LIMIT")
            result.update(block)
    return result.hexdigest(), size


def _inside(path, root):
    return path == root or root in path.parents


def _relative(value):
    require(
        type(value) is str and "\\" not in value and ":" not in value, "FORK_LOGICAL_PATH_INVALID"
    )
    path = PurePosixPath(value)
    require(
        not path.is_absolute()
        and path.parts
        and all(x not in {".", ".."} for x in path.parts)
        and path.parts[0] not in {".staging", "fork-plan.json", "fork-manifest.json"},
        "FORK_LOGICAL_PATH_INVALID",
    )
    return str(path)


def plan_opaque_fork(
    *, intent_id, project_path, project_sha256, assets, fork_root, protected_roots, max_total_bytes
):
    """Freeze real saved files and declared dependencies; no SDK calls or writes."""
    require(
        str(UUID(intent_id)) == intent_id and type(max_total_bytes) is int and max_total_bytes > 0,
        "FORK_STABLE_INTENT_AND_BYTE_BUDGET_REQUIRED",
    )
    root = Path(fork_root).expanduser().resolve()
    protected = tuple(Path(value).expanduser().resolve() for value in protected_roots)
    require(
        protected and not any(_inside(root, p) or _inside(p, root) for p in protected),
        "FORK_OUTPUT_OVERLAPS_ORIGINAL_PROTECTION",
    )
    project = Path(project_path).resolve(strict=True)
    require(
        project.suffix.lower() == ".zprj" and any(_inside(project, p) for p in protected),
        "FORK_ORIGINAL_PROJECT_SCOPE_REQUIRED",
    )
    supplied = [
        {"path": str(project), "sha256": project_sha256, "logical_path": "sealed/project.zprj"},
        {"path": str(project), "sha256": project_sha256, "logical_path": "work/project.zprj"},
        *assets,
    ]
    files, used, names = [], 0, set()
    for source in supplied:
        path = Path(source["path"]).resolve(strict=True)
        logical = _relative(source["logical_path"])
        require(
            path.is_file() and logical not in names and not _inside(path, root),
            "FORK_SOURCE_OR_LOGICAL_PATH_CONFLICT",
        )
        actual, size = sha(path, max_bytes=max_total_bytes - used)
        require(actual == source["sha256"], "FORK_APPROVED_SAVED_ARTIFACT_CHANGED")
        names.add(logical)
        used += size
        files.append(
            {
                "source_path": str(path),
                "logical_path": logical,
                "sha256": actual,
                "size_bytes": size,
            }
        )
    value = {
        "contract": "opaque_saved_artifact_fork_v1",
        "intent_id": intent_id,
        "fork_root": str(root),
        "protected_roots": list(map(str, protected)),
        "files": files,
        "max_total_bytes": max_total_bytes,
        "source_kind": "saved_file_bytes",
        "dependency_scope": "declared_assets_only",
        "live_unsaved_capture": False,
        "full_semantic_roundtrip_verified": False,
    }
    return {**value, "plan_sha256": digest(value)}


def _check_plan(plan):
    actual = {key: value for key, value in plan.items() if key != "plan_sha256"}
    require(
        plan.get("contract") == "opaque_saved_artifact_fork_v1"
        and plan["plan_sha256"] == digest(actual),
        "FORK_FROZEN_PLAN_CHANGED",
    )
    return Path(plan["fork_root"])


def materialize_opaque_fork(plan, *, authority_root):
    """Reversible file-only work. Owned partial copies may be restarted; MD is not.

    Existing outputs are accepted only when the same retained plan and exact hash
    match. A foreign existing directory or file is never overwritten/adopted.
    """
    from marvd_mcp.atomic import atomic_write_json
    from marvd_mcp.lock import InterProcessLock

    root = _check_plan(plan)
    with InterProcessLock(
        "opaque-fork-" + plan["intent_id"], directory=Path(authority_root) / "locks", timeout=0
    ):
        plan_file = root / "fork-plan.json"
        if root.exists():
            require(
                plan_file.is_file() and json.loads(plan_file.read_bytes()) == plan,
                "FORK_EXISTING_OUTPUT_OWNERSHIP_UNPROVED",
            )
        else:
            root.mkdir(parents=True, exist_ok=False)
            atomic_write_json(plan_file, plan)
        staging = root / ".staging"
        staging.mkdir(exist_ok=True)
        copied = []
        for row in plan["files"]:
            source, target = Path(row["source_path"]), root / _relative(row["logical_path"])
            require(
                not target.is_symlink() and _inside(target.resolve(), root.resolve()),
                "FORK_OUTPUT_ESCAPED_OWNED_ROOT",
            )
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                part = staging / (
                    hashlib.sha256(row["logical_path"].encode()).hexdigest() + ".part"
                )
                require(not part.is_symlink(), "FORK_STAGING_PATH_CHANGED")
                computed, copied_bytes = hashlib.sha256(), 0
                with source.open("rb") as origin, part.open("wb") as destination:
                    before = os.fstat(origin.fileno())
                    while block := origin.read(1024 * 1024):
                        copied_bytes += len(block)
                        require(copied_bytes <= row["size_bytes"], "FORK_SOURCE_SIZE_CHANGED")
                        destination.write(block)
                        computed.update(block)
                    destination.flush()
                    os.fsync(destination.fileno())
                    after = os.fstat(origin.fileno())
                require(
                    (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
                    == (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
                    and copied_bytes == row["size_bytes"]
                    and computed.hexdigest() == row["sha256"],
                    "FORK_SOURCE_CHANGED_DURING_COPY",
                )
                require(not target.exists(), "FORK_DESTINATION_APPEARED")
                # Same owned root/filesystem. No original/source path is written.
                os.replace(part, target)
            actual, size = sha(target, max_bytes=row["size_bytes"])
            require((actual, size) == (row["sha256"], row["size_bytes"]), "FORK_BYTE_COPY_MISMATCH")
            copied.append(
                {
                    "path": str(target),
                    "logical_path": row["logical_path"],
                    "sha256": actual,
                    "size_bytes": size,
                }
            )
        manifest = {
            "contract": "opaque_fork_artifacts_v1",
            "plan_sha256": plan["plan_sha256"],
            "intent_id": plan["intent_id"],
            "artifacts": copied,
            "state": "fork_materialized",
            "opaque_bytes_verified": True,
            "live_unsaved_capture": False,
            "dependency_scope": "declared_assets_only",
            "full_semantic_roundtrip_verified": False,
        }
        atomic_write_json(root / "fork-manifest.json", manifest)
        return manifest


def open_fork_once(
    engine, plan, *, worker_pid, protected_instance, confirmation_token=None, timeout=120.0
):
    """Use the EXISTING Engine open_project approval/checkpoint/import route.

    Install on a dedicated worker host with no writable access to the original,
    or only after the original MD has independently exited. This helper does not
    start a second MD, weaken the launcher guard, or authenticate remote isolation.
    It records one entering attempt; an uncertain call is never submitted again.
    """
    from marvd_mcp.atomic import atomic_write_json
    from marvd_mcp.lock import InterProcessLock

    bridge = engine.context.bridge
    require(
        bridge is not None and bridge.profile_version == 3 and bridge.allow_local_edits,
        "FORK_INSTALLED_APPROVED_WORKER_RUNTIME_REQUIRED",
    )
    root = _check_plan(plan)
    manifest = json.loads((root / "fork-manifest.json").read_bytes())
    require(
        manifest["plan_sha256"] == plan["plan_sha256"]
        and manifest["opaque_bytes_verified"] is True,
        "FORK_MATERIALIZED_SOURCE_REQUIRED",
    )
    artifact = next(
        row for row in manifest["artifacts"] if row["logical_path"] == "work/project.zprj"
    )
    sealed = next(
        row for row in manifest["artifacts"] if row["logical_path"] == "sealed/project.zprj"
    )
    require(
        sha(sealed["path"], max_bytes=sealed["size_bytes"])[0] == sealed["sha256"],
        "FORK_SEALED_BACKUP_CHANGED",
    )
    require(
        sha(artifact["path"], max_bytes=artifact["size_bytes"])[0] == artifact["sha256"],
        "FORK_PROJECT_ARTIFACT_CHANGED",
    )
    workspace = root / "work"
    require(
        any(_inside(workspace.resolve(), Path(value).resolve()) for value in bridge.output_roots)
        and not any(
            _inside((root / "sealed").resolve(), Path(value).resolve())
            or _inside(Path(value).resolve(), (root / "sealed").resolve())
            for value in bridge.output_roots
        ),
        "FORK_OUTPUT_NOT_IN_WORKER_ROOTS",
    )
    state_path = root / "fork-open.json"
    with InterProcessLock(
        "fork-open-" + plan["intent_id"], directory=Path(bridge.authority_root) / "locks", timeout=0
    ):
        if state_path.exists():
            previous = json.loads(state_path.read_bytes())
            require(previous["plan_sha256"] == plan["plan_sha256"], "FORK_OPEN_SCOPE_CHANGED")
            if previous["state"] != "confirmation_required":
                return {
                    "state": "observe_only",
                    "original": previous,
                    "native_call_performed": False,
                }
        # Read an already installed bootstrap receipt. This helper never tries a
        # menu/bootstrap delivery merely to recover an uncertain open attempt.
        from marvd_mcp.native_runtime import NativeSession
        from marvd_mcp.shared.bootstrap import bootstrap_probe
        from marvd_mcp.shared.protocol import InstanceIdentity

        receipt = bootstrap_probe(
            bridge.deployment["sidecar_path"],
            pid=worker_pid,
            wrapper_path=bridge.deployment["wrapper_path"],
            bundle_id=bridge.deployment["bundle_id"],
            expected_wrapper_sha256=bridge.deployment["wrapper_sha256"],
        )
        current = receipt["instance"]
        require(
            current != protected_instance and current["pid"] != protected_instance["pid"],
            "FORK_ORIGINAL_PROCESS_MUST_NOT_BE_TARGETED",
        )
        if state_path.exists():
            require(previous["instance"] == current, "FORK_OPEN_SCOPE_CHANGED")
        session = NativeSession(bridge, InstanceIdentity.from_mapping(current), receipt)
        bridge._sessions[worker_pid] = session
        marker = {
            "contract": "opaque_fork_open_attempt_v1",
            "plan_sha256": plan["plan_sha256"],
            "instance": current,
            "bridge_session_id": bridge.session_id,
            "path": artifact["path"],
            "project_sha256": artifact["sha256"],
            "state": "open_entering",
        }
        # No token means the existing destructive guard can only prepare/issue a
        # confirmation. With a token this marker must precede the effect.
        if confirmation_token is not None:
            atomic_write_json(state_path, marker)
        answer = engine.workflow(
            "open_project",
            {"path": artifact["path"]},
            pid=worker_pid,
            confirmation_token=confirmation_token,
            timeout=timeout,
        )
        if answer.get("status") == "input_required":
            marker["state"] = "confirmation_required"
        elif answer.get("status") == "ok" and answer.get("opened_path") == artifact["path"]:
            marker["state"] = "opened_semantics_unqualified"
        else:
            marker["state"] = "observe_only"
        marker["response"] = deepcopy(answer)
        atomic_write_json(state_path, marker)
        return {
            "state": marker["state"],
            "response": answer,
            "target_scope": "fork_worker_only",
            "full_semantic_roundtrip_verified": False,
        }


def recover_fork_import_receipt(session, plan):
    """Observe authenticated original ImportZprjW only; no new call/approval."""
    from marvd_mcp.shared.protocol import validate_receipt, validate_request

    root = _check_plan(plan)
    marker = json.loads((root / "fork-open.json").read_bytes())
    require(
        marker["plan_sha256"] == plan["plan_sha256"]
        and marker["instance"] == session.instance.to_dict(),
        "FORK_RECOVERY_SCOPE_CHANGED",
    )
    from marvd_mcp.adapters.project import compile_open_project
    from marvd_mcp.shared.call_binding import normalize_call

    operation = compile_open_project(marker["path"])
    expected = normalize_call(operation, session.binding(operation))
    matches = []
    for row in session.coordinator.inventory()["requests"]:
        record = session.coordinator.get_request(row["id"])
        request = record["payload"]
        op = request.get("operation", {})
        if (
            request.get("session_id") != marker["bridge_session_id"]
            or request.get("instance") != marker["instance"]
            or op.get("module") != "import_api"
            or op.get("function") != "ImportZprjW"
            or op.get("capability_id") != expected["capability_id"]
            or canonical(op.get("args")) != canonical(expected["args"])
        ):
            continue
        request = validate_request(request, session.bridge.secret, instance=session.instance)
        if record["receipt"] is None:
            return {
                "state": "observe_only",
                "request_id": row["id"],
                "native_call_performed": False,
            }
        receipt = validate_receipt(record["receipt"], request, session.bridge.secret)
        native = receipt["operation_result"]
        require(
            native.get("api_outcome") == "success"
            and native.get("effect_state") != "unknown"
            and native.get("postcondition_state") == "passed",
            "FORK_IMPORT_OUTCOME_NOT_SETTLED",
        )
        matches.append(
            {
                "request_id": row["id"],
                "request_sha256": digest(request),
                "receipt_sha256": digest(receipt),
                "native_result": native,
            }
        )
    require(len(matches) == 1, "FORK_IMPORT_ORIGINAL_MISSING_OR_AMBIGUOUS")
    return {
        "state": "import_receipt_recovered",
        "source": matches[0],
        "next": "read_current_worker_scope_before_any_new_edit",
        "native_call_performed": False,
        "full_semantic_roundtrip_verified": False,
    }

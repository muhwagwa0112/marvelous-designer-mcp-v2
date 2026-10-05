"""NativeBridge external service and explicit-operator approval CLI.

CLI (interactive terminal only; no --yes and no MCP grant-minting method):
  python -m marvd_mcp.external_runtime grant --deployment DEPLOYMENT.json --action-id UUID

Installed callback bindings additionally declare destinations (exact HTTPS URLs),
paths (explicit request_field/direction/kind/extensions), effects and preconditions.
The server prepares immutable guarded requests before an operator grants consent.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from .external_actions import (
    FixedExecutionContext,
    PreparedExternalActions,
    TrustedApproval,
    action_scope,
)
from .external_plugin import _typed, callback_contract, request_records
from .ipc_v3 import DispatcherClientV3, QueuePaths, _publish
from .policy.paths import PathArgumentSpec, validate_path_arguments
from .secret_store import DPAPISecretStore, protect_current_user_path
from .shared.bootstrap import bootstrap_probe, verify_bundle
from .shared.codec import canonical_bytes, digest, loads, sign, verify
from .shared.config_codec import load_bridge_config, read_secret
from .shared.protocol import InstanceIdentity, iso_time, positive_seconds, strict_uuid, timestamp
from .state.coordinator import InstanceCoordinator
from .state.db import StateConflict, StateDatabase
from .state.prepared import PreparedActionStore, require_secret_free


class LocalApprovalGrants:
    """Read/verify only. Grant creation is isolated in the explicit operator CLI."""

    def __init__(self, root: Path, secret: bytes, *, clock: Callable[[], float] = time.time):
        root = Path(root)
        if not root.is_absolute() or root.name != "external-approvals" or root.parent.name != "v3":
            raise ValueError("ISOLATED_APPROVAL_ROOT_REQUIRED")
        self.root, self.secret, self.clock = root.resolve(), secret, clock

    def path(self, action_id: str) -> Path:
        path = self.root / (strict_uuid(action_id) + ".json")
        if path.is_symlink() or path.resolve().parent != self.root:
            raise StateConflict("APPROVAL_PATH_INVALID")
        return path

    def read_verified(self, scope: dict, evidence: Any = None) -> dict:
        if evidence is not None:
            raise StateConflict("MCP_TOKEN_ECHO_IS_NOT_APPROVAL")
        with self.path(scope["prepared_action_id"]).open("rb") as stream:
            raw = stream.read(65537)
        if len(raw) > 65536:
            raise StateConflict("APPROVAL_GRANT_TOO_LARGE")
        grant = loads(raw)
        if not isinstance(grant, dict) or not verify(grant, self.secret):
            raise StateConflict("APPROVAL_GRANT_SIGNATURE_INVALID")
        payload = scope["payload"]
        expected = {
            "schema_version": 1,
            "kind": "explicit_operator_external_grant",
            "prepared_action_id": scope["prepared_action_id"],
            "action_sha256": scope["action_sha256"],
            "scope_sha256": digest(scope),
            "request_id": scope["request_id"],
            "instance": payload["instance"],
            "document_id": payload["document_id"],
            "session_id": payload["session_id"],
            "config_sha256": payload["config_sha256"],
            "basis": "local_policy",
        }
        if set(grant) != set(expected) | {"approval_id", "issued_at", "expires_at", "signature"}:
            raise StateConflict("APPROVAL_GRANT_FIELDS_INVALID")
        if any(grant[key] != value for key, value in expected.items()):
            raise StateConflict("APPROVAL_GRANT_SCOPE_STALE")
        strict_uuid(grant["approval_id"])
        positive_seconds(grant["issued_at"])
        positive_seconds(grant["expires_at"])
        if not grant["issued_at"] <= self.clock() < grant["expires_at"] <= scope["expires_at"]:
            raise StateConflict("APPROVAL_GRANT_EXPIRED")
        return grant

    def verify(self, scope: dict, evidence: Any = None) -> TrustedApproval:
        grant = self.read_verified(scope, evidence)
        return TrustedApproval(True, grant["approval_id"], "local_policy")


def _write_operator_grant(
    grants: LocalApprovalGrants,
    scope: dict,
    *,
    ttl: float,
    restrict: Callable[[Path], None] = protect_current_user_path,
) -> Path:
    """Private CLI helper, called only after its explicit terminal confirmation."""
    payload = scope["payload"]
    now = grants.clock()
    expiry = min(scope["expires_at"], now + positive_seconds(ttl))
    if expiry <= now:
        raise StateConflict("PREPARED_ACTION_EXPIRED")
    grant = {
        "schema_version": 1,
        "kind": "explicit_operator_external_grant",
        "approval_id": str(uuid4()),
        "prepared_action_id": scope["prepared_action_id"],
        "action_sha256": scope["action_sha256"],
        "scope_sha256": digest(scope),
        "request_id": scope["request_id"],
        "instance": payload["instance"],
        "document_id": payload["document_id"],
        "session_id": payload["session_id"],
        "config_sha256": payload["config_sha256"],
        "basis": "local_policy",
        "issued_at": now,
        "expires_at": expiry,
    }
    grant["signature"] = sign(grant, grants.secret)
    grants.root.mkdir(parents=True, exist_ok=True)
    restrict(grants.root)
    path = grants.path(scope["prepared_action_id"])
    _publish(path, grant, max_bytes=65536)  # No replacement or renewal behind the operator.
    restrict(path)
    return path


def _wire_secrets(value: Any, annotation: str, *, allowed: bool) -> set[str]:
    if type(value) is dict and set(value) == {"secret_ref"}:
        handle = value["secret_ref"]
        prefix = "secret://marvd-v3/"
        if not allowed or type(handle) is not str or not handle.startswith(prefix):
            raise StateConflict("SECRET_REFERENCE_NOT_ALLOWED")
        strict_uuid(handle[len(prefix) :])
        return {handle}
    found = set()
    if annotation == "dict[str,str]" and type(value) is dict:
        for key, child in value.items():
            if type(key) is not str:
                raise StateConflict("CALLBACK_MAP_KEY_INVALID")
            found.update(_wire_secrets(child, "str", allowed=allowed))
    elif annotation in {"list[str]", "list[int]"} and type(value) is list:
        for child in value:
            found.update(_wire_secrets(child, annotation[5:-1], allowed=allowed))
    else:
        _typed(value, annotation)
    return found


def _destinations(records: list[dict], contract: dict, binding: dict) -> Any:
    allowed = binding.get("destinations")
    if type(allowed) is not list or not allowed:
        raise StateConflict("EXPLICIT_EXTERNAL_DESTINATIONS_REQUIRED")
    values = []
    for fields in records:
        value = fields[contract["destination_field"]]
        if type(value) is not str:
            raise StateConflict("EXTERNAL_DESTINATION_INVALID")
        url = urlsplit(value)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
            or value not in allowed
        ):
            raise StateConflict("EXTERNAL_DESTINATION_NOT_APPROVED")
        values.append(value)
    return values[0] if binding["callback_mode"] == "single" else values


def _scope_paths(bridge, records: list[dict], binding: dict) -> list[dict]:
    specs = binding.get("paths")
    if type(specs) is not list:
        raise StateConflict("EXPLICIT_EXTERNAL_PATH_ROLES_REQUIRED")
    converted = []
    for spec in specs:
        if type(spec.get("request_field")) is not str or spec.get("direction") not in {
            "input",
            "output",
        }:
            raise StateConflict("EXTERNAL_PATH_ROLE_INVALID")
        if spec["direction"] == "output" and "file_write" not in binding["effects"]:
            raise StateConflict("FILE_WRITE_EFFECT_REQUIRED")
        converted.append(
            PathArgumentSpec(
                spec["request_field"],
                None,
                spec["direction"],
                spec.get("kind", "file"),
                tuple(spec.get("extensions", ())),
                spec.get("required", True),
            )
        )
    output = []
    for fields in records:
        paths = validate_path_arguments(
            tuple(converted),
            [],
            fields,
            output_roots=bridge.output_roots,
            reserved_roots=(bridge.root, bridge.bundle_root, bridge.deployment_path.parent),
        )
        if any(item["host_state"] != "observed" for item in paths):
            raise StateConflict("EXTERNAL_HOST_PATHS_UNOBSERVED")
        output.extend(paths)
    return output


class _NativeExternalService(PreparedExternalActions):
    def prepare_action(
        self,
        operation: dict,
        *,
        outputs: list | None = None,
        destination: Any = None,
        plan_sha256: str | None = None,
        secret_handles: list[dict] | None = None,
        ttl: float = 300,
        action_id: str | None = None,
    ) -> dict:
        operation = loads(require_secret_free(operation))
        if "__marvd_guard_v3" in operation.get("kwargs", {}):
            raise StateConflict("CALLER_GUARD_FORBIDDEN")
        self._identity()
        binding = self.bindings.get(operation["capability_id"])
        if not binding:
            raise StateConflict("EXTERNAL_PROFILE_UNAVAILABLE")
        contract = callback_contract(binding)
        records = request_records(operation, contract)
        referenced = set()
        for fields in records:
            for name, value in fields.items():
                if name != contract["method_field"]:
                    referenced.update(
                        _wire_secrets(
                            value,
                            contract["__fields__"]["request"][name],
                            allowed=name in contract["secret_fields"],
                        )
                    )
        supplied = secret_handles or []
        if len({item["handle"] for item in supplied}) != len(supplied) or referenced != {
            item["handle"] for item in supplied
        }:
            raise StateConflict("PREPARED_SECRET_HANDLES_MISMATCH")
        actual_destination = _destinations(records, contract, binding)
        actual_paths = _scope_paths(self._native_session.bridge, records, binding)
        if destination is not None and destination != actual_destination:
            raise StateConflict("EXTERNAL_DESTINATION_SCOPE_MISMATCH")
        if outputs is not None and outputs != actual_paths:
            raise StateConflict("EXTERNAL_PATH_SCOPE_MISMATCH")
        operation["kwargs"]["__marvd_guard_v3"] = {"project_path": self._fixed_project_path}
        return super().prepare_action(
            operation,
            outputs=actual_paths,
            destination=actual_destination,
            plan_sha256=plan_sha256,
            secret_handles=supplied,
            ttl=ttl,
            action_id=action_id,
        )

    def authorize_action(self, action_id: str, evidence: Any = None) -> dict:
        return super().authorize_action(action_id, evidence)

    def submit(self, action_id: str, *, timeout: float = 120) -> dict:
        action = self.store.get(action_id)
        if action.state in {"submitting", "submitted", "unknown", "observed", "rejected"}:
            return self.resume_observation(action_id)
        # A grant can expire after DB authorization; recheck it before publication.
        self._grants.verify(action_scope(action))
        return super().submit(action_id, timeout=timeout)


class _GrantBoundClient(DispatcherClientV3):
    """Recheck the operator grant at publication and bind its expiry into the wire."""

    def submit_v3(self, request: dict, owner_token: str, *, timeout: float) -> dict:
        action = PreparedActionStore(self.coordinator.database).get(request["prepared_action_id"])
        grant = self.grants.read_verified(action_scope(action))
        deadline = min(timestamp(request["deadline_at"]), grant["expires_at"])
        encoded_deadline = iso_time(deadline)
        if timestamp(encoded_deadline) > deadline:
            # datetime rounds to microseconds; never round an approval upward.
            encoded_deadline = iso_time(deadline - 0.000001)
        deadline = timestamp(encoded_deadline)
        remaining = deadline - self.clock()
        if remaining <= 0:
            raise StateConflict("APPROVAL_GRANT_EXPIRED_BEFORE_PUBLICATION")
        bounded = loads(canonical_bytes(request))
        bounded["deadline_at"] = encoded_deadline
        bounded["signature"] = sign(bounded, self.secret)
        return super().submit_v3(bounded, owner_token, timeout=min(timeout, remaining))


def create_external_service(session) -> PreparedExternalActions:
    """Connect an actual NativeSession; no service API can issue an approval grant."""
    bridge = session.bridge
    if getattr(bridge, "profile_version", 3) != 3:
        raise StateConflict("EXTERNAL_V4_ADAPTER_UNAVAILABLE")
    instance = session.instance
    if not isinstance(instance, InstanceIdentity):
        raise StateConflict("BOOTSTRAPPED_NATIVE_SESSION_REQUIRED")
    scene = session.read("scene_info")
    project = scene.get("project_path") if type(scene) is dict else None
    if type(project) is not str or not project or not Path(project).is_absolute():
        raise StateConflict("OBSERVED_SAVED_PROJECT_REQUIRED")
    if session._path_observed and session._active_path != project:
        raise StateConflict("DOCUMENT_TARGET_STALE")
    fixed_document = session.document_id
    context = FixedExecutionContext(
        instance, fixed_document, bridge.session_id, bridge.config_sha256
    )
    store = PreparedActionStore(bridge.database)
    coordinator = InstanceCoordinator(bridge.database)
    grants = LocalApprovalGrants(bridge.root / "external-approvals", bridge.secret)
    secrets = DPAPISecretStore(bridge.root / "secrets-v3")
    bindings = {
        key: loads(canonical_bytes(value))
        for key, value in bridge.bindings.items()
        if "callback_contract" in value
    }

    def live_context():
        deployment = bridge.deployment
        receipt = bootstrap_probe(
            deployment["sidecar_path"],
            pid=instance.pid,
            wrapper_path=deployment["wrapper_path"],
            bundle_id=deployment["bundle_id"],
            expected_instance=instance.to_dict(),
            expected_wrapper_sha256=deployment["wrapper_sha256"],
        )
        if session.document_id != fixed_document or session.instance != instance:
            raise StateConflict("EXTERNAL_DOCUMENT_IDENTITY_STALE")
        observed = session.read("scene_info")
        if (
            type(observed) is not dict
            or type(observed.get("project_path")) is not str
            or Path(observed["project_path"]).resolve() != Path(project).resolve()
        ):
            raise StateConflict("EXTERNAL_PROJECT_GUARD_STALE")
        return InstanceIdentity.from_mapping(receipt["instance"]), session.document_id

    def scope_validator(binding, operation, outputs, destination):
        contract = callback_contract(binding)
        records = request_records(operation, contract)
        return (
            destination == _destinations(records, contract, binding)
            and outputs == _scope_paths(bridge, records, binding)
            and operation["kwargs"].get("__marvd_guard_v3") == {"project_path": project}
        )

    def preconditions(binding, operation):
        # Only directly measured predicates are declared. Other required predicates
        # need a trusted version-specific observer registered on this NativeBridge.
        observed = {"destination_approved", "project_guard_observed"}
        provider = bridge.observation_adapters.get("external_preconditions")
        if provider is not None:
            observed.update(provider(session, binding, operation))
        return tuple(observed)

    client = _GrantBoundClient(
        QueuePaths(bridge.root / "queue", instance),
        coordinator,
        secret=bridge.secret,
        trigger=lambda request_id, budget: session.ui.invoke_dispatcher(
            request_id, timeout=min(8.0, budget)
        ),
        clock=time.time,
        monotonic=time.monotonic,
        sleep=time.sleep,
    )
    client.grants = grants
    service = _NativeExternalService(
        context=context,
        store=store,
        coordinator=coordinator,
        client=client,
        bindings=bindings,
        live_context=live_context,
        scope_validator=scope_validator,
        preconditions=preconditions,
        approval_verifier=grants.verify,
        secret_metadata=secrets.describe,
        checkpoint=lambda: session.checkpoint({}),
        writer=session.writer,
    )
    service._native_session, service._fixed_project_path, service._grants = session, project, grants
    return service


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Issue an operator-reviewed local external-action grant"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    grant = commands.add_parser("grant")
    grant.add_argument("--deployment", required=True, type=Path)
    grant.add_argument("--action-id", required=True)
    grant.add_argument("--ttl", type=float, default=120)
    args = parser.parse_args(argv)
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise SystemExit("Explicit operator terminal required; piped/MCP approval is unavailable")
    deployment = loads(args.deployment.read_bytes())
    config = load_bridge_config(deployment["sidecar_path"])
    verify_bundle(Path(deployment["wrapper_path"]).parent, deployment["bundle_id"])
    from .bundle import compute_server_bundle_digest

    if compute_server_bundle_digest() != config["server_bundle_sha256"]:
        raise SystemExit("Running server code does not match the installed bundle")
    root = Path(config["state_root"])
    database_path = root / "state-v3.sqlite3"
    if not database_path.is_file():
        raise SystemExit("Prepared-action database is missing")
    database = StateDatabase(database_path, clock=time.time)
    action = PreparedActionStore(database).get(args.action_id)
    if action.state != "prepared":
        raise SystemExit("Only a prepared, unsubmitted action can receive a new grant")
    scope = action_scope(action)
    bootstrap_probe(
        deployment["sidecar_path"],
        pid=scope["payload"]["instance"]["pid"],
        wrapper_path=deployment["wrapper_path"],
        bundle_id=deployment["bundle_id"],
        expected_instance=scope["payload"]["instance"],
        expected_wrapper_sha256=deployment["wrapper_sha256"],
    )
    print(require_secret_free(scope).decode("utf-8"), file=sys.stderr)
    confirmation = "approve " + action.id + " " + action.action_hash
    print(
        "After reviewing destination, operation, paths and target, type:\n" + confirmation,
        file=sys.stderr,
    )
    if input().strip() != confirmation:
        raise SystemExit("Approval not issued")
    grants = LocalApprovalGrants(root / "external-approvals", read_secret(config))
    path = _write_operator_grant(grants, scope, ttl=args.ttl)
    print("Operator grant written: " + str(path))


if __name__ == "__main__":
    main()

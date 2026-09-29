"""Append-only measured evidence; support and execution verification are separate."""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any

from .shared.codec import canonical_bytes, digest, loads, sign, verify
from .shared.protocol import sha256, validate_receipt, validate_request
from .state.prepared import require_secret_free

KEY_FIELDS = {
    "repo_commit",
    "server_sha256",
    "plugin_sha256",
    "config_sha256",
    "contract_sha256",
    "fixture_sha256",
    "dependency_sha256",
    "md_build",
    "external_python",
    "embedded_python",
    "instance_generation",
    "source_scope",
}
LAYERS = {
    "package",
    "offline_unit",
    "offline_integration",
    "windows_host",
    "md_fixture",
    "consumer",
}

# The key carries two kinds of field. Deployment identity - which commit, bundle, config, fixture
# and scope produced the measurement - decides whether a record is current for a support profile.
# The remaining two bind one record to the request it measured: the deployment issues a separate
# contract digest per capability and the plugin nonce changes with the live session. Keeping those
# two in the identity would scatter one deployment's live evidence across as many keys as it has
# capabilities (measured: 12 distinct contract digests in a 100-request journal), so no profile gate
# could ever aggregate it. Contract and session are still recorded per record and still checked
# against the recorded request.
IDENTITY_FIELDS = frozenset(KEY_FIELDS) - {"contract_sha256", "instance_generation"}


def identity_digest(key: dict[str, Any]) -> str:
    return digest({name: key[name] for name in sorted(IDENTITY_FIELDS)})


# The evidence key contains the source scope, so two recorders that default to different scope
# strings silently produce two keys for the same deployment (this happened twice and forced a
# re-record). Every work-order recorder imports this constant instead of carrying its own text;
# change it in one place when a new evidence scope is deliberately started.
DEFAULT_SOURCE_SCOPE = (
    "sewing-multipoint-1 deployment evidence: offline acceptance cases measured by their dedicated "
    "tests, contract and store cases mapped to existing tests, and Windows host checks on this "
    "worktree"
)


class EvidenceStore:
    def __init__(self, root: Path, secret: bytes):
        self.root, self.secret = Path(root), secret

    def _append(self, value: dict[str, Any]) -> dict[str, Any]:
        value = {**value, "id": str(uuid.uuid4())}
        require_secret_free(value)
        value["signature"] = sign(value, self.secret)
        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / (value["id"] + ".json")).open("xb") as stream:
            stream.write(canonical_bytes(value))
            stream.flush()
            os.fsync(stream.fileno())
        return value

    def record_evidence(
        self,
        *,
        key: dict[str, Any],
        case_ids: list[str],
        layer: str,
        execution_state: str,
        evidence_origin: str,
        commands: list[str],
        assertions: list[dict[str, Any]],
        artifacts: list[dict[str, Any]],
        request: dict[str, Any] | None = None,
        receipt: dict[str, Any] | None = None,
        native_secret: bytes | None = None,
        native_calls_count: int = 0,
        unverified: list[str] | None = None,
    ) -> dict[str, Any]:
        if set(key) != KEY_FIELDS or layer not in LAYERS:
            raise ValueError("EVIDENCE_KEY_OR_LAYER_INVALID")
        if execution_state not in {"not_run", "blocked", "failed", "verified"}:
            raise ValueError("EVIDENCE_STATE_INVALID")
        if (
            type(case_ids) is not list
            or not case_ids
            or any(type(case) is not str for case in case_ids)
            or len(set(case_ids)) != len(case_ids)
            or type(native_calls_count) is not int
            or native_calls_count < 0
        ):
            raise ValueError("EVIDENCE_SCOPE_INVALID")
        catalog = loads(
            (Path(__file__).parent / 'data/work_order_acceptance_cases.json').read_bytes()
        )
        case_layers = {case['id']: case['level'] for case in catalog['cases']}
        if any(case_layers.get(case) != layer for case in case_ids):
            raise ValueError('EVIDENCE_CASE_LAYER_MISMATCH')
        allowed_origins = {
            "package": {"package_check"},
            "offline_unit": {"synthetic", "scripted", "host_observation"},
            "offline_integration": {"scripted", "host_observation"},
            "windows_host": {"host_observation"},
            "md_fixture": {"md_native"},
            "consumer": {"host_observation"},
        }
        if evidence_origin not in allowed_origins[layer]:
            raise ValueError("EVIDENCE_ORIGIN_MISMATCH")
        native_axes = None
        if execution_state == "verified":
            if (
                not commands
                or not assertions
                or any(item.get("passed") is not True for item in assertions)
            ):
                raise ValueError("VERIFIED_REQUIRES_MEASURED_ASSERTIONS")
            for name in KEY_FIELDS:
                if name.endswith("sha256") and key[name] is not None:
                    sha256(key[name])
            if layer == "md_fixture":
                if request is None or receipt is None or native_secret is None:
                    raise ValueError("NATIVE_RECEIPT_REQUIRED")
                validate_request(request, native_secret)
                validate_receipt(receipt, request, native_secret)
                outcome = receipt["operation_result"]
                if outcome["evidence_origin"] != "md_native" or native_calls_count < 1:
                    raise ValueError("NATIVE_EXECUTION_REQUIRED")
                if any(key[name] is None for name in KEY_FIELDS):
                    raise ValueError("NATIVE_EVIDENCE_KEY_INCOMPLETE")
                if (
                    key['config_sha256'] != request['config_sha256']
                    or key['contract_sha256'] != request['contract_sha256']
                    or key['instance_generation'] != request['instance']['plugin_session_nonce']
                ):
                    raise ValueError('NATIVE_EVIDENCE_SCOPE_MISMATCH')
                native_axes = {
                    name: outcome[name]
                    for name in (
                        'transport_state',
                        'api_outcome',
                        'postcondition_state',
                        'effect_state',
                        'native_started',
                        'reason_code',
                    )
                }
        return self._append(
            {
                "kind": "evidence",
                "key": key,
                "key_sha256": digest(key),
                "case_ids": case_ids,
                "layer": layer,
                "execution_state": execution_state,
                "evidence_origin": evidence_origin,
                "commands": commands,
                "assertions": assertions,
                "artifacts": artifacts,
                "native_calls_count": native_calls_count,
                "request_id": request.get("request_id") if request else None,
                "receipt_sha256": digest(receipt) if receipt else None,
                "native_axes": native_axes,
                "unverified": unverified or [],
            }
        )

    def invalidate_evidence(self, evidence_ids: list[str], reason: str) -> dict[str, Any]:
        if not evidence_ids or not reason:
            raise ValueError("Invalidation must identify affected evidence and cause")
        return self._append(
            {"kind": "invalidation", "evidence_ids": evidence_ids, "reason": reason}
        )

    def records(self) -> list[dict[str, Any]]:
        values = []
        for path in sorted(self.root.glob("*.json")):
            value = loads(path.read_bytes())
            if not isinstance(value, dict) or not verify(value, self.secret):
                raise ValueError("EVIDENCE_SIGNATURE_REJECTED")
            values.append(value)
        return values


def _cases(first: int, last: int) -> set[str]:
    return {f"AC-{number:03d}" for number in range(first, last + 1)}


# Required cases stay explicit; an unavailable advanced profile never changes the core denominator.
PROFILE_CASES = {
    "core_readonly": _cases(1, 19) | {"AC-020", "AC-021", "AC-025", "AC-085", "AC-087"},
    "first_edit": _cases(1, 19) | _cases(20, 50) | _cases(52, 64) | {"AC-084", "AC-085", "AC-087"},
    "static_export": _cases(75, 79) | {"AC-028", "AC-029", "AC-030", "AC-033", "AC-035", "AC-039"},
    "pattern_sewing": _cases(65, 69) | {"AC-059", "AC-062", "AC-064"},
    "simulation": _cases(70, 74) | {"AC-059", "AC-062", "AC-064"},
    "animation": _cases(70, 83),
    "advanced_external": {
        "AC-045",
        "AC-046",
        "AC-047",
        "AC-048",
        "AC-049",
        "AC-050",
        "AC-051",
        "AC-084",
        "AC-085",
        "AC-086",
        "AC-087",
        "AC-088",
    },
}


def evaluate_profile_gate(
    profile: str, records: list[dict[str, Any]], *, current_key: dict[str, Any]
) -> dict[str, Any]:
    required = PROFILE_CASES[profile]
    catalog = loads(
        (Path(__file__).parent / "data" / "work_order_acceptance_cases.json").read_bytes()
    )
    case_layers = {case["id"]: case["level"] for case in catalog["cases"]}
    invalidated = {
        identifier
        for record in records
        if record.get("kind") == "invalidation"
        for identifier in record["evidence_ids"]
    }
    matched: dict[str, list[dict[str, Any]]] = {case: [] for case in required}
    stale = set()
    for record in records:
        if record.get("kind") != "evidence":
            continue
        cases = set(record["case_ids"]) & required
        if record["id"] in invalidated or identity_digest(record["key"]) != identity_digest(
            current_key
        ):
            stale.update(cases)
            continue
        for case in cases:
            if record["layer"] == case_layers[case]:
                matched[case].append(record)
    states = {}
    for case, evidence in sorted(matched.items()):
        observed = {row["execution_state"] for row in evidence}
        # A conflicting failure must be resolved, not hidden behind another passing receipt.
        states[case] = (
            "failed"
            if "failed" in observed
            else "verified"
            if "verified" in observed
            else "blocked"
            if "blocked" in observed
            else "stale"
            if case in stale
            else "not_run"
        )
    return {
        "profile": profile,
        "ready": all(state == "verified" for state in states.values()),
        "cases": states,
        "required_count": len(required),
        "verified_count": sum(state == "verified" for state in states.values()),
        "note": "Scoped evidence records are not an independent correctness proof.",
    }

"""Broker-owned execution policy: a request value never grants authority (N00 / 03.5, D038).

The work order freezes the job-kind allowlist, the fixture requirement for every mutation and the
rule that ``allow_local_edits``-style booleans are deprecated. This module turns those into one
resolver that answers "may this job run, and with which grant", or refuses with a machine reason
code before any native work starts. The legacy operational profile is untouched: only the candidate
profile receives a new grant, and a mutation under the production profile is refused here.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

JOB_KINDS = ("broker.selftest", "domain.read", "domain.plan", "domain.recipe", "domain.export",
             "domain.simulation", "domain.animation", "domain.advanced", "recovery.inspect",
             "qualification.fixture")
READ_ONLY_JOB_KINDS = ("broker.selftest", "domain.read", "recovery.inspect")
MUTATION_JOB_KINDS = tuple(kind for kind in JOB_KINDS if kind not in READ_ONLY_JOB_KINDS)
DEPRECATED_AUTHORITY_FIELDS = ("allow_local_edits", "allow_local_restore")
INDEX_FIELDS = ("pattern_index", "fabric_index")
ALLOWED_REQUEST_FIELDS = frozenset({
    "deployment", "pid", "domain", "profile_id", "payload", "workflows", "max_calls",
    "compute_budget_seconds", "edits", "output_path", "execution_policy_id", "owned_fixture_ref",
    "pattern_index", "pattern_name", "fabric_index", "fabric_name", "kind", "name", "scope",
    "fabric_ref", "pattern_ref", "request_id", "document_session_ref", "sleep_seconds",
    "plan_id", "approval_sha256",
})
DEFAULTS_PATH = Path(__file__).resolve().parents[1] / "data" / "cdwo" / "DEFAULTS.json"
INSTALLATION_POLICY_FILE = "installation_policy.json"
FIXTURES_DIRECTORY = "fixtures"
FIXTURE_MANIFEST_FILE = "manifest.json"
PACKAGE_ID = "MD-MCP-CDWO-20260922-r1"
CANDIDATE_PROFILE = "candidate"
PRODUCTION_PROFILE = "production"


class PolicyDenied(RuntimeError):
    """Refusal with a machine reason code; recorded as a failure, never as a question."""

    def __init__(self, reason_code: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code


@dataclass(frozen=True)
class ExecutionPolicy:
    policy_id: str
    job_kind: str
    profile: str
    mutation: bool
    fixture_ref: str | None
    fixture_manifest_sha256: str | None
    document_session_ref: str | None
    allowed_output_roots: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {"policy_id": self.policy_id, "job_kind": self.job_kind, "profile": self.profile,
                "mutation": self.mutation, "fixture_ref": self.fixture_ref,
                "fixture_manifest_sha256": self.fixture_manifest_sha256,
                "document_session_ref": self.document_session_ref,
                "allowed_output_roots": list(self.allowed_output_roots)}


def defaults() -> dict[str, Any]:
    return json.loads(DEFAULTS_PATH.read_text(encoding="utf-8"))


def default_installation_policy() -> dict[str, Any]:
    """The broker-owned default grant: allowlisted kinds, no fixture, no output roots."""
    return {"schema_version": 1, "package_id": PACKAGE_ID, "policy_id": "cdwo-candidate-default",
            "work_order_id": PACKAGE_ID, "allowed_job_kinds": list(JOB_KINDS),
            "allowed_output_roots": [], "fixtures": {},
            "note": "broker-owned installation policy; request values never create authority"}


def load_installation_policy(root: Path, *, write_default: bool = True) -> dict[str, Any]:
    """Read the broker-owned policy for one broker root, creating the default once if absent."""
    path = Path(root) / INSTALLATION_POLICY_FILE
    if path.is_file():
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or not payload.get("policy_id"):
            raise ValueError("INSTALLATION_POLICY_INVALID")
        return payload
    payload = default_installation_policy()
    if write_default:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return payload


def fixture_directory(root: Path, ref: str) -> Path:
    return Path(root) / FIXTURES_DIRECTORY / ref


def record_owned_fixture(root: Path, ref: str, manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Register one work-order-owned fixture: manifest file plus its policy entry.

    The manifest is what the policy resolver re-reads, so a request cannot point at an unregistered
    path or claim a hash the broker never recorded.
    """
    if not isinstance(ref, str) or not ref:
        raise ValueError("FIXTURE_REF_REQUIRED")
    for key in ("work_order_id", "owner", "canonical_path", "sha256", "staging_root"):
        if not manifest.get(key):
            raise ValueError("FIXTURE_MANIFEST_INCOMPLETE:" + key)
    directory = fixture_directory(root, ref)
    directory.mkdir(parents=True, exist_ok=True)
    payload = dict(manifest)
    (directory / FIXTURE_MANIFEST_FILE).write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    policy = load_installation_policy(root)
    fixtures = dict(policy.get("fixtures") or {})
    fixtures[ref] = {key: payload[key] for key in
                     ("work_order_id", "owner", "canonical_path", "sha256", "staging_root")}
    policy["fixtures"] = fixtures
    (Path(root) / INSTALLATION_POLICY_FILE).write_text(
        json.dumps(policy, indent=2, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    return payload


def load_fixture_manifest(root: Path, ref: str) -> dict[str, Any] | None:
    path = fixture_directory(root, ref) / FIXTURE_MANIFEST_FILE
    if not path.is_file():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload if isinstance(payload, dict) else None


def _under(path: str, roots: tuple[str, ...]) -> bool:
    from os.path import normcase
    from pathlib import Path as _Path

    try:
        candidate = _Path(path).resolve()
    except (OSError, ValueError):
        return False
    for root in roots:
        try:
            if normcase(str(candidate)).startswith(normcase(str(_Path(root).resolve()))):
                return True
        except (OSError, ValueError):
            continue
    return False


def resolve_execution_policy(*, job_kind: str, request: Mapping[str, Any],
                             installation_policy: Mapping[str, Any],
                             fixture_manifest: Mapping[str, Any] | None = None,
                             profile: str = CANDIDATE_PROFILE) -> ExecutionPolicy:
    """Resolve the grant for one job or raise :class:`PolicyDenied` before any native work."""
    if job_kind not in JOB_KINDS:
        raise PolicyDenied("UNKNOWN_JOB_KIND")
    if not isinstance(request, Mapping):
        raise PolicyDenied("REQUEST_NOT_AN_OBJECT")
    if profile not in (CANDIDATE_PROFILE, PRODUCTION_PROFILE):
        raise PolicyDenied("PROFILE_UNKNOWN")
    if any(field in request for field in DEPRECATED_AUTHORITY_FIELDS):
        raise PolicyDenied("DEPRECATED_AUTHORITY_FIELD")
    unknown = sorted(set(request) - ALLOWED_REQUEST_FIELDS)
    if unknown:
        raise PolicyDenied("REQUEST_FIELD_UNEXPECTED:" + ",".join(unknown))
    for field in INDEX_FIELDS:
        value = request.get(field)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
            raise PolicyDenied("REQUEST_VALUE_INVALID:" + field)
    mutation = job_kind in MUTATION_JOB_KINDS
    if mutation and profile == PRODUCTION_PROFILE:
        raise PolicyDenied("PRODUCTION_MUTATION_EXCLUDED")
    policy_id = str(installation_policy.get("policy_id") or "")
    if not policy_id:
        raise PolicyDenied("INSTALLATION_POLICY_REQUIRED")
    allowed_kinds = tuple(installation_policy.get("allowed_job_kinds") or JOB_KINDS)
    if job_kind not in allowed_kinds:
        raise PolicyDenied("JOB_KIND_NOT_ALLOWED")
    roots: tuple[str, ...] = tuple(str(root) for root in
                                   (installation_policy.get("allowed_output_roots") or ()))
    if not mutation:
        return ExecutionPolicy(policy_id=policy_id, job_kind=job_kind, profile=profile,
                               mutation=False, fixture_ref=None, fixture_manifest_sha256=None,
                               document_session_ref=request.get("document_session_ref"),
                               allowed_output_roots=roots)

    fixture_ref = request.get("owned_fixture_ref")
    granted = request.get("execution_policy_id")
    if not isinstance(fixture_ref, str) or not fixture_ref:
        raise PolicyDenied("FIXTURE_REF_REQUIRED")
    if not isinstance(granted, str) or granted != policy_id:
        raise PolicyDenied("EXECUTION_POLICY_REQUIRED")
    fixtures = installation_policy.get("fixtures") or {}
    entry = fixtures.get(fixture_ref) if isinstance(fixtures, Mapping) else None
    if not isinstance(entry, Mapping):
        raise PolicyDenied("FIXTURE_NOT_OWNED")
    if not isinstance(fixture_manifest, Mapping):
        raise PolicyDenied("FIXTURE_MANIFEST_REQUIRED")
    manifest = dict(fixture_manifest)
    for key in ("work_order_id", "owner", "canonical_path", "sha256", "staging_root"):
        if manifest.get(key) != entry.get(key):
            raise PolicyDenied("FIXTURE_MANIFEST_MISMATCH:" + key)
    if manifest.get("owner") != "cdwo":
        raise PolicyDenied("FIXTURE_NOT_OWNED")
    import hashlib

    manifest_bytes = json.dumps(manifest, sort_keys=True, ensure_ascii=False).encode("utf-8")
    manifest_digest = hashlib.sha256(manifest_bytes).hexdigest()
    fixture_roots = tuple(str(root) for root in [manifest["staging_root"], *roots])
    output_path = request.get("output_path")
    if isinstance(output_path, str) and output_path and not _under(output_path, fixture_roots):
        raise PolicyDenied("OUTPUT_ROOT_NOT_ALLOWED")
    for edit in request.get("edits") or ():
        candidate = edit.get("output_path") if isinstance(edit, Mapping) else None
        if isinstance(candidate, str) and candidate and not _under(candidate, fixture_roots):
            raise PolicyDenied("OUTPUT_ROOT_NOT_ALLOWED")
    return ExecutionPolicy(policy_id=policy_id, job_kind=job_kind, profile=profile, mutation=True,
                           fixture_ref=fixture_ref, fixture_manifest_sha256=manifest_digest,
                           document_session_ref=request.get("document_session_ref"),
                           allowed_output_roots=fixture_roots)

"""Broker-owned execution policy: a request value never grants authority (N00 / 03.5, D038).

The work order freezes the job-kind allowlist, the fixture requirement for every mutation and the
rule that ``allow_local_edits``-style booleans are deprecated. This module turns those into one
resolver that answers "may this job run, and with which grant", or refuses with a machine reason
code before any native work starts. The legacy operational profile is untouched: only the candidate
profile receives a new grant, and a mutation under the production profile is refused here.

M04 (D13 / 04.4) makes that resolver effective instead of nominal: an explicitly empty allow-list
stays deny-all, containment is by path components (never a string prefix), the fixture ref is one
validated identifier checked before any manifest read, a mutation grant is issued only when the
recorded manifest and the actual fixture bytes agree inside the owned staging root, and protected
broker artifacts (state secret, job database, configuration, credentials, code) are never accepted
as output roots. The revalidate_policy_grant entry point repeats every one of those checks against
the policy installed at claim time.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..atomic import atomic_write_json
from ..policy.fixture_refs import (
    REJECTED,
    RESOLVED,
    manifest_digest,
    validate_fixture_ref,
    verify_fixture_source,
)
from ..policy.paths import is_within

JOB_KINDS = (
    "broker.selftest",
    "domain.read",
    "domain.plan",
    "domain.recipe",
    "domain.export",
    "domain.simulation",
    "domain.animation",
    "domain.advanced",
    "recovery.inspect",
    "qualification.fixture",
    "domain.avatar",
    "domain.visual",
    "domain.pattern_ops",
    "domain.sewing_ops",
    "domain.material_ops",
    "domain.physics",
    "domain.hardware_graphics",
    "domain.avatar_arrange",
    "domain.uv_mesh_io",
)
READ_ONLY_JOB_KINDS = ("broker.selftest", "domain.read", "recovery.inspect")
MUTATION_JOB_KINDS = tuple(kind for kind in JOB_KINDS if kind not in READ_ONLY_JOB_KINDS)
DEPRECATED_AUTHORITY_FIELDS = ("allow_local_edits", "allow_local_restore")
INDEX_FIELDS = ("pattern_index", "fabric_index")
ALLOWED_REQUEST_FIELDS = frozenset(
    {
        "deployment",
        "pid",
        "domain",
        "profile_id",
        "payload",
        "workflows",
        "max_calls",
        "compute_budget_seconds",
        "edits",
        "output_path",
        "execution_policy_id",
        "owned_fixture_ref",
        "pattern_index",
        "pattern_name",
        "fabric_index",
        "fabric_name",
        "kind",
        "name",
        "scope",
        "fabric_ref",
        "pattern_ref",
        "request_id",
        "document_session_ref",
        "sleep_seconds",
        "plan_id",
        "approval_sha256",
        "rollback_plan_id",
    }
)
DEFAULTS_PATH = Path(__file__).resolve().parents[1] / "data" / "cdwo" / "DEFAULTS.json"
INSTALLATION_POLICY_FILE = "installation_policy.json"
FIXTURES_DIRECTORY = "fixtures"
FIXTURE_MANIFEST_FILE = "manifest.json"
PACKAGE_ID = "MD-MCP-CDWO-20260922-r1"
CANDIDATE_PROFILE = "candidate"
PRODUCTION_PROFILE = "production"

# Protected broker artifacts (M04 / 04.4): a state secret, the job database, operational
# configuration, credentials, code and the recorded fixture manifest may never be an output root
# or a mutation target. Names are matched per component, not per content.
PROTECTED_FILE_KINDS = {
    "secret.bin": "state_key",
    "installation_policy.json": "config",
    "config.json": "config",
    "config.toml": "config",
    "settings.json": "config",
    "broker.json": "config",
    "deployment.json": "config",
    "bridge-v3.json": "config",
    "native_bindings.json": "config",
    "domain_profiles.json": "config",
    FIXTURE_MANIFEST_FILE: "fixture_manifest",
    ".env": "credentials",
}
PROTECTED_FILE_PREFIXES = (
    "api_key",
    "apikey",
    "credential",
    "private_key",
    "secret",
    "state_key",
    "statekey",
    "token",
)
PROTECTED_FILE_SUFFIX_KINDS = {
    ".key": "state_key",
    ".pem": "state_key",
    ".pfx": "state_key",
    ".p12": "state_key",
    ".sqlite3": "database",
    ".sqlite": "database",
    ".db": "database",
    ".py": "code",
    ".pyc": "code",
    ".pyd": "code",
    ".ps1": "code",
    ".psm1": "code",
    ".bat": "code",
    ".cmd": "code",
    ".dll": "code",
    ".exe": "code",
    ".sys": "code",
}
PROTECTED_DIRECTORY_NAMES = frozenset(
    {".git", ".ssh", "credentials", "keys", "secrets", "secrets-v3"}
)
GRANT_FIELDS = frozenset(
    {
        "policy_id",
        "job_kind",
        "profile",
        "mutation",
        "fixture_ref",
        "fixture_manifest_sha256",
        "document_session_ref",
        "allowed_output_roots",
    }
)
DOCUMENT_SESSION_REF_PATTERN = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
    r"(?::[0-9]{1,9})?\Z"
)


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
        return {
            "policy_id": self.policy_id,
            "job_kind": self.job_kind,
            "profile": self.profile,
            "mutation": self.mutation,
            "fixture_ref": self.fixture_ref,
            "fixture_manifest_sha256": self.fixture_manifest_sha256,
            "document_session_ref": self.document_session_ref,
            "allowed_output_roots": list(self.allowed_output_roots),
        }


def defaults() -> dict[str, Any]:
    return json.loads(DEFAULTS_PATH.read_text(encoding="utf-8"))


def default_installation_policy() -> dict[str, Any]:
    """The broker-owned default grant: allowlisted kinds, no fixture, no output roots."""
    return {
        "schema_version": 1,
        "package_id": PACKAGE_ID,
        "policy_id": "cdwo-candidate-default",
        "work_order_id": PACKAGE_ID,
        "allowed_job_kinds": list(JOB_KINDS),
        "allowed_output_roots": [],
        "fixtures": {},
        "note": "broker-owned installation policy; request values never create authority",
    }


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


def protected_path_kind(value: Any) -> str | None:
    """The protected artifact kind of a path, or None. Component-wise, never content-wise.

    state_key | database | config | credentials | code | fixture_manifest for the leaf, and
    directory when a parent component is a credentials, keys or VCS directory.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    names = [part for part in re.split(r"[\\/]+", value.strip()) if part not in ("", ".")]
    if not names:
        return None
    for part in names[:-1]:
        if part.rstrip(" .").casefold() in PROTECTED_DIRECTORY_NAMES:
            return "directory"
    leaf = names[-1].rstrip(" .")
    folded = leaf.casefold()
    if folded in PROTECTED_FILE_KINDS:
        return PROTECTED_FILE_KINDS[folded]
    if folded.startswith(PROTECTED_FILE_PREFIXES):
        return "credentials"
    return PROTECTED_FILE_SUFFIX_KINDS.get(Path(folded).suffix)


def allowed_job_kinds_for(installation_policy: Mapping[str, Any]) -> tuple[str, ...]:
    """The installed job-kind allowlist; an explicitly empty list stays deny-all (04.4, RW-033)."""
    raw = installation_policy.get("allowed_job_kinds")
    if raw is None:
        return JOB_KINDS
    if not isinstance(raw, (list, tuple)) or any(
        not isinstance(kind, str) or not kind for kind in raw
    ):
        raise PolicyDenied("INSTALLATION_POLICY_INVALID:allowed_job_kinds")
    return tuple(raw)


def allowed_output_roots_for(installation_policy: Mapping[str, Any]) -> tuple[str, ...]:
    """The installed output roots; empty means none, and a protected artifact is never a root."""
    raw = installation_policy.get("allowed_output_roots")
    if raw is None:
        return ()
    if not isinstance(raw, (list, tuple)) or any(
        not isinstance(root, str) or not root for root in raw
    ):
        raise PolicyDenied("INSTALLATION_POLICY_INVALID:allowed_output_roots")
    for root in raw:
        kind = protected_path_kind(root)
        if kind:
            raise PolicyDenied("INSTALLATION_POLICY_PROTECTED_ROOT:" + kind)
    return tuple(raw)


def document_session_ref(document_id: str, generation: int = 0) -> str:
    """Canonical broker-issued document-session reference that a mutation grant binds (D10/D12)."""
    if not isinstance(document_id, str) or not document_id:
        raise ValueError("DOCUMENT_SESSION_REF_INVALID:document_id")
    if type(generation) is bool or not isinstance(generation, int) or generation < 0:
        raise ValueError("DOCUMENT_SESSION_REF_INVALID:generation")
    reference = f"{document_id}:{generation}"
    if not DOCUMENT_SESSION_REF_PATTERN.fullmatch(reference):
        raise ValueError("DOCUMENT_SESSION_REF_INVALID")
    return reference


def parse_document_session_ref(ref: Any) -> tuple[str, int]:
    """The (document_id, generation) of one session ref; the generation may be omitted."""
    if not isinstance(ref, str) or not DOCUMENT_SESSION_REF_PATTERN.fullmatch(ref):
        raise ValueError("DOCUMENT_SESSION_REF_INVALID")
    document_id, _, generation = ref.partition(":")
    return document_id, int(generation or 0)


def normalize_document_session_ref(ref: Any) -> str:
    """One canonical spelling, so "id" and "id:0" never compare unequal."""
    document_id, generation = parse_document_session_ref(ref)
    return document_session_ref(document_id, generation)


def fixture_directory(root: Path, ref: str) -> Path:
    """The fixture directory of one validated ref; an escaping ref raises instead of joining."""
    return Path(root) / FIXTURES_DIRECTORY / validate_fixture_ref(ref)


def record_owned_fixture(root: Path, ref: str, manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Register one work-order-owned fixture: manifest file plus its policy entry.

    The manifest is what the policy resolver re-reads, so a request cannot point at an unregistered
    path or claim a hash the broker never recorded. The ref is one identifier component (D13), and
    the staging root and its canonical source file must stay inside the broker root.
    """
    validated = validate_fixture_ref(ref)
    if not isinstance(manifest, Mapping):
        raise ValueError("FIXTURE_MANIFEST_INVALID")
    for key in ("work_order_id", "owner", "canonical_path", "sha256", "staging_root"):
        if not manifest.get(key):
            raise ValueError("FIXTURE_MANIFEST_INCOMPLETE:" + key)
    kind = protected_path_kind(str(manifest["staging_root"]))
    if kind:
        raise ValueError("FIXTURE_STAGING_PROTECTED:" + kind)
    if not is_within(str(manifest["staging_root"]), str(root)):
        raise ValueError("FIXTURE_STAGING_ESCAPES_ROOT")
    if not is_within(str(manifest["canonical_path"]), str(manifest["staging_root"])):
        raise ValueError("FIXTURE_SOURCE_ESCAPES_STAGING_ROOT")
    directory = fixture_directory(root, validated)
    directory.mkdir(parents=True, exist_ok=True)
    payload = dict(manifest)
    atomic_write_json(directory / FIXTURE_MANIFEST_FILE, payload)
    policy = load_installation_policy(root)
    fixtures = dict(policy.get("fixtures") or {})
    fixtures[validated] = {
        key: payload[key]
        for key in ("work_order_id", "owner", "canonical_path", "sha256", "staging_root")
    }
    policy["fixtures"] = fixtures
    atomic_write_json(Path(root) / INSTALLATION_POLICY_FILE, policy)
    return payload


def load_fixture_manifest(root: Path, ref: str) -> dict[str, Any] | None:
    """The recorded manifest for one ref, or None. An invalid ref reads nothing at all (RW-030)."""
    try:
        directory = fixture_directory(root, ref)
    except ValueError:
        return None
    path = directory / FIXTURE_MANIFEST_FILE
    if not path.is_file():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload if isinstance(payload, dict) else None


def _under(path: str, roots: tuple[str, ...]) -> bool:
    """Component containment: the sibling of an allowed root is not inside it (M04 / D13)."""
    return any(is_within(path, root) for root in roots)


def _check_output_target(candidate: str, roots: tuple[str, ...]) -> None:
    """One requested output target: neither a protected artifact nor outside every owned root."""
    kind = protected_path_kind(candidate)
    if kind:
        raise PolicyDenied("OUTPUT_PATH_PROTECTED:" + kind)
    if not _under(candidate, roots):
        raise PolicyDenied("OUTPUT_ROOT_NOT_ALLOWED")


def resolve_execution_policy(
    *,
    job_kind: str,
    request: Mapping[str, Any],
    installation_policy: Mapping[str, Any],
    fixture_manifest: Mapping[str, Any] | None = None,
    profile: str = CANDIDATE_PROFILE,
    host_check: bool = True,
) -> ExecutionPolicy:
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
    if job_kind == 'qualification.fixture':
        payload = request.get('payload') or {}
        action = payload.get('action')
        if action in {'run_stage', 'resume_stages'}:
            fields = {'action', 'fixture_execution_id', 'previous_stage_ref'}
            if action == 'run_stage':
                fields.add('stage')
                if payload.get('stage') == 'create_and_save':
                    fields.add('create_payload')
                if payload.get('stage') not in {
                    'create_and_save',
                    'raw_observe',
                    'restore_catalog',
                    'verify',
                }:
                    raise PolicyDenied('FIXTURE_STAGE_UNKNOWN')
            if set(payload) != fields:
                raise PolicyDenied('FIXTURE_STAGE_FIELDS_INVALID')
            import uuid

            try:
                if (
                    str(uuid.UUID(payload['fixture_execution_id']))
                    != payload['fixture_execution_id']
                ):
                    raise ValueError()
            except (ValueError, TypeError, AttributeError):
                raise PolicyDenied('FIXTURE_STAGE_EXECUTION_ID_INVALID') from None
            # The runner authenticates the broker-private parent before any native call;
            # this request still needs the ordinary current-job fixture/policy grant below.
    mutation = job_kind in MUTATION_JOB_KINDS
    if mutation and profile == PRODUCTION_PROFILE:
        raise PolicyDenied("PRODUCTION_MUTATION_EXCLUDED")
    if not isinstance(installation_policy, Mapping):
        raise PolicyDenied("INSTALLATION_POLICY_REQUIRED")
    policy_id = str(installation_policy.get("policy_id") or "")
    if not policy_id:
        raise PolicyDenied("INSTALLATION_POLICY_REQUIRED")
    if job_kind not in allowed_job_kinds_for(installation_policy):
        raise PolicyDenied("JOB_KIND_NOT_ALLOWED")
    roots: tuple[str, ...] = allowed_output_roots_for(installation_policy)
    session_ref = request.get("document_session_ref")
    if session_ref is not None:
        try:
            session_ref = normalize_document_session_ref(session_ref)
        except ValueError:
            raise PolicyDenied("DOCUMENT_SESSION_REF_INVALID") from None
    if not mutation:
        return ExecutionPolicy(
            policy_id=policy_id,
            job_kind=job_kind,
            profile=profile,
            mutation=False,
            fixture_ref=None,
            fixture_manifest_sha256=None,
            document_session_ref=session_ref,
            allowed_output_roots=roots,
        )

    fixture_ref = request.get("owned_fixture_ref")
    granted = request.get("execution_policy_id")
    if not isinstance(fixture_ref, str) or not fixture_ref:
        raise PolicyDenied("FIXTURE_REF_REQUIRED")
    try:
        fixture_ref = validate_fixture_ref(fixture_ref)
    except ValueError as error:
        # Refused before any manifest read and before any fixture write (M04 / RW-030).
        raise PolicyDenied("FIXTURE_REF_INVALID:" + str(error)) from None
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
    source = verify_fixture_source(
        manifest["staging_root"],
        canonical_path=manifest["canonical_path"],
        sha256=manifest["sha256"],
        files=manifest.get("files"),
        host_check=host_check,
    )
    if source["status"] == REJECTED:
        raise PolicyDenied("FIXTURE_SOURCE_REJECTED:" + ",".join(source["reason_codes"]))
    if source["status"] != RESOLVED:
        raise PolicyDenied("FIXTURE_SOURCE_NOT_OBSERVED:" + ",".join(source["reason_codes"]))
    manifest_sha256 = manifest_digest(manifest)
    fixture_roots = tuple(str(root) for root in [manifest["staging_root"], *roots])
    output_path = request.get("output_path")
    if isinstance(output_path, str) and output_path:
        _check_output_target(output_path, fixture_roots)
    for edit in request.get("edits") or ():
        candidate = edit.get("output_path") if isinstance(edit, Mapping) else None
        if isinstance(candidate, str) and candidate:
            _check_output_target(candidate, fixture_roots)
    return ExecutionPolicy(
        policy_id=policy_id,
        job_kind=job_kind,
        profile=profile,
        mutation=True,
        fixture_ref=fixture_ref,
        fixture_manifest_sha256=manifest_sha256,
        document_session_ref=session_ref,
        allowed_output_roots=fixture_roots,
    )


def revalidate_policy_grant(
    grant: Mapping[str, Any],
    *,
    root: Path,
    installation_policy: Mapping[str, Any] | None = None,
    fixture_manifest: Mapping[str, Any] | None = None,
    observed_session_ref: str | None = None,
    host_check: bool = True,
) -> dict[str, Any]:
    """Re-check one recorded grant against the policy installed right now (M04 / 04.4).

    This is the claim-time entry point: the recorded grant is only a claim about a policy, so the
    installation policy, the fixture entry, the manifest on disk and the actual fixture bytes are
    re-read here. The installation policy file is never created (that is a setup action) and nothing
    is written under the broker root. observed_session_ref is the document session the caller just
    observed; when it is given, a mutation grant must name exactly that session, and the returned
    session_confirmed says whether that comparison actually happened.
    """
    if not isinstance(grant, Mapping):
        raise PolicyDenied("POLICY_GRANT_FIELDS_INVALID")
    missing = sorted(GRANT_FIELDS - set(grant))
    if missing:
        raise PolicyDenied("POLICY_GRANT_FIELDS_INVALID:" + ",".join(missing))
    unexpected = sorted(set(grant) - GRANT_FIELDS)
    if unexpected:
        raise PolicyDenied("POLICY_GRANT_FIELDS_INVALID:" + ",".join(unexpected))
    job_kind = grant["job_kind"]
    if not isinstance(job_kind, str) or job_kind not in JOB_KINDS:
        raise PolicyDenied("UNKNOWN_JOB_KIND")
    profile = grant["profile"]
    if profile not in (CANDIDATE_PROFILE, PRODUCTION_PROFILE):
        raise PolicyDenied("PROFILE_UNKNOWN")
    if type(grant["mutation"]) is not bool:
        raise PolicyDenied("POLICY_GRANT_FIELDS_INVALID:mutation")
    mutation = bool(grant["mutation"])
    if mutation != (job_kind in MUTATION_JOB_KINDS):
        raise PolicyDenied("POLICY_GRANT_SCOPE_MISMATCH")
    if mutation and profile == PRODUCTION_PROFILE:
        raise PolicyDenied("PRODUCTION_MUTATION_EXCLUDED")
    if installation_policy is None:
        if not (Path(root) / INSTALLATION_POLICY_FILE).is_file():
            raise PolicyDenied("INSTALLATION_POLICY_REQUIRED")
        installation_policy = load_installation_policy(root, write_default=False)
    if not isinstance(installation_policy, Mapping):
        raise PolicyDenied("INSTALLATION_POLICY_INVALID")
    policy_id = str(installation_policy.get("policy_id") or "")
    if not policy_id:
        raise PolicyDenied("INSTALLATION_POLICY_REQUIRED")
    if str(grant["policy_id"]) != policy_id:
        raise PolicyDenied("EXECUTION_POLICY_STALE")
    if job_kind not in allowed_job_kinds_for(installation_policy):
        raise PolicyDenied("JOB_KIND_NOT_ALLOWED")
    roots = allowed_output_roots_for(installation_policy)
    granted_roots = grant["allowed_output_roots"]
    if not isinstance(granted_roots, (list, tuple)) or any(
        not isinstance(item, str) or not item for item in granted_roots
    ):
        raise PolicyDenied("POLICY_GRANT_ROOTS_INVALID")
    report: dict[str, Any] = {
        "policy_id": policy_id,
        "job_kind": job_kind,
        "profile": profile,
        "mutation": mutation,
        "fixture_ref": None,
        "fixture_manifest_sha256": None,
        "document_session_ref": None,
        "allowed_output_roots": list(roots),
        "session_confirmed": False,
        "host_check": bool(host_check),
        "source": None,
    }
    if not mutation:
        if grant["fixture_ref"] is not None or grant["fixture_manifest_sha256"] is not None:
            raise PolicyDenied("POLICY_GRANT_READ_MUST_NOT_BIND_A_FIXTURE")
        if not set(granted_roots) <= set(roots):
            raise PolicyDenied("OUTPUT_ROOTS_STALE")
        recorded = grant["document_session_ref"]
        if recorded is not None:
            try:
                report["document_session_ref"] = normalize_document_session_ref(recorded)
            except ValueError:
                raise PolicyDenied("DOCUMENT_SESSION_REF_INVALID") from None
        return report
    try:
        fixture_ref = validate_fixture_ref(grant["fixture_ref"])
    except ValueError as error:
        raise PolicyDenied("FIXTURE_REF_INVALID:" + str(error)) from None
    fixtures = installation_policy.get("fixtures") or {}
    entry = fixtures.get(fixture_ref) if isinstance(fixtures, Mapping) else None
    if not isinstance(entry, Mapping):
        raise PolicyDenied("FIXTURE_NOT_OWNED")
    staging_root = entry.get("staging_root")
    if not isinstance(staging_root, str) or not staging_root:
        raise PolicyDenied("FIXTURE_NOT_OWNED:staging_root")
    if not is_within(staging_root, root):
        # A symlinked or absolute staging root that leaves the broker root is not this broker's.
        raise PolicyDenied("FIXTURE_STAGING_ESCAPE")
    expected_roots = [staging_root, *roots]
    if list(granted_roots) != expected_roots:
        raise PolicyDenied("OUTPUT_ROOTS_STALE")
    if fixture_manifest is None:
        fixture_manifest = load_fixture_manifest(root, fixture_ref)
    if not isinstance(fixture_manifest, Mapping):
        raise PolicyDenied("FIXTURE_MANIFEST_REQUIRED")
    manifest = dict(fixture_manifest)
    for key in ("work_order_id", "owner", "canonical_path", "sha256", "staging_root"):
        if manifest.get(key) != entry.get(key):
            raise PolicyDenied("FIXTURE_MANIFEST_MISMATCH:" + key)
    if manifest.get("owner") != "cdwo":
        raise PolicyDenied("FIXTURE_NOT_OWNED")
    manifest_sha256 = manifest_digest(manifest)
    if manifest_sha256 != str(grant["fixture_manifest_sha256"]):
        raise PolicyDenied("FIXTURE_MANIFEST_STALE")
    source = verify_fixture_source(
        staging_root,
        canonical_path=manifest["canonical_path"],
        sha256=manifest["sha256"],
        files=manifest.get("files"),
        host_check=host_check,
    )
    if source["status"] == REJECTED:
        raise PolicyDenied("FIXTURE_SOURCE_REJECTED:" + ",".join(source["reason_codes"]))
    if source["status"] != RESOLVED:
        raise PolicyDenied("FIXTURE_SOURCE_NOT_OBSERVED:" + ",".join(source["reason_codes"]))
    recorded = grant["document_session_ref"]
    if not isinstance(recorded, str) or not recorded:
        raise PolicyDenied("DOCUMENT_SESSION_REF_REQUIRED")
    try:
        recorded_session = normalize_document_session_ref(recorded)
        observed_session = (
            normalize_document_session_ref(observed_session_ref)
            if observed_session_ref is not None
            else None
        )
    except ValueError:
        raise PolicyDenied("DOCUMENT_SESSION_REF_INVALID") from None
    if observed_session is not None:
        if recorded_session != observed_session:
            raise PolicyDenied("DOCUMENT_SESSION_MISMATCH")
        report["session_confirmed"] = True
    report["fixture_ref"] = fixture_ref
    report["fixture_manifest_sha256"] = manifest_sha256
    report["document_session_ref"] = recorded_session
    report["allowed_output_roots"] = expected_roots
    report["source"] = {
        "status": source["status"],
        "host_state": source["host_state"],
        "verified": dict(source["verified"]),
    }
    return report

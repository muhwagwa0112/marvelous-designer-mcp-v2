"""Closed-decisions policy surface: grants, exception routes and four-axis outcomes (N00).

These tests pin the work order's own rules (CD-001, CD-003, CD-004 shapes): a request value never
grants authority, an unlisted condition takes the bounded catch-all, and no orchestration state may
reintroduce an ask/wait loop.
"""

import hashlib
import json
from uuid import uuid4

import pytest

from marvd_mcp.workorder import (
    CONTROL_STATES_FORBIDDEN,
    TaskOutcome,
    defaults,
    matrix_path,
    record_task_outcome,
    resolve_execution_policy,
    route_work_order_exception,
    routes,
    validate_control_state,
)
from marvd_mcp.workorder.policy import (
    PolicyDenied,
    load_fixture_manifest,
    load_installation_policy,
    record_owned_fixture,
)

PACKAGE = "MD-MCP-CDWO-20260922-r1"


def owned_fixture(root, *, ref="cdwo-fixture"):
    staging = root / "fixtures" / ref
    staging.mkdir(parents=True, exist_ok=True)
    fixture = staging / "fixture.zprj"
    fixture.write_bytes(b"fixture-payload")
    manifest = {
        "work_order_id": PACKAGE,
        "owner": "cdwo",
        "canonical_path": str(fixture.resolve()),
        "sha256": hashlib.sha256(fixture.read_bytes()).hexdigest(),
        "staging_root": str(staging.resolve()),
        "generation": 1,
    }
    record_owned_fixture(root, ref, manifest)
    return ref, manifest


def policy(root):
    return load_installation_policy(root)


def resolve(root, job_kind, request, *, profile="candidate", fixture_manifest="auto"):
    installation = policy(root)
    if fixture_manifest == "auto":
        ref = request.get("owned_fixture_ref")
        fixture_manifest = load_fixture_manifest(root, ref) if isinstance(ref, str) else None
    return resolve_execution_policy(
        job_kind=job_kind,
        request=request,
        installation_policy=installation,
        fixture_manifest=fixture_manifest,
        profile=profile,
    )


def test_read_only_kind_needs_no_fixture_grant(tmp_path):
    grant = resolve(tmp_path, "domain.read", {"workflows": ["scene_info"]})
    assert grant.mutation is False and grant.fixture_ref is None
    assert grant.profile == "candidate" and grant.policy_id == policy(tmp_path)["policy_id"]
    assert resolve(tmp_path, "broker.selftest", {"sleep_seconds": 0}).mutation is False


def test_unknown_kind_extra_field_deprecated_flag_and_bool_index_are_refused(tmp_path):
    with pytest.raises(PolicyDenied) as unknown:
        resolve(tmp_path, "domain.magic", {})
    assert unknown.value.reason_code == "UNKNOWN_JOB_KIND"
    with pytest.raises(PolicyDenied) as extra:
        resolve(tmp_path, "domain.read", {"workflows": [], "surprise": 1})
    assert extra.value.reason_code.startswith("REQUEST_FIELD_UNEXPECTED")
    with pytest.raises(PolicyDenied) as deprecated:
        resolve(tmp_path, "domain.read", {"workflows": [], "allow_local_edits": True})
    assert deprecated.value.reason_code == "DEPRECATED_AUTHORITY_FIELD"
    with pytest.raises(PolicyDenied) as index:
        resolve(tmp_path, "domain.read", {"workflows": [], "pattern_index": True})
    assert index.value.reason_code == "REQUEST_VALUE_INVALID:pattern_index"


def test_mutation_requires_an_owned_fixture_and_a_matching_manifest(tmp_path):
    with pytest.raises(PolicyDenied) as missing:
        resolve(tmp_path, "domain.plan", {"edits": []})
    assert missing.value.reason_code == "FIXTURE_REF_REQUIRED"
    ref, manifest = owned_fixture(tmp_path)
    base = {"edits": [], "owned_fixture_ref": ref}
    with pytest.raises(PolicyDenied) as no_grant:
        resolve(tmp_path, "domain.plan", base)
    assert no_grant.value.reason_code == "EXECUTION_POLICY_REQUIRED"
    with pytest.raises(PolicyDenied) as arbitrary:
        resolve(tmp_path, "domain.plan", {**base, "execution_policy_id": str(uuid4())})
    assert arbitrary.value.reason_code == "EXECUTION_POLICY_REQUIRED"
    granted = {**base, "execution_policy_id": policy(tmp_path)["policy_id"]}
    assert resolve(tmp_path, "domain.plan", granted).mutation is True
    drifted = {**manifest, "sha256": "0" * 64}
    with pytest.raises(PolicyDenied) as mismatch:
        resolve(tmp_path, "domain.plan", granted, fixture_manifest=drifted)
    assert mismatch.value.reason_code == "FIXTURE_MANIFEST_MISMATCH:sha256"
    outside = {**granted, "output_path": str(tmp_path / "elsewhere" / "x.zprj")}
    with pytest.raises(PolicyDenied) as root_denied:
        resolve(tmp_path, "domain.plan", outside)
    assert root_denied.value.reason_code == "OUTPUT_ROOT_NOT_ALLOWED"
    inside = {**granted, "output_path": str(tmp_path / "fixtures" / ref / "out.zprj")}
    assert ref in resolve(tmp_path, "domain.plan", inside).allowed_output_roots[0]


def test_production_profile_keeps_mutations_out_of_this_work(tmp_path):
    assert (
        resolve(tmp_path, "domain.read", {"workflows": []}, profile="production").mutation is False
    )
    with pytest.raises(PolicyDenied) as denied:
        resolve(tmp_path, "domain.plan", {"edits": []}, profile="production")
    assert denied.value.reason_code == "PRODUCTION_MUTATION_EXCLUDED"


def test_installation_policy_is_broker_owned_and_persisted(tmp_path):
    first = load_installation_policy(tmp_path)
    assert (tmp_path / "installation_policy.json").is_file()
    assert first["policy_id"] == "cdwo-candidate-default" and first["fixtures"] == {}
    assert load_installation_policy(tmp_path)["policy_id"] == first["policy_id"]
    ref, manifest = owned_fixture(tmp_path)
    assert load_installation_policy(tmp_path)["fixtures"][ref]["sha256"] == manifest["sha256"]


def test_exception_routes_match_the_matrix_and_never_ask():
    table = routes(matrix_path())
    assert len(table) >= 50
    for route in table.values():
        assert route.ask_user is False and route.requires_user_decision is False
        assert route.may_bypass_safety is False
        assert route.action and route.record_code and route.task_behavior
    for code in (
        "UNOWNED_MD_RUNNING",
        "AUTH_OR_LICENSE_REQUIRED",
        "LEGACY_UNFENCED_UNKNOWN",
        "CLOSURE_INCOMPLETE",
        "HOST_EVIDENCE_ALREADY_VALID",
    ):
        route = route_work_order_exception(code)
        assert route.code == code and route.record_code.startswith(
            {
                "UNOWNED_MD_RUNNING": "NOT_RUN_PROTECTED_STATE",
                "AUTH_OR_LICENSE_REQUIRED": "NOT_RUN_AUTH",
                "LEGACY_UNFENCED_UNKNOWN": "LEGACY_QUARANTINED",
                "CLOSURE_INCOMPLETE": "RETEST_GROUP_SELECTED",
                "HOST_EVIDENCE_ALREADY_VALID": "HOST_EVIDENCE_FULFILLED",
            }[code]
        )


def test_unlisted_reason_uses_the_bounded_catch_all():
    route = route_work_order_exception("SOMETHING_THE_PACKAGE_DID_NOT_LIST")
    assert route.action == "CAPTURE_AND_REPAIR_BOUNDED"
    assert route.record_code == "UNCLASSIFIED_FAILURE_RECORDED"
    assert route.max_additional_attempts == 2 and route.ask_user is False
    assert "SOMETHING_THE_PACKAGE_DID_NOT_LIST" in route.instruction
    assert route_work_order_exception(None).code == "UNCLASSIFIED_FAILURE"


def test_question_like_control_states_are_refused():
    for state in CONTROL_STATES_FORBIDDEN:
        with pytest.raises(ValueError, match="CONTROL_STATE_FORBIDDEN"):
            validate_control_state(state)
    assert validate_control_state("running") == "running"


def test_task_outcome_keeps_four_axes_and_rejects_collapsed_or_ask_states(tmp_path):
    store = tmp_path / "task_reports" / "N00.jsonl"
    record = record_task_outcome(
        TaskOutcome(
            task_id="N00",
            implementation="implemented",
            verification="not_run_protected_state",
            delivery="packaged",
            production="not_touched",
            record_codes=("NOT_RUN_PROTECTED_STATE",),
            tests=(),
            notes=("offline checks",),
        ),
        store=store,
    )
    assert record["implementation"] == "implemented" and record["production"] == "not_touched"
    lines = store.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["task_id"] == "N00"
    with pytest.raises(ValueError, match="VERIFICATION_STATE_INVALID"):
        TaskOutcome("N00", "implemented", "completed", "packaged")
    with pytest.raises(ValueError, match="PRODUCTION_STATE_INVALID"):
        TaskOutcome("N00", "implemented", "inconclusive", "packaged", production="changed")
    with pytest.raises(ValueError, match="PASSED_WITHOUT_TEST_RECORD"):
        TaskOutcome("N00", "implemented", "passed", "packaged")
    with pytest.raises(ValueError, match="CONTROL_STATE_FORBIDDEN"):
        TaskOutcome("N00", "implemented", "inconclusive", "packaged", control_state="waiting_user")
    assert "operator_decision" not in TaskOutcome.__dataclass_fields__


def test_defaults_are_the_package_values_not_local_choices():
    values = defaults()
    assert values["package_id"] == PACKAGE and values["command_version"] == 4
    assert values["candidate_accepted_versions"] == [4]
    assert values["production_cutover"] is False and values["push_remote"] is False
    assert values["enable_legacy_queue_drain"] is False

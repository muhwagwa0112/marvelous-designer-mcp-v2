"""v4 wire boundary: raw envelope vs unsigned view, authority pinning, strict JSON (N02)."""

import hashlib
import json
import sys
from pathlib import Path
from uuid import uuid4

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.shared.codec import canonical_bytes  # noqa: E402
from marvd_mcp.shared.command_v4 import (  # noqa: E402
    CANDIDATE_ACCEPTED_VERSIONS,
    COMMAND_VERSION,
    command_sha256,
    envelope_v4,
    is_v4,
    parse_command,
    parse_strict_json,
    read_command,
)
from marvd_mcp.shared.fence import FenceV4  # noqa: E402
from marvd_mcp.shared.protocol import (  # noqa: E402
    InstanceIdentity,
    ProtocolError,
    iso_time,
    signed,
    validate_request,
)

SECRET = b"command-v4-test-secret"
AUTHORITY = r"C:\Users\tester\AppData\Local\MarvD\qualification\CDWO-20260922-r1"
OTHER_AUTHORITY = r"C:\Users\tester\AppData\Local\MarvD\other-root"
INSTANCE = InstanceIdentity(4242, "2030-01-01T00:00:00+00:00", "a" * 64, str(uuid4()))


def v3_request() -> dict:
    return signed(
        {
            "protocol_version": 3,
            "request_id": str(uuid4()),
            "session_id": str(uuid4()),
            "instance": INSTANCE.to_dict(),
            "document_id": "fixture-document",
            "transaction_id": str(uuid4()),
            "prepared_action_id": str(uuid4()),
            "plan_sha256": "b" * 64,
            "config_sha256": "c" * 64,
            "contract_sha256": "d" * 64,
            "deadline_at": iso_time(4_000_000_000.0),
            "operation": {
                "kind": "api",
                "capability_id": "api.pattern_api.SetPatternName",
                "module": "pattern_api",
                "function": "SetPatternPieceName",
                "workflow": None,
                "args": [0, "x"],
                "kwargs": {},
            },
        },
        SECRET,
    )


def fence(request_id: str | None = None) -> FenceV4:
    return FenceV4(
        epoch=3,
        broker_instance_id=str(uuid4()),
        permit_id=str(uuid4()),
        job_id=str(uuid4()),
        step_id="api.pattern_api.SetPatternName",
        request_id=request_id or str(uuid4()),
        document_generation=7,
        policy_grant_sha256="e" * 64,
    )


def envelope():
    request = v3_request()
    carried = fence(request["request_id"])
    return envelope_v4(request, fence=carried, broker_root=AUTHORITY, secret=SECRET), carried


def test_candidate_accepts_v4_and_refuses_v3():
    command, carried = envelope()
    assert is_v4(command) and command["protocol_version"] == COMMAND_VERSION
    with pytest.raises(ProtocolError, match="LEGACY_COMMAND_VERSION_REJECTED"):
        parse_command(v3_request(), SECRET, instance=INSTANCE)
    legacy = parse_command(v3_request(), SECRET, accepted_versions=(3,), instance=INSTANCE)
    assert legacy.wire_version == 3 and legacy.fence is None and legacy.authority_ref is None
    assert CANDIDATE_ACCEPTED_VERSIONS == (4,)


def test_parsed_command_separates_raw_wire_from_unsigned_view():
    command, carried = envelope()
    parsed = parse_command(command, SECRET, instance=INSTANCE, authority_root=AUTHORITY)
    assert parsed.wire_version == 4 and parsed.fence == carried
    assert parsed.authority_ref == AUTHORITY
    assert "signature" not in parsed.request_view and "fence" not in parsed.request_view
    assert parsed.raw_envelope["signature"] == parsed.verified_signature
    # CD-015: the view is not a v3 signed request and must never be fed to that validator.
    with pytest.raises(ProtocolError):
        validate_request(dict(parsed.request_view), SECRET)
    assert parsed.request_id == command["request_id"]


def test_command_hash_is_the_canonical_unsigned_envelope():
    command, _ = envelope()
    unsigned = {key: value for key, value in command.items() if key != "signature"}
    expected = hashlib.sha256(canonical_bytes(unsigned)).hexdigest()
    assert command_sha256(command) == expected
    parsed = parse_command(command, SECRET, instance=INSTANCE, authority_root=AUTHORITY)
    assert parsed.command_sha256 == expected
    assert command_sha256({**command, "broker_root": OTHER_AUTHORITY}) != expected


def test_authority_root_must_match_the_installation_sidecar():
    command, _ = envelope()
    with pytest.raises(ProtocolError, match="FENCE_AUTHORITY_MISMATCH"):
        parse_command(command, SECRET, instance=INSTANCE, authority_root=OTHER_AUTHORITY)
    with pytest.raises(ProtocolError, match="FENCE_AUTHORITY_REQUIRED"):
        parse_command(command, SECRET, instance=INSTANCE)


def test_v4_field_and_fence_exactness():
    command, _ = envelope()
    with pytest.raises(ProtocolError, match="V4_COMMAND_FIELDS_INVALID"):
        parse_command({**command, "extra": 1}, SECRET, instance=INSTANCE, authority_root=AUTHORITY)
    incomplete = {key: value for key, value in command.items() if key != "broker_root"}
    incomplete = signed(
        {key: value for key, value in incomplete.items() if key != "signature"}, SECRET
    )
    with pytest.raises(ProtocolError, match="V4_COMMAND_FIELDS_INVALID"):
        parse_command(incomplete, SECRET, instance=INSTANCE, authority_root=AUTHORITY)
    bad_fence = {**command, "fence": {**command["fence"], "job_id": ""}}
    bad_fence = signed(
        {key: value for key, value in bad_fence.items() if key != "signature"}, SECRET
    )
    with pytest.raises(ProtocolError, match="FENCE_JOB_ID_REQUIRED"):
        parse_command(bad_fence, SECRET, instance=INSTANCE, authority_root=AUTHORITY)
    tampered = {**command, "fence": {**command["fence"], "epoch": command["fence"]["epoch"] + 1}}
    with pytest.raises(ProtocolError, match="V4_COMMAND_SIGNATURE_INVALID"):
        parse_command(tampered, SECRET, instance=INSTANCE, authority_root=AUTHORITY)
    for field, value in (
        ("epoch", 0),
        ("document_generation", -1),
        ("policy_grant_sha256", "short"),
        ("permit_id", "not-a-uuid"),
    ):
        with pytest.raises(ValueError):
            FenceV4(**{**fence().as_dict(), field: value})


def test_strict_json_refuses_duplicates_nan_and_oversize(tmp_path):
    with pytest.raises(ProtocolError, match="DUPLICATE_JSON_KEY"):
        parse_strict_json('{"a": 1, "a": 2}')
    with pytest.raises(ProtocolError, match="NON_FINITE_JSON"):
        parse_strict_json('{"a": NaN}')
    with pytest.raises(ProtocolError, match="JSON_MALFORMED"):
        parse_strict_json("{not json")
    assert parse_strict_json('{"a": 1}') == {"a": 1}
    path = tmp_path / "command.json"
    path.write_bytes(b'{"a": "' + b"x" * 64 + b'"}')
    with pytest.raises(ProtocolError, match="ENVELOPE_TOO_LARGE"):
        read_command(path, max_bytes=16)
    assert read_command(path)["a"].startswith("x")


def test_deadline_and_instance_are_still_enforced_for_v4():
    request = v3_request()
    request["deadline_at"] = iso_time(1_000_000_000.0)
    request = signed({key: value for key, value in request.items() if key != "signature"}, SECRET)
    command = envelope_v4(
        request, fence=fence(request["request_id"]), broker_root=AUTHORITY, secret=SECRET
    )
    # Entry authorization reports the stable reason code; authentication alone does not judge the
    # clock, so the same command parses for observation after its deadline (M02 D-M02.2).
    with pytest.raises(ProtocolError, match="REQUEST_DEADLINE_EXPIRED"):
        parse_command(
            command, SECRET, instance=INSTANCE, authority_root=AUTHORITY, now=4_000_000_000.0
        )
    observed = parse_command(
        command,
        SECRET,
        instance=INSTANCE,
        authority_root=AUTHORITY,
        now=4_000_000_000.0,
        authorize_entry=False,
    )
    assert observed.request_id == request["request_id"]
    with pytest.raises(ProtocolError, match="REQUEST_DEADLINE_EXPIRED"):
        observed.authorize_entry(4_000_000_000.0)
    other = InstanceIdentity(1, "2030-01-01T00:00:00+00:00", "b" * 64, str(uuid4()))
    fresh, _ = envelope()
    with pytest.raises(ProtocolError, match="Instance identity mismatch"):
        parse_command(fresh, SECRET, instance=other, authority_root=AUTHORITY)


def test_envelope_v4_requires_a_real_authority_and_returns_json_serialisable_bytes():
    with pytest.raises(ValueError, match="FENCE_AUTHORITY_REQUIRED"):
        envelope_v4(v3_request(), fence=fence(), broker_root="  ", secret=SECRET)
    command, _ = envelope()
    assert json.loads(json.dumps(command, sort_keys=True)) == command


def test_n03_policy_grant_is_validated_before_any_publication():
    """A grant the broker cannot vouch for never becomes a fence (03.5, 04.C.2)."""
    from marvd_mcp.broker.ownership import validate_policy_grant
    from marvd_mcp.shared.fence import FenceV4 as WireFence

    grant = {
        "policy_id": "cdwo-candidate-default",
        "job_kind": "domain.read",
        "profile": "candidate",
        "mutation": False,
        "fixture_ref": None,
        "fixture_manifest_sha256": None,
        "document_session_ref": None,
        "allowed_output_roots": [],
    }
    grant_hash = validate_policy_grant(grant)
    assert len(grant_hash) == 64
    carried = WireFence(
        epoch=1,
        broker_instance_id=str(uuid4()),
        permit_id=str(uuid4()),
        job_id=str(uuid4()),
        step_id="domain.read",
        request_id=str(uuid4()),
        document_generation=0,
        policy_grant_sha256=grant_hash,
    )
    command = envelope_v4(v3_request(), fence=carried, broker_root=AUTHORITY, secret=SECRET)
    parsed = parse_command(command, SECRET, instance=INSTANCE, authority_root=AUTHORITY)
    assert parsed.fence is not None and parsed.fence.policy_grant_sha256 == grant_hash
    for broken, reason in (
        ({**grant, "allow_local_edits": True}, "POLICY_GRANT_FIELDS_INVALID"),
        ({**grant, "mutation": True}, "POLICY_GRANT_FIXTURE_REQUIRED"),
        ({**grant, "mutation": "no"}, "POLICY_GRANT_TYPE_INVALID:mutation"),
        (
            {
                **grant,
                "mutation": True,
                "fixture_ref": "own-1",
                "fixture_manifest_sha256": "not-a-digest",
            },
            "POLICY_GRANT_MANIFEST_REQUIRED",
        ),
    ):
        with pytest.raises(ValueError) as refusal:
            validate_policy_grant(broken)
        assert str(refusal.value) == reason
    owned = {
        **grant,
        "mutation": True,
        "fixture_ref": "own-1",
        "fixture_manifest_sha256": "a" * 64,
        "allowed_output_roots": ["C:/fixture"],
    }
    assert validate_policy_grant(owned) != grant_hash
    moved = {**owned, "fixture_manifest_sha256": "b" * 64}
    assert validate_policy_grant(moved) != validate_policy_grant(owned)


def test_n03_physical_guard_key_ignores_the_session_nonce():
    from marvd_mcp.shared.fence import execution_guard_name, physical_instance_key

    first = InstanceIdentity(4242, "2030-01-01T00:00:00+00:00", "a" * 64, str(uuid4()))
    second = InstanceIdentity(4242, "2030-01-01T00:00:00+00:00", "a" * 64, str(uuid4()))
    assert first.key != second.key  # correlation identity still differs
    key = physical_instance_key(first, sid="S-1-5-21-1", session_id=2)
    assert key == physical_instance_key(second, sid="S-1-5-21-1", session_id=2)
    assert key != physical_instance_key(first, sid="S-1-5-21-1", session_id=3)
    assert execution_guard_name(sid="S-1-5-21-1", process_key=key).startswith("Local")

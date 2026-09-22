"""Protocol v4 keeps the v3 boundary exact and carries the fence under one signature (R2)."""
import sys
from pathlib import Path
from uuid import uuid4

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.shared.command_v4 import (COMMAND_VERSION, envelope_v4, is_v4,  # noqa: E402
                                         parse_command)
from marvd_mcp.shared.fence import Fence  # noqa: E402
from marvd_mcp.shared.protocol import (InstanceIdentity, ProtocolError,  # noqa: E402
                                       iso_time, signed, validate_request)

SECRET = b"command-v4-test-secret"
INSTANCE = InstanceIdentity(4242, "2030-01-01T00:00:00+00:00", "a" * 64, str(uuid4()))


def v3_request() -> dict:
    return signed({"protocol_version": 3, "request_id": str(uuid4()), "session_id": str(uuid4()),
                 "instance": INSTANCE.to_dict(), "document_id": "fixture-document",
                 "transaction_id": str(uuid4()), "prepared_action_id": str(uuid4()),
                 "plan_sha256": "b" * 64, "config_sha256": "c" * 64,
                 "contract_sha256": "d" * 64, "deadline_at": iso_time(4_000_000_000.0),
                 "operation": {"kind": "api", "capability_id": "api.pattern_api.SetPatternName",
                               "module": "pattern_api", "function": "SetPatternPieceName",
                               "workflow": None, "args": [0, "x"], "kwargs": {}}}, SECRET)


def fence() -> Fence:
    return Fence(epoch=3, broker_instance_id=str(uuid4()), permit_id=str(uuid4()),
                 job_id=str(uuid4()), step_id="api.pattern_api.SetPatternName")


def test_v3_commands_still_parse_and_carry_no_fence():
    request = v3_request()
    parsed, carried = parse_command(request, SECRET, instance=INSTANCE)
    assert carried is None and parsed["request_id"] == request["request_id"]
    assert is_v4(request) is False


def test_v4_envelope_round_trips_the_fence():
    original = fence()
    command = envelope_v4(v3_request(), fence=original, broker_root="C:/Users/x/AppData/MarvD/broker",
                          secret=SECRET)
    assert is_v4(command) and command["protocol_version"] == COMMAND_VERSION
    parsed, carried = parse_command(command, SECRET, instance=INSTANCE)
    assert carried == original
    assert parsed["broker_root"].endswith("broker") and parsed["protocol_version"] == 3
    validate_request({key: parsed[key] for key in parsed if key != "broker_root"}, None)


def test_a_v3_request_cannot_smuggle_a_fence():
    smuggled = {**v3_request(), "fence": fence().as_dict()}
    with pytest.raises(ProtocolError):
        parse_command(smuggled, SECRET, instance=INSTANCE)


def test_v4_rejects_tampering_with_the_fence_or_the_authority():
    command = envelope_v4(v3_request(), fence=fence(), broker_root="C:/broker", secret=SECRET)
    tampered = {**command, "fence": {**command["fence"], "epoch": command["fence"]["epoch"] + 1}}
    with pytest.raises(ProtocolError, match="V4_COMMAND_SIGNATURE_INVALID"):
        parse_command(tampered, SECRET, instance=INSTANCE)
    moved = {**command, "broker_root": "C:/elsewhere"}
    with pytest.raises(ProtocolError, match="V4_COMMAND_SIGNATURE_INVALID"):
        parse_command(moved, SECRET, instance=INSTANCE)
    stripped = {key: value for key, value in command.items() if key != "fence"}
    with pytest.raises(ProtocolError, match="V4_COMMAND_FIELDS_INVALID"):
        parse_command(stripped, SECRET, instance=INSTANCE)


def test_unsupported_versions_and_malformed_fences_are_refused():
    with pytest.raises(ProtocolError, match="UNSUPPORTED_PROTOCOL_VERSION"):
        parse_command({"protocol_version": 99}, SECRET)
    with pytest.raises(ProtocolError):
        parse_command("not-a-command", SECRET)
    bad = envelope_v4(v3_request(), fence=fence(), broker_root="C:/broker", secret=SECRET)
    bad["fence"] = {"epoch": 1, "broker_instance_id": "not-a-uuid", "permit_id": str(uuid4())}
    re_signed = signed({key: value for key, value in bad.items() if key != "signature"}, SECRET)
    with pytest.raises(ProtocolError, match="FENCE_MALFORMED"):
        parse_command(re_signed, SECRET, instance=INSTANCE)
    with pytest.raises(ValueError, match="FENCE_AUTHORITY_REQUIRED"):
        envelope_v4(v3_request(), fence=fence(), broker_root="  ", secret=SECRET)


def test_expired_v4_commands_are_refused_like_v3():
    request = v3_request()
    request["deadline_at"] = iso_time(1_000_000_000.0)
    re_signed = signed({key: value for key, value in request.items() if key != "signature"}, SECRET)
    command = envelope_v4(re_signed, fence=fence(), broker_root="C:/broker", secret=SECRET)
    with pytest.raises(ProtocolError, match="expired"):
        parse_command(command, SECRET, instance=INSTANCE, now=4_000_000_000.0)

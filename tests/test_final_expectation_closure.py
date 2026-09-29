"""Portable expectation graph packaging; source hashes stay authoritative."""

import hashlib
import json
from dataclasses import replace
from uuid import uuid4

import pytest

from marvd_mcp.qualification.native_evidence import NativeValidationContext
from marvd_mcp.shared.protocol import InstanceIdentity
from scripts.native_driver_expectations import attach_expectation_closure


def test_pinned_expectations_and_nested_assets_enter_case_closure(tmp_path):
    source = tmp_path / "sealed"
    source.mkdir()
    asset = source / "fabric.zfab"
    asset.write_bytes(b"synthetic-fabric")
    asset_ref = {"path": str(asset), "sha256": hashlib.sha256(asset.read_bytes()).hexdigest()}
    checkpoint = source / "checkpoint.json"
    checkpoint.write_text(json.dumps({"entries": [asset_ref]}))
    anchor = {
        "path": str(checkpoint),
        "sha256": hashlib.sha256(checkpoint.read_bytes()).hexdigest(),
    }
    context = NativeValidationContext(
        "run",
        "candidate",
        "a" * 40,
        "runtime",
        InstanceIdentity(1234, "2026-09-26T00:00:00+00:00", "b" * 64, str(uuid4())),
        "authority",
        b"synthetic-secret",
    )
    context = replace(
        context, case_expectations={"RW-049": {"producer_inputs": {"fabric_checkpoint": anchor}}}
    )
    output = tmp_path / "output"
    case = {
        "case_id": "RW-049",
        "evidence": [{"role": "readback", "path": "readback.json", "dependencies": []}],
    }
    captured = attach_expectation_closure(
        [case], context, export_root=output, allowed_roots=[source]
    )
    pinned = captured.case_expectations["RW-049"]["producer_inputs"]["fabric_checkpoint"]
    assert not __import__("pathlib").Path(pinned["path"]).is_absolute()
    copied = output / pinned["path"]
    assert copied.read_bytes() == checkpoint.read_bytes()
    ref = next(r for r in case["evidence"] if r["path"] == pinned["path"])
    assert len(ref["dependencies"]) == 1
    assert (output / ref["dependencies"][0]).read_bytes() == asset.read_bytes()
    assert case["evidence"][0]["dependencies"] == [pinned["path"]]
    assert context.case_expectations["RW-049"]["producer_inputs"]["fabric_checkpoint"][
        "path"
    ] == str(checkpoint)


@pytest.mark.parametrize("reason", ["outside", "changed"])
def test_unbound_or_changed_expectations_are_rejected(tmp_path, reason):
    path = tmp_path / "source.json"
    path.write_bytes(b"{}")
    anchor = {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    context = NativeValidationContext(
        "run",
        "candidate",
        "a" * 40,
        "runtime",
        InstanceIdentity(1234, "2026-09-26T00:00:00+00:00", "b" * 64, str(uuid4())),
        "authority",
        b"synthetic-secret",
        case_expectations={"RW-049": {"producer_inputs": {"checkpoint": anchor}}},
    )
    if reason == "changed":
        path.write_bytes(b'{"changed":true}')
    case = {"case_id": "RW-049", "evidence": []}
    with pytest.raises(ValueError, match="EXPECTATION_"):
        attach_expectation_closure(
            [case],
            context,
            export_root=tmp_path / "output",
            allowed_roots=[tmp_path / "different" if reason == "outside" else tmp_path],
        )

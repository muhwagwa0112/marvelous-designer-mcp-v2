"""Driver capture pin ordering and imported-record non-promotion; no native execution."""

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from marvd_mcp.qualification import native_evidence
from marvd_mcp.shared.codec import digest, verify
from marvd_mcp.shared.protocol import InstanceIdentity
from scripts import run_native_host_cases as driver


@pytest.mark.parametrize("mode", ["auto", "provided", "imported"])
def test_only_sealed_auto_producer_finalizes_capture_pin(tmp_path, monkeypatch, mode):
    import native_driver_evidence

    secret = tmp_path / "secret.bin"
    secret.write_bytes(b"synthetic-capture-pin-secret")
    context = native_evidence.NativeValidationContext(
        "run",
        "candidate",
        "a" * 40,
        "runtime",
        InstanceIdentity(1234, "2026-09-26T00:00:00+00:00", "b" * 64, str(uuid4())),
        str(tmp_path / "authority"),
        secret.read_bytes(),
        "c" * 64,
        "d" * 64,
    )
    context = replace(context, case_records_sha256="e" * 64)
    driver.configure(
        driver.DriverConfig(
            Path(__file__).resolve().parents[1],
            tmp_path,
            "run",
            sealed_runtime=tmp_path / "RUNTIME_MANIFEST.json",
        )
    )
    monkeypatch.setattr(
        driver,
        "_install",
        lambda: {
            "state_root": str(tmp_path / "state"),
            "authority_root": context.authority_root,
            "secret_path": str(secret),
            "deployment_path": str(tmp_path / "deployment.json"),
        },
    )
    monkeypatch.setattr(
        driver,
        "sealed_runtime_identity",
        lambda *a, **k: {
            key: getattr(context, key)
            for key in (
                "candidate_id",
                "source_commit",
                "runtime_fingerprint",
                "source_content_manifest_sha256",
                "execution_inputs_sha256",
            )
        },
    )
    monkeypatch.setattr(driver, "_queue_paths", lambda: (context.instance, None, "test"))
    monkeypatch.setattr(driver, "_stage_or_none", lambda _: {})
    monkeypatch.setattr(driver, "_record_expectation_inputs", lambda *a: ({}, {}))
    cases = [
        {
            "case_id": "RW-051",
            "passed": False,
            "actual": {"observed": "value"},
            "evidence": [{"path": "unexecuted-test-ref.json", "sha256": "f" * 64}],
        }
    ]
    monkeypatch.setattr(
        native_driver_evidence, "measured_cases", lambda **k: (cases, [], k["context"])
    )
    observed = []

    def validate(payload, *, export_root, context):
        observed.append(context.case_records_sha256)
        assert context.case_records_sha256 == (digest(cases) if mode == "auto" else "e" * 64)

    monkeypatch.setattr(native_evidence, "validate_native_run", validate)
    args = SimpleNamespace(case_records=None)
    if mode == "imported":
        args.case_records = tmp_path / "imported.json"
        args.case_records.write_text(json.dumps(cases))
    result = driver.stage_record(
        args,
        context=None if mode == "auto" else context,
        cases=cases if mode == "provided" else None,
    )
    assert len(observed) == 1
    if mode == "auto":
        envelope = json.loads(Path(result["validation_context_path"]).read_bytes())[
            "context_envelope"
        ]
        assert envelope["context"]["case_records_sha256"] == digest(cases)
        assert verify(envelope, secret.read_bytes())
        changed = [{**cases[0], "actual": {"observed": "changed-and-rehashed"}}]
        assert envelope["context"]["case_records_sha256"] != digest(changed)
    else:
        assert result["validation_context_path"] is None
        assert context.case_records_sha256 == "e" * 64

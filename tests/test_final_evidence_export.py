"""FC031/032 portable closure checks use actual files, not path strings."""

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from marvd_mcp.qualification.evidence_export import export_evidence, verify_index


def test_fc_031_dependencies_must_exist(tmp_path):
    source = tmp_path / "receipt.json"
    source.write_bytes(b'{"signature":"unchanged"}')
    with pytest.raises(ValueError, match="DEPENDENCY_MISSING"):
        export_evidence(
            sources={"raw/receipt.json": source},
            dependencies={"raw/receipt.json": ["raw/command.json"]},
            destination=tmp_path / "export",
            run_id="run",
            candidate_id="candidate",
        )


def test_fc_032_relocated_export_does_not_read_original(tmp_path):
    source = tmp_path / "receipt.json"
    source.write_bytes(b'{"signature":"unchanged"}')
    index = export_evidence(
        sources={"raw/receipt.json": source},
        dependencies={},
        destination=tmp_path / "export",
        run_id="run",
        candidate_id="candidate",
    )
    shutil.copytree(tmp_path / "export", tmp_path / "moved")
    source.unlink()
    result = verify_index(tmp_path / "moved", index)
    assert result["integrity_verified"] is True
    assert result["authenticity_reverified_on_original_host"] is False
    (tmp_path / "moved/raw/receipt.json").write_bytes(b"tamper")
    with pytest.raises(ValueError, match="HASH_SIZE"):
        verify_index(tmp_path / "moved", index)


def test_private_key_is_never_exported(tmp_path):
    secret = tmp_path / "secret-v3.bin"
    secret.write_bytes(b"private")
    with pytest.raises(ValueError, match="PRIVATE_FILE"):
        export_evidence(
            sources={"key.bin": secret},
            dependencies={},
            destination=tmp_path / "export",
            run_id="run",
            candidate_id="candidate",
        )


def test_fc_032_original_paths_really_blocked_in_subprocess(tmp_path):
    source = tmp_path / "original.json"
    source.write_bytes(b'{"evidence":"offline portable check"}')
    moved = tmp_path / "moved"
    export_evidence(
        sources={"proof.json": source},
        dependencies={},
        destination=moved,
        run_id="run",
        candidate_id="candidate",
    )
    script = Path(__file__).resolve().parents[1] / "scripts/verify_portable_evidence.py"
    result = subprocess.run(
        [sys.executable, "-I", str(script), "--root", str(moved), "--blocked-root", str(tmp_path)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    value = json.loads(result.stdout)
    assert value["integrity_verified"] is True
    assert value["original_access_negative_control"] is True
    assert value["original_access_attempts_during_verification"] == 0


def test_native_packet_cannot_lose_raw_dependencies_during_export(tmp_path):
    raw = tmp_path / "native-receipt.json"
    raw.write_bytes(b'{"signed_bytes":"preserved"}')
    identity = {
        "run_id": "run",
        "candidate_id": "candidate",
        "source_commit": "a" * 40,
        "source_content_manifest_sha256": "b" * 64,
        "execution_inputs_sha256": "c" * 64,
    }
    packet = tmp_path / "native-run.json"
    packet.write_text(
        json.dumps(
            {
                **identity,
                "cases": [
                    {
                        "evidence": [
                            {
                                "path": "raw/receipt.json",
                                "size": raw.stat().st_size,
                                "sha256": hashlib.sha256(raw.read_bytes()).hexdigest(),
                                "dependencies": [],
                            }
                        ]
                    }
                ],
            }
        )
    )
    binding = {**identity, "path": "native/native-run.json", "export_root": "native"}
    with pytest.raises(ValueError, match="NATIVE_DEPENDENCY_NOT_EXPORTED"):
        export_evidence(
            sources={"native/native-run.json": packet},
            dependencies={},
            destination=tmp_path / "incomplete",
            run_id="run",
            candidate_id="candidate",
            native_runs=[binding],
        )
    index = export_evidence(
        sources={"native/native-run.json": packet, "native/raw/receipt.json": raw},
        dependencies={"native/native-run.json": ["native/raw/receipt.json"]},
        destination=tmp_path / "complete",
        run_id="run",
        candidate_id="candidate",
        native_runs=[binding],
    )
    shutil.copytree(tmp_path / "complete", tmp_path / "relocated")
    raw.unlink()
    packet.unlink()
    result = verify_index(tmp_path / "relocated", index)
    assert result["native_dependency_graphs_checked"] == 1
    assert result["authenticity_reverified_on_original_host"] is False

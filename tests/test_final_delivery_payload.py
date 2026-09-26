"""FC064 verifies actual ZIP bytes and a real Git patch application."""

import subprocess
import zipfile

import pytest

from marvd_mcp.qualification.delivery_payload import verify_payload
from marvd_mcp.qualification.source_identity import file_reference, source_manifest


@pytest.mark.parametrize("tamper", [False, True])
def test_fc_064_zip_patch_and_closure(tmp_path, tamper):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args])

    git("init", "-q")
    path = repo / "module.py"
    path.write_bytes(b"value = 1\n")
    git("add", "module.py")
    git(
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "commit",
        "-qm",
        "baseline",
    )
    baseline = git("rev-parse", "HEAD").decode().strip()
    path.write_bytes(b"value = 2\n")
    git("add", "module.py")
    git(
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "commit",
        "-qm",
        "change",
    )
    manifest = source_manifest(repo)
    proof = tmp_path / "proof.json"
    proof.write_bytes(b'{"scope":"offline"}')
    index = {"files": [{**file_reference(proof, tmp_path), "dependencies": []}]}
    archive = tmp_path / "candidate.zip"
    with zipfile.ZipFile(archive, "x") as zipped:
        zipped.writestr("source/module.py", b"value = 3\n" if tamper else path.read_bytes())
        zipped.write(proof, "evidence/proof.json")
        zipped.writestr("evidence/changes.patch", git("diff", "--binary", baseline, "HEAD"))
    args = dict(
        repo=repo,
        archive_path=archive,
        destination=tmp_path / "readback",
        baseline=baseline,
        source=manifest,
        evidence_index=index,
    )
    if tamper:
        with pytest.raises(ValueError, match="DELIVERED_SOURCE_MISMATCH"):
            verify_payload(**args)
    else:
        result = verify_payload(**args)
        assert result["payload_readback_verified"] is True
        assert result["source_files_checked"] == 1
        assert all(row["returncode"] == 0 for row in result["patch_commands"])

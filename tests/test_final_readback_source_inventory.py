"""Read-only builder inventory check; no bundle generation/install/native execution."""

from pathlib import Path

from marvd_mcp.bundle import _source_files


def test_same_call_shared_helper_is_in_actual_candidate_source_inventory():
    root = Path(__file__).resolve().parents[1]
    files, _ = _source_files(root, profile_version=4)
    assert (
        files['shared/fabric_readback.py']
        == (root / 'src/marvd_mcp/shared/fabric_readback.py').read_bytes()
    )
    assert files['marvd_mcp_v3.py'] == (root / 'plugin/marvd_mcp_v3.py').read_bytes()

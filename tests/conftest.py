"""Test defaults for the broker.

Autostart is off unless a test asks for it: a unit test must never leave a detached broker
process behind on the developer machine. Tests that exercise the real start path set
``MARVD_BROKER_AUTOSTART=1`` themselves.
"""

import sys
from pathlib import Path

import pytest

# Tests import the repository's ``scripts`` package; make that independent of collection order
# instead of relying on an earlier module having inserted the repository root.
_REPO = str(Path(__file__).resolve().parents[1])
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)


def _hermetic_state_root():
    """Point the default state root at a throwaway folder BEFORE marvd_mcp.config is imported.

    Without this, tests that use the default root wrote into the developer's live
    %LOCALAPPDATA%/MarvD/MCP/v2 and read whatever runtime manifest a real MD had probed there.
    The seeded manifest is the recorded MD 2026.1.149 runtime dump from the fixtures.
    Set MARVD_TEST_LIVE_STATE=1 to run against the real root on purpose."""
    import os
    import shutil
    import tempfile

    if os.environ.get("MARVD_TEST_LIVE_STATE") == "1":
        return
    # LOCALAPPDATA, not MARVD_MCP_STATE: the qualified runtime refuses state overrides
    # without an explicit development opt-in, and tests of that refusal must keep seeing it.
    local = Path(tempfile.mkdtemp(prefix="marvd-test-localappdata-"))
    manifests = local / "MarvD" / "MCP" / "v2" / "manifests"
    manifests.mkdir(parents=True)
    fixture = Path(_REPO) / "tests/fixtures/host-evidence/policy-preparation-probe-runtime.json"
    shutil.copyfile(fixture, manifests / "runtime_api_manifest.json")
    os.environ["LOCALAPPDATA"] = str(local)
    os.environ.pop("MARVD_MCP_STATE", None)


_hermetic_state_root()


@pytest.fixture(autouse=True)
def _no_broker_autostart(monkeypatch):
    monkeypatch.setenv("MARVD_BROKER_AUTOSTART", "0")
    return None


@pytest.fixture(autouse=True)
def _isolate_marvd_environment():
    """Driver code run in-process (owned_context, ServiceAcquisition, submitters) sets MARVD_*
    process variables as its CLI does; restore them so one test's broker root never becomes the
    next test's expected service (full-suite broker_expected_root_mismatch)."""
    import os

    saved = {key: value for key, value in os.environ.items() if key.startswith("MARVD_")}
    yield
    for key in [key for key in os.environ if key.startswith("MARVD_")]:
        if key not in saved:
            del os.environ[key]
    os.environ.update(saved)


@pytest.fixture
def grant_mutation(tmp_path):
    """Broker-owned execution grant for a mutation job (work order D038).

    The fixture records an owned fixture manifest in the broker root and returns the request fields
    the work order requires; a request value alone never grants authority.
    """
    import hashlib

    from marvd_mcp.workorder.policy import load_installation_policy, record_owned_fixture

    def _grant(store, request, *, ref="cdwo-fixture"):
        staging = store.root / "fixtures" / ref
        staging.mkdir(parents=True, exist_ok=True)
        fixture = staging / "fixture.zprj"
        fixture.write_bytes(b"fixture-payload")
        manifest = {
            "work_order_id": "MD-MCP-CDWO-20260922-r1",
            "owner": "cdwo",
            "canonical_path": str(fixture.resolve()),
            "sha256": hashlib.sha256(fixture.read_bytes()).hexdigest(),
            "staging_root": str(staging.resolve()),
            "generation": 1,
        }
        record_owned_fixture(store.root, ref, manifest)
        policy = load_installation_policy(store.root)
        return {
            **request,
            "execution_policy_id": policy["policy_id"],
            "owned_fixture_ref": ref,
            "output_path": str(staging / "edit_result.zprj"),
        }

    return _grant


@pytest.fixture
def simulation_contract(monkeypatch):
    """Install an in-memory exact-build record for a synthetic SDK."""
    from marvd_mcp.shared import build_qualification as builds
    from marvd_mcp.shared.codec import canonical_bytes
    from marvd_mcp.simulation_completion import CONTROL_SIGNATURES

    def install(session, runtime):
        record = builds.InstalledBuildContract(
            "garment_simulation_control_v1",
            session.instance.to_dict()["executable_identity"],
            runtime["md_build"],
            runtime["python_abi"],
            builds.DISPATCHER_VERSION,
            builds.SOURCE_VERSION,
            builds.signature_rows(builds.runtime_signatures(runtime, CONTROL_SIGNATURES)),
            canonical_bytes(
                {
                    "execution_model": "synchronous_bounded_cpu_chunks",
                    "quality_pairs": [[2, 0]],
                    "max_call_steps": 10,
                    "validation_receipts": ["offline-test-fixture"],
                }
            ).decode(),
            "offline-test-fixture",
        )
        records = (*builds.installed_build_contracts(), record)
        monkeypatch.setattr(builds, "installed_build_contracts", lambda: records)

    return install

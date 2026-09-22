"""Related-tests-only scoping for the release qualification script (R7 step 1)."""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from scripts.qualify_release import select_tests_for_changes  # noqa: E402


def test_a_source_change_selects_only_the_tests_that_execute_it():
    selected = select_tests_for_changes({"src/marvd_mcp/broker/store.py": "changed"}, root=REPO)
    assert "tests/test_broker_control_plane.py" in selected
    assert "tests/test_broker_service.py" in selected
    assert "tests/test_consumer_observation.py" not in selected
    assert all(name.startswith("tests/test_") for name in selected)
    assert "tests/test_advanced_runtime.py" not in selected          # pre-existing broken module


def test_unrelated_or_empty_changes_select_nothing():
    assert select_tests_for_changes({}, root=REPO) == []
    assert select_tests_for_changes({"docs/architecture.md": "changed"}, root=REPO) == []
    unrelated = select_tests_for_changes({"scripts/collect_loop_incident.py": "changed"}, root=REPO)
    assert unrelated == []


def test_contract_surface_change_selects_every_test():
    selected = select_tests_for_changes({"src/marvd_mcp/shared/codec.py": "changed"}, root=REPO)
    assert len(selected) >= 20 and "tests/test_broker_service.py" in selected
    plugin_selected = select_tests_for_changes({"plugin/marvd_mcp_v3.py": "changed"}, root=REPO)
    assert plugin_selected == selected


def test_selection_is_bounded():
    selected = select_tests_for_changes({"src/marvd_mcp/shared/codec.py": "changed"}, root=REPO,
                                        max_selected=3)
    assert len(selected) == 3

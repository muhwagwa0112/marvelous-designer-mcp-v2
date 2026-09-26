"""FC aggregation and guarded rollback counterexamples, without native claims."""

import json

import pytest

from marvd_mcp.installation_rollback import inverse_mcp_addition, inverse_plugin_addition
from marvd_mcp.qualification.closeout_report import evaluate_closeout
from scripts.final_closeout import cases_from_suite


def test_fc_062_offline_named_native_test_does_not_fulfil_native_case():
    suite = {
        "selected_nodeids": ["tests/test_fake.py::test_fc_033_fake"],
        "outcomes": {"tests/test_fake.py::test_fc_033_fake": "passed"},
    }
    rows = cases_from_suite([{"id": "FC-033", "level": "native"}], suite, {"path": "suite.json"})
    assert rows[0]["status"] == "NOT_RUN"


def test_fc_063_missing_selection_defect_or_axis_prevents_ready():
    report = {
        "axes": {
            key: True
            for key in (
                "implementation_complete",
                "offline_verified",
                "native_verified",
                "evidence_verified",
                "surface_verified",
                "delivery_verified",
            )
        },
        "open_defects": [{"severity": "P0", "status": "open"}],
    }
    result = evaluate_closeout(report)
    assert not result["product_ready"]
    assert "OPEN_BLOCKING_DEFECT" in result["reasons"]
    assert "FC_SELECTION_INCOMPLETE" in result["reasons"]


def test_unrelated_plugin_changes_survive_candidate_inverse():
    original = {"plugins": [{"m_SourcePath": "user.py"}], "version": 2}
    installed = {**original, "plugins": original["plugins"] + [{"m_SourcePath": "candidate.py"}]}
    current = {
        **installed,
        "plugins": installed["plugins"] + [{"m_SourcePath": "other.py"}],
        "user": 9,
    }
    result = json.loads(
        inverse_plugin_addition(*(json.dumps(x).encode() for x in (original, installed, current)))
    )
    assert result["plugins"] == original["plugins"] + [{"m_SourcePath": "other.py"}]
    assert result["user"] == 9


def test_unrelated_toml_changes_survive_candidate_inverse():
    before = b'model="user-owned"\n'
    installed = before + b'[mcp_servers.marvelous-designer-final-candidate]\ncommand="python"\n'
    current = installed + b"[custom]\nvalue=7\n"
    result = inverse_mcp_addition(before, installed, current, "marvelous-designer-final-candidate")
    assert result == before + b"[custom]\nvalue=7\n"
    with pytest.raises(ValueError, match="ENTRY_CHANGED"):
        inverse_mcp_addition(
            before,
            installed,
            current.replace(b'command="python"', b'command="edited"'),
            "marvelous-designer-final-candidate",
        )

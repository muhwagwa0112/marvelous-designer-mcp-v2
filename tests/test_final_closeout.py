"""FC aggregation and guarded rollback counterexamples, without native claims."""

import json

import pytest

from marvd_mcp.installation_rollback import inverse_mcp_addition, inverse_plugin_addition
from marvd_mcp.qualification.closeout_report import evaluate_closeout
from scripts.closeout_package import checkpoint_gate, checkpoint_markdown
from scripts.final_closeout import cases_from_suite


def passing_report():
    """A fully populated synthetic report; only the aggregation policy is under test."""
    manifests = {
        name: {'path': name + '.json', 'sha256': '0' * 64}
        for name in (
            'source_manifest',
            'runtime_manifest',
            'execution_inputs_manifest',
            'evidence_index',
        )
    }
    return {
        'source_commit': 'a' * 40,
        'artifact_kind': 'checkpoint',
        'axes': {
            key: True
            for key in (
                'implementation_complete',
                'offline_verified',
                'native_verified',
                'evidence_verified',
                'surface_verified',
                'delivery_verified',
                'product_ready',
            )
        },
        'cases': [
            {'id': f'FC-{i:03}', 'status': 'PASS', 'evidence': [{'path': 'e'}]}
            for i in range(1, 65)
        ],
        'existing_rw_cases': [
            {'id': f'RW-{i:03}', 'status': 'PASS', 'evidence': [{'path': 'e'}]}
            for i in range(1, 61)
        ],
        'task_results': [{'id': f'F{i:02}', 'implementation': 'IMPLEMENTED'} for i in range(10)],
        'suite': {
            'selected_nodeids': ['tests/test_one.py::test_one'],
            'outcomes': {'tests/test_one.py::test_one': 'passed'},
            'returncode': 0,
        },
        'required_surface': [
            {
                'id': 'md_scene',
                'required': True,
                'verification': 'PASS',
                'evidence': [{'path': 'e'}],
            }
        ],
        'open_defects': [],
        'production': 'not_touched',
        'remote_push_performed': False,
        'main_changed': False,
        'default_changed': False,
        **manifests,
    }


def test_checkpoint_ready_state_is_computed_from_local_evidence():
    report = passing_report()
    checkpoint_gate(report)
    assert report['artifact_kind'] == 'checkpoint' and report['goal_status'] == 'ACTIVE'
    assert report['product_ready'] is True and report['axes']['product_ready'] is True
    assert report['gate']['product_ready'] is True
    assert 'CHECKPOINT_NOT_RELEASE' in report['gate']['reasons']
    assert 'EXTERNAL_INDEPENDENT_APPROVAL_REQUIRED' not in report['gate']['reasons']
    assert 'READY' in checkpoint_markdown(report)


def test_checkpoint_missing_evidence_is_not_ready_without_external_signer_reason():
    report = passing_report()
    report['evidence_index'] = None
    checkpoint_gate(report)
    assert report['product_ready'] is False and report['gate']['product_ready'] is False
    assert 'MANIFEST_MISSING:evidence_index' in report['gate']['reasons']
    assert not any('EXTERNAL' in reason for reason in report['gate']['reasons'])
    assert 'NOT_READY' in checkpoint_markdown(report)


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

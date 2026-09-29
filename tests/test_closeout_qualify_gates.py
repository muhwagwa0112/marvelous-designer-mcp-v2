"""R05: a failing suite or lint stops the qualify phase before stress,
installation or native work.
"""

import json
from types import SimpleNamespace

import pytest

import scripts.closeout_qualify as qualify_module


@pytest.mark.parametrize(
    "failing,reason",
    [
        ("full-suite", "OFFLINE_TEST_FAILURE_REQUIRES_REPAIR"),
        ("ruff", "LINT_FAILURE_REQUIRES_REPAIR"),
    ],
)
def test_suite_or_lint_failure_stops_before_long_stages(tmp_path, monkeypatch, failing, reason):
    (tmp_path / "execution-inputs").mkdir()
    (tmp_path / "execution-inputs/runtime.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(qualify_module, "read", lambda path: {"files": []})
    monkeypatch.setattr(qualify_module, "require_same_content", lambda *a: None)
    monkeypatch.setattr(qualify_module, "source_manifest", lambda repo: {})
    ran = []

    def command(root, label, argv, **kwargs):
        ran.append(label)
        return {"returncode": 1 if label == failing else 0}

    monkeypatch.setattr(qualify_module, "command", command)
    args = SimpleNamespace(
        output_root=tmp_path, stress_root=tmp_path / "missing", execute_owned_native=True
    )
    assert qualify_module.qualify(args) == 1
    assert "clean-install" not in ran and "changed-source-lock-stress" not in ran
    assert ran[-1] == failing
    stop = json.loads((tmp_path / "native-stop.json").read_text(encoding="utf-8"))
    assert stop["reason"] == reason and stop["native_complete"] is False

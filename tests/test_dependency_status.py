from __future__ import annotations

import json

from marvd_mcp.process import dependency_status


def test_runtime_dependency_observation_overrides_binary_probe(tmp_path):
    observations = tmp_path / "dependency-observations.json"
    observations.write_text(
        json.dumps(
            {
                "zbrush_goz": {
                    "available": None,
                    "installed": True,
                    "operational": False,
                    "status": "input_required",
                    "reason": "Active Maxon license required",
                }
            }
        ),
        encoding="utf-8",
    )

    result = dependency_status(observations)

    assert result["zbrush_goz"]["installed"] is True
    assert result["zbrush_goz"]["operational"] is False
    assert result["zbrush_goz"]["available"] is None
    assert result["zbrush_goz"]["status"] == "input_required"

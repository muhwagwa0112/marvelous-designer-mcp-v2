from __future__ import annotations

from marvd_mcp.install import _without_legacy_plugin


def test_cutover_filter_removes_only_legacy_marvelous_plugin():
    settings = {
        "version": 2,
        "plugins": [
            {
                "m_PlugInTitle": "md_start_listener",
                "m_SourcePath": "C:/Users/me/.codex/vendor_imports/marvelous-designer-mcp/start.py",
            },
            {
                "m_PlugInTitle": "MarvD MCP Dispatcher",
                "m_SourcePath": "D:/MarvD/plugin/marvd_mcp_dispatcher.py",
            },
            {"m_PlugInTitle": "Other", "m_SourcePath": "D:/Other/plugin.py"},
        ],
    }
    filtered = _without_legacy_plugin(settings)
    assert [item["m_PlugInTitle"] for item in filtered["plugins"]] == [
        "MarvD MCP Dispatcher",
        "Other",
    ]

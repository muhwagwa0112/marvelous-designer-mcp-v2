from marvd_mcp.native_retopology import _target_information_observed


def test_only_unavailable_category_can_be_absent_with_native_pattern_identity():
    runtime = {"md_build": "2026.1.263.59265", "python_abi": "cpython-311"}
    row = {
        "name": "PanelA",
        "field_errors": {"category": ["unavailable"]},
        "information": {"name": "PanelA", "uuid": "native-id-12"},
    }
    assert _target_information_observed(row, runtime)
    for information in (
        None,
        {},
        {"name": "PanelB", "uuid": "native-id-12"},
        {"name": "PanelA", "uuid": "0"},
    ):
        assert not _target_information_observed({**row, "information": information}, runtime)
    assert not _target_information_observed(
        {**row, "field_errors": {**row["field_errors"], "fabric_index": ["unavailable"]}}, runtime
    )
    assert not _target_information_observed(row, {**runtime, "md_build": "another build"})

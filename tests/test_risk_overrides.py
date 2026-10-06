"""Persistent-configuration calls need a confirmation; path validators are read-only."""

from __future__ import annotations

import pytest

from marvd_mcp.manifest import infer_risk
from marvd_mcp.models import Risk


@pytest.mark.parametrize(
    "name",
    [
        "RegisterPythonScript",
        "RegisterPythonScriptW",
        "RegisterPythonScriptFolder",
        "RegisterPythonScriptFolderW",
        "SetBasePath",
        "SetAssetShareRoot",
        "AddUserCustomLibraryFolder",
        "AddUserCustomLibraryFolderW",
        "CreateUserCustomLibrary",
    ],
)
def test_persistent_configuration_is_destructive(name):
    assert infer_risk(name, "utility_api") == Risk.DESTRUCTIVE


@pytest.mark.parametrize("name", ["CleanFilePath", "ValidateCLOFile", "ValidateCLOFileW"])
def test_path_validators_are_read_only(name):
    assert infer_risk(name, "utility_api") == Risk.READ_ONLY


def test_rest_calls_stay_external():
    assert infer_risk("SetBasePath", "rest_api") == Risk.EXTERNAL

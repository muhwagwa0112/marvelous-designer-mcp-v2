"""Test defaults for the broker.

Autostart is off unless a test asks for it: a unit test must never leave a detached broker
process behind on the developer machine. Tests that exercise the real start path set
``MARVD_BROKER_AUTOSTART=1`` themselves.
"""
import pytest


@pytest.fixture(autouse=True)
def _no_broker_autostart(monkeypatch):
    monkeypatch.setenv("MARVD_BROKER_AUTOSTART", "0")
    return None

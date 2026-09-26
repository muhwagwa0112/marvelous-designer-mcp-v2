"""Capture the actual complete pytest selection and outcomes for F09."""

import json
import os
from pathlib import Path

_selected = []
_outcomes = {}
_details = {}
_collection_errors = []


def pytest_collection_finish(session):
    _selected.extend(item.nodeid for item in session.items)


def pytest_collectreport(report):
    if report.failed:
        _collection_errors.append(str(report.longrepr))


def pytest_runtest_logreport(report):
    if report.failed or report.skipped:
        _outcomes[report.nodeid] = report.outcome
        _details[report.nodeid] = str(report.longrepr)
    elif report.when == "call" and report.nodeid not in _outcomes:
        _outcomes[report.nodeid] = report.outcome


def pytest_sessionfinish(session, exitstatus):
    destination = Path(os.environ["MARVD_CLOSEOUT_PYTEST_REPORT"])
    with destination.open("x", encoding="utf-8") as stream:
        json.dump(
            {
                "selected_nodeids": _selected,
                "outcomes": _outcomes,
                "details": _details,
                "collection_errors": _collection_errors,
                "returncode": int(exitstatus),
            },
            stream,
            ensure_ascii=False,
            indent=2,
        )

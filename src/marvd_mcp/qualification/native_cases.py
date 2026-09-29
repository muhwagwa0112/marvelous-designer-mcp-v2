"""Native evidence ingestion. Every acceptance path uses the same strict validator."""

from __future__ import annotations

import json
from pathlib import Path

from .execution_evidence import AssertionResult
from .native_evaluators import NATIVE_CASES
from .native_evidence import (
    NativeRunInvalid,
    NativeValidationContext,  # noqa: F401 - re-exported
    ValidatedNativeRun,
    classify_historical_native_run,  # noqa: F401 - re-exported
    thaw,
    validate_native_run,
)

REPO = Path(__file__).resolve().parents[3]
DEFAULT_RUN_PATH = REPO / "artifacts" / "md-mcp-remaining-20260923" / "native" / "native-run.json"


def load_native_run(path=None, *, export_root=None, context=None):
    source = Path(path) if path is not None else DEFAULT_RUN_PATH
    if not source.is_file():
        return None
    return validate_native_run(source, export_root=export_root or source.parent, context=context)


def recorded_cases(payload):
    if not isinstance(payload, ValidatedNativeRun):
        raise NativeRunInvalid("VALIDATED_NATIVE_RUN_REQUIRED")
    return {row["case_id"]: row for row in payload["cases"]}


def _assertion(payload, case_id):
    row = recorded_cases(payload).get(case_id)
    if row is None:
        raise NativeRunInvalid("NATIVE_CASE_NOT_RECORDED:" + str(case_id))
    return AssertionResult(
        name=str(row.get("name") or case_id),
        passed=row["passed"],
        case_id=case_id,
        expected=thaw(row["expected"]),
        actual=thaw(row["actual"]),
        detail=json.dumps(
            {
                "observed_run_id": payload["run_id"],
                "execution_origin": "recorded_replay",
                "native_executed_now": False,
                "source_sha256": payload.source_sha256,
                "evidence": thaw(row["evidence"]),
            },
            sort_keys=True,
        ),
    )


def native_case_runner(*, case_id, selection=None, options=None):
    options = dict(options or {})
    payload = load_native_run(
        options.get("native_run_path"),
        export_root=options.get("native_export_root"),
        context=options.get("native_validation_context"),
    )
    if payload is None:
        raise NativeRunInvalid("NATIVE_RUN_MISSING")
    return {
        **_assertion(payload, case_id).as_dict(),
        "execution_origin": "recorded_replay",
        "native_executed_now": False,
        "observed_run_id": payload["run_id"],
        "replay_run_id": options.get("replay_run_id") or "unspecified",
    }


def assertions_from_native_run(payload, case_ids=None, *, export_root=None, context=None):
    if not isinstance(payload, ValidatedNativeRun):
        payload = validate_native_run(payload, export_root=export_root, context=context)
    wanted = set(case_ids or NATIVE_CASES)
    return tuple(
        _assertion(payload, case) for case in sorted(wanted) if case in recorded_cases(payload)
    )


def native_run_summary(payload):
    if not isinstance(payload, ValidatedNativeRun):
        raise NativeRunInvalid("VALIDATED_NATIVE_RUN_REQUIRED")
    return {
        "observed_run_id": payload["run_id"],
        "execution_origin": "recorded_replay",
        "native_executed_now": False,
        "mutations_allowed": False,
        "integrity_verified": payload.integrity_verified,
        "authenticity_reverified_on_original_"
        "host": payload.authenticity_reverified_on_original_host,
        "source_sha256": payload.source_sha256,
        "cases": {
            k: {"passed": v["passed"], "evidence": thaw(v["evidence"])}
            for k, v in recorded_cases(payload).items()
        },
    }

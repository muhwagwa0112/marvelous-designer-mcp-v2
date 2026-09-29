"""Case observations derived from existing native wire and separate host evidence.

Producer contract:
derive_native_actual(case_id, receipts, commands, observations, *, expectations=None).
RW049/050 require trusted context.case_expectations with reads selector templates,
source_sha256 and expected_patterns/fabric_assets or before_snapshot/fabric_index_map.
Job reads are original JobStore rows or normalize_job_read outputs retaining raw_job.
The helper derives correlated receipt/result hashes from nested real operation results;
normalization metadata is never a replacement for the original raw response.
No native wire or plugin payload changes are required.
receipts/commands are corresponding verified v4 receipts/ParsedCommands. observations
maps evidence role to a list of JSON objects. readback stores the raw case inputs below,
not a signed aggregate. Producer may call the helper before writing row.actual; admission
recomputes it after authenticating raw receipts and hashing every external observation.

RW044 host_observation: user_instances_before/after (OS identity lists).
RW049 readback mirrors signed raw_reopen_observation/restored_reopen_observation.
Trusted expectations: expected_patterns [{name,fabric_index}], fabric_assets
[{name,sha256}], source_sha256, unit_binding, reads selectors for both observations.
Signed pattern projection: name, fabric_index, dimensions ({geometry: ...} template).
Signed fabric projection: name. Source hashes and expected patterns must match the
trusted expectation, never unsigned values chosen by the evidence packet.
RW050 expectations: before_snapshot, source_sha256, fabric_index_map, restore_phase,
reads.scene_after. The existing compare_restored_snapshot handles normalized rows;
document/instance identities remain significant. readback.scene_before must match
that trusted snapshot, and scene_after must match the authenticated projection.
RW051 client_observation: client_returncode, transport ('stdio'), job_state,
reads (two job/result objects), native_entries_before/after, request_id.
RW052 restart_observation: request_id, projection_before (null), reads (two equal
post-restart job/result objects), native_entries_before/after, job_events_before/after,
broker_before/after (distinct identity strings). readback: mutation_request_id and
name_after (rename) or artifact_sha256_before/after (save).
All external observations remain host evidence, never authenticated native statements.
"""

import math
from collections.abc import Mapping
from copy import deepcopy

from ..scene.restoration import compare_restored_snapshot
from ..shared.codec import NativeCodec, digest

NATIVE_CASES = ("RW-044", "RW-049", "RW-050", "RW-051", "RW-052")
REQUIRED_ROLES = {
    "RW-044": {"launch", "host_observation", "command", "native_receipt", "readback"},
    "RW-049": {"launch", "host_observation", "command", "native_receipt", "readback", "asset"},
    "RW-050": {"launch", "host_observation", "command", "native_receipt", "readback", "asset"},
    "RW-051": {
        "launch",
        "host_observation",
        "command",
        "native_receipt",
        "readback",
        "client_observation",
    },
    "RW-052": {
        "launch",
        "host_observation",
        "command",
        "native_receipt",
        "readback",
        "restart_observation",
    },
}
MUTATIONS = {
    "api.pattern_api.SetPatternPieceName": "rename",
    "api.export_api.ExportZPrjW": "save",
    "workflow.save_project": "save",
}


def _one(observations, role):
    rows = observations.get(role, ())
    if len(rows) != 1 or not isinstance(rows[0], Mapping):
        raise ValueError("ONE_RAW_OBSERVATION_REQUIRED:" + role)
    return rows[0]


def _equal_nonempty(obj, before, after):
    return before in obj and after in obj and obj[before] is not None and obj[before] == obj[after]


def _delta(obj, before, after):
    if any(type(obj.get(k)) is not int or obj[k] < 0 for k in (before, after)):
        raise ValueError("NATIVE_COUNTER_REQUIRED")
    return obj[after] - obj[before]


def normalize_job_read(raw_job, receipts, *, request_id):
    """Project a real JobStore row/lookup without modifying or losing its raw bytes' value.

    Accepts {job_id,state,result}, {at,state,result:{job_id,...journey/operations...}}
    or {job:{...}}. Correlates a complete nested operation result by request_id and
    compares every native result axis/payload/artifact against the verified receipt.
    receipt_ref.receipt_hash is checked when present; otherwise the hash is computed
    from that matched receipt, with the raw nested result digest preserved separately.
    This helper assumes receipts already passed the v4 verifier; it does not sign data.
    """
    if not isinstance(raw_job, Mapping):
        raise ValueError("RAW_JOB_REQUIRED")
    job = raw_job.get("job", raw_job)
    if not isinstance(job, Mapping):
        raise ValueError("RAW_JOB_REQUIRED")
    result = job.get("result")
    job_id = job.get("job_id") or (result.get("job_id") if isinstance(result, Mapping) else None)
    matches = [r for r in receipts if r["request_id"] == request_id and r["job_id"] == job_id]
    if len(matches) != 1 or job.get("state") != "completed":
        raise ValueError("JOB_TERMINAL_BINDING_MISMATCH")
    receipt = matches[0]
    fields = (
        "request_id",
        "transport_state",
        "api_outcome",
        "postcondition_state",
        "effect_state",
        "native_started",
        "evidence_origin",
        "result",
        "artifacts",
    )
    candidates = []

    def visit(value):
        if isinstance(value, Mapping):
            if (
                value.get("request_id") == request_id
                and "result" in value
                and "api_outcome" in value
            ):
                candidates.append(value)
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(result)
    if not candidates:
        raise ValueError("CORRELATED_JOB_OPERATION_MISSING")
    for candidate in candidates:
        if any(
            k not in candidate or digest(candidate[k]) != digest(receipt["operation_result"][k])
            for k in fields
        ):
            raise ValueError("JOB_NATIVE_RESULT_MISMATCH")
        reference = candidate.get("receipt_ref")
        if reference is not None:
            if (
                not isinstance(reference, Mapping)
                or reference.get("request_id", request_id) != request_id
            ):
                raise ValueError("JOB_RECEIPT_REFERENCE_MISMATCH")
            if reference.get("receipt_hash") is not None and reference["receipt_hash"] != digest(
                receipt
            ):
                raise ValueError("JOB_RECEIPT_HASH_MISMATCH")
    hashes = sorted({digest(candidate) for candidate in candidates})
    return {
        "job_id": job_id,
        "state": job["state"],
        "result": {
            "request_id": request_id,
            "receipt_hash": digest(receipt),
            "result_sha256": digest(receipt["operation_result"]),
            "raw_result_sha256": hashes,
        },
        "raw_job": deepcopy(raw_job),
        "raw_job_sha256": digest(raw_job),
    }


def _two_reads(obj, receipt):
    reads = obj.get("reads")
    if not isinstance(reads, list) or len(reads) != 2:
        return False
    normalized = []
    try:
        for row in reads:
            if not isinstance(row, Mapping):
                return False
            value = normalize_job_read(
                row.get("raw_job", row), [receipt], request_id=receipt["request_id"]
            )
            if "raw_job" in row and any(
                row.get(k) != value[k] for k in ("job_id", "state", "result", "raw_job_sha256")
            ):
                return False
            normalized.append({k: value[k] for k in ("job_id", "state", "result")})
    except (ValueError, TypeError, KeyError):
        return False
    return normalized[0] == normalized[1]


def normalize_reconciliation_read(raw_job, receipts, *, request_id, before_job, observed_by):
    """RW052: authenticate the adopted receipt while preserving another broker's verdict.

    before_job is the raw verdict captured AFTER restart and BEFORE reconciliation.
    A recovery transition running->unknown is separate from this preservation check.
    No completed state or fabricated operation-result triple is required here.
    """
    if not isinstance(raw_job, Mapping) or not isinstance(before_job, Mapping):
        raise ValueError("RAW_RECONCILIATION_JOB_REQUIRED")
    job = raw_job.get("job", raw_job)
    if not isinstance(job, Mapping) or any(
        k not in job or k not in before_job for k in ("job_id", "state", "result")
    ):
        raise ValueError("RECONCILIATION_VERDICT_REQUIRED")
    if any(digest(job[k]) != digest(before_job[k]) for k in ("job_id", "state", "result")):
        raise ValueError("RECONCILIATION_JOB_VERDICT_OVERWRITTEN")
    matches = [
        r for r in receipts if r["request_id"] == request_id and r["job_id"] == job["job_id"]
    ]
    if len(matches) != 1:
        raise ValueError("RECONCILIATION_JOB_REQUEST_MISMATCH")
    receipt = matches[0]
    entries = job.get("settled_receipts")
    if not isinstance(entries, list):
        raise ValueError("SETTLED_RECEIPTS_REQUIRED")
    selected = [r for r in entries if isinstance(r, Mapping) and r.get("request_id") == request_id]
    if len(selected) != 1:
        raise ValueError("SETTLED_RECEIPT_MISSING_OR_DUPLICATE")
    entry = selected[0]
    projection = entry.get("projection")
    if not isinstance(projection, Mapping):
        raise ValueError("SETTLED_PROJECTION_REQUIRED")
    expected = {
        "request_id": request_id,
        "receipt_hash": digest(receipt),
        "classification": "late_receipt",
        "issued_by": receipt["broker_id"],
        "observed_by": observed_by,
        "command_state": "receipted",
        "native_started": receipt["operation_result"]["native_started"],
        **{
            k: receipt[k]
            for k in (
                "transport_state",
                "native_entry_state",
                "api_outcome",
                "effect_state",
                "postcondition_state",
            )
        },
    }
    if not observed_by or observed_by == receipt["broker_id"]:
        raise ValueError("RECONCILIATION_OBSERVER_IDENTITY_INVALID")
    if any(k not in projection or digest(projection[k]) != digest(v) for k, v in expected.items()):
        raise ValueError("SETTLED_PROJECTION_BINDING_MISMATCH")
    if (
        entry.get("origin") != "observation_of_another_broker_instance"
        or entry.get("observed_by") != observed_by
    ):
        raise ValueError("SETTLED_PROJECTION_ORIGIN_MISMATCH")
    return {
        "job_id": job["job_id"],
        "state": job["state"],
        "result": deepcopy(job["result"]),
        "projection": deepcopy(projection),
        "job_verdict_unchanged": True,
        "raw_job": deepcopy(raw_job),
        "raw_job_sha256": digest(raw_job),
    }


def _reconciliation_reads(obj, receipt):
    reads = obj.get("reads")
    if not isinstance(reads, list) or len(reads) != 2:
        return False
    normalized = []
    try:
        for row in reads:
            if not isinstance(row, Mapping):
                return False
            value = normalize_reconciliation_read(
                row.get("raw_job", row),
                [receipt],
                request_id=receipt["request_id"],
                before_job=obj.get("job_before_settlement"),
                observed_by=obj.get("broker_after"),
            )
            if "raw_job" in row and any(row.get(k) != value[k] for k in value):
                return False
            normalized.append({k: value[k] for k in ("job_id", "state", "result", "projection")})
    except (ValueError, TypeError, KeyError):
        return False
    return normalized[0] == normalized[1]


def signed_projection(spec, receipts, commands, *, unit_binding=None, snapshot_anchor=None):
    """Trusted selector template; leaves read existing wire, never a case aggregate.

    Leaf {request_id, source: native_return|command|receipt, pointer: RFC6901}.
    Containers recurse. A {geometry: {input, lines, index, name}} node runs the
    production geometry parser, using trusted unit_binding. All four are selectors.
    """
    if isinstance(spec, list):
        return [
            signed_projection(
                v, receipts, commands, unit_binding=unit_binding, snapshot_anchor=snapshot_anchor
            )
            for v in spec
        ]
    if not isinstance(spec, Mapping):
        raise ValueError("SIGNED_SELECTOR_REQUIRED")
    if set(spec) == {"snapshot"}:
        from .snapshot_projection import project_signed_snapshot

        return project_signed_snapshot(
            spec["snapshot"],
            receipts,
            commands,
            anchor=snapshot_anchor,
            resolve=lambda leaf: signed_projection(
                leaf, receipts, commands, unit_binding=unit_binding
            ),
        )
    if set(spec) == {"geometry"}:
        from ..adapters.md2026_geometry import parse_observed_geometry
        from ..workflows.fixture_observation import dimensions_from_geometry

        value = signed_projection(spec["geometry"], receipts, commands, unit_binding=unit_binding)
        geometry = parse_observed_geometry(
            value["input"],
            value["lines"],
            pattern_index=value["index"],
            expected_name=value["name"],
        )
        dims = dimensions_from_geometry(
            dict(geometry=geometry, unit_binding=unit_binding, native_receipts=[])
        )
        return {key: dims[key] for key in ("width_mm", "height_mm")}
    if "request_id" in spec:
        if set(spec) != {"request_id", "source", "pointer"}:
            raise ValueError("SIGNED_SELECTOR_FIELDS")
        matches = [
            (r, c)
            for r, c in zip(receipts, commands, strict=False)
            if r["request_id"] == spec["request_id"]
        ]
        if len(matches) != 1:
            raise ValueError("SIGNED_READ_MISSING_OR_DUPLICATE")
        receipt, command = matches[0]
        if spec["source"] == "native_return":
            value = NativeCodec().decode(receipt["operation_result"]["result"])
            if isinstance(value, dict) and "native_return" in value:
                value = value["native_return"]
            # Several MD getters return JSON strings inside the codec value.
            if isinstance(value, str) and spec["pointer"]:
                from ..shared.command_v4 import parse_strict_json

                value = parse_strict_json(value)
        elif spec["source"] == "command":
            value = command.request_view
        elif spec["source"] == "receipt":
            value = receipt
        else:
            raise ValueError("SIGNED_SELECTOR_SOURCE")
        pointer = spec["pointer"]
        if not isinstance(pointer, str) or (pointer and not pointer.startswith('/')):
            raise ValueError("SIGNED_SELECTOR_POINTER")
        for part in pointer.split('/')[1:]:
            key = part.replace('~1', '/').replace('~0', '~')
            value = value[int(key)] if isinstance(value, list) else value[key]
        return value
    return {
        key: signed_projection(
            value, receipts, commands, unit_binding=unit_binding, snapshot_anchor=snapshot_anchor
        )
        for key, value in spec.items()
    }


def _require_same(raw, signed):
    # Compare only the fields selected by the trusted template; derive exclusively
    # from signed fields, so extra unsigned metadata cannot influence a verdict.
    if isinstance(signed, dict):
        if not isinstance(raw, Mapping):
            raise ValueError("UNSIGNED_READBACK_MISMATCH")
        for key, value in signed.items():
            if key not in raw:
                raise ValueError("UNSIGNED_READBACK_MISMATCH")
            _require_same(raw[key], value)
    elif isinstance(signed, list):
        if not isinstance(raw, list) or len(raw) != len(signed):
            raise ValueError("UNSIGNED_READBACK_MISMATCH")
        for left, right in zip(raw, signed, strict=False):
            _require_same(left, right)
    elif raw != signed or type(raw) is not type(signed):
        raise ValueError("UNSIGNED_READBACK_MISMATCH")


def _bound_read(rb, expectations, key, receipts, commands):
    spec = expectations['reads'][key]
    value = signed_projection(
        spec,
        receipts,
        commands,
        unit_binding=expectations.get('unit_binding'),
        snapshot_anchor=expectations.get('before_snapshot'),
    )
    if set(spec) == {'snapshot'}:
        comparison = compare_restored_snapshot(
            value, rb[key], {r['index']: r['index'] for r in value['fabrics']}
        )
        if not comparison['matches']:
            raise ValueError('UNSIGNED_SNAPSHOT_READBACK_MISMATCH')
        if (
            'document_observation' in value
            and rb[key].get('document_observation', {}).get('active_path')
            != value['document_observation']['active_path']
        ):
            raise ValueError('UNSIGNED_SNAPSHOT_PROJECT_PATH_MISMATCH')
    else:
        _require_same(rb[key], value)
    return value


def _native_postcondition(receipt, command):
    """Decode unchanged production codec; return is not itself evidence of an effect."""
    result = NativeCodec().decode(receipt["operation_result"]["result"])
    operation = command.request_view["operation"]
    capability = operation["capability_id"]
    if not isinstance(result, dict) or not isinstance(result.get("postcondition"), dict):
        return False
    post = result["postcondition"]
    if capability == "api.pattern_api.SetPatternPieceName":
        args, kwargs = operation["args"], operation["kwargs"]
        index = args[0] if len(args) > 0 else kwargs.get("_patternIndex")
        name = args[1] if len(args) > 1 else kwargs.get("_patternName")
        return (
            post.get("adapter") == "pattern_name_matches"
            and type(index) is int
            and post.get("pattern_index") == index
            and isinstance(name, str)
            and post.get("expected") == name
            and post.get("after") == name
        )
    if MUTATIONS.get(capability) == "save":
        return (
            post.get("adapter") == "artifact_presence"
            and post.get("fresh_path") is True
            and bool(receipt["artifacts"])
            and isinstance(result.get("native_return"), str)
            and any(
                a["path"] == result["native_return"] and a.get("sha256")
                for a in receipt["artifacts"]
            )
        )
    return receipt["postcondition_state"] == "passed"


def derive_native_actual(case_id, receipts, commands, observations, *, expectations=None):
    """Compute the aggregate; never ask the plugin to sign host-side observations."""
    rb = _one(observations, "readback")
    if case_id == "RW-044":
        launch, host = _one(observations, "launch"), _one(observations, "host_observation")
        return {
            "host_matches_launch": all(
                k in launch and launch[k] == host.get(k)
                for k in ("pid", "creation_time", "exe_sha256", "candidate_id")
            ),
            "user_instances_touched": 0
            if _equal_nonempty(host, "user_instances_before", "user_instances_after")
            else 1,
        }
    if case_id in {"RW-049", "RW-050"} and not expectations:
        raise ValueError("TRUSTED_CASE_EXPECTATIONS_REQUIRED")
    if case_id == "RW-049":
        if (
            not expectations.get("reopen_artifact_sha256")
            or rb.get("reopen_artifact_sha256_before") != expectations["reopen_artifact_sha256"]
            or rb.get("reopen_artifact_sha256_after") != expectations["reopen_artifact_sha256"]
        ):
            raise ValueError("REOPEN_ARTIFACT_CHANGED_OR_UNBOUND")
        raw = _bound_read(rb, expectations, "raw_reopen_observation", receipts, commands)
        restored = _bound_read(rb, expectations, "restored_reopen_observation", receipts, commands)
        patterns = raw["patterns"]
        expected = expectations["expected_patterns"]
        _require_same(rb["expected_patterns"], expected)
        fabrics = restored["fabrics"]
        assets = expectations["fabric_assets"]
        hashes = (
            [f["sha256"] for f in assets]
            if sorted(f["name"] for f in fabrics) == sorted(f["name"] for f in assets)
            else []
        )
        return {
            "rename_persisted": len(patterns) == len(expected) == 2
            and all(p["name"] == e["name"] for p, e in zip(patterns, expected, strict=False)),
            "assignment_persisted": len(patterns) == len(expected) == 2
            and all(
                p["fabric_index"] == e["fabric_index"]
                for p, e in zip(patterns, expected, strict=False)
            ),
            "source_unchanged": rb.get("source_sha256_before")
            == rb.get("source_sha256_after")
            == expectations["source_sha256"],
            "raw_reopen_before_supplement": type(rb.get("raw_observation_sequence")) is int
            and type(rb.get("first_supplement_sequence")) is int
            and rb["raw_observation_sequence"] < rb["first_supplement_sequence"],
            "pattern_dimensions_mm": [
                [p["dimensions"]["width_mm"], p["dimensions"]["height_mm"]] for p in patterns
            ],
            "distinct_fabric_count": len(set(hashes))
            if all(isinstance(h, str) and len(h) == 64 for h in hashes)
            else 0,
        }
    if case_id == "RW-050":
        before = expectations["before_snapshot"]
        _require_same(rb["scene_before"], before)
        after = _bound_read(rb, expectations, "scene_after", receipts, commands)
        comparison = compare_restored_snapshot(
            before, after, {int(k): v for k, v in expectations["fabric_index_map"].items()}
        )
        return {
            "scene_matches": comparison["matches"],
            "document_matches": bool(before.get("document_id"))
            and before["document_id"] == after.get("document_id"),
            "instance_matches": bool(before.get("instance"))
            and before["instance"] == after.get("instance"),
            "source_unchanged": rb.get("source_sha256_before")
            == rb.get("source_sha256_after")
            == expectations["source_sha256"],
            "restore_grant_verified": rb.get("restore_phase")
            == expectations.get("restore_phase")
            == "verified",
        }
    if case_id == "RW-051":
        client = _one(observations, "client_observation")
        if client.get("request_id") not in {r["request_id"] for r in receipts}:
            raise ValueError("CLIENT_REQUEST_MISMATCH")
        receipt = next(r for r in receipts if r["request_id"] == client["request_id"])
        return {
            "stdio_client_exited": client.get("transport") == "stdio"
            and type(client.get("client_returncode")) is int,
            "job_completed": _two_reads(client, receipt),
            "two_reads_identical": _two_reads(client, receipt),
            "native_reentry_delta": _delta(client, "native_entries_before", "native_entries_after"),
        }
    if case_id == "RW-052":
        restart = _one(observations, "restart_observation")
        matches = [
            (r, c)
            for r, c in zip(receipts, commands, strict=False)
            if r["request_id"] == rb.get("mutation_request_id")
        ]
        if len(matches) != 1 or restart.get("request_id") != rb.get("mutation_request_id"):
            raise ValueError("MUTATION_REQUEST_MISMATCH")
        receipt, command = matches[0]
        capability = command.request_view["operation"]["capability_id"]
        kind = MUTATIONS.get(capability)
        post_ok = _native_postcondition(receipt, command)
        if kind == "rename":
            decoded = NativeCodec().decode(receipt["operation_result"]["result"])
            readback_ok = (
                isinstance(decoded, dict)
                and isinstance(decoded.get("postcondition"), dict)
                and rb.get("name_after") == decoded["postcondition"].get("after")
            )
        elif kind == "save":
            readback_ok = _equal_nonempty(
                rb, "artifact_sha256_before", "artifact_sha256_after"
            ) and any(a["sha256"] == rb["artifact_sha256_after"] for a in receipt["artifacts"])
        else:
            readback_ok = False
        return {
            "capability_id": capability,
            "mutation_kind": kind,
            "projection_gap": "projection_before" in restart
            and restart["projection_before"] is None,
            "job_verdict_unchanged": _reconciliation_reads(restart, receipt),
            "restart_readback": _reconciliation_reads(restart, receipt)
            and readback_ok
            and isinstance(restart.get("broker_before"), str)
            and bool(restart["broker_before"])
            and isinstance(restart.get("broker_after"), str)
            and bool(restart["broker_after"])
            and restart["broker_before"] != restart["broker_after"],
            "postcondition": post_ok and receipt["postcondition_state"] == "passed",
            "applied_effect": receipt["effect_state"] == "applied",
            "native_reentry_delta": _delta(
                restart, "native_entries_before", "native_entries_after"
            ),
            "duplicate_event_delta": _delta(restart, "job_events_before", "job_events_after"),
        }
    raise ValueError("UNKNOWN_NATIVE_CASE")


def _true(actual, *keys):
    return all(actual.get(key) is True for key in keys)


def _zero(actual, key):
    return type(actual.get(key)) is int and actual[key] == 0


def _dimensions(value):
    return (
        isinstance(value, list)
        and len(value) == 2
        and all(
            isinstance(p, list)
            and len(p) == 2
            and all(
                type(v) in (int, float) and math.isfinite(v) and abs(v - target) <= 0.1 + 1e-9
                for v, target in zip(p, (100, 150), strict=False)
            )
            for p in value
        )
    )


def evaluate_native_case(case_id, actual, receipts, commands):
    if not isinstance(actual, Mapping) or not receipts:
        return False
    if any(
        r["native_entry_state"] != "returned"
        or r["operation_result"]["native_started"] is not True
        or r["api_outcome"] != "success"
        or r["postcondition_state"] not in {"passed", "not_applicable"}
        for r in receipts
    ):
        return False
    if case_id == "RW-044":
        return _true(actual, "host_matches_launch") and _zero(actual, "user_instances_touched")
    if case_id == "RW-049":
        return (
            _true(
                actual,
                "rename_persisted",
                "assignment_persisted",
                "source_unchanged",
                "raw_reopen_before_supplement",
            )
            and _dimensions(actual.get("pattern_dimensions_mm"))
            and actual.get("distinct_fabric_count") == 3
        )
    if case_id == "RW-050":
        return _true(
            actual,
            "scene_matches",
            "document_matches",
            "instance_matches",
            "source_unchanged",
            "restore_grant_verified",
        )
    if case_id == "RW-051":
        return _true(
            actual, "stdio_client_exited", "job_completed", "two_reads_identical"
        ) and _zero(actual, "native_reentry_delta")
    if case_id == "RW-052":
        return (
            _true(
                actual,
                "projection_gap",
                "restart_readback",
                "postcondition",
                "applied_effect",
                "job_verdict_unchanged",
            )
            and _zero(actual, "native_reentry_delta")
            and _zero(actual, "duplicate_event_delta")
            and MUTATIONS.get(actual.get("capability_id")) == actual.get("mutation_kind")
            and actual.get("mutation_kind") in {"rename", "save"}
        )
    return False

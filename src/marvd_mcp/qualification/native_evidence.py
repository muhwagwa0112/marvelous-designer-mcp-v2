"""Strict, read-only native evidence admission using the existing v4 verifier.

The context is supplied by the original host's caller, never inferred from untrusted evidence.
Portable callers without the original secret must report integrity only, not authenticity.
"""

from __future__ import annotations

import hashlib
import json
import re
import stat
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Any

from ..shared.codec import digest
from ..shared.command_v4 import parse_command, parse_strict_json, validate_receipt_v4
from ..shared.protocol import InstanceIdentity
from .native_evaluators import (
    NATIVE_CASES,
    REQUIRED_ROLES,
    derive_native_actual,
    evaluate_native_case,
)


class NativeRunInvalid(ValueError):
    """Evidence is invalid or unqualified; no pass may be inferred."""


@dataclass(frozen=True)
class NativeValidationContext:
    run_id: str
    candidate_id: str
    source_commit: str
    runtime_fingerprint: str
    instance: InstanceIdentity
    authority_root: str
    secret: bytes = field(repr=False)
    source_content_manifest_sha256: str = ""
    execution_inputs_sha256: str = ""
    command_sha256_by_case: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    case_expectations: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    case_records_sha256: str = ""


@dataclass(frozen=True)
class ValidatedNativeRun(Mapping):
    """Deeply immutable admission result. It confers no live mutation authority."""

    payload: Mapping[str, Any]
    source_sha256: str
    integrity_verified: bool = True
    authenticity_reverified_on_original_host: bool = True

    def __getitem__(self, key):
        return self.payload[key]

    def __iter__(self):
        return iter(self.payload)

    def __len__(self):
        return len(self.payload)


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({k: _freeze(v) for k, v in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(v) for v in value)
    return value


def thaw(value):
    if isinstance(value, Mapping):
        return {k: thaw(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [thaw(v) for v in value]
    return value


def _require(condition, reason):
    if not condition:
        raise NativeRunInvalid(reason)


def _path(root, name):
    _require(
        isinstance(name, str) and bool(name) and "\\" not in name and ":" not in name,
        "EVIDENCE_PATH_INVALID",
    )
    parts = PurePosixPath(name)
    _require(
        not parts.is_absolute() and all(p not in {"", ".", ".."} for p in name.split("/")),
        "EVIDENCE_PATH_ESCAPE",
    )
    target = root
    for part in parts.parts:
        target = target / part
        info = target.lstat()
        _require(
            not target.is_symlink()
            and not (
                getattr(info, "st_file_attributes", 0)
                & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
            ),
            "EVIDENCE_REPARSE",
        )
    _require(
        target.resolve().is_relative_to(root.resolve()) and target.is_file(), "EVIDENCE_PATH_ESCAPE"
    )
    return target


def validate_native_run(
    source, *, export_root, context: NativeValidationContext
) -> ValidatedNativeRun:
    """Validate JSON path/bytes/mapping; raise NativeRunInvalid on any admission failure.

    schema_version=2, run/candidate/source/runtime and manifest hashes must equal context.
    cases: case_id, passed(bool), expected(summary), actual(object), evidence(list of refs).
    Each ref: path, sha256, size, role, run_id, case_id, candidate_id, dependencies(list[path]).
    receipt refs additionally name command_path. readback JSON contains raw observations
    documented by derive_native_actual. Native command and receipt are unchanged v4 wire.
    context.command_sha256_by_case binds the sealed run to its original commands.
    All nested dependencies and signed receipt artifacts must resolve to indexed refs.
    """
    try:
        if isinstance(source, Mapping):
            raw = json.dumps(thaw(source), allow_nan=False).encode()
        elif isinstance(source, bytes):
            raw = source
        else:
            raw = Path(source).read_bytes()
        payload = dict(parse_strict_json(raw))
        _require(
            type(payload.get("schema_version")) is int and payload["schema_version"] == 2,
            "HISTORICAL_UNQUALIFIED_SCHEMA",
        )
        _require(
            isinstance(context, NativeValidationContext) and bool(context.secret),
            "ORIGINAL_HOST_CONTEXT_REQUIRED",
        )
        for key in (
            "run_id",
            "candidate_id",
            "source_commit",
            "runtime_fingerprint",
            "source_content_manifest_sha256",
            "execution_inputs_sha256",
        ):
            expected = getattr(context, key)
            _require(
                isinstance(expected, str) and bool(expected) and payload.get(key) == expected,
                "NATIVE_BINDING_MISMATCH:" + key,
            )
        _require(
            re.fullmatch(r"[0-9a-f]{40,64}", context.source_commit) is not None,
            "SOURCE_COMMIT_INVALID",
        )
        for key in ("source_content_manifest_sha256", "execution_inputs_sha256"):
            _require(
                re.fullmatch(r"[0-9a-f]{64}", getattr(context, key)) is not None,
                "MANIFEST_HASH_INVALID:" + key,
            )
        _require(payload.get("execution_origin") == "live", "NATIVE_ORIGIN_NOT_LIVE")
        _require(
            all(
                isinstance(payload.get(k), str) and payload[k]
                for k in ("started_at", "finished_at")
            ),
            "RUN_TIMES_REQUIRED",
        )
        rows = payload.get("cases")
        _require(isinstance(rows, list) and bool(rows), "NATIVE_CASES_REQUIRED")
        seen = set()
        root = Path(export_root)
        for row in rows:
            _require(isinstance(row, dict), "NATIVE_CASE_INVALID")
            case = row.get("case_id")
            _require(case in NATIVE_CASES and case not in seen, "NATIVE_CASE_UNKNOWN_OR_DUPLICATE")
            seen.add(case)
            _require(type(row.get("passed")) is bool, "NATIVE_PASSED_NOT_BOOL")
            _require(
                "expected" in row and isinstance(row.get("actual"), dict),
                "STRUCTURED_ACTUAL_REQUIRED",
            )
            refs = row.get("evidence")
            _require(isinstance(refs, list) and bool(refs), "NATIVE_EVIDENCE_REQUIRED")
            index, contents = {}, {}
            for ref in refs:
                _require(isinstance(ref, dict), "EVIDENCE_REF_INVALID")
                _require(
                    all(
                        k in ref
                        for k in (
                            "path",
                            "sha256",
                            "size",
                            "role",
                            "run_id",
                            "case_id",
                            "candidate_id",
                            "dependencies",
                        )
                    ),
                    "EVIDENCE_REF_FIELDS",
                )
                for key, expected in (
                    ("run_id", context.run_id),
                    ("candidate_id", context.candidate_id),
                    ("case_id", case),
                ):
                    _require(ref[key] == expected, "EVIDENCE_BINDING_MISMATCH:" + key)
                _require(
                    ref["role"] in set().union(*REQUIRED_ROLES.values()), "EVIDENCE_ROLE_INVALID"
                )
                path = _path(root, ref["path"])
                _require(ref["path"] not in index, "EVIDENCE_DUPLICATE_PATH")
                data = path.read_bytes()
                _require(
                    type(ref["size"]) is int
                    and ref["size"] == len(data)
                    and ref["sha256"] == hashlib.sha256(data).hexdigest(),
                    "EVIDENCE_HASH_SIZE_MISMATCH",
                )
                _require(
                    isinstance(ref["dependencies"], list)
                    and all(isinstance(x, str) for x in ref["dependencies"]),
                    "EVIDENCE_DEPENDENCIES_INVALID",
                )
                index[ref["path"]] = ref
                contents[ref["path"]] = data
            original_paths = {}
            for name, ref in index.items():
                if "original_path" in ref:
                    original = ref["original_path"]
                    _require(
                        isinstance(original, str)
                        and bool(original)
                        and original not in original_paths,
                        "AMBIGUOUS_ORIGINAL_PATH",
                    )
                    original_paths[original] = name
            visited, active = set(), set()

            def visit(name, *, index=index, active=active, visited=visited):
                _require(name in index, "EVIDENCE_DEPENDENCY_MISSING")
                _require(name not in active, "EVIDENCE_DEPENDENCY_CYCLE")
                if name in visited:
                    return
                active.add(name)
                for dependency in index[name]["dependencies"]:
                    visit(dependency)
                active.remove(name)
                visited.add(name)

            for name in index:
                visit(name)
            roles = {r["role"] for r in refs}
            _require(REQUIRED_ROLES[case] <= roles, "EVIDENCE_CLOSURE_INCOMPLETE:" + case)

            def documents(role, *, contents=contents, refs=refs):
                return [
                    dict(parse_strict_json(contents[r["path"]])) for r in refs if r["role"] == role
                ]

            launches, observations = documents("launch"), documents("host_observation")
            axes = {
                "pid": context.instance.pid,
                "creation_time": context.instance.process_created_at,
                "exe_sha256": context.instance.executable_identity,
                "candidate_id": context.candidate_id,
            }
            _require(
                any(all(x.get(k) == v for k, v in axes.items()) for x in launches),
                "LAUNCH_BINDING_MISMATCH",
            )
            _require(
                any(all(x.get(k) == v for k, v in axes.items()) for x in observations),
                "HOST_BINDING_MISMATCH",
            )
            expected_commands = context.command_sha256_by_case.get(case)
            _require(
                isinstance(expected_commands, (tuple, list))
                and bool(expected_commands)
                and all(
                    isinstance(x, str) and re.fullmatch(r"[0-9a-f]{64}", x)
                    for x in expected_commands
                ),
                "TRUSTED_COMMAND_BINDINGS_REQUIRED:" + case,
            )
            parsed, verified = [], []
            for ref in refs:
                if ref["role"] != "native_receipt":
                    continue
                command_path = ref.get("command_path")
                _require(
                    command_path in index
                    and index[command_path]["role"] == "command"
                    and command_path in ref["dependencies"],
                    "RECEIPT_COMMAND_CLOSURE",
                )
                command = parse_command(
                    parse_strict_json(contents[command_path]),
                    context.secret,
                    instance=context.instance,
                    authority_root=context.authority_root,
                    authorize_entry=False,
                )
                _require(
                    command.command_sha256 in expected_commands, "SEALED_COMMAND_BINDING_MISMATCH"
                )
                receipt = validate_receipt_v4(
                    parse_strict_json(contents[ref["path"]]),
                    command,
                    secret=context.secret,
                    physical_instance_key=context.instance.key,
                    plugin_nonce=context.instance.plugin_session_nonce,
                )
                _require(
                    receipt["operation_result"]["evidence_origin"] == "md_native",
                    "NOT_NATIVE_RECEIPT",
                )
                for artifact in receipt["artifacts"]:
                    name = original_paths.get(artifact["path"], artifact["path"])
                    _require(
                        name in index
                        and index[name]["sha256"] == artifact["sha256"]
                        and name in ref["dependencies"],
                        "NATIVE_ARTIFACT_CLOSURE",
                    )
                parsed.append(command)
                verified.append(receipt)
            _require(
                {c.command_sha256 for c in parsed} == set(expected_commands),
                "SEALED_COMMAND_CLOSURE_MISSING",
            )
            observations_by_role = {
                role: documents(role)
                for role in REQUIRED_ROLES[case]
                if role not in {"command", "native_receipt", "asset"}
            }
            derived = derive_native_actual(
                case,
                verified,
                parsed,
                observations_by_role,
                expectations=context.case_expectations.get(case),
            )
            _require(
                json.dumps(derived, sort_keys=True, allow_nan=False)
                == json.dumps(row["actual"], sort_keys=True, allow_nan=False),
                "ACTUAL_OBSERVATION_MISMATCH",
            )
            evaluated = evaluate_native_case(case, row["actual"], verified, parsed)
            _require(not row["passed"] or evaluated, "NATIVE_ACTUAL_FAILED:" + case)
        # Deliberately last: a capture pin never substitutes for structure,
        # native authentication, closure, or case semantics above.
        _require(
            isinstance(context.case_records_sha256, str)
            and re.fullmatch(r"[0-9a-f]{64}", context.case_records_sha256) is not None,
            "CAPTURE_CASE_RECORDS_DIGEST_REQUIRED",
        )
        _require(
            digest(payload["cases"]) == context.case_records_sha256,
            "CAPTURE_CASE_RECORDS_DIGEST_MISMATCH",
        )
        return ValidatedNativeRun(_freeze(payload), hashlib.sha256(raw).hexdigest())
    except NativeRunInvalid:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OSError) as error:
        raise NativeRunInvalid(str(error)) from error


def classify_historical_native_run(source):
    """Preserve the original bytes' identity without granting qualification or host ownership."""
    raw = Path(source).read_bytes()
    payload = parse_strict_json(raw)
    return {
        "classification": "historical_unqualified",
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "observed_run_id": payload.get("run_id"),
        "execution_origin": "recorded_replay",
        "native_executed_now": False,
        "qualified": False,
        "mutations_allowed": False,
    }

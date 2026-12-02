"""Narrow host-only regressions; these cases make no native SDK/source claim."""

import ast
import hashlib
import json
import math
import os
import sqlite3
import stat
import sys
import tempfile
import unittest
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from marvd_mcp.shared.api_returns import evaluate_api_return, resolve_return_contract
from marvd_mcp.shared.codec import canonical_bytes, digest, loads

ROOT = Path(__file__).resolve().parents[1]


def definitions(path, names, namespace):
    # Importing the dispatcher runs main(). Load its exact helper definitions
    # without starting a resident/native session in this host-only unit test.
    parsed = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    nodes = [
        node for node in parsed.body if isinstance(node, ast.FunctionDef) and node.name in names
    ]
    if {node.name for node in nodes} != set(names):
        raise AssertionError("Missing production helper")
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), namespace)
    return namespace


class PatternArtifactTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.runtime = self.root / "runtime"
        self.output = self.runtime / "capture"
        self.output.mkdir(parents=True)
        grant = {"runtime_root": str(self.runtime), "allowed_output_roots": [str(self.output)]}
        with closing(sqlite3.connect(self.root / "jobs.sqlite3")) as db, db:
            db.execute("CREATE TABLE authoring_sessions (grant_id TEXT, grant_json TEXT)")
            db.execute(
                "INSERT INTO authoring_sessions VALUES (?,?)", ("fixture", json.dumps(grant))
            )
        modules = {
            "authoring_scope": SimpleNamespace(authority_root=lambda: self.root),
            "codec": SimpleNamespace(digest=digest),
        }
        self.collector = definitions(
            ROOT / "plugin/marvd_mcp_dispatcher.py",
            {"_pattern_export_path", "_pattern_export_artifacts"},
            {
                "Path": Path,
                "os": os,
                "json": json,
                "hashlib": hashlib,
                "NativeInputError": ValueError,
                "STATE_ROOT": self.runtime,
                "_shared_module": modules.__getitem__,
            },
        )
        self.context = {"grant_id": "fixture", "grant_sha256": digest(grant)}

    def request(self, function, path):
        return {
            "operation": {
                "kind": "api",
                "module": "pattern_api",
                "function": function,
                "args": [str(path)],
                "kwargs": {},
            },
            "authoring_context": self.context,
        }

    def test_only_captured_export_signatures_are_accepted(self):
        for function in ("ExportPatternCPX", "ExportPatternJSON"):
            with self.subTest(function=function):
                rule = resolve_return_contract(
                    "pattern_api", function, function + "(arg0: str) -> bool"
                )
                self.assertEqual(rule, "BooleanSuccess")
                self.assertEqual(evaluate_api_return(False, rule)["api_outcome"], "failed")
                self.assertEqual(
                    resolve_return_contract(
                        "pattern_api", function, function + "(arg0: str, arg1: bool) -> bool"
                    ),
                    "Unresolved",
                )

    def test_cpx_binary_false_and_fresh_path(self):
        path = self.output / "pattern.cpx"
        request = self.request("ExportPatternCPX", path)
        fresh = self.collector["_pattern_export_path"](request, must_exist=False)
        raw = b"\x00\xff\x81opaque-cpx"
        path.write_bytes(raw)
        self.assertEqual(
            self.collector["_pattern_export_artifacts"](request, True, fresh),
            [{"path": str(path), "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}],
        )
        with self.assertRaisesRegex(RuntimeError, "NATIVE_TRUE_AND_FRESH_TARGET_REQUIRED"):
            self.collector["_pattern_export_artifacts"](request, False, fresh)
        with self.assertRaisesRegex(ValueError, "FRESH_PATH_REQUIRED"):
            self.collector["_pattern_export_path"](request, must_exist=False)

    def test_json_object_contract_is_preserved(self):
        path = self.output / "pattern.json"
        request = self.request("ExportPatternJSON", path)
        fresh = self.collector["_pattern_export_path"](request, must_exist=False)
        path.write_bytes(b'{"actual":1}')
        result = self.collector["_pattern_export_artifacts"](request, True, fresh)
        self.assertEqual(result[0]["verification_level"], "stable_native_true_fresh_pattern_json")
        path.write_bytes(b"[]")
        with self.assertRaisesRegex(RuntimeError, "PATTERN_JSON_OBJECT_REQUIRED"):
            self.collector["_pattern_export_artifacts"](request, True, fresh)

    def test_cpx_file_must_match_original_receipt(self):
        namespace = definitions(
            ROOT / "src/marvd_mcp/seam_source_capture.py",
            {"_require", "_stable_bytes", "_native_cpx_file_hash"},
            {
                "Path": Path,
                "os": os,
                "stat": stat,
                "hashlib": hashlib,
                "loads": loads,
                "MAX_JSON": 4 * 1024 * 1024,
            },
        )
        path = self.output / "pattern.cpx"
        path.write_bytes(b"original-bytes")
        _, artifact = namespace["_stable_bytes"](path, 1024)
        response = self.output / "response.json"
        response.write_bytes(
            canonical_bytes(
                {"artifacts": [{key: artifact[key] for key in ("path", "bytes", "sha256")}]}
            )
        )
        _, response_file = namespace["_stable_bytes"](response, 4096)
        # _OriginalReader authenticates the full signed journal before this
        # helper. This fixture tests only its subsequent byte/hash comparison.
        source = {
            "operation": self.request("ExportPatternCPX", path)["operation"],
            "response_file": response_file,
            "native_started": True,
            "result": True,
            "status": "ok",
            "api_outcome": "success",
            "effect_state": "applied",
            "postcondition_state": "passed",
            "evidence_origin": "md_native",
        }
        self.assertTrue(namespace["_native_cpx_file_hash"](source, artifact))
        path.write_bytes(b"changed-bytes")
        _, changed = namespace["_stable_bytes"](path, 1024)
        with self.assertRaisesRegex(ValueError, "CPX_NATIVE_ARTIFACT_MISMATCH"):
            namespace["_native_cpx_file_hash"](source, changed)


class FeatureReadbackTests(unittest.TestCase):
    def execute(self, *, setter=False, edit=False):
        function = "SetFixtureValue" if setter else "GetFixtureValue"
        binding = {
            "effects": ["scene_write" if setter else "scene_read"],
            "return_rule": "BooleanSuccess" if setter else "GetterValue",
            "paths": [],
            "preconditions": [],
        }
        binding["contract_sha256"] = digest(binding)
        steps = [
            {
                "kind": "api",
                "as": "native",
                "binding_sha256": binding["contract_sha256"],
                "operation": {
                    "kind": "api",
                    "module": "pattern_api",
                    "function": function,
                    "capability_id": "fixture",
                    "args": [],
                    "kwargs": {},
                    "workflow": None,
                },
            }
        ]
        value, expected = {"$value": ["native"]}, True
        if not setter:
            if edit:
                steps.append(
                    {
                        "kind": "edit_json",
                        "as": "edited",
                        "base": {"$value": ["native"]},
                        "edits": [{"path": ["fold"], "before": 0, "after": 90}],
                    }
                )
            name = "edited" if edit else "native"
            value, expected = {"$value": [name, "fold"]}, 90 if edit else 0
        steps.extend(
            [
                {"kind": "assert", "actual": value, "expected": expected},
                {"kind": "project", "value": value},
            ]
        )
        program = {"steps": steps, "input_domains": []}
        namespace = definitions(
            ROOT / "src/marvd_mcp/qualified_phase_program.py",
            {
                "require",
                "at",
                "resolve",
                "references",
                "_readback_sources",
                "replace_fields",
                "execute_program",
            },
            {
                "deepcopy": deepcopy,
                "Path": Path,
                "json": json,
                "math": math,
                "canonical_bytes": canonical_bytes,
                "digest": digest,
                "InspectionLimits": SimpleNamespace,
                "qualify_program": lambda *args: (program, {"binding": "fixture"}),
            },
        )
        builder = ModuleType("marvd_mcp.feature_program_builder")
        definitions(
            ROOT / "src/marvd_mcp/feature_program_builder.py", {"validate_input_domains"}, namespace
        )
        builder.validate_input_domains = namespace["validate_input_domains"]
        measurement = ModuleType("marvd_mcp.installed_measurement_provider")
        measurement.native_observed_options = lambda *args: {"observed_preconditions": ()}
        result = {
            "transport_state": "responded",
            "api_outcome": "success",
            "effect_state": "applied",
            "postcondition_state": "passed",
            "request_id": "fixture-request",
            "result": True if setter else {"fold": 0},
            "artifacts": [],
        }
        session = SimpleNamespace(
            binding=lambda op: binding, bridge=SimpleNamespace(output_roots=())
        )
        context = SimpleNamespace(
            require=lambda session: None,
            session=session,
            record={},
            stages=SimpleNamespace(call=lambda *args, **kwargs: deepcopy(result)),
        )
        parent = SimpleNamespace(record_phase=lambda *args: None)
        with patch.dict(
            sys.modules, {builder.__name__: builder, measurement.__name__: measurement}
        ):
            return namespace["execute_program"](
                parent,
                SimpleNamespace(plan_id="fixture"),
                context,
                installed_bundle=None,
                program_id="fixture",
                inputs={},
                ordinal=0,
            )

    def test_setter_return_cannot_verify_feature(self):
        with self.assertRaisesRegex(ValueError, "FEATURE_ASSERTION_MUST_USE_NATIVE_READBACK"):
            self.execute(setter=True)

    def test_edited_input_cannot_verify_feature(self):
        with self.assertRaisesRegex(ValueError, "FEATURE_ASSERTION_MUST_USE_NATIVE_READBACK"):
            self.execute(edit=True)

    def test_getter_readback_remains_valid(self):
        result = self.execute()
        self.assertEqual(result["state"], "verified")
        self.assertEqual(result["observed_projection"], 0)


if __name__ == "__main__":
    unittest.main()

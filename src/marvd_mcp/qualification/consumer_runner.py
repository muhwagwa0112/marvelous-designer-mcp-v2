"""Consumer layer: real tools open the produced artifact (M06 RW-047, M07 RW-053/RW-054).

The consumer layer is independent of the native one. A host with Blender and OpenUSD but no owned
Marvelous Designer still produces a real measurement here - the fixture's structural artifact is
reopened by the tools that would consume an export - and it says plainly which consumer was found,
which tool opened the artifact, and that a structural fixture is not a claim about solver quality.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .consumers import discover_consumers
from .execution_evidence import AssertionResult, ExecutionEvidence, scoped
from .fixtures import generate_owned_fixture_set

BLENDER_TIMEOUT_SECONDS = 180
CONSUMER_CASES = ("RW-047", "RW-053", "RW-054")
BLENDER_OBJ_SCRIPT = """
import bpy, json
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.wm.obj_import(filepath=r"{obj}")
meshes = [item for item in bpy.data.objects if item.type == "MESH"]
report = {{"objects": len(meshes),
           "vertices": sum(len(item.data.vertices) for item in meshes),
           "polygons": sum(len(item.data.polygons) for item in meshes)}}
print("CONSUMER_REPORT " + json.dumps(report, sort_keys=True))
"""


def _pxr_stage_report(path: Path) -> dict[str, Any]:
    """Reopen the USD cache with OpenUSD itself; an unimportable pxr is reported, not faked."""
    try:
        from pxr import Usd, UsdGeom
    except Exception as error:  # noqa: BLE001 - the reason is reported verbatim
        return {"state": "unavailable", "reason_code": "OPENUSD_MODULE_MISSING",
                "detail": type(error).__name__}
    stage = Usd.Stage.Open(str(path))
    if stage is None:
        return {"state": "failed", "reason_code": "USD_STAGE_UNREADABLE", "path": str(path)}
    mesh = UsdGeom.Mesh(stage.GetPrimAtPath("/Cloth/Proxy"))
    points = mesh.GetPointsAttr().Get()
    counts = mesh.GetFaceVertexCountsAttr().Get()
    return {"state": "opened", "reason_code": None, "path": str(path),
            "default_prim": str(stage.GetDefaultPrim().GetPath()) if stage.GetDefaultPrim()
            else None,
            "start_time": float(stage.GetStartTimeCode()),
            "end_time": float(stage.GetEndTimeCode()),
            "time_codes_per_second": float(stage.GetTimeCodesPerSecond()),
            "meters_per_unit": float(UsdGeom.GetStageMetersPerUnit(stage)),
            "up_axis": str(UsdGeom.GetStageUpAxis(stage)),
            "samples": points is not None and len(points) > 0,
            "point_count": len(points) if points is not None else 0,
            "face_vertex_counts": list(counts) if counts is not None else [],
            "errors": []}


def _blender_obj_report(executable: str, obj_path: Path) -> dict[str, Any]:
    """Import the generated OBJ with Blender in background mode and read back the mesh counts."""
    script = BLENDER_OBJ_SCRIPT.format(obj=str(obj_path).replace("\\", "/"))
    command = [executable, "--background", "--factory-startup", "--python-expr", script]
    try:
        completed = subprocess.run(command, capture_output=True, text=True,
                                   timeout=BLENDER_TIMEOUT_SECONDS,
                                   env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"state": "failed", "reason_code": "BLENDER_IMPORT_FAILED",
                "detail": type(error).__name__}
    payload = None
    for line in (completed.stdout or "").splitlines():
        if line.startswith("CONSUMER_REPORT "):
            with __import__("contextlib").suppress(ValueError):
                payload = json.loads(line[len("CONSUMER_REPORT "):])
    if completed.returncode != 0 or payload is None:
        return {"state": "failed", "reason_code": "BLENDER_IMPORT_FAILED",
                "exit_code": completed.returncode,
                "detail": (completed.stderr or completed.stdout or "").strip()[-300:]}
    return {"state": "opened", "reason_code": None, "exit_code": completed.returncode, **payload}


def run_consumer_layer(*, run_id: str | None, case_ids: Sequence[str] = (),
                       options: Mapping[str, Any] | None = None) -> ExecutionEvidence:
    """Generate a structural fixture, discover the tools, and let them open it."""
    options = dict(options or {})
    requested = [str(item) for item in case_ids] or list(CONSUMER_CASES)
    root = Path(options["fixture_root"]) if options.get("fixture_root") else Path(
        tempfile.mkdtemp(prefix="marvd-consumer-"))
    try:
        manifest = generate_owned_fixture_set(root)
    except Exception as error:  # noqa: BLE001 - a failed generation is a failure, not a scope
        return ExecutionEvidence(layer="consumer", origin="consumer_runner", executed=True,
                                 returncode=1, selection_complete=True, case_ids=tuple(requested),
                                 run_id=run_id,
                                 assertions=(AssertionResult(name="fixture generation",
                                                             passed=False,
                                                             detail=type(error).__name__),),
                                 command="consumer_runner:generate_owned_fixture_set")
    discovery = discover_consumers(receipts=options.get("consumer_receipts") or ())
    blender = discovery["consumers"]["blender"]
    openusd = discovery["consumers"]["openusd"]
    artifacts = manifest.get("files") or {}
    usda = next((Path(root) / name for name in artifacts
                 if str(name).endswith((".usda", ".usd"))), None)
    obj = next((Path(root) / name for name in artifacts if str(name).endswith(".obj")), None)
    usd_report = _pxr_stage_report(usda) if usda and usda.is_file() else {
        "state": "unavailable", "reason_code": "USD_ARTIFACT_MISSING"}
    obj_report = (_blender_obj_report(str(blender["executable"]), obj)
                  if blender.get("state") == "found" and blender.get("executable") and obj
                  and obj.is_file() else {"state": "unavailable",
                                          "reason_code": blender.get("reason_code")
                                          or "BLENDER_NOT_FOUND"})
    assertions = (
        AssertionResult(name="consumer availability probed per tool",
                        passed=blender.get("state") in {"found", "missing"}
                        and openusd.get("state") in {"found", "missing"},
                        case_id="RW-047", expected="one receipt per tool",
                        actual={"blender": blender.get("state"), "openusd": openusd.get("state")},
                        detail=blender.get("reason_code") or openusd.get("reason_code")),
        AssertionResult(name="static artifact reopened by an available consumer",
                        passed=usd_report.get("state") == "opened"
                        or obj_report.get("state") == "opened",
                        case_id="RW-053", expected="at least one consumer opens the artifact",
                        actual={"usd": usd_report.get("state"), "obj": obj_report.get("state"),
                                "blender_version": blender.get("version"),
                                "openusd_version": openusd.get("version")}),
        AssertionResult(name="no unobserved quality claim is made",
                        passed=((manifest.get("native_scope") or {}).get("solver_quality")
                                == "not_claimed"
                                and (manifest.get("provenance") or {}).get("md_pattern_created")
                                is False
                                and (manifest.get("provenance") or {}).get("zprj_created")
                                is False),
                        case_id="RW-054", expected="solver_quality=not_claimed",
                        actual={"native_scope": manifest.get("native_scope"),
                                "provenance": manifest.get("provenance")}),
    )
    failed = any(not item.passed for item in assertions)
    return ExecutionEvidence(layer="consumer", origin="consumer_runner", executed=True,
                             returncode=1 if failed else 0, selection_complete=True,
                             assertions=assertions, case_ids=tuple(requested), run_id=run_id,
                             command="consumer_runner:openusd+blender",
                             note=json.dumps({"fixture_root": str(root),
                                              "fixture_content_id": manifest.get("content_id"),
                                              "usd": usd_report, "obj": obj_report,
                                              "blender": {key: blender.get(key) for key in
                                                          ("state", "version", "reason_code")},
                                              "openusd": {key: openusd.get(key) for key in
                                                          ("state", "version", "reason_code")}},
                                             sort_keys=True)[:4000])


def consumer_only_evidence(*, run_id: str | None, reason_code: str) -> ExecutionEvidence:
    """No consumer tool verified on this host: the layer is scoped, and says so."""
    return scoped("consumer", "NOT_RUN_ENVIRONMENT", reason_code=reason_code,
                  case_ids=CONSUMER_CASES, run_id=run_id, origin="consumer_runner")

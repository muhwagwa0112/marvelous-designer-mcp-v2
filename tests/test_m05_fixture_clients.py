"""M05 acceptance cases RW-035..RW-041: real parsers instead of substring checks.

Everything here runs offline against generated files. The BVH is reopened by readers that share no
code with the writer (one written inside this file, one real Blender in background mode), the USD
cache is reopened with OpenUSD, discovery is measured against a declared budget, and a generated
OBJ is never reported as a native pattern or a saved document. A case that cannot run is skipped
with its exact reason instead of being counted as a pass.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.observation.mesh_snapshot import observe_export_proxy, parse_bvh  # noqa: E402
from marvd_mcp.qualification import consumers  # noqa: E402
from marvd_mcp.qualification.fixtures import (  # noqa: E402
    MOTION_DURATION,
    MOTION_FPS,
    MOTION_FRAMES,
    generate_owned_fixture_set,
    motion_frames,
)

BVH_ROW_BOUNDARY = "Frame Time:"
BLENDER_TIMEOUT_SECONDS = 180
BLENDER_REOPEN_SCRIPT = '''
"""Reopen a BVH with Blender's own importer and print what the tool produced."""
import bpy, json, sys
arguments = sys.argv[sys.argv.index("--") + 1:]
path, fps, first = arguments[0], int(arguments[1]), int(arguments[2])
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.scene.render.fps = fps
bpy.ops.import_anim.bvh(filepath=path, global_scale=1.0, frame_start=first, use_fps_scale=True)
armature = next(item for item in bpy.context.scene.objects if item.type == "ARMATURE")
action = armature.animation_data.action
curves = {}
for curve in action.fcurves:
    curves[curve.data_path] = curves.get(curve.data_path, 0) + 1
exact = sorted(key.co[0] for key in next(curve for curve in action.fcurves).keyframe_points)
print("M05REOPEN" + json.dumps({
    "bones": sorted(bone.name for bone in armature.data.bones),
    "fcurves": len(action.fcurves),
    "location_curves": sum(count for name, count in curves.items() if name.endswith(".location")),
    "rotation_curves": sum(count for name, count in curves.items()
                           if name.endswith("rotation_euler")),
    "keys_per_curve": sorted({len(curve.keyframe_points) for curve in action.fcurves}),
    "first_key": exact[0] if exact else None,
    "last_key": exact[-1] if exact else None,
    "span_seconds": (exact[-1] - exact[0]) / fps,
    "frames_per_second": bpy.context.scene.render.fps}))
'''


@pytest.fixture(scope="module")
def fixture_set(tmp_path_factory):
    root = tmp_path_factory.mktemp("m05-fixtures")
    manifest = generate_owned_fixture_set(root)
    return root, manifest


def read_bvh_parts(text: str) -> tuple[str, list[str]]:
    """Split the file at MOTION without interpreting either section."""
    hierarchy, motion = text.split("MOTION\n", 1)
    return hierarchy, [line for line in motion.splitlines() if line.strip()]


def independent_bvh_read(text: str) -> dict:
    """A second BVH reader: raw tokens with its own brace tracking, no shared writer code."""
    tokens = text.replace("{", " { ").replace("}", " } ").split()
    assert tokens[0] == "HIERARCHY", tokens[:3]
    index = 1
    joints: list[dict] = []
    owners: list[str] = []
    scopes: list[int] = []
    depth = 0
    pending = False
    while tokens[index] != "MOTION":
        token = tokens[index]
        if token in {"ROOT", "JOINT"}:
            joints.append(
                {
                    "kind": token,
                    "name": tokens[index + 1],
                    "parent": owners[-1] if owners else None,
                    "offset": None,
                    "channels": [],
                }
            )
            pending = True
            index += 2
            continue
        if token == "CHANNELS":
            count = int(tokens[index + 1])
            joints[-1]["channels"] = tokens[index + 2 : index + 2 + count]
            index += 2 + count
            continue
        if token == "OFFSET":
            joints[-1]["offset"] = tuple(float(value) for value in tokens[index + 1 : index + 4])
            index += 4
            continue
        if token == "End":
            index += 2
            assert tokens[index] == "{"
            nesting = 0
            while True:
                if tokens[index] == "{":
                    nesting += 1
                elif tokens[index] == "}":
                    nesting -= 1
                    if nesting == 0:
                        break
                index += 1
            index += 1
            continue
        if token == "{":
            depth += 1
            if pending:
                owners.append(joints[-1]["name"])
                scopes.append(depth)
                pending = False
            index += 1
            continue
        if token == "}":
            if scopes and scopes[-1] == depth:
                scopes.pop()
                owners.pop()
            depth -= 1
            index += 1
            continue
        index += 1
    index += 1
    assert tokens[index].startswith("Frames"), tokens[index]
    frames = int(tokens[index + 1])
    assert tokens[index + 2] == "Frame" and tokens[index + 3] == "Time:"
    frame_time = float(tokens[index + 4])
    width = sum(len(joint["channels"]) for joint in joints)
    values = [float(token) for token in tokens[index + 5 :]]
    assert len(values) == frames * width, (len(values), frames, width)
    rows = [values[start : start + width] for start in range(0, len(values), width)]
    return {"joints": joints, "frames": frames, "frame_time": frame_time, "rows": rows}


def test_rw_035_bvh_channel_count_matches_declared_layout(fixture_set):
    root, manifest = fixture_set
    text = (root / "motion.bvh").read_text(encoding="utf-8")
    hierarchy, motion = read_bvh_parts(text)
    declared = [int(size) for size in re.findall(r"^\s*CHANNELS (\d+)", hierarchy, re.M)]
    assert declared == [6, 3, 3, 3]  # root 1 + three child joints
    total = sum(declared)
    assert total == 6 + 3 * (len(declared) - 1) == 15
    rows = [line.split() for line in motion[2:]]  # skip Frames and Frame Time
    assert len(rows) == MOTION_FRAMES == 61
    assert sorted({len(row) for row in rows}) == [total]
    assert manifest["motion_layout"]["total_channels"] == total
    assert manifest["motion_layout"]["channels_per_joint"] == declared
    assert sorted({len(row) for row in motion_frames()}) == [total]
    # the count is enforced, not decorative: one missing value on one frame is rejected
    lines = text.splitlines()
    first_row = (
        next(position for position, line in enumerate(lines) if line.startswith(BVH_ROW_BOUNDARY))
        + 1
    )
    lines[first_row + 7] = " ".join(lines[first_row + 7].split()[:-1])
    with pytest.raises(ValueError, match="BVH_CHANNEL_ROW_MISMATCH"):
        parse_bvh("\n".join(lines) + "\n")


def test_rw_036_bvh_reopens_with_an_independent_reader(fixture_set):
    root, _ = fixture_set
    parsed = independent_bvh_read((root / "motion.bvh").read_text(encoding="utf-8"))
    joints = parsed["joints"]
    assert [joint["kind"] for joint in joints] == ["ROOT", "JOINT", "JOINT", "JOINT"]
    assert [joint["name"] for joint in joints] == ["Hips", "Joint1", "Joint2", "Joint3"]
    assert [joint["parent"] for joint in joints] == [None, "Hips", "Hips", "Hips"]
    assert [len(joint["channels"]) for joint in joints] == [6, 3, 3, 3]
    assert joints[0]["offset"] == (0.0, 900.0, 0.0)
    assert all(joint["offset"] == (0.0, -300.0, 0.0) for joint in joints[1:])
    assert parsed["frames"] == 61
    assert parsed["frame_time"] == pytest.approx(1.0 / MOTION_FPS, abs=1e-5)
    seconds = [index * parsed["frame_time"] for index in range(parsed["frames"])]
    assert seconds[0] == 0.0 and seconds[-1] == pytest.approx(MOTION_DURATION, abs=1e-3)
    translations = [(row[0], row[1], row[2]) for row in parsed["rows"]]
    world = [(x, 900.0 + y, z) for x, y, z in translations]
    # The root height lives in the OFFSET only: a second 900 mm accumulation would show ~1800.
    assert max(position[1] for position in world) <= 900.001
    assert min(position[1] for position in world) >= 890.0
    assert max(abs(position[1]) for position in translations) <= 10.0
    assert max(x for x, _, _ in translations) - min(x for x, _, _ in translations) > 10.0


def test_rw_036_the_same_bvh_reopens_in_blender_background(fixture_set, tmp_path):
    root, _ = fixture_set
    receipt = consumers.discover_consumers()["consumers"]["blender"]
    if receipt["state"] != "found":
        pytest.skip(f"no verified Blender on this host: {receipt['reason_code']}")
    script = tmp_path / "m05_reopen_bvh.py"
    script.write_text(BLENDER_REOPEN_SCRIPT, encoding="utf-8", newline="\n")
    command = [
        receipt["executable"],
        "--background",
        "--factory-startup",
        "--disable-autoexec",
        "--python-exit-code",
        "23",
        "--python",
        str(script),
        "--",
        str(root / "motion.bvh"),
        str(MOTION_FPS),
        "0",
    ]
    completed = subprocess.run(
        command,
        capture_output=True,
        timeout=BLENDER_TIMEOUT_SECONDS,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    assert completed.returncode == 0, completed.stderr.decode("utf-8", "replace")[-800:]
    stdout = completed.stdout.decode("utf-8", "replace")
    payload = json.loads(
        next(
            line[len("M05REOPEN") :] for line in stdout.splitlines() if line.startswith("M05REOPEN")
        )
    )
    assert payload["bones"] == ["Hips", "Joint1", "Joint2", "Joint3"]
    assert payload["fcurves"] == 15  # the same 15 declared channels
    assert payload["location_curves"] == 3 and payload["rotation_curves"] == 12
    assert payload["keys_per_curve"] == [MOTION_FRAMES] == [61]
    # Blender's importer places the first sample at frame 1, so the span is the time axis.
    assert payload["first_key"] == pytest.approx(1.0, abs=1e-3)
    assert payload["last_key"] == pytest.approx(61.0, abs=1e-3)
    assert payload["span_seconds"] == pytest.approx(MOTION_DURATION, abs=1e-3)
    assert payload["frames_per_second"] == MOTION_FPS


def test_rw_037_the_usd_cache_reopens_with_openusd_without_errors(fixture_set):
    pxr = pytest.importorskip("pxr")
    from pxr import Gf, Tf, Usd, UsdGeom, Vt

    root, manifest = fixture_set
    mark = Tf.Error.Mark()
    stage = Usd.Stage.Open(str(root / "cache-validator.usda"))
    errors = [str(error) for error in mark.GetErrors()]
    mark.Clear()
    assert stage is not None
    assert errors == []
    mesh = UsdGeom.Mesh(stage.GetPrimAtPath("/Cloth/Proxy"))
    assert mesh and str(mesh.GetPrim().GetTypeName()) == "Mesh"
    counts = [int(value) for value in mesh.GetFaceVertexCountsAttr().Get()]
    indices = [int(value) for value in mesh.GetFaceVertexIndicesAttr().Get()]
    samples = [float(code) for code in mesh.GetPointsAttr().GetTimeSamples()]
    assert len(counts) == 2 and sum(counts) == 6 and all(value == 3 for value in counts)
    assert indices == [0, 1, 2, 0, 2, 3]
    assert samples == [float(index) for index in range(61)]
    for code in samples:
        points = mesh.GetPointsAttr().Get(code)
        assert isinstance(points, Vt.Vec3fArray) and len(points) == 4
        assert isinstance(points[0], Gf.Vec3f)
    receipt = manifest["parser_receipts"]["usda"]
    assert receipt["state"] == "validated" and receipt["reopened"] is True
    assert receipt["failures"] == [] and receipt["stage_errors"] == []
    assert receipt["time_samples"] == len(samples) == 61
    assert receipt["vertices_per_sample"] == 4 and receipt["triangle_count"] == 2
    assert receipt["mesh_path"] == "/Cloth/Proxy"
    assert receipt["usd_version"] == ".".join(str(part) for part in pxr.Usd.GetVersion())


def test_rw_038_time_axis_and_units_match_the_motion_fixture(fixture_set):
    pytest.importorskip("pxr")
    from pxr import Usd, UsdGeom

    root, manifest = fixture_set
    stage = Usd.Stage.Open(str(root / "cache-validator.usda"))
    layer = stage.GetRootLayer()
    start, end = float(layer.startTimeCode), float(layer.endTimeCode)
    rate, frames_per_second = float(layer.timeCodesPerSecond), float(layer.framesPerSecond)
    assert (start, end) == (0.0, 60.0)
    assert (rate, frames_per_second) == (30.0, 30.0)
    assert (end - start) / rate == 2.0
    assert float(UsdGeom.GetStageMetersPerUnit(stage)) == pytest.approx(0.001)
    assert str(UsdGeom.GetStageUpAxis(stage)) == "Y"
    samples = [
        float(code)
        for code in stage.GetPrimAtPath("/Cloth/Proxy").GetAttribute("points").GetTimeSamples()
    ]
    seconds = [code / rate for code in samples]
    assert len(seconds) == 61 and seconds[0] == 0.0 and seconds[-1] == 2.0
    assert all(later > earlier for earlier, later in zip(seconds, seconds[1:], strict=False))
    bvh = manifest["parser_receipts"]["bvh"]
    assert bvh["state"] == "validated" and bvh["failures"] == []
    assert bvh["frames"] == MOTION_FRAMES == 61
    assert bvh["frame_time_seconds"] == pytest.approx(1.0 / MOTION_FPS, abs=1e-5)
    assert bvh["duration_seconds"] == pytest.approx(MOTION_DURATION, abs=1e-3)
    assert manifest["units"]["up_axis"] == "Y"
    assert manifest["units"]["meters_per_unit"] == 0.001
    assert manifest["fps"] == MOTION_FPS


def test_rw_039_discovery_stops_at_the_declared_budget(tmp_path, monkeypatch):
    tree = tmp_path / "install-root"
    tree.mkdir()
    for index in range(40):
        folder = tree / f"unrelated-{index}"
        folder.mkdir()
        for file_index in range(25):
            (folder / f"asset-{file_index}.bin").write_bytes(b"x" * 16)
    buried = tree / "z-deep" / "nested" / "bin"
    buried.mkdir(parents=True)
    (buried / "blender.exe").write_bytes(b"not a portable executable")
    total_files = sum(1 for path in tree.rglob("*") if path.is_file())
    budget = consumers.DiscoveryBudget(max_directories=6, max_files=20000, max_depth=5)
    report = consumers.discover_consumers(
        receipts=(), path_entries=[], install_roots={"blender": [tree]}, budgets=budget
    )
    walk = report["walk"]
    assert walk["stopped"] is True and walk["stop_reason"] == "directory_budget"
    assert walk["visited_directories"] == budget.max_directories == 6
    assert walk["visited_files"] < total_files  # the tree was never materialised
    blender = report["consumers"]["blender"]
    assert blender["state"] == "missing" and blender["reason_code"] == "DISCOVERY_BUDGET_REACHED"
    # one unreadable directory is reported and excluded: the walk continues where it stopped
    real_scandir = consumers._scandir

    def guarded(directory):
        if Path(directory).name == "unrelated-0":
            raise PermissionError(13, "denied by injected fault")
        return real_scandir(directory)

    monkeypatch.setattr(consumers, "_scandir", guarded)
    wide = consumers.DiscoveryBudget(max_directories=64, max_files=20000, max_depth=5)
    retry = consumers.discover_consumers(
        receipts=(), path_entries=[], install_roots={"blender": [tree]}, budgets=wide
    )
    assert retry["walk"]["excluded_counts"].get("permission_denied") == 1
    assert retry["walk"]["visited_directories"] > budget.max_directories
    assert any(row["reason"] == "permission_denied" for row in retry["walk"]["excluded"])
    # the buried file is a name match, not a consumer: the probe never reports it as found
    assert retry["consumers"]["blender"]["state"] != "found"


def test_rw_040_installed_consumers_are_probed_with_real_receipts():
    pytest.importorskip("pxr")
    report = consumers.discover_consumers()
    assert report["walk"]["visited_directories"] > 0  # a search ran; not a default missing
    blender = report["consumers"]["blender"]
    openusd = report["consumers"]["openusd"]
    if blender["state"] != "found" and openusd["state"] != "found":
        pytest.skip(
            f"no consumer verifies here: blender={blender['reason_code']} "
            f"openusd={openusd['reason_code']}"
        )
    for receipt in (blender, openusd):
        if receipt["state"] != "found":
            continue
        assert Path(receipt["executable"]).is_file()
        assert receipt["discovery_source"] in consumers.DISCOVERY_ORDER
        assert receipt["exit_code"] == 0 and re.fullmatch(r"\d+(\.\d+)+", receipt["version"])
        assert receipt["invoked_command"] and receipt["executable"] == receipt["invoked_command"][0]
        repeat = subprocess.run(
            receipt["invoked_command"],
            capture_output=True,
            timeout=180,
            check=False,
            stdin=subprocess.DEVNULL,
        )
        assert repeat.returncode == 0
        assert receipt["version"] in repeat.stdout.decode("utf-8", "replace")
    if blender["state"] == "found":
        assert Path(blender["executable"]).name.casefold() in consumers.BLENDER_NAMES
        assert re.search(r"Blender\s+\d", blender["output_head"])
    if openusd["state"] == "found":
        from pxr import Usd

        assert openusd["version"] == ".".join(str(part) for part in Usd.GetVersion())
        assert Path(str(openusd["module_path"])).is_file()


def test_rw_041_a_generated_obj_is_never_a_native_pattern_success(fixture_set, tmp_path):
    root, manifest = fixture_set
    provenance = manifest["provenance"]
    assert provenance["obj_role"] == "wavefront_reference_geometry_only"
    assert provenance["md_pattern_created"] is False
    assert provenance["fabric_assignment_created"] is False
    assert provenance["zprj_created"] is False
    assert provenance["native_steps_remaining"] == [
        "pattern_creation",
        "fabric_assignment",
        "zprj_export",
    ]
    assert manifest["native_calls"] == 0
    assert manifest["native_scope"] == {
        "solver_quality": "not_claimed",
        "avatar_mapping": "NOT_RUN_ENVIRONMENT",
        "bvh_mapping": "synthetic_only",
    }
    assert not [path for path in root.rglob("*") if path.suffix.lower() in {".zprj", ".zpac"}]
    obj = observe_export_proxy(root / "patterns.obj")
    assert obj["quality_claim"] == "none" and obj["structure_only"] is True
    assert obj["observation"]["vertices"] == 8 and obj["observation"]["faces"] == 4
    assert obj["kind"] == "export_proxy"
    from scripts.generate_cdwo_fixtures import publish_fixture_set

    receipt = publish_fixture_set(tmp_path / "published", probe_consumers=False)
    assert receipt["status"] == "written" and receipt["native_calls"] == 0
    published = receipt["manifest"]
    assert published["provenance"]["zprj_created"] is False
    assert published["provenance"]["md_pattern_created"] is False
    assert set(published["required_files"]) == set(receipt["files"])
    assert published["files"] == receipt["files"]
    assert published["parser_receipts"]["bvh"]["state"] == "validated"
    second = publish_fixture_set(tmp_path / "published", probe_consumers=False)
    assert second["status"] == "reused" and second["written"] == []
    assert sorted(second["reused"]) == sorted(receipt["files"])
    assert second["content_id"] == receipt["content_id"]
    # Only the USD receipt needs the optional OpenUSD parser (usd-core); without it the
    # receipt is honestly "unavailable", so skip just this last check.
    pytest.importorskip("pxr")
    assert published["parser_receipts"]["usda"]["state"] == "validated"


def test_m05_fixture_publication_reuses_only_matching_bytes(tmp_path):
    """The generator reuses a file only on a hash match, and never silently repairs one."""
    from scripts.generate_cdwo_fixtures import publish_fixture_set

    def digest(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    root = tmp_path / "owned"
    first = publish_fixture_set(root, probe_consumers=False)
    assert first["status"] == "written"
    assert sorted(first["written"]) == sorted(first["files"])
    directory = Path(first["directory"])
    assert {name: digest(directory / name) for name in first["files"]} == first["files"]
    other = publish_fixture_set(root, seed=first["manifest"]["seed"] + 1, probe_consumers=False)
    assert other["content_id"] != first["content_id"]
    assert Path(other["directory"]) != directory
    assert {name: digest(directory / name) for name in first["files"]} == first["files"]
    tampered = directory / "motion.bvh"
    tampered.write_bytes(b"not the generated motion")
    blocked = publish_fixture_set(root, probe_consumers=False)
    assert blocked["status"] == "tampered"
    assert blocked["reason_code"] == "FIXTURE_CONTENT_HASH_MISMATCH"
    assert blocked["expected_sha256"] == first["files"]["motion.bvh"]
    assert tampered.read_bytes() == b"not the generated motion"  # no silent repair
    repaired = publish_fixture_set(root, overwrite=True, probe_consumers=False)
    assert repaired["status"] == "written" and repaired["replaced"] == ["motion.bvh"]
    assert digest(tampered) == repaired["files"]["motion.bvh"]

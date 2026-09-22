"""N09: deterministic own-fixture generation and proxy observation (CD-063..CD-069).

Everything here runs on files only: no MD process, no native call and no fixture request.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.qualification.fixtures import (  # noqa: E402
    GENERATED_FILES,
    MANIFEST_NAME,
    MOTION_FPS,
    MOTION_FRAMES,
    MOTION_JOINTS,
    generate_owned_fixture_set,
    motion_bvh,
    resolve_fixture_automatically,
)


def test_cd063_the_same_seed_produces_identical_fixture_bytes(tmp_path):
    first = generate_owned_fixture_set(tmp_path / "a")
    second = generate_owned_fixture_set(tmp_path / "b")
    assert first["files"] == second["files"]
    for name in GENERATED_FILES:
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()
    third = generate_owned_fixture_set(tmp_path / "c", seed=first["seed"] + 1)
    assert third["files"] != first["files"]          # the seed is the only variable
    manifest = json.loads((tmp_path / "a" / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert manifest["unit"] == "mm" and manifest["seed"] == first["seed"]
    assert [row["width_mm"] for row in manifest["patterns"]] == [100.0, 100.0]
    assert [row["height_mm"] for row in manifest["patterns"]] == [150.0, 150.0]
    assert all(row["fabric"]["preserve"] == "assignment_and_properties"
               for row in manifest["patterns"])


def test_cd064_motion_is_generated_without_any_existing_source(tmp_path):
    root = tmp_path / "own"
    manifest = generate_owned_fixture_set(root)
    assert (root / "motion.bvh").exists() is not False
    text = (root / "motion.bvh").read_text(encoding="utf-8")
    assert f"Frames: {MOTION_FRAMES}" in text
    assert "Frame Time: %.6f" % (1.0 / MOTION_FPS) in text
    assert text.count("JOINT ") == MOTION_JOINTS - 1
    rows = [line for line in text.splitlines() if line and line[0] in "-0123456789"]
    assert len(rows) == MOTION_FRAMES                    # one row per frame, nothing repeated
    assert manifest["motion"] == {"joints": MOTION_JOINTS, "fps": MOTION_FPS,
                                  "frames": MOTION_FRAMES, "duration_seconds": 2.0}
    assert motion_bvh() == text                          # deterministic and source-free


def test_cd065_native_only_parts_are_a_scope_outcome_not_a_fixture_request(tmp_path):
    root = tmp_path / "own"
    manifest = generate_owned_fixture_set(root)
    assert manifest["native_scope"] == {"solver_quality": "not_claimed",
                                        "avatar_mapping": "NOT_RUN_ENVIRONMENT",
                                        "bvh_mapping": "synthetic_only"}
    absent = resolve_fixture_automatically(tmp_path / "nothing-here")
    assert absent["status"] == "generate" and absent["native_calls"] == 0
    resolved = resolve_fixture_automatically(root)
    assert resolved["status"] == "resolved" and resolved["native_calls"] == 0
    (root / "patterns.obj").unlink()
    missing = resolve_fixture_automatically(root)
    assert missing["status"] == "generate" and missing["missing"] == ["patterns.obj"]
    limited = resolve_fixture_automatically(tmp_path, max_files=0)
    limited = resolve_fixture_automatically(tmp_path, max_files=0)
    assert limited["status"] in {"NOT_RUN", "generate"} and limited["native_calls"] == 0


def test_cd069_generation_never_rewrites_an_existing_source(tmp_path):
    root = tmp_path / "own"
    generate_owned_fixture_set(root)
    original = {name: (root / name).read_bytes() for name in GENERATED_FILES}
    second = generate_owned_fixture_set(root)
    assert second["written"] == [] and sorted(second["preserved"]) == sorted(GENERATED_FILES)
    assert {name: (root / name).read_bytes() for name in GENERATED_FILES} == original
    forced = generate_owned_fixture_set(root, overwrite=True)
    assert sorted(forced["written"]) == sorted(GENERATED_FILES)
    assert {name: (root / name).read_bytes() for name in GENERATED_FILES} == original

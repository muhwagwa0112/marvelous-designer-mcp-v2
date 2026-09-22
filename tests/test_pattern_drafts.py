from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from marvd_mcp.engine import Engine
from marvd_mcp.pattern_drafts import PatternDraftStore, scale_draft, validate_draft
from marvd_mcp.security import ConfirmationStore


def draft_payload() -> dict:
    panel = {
        "body_anchor": "waist",
        "circumference_fraction": 0.5,
        "ease_class": "regular",
        "target_height_mm": 400,
        "outline": [
            {"x": 0, "y": 0},
            {"x": 1, "y": 0},
            {"x": 1, "y": 1},
            {"x": 0, "y": 1},
        ],
        "internal_lines": [],
    }
    return {
        "version": 1,
        "garment_type": "skirt",
        "units": "normalized",
        "views": ["front"],
        "panels": [
            {"id": "front", "name": "Image_Front", **panel},
            {"id": "back", "name": "Image_Back", **panel, "source": "inferred"},
        ],
        "seams": [
            {
                "name": "right_side",
                "first": {"panel_id": "front", "segment_index": 1},
                "second": {"panel_id": "back", "segment_index": 1, "reversed": True},
            }
        ],
        "warnings": ["Back panel inferred from the front view"],
        "provider": "client_schema",
    }


def make_analyzed_store(tmp_path: Path) -> tuple[PatternDraftStore, str]:
    image_path = tmp_path / "input.png"
    Image.new("RGB", (64, 64), "white").save(image_path)
    store = PatternDraftStore(tmp_path / "drafts")
    request = store.create_request(str(image_path), "client_schema")
    store.accept(request["draft_id"], draft_payload())
    return store, request["draft_id"]


def measurements() -> dict[str, float]:
    return {"bust_mm": 900, "waist_mm": 700, "hip_mm": 960, "height_mm": 1700}


def test_draft_scales_from_avatar_measurements_and_matches_seams(tmp_path: Path):
    store, draft_id = make_analyzed_store(tmp_path)
    draft = store.load(draft_id)
    assert validate_draft(draft) == []

    scaled = scale_draft(draft, measurements())

    assert scaled["panels"][0]["width_mm"] == 371
    assert scaled["panels"][0]["height_mm"] == 400
    assert scaled["panels"][1]["points"][0][0] == 471


def test_preview_requires_real_avatar_measurements_and_creates_artifacts(tmp_path: Path):
    store, draft_id = make_analyzed_store(tmp_path)
    engine = Engine()
    engine.pattern_drafts = store

    missing = engine.pattern_from_image("preview", {"draft_id": draft_id})
    assert missing["status"] == "precondition_failed"
    assert "avatar measurements are missing" in missing["error"]

    result = engine.pattern_from_image(
        "preview", {"draft_id": draft_id, "avatar_measurements": measurements()}
    )
    assert result["status"] == "ok"
    assert {Path(item["path"]).suffix for item in result["artifacts"]} == {
        ".png",
        ".svg",
        ".json",
    }
    assert store.record(draft_id)["status"] == "previewed"


def test_self_intersecting_panel_is_rejected(tmp_path: Path):
    image_path = tmp_path / "input.png"
    Image.new("RGB", (32, 32), "white").save(image_path)
    store = PatternDraftStore(tmp_path / "drafts")
    request = store.create_request(str(image_path), "client_schema")
    payload = draft_payload()
    payload["panels"] = [
        {
            "id": "bad",
            "name": "Bad",
            "body_anchor": "waist",
            "outline": [
                {"x": 0, "y": 0},
                {"x": 1, "y": 1},
                {"x": 0, "y": 1},
                {"x": 1, "y": 0},
            ],
        }
    ]
    payload["seams"] = []

    result = Engine()
    result.pattern_drafts = store
    accepted = result.pattern_from_image(
        "accept_analysis", {"draft_id": request["draft_id"], "draft": payload}
    )
    assert accepted["status"] == "precondition_failed"
    assert "self-intersects" in accepted["error"] or "area is zero" in accepted["error"]


def test_scale_rejects_seam_length_mismatch(tmp_path: Path):
    store, draft_id = make_analyzed_store(tmp_path)
    draft = store.load(draft_id)
    draft.panels[1].target_height_mm = 300

    with pytest.raises(ValueError, match="seam length mismatch"):
        scale_draft(draft, measurements())


def test_analyze_rejects_relative_image_paths(tmp_path: Path):
    image_path = tmp_path / "input.png"
    Image.new("RGB", (32, 32), "white").save(image_path)
    store = PatternDraftStore(tmp_path / "drafts")

    with pytest.raises(ValueError, match="must be absolute"):
        store.create_request("input.png", "client_schema")


def test_commit_requires_one_time_confirmation_and_records_checkpoint(tmp_path: Path, monkeypatch):
    store, draft_id = make_analyzed_store(tmp_path)
    engine = Engine()
    engine.pattern_drafts = store
    engine.confirmations = ConfirmationStore(tmp_path / "confirmations.json", secret=b"i" * 32)
    preview = engine.pattern_from_image(
        "preview", {"draft_id": draft_id, "avatar_measurements": measurements()}
    )
    assert preview["status"] == "ok"
    calls = []
    monkeypatch.setattr(
        engine,
        "_automatic_checkpoint",
        lambda pid, timeout: {"status": "ok", "result": {"path": "checkpoint.zprj"}},
    )

    def fake_workflow(name, arguments, **kwargs):
        calls.append((name, arguments, kwargs))
        return {
            "status": "ok",
            "result": {
                "before_count": 0,
                "after_count": 2,
                "created_indices": [0, 1],
                "created_names": ["Image_Front", "Image_Back"],
            },
        }

    monkeypatch.setattr(engine, "workflow", fake_workflow)
    planned = engine.pattern_from_image("commit", {"draft_id": draft_id}, pid=123)
    assert planned["status"] == "input_required"
    assert calls == []

    committed = engine.pattern_from_image(
        "commit",
        {"draft_id": draft_id},
        pid=123,
        confirmation_token=planned["confirmation_token"],
    )
    assert committed["status"] == "ok"
    assert committed["result"]["checkpoint"]["path"] == "checkpoint.zprj"
    assert calls[0][0] == "commit_pattern_draft"
    assert store.record(draft_id)["status"] == "committed"

    replay = engine.pattern_from_image(
        "commit",
        {"draft_id": draft_id},
        pid=123,
        confirmation_token=planned["confirmation_token"],
    )
    assert replay["status"] == "input_required"

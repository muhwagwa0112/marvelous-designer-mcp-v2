"""Owned authored fixture input and real draft preparation; no vision/MD calls."""

import json
from pathlib import Path

import pytest
import test_final_surface_inputs

# Shared pytest fixtures, registered in this module under their own names.
sealed_driver = test_final_surface_inputs.sealed_driver


def test_image_fixture_deterministic_and_consumed_by_existing_draft_pipeline(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from native_surface_inputs import generate_image_pattern_fixture

    from marvd_mcp.adapters.sewing import LengthPolicy
    from marvd_mcp.pattern_drafts import PatternDraftStore, scale_draft
    from marvd_mcp.workflows.recipes import recipe_from_scaled_draft

    first = generate_image_pattern_fixture(tmp_path / "first")
    second = generate_image_pattern_fixture(tmp_path / "second")
    for role in ("image", "analysis_schema"):
        assert first[role]["sha256"] == second[role]["sha256"]
        assert Path(first[role]["path"]).read_bytes() == Path(second[role]["path"]).read_bytes()
    store = PatternDraftStore(tmp_path / "drafts")
    request = store.create_request(first["image"]["path"], "client_schema")
    analysis = json.loads(Path(first["analysis_schema"]["path"]).read_text(encoding="utf-8"))
    accepted = store.accept(request["draft_id"], analysis)
    scaled = scale_draft(accepted, first["avatar_measurements"])
    store.save_scaled(request["draft_id"], scaled)
    assert store.preview(request["draft_id"], scaled)
    recipe = recipe_from_scaled_draft(
        store.load_scaled(request["draft_id"]),
        recipe_id="owned-image",
        length_policy=LengthPolicy(**first["length_policy"]),
    )
    assert len(recipe.patterns) == 2
    assert [(p["width_mm"], p["height_mm"]) for p in scaled["panels"]] == [(100.0, 150.0)] * 2
    assert first["native_verified"] is False and all(
        p.source == "template" for p in accepted.panels
    )
    with pytest.raises(FileExistsError):
        generate_image_pattern_fixture(tmp_path / "first")


def test_declared_image_fixture_automatically_enables_f09_input(sealed_driver):
    module, sealed, driver, runtime, path, put = sealed_driver
    declaration = json.loads(path.read_text())
    declaration["image_pattern"] = module.generate_image_pattern_fixture(
        sealed / "execution-inputs/outputs/fixtures/image-pattern"
    )
    put(path, declaration)
    result = module.inputs_from_native_run(Path.cwd(), sealed, driver, runtime)
    assert result["profiles"]["image_pattern"]["profile_id"] == "final.image"
    assert not any(r["scenario"] == "image_pattern" for r in result["unresolved_scenarios"])
    assert all(
        Path(result[k]["path"]).is_relative_to(result["owned_root"])
        for k in ("image", "analysis_schema")
    )
    assert result["fixture_staging_root"] != result["owned_root"]
    assert result["owned_fixture_ref"] == "owned"


def test_changed_declared_image_schema_is_refused(sealed_driver):
    module, sealed, driver, runtime, path, put = sealed_driver
    declaration = json.loads(path.read_text())
    image = module.generate_image_pattern_fixture(
        sealed / "execution-inputs/outputs/fixtures/image-pattern"
    )
    declaration["image_pattern"] = image
    put(path, declaration)
    Path(image["analysis_schema"]["path"]).write_text("{}")
    with pytest.raises(ValueError, match="ASSET_CHANGED"):
        module.inputs_from_native_run(Path.cwd(), sealed, driver, runtime)

"""Direct regressions for unsafe pattern reimport and ambiguous fold bindings."""

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from marvd_mcp.reimport_preservation import (
    PRESERVATION_SCOPES,
    PreparedReimport,
    PreservationUnavailable,
    ReimportPreservationAdapter,
    VerifiedReimport,
    semantic_rebind,
    unique_geometry_entry,
)
from marvd_mcp.shared.codec import digest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/md-garment-authoring/scripts"))
from md_draft import _import_json, restore_fabrics  # noqa: E402


def panel():
    return SimpleNamespace(
        name="Front", index=3, child={"dart": 5}, internals=[("dart", [], False)]
    )


def test_unavailable_preservation_refuses_import_before_any_native_call(tmp_path):
    calls = []

    async def api(*args, **kwargs):
        calls.append(args)

    md = SimpleNamespace(api=api, reimport_adapter={"approved": True})
    with pytest.raises(PreservationUnavailable, match="PRESERVATION_UNAVAILABLE"):
        asyncio.run(_import_json(md, {"PatternList": []}, tmp_path / "import.json", [panel()], {}))
    assert calls == [] and list(tmp_path.iterdir()) == []


def test_missing_material_source_is_failure_before_any_restore_call():
    md = SimpleNamespace(fabric_sources={})
    with pytest.raises(RuntimeError, match="SOURCE_MISSING"):
        asyncio.run(restore_fabrics(md, {2}))


def test_reimport_discards_stale_indices_and_rebinds_all_after_verified_restore(tmp_path):
    events = []
    document = {"PatternList": []}
    source = panel()

    class Adapter(ReimportPreservationAdapter):
        async def prepare(self, md, document, panels, fabrics):
            events.append("capture")
            return PreparedReimport(
                "plan", "doc", 1, 1, digest(document), "checkpoint", PRESERVATION_SCOPES, "a" * 64
            )

        async def guard(self, md, prepared):
            events.append("guard")

        async def restore(self, md, prepared, imported_document):
            events.append("restore")
            assert source.index is None and source.child == {}
            return VerifiedReimport(
                "doc",
                2,
                2,
                {name: "passed" for name in PRESERVATION_SCOPES},
                {"Front": 7},
                {"Front": {"dart": 9}},
                {"shell": 4},
                "a" * 64,
            )

    async def api(module, function, path, **kwargs):
        events.append(function)
        if function == "ExportPatternJSON":
            Path(path).write_text(json.dumps(document))
        return True

    md = SimpleNamespace(api=api, reimport_adapter=Adapter())
    fabrics = {"shell": 2}
    asyncio.run(_import_json(md, document, tmp_path / "import.json", [source], fabrics))
    assert events == ["capture", "guard", "ImportPatternJSON", "ExportPatternJSON", "restore"]
    assert source.index == 7 and source.child == {"dart": 9} and fabrics == {"shell": 4}
    assert md.document_epoch == 2 and md.mesh_epoch == 2


def test_semantic_rebind_requires_unique_name_and_source_signature():
    sources = [{"semantic_id": "front", "name": "Front", "source_signature": "geometry-hash"}]
    observed = [{"name": "Front", "source_signature": "geometry-hash", "native_index": 6}]
    assert semantic_rebind(sources, observed) == {"front": 6}
    with pytest.raises(PreservationUnavailable, match="AMBIGUOUS"):
        semantic_rebind(sources, observed * 2)
    with pytest.raises(PreservationUnavailable, match="AMBIGUOUS"):
        semantic_rebind(sources, [{**observed[0], "source_signature": "different"}])


def test_fold_binding_rejects_nearest_wrong_or_ambiguous_shape():
    def shape(offset):
        return {
            "LineList": [
                {
                    "PointList": [
                        {"Position": {"x": offset, "y": 0}},
                        {"Position": {"x": offset + 10, "y": 0}},
                    ]
                }
            ]
        }

    expected = [(0, 0), (10, 0)]
    good = shape(0)
    assert unique_geometry_entry([shape(50), good], expected) is good
    with pytest.raises(PreservationUnavailable, match="AMBIGUOUS_OR_UNAVAILABLE"):
        unique_geometry_entry([shape(50)], expected)
    with pytest.raises(PreservationUnavailable, match="AMBIGUOUS_OR_UNAVAILABLE"):
        unique_geometry_entry([good, shape(0.01)], expected)

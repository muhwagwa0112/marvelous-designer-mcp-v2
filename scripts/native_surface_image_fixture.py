"""Deterministic owned image + PatternDraftV1 input, generated before source sealing."""

import hashlib
import json
from io import BytesIO
from pathlib import Path


def generate_image_pattern_fixture(output_root):
    """Return fixture-declaration.image_pattern; never call vision/native services.

    The drawing is an authored two-panel schematic, not inferred garment anatomy.
    Explicit millimetre outlines determine dimensions. Positive measurements satisfy
    the existing preview API but are not observations of an avatar and do not scale
    these units='mm' panels.
    """
    from PIL import Image, ImageDraw

    from marvd_mcp.models import PatternDraftV1
    from marvd_mcp.pattern_drafts import validate_draft

    root = Path(output_root).resolve()
    image = Image.new("RGBA", (320, 200), (255, 255, 255, 255))
    drawing = ImageDraw.Draw(image)
    for left, color in ((20, (30, 130, 220, 255)), (180, (220, 120, 30, 255))):
        drawing.rectangle((left, 20, left + 100, 170), fill=color, outline=(0, 0, 0, 255), width=2)
    stream = BytesIO()
    image.save(stream, format="PNG")
    png = stream.getvalue()
    image_hash = hashlib.sha256(png).hexdigest()
    draft = PatternDraftV1.model_validate(
        {
            "version": 1,
            "garment_type": "F06_owned_two_panel_schematic",
            "source_image": "two-panels.png",
            "source_sha256": image_hash,
            "units": "mm",
            "views": ["front", "back"],
            "provider": "client_schema",
            "confidence": 1.0,
            "panels": [
                {
                    "id": "image-" + name,
                    "name": "__F06_IMAGE_" + name,
                    "body_anchor": "free",
                    "outline": [
                        {"x": x, "y": y, "point_type": 0}
                        for x, y in ((0, 0), (100, 0), (100, 150), (0, 150))
                    ],
                    "target_width_mm": 100.0,
                    "target_height_mm": 150.0,
                    "source": "template",
                    "confidence": 1.0,
                }
                for name in ("front", "back")
            ],
            "seams": [],
            "warnings": [
                "Authored fixture schematic; no external vision inference or avatar measurement."
            ],
        }
    )
    errors = validate_draft(draft)
    if errors:
        raise ValueError("IMAGE_FIXTURE_DRAFT_INVALID:" + ";".join(errors))
    schema = json.dumps(
        draft.model_dump(mode="json"), sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2
    ).encode("utf-8")
    root.mkdir(parents=True, exist_ok=False)
    refs = {}
    for role, name, data in (
        ("image", "two-panels.png", png),
        ("analysis_schema", "analysis.json", schema),
    ):
        with (root / name).open("xb") as output:
            output.write(data)
        refs[role] = {"path": str(root / name), "sha256": hashlib.sha256(data).hexdigest()}
    return {
        **refs,
        "avatar_measurements": {
            "bust_mm": 100.0,
            "waist_mm": 100.0,
            "hip_mm": 100.0,
            "height_mm": 150.0,
        },
        "measurement_scope": (
            "API-required fixture inputs only; explicit mm panel outlines are not avatar-scaled"
        ),
        "length_policy": {
            "intent": "match",
            "max_mismatch_ratio": 0.01,
            "duplicate_policy": "reject",
        },
        "provider": "client_schema",
        "native_verified": False,
        "generated": True,
    }

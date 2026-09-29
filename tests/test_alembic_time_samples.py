"""R03: an Alembic cache is judged by its evaluated geometry over time,
not its container or metadata.
"""

import pytest

from marvd_mcp.artifacts.alembic_time_samples import evaluate_alembic_response


def response(points, *, topology=None, frames=None):
    frames = frames or list(range(1, len(points) + 1))
    return {
        "nonce": "n",
        "source_sha256": "s",
        "fps": 24.0,
        "frame_start": frames[0],
        "frame_end": frames[-1],
        "mesh_objects": ["Cloth"],
        "animation_data": {"Cloth": False},
        "modifiers": {"Cloth": ["MESH_SEQUENCE_CACHE"]},
        "samples": [
            {
                "frame": f,
                "seconds": (f - frames[0]) / 24.0,
                "objects": {
                    "Cloth": {
                        "vertex_count": 4,
                        "face_count": 1,
                        "points_sha256": p,
                        "topology_sha256": (topology or {}).get(i, "t"),
                        "max_delta_from_first": 0.0 if i == 0 else float(i),
                    }
                },
            }
            for i, (f, p) in enumerate(zip(frames, points, strict=False))
        ],
    }


def test_a_moving_cache_passes_with_its_timebase():
    measured = evaluate_alembic_response(response(["a", "b", "c"]), nonce="n", source_sha256="s")
    assert (
        measured["moving_objects"] == ["Cloth"]
        and measured["objects"]["Cloth"]["distinct_point_samples"] == 3
    )
    assert measured["sample_seconds"] == [0.0, 1 / 24, 2 / 24]
    # No animation_data on the object: the modifier-driven cache still counts as moving
    # (r30 lesson).
    assert measured["animation_data"] == {"Cloth": False}


@pytest.mark.parametrize(
    "value,reason",
    [
        (response(["a", "a", "a"]), "ALEMBIC_CACHE_ANIMATION_STATIC"),
        (response(["a", "b"], topology={1: "u"}), "ALEMBIC_TOPOLOGY_CHANGED"),
        (response(["a"]), "ALEMBIC_TIME_SAMPLES_TOO_FEW"),
        ({**response(["a", "b"]), "nonce": "other"}, "ALEMBIC_SAMPLER_RESPONSE_SCOPE_MISMATCH"),
    ],
)
def test_static_changed_short_or_foreign_measurements_are_refused(value, reason):
    with pytest.raises(ValueError, match=reason):
        evaluate_alembic_response(value, nonce="n", source_sha256="s")

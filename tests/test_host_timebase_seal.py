"""R02: the host rate is sealed from a positive-control Alembic export,
within its rounding bound.
"""

import hashlib

import pytest

from marvd_mcp.motion_observation import host_timebase, seal_host_timebase


def control(tmp_path, *, document=(0, 1800), archive=(1, 1441), fps=24.0, state="passed"):
    target = tmp_path / "motion.abc"
    target.write_bytes(b"archive")
    digest = hashlib.sha256(b"archive").hexdigest()
    evidence = {"target": str(target), "sha256": digest, "document_frame_range": list(document)}
    reader = {
        "state": state,
        "evidence_id": "ev-1",
        "source_sha256": digest,
        "measurements": {"fps": fps, "frame_start": archive[0], "frame_end": archive[1]},
    }
    return evidence, reader


def test_a_30fps_host_is_derived_from_the_archive_time_span(tmp_path):
    # 1800 host frames written as 60 s; Blender at 24 fps imports that as a 1440-frame range. The
    # +/-1 frame rounding bound (29.98..30.02) separates 30 from 29.97 only for a control this long.
    sealed = seal_host_timebase(*control(tmp_path))
    assert (
        sealed["fps"] == 30.0 and sealed["frame_start"] == 0.0 and sealed["evidence_id"] == "ev-1"
    )


def test_the_sealed_value_is_what_the_motion_observer_admits(tmp_path):
    from types import SimpleNamespace

    sealed = seal_host_timebase(*control(tmp_path))
    session = SimpleNamespace(
        bridge=SimpleNamespace(
            domain_profiles={"animation": {"motion_load": {"host_timebase": sealed}}}
        )
    )
    assert host_timebase(session) == {"fps": 30.0, "frame_start": 0.0, "evidence_id": "ev-1"}


def test_live_qt_control_reads_each_documents_own_rate_and_origin():
    from types import SimpleNamespace

    measurement = {
        "available": True,
        "fps_numerator": 24000,
        "fps_denominator": 1001,
        "start_frame": 7,
    }
    session = SimpleNamespace(
        bridge=SimpleNamespace(bindings={"workflow.qt_animation_state": {}}, domain_profiles={}),
        read=lambda workflow: measurement if workflow == "qt_animation_state" else None,
    )
    observed = host_timebase(session)
    assert observed["fps"] == 24000 / 1001 and observed["frame_start"] == 7
    measurement["available"] = False
    assert host_timebase(session) is None


@pytest.mark.parametrize(
    "kwargs,reason",
    [
        ({"state": "failed"}, "UNPASSED"),
        ({"archive": (1, 2)}, "TOO_SHORT"),
        ({"document": (0, 10), "archive": (1, 9)}, "AMBIGUOUS"),  # too short to separate 29.97 / 30
        ({"document": (0, 100), "archive": (1, 38)}, "NONSTANDARD"),  # ~64.9 fps
    ],
)
def test_unpassed_short_ambiguous_or_nonstandard_controls_seal_nothing(tmp_path, kwargs, reason):
    with pytest.raises(ValueError, match=reason):
        seal_host_timebase(*control(tmp_path, **kwargs))


def test_a_reader_result_for_another_file_is_refused(tmp_path):
    evidence, reader = control(tmp_path)
    reader["source_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="SCOPE_MISMATCH"):
        seal_host_timebase(evidence, reader)

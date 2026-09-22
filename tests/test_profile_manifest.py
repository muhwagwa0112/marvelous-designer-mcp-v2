"""Profile manifests: explicit capabilities decide, display names do not (LR12)."""
from marvd_mcp.profiles import ProfileManifest, probe_enabled, resolve_capabilities, selection_key
from marvd_mcp.profiles.manifest import policy_digest

SEAM = "pattern.seamline_pair_group"


def manifest(display_name, *, profile_id="live-resume-1", trust_level="reviewed",
             capabilities=(SEAM,), predicates=None):
    return ProfileManifest(profile_id=profile_id, display_name=display_name,
                           capabilities=frozenset(capabilities), trust_level=trust_level,
                           build_predicates=predicates or {},
                           observer_mapping={SEAM: "seam_inventory"})


def test_display_name_never_changes_policy_or_applicability():
    a = manifest("sewing profile")
    b = manifest("live resume 1")
    assert a.profile_id == b.profile_id
    assert selection_key(a) == selection_key(b)
    assert policy_digest(a) == policy_digest(b)
    assert probe_enabled(a, {"md_build": "2026.1"}) == probe_enabled(b, {"md_build": "2026.1"})
    assert resolve_capabilities([a, b], SEAM) == ("live-resume-1",)


def test_a_sewing_display_name_does_not_enable_probe_bindings():
    reviewed = manifest("sewing-probe-xyz", trust_level="reviewed")
    assert probe_enabled(reviewed, {"md_build": "2026.1"}) is False
    probe = manifest("anything else", trust_level="probe",
                     predicates={"md_build": ">=2026.1"})
    assert probe_enabled(probe, {"md_build": "2026.1.149.58486"}) is True
    assert probe_enabled(probe, {"md_build": "2025.2"}) is False
    assert probe_enabled(probe, {}) is False
    assert probe_enabled(probe, {"md_build": "unknown"}) is False


def test_resolution_is_deterministic_and_predicate_aware():
    reviewed = manifest("reviewed", profile_id="profile-b")
    probe_ok = manifest("probe", profile_id="profile-a", trust_level="probe",
                        predicates={"md_build": ">=2026.1"})
    probe_blocked = manifest("probe", profile_id="profile-c", trust_level="probe",
                             predicates={"md_build": ">=2027.0"})
    observed = {"md_build": "2026.1.149.58486"}
    assert resolve_capabilities([reviewed, probe_ok, probe_blocked], SEAM, observed) == \
        ("profile-a", "profile-b")
    assert resolve_capabilities([reviewed, probe_ok], "other.capability", observed) == ()
    assert resolve_capabilities([reviewed, probe_ok], SEAM, {"md_build": "2025.1"}) == \
        ("profile-b",)


def test_manifest_rejects_invalid_fields():
    import pytest

    with pytest.raises(ValueError):
        ProfileManifest(profile_id="", display_name="x")
    with pytest.raises(ValueError):
        ProfileManifest(profile_id="x", display_name="")
    with pytest.raises(ValueError):
        ProfileManifest(profile_id="x", display_name="y", trust_level="trusted")
    with pytest.raises(ValueError):
        ProfileManifest(profile_id="x", display_name="y", capabilities={""})
    round_trip = ProfileManifest.from_mapping(manifest("round").to_dict())
    assert round_trip == manifest("round")

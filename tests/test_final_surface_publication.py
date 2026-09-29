"""Signed export publication and prepared-image boundary; no original key/native run."""

import hashlib
import json
from pathlib import Path

import pytest
import test_final_surface_scope

# Shared pytest fixtures, registered in this module under their own names.
current_producer_fixture = test_final_surface_scope.current_producer_fixture
driver = test_final_surface_scope.driver
signed_surface = test_final_surface_scope.signed_surface


@pytest.fixture
def publication(current_producer_fixture, tmp_path):
    f = current_producer_fixture
    producer = f["new"](tmp_path)
    token = producer.begin({"id": "fabric"})
    ids = f["insert"](f["groups"]["fabric"])
    producer.finish(
        token,
        {"status": "OBSERVED_UNQUALIFIED", "raw": {"requests": [{"request_id": i} for i in ids]}},
        tmp_path,
    )
    cases = producer.finalize()
    root = tmp_path / "native-proof"
    return f, producer, root, cases


def test_producer_signs_original_capture_and_returns_replay_input(publication):
    f, producer, root, cases = publication
    replay = json.loads(Path(producer.replay_inputs_path).read_text())
    capture = Path(replay["surface_capture"]["path"]).read_bytes()
    expected = {
        **f["sealed"]["runtime"],
        "run_id": "fresh-run",
        "authority_root": f["inputs"]["authority_root"],
    }
    published, proof, pin, cache = f["module"].verify_capture_publication(
        capture,
        secret=f["sealed"]["secret"],
        expected_identity=expected,
        read_evidence=lambda p: (root / p).read_bytes(),
    )
    assert (
        published["kind"] == "surface_capture" and proof["run_id"] == pin["run_id"] == "fresh-run"
    )
    assert pin["stage_bindings"] and "qualified-cases.json" in cache
    assert cases["FC-049"]["replay_inputs_path"] == producer.replay_inputs_path
    assert all(f["sealed"]["secret"] not in p.read_bytes() for p in root.rglob("*") if p.is_file())


@pytest.mark.parametrize(
    "target", ["surface-validation.json", "surface-proof.json", "qualified-cases.json"]
)
def test_changed_publication_documents_refused_even_if_unsigned_refs_rehashed(publication, target):
    f, producer, root, _ = publication
    path = root / target
    value = json.loads(path.read_text())
    value["caller_injected"] = "edited"
    raw = json.dumps(value).encode()
    path.write_bytes(raw)
    replay = json.loads(Path(producer.replay_inputs_path).read_text())
    for field in ("surface_validation", "surface_proof"):
        if Path(replay[field]["path"]) == path:
            replay[field]["sha256"] = hashlib.sha256(raw).hexdigest()
    with pytest.raises(ValueError, match="SURFACE_CAPTURE_EVIDENCE_CHANGED"):
        f["module"].verify_capture_publication(
            (root / "surface-capture.json").read_bytes(),
            secret=f["sealed"]["secret"],
            expected_identity={},
            read_evidence=lambda p: (root / p).read_bytes(),
        )


def test_rehashed_capture_index_without_original_signature_refused(publication):
    from marvd_mcp.shared.codec import digest

    f, _, root, _ = publication
    capture = json.loads((root / "surface-capture.json").read_text())
    capture["evidence_refs"][0]["sha256"] = "0" * 64
    capture["evidence_refs_sha256"] = digest(capture["evidence_refs"])

    def forbidden(name):
        pytest.fail("unsigned pins were read before capture authentication")

    with pytest.raises(ValueError, match="SURFACE_CAPTURE_SIGNATURE_INVALID"):
        f["module"].verify_capture_publication(
            json.dumps(capture).encode(),
            secret=f["sealed"]["secret"],
            expected_identity={},
            read_evidence=forbidden,
        )


def test_wrong_key_and_identity_refused(publication):
    f, _, root, _ = publication
    raw = (root / "surface-capture.json").read_bytes()
    for secret, identity, reason in (
        (b"wrong-original-key", {}, "SIGNATURE_INVALID"),
        (f["sealed"]["secret"], {"candidate_id": "foreign"}, "IDENTITY_MISMATCH"),
    ):
        with pytest.raises(ValueError, match=reason):
            f["module"].verify_capture_publication(
                raw,
                secret=secret,
                expected_identity=identity,
                read_evidence=lambda p: (root / p).read_bytes(),
            )


def test_prepared_images_allowed_only_in_actual_artifact_roots(driver, tmp_path):
    from native_surface_inputs import generate_image_pattern_fixture

    from marvd_mcp.qualification.source_identity import content_digest

    generated = generate_image_pattern_fixture(tmp_path / "execution-inputs/outputs/image")
    registered = tmp_path / "native/private/fixtures/staging"
    registered.mkdir(parents=True)
    outputs = tmp_path / "execution-inputs/outputs"
    files = [
        {
            "path": Path(generated[k]["path"]).relative_to(tmp_path).as_posix(),
            "sha256": generated[k]["sha256"],
            "size": Path(generated[k]["path"]).stat().st_size,
        }
        for k in ("image", "analysis_schema")
    ]
    scope = {
        "sealed_root": tmp_path,
        "sealed_manifest": {"files": files, "content_sha256": content_digest(files)},
    }
    assert not Path(generated["image"]["path"]).is_relative_to(registered)
    for role in ("image", "analysis_schema"):
        assert driver.checked_artifact_file(generated[role], [outputs], **scope) == Path(
            generated[role]["path"]
        )
    key = tmp_path / "native/private/secret-v3.bin"
    key.write_bytes(b"synthetic-private-file")
    ref = {"path": str(key), "sha256": hashlib.sha256(key.read_bytes()).hexdigest()}
    with pytest.raises(ValueError, match="OUTSIDE_DEPLOYMENT_ARTIFACT_ROOTS"):
        driver.checked_artifact_file(ref, [outputs], **scope)
    bad = {**generated["image"], "sha256": "0" * 64}
    with pytest.raises(ValueError, match="INPUT_HASH_CHANGED"):
        driver.checked_artifact_file(bad, [outputs], **scope)
    unsealed = outputs / "unsealed.png"
    unsealed.write_bytes(b"caller-owned-but-not-sealed")
    ref = {"path": str(unsealed), "sha256": hashlib.sha256(unsealed.read_bytes()).hexdigest()}
    with pytest.raises(ValueError, match="NOT_BOUND_TO_SEALED_INPUTS"):
        driver.checked_artifact_file(ref, [outputs], **scope)


def test_one_api_replay_checks_capture_before_using_projection_pins(
    driver, current_producer_fixture, tmp_path, monkeypatch
):
    from marvd_mcp.qualification import source_identity

    f = current_producer_fixture

    def put(name, value):
        path = tmp_path / name
        path.write_text(json.dumps(value), encoding="utf-8")
        return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}

    source = f["sealed"]["source"]
    source["source_commit"] = "b" * 40
    deployment = put("deployment.json", {"sidecar_path": str(tmp_path / "bridge.json")})
    runtime = {
        "source_commit": source["source_commit"],
        "source_content_manifest_sha256": source["content_sha256"],
        "execution_inputs_sha256": source["content_sha256"],
        "runtime_fingerprint": "runtime",
        "deployment": {"sha256": deployment["sha256"]},
    }
    runtime["candidate_id"] = source_identity.content_digest(runtime)
    f["sealed"]["runtime"] = runtime
    f["sealed"]["launch"]["candidate_id"] = runtime["candidate_id"]
    f["selection"]["proof"]["candidate_id"] = runtime["candidate_id"]
    f["inputs"].update(
        candidate_id=runtime["candidate_id"],
        deployment=deployment,
        source_manifest=put("source.json", source),
        runtime_manifest=put("runtime.json", runtime),
        launch_receipt=put("launch.json", f["sealed"]["launch"]),
    )
    monkeypatch.setattr(source_identity, "source_manifest", lambda repo: source)
    # Only the installed-host filesystem/key boundary is injected; actual capture
    # signature and v4 command/receipt authentication execute normally.
    monkeypatch.setattr(
        "marvd_mcp.shared.config_codec.load_bridge_config", lambda path: f["sealed"]["config"]
    )
    monkeypatch.setattr(
        "marvd_mcp.shared.config_codec.read_secret", lambda config: f["sealed"]["secret"]
    )
    monkeypatch.setattr(
        "marvd_mcp.shared.config_codec.compute_config_digest",
        lambda config: f["sealed"]["config_sha256"],
    )
    producer = f["new"](tmp_path / "run")
    token = producer.begin({"id": "fabric"})
    ids = f["insert"](f["groups"]["fabric"])
    producer.finish(
        token,
        {"status": "OBSERVED_UNQUALIFIED", "raw": {"requests": [{"request_id": i} for i in ids]}},
        tmp_path,
    )
    producer.finalize()
    cases = driver.qualify_recorded_surface(producer.replay_inputs_path, Path.cwd())
    assert cases["FC-049"]["status"] == "PASS" and cases["FC-049"]["capture_authenticated"] is True
    assert cases["FC-049"]["native_executed_now"] is False
    replay = json.loads(Path(producer.replay_inputs_path).read_text())
    pin_path = Path(replay["surface_validation"]["path"])
    pin = json.loads(pin_path.read_text())
    pin["stage_bindings"]["FC-049"]["garment"][0]["projections"][0]["path"] = ["caller-edited"]
    pin_path.write_text(json.dumps(pin))
    replay["surface_validation"]["sha256"] = hashlib.sha256(pin_path.read_bytes()).hexdigest()

    def forbidden(*a, **k):
        pytest.fail("native semantics consumed unauthenticated edited projection pins")

    monkeypatch.setattr(driver, "qualify_surface_proof", forbidden)
    with pytest.raises(ValueError, match="SURFACE_CAPTURE_EVIDENCE_CHANGED"):
        driver.qualify_recorded_surface(replay, Path.cwd())

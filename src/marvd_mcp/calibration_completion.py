"""Reauthenticate completed calibration work and compute installation candidates.

Native originals are read through existing signed journal/artifact authority.
Independent UI inputs remain untrusted observations for installation review;
numerical consistency never installs a record or grants runtime authority.
"""

from __future__ import annotations

import hashlib
import math
import re
from copy import deepcopy
from itertools import combinations, permutations, product
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from marvd_mcp.calibration_numeric_candidates import (
    coordinate_mapping_candidate,
    fit_orthogonal_landmark,
    reference_landmark_correspondence,
    unit_scale_candidate,
    uv_linear_rule_candidate,
)
from marvd_mcp.host_measurement_capture import role_scope_candidates
from marvd_mcp.shared import build_qualification as builds
from marvd_mcp.shared.codec import canonical_bytes, digest, loads
from marvd_mcp.uv_boundary_alignment import (
    enumerate_boundary_transforms,
    ordered_uv_boundary,
    transform2,
)


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _source_rows(rows):
    # Shape check only. This does NOT authenticate a screenshot or native receipt.
    _require(
        type(rows) is list and rows and all(type(row) is dict and row for row in rows),
        "INDEPENDENT_SOURCE_LOCATORS_REQUIRED",
    )
    return loads(canonical_bytes(rows))


def _reading_mm(row):
    factor = {"mm": 1.0, "cm": 10.0, "in": 25.4}
    _require(
        type(row) is dict
        and row.get("unit") in factor
        and _finite(row.get("value"))
        and 0 < row["value"] <= 1e9,
        "INDEPENDENT_LENGTH_READING_REQUIRED",
    )
    _require(
        _finite(row.get("uncertainty_mm")) and row["uncertainty_mm"] >= 0,
        "DISPLAY_RESOLUTION_AND_POINT_SELECTION_UNCERTAINTY_REQUIRED",
    )
    _source_rows(row.get("source_receipts"))
    return row["value"] * factor[row["unit"]]


def _ordinary_reference_options(
    runtime_manifest, *, runtime_root, expected_scope, manifest_request_id, options_request_id
):
    from .broker.authoring import _secret, _trusted_root
    from .host_export_options import _authenticate
    from .security import verify_mapping
    from .shared.authoring_scope import runtime_key, validate_legacy_request
    from .shared.protocol import strict_uuid
    from .static_avatar_import import _DISABLED, _ESSENTIAL, SIGNATURE

    strict_uuid(manifest_request_id)
    root = _trusted_root(runtime_root)
    secret = _secret(root)
    request = loads((root / "transport_requests" / (manifest_request_id + ".json")).read_bytes())
    receipt = loads((root / "responses" / (manifest_request_id + ".json")).read_bytes())
    validate_legacy_request(request)
    operation = request["operation"]
    _require(
        verify_mapping(request, secret)
        and verify_mapping(receipt, secret)
        and request["request_id"] == manifest_request_id
        and request["protocol_version"] == 2
        and request["risk"] == "read_only"
        and operation["kind"] in {"probe", "workflow"}
        and operation["capability_id"] == "workflow.runtime_manifest"
        and operation["workflow"] == "runtime_manifest"
        and not operation["args"]
        and not operation["kwargs"]
        and receipt.get("capability_id") == operation["capability_id"]
        and receipt.get("status") == "ok"
        and receipt.get("changed") is False
        and receipt.get("effect_state") == "none"
        and request["target_pid"] == expected_scope["instance"]["pid"]
        and request["target_instance"] == expected_scope["instance"]
        and all(
            receipt.get(key) == request[key]
            for key in (
                "request_id",
                "session_id",
                "protocol_version",
                "target_pid",
                "target_instance",
            )
        ),
        "REFERENCE_IMPORT_RUNTIME_DISCOVERY_UNAUTHENTICATED",
    )
    manifest = receipt["result"]
    _require(
        manifest["authoring"]["instance"] == expected_scope["instance"]
        and runtime_key(manifest["authoring"]) == expected_scope["runtime_key"]
        and Path(manifest["state_root"]).resolve() == root
        and manifest == {k: v for k, v in runtime_manifest.items() if k != "runtime_cache"},
        "REFERENCE_IMPORT_RUNTIME_MANIFEST_CHANGED",
    )
    module = manifest["modules"]["import_api"]
    functions = [row for row in module["functions"] if row["name"] == "ImportOBJW"]
    _require(
        module.get("available") is True
        and len(functions) == 1
        and functions[0]["signatures"] == [SIGNATURE],
        "STATIC_OBJ_IMPORT_SIGNATURE_UNOBSERVED",
    )
    observed = _authenticate(options_request_id, root, expected_scope)
    options = [row for row in manifest["option_types"] if row["name"] == "ImportExportOption"]
    _require(
        len(options) == 1 and options[0]["fields"] == observed["descriptor_fields"],
        "REFERENCE_IMPORT_DESCRIPTOR_MISMATCH",
    )
    values = {
        "ImportObjectType": 0,
        "bAdd": True,
        "bAutoTranslate": False,
        "bMoveGarment": False,
        "scale": 1.0,
        "axisX": 0,
        "axisY": 1,
        "axisZ": 2,
        "bInvertX": False,
        "bInvertY": False,
        "bInvertZ": False,
    }
    for name in _DISABLED:
        if name in observed["descriptor_fields"]:
            values[name] = False
    for name, value in values.items():
        kind = _ESSENTIAL.get(name, "bool")
        _require(
            observed["observed_option_types"].get(name) == kind
            and type(observed["defaults"].get(name)).__name__ == kind
            and type(value).__name__ == kind,
            "STATIC_OBJ_IMPORT_OPTION_UNOBSERVED:" + name,
        )
    return (
        {"$codec": "native", "type": "ImportExportOption", "fields": values},
        expected_scope["runtime_key"],
        [
            {"request_id": manifest_request_id, "receipt_sha256": digest(receipt)},
            *observed["source_receipts"],
        ],
    )


def reference_import_operation(
    runtime_manifest,
    reference_path,
    *,
    runtime_root=None,
    expected_scope=None,
    manifest_request_id=None,
    options_request_id=None,
):
    """Build the real ImportOBJW DTO; do not call it or acquire permission.

    The fixed input is generated by existing known_reference_fixture.py. Submit
    this ordinary API operation through existing Engine.authoring_submission
    with its own stable intent, exact scope, budget and actual approval. A new
    calibration-import lease is not required. After settled import, acquire a
    fresh host policy/pattern predecessor; do not reuse a pre-import scope.
    """
    from marvd_mcp.adapters.avatar import METERS_PER_UNIT
    from marvd_mcp.known_reference_fixture import reference_payloads
    from marvd_mcp.static_avatar_import import CAPABILITY, SIGNATURE, build_static_avatar_profile

    path = Path(reference_path).resolve(strict=True)
    payload = path.read_bytes()
    expected = reference_payloads()["axis_reference.obj"]
    _require(payload == expected, "FIXED_REFERENCE_INPUT_CHANGED")
    sources = []
    if manifest_request_id is not None or options_request_id is not None:
        _require(
            bool(manifest_request_id and options_request_id and runtime_root and expected_scope),
            "REFERENCE_IMPORT_SOURCE_RECEIPTS_REQUIRED",
        )
        options, identity, sources = _ordinary_reference_options(
            runtime_manifest,
            runtime_root=runtime_root,
            expected_scope=expected_scope,
            manifest_request_id=manifest_request_id,
            options_request_id=options_request_id,
        )
    else:
        built = build_static_avatar_profile(runtime_manifest, profile_id="calibration_reference")
        _require(
            built.get("available") is True, built.get("reason_code", "IMPORT_PROFILE_UNAVAILABLE")
        )
        options = deepcopy(built["profile"]["options"])
        identity = built["profile"]["runtime_fingerprint"]
    # Existing static_avatar_import.py uses exactly this declared-input formula.
    # It is an import request, not proof that MD interpreted physical units.
    options["fields"]["scale"] = float(METERS_PER_UNIT["mm"] * 1000.0)
    operation = {
        "kind": "api",
        "capability_id": CAPABILITY,
        "module": "import_api",
        "function": "ImportOBJW",
        "workflow": None,
        "args": [str(path), options],
        "kwargs": {},
    }
    return {
        "operation": operation,
        "signature": SIGNATURE,
        "input_sha256": hashlib.sha256(payload).hexdigest(),
        "operation_sha256": digest(operation),
        "declared_input_unit": "mm",
        **({"runtime_key": identity} if sources else {"runtime_fingerprint": identity}),
        "source_receipts": sources,
        "authorization_acquired": False,
        "native_call_performed": False,
        "physical_calibration_verified": False,
    }


def capture_ui_readings(ui, selectors, *, label):
    """Use existing UIAutomation and its existing UIA wrappers; no guessed IDs.

    First obtain ui.catalog(include_menus=False) on the host. Select actual
    visible controls by exact title/automation_id/control_type/rectangle. This
    helper retains duplicate controls (catalog itself deduplicates them), so an
    ambiguous numeric editor is refused instead of selecting index zero.
    Screenshots and control text are raw, independent-channel observations;
    neither is a signed native proof. The installation review must bind them to
    actual before/after process/document observations.
    """
    _require(
        type(selectors) is dict and selectors and len(selectors) <= 256,
        "OBSERVED_UI_SELECTORS_REQUIRED",
    )
    controls = []
    for control in ui._process_controls():
        rect = control.rectangle()
        controls.append(
            {
                "title": ui._safe_text(control),
                "automation_id": ui._safe_auto_id(control),
                "control_type": ui._safe_type(control),
                "rectangle": {
                    "left": rect.left,
                    "top": rect.top,
                    "right": rect.right,
                    "bottom": rect.bottom,
                },
                "visible": bool(control.is_visible()),
                "enabled": bool(control.is_enabled()),
            }
        )
    selected = {}
    allowed = {"title", "automation_id", "control_type", "rectangle"}
    for name, selector in selectors.items():
        _require(
            type(name) is str
            and name
            and type(selector) is dict
            and selector
            and set(selector) <= allowed,
            "EXACT_OBSERVED_UI_SELECTOR_REQUIRED",
        )
        matches = [
            row
            for row in controls
            if row["visible"]
            and row["enabled"]
            and all(row[key] == value for key, value in selector.items())
        ]
        _require(len(matches) == 1, "UI_READING_CONTROL_MISSING_OR_AMBIGUOUS:" + name)
        selected[name] = matches[0]
    image = ui.capture(label).as_dict()
    # Keep the actual image bytes identifiable even if the local path changes.
    image_path = Path(image["path"])
    _require(
        image.get("sha256") == hashlib.sha256(image_path.read_bytes()).hexdigest(),
        "UI_SCREENSHOT_CHANGED",
    )
    return {
        "kind": "independent_ui_raw_capture_v1",
        "pid": ui.pid,
        "controls": selected,
        "screenshot": image,
        "capture_sha256": digest({"pid": ui.pid, "controls": selected, "screenshot": image}),
        "native_authenticated": False,
        "physical_calibration_verified": False,
    }


def numeric_ui_reading(capture, control_name, *, unit, unit_source, uncertainty_mm):
    """Parse an observed number with an optional matching unit suffix.

    Unit comes from a separately captured actual unit control, not a native
    length getter. Mixed labels, commas and inferred locale conventions are
    rejected. Canvas-only labels require a reviewed screenshot transcription;
    this parser does not invent an inaccessible UI value.
    """
    text = capture["controls"][control_name]["title"]
    match = (
        re.fullmatch(r"([+]?(?:\d+(?:\.\d*)?|\.\d+))(?: ?(mm|cm|in))?", text)
        if type(text) is str
        else None
    )
    _require(
        match and (match[2] is None or match[2] == unit),
        "UI_NUMERIC_TEXT_UNAVAILABLE_OR_LOCALE_AMBIGUOUS",
    )
    _source_rows([unit_source])
    row = {
        "value": float(match[1]),
        "unit": unit,
        "uncertainty_mm": uncertainty_mm,
        "source_receipts": [
            {
                "kind": "ui_capture_locator",
                "control_name": control_name,
                "capture_sha256": capture["capture_sha256"],
                "screenshot": deepcopy(capture["screenshot"]),
                "unit_source": deepcopy(unit_source),
            }
        ],
    }
    _reading_mm(row)
    return row


def read_completed_inputs(
    engine, *, pattern_lease_id, pattern_intent_id, reference_run_path, reference_spec
):
    """Reauthenticate completed work. Never enter a submitting resume branch.

    Calls existing signed pattern/OBJ observers, target-source restoration and
    reference-plan pairing. There is no SDK call, expired lease renewal or retry.
    The spec/run journal is a locator only; original signed records decide.
    """
    from marvd_mcp.calibration import _host, _runtime, observe_raw_obj_calibration
    from marvd_mcp.calibration_producer import produce_calibration_candidates
    from marvd_mcp.calibration_reference import (
        PROBES,
        ROLES,
        _require_export_pairing,
        restore_reference_targets,
    )
    from marvd_mcp.calibration_resume import _lease
    from marvd_mcp.shared.codec import verify

    producer = produce_calibration_candidates(
        engine, pattern_lease_id=pattern_lease_id, pattern_intent_id=pattern_intent_id
    )
    pattern = producer["pattern_evidence"]
    root, secret, _, store = _runtime(engine)
    state = loads(Path(reference_run_path).read_bytes())
    _require(
        type(state) is dict
        and state.get("schema") == "calibration_reference_resume_v1"
        and state.get("spec") == reference_spec
        and state.get("spec_sha256") == digest(reference_spec),
        "REFERENCE_RUN_LOCATOR_CHANGED",
    )
    _require(
        reference_spec["predecessor_request_id"] == pattern["request_id"],
        "REFERENCE_PATTERN_PREDECESSOR_CHANGED",
    )
    policy = _host(store, reference_spec["host_id"])
    _require(
        verify(policy, secret) and policy == pattern["host_policy"],
        "REFERENCE_ORIGINAL_HOST_POLICY_CHANGED",
    )
    with store.connect() as connection:
        predecessor = connection.execute(
            "SELECT * FROM calibration_leases WHERE request_id=?", (pattern["request_id"],)
        ).fetchone()
    _require(predecessor is not None, "REFERENCE_PREDECESSOR_NOT_SETTLED")
    catalogue = restore_reference_targets(
        state["targets_request_id"], runtime_root=root, expected_scope=pattern["document_scope"]
    )
    raw = {}
    for role in ROLES:
        intent = str(
            uuid5(
                NAMESPACE_URL,
                "marvd:calibration-reference:" + reference_spec["run_id"] + ":" + role,
            )
        )
        _require(state.get("intents", {}).get(role) == intent, "REFERENCE_INTENT_LOCATOR_CHANGED")
        job = store.find_intent(intent)
        lease = _lease(store, intent, PROBES[role])
        _require(
            job is not None
            and job["state"] == "completed"
            and lease is not None
            and lease["state"] == "settled",
            "REFERENCE_WORK_NOT_COMPLETE_OBSERVE_ONLY:" + role,
        )
        _require_export_pairing(
            lease,
            job,
            role=role,
            pattern=pattern,
            predecessor=predecessor,
            catalogue=catalogue,
            spec=reference_spec,
        )
        raw[role] = observe_raw_obj_calibration(
            engine, lease_id=lease["lease_id"], intent_id=intent
        )
    _require(
        loads(Path(reference_run_path).read_bytes()) == state,
        "REFERENCE_RUN_LOCATOR_CHANGED_DURING_READ",
    )
    return {
        "producer": producer,
        "raw_by_role": raw,
        "targets": catalogue,
        "physical_calibration_verified": False,
        "native_call_performed": False,
    }


def reference_landmarks_from_ui(
    distance_rows, *, canonical_from_reference_axes, origin_mm, frame_sources, tolerance_mm
):
    """Reconstruct the fixed eight landmarks from 22 actual straight measures.

    Six lengths establish the orthogonal 0/1/2/3 frame; four distances to that
    frame establish each of landmarks 4..7. No OBJ export, native getter or
    requested design length supplies these readings. Handedness and origin
    cannot be recovered from distances: frame_sources must preserve their
    independent import/UI observations for installation review.
    """
    _require(_finite(tolerance_mm) and 0 < tolerance_mm <= 0.1, "MEASURED_TOLERANCE_REQUIRED")
    frame_sources = _source_rows(frame_sources)
    matrix = canonical_from_reference_axes
    _require(
        type(matrix) in (list, tuple)
        and len(matrix) == 3
        and all(
            type(row) in (list, tuple)
            and len(row) == 3
            and all(type(x) in (int, float) and x in (-1, 0, 1) for x in row)
            for row in matrix
        ),
        "OBSERVED_REFERENCE_AXIS_PERMUTATION_REQUIRED",
    )
    _require(
        all(sum(x * x for x in row) == 1 for row in matrix)
        and all(sum(matrix[i][j] ** 2 for i in range(3)) == 1 for j in range(3)),
        "OBSERVED_REFERENCE_AXIS_PERMUTATION_REQUIRED",
    )
    _require(
        type(origin_mm) in (list, tuple)
        and len(origin_mm) == 3
        and all(_finite(x) and abs(x) <= 1e9 for x in origin_mm),
        "INDEPENDENT_ORIGIN_OBSERVATION_REQUIRED",
    )
    needed = set(combinations(range(4), 2)) | {(i, j) for i in range(4) for j in range(4, 8)}
    _require(
        type(distance_rows) is list and len(distance_rows) == len(needed),
        "REFERENCE_MEASUREMENT_PAIRS_INCOMPLETE",
    )
    rows = {}
    for row in distance_rows:
        _require(
            type(row) is dict and type(row.get("landmarks")) in (list, tuple),
            "REFERENCE_MEASUREMENT_PAIR_INVALID",
        )
        pair = tuple(row["landmarks"])
        _require(
            len(pair) == 2
            and all(type(i) is int for i in pair)
            and pair in needed
            and pair not in rows,
            "REFERENCE_MEASUREMENT_PAIR_INVALID",
        )
        value = _reading_mm(row)
        _require(row["uncertainty_mm"] <= tolerance_mm / 2, "REFERENCE_UI_RESOLUTION_INSUFFICIENT")
        rows[pair] = value
    _require(set(rows) == needed, "REFERENCE_MEASUREMENT_PAIRS_INCOMPLETE")
    a, b, c = (rows[0, i] for i in (1, 2, 3))
    lengths = (a, b, c)
    for i, j in combinations((1, 2, 3), 2):
        _require(
            abs(rows[i, j] - math.hypot(lengths[i - 1], lengths[j - 1])) <= tolerance_mm,
            "REFERENCE_FRAME_NOT_OBSERVED_ORTHOGONAL",
        )
    local = [[0.0, 0.0, 0.0], [a, 0.0, 0.0], [0.0, b, 0.0], [0.0, 0.0, c]]
    for k in range(4, 8):
        local.append(fit_orthogonal_landmark(local[:4], [rows[i, k] for i in range(4)]))
    residuals = {
        str(pair): abs(math.dist(local[pair[0]], local[pair[1]]) - value)
        for pair, value in rows.items()
    }
    _require(max(residuals.values()) <= tolerance_mm, "REFERENCE_UI_MEASUREMENTS_INCONSISTENT")
    points = [
        [origin_mm[i] + math.fsum(matrix[i][j] * point[j] for j in range(3)) for i in range(3)]
        for point in local
    ]
    return {
        "points_mm": points,
        "distance_residuals_mm": residuals,
        "frame_sources": frame_sources,
        "distance_rows": deepcopy(distance_rows),
        "canonical_from_reference_axes": deepcopy(matrix),
        "origin_mm": list(origin_mm),
        "physical_calibration_verified": False,
    }


def independent_readings_from_mapping(value, *, tolerance_mm):
    """Parse candidate observations; recompute landmarks from the 22 readings.

    Source locators are retained for review, not authenticated by their shape.
    Even a supplied ``points_mm`` result is never used as measured input.
    """
    _require(_finite(tolerance_mm) and 0 < tolerance_mm <= 0.1, "MEASURED_TOLERANCE_REQUIRED")
    required = {"pattern_lengths", "reference", "reference_import_sources", "uv_labels"}
    _require(
        type(value) is dict and set(value) == required, "INDEPENDENT_CALIBRATION_INPUTS_REQUIRED"
    )
    lengths = value["pattern_lengths"]
    _require(
        type(lengths) is list
        and 4 <= len(lengths) <= 256
        and all(
            type(row) is dict
            and type(row.get("segment_index")) is int
            and row["segment_index"] == i
            for i, row in enumerate(lengths)
        ),
        "INDEPENDENT_PATTERN_EDGE_ORDER_REQUIRED",
    )
    for row in lengths:
        _reading_mm(row)
        _require(row["uncertainty_mm"] <= tolerance_mm / 2, "PATTERN_UI_RESOLUTION_INSUFFICIENT")
    reference = value["reference"]
    _require(
        type(reference) is dict
        and all(
            key in reference
            for key in (
                "distance_rows",
                "canonical_from_reference_axes",
                "origin_mm",
                "frame_sources",
            )
        ),
        "INDEPENDENT_REFERENCE_MEASUREMENTS_REQUIRED",
    )
    reconstructed = reference_landmarks_from_ui(
        reference["distance_rows"],
        canonical_from_reference_axes=reference["canonical_from_reference_axes"],
        origin_mm=reference["origin_mm"],
        frame_sources=reference["frame_sources"],
        tolerance_mm=tolerance_mm,
    )
    labels = value["uv_labels"]
    _require(
        type(labels) is dict
        and type(labels.get("artifact_sha256")) is str
        and re.fullmatch(r"[0-9a-f]{64}", labels["artifact_sha256"])
        and type(labels.get("rows")) is list
        and 4 <= len(labels["rows"]) <= 64,
        "UV_FIT_AND_HOLDOUT_LABELS_REQUIRED",
    )
    for row in labels["rows"]:
        _require(
            type(row) is dict
            and type(row.get("native_index")) is int
            and type(row.get("vt_index")) is int,
            "UV_INDEPENDENT_LABEL_INDEX_INVALID",
        )
        _source_rows(row.get("source_receipts"))
    return {
        "pattern_lengths": deepcopy(lengths),
        "reference": reconstructed,
        "reference_import_sources": _source_rows(value["reference_import_sources"]),
        "uv_labels": deepcopy(labels),
    }


def complete_calibration(
    engine,
    *,
    pattern_lease_id,
    pattern_intent_id,
    reference_run_path,
    reference_spec,
    independent,
    runtime_manifest,
    measurement_config_templates,
    tolerance_mm,
    orthogonality_tolerance=1e-3,
):
    """Read original settled work and calculate candidates, without native calls.

    This is the engine-facing completion entry. Serialized prior candidates do
    not replace original journal, signature, predecessor and artifact checks.
    No installer or runtime registration is invoked by this function.
    """
    completed = read_completed_inputs(
        engine,
        pattern_lease_id=pattern_lease_id,
        pattern_intent_id=pattern_intent_id,
        reference_run_path=reference_run_path,
        reference_spec=reference_spec,
    )
    return complete_calibration_candidate(
        completed,
        independent,
        runtime_manifest=runtime_manifest,
        measurement_config_templates=measurement_config_templates,
        tolerance_mm=tolerance_mm,
        orthogonality_tolerance=orthogonality_tolerance,
    )


def _consumer_coordinate_candidate(export_points, reference_points, tolerance_mm):
    """Check supported exact hypotheses; never round a fitted arbitrary matrix.

    Current canonical_vertices supports mm/cm/m, orthonormal axes and no offset.
    The approved fixed axis-permutation experiment is bounded to 144 cases.
    All points, including all holdouts, must agree with exactly one hypothesis.
    """
    matches = []
    for unit, scale in (("mm", 1.0), ("cm", 10.0), ("m", 1000.0)):
        for axes in permutations(range(3)):
            for signs in product((-1, 1), repeat=3):
                matrix = [[signs[i] if j == axes[i] else 0 for j in range(3)] for i in range(3)]
                errors = [
                    math.dist([scale * signs[i] * p[axes[i]] for i in range(3)], q)
                    for p, q in zip(export_points, reference_points, strict=True)
                ]
                if max(errors) <= tolerance_mm:
                    matches.append(
                        {
                            "units": unit,
                            "axis_transform": matrix,
                            "residuals_mm": errors,
                            "meters_per_unit": scale / 1000.0,
                        }
                    )
    _require(len(matches) == 1, "CURRENT_COORDINATE_CONSUMER_UNSUPPORTED_OR_AMBIGUOUS")
    return matches[0]


def _joint_garment(raw_by_role):
    meshes = {role: raw_by_role[role]["mesh"] for role in ("garment", "avatar", "joint")}
    scopes = role_scope_candidates(meshes["garment"], meshes["avatar"], meshes["joint"])
    # Current joint observer needs one scope per one native target in this case.
    _require(
        all(sum(row["role"] == role for row in scopes) == 1 for role in ("garment", "avatar")),
        "SINGLE_REFERENCE_TARGET_HAS_MULTIPLE_OBJ_SCOPES",
    )
    garment_scope = next(row for row in scopes if row["role"] == "garment")
    joint = meshes["joint"]
    indices = [
        i
        for i, scope in enumerate(joint["face_scopes"])
        if scope["object"] == garment_scope["object"] and scope["groups"] == garment_scope["groups"]
    ]
    part = deepcopy(joint)
    for key in ("faces", "face_corners", "face_scopes"):
        part[key] = [deepcopy(joint[key][i]) for i in indices]

    def indexed_corners(mesh):
        # Preserve v/vt face-corner association, including UV seams. Winding is
        # allowed to rotate cyclically but not reverse. Duplicate triangles count.
        result = {}
        for face in mesh["face_corners"]:
            _require(
                len(face) == 3 and all(c[1] is not None for c in face),
                "REFERENCE_TRIANGLE_UV_CORNERS_REQUIRED",
            )
            corners = tuple(
                (tuple(mesh["vertices"][c[0]]), tuple(mesh["texture_coordinates"][c[1]]))
                for c in face
            )
            shift = min(range(3), key=lambda i: corners[i:] + corners[:i])
            key = corners[shift:] + corners[:shift]
            _require(key not in result, "REFERENCE_CORNER_TRIANGLE_MATCH_AMBIGUOUS")
            result[key] = face[shift:] + face[:shift]
        return result

    observed, original = indexed_corners(part), indexed_corners(meshes["garment"])
    _require(set(observed) == set(original), "GARMENT_AND_JOINT_UV_OR_WINDING_CHANGED")
    # Coordinate equality alone cannot establish v/vt seam identity. Preserve
    # the equivalence classes of original indices under a bijection instead.
    for component in (0, 1):
        forward, reverse = {}, {}
        for key in original:
            for a, b in zip(original[key], observed[key], strict=True):
                old, new = a[component], b[component]
                _require(
                    forward.setdefault(old, new) == new and reverse.setdefault(new, old) == old,
                    "GARMENT_AND_JOINT_CORNER_IDENTITY_CHANGED",
                )
    return part, scopes


def _uv_candidate(mesh, native_mm, labels, *, tolerance_mm):
    _require(
        labels.get("artifact_sha256") == mesh["artifact"]["sha256"],
        "UV_LABELS_BELONG_TO_ANOTHER_ARTIFACT",
    )
    rows = labels.get("rows")
    _require(type(rows) is list and 4 <= len(rows) <= 64, "UV_FIT_AND_HOLDOUT_LABELS_REQUIRED")
    indices, boundary = ordered_uv_boundary(mesh)
    pairs, seen_native, seen_vt, sources = [], set(), set(), []
    for row in rows:
        ni, vi = row["native_index"], row["vt_index"]
        _require(
            type(ni) is int
            and 0 <= ni < len(native_mm)
            and ni not in seen_native
            and type(vi) is int
            and vi in indices
            and vi not in seen_vt,
            "UV_INDEPENDENT_LABEL_INDEX_INVALID",
        )
        sources += _source_rows(row.get("source_receipts"))
        seen_native.add(ni)
        seen_vt.add(vi)
        pairs.append((mesh["texture_coordinates"][vi][:2], native_mm[ni]))
    candidates = enumerate_boundary_transforms(boundary, native_mm, tolerance_mm)
    matching = [
        candidate
        for candidate in candidates
        if all(math.dist(transform2(candidate.matrix, uv), mm) <= tolerance_mm for uv, mm in pairs)
    ]
    _require(len(matching) == 1, "INDEPENDENT_UV_LABELS_AMBIGUOUS_OR_INCONSISTENT")
    chosen = matching[0]  # Unique after evaluating every candidate, never first-fit.
    rule = uv_linear_rule_candidate(
        chosen.matrix,
        pairs,
        fit_indices=(0, 1, 2),
        holdout_indices=tuple(range(3, len(pairs))),
        tolerance_mm=tolerance_mm,
    )
    matrix = [list(row) for row in chosen.matrix]
    determinant = matrix[0][0] * matrix[1][1] - matrix[0][1] * matrix[1][0]
    _require(abs(determinant) > 1e-12, "UV_TRANSFORM_DEGENERATE")
    return {
        "matrix": matrix,
        "orientation": "preserved" if determinant > 0 else "mirrored",
        "rule": rule,
        "label_sources": sources,
        "labels": deepcopy(labels),
        "geometric_candidate_count": len(candidates),
        "independent_matches": len(matching),
        "source_boundary_vt_indices": indices,
        "maximum_boundary_residual_mm": chosen.maximum_boundary_residual_mm,
    }


def _measurement_configs(templates, raw_by_role, coordinate, runtime_fingerprint, evidence_id):
    """Build candidate configs, then run the real existing profile compiler.

    These returned mappings still need installer review. Reusing a template's
    approval_id does not approve changed settings. No public payload is promoted
    to a ReviewedExportBinding owned by a running session.
    """
    from marvd_mcp.adapters.export import compile_export_options
    from marvd_mcp.presets.export_profiles import ReviewedExportBinding, profile_from_mapping

    _require(
        type(templates) is dict and set(templates) == {"joint"},
        "CALIBRATION_COMPLETION_REQUIRES_JOINT_CONFIG",
    )
    config = deepcopy(templates["joint"])
    operation = raw_by_role["joint"]["authority"]["operation"]
    _require(
        operation["module"] == "export_api"
        and operation["function"] == "ExportOBJW"
        and len(operation["args"]) == 2,
        "ORIGINAL_JOINT_EXPORT_OPERATION_REQUIRED",
    )
    envelope = operation["args"][1]
    _require(
        envelope.get("$codec") == "native" and envelope.get("type") == "ImportExportOption",
        "ORIGINAL_JOINT_EXPORT_DTO_REQUIRED",
    )
    fields = deepcopy(envelope["fields"])
    required = {
        "bExportGarment": True,
        "bExportAvatar": True,
        "bThin": True,
        "bSingleObject": False,
        "bIncludeHiddenObject": True,
        "bIncludeInnerShape": False,
        "bUseInifinteSeams": False,
        "bUnifiedUVCoordinates": False,
        "bCreateUnifiedTexture": False,
    }
    _require(
        all(fields.get(key) is value for key, value in required.items()),
        "JOINT_MEASUREMENT_PROFILE_NOT_OBSERVED",
    )
    profile = config["profile"]
    _require(
        profile["format"] == "obj"
        and profile["required_level"] != "presence"
        and profile.get("quality") is None,
        "STRUCTURED_MEASUREMENT_PROFILE_TEMPLATE_REQUIRED",
    )
    profile["options"] = fields
    profile["coordinates"] = {
        "unit": coordinate["units"],
        "meters_per_unit": coordinate["meters_per_unit"],
        "scale": fields["scale"],
        "axes": ["X", "Y", "Z"],
        "native_axes": [fields["axis" + axis] for axis in "XYZ"],
        "invert": [fields["bInvert" + axis] for axis in "XYZ"],
        "evidence_id": evidence_id,
    }
    config["binding"]["runtime_fingerprint"] = runtime_fingerprint
    config["binding"]["coordinate_evidence_id"] = evidence_id
    binding_values = deepcopy(config["binding"])
    for key in ("inactive_fields", "unavailable_fields"):
        binding_values[key] = frozenset(binding_values.get(key, ()))
    compiled = compile_export_options(
        profile_from_mapping(profile),
        ReviewedExportBinding(**binding_values),
        runtime_fingerprint=runtime_fingerprint,
    )
    _require(compiled == [envelope], "CANDIDATE_PROFILE_DIFFERS_FROM_OBSERVED_EXPORT")
    return {"joint": config}


def _record_fields(feature, runtime, executable_sha256, signatures, calibration, evidence):
    """The actual InstalledBuildContract fields, NOT an InstalledBuildContract."""
    _require(
        type(executable_sha256) is str and re.fullmatch(r"[0-9a-f]{64}", executable_sha256),
        "EXACT_EXECUTABLE_SHA256_REQUIRED",
    )
    _require(
        all(
            type(runtime.get(key)) is str and runtime[key] and "*" not in runtime[key]
            for key in ("md_build", "python_abi")
        ),
        "EXACT_BUILD_AND_ABI_REQUIRED",
    )
    source = builds.source_contract()
    evidence_id = "candidate:" + feature + ":" + digest(evidence)
    return {
        "feature": feature,
        "executable_sha256": executable_sha256,
        "md_build": runtime["md_build"],
        "python_abi": runtime["python_abi"],
        "dispatcher_version": source["dispatcher_version"],
        "source_version": source["source_version"],
        "signatures": [
            [module, name, list(overloads)]
            for module, name, overloads in builds.signature_rows(signatures)
        ],
        "calibration_json": canonical_bytes(calibration).decode("utf-8"),
        "evidence_id": evidence_id,
        "legacy": False,
    }


def complete_calibration_candidate(
    completed_inputs,
    independent,
    *,
    runtime_manifest,
    measurement_config_templates,
    tolerance_mm,
    orthogonality_tolerance=1e-3,
):
    """Compute data for installation review; never install or claim qualification.

    completed_inputs is produced by read_completed_inputs(). independent contains
    pattern_lengths (edge-indexed UI readings), reference (the return from
    reference_landmarks_from_ui), reference_import_sources (actual import/UI
    locators), and uv_labels (joint-artifact vt/native indices with independent
    screenshot labels). Caller mappings are still untrusted candidate data.
    """
    from marvd_mcp.calibration_producer import _contour
    from marvd_mcp.contracts import runtime_fingerprint

    independent = independent_readings_from_mapping(independent, tolerance_mm=tolerance_mm)
    producer, raw = completed_inputs["producer"], completed_inputs["raw_by_role"]
    pattern = producer["pattern_evidence"]
    scope = producer["document_scope"]
    _require(
        producer["native_length_candidate"]["consistent_with_requested_native_input"] is True,
        "NATIVE_LENGTH_READBACK_INCONSISTENT",
    )
    _require(
        all(raw[role]["authority"]["scope"] == scope for role in ("garment", "avatar", "joint")),
        "REFERENCE_EXPORT_SCOPE_CHANGED",
    )
    native_lengths = pattern["raw_result"]["raw_segment_lengths"]
    readings = independent["pattern_lengths"]
    _require(
        type(readings) is list
        and len(readings) == len(native_lengths)
        and [row.get("segment_index") for row in readings] == list(range(len(native_lengths))),
        "INDEPENDENT_PATTERN_EDGE_ORDER_REQUIRED",
    )
    lengths_mm = [_reading_mm(row) for row in readings]
    _require(
        all(row["uncertainty_mm"] <= tolerance_mm / 2 for row in readings),
        "PATTERN_UI_RESOLUTION_INSUFFICIENT",
    )
    unit = unit_scale_candidate(
        native_lengths,
        lengths_mm,
        fit_indices=(0, 1),
        holdout_indices=tuple(range(2, len(native_lengths))),
        tolerance_mm=tolerance_mm,
    )
    # Current straight-pattern implementation supports native mm only. Test that
    # exact hypothesis against every observed edge; do not round the fitted scale.
    native_mm_errors = [abs(a - b) for a, b in zip(native_lengths, lengths_mm, strict=True)]
    _require(max(native_mm_errors) <= tolerance_mm, "CURRENT_NATIVE_MM_IMPLEMENTATION_UNSUPPORTED")
    contour = _contour(pattern)
    native_mm = contour["points_native"]
    # The unit feature also promises point coordinates, not only the length
    # getter. Check that exact mm hypothesis against the independent edges too.
    point_errors = [
        abs(math.dist(a, b) - length)
        for a, b, length in zip(native_mm, native_mm[1:] + native_mm[:1], lengths_mm, strict=True)
    ]
    _require(
        max(point_errors) <= tolerance_mm, "CURRENT_NATIVE_POINT_MM_IMPLEMENTATION_UNSUPPORTED"
    )
    reference = independent["reference"]
    reference_points = reference["points_mm"]
    import_sources = _source_rows(independent["reference_import_sources"])
    avatar_points = raw["avatar"]["mesh"]["vertices"]
    correspondence = reference_landmark_correspondence(
        avatar_points, reference_points, tolerance_mm=tolerance_mm
    )
    ordered = correspondence["export_points_in_reference_order"]
    coordinate_fit = coordinate_mapping_candidate(
        ordered,
        reference_points,
        fit_indices=(0, 1, 2, 3),
        holdout_indices=(4, 5, 6, 7),
        tolerance_mm=tolerance_mm,
        orthogonality_tolerance=orthogonality_tolerance,
    )
    coordinate = _consumer_coordinate_candidate(ordered, reference_points, tolerance_mm)
    source_rows = [
        *pattern["source_receipts"],
        *import_sources,
        *(
            source
            for role in ("garment", "avatar", "joint")
            for source in raw[role]["authority"]["source_receipts"]
        ),
    ]
    reference_sources = [
        *reference["frame_sources"],
        *(source for row in reference["distance_rows"] for source in row["source_receipts"]),
    ]
    length_sources = [source for row in readings for source in row["source_receipts"]]
    coordinate_evidence_id = "candidate:reference-coordinate:" + digest(
        {"numeric": coordinate, "source_receipts": source_rows + reference_sources}
    )
    joint_garment, role_scopes = _joint_garment(raw)
    uv = _uv_candidate(
        joint_garment, native_mm, independent["uv_labels"], tolerance_mm=tolerance_mm
    )
    fingerprint = runtime_fingerprint(runtime_manifest)
    _require(bool(fingerprint), "OBSERVED_RUNTIME_MANIFEST_REQUIRED")
    configs = _measurement_configs(
        measurement_config_templates, raw, coordinate, fingerprint, coordinate_evidence_id
    )
    profiles = {role: digest(config) for role, config in configs.items()}
    signatures = builds.runtime_signatures(
        runtime_manifest, [("pattern_api", name) for name in builds.PATTERN_SIGNATURES]
    )
    # The ordinary document scope identifies a running plugin session. The
    # signed disposable-host policy is where the launcher bound its PE image.
    process = producer["process_identity"]
    _require(
        process == pattern["host_policy"]["process_identity"]
        and process["pid"] == scope["instance"]["pid"]
        and process["executable_version"] == runtime_manifest.get("md_build"),
        "CALIBRATION_HOST_EXECUTABLE_CHANGED",
    )
    executable = process["executable_identity"]
    unit_calibration = {
        "unit": "mm",
        "meters_per_native_unit": 0.001,
        "scope": "pattern linear-vertex coordinates and outer edge length",
        "native_3d_basis_verified": False,
        "candidate_only": True,
        "numeric_fit": unit,
        "exact_mm_hypothesis_residuals": native_mm_errors,
        "point_coordinate_mm_hypothesis_residuals": point_errors,
        "validation_receipts": [*pattern["source_receipts"], *length_sources],
    }
    linear_rule = {
        key: deepcopy(uv["rule"][key])
        for key in ("uv_displacements", "native_displacements_mm", "tolerance_mm")
    }
    linear_rule.update(
        measurement_profiles=profiles, validation_receipts=[*source_rows, *uv["label_sources"]]
    )
    uv_calibration = {
        "orientation": uv["orientation"],
        "tolerance_mm": tolerance_mm,
        "validation_receipts": [*source_rows, *length_sources],
        "transform_validation_receipts": [*source_rows, *uv["label_sources"]],
        "linear_rule": linear_rule,
        "candidate_only": True,
    }
    evidence = {
        "source_case_sha256": producer["source_case_sha256"],
        "runtime_manifest_sha256": digest(runtime_manifest),
        "source_receipts": source_rows,
        "independent_readings_sha256": digest(independent),
        "measurement_profiles": profiles,
    }
    records = [
        _record_fields(feature, runtime_manifest, executable, signatures, calibration, evidence)
        for feature, calibration in (
            ("pattern_2d_linear", unit_calibration),
            ("uv_native_mapping", uv_calibration),
        )
    ]
    coordinate_source = {
        "route": "independent_meter_reference_3d",
        "basis": "right_handed_x_right_y_forward_z_up",
        "units": coordinate["units"],
        "axis_transform": coordinate["axis_transform"],
        "evidence_id": coordinate_evidence_id,
        "validation_receipts": source_rows + reference_sources,
        "physical_units_verified": False,
        "axis_basis_verified": False,
    }
    return {
        "state": "computed_calibration_candidate",
        "record_fields_candidates": records,
        "unit_candidate": unit,
        "coordinate_candidate": coordinate_fit,
        "supported_coordinate_candidate": coordinate,
        "uv_rule_candidate": uv,
        "coordinate_source_candidate": coordinate_source,
        "measurement_config_candidates": configs,
        "measurement_profiles": profiles,
        "role_scope_candidates": role_scopes,
        "source_evidence": evidence,
        "physical_calibration_verified": False,
        "registry_write_performed": False,
        "production_source_registration_performed": False,
        "atomic_capture_verified": False,
        "live_repair_authority": False,
    }


def attach_installed_uv_source(session, measurement, plan, context):
    """Attach existing exact-build calibration; never accept candidate JSON.

    Invoke inside an installed route after creating the current measurement
    source. This does not produce coordinate/selection/seam qualification and
    cannot make a missing factory route available. Exact records must already
    have been independently reviewed and deployed on both sides of the bundle.
    The route must call this after current target creation/binding; factory
    measurement construction occurs too early to attach a target-scoped source.
    """
    from marvd_mcp.host_uv_qualification import NativeContourUVQualificationSource
    from marvd_mcp.scene.snapshots import ObservedSnapshot

    context.require(session)
    _, scope = measurement.current_scope(context)
    runtime = session._runtime_snapshot
    signatures = builds.runtime_signatures(
        runtime, [("pattern_api", name) for name in builds.PATTERN_SIGNATURES]
    )
    identity = {
        "executable_sha256": scope["instance"]["executable_identity"],
        "md_build": runtime["md_build"],
        "python_abi": runtime["python_abi"],
        "source": builds.source_contract(),
        "signatures": signatures,
    }
    unit_record = builds.select_build_contract("pattern_2d_linear", **identity)
    uv_record = builds.select_build_contract("uv_native_mapping", **identity)
    _require(
        all(
            record["calibration"].get("candidate_only") is not True
            and not record["evidence_id"].startswith("candidate:")
            for record in (unit_record, uv_record)
        ),
        "CANDIDATE_IS_NOT_AN_INSTALLED_CALIBRATION",
    )
    unit = {key: identity[key] for key in ("executable_sha256", "md_build", "python_abi")}
    unit.update(
        {key: unit_record["calibration"][key] for key in ("unit", "meters_per_native_unit")}
    )
    unit.update(evidence_id=unit_record["evidence_id"], build_qualification=unit_record["binding"])
    builds.validate_unit_binding(unit, signatures=signatures)
    _require(
        uv_record["calibration"]["linear_rule"]["measurement_profiles"]
        == {role: digest(config) for role, config in measurement.configs.items()},
        "INSTALLED_CALIBRATION_MEASUREMENT_PROFILE_CHANGED",
    )
    observed = ObservedSnapshot(
        {
            "contract": "native_uv_build_calibration_v1",
            "runtime_fingerprint": scope["runtime_fingerprint"],
            "unit_binding": unit,
            "build_qualification": uv_record["binding"],
        },
        session,
    )
    return NativeContourUVQualificationSource(
        session, measurement, plan, calibration=observed
    ).install()

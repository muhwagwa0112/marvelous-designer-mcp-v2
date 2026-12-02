"""Pure, bounded garment quality observations. No native calls or assumed UV units.

Native/export adapters own provenance admission. This module checks the admitted
receipt scope, mesh lineage and finite values before deriving physical metrics.
Missing observations remain nullable, and computation budgets never imply clearance.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict


def _finite(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("FINITE_NUMBER_REQUIRED")
    return float(value)


def _vector(value, count):
    if not isinstance(value, (list, tuple)) or len(value) != count:
        raise ValueError("VECTOR_DIMENSION_INVALID")
    return tuple(_finite(x) for x in value)


def topology_digest(mesh):
    return hashlib.sha256(
        json.dumps(
            {"vertex_count": len(mesh["vertices"]), "faces": mesh["faces"]},
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    ).hexdigest()


def triangle_strain(rest2d, current3d, grainline):
    """F=Ds inv(Dm), material warp/weft stretch and orthogonal-axis shear."""
    if len(rest2d) != 3 or len(current3d) != 3:
        raise ValueError("TRIANGLE_REQUIRED")
    rest = [_vector(p, 2) for p in rest2d]
    current = [_vector(p, 3) for p in current3d]
    grain = _vector(grainline, 2)
    norm = math.hypot(*grain)
    if norm <= 1e-12:
        raise ValueError("GRAINLINE_UNAVAILABLE")
    warp, weft = (grain[0] / norm, grain[1] / norm), (-grain[1] / norm, grain[0] / norm)
    a, b = rest[1][0] - rest[0][0], rest[2][0] - rest[0][0]
    c, d = rest[1][1] - rest[0][1], rest[2][1] - rest[0][1]
    det = a * d - b * c
    scale = max(abs(a), abs(b), abs(c), abs(d), 1e-12)
    if not math.isfinite(det) or abs(det) <= scale * scale * 1e-12:
        raise ValueError("REST_TRIANGLE_SINGULAR")
    ds1 = tuple(current[1][i] - current[0][i] for i in range(3))
    ds2 = tuple(current[2][i] - current[0][i] for i in range(3))
    f0 = tuple((ds1[i] * d - ds2[i] * c) / det for i in range(3))
    f1 = tuple((-ds1[i] * b + ds2[i] * a) / det for i in range(3))
    u = tuple(f0[i] * warp[0] + f1[i] * warp[1] for i in range(3))
    v = tuple(f0[i] * weft[0] + f1[i] * weft[1] for i in range(3))
    nu, nv = math.sqrt(sum(x * x for x in u)), math.sqrt(sum(x * x for x in v))
    if nu <= 1e-12 or nv <= 1e-12:
        raise ValueError("DEFORMED_TRIANGLE_SINGULAR")
    cosine = sum(x * y for x, y in zip(u, v, strict=False)) / (nu * nv)
    result = {
        "warp_strain": nu - 1,
        "weft_strain": nv - 1,
        "shear_deg": 90 - math.degrees(math.acos(max(-1, min(1, cosine)))),
        "rest_area_mm2": abs(det) / 2,
    }
    if not all(math.isfinite(x) for x in result.values()):
        raise ValueError("DERIVED_NUMBER_NONFINITE")
    return result


def weighted_quantile(values, quantile):
    if not values:
        return None
    rows = sorted((_finite(value), _finite(weight)) for value, weight in values)
    if any(weight <= 0 for _, weight in rows) or not 0 <= quantile <= 1:
        raise ValueError("WEIGHTED_SAMPLE_INVALID")
    scale = max(weight for _, weight in rows)
    rows = [(value, weight / scale) for value, weight in rows]
    threshold, accumulated = math.fsum(weight for _, weight in rows) * quantile, 0.0
    for value, weight in rows:
        accumulated += weight
        if accumulated >= threshold:
            return value
    return rows[-1][0]


def validate_profile(profile):
    if profile is None:
        return {}
    if not isinstance(profile, dict) or set(profile) - {"id", "metrics", "not_applicable"}:
        raise ValueError("QUALITY_PROFILE_INVALID")
    rules = profile.get("metrics")
    if not isinstance(rules, dict) or not rules:
        raise ValueError("QUALITY_PROFILE_METRICS_REQUIRED")
    rules = {
        name: {key: value for key, value in rule.items() if value is not None}
        if isinstance(rule, dict)
        else rule
        for name, rule in rules.items()
    }
    for name, rule in rules.items():
        if (
            not isinstance(name, str)
            or not isinstance(rule, dict)
            or set(rule)
            - {
                "unit",
                "min",
                "max",
                "required",
                "minimum_coverage",
                "region",
                "sample_min",
                "sample_max",
                "measurement",
            }
        ):
            raise ValueError("QUALITY_METRIC_RULE_INVALID")
        if type(rule.get("required", True)) is not bool or not isinstance(rule.get("unit"), str):
            raise ValueError("QUALITY_METRIC_RULE_INVALID")
        if rule.get("region") is not None and (
            type(rule["region"]) is not str or not rule["region"]
        ):
            raise ValueError("QUALITY_METRIC_REGION_INVALID")
        if "measurement" in rule:
            from .garment_fit import validate_measurement

            validate_measurement(rule["measurement"])
            if not name.startswith("fit.") or rule["unit"] != "mm":
                raise ValueError("FIT_METRIC_NAME_AND_MM_UNIT_REQUIRED")
            if "sample_min" in rule or "sample_max" in rule:
                raise ValueError("FIT_SAMPLE_THRESHOLDS_FORBIDDEN")
        if "min" not in rule and "max" not in rule:
            raise ValueError("QUALITY_THRESHOLD_REQUIRED")
        for key in ("min", "max", "minimum_coverage", "sample_min", "sample_max"):
            if key in rule:
                _finite(rule[key])
        if rule.get("min", -math.inf) > rule.get("max", math.inf):
            raise ValueError("QUALITY_THRESHOLD_INTERVAL_INVALID")
        if rule.get("sample_min", -math.inf) > rule.get("sample_max", math.inf):
            raise ValueError("QUALITY_SAMPLE_THRESHOLD_INTERVAL_INVALID")
        if not 0 <= rule.get("minimum_coverage", 1) <= 1:
            raise ValueError("QUALITY_COVERAGE_INVALID")
    return rules


def require_joint_serialized_geometry(observation):
    """Check a producer-admitted joint partition, never authenticate caller JSON.

    Production callers must first use measurement.admits on the original
    acquisition. These checks preserve its file/sample/selection lineage during
    pure evaluation; they do not establish native atomicity or live authority.
    """
    from .garment_sample_identity import require_same_artifact_sample
    from .shared.codec import digest

    samples = observation["sample_identities"]
    require_same_artifact_sample(samples["garment"], samples["avatar"])
    sample = samples["garment"]
    artifact = sample["artifact"]
    if (
        sample["target_binding"].get("target_kind") != "joint"
        or sample["target_binding"].get("scope") != "signed_export_options"
        or observation.get("measurement_profiles") != {"joint": sample["export_profile_sha256"]}
        or observation["artifacts"]["garment"] != artifact
        or observation["artifacts"]["avatar"] != artifact
    ):
        raise ValueError("JOINT_ARTIFACT_BINDING_MISMATCH")
    proof = observation.get("joint_role_partition") or {}
    selection = observation.get("native_selection")
    if (
        type(selection) is not dict
        or set(selection) != {"garment", "avatar"}
        or proof.get("route") != "installed_obj_role_scopes_v1"
        or proof.get("artifact_sha256") != artifact["sha256"]
        or proof.get("sample_id") != sample["sample_id"]
        or not proof.get("source_receipts")
        or proof.get("selection_binding_sha256") != digest(selection)
    ):
        raise ValueError("JOINT_ROLE_PARTITION_UNQUALIFIED")
    role_faces = proof.get("source_face_indices_by_role") or {}
    garment_faces, avatar_faces = role_faces.get("garment"), role_faces.get("avatar")
    count = proof.get("source_face_count")
    if (
        type(count) is not int
        or count <= 0
        or set(role_faces) != {"garment", "avatar"}
        or type(garment_faces) is not list
        or type(avatar_faces) is not list
        or not garment_faces
        or not avatar_faces
        or any(type(i) is not int or not 0 <= i < count for i in garment_faces + avatar_faces)
        or len(garment_faces) + len(avatar_faces) != count
        or len(set(garment_faces + avatar_faces)) != count
    ):
        raise ValueError("JOINT_ROLE_FACE_PARTITION_INCOMPLETE")
    for role, meshes in (
        ("garment", observation["garments"]),
        ("avatar", {observation["avatar"]["target_id"]: observation["avatar"]}),
    ):
        selected = selection[role]
        if (
            selected.get("mapping_route") != "qualified_native_obj_scopes"
            or selected.get("coverage") != "entire_export_faces"
            or not selected.get("selection_validation_receipts")
            or not selected.get("unwelded_validation_receipts")
            or {target["target_id"] for target in selected["targets"] if target["selected"]}
            != set(meshes)
        ):
            raise ValueError("JOINT_ROLE_PARTITION_UNQUALIFIED")
        allowed, seen = set(role_faces[role]), set()
        for target_id, mesh in meshes.items():
            indices = mesh.get("source_face_indices")
            if (
                mesh.get("source_artifact") != artifact
                or mesh.get("target_id") != target_id
                or type(indices) is not list
                or len(indices) != len(mesh["faces"])
                or any(type(i) is not int or i not in allowed for i in indices)
                or len(set(indices)) != len(indices)
                or seen.intersection(indices)
            ):
                raise ValueError("JOINT_ROLE_MESH_BINDING_MISMATCH")
            seen.update(indices)
    return artifact


def _artifact_provenance(observation):
    """Validate serialized garment geometry scope, without asserting native time."""
    from .garment_sample_identity import validate_artifact_sample

    if observation.get("observation_contract") != "garment_artifact_observation_v2":
        return False
    try:
        sample = validate_artifact_sample(observation["sample_identities"]["garment"])
        target_kind = sample["target_binding"].get("target_kind")
        if target_kind == "joint":
            require_joint_serialized_geometry(observation)
        elif target_kind != "garment":
            return False
        return (
            observation.get("claim_scope") == "serialized_artifact_geometry"
            and observation.get("live_repair_authority") is False
            and observation.get("native_atomic_capture_verified") is False
            and sample["document_instance"] == observation["document_instance"]
            and sample["document_instance"]["document_id"] == observation.get("document_id")
            and sample["artifact"] == observation["artifacts"]["garment"]
            and sample["export_profile_sha256"] == observation["measurement_profiles"][target_kind]
            and bool(observation.get("garments"))
            and all(
                mesh.get("source_artifact") == sample["artifact"]
                for mesh in observation["garments"].values()
            )
        )
    except (ValueError, TypeError, KeyError):
        return False


def _metric(
    name,
    value,
    unit,
    observation,
    rule=None,
    *,
    sample_count=0,
    coverage=0,
    method="unavailable",
    reason=None,
    availability=None,
    region=None,
):
    rule = rule or {}
    available = value is not None and type(value) in (int, float) and math.isfinite(value)
    availability = availability or (
        "observed" if available else "invalid" if value is not None else "unavailable"
    )
    if not available:
        value = None
    valid = (
        available
        and sample_count > 0
        and coverage >= rule.get("minimum_coverage", 1)
        and bool(observation.get("source_receipts"))
        and (
            _artifact_provenance(observation)
            if observation.get("observation_contract") == "garment_artifact_observation_v2"
            else type(observation.get("document_epoch")) is int
            and type(observation.get("mesh_epoch")) is int
        )
        and observation.get("identity_verified") is True
        and (rule.get("region") is None or rule["region"] == region)
    )
    verdict = "unknown"
    if valid and rule and rule.get("unit") == unit:
        verdict = (
            "pass" if rule.get("min", -math.inf) <= value <= rule.get("max", math.inf) else "fail"
        )
    elif available and not reason:
        reason = (
            "QUALITY_THRESHOLD_REQUIRED"
            if not rule
            else "METRIC_UNIT_MISMATCH"
            if rule.get("unit") != unit
            else "METRIC_REGION_UNOBSERVED"
            if rule.get("region") is not None and rule["region"] != region
            else "OBSERVATION_PROVENANCE_OR_COVERAGE_MISSING"
        )
    return {
        "name": name,
        "value": value,
        "unit": unit,
        "availability": availability,
        "sample_count": sample_count,
        "coverage": coverage,
        "method": method,
        "source_receipts": observation.get("source_receipts", []),
        "document_epoch": observation.get("document_epoch"),
        "mesh_epoch": observation.get("mesh_epoch"),
        "region": region,
        "threshold": rule or None,
        "verdict": verdict,
        "reason_code": reason,
        "claim_scope": observation.get("claim_scope", "legacy_epoch_bound_observation"),
        "live_repair_authority": observation.get("live_repair_authority") is True,
    }


def acquire_rest_correspondence(observation):
    """Admit only route-qualified, epoch-bound rest coordinates; never infer from UV."""
    rest = observation.get("rest_correspondence")
    if not isinstance(rest, dict):
        return None, "REST_CORRESPONDENCE_UNAVAILABLE"
    routes = {"native_face_corner", "verified_planar_capture", "qualified_unpacked_uv"}
    if (
        rest.get("route") not in routes
        or not rest.get("validation_receipts")
        or not rest.get("build_key")
        or rest.get("build_key") != observation.get("build_key")
        or rest.get("source_semantics_verified") is not True
    ):
        return None, "REST_ROUTE_UNQUALIFIED"
    artifact_scope = observation.get("observation_contract") == "garment_artifact_observation_v2"
    if artifact_scope and (
        not _artifact_provenance(observation)
        or rest.get("observation_contract") != "garment_artifact_rest_v2"
        or rest.get("sample_id") != observation["sample_identities"]["garment"]["sample_id"]
        or rest.get("document_instance") != observation.get("document_instance")
        or rest.get("claim_scope") != "serialized_artifact_geometry"
    ):
        return None, "REST_ACQUISITION_BINDING_REQUIRED"
    for key in (
        ("document_id",) if artifact_scope else ("document_epoch", "mesh_epoch", "document_id")
    ):
        if rest.get(key) is None or rest[key] != observation.get(key):
            return None, "REST_CORRESPONDENCE_STALE"
    panels = rest.get("panels")
    garments = observation.get("garments", {})
    if not isinstance(panels, dict) or set(panels) != set(garments):
        return None, "REST_PANEL_CORRESPONDENCE_INVALID"
    if (
        rest["route"] == "verified_planar_capture"
        and rest.get("vertex_order_retention_verified") is not True
    ):
        return None, "VERTEX_ORDER_RETENTION_UNVERIFIED"
    if rest["route"] == "qualified_unpacked_uv" and not rest.get("transform_validation_receipts"):
        return None, "UV_REST_TRANSFORM_UNVERIFIED"
    if rest.get("claim_scope") == "serialized_artifact_geometry" and (
        not rest.get("source_artifact_sha256")
        or rest.get("source_artifact_sha256")
        != observation.get("artifacts", {}).get("garment", {}).get("sha256")
    ):
        return None, "REST_SOURCE_ARTIFACT_CHANGED"
    for name, mesh in garments.items():
        bound = panels[name]
        if not isinstance(bound, dict):
            return None, "REST_PANEL_CORRESPONDENCE_INVALID"
        if bound.get("topology_sha256") != topology_digest(mesh):
            return None, "REST_TOPOLOGY_CHANGED"
        if rest.get("claim_scope") == "serialized_artifact_geometry" and (
            bound.get("source_artifact_sha256") != rest["source_artifact_sha256"]
            or mesh.get("source_artifact", {}).get("sha256") != rest["source_artifact_sha256"]
        ):
            return None, "REST_SOURCE_ARTIFACT_CHANGED"
        corners = bound.get("face_rest2d")
        if not isinstance(corners, list) or len(corners) != len(mesh["faces"]):
            return None, "REST_FACE_CORNER_COUNT_MISMATCH"
    return rest, None


def _region_faces(observation, region):
    """Only source-observed semantic regions can narrow a required metric."""
    binding = observation.get("region_correspondence")
    if (
        type(binding) is not dict
        or binding.get("route") != "semantic_face_regions_v1"
        or binding.get("source_semantics_verified") is not True
        or not binding.get("validation_receipts")
    ):
        raise ValueError("METRIC_REGION_UNOBSERVED")
    for key in ("document_id", "document_epoch", "mesh_epoch", "build_key"):
        if observation.get(key) is None or binding.get(key) != observation[key]:
            raise ValueError("METRIC_REGION_CORRESPONDENCE_STALE")
    regions = binding.get("regions")
    if type(regions) is not dict:
        raise ValueError("METRIC_REGION_UNOBSERVED")
    entry = regions.get(region)
    if type(entry) is not dict or not entry or len(entry) > len(observation["garments"]):
        raise ValueError("METRIC_REGION_UNOBSERVED")
    selected = {}
    for panel, row in entry.items():
        mesh = observation["garments"].get(panel)
        if (
            type(mesh) is not dict
            or type(row) is not dict
            or row.get("topology_sha256") != topology_digest(mesh)
        ):
            raise ValueError("METRIC_REGION_PANEL_TOPOLOGY_CHANGED")
        indices = row.get("face_indices")
        if (
            type(indices) is not list
            or not indices
            or len(indices) > len(mesh["faces"])
            or any(type(i) is not int or not 0 <= i < len(mesh["faces"]) for i in indices)
            or len(set(indices)) != len(indices)
        ):
            raise ValueError("METRIC_REGION_FACE_MAPPING_INVALID")
        selected[panel] = set(indices)
    return selected


def evaluate(observation, profile=None):
    """Evaluate only explicit required thresholds with complete admitted observations."""
    rules = validate_profile(profile)
    if not isinstance(observation, dict):
        raise ValueError("QUALITY_OBSERVATION_INVALID")
    garments = observation.get("garments")
    errors, metrics, details = [], [], {}
    if not isinstance(garments, dict) or not garments:
        errors.append("GARMENT_TARGET_MISSING")
        garments = {}
    expected = observation.get("expected_panels", list(garments))
    if not set(expected) <= set(garments):
        errors.append("EXPECTED_PANEL_MISSING")
    avatar = observation.get("avatar")
    if observation.get("avatar_required", True) and not avatar:
        errors.append("AVATAR_TARGET_MISSING")
    rest, rest_reason = acquire_rest_correspondence({**observation, "garments": garments})
    samples = defaultdict(list)
    valid_faces, total_faces = 0, sum(len(mesh.get("faces", [])) for mesh in garments.values())
    if total_faces > 250000:
        rest, rest_reason = None, "QUALITY_GEOMETRY_BUDGET_EXCEEDED"
    if rest:
        for name, mesh in garments.items():
            for index, face in enumerate(mesh["faces"]):
                try:
                    if len(face) != 3 or any(
                        type(v) is not int or not 0 <= v < len(mesh["vertices"]) for v in face
                    ):
                        raise ValueError("TRIANGLE_INDEX_INVALID")
                    grain = mesh.get("grainline")
                    result = triangle_strain(
                        rest["panels"][name]["face_rest2d"][index],
                        [mesh["vertices"][v] for v in face],
                        grain,
                    )
                    valid_faces += 1
                    details.setdefault("strain_faces", {}).setdefault(name, []).append(
                        {"face": index, **result}
                    )
                    for key in ("warp_strain", "weft_strain", "shear_deg"):
                        samples[key].append((result[key], result["rest_area_mm2"]))
                except (ValueError, TypeError, IndexError, KeyError) as error:
                    details.setdefault("invalid_strain_faces", []).append(
                        {"panel": name, "face": index, "reason_code": str(error)}
                    )
    coverage = valid_faces / total_faces if total_faces else 0
    region_samples = {}

    def strain_samples(key, rule):
        region = rule.get("region") if rule else None
        if region is None:
            return samples[key], valid_faces, coverage, rest_reason, None
        if region not in region_samples:
            try:
                selected = _region_faces(observation, region)
                rows = [
                    face
                    for panel, faces in selected.items()
                    for face in details.get("strain_faces", {}).get(panel, [])
                    if face["face"] in faces
                ]
                total = sum(len(faces) for faces in selected.values())
                region_samples[region] = (rows, total, rest_reason)
            except (ValueError, TypeError, KeyError, AttributeError) as error:
                region_samples[region] = ([], 0, str(error) or "METRIC_REGION_UNOBSERVED")
        rows, total, reason = region_samples[region]
        return (
            [(row[key], row["rest_area_mm2"]) for row in rows],
            len(rows),
            len(rows) / total if total else 0,
            reason,
            region,
        )

    for key, unit in (("warp_strain", "ratio"), ("weft_strain", "ratio"), ("shear_deg", "deg")):
        for quantile in (0.5, 0.95):
            name = key + ("_p50" if quantile == 0.5 else "_p95")
            selected, count, covered, reason, region = strain_samples(key, rules.get(name))
            metrics.append(
                _metric(
                    name,
                    weighted_quantile(selected, quantile),
                    unit,
                    observation,
                    rules.get(name),
                    sample_count=count,
                    coverage=covered,
                    method="rest_area_weighted_deformation_gradient",
                    reason=reason,
                    region=region,
                )
            )
        name = key + "_exceedance_area_pct"
        rule = rules.get(name, {})
        selected, count, covered, reason, region = strain_samples(key, rule)
        value = None
        if selected and ("sample_min" in rule or "sample_max" in rule):
            weight_scale = max(weight for _, weight in selected)
            total = math.fsum(weight / weight_scale for _, weight in selected)
            exceeded = math.fsum(
                weight / weight_scale
                for sample, weight in selected
                if sample < rule.get("sample_min", -math.inf)
                or sample > rule.get("sample_max", math.inf)
            )
            value = 100 * exceeded / total
        if rule:
            metrics.append(
                _metric(
                    name,
                    value,
                    "%",
                    observation,
                    rule,
                    sample_count=count,
                    coverage=covered,
                    method="rest_area_weighted_threshold_exceedance",
                    reason=reason
                    if reason
                    else "SAMPLE_THRESHOLD_REQUIRED"
                    if value is None
                    else None,
                    region=region,
                )
            )
    if garments and avatar:
        from .geometry.surface_clearance import measure_surface_clearance

        rule = rules.get("thin_surface_collision")
        region = rule.get("region") if rule else None
        try:
            if observation.get("observation_contract") == "garment_artifact_observation_v2":
                if observation.get("derived_avatar_reference"):
                    from .generated_output_quality import require_derived_avatar_reference

                    require_derived_avatar_reference(observation)
                else:
                    require_joint_serialized_geometry(observation)
            focused = _region_faces(observation, region) if region is not None else None
            clearance = measure_surface_clearance(garments, avatar, focused_faces=focused)
            count = sum(map(len, focused.values())) if focused is not None else total_faces
        except (ValueError, TypeError, KeyError, AttributeError) as error:
            clearance = {"clear": None, "reason_code": str(error), "scope": "unobserved_region"}
            count = 0
        details["thin_surface_clearance"] = clearance
        value = None if clearance["clear"] is None else (0.0 if clearance["clear"] else 1.0)
        metrics.append(
            _metric(
                "thin_surface_collision",
                value,
                "boolean",
                observation,
                rule,
                sample_count=count,
                coverage=1 if value is not None else 0,
                method="bvh_triangle_intersection_closed_avatar_containment",
                reason=clearance.get("reason_code"),
                region=region,
            )
        )
    if garments:
        from .geometry.surface_clearance import measure_partition_self_collision

        rule = rules.get("self_collision")
        region = rule.get("region") if rule else None
        try:
            focused = _region_faces(observation, region) if region is not None else None
            report = measure_partition_self_collision(garments, focused_faces=focused)
            count = sum(map(len, focused.values())) if focused is not None else total_faces
        except (ValueError, TypeError, KeyError, AttributeError) as error:
            report = {"clear": None, "reason_code": str(error), "scope": "unobserved_region"}
            count = 0
        details["self_collision"] = report
        value = None if report["clear"] is None else (0.0 if report["clear"] else 1.0)
        metrics.append(
            _metric(
                "self_collision",
                value,
                "boolean",
                observation,
                rule,
                sample_count=count,
                coverage=1 if value is not None else 0,
                method="bvh_nonadjacent_triangle_intersection",
                reason=report.get("reason_code") if value is None else None,
                region=region,
            )
        )
    seam_reports = {}
    for name, field in (("seam_gap_max_mm", "max_mm"), ("seam_gap_rms_mm", "rms_mm")):
        if name not in rules:
            continue
        from .garment_seam_quality import measure_seam_gaps

        region = rules[name].get("region")
        if region not in seam_reports:
            seam_reports[region] = measure_seam_gaps(observation, region=region)
        report = seam_reports[region]
        details.setdefault("seam_gaps", {})[region or "all"] = report
        metrics.append(
            _metric(
                name,
                report[field],
                "mm",
                observation,
                rules[name],
                sample_count=report["sample_count"],
                coverage=report["coverage"],
                method="semantic_partner_piecewise_linear_rest_arc_distance",
                reason=report["reason_code"],
                region=region,
            )
        )
    for name, rule in rules.items():
        if "measurement" in rule:
            from .garment_fit import measure_surface_dimension

            report = measure_surface_dimension(
                observation, rule["measurement"], region=rule.get("region")
            )
            details.setdefault("surface_dimensions", {})[name] = report
            metrics.append(
                _metric(
                    name,
                    report["value"],
                    "mm",
                    observation,
                    rule,
                    sample_count=report["sample_count"],
                    coverage=report["coverage"],
                    method=report["method"],
                    reason=report["reason_code"],
                    region=rule.get("region"),
                )
            )
        if name not in {metric["name"] for metric in metrics}:
            metrics.append(
                _metric(
                    name,
                    None,
                    rule["unit"],
                    observation,
                    rule,
                    reason="METRIC_OBSERVATION_UNAVAILABLE",
                )
            )
    required = [
        metric
        for metric in metrics
        if metric["name"] in rules and rules[metric["name"]].get("required", True)
    ]
    state = (
        "fail"
        if errors or any(metric["verdict"] == "fail" for metric in required)
        else (
            "pass"
            if required and all(metric["verdict"] == "pass" for metric in required)
            else "unknown"
        )
    )
    return {
        "schema_version": 1,
        "quality_state": state,
        "metrics": metrics,
        "errors": errors,
        "observations": details,
        "quality_profile": profile,
        "claim_scope": observation.get("claim_scope", "legacy_epoch_bound_observation"),
        "live_repair_authority": observation.get("live_repair_authority") is True,
        "reason_code": None if state == "pass" else "QUALITY_REQUIREMENTS_UNSATISFIED",
    }


def observe_obj(path, *, coordinate_provenance, face_roles):
    """Use the existing bounded OBJ reader; role admission needs exact exported face IDs."""
    from .artifacts.mesh_observation import read_obj_geometry

    geometry = read_obj_geometry(path)
    vertices = canonical_vertices(geometry["vertices"], coordinate_provenance)
    if not isinstance(face_roles, dict) or set(face_roles) != {
        str(i) for i in range(len(geometry["faces"]))
    }:
        raise ValueError("EXPLICIT_FACE_ROLE_BINDING_REQUIRED")
    groups = defaultdict(list)
    for index, face in enumerate(geometry["faces"]):
        role = face_roles[str(index)]
        if not isinstance(role, dict) or set(role) != {"role", "target_id"}:
            raise ValueError("FACE_ROLE_INVALID")
        if role["role"] not in {"garment", "avatar", "trim", "layer"}:
            raise ValueError("FACE_ROLE_INVALID")
        groups[(role["role"], role["target_id"])].append(face)
    return {"geometry": geometry, "vertices": vertices, "groups": dict(groups)}


def canonical_vertices(vertices, provenance):
    if not isinstance(provenance, dict) or provenance.get("units") not in {"mm", "cm", "m"}:
        raise ValueError("MESH_UNITS_UNAVAILABLE")
    matrix = provenance.get("axis_transform")
    if not isinstance(matrix, list) or len(matrix) != 3:
        raise ValueError("AXIS_TRANSFORM_REQUIRED")
    matrix = [_vector(row, 3) for row in matrix]
    for i in range(3):
        for j in range(3):
            dot = sum(matrix[i][k] * matrix[j][k] for k in range(3))
            if abs(dot - (1 if i == j else 0)) > 1e-9:
                raise ValueError("AXIS_TRANSFORM_NOT_ORTHONORMAL")
    scale = {"mm": 1, "cm": 10, "m": 1000}[provenance["units"]]
    result = []
    for vertex in vertices:
        point = _vector(vertex, 3)
        result.append([_finite(sum(row[k] * point[k] for k in range(3)) * scale) for row in matrix])
    return result


def section_contours(vertices, faces, *, axis, coordinate_mm, max_faces=250000):
    """Triangle/plane closed connected contours; never join limbs with a convex hull."""
    if type(axis) is not int or axis not in (0, 1, 2) or len(faces) > max_faces:
        raise ValueError("SECTION_AXIS_OR_BUDGET_INVALID")
    coordinate_mm = _finite(coordinate_mm)
    points = [_vector(v, 3) for v in vertices]
    adjacency, positions, segments = defaultdict(set), {}, {}
    for face in faces:
        if (
            len(face) != 3
            or any(type(i) is not int or not 0 <= i < len(points) for i in face)
            or len(set(face)) != 3
        ):
            raise ValueError("TRIANGLE_INDEX_INVALID")
        triangle = [points[i] for i in face]
        signed = [p[axis] - coordinate_mm for p in triangle]
        if all(d == 0 for d in signed):
            raise ValueError("SECTION_COPLANAR_FACE_UNRESOLVED")
        hits = {}
        for i, a in enumerate(triangle):
            j = (i + 1) % 3
            b, da, db = triangle[j], signed[i], signed[j]
            if da == 0:
                hits[a] = a
            if da < 0 < db or db < 0 < da:
                # Evaluate a shared geometric edge in a canonical direction.
                # Coordinate rounding would silently weld an actual small gap.
                if b < a:
                    a, b, da, db = b, a, db, da
                t = da / (da - db)
                p = tuple(
                    coordinate_mm if k == axis else a[k] + t * (b[k] - a[k]) for k in range(3)
                )
                hits[p] = p
        if len(hits) == 1:
            continue  # A plane tangent at one vertex has zero section length.
        if len(hits) not in (0, 2):
            raise ValueError("SECTION_TOPOLOGY_UNRESOLVED")
        if len(hits) == 2:
            a, b = hits
            if a != b:
                segment = tuple(sorted((a, b)))
                on_plane_edge = tuple(sorted(face[i] for i, d in enumerate(signed) if d == 0))
                # Two adjacent faces may share an edge in the section plane.
                # Coincident surfaces with separate topology are ambiguous.
                if segment in segments and (
                    len(on_plane_edge) != 2 or segments[segment] != on_plane_edge
                ):
                    raise ValueError("SECTION_COINCIDENT_SURFACES_UNRESOLVED")
                segments[segment] = on_plane_edge
                positions.update(hits)
                adjacency[a].add(b)
                adjacency[b].add(a)
    if not adjacency or any(len(neighbors) != 2 for neighbors in adjacency.values()):
        raise ValueError("SECTION_NOT_CLOSED_OR_NONMANIFOLD")
    unseen, contours = set(adjacency), []
    while unseen:
        first = min(unseen)
        ordered, previous, current = [], None, first
        while True:
            if current not in unseen:
                if current != first:
                    raise ValueError("SECTION_BRANCH_UNRESOLVED")
                break
            unseen.remove(current)
            ordered.append(current)
            following = sorted(adjacency[current] - ({previous} if previous else set()))[0]
            previous, current = current, following
        rows = [positions[k] for k in ordered]
        length = sum(math.dist(a, b) for a, b in zip(rows, rows[1:] + rows[:1], strict=False))
        contours.append(
            {
                "points_mm": rows,
                "circumference_mm": length,
                "centroid_mm": [sum(p[k] for p in rows) / len(rows) for k in range(3)],
            }
        )
    return sorted(contours, key=lambda item: item["centroid_mm"])


def evaluate_avatar_measurements(mesh, request):
    """Explicit target/units/landmarks or declared template fractions; no avatar defaults."""
    target = request.get("avatar_ref")
    if not target or mesh.get("target_id") != target:
        raise ValueError("AVATAR_TARGET_IDENTITY_MISMATCH")
    vertices = canonical_vertices(mesh["vertices"], request.get("coordinate_provenance"))
    if not vertices or not mesh.get("faces"):
        raise ValueError("AVATAR_MESH_EMPTY")
    low, high = min(v[2] for v in vertices), max(v[2] for v in vertices)
    height = high - low
    if height <= 0:
        raise ValueError("AVATAR_HEIGHT_INVALID")
    requested = request.get("measurements", {})
    if not isinstance(requested, dict) or not requested:
        raise ValueError("MEASUREMENT_CONSTRAINTS_REQUIRED")
    output = {}
    landmarks = request.get("landmarks_mm", {})
    for name, rule in requested.items():
        row = {
            "measurement_id": name,
            "value": None,
            "unit": "mm",
            "availability": "unavailable",
            "coverage": 0,
            "confidence": None,
            "method": rule.get("kind"),
            "avatar_ref": target,
            "source_receipts": request.get("source_receipts", []),
            "reason_code": None,
        }
        try:
            kind = rule.get("kind")
            if kind == "height":
                value = height
            elif kind == "distance":
                a, b = (landmarks[key] for key in rule["landmarks"])
                value = math.dist(_vector(a, 3), _vector(b, 3))
            elif kind == "section":
                if "fraction_of_height" in rule:
                    fraction = _finite(rule["fraction_of_height"])
                    if not 0 < fraction < 1 or not request.get("template_id"):
                        raise ValueError("DECLARED_TEMPLATE_FRACTION_REQUIRED")
                    axis, coordinate = 2, low + fraction * height
                    row["method"] = "declared_template_fraction_triangle_section"
                else:
                    axis = rule["axis"]
                    coordinate = (
                        landmarks[rule["landmark"]][axis]
                        if "landmark" in rule
                        else rule["coordinate_mm"]
                    )
                    row["method"] = "landmark_triangle_section"
                contours = section_contours(
                    vertices, mesh["faces"], axis=axis, coordinate_mm=coordinate
                )
                selector = rule.get("contour_index")
                if len(contours) != 1 and selector is None:
                    raise ValueError("SECTION_COMPONENT_SELECTOR_REQUIRED")
                selector = 0 if selector is None else selector
                if type(selector) is not int or not 0 <= selector < len(contours):
                    raise ValueError("SECTION_COMPONENT_SELECTOR_INVALID")
                value = contours[selector]["circumference_mm"]
                row.update(
                    contour_count=len(contours),
                    selected_contour=selector,
                    section=contours[selector],
                )
            else:
                raise ValueError("MEASUREMENT_METHOD_UNAVAILABLE")
            value = _finite(value)
            if value <= 0:
                raise ValueError("MEASUREMENT_NONPOSITIVE")
            row.update(
                value=value, availability="observed", coverage=1, confidence=rule.get("confidence")
            )
        except (ValueError, KeyError, TypeError, IndexError) as error:
            row["reason_code"] = str(error)
        output[name] = row
    return {
        "schema_version": 1,
        "avatar_ref": target,
        "coordinate_provenance": request["coordinate_provenance"],
        "landmarks_mm": landmarks,
        "measurements": output,
        "missing_measurements": [
            name for name, row in output.items() if row["availability"] != "observed"
        ],
    }

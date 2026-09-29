"""Build F06 inputs from sealed policy and current immutable driver receipts."""

import hashlib
import json
from pathlib import Path
from uuid import uuid4

from marvd_mcp.shared.command_v4 import parse_strict_json


def generate_image_pattern_fixture(output_root):
    """Pre-seal preparation export; store result under declaration.image_pattern."""
    if __package__:
        from .native_surface_image_fixture import generate_image_pattern_fixture as generate
    else:
        from native_surface_image_fixture import generate_image_pattern_fixture as generate
    return generate(output_root)


def _read(path):
    return dict(parse_strict_json(Path(path).read_bytes()))


def _ref(path, expected=None):
    path = Path(path).resolve(strict=True)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if expected is not None and expected != digest:
        raise ValueError("SURFACE_INPUT_ASSET_CHANGED:" + str(path))
    return {"path": str(path), "sha256": digest}


def inputs_from_native_run(repo, sealed_root, driver_run_root, runtime_manifest_path):
    """Return a ready CLI-input dict plus report_paths and unresolved_scenarios.

    No MD, discovery, mutation, installation, new policy or asset fabrication occurs.
    Missing scenario assets remain unresolved; missing core identity is an error.
    """
    if __package__:
        from .native_driver_support import latest_attempt
    else:
        from native_driver_support import latest_attempt
    sealed, driver = Path(sealed_root).resolve(), Path(driver_run_root).resolve()
    run_id = driver.name
    stage_refs = {}

    def stage(name):
        path = latest_attempt(driver, run_id, name)
        stage_refs[name] = _ref(path)
        return _read(path)

    installed, launched, fixture = stage("install"), stage("launch"), stage("fixture")
    if fixture.get("status") != "completed" or launched.get("status") != "owned":
        raise ValueError("SURFACE_COMPLETED_FIXTURE_AND_OWNED_LAUNCH_REQUIRED")
    runtime_path = Path(runtime_manifest_path).resolve(strict=True)
    runtime = _read(runtime_path)
    if launched.get("candidate_id") != runtime["candidate_id"]:
        raise ValueError("SURFACE_LAUNCH_CANDIDATE_MISMATCH")
    authority = Path(installed["authority_root"]).resolve(strict=True)
    policy_path = authority / "installation_policy.json"
    policy = _read(policy_path)
    fixture_ref = fixture["request"]["payload"]["fixture_ref"]
    from marvd_mcp.workorder.policy import validate_fixture_ref

    fixture_ref = validate_fixture_ref(fixture_ref)
    owned_manifest_path = authority / "fixtures" / fixture_ref / "manifest.json"
    owned = _read(owned_manifest_path)
    native_artifact = fixture["fixture"]["artifact"]
    native_ref = _ref(native_artifact["path"], native_artifact["sha256"])
    if (
        Path(owned["canonical_path"]).resolve() != Path(native_ref["path"])
        or owned["sha256"] != native_ref["sha256"]
    ):
        raise ValueError("SURFACE_REGISTERED_FIXTURE_MISMATCH")
    policy_root = sealed / "execution-inputs"
    declaration = _read(policy_root / "fixture-declaration.json")
    profiles = _read(policy_root / "domain-profiles.json")
    bindings = _read(policy_root / "bindings.json")
    unresolved = []
    result = {
        "candidate_id": runtime["candidate_id"],
        "pid": launched["pid"],
        "authority_root": str(authority),
        "owned_root": owned["staging_root"],
        "execution_policy_id": policy["policy_id"],
        "owned_fixture_ref": fixture_ref,
        "runtime_manifest": _ref(runtime_path),
        "source_manifest": _ref(sealed / "SOURCE_MANIFEST.json"),
        "execution_input_manifest": _ref(sealed / "EXECUTION_INPUT_MANIFEST.json"),
        "sealed_root": str(sealed),
        "deployment": _ref(installed["deployment_path"], runtime["deployment"]["sha256"]),
        "launch_receipt": _ref(launched["launch_receipt_path"]),
        "driver_stage_receipts": stage_refs,
        "installation_policy": _ref(policy_path),
        "owned_fixture_manifest": _ref(owned_manifest_path),
        "fixtures": {"garment": native_ref, "arrangement": native_ref},
        "profiles": {},
        "owned_assets": {},
    }

    def unavailable(scenario, reason):
        unresolved.append({"scenario": scenario, "reason_code": reason, "required": True})

    def profile(scenario, domain, name, payload):
        if name not in profiles.get(domain, {}):
            unavailable(scenario, "INSTALLED_PROFILE_UNAVAILABLE:" + domain + ":" + name)
        else:
            result["profiles"][scenario] = {
                "profile_id": name,
                "payload": payload,
                "owned_fixture_ref": fixture_ref,
            }

    for fmt in ("obj", "fbx", "usd"):
        profile("export_" + fmt, "export", fmt + "_export", {})
    profile("project", "export", "project_archive", {})
    profile("advanced_panel", "advanced", "animation_editor_open", {})
    patterns = declaration["profile"]["patterns"]
    recipe = {"schema_version": 1, "id": "F06-owned-two-panel", "patterns": []}
    for index, p in enumerate(patterns):
        w, h, offset = p["width_mm"], p["height_mm"], index * 200.0
        recipe["patterns"].append(
            {
                "id": p["id"],
                "name": "__F06_" + p["name"],
                "outline": {
                    "unit": declaration["profile"]["native_unit"],
                    "closed": True,
                    "points": [[offset, 0], [offset + w, 0], [offset + w, h], [offset, h]],
                },
            }
        )
    if "outline_recipe" in profiles.get("recipe", {}):
        result["profiles"]["outline"] = {
            "profile_id": "final.recipe",
            "owned_fixture_ref": fixture_ref,
            "payload": {"recipe_profile": "outline_recipe", "recipe": recipe},
        }
    else:
        unavailable("outline", "INSTALLED_PROFILE_UNAVAILABLE:recipe:outline_recipe")
    sewn = None
    if "outline_recipe" in profiles.get("recipe", {}) and {p["id"] for p in patterns} == {
        "front",
        "back",
    }:
        import copy

        sewn = copy.deepcopy(recipe)
        for panel in sewn["patterns"]:
            points = panel["outline"].pop("points")
            panel["outline"]["segments"] = [
                {"id": name, "start": points[i], "end": points[(i + 1) % 4]}
                for i, name in enumerate(("bottom", "right", "top", "left"))
            ]
        sewn["seams"] = [
            {
                "id": "side-pair",
                "first": {"pattern_id": "front", "edge_id": "right", "reverse": True},
                "second": {"pattern_id": "back", "edge_id": "left", "reverse": False},
                "policy": {
                    "intent": "match",
                    "max_mismatch_ratio": 0.01,
                    "duplicate_policy": "reject",
                },
            }
        ]
        result["profiles"]["sewing"] = {
            "profile_id": "final.recipe",
            "owned_fixture_ref": fixture_ref,
            "payload": {"recipe": sewn, "recipe_profile": "outline_recipe"},
        }
    unavailable("garment", "NATIVE_FIXTURE_IS_ZPRJ; REVIEWED_IMPORT_ZPAC_SOURCE_REQUIRED")
    assets = declaration.get("fabric_assets", {}).get("entries", [])
    result["owned_assets"]["fabrics"] = [_ref(a["path"], a["sha256"]) for a in assets]
    avatar = declaration.get("avatar_asset", {})
    if avatar.get("status") == "resolved":
        result["owned_assets"]["avatar"] = _ref(avatar["path"], avatar["sha256"])
        if "outline_recipe" in profiles.get("recipe", {}) and {p["id"] for p in patterns} == {
            "front",
            "back",
        }:
            # Same semantic point names used by the existing live arrangement route.
            # Numeric indices are resolved against the actual native catalog at execution.
            point_names = {"front": "Body_Front_Center_1", "back": "Body_Back_Center_1"}
            placements = [
                {"pattern_name": p["name"], "arrangement_name": point_names[p["id"]]}
                for p in patterns
            ]
            result["profiles"]["arrangement"] = {
                "profile_id": "final.arrangement",
                "owned_fixture_ref": fixture_ref,
                "payload": {
                    "recipe_profile": "outline_recipe",
                    "placements": placements,
                    "avatar_source": result["owned_assets"]["avatar"],
                },
            }
            result["profiles"]["fabric"] = {
                "profile_id": "final.integrated",
                "owned_fixture_ref": fixture_ref,
                "payload": {
                    "recipe_profile": "outline_recipe",
                    "recipe": sewn,
                    "placements": [
                        {**p, "pattern_name": "__F06_" + p["pattern_name"]} for p in placements
                    ],
                    "assignments": [
                        {"pattern_name": "__F06_" + p["name"], "fabric_index": p["fabric_index"]}
                        for p in patterns
                    ],
                    "avatar_source": result["owned_assets"]["avatar"],
                },
            }
        else:
            unavailable(
                "arrangement", "REVIEWED_RECIPE_OR_FRONT_BACK_FIXTURE_SEMANTICS_UNAVAILABLE"
            )
    else:
        unavailable("avatar", avatar.get("reason_code", "BUILTIN_AVATAR_UNRESOLVED"))
    generated = declaration["generated_fixture_manifest"]
    motion = Path(declaration["motion_path"])
    result["owned_assets"]["motion"] = _ref(motion, generated["files"][motion.name])
    for name in ("simulation", "animation", "recording"):
        domain = "simulation" if name == "simulation" else "animation"
        if name == "simulation" and "arrangement" in result["profiles"]:
            simulation = bindings.get("api.utility_api.Simulate", {})
            if (
                simulation.get("postcondition_adapter") == "fixed_steps_completed"
                and simulation.get("max_call_steps", 0) >= 3
            ):
                arrangement = result["profiles"]["arrangement"]["payload"]
                result["profiles"][name] = {
                    "profile_id": "final.simulation",
                    "owned_fixture_ref": fixture_ref,
                    "payload": {
                        **arrangement,
                        "profile_id": "bounded_native",
                        "payload": {"steps": 3},
                    },
                }
                continue
        unavailable(
            name,
            "INSTALLED_PROFILE_UNAVAILABLE:" + domain
            if not profiles.get(domain)
            else "NATIVE_AVATAR_POSE_UNIT_SCALE_AND_MOTION_REST_POSE_BINDING_REQUIRED",
        )
    from marvd_mcp.advanced_primitive_profiles import FAMILIES

    advanced_assets = declaration.get("advanced_assets", {})
    for name in ("trim", "graphic", "stitch"):
        missing = ["api." + cap for cap in FAMILIES[name] if "api." + cap not in bindings]
        if missing:
            unavailable(name, "REVIEWED_PRIMITIVE_BINDINGS_UNAVAILABLE:" + ",".join(missing))
            continue
        payload = {"domain": name}
        if name in {"graphic", "trim"}:
            asset = advanced_assets.get(name)
            if not isinstance(asset, dict) or not asset.get("path") or not asset.get("sha256"):
                unavailable(name, "OWNED_ADVANCED_ASSET_NOT_IN_SEALED_DECLARATION:" + name)
                continue
            payload["source"] = _ref(asset["path"], asset["sha256"])
            result["owned_assets"][name] = payload["source"]
        if name in {"graphic", "stitch"}:
            payload["pattern_name"] = patterns[0]["name"]
        result["profiles"][name] = {
            "profile_id": "final.advanced",
            "payload": payload,
            "owned_fixture_ref": fixture_ref,
        }
    unavailable("retopology", "NO_OFFICIAL_RETOPOLOGY_FUNCTION_OR_REVIEWED_OBJECT_OBSERVER")
    image_pattern = declaration.get("image_pattern")
    if not isinstance(image_pattern, dict):
        unavailable("image_pattern", "OWNED_IMAGE_AND_PATTERN_DRAFT_ANALYSIS_SCHEMA_NOT_DECLARED")
    elif "outline_recipe" not in profiles.get("recipe", {}):
        unavailable("image_pattern", "INSTALLED_PROFILE_UNAVAILABLE:recipe:outline_recipe")
    else:
        from marvd_mcp.models import PatternDraftV1
        from marvd_mcp.pattern_drafts import scale_draft, validate_draft

        image = _ref(image_pattern["image"]["path"], image_pattern["image"]["sha256"])
        analysis = _ref(
            image_pattern["analysis_schema"]["path"], image_pattern["analysis_schema"]["sha256"]
        )
        image_root = Path(image["path"]).parent
        if Path(analysis["path"]).parent != image_root:
            raise ValueError("OWNED_IMAGE_SCHEMA_ROOT_MISMATCH")
        draft = PatternDraftV1.model_validate(_read(analysis["path"]))
        if (
            draft.source_sha256 != image["sha256"]
            or draft.provider != "client_schema"
            or validate_draft(draft)
        ):
            raise ValueError("OWNED_IMAGE_SCHEMA_BINDING_INVALID")
        measurements = image_pattern["avatar_measurements"]
        scale_draft(
            draft, measurements
        )  # Existing validation; no native execution or guessed scaling.
        result.update(
            image=image,
            analysis_schema=analysis,
            avatar_measurements=measurements,
            fixture_staging_root=result["owned_root"],
            owned_root=str(image_root),
        )
        result["owned_assets"]["image_pattern"] = {"image": image, "analysis_schema": analysis}
        result["profiles"]["image_pattern"] = {
            "profile_id": "final.image",
            "owned_fixture_ref": fixture_ref,
            "payload": {
                "recipe_profile": "outline_recipe",
                "length_policy": image_pattern["length_policy"],
            },
        }
    for name in ("sewing", "fabric", "arrangement"):
        if name not in result["profiles"] and not any(r["scenario"] == name for r in unresolved):
            unavailable(name, "REVIEWED_RECIPE_OR_OWNED_AVATAR_UNAVAILABLE")
    consumers_path = policy_root / "consumer-identities.json"
    if consumers_path.is_file():
        blender = _read(consumers_path).get("consumers", {}).get("blender", {})
        if blender.get("state") == "found":
            result["blender"] = _ref(blender["executable"], blender["executable_sha256"])
    directory = driver / "surface-inputs" / str(uuid4())
    directory.mkdir(parents=True, exist_ok=False)
    result["unresolved_scenarios"] = unresolved
    result["report_paths"] = {
        "inputs": str(directory / "inputs.json"),
        "unresolved": str(directory / "unresolved.json"),
    }
    for path, value in (
        (directory / "inputs.json", result),
        (directory / "unresolved.json", unresolved),
    ):
        with path.open("x", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False, indent=2)
    return result

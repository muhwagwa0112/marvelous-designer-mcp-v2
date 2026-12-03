"""Prepare an owned final candidate policy; never register, retire or invoke MD."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

DOMAINS = (
    "qualification",
    "export",
    "recipe",
    "simulation",
    "animation",
    "advanced",
    "avatar",
    "visual",
    "pattern_ops",
    "sewing_ops",
    "material_ops",
    "physics",
    "hardware_graphics",
    "avatar_arrange",
    "uv_mesh_io",
)
BUILTIN_AVATARS = ("MarvelousDesigner/New Assets/Avatar/Female/FV2.1_Mia.avt",)
FINAL_BINDING_PROFILE = "final-candidate"
QT_TIMEBASE_CONTROLS = {
    "4aa2e6b818d9a928f3cc7b06b07cf6800397818744878a99ce830d67c94c3902": (
        "41b357dd-e99a-4618-9839-dbf8a3def86b",
        "16a4a93ca98fc09c2ddfd42ea37b5828c96e7caf38c6178629125f03af002728",
    ),
    "4cbacf2f48999dbe86a8745ace17c9fb37cabd568118226c56d775a4fd179040": (
        "54ad8dba-625f-4f1f-968b-f51c58183b30",
        "e0e22509b2085c2b750d11244d5eaaa4f8e40b667b7ecb4a7f210afde122c4da",
    ),
    "dc82c540412f7914be8357143fef7daea0adc0c2042acc70d5071e63f0cd0ac3": (
        "38768b5c-ae16-45d8-9d6e-a9dbb6f463d6",
        "a76b76bd473ccc1931ad510f3889b65e89d4b3546ea80075b8246ccbbee02864",
    ),
}


def _hash(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _write(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def _consumers():
    from marvd_mcp.qualification.consumers import DiscoveryBudget, discover_consumers

    result = discover_consumers(
        path_entries=[Path(sys.executable).parent],
        budgets=DiscoveryBudget(
            max_directories=128,
            max_files=2048,
            max_depth=3,
            max_bytes=2 * 1024**3,
            max_probes=2,
            probe_timeout_seconds=10.0,
        ),
    )
    for receipt in result["consumers"].values():
        for field in ("executable", "module_path"):
            value = receipt.get(field)
            if value and Path(value).is_file():
                receipt[field + "_sha256"] = _hash(Path(value))
    blender = result["consumers"]["blender"]
    if blender.get("state") == "found":
        addon = _blender_addon(blender["executable"])
        if addon is not None:
            from marvd_mcp.artifacts.blender_fbx import addon_digest

            blender.update(addon_path=str(addon), addon_sha256=addon_digest(addon))
    return result


def _blender_addon(executable):
    root = Path(executable).parent
    candidates = sorted(root.glob("*/scripts/addons_core/io_scene_fbx"))
    candidates += sorted(root.glob("*/scripts/addons/io_scene_fbx"))
    return next((path for path in candidates if (path / "__init__.py").is_file()), None)


def _public_documents():
    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders",
            ) as key:
                return Path(os.path.expandvars(winreg.QueryValueEx(key, "Common Documents")[0]))
        except OSError:
            pass
    public = os.environ.get("PUBLIC")
    return Path(public) / "Documents" if public else None


def discover_fixture_assets(*, repo=REPO, md_executables=None, public_documents=None):
    """Read-only discovery in installed presets and the explicitly approved fixture lineage.

    Tests can supply isolated roots. There is no user-document walk, arbitrary avatar glob,
    download, SDK call or write. Hash identity establishes bytes, not native qualification.
    """
    from scripts.run_native_host_cases import fabric_asset_candidates

    if md_executables is None:
        md_executables = []
        for name in ("ProgramFiles", "ProgramFiles(x86)"):
            if os.environ.get(name):
                for edition in ("Personal", "Enterprise"):
                    md_executables.append(
                        Path(os.environ[name])
                        / f"Marvelous Designer {edition}"
                        / f"MarvelousDesigner_{edition}.exe"
                    )
    if public_documents is None:
        public_documents = _public_documents()
    library = Path(repo) / "artifacts/host-fixtures/checkpoint-fabrics"
    roots = [
        {
            "id": "approved-checkpoint-fabrics",
            "path": str(library.resolve()),
            "expected_source": "approved_owned_fixture_asset_lineage",
            "read_only": True,
        }
    ]
    observations, installations, candidates = [], [], []
    observations.append(
        {
            "path": str(library),
            "kind": "approved_fixture_library",
            "status": "found" if library.is_dir() else "missing",
            "child_limit": 256,
        }
    )
    for index, executable in enumerate(dict.fromkeys(map(Path, md_executables))):
        row = {"path": str(executable), "kind": "installed_md_executable"}
        try:
            if not executable.is_file():
                row["status"] = "missing"
            else:
                row.update(status="found", size=executable.stat().st_size, sha256=_hash(executable))
                root_id = f"md-installation-{index}"
                roots.append(
                    {
                        "id": root_id,
                        "path": str(executable.parent.resolve()),
                        "expected_source": "installed_md_builtin_preset",
                        "read_only": True,
                        "executable": dict(row),
                    }
                )
                installations.append(dict(row))
                candidates.append(
                    (executable.parent / "Preset/Fold3D/folding fabric.zfab", root_id)
                )
        except OSError as error:
            row.update(status="unreadable", reason_code=str(error))
        observations.append(row)
    try:
        candidates.extend(
            (path, "approved-checkpoint-fabrics")
            for path in fabric_asset_candidates(preset=None, library=library)
        )
    except OSError as error:
        observations.append(
            {"path": str(library), "status": "unreadable", "reason_code": str(error)}
        )
    root_index = {row["id"]: row for row in roots}

    def observe(path, root_id, role):
        anchor = Path(root_index[root_id]["path"])
        observed = {"path": str(path), "role": role, "asset_root_id": root_id}
        try:
            if not path.is_file():
                observed["status"] = "missing"
                return None
            resolved = path.resolve(strict=True)
            if not resolved.is_relative_to(anchor.resolve()) or path.is_symlink():
                raise ValueError("ASSET_ROOT_ESCAPE")
            if path.stat().st_size == 0:
                raise ValueError("ASSET_EMPTY")
            result = {
                "path": str(resolved),
                "source_path": str(resolved),
                "size": path.stat().st_size,
                "sha256": _hash(path),
                "asset_root_id": root_id,
                "source_relative_path": resolved.relative_to(anchor.resolve()).as_posix(),
                "expected_source": root_index[root_id]["expected_source"],
                "native_verified": False,
            }
            observed.update(status="found", sha256=result["sha256"], size=result["size"])
            return result
        except (OSError, ValueError) as error:
            observed.update(status="unreadable", reason_code=str(error))
            return None
        finally:
            observations.append(observed)

    fabrics, seen = [], set()
    for path, root_id in candidates:
        record = observe(path, root_id, "fabric_source")
        if record is None:
            continue
        if record["sha256"] in seen:
            observations[-1]["status"] = "duplicate_content"
            continue
        seen.add(record["sha256"])
        fabrics.append(record)
        if len(fabrics) == 3:
            break
    avatar = None
    if public_documents is not None:
        roots.append(
            {
                "id": "public-builtin-avatars",
                "path": str(Path(public_documents).resolve()),
                "expected_source": "installed_md_builtin_avatar_allowlist",
                "read_only": True,
            }
        )
        root_index["public-builtin-avatars"] = roots[-1]
        for relative in BUILTIN_AVATARS:
            avatar = observe(
                Path(public_documents) / relative, "public-builtin-avatars", "avatar_source"
            )
            if avatar is not None:
                break
    dependencies = [
        {
            "asset_root_id": row["asset_root_id"],
            "path": row["source_relative_path"],
            "size": row["size"],
            "sha256": row["sha256"],
            "expected_source": row["expected_source"],
        }
        for row in fabrics + ([avatar] if avatar else [])
    ]
    return {
        "fabric_assets": {
            "status": "resolved" if len(fabrics) == 3 else "unresolved",
            "reason_code": None
            if len(fabrics) == 3
            else "THREE_DISTINCT_APPROVED_ZFAB_ASSETS_NOT_FOUND",
            "distinct_count": len(fabrics),
            "entries": fabrics,
        },
        "avatar_asset": {"status": "resolved", "reason_code": None, **avatar}
        if avatar
        else {
            "status": "unresolved",
            "reason_code": "BUILTIN_AVATAR_NOT_FOUND"
            if public_documents is not None
            else "PUBLIC_DOCUMENTS_NOT_DISCOVERED",
        },
        "asset_roots": roots,
        "asset_dependencies": dependencies,
        "installations": installations,
        "observations": observations,
        "library_child_limit": 256,
        "native_executed_now": False,
    }


def _materialize_assets(discovery, fixture_root):
    """Copy verified source bytes to owned outputs; leave installed/approved originals intact."""
    result = json.loads(json.dumps(discovery))
    entries = result["fabric_assets"]["entries"]
    if result["avatar_asset"]["status"] == "resolved":
        entries = [*entries, result["avatar_asset"]]
    for entry in entries:
        source = Path(entry["source_path"])
        destination = fixture_root / "assets" / (entry["sha256"] + source.suffix.lower())
        destination.parent.mkdir(parents=True, exist_ok=True)
        with source.open("rb") as reader, destination.open("xb") as writer:
            shutil.copyfileobj(reader, writer)
        if _hash(destination) != entry["sha256"] or destination.stat().st_size != entry["size"]:
            raise ValueError("ASSET_CHANGED_DURING_PREPARATION:" + str(source))
        entry["path"] = str(destination)
        entry["materialization"] = "byte_identical_owned_copy"
        if entry.get('expected_input'):
            expected = entry['expected_input']
            capture = Path(expected['capture_ref']['path'])
            target = destination.parent / ('capture-' + expected['capture_ref']['sha256'] + '.json')
            with capture.open('rb') as reader, target.open('xb') as writer:
                shutil.copyfileobj(reader, writer)
            expected['asset_path'] = str(destination)
            expected['target_name'] = destination.stem
            from marvd_mcp.shared.fabric_readback import PATH_STEM_NAME_BASIS

            expected['target_name_basis'] = PATH_STEM_NAME_BASIS
            expected['capture_ref']['path'] = str(target)
            from marvd_mcp.shared.fabric_readback import validate_source_expectation

            validate_source_expectation(expected, destination)
    return result


def _merge_reviewed_frame_getter(capability, existing, incoming):
    """Only the three identical zero-argument getters have this reviewed composition."""
    from marvd_mcp.animation_bindings import FRAME_VALUE_NORMALIZER
    from marvd_mcp.shared.codec import digest

    allowed = {
        "api.utility_api." + name
        for name in ("GetStartAnimationFrame", "GetEndAnimationFrame", "GetCurrentAnimationFrame")
    }
    metadata = {
        "profile_id",
        "scope",
        "source",
        "contract_sha256",
        "preconditions",
        "value_normalizer",
    }
    if (
        capability not in allowed
        or existing.get("effects") != ["scene_read"]
        or existing.get("preconditions") != ["scene_observed"]
        or incoming.get("preconditions") != []
        or existing.get("value_normalizer") is not None
        or incoming.get("value_normalizer") != FRAME_VALUE_NORMALIZER
        or {k: v for k, v in existing.items() if k not in metadata}
        != {k: v for k, v in incoming.items() if k not in metadata}
    ):
        raise ValueError("BINDING_CONFLICT:" + capability)
    merged = {
        **incoming,
        "profile_id": "final",
        "preconditions": ["scene_observed"],
        "scope": "scene-observed frame getter; invalid frame sentinel remains explicitly tagged",
    }
    merged["contract_sha256"] = digest({k: v for k, v in merged.items() if k != "contract_sha256"})
    return merged


def _normalize_consumers(value):
    """Copy explicit discovery input without probing or inventing found tools."""
    from copy import deepcopy

    from marvd_mcp.qualification.consumers import CONSUMER_MISSING, missing_receipt

    if value is None:
        value = {'consumers': {}}
    if type(value) is not dict or type(value.get('consumers')) is not dict:
        raise ValueError('CONSUMER_INPUT_INVALID: expected an object with a consumers object')
    if any(
        type(name) is not str or type(row) is not dict for name, row in value['consumers'].items()
    ):
        raise ValueError('CONSUMER_INPUT_INVALID: consumer records must be objects')
    result = deepcopy(value)
    for name in ('blender', 'openusd'):
        result['consumers'].setdefault(name, missing_receipt(name, CONSUMER_MISSING))
    return result


def _refresh_lifecycle_inventory(inventory, profiles):
    """Describe the final assembled profile wiring, never native execution."""
    simulation_keys = {'roles', 'runtime', 'profile', 'arrangement_observer', 'geometry_observer'}
    animation_keys = {
        'motion_load_profile',
        'simulation_profile',
        'roles',
        'recording_observer',
        'recording_contract',
        'cache_observer',
        'export_cache_reader',
    }
    simulations = profiles.get('simulation', {})
    animations = profiles.get('animation', {})
    simulation_wired = [
        name for name, value in simulations.items() if simulation_keys <= value.keys()
    ]
    simulation_ready = [
        name
        for name in simulation_wired
        if simulations[name]['profile'].get('mode') == 'observed_settling'
        and simulations[name].get('collision_observer') is not None
    ]
    animation_ready = [
        name
        for name, value in animations.items()
        if animation_keys <= value.keys()
        and value.get('cadence_measurement_only') is not True
        and value.get('qualification_only') is not True
        and value['simulation_profile'] in simulation_wired
        and value['motion_load_profile'] in animations
        and (
            value.get('export_profile_id') in profiles.get('export', {})
            or {'export', 'export_capability', 'export_options', 'output_root'} <= value.keys()
        )
    ]
    for domain, ready, reason in (
        ('simulation', simulation_ready, 'OBSERVED_SETTLING_PROFILE_OR_OBSERVER_WIRING_MISSING'),
        ('animation', animation_ready, 'EXTERNAL_MOTION_LIFECYCLE_PROFILE_WIRING_MISSING'),
    ):
        row = next(
            item for item in inventory['rows'] if item['id'] == domain + '_full_lifecycle_profile'
        )
        row.update(
            status='resolved' if ready else 'unresolved',
            reason_code=None if ready else reason,
            native_verified=False,
            profile_ids=ready,
            scope='installed profile wiring only; native evidence separate',
        )
    for identifier, domain, name in (
        ('current_garment_recording_profile', 'animation', 'record_current'),
        ('native_retopology_profile', 'advanced', 'native_retopology'),
    ):
        existing = next((row for row in inventory['rows'] if row['id'] == identifier), None)
        row = {
            'id': identifier,
            'domain': domain,
            'required': True,
            'profile_id': name,
            'status': 'resolved' if name in profiles.get(domain, {}) else 'unresolved',
            'reason_code': None if name in profiles.get(domain, {}) else 'PROFILE_NOT_INSTALLED',
            'native_verified': False,
            'scope': 'installed profile only',
        }
        if existing is None:
            inventory['rows'].append(row)
        else:
            existing.update(row)
    # The current-document runner is a distinct bounded registration. It does
    # not satisfy the required full-lifecycle settling/continuity/collision row.
    settling_ids = sorted(
        name
        for name, value in simulations.items()
        if value.get('kind') == 'native_settling'
        and value.get('export_profile_id') in profiles.get('export', {})
        and profiles['export'][value['export_profile_id']].get('profile', {}).get('format') == 'obj'
        and profiles['export'][value['export_profile_id']].get('profile', {}).get('required_level')
        in {'structure', 'dependency_closure', 'consumer'}
        and profiles['export'][value['export_profile_id']]
        .get('profile', {})
        .get('options', {})
        .get('bExportGarment')
        is True
        and profiles['export'][value['export_profile_id']]
        .get('profile', {})
        .get('options', {})
        .get('bExportAvatar')
        is False
    )
    existing = next(
        (row for row in inventory['rows'] if row['id'] == 'native_settling_profile'), None
    )
    settling_row = {
        'id': 'native_settling_profile',
        'domain': 'simulation',
        'required': True,
        'profile_ids': settling_ids,
        'status': 'resolved' if settling_ids else 'unresolved',
        'reason_code': None if settling_ids else 'PROFILE_NOT_INSTALLED',
        'native_verified': False,
        'full_lifecycle_complete': False,
        'scope': (
            'installed current-document bounded geometric-rest wiring only; '
            'native evidence separate'
        ),
    }
    if existing is None:
        inventory['rows'].append(settling_row)
    else:
        existing.update(settling_row)
    inventory['domain_profiles'] = {domain: sorted(values) for domain, values in profiles.items()}
    inventory['unresolved'] = [row for row in inventory['rows'] if row['status'] == 'unresolved']


def build_policy(runtime, output_root, consumers, fixture_assets=None, *, with_qt=False):
    """Read-only compiler: no discovery, subprocess, MD, registration or file writes.

    Existing export builders rehash local consumer executable/addon bytes to prevent
    stale identities; consumers is the explicit discovery result prepared by the caller.
    """
    from marvd_mcp.config import OFFICIAL_MANIFEST_PATH
    from marvd_mcp.contracts import runtime_fingerprint
    from marvd_mcp.evidence import PROFILE_CASES
    from marvd_mcp.profiles.manifest import ProfileManifest
    from marvd_mcp.shared.codec import loads
    from scripts import register_candidate as builders
    from scripts.run_native_host_cases import fixture_profile

    consumers = _normalize_consumers(consumers)
    root = Path(output_root).resolve()
    from marvd_mcp.qualification.fixture_layout import final_fixture_layout

    outputs = Path(final_fixture_layout(root)["artifact_root"])
    fingerprint = runtime_fingerprint(runtime)
    if fingerprint is None:
        raise ValueError("RUNTIME_FINGERPRINT_UNRESOLVED")
    official = loads(OFFICIAL_MANIFEST_PATH.read_bytes())
    bindings, inventory = {}, []
    profiles = {domain: {} for domain in DOMAINS}
    results = {}

    def attempt(name, domain, builder, *, shape="bindings", capabilities=(), profile_id="final"):
        row = {
            "id": name,
            "domain": domain,
            "required": True,
            "builder_requested": name,
            "profile_id": profile_id,
            "capabilities": list(capabilities),
            "status": "unresolved",
            "native_verified": False,
        }
        try:
            value = builder()
            if not value:
                raise ValueError("REQUESTED_BUILDER_RETURNED_NO_CONTRACTS")
            additions = (
                value
                if shape == "bindings"
                else value.get("bindings", {})
                if shape == "simulation"
                else {}
            )
            additions = dict(additions)
            # Keep builder namespace/hash/scope provenance outside installed bindings.
            row["builder_bindings"] = {key: dict(binding) for key, binding in additions.items()}
            merged = []
            for key in additions:
                if key in bindings and bindings[key] != additions[key]:
                    additions[key] = _merge_reviewed_frame_getter(
                        key, bindings[key], additions[key]
                    )
                    merged.append(key)
            bindings.update(additions)
            results[name] = value
            row.update(
                status="resolved",
                binding_ids=sorted(additions),
                reason_code=None,
                reviewed_merges=merged,
            )
        except (ValueError, KeyError, TypeError, OSError) as error:
            row.update(reason_code=str(error), error_type=type(error).__name__)
        inventory.append(row)
        return results.get(name)

    from marvd_mcp.contracts.builtins import PROJECT_IO_BUILD

    current_project_io = runtime.get("md_build") == PROJECT_IO_BUILD
    attempt(
        "build_profile_bindings",
        "core_readonly",
        lambda: builders.build_profile_bindings(
            official, runtime, profile_id="core_readonly" if current_project_io else "final"
        ),
        profile_id="core_readonly" if current_project_io else "final",
    )
    if current_project_io:
        attempt(
            "project_io_bindings",
            "export",
            lambda: builders.build_profile_bindings(official, runtime, profile_id="project_io"),
            profile_id="project_io",
        )
    for name, domain in (
        ("fixture_bindings", "qualification"),
        ("geometry_probe_bindings", "recipe"),
        ("geometry_schema_bindings", "recipe"),
        ("internal_shape_bindings", "internal_geometry"),
        ("simulation_observation_bindings", "simulation"),
    ):
        attempt(
            name, domain, lambda name=name: getattr(builders, name)(runtime, profile_id="final")
        )
    from marvd_mcp.mesh_inspection import mesh_inspection_bindings

    mesh = attempt(
        "mesh_inspection_bindings",
        "inspection",
        lambda: mesh_inspection_bindings(runtime, profile_id="final"),
    )
    inventory.append(
        {
            "id": "mesh_counts_inspection",
            "domain": "inspection",
            "required": True,
            "task": "F06",
            "purpose": "readonly_acquisition_not_retopology_application",
            "status": "resolved" if mesh else "unresolved",
            "native_verified": False,
            "reason_code": None if mesh else "MESH_INSPECTION_BINDING_UNAVAILABLE",
            "dispatch": {
                "job_kind": "domain.read",
                "tool": "md_mesh_counts_inspect",
                "payload": {"inspection": "mesh_counts", "pattern_ref": "fresh_snapshot_ref"},
            },
        }
    )
    # Explicit request semantics: animation is selected here, not inferred from a generic
    # profile name.
    attempt(
        "animation_bindings",
        "animation",
        lambda: builders.animation_bindings(runtime, profile_id="animation-final"),
        profile_id="animation-final",
        capabilities=("animation",),
    )
    from marvd_mcp.animation_motion import MOTION_OBSERVER, motion_load_profile

    motion_load = attempt(
        'animation_motion_load',
        'animation',
        lambda: motion_load_profile(
            runtime, profile_id='animation-final', motion_observer=MOTION_OBSERVER
        ),
        shape='simulation',
        profile_id='animation-final',
        capabilities=('animation',),
    )
    if motion_load:
        profiles['animation']['motion_load'] = motion_load['profile']
    attempt(
        "sewing_bindings",
        "pattern_sewing",
        lambda: builders.sewing_bindings(
            runtime, profile_id="final", capabilities=frozenset({"pattern_sewing"})
        ),
        capabilities=("pattern_sewing",),
    )
    from marvd_mcp.advanced_primitive_profiles import advanced_primitive_bindings

    for family in ("graphic", "stitch", "trim"):
        attempt(
            "advanced_primitive_bindings." + family,
            "advanced",
            lambda family=family: advanced_primitive_bindings(
                official, runtime, profile_id="final", family=family
            ),
            capabilities=(family,),
        )
    for function, signature in (("ExportOBJW", None), ("ExportFBXW", builders.FBX_SIGNATURE)):
        attempt(
            function,
            "export",
            lambda function=function, signature=signature: {
                "api.export_api." + function: builders.build_calibration_binding(
                    runtime,
                    profile_id="final",
                    **({"function": function, "signature": signature} if signature else {}),
                )
            },
        )
    # Alembic carries animation samples, so the motion observation can ask the host for frames
    # rather than one pose. The signature is resolved from this runtime's own manifest.
    alembic_entries = [
        row
        for row in runtime.get("modules", {}).get("export_api", {}).get("functions", [])
        if row.get("name") == "ExportAlembicW"
    ]
    alembic_signatures = (
        alembic_entries[0].get("signatures") if len(alembic_entries) == 1 else None
    ) or []
    if len(alembic_entries) == 1 and len(alembic_signatures) == 1:
        attempt(
            "ExportAlembicW",
            "export",
            lambda: {
                "api.export_api.ExportAlembicW": builders.build_calibration_binding(
                    runtime,
                    profile_id="final",
                    function="ExportAlembicW",
                    signature=alembic_signatures[0],
                )
            },
        )
    else:
        inventory.append(
            {
                "id": "ExportAlembicW",
                "domain": "export",
                "required": False,
                "status": "unresolved",
                "reason_code": "ALEMBIC_SIGNATURE_UNOBSERVED",
                "native_verified": False,
            }
        )
    attempt(
        "ExportUSDW",
        "export",
        lambda: {
            "api.export_api.ExportUSDW": builders.build_usd_calibration_binding(
                runtime, profile_id="final"
            )
        },
    )
    for name, domain, capability in (
        ("garment_import_binding", "garment_import", "api.import_api.ImportZpac"),
        ("avatar_import_binding", "avatar", "api.import_api.ImportAvatar"),
    ):
        attempt(
            name,
            domain,
            lambda name=name, capability=capability: {
                capability: getattr(builders, name)(runtime, profile_id="final")[0]
            },
        )
    # The reviewed ImportAvatar binding needs a job path: the avatar workflow observes the empty
    # inventory itself, requires the plugin's own settled readback and re-reads the inventory.
    from marvd_mcp.avatar_import import avatar_load_profile

    avatar_load = attempt(
        "avatar_import_profile",
        "avatar",
        lambda: avatar_load_profile(runtime, profile_id="final"),
        shape="simulation",
        profile_id="final",
        capabilities=("avatar",),
    )
    if avatar_load:
        profiles["avatar"]["import"] = avatar_load["profile"]
    attempt(
        "arrangement_binding",
        "arrangement",
        lambda: {
            "api.pattern_api.SetArrangement": builders.arrangement_binding(
                runtime, profile_id="final"
            )
        },
    )
    from marvd_mcp.pattern_dimension import pattern_dimension_bindings

    attempt(
        "pattern_dimension_bindings",
        "pattern",
        lambda: pattern_dimension_bindings(official, runtime, profile_id="final"),
    )
    simulation = attempt(
        "bounded_simulation_binding",
        "simulation",
        lambda: builders.bounded_simulation_binding(
            official, runtime, profile_id="final", max_call_steps=16
        ),
        shape="simulation",
    )

    if (
        not current_project_io
        and "fixture_bindings" in results
        and "build_profile_bindings" in results
    ):
        profiles["qualification"]["candidate"] = fixture_profile()
        entries = (fixture_assets or {}).get('fabric_assets', {}).get('entries', [])
        profiles['qualification']['candidate'].update(
            require_declared_fabric_source=True,
            first_fabric_source=entries[0].get('expected_input') if entries else None,
        )
    if "workflow.save_project" in bindings:
        profiles["export"]["project_archive"] = {
            "kind": "project_zprj",
            "output_root": str(outputs),
            "filename": "project.zprj",
            "required_level": "structure",
        }
    blender = consumers["consumers"]["blender"]
    addon = Path(blender["addon_path"]) if blender.get("addon_path") else None
    if blender.get("state") == "found" and (current_project_io or addon is not None):
        general = attempt(
            "obj_export_profile" if current_project_io else "general_mesh_profiles",
            "export",
            lambda: builders._general_mesh_profiles(
                runtime, Path(blender["executable"]), addon, outputs
            ),
            shape="profiles",
        )
        if general:
            for name, capability in (
                ("obj_export", "api.export_api.ExportOBJW"),
                ("fbx_export", "api.export_api.ExportFBXW"),
            ):
                if capability in bindings and name in general:
                    profiles["export"][name] = general[name]
            # The Alembic cache is also an export in its own right: the P04 cache observation
            # exports the fixture garment with ExportAlembicW and re-imports that file, so the
            # profile belongs to the export domain as well as to the motion observation.
            if "api.export_api.ExportAlembicW" in bindings and isinstance(
                general.get("alembic_export"), dict
            ):
                profiles["export"]["alembic_export"] = general["alembic_export"]
            motion_export = general.get("motion_export")
            motion_options = ((motion_export or {}).get("profile") or {}).get("options")
            if (
                "animation" in profiles
                and "motion_load" in profiles["animation"]
                and isinstance(motion_export, dict)
                and isinstance(motion_options, dict)
                and motion_options.get("bExportAvatar") is True
            ):
                # The loaded-motion observation reads the host's own exported avatar pose, so the
                # whole avatar export profile (options, coordinates, binding) travels with the
                # motion profile it belongs to.
                profiles["animation"]["motion_load"]["export_profile"] = motion_export
            alembic_export = general.get("alembic_export")
            if (
                "animation" in profiles
                and "motion_load" in profiles["animation"]
                and isinstance(alembic_export, dict)
            ):
                profiles["animation"]["motion_load"]["alembic_export_profile"] = alembic_export
    else:
        inventory.append(
            {
                "id": "general_mesh_profiles",
                "domain": "export",
                "required": True,
                "status": "unresolved",
                "reason_code": "GENERAL_MESH_FORMAT_AND_CONSUMER_CALIBRATION_REQUIRED"
                if current_project_io
                else "BLENDER_OR_FBX_INSPECTOR_UNAVAILABLE",
                "required_profiles": ["obj_export", "fbx_export"],
                "native_verified": False,
            }
        )
    if (
        current_project_io
        and blender.get("state") == "found"
        and "api.export_api.ExportFBXW" in bindings
    ):
        fbx = attempt(
            "fbx_export_profile",
            "export",
            lambda: builders._general_mesh_profiles(
                runtime, Path(blender["executable"]), addon, outputs, current_fbx=True
            ),
            shape="profiles",
        )
        if fbx:
            profiles["export"]["fbx_export"] = fbx["fbx_export"]
            if "motion_export" in fbx and "motion_load" in profiles["animation"]:
                profiles["animation"]["motion_load"]["export_profile"] = fbx["motion_export"]
            if "api.export_api.ExportAlembicW" in bindings and isinstance(
                fbx.get("alembic_export"), dict
            ):
                profiles["export"]["alembic_export"] = fbx["alembic_export"]
                if "motion_load" in profiles["animation"]:
                    profiles["animation"]["motion_load"]["alembic_export_profile"] = fbx[
                        "alembic_export"
                    ]
    if "api.export_api.ExportUSDW" in bindings:
        usd = attempt(
            "usd_export_profile",
            "export",
            lambda: builders._usd_calibration_profile(runtime, outputs),
            shape="profiles",
        )
        if usd:
            profiles["export"]["usd_export"] = usd
            if consumers["consumers"]["openusd"].get("state") != "found":
                inventory.append(
                    {
                        "id": "usd_export_consumer",
                        "domain": "export",
                        "required": True,
                        "status": "unresolved",
                        "reason_code": "OPENUSD_CONSUMER_UNAVAILABLE",
                    }
                )
    if all(
        name in results
        for name in ("geometry_probe_bindings", "geometry_schema_bindings", "sewing_bindings")
    ):
        outline = attempt(
            "outline_recipe",
            "recipe",
            lambda: builders._outline_recipe_profile(runtime),
            shape="profiles",
        )
        if outline:
            profiles["recipe"]["outline_recipe"] = outline
    if runtime.get("md_build") == "2026.1.149.58486" and runtime.get("python_abi") == "cpython-311":
        advanced = attempt(
            "advanced_profiles",
            "advanced",
            lambda: builders._advanced_profiles(runtime),
            shape="profiles",
        )
        if advanced:
            profiles["advanced"].update(advanced)
        # Installer-captured reviewed UI routes (menu -> form -> confirm); a route kind without a
        # host-side semantic observer stays an unresolved row instead of a profile.
        captures = (fixture_assets or {}).get("route_captures")
        if captures is not None:
            from marvd_mcp.reviewed_route import route_profiles

            try:
                routed, blocked = route_profiles(runtime_fingerprint(runtime), captures)
            except (ValueError, KeyError, TypeError) as error:
                routed, blocked = {}, {"captures": str(error)}
            profiles["advanced"].update(routed)
            for name in sorted(routed):
                inventory.append(
                    {
                        "id": "reviewed_route." + name,
                        "domain": "advanced",
                        "required": True,
                        "status": "resolved",
                        "native_verified": False,
                        "reason_code": None,
                    }
                )
            for name, reason in sorted(blocked.items()):
                inventory.append(
                    {
                        "id": "reviewed_route." + name,
                        "domain": "advanced",
                        "required": True,
                        "status": "unresolved",
                        "reason_code": reason,
                    }
                )
    elif (
        runtime.get("md_build") == "2026.1.263.59265" and runtime.get("python_abi") == "cpython-311"
    ):
        from marvd_mcp.qt_profiles import measured_retopology_binding

        retopology = attempt(
            "measured_retopology_binding",
            "advanced",
            lambda: measured_retopology_binding(
                runtime,
                profiles["export"].get("obj_export", {}),
                bindings.get("api.export_api.ExportOBJW", {}),
                profile_id=FINAL_BINDING_PROFILE,
            ),
        )
        if retopology:
            profiles["advanced"]["native_retopology"] = {
                "kind": "native_retopology",
                "export_profile_id": "obj_export",
            }
        editor = attempt(
            "animation_editor_open",
            "advanced",
            lambda: {
                "animation_editor_open": builders._advanced_profiles(runtime)[
                    "animation_editor_open"
                ]
            },
            shape="profiles",
        )
        if editor:
            profiles["advanced"].update(editor)
        inventory.append(
            {
                "id": "advanced_profiles",
                "domain": "advanced",
                "required": True,
                "status": "unresolved",
                "reason_code": "ANIMATION_RECORD_TOGGLE_TRANSITION_UNCONFIRMED",
            }
        )
    else:
        inventory.append(
            {
                "id": "advanced_profiles",
                "domain": "advanced",
                "required": True,
                "status": "unresolved",
                "reason_code": "ADVANCED_UI_BUILD_UNQUALIFIED",
            }
        )
    # R02: the host timeline rate is admitted only as the value sealed from a positive control.
    timebase = (fixture_assets or {}).get("host_timebase")
    if "animation" in profiles and "motion_load" in profiles["animation"]:
        if isinstance(timebase, dict):
            profiles["animation"]["motion_load"]["host_timebase"] = dict(timebase)
        elif with_qt and fingerprint in QT_TIMEBASE_CONTROLS:
            # The motion observer reads the actual FPS control and timeline origin on each use.
            # The signed positive control qualifies the reader, not a default FPS for documents.
            request_id, receipt_sha256 = QT_TIMEBASE_CONTROLS[fingerprint]
            inventory.append(
                {
                    "id": "motion_host_timebase",
                    "domain": "animation",
                    "required": True,
                    "status": "resolved",
                    "native_verified": False,
                    "reason_code": None,
                    "binding_ids": ["workflow.qt_animation_state"],
                    "control_request_id": request_id,
                    "control_receipt_sha256": receipt_sha256,
                    "scope": "live Qt FPS and start frame required in the active document",
                }
            )
        else:
            inventory.append(
                {
                    "id": "motion_host_timebase",
                    "domain": "animation",
                    "required": True,
                    "status": "unresolved",
                    "reason_code": "HOST_TIMEBASE_CONTROL_REQUIRED",
                }
            )
    from marvd_mcp.workflows.final_scenarios import FINAL_SCENARIOS

    bounded_ready = bool(
        simulation
        and "final.simulation" in FINAL_SCENARIOS
        and "outline_recipe" in profiles["recipe"]
        and "simulation_observation_bindings" in results
        and "arrangement_binding" in results
    )
    inventory.append(
        {
            "id": "simulation_workflow_profile",
            "domain": "simulation",
            "required": True,
            "status": "resolved" if bounded_ready else "unresolved",
            "native_verified": False,
            "reason_code": None
            if bounded_ready
            else "FINAL_BOUNDED_SIMULATION_BINDINGS_INCOMPLETE",
            "dispatch": {
                "domain": "recipe",
                "profile_id": "final.simulation",
                "recipe_profile": "outline_recipe",
                "native_profile_id": "bounded_native",
                "payload_schema": {"steps": "integer 1..max_call_steps"},
            },
            "scope": (
                "existing synchronous bounded Simulate branch; settling and recording not inferred"
            ),
        }
    )
    for domain, reason in (
        ("simulation", "PHYSICAL_SETTLING_OBSERVER_UNQUALIFIED"),
        ("animation", "LOADED_MOTION_RECORDING_AND_CACHE_OBSERVERS_UNAVAILABLE"),
    ):
        inventory.append(
            {
                "id": domain + "_full_lifecycle_profile",
                "domain": domain,
                "required": True,
                "status": "unresolved",
                "reason_code": reason,
                "native_verified": False,
            }
        )

    for name, domain, key in (
        ("owned_fabric_assets", "qualification", "fabric_assets"),
        ("owned_avatar_asset", "avatar", "avatar_asset"),
    ):
        asset = (fixture_assets or {}).get(key, {})
        inventory.append(
            {
                "id": name,
                "domain": domain,
                "required": True,
                "status": asset.get("status", "unresolved"),
                "reason_code": asset.get("reason_code")
                if asset
                else "ASSET_DISCOVERY_NOT_PROVIDED",
                "native_verified": False,
            }
        )

    manifest = ProfileManifest(
        "animation-final",
        "Final explicit capability union",
        capabilities=frozenset(
            set(PROFILE_CASES) | {"pattern_sewing", "animation", "avatar", "arrangement"}
        ),
        trust_level="probe",
    ).to_dict()
    inventory_doc = {
        "schema_version": 1,
        "runtime_fingerprint": fingerprint,
        "runtime_origin": "provided_manifest_requires_fresh_native_match",
        "native_executed_now": False,
        "consumer_inputs": consumers,
        "profile_manifest": manifest,
        "registered_profiles": {k: sorted(v) for k, v in PROFILE_CASES.items()},
        "required_domains": list(DOMAINS),
        "rows": inventory,
        "domain_profiles": {domain: sorted(value) for domain, value in profiles.items()},
        "bounded_simulation": simulation,
        "artifact_roots": [str(outputs)],
        "unresolved": [row for row in inventory if row["status"] == "unresolved"],
    }
    # Compile the final union only after builder-specific selection and reviewed merges.
    # Both host requests and plugin admission consume these exact sealed binding hashes.
    from marvd_mcp.shared.codec import digest

    compiled = {}
    for capability, binding in bindings.items():
        value = {**binding, "profile_id": FINAL_BINDING_PROFILE}
        value["contract_sha256"] = digest(
            {k: v for k, v in value.items() if k != "contract_sha256"}
        )
        compiled[capability] = value
    from marvd_mcp.simulation_quality import GETTER, SETTER

    if SETTER in compiled:
        setter = compiled[SETTER]
        if setter["readback_contract_sha256"] != bindings[GETTER]["contract_sha256"]:
            raise ValueError("SIMULATION_QUALITY_GETTER_BINDING_UNQUALIFIED")
        setter["readback_contract_sha256"] = compiled[GETTER]["contract_sha256"]
        setter["contract_sha256"] = digest(
            {key: value for key, value in setter.items() if key != "contract_sha256"}
        )
    if with_qt:
        from marvd_mcp.bundle import readonly_workflow_bindings

        for capability, binding in readonly_workflow_bindings(
            FINAL_BINDING_PROFILE, with_qt=True
        ).items():
            compiled.setdefault(capability, binding)
    from marvd_mcp.standalone_recording import measured_recording_controls

    controls = measured_recording_controls(fingerprint, compiled)
    if controls:
        profiles["advanced"].update(controls)
        if "animation_editor_open" in profiles["advanced"]:
            row = next(item for item in inventory if item["id"] == "advanced_profiles")
            row.update(
                status="resolved",
                reason_code=None,
                profile_ids=["animation_editor_open", *controls],
                native_verified=False,
                scope="Installed controls requiring an observed transition on every invocation",
            )
    inventory_doc["compiled_binding_profile_id"] = FINAL_BINDING_PROFILE
    from marvd_mcp.current_recording_profile import install_recording_profile
    from marvd_mcp.native_motion_profiles import (
        install_candidate_motion_lifecycle,
        install_measured_settling_profile,
        install_observed_settling_lifecycle_profile,
    )

    install_recording_profile(runtime, compiled, profiles, measured_only=True)
    install_measured_settling_profile(runtime, compiled, profiles)
    install_observed_settling_lifecycle_profile(
        runtime,
        compiled,
        profiles,
        (fixture_assets or {}).get("simulation_continuity_receipt"),
    )
    install_candidate_motion_lifecycle(runtime, compiled, profiles)
    from marvd_mcp.full_sdk_bindings import install_full_md263_domain_packs

    md263_packs = install_full_md263_domain_packs(
        runtime,
        compiled,
        profiles,
        artifact_root=outputs,
        profile_id=FINAL_BINDING_PROFILE,
    )
    inventory_doc["md263_operational_domains"] = md263_packs
    inventory_doc["domain_profiles"] = {domain: sorted(value) for domain, value in profiles.items()}
    _refresh_lifecycle_inventory(inventory_doc, profiles)
    return {"bindings": compiled, "domain_profiles": profiles, "inventory": inventory_doc}


def prepare_policy(
    runtime_path,
    output_root,
    *,
    route_captures=None,
    timebase_control=None,
    simulation_continuity_receipt=None,
    with_qt=False,
):
    """Generate complete scope inventory and only supported bindings/profiles.

    output_root must be fresh. Returned external_inputs are relative to output_root,
    include every generated authority/fixture file and can be fed to F03 sealing.
    Missing contracts are retained as unresolved inventory rows, never fake profiles.
    route_captures is an installer-reviewed route capture file; timebase_control is a JSON file
    {"export_evidence", "reader_result"} from a positive-control Alembic export. Both are copied
    into the fixture declaration, so the sealed policy recomputes from exactly these values.
    """
    from marvd_mcp.contracts import runtime_fingerprint
    from marvd_mcp.qualification.fixtures import generate_owned_fixture_set
    from marvd_mcp.qualification.source_identity import file_reference
    from marvd_mcp.shared.codec import loads
    from scripts.run_native_host_cases import fixture_profile

    runtime_path = Path(runtime_path).resolve(strict=True)
    runtime_bytes = runtime_path.read_bytes()
    runtime = loads(runtime_bytes)
    fingerprint = runtime_fingerprint(runtime)
    if fingerprint is None:
        raise ValueError("RUNTIME_FINGERPRINT_UNRESOLVED")
    root = Path(output_root).resolve()
    root.mkdir(parents=True, exist_ok=False)
    from marvd_mcp.qualification.fixture_layout import final_fixture_layout

    layout = final_fixture_layout(root)
    outputs = Path(layout["artifact_root"])
    outputs.mkdir(parents=True)
    fixtures_root = outputs / "fixtures"
    fixture_manifest = generate_owned_fixture_set(fixtures_root, overwrite=False)
    from marvd_mcp.advanced_primitive_profiles import generate_advanced_fixtures

    advanced_assets = generate_advanced_fixtures(fixtures_root / "advanced-primitives")
    from marvd_mcp.qualification.fabric_inputs import select_declared_fabrics

    asset_discovery = select_declared_fabrics(discover_fixture_assets())
    fixture_assets = _materialize_assets(asset_discovery, fixtures_root)
    host_inputs = {}
    if route_captures is not None:
        host_inputs["route_captures"] = loads(Path(route_captures).read_bytes())
    if timebase_control is not None:
        from marvd_mcp.motion_observation import seal_host_timebase

        control = loads(Path(timebase_control).read_bytes())
        host_inputs["host_timebase"] = seal_host_timebase(
            control["export_evidence"], control["reader_result"]
        )
    if simulation_continuity_receipt is not None:
        from marvd_mcp.native_motion_profiles import validate_simulation_continuity_receipt

        raw_continuity = loads(Path(simulation_continuity_receipt).read_bytes())
        host_inputs["simulation_continuity_receipt"] = validate_simulation_continuity_receipt(
            raw_continuity, runtime=runtime
        )
    fixture_assets = {**fixture_assets, **host_inputs}
    consumers = _consumers()
    compiled = build_policy(runtime, root, consumers, fixture_assets, with_qt=with_qt)
    bindings, profiles, inventory_doc = (
        compiled["bindings"],
        compiled["domain_profiles"],
        compiled["inventory"],
    )
    declaration = {
        "profile": fixture_profile(),
        "generated_fixture_manifest": fixture_manifest,
        "fixture_layout": layout,
        "fabric_selection": fixture_assets['fabric_selection'],
        "fixture_root": str(fixtures_root),
        "motion_path": str(fixtures_root / "motion.bvh"),
        "artifact_roots": [str(outputs)],
        "native_fixture_created": False,
        "advanced_assets": advanced_assets,
        "fabric_assets": fixture_assets["fabric_assets"],
        "avatar_asset": fixture_assets["avatar_asset"],
        "asset_roots": fixture_assets["asset_roots"],
        "asset_dependencies": fixture_assets["asset_dependencies"],
        **host_inputs,
    }
    paths = {
        "runtime": root / "runtime.json",
        "bindings": root / "bindings.json",
        "domain_profiles": root / "domain-profiles.json",
        "fixture_declaration": root / "fixture-declaration.json",
        "consumer_identities": root / "consumer-identities.json",
        "policy_inventory": root / "policy-inventory.json",
        "asset_discovery": root / "asset-discovery.json",
    }
    with paths["runtime"].open("xb") as stream:
        stream.write(runtime_bytes)
    for name, value in (
        ("bindings", bindings),
        ("domain_profiles", profiles),
        ("fixture_declaration", declaration),
        ("consumer_identities", consumers),
        ("policy_inventory", inventory_doc),
        ("asset_discovery", asset_discovery),
    ):
        _write(paths[name], value)
    external_inputs = [
        file_reference(path, root) for path in sorted(root.rglob("*")) if path.is_file()
    ]
    return {
        "status": "prepared_with_unresolved" if inventory_doc["unresolved"] else "prepared",
        "output_root": str(root),
        "paths": {key: str(path) for key, path in paths.items()},
        "external_inputs": external_inputs,
        "artifact_roots": [str(outputs)],
        "asset_dependencies": fixture_assets["asset_dependencies"],
        "runtime_fingerprint": fingerprint,
        "unresolved": inventory_doc["unresolved"],
        "native_executed_now": False,
        "registration_performed": False,
    }


def load_sealed_policy(inputs_root, build, runtime, private_root, *, required_binding_ids=()):
    """Admit the expanded policy without dropping entries or guessing new authority."""
    root = Path(inputs_root)
    documents = {}
    for key, name in (
        ("bindings_sha256", "bindings.json"),
        ("domain_profiles_sha256", "domain-profiles.json"),
    ):
        path = root / name
        if key not in build or _hash(path) != build[key]:
            raise ValueError("SEALED_AUTHORITY_INPUT_MISSING_OR_CHANGED:" + name)
        documents[name] = json.loads(path.read_text(encoding="utf-8"))
    observed_runtime = json.loads((root / "runtime.json").read_text(encoding="utf-8"))
    if observed_runtime != runtime:
        raise ValueError("SEALED_RUNTIME_INPUT_CHANGED")
    declaration = json.loads((root / "fixture-declaration.json").read_text(encoding="utf-8"))
    from marvd_mcp.qualification.fixture_layout import admit_fixture_layout

    layout, source_files = admit_fixture_layout(root.absolute(), declaration, private_root)
    roots = [Path(layout["artifact_root"])]
    private = Path(private_root).resolve()
    if private.is_relative_to(roots[0]) or roots[0].is_relative_to(private):
        raise ValueError("ARTIFACT_PRIVATE_ROOT_OVERLAP")
    assets = declaration["fabric_assets"].get("entries", [])
    if declaration["fabric_assets"]["status"] == "resolved" and (
        len(assets) != 3 or len({entry["sha256"] for entry in assets}) != 3
    ):
        raise ValueError("SEALED_FABRIC_ASSETS_NOT_DISTINCT")
    if declaration["avatar_asset"]["status"] == "resolved":
        assets = [*assets, declaration["avatar_asset"]]
    for asset in assets:
        path = Path(asset["path"])
        if (
            not path.resolve().is_relative_to(roots[0])
            or path.is_symlink()
            or path.stat().st_size != asset["size"]
            or _hash(path) != asset["sha256"]
        ):
            raise ValueError("SEALED_FIXTURE_ASSET_CHANGED")
    for asset in declaration.get("advanced_assets", {}).values():
        path = Path(asset["path"])
        if (
            not path.resolve().is_relative_to(roots[0])
            or path.is_symlink()
            or _hash(path) != asset["sha256"]
        ):
            raise ValueError("SEALED_ADVANCED_ASSET_CHANGED")
    from marvd_mcp.qualification.fabric_inputs import verify_declared_fabrics

    verify_declared_fabrics(declaration, roots[0])
    consumers = json.loads((root / "consumer-identities.json").read_text(encoding="utf-8"))
    expected = build_policy(
        runtime, root.resolve(), consumers, declaration, with_qt="qt" in build.get("extras", [])
    )
    bindings, profiles = documents["bindings.json"], documents["domain-profiles.json"]
    if bindings != expected["bindings"] or profiles != expected["domain_profiles"]:
        raise ValueError("SEALED_AUTHORITY_INPUT_SEMANTICS_CHANGED")
    if not set(required_binding_ids) <= set(bindings):
        raise ValueError("FINAL_POLICY_BASELINE_BINDINGS_MISSING")
    return {
        "bindings": bindings,
        "domain_profiles": profiles,
        "artifact_roots": roots,
        "fixture_layout": layout,
        "fixture_source_files": source_files,
        "fabric_assets": declaration['fabric_assets'],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--route-captures", type=Path, default=None)
    parser.add_argument("--with-qt", action="store_true")
    parser.add_argument("--timebase-control", type=Path, default=None)
    parser.add_argument("--simulation-continuity-receipt", type=Path, default=None)
    args = parser.parse_args()
    print(
        json.dumps(
            prepare_policy(
                args.runtime,
                args.output_root,
                with_qt=args.with_qt,
                route_captures=args.route_captures,
                timebase_control=args.timebase_control,
                simulation_continuity_receipt=args.simulation_continuity_receipt,
            ),
            ensure_ascii=False,
        )
    )

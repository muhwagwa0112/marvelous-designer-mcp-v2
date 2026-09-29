"""FC-029: read-only installed tuple admission, not native execution/authentication.

Call validate_runtime_tuple(final_run_root, expected_source=source_manifest(repo)).
The expected source is supplied by the trusted caller, never recovered from the
run being judged. Unit fixtures do not qualify a real installation: reporting must
call this API on the actual installation receipts and retained installed files.
"""

from __future__ import annotations

import hashlib
import re
import stat
import zipfile
from pathlib import Path, PurePosixPath

from ..contracts import runtime_fingerprint
from ..shared.bootstrap import bundled_profile, verify_bundle
from ..shared.codec import canonical_bytes, digest
from ..shared.command_v4 import parse_strict_json
from ..shared.config_codec import compute_config_digest
from .source_identity import content_digest, require_same_content, runtime_manifest

MAX_BYTES = 512 * 1024 * 1024


class TupleInvalid(ValueError):
    pass


def _require(condition, reason):
    if not condition:
        raise TupleInvalid(reason)


def _relative(name):
    _require(
        type(name) is str
        and bool(name)
        and "\\" not in name
        and ":" not in name
        and not PurePosixPath(name).is_absolute()
        and all(p not in {"", ".", ".."} for p in name.split("/")),
        "TUPLE_PATH_ESCAPE",
    )
    return name


def _hash(data):
    return hashlib.sha256(data).hexdigest()


class _Reader:
    def __init__(self, root):
        self.root = Path(root).absolute()
        _require(self.root.is_dir(), "FINAL_RUN_ROOT_MISSING")
        self.evidence = {}

    def path(self, value, *, directory=False):
        path = Path(value)
        if not path.is_absolute():
            path = self.root / _relative(str(value))
        _require(
            ".." not in path.parts and path.is_relative_to(self.root),
            "TUPLE_PATH_OUTSIDE_OWNED_RUN",
        )
        current = self.root
        for component in (None, *path.relative_to(self.root).parts):
            if component is not None:
                current /= component
            info = current.lstat()
            _require(
                not current.is_symlink()
                and not (
                    getattr(info, "st_file_attributes", 0)
                    & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
                ),
                "TUPLE_REPARSE_REFUSED",
            )
        _require(path.resolve().is_relative_to(self.root.resolve()), "TUPLE_PATH_ESCAPE")
        _require(path.is_dir() if directory else path.is_file(), "TUPLE_PATH_TYPE_INVALID")
        return path

    def read(self, value, role):
        path = self.path(value)
        _require(path.stat().st_size <= MAX_BYTES, "TUPLE_FILE_TOO_LARGE")
        raw = path.read_bytes()
        relative = path.relative_to(self.root).as_posix()
        previous = self.evidence.get(relative)
        ref = {"path": relative, "sha256": _hash(raw), "size": len(raw), "role": role}
        _require(
            previous is None
            or (previous["sha256"], previous["size"]) == (ref["sha256"], ref["size"]),
            "TUPLE_FILE_CHANGED_DURING_VALIDATION",
        )
        self.evidence[relative] = ref
        return raw

    def json(self, value, role):
        return dict(parse_strict_json(self.read(value, role)))

    def reference(self, ref, role):
        _require(isinstance(ref, dict) and type(ref.get("size")) is int, "TUPLE_REFERENCE_INVALID")
        raw = self.read(_relative(ref["path"]), role)
        _require(
            len(raw) == ref["size"] and _hash(raw) == ref.get("sha256"),
            "TUPLE_COMPONENT_HASH_MISMATCH:" + role,
        )
        return self.path(ref["path"])


def _manifest_rows(manifest):
    rows = manifest["files"]
    _require(
        type(rows) is list
        and bool(rows)
        and content_digest(rows) == manifest.get("content_sha256"),
        "TUPLE_MANIFEST_DIGEST_INVALID",
    )
    result = {}
    for row in rows:
        name = _relative(row["path"])
        _require(
            name.casefold() not in {k.casefold() for k in result}
            and type(row.get("size")) is int
            and row["size"] >= 0
            and re.fullmatch(r"[0-9a-f]{64}", str(row.get("sha256"))) is not None,
            "TUPLE_MANIFEST_ENTRY_INVALID",
        )
        result[name] = row
    return result


def _zip_members(path):
    """Inspect without extraction or executing wheel/plugin code."""
    with zipfile.ZipFile(path) as archive:
        infos = [i for i in archive.infolist() if not i.is_dir()]
        _require(
            len(infos) <= 10000 and sum(i.file_size for i in infos) <= MAX_BYTES,
            "TUPLE_ARCHIVE_LIMIT",
        )
        names = [_relative(i.filename) for i in infos]
        _require(
            len(set(n.casefold() for n in names)) == len(names), "TUPLE_ARCHIVE_DUPLICATE_MEMBER"
        )
        _require(
            all(not stat.S_ISLNK(i.external_attr >> 16) for i in infos),
            "TUPLE_ARCHIVE_LINK_REFUSED",
        )
        return {name: archive.read(name) for name in names}


# Reviewed pyproject.toml Hatch wheel layout. This is a source-path mapping,
# not an extension allowlist or permission to accept arbitrary wheel members.
WHEEL_PACKAGE_ROOT = "src/marvd_mcp"
WHEEL_FORCE_INCLUDE = {
    "plugin/marvd_mcp_v3.py": "marvd_mcp/plugin/marvd_mcp_v3.py",
    "plugin/marvd_mcp_dispatcher.py": "marvd_mcp/plugin/marvd_mcp_dispatcher.py",
}


def _wheel_package_files(wheel_files, source_rows):
    prefix = WHEEL_PACKAGE_ROOT + "/"
    source_by_member = {
        name.removeprefix(prefix): name for name in source_rows if name.startswith(prefix)
    }
    for source, destination in WHEEL_FORCE_INCLUDE.items():
        member = destination.removeprefix("marvd_mcp/")
        _require(source in source_rows, "TUPLE_WHEEL_FORCE_INCLUDE_SOURCE_MISSING")
        _require(
            member.casefold() not in {n.casefold() for n in source_by_member},
            "TUPLE_WHEEL_FORCE_INCLUDE_COLLISION",
        )
        source_by_member[member] = source
    package_files = {
        name.removeprefix("marvd_mcp/"): data
        for name, data in wheel_files.items()
        if name.startswith("marvd_mcp/")
    }
    _require(package_files and "__init__.py" in package_files, "TUPLE_WHEEL_PACKAGE_MISSING")
    _require(set(package_files) == set(source_by_member), "TUPLE_WHEEL_SOURCE_INVENTORY_MISMATCH")
    for name, data in package_files.items():
        ref = source_rows[source_by_member[name]]
        _require(
            len(data) == ref["size"] and _hash(data) == ref["sha256"],
            "TUPLE_WHEEL_SOURCE_MISMATCH:" + name,
        )
    return package_files


def _process(reader, base, stem):
    receipt = reader.json(base / (stem + ".log.process.json"), "installed_process_receipt")
    reader.read(base / (stem + ".log"), "installed_process_log")
    _require(
        type(receipt.get("returncode")) is int
        and receipt["returncode"] == 0
        and receipt.get("timed_out") is False
        and type(receipt.get("pid")) is int
        and receipt["pid"] > 0
        and not receipt.get("remaining_owned_children"),
        "TUPLE_INSTALLED_PROCESS_FAILED:" + stem,
    )
    return receipt


def validate_runtime_tuple(
    final_run_root,
    *,
    expected_source,
    runtime_path="RUNTIME_MANIFEST.json",
    install_receipt="installation/clean/clean-install.json",
    install_command=None,
):
    """Return FC-029 PASS/FAIL/UNQUALIFIED and original artifact hash references.

    No subprocess, import from the inspected environment, provisioning or native API
    is invoked. expected_source must be the caller's CURRENT trusted source_manifest.
    All bytes read are confined to the owned run, including its installed environment.
    An external build snapshot/python path in an old plan is provenance only, never
    followed. Missing evidence is UNQUALIFIED; contradictory evidence is FAIL.
    Multiple installation command attempts require an explicit relative install_command.
    """
    result = {
        "case_id": "FC-029",
        "status": "UNQUALIFIED",
        "passed": False,
        "scope": "offline_current_sealed_installed_tuple",
        "native_executed_now": False,
        "native_authenticity_verified": False,
        "runtime_fingerprint_origin": "expected_recorded_catalog_not_live_MD",
        "evidence": [],
        "limitations": [
            "Recorded process receipts are not cryptographic execution attestation; "
            "no fresh process or native MD operation is run by this validator."
        ],
    }
    reader = None
    try:
        reader = _Reader(final_run_root)
        source = reader.json("SOURCE_MANIFEST.json", "sealed_source")
        trusted_rows = _manifest_rows(expected_source)
        source_rows = _manifest_rows(source)
        require_same_content(expected_source, source)
        _require(
            re.fullmatch(r"[0-9a-f]{40,64}", str(source.get("source_commit"))) is not None,
            "TUPLE_SOURCE_COMMIT_INVALID",
        )
        inputs = reader.json("EXECUTION_INPUT_MANIFEST.json", "execution_inputs")
        input_rows = _manifest_rows(inputs)
        _require(
            all(input_rows.get(k) == v for k, v in trusted_rows.items()),
            "TUPLE_EXECUTION_SOURCE_MISMATCH",
        )
        for name, ref in input_rows.items():
            if name not in source_rows:
                reader.reference(ref, "sealed_external_input")
        _require("uv.lock" in source_rows, "TUPLE_LOCKFILE_MISSING")
        runtime = reader.json(runtime_path, "sealed_runtime")
        build = reader.json("CANDIDATE_BUILD.json", "candidate_build")
        wheel = reader.reference(runtime["wheel"], "wheel")
        portable = reader.reference(runtime["bundle"], "portable_plugin_bundle")
        deployment_path = reader.reference(runtime["deployment"], "deployment")
        clean = reader.json(install_receipt, "clean_install")
        _require(clean.get("status") == "passed", "TUPLE_CLEAN_INSTALL_REPORTED_FAILURE")
        base = reader.path(install_receipt).parent
        environment = reader.path(clean["environment"], directory=True)
        module = reader.path(clean["module_path"])
        _require(
            module.is_relative_to(environment)
            and module.name == "__init__.py"
            and module.parent.name == "marvd_mcp"
            and "site-packages" in module.relative_to(environment).parts,
            "TUPLE_SOURCE_CHECKOUT_IMPORT_REFUSED",
        )
        imported = runtime["import_observation"]
        _require(
            imported.get("installed") is True
            and reader.path(imported["module_path"]) == module
            and reader.path(imported["environment"], directory=True) == environment,
            "TUPLE_IMPORT_IDENTITY_MISMATCH",
        )
        rebuilt = runtime_manifest(
            source=source,
            inputs=inputs,
            wheel=wheel,
            bundle=portable,
            deployment=deployment_path,
            runtime_fingerprint=runtime["runtime_fingerprint"],
            import_observation=imported,
            root=reader.root,
        )
        # host_observation is intentionally an informational post-seal field in F09.
        _require(
            all(runtime.get(k) == v for k, v in rebuilt.items()), "TUPLE_RUNTIME_SEAL_MISMATCH"
        )
        _require(
            build.get("source_commit") == source["source_commit"]
            and build.get("wheel_sha256") == runtime["wheel"]["sha256"],
            "TUPLE_BUILD_IDENTITY_MISMATCH",
        )
        request = reader.json(base / "request.json", "installed_worker_request")
        _require(
            reader.path(request["base"], directory=True) == base
            and reader.path(request["environment"], directory=True) == environment,
            "TUPLE_WORKER_ENVIRONMENT_MISMATCH",
        )
        catalog_path = reader.path(request["runtime"])
        _require(
            catalog_path.relative_to(reader.root).as_posix() in input_rows,
            "TUPLE_RUNTIME_CATALOG_NOT_SEALED",
        )
        catalog = reader.json(catalog_path, "expected_runtime_catalog")
        fingerprint = runtime_fingerprint(catalog)
        _require(
            fingerprint is not None
            and fingerprint == runtime["runtime_fingerprint"] == clean.get("runtime_fingerprint"),
            "TUPLE_RUNTIME_FINGERPRINT_MISMATCH",
        )
        _require(
            clean.get("runtime_observation") == "provided_existing_manifest_not_live_MD",
            "TUPLE_RUNTIME_ORIGIN_UNSUPPORTED",
        )
        bundle_root = reader.path(clean["bundle_root"], directory=True)
        manifest_path = bundle_root / "manifest.json"
        manifest_bytes = reader.read(manifest_path, "installed_bundle_manifest")
        manifest = dict(parse_strict_json(manifest_bytes))
        _require(
            _hash(manifest_bytes) == clean.get("bundle_manifest_sha256")
            and manifest.get("files") == clean.get("bundle_files"),
            "TUPLE_PLUGIN_MANIFEST_MISMATCH",
        )
        for name, checksum in manifest["files"].items():
            raw = reader.read(bundle_root / _relative(name), "installed_plugin_file")
            _require(_hash(raw) == checksum, "TUPLE_PLUGIN_BYTES_MISMATCH:" + name)
        verify_bundle(bundle_root, clean["bundle_id"])
        profile = bundled_profile(manifest)
        _require(
            profile["version"] == 4 and tuple(profile["accepted_versions"]) == (4,),
            "TUPLE_CANDIDATE_PROFILE_REQUIRED",
        )
        deployment = reader.json(deployment_path, "deployment")
        _require(
            reader.path(clean["deployment_path"]) == deployment_path
            and clean["deployment_manifest_sha256"] == runtime["deployment"]["sha256"]
            and deployment["bundle_id"] == clean["bundle_id"]
            and reader.path(deployment["bundle_root"], directory=True) == bundle_root,
            "TUPLE_DEPLOYMENT_BINDING_MISMATCH",
        )
        _require(
            deployment.get("profile_version") == clean.get("profile_version") == 4
            and deployment.get("accepted_command_versions") == [4]
            and deployment["authority_root"] == profile["authority_root"],
            "TUPLE_DEPLOYMENT_PROFILE_MISMATCH",
        )
        config = reader.json(deployment["sidecar_path"], "installed_sidecar")
        _require(
            config == deployment["config"]
            and compute_config_digest(config) == deployment["config_sha256"],
            "TUPLE_CONFIG_MISMATCH",
        )
        _require(
            config["plugin_bundle_sha256"] == clean["bundle_id"], "TUPLE_CONFIG_PLUGIN_MISMATCH"
        )
        # Do not read config.secret_ref. Neither keys nor native receipts are needed.
        for kind, name, installed_hash_key in (
            ("bindings", "native_bindings.json", "native_bindings_sha256"),
            ("domain_profiles", "domain_profiles.json", "installed_domain_profiles_sha256"),
        ):
            path = reader.path(request[kind])
            _require(
                path.relative_to(reader.root).as_posix() in input_rows,
                "TUPLE_POLICY_NOT_SEALED:" + kind,
            )
            raw = reader.read(path, "sealed_" + kind)
            policy = dict(parse_strict_json(raw))
            _require(
                policy
                and _hash(raw)
                == request[kind + "_sha256"]
                == build[kind + "_sha256"]
                == clean[kind + "_sha256"],
                "TUPLE_MIXED_POLICY:" + kind,
            )
            installed_bytes = reader.read(bundle_root / name, "installed_" + kind)
            _require(
                installed_bytes == canonical_bytes(policy)
                and _hash(installed_bytes) == clean[installed_hash_key],
                "TUPLE_INSTALLED_POLICY_MISMATCH:" + kind,
            )
            if kind == "bindings":
                _require(
                    deployment.get("native_bindings") == policy,
                    "TUPLE_DEPLOYMENT_NATIVE_BINDINGS_MISMATCH",
                )
                _require(
                    all(
                        isinstance(b, dict) and b.get("runtime_fingerprint") == fingerprint
                        for b in policy.values()
                    ),
                    "TUPLE_BINDING_RUNTIME_MISMATCH",
                )
                _require(
                    type(config.get("profile_id")) is str
                    and bool(config["profile_id"])
                    and all(b.get("profile_id") == config["profile_id"] for b in policy.values()),
                    "TUPLE_BINDING_PROFILE_MISMATCH",
                )
        wrapper = reader.read(deployment["wrapper_path"], "installed_wrapper")
        _require(_hash(wrapper) == deployment["wrapper_sha256"], "TUPLE_WRAPPER_HASH_MISMATCH")
        from ..bundle import _wrapper_source

        _require(
            wrapper == _wrapper_source(reader.path(deployment["sidecar_path"]), clean["bundle_id"]),
            "TUPLE_WRAPPER_SOURCE_MISMATCH",
        )
        package = module.parent
        wheel_files = _zip_members(wheel)
        # Include every manifest-listed package resource, including documentation;
        # Hatch packages=["src/marvd_mcp"] does not filter to runtime extensions.
        package_files = _wheel_package_files(wheel_files, source_rows)
        installed_names = set()
        for path in package.rglob("*"):
            reader.path(path, directory=path.is_dir())
            if path.is_file() and "__pycache__" not in path.relative_to(package).parts:
                installed_names.add(path.relative_to(package).as_posix())
        _require(
            installed_names == set(package_files), "TUPLE_INSTALLED_PACKAGE_INVENTORY_MISMATCH"
        )
        server_files = {}
        for name, data in package_files.items():
            installed_bytes = reader.read(package / name, "installed_package_file")
            _require(installed_bytes == data, "TUPLE_INSTALLED_WHEEL_BYTES_MISMATCH:" + name)
            if not name.startswith("plugin/") and name.endswith((".py", ".json")):
                server_files[name] = _hash(data)
        _require(
            _hash(reader.read(module, "installed_import")) == clean["module_sha256"],
            "TUPLE_IMPORTED_MODULE_HASH_MISMATCH",
        )
        server_digest = digest(server_files)
        _require(
            server_digest
            == clean["server_bundle_sha256"]
            == manifest["server_bundle_sha256"]
            == config["server_bundle_sha256"],
            "TUPLE_SERVER_BUNDLE_MISMATCH",
        )
        # Plugin code is independently tied to wheel resources, not just a self-hashed manifest.
        generated = {
            "__init__.py": b'"""Immutable MD bridge bundle."""\n',
            "adapters/__init__.py": b'"""Reviewed native adapters."""\n',
            "presets/__init__.py": b'"""Reviewed option metadata."""\n',
        }
        for name in manifest["files"]:
            if name in generated:
                _require(
                    reader.read(bundle_root / name, "generated_plugin_file") == generated[name],
                    "TUPLE_GENERATED_PLUGIN_MISMATCH",
                )
                continue
            if name in {"native_bindings.json", "domain_profiles.json"}:
                continue
            wheel_name = (
                "plugin/" + name if name in {"marvd_mcp_v3.py", "marvd_mcp_dispatcher.py"} else name
            )
            _require(
                wheel_name in package_files
                and reader.read(bundle_root / name, "installed_plugin_file")
                == package_files[wheel_name],
                "TUPLE_PLUGIN_WHEEL_MISMATCH:" + name,
            )
        _require(
            config["shared_codec_sha256"] == _hash(package_files["shared/codec.py"]),
            "TUPLE_SHARED_CODEC_MISMATCH",
        )
        archived = _zip_members(portable)
        expected_members = {"bundle/" + n for n in manifest["files"]} | {
            "bundle/manifest.json",
            "install-recipe.json",
        }
        _require(
            set(archived) == expected_members
            and archived["bundle/manifest.json"] == manifest_bytes,
            "TUPLE_PORTABLE_BUNDLE_CLOSURE_MISMATCH",
        )
        for name in manifest["files"]:
            _require(
                _hash(archived["bundle/" + name]) == manifest["files"][name],
                "TUPLE_PORTABLE_PLUGIN_MISMATCH",
            )
        recipe = dict(parse_strict_json(archived["install-recipe.json"]))
        summary = reader.json(base.parent / "relocated-reinstall.json", "installation_summary")
        _require(summary.get("status") == "passed", "TUPLE_INSTALLATION_REPORTED_FAILURE")
        plan = summary["inputs"]
        _require(
            plan["source_commit"] == source["source_commit"]
            and plan["lockfile_sha256"] == source_rows["uv.lock"]["sha256"]
            and plan["wheel_sha256"] == runtime["wheel"]["sha256"]
            and plan["build_result_sha256"]
            == _hash(reader.read("CANDIDATE_BUILD.json", "candidate_build")),
            "TUPLE_INSTALL_PLAN_IDENTITY_MISMATCH",
        )
        for key in ("bindings_sha256", "domain_profiles_sha256"):
            _require(plan[key] == request[key] == recipe[key], "TUPLE_INSTALL_PLAN_POLICY_MISMATCH")
        _require(
            plan["runtime_manifest_sha256"]
            == _hash(reader.read(catalog_path, "expected_runtime_catalog"))
            == recipe["runtime_manifest_sha256"]
            and recipe["wheel_sha256"] == runtime["wheel"]["sha256"]
            and recipe["profile_version"] == 4
            and recipe["register"] is False,
            "TUPLE_INSTALL_RECIPE_MISMATCH",
        )
        _require(
            any(item == clean for item in summary.get("installs", [])),
            "TUPLE_INSTALL_REPORT_MISMATCH",
        )
        for stem in ("venv", "pip", "worker"):
            _process(reader, base, stem)
        smoke = reader.json(base / "installed-stdio-smoke.json", "installed_stdio_receipt")
        _require(smoke.get("status") == "passed", "TUPLE_STDIO_REPORTED_FAILURE")
        _require(
            type(smoke["initialize"]["protocolVersion"]) is str
            and bool(smoke["initialize"]["protocolVersion"])
            and type(smoke["initialize"]["serverInfo"]["name"]) is str
            and bool(smoke["initialize"]["serverInfo"]["name"])
            and type(smoke["tools"]) is list
            and all(type(t) is str for t in smoke["tools"])
            and {"md_status", "md_scene_inspect", "md_plan_apply"} <= set(smoke["tools"]),
            "TUPLE_INSTALLED_STDIO_INCOMPLETE",
        )
        status = smoke["status_response"]
        _require(
            status.get("isError") is False
            and status["structuredContent"]["status"] == "ok"
            and status["structuredContent"]["capability_id"] == "local.status"
            and any(
                r.get("uri") == "md://status" and bool(r.get("text"))
                for r in smoke["read"]["contents"]
            ),
            "TUPLE_INSTALLED_STDIO_SEMANTICS_FAILED",
        )
        for resource in smoke["read"]["contents"]:
            if resource.get("uri") == "md://status":
                parse_strict_json(resource["text"])
        if install_command is None:
            attempts = list((reader.root / "commands/clean-install").glob("*/result.json"))
            _require(len(attempts) == 1, "TUPLE_EXPLICIT_INSTALL_COMMAND_REQUIRED")
            install_command = attempts[0]
        command = reader.json(install_command, "clean_install_command")
        _require(
            type(command.get("returncode")) is int
            and command["returncode"] == 0
            and command.get("started_at")
            and command.get("finished_at"),
            "TUPLE_INSTALL_COMMAND_FAILED",
        )
        argv = command["argv"]

        def option(name):
            _require(argv.count(name) == 1, "TUPLE_COMMAND_OPTION_INVALID:" + name)
            return reader.path(argv[argv.index(name) + 1], directory=name == "--output-root")

        _require(
            "--execute" in argv
            and option("--build-result") == reader.path("CANDIDATE_BUILD.json")
            and option("--runtime-manifest") == catalog_path
            and option("--bindings") == reader.path(request["bindings"])
            and option("--domain-profiles") == reader.path(request["domain_profiles"])
            and option("--output-root") == base.parent,
            "TUPLE_INSTALL_COMMAND_INPUT_MISMATCH",
        )
        output = reader.reference(command["stdout"], "install_command_stdout")
        reader.reference(command["stderr"], "install_command_stderr")
        emitted = reader.json(output, "install_command_stdout")
        _require(
            emitted.get("inputs") == plan and any(r == clean for r in emitted.get("installs", [])),
            "TUPLE_INSTALL_COMMAND_RECEIPT_MISMATCH",
        )
        result.update(
            status="PASS",
            passed=True,
            candidate_id=runtime["candidate_id"],
            source_content_manifest_sha256=source["content_sha256"],
            execution_inputs_sha256=inputs["content_sha256"],
            runtime_fingerprint=fingerprint,
            tested_source_commit=source["source_commit"],
            current_source_commit=expected_source.get("source_commit"),
            installed_environment=str(environment),
            evidence_origin="existing_installation_artifact_readback",
            fresh_process_executed_now=False,
        )
    except FileNotFoundError as error:
        result.update(status="UNQUALIFIED", reason="TUPLE_EVIDENCE_MISSING", detail=str(error))
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        OSError,
        zipfile.BadZipFile,
    ) as error:
        result.update(status="FAIL", reason=str(error), error_type=type(error).__name__)
    finally:
        if reader is not None:
            result["evidence"] = list(reader.evidence.values())
    return result

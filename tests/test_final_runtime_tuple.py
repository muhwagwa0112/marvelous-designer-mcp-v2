"""FC-029 validator fixtures are synthetic; only actual install roots qualify reporting."""

import hashlib
import json
import zipfile
from copy import deepcopy
from pathlib import Path

import pytest

from marvd_mcp.contracts import runtime_fingerprint
from marvd_mcp.qualification.runtime_tuple import validate_runtime_tuple
from marvd_mcp.qualification.source_identity import (
    content_digest,
    execution_inputs,
    runtime_manifest,
)
from marvd_mcp.shared.codec import canonical_bytes, digest
from marvd_mcp.shared.config_codec import compute_config_digest


@pytest.fixture
def installed(tmp_path, request):
    root = tmp_path / "owned run"
    base = root / "installation/clean"
    env = base / "venv"
    package = env / "Lib/site-packages/marvd_mcp"

    def data(path, raw):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return path

    def document(path, value):
        return data(path, json.dumps(value, indent=2).encode())

    def ref(path):
        return {
            "path": path.relative_to(root).as_posix(),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "size": path.stat().st_size,
        }

    required = (
        "shared/codec.py",
        "shared/config_codec.py",
        "shared/bootstrap.py",
        "shared/protocol.py",
        "ipc_v3.py",
        "state/db.py",
        "state/coordinator.py",
        "state/prepared.py",
        "results.py",
        "contracts/model.py",
        "contracts/return_rules.py",
        "docs_api/types.py",
    )
    wheel_files = {name: ("# synthetic source " + name + "\n").encode() for name in required}
    wheel_files.update(
        {
            "__init__.py": b"# synthetic installed package\n",
            "server.py": b"# server\n",
            "geometry/INTEGRATION.md": b"# geometry contract\r\n",
            "state/INTEGRATION.md": b"# state contract\n",
            "plugin/marvd_mcp_v3.py": b"# synthetic plugin\n",
            "plugin/marvd_mcp_dispatcher.py": b"# synthetic dispatcher\n",
        }
    )
    source_files = []
    for name, raw in wheel_files.items():
        data(package / name, raw)
        source_files.append(
            {
                "path": name if name.startswith("plugin/") else "src/marvd_mcp/" + name,
                "sha256": hashlib.sha256(raw).hexdigest(),
                "size": len(raw),
            }
        )
    lock = b"synthetic pinned lock\n"
    source_files.append(
        {"path": "uv.lock", "sha256": hashlib.sha256(lock).hexdigest(), "size": len(lock)}
    )
    source = {
        "schema_version": 1,
        "source_commit": "a" * 40,
        "files": sorted(source_files, key=lambda r: r["path"]),
        "working_tree_dirty": False,
    }
    source["content_sha256"] = content_digest(source["files"])
    document(root / "SOURCE_MANIFEST.json", source)
    catalog = {
        "md_build": "synthetic-test",
        "python_abi": "cpython-311",
        "plugin_hash": "b" * 64,
        "option_types": [],
        "modules": {
            "pattern_api": {
                "functions": [
                    {"name": "GetPatternCount", "signatures": ["GetPatternCount() -> int"]}
                ]
            }
        },
    }
    fp = runtime_fingerprint(catalog)
    bindings = {
        "api.pattern_api.GetPatternCount": {
            "kind": "api",
            "runtime_fingerprint": fp,
            "profile_id": getattr(request, "param", "final-candidate"),
        }
    }
    domains = {"recipe": {"test_profile": {"native_unit": "mm"}}}
    catalog_path = document(root / "execution-inputs/runtime.json", catalog)
    bindings_path = document(root / "execution-inputs/bindings.json", bindings)
    domains_path = document(root / "execution-inputs/domain-profiles.json", domains)
    inputs = execution_inputs(source, [ref(p) for p in (catalog_path, bindings_path, domains_path)])
    document(root / "EXECUTION_INPUT_MANIFEST.json", inputs)
    server_digest = digest(
        {
            n: hashlib.sha256(v).hexdigest()
            for n, v in wheel_files.items()
            if not n.startswith("plugin/") and n.endswith((".py", ".json"))
        }
    )
    bundle = base / "candidate/bundles/test"
    plugin_files = {n: wheel_files[n] for n in required}
    plugin_files.update(
        {
            "marvd_mcp_v3.py": wheel_files["plugin/marvd_mcp_v3.py"],
            "marvd_mcp_dispatcher.py": wheel_files["plugin/marvd_mcp_dispatcher.py"],
            "__init__.py": b'"""Immutable MD bridge bundle."""\n',
            "native_bindings.json": canonical_bytes(bindings),
            "domain_profiles.json": canonical_bytes(domains),
        }
    )
    for name, raw in plugin_files.items():
        data(bundle / name, raw)
    manifest = {
        "schema_version": 1,
        "protocol_version": 3,
        "server_bundle_sha256": server_digest,
        "profile": {
            "version": 4,
            "accepted_command_versions": [4],
            "title": "MarvD MCP Final Candidate",
            "authority_root": str(base / "authority"),
        },
        "files": {n: hashlib.sha256(v).hexdigest() for n, v in plugin_files.items()},
    }
    data(bundle / "manifest.json", canonical_bytes(manifest))
    bid = digest(manifest)
    state = base / "candidate/states/test/v3"
    state.mkdir(parents=True)
    config = {
        "schema_version": 1,
        "protocol_version": 3,
        "profile_id": "final-candidate",
        "state_root": str(state),
        "artifact_roots": [str(root / "exports")],
        "secret_ref": "file:" + str(state / "secret-v3.bin"),
        "server_bundle_sha256": server_digest,
        "plugin_bundle_sha256": bid,
        "shared_codec_sha256": hashlib.sha256(wheel_files["shared/codec.py"]).hexdigest(),
    }
    sidecar = document(base / "candidate/deployments/test/bridge-v3.json", config)
    from marvd_mcp.bundle import _wrapper_source

    wrapper = data(bundle / "dispatch_v3.py", _wrapper_source(sidecar, bid))
    deployment = {
        "profile_version": 4,
        "accepted_command_versions": [4],
        "authority_root": str(base / "authority"),
        "bundle_id": bid,
        "bundle_root": str(bundle),
        "config": config,
        "config_sha256": compute_config_digest(config),
        "sidecar_path": str(sidecar),
        "native_bindings": bindings,
        "wrapper_path": str(wrapper),
        "wrapper_sha256": ref(wrapper)["sha256"],
    }
    deployed = document(base / "candidate/deployments/test/deployment.json", deployment)
    wheel = root / "install/test.whl"
    wheel.parent.mkdir()
    with zipfile.ZipFile(wheel, "w") as z:
        for name, raw in wheel_files.items():
            z.writestr("marvd_mcp/" + name, raw)
    build = {
        "source_commit": source["source_commit"],
        "wheel_sha256": ref(wheel)["sha256"],
        "bindings_sha256": ref(bindings_path)["sha256"],
        "domain_profiles_sha256": ref(domains_path)["sha256"],
    }
    document(root / "CANDIDATE_BUILD.json", build)
    request = {
        "base": str(base),
        "environment": str(env),
        "runtime": str(catalog_path),
        "bindings": str(bindings_path),
        "domain_profiles": str(domains_path),
        "bindings_sha256": build["bindings_sha256"],
        "domain_profiles_sha256": build["domain_profiles_sha256"],
    }
    document(base / "request.json", request)
    clean = {
        "status": "passed",
        "environment": str(env),
        "module_path": str(package / "__init__.py"),
        "module_sha256": ref(package / "__init__.py")["sha256"],
        "server_bundle_sha256": server_digest,
        "runtime_fingerprint": fp,
        "runtime_observation": "provided_existing_manifest_not_live_MD",
        "bindings_sha256": build["bindings_sha256"],
        "domain_profiles_sha256": build["domain_profiles_sha256"],
        "native_bindings_sha256": ref(bundle / "native_bindings.json")["sha256"],
        "installed_domain_profiles_sha256": ref(bundle / "domain_profiles.json")["sha256"],
        "bundle_id": bid,
        "bundle_manifest_sha256": ref(bundle / "manifest.json")["sha256"],
        "bundle_files": manifest["files"],
        "bundle_root": str(bundle),
        "deployment_path": str(deployed),
        "deployment_manifest_sha256": ref(deployed)["sha256"],
        "profile_version": 4,
    }
    document(base / "clean-install.json", clean)
    plan = {
        **build,
        "lockfile_sha256": source_files[-1]["sha256"],
        "runtime_manifest_sha256": ref(catalog_path)["sha256"],
        "build_result_sha256": ref(root / "CANDIDATE_BUILD.json")["sha256"],
    }
    recipe = {
        "profile_version": 4,
        "register": False,
        **{
            k: plan[k]
            for k in (
                "wheel_sha256",
                "runtime_manifest_sha256",
                "bindings_sha256",
                "domain_profiles_sha256",
            )
        },
    }
    portable = root / "installation/candidate-bundle.zip"
    with zipfile.ZipFile(portable, "w") as z:
        for name, raw in plugin_files.items():
            z.writestr("bundle/" + name, raw)
        z.writestr("bundle/manifest.json", canonical_bytes(manifest))
        z.writestr("install-recipe.json", json.dumps(recipe))
    runtime = runtime_manifest(
        source=source,
        inputs=inputs,
        wheel=wheel,
        bundle=portable,
        deployment=deployed,
        runtime_fingerprint=fp,
        import_observation={
            "installed": True,
            "module_path": clean["module_path"],
            "environment": str(env),
        },
        root=root,
    )
    runtime["host_observation"] = "NOT_RUN; expected catalog, no live MD"
    document(root / "RUNTIME_MANIFEST.json", runtime)
    for stem in ("venv", "pip", "worker"):
        data(base / (stem + ".log"), b"synthetic process log\n")
        document(
            base / (stem + ".log.process.json"), {"pid": 42, "returncode": 0, "timed_out": False}
        )
    smoke = {
        "status": "passed",
        "initialize": {
            "protocolVersion": "2025-11-25",
            "serverInfo": {"name": "marvelous-designer-v2"},
        },
        "tools": ["md_status", "md_scene_inspect", "md_plan_apply"],
        "status_response": {
            "isError": False,
            "structuredContent": {"status": "ok", "capability_id": "local.status"},
        },
        "read": {"contents": [{"uri": "md://status", "text": "{}"}]},
    }
    document(base / "installed-stdio-smoke.json", smoke)
    summary = {"status": "passed", "inputs": plan, "installs": [clean]}
    document(root / "installation/relocated-reinstall.json", summary)
    cmdroot = root / "commands/clean-install/attempt"
    out = document(cmdroot / "stdout.log", summary)
    err = data(cmdroot / "stderr.log", b"")
    argv = ["external-python-not-read", "external-script-not-read", "--execute"]
    for key, value in (
        ("--build-result", root / "CANDIDATE_BUILD.json"),
        ("--runtime-manifest", catalog_path),
        ("--bindings", bindings_path),
        ("--domain-profiles", domains_path),
        ("--output-root", base.parent),
    ):
        argv.extend((key, str(value)))
    document(
        cmdroot / "result.json",
        {
            "argv": argv,
            "returncode": 0,
            "started_at": "2026-09-26T00:00:00Z",
            "finished_at": "2026-09-26T00:01:00Z",
            "stdout": ref(out),
            "stderr": ref(err),
        },
    )
    return SimpleFixture(root, source, base, bundle, package, document)


class SimpleFixture:
    def __init__(self, root, source, base, bundle, package, write):
        self.root, self.source, self.base, self.bundle, self.package, self.write = (
            root,
            source,
            base,
            bundle,
            package,
            write,
        )

    def run(self, **kwargs):
        return validate_runtime_tuple(self.root, expected_source=self.source, **kwargs)

    def edit(self, path, **changes):
        value = json.loads(path.read_text())
        value.update(changes)
        self.write(path, value)


def test_fc029_complete_trusted_fixture_validates_bytes_not_native_claim(installed):
    result = installed.run()
    assert result["status"] == "PASS", result
    assert result["case_id"] == "FC-029" and result["evidence"]
    assert (
        result["native_executed_now"] is False and result["native_authenticity_verified"] is False
    )


@pytest.mark.parametrize(
    "installed", ["final", "animation-final", "candidate", None], indirect=True
)
def test_fc029_self_consistent_foreign_binding_namespace_is_rejected(installed):
    # All fixture manifests/hashes agree; only sidecar/binding namespace differs.
    result = installed.run()
    assert result["status"] == "FAIL"
    assert result["reason"] == "TUPLE_BINDING_PROFILE_MISMATCH"


def test_fc029_wrong_current_source_rejected(installed):
    source = deepcopy(installed.source)
    source["files"][0]["sha256"] = "0" * 64
    source["content_sha256"] = content_digest(source["files"])
    result = validate_runtime_tuple(installed.root, expected_source=source)
    assert result["status"] == "FAIL" and "RESEAL_REQUIRED" in result["reason"]


@pytest.mark.parametrize(
    "fault",
    [
        "binding",
        "domain_profile",
        "installed_module",
        "plugin",
        "runtime",
        "module_hash",
        "checkout",
        "escape",
        "command",
        "stdio",
        "bool_exit",
        "extra_module",
    ],
)
def test_fc029_mixed_or_invalid_actual_evidence_cannot_pass(installed, tmp_path, fault):
    f = installed
    if fault == "binding":
        f.edit(f.base / "request.json", bindings_sha256="0" * 64)
    elif fault == "domain_profile":
        (f.bundle / "domain_profiles.json").write_bytes(b'{}')
    elif fault == "installed_module":
        (f.package / "server.py").write_bytes(b"changed")
    elif fault == "plugin":
        (f.bundle / "marvd_mcp_v3.py").write_bytes(b"changed")
    elif fault == "runtime":
        f.edit(f.base / "clean-install.json", runtime_fingerprint="different")
    elif fault == "module_hash":
        f.edit(f.base / "clean-install.json", module_sha256="0" * 64)
    elif fault == "checkout":
        path = f.root / "source/src/marvd_mcp/__init__.py"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"source")
        f.edit(f.base / "clean-install.json", module_path=str(path))
    elif fault == "escape":
        f.edit(f.base / "clean-install.json", module_path=str(tmp_path / "outside.py"))
    elif fault == "command":
        f.edit(f.root / "commands/clean-install/attempt/result.json", returncode=1)
    elif fault == "bool_exit":
        f.edit(f.base / "worker.log.process.json", returncode=False)
    elif fault == "stdio":
        f.edit(f.base / "installed-stdio-smoke.json", tools=[])
    elif fault == "extra_module":
        (f.package / "injected.py").write_bytes(b"extra")
    assert f.run()["status"] == "FAIL"


def test_fc029_missing_worker_evidence_is_unqualified(installed):
    (installed.base / "worker.log.process.json").unlink()
    assert installed.run()["status"] == "UNQUALIFIED"


def test_fc029_reference_traversal_rejected_before_read(installed):
    path = installed.root / "RUNTIME_MANIFEST.json"
    value = json.loads(path.read_text())
    value["wheel"]["path"] = "../outside.whl"
    installed.write(path, value)
    assert "PATH_ESCAPE" in installed.run()["reason"]


def test_fc029_self_consistent_resealed_source_cannot_omit_a_wheel_module(installed):
    f = installed
    added = {"path": "src/marvd_mcp/new_runtime.py", "sha256": "a" * 64, "size": 10}
    f.source["files"].append(added)
    f.source["content_sha256"] = content_digest(f.source["files"])
    f.write(f.root / "SOURCE_MANIFEST.json", f.source)
    inputs = json.loads((f.root / "EXECUTION_INPUT_MANIFEST.json").read_text())
    inputs["files"].append(added)
    inputs["content_sha256"] = content_digest(inputs["files"])
    f.write(f.root / "EXECUTION_INPUT_MANIFEST.json", inputs)
    value = json.loads((f.root / "RUNTIME_MANIFEST.json").read_text())
    value["source_content_manifest_sha256"] = f.source["content_sha256"]
    value["execution_inputs_sha256"] = inputs["content_sha256"]
    value["candidate_id"] = content_digest(
        {k: v for k, v in value.items() if k not in {"candidate_id", "host_observation"}}
    )
    f.write(f.root / "RUNTIME_MANIFEST.json", value)
    assert f.run()["reason"] == "TUPLE_WHEEL_SOURCE_INVENTORY_MISMATCH"


def test_fc029_reported_install_failure_is_not_overridden_by_matching_hashes(installed):
    installed.edit(installed.root / "installation/relocated-reinstall.json", status="failed")
    assert installed.run()["reason"] == "TUPLE_INSTALLATION_REPORTED_FAILURE"


@pytest.mark.parametrize("name", ["new/INTEGRATION.md", "data/new-runtime.json"])
def test_every_manifest_package_file_is_required_in_wheel(installed, name):
    f = installed
    added = {"path": "src/marvd_mcp/" + name, "sha256": "c" * 64, "size": 10}
    f.source["files"].append(added)
    f.source["content_sha256"] = content_digest(f.source["files"])
    f.write(f.root / "SOURCE_MANIFEST.json", f.source)
    inputs = json.loads((f.root / "EXECUTION_INPUT_MANIFEST.json").read_text())
    inputs["files"].append(added)
    inputs["content_sha256"] = content_digest(inputs["files"])
    f.write(f.root / "EXECUTION_INPUT_MANIFEST.json", inputs)
    runtime = json.loads((f.root / "RUNTIME_MANIFEST.json").read_text())
    runtime.update(
        source_content_manifest_sha256=f.source["content_sha256"],
        execution_inputs_sha256=inputs["content_sha256"],
    )
    runtime["candidate_id"] = content_digest(
        {k: v for k, v in runtime.items() if k not in {"candidate_id", "host_observation"}}
    )
    f.write(f.root / "RUNTIME_MANIFEST.json", runtime)
    result = f.run()
    assert result["status"] == "FAIL"
    assert result["reason"] == "TUPLE_WHEEL_SOURCE_INVENTORY_MISMATCH"


def test_reviewed_wheel_layout_matches_actual_hatch_config():
    import tomllib

    from marvd_mcp.qualification.runtime_tuple import WHEEL_FORCE_INCLUDE, WHEEL_PACKAGE_ROOT

    config = tomllib.loads(
        (Path(__file__).resolve().parents[1] / 'pyproject.toml').read_text(encoding='utf-8')
    )
    wheel = config['tool']['hatch']['build']['targets']['wheel']
    assert wheel['packages'] == [WHEEL_PACKAGE_ROOT]
    assert wheel['force-include'] == WHEEL_FORCE_INCLUDE


@pytest.mark.parametrize(
    'fault',
    [
        None,
        'extra',
        'tampered_md',
        'tampered_code',
        'missing_doc',
        'force_source',
        'duplicate',
        'escape',
    ],
)
def test_exact_manifest_wheel_resources_and_archive_checks(installed, tmp_path, fault):
    from marvd_mcp.qualification.runtime_tuple import (
        TupleInvalid,
        _manifest_rows,
        _wheel_package_files,
        _zip_members,
    )

    path = installed.root / 'install/test.whl'
    members = _zip_members(path)
    rows = _manifest_rows(installed.source)
    assert (
        'marvd_mcp/geometry/INTEGRATION.md' in members
        and 'marvd_mcp/state/INTEGRATION.md' in members
    )
    if fault == 'extra':
        members['marvd_mcp/injected.md'] = b'unlisted'
    if fault == 'tampered_md':
        members['marvd_mcp/geometry/INTEGRATION.md'] = b'tampered'
    if fault == 'tampered_code':
        members['marvd_mcp/server.py'] = b'tampered'
    if fault == 'missing_doc':
        members.pop('marvd_mcp/state/INTEGRATION.md')
    if fault == 'force_source':
        rows.pop('plugin/marvd_mcp_v3.py')
    target = tmp_path / 'members.whl'
    with zipfile.ZipFile(target, 'w') as archive:
        for name, data in members.items():
            archive.writestr(name, data)
        # Generated wheel metadata remains outside source package membership.
        archive.writestr('marvd_mcp-3.0.0a1.dist-info/METADATA', b'Name: marvd-mcp\n')
        if fault == 'duplicate':
            with pytest.warns(UserWarning):
                archive.writestr('marvd_mcp/server.py', b'duplicate')
        if fault == 'escape':
            archive.writestr('marvd_mcp/../escape.py', b'escape')
    if fault is None:
        observed = _wheel_package_files(_zip_members(target), rows)
        assert observed['geometry/INTEGRATION.md'] == members['marvd_mcp/geometry/INTEGRATION.md']
        assert observed['state/INTEGRATION.md'] == members['marvd_mcp/state/INTEGRATION.md']
        assert observed['server.py'] == members['marvd_mcp/server.py']
    else:
        with pytest.raises(TupleInvalid):
            _wheel_package_files(_zip_members(target), rows)


def test_installed_package_document_bytes_are_checked(installed):
    (installed.package / 'geometry/INTEGRATION.md').write_bytes(b'tampered installed document')
    result = installed.run()
    assert (
        result['status'] == 'FAIL'
        and result['reason'] == 'TUPLE_INSTALLED_WHEEL_BYTES_MISMATCH:geometry/INTEGRATION.md'
    )

"""Offline generated-wrapper regression; no MD, native API, install or subprocesses."""

import hashlib
import json
import os
import runpy
import sys
from pathlib import Path

import pytest

from marvd_mcp.bundle import _source_files, _wrapper_source
from marvd_mcp.shared.bootstrap import bootstrap_probe, observe_process_identity
from marvd_mcp.shared.codec import canonical_bytes, digest

REPO = Path(__file__).resolve().parents[1]
SENSITIVE = "secret-argument-token-must-not-appear"


@pytest.fixture
def make_wrapper(tmp_path):
    names = []

    def make(entry=None, extra_files=None):
        # Real production dependencies and (when entry=None) real plugin main.
        # Final-candidate dependency set includes ipc_files/ipc_v4; legacy bundle
        # omissions must not turn this pre-receipt-main case into an import case.
        files, server_hash = _source_files(REPO, profile_version=4)
        files["native_bindings.json"] = canonical_bytes({})
        files.update(extra_files or {})
        if entry is not None:
            files["marvd_mcp_v3.py"] = entry.encode()
        manifest = {
            "schema_version": 1,
            "protocol_version": 3,
            "server_bundle_sha256": server_hash,
            "files": {name: hashlib.sha256(raw).hexdigest() for name, raw in files.items()},
        }
        bundle_id = digest(manifest)
        root = tmp_path / bundle_id
        root.mkdir()
        for name, raw in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        (root / "manifest.json").write_bytes(canonical_bytes(manifest))
        anchor = tmp_path / "deployment"
        anchor.mkdir(exist_ok=True)
        sidecar = anchor / "bridge-v3.json"
        wrapper = root / "dispatch_v3.py"
        wrapper.write_bytes(_wrapper_source(sidecar, bundle_id))
        name = "_marvd_v3_" + bundle_id
        names.append(name)
        return wrapper, sidecar, bundle_id, name

    yield make
    for name in list(sys.modules):
        if any(name == prefix or name.startswith(prefix + ".") for prefix in names):
            sys.modules.pop(name, None)


def record(sidecar, bundle_id):
    path = sidecar.parent / "bootstrap-diagnostics" / (bundle_id + ".json")
    raw = path.read_bytes()
    assert len(raw) <= 4096
    assert SENSITIVE.encode() not in raw
    value = json.loads(raw)
    assert value["kind"] == "unsigned_bootstrap_diagnostic"
    assert value["authoritative"] is False
    assert "signature" not in value
    assert value["pid"] == os.getpid()
    assert set(value) == {
        "schema_version",
        "kind",
        "authoritative",
        "bundle_id",
        "pid",
        "process",
        "events",
    }
    for event in value["events"]:
        assert set(event) <= {"stage", "time_ns", "exception_type"}
    assert not list(path.parent.glob("*.tmp"))
    return value


ENTRY = '''from .shared.bootstrap import observe_process_identity
CALLS = 0
ERROR = ValueError("secret-argument-token-must-not-appear")
def main(*args):
    global CALLS
    CALLS += 1
    {operation}
'''


@pytest.mark.skipif(os.name != "nt", reason="Windows MAX_PATH host contract")
def test_long_member_is_verified_by_wrapper_and_host(make_wrapper, monkeypatch):
    from marvd_mcp.shared.bootstrap import BootstrapMismatch, verify_bundle

    relative = "/".join(["dependencies", "qt", "distribution" * 8, "licenses", "license" * 15])
    wrapper, _, bid, _ = make_wrapper(
        ENTRY.format(operation="return None"), {relative: b"sealed license"}
    )
    member = wrapper.parent / relative
    assert len(str(member)) >= 260
    native_open = Path.open

    def legacy_host_open(path, *args, **kwargs):
        if len(str(path)) >= 260 and not str(path).startswith("\\\\?\\"):
            raise FileNotFoundError(str(path))
        return native_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", legacy_host_open)
    runpy.run_path(str(wrapper))
    assert relative in verify_bundle(wrapper.parent, bid)["files"]
    with native_open(member, "wb") as stream:
        stream.write(b"changed")
    with pytest.raises(BootstrapMismatch, match="BUNDLE_FILE_MISMATCH"):
        verify_bundle(wrapper.parent, bid)
    with pytest.raises(RuntimeError, match="Bundle file mismatch"):
        runpy.run_path(str(wrapper))


def test_main_once_return_bounded_snapshot_and_actual_process(make_wrapper):
    wrapper, sidecar, bid, name = make_wrapper(ENTRY.format(operation="return None"))
    runpy.run_path(str(wrapper))
    assert sys.modules[name + ".marvd_mcp_v3"].CALLS == 1
    value = record(sidecar, bid)
    assert [e["stage"] for e in value["events"]] == [
        "wrapper_entry",
        "bundle_verified",
        "entry_imported",
        "main_start",
        "main_return",
    ]
    actual = observe_process_identity(os.getpid())
    assert value["process"] == {
        k: actual[k] for k in ("pid", "process_created_at", "executable_identity")
    }
    runpy.run_path(str(wrapper))
    assert sys.modules[name + ".marvd_mcp_v3"].CALLS == 2  # once per invocation
    assert len(record(sidecar, bid)["events"]) == 5  # replace, never append forever
    assert len(list((sidecar.parent / "bootstrap-diagnostics").iterdir())) == 1
    assert not (sidecar.parent / "bridge-v3.json.bootstrap").exists()


def test_main_exception_object_and_traceback_preserved(make_wrapper):
    wrapper, sidecar, bid, name = make_wrapper(ENTRY.format(operation="raise ERROR"))
    with pytest.raises(ValueError) as caught:
        runpy.run_path(str(wrapper))
    entry = sys.modules[name + ".marvd_mcp_v3"]
    assert caught.value is entry.ERROR
    assert entry.CALLS == 1
    tb = caught.value.__traceback__
    while tb.tb_next:
        tb = tb.tb_next
    assert tb.tb_frame.f_code.co_name == "main"
    assert Path(tb.tb_frame.f_code.co_filename) == wrapper.parent / "marvd_mcp_v3.py"
    assert record(sidecar, bid)["events"][-1] == {
        "stage": "main_start",
        "exception_type": "ValueError",
        "time_ns": record(sidecar, bid)["events"][-1]["time_ns"],
    }


def test_entry_import_error_records_actual_stage(make_wrapper):
    wrapper, sidecar, bid, name = make_wrapper(f'raise ImportError({SENSITIVE!r})\n')
    with pytest.raises(ImportError, match=SENSITIVE):
        runpy.run_path(str(wrapper))
    assert name + ".marvd_mcp_v3" not in sys.modules
    events = record(sidecar, bid)["events"]
    assert [e["stage"] for e in events] == ["wrapper_entry", "bundle_verified", "entry_import"]
    assert events[-1]["exception_type"] == "ImportError"


@pytest.mark.parametrize("corrupt", ["manifest", "entry"])
def test_rejected_bundle_not_imported(make_wrapper, corrupt):
    wrapper, sidecar, bid, name = make_wrapper(ENTRY.format(operation="return None"))
    path = wrapper.parent / ("manifest.json" if corrupt == "manifest" else "marvd_mcp_v3.py")
    path.write_bytes(
        b"{}" if corrupt == "manifest" else b"raise AssertionError('must not execute')"
    )
    with pytest.raises(RuntimeError, match="Bundle .* mismatch"):
        runpy.run_path(str(wrapper))
    assert name not in sys.modules
    value = record(sidecar, bid)
    assert [e["stage"] for e in value["events"]] == ["wrapper_entry", "bundle_verify"]
    assert value["events"][-1]["exception_type"] == "RuntimeError"
    assert value["process"] is None  # no bundled code imported before verification


@pytest.mark.parametrize("operation", ["return None", "raise ERROR"])
def test_nonwritable_diagnostic_preserves_main_once(make_wrapper, operation):
    wrapper, sidecar, bid, name = make_wrapper(ENTRY.format(operation=operation))
    # Real filesystem obstruction, not a simulated successful log write.
    obstruction = sidecar.parent / "bootstrap-diagnostics"
    obstruction.write_bytes(b"owned-existing-file")
    if operation == "raise ERROR":
        with pytest.raises(ValueError) as caught:
            runpy.run_path(str(wrapper))
        assert caught.value is sys.modules[name + ".marvd_mcp_v3"].ERROR
    else:
        runpy.run_path(str(wrapper))
    assert sys.modules[name + ".marvd_mcp_v3"].CALLS == 1
    assert obstruction.read_bytes() == b"owned-existing-file"


def test_actual_plugin_pre_receipt_config_failure_is_recorded(make_wrapper):
    wrapper, sidecar, bid, _ = make_wrapper()  # unchanged actual plugin main, no native module
    with pytest.raises(FileNotFoundError):
        runpy.run_path(str(wrapper))
    events = record(sidecar, bid)["events"]
    assert [e["stage"] for e in events] == [
        "wrapper_entry",
        "bundle_verified",
        "entry_imported",
        "main_start",
        "main_start",
    ]
    assert events[-1]["exception_type"] == "FileNotFoundError"
    assert not (sidecar.parent / "bridge-v3.json.bootstrap").exists()
    # Diagnostic presence never provides a native bootstrap receipt.
    with pytest.raises(FileNotFoundError):
        bootstrap_probe(sidecar, pid=os.getpid(), wrapper_path=wrapper, bundle_id=bid)


def test_atomic_logging_failure_never_masks_base_exception(make_wrapper, monkeypatch):
    wrapper, sidecar, bid, name = make_wrapper(ENTRY.format(operation="raise ERROR"))

    def refuse_replace(*args, **kwargs):
        raise KeyboardInterrupt(SENSITIVE)

    monkeypatch.setattr(os, "replace", refuse_replace)
    with pytest.raises(ValueError) as caught:
        runpy.run_path(str(wrapper))
    assert caught.value is sys.modules[name + ".marvd_mcp_v3"].ERROR
    assert sys.modules[name + ".marvd_mcp_v3"].CALLS == 1
    assert list((sidecar.parent / "bootstrap-diagnostics").iterdir()) == []

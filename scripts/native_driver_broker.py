"""Future-run broker service acquisition from original spawn records; never adopt by descriptor.

No native fence/publisher identity is a service identity. Receipts are immutable stage
attempts and use the same run-scoped hash references as the native driver.
"""
import hashlib
import json
import os
from pathlib import Path
import sys

from marvd_mcp.broker.client import BrokerClient, EXPECTED_SERVICE_ENV, require_service_identity
from psutil import pid_exists as pid_alive
from marvd_mcp.shared.bootstrap import observe_process_identity
if __package__:
    from .native_driver_support import latest_attempt, write_attempt
else:  # actual driver: installed python -I, with only scripts/ explicitly added
    from native_driver_support import latest_attempt, write_attempt

SERVICE_FIELDS = ("instance_id", "pid", "epoch", "root", "schema_version", "started_at", "session_id", "sid")


def _ref(root, path):
    raw = path.read_bytes()
    return {"path": path.relative_to(root).as_posix(), "sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw)}


def _read_ref(root, ref):
    from marvd_mcp.qualification.evidence_export import contained_file
    path = contained_file(root, ref["path"])
    if _ref(root, path) != ref:
        raise ValueError("BROKER_ACQUISITION_REFERENCE_CHANGED")
    return json.loads(path.read_text(encoding="utf-8"))


class ServiceAcquisition:
    def __init__(self, run_root, run_id):
        self.run_root, self.run_id = Path(run_root).resolve(), run_id
        install_path = latest_attempt(self.run_root, run_id, "install")
        install = json.loads(install_path.read_text(encoding="utf-8"))
        if install.get("run_id") != run_id or install.get("status") != "installed":
            raise ValueError("BROKER_OWNED_INSTALL_REQUIRED")
        self.install_ref = _ref(self.run_root, install_path)
        self.root = Path(install["authority_root"]).resolve()

    def _write(self, stage, **record):
        dependencies = [self.install_ref]
        dependencies += [record[key] for key in ("launch_ref", "launch_identity_ref") if key in record]
        path = write_attempt(self.run_root, self.run_id, stage,
            {"authority_root": str(self.root), "install_ref": self.install_ref,
             "dependencies": dependencies, **record})
        return _ref(self.run_root, path)

    def recorded(self):
        try:
            path = latest_attempt(self.run_root, self.run_id, "broker-service-acquired")
        except FileNotFoundError:
            return None
        ref = _ref(self.run_root, path)
        record = _read_ref(self.run_root, ref)
        if (record.get("role") != "broker_service" or record.get("run_id") != self.run_id
                or record.get("authority_root") != str(self.root) or record.get("install_ref") != self.install_ref):
            raise ValueError("BROKER_ACQUISITION_SCOPE_MISMATCH")
        identity = _read_ref(self.run_root, record["launch_identity_ref"])
        spawn = _read_ref(self.run_root, identity["launch_ref"])
        if (identity.get("role") != "broker_service_launch_identity"
                or spawn.get("role") != "broker_service_launch"
                or any(r.get("run_id") != self.run_id or r.get("install_ref") != self.install_ref
                       or r.get("authority_root") != str(self.root) for r in (identity, spawn))):
            raise ValueError("BROKER_ORIGINAL_SPAWN_REQUIRED")
        launched = spawn["launched"]
        if (record["process"] != identity["process"] or record["service"]["pid"] != launched["pid"]
                or identity["process"]["pid"] != launched["pid"]
                or launched["environment"].get("MARVD_BROKER_ROOT") != str(self.root)
                or launched["cwd"] != str(self.root)
                or launched["command"] != [sys.executable, "-m", "marvd_mcp.cli", "--root", str(self.root), "broker-serve"]
                or Path(identity["process"]["executable_path"]).resolve() != Path(sys.executable).resolve()):
            raise ValueError("BROKER_LAUNCH_IDENTITY_MISMATCH")
        return {**record, "acquisition_ref": ref, "launch_ref": identity["launch_ref"]}

    def ensure(self, *, timeout=20.0):
        previous = os.environ.get("MARVD_BROKER_ROOT")
        # Pins restrict only submissions. Clear the caller's old pin while acquiring from evidence.
        os.environ.pop(EXPECTED_SERVICE_ENV, None)
        os.environ["MARVD_BROKER_ROOT"] = str(self.root)
        os.environ["MARVD_BROKER_AUTOSTART"] = "0"
        client = BrokerClient(self.root)
        original = self.recorded()
        descriptor = client.live()
        if descriptor is not None:
            if original is None:
                raise ValueError("BROKER_UNRECORDED_SERVICE_PROTECTED")
            require_service_identity(descriptor, {"descriptor": original["service"], "process": original["process"]})
            result, mode = original, "reused"
        else:
            stale = client.descriptor()
            if original is None and any((self.root / name).exists() for name in
                                        ("broker.json", "broker.out.log", "jobs.sqlite3", "secret.bin")):
                raise ValueError("BROKER_UNRECORDED_STATE_PROTECTED")
            if stale is not None:
                # Unknown or still-alive descriptor is never a reason to stop/replace a service.
                if original is None or any(stale.get(k) != original["service"].get(k)
                                           for k in ("pid", "instance_id", "epoch", "root")):
                    raise ValueError("BROKER_UNRECORDED_DESCRIPTOR_PROTECTED")
                if pid_alive(stale["pid"]):
                    raise ValueError("BROKER_OWNED_SERVICE_NOT_READY")
            if original is not None and pid_alive(original["process"]["pid"]):
                raise ValueError("BROKER_OWNED_PROCESS_STILL_ALIVE")
            spawned = {}
            def on_launch(launched):
                spawned["launch_ref"] = self._write("broker-service-launch", role="broker_service_launch", launched=launched)
                actual = observe_process_identity(launched["pid"])
                spawned["process"] = actual
                spawned["identity_ref"] = self._write("broker-service-launch-identity",
                    role="broker_service_launch_identity", process=actual, launch_ref=spawned["launch_ref"])
            descriptor = client.ensure(timeout=timeout, autostart=True, on_launch=on_launch)
            if not spawned or descriptor.get("pid") != spawned["process"]["pid"] or descriptor.get("root") != str(self.root):
                raise ValueError("BROKER_SPAWN_DESCRIPTOR_MISMATCH")
            service = {k: descriptor.get(k) for k in SERVICE_FIELDS}
            require_service_identity(service, {"descriptor": service, "process": spawned["process"]})
            self._write("broker-service-acquired", role="broker_service", service=service,
                        process=spawned["process"], launch_identity_ref=spawned["identity_ref"])
            result, mode = self.recorded(), "created"
        pin = {"descriptor": result["service"], "process": result["process"]}
        os.environ[EXPECTED_SERVICE_ENV] = json.dumps(pin)
        return {"authority_root": str(self.root), "previous_env": previous, "stopped_stale": None,
                "mode": mode, "service": result["service"], "process": result["process"],
                "acquisition_ref": result["acquisition_ref"], "launch_ref": result["launch_ref"]}

    def cleanup_owners(self):
        """Only the original acquisition chain can supply service ownership to teardown."""
        original = self.recorded()
        if original is None:
            return []
        descriptor = BrokerClient(self.root).live()
        if descriptor is not None:
            require_service_identity(descriptor, {"descriptor": original["service"], "process": original["process"]})
        return [{**original["service"], "process": original["process"],
                 "broker_acquisition_ref": original["acquisition_ref"], "broker_launch_ref": original["launch_ref"]}]

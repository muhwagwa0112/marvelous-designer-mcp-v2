"""Future-run broker service acquisition from original spawn records; never adopt by descriptor.

No native fence/publisher identity is a service identity. Receipts are immutable stage
attempts and use the same run-scoped hash references as the native driver.
"""

import hashlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from psutil import Error as ProcessObservationError
from psutil import pid_exists as pid_alive

from marvd_mcp.broker.client import EXPECTED_SERVICE_ENV, BrokerClient, require_service_identity
from marvd_mcp.shared.bootstrap import file_digest, observe_process_identity

if __package__:
    from .native_driver_support import latest_attempt, write_attempt
else:  # actual driver: installed python -I, with only scripts/ explicitly added
    from native_driver_support import latest_attempt, write_attempt

SERVICE_FIELDS = (
    "instance_id",
    "pid",
    "epoch",
    "root",
    "schema_version",
    "started_at",
    "session_id",
    "sid",
)


def _expected_interpreters():
    (
        """Pin this executing interpreter's launcher/base bytes before spawning, """
        """not from a descriptor."""
    )
    return {
        name: {"path": str(Path(path).resolve()), "sha256": file_digest(Path(path))}
        for name, path in (
            ("launcher", sys.executable),
            ("base", getattr(sys, "_base_executable", sys.executable)),
        )
    }


def _process_detail(pid):
    import psutil

    before = observe_process_identity(pid)
    process = psutil.Process(pid)
    detail = {"process": before, "parent_pid": process.ppid(), "command_line": process.cmdline()}
    if not process.is_running() or observe_process_identity(pid) != before:
        raise ValueError("BROKER_LINEAGE_PROCESS_CHANGED")
    return detail


def _validate_lineage(launched, launcher_identity, expected, lineage):
    launcher, service = lineage["launcher"], lineage["service"]
    if launcher["process"] != launcher_identity or launcher_identity["pid"] != launched["pid"]:
        raise ValueError("BROKER_LAUNCHER_IDENTITY_CHANGED")
    if launched.get("launch_method") == "local_wmi":
        # Win32_Process.Create parents the process to the WMI provider host, not the caller, so
        # the parent PID proves nothing; the launcher must be the identity wmi_launch verified.
        if launched.get("process_identity") != launcher_identity:
            raise ValueError("BROKER_LAUNCHER_PARENT_MISMATCH")
    elif launcher["parent_pid"] != launched["launcher_pid"]:
        raise ValueError("BROKER_LAUNCHER_PARENT_MISMATCH")
    separate = service["process"]["pid"] != launched["pid"]
    for detail, executable in (
        (launcher, expected["launcher"]),
        (service, expected["base" if separate else "launcher"]),
    ):
        process, command = detail["process"], detail["command_line"]
        if (
            Path(process["executable_path"]).resolve() != Path(executable["path"])
            or process["executable_identity"] != executable["sha256"]
        ):
            raise ValueError("BROKER_LINEAGE_EXECUTABLE_MISMATCH")
        if (
            not command
            or not Path(command[0]).is_absolute()
            or Path(command[0]).resolve() != Path(executable["path"])
            or command[1:] != launched["command"][1:]
        ):
            raise ValueError("BROKER_LINEAGE_ARGV_MISMATCH")
    if separate:
        if service["parent_pid"] != launched["pid"]:
            raise ValueError("BROKER_SERVICE_PARENT_MISMATCH")
        start = datetime.fromisoformat(launcher_identity["process_created_at"])
        child_start = datetime.fromisoformat(service["process"]["process_created_at"])
        if start.tzinfo is None or child_start.tzinfo is None or child_start < start:
            raise ValueError("BROKER_SERVICE_CREATION_ORDER_MISMATCH")
    elif service != launcher:
        raise ValueError("BROKER_SAME_PROCESS_LINEAGE_MISMATCH")


def _expected_command(launched, root):
    """The exact argv this driver's launcher produces for the recorded launch method."""
    if launched.get("launch_method") == "local_wmi":
        sid, session_id = launched.get("sid"), launched.get("session_id")
        if type(sid) is not str or not sid or type(session_id) is not int:
            raise ValueError("BROKER_LAUNCH_IDENTITY_MISMATCH")
        return [
            str(Path(sys.executable).resolve()),
            "-m",
            "marvd_mcp.cli",
            "--root",
            str(root),
            "broker-serve",
            "--expected-user-sid",
            sid,
            "--expected-session-id",
            str(session_id),
        ]
    return [sys.executable, "-m", "marvd_mcp.cli", "--root", str(root), "broker-serve"]


def _observe_lineage(launched, launcher_identity, expected, service_pid):
    """Bracket service observation with launcher observations while both are alive.

    A disappeared launcher, unobservable metadata or either reused PID is a refusal.
    This is only called following our original launch, or to revalidate its recorded chain.
    """
    try:
        launcher = _process_detail(launched["pid"])
        service = launcher if service_pid == launched["pid"] else _process_detail(service_pid)
        if _process_detail(service_pid) != service or _process_detail(launched["pid"]) != launcher:
            raise ValueError("BROKER_LINEAGE_PROCESS_CHANGED")
    except (OSError, LookupError, ProcessObservationError) as error:
        raise ValueError("BROKER_LINEAGE_UNOBSERVABLE") from error
    lineage = {"launcher": launcher, "service": service}
    _validate_lineage(launched, launcher_identity, expected, lineage)
    return lineage


def _ref(root, path):
    raw = path.read_bytes()
    return {
        "path": path.relative_to(root).as_posix(),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "size": len(raw),
    }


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
        dependencies += [
            record[key] for key in ("launch_ref", "launch_identity_ref") if key in record
        ]
        path = write_attempt(
            self.run_root,
            self.run_id,
            stage,
            {
                "authority_root": str(self.root),
                "install_ref": self.install_ref,
                "dependencies": dependencies,
                **record,
            },
        )
        return _ref(self.run_root, path)

    def recorded(self):
        try:
            path = latest_attempt(self.run_root, self.run_id, "broker-service-acquired")
        except FileNotFoundError:
            return None
        ref = _ref(self.run_root, path)
        record = _read_ref(self.run_root, ref)
        if (
            record.get("role") != "broker_service"
            or record.get("run_id") != self.run_id
            or record.get("authority_root") != str(self.root)
            or record.get("install_ref") != self.install_ref
        ):
            raise ValueError("BROKER_ACQUISITION_SCOPE_MISMATCH")
        identity = _read_ref(self.run_root, record["launch_identity_ref"])
        spawn = _read_ref(self.run_root, identity["launch_ref"])
        if (
            identity.get("role") != "broker_service_launch_identity"
            or spawn.get("role") != "broker_service_launch"
            or any(
                r.get("run_id") != self.run_id
                or r.get("install_ref") != self.install_ref
                or r.get("authority_root") != str(self.root)
                for r in (identity, spawn)
            )
        ):
            raise ValueError("BROKER_ORIGINAL_SPAWN_REQUIRED")
        launched = spawn["launched"]
        if not isinstance(record.get("lineage"), dict) or not isinstance(
            identity.get("expected_interpreters"), dict
        ):
            raise ValueError("BROKER_ORIGINAL_LINEAGE_REQUIRED")
        expected = identity["expected_interpreters"]
        if (
            record.get("launcher_process") != identity["process"]
            or record["process"] != record["lineage"]["service"]["process"]
            or record["service"]["pid"] != record["process"]["pid"]
            or launched["environment"].get("MARVD_BROKER_ROOT") != str(self.root)
            or launched["cwd"] != str(self.root)
            or launched["command"] != _expected_command(launched, self.root)
            or expected["launcher"]["path"] != str(Path(sys.executable).resolve())
            or expected["base"]["path"]
            != str(Path(getattr(sys, "_base_executable", sys.executable)).resolve())
        ):
            raise ValueError("BROKER_LAUNCH_IDENTITY_MISMATCH")
        _validate_lineage(launched, identity["process"], expected, record["lineage"])
        return {**record, "acquisition_ref": ref, "launch_ref": identity["launch_ref"]}

    def _revalidate_lineage(self, record):
        identity = _read_ref(self.run_root, record["launch_identity_ref"])
        spawn = _read_ref(self.run_root, identity["launch_ref"])
        observed = _observe_lineage(
            spawn["launched"],
            identity["process"],
            identity["expected_interpreters"],
            record["process"]["pid"],
        )
        if observed != record["lineage"]:
            raise ValueError("BROKER_RECORDED_LINEAGE_CHANGED")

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
            require_service_identity(
                descriptor, {"descriptor": original["service"], "process": original["process"]}
            )
            self._revalidate_lineage(original)
            result, mode = original, "reused"
        else:
            stale = client.descriptor()
            if original is None and any(
                (self.root / name).exists()
                for name in ("broker.json", "broker.out.log", "jobs.sqlite3", "secret.bin")
            ):
                raise ValueError("BROKER_UNRECORDED_STATE_PROTECTED")
            if stale is not None:
                # Unknown or still-alive descriptor is never a reason to stop/replace a service.
                if original is None or any(
                    stale.get(k) != original["service"].get(k)
                    for k in ("pid", "instance_id", "epoch", "root")
                ):
                    raise ValueError("BROKER_UNRECORDED_DESCRIPTOR_PROTECTED")
                if pid_alive(stale["pid"]):
                    raise ValueError("BROKER_OWNED_SERVICE_NOT_READY")
            if original is not None and pid_alive(original["process"]["pid"]):
                raise ValueError("BROKER_OWNED_PROCESS_STILL_ALIVE")
            if original is not None and pid_alive(original["launcher_process"]["pid"]):
                raise ValueError("BROKER_OWNED_LAUNCHER_STILL_ALIVE")
            spawned = {}
            expected = _expected_interpreters()

            def on_launch(launched):
                spawned["launch_ref"] = self._write(
                    "broker-service-launch", role="broker_service_launch", launched=launched
                )
                spawned["launched"] = launched
                actual = observe_process_identity(launched["pid"])
                spawned["process"] = actual
                spawned["identity_ref"] = self._write(
                    "broker-service-launch-identity",
                    role="broker_service_launch_identity",
                    process=actual,
                    launch_ref=spawned["launch_ref"],
                    expected_interpreters=expected,
                )

            descriptor = client.ensure(timeout=timeout, autostart=True, on_launch=on_launch)
            if not spawned or descriptor.get("root") != str(self.root):
                raise ValueError("BROKER_SPAWN_DESCRIPTOR_MISMATCH")
            lineage = _observe_lineage(
                spawned["launched"], spawned["process"], expected, descriptor["pid"]
            )
            service_process = lineage["service"]["process"]
            service = {k: descriptor.get(k) for k in SERVICE_FIELDS}
            require_service_identity(service, {"descriptor": service, "process": service_process})
            self._write(
                "broker-service-acquired",
                role="broker_service",
                service=service,
                process=service_process,
                launcher_process=spawned["process"],
                lineage=lineage,
                launch_identity_ref=spawned["identity_ref"],
            )
            result, mode = self.recorded(), "created"
        pin = {"descriptor": result["service"], "process": result["process"]}
        os.environ[EXPECTED_SERVICE_ENV] = json.dumps(pin)
        return {
            "authority_root": str(self.root),
            "previous_env": previous,
            "stopped_stale": None,
            "mode": mode,
            "service": result["service"],
            "process": result["process"],
            "acquisition_ref": result["acquisition_ref"],
            "launch_ref": result["launch_ref"],
        }

    def cleanup_owners(self):
        """Only the original acquisition chain can supply service ownership to teardown."""
        original = self.recorded()
        if original is None:
            return []
        descriptor = BrokerClient(self.root).live()
        if descriptor is not None:
            require_service_identity(
                descriptor, {"descriptor": original["service"], "process": original["process"]}
            )
            self._revalidate_lineage(original)
        return [
            {
                **original["service"],
                "process": original["process"],
                "broker_acquisition_ref": original["acquisition_ref"],
                "broker_launch_ref": original["launch_ref"],
            }
        ]

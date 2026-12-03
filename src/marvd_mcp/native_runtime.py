"""Versioned bridge session: all live calls share policy, preparation and ownership."""

from __future__ import annotations

import sqlite3
import time
import uuid
from collections.abc import Mapping
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
from typing import Any

from .ipc_v3 import DispatcherClientV3, QueuePaths
from .native_job_budget import NativeJobBudget, NativeJobBudgetUncertain, record_unbudgeted_dispatch
from .policy.paths import lexical_path, validate_output_path
from .shared.bootstrap import (
    CANDIDATE_PROFILE_VERSION,
    BootstrapMismatch,
    bootstrap_probe,
    bundled_profile,
    verify_bundle,
)
from .shared.codec import canonical_bytes, digest, loads
from .shared.config_codec import compute_config_digest, load_bridge_config, read_secret
from .shared.protocol import InstanceIdentity, iso_time, signed
from .state.coordinator import InstanceCoordinator
from .state.db import InstanceBusy, StateDatabase
from .state.prepared import PreparedActionStore
from .ui_worker import UIWorkerClient, plugin_title_for_profile

#: One background wake is a reviewed click. A refusal that provably happened before any click is
#: retried once after a bounded backoff (the window state may simply have moved on), and the live
#: signed intent is re-delivered instead of being replaced. A click that may have landed is never
#: repeated: the runtime waits for its receipt, which is the only thing that proves it arrived.
BOOTSTRAP_DELIVERY_ATTEMPTS = 2
BOOTSTRAP_DELIVERY_BACKOFF_SECONDS = 1.5
# Cold Qt accessibility initialization consumed about 10.2 seconds before
# selector delivery on the installed MD build; keep one complete bootstrap
# inside the worker's existing 30-second bound.
BOOTSTRAP_UI_TIMEOUT_SECONDS = 30.0
BOOTSTRAP_RECEIPT_WAIT_SECONDS = 15.0
#: A wake is one ticket-free reviewed click. A refusal that provably happened before the click is
#: retried once inside the caller's own budget; a click that may have landed is never repeated, and
#: the refusal is recorded as transport evidence instead of being swallowed: a wake that never
#: reached MD used to look exactly like a slow native call.
WAKE_DELIVERY_ATTEMPTS = 2
WAKE_RETRY_BACKOFF_SECONDS = 0.75
WAKE_CLICK_BUDGET_SECONDS = 20.0
#: How long the broker waits for the shared state database (the kernel uses the same bound).
V4_DATABASE_BUSY_TIMEOUT_SECONDS = 5.0


def _native_budget_failure(function):
    """Preserve uncertainty for every host failure after durable reservation."""

    @wraps(function)
    def guarded(session, *args, **kwargs):
        try:
            return function(session, *args, **kwargs)
        except BaseException as error:
            budget = session.current_native_budget
            uncertain = False
            if type(budget) is NativeJobBudget:
                try:
                    uncertain = budget.state != "ready"
                except Exception:
                    uncertain = True
                if uncertain:
                    with suppress(Exception):
                        budget.mark_unknown()
            if (
                uncertain
                and isinstance(error, Exception)
                and not isinstance(error, NativeJobBudgetUncertain)
            ):
                raise NativeJobBudgetUncertain() from error
            raise

    return guarded


class NativeBridge:
    def __init__(
        self,
        deployment_path: Path,
        *,
        allow_local_edits: bool = False,
        allow_local_restore: bool = False,
        restore_grant: Mapping[str, Any] | None = None,
    ):
        self.deployment_path = Path(deployment_path).resolve()
        self.deployment = loads(self.deployment_path.read_bytes())
        declared_anchor = self.deployment.get('deployment_path')
        if declared_anchor is not None:
            anchor = Path(declared_anchor)
            if not anchor.is_absolute():
                raise ValueError('DEPLOYMENT_ANCHOR_NOT_ABSOLUTE')
            anchor = anchor.resolve(strict=True)
            if anchor != self.deployment_path:
                # The installer's stable deployment.json is a pointer copy.
                # Reserve the immutable anchor directory, not the entire install
                # root (which also owns permitted output directories).
                if loads(anchor.read_bytes()) != self.deployment:
                    raise ValueError('DEPLOYMENT_ANCHOR_CHANGED')
                self.deployment_path = anchor
        self.config = load_bridge_config(self.deployment["sidecar_path"])
        from .bundle import compute_server_bundle_digest

        server_digest = compute_server_bundle_digest()
        self.server_bundle_sha256 = server_digest
        self.server_bundle_drift = server_digest != self.config["server_bundle_sha256"]
        self.kernel_logic_drift: tuple[str, ...] = ()
        self.config_sha256 = compute_config_digest(self.config)
        self.bundle_root = Path(self.deployment["wrapper_path"]).parent
        self.manifest = verify_bundle(self.bundle_root, self.deployment["bundle_id"])
        # The installed profile decides the wire; a candidate install is v4 (04.A/04.F).
        self.profile = bundled_profile(self.manifest)
        self.profile_version = int(self.profile["version"])
        self.accepted_command_versions = tuple(self.profile["accepted_versions"])
        self.job_context: dict[str, Any] | None = None
        self._incident_context = None
        if self.server_bundle_drift:
            # LR16: a server-side change is allowed while the wire ABI still matches the installed
            # kernel. Wire drift is fatal (reinstall required); kernel logic drift is recorded.
            from .config import PACKAGE_ROOT
            from .shared.kernel_abi import compare_kernel_sources

            report = compare_kernel_sources(
                bundle_root=self.bundle_root,
                package_root=PACKAGE_ROOT,
                bundle_files=set(self.manifest.get("files") or {}),
            )
            if not report["compatible"]:
                raise ValueError("KERNEL_WIRE_ABI_DRIFT:" + ",".join(report["wire_drift"]))
            self.kernel_logic_drift = tuple(report["logic_drift"])
        self.bindings = loads((self.bundle_root / "native_bindings.json").read_bytes())
        domains_path = self.bundle_root / "domain_profiles.json"
        self.domain_profiles = loads(domains_path.read_bytes()) if domains_path.is_file() else {}
        self.secret = read_secret(self.config)
        self.root = Path(self.config["state_root"])
        self.output_roots = tuple(Path(p) for p in self.config["artifact_roots"])
        self.allow_local_edits = allow_local_edits
        self.allow_local_restore = allow_local_restore
        # A restore needs the broker's exact grant, not a boolean a caller can set (M03 D-M03.4).
        self.restore_grant: Mapping[str, Any] | None = restore_grant
        self.session_id = str(uuid.uuid4())
        self._database = None
        self._owner = ContextVar("marvd_v3_writer_" + self.session_id, default=None)
        self._sessions: dict[int, NativeSession] = {}
        from .transactions_v3 import NativeTransactions

        self.transactions = NativeTransactions(self)
        # Trusted native observation adapters are registered in process by versioned
        # integration code. Caller JSON cannot declare itself an observed adapter.
        self.observation_adapters = {}
        # Code-owned trusted host adapters. Version-qualified bindings are still
        # required at call time; registering here never grants native authority.
        from .geometry.outline_observer import OutlinePatternObserver

        self.observation_adapters.setdefault('straight_paths_v1', OutlinePatternObserver())
        from .geometry.seam_inventory import SeamInventoryObserver

        self.observation_adapters.setdefault('seam_inventory_v1', SeamInventoryObserver())
        # Reviewed advanced UI semantic observers (WP14). They read host UIA state only;
        # they never click, confirm a dialog or submit a nested native request.
        from .advanced_observers import (
            animation_editor_observed,
            animation_editor_preconditions,
            animation_record_observed,
            animation_record_preconditions,
        )

        self.observation_adapters.setdefault('animation_editor_v1', animation_editor_observed)
        self.observation_adapters.setdefault(
            'animation_editor_v1_preconditions', animation_editor_preconditions
        )
        self.observation_adapters.setdefault('animation_record_v1', animation_record_observed)
        self.observation_adapters.setdefault(
            'animation_record_v1_preconditions', animation_record_preconditions
        )
        # P03: the semantic observer a motion load requires. Registering the callable grants no
        # authority - resolve_motion_observer still refuses a run whose capabilities are unbound.
        from .motion_observation import MOTION_OBSERVER, observe_loaded_motion

        self.observation_adapters.setdefault(MOTION_OBSERVER, observe_loaded_motion)
        # R03: a reviewed UI route that exports a cache is judged by the file's time samples.
        from .route_observers import (
            CACHE_EXPORT_OBSERVER,
            CACHE_EXPORT_PRECONDITIONS,
            cache_export_observed,
            cache_export_preconditions,
        )

        self.observation_adapters.setdefault(CACHE_EXPORT_OBSERVER, cache_export_observed)
        self.observation_adapters.setdefault(CACHE_EXPORT_PRECONDITIONS, cache_export_preconditions)
        from .native_animation_cache import native_animation_observers
        from .native_animation_recording import ACTUAL_STATE_OBSERVER
        from .qt_recording_observer import NativeQtRecordingReader
        from .retopology_observation import register_retopology_adapters

        self.observation_adapters.update(native_animation_observers())
        self.observation_adapters.setdefault(ACTUAL_STATE_OBSERVER, NativeQtRecordingReader())
        register_retopology_adapters(self)
        # A sewing contract is exposed only for profiles that also declare the seam
        # observer, and only when the installed bindings carry the resolved runtime
        # overloads with the live-probe return rule (never from documentation alone).
        from .adapters.sewing import observed_sewing_contract

        contract = observed_sewing_contract(self.bindings)
        self.sewing_contracts = {
            profile_id: contract
            for profile_id, entry in (self.domain_profiles.get('recipe') or {}).items()
            if contract is not None and isinstance(entry, dict) and entry.get('seam_observer')
        }
        # Alembic carries the animation samples, so the export pipeline needs a container
        # inspector keyed by the profile format and by the suffix bundle verification uses when
        # it discovers staged .abc artifacts.
        from .artifacts.alembic_format import AlembicContainerInspector

        alembic_inspector = AlembicContainerInspector()
        self.format_inspectors = {"alembic": alembic_inspector, "abc": alembic_inspector}
        self._external_services = {}

    def external_service(self, pid: int | None):
        from .external_runtime import create_external_service

        if self.profile_version == CANDIDATE_PROFILE_VERSION:
            raise ValueError("EXTERNAL_V4_ADAPTER_UNAVAILABLE")
        if not any("callback_contract" in binding for binding in self.bindings.values()):
            raise ValueError("EXTERNAL_PROFILE_UNAVAILABLE")
        session = self.session(pid)
        key = (session.instance.key, session.document_id)
        if key not in self._external_services:
            self._external_services[key] = create_external_service(session)
        return self._external_services[key]

    @property
    def database(self) -> StateDatabase:
        if self._database is None:
            # Both sides write this database: the broker records commands and receipts, the kernel
            # records entry, markers and its own receipt. A fail-fast open turns that ordinary
            # contention into a failed job (measured 2026-09-23: the fixture job died with
            # sqlite3.OperationalError), so the candidate profile takes the bounded wait. The
            # legacy v3 transport keeps fail-fast SQLite for its own outer budget, which ipc_v3
            # enforces on the database it is handed.
            self._database = StateDatabase(
                self.root / "state-v3.sqlite3",
                clock=time.time,
                busy_timeout=(
                    V4_DATABASE_BUSY_TIMEOUT_SECONDS
                    if self.profile_version == CANDIDATE_PROFILE_VERSION
                    else 0.0
                ),
            )
        return self._database

    def session(self, pid: int | None) -> NativeSession:
        from .process import select_instance

        selected = select_instance(pid)
        pid = selected["pid"]
        control_path = self.verify_authority_root() / 'incident-context.json'
        if control_path.exists():
            from .shared.codec import verify

            control = loads(control_path.read_bytes())
            if (
                not verify(control, self.secret)
                or control.get('incident_id') != 'MD-MCP-INCIDENT-20260927-r1'
                or control.get('config_sha256') != self.config_sha256
                or control.get('server_bundle_sha256') != self.server_bundle_sha256
                or control.get('instance', {}).get('pid') != pid
            ):
                raise ValueError('INCIDENT_CONTEXT_INVALID')
            self._incident_context = control
        try:
            receipt = bootstrap_probe(
                self.deployment["sidecar_path"],
                pid=pid,
                wrapper_path=self.deployment["wrapper_path"],
                bundle_id=self.deployment["bundle_id"],
                expected_wrapper_sha256=self.deployment["wrapper_sha256"],
            )
        except (FileNotFoundError, BootstrapMismatch) as error:
            if self._incident_context is not None:
                raise ValueError('INCIDENT_SETUP_REQUIRED_NO_IMPLICIT_BOOTSTRAP') from error
            if isinstance(error, BootstrapMismatch) and error.reason_code != "BOOTSTRAP_STALE":
                raise
            if (
                isinstance(error, BootstrapMismatch)
                and (self.root / "pumps" / f"{pid}.json").is_file()
            ):
                from .shared.pump_protocol import pump_path, refresh_pump

                observed = error.observed
                alive = refresh_pump(
                    pump_path(self.root, pid),
                    secret=self.secret,
                    identity=observed["instance"],
                    bundle_id=self.deployment["bundle_id"],
                )
                if alive is None:
                    raise BootstrapMismatch("RESIDENT_PUMP_UNRESPONSIVE", observed) from error
                receipt = bootstrap_probe(
                    self.deployment["sidecar_path"],
                    pid=pid,
                    wrapper_path=self.deployment["wrapper_path"],
                    bundle_id=self.deployment["bundle_id"],
                    expected_instance=observed["instance"],
                    expected_wrapper_sha256=self.deployment["wrapper_sha256"],
                )
                identity = InstanceIdentity.from_mapping(receipt["instance"])
                existing = self._sessions.get(pid)
                if existing is None or existing.instance != identity:
                    existing = NativeSession(self, identity, receipt)
                    self._sessions[pid] = existing
                return existing
            if self.deployment.get("native_bootstrap_binding"):
                receipt = self._native_bootstrap_receipt(pid)
                identity = InstanceIdentity.from_mapping(receipt["instance"])
                existing = self._sessions.get(pid)
                if existing is None or existing.instance != identity:
                    existing = NativeSession(self, identity, receipt)
                    self._sessions[pid] = existing
                return existing
            if self._database is not None:
                owners = InstanceCoordinator(self.database).inventory()["writers"]
                if any(owner["identity"]["pid"] == pid for owner in owners):
                    raise ValueError("BOOTSTRAP_REFRESH_BLOCKED_BY_WRITER") from error
            from .config import PUBLIC_PLUGIN_SETTINGS

            bootstrap_ui = UIWorkerClient(
                pid,
                plugin_title=self.profile.get("title") or plugin_title_for_profile(None),
                installation=self.ui_installation,
                timeout=BOOTSTRAP_UI_TIMEOUT_SECONDS,
            )
            triggered: dict[str, Any] = {}
            for attempt in range(1, BOOTSTRAP_DELIVERY_ATTEMPTS + 1):
                # A live signed intent this deployment already published is re-delivered rather
                # than replaced; reuse_pending re-reads it through the signed-field checks.
                triggered = bootstrap_ui.bootstrap_dispatcher(
                    sidecar_path=self.deployment["sidecar_path"],
                    wrapper_path=self.deployment["wrapper_path"],
                    bundle_id=self.deployment["bundle_id"],
                    expected_wrapper_sha256=self.deployment["wrapper_sha256"],
                    registration_path=PUBLIC_PLUGIN_SETTINGS,
                    reuse_pending=True,
                )
                reason = triggered.get("reason_code")
                if not reason or triggered.get("trigger_attempted"):
                    break
                if attempt < BOOTSTRAP_DELIVERY_ATTEMPTS:
                    # The click was refused before it was attempted, so nothing reached MD: one
                    # bounded backoff, then the same live intent is delivered again.
                    time.sleep(BOOTSTRAP_DELIVERY_BACKOFF_SECONDS)
            reason = triggered.get("reason_code")
            if reason:
                # Nothing possibly landed (or the caller has no budget left to re-deliver), so the
                # refusal is reported with its own code instead of a generic uncertainty.
                refusal = BootstrapMismatch(reason)
                # Delivery diagnostics are explicitly unsigned and remain
                # separate from authenticated bootstrap observations.
                refusal.delivery_diagnostic = triggered.get("ui_worker_diagnostic")
                refusal.window_evidence = triggered.get("window_evidence")
                raise refusal from error
            # UI delivery returns before the MD script necessarily finishes imports.
            # Observe this one challenge; never submit another trigger on timeout.
            deadline = time.monotonic() + BOOTSTRAP_RECEIPT_WAIT_SECONDS
            while True:
                try:
                    receipt = bootstrap_probe(
                        self.deployment["sidecar_path"],
                        pid=pid,
                        wrapper_path=self.deployment["wrapper_path"],
                        bundle_id=self.deployment["bundle_id"],
                        expected_wrapper_sha256=self.deployment["wrapper_sha256"],
                        expected_challenge=triggered["bootstrap_challenge"],
                    )
                    break
                except (FileNotFoundError, BootstrapMismatch) as pending:
                    if isinstance(pending, BootstrapMismatch) and pending.reason_code not in {
                        "BOOTSTRAP_STALE",
                        "BOOTSTRAP_CHALLENGE_MISMATCH",
                    }:
                        raise
                    if time.monotonic() >= deadline:
                        raise BootstrapMismatch("BOOTSTRAP_RESPONSE_UNCERTAIN") from pending
                    time.sleep(min(0.05, deadline - time.monotonic()))
        identity = InstanceIdentity.from_mapping(receipt["instance"])
        if (
            self._incident_context is not None
            and identity.to_dict() != self._incident_context['instance']
        ):
            raise ValueError('INCIDENT_INSTANCE_CHANGED')
        existing = self._sessions.get(pid)
        if existing is None or existing.instance != identity:
            existing = NativeSession(self, identity, receipt)
            self._sessions[pid] = existing
        return existing

    @property
    def ui_installation(self) -> dict[str, Any]:
        from .config import PUBLIC_PLUGIN_SETTINGS

        return {
            "wrapper_path": self.deployment["wrapper_path"],
            "wrapper_sha256": self.deployment["wrapper_sha256"],
            "bundle_id": self.deployment["bundle_id"],
            "registration_path": self.deployment.get(
                "registration_path", str(PUBLIC_PLUGIN_SETTINGS)
            ),
        }

    def _native_bootstrap_receipt(self, pid: int) -> dict[str, Any]:
        """Start only the registered, installer-bound bridge on MD's own GUI thread."""
        import re

        import win32gui
        import win32process

        from .native_bootstrap import NativeBootstrap
        from .shared.bootstrap import observe_process_identity

        windows = []

        def collect(hwnd, _):
            if (
                win32process.GetWindowThreadProcessId(hwnd)[1] == pid
                and win32gui.IsWindowVisible(hwnd)
                and not win32gui.GetWindow(hwnd, 4)
                and re.fullmatch(r"Qt[0-9]+QWindowIcon", win32gui.GetClassName(hwnd))
            ):
                windows.append(hwnd)

        win32gui.EnumWindows(collect, None)
        if len(windows) != 1:
            if not windows:
                from .shared.desktop import is_isolated_desktop

                isolated, desktop_name = is_isolated_desktop()
                if isolated:
                    raise BootstrapMismatch(f"NATIVE_BOOTSTRAP_DESKTOP_ISOLATED:{desktop_name}")
            raise BootstrapMismatch("NATIVE_BOOTSTRAP_OWNER_WINDOW_REQUIRED")
        if not win32gui.IsWindowEnabled(windows[0]):
            # A modal/startup window can disable the correct GUI owner. Report
            # that observed state before publishing a bootstrap challenge.
            raise BootstrapMismatch('NATIVE_BOOTSTRAP_OWNER_DISABLED')
        loader = NativeBootstrap(self.deployment["native_bootstrap_binding"])
        self._native_startup_helper = loader
        result = loader.start(
            owned_process=observe_process_identity(pid),
            gui_hwnd=windows[0],
            timeout_seconds=BOOTSTRAP_UI_TIMEOUT_SECONDS,
        )
        if result.get("receipt") is not None:
            loader.close()
            return result["receipt"]
        if result.get("state") == "unavailable":
            loader.close()
        # An executing callback is never interrupted or replayed. The retained
        # helper can only observe its original delivery while it remains pending.
        raise BootstrapMismatch(result.get("reason_code") or "NATIVE_BOOTSTRAP_UNCERTAIN")

    @property
    def authority_root(self) -> Path:
        """The broker store root this installation is pinned to (jobs.sqlite3 lives here)."""
        from .broker.store import broker_root

        if self.profile_version != CANDIDATE_PROFILE_VERSION:
            if self.deployment.get("broker_root"):
                root = Path(self.deployment["broker_root"])
                expected = self.deployment_path.parent.parent.parent / "broker"
                if not root.is_absolute() or root.resolve() != expected.resolve():
                    raise ValueError("INSTALLATION_BROKER_ROOT_MISMATCH")
                return root.resolve()
            return Path(broker_root())
        recorded = self.profile["authority_root"]
        if not recorded:
            raise ValueError("CANDIDATE_AUTHORITY_ROOT_MISSING")
        return Path(recorded)

    def pump_status(self) -> list[dict[str, Any]]:
        """Observe installed pumps without waking MD or bootstrapping a session."""
        from .process import find_md_instances
        from .shared.pump_protocol import pump_path, read_pump

        records = []
        for process in find_md_instances():
            pid = int(process["pid"])
            try:
                receipt = bootstrap_probe(
                    self.deployment["sidecar_path"],
                    pid=pid,
                    wrapper_path=self.deployment["wrapper_path"],
                    bundle_id=self.deployment["bundle_id"],
                    expected_wrapper_sha256=self.deployment["wrapper_sha256"],
                )
                info = read_pump(
                    pump_path(self.root, pid),
                    secret=self.secret,
                    identity=receipt["instance"],
                    bundle_id=self.deployment["bundle_id"],
                )
                records.append({"pid": pid, "active": info is not None, "pump": info})
            except (FileNotFoundError, ValueError, OSError) as error:
                records.append({"pid": pid, "active": False, "reason_code": str(error)})
        return records

    def verify_authority_root(self) -> Path:
        """A v4 command is only valid for the broker store the bundle was built for (CD-017)."""
        from .broker.store import broker_root

        configured = self.authority_root
        actual = Path(broker_root()).resolve()
        if self.profile_version == CANDIDATE_PROFILE_VERSION and actual != configured.resolve():
            raise ValueError("CANDIDATE_AUTHORITY_ROOT_MISMATCH")
        return configured

    @contextmanager
    def job(self, context: Mapping[str, Any] | None):
        """Bind the broker job context (job id plus its broker-owned grant) for one job."""
        if self.job_context is not None:
            raise ValueError("JOB_CONTEXT_ALREADY_BOUND")
        self.job_context = dict(context or {})
        try:
            yield self
        finally:
            self.job_context = None

    def validate_path(self, path: str, *, internal_checkpoint: bool = False) -> dict[str, Any]:
        if internal_checkpoint:
            candidate = Path(path).resolve()
            directory = self.root / "checkpoints"
            if (
                candidate.parent != directory
                or candidate.suffix.lower() != ".zprj"
                or candidate.exists()
            ):
                raise ValueError("CHECKPOINT_PATH_INVALID")
            uuid.UUID(candidate.stem)
            return {"path": str(candidate), "host_state": "observed", "exists": False}
        return validate_output_path(
            path,
            output_roots=self.output_roots,
            reserved_roots=(self.root, self.bundle_root, self.deployment_path.parent),
        )


def _retriggering_client_class():
    from .ipc_v4 import DispatcherClientV4

    class RetriggeringDispatcherClientV4(DispatcherClientV4):
        """A client that may wake once more for a never-entered command (r35/r39/r49).

        The wire behaviour of the bundled client is unchanged; this only adds one extra wake after
        RETRIGGER_AFTER_SECONDS when the command is still 'issued', if the session's decision
        callback admits it.
        """

        retrigger = None

        def _wait(self, request_id, budget):
            deadline = self.monotonic() + max(0.0, float(budget))
            retry_at = self.monotonic() + RETRIGGER_AFTER_SECONDS
            retried = self.retrigger is None
            while self.monotonic() < deadline:
                observed = self.observe(request_id)
                if observed["transport_state"] == "responded":
                    return observed
                if (
                    not retried
                    and self.monotonic() >= retry_at
                    and str((self.execution.command(request_id) or {}).get("state")) == "issued"
                ):
                    retried = True
                    # The receipt decides, not the trigger.
                    with suppress(Exception):
                        self.retrigger(request_id, max(0.0, deadline - self.monotonic()))
                    continue
                self.sleep(min(0.01, max(0.0, deadline - self.monotonic())))
            return super()._wait(request_id, 0.0)

    return RetriggeringDispatcherClientV4


RETRIGGER_AFTER_SECONDS = 20.0


class NativeSession:
    evidence_origin = "md_native"
    manages_topology_epochs = True

    def __init__(self, bridge: NativeBridge, instance: InstanceIdentity, bootstrap: dict[str, Any]):
        self.bridge, self.instance, self.bootstrap = bridge, instance, bootstrap
        self.document_id = str(uuid.uuid4())
        self.document_bound = False
        self.document_generation = 0
        self.document_session: dict[str, Any] | None = None
        self._document_registry_cache = None
        self._legacy_save_aliases = {}
        self.expected_state: dict[str, Any] = {}
        self.topology_epoch = 0
        self.recovery_required = False
        self._active_path = None
        self._path_observed = False
        self.original_path = None
        self._fabric_catalog = {}
        #: The last ticket-free wake the broker delivered for this session, with its refusal.
        self.wake_evidence: dict[str, Any] | None = None
        self._fabric_epochs = {}
        self._runtime_snapshot = None
        self._native_budget = None
        self._native_budget_advertisement = None
        self._last_native_transport = None
        # The reviewed menu entry this session may click is the one its own verified profile
        # declares, so a candidate session clicks the candidate title and nothing else (04.A).
        self.ui = UIWorkerClient(
            instance=instance.to_dict(),
            plugin_title=bridge.profile.get("title") or plugin_title_for_profile(None),
            installation=getattr(bridge, "ui_installation", None),
        )

    def _document_registry(self, *, require=False):
        """Persist document identity for installations with an owned broker store."""
        if self._document_registry_cache is not None:
            return self._document_registry_cache
        if (
            not require
            and getattr(self.bridge, "profile_version", 3) != CANDIDATE_PROFILE_VERSION
            and not getattr(self.bridge, "deployment", {}).get("broker_root")
        ):
            return None
        if self._document_registry_cache is None:
            from .broker.documents import DocumentSessionRegistry
            from .broker.store import JobStore

            self._document_registry_cache = DocumentSessionRegistry(
                JobStore(self.bridge.authority_root)
            )
        return self._document_registry_cache

    def bind_document_path(self, path: str) -> dict[str, Any]:
        """Resolve this session's live document identity for one observed path (CD-052/053).

        The historic path UUID stays the saved artifact id. Candidate profiles and installed v3
        deployments with a broker root use broker-issued live document identities per physical
        MD process. Unsaved documents use the persistent physical-process/plugin cursor, never a
        path UUID. Legacy saved sessions without a registry retain their historic path identity.
        """
        from .broker.documents import artifact_id, is_unsaved_path
        from .shared.fence import physical_instance_key

        unsaved = is_unsaved_path(path)
        artifact = None if unsaved else artifact_id(path)
        registry = self._document_registry(require=unsaved)
        previous_generation = self.document_generation
        if registry is None:
            stable, generation, state = artifact, self.document_generation, "legacy_path_identity"
            alias = getattr(self, '_legacy_save_aliases', {}).get(artifact)
            if alias == (self.document_id, self.document_generation) and self.document_bound:
                stable, state = self.document_id, 'managed_save_as_alias'
            if not self.document_bound or stable != self.document_id:
                generation = self.document_generation + 1
        else:
            if unsaved:
                session = registry.identify_unsaved(
                    instance_process_key=physical_instance_key(self.instance),
                    plugin_nonce=self.instance.plugin_session_nonce,
                )
                artifact = session['artifact_id']
            else:
                session = registry.identify(
                    instance_process_key=physical_instance_key(self.instance),
                    artifact=artifact,
                    path=path,
                    plugin_nonce=self.instance.plugin_session_nonce,
                    session_confirmed=True,
                )
            self.document_session = session
            stable, generation, state = (
                str(session["document_id"]),
                int(session["generation"]),
                str(session["state"]),
            )
        changed_path = self._path_observed and path != self._active_path
        if not self.document_bound or stable != self.document_id:
            if registry is None:
                self._legacy_save_aliases = {}
            self.document_id = stable
            self.document_bound = True
            self.document_generation = (
                max(generation, previous_generation + 1) if registry is None else generation
            )
            if changed_path:
                # Manual open is not the same managed document, even in the same PID.
                self.topology_epoch += 1
            self.original_path = path
        elif generation > previous_generation:
            self.document_generation = generation
            self.topology_epoch += 1
            self._fabric_epochs = {}
        return {
            "document_id": self.document_id,
            "artifact_id": artifact,
            "document_generation": self.document_generation,
            "state": state,
            "changed_path": changed_path,
        }

    @staticmethod
    def new_id() -> str:
        return str(uuid.uuid4())

    @property
    def coordinator(self) -> InstanceCoordinator:
        return InstanceCoordinator(self.bridge.database)

    @contextmanager
    def native_job_budget(self, job_id, limit, *, seconds=None):
        """Bind once before the accepted parent's first inspect/checkpoint/call.

        Discovery of the authenticated runtime contract precedes the parent.
        Re-entering the same parent reuses durable consumption, never resets it.
        """
        existing = self.current_native_budget
        if existing is not None:
            NativeJobBudget.require_active(self, job_id=job_id, limit=limit, seconds=seconds)
            yield existing
            return
        if self._native_budget_advertisement is None:
            self._restore_native_budget_contract(job_id)
        budget = NativeJobBudget(self, job_id, limit, seconds=seconds)
        self._native_budget = budget
        try:
            yield budget
        finally:
            self._native_budget = None

    @property
    def current_native_budget(self):
        return getattr(self, "_native_budget", None)

    def _budget_before_request(self, request):
        from .native_garment_stages import bind_stage_request

        if self.current_native_budget is None:
            record_unbudgeted_dispatch(self)
            return bind_stage_request(self, request)
        budget = self.current_native_budget
        request = budget.bind_request(request)
        with budget._stage_before_publication(request):
            return bind_stage_request(self, request)

    def _budget_after_request(self, request, client, result):
        budget = self.current_native_budget
        try:
            if budget is not None:
                budget.finish(request, client, result)
            if (
                result.get("transport_state") == "responded"
                and request["operation"].get("workflow") == "runtime_manifest"
            ):
                receipt = client.authenticated_receipt(
                    request["request_id"], expected_request=request
                )
                if receipt is not None:
                    self._last_native_transport = (request["request_id"], receipt)
        except Exception as error:
            if budget is not None:
                with suppress(Exception):
                    budget.mark_unknown()
                raise NativeJobBudgetUncertain() from error
            # Legacy non-budgeted calls retain their existing result semantics.
            self._last_native_transport = None

    def _native_budget_observer(self):
        """Create an observation-only transport accessor for a durable reservation."""
        if self.bridge.profile_version != CANDIDATE_PROFILE_VERSION:
            return DispatcherClientV3(
                QueuePaths(self.bridge.root / "queue", self.instance),
                self.coordinator,
                secret=self.bridge.secret,
                trigger=self._pump_trigger,
                clock=time.time,
                monotonic=time.monotonic,
                sleep=time.sleep,
            )
        from .ipc_v4 import CommandPaths, DispatcherClientV4
        from .state.execution import ExecutionStore

        return DispatcherClientV4(
            CommandPaths(self.bridge.root / "queue", self.instance),
            ExecutionStore(self.bridge.database),
            secret=self.bridge.secret,
            broker_id=self.new_id(),
            authority_root=str(self.bridge.verify_authority_root()),
            epoch=1,
            trigger=self._pump_trigger,
            clock=time.time,
            monotonic=time.monotonic,
            sleep=time.sleep,
            accepted_versions=self.bridge.accepted_command_versions,
        )

    def _restore_native_budget_contract(self, job_id):
        """Reauthenticate the original installed contract; never probe the SDK."""
        if (self.bridge.job_context or {}).get("job_id") != job_id:
            raise ValueError("NATIVE_JOB_BUDGET_PARENT_SCOPE_CHANGED")
        with self.bridge.database.connection() as db:
            exists = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND "
                "name='native_parent_budget_contracts'"
            ).fetchone()
            row = (
                db.execute(
                    "SELECT request_id FROM native_parent_budget_contracts WHERE job_id=?",
                    (job_id,),
                ).fetchone()
                if exists
                else None
            )
        if row is None:
            return
        self.authenticate_native_budget_contract(row["request_id"])

    def authenticate_native_budget_contract(self, request_id):
        """Admit an existing signed discovery from this exact installed runtime."""
        client = self._native_budget_observer()
        request = client.authenticated_request(request_id)
        expected = self.operation("runtime_manifest")
        if (
            request["operation"] != expected
            or request["config_sha256"] != self.bridge.config_sha256
            or request["instance"] != self.instance.to_dict()
            or request["contract_sha256"] != self.binding(expected)["contract_sha256"]
        ):
            raise ValueError("NATIVE_JOB_BUDGET_CONTRACT_RESTORE_MISMATCH")
        receipt = client.authenticated_receipt(request_id, expected_request=request)
        if receipt is None or receipt["operation_result"]["api_outcome"] != "success":
            raise ValueError("NATIVE_JOB_BUDGET_CONTRACT_RESTORE_UNAVAILABLE")
        from .shared.codec import NativeCodec

        runtime = NativeCodec().decode(receipt["operation_result"]["result"])
        installed_hash = digest(
            {
                path: checksum
                for path, checksum in self.bridge.manifest["files"].items()
                if path.endswith(".py")
            }
        )
        if (
            runtime.get("plugin_hash") != installed_hash
            or runtime.get("native_call_budget_contract") != "actual_native_calls_v1"
            or runtime.get("native_call_budget_scope_contract") != "native_session_parent_v1"
        ):
            raise ValueError("NATIVE_JOB_BUDGET_CONTRACT_CHANGED")
        self._runtime_snapshot = runtime
        self._native_budget_advertisement = {
            "contract": runtime["native_call_budget_contract"],
            "scope_contract": runtime["native_call_budget_scope_contract"],
            "instance": self.instance.to_dict(),
            "manifest_sha256": digest(runtime),
            "receipt_sha256": digest(receipt),
            "request_id": request_id,
        }

    @contextmanager
    def writer(self, record: dict[str, Any] | None = None):
        active = self.bridge._owner.get()
        if active is not None:
            if active[0] != self.instance:
                raise ValueError("INSTANCE_OWNER_MISMATCH")
            yield active[1]
            return
        transaction_owner = self.bridge.transactions.owner(self.instance)
        if transaction_owner is not None:
            self.coordinator.renew_instance(self.instance, transaction_owner, lease_seconds=3600)
            token = self.bridge._owner.set((self.instance, transaction_owner))
            try:
                yield transaction_owner
            finally:
                self.bridge._owner.reset(token)
            return
        owner = self.coordinator.claim_instance(
            self.instance, self.bridge.session_id, lease_seconds=3600
        )
        token = self.bridge._owner.set((self.instance, owner))
        try:
            yield owner
        finally:
            self.bridge._owner.reset(token)
            # Coordinator refuses release while any dispatch/effect is uncertain.
            release_deadline = time.monotonic() + 0.25
            while True:
                try:
                    self.coordinator.release_instance(self.instance, owner)
                    break
                except InstanceBusy:
                    self.recovery_required = True
                    break
                except sqlite3.OperationalError as error:
                    retryable = (getattr(error, "sqlite_errorcode", 0) or 0) & 0xFF in {
                        sqlite3.SQLITE_BUSY,
                        sqlite3.SQLITE_LOCKED,
                    }
                    if not retryable or time.monotonic() >= release_deadline:
                        # Keep the durable owner and the observed native result.
                        # A failed release is recovery work, not native failure.
                        self.recovery_required = True
                        break
                    time.sleep(min(0.01, release_deadline - time.monotonic()))

    def binding(self, operation: dict[str, Any]) -> dict[str, Any]:
        binding = self.bridge.bindings.get(operation["capability_id"])
        if not binding or any(
            binding.get(key) != operation.get(key)
            for key in ("kind", "module", "function", "workflow")
        ):
            raise ValueError("CONTRACT_UNRESOLVED")
        qualification = binding.get("simulation_build_qualification")
        if qualification is not None and (
            qualification.get("executable_sha256") != self.instance.executable_identity
        ):
            raise ValueError("SIMULATION_CONTROL_EXECUTABLE_MISMATCH")
        return binding

    def call_recipe_operation(
        self,
        operation: dict[str, Any],
        *,
        checkpoint: dict,
        timeout: float,
        expected_input_sha256: str | None = None,
    ):
        """Attach production checkpoint/target evidence to supported recipe mutations."""
        from .atomic import sha256_file
        from .fabric_checkpoint import returned
        from .shared.call_binding import normalize_call

        operation = normalize_call(operation, self.binding(operation))
        function = operation.get('function')
        if operation.get('module') != 'pattern_api' or function not in {
            'CreatePatternWithPoints',
            'SetPatternPieceName',
            'CreateInternalShapeWithPoints',
            'AddSeamlinePairGroup',
            'MovePatternPoint',
        }:
            raise ValueError('RECIPE_NATIVE_OPERATION_UNQUALIFIED')
        path = Path(checkpoint.get('path', '')).resolve()
        if (
            checkpoint.get('valid') is not True
            or checkpoint.get('instance') != self.instance.to_dict()
            or not path.is_relative_to((self.bridge.root / 'checkpoints').resolve())
            or not path.is_file()
            or sha256_file(path) != checkpoint.get('sha256')
        ):
            raise ValueError('RECIPE_CHECKPOINT_STALE')
        if function == 'MovePatternPoint' and checkpoint.get('document_id') != self.document_id:
            raise ValueError('DIMENSION_CHECKPOINT_DOCUMENT_MISMATCH')
        with self.writer():
            guard = None
            if function == 'AddSeamlinePairGroup':
                guard = self._seam_guard(operation, timeout=timeout)
            elif function != 'CreatePatternWithPoints':
                snapshot = self.inspect().value
                index = operation['args'][0]
                rows = [
                    row
                    for row in snapshot['patterns']
                    if type(index) is int and row['index'] == index
                ]
                if len(rows) != 1:
                    raise ValueError('RECIPE_TARGET_UNRESOLVED')
                guard = self.target_guard(rows[0], snapshot)
                if function in {'CreateInternalShapeWithPoints', 'MovePatternPoint'}:
                    receipt = self.call(
                        {
                            'kind': 'api',
                            'capability_id': 'api.pattern_api.GetPatternInputInformation',
                            'module': 'pattern_api',
                            'function': 'GetPatternInputInformation',
                            'workflow': None,
                            'args': [index],
                            'kwargs': {},
                        },
                        timeout=timeout,
                        observed_preconditions=('target_resolved',),
                    )
                    guard['pattern_input_sha256'] = digest(returned(receipt))
                    if (
                        expected_input_sha256 is not None
                        and guard['pattern_input_sha256'] != expected_input_sha256
                    ):
                        raise ValueError('DIMENSION_GEOMETRY_STALE')
            return self.call(
                operation,
                timeout=timeout,
                target_preconditions=guard,
                observed_preconditions=(
                    'owned_fixture_checkpoint',
                    'checkpoint_valid',
                    'target_resolved',
                ),
            )

    # One capability per documented overload; the arity decides the argument layout.
    SEWING_CAPABILITY_LAYOUT = {
        'api.pattern_api.AddSeamlinePairGroup': (6, (0, 2), (1, 3), (None, None)),
        'api.pattern_api.AddSeamlinePairGroup.inner': (7, (0, 2), (1, 4), (None, 3)),
        'api.pattern_api.AddSeamlinePairGroup.inner_pair': (8, (0, 3), (2, 5), (1, 4)),
    }

    def _seam_guard(self, operation: dict[str, Any], *, timeout: float) -> dict[str, Any]:
        """Bind both seam targets, their geometry digests and their line addressing.

        The plugin independently re-derives the same addressing from the operation and
        re-reads both patterns plus every inner-shape line length on MD's main thread, so
        a manual edit between the recipe's observation and this call fails closed.
        """
        from .fabric_checkpoint import returned

        layout = self.SEWING_CAPABILITY_LAYOUT.get(operation.get('capability_id'))
        if layout is None:
            raise ValueError('RECIPE_SEWING_CAPABILITY_UNQUALIFIED')
        arity, positions, lines, children = layout
        args = operation.get('args')
        if not isinstance(args, list) or len(args) != arity:
            raise ValueError('RECIPE_SEWING_ARGUMENTS_INVALID')
        snapshot = self.inspect().value
        rows = []
        for position in positions:
            index = args[position] if position < len(args) else None
            if type(index) is not int or index < 0:
                raise ValueError('RECIPE_SEWING_TARGET_INVALID')
            matches = [row for row in snapshot['patterns'] if row['index'] == index]
            if len(matches) != 1:
                raise ValueError('RECIPE_TARGET_UNRESOLVED')
            rows.append(matches[0])
        if rows[0]['index'] == rows[1]['index']:
            raise ValueError('RECIPE_SELF_SEWING_TARGET')
        guarded = []
        for row in rows:
            receipt = self.call(
                {
                    'kind': 'api',
                    'capability_id': 'api.pattern_api.GetPatternInputInformation',
                    'module': 'pattern_api',
                    'function': 'GetPatternInputInformation',
                    'workflow': None,
                    'args': [row['index']],
                    'kwargs': {},
                },
                timeout=timeout,
                observed_preconditions=('target_resolved',),
            )
            entry = self.target_guard(row, snapshot)['pattern']
            entry['information_sha256'] = digest(returned(receipt))
            guarded.append(entry)
        seam_lines = []
        for position, line_position, child_position in zip(
            positions, lines, children, strict=False
        ):
            line_index = args[line_position] if line_position < len(args) else None
            child_index = args[child_position] if child_position is not None else None
            if type(line_index) is not int or line_index < 0:
                raise ValueError('RECIPE_SEWING_LINE_INVALID')
            if child_index is not None and (type(child_index) is not int or child_index < 0):
                raise ValueError('RECIPE_SEWING_CHILD_INVALID')
            seam_lines.append(
                {
                    'pattern_index': args[position],
                    'line_index': line_index,
                    'child_index': child_index,
                }
            )
        return {'patterns': guarded, 'seam_lines': seam_lines}

    def reconcile(self, request_id: str) -> dict[str, Any]:
        """Observe authenticated late receipts; never trigger or clear quarantine here."""
        if self.bridge.profile_version == CANDIDATE_PROFILE_VERSION:
            # A candidate instance keeps its receipts on the v4 wire, which the legacy reconciler
            # cannot see; observation stays observation - it never publishes, wakes or calls native.
            from .ipc_v4 import CommandPaths, DispatcherClientV4
            from .state.execution import ExecutionStore

            context = self.bridge.job_context or {}
            client = DispatcherClientV4(
                CommandPaths(self.bridge.root / "queue", self.instance),
                ExecutionStore(self.bridge.database),
                secret=self.bridge.secret,
                broker_id=str(context.get("broker_instance_id") or "reconcile-observation"),
                authority_root=str(self.bridge.verify_authority_root()),
                epoch=int(context.get("broker_epoch") or 0),
                trigger=lambda *_: (_ for _ in ()).throw(RuntimeError("RECOVERY_MUST_NOT_TRIGGER")),
                clock=time.time,
                monotonic=time.monotonic,
                sleep=time.sleep,
                accepted_versions=self.bridge.accepted_command_versions,
            )
            return client.observe(request_id)
        client = DispatcherClientV3(
            QueuePaths(self.bridge.root / "queue", self.instance),
            self.coordinator,
            secret=self.bridge.secret,
            trigger=lambda *_: (_ for _ in ()).throw(RuntimeError("RECOVERY_MUST_NOT_TRIGGER")),
            clock=time.time,
            monotonic=time.monotonic,
            sleep=time.sleep,
        )
        return client.reconcile_request(request_id)

    @_native_budget_failure
    def call(
        self,
        operation: dict[str, Any],
        *,
        timeout: float = 120,
        internal_checkpoint: bool = False,
        internal_restore: bool = False,
        observed_preconditions: tuple[str, ...] = (),
        target_preconditions: dict[str, Any] | None = None,
        job_context: Mapping[str, Any] | None = None,
        step_id: str | None = None,
        project_authorization=None,
    ) -> dict[str, Any]:
        from .policy import OperationContext, evaluate_effects

        if self.current_native_budget is not None:
            NativeJobBudget.require_active(
                self,
                job_id=self.current_native_budget.job_id,
                limit=self.current_native_budget.limit,
            )
            timeout = self.current_native_budget.clamp_timeout(timeout)
        operation = loads(canonical_bytes(operation))
        if "__marvd_guard_v3" in operation["kwargs"]:
            raise ValueError("CALLER_GUARD_FORBIDDEN")
        binding = self.binding(operation)
        from .shared.call_binding import normalize_call

        operation = normalize_call(operation, binding)
        from .modal_hazards import modal_hazard

        if operation.get("kind") == "api":
            hazard = modal_hazard(
                str(operation.get("module") or ""),
                str(operation.get("function") or ""),
                list(operation.get("args") or []),
                dict(operation.get("kwargs") or {}),
            )
            if hazard is not None:
                raise ValueError(hazard)
        from .shared.pattern_exchange import is_scene_replacing_pattern_api

        if (
            is_scene_replacing_pattern_api(operation.get("module"), operation.get("function"))
            and "destructive" not in binding["effects"]
        ):
            raise ValueError("SCENE_REPLACEMENT_DESTRUCTIVE_EFFECT_REQUIRED")
        from .workorder.native_garment_policy import authorize_native_garment_operation

        native_garment_authorized = authorize_native_garment_operation(self, operation, binding)
        from .workorder.generated_finalizer_policy import authorize_generated_finalizer_operation

        generated_finalizer_authorized = authorize_generated_finalizer_operation(
            self, operation, binding
        )
        from .workorder.generated_acquisition_policy import (
            authorize_generated_acquisition_operation,
        )

        generated_acquisition_authorized = authorize_generated_acquisition_operation(
            self, operation, binding
        )
        self._require_background_pump(timeout)
        effects = frozenset(binding["effects"])
        if effects - {"scene_read"}:
            from .contracts import runtime_fingerprint

            if self._runtime_snapshot is None:
                self.read("runtime_manifest")
            if not binding.get("runtime_fingerprint") or binding[
                "runtime_fingerprint"
            ] != runtime_fingerprint(self._runtime_snapshot):
                raise ValueError("CONTRACT_RUNTIME_FINGERPRINT_MISMATCH")
        context = OperationContext(
            operation["capability_id"],
            effects,
            instance=self.instance.to_dict(),
            document_id=self.document_id,
            contract_sha256=binding["contract_sha256"],
            config_sha256=self.bridge.config_sha256,
            required_preconditions=tuple(binding.get("preconditions", [])),
            observed_preconditions=frozenset(observed_preconditions),
        )
        # An internal restore may proceed on the legacy boolean or on a verified broker grant; the
        # capability and effect checks stay in both cases.
        restore_authorized = (
            internal_restore
            and (
                self.bridge.allow_local_restore
                or getattr(self, "_restore_authorized", None) is not None
            )
            and operation["capability_id"] == "api.import_api.ImportZprjW"
            and "external" not in effects
        )
        project_authorized = False
        if project_authorization is not None:
            from .project_operations import ProjectNewAuthorization, ProjectOpenAuthorization

            if not isinstance(
                project_authorization, (ProjectOpenAuthorization, ProjectNewAuthorization)
            ):
                raise ValueError("PROJECT_OPEN_APPROVAL_INVALID")
            project_authorized = project_authorization.consume(self, operation)
        decision = evaluate_effects(
            context,
            approved_scope=restore_authorized
            or project_authorized
            or native_garment_authorized
            or generated_finalizer_authorized
            or generated_acquisition_authorized,
        )
        if not decision.permitted:
            raise ValueError(decision.reason_code)
        if (
            effects - {"scene_read"}
            and not self.bridge.allow_local_edits
            and not generated_finalizer_authorized
            and not generated_acquisition_authorized
        ):
            raise ValueError("LOCAL_EDIT_POLICY_REQUIRED")
        # Each path is declared by the reviewed binding, never by a function prefix.
        outputs = []
        for spec in binding.get("paths", []):
            position = spec.get("position")
            value = (
                operation["args"][position]
                if position is not None and position < len(operation["args"])
                else operation["kwargs"].get(spec["name"])
            )
            lexical_path(value)
            if spec["direction"] == "output":
                outputs.append(
                    self.bridge.validate_path(value, internal_checkpoint=internal_checkpoint)
                )
            elif not Path(value).is_file():
                raise ValueError("PATH_INPUT_MISSING")
        if self.bridge.profile_version == CANDIDATE_PROFILE_VERSION:
            return self._call_v4(
                operation,
                binding=binding,
                outputs=outputs,
                effects=effects,
                timeout=timeout,
                target_preconditions=target_preconditions,
                job_context=dict(job_context or self.bridge.job_context or {}),
                step_id=step_id,
            )
        with self.writer() as owner:
            if effects - {"scene_read"}:
                scene = self.read("scene_info")
                expected_path = (
                    self._active_path if self._path_observed else scene.get("project_path")
                )
                if expected_path is None or scene.get("project_path") != expected_path:
                    raise ValueError("DOCUMENT_TARGET_STALE")
                operation["kwargs"]["__marvd_guard_v3"] = {
                    "project_path": expected_path,
                    **(target_preconditions or {}),
                }
            # Preparing/authorizing a fresh action can overlap the kernel's
            # durable write for the previous receipt. Bound that metadata wait
            # separately; the transport still receives its fail-fast database
            # and retains its existing submission/unknown-outcome rules.
            metadata_database = StateDatabase(
                self.bridge.database.path,
                clock=self.bridge.database.clock,
                busy_timeout=min(V4_DATABASE_BUSY_TIMEOUT_SECONDS, float(timeout)),
            )
            store = PreparedActionStore(metadata_database)
            action = store.prepare_action(
                instance=self.instance,
                document_id=self.document_id,
                session_id=self.bridge.session_id,
                transaction_id=self.new_id(),
                operation=operation,
                outputs=outputs,
                destination=None,
                plan_sha256=digest(operation),
                config_sha256=self.bridge.config_sha256,
                contract_sha256=binding["contract_sha256"],
                ttl=timeout + 5,
            )
            approval_id = project_authorization.approval_id if project_authorized else self.new_id()
            store.authorize_action(
                action.id,
                action_hash=action.action_hash,
                instance=self.instance,
                document_id=self.document_id,
                approval_id=approval_id,
                approval_basis="local_policy",
            )
            if not store.claim_action(
                action.id,
                action_hash=action.action_hash,
                approval_id=approval_id,
                instance=self.instance,
                document_id=self.document_id,
            ):
                raise ValueError("ACTION_ALREADY_CLAIMED")
            request = action.request(
                deadline_at=iso_time(time.time() + timeout), secret=self.bridge.secret
            )

            client = DispatcherClientV3(
                QueuePaths(self.bridge.root / "queue", self.instance),
                self.coordinator,
                secret=self.bridge.secret,
                trigger=self._pump_trigger,
                clock=time.time,
                monotonic=time.monotonic,
                sleep=time.sleep,
            )
            if self.current_native_budget is not None:
                timeout = self.current_native_budget.clamp_timeout(timeout)
            request = self._budget_before_request(request)
            try:
                result = client.submit_v3(request, owner, timeout=timeout)
            except Exception as submission_error:
                try:
                    journal = self.coordinator.get_request(request["request_id"])
                    submitted = journal["state"] not in {"ready", "cancelled"}
                except LookupError:
                    submitted = False
                if submitted:
                    self.coordinator.mark_unknown(
                        request["request_id"], reason_code="V3_SUBMISSION_INTERRUPTED"
                    )
                result = client._outcome(
                    request["request_id"], submitted=submitted, reason="V3_SUBMISSION_INTERRUPTED"
                )
                result["host_error_type"] = type(submission_error).__name__
                if isinstance(submission_error, sqlite3.Error):
                    result["host_sqlite_errorcode"] = getattr(
                        submission_error, "sqlite_errorcode", None
                    )
            try:
                store.finish_action(
                    action.id,
                    state=(
                        "submitted"
                        if result["transport_state"] == "responded"
                        else "unknown"
                        if result["transport_state"] == "uncertain"
                        else "rejected"
                    ),
                    result=result,
                )
            except Exception:
                # Preserve native receipt axes even if the secondary action-store write fails.
                # The request journal remains the authority; never replay the action.
                self.recovery_required = True
                result = {**result, "reason_code": "ACTION_STORE_RECONCILIATION_REQUIRED"}
            self._budget_after_request(request, client, result)
            self._advance_topology_epoch(binding, result)
            return result

    def _call_v4(
        self,
        operation: dict[str, Any],
        *,
        binding: dict[str, Any],
        outputs: list[dict[str, Any]],
        effects: frozenset[str],
        timeout: float,
        target_preconditions: dict[str, Any] | None,
        job_context: Mapping[str, Any],
        step_id: str | None = None,
    ) -> dict[str, Any]:
        """Candidate wire (04.F): one broker-owned grant, one v4 command, one signed receipt.

        The broker fixes the request/permit/job identity, records the immutable command and its
        issued permit in one transaction, publishes it to this exact instance queue and wakes the
        candidate entry once. Entry is the kernel's CAS under the physical guard; the broker only
        records what it observes (entry, then the returned receipt).
        """
        from .broker.ownership import OwnershipStore, validate_policy_grant
        from .broker.store import JobStore
        from .ipc_v4 import CommandPaths, DispatcherClientV4
        from .state.execution import ExecutionStore

        job_id = job_context.get("job_id")
        grant = job_context.get("policy_grant")
        try:
            resolved_job = str(uuid.UUID(str(job_id)))
        except (ValueError, TypeError, AttributeError):
            raise ValueError("JOB_CONTEXT_REQUIRED") from None
        if resolved_job != job_id or not grant:
            raise ValueError("JOB_CONTEXT_REQUIRED")
        grant_hash = validate_policy_grant(grant)
        authority_root = self.bridge.verify_authority_root()
        job_store = JobStore(authority_root)
        ownership = OwnershipStore(job_store)
        recorded = self.ensure_leadership(
            ownership=ownership,
            job_store=job_store,
            job_context=job_context,
            fallback_broker_id=self.new_id(),
        )
        permit_id = self.new_id()
        # A step is identified by where it sits in the workflow, not by the capability it calls:
        # two calls of the same capability in one workflow would otherwise share one identity
        # (M03 step 2).
        resolved_step_id = str(step_id or f"{operation['capability_id']}")
        step_id = resolved_step_id
        document_generation = int(self.document_generation)
        with self.writer():
            guarded = dict(operation)
            if effects - {"scene_read"}:
                scene = self.read("scene_info")
                expected_path = (
                    self._active_path if self._path_observed else scene.get("project_path")
                )
                if expected_path is None or scene.get("project_path") != expected_path:
                    raise ValueError("DOCUMENT_TARGET_STALE")
                guarded["kwargs"] = {
                    **guarded["kwargs"],
                    "__marvd_guard_v3": {
                        "project_path": expected_path,
                        **(target_preconditions or {}),
                    },
                }
            request = signed(
                {
                    "protocol_version": 3,
                    "request_id": self.new_id(),
                    "session_id": self.bridge.session_id,
                    "instance": self.instance.to_dict(),
                    "document_id": self.document_id,
                    "transaction_id": self.new_id(),
                    "prepared_action_id": self.new_id(),
                    "plan_sha256": digest(guarded),
                    "config_sha256": self.bridge.config_sha256,
                    "contract_sha256": binding["contract_sha256"],
                    "deadline_at": iso_time(time.time() + timeout),
                    "operation": guarded,
                },
                self.bridge.secret,
            )
            paths = CommandPaths(self.bridge.root / "queue", self.instance)
            client = DispatcherClientV4(
                paths,
                ExecutionStore(self.bridge.database),
                secret=self.bridge.secret,
                broker_id=str(recorded["broker_instance_id"]),
                authority_root=str(authority_root),
                epoch=int(recorded["leadership_epoch"]),
                trigger=self._pump_trigger,
                clock=time.time,
                monotonic=time.monotonic,
                sleep=time.sleep,
                accepted_versions=self.bridge.accepted_command_versions,
            )
            anchor = getattr(self, "_fixture_request_anchor", None)
            if self.current_native_budget is not None:
                timeout = self.current_native_budget.clamp_timeout(timeout)
            request = self._budget_before_request(request)
            if anchor is not None:
                anchor(request)
            published_at = time.time()
            try:
                result = client.publish(
                    request,
                    fence_fields={
                        "job_id": job_id,
                        "step_id": step_id,
                        "permit_id": permit_id,
                        "document_generation": document_generation,
                    },
                    policy_hash=grant_hash,
                    document_id=self.document_id,
                    document_generation=document_generation,
                    instance_process_key=self.instance.key,
                    plugin_nonce=self.instance.plugin_session_nonce,
                    job_id=job_id,
                    step_id=step_id,
                    permit_id=permit_id,
                    timeout=timeout,
                )
            except BaseException:
                if self.current_native_budget is not None:
                    self.current_native_budget.mark_unknown()
                raise
            if result.get("transport_state") != "responded":
                # Why the wake did (or did not) reach MD, and what the kernel refused, are part of
                # the transport evidence of a command that never answered: a swallowed refusal is
                # not an explanation.
                evidence: dict[str, Any] = {}
                if self.wake_evidence is not None:
                    evidence["wake"] = dict(self.wake_evidence)
                fault = self._kernel_fault(since=published_at)
                if fault is not None:
                    evidence["kernel_fault"] = fault
                if evidence:
                    result = {
                        **result,
                        "transport_meta": {**(result.get("transport_meta") or {}), **evidence},
                    }
                    # Kept beside the run's state for every unanswered command, whatever workflow
                    # later swallows the exception (r49-r51 lost the reason on three paths).
                    with suppress(Exception):
                        from .read_failure_diagnostics import read_failure_diagnostic

                        target = (
                            self.bridge.root
                            / "wake-evidence"
                            / (str(request["request_id"]) + ".json")
                        )
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(
                            canonical_bytes(
                                {
                                    "request_id": request["request_id"],
                                    "step_id": step_id,
                                    "job_id": job_id,
                                    "diagnostic": read_failure_diagnostic(
                                        result, evidence.get("wake")
                                    ),
                                    "kernel_fault": evidence.get("kernel_fault"),
                                }
                            )
                        )
            self._reconcile_v4(
                ownership,
                request,
                result,
                job_id=job_id,
                step_id=step_id,
                permit_id=permit_id,
                dispatcher=client,
            )
            self._budget_after_request(request, client, result)
            self._advance_topology_epoch(binding, result)
            if result["transport_state"] != "responded":
                self.recovery_required = True
            return result

    def _require_background_pump(self, timeout: float) -> dict[str, Any]:
        """Wait for initial pump startup before publishing any native operation."""
        from .shared.protocol import positive_seconds
        from .shared.pump_protocol import pump_path, read_pump, refresh_pump

        if "shared/ui_pump.py" not in self.bridge.manifest.get("files", {}):
            raise RuntimeError("BACKGROUND_BUNDLE_REINSTALL_REQUIRED")
        deadline = time.monotonic() + min(positive_seconds(timeout), BOOTSTRAP_RECEIPT_WAIT_SECONDS)
        probed = False
        while True:
            info = read_pump(
                pump_path(self.bridge.root, self.instance.pid),
                secret=self.bridge.secret,
                identity=self.instance.to_dict(),
                bundle_id=self.bridge.deployment["bundle_id"],
            )
            if info is not None:
                return info
            remaining = deadline - time.monotonic()
            if not probed and remaining > 0:
                probed = True
                info = refresh_pump(
                    pump_path(self.bridge.root, self.instance.pid),
                    secret=self.bridge.secret,
                    identity=self.instance.to_dict(),
                    bundle_id=self.bridge.deployment["bundle_id"],
                    timeout=min(2.0, remaining),
                )
                if info is not None:
                    return info
            if time.monotonic() >= deadline:
                raise RuntimeError("BACKGROUND_PUMP_UNAVAILABLE")
            time.sleep(min(0.05, deadline - time.monotonic()))

    def _pump_trigger(self, request_id: str, budget: float) -> None:
        """Wake the exact resident kernel without UI delivery or automatic retries."""
        from .shared.pump_protocol import pump_path, read_pump, refresh_pump, wake_pump

        deadline = time.monotonic() + max(0.0, budget)
        info = read_pump(
            pump_path(self.bridge.root, self.instance.pid),
            secret=self.bridge.secret,
            identity=self.instance.to_dict(),
            bundle_id=self.bridge.deployment["bundle_id"],
        )
        if info is None and budget > 0:
            info = refresh_pump(
                pump_path(self.bridge.root, self.instance.pid),
                secret=self.bridge.secret,
                identity=self.instance.to_dict(),
                bundle_id=self.bridge.deployment["bundle_id"],
                timeout=min(2.0, budget),
            )
        self.wake_evidence = {
            "request_id": request_id,
            "route": "background_pump",
            "attempts": 1,
            "trigger_attempted": False,
            "reason_code": None,
        }
        if time.monotonic() >= deadline or info is None:
            self.wake_evidence["reason_code"] = "BACKGROUND_PUMP_UNAVAILABLE"
            raise RuntimeError("BACKGROUND_PUMP_UNAVAILABLE")
        posted = wake_pump(info)
        self.wake_evidence.update(
            trigger_attempted=posted,
            hwnd=info["hwnd"],
            busy=info.get("busy", False),
            modal=info.get("modal", False),
            reason_code=None if posted else "BACKGROUND_WAKE_NOT_POSTED",
        )
        # SetTimer also services the same queue. A failed post is not authority
        # to publish another command or fall back to clicking the plug-in.

    def _v4_trigger(self, request_id: str, budget: float) -> None:
        """One ticket-free wakeup of the exact candidate entry, with its delivery recorded.

        The receipt decides the outcome and never the trigger - but a trigger that refuses before
        it clicks is reported (and re-delivered once, inside the caller's own budget) instead of
        disappearing: a wake that never reached MD is not a slow native call.
        """
        deadline = time.monotonic() + max(0.0, float(budget))
        evidence: dict[str, Any] = {"request_id": request_id, "attempts": 0}
        # A stale intent left behind by a delivery that never landed makes the kernel refuse the
        # whole invocation (read_bootstrap_trigger raises on an expired challenge before it
        # dispatches), so an expired one is archived first. A live one is never touched: it is a
        # pending delivery that this click may serve.
        from .shared.bootstrap import BootstrapMismatch, retire_expired_bootstrap_intent

        try:
            retired = retire_expired_bootstrap_intent(
                self.bridge.deployment["sidecar_path"],
                pid=int(self.instance.pid),
                secret=self.bridge.secret,
            )
            if retired is not None:
                evidence["archived_expired_intent"] = retired.get("archived_path")
        except BootstrapMismatch:
            evidence["pending_intent"] = "live"
        except Exception as error:  # noqa: BLE001 - the receipt decides, never this bookkeeping
            evidence["intent_bookkeeping"] = type(error).__name__
        attempts = 1 if getattr(self, "_incident_probe", False) else WAKE_DELIVERY_ATTEMPTS
        for attempt in range(1, attempts + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                evidence.setdefault("reason_code", "WAKE_BUDGET_EXHAUSTED")
                break
            self.ui.timeout = min(WAKE_CLICK_BUDGET_SECONDS, max(1.0, remaining))
            evidence["attempts"] = attempt
            try:
                reply = self.ui.invoke_dispatcher(request_id)
            except Exception as error:  # noqa: BLE001 - the receipt decides, not the trigger
                evidence["reason_code"] = type(error).__name__
                break
            try:
                from .read_failure_diagnostics import worker_reply

                sanitized = worker_reply(reply, attempt)
                evidence.setdefault("worker_replies", []).append(sanitized)
                if "ui_worker_diagnostic" in sanitized:
                    evidence["ui_worker_diagnostic"] = sanitized["ui_worker_diagnostic"]
            except Exception:
                pass
            evidence["reason_code"] = reply.get("reason_code")
            evidence["trigger_attempted"] = reply.get("trigger_attempted")
            evidence["window_evidence"] = reply.get("window_evidence")
            if reply.get("observation") is not None:
                evidence["observation"] = reply["observation"]
            if reply.get("reason_code") is None:
                break
            if reply.get("trigger_attempted"):
                # A click was delivered, so the default is to let the receipt decide. The one
                # exception is a focus refusal the worker's own trace places before the entry
                # click, while this request is the only command waiting for this instance: no
                # dispatcher entry was input, so another wake can only serve this same request,
                # and the permit CAS still admits at most one entry (r32/r38).
                rewake = NativeSession._rewake_after_focus_refusal(self, reply, request_id)
                evidence.setdefault("rewake_decisions", []).append(rewake)
                if not rewake["allowed"]:
                    break
            if attempt < attempts:
                time.sleep(min(WAKE_RETRY_BACKOFF_SECONDS, max(0.0, deadline - time.monotonic())))
        self.wake_evidence = evidence

    def _v4_retrigger(self, request_id: str, budget: float) -> dict[str, Any]:
        """One more wake for a published command that was never entered.

        A command still 'issued' has not entered MD, and its permit CAS admits exactly one entry,
        so another wake cannot run it twice (r51: an ExportPatternJSON stayed issued). Admitted only
        while it is the sole pending command of this instance. The decision is kept with the
        evidence.
        """
        decision = {
            "request_id": request_id,
            "never_entered": NativeSession._never_entered(self, request_id),
            "read_only_step": NativeSession._read_only_step(self, request_id),
            "allowed": False,
        }
        if decision["never_entered"]:
            from .ipc_v4 import CommandPaths

            paths = CommandPaths(self.bridge.root / "queue", self.instance)
            try:
                published = {p.name[: -len(".json")] for p in paths.commands.glob("*.json")}
                answered = {p.name[: -len(".v4.json")] for p in paths.receipts.glob("*.v4.json")}
                quarantined = {p.name[: -len(".json")] for p in paths.quarantine.glob("*.json")}
                decision["pending_requests"] = sorted(published - answered - quarantined)[:8]
                decision["allowed"] = decision["pending_requests"] == [request_id]
            except OSError:
                pass
        if decision["allowed"]:
            NativeSession._v4_trigger(self, request_id, budget)
        if self.wake_evidence is not None:
            self.wake_evidence.setdefault("retrigger_decisions", []).append(decision)
        return decision

    def _never_entered(self, request_id: str) -> bool:
        try:
            with sqlite3.connect(
                "file:" + str(self.bridge.root / "state-v3.sqlite3") + "?mode=ro", uri=True
            ) as db:
                row = db.execute(
                    "SELECT state FROM commands_v4 WHERE request_id=?", (request_id,)
                ).fetchone()
        except (sqlite3.Error, AttributeError, TypeError):
            return False
        return row is not None and row[0] == "issued"

    def _read_only_step(self, request_id: str) -> bool:
        """Whether this published command's installed binding only reads the scene."""
        try:
            with sqlite3.connect(
                "file:" + str(self.bridge.root / "state-v3.sqlite3") + "?mode=ro", uri=True
            ) as db:
                row = db.execute(
                    "SELECT step_id, state FROM commands_v4 WHERE request_id=?", (request_id,)
                ).fetchone()
        except (sqlite3.Error, AttributeError, TypeError):
            return False
        if row is None or row[1] != "issued":
            return False
        binding = (getattr(self.bridge, "bindings", None) or {}).get(row[0]) or {}
        return binding.get("effects") == ["scene_read"]

    def _rewake_after_focus_refusal(
        self, reply: Mapping[str, Any], request_id: str
    ) -> dict[str, Any]:
        """Whether a delivered-but-refused wake may be repeated for the same request."""
        trace = (reply.get("ui_worker_diagnostic") or {}).get("transport_trace") or {}
        decision = {
            "reason_code": reply.get("reason_code"),
            "dispatcher_entry_input_attempted": trace.get("dispatcher_entry_input_attempted"),
            "trace_request_id_matches": trace.get("request_id") == request_id,
            "read_only_step": NativeSession._read_only_step(self, request_id),
            "pending_requests": None,
            "allowed": False,
        }
        # A focus refusal before the entry click delivered nothing; a read-only command has no
        # effect to repeat (r35/r39/r49: reads that were never delivered stranded their jobs).
        # Either way the permit CAS admits at most one entry.
        focus_before_entry = (
            reply.get("reason_code") == "UI_FOCUS_MISMATCH"
            and trace.get("dispatcher_entry_input_attempted") is False
            and decision["trace_request_id_matches"]
        )
        if not (focus_before_entry or decision["read_only_step"]):
            return decision
        from .ipc_v4 import CommandPaths

        paths = CommandPaths(self.bridge.root / "queue", self.instance)
        try:
            published = {p.name[: -len(".json")] for p in paths.commands.glob("*.json")}
            answered = {p.name[: -len(".v4.json")] for p in paths.receipts.glob("*.v4.json")}
            quarantined = {p.name[: -len(".json")] for p in paths.quarantine.glob("*.json")}
        except OSError:
            return decision
        pending = sorted(published - answered - quarantined)
        decision["pending_requests"] = pending[:8]
        decision["allowed"] = pending == [request_id]
        return decision

    def _kernel_fault(self, *, since: float) -> dict[str, Any] | None:
        """The fault the kernel recorded for this MD process since this command was published.

        The kernel writes one record per pid when an invocation stops before it can answer; a
        record older than this command is not this command's reason.
        """
        path = self.bridge.root / "kernel-faults" / (str(int(self.instance.pid)) + ".json")
        try:
            if path.stat().st_mtime < since - 1.0:
                return None
            record = loads(path.read_bytes())
        except (OSError, ValueError):
            return None
        return record if isinstance(record, dict) else None

    def ensure_leadership(
        self, *, ownership, job_store, job_context: Mapping[str, Any], fallback_broker_id: str
    ) -> dict[str, Any]:
        """Establish this physical instance's broker leadership before the first command.

        A clean store has no leadership row and the kernel refuses a fence nobody issued, so the
        broker records its own leadership and instance binding first. Document trust is never
        promoted by this: a fresh row keeps record-unknown trust, which is all a first read needs
        (M03 step 2, RW-021).
        """
        recorded = (
            ownership.state(self.instance.key) if ownership.recorded(self.instance.key) else None
        )
        context_broker = str(job_context.get("broker_instance_id") or "")
        context_epoch = job_context.get("broker_epoch")
        if recorded is not None and (
            not context_broker or context_broker == recorded["broker_instance_id"]
        ):
            return recorded
        claimed = ownership.claim_leadership(
            self.instance.key,
            broker_instance_id=(context_broker or fallback_broker_id)
            if recorded is None
            else context_broker,
            epoch=int(context_epoch if context_epoch is not None else job_store.claim_epoch()),
        )
        return claimed

    def _reconcile_v4(
        self,
        ownership,
        request: dict[str, Any],
        result: dict[str, Any],
        *,
        job_id: str,
        step_id: str,
        permit_id: str,
        dispatcher=None,
    ) -> None:
        """Record observed entry and return separately; a client timeout never claims either."""
        if result.get("api_outcome") == "not_called":
            # A dispatcher entry CAS can precede a policy refusal without entering the SDK.
            # Authenticate the stored typed result before projecting; never infer this from a
            # falsey native_started, an unsigned projection, or a missing postcondition.
            try:
                from .broker.no_entry_settlement import settle_live_no_entry

                if dispatcher is None or result.get("request_id") != request.get("request_id"):
                    raise ValueError("CURRENT_DISPATCHER_RECEIPT_REQUIRED")
                settle_live_no_entry(
                    client=dispatcher,
                    ownership=ownership,
                    result=result,
                    job_id=job_id,
                    step_id=step_id,
                    permit_id=permit_id,
                )
            except Exception:  # Projection failure must not hide or replace the failed API result.
                with suppress(Exception):
                    previous = ownership.state(self.instance.key)
                    if previous["native_state"] == "idle" or (
                        previous["native_state"] == "executing"
                        and previous["native_job_id"] == job_id
                        and previous["native_step_id"] == step_id
                    ):
                        ownership.mark_native_unknown(
                            self.instance.key,
                            reason_code="NO_SDK_ENTRY_PROOF_UNVERIFIED",
                            evidence={"request_id": request["request_id"], "permit_id": permit_id},
                        )
            return
        command = None
        try:
            from .state.execution import ExecutionStore

            command = ExecutionStore(self.bridge.database).command(request["request_id"])
        except Exception:  # noqa: BLE001 - the ownership record must not mask the receipt axes
            command = None
        state = str((command or {}).get("state") or "")
        if state in {"entering", "receipted", "unknown"}:
            entry_evidence = (
                "execution_event_entered"
                if state in {"entering", "receipted"}
                else "entered_marker"
            )
            with suppress(Exception):
                # Already-recorded entry is not a new failure; the receipt decides the outcome.
                ownership.enter_native_v4(
                    self.instance.key,
                    permit_id=permit_id,
                    job_id=job_id,
                    step_id=step_id,
                    command_sha256=str((command or {}).get("command_sha256") or "0" * 64),
                    entered_at=time.time(),
                    evidence=entry_evidence,
                )
        if result.get("transport_state") == "responded":
            return_kind = str(
                (result.get("transport_meta") or {}).get("return_kind") or "synchronous"
            )
            settled = result.get("effect_state") in {"none", "applied"} and result.get(
                "postcondition_state"
            ) in {"passed", "not_applicable"}
            binding = (getattr(self.bridge, "bindings", None) or {}).get(step_id) or {}
            if (
                not settled
                and binding.get("effects") == ["scene_read"]
                and result.get("effect_state") == "none"
                and result.get("native_entry_state") == "returned"
                and (
                    result.get("api_outcome") in {"success", "failed"}
                    or (
                        step_id
                        in {
                            "workflow.qt_snapshot",
                            "workflow.qt_animation_state",
                            "workflow.qt_action_state",
                            "workflow.qt_object_meta",
                        }
                        and result.get("reason_code") == "RESULT_ENCODING_FAILED"
                    )
                )
            ):
                # A read-only binding returned with no effect but its observation failed (r40: an
                # empty cloth read). The call is over and changed nothing, so the document is not
                # put into recovery; the job still fails on the refused observation.
                settled = True
            if return_kind != "synchronous":
                # The API returned but the work it started is still running: the reservation stays
                # held and the return is recorded as its own observation instead of being promoted
                # to a completion (M02 D-M02.7, RW-020).
                with suppress(Exception):
                    ownership.mark_native_unknown(
                        self.instance.key,
                        reason_code="NATIVE_ASYNC_PENDING",
                        evidence={
                            "request_id": request["request_id"],
                            "permit_id": permit_id,
                            "return_kind": return_kind,
                            "native_entry_state": result.get("native_entry_state"),
                        },
                    )
                return
            outcome = "completed" if settled else "unknown"
            with suppress(Exception):
                # The signed receipt file stays authoritative if this projection cannot be written.
                ownership.finish_native(
                    self.instance.key,
                    outcome=outcome,
                    evidence={
                        "request_id": request["request_id"],
                        "permit_id": permit_id,
                        "effect_state": result.get("effect_state"),
                    },
                )

    def _advance_topology_epoch(self, binding: dict, result: dict) -> None:
        """Invalidate old refs on confirmed or uncertain structural native effects."""
        if (
            binding.get('invalidates_topology') is True
            and result.get('effect_state') != 'none'
            and (
                result.get('native_started') is True or result.get('transport_state') == 'uncertain'
            )
        ):
            self.topology_epoch += 1
        if (
            binding.get('module') == 'import_api'
            and binding.get('function') == 'ImportZpac'
            and result.get('transport_state') == 'responded'
            and result.get('native_started') is True
            and result.get('api_outcome') == 'success'
            and result.get('postcondition_state') == 'passed'
            and result.get('effect_state') == 'applied'
        ):
            self._accept_owned_garment_document(result, binding)

    def _accept_owned_garment_document(self, result, binding):
        """Preserve lineage only for this newly completed, owned empty-scene import."""
        from .broker.documents import is_unsaved_path, normalize_path
        from .shared.codec import NativeCodec

        grant = (self.bridge.job_context or {}).get('policy_grant') or {}
        if (
            grant.get('mutation') is not True
            or not grant.get('fixture_ref')
            or not {'owned_fixture_checkpoint', 'empty_scene_observed'}
            <= set(binding.get('preconditions') or ())
        ):
            return  # No inferred lineage for an unowned/manual import.
        try:
            decoded = NativeCodec().decode(result['result'])
            post = decoded.get('postcondition', {}) if isinstance(decoded, dict) else {}
            previous, active = post.get('previous_path'), post.get('active_path')
            if (
                not isinstance(decoded, dict)
                or decoded.get('native_return') is not True
                or post.get('adapter') != 'garment_import_observed'
                or post.get('path_observed_in_native_call') is not True
                or type(previous) is not str
                or type(active) is not str
                or type(post.get('previous_pattern_count')) is not int
                or post['previous_pattern_count'] != 0
                or type(post.get('previous_avatar_count')) is not int
                or post['previous_avatar_count'] != 0
                or type(post.get('avatar_count')) is not int
                or post['avatar_count'] != 0
                or type(post.get('pattern_count')) is not int
                or post['pattern_count'] <= 0
                or not self.document_bound
                or not self._path_observed
            ):
                raise ValueError('GARMENT_DOCUMENT_TRANSITION_UNOBSERVED')
            previous_matches = (
                is_unsaved_path(previous) and is_unsaved_path(self._active_path)
                if is_unsaved_path(previous) or is_unsaved_path(self._active_path)
                else normalize_path(previous) == normalize_path(self._active_path)
            )
            if not previous_matches:
                raise ValueError('GARMENT_DOCUMENT_TRANSITION_STALE')
            if is_unsaved_path(active):
                self.record_unsaved_transition(
                    result['request_id'], active_path=active, new_document=False
                )
            elif not is_unsaved_path(previous) and normalize_path(active) == normalize_path(
                previous
            ):
                self.record_document_transition('import_confirmed', observed_path=active)
            else:
                raise ValueError('GARMENT_DOCUMENT_TRANSITION_UNQUALIFIED')
        except (ValueError, KeyError, TypeError, AttributeError, OSError, sqlite3.Error):
            self.recovery_required = True
            raise

    def record_unsaved_transition(self, request_id: str, *, active_path: str, new_document: bool):
        """Publish a confirmed native event before inspect can rebind a no-file path."""
        from .broker.documents import artifact_id, is_unsaved_path
        from .shared.fence import physical_instance_key

        if type(active_path) is not str or not is_unsaved_path(active_path):
            raise ValueError('UNSAVED_DOCUMENT_TRANSITION_REQUIRED')
        registry = self._document_registry(require=True)
        if self.document_session is None:
            # A legacy saved session has no broker record yet. Only a confirmed
            # NewProject may discard it; imports cannot invent owned path lineage.
            if not new_document or not self.document_bound or is_unsaved_path(self._active_path):
                raise ValueError('DOCUMENT_SESSION_TRANSITION_UNBOUND')
            prior = registry.identify(
                instance_process_key=physical_instance_key(self.instance),
                artifact=artifact_id(self._active_path),
                path=self._active_path,
                plugin_nonce=self.instance.plugin_session_nonce,
                session_confirmed=True,
            )
        else:
            prior = {'document_id': self.document_id, 'generation': self.document_generation}
        recorded = registry.transition_unsaved(
            instance_process_key=physical_instance_key(self.instance),
            plugin_nonce=self.instance.plugin_session_nonce,
            document_id=prior['document_id'],
            generation=int(prior['generation']),
            request_id=request_id,
            new_document=new_document,
        )
        self.document_session = recorded
        self.document_id, self.document_generation = (
            recorded['document_id'],
            int(recorded['generation']),
        )
        self.document_bound = True
        self._active_path, self._path_observed = active_path, True
        self.expected_state = {}
        self._fabric_epochs, self._fabric_catalog, self._legacy_save_aliases = {}, {}, {}
        if new_document:
            self.original_path = active_path
        return recorded

    @staticmethod
    def operation(workflow: str, kwargs: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "kind": "workflow",
            "capability_id": "workflow." + workflow,
            "module": None,
            "function": None,
            "workflow": workflow,
            "args": [],
            "kwargs": kwargs or {},
        }

    @_native_budget_failure
    def read(self, workflow: str, kwargs: dict[str, Any] | None = None) -> Any:
        from .shared.codec import NativeCodec

        result = self.call(self.operation(workflow, kwargs))
        if result["api_outcome"] != "success":
            budget = self.current_native_budget
            error = (
                NativeJobBudgetUncertain()
                if type(budget) is NativeJobBudget and budget.state != "ready"
                else ValueError(result.get("reason_code") or "INSPECTION_FAILED")
            )
            try:
                from .read_failure_diagnostics import attach_read_failure

                attach_read_failure(error, result, getattr(self, "wake_evidence", None))
            except Exception:
                pass

            raise error
        try:
            decoded = NativeCodec().decode(result["result"])
        except Exception as error:
            if type(self.current_native_budget) is NativeJobBudget:
                with suppress(Exception):
                    self.current_native_budget.mark_unknown()
                raise NativeJobBudgetUncertain() from error
            raise
        if workflow == "runtime_manifest":
            self._runtime_snapshot = decoded
            transport = getattr(self, "_last_native_transport", None)
            if (
                transport is not None
                and transport[0] == result["request_id"]
                and type(decoded) is dict
                and decoded.get("native_call_budget_contract") == "actual_native_calls_v1"
                and decoded.get("native_call_budget_scope_contract") == "native_session_parent_v1"
            ):
                self._native_budget_advertisement = {
                    "contract": decoded["native_call_budget_contract"],
                    "scope_contract": decoded["native_call_budget_scope_contract"],
                    "instance": self.instance.to_dict(),
                    "manifest_sha256": digest(decoded),
                    "receipt_sha256": digest(transport[1]),
                    "request_id": result["request_id"],
                }
            else:
                self._native_budget_advertisement = None
        return decoded

    def inspect(self, *, stages=None, stage_key=None):
        from .contracts import runtime_fingerprint
        from .scene import collect_snapshot

        def read(workflow, kwargs=None):
            if stages is None:
                return self.read(workflow, kwargs)
            from .fabric_checkpoint import returned
            from .native_garment_stages import NativeGarmentStages

            if (
                type(stages) is not NativeGarmentStages
                or stages.session is not self
                or not isinstance(stage_key, tuple)
                or not stage_key
            ):
                raise ValueError("JOURNALED_INSPECTION_SCOPE_REQUIRED")
            return returned(stages.call((*stage_key, workflow), self.operation(workflow, kwargs)))

        if stages is not None and self._runtime_snapshot is None:
            raise ValueError("JOURNALED_INSPECTION_RUNTIME_CONTRACT_REQUIRED")
        if self._runtime_snapshot is None:
            self._runtime_snapshot = self.read("runtime_manifest")
        fingerprint = runtime_fingerprint(self._runtime_snapshot)
        if fingerprint is None:
            raise ValueError("RUNTIME_FINGERPRINT_UNRESOLVED")
        scene = read("scene_info")
        path = scene.get("project_path")
        if path is not None:
            # The live document identity is broker-issued per physical instance (N07); the path
            # UUID remains the artifact identity for historic references.
            self.bind_document_path(path)
        elif not self._path_observed:
            self.original_path = path
        if path is not None:
            self._active_path, self._path_observed = path, True
        observed = collect_snapshot(
            document_id=self.document_id,
            instance=self.instance.to_dict(),
            runtime_fingerprint=fingerprint,
            read=lambda workflow: read(
                workflow, {"details": True} if workflow == "list_patterns" else None
            ),
            observed_at=iso_time(time.time()),
            source=self,
            topology_epoch=self.topology_epoch,
        )
        observed.value["document_observation"] = {
            "original_path": self.original_path,
            "active_path": path,
            "dirty": None,
            "dirty_observed": False,
            "document_id": self.document_id,
            "document_generation": self.document_generation,
            "artifact_id": (self.document_session or {}).get("artifact_id"),
            "identity_limitation": (
                "managed session identity; same-path native reopen and unobserved manual unsaved "
                "resets have no observed generation API"
            ),
            "manual_reopen_detected": False,
            "guard_scope": "path+dirty-unobserved",
        }
        from .garment_sample_identity import correspondence_identity, document_identity

        observed.value["document_instance"] = document_identity(self)
        observed.value["correspondence_generation"] = correspondence_identity(self)
        # Fabric epochs and refs settle before the seal is taken (M01 D-M01.3): a digest taken
        # before the refs were final would describe a scene that never existed.
        catalog = {row["index"]: row.get("name") for row in observed.value["fabrics"]}
        for index in self._fabric_catalog.keys() | catalog.keys():
            if index in self._fabric_catalog and self._fabric_catalog.get(index) != catalog.get(
                index
            ):
                self._fabric_epochs[index] = self._fabric_epochs.get(index, 0) + 1
        for row in observed.value["fabrics"]:
            epoch = self._fabric_epochs.get(row["index"], 0)
            row["identity_epoch"] = epoch
            row["ref"] = str(
                uuid.uuid5(
                    uuid.UUID(self.document_id),
                    f"fabric:{self.topology_epoch}:{epoch}:{row['index']}",
                )
            )
        self._fabric_catalog = catalog
        # A fresh snapshot is the new expected state for later guards (N07 step 5). The seal is the
        # semantic projection of that final observation, and expected_state is not an input to it
        # (M01 D-M01.2) - otherwise re-reading an unchanged scene would invalidate its own seal.
        from .scene.snapshots import comparison_scope, snapshot_hash

        scope = comparison_scope(observed.value)
        self.expected_state = {
            "document_id": self.document_id,
            "document_generation": self.document_generation,
            "topology_epoch": self.topology_epoch,
            "semantic_hash": snapshot_hash(observed.value),
            "semantic_schema_version": scope["semantic_schema_version"],
            "comparable_fields": scope["projected_fields"],
            "unobserved_fields": scope["unobserved_fields"],
            "observed_at": observed.value.get("observed_at"),
        }
        observed.value["expected_state"] = dict(self.expected_state)
        return observed

    def inspect_target(self, ref: str) -> dict[str, Any]:
        from .scene import resolve_ref

        return resolve_ref(self.inspect().value, ref)

    def observe_plan_geometry(self, edits, snapshot):
        from .dimension_plan import observe_plan_geometry

        return observe_plan_geometry(self, edits, snapshot)

    def inspect_dimension_target(self, ref):
        from .dimension_plan import observe_target

        return observe_target(self, ref)

    def execute_dimension_step(self, step, checkpoint, observed):
        from .dimension_plan import execute_move

        return execute_move(self, step, checkpoint, observed)

    def inspect_fabric(self, ref: str) -> dict[str, Any]:
        from .scene import resolve_ref

        return resolve_ref(self.inspect().value, ref, "fabrics")

    @staticmethod
    def target_guard(pattern: dict[str, Any], snapshot: dict[str, Any], fabric=None):
        """The reviewed target capsule: the pattern row and, when given, the exact fabric row.

        A call that only targets a fabric carries no pattern capsule at all: an empty pattern row
        reads as an unresolved pattern target to the kernel, which is stricter than the call needs
        to be and refused every fabric naming call (measured 2026-09-23).
        """
        guard: dict[str, Any] = {}
        if pattern:
            row = {key: pattern[key] for key in ("index", "name", "fabric_index") if key in pattern}
            if "information" in pattern and pattern["information"] is not None:
                row["information_sha256"] = digest(pattern["information"])
            guard["pattern"] = row
        if fabric is not None:
            guard["fabric"] = {key: fabric[key] for key in ("index", "name")}
            guard["fabric_catalog_sha256"] = digest(
                [{"index": item["index"], "name": item.get("name")} for item in snapshot["fabrics"]]
            )
        return guard

    def plan_blockers(self, intent: dict[str, Any]) -> list[str]:
        from .fabric_checkpoint import REQUIRED_BINDINGS

        required = {"workflow.checkpoint", "workflow.list_patterns", "workflow.list_fabrics"}
        required.update(REQUIRED_BINDINGS)
        for step in intent["steps"]:
            if step['action']['kind'] == 'move_dimension_point':
                required.update(
                    {
                        'api.pattern_api.MovePatternPoint',
                        'api.pattern_api.GetPatternInputInformation',
                        'api.pattern_api.GetPatternLineInfo',
                    }
                )
                continue
            required.add(
                "api.pattern_api.SetPatternPieceName"
                if step["action"]["kind"] == "rename"
                else "api.fabric_api.AssignFabricToPattern"
            )
        if intent["output_path"]:
            self.bridge.validate_path(intent["output_path"])
            required.add("workflow.save_project")
        blockers = [
            "CONTRACT_MISSING:" + name
            for name in sorted(required)
            if name not in self.bridge.bindings
        ]
        if not self._path_observed:
            blockers.append("DOCUMENT_PATH_UNOBSERVED")
        return blockers

    def approval_scope(self, intent: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
        from .scene.snapshots import snapshot_hash

        return {
            "plan_sha256": intent["plan_sha256"],
            "snapshot_sha256": snapshot_hash(snapshot),
            "instance": self.instance.to_dict(),
            "document_id": self.document_id,
            "config_sha256": self.bridge.config_sha256,
            "contracts_sha256": digest(self.bridge.bindings),
            "output_path": intent["output_path"],
        }

    def authorize(self, scope: dict[str, Any]) -> None:
        if not self.bridge.allow_local_edits:
            raise ValueError("LOCAL_EDIT_POLICY_REQUIRED")
        if scope["instance"] != self.instance.to_dict() or scope["document_id"] != self.document_id:
            raise ValueError("APPROVAL_STALE")

    def checkpoint(self, record: dict[str, Any], *, timeout: float = 120) -> dict[str, Any]:
        with self.writer():
            return self._checkpoint_owned(record, timeout=timeout)

    def _checkpoint_owned(self, record: dict[str, Any], *, timeout: float) -> dict[str, Any]:
        from .fabric_checkpoint import FabricCatalogCheckpoint

        before = self.inspect().value
        path = self.bridge.root / "checkpoints" / (self.new_id() + ".zprj")
        internal_checkpoint = True
        from .workorder.native_garment_policy import _validated_session_grant

        grant = _validated_session_grant(self)
        if grant is not None and grant.get("owned_project") is not None:
            # This is the signed dedicated lifecycle's output scope; the normal
            # output-root validator remains active, rather than an internal path
            # escape. The full-state supplier was checked by parent admission.
            from .owned_project_restore import owned_restore_preflight

            owned_restore_preflight(self)
            path = (
                Path(grant["owned_project"]["observation"]["project_root"])
                / "checkpoints"
                / path.name
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            internal_checkpoint = False
        generated = grant is not None and grant.get("generated_candidate") is not None
        if generated:
            from .generated_scope import begin_generated_save

            path = (
                Path(grant["generated_candidate"]["observation"]["project_root"])
                / "initial"
                / path.name
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            internal_checkpoint = False
            begin_generated_save(self, before, path)
        # Generated candidates do not claim full scene/fabric preservation.
        catalog = None if generated else FabricCatalogCheckpoint(self).capture(before, path.stem)
        result = self.call(
            self.operation("checkpoint", {"path": str(path)}),
            internal_checkpoint=internal_checkpoint,
            timeout=timeout,
        )
        artifact_error = None
        try:
            valid = (
                result["api_outcome"] == "success"
                and result["postcondition_state"] == "passed"
                and result["effect_state"] == "applied"
                and path.is_file()
                and path.stat().st_size > 0
            )
        except OSError as error:
            valid, artifact_error = False, type(error).__name__
        if valid:
            try:
                accepted = self._accept_native_project_path(result)
                # A checkpoint save writes the same live document to another file: that path is an
                # alias of this document, never a new one. Without the alias the next observation
                # binds a new document identity for the checkpoint path, which invalidates every
                # reference sealed before the save and made the sealed plan unresolvable at its
                # first step (measured 2026-09-24: TARGET_AMBIGUOUS_OR_UNRESOLVED after the
                # checkpoint inside the same plan job).
                self.record_document_transition("save_as", observed_path=accepted or str(path))
                from .workorder.native_garment_policy import accept_native_garment_checkpoint

                accept_native_garment_checkpoint(self, before, result)
            except Exception:
                valid = False
        checkpoint = {
            "valid": valid,
            "path": str(path),
            "result": result,
            "artifact_observation_error": artifact_error,
            "sha256": result["artifacts"][0]["sha256"] if valid and result["artifacts"] else None,
            "fabric_catalog": catalog,
            "snapshot": before,
            "instance": self.instance.to_dict(),
            "document_id": self.document_id,
            "effect_state": result["effect_state"],
            "reopen_verified": False,
        }
        if generated and valid:
            from .generated_scope import finish_generated_save

            finish_generated_save(self, checkpoint)
        return checkpoint

    def _accept_native_project_path(self, result: dict[str, Any]) -> str | None:
        """Only a correlated same-call observation can advance document path hints.

        The path MD itself reported is returned so a caller can reuse that exact spelling: the
        native getter reports forward slashes, and storing a caller-spelled variant as the expected
        path made the next call refuse with DOCUMENT_TARGET_STALE (measured 2026-09-24).
        """
        from .shared.codec import NativeCodec

        if (
            result.get("transport_state") != "responded"
            or result.get("api_outcome") != "success"
            or result.get("postcondition_state") != "passed"
        ):
            raise ValueError("PROJECT_PATH_READBACK_UNAVAILABLE")
        decoded = NativeCodec().decode(result["result"])
        observed = decoded.get("postcondition", {}) if isinstance(decoded, dict) else {}
        path = observed.get("active_path")
        from .broker.documents import is_unsaved_path, normalize_path

        if type(path) is not str or is_unsaved_path(path):
            raise ValueError("PROJECT_PATH_READBACK_UNAVAILABLE")
        current = self.read("scene_info").get("project_path")
        if (
            type(current) is not str
            or is_unsaved_path(current)
            or normalize_path(current) != normalize_path(path)
        ):
            raise ValueError("DOCUMENT_CHANGED_AFTER_PROJECT_OPERATION")
        self._active_path, self._path_observed = path, True
        return str(path)

    def execute_step(self, step: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
        from .scene import resolve_ref

        action = step["action"]
        pattern = resolve_ref(snapshot, action["pattern_ref"])
        fabric = None
        if action["kind"] == "rename":
            module, function, args = (
                "pattern_api",
                "SetPatternPieceName",
                [pattern["index"], action["name"]],
            )
        else:
            fabric = resolve_ref(snapshot, action["fabric_ref"], "fabrics")
            if action["scope"] != "current_colorway":
                raise ValueError("COLORWAY_SCOPE_ADAPTER_REQUIRED")
            module, function, args = (
                "fabric_api",
                "AssignFabricToPattern",
                [fabric["index"], pattern["index"], 1],
            )
        workflow_step = str(step.get("id") or "")
        return self.call(
            {
                "kind": "api",
                "capability_id": f"api.{module}.{function}",
                "module": module,
                "function": function,
                "workflow": None,
                "args": args,
                "kwargs": {},
            },
            observed_preconditions=("target_resolved", "colorway_scope_resolved"),
            target_preconditions=self.target_guard(pattern, snapshot, fabric),
            step_id=(f"{workflow_step}:{module}.{function}" if workflow_step else None),
        )

    def save_copy(self, path: str) -> dict[str, Any]:
        self.bridge.validate_path(path)
        # A new client session still has a provisional UUID until a native
        # observation binds the pre-save document, including an unsaved cursor.
        self.inspect()
        result = self.call(self.operation("save_project", {"path": path}))
        file = Path(path)
        postprocessing_error = None
        if result["api_outcome"] == "success":
            try:
                accepted = self._accept_native_project_path(result)
                # Save As keeps the pre-save document identity and adds an alias.
                self.record_document_transition("save_as", observed_path=accepted or path)
            except Exception as error:
                self.recovery_required = True
                postprocessing_error = {
                    "phase": "save_document_registration",
                    "reason_code": str(error),
                    "error_type": type(error).__name__,
                }
        return {
            "valid": postprocessing_error is None
            and result["api_outcome"] == "success"
            and result["postcondition_state"] == "passed"
            and result["effect_state"] == "applied"
            and file.is_file()
            and file.stat().st_size > 0,
            "path": path,
            "result": result,
            "verification_level": "presence",
            "reopen_verified": False,
            "request_id": result["request_id"],
            "postprocessing_error": postprocessing_error,
            "automatic_replay_allowed": False,
        }

    def record_document_transition(
        self, kind: str, *, observed_path: str | None = None, previous_path: str | None = None
    ) -> dict[str, Any]:
        """Persist one managed document event and let the session identity follow it.

        save_as keeps the document and only records another path for it. import/reopen/restore
        advances the generation and invalidates earlier refs, which is what makes an approval taken
        before the event unusable afterwards. A same-path manual reopen has no native getter, so it
        is reported as undetected instead of being invented here.
        """
        from .broker.documents import observe_document_transition

        if not self.document_bound:
            raise ValueError('DOCUMENT_SESSION_UNBOUND')
        registry = self._document_registry()
        transition = observe_document_transition(
            document_id=self.document_id,
            generation=self.document_generation,
            kind=kind,
            previous_path=previous_path if previous_path is not None else self._active_path,
            observed_path=observed_path,
        )
        self.document_generation = int(transition["generation"])
        if kind == 'save_as' and registry is None and observed_path is not None:
            from .broker.documents import artifact_id

            self.__dict__.setdefault('_legacy_save_aliases', {})[artifact_id(observed_path)] = (
                self.document_id,
                self.document_generation,
            )
        elif registry is None and transition['invalidates_refs']:
            self._legacy_save_aliases = {}
        if transition["invalidates_refs"]:
            self.topology_epoch += 1
            self._fabric_epochs = {}
        if registry is not None:
            if kind == "save_as" and observed_path is not None:
                registry.add_alias(self.document_id, observed_path)
            registry.mark_transition(
                self.document_id, kind=kind, generation=self.document_generation
            )
        if observed_path is not None:
            self._active_path, self._path_observed = observed_path, True
            if kind != "save_as":
                self.original_path = observed_path
        transition["document_id"] = self.document_id
        transition["topology_epoch"] = self.topology_epoch
        return transition

    def authorize_restore(self, record: dict[str, Any]) -> None:
        """Restore authority is the broker's own-checkpoint grant, never a boolean (M03 D-M03.4)."""
        grant = getattr(self.bridge, "restore_grant", None)
        if not isinstance(grant, Mapping):
            raise ValueError("LOCAL_RESTORE_POLICY_REQUIRED")
        from .broker.restore_grant import verify_restore_grant

        if not self.document_bound:
            # The broker-issued document identity only exists after an observation. Verifying the
            # grant against the placeholder an unobserved session starts with refused every
            # rollback that began in a fresh session (measured 2026-09-24:
            # RESTORE_GRANT_DOCUMENT_MISMATCH on the owned checkpoint of an applied plan).
            self.inspect()
        checkpoint = record["checkpoint"]
        verified = verify_restore_grant(
            grant,
            secret=self.bridge.secret,
            instance_key=self.instance.key,
            document_id=self.document_id,
            document_generation=int(self.document_generation),
            checkpoint=checkpoint,
            fixture_ref=checkpoint.get("fixture_ref"),
        )
        self._restore_authorized = str(verified["grant_id"])
        self.authorize(record["approval_scope"])
        if (
            checkpoint["instance"] != self.instance.to_dict()
            or checkpoint["document_id"] != self.document_id
        ):
            raise ValueError("CHECKPOINT_OWNER_MISMATCH")

    def restore(self, checkpoint: dict[str, Any]) -> dict[str, Any]:
        with self.writer():
            try:
                return self._restore_owned(checkpoint)
            finally:
                # One grant authorizes one restore: a second attempt needs a new grant.
                self._restore_authorized = None

    def _restore_owned(self, checkpoint: dict[str, Any]) -> dict[str, Any]:
        from .adapters.project import compile_open_project
        from .atomic import sha256_file
        from .fabric_checkpoint import FabricCatalogCheckpoint

        path = Path(checkpoint["path"])
        if (
            path.resolve().parent != self.bridge.root / "checkpoints"
            or not checkpoint.get("sha256")
            or sha256_file(path) != checkpoint["sha256"]
        ):
            raise ValueError("CHECKPOINT_INVALID")
        catalog = checkpoint.get('fabric_catalog')
        adapter = FabricCatalogCheckpoint(self)
        if catalog is not None:
            adapter.validate(catalog)  # Fail before importing if any asset is missing/changed.
        result = self.call(
            compile_open_project(str(path)),
            internal_restore=True,
            observed_preconditions=(
                "project_load_semantics_explicit",
                "checkpoint_valid",
                "import_zprj_codec_registered",
            ),
        )
        restored = {
            "valid": result["api_outcome"] == "success"
            and result["postcondition_state"] == "passed",
            "result": result,
        }
        try:
            if result["api_outcome"] == "success":
                self._accept_native_project_path(result)
                # A managed restore reloads the document from the checkpoint: a generation event
                # that invalidates approvals taken against the pre-restore generation.
                self.record_document_transition("reopen_confirmed", observed_path=str(path))
            if restored['valid'] and catalog is not None:
                restored['fabric_catalog'] = adapter.restore_missing(catalog)
        except Exception as error:
            restored.update(valid=False, recovery_required=True, catalog_error=str(error))
        return restored


class V3Facade:
    """Preserve v2 tool arguments while using the common v3 execution route."""

    def __init__(self, session: NativeSession):
        self.session = session

    def submit(self, operation, risk, *, timeout=120, **options):
        from .results import OperationResult
        from .shared.protocol import positive_seconds

        deadline = time.monotonic() + positive_seconds(timeout)
        value = operation.model_dump(mode="json")
        if value["kind"] == "probe":
            value["kind"] = "workflow"
        try:
            binding = self.session.binding(value)
        except ValueError as error:
            if str(error) != "CONTRACT_UNRESOLVED":
                raise
            return {
                "status": "precondition_failed",
                "capability_id": value["capability_id"],
                "changed": False,
                "effect_state": "none",
                "transport_state": "not_submitted",
                "api_outcome": "not_called",
                "native_started": False,
                "reason_code": "CONTRACT_UNRESOLVED",
                "error": str(error),
            }
        from .shared.call_binding import normalize_call

        try:
            value = normalize_call(value, binding)
        except (ValueError, TypeError) as error:
            return {
                "status": "precondition_failed",
                "capability_id": value["capability_id"],
                "changed": False,
                "effect_state": "none",
                "transport_state": "not_submitted",
                "api_outcome": "not_called",
                "native_started": False,
                "reason_code": "CALL_BINDING_INVALID",
                "error": str(error),
            }
        effects = set(binding["effects"])
        if effects & {"destructive", "external"}:
            return {
                "status": "input_required",
                "changed": False,
                "effect_state": "none",
                "transport_state": "not_submitted",
                "api_outcome": "not_called",
                "reason_code": "DEDICATED_APPROVAL_ROUTE_REQUIRED",
            }
        if effects - {"scene_read"} and not self.session.bridge.allow_local_edits:
            return {
                "status": "input_required",
                "changed": False,
                "effect_state": "none",
                "transport_state": "not_submitted",
                "api_outcome": "not_called",
                "reason_code": "LOCAL_EDIT_POLICY_REQUIRED",
            }
        seam_layout = self.session.SEWING_CAPABILITY_LAYOUT.get(value['capability_id'])
        guarded_recipe_operation = (
            value['capability_id'] == 'api.pattern_api.CreateInternalShapeWithPoints'
            or seam_layout is not None
        )
        checkpoint_guarded_operation = (
            value['kind'] == 'api'
            and value['module'] == 'utility_api'
            and value['function']
            in {
                'SetStartAnimationFrame',
                'SetEndAnimationFrame',
                'SetCurrentAnimationFrame',
                'MoveAnimationFrame',
                'SetSimulationQuality',
            }
        )
        if seam_layout is not None:
            # Use only the installed capability's existing layout. Reject a known
            # same-pattern request before saving a checkpoint or entering MD.
            arity, positions, _, _ = seam_layout
            args = value['args']
            if len(args) != arity:
                raise ValueError('RECIPE_SEWING_ARGUMENTS_INVALID')
            if any(type(args[position]) is not int or args[position] < 0 for position in positions):
                raise ValueError('RECIPE_SEWING_TARGET_INVALID')
            if args[positions[0]] == args[positions[1]]:
                return {
                    'status': 'precondition_failed',
                    'capability_id': value['capability_id'],
                    'changed': False,
                    'effect_state': 'none',
                    'transport_state': 'not_submitted',
                    'api_outcome': 'not_called',
                    'reason_code': 'RECIPE_SELF_SEWING_TARGET',
                }
        checkpoint = None
        target_guard = None
        observed_preconditions = ()
        postprocessing_error = None
        with self.session.writer():
            if effects == {'scene_read'} and binding.get('preconditions') == ['scene_observed']:
                self.session.inspect()
                observed_preconditions = ('scene_observed',)
            saving_project = value['capability_id'] in {
                'api.export_api.ExportZPrjW',
                'workflow.save_project',
            }
            if saving_project:
                path = value['args'][0] if value['kind'] == 'api' else value['kwargs']['path']
                try:
                    output = self.session.bridge.validate_path(path)
                except ValueError as error:
                    return {
                        'status': 'precondition_failed',
                        'capability_id': value['capability_id'],
                        'changed': False,
                        'effect_state': 'none',
                        'transport_state': 'not_submitted',
                        'api_outcome': 'not_called',
                        'reason_code': str(error),
                        'requested_operation_state': 'not_submitted',
                    }
                if output.get('host_state') != 'observed' or output.get('exists'):
                    raise ValueError('FRESH_OUTPUT_NOT_OBSERVED')
                # Bind the actual pre-save document before native entry. A raw
                # scene_info read in call() guards the path but does not replace
                # NativeSession's provisional UUID with a registry identity.
                self.session.inspect()
                observed_preconditions = ('fresh_output_approved',)
            importing_avatar = value['capability_id'] == 'api.import_api.ImportAvatar'
            creates_owned_data = value['capability_id'] in {
                'api.pattern_api.CreatePatternWithPoints',
                'api.fabric_api.AddFabric',
            }
            if importing_avatar:
                from .fabric_checkpoint import returned

                count = returned(
                    self.session.call(
                        {
                            'kind': 'api',
                            'capability_id': 'api.export_api.GetAvatarCount',
                            'module': 'export_api',
                            'function': 'GetAvatarCount',
                            'workflow': None,
                            'args': [],
                            'kwargs': {},
                        },
                        timeout=deadline - time.monotonic(),
                    )
                )
                if type(count) is not int or count != 0:
                    raise ValueError('AVATAR_IMPORT_REQUIRES_EMPTY_AVATAR_SCENE')
                observed_preconditions = ('checkpoint_valid', 'empty_avatar_scene_observed')
            if value['capability_id'] == 'workflow.qt_retopology':
                from .qt_native_operations import retopology_indices

                snapshot = self.session.inspect().value
                indices = retopology_indices(value['kwargs'])
                resolved = {
                    row['index']: row
                    for row in snapshot['patterns']
                    if row['resolution'] == 'resolved'
                }
                if any(index not in resolved for index in indices):
                    raise ValueError('TARGET_UNRESOLVED')
                capsules = [
                    self.session.target_guard(resolved[index], snapshot)['pattern']
                    for index in indices
                ]
                target_guard = (
                    {'patterns': capsules}
                    if 'pattern_indices' in value['kwargs']
                    else {'pattern': capsules[0]}
                )
                observed_preconditions = ('target_resolved',)
            if value["capability_id"] in {
                "api.pattern_api.SetPatternPieceName",
                "api.fabric_api.AssignFabricToPattern",
                "api.pattern_api.SetArrangement",
            }:
                snapshot = self.session.inspect().value
                assigning = value["function"] == "AssignFabricToPattern"
                position = 1 if assigning else 0
                index = (
                    value["args"][position]
                    if len(value["args"]) > position
                    else value["kwargs"].get("_patternIndex")
                )
                patterns = [
                    row
                    for row in snapshot["patterns"]
                    if type(index) is int
                    and row["index"] == index
                    and row["resolution"] == "resolved"
                ]
                if len(patterns) != 1:
                    raise ValueError("TARGET_UNRESOLVED")
                fabric = None
                if assigning:
                    fi = value["args"][0] if value["args"] else value["kwargs"].get("_fabricIndex")
                    scope = (
                        value["args"][2]
                        if len(value["args"]) > 2
                        else value["kwargs"].get("_assignOption")
                    )
                    fabrics = [
                        row
                        for row in snapshot["fabrics"]
                        if type(fi) is int
                        and row["index"] == fi
                        and row["resolution"] == "resolved"
                    ]
                    if len(fabrics) != 1 or type(scope) is not int or scope != 1:
                        raise ValueError("FABRIC_SCOPE_UNRESOLVED")
                    fabric = fabrics[0]
                target_guard = self.session.target_guard(patterns[0], snapshot, fabric)
                observed_preconditions = ("target_resolved", "colorway_scope_resolved")
                if value['function'] == 'SetArrangement':
                    from .arrangement_profile import arrangement_guard

                    target_guard = arrangement_guard(
                        self.session, patterns[0], snapshot, value['args'][1]
                    )
                    observed_preconditions = ('target_resolved', 'arrangement_point_observed')
            if effects & {"scene_write", "destructive"} and (
                importing_avatar
                or creates_owned_data
                or guarded_recipe_operation
                or checkpoint_guarded_operation
                or self.session.bridge.transactions.owner(self.session.instance) is None
            ):
                checkpoint = self.session.checkpoint({}, timeout=deadline - time.monotonic())
                if not checkpoint["valid"]:
                    failed = OperationResult(**checkpoint["result"]).to_v2()
                    return {
                        **failed,
                        "status": "unknown_outcome" if failed["changed"] is None else "error",
                        "reason_code": "CHECKPOINT_INVALID",
                        "requested_operation_state": "not_submitted",
                        "requested_capability_id": value["capability_id"],
                        "checkpoint": checkpoint,
                    }
                if creates_owned_data or checkpoint_guarded_operation:
                    observed_preconditions += ('checkpoint_valid', 'owned_fixture_checkpoint')
            if guarded_recipe_operation:
                # The existing recipe route authenticates this checkpoint and
                # derives fresh target/input geometry or both seam endpoint guards.
                result = self.session.call_recipe_operation(
                    value,
                    checkpoint=checkpoint,
                    timeout=deadline - time.monotonic(),
                )
            else:
                result = self.session.call(
                    value,
                    timeout=deadline - time.monotonic(),
                    target_preconditions=target_guard,
                    observed_preconditions=observed_preconditions,
                )
            if (
                (saving_project or effects & {"scene_write", "destructive"})
                and result["api_outcome"] == "success"
                and result["postcondition_state"] == "passed"
            ):
                try:
                    if saving_project:
                        accepted = self.session._accept_native_project_path(result)
                        self.session.record_document_transition('save_as', observed_path=accepted)
                    self.session.bridge.transactions.advance(self.session)
                except Exception as error:
                    # The native result is already durable. Keep its request id
                    # and axes so public recovery can find it; do not replay or
                    # let Engine turn bookkeeping failure into a synthetic id.
                    self.session.recovery_required = True
                    postprocessing_error = {
                        'phase': 'save_document_registration'
                        if saving_project
                        else 'transaction_advance',
                        'reason_code': str(error),
                        'error_type': type(error).__name__,
                    }
        mapped = OperationResult(**result).to_v2()
        if mapped["status"] == "unknown":
            mapped["status"] = "unknown_outcome"
        mapped.update(
            request_id=result["request_id"],
            capability_id=value["capability_id"],
            route="python_api" if value["kind"] == "api" else "workflow",
            effect_state=result["effect_state"],
            artifacts=result["artifacts"],
        )
        from .shared.codec import CodecError, NativeCodec

        try:
            decoded = NativeCodec().decode(result["result"])
            if (
                result["postcondition_state"] != "not_applicable"
                and isinstance(decoded, dict)
                and set(decoded) == {"native_return", "postcondition"}
            ):
                mapped["postcondition_observation"] = decoded["postcondition"]
                decoded = decoded["native_return"]
            if value["kind"] == "workflow" and value["workflow"] in {"checkpoint", "save_project"}:
                decoded = {
                    "path": decoded,
                    "validation": "artifact_presence",
                    "reopen_verified": False,
                }
            mapped["result"] = decoded
            mapped["result_encoding"] = "json_value"
        except CodecError:
            # Preserve typed/opaque diagnostics; never reconstruct SDK objects in
            # the external server or turn their repr into an executable handle.
            mapped["result_encoding"] = "native_codec"
        mapped["ownership_recovery_required"] = self.session.recovery_required
        if checkpoint is not None:
            mapped["checkpoint"] = checkpoint
            if mapped["status"] != "ok":
                unknown = result["effect_state"] == "unknown"
                mapped.update(
                    changed=None if unknown else True,
                    effect_state="unknown" if unknown else "partial",
                    effect_scope="checkpoint_applied_requested_operation_did_not_complete",
                )
        if postprocessing_error is not None:
            mapped.update(
                status='error',
                ok=False,
                workflow_state='recovery_required',
                reason_code='DOCUMENT_POSTPROCESSING_FAILED',
                error=postprocessing_error['reason_code'],
                postprocessing_error=postprocessing_error,
                document_scope_state='unresolved',
                automatic_replay_allowed=False,
                ownership_recovery_required=True,
                **{
                    key: result[key]
                    for key in (
                        'request_id',
                        'transport_state',
                        'api_outcome',
                        'postcondition_state',
                        'effect_state',
                        'native_started',
                    )
                },
            )
        return mapped

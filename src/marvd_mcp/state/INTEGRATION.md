# WP06 / WP07 bounded integration contract

Implementation is opt-in, stdlib-only, and does not modify v2 IPC, callbacks,
security, engine, server, models, or plugin code. Tests in
`tests/test_v3_state.py` are authored, **not run**. No Windows/MD verification,
installation, migration, cutover, commit, or native execution was performed.

## Host/bootstrap and layout

Use the authenticated bootstrap's actual four-field instance verbatim, including
the stable plugin-session nonce. Never select a current PID again after approval.
The nonce must stay stable for the entire actual plugin session; do not generate
one per dispatch. The config/bundle checks and fresh process observation belong
to the host/bootstrap adapter. The transport does not trust/discover them itself.

```python
from pathlib import Path
import time
from marvd_mcp.shared.protocol import InstanceIdentity
from marvd_mcp.state import StateDatabase, InstanceCoordinator, PreparedActionStore
from marvd_mcp.ipc_v3 import QueuePaths, DispatcherClientV3, DispatcherPortV3

instance = InstanceIdentity.from_mapping(bootstrap_receipt["instance"])
paths = QueuePaths(Path(bootstrap_receipt["queue_root"]), instance)
# Integration convention: same explicit DB path in both server and wrapper.
database = StateDatabase(Path(config["state_root"]) / "state-v3.sqlite3",
                         clock=time.time, busy_timeout=0.0)
coordinator = InstanceCoordinator(database)
actions = PreparedActionStore(database)
```

Layout is `<queue_root>/<instance.key>/{inbox,processing,responses,markers,quarantine}`.
`instance.key` is `shared.codec.digest(instance.to_dict())`. It is NOT a PID or
session-only directory. The bootstrap root is currently `<state_root>/queue`.
Request and response filenames are `<canonical-uuid>.json`; markers are
`<uuid>.claimed.json` and `<uuid>.native_started.json`. UUIDs must be nonzero,
lowercase and hyphenated. Dates require an explicit timezone and at most six
fractional digits. Identity values are exact, not timestamp-normalized aliases.

Bundle the package's `ipc_v3.py`, `state/*.py`, `shared/{codec,protocol}.py` with
their package layout/imports. A bundle containing only `shared/` cannot import
`DispatcherPortV3`. Only installer-provisioned v3 keys/paths may be supplied;
none of these classes create a key or fall back to v2.

## Server prepare, approve and submit

`PreparedActionStore.prepare_action` is keyword-only:

```python
action = actions.prepare_action(
    instance=instance, document_id=document_id, session_id=session_id,
    transaction_id=transaction_id, operation=operation,
    outputs=output_intents, destination=external_destination,
    plan_sha256=plan_hash, config_sha256=bootstrap_receipt["config_sha256"],
    contract_sha256=resolved_contract_hash, ttl=300.0,
    secret_handles=[{"handle": "secret://credential/ref", "expires_at": expiry}],
)
```

`operation` exactly matches request_v3: kind, capability_id, module, function,
workflow, args, kwargs. API names are simple identifiers, not import paths.
This is structural validation; a reviewed contract/policy still controls every
call. Destination/outputs/secret-handle scope are immutable server-side data and
must be consulted by policy/host adapters via `actions.get(prepared_action_id)`.
No opaque secret value is inserted into the wire request or DB.

Preparation fixes `.id`, `.request_id`, `.callback_id`, `.job_id`, `.monitor_id`,
`.action_hash` and `.expires_at`. `.payload` returns a fresh decoded copy.
Reusing `action_id=` with changed semantic contents raises; identical contents
return the existing action without renewing expiry or changing IDs. `get(id)`
and `get_by_approval(approval_id)` are lookups only. New actions are not globally
deduplicated; IDs denote one deliberate submission, not all equivalent intent.

After actual trusted client approval or an applicable preauthorized local policy:

```python
action = actions.authorize_action(
    action.id, action_hash=action.action_hash, instance=instance,
    document_id=document_id, approval_id=approval_uuid,
    approval_basis="client_approval",  # or local_policy
)
owner = coordinator.claim_instance(instance, session_id, lease_seconds=30.0)
# Reinspect document/targets/preconditions after claiming the writer, before checkpoint/native.
# Renew a still-active writer when necessary; expired leases never self-resurrect.
claimed = actions.claim_action(
    action.id, action_hash=action.action_hash, approval_id=approval_uuid,
    instance=instance, document_id=document_id,
)
if claimed:
    request = action.request(deadline_at=wall_deadline_iso, secret=existing_v3_secret)
    client = DispatcherClientV3(
        paths, coordinator, secret=existing_v3_secret,
        trigger=deliver_request_id_with_budget,
        clock=time.time, monotonic=time.monotonic, sleep=time.sleep,
    )
    result = client.submit_v3(request, owner, timeout=timeout_seconds)
else:
    observation = actions.resume_observation(action.id)  # never send HTTP/native again
```

`authorize_action` is a trusted in-process policy adapter API, not a public tool
that treats a caller-provided token as consent. `.request(...)` cannot extend the
prepared expiry. The request deadline should cover no more than the chosen
submission budget. Instance/document/operation/hash/ID changes fail at journaling.
Each PreparedAction permits exactly one request in this bounded implementation;
multi-step plans need distinct prepared step actions and approvals scoped by the
integrator. `transaction_id` is correlation, not checkpoint/rollback execution.

`trigger(request_id: str, remaining_seconds: float)` delivers input only. It runs
on a daemon delivery thread, and must NEVER execute native APIs there. A stalled
thread is not killed and may outlive the caller; ownership stays held. Delegate
desktop input serialization and killable UI-worker mechanics to the host layer.
Monotonic checks cover setup/DB/trigger/wait; SQLite lock waits are fail-fast.
OS filesystem/fsync calls themselves are synchronous and cannot be preempted by
this Python budget. Use local NTFS/POSIX storage, not a remote filesystem.

## Wrapper claim, native markers, receipts

```python
port = DispatcherPortV3(
    paths, coordinator, secret=existing_v3_secret, clock=time.time,
    config_sha256=actual_config_hash, contract_sha256=installed_binding_contract_hash,
)
request = port.claim_request(request_id)
if request is not None:
    # Check current document, policy, resolved targets, installed native binding/effects.
    # Retrieve the prepared callback/job IDs from actions.get(request['prepared_action_id']).
    # Rejections here use native_started=False, api_outcome=not_called, effects=none.
    port.mark_native_started(request_id)
    # Invoke once on MD's UI thread, evaluate the bound return rule/readback.
    port.write_result(request_id, operation_result)
```

`claim_request -> dict | None` only accepts this instance's authenticated request
already registered in the shared DB with state `dispatching`. A missing/ineligible
claim returns None; malformed/expired/mismatched claims raise and quarantine.
Do not scan/replay `processing/` or process arbitrary JSON discovered elsewhere.
Duplicate claims/starts do not return executable work. If marker writing fails,
abort the native call. The started journal intentionally remains conservative.

`write_result` returns a signed envelope, writes it before updating SQLite, and
allows only byte-identical repeated terminal receipts. A native call that raised
still needs an evaluated failure/unknown receipt; never retry it automatically.
Receipt write failure also never authorizes another native invocation.

The package's operation_result_v3 schema is the exact `operation_result` body of
the signed transport receipt. The outer fields are protocol_version, request_id,
session_id, instance, document_id, transaction_id, prepared_action_id, plan_sha256,
config_sha256, contract_sha256, capability_id, request_sha256, operation_result,
signature. `request_sha256` hashes the complete signed request. Markers use the
same correlation fields plus `stage`, `at`, `signature`. Shared pure helpers:

```python
validate_request(value, secret=None, *, instance=None, now=None) -> dict
make_marker(request, stage, at_epoch_seconds, secret) -> dict
validate_marker(value, request, secret) -> dict
make_receipt(request, operation_result, secret) -> dict
validate_receipt(value, request, secret) -> dict
```

These pure helpers do not claim ownership. The host binding map must supply the
expected contract hash from trusted installation state before claim, not copy it
from the incoming request as an approval. Keep probe-only as the installation
default. This transport uses the same prepare/owner/journal path for probes;
it provides no unjournaled probe bypass.

## Completion, observation and recovery

`finish_action(id, state='submitted'|'unknown'|'rejected', result=dict)` records
the submission outcome once. `submitted` is not HTTP success. The adapter must
map actual request results and callback return contracts honestly. The transport
does not automatically mark the PreparedAction or workflow completed.

`record_observation(id, callback_id=..., job_id=..., monitor_id=..., result=dict)`
accepts only the fixed tuple and only the first terminal observation. Do not call
it for progress samples. `cancel_observation(id)` only stops intended monitoring;
late terminal facts remain recordable and cannot be rewritten by a stale callback.
`resume_observation(id)` returns monitor identity and stored results without any
network/native callback, and reports `replay_allowed=False`.

`resolve_secret_handle(handle, expires_at=..., resolver=..., clock=...)` calls an
injected OS-protected store; it does not implement Windows Credential Manager.
Resolve only inside the reviewed execution adapter, dispose of bytes there, and
never log them. Preparation rejects recognizable credentials and all URL query/
userinfo; results recursively redact them before storage/signing. Arbitrary
unlabelled text cannot be guaranteed secret-free by a heuristic sanitizer.

`coordinator.inventory()` and `recovery_inventory(coordinator, paths, secret=...)`
are read-only observations. `client.reconcile_request(id)` may validate/store a
late receipt and quarantine invalid evidence, but never publishes/triggers native.
Started/no receipt, publication gaps, and unknown effects stay unknown. A final
unknown receipt is immutable; automatic readback-based clearance is not supplied.

`release_instance(instance, owner_token, recovery_acknowledgement=None)` refuses
any ready/dispatching/claimed/started/unknown request. A reconciled known terminal
receipt does not automatically clear an already quarantined or expired writer:
provide a fresh trusted recovery approval UUID explicitly, then release and claim
anew. The approval UUID alone is not proof of consent; the caller's policy adapter
must verify it. There is no owner-steal or tokenless force-clear API. Dead process
and outstanding file/external effects require operator reconciliation outside
this bounded implementation. `cancel_ready(id, owner)` is the only certain
cancellation; published work is never treated as definitely unexecuted.

`legacy_inventory(json_paths=[...], callback_db=...)` only reads existing JSON and
callback SQLite, records source SHA-256 plus stability observations, and lists
legacy IDs/states as legacy_recovery_required. It never copies payload credentials
or changes old DB/JSON. SQLite uses mode=ro/query_only and observes live WAL rather
than ignoring it; SQLite's read-side WAL/SHM coordination may still occur. Source
hashes are NOT backup hashes. Automatic migration is intentionally not implemented:
freeze legacy writers, create/hash an actual consistent backup, review intermediate
states, then implement an explicitly authorized migration separately.

SQLite and file publication are separate durability domains. FULL SQLite commits,
fsynced envelope bytes and atomic no-clobber hardlinks narrow but do not eliminate
crash/power-loss windows; Windows directory-entry durability is not proven. No
remote exactly-once, OS sandbox, callback object lifetime, checkpoint restoration,
live thread affinity, or external cancellation claim is made here.

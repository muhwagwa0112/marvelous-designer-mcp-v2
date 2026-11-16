"""Native-entry quarantine for an explicitly disposed generated process.

The runtime database is shared with the loaded v3 kernel. A fence is an
append-only admission refusal, never settlement of the old request or release
of its writer. Legacy databases without this table retain their old behavior;
generated disposition must separately verify that the loaded bundle contains
this entry check before installing a fence or terminating a worker.
"""
from .codec import digest
from .protocol import InstanceIdentity

RUNTIME_CONTRACT = "generated_worker_runtime_fence_v1"
TABLE = "generated_runtime_fences"
_COLUMNS = {"physical_key", "action_id", "worker_id", "instance_json", "record_json"}


def physical_key(instance):
    value = instance.to_dict() if type(instance) is InstanceIdentity else instance
    value = InstanceIdentity.from_mapping(value).to_dict()
    # A new plugin nonce cannot make the same still-running process admissible.
    return digest({key: value[key] for key in
                   ("pid", "process_created_at", "executable_identity")})


def require_runtime_not_fenced(db, instance):
    """Read inside the caller's admission transaction; never create a table."""
    key = physical_key(instance)
    table = db.execute("SELECT type FROM sqlite_master WHERE name=?", (TABLE,)).fetchone()
    if table is None:
        return
    if table[0] != "table":
        raise ValueError("GENERATED_RUNTIME_FENCE_SCHEMA_INVALID")
    columns = {row[1] for row in db.execute("PRAGMA table_info(generated_runtime_fences)")}
    if not _COLUMNS <= columns:
        raise ValueError("GENERATED_RUNTIME_FENCE_SCHEMA_INVALID")
    if db.execute("SELECT 1 FROM generated_runtime_fences WHERE physical_key=?", (key,)).fetchone():
        raise ValueError("GENERATED_WORKER_FENCED")

"""Observed document-local references; these are not native persistent UUIDs."""
from .snapshots import ObservedSnapshot, collect_snapshot, resolve_ref, invalidate_topology

__all__ = ["ObservedSnapshot", "collect_snapshot", "resolve_ref", "invalidate_topology"]

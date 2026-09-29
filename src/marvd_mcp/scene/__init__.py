"""Observed document-local references; these are not native persistent UUIDs."""

from .snapshots import ObservedSnapshot, collect_snapshot, invalidate_topology, resolve_ref

__all__ = ["ObservedSnapshot", "collect_snapshot", "resolve_ref", "invalidate_topology"]

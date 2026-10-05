"""Scope checks for MD's contextual topology conversion actions."""

PER_PATTERN_ACTION = 'actionTopologyReplacePattern'
WHOLE_DOCUMENT_ACTION = 'actionTopologyReplacePatternAll'
CONTEXT_TARGET_REQUIRED = 'RETOPOLOGY_CONTEXT_TARGET_UNOBSERVED'


def require_conversion_scope(binding, indices, pattern_count):
    """Refuse an unbound per-pattern conversion before generating topology.

    SelectPatternViaIndex selects a garment pattern, but Convert (Replace)
    consumes the topology point's context-menu target. An enabled QAction is
    not a reader for that target. The native API currently exposes no such
    reader/setter. Never reuse a target left behind by an earlier mouse click.
    Explicit document-wide requests have no per-pattern context dependency.
    """
    if 'finalize_action' not in binding:
        return
    if binding['finalize_action'] != PER_PATTERN_ACTION:
        raise ValueError('QT_RETOPOLOGY_FINALIZE_BINDING_INVALID')
    complete = len(indices) == pattern_count and set(indices) == set(range(pattern_count))
    key = (
        'single_pattern_document_finalize_action'
        if pattern_count == 1
        else 'whole_document_finalize_action'
    )
    if complete and binding.get(key) == WHOLE_DOCUMENT_ACTION:
        return
    raise ValueError(CONTEXT_TARGET_REQUIRED)

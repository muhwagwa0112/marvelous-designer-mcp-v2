"""Pure, conservative duplicate-material removal; not an MTL verifier."""
from __future__ import annotations

import hashlib
import io

from ..presets.export_profiles import ExportError
from .formats import _tokens
from .paths import InspectionLimits


_LIMITS = InspectionLimits()


def normalize_identical_mtl(
    data: bytes, *, max_bytes: int = _LIMITS.max_text_bytes,
) -> tuple[bytes, dict]:
    """Remove later definitions only when their ordered directive tokens match.

    Names follow inspect_mtl's case-sensitive joined-token rule. Body tokens
    are compared literally, including command case, order and repetitions;
    numbers, texture paths and unsupported directives are never interpreted.
    Retained lines keep their original bytes, BOM and line endings. Standalone
    comments and blank lines survive even inside removed definitions (inline
    comments on removed directives are removed with those directives).

    UTF-8 decoding is strict, with the same optional BOM as inspect_mtl.
    InspectionLimits supplies fixed record and per-line byte bounds. All
    conflicts raise before any result is returned; this function performs no IO.
    Callers must still run the original strict verifier on the result.
    """
    if type(max_bytes) is not int or max_bytes <= 0:
        raise ExportError("MTL_NORMALIZATION_LIMIT_INVALID")
    if not isinstance(data, bytes):
        raise ExportError("MTL_NORMALIZATION_BYTES_REQUIRED")
    if len(data) > max_bytes:
        raise ExportError("ARTIFACT_TEXT_LIMIT")
    try:
        text = data.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError as exc:
        raise ExportError("ARTIFACT_UTF8_INVALID") from exc

    definitions: dict[str, tuple[tuple[str, ...], ...]] = {}
    output: list[str] = []
    block: list[tuple[str, bool]] = []
    directives: list[tuple[str, ...]] = []
    current: str | None = None
    removed_names: list[str] = []
    removed_count = 0

    def finish_block() -> None:
        nonlocal removed_count
        if current is None:
            return
        signature = tuple(directives)
        if current in definitions:
            if definitions[current] != signature:
                raise ExportError("MTL_CONFLICTING_MATERIAL", current)
            removed_count += 1
            if current not in removed_names:
                removed_names.append(current)
            output.extend(line for line, has_tokens in block if not has_tokens)
        else:
            definitions[current] = signature
            output.extend(line for line, _ in block)

    # newline="" recognizes CR/LF/CRLF like text_lines, without translating
    # them or treating other Unicode whitespace as a record separator.
    with io.StringIO(text, newline="") as stream:
        for index in range(_LIMITS.max_records + 1):
            line = stream.readline(_LIMITS.max_line_bytes + 1)
            if not line:
                break
            if (index == _LIMITS.max_records or
                    len(line.encode("utf-8")) > _LIMITS.max_line_bytes):
                raise ExportError("ARTIFACT_RECORD_LIMIT")
            parts = _tokens(line)
            if parts and parts[0].lower() == "newmtl":
                name = " ".join(parts[1:])
                if not name:
                    raise ExportError("MTL_DUPLICATE_OR_EMPTY_MATERIAL")
                finish_block()
                current = name
                block = [(line, True)]
                directives = []
            elif current is None:
                # Leave even invalid preamble directives for strict inspection.
                output.append(line)
            else:
                block.append((line, bool(parts)))
                if parts:
                    directives.append(tuple(parts))
    finish_block()

    normalized = data
    if removed_count:
        bom = b"\xef\xbb\xbf" if data.startswith(b"\xef\xbb\xbf") else b""
        normalized = bom + "".join(output).encode("utf-8")
    return normalized, {
        "original_sha256": hashlib.sha256(data).hexdigest(),
        "normalized_sha256": hashlib.sha256(normalized).hexdigest(),
        "removed_duplicate_names": removed_names,
        "removed_duplicate_count": removed_count,
        "changed": normalized != data,
        "semantic_scope": "same_name_exact_ordered_directive_tokens_only_not_mtl_validation",
    }

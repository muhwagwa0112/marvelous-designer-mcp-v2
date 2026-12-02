from __future__ import annotations

import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any

# A foreign Windows path is never resolved as a host file on a non-Windows host (04.4 / D13).
WINDOWS_PATH_TEXT = re.compile(r"^[A-Za-z]:[\\/]|^\\\\|^//")


@dataclass(frozen=True)
class PathArgumentSpec:
    name: str
    position: int | None
    direction: str
    kind: str = "file"
    extensions: tuple[str, ...] = ()
    required: bool = True


def lexical_path(value: str) -> PureWindowsPath:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("PATH_INVALID")
    path = PureWindowsPath(value)
    if not path.is_absolute() or len(path.drive) != 2 or not path.drive[0].isalpha():
        raise ValueError("PATH_ABSOLUTE_DRIVE_REQUIRED")
    reserved = {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
    if ".." in re.split(r"[\\/]", value):
        raise ValueError("PATH_TRAVERSAL")
    for part in path.parts[1:]:
        if (
            part.endswith((" ", "."))
            or part.split(".")[0].upper() in reserved
            or any(c in '<>:"|?*' or ord(c) < 32 for c in part)
        ):
            raise ValueError("PATH_INVALID_COMPONENT")
    return path


def path_text(value: Any) -> str | None:
    """The path text of an fspath-like value, or None when it cannot be one."""
    try:
        text = os.fspath(value)
    except TypeError:
        return None
    if isinstance(text, bytes) or not text or "\x00" in text:
        return None
    return text


def windows_path_syntax(value: Any) -> bool:
    """True for Windows path syntax (drive, UNC or forward-slash UNC) text."""
    text = path_text(value)
    return text is not None and bool(WINDOWS_PATH_TEXT.match(text))


def host_facts_observable(value: Any) -> bool:
    """Whether existence/permission/reparse facts of this path can be observed on this host.

    A Windows-syntax path inspected from a non-Windows host is syntax only: the caller must keep
    those facts as not_observed instead of reading them as host state (04.4).
    """
    return os.name == "nt" or not windows_path_syntax(value)


def _windows_components(text: str) -> tuple[str, tuple[str, ...]] | None:
    path = PureWindowsPath(text)
    if not path.parts:
        return None
    # Windows compares case-insensitively; casefolding keeps containment fail-closed there.
    return "windows", tuple(part.casefold() for part in path.parts)


def canonical_components(value: Any) -> tuple[str, tuple[str, ...]] | None:
    """(flavour, canonical path components) for containment, or None when unusable.

    On Windows the candidate is resolved and normcased; on another host a Windows path is kept
    lexical (syntax only) and a host path is resolved. Comparison is by component, never by a
    string prefix.
    """
    text = path_text(value)
    if text is None:
        return None
    if os.name == "nt":
        try:
            resolved = Path(text).resolve(strict=False)
        except (OSError, ValueError):
            return _windows_components(text)
        return "windows", tuple(os.path.normcase(part) for part in resolved.parts)
    if WINDOWS_PATH_TEXT.match(text):
        return _windows_components(text)
    try:
        resolved = Path(text).resolve(strict=False)
    except (OSError, ValueError):
        return None
    return "posix", tuple(resolved.parts)


def containment_state(candidate: Any, root: Any) -> str:
    """ "inside" | "outside" | "unresolved": component containment, never a string prefix.

    "unresolved" covers a value that is not a usable path and a candidate/root pair in different
    path flavours (for example a Windows candidate against a POSIX root). Callers that gate an
    effect treat every state other than "inside" as a refusal.
    """
    left = canonical_components(candidate)
    right = canonical_components(root)
    if left is None or right is None or left[0] != right[0]:
        return "unresolved"
    if len(left[1]) < len(right[1]):
        return "outside"
    return "inside" if left[1][: len(right[1])] == right[1] else "outside"


def is_within(candidate: Any, root: Any) -> bool:
    """True only when the canonical candidate is the root or one of its descendants."""
    return containment_state(candidate, root) == "inside"


def is_within_any(candidate: Any, roots: Iterable[Any]) -> bool:
    return any(is_within(candidate, root) for root in roots)


def _within(path, root) -> bool:
    return is_within(path, root)


def validate_output_path(
    value: str,
    *,
    output_roots: tuple[Path, ...],
    reserved_roots: tuple[Path, ...],
    overwrite: bool = False,
    host_check: bool = True,
) -> dict[str, Any]:
    lexical = lexical_path(value)
    for reserved in reserved_roots:
        if lexical.is_relative_to(PureWindowsPath(reserved)):
            raise ValueError("PATH_RESERVED")
    if not any(lexical.is_relative_to(PureWindowsPath(root)) for root in output_roots):
        raise ValueError("PATH_OUTSIDE_APPROVED_ROOT")
    if not host_check or os.name != "nt":
        return {"path": str(lexical), "host_state": "unchecked"}
    path = Path(value).resolve(strict=False)
    if any(_within(path, root.resolve(strict=False)) for root in reserved_roots):
        raise ValueError("PATH_RESERVED")
    if not any(_within(path, root.resolve(strict=False)) for root in output_roots):
        raise ValueError("PATH_REPARSE_ESCAPE")
    if path.exists() and not overwrite:
        raise ValueError("PATH_OVERWRITE_REQUIRES_APPROVAL")
    if path.exists() and not path.is_file():
        raise ValueError("PATH_NOT_FILE")
    if not path.parent.is_dir():
        raise ValueError("PATH_OUTPUT_PARENT_MISSING")
    return {"path": str(path), "host_state": "observed", "exists": path.exists()}


def validate_path_arguments(
    specs: tuple[PathArgumentSpec, ...],
    args: list[Any],
    kwargs: dict[str, Any],
    *,
    output_roots: tuple[Path, ...],
    reserved_roots: tuple[Path, ...],
    overwrite: bool = False,
    host_check: bool = True,
) -> list[dict[str, Any]]:
    observations = []
    for spec in specs:
        positional = spec.position is not None and spec.position < len(args)
        if positional and spec.name in kwargs:
            raise ValueError("PATH_DUPLICATE_ARGUMENT")
        value = args[spec.position] if positional else kwargs.get(spec.name)
        if value is None and not spec.required:
            continue
        path = lexical_path(value)
        if spec.extensions and path.suffix.lower() not in spec.extensions:
            raise ValueError("PATH_EXTENSION_MISMATCH")
        if spec.direction == "output":
            observation = validate_output_path(
                value,
                output_roots=output_roots,
                reserved_roots=reserved_roots,
                overwrite=overwrite,
                host_check=host_check,
            )
        elif spec.direction == "input":
            observed = host_check and os.name == "nt"
            observation = {"path": str(path), "host_state": "observed" if observed else "unchecked"}
            if observed and not (
                Path(value).is_dir() if spec.kind == "directory" else Path(value).is_file()
            ):
                raise ValueError("PATH_INPUT_MISSING")
        else:
            raise ValueError("PATH_CONTRACT_INVALID")
        observations.append(observation)
    return observations

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any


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
    reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1,10)),
                *(f"LPT{i}" for i in range(1,10))}
    if ".." in re.split(r"[\\/]", value):
        raise ValueError("PATH_TRAVERSAL")
    for part in path.parts[1:]:
        if (part.endswith((" ", ".")) or part.split(".")[0].upper() in reserved
                or any(c in '<>:"|?*' or ord(c) < 32 for c in part)):
            raise ValueError("PATH_INVALID_COMPONENT")
    return path


def _within(path, root) -> bool:
    return path == root or root in path.parents


def validate_output_path(value: str, *, output_roots: tuple[Path, ...],
                         reserved_roots: tuple[Path, ...], overwrite: bool = False,
                         host_check: bool = True) -> dict[str, Any]:
    lexical = lexical_path(value)
    for reserved in reserved_roots:
        if _within(lexical, PureWindowsPath(str(reserved))):
            raise ValueError("PATH_RESERVED")
    if not any(_within(lexical, PureWindowsPath(str(root))) for root in output_roots):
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
    return {"path": str(path), "host_state": "observed", "exists": path.exists()}


def validate_path_arguments(specs: tuple[PathArgumentSpec, ...], args: list[Any],
                            kwargs: dict[str, Any], *, output_roots: tuple[Path, ...],
                            reserved_roots: tuple[Path, ...], overwrite: bool = False,
                            host_check: bool = True) -> list[dict[str, Any]]:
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
            observation = validate_output_path(value, output_roots=output_roots,
                reserved_roots=reserved_roots, overwrite=overwrite, host_check=host_check)
        elif spec.direction == "input":
            observed = host_check and os.name == "nt"
            observation = {"path": str(path), "host_state": "observed" if observed else "unchecked"}
            if observed and not (Path(value).is_dir() if spec.kind == "directory" else Path(value).is_file()):
                raise ValueError("PATH_INPUT_MISSING")
        else:
            raise ValueError("PATH_CONTRACT_INVALID")
        observations.append(observation)
    return observations

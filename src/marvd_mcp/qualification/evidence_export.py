"""Portable byte-preserving evidence exports with explicit original-path mapping."""

from __future__ import annotations

import hashlib
import json
import re
import stat
from pathlib import Path, PurePosixPath


def context_input_closure(context_record: dict, *, allowed_root: Path):
    """Collect only explicitly hashed producer inputs from an authenticated context.

    JSON pointer anchors are followed without rewriting the original signed bytes.
    Native/private key references are not producer authority inputs and stay excluded.
    """
    from ..shared.command_v4 import parse_strict_json

    allowed_root = allowed_root.resolve(strict=True)
    sources, dependencies, visited = {}, {}, set()
    roots = []

    def walk(value, parent=None):
        if isinstance(value, list):
            for child in value:
                walk(child, parent)
        elif isinstance(value, dict):
            path = value.get("path")
            if isinstance(path, str) and Path(path).is_absolute() and "sha256" in value:
                source = Path(path)
                if not source.is_relative_to(allowed_root):
                    raise ValueError("CONTEXT_INPUT_OUTSIDE_OWNED_RUN")
                source = contained_file(allowed_root, source.relative_to(allowed_root).as_posix())
                data = source.read_bytes()
                if hashlib.sha256(data).hexdigest() != value["sha256"]:
                    raise ValueError("CONTEXT_INPUT_CHANGED:" + source.name)
                name = "native-authority-inputs/" + value["sha256"] + (source.suffix or ".asset")
                sources[name] = source
                dependencies.setdefault(name, [])
                if parent is None:
                    roots.append(name)
                elif name != parent and name not in dependencies[parent]:
                    dependencies[parent].append(name)
                key = (path, value["sha256"], value.get("pointer", ""))
                if key in visited:
                    return
                visited.add(key)
                if len(visited) > 10000:
                    raise ValueError("CONTEXT_DEPENDENCY_LIMIT")
                if source.suffix.lower() == ".json":
                    parsed = parse_strict_json(data)
                    for part in value.get("pointer", "").split("/")[1:]:
                        part = part.replace("~1", "/").replace("~0", "~")
                        parsed = parsed[int(part)] if isinstance(parsed, list) else parsed[part]
                    walk(parsed, name)
            else:
                for child in value.values():
                    walk(child, parent)

    expectations = context_record["context_envelope"]["context"].get("case_expectations", {})
    for expectation in expectations.values():
        walk(expectation.get("producer_inputs", {}))
    return sources, dependencies, sorted(set(roots))


def contained_file(root: Path, name: str) -> Path:
    if (
        type(name) is not str
        or not name
        or "\\" in name
        or ":" in name
        or PurePosixPath(name).is_absolute()
        or any(p in {"", ".", ".."} for p in name.split("/"))
    ):
        raise ValueError("EVIDENCE_RELATIVE_PATH_REQUIRED")
    base = root.resolve(strict=True)
    path = base
    for part in name.split("/"):
        path = path / part
        meta = path.lstat()
        if stat.S_ISLNK(meta.st_mode) or getattr(meta, "st_file_attributes", 0) & 0x400:
            raise ValueError("EVIDENCE_REPARSE_REFUSED")
    if not path.is_file() or not path.resolve().is_relative_to(base):
        raise ValueError("EVIDENCE_FILE_REQUIRED")
    return path


def verify_index(root: Path, index: dict) -> dict:
    entries = index["files"]
    by_name = {}
    for ref in entries:
        if ref["path"] in by_name:
            raise ValueError("DUPLICATE_EVIDENCE_PATH")
        path = contained_file(root, ref["path"])
        data = path.read_bytes()
        if (
            type(ref["size"]) is not int
            or len(data) != ref["size"]
            or ref["sha256"] != hashlib.sha256(data).hexdigest()
        ):
            raise ValueError("EVIDENCE_HASH_SIZE_MISMATCH")
        by_name[ref["path"]] = ref
    visited, active = set(), set()

    def visit(name):
        if name not in by_name:
            raise ValueError("EVIDENCE_DEPENDENCY_MISSING")
        if name in active:
            raise ValueError("EVIDENCE_DEPENDENCY_CYCLE")
        if name in visited:
            return
        active.add(name)
        for child in by_name[name].get("dependencies", []):
            visit(child)
        active.remove(name)
        visited.add(name)

    for name in by_name:
        visit(name)
    native_records = index.get("native_runs", [])
    for binding in native_records:
        packet_name = binding["path"]
        if packet_name not in by_name:
            raise ValueError("NATIVE_PACKET_NOT_EXPORTED")
        from ..shared.command_v4 import parse_strict_json

        packet = parse_strict_json(contained_file(root, packet_name).read_bytes())
        export_prefix = binding["export_root"]
        if any(
            packet.get(key) != binding[key]
            for key in (
                "run_id",
                "candidate_id",
                "source_commit",
                "source_content_manifest_sha256",
                "execution_inputs_sha256",
            )
        ):
            raise ValueError("NATIVE_EXPORT_BINDING_MISMATCH")
        if not packet.get("cases"):
            raise ValueError("NATIVE_EXPORT_CASES_MISSING")
        context_ref = packet.get("validation_context_ref")
        if context_ref is not None:
            name = (
                export_prefix + "/" + context_ref["path"] if export_prefix else context_ref["path"]
            )
            exported = by_name.get(name)
            if not exported or any(exported[k] != context_ref[k] for k in ("sha256", "size")):
                raise ValueError("NATIVE_CONTEXT_NOT_EXPORTED")
        for case in packet["cases"]:
            for ref in case["evidence"]:
                name = export_prefix + "/" + ref["path"] if export_prefix else ref["path"]
                exported = by_name.get(name)
                if not exported or any(exported[k] != ref[k] for k in ("sha256", "size")):
                    raise ValueError("NATIVE_DEPENDENCY_NOT_EXPORTED")
                expected = [
                    export_prefix + "/" + child if export_prefix else child
                    for child in ref["dependencies"]
                ]
                if set(exported["dependencies"]) != set(expected):
                    raise ValueError("NATIVE_DEPENDENCY_GRAPH_CHANGED")
    return {
        "integrity_verified": True,
        "files_checked": len(by_name),
        "native_dependency_graphs_checked": len(native_records),
        "authenticity_reverified_on_original_host": False,
    }


def export_evidence(
    *,
    sources: dict[str, Path],
    dependencies: dict[str, list[str]],
    destination: Path,
    run_id: str,
    candidate_id: str,
    native_runs=(),
) -> dict:
    """Import only explicitly selected files; never search for matching basenames."""
    destination.mkdir(parents=True, exist_ok=False)
    files, mapping = [], {}
    for name, source in sorted(sources.items()):
        # Validate the output spelling before creating anything under it.
        if (
            PurePosixPath(name).is_absolute()
            or "\\" in name
            or ":" in name
            or any(part in {"", ".", ".."} for part in name.split("/"))
        ):
            raise ValueError("EVIDENCE_RELATIVE_PATH_REQUIRED")
        source = Path(source)
        if (
            source.suffix.lower() in {".key", ".pem", ".bin", ".db", ".sqlite", ".sqlite3"}
            or re.search(r"(^|[-_.])(secret|token|auth)([-_.]|$)", source.name, re.I)
            or source.name in {"config.toml", "pluginSettings.json"}
        ):
            raise ValueError("PRIVATE_FILE_EXPORT_REFUSED:" + source.name)
        checked = contained_file(source.parent, source.name)
        data = checked.read_bytes()
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(data)
        files.append(
            {
                "path": name,
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "dependencies": dependencies.get(name, []),
                "run_id": run_id,
                "candidate_id": candidate_id,
            }
        )
        mapping[str(source.resolve())] = name
    index = {
        "schema_version": 1,
        "run_id": run_id,
        "candidate_id": candidate_id,
        "files": files,
        "original_path_map": mapping,
        "signed_bytes_rewritten": False,
        "private_files_exported": False,
        "native_runs": list(native_runs),
    }
    verify_index(destination, index)
    with (destination / "EVIDENCE_INDEX.json").open("x", encoding="utf-8") as stream:
        json.dump(index, stream, ensure_ascii=False, indent=2)
    return index

"""Close original-host expectation references into the portable case evidence graph."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import replace
from pathlib import Path


def attach_expectation_closure(cases, context, *, export_root, allowed_roots):
    """Copy only pinned references inside explicit roots, including selected nested assets.

    Called before the original producer finalizes the capture pin. Existing signed native
    bytes are untouched. Admission/replay callers must never call this to regenerate a pin.
    """
    from marvd_mcp.qualification.native_evidence import thaw

    expectations = thaw(context.case_expectations)
    export_root = Path(export_root).resolve()
    roots = [Path(root).resolve() for root in allowed_roots]
    for case in cases:
        authority = expectations.get(case["case_id"], {}).get("producer_inputs")
        if not authority:
            continue
        _close_case_expectations(case, authority, context, export_root=export_root, roots=roots)
    return replace(context, case_expectations=expectations)


def _close_case_expectations(case, authority, context, *, export_root, roots):
    """Close one case's producer-input anchors into its evidence refs."""
    refs = case["evidence"]
    indexed = {
        Path(ref["original_path"]).resolve(): ref for ref in refs if ref.get("original_path")
    }
    active, expanded = set(), set()

    def walk(value):
        if isinstance(value, dict):
            if "path" in value and "sha256" in value:
                return [bind(value)]
            return [path for child in value.values() for path in walk(child)]
        if isinstance(value, list):
            return [path for child in value for path in walk(child)]
        return []

    def bind(anchor):
        source = Path(anchor["path"])
        if not source.is_absolute():
            source = export_root / source
        source = source.resolve(strict=True)
        if not any(source.is_relative_to(root) for root in roots):
            raise ValueError("EXPECTATION_SOURCE_OUTSIDE_SEALED_ROOTS")
        data = source.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if sha != anchor["sha256"] or ("size" in anchor and anchor["size"] != len(data)):
            raise ValueError("EXPECTATION_CLOSURE_HASH_MISMATCH")
        pointer = anchor.get("pointer", "")
        key = (source, pointer)
        if key in active:
            raise ValueError("EXPECTATION_DEPENDENCY_CYCLE")
        ref = indexed.get(source)
        if ref is None:
            directory = (
                export_root
                / "case-evidence"
                / case["case_id"]
                / ("expectations-" + str(uuid.uuid4()))
            )
            directory.mkdir(parents=True, exist_ok=False)
            target = directory / ("anchor" + (source.suffix or ".asset"))
            with target.open("xb") as stream:
                stream.write(data)
            ref = {
                "path": target.relative_to(export_root).as_posix(),
                "sha256": sha,
                "size": len(data),
                "role": "asset",
                "run_id": context.run_id,
                "case_id": case["case_id"],
                "candidate_id": context.candidate_id,
                "original_path": str(source),
                "dependencies": [],
            }
            refs.append(ref)
            indexed[source] = ref
        elif ref["sha256"] != sha or ref["size"] != len(data):
            raise ValueError("EXPECTATION_EXISTING_REF_MISMATCH")
        if source.suffix.lower() == ".json" and key not in expanded:
            active.add(key)
            value = json.loads(data)
            if pointer and not pointer.startswith("/"):
                raise ValueError("EXPECTATION_POINTER_INVALID")
            for token in pointer.split("/")[1:]:
                token = token.replace("~1", "/").replace("~0", "~")
                value = value[int(token)] if isinstance(value, list) else value[token]
            children = walk(value)
            ref["dependencies"] = sorted(set(ref["dependencies"]) | set(children))
            active.remove(key)
            expanded.add(key)
        anchor["path"] = ref["path"]
        anchor["size"] = len(data)
        return ref["path"]

    paths = walk(authority)
    for ref in refs:
        if ref["role"] == "readback":
            ref["dependencies"] = sorted(set(ref["dependencies"]) | set(paths))

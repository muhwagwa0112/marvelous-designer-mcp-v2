"""Exact sealed input selection; a live broker directory is never an input glob."""
import json
from pathlib import Path

from marvd_mcp.qualification.evidence_export import contained_file
from marvd_mcp.qualification.source_identity import content_digest, file_reference


def is_fixture_control(path):
    parts = [part.casefold() for part in Path(path).parts]
    if "fixture-authority" not in parts:
        return False
    tail = parts[parts.index("fixture-authority") + 1:]
    return not tail or tail[0] != "outputs"


def require_public_fixture_sources(sources):
    for path in sources.values():
        if is_fixture_control(path):
            raise ValueError("PRIVATE_FIXTURE_AUTHORITY_EXPORT_REFUSED")


def sealed_input_sources(root):
    root = Path(root)
    manifest = json.loads(contained_file(root, "EXECUTION_INPUT_MANIFEST.json").read_text(encoding="utf-8"))
    rows = manifest["files"]
    if not isinstance(rows, list) or content_digest(rows) != manifest.get("content_sha256"):
        raise ValueError("SEALED_EXPORT_MANIFEST_DIGEST_MISMATCH")
    selected, seen = {}, set()
    for ref in rows:
        name = ref["path"]
        if name.casefold() in seen:
            raise ValueError("SEALED_EXPORT_DUPLICATE_PATH")
        seen.add(name.casefold())
        if not name.startswith(("execution-inputs/", "surface-inventory/")):
            continue
        if is_fixture_control(name) or ("fixture-authority" in Path(name).parts
                                       and "staging" in Path(name).parts):
            raise ValueError("MUTABLE_FIXTURE_AUTHORITY_CANNOT_BE_SEALED")
        path = contained_file(root, name)
        if file_reference(path, root) != ref:
            raise ValueError("SEALED_EXPORT_INPUT_CHANGED:" + name)
        selected[name] = path
    return selected


def declared_fixture_authority(root):
    """Discovery is from the admitted declaration, not a generic private-root scan."""
    root = Path(root).absolute()
    path = sealed_input_sources(root).get("execution-inputs/fixture-declaration.json")
    if path is None:
        return None
    layout = json.loads(path.read_text(encoding="utf-8")).get("fixture_layout")
    if layout is None:
        return None
    authority = root / "execution-inputs/fixture-authority"
    if Path(layout["authority_root"]) != authority:
        raise ValueError("DECLARED_FIXTURE_AUTHORITY_MISMATCH")
    return authority

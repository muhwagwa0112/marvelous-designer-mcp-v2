"""Import only explicitly hash-bound public files; never reopen their private origins."""

from __future__ import annotations

from pathlib import Path

from marvd_mcp.qualification.evidence_export import contained_file
from marvd_mcp.qualification.source_identity import file_reference
from scripts.closeout_common import read


def import_public_history(spec_path, sources, origins, metadata, dependencies):
    spec_path = Path(spec_path).resolve(strict=True)
    spec = read(spec_path)
    imported, unresolved = [], []
    for group in spec["groups"]:
        base = Path(group["root"]).resolve(strict=True)
        prefix = group["prefix"]
        if any(p in {"", ".", ".."} for p in prefix.split("/")) or ":" in prefix or "\\" in prefix:
            raise ValueError("PUBLIC_HISTORY_PREFIX_INVALID")
        for ref in group["files"]:
            path = contained_file(base, ref["path"])
            if "private" in path.parts:
                raise ValueError("PRIVATE_HISTORY_ROOT_REFUSED")
            if file_reference(path, base) != {k: ref[k] for k in ("path", "size", "sha256")}:
                raise ValueError("PUBLIC_HISTORY_HASH_CHANGED:" + ref["path"])
            name = prefix + "/" + ref["path"]
            if name in sources:
                raise ValueError("PUBLIC_HISTORY_PATH_COLLISION:" + name)
            sources[name] = path
            origins[str(path)] = name
            if ref.get("origin"):
                # Mapping only. Never read an original path, including a private one.
                origins[ref["origin"]] = name
            metadata[name] = dict(
                source_commit=group.get("source_commit"),
                run_id=group["run_id"],
                candidate_id=group.get("candidate_id"),
                integration_source_commit=group.get("integration_source_commit"),
                case_id=None,
                role=group["role"],
                execution_origin="recorded_replay",
                native_executed_now=False,
                original_sha256=ref["sha256"],
            )
            imported.append(dict(path=name, size=ref["size"], sha256=ref["sha256"]))
    for entry in imported:
        name = entry["path"]
        if not name.endswith("/receipt.json"):
            continue
        value = read(sources[name])
        for ref in value.get("dependencies", []):
            # Resolve by the exact raw origin plus stage-relative path, not basename.
            origin = next(
                (
                    p
                    for p, target in origins.items()
                    if target == name
                    and "/stages/" in p.replace("\\", "/")
                    and "/native/runs/" in p.replace("\\", "/")
                ),
                None,
            )
            original = (
                str(Path(origin.replace("\\", "/").split("/stages/", 1)[0]) / ref["path"])
                if origin
                else None
            )
            target = origins.get(original)
            if target is None:
                unresolved.append(
                    dict(
                        parent=name,
                        reference=ref,
                        reason=(
                            "Not present in supplied public export; historical context only, not "
                            "native admission"
                        ),
                    )
                )
                continue
            actual = file_reference(sources[target], sources[target].parent)
            if any(actual[k] != ref[k] for k in ("sha256", "size")):
                raise ValueError("PUBLIC_HISTORY_DEPENDENCY_CHANGED:" + name)
            dependencies.setdefault(name, []).append(target)
    sources["PUBLIC_HISTORY_INPUT.json"] = spec_path
    origins[str(spec_path)] = "PUBLIC_HISTORY_INPUT.json"
    return dict(
        files=imported,
        observations=spec.get("observations", []),
        unresolved_historical_dependencies=unresolved,
        report_markdown=spec.get("report_markdown", ""),
        native_pass_claimed=False,
        private_origins_opened=False,
    )

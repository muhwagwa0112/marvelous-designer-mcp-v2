"""Separate full source identity from distributable source; check nested ZIP privacy."""

from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import PurePosixPath

from marvd_mcp.qualification.source_identity import content_digest


def private_name(name):
    path = PurePosixPath(name)
    return path.suffix.lower() in {
        ".key",
        ".pem",
        ".bin",
        ".db",
        ".sqlite",
        ".sqlite3",
    } or path.name.lower() in {"config.toml", "pluginsettings.json"}


def export_source_manifest(source):
    files = [r for r in source["files"] if not private_name(r["path"])]
    excluded = [
        dict(r, reason="private/database/config file excluded from distribution")
        for r in source["files"]
        if private_name(r["path"])
    ]
    return {
        **source,
        "files": files,
        "content_sha256": content_digest(files),
        "full_source_content_sha256": source["content_sha256"],
        "scope": "distributable source subset; full identity remains SOURCE_MANIFEST.json",
        "excluded_files": excluded,
    }


def inspect_archive(path):
    alerts, members = [], 0

    def fields(value, name):
        if isinstance(value, dict):
            for key, child in value.items():
                if (
                    re.fullmatch(
                        r"access_token|refresh_token|api_key|private_key|secret|secret_key|token|password|authorization",
                        key,
                        re.I,
                    )
                    and isinstance(child, str)
                    and child
                    and child not in {"redacted", "<redacted>"}
                ):
                    alerts.append(dict(path=name, field=key, reason="nonempty sensitive field"))
                fields(child, name)
        elif isinstance(value, list):
            for child in value:
                fields(child, name)

    def inspect(archive, prefix=""):
        nonlocal members
        for name in archive.namelist():
            if name.endswith("/"):
                continue
            members += 1
            if private_name(name):
                alerts.append(dict(path=prefix + name, reason="private file name"))
            if name.endswith((".zip", ".whl")):
                with zipfile.ZipFile(io.BytesIO(archive.read(name))) as nested:
                    inspect(nested, prefix + name + "!/")
            # Source and work-order fixtures are code, not credentials/host receipts.
            if (
                name.startswith(("evidence/", "install/"))
                and name.endswith(".json")
                and not name.startswith("evidence/work-order/")
            ):
                fields(json.loads(archive.read(name)), prefix + name)

    with zipfile.ZipFile(path) as archive:
        inspect(archive)
    return dict(
        accepted=not alerts,
        members_including_nested=members,
        alerts=alerts,
        scope="private filenames and sensitive JSON fields in exported evidence/install data",
        native_authenticity_checked=False,
    )

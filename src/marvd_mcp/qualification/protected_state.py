"""Read-only before/after evidence for the user's original checkout and settings."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path


def observe_protected_state(repo: Path, canonical: Path, paths: list[Path]) -> dict:
    def git(root, *args):
        return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()

    records = {}
    for path in paths:
        records[str(path.resolve())] = (
            hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        )
    dirty = git(canonical, "status", "--porcelain=v1")
    changes = git(canonical, "diff", "--binary", "HEAD")
    untracked = git(canonical, "ls-files", "--others", "--exclude-standard").splitlines()
    untracked_hashes = {
        name: hashlib.sha256((canonical / name).read_bytes()).hexdigest()
        for name in untracked
        if (canonical / name).is_file()
    }
    return {
        "main_sha": git(repo, "rev-parse", "refs/heads/main"),
        "remote_refs": git(
            repo, "for-each-ref", "--format=%(refname) %(objectname)", "refs/remotes"
        ),
        "canonical_head": git(canonical, "rev-parse", "HEAD"),
        "canonical_status": dirty,
        "canonical_diff_sha256": hashlib.sha256(changes.encode()).hexdigest(),
        "canonical_untracked": untracked_hashes,
        "configuration_hashes": records,
    }


def compare_protected_state(before, after):
    changed = sorted(key for key in before if before[key] != after.get(key))
    return {
        "unchanged": not changed,
        "changed_axes": changed,
        "main_changed": before["main_sha"] != after.get("main_sha"),
        "remote_refs_changed": before["remote_refs"] != after.get("remote_refs"),
        "configuration_changed": before["configuration_hashes"]
        != after.get("configuration_hashes"),
    }

"""Bounded discovery of the consumer tools this host really has (M05/D16).

Discovery never promotes a version remembered from an older session and never materialises a tree:
candidate install roots and PATH entries are walked with ``os.scandir`` breadth-first under
pre-declared budgets for visited directories, visited files, depth and bytes. A directory that
cannot be listed is recorded as excluded and the walk continues where it stopped instead of
restarting. Every tool that is found is probed with its own command, and the receipt keeps the
executable path, the parsed version, the exact command, the exit code and where it was found.
Discovery order per tool is: verified receipt, known install directory, then PATH.

The byte budget bounds the size of the files admitted as candidates, because the walk hands real
paths to a probe; the total size of every visited file is reported for context instead of deciding
the walk, and directory entries themselves are never read.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

CONSUMER_MISSING = "CONSUMER_MISSING"
BLENDER_NAMES = ("blender.exe", "blender")
PYTHON_NAMES = ("python.exe", "python3", "python")
OPENUSD_MODULE = "pxr"
OPENUSD_PROBE = ("import json, pxr; from pxr import Usd; "
                 "print(json.dumps({'version': '.'.join(str(part) for part in Usd.GetVersion()), "
                 "'module': pxr.__file__}))")
BLENDER_VERSION = re.compile(r"Blender\s+(\d+(?:\.\d+)+)")
VERSION = re.compile(r"\d+(?:\.\d+)+")
# For OpenUSD the supported interpreter is the known environment, so it sits between the two.
DISCOVERY_ORDER = ("verified_receipt", "known_install_directory", "supported_python_environment",
                   "path")
# A huge tree must not inflate a receipt: detailed rows are capped, counts stay complete.
EXCLUDED_SAMPLE_LIMIT = 12
# The OS boundary of the walk, kept as one seam so a fault can be injected in a test.
_scandir = os.scandir


@dataclass(frozen=True)
class DiscoveryBudget:
    """Pre-declared limits; the walk stops at the first one it reaches and reports which."""

    max_directories: int = 1024
    max_files: int = 20000
    max_depth: int = 3
    max_bytes: int = 256 * 1024 * 1024
    max_probes: int = 4
    probe_timeout_seconds: float = 30.0


@dataclass
class _Walk:
    """Mutable accounting of one bounded scan."""

    source: str
    roots: list[str] = field(default_factory=list)
    candidates: list[str] = field(default_factory=list)
    excluded: list[dict[str, str]] = field(default_factory=list)
    visited_directories: int = 0
    visited_files: int = 0
    visited_bytes: int = 0
    candidate_bytes: int = 0
    stopped: bool = False
    stop_reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for row in self.excluded:
            counts[row["reason"]] = counts.get(row["reason"], 0) + 1
        permission = [row for row in self.excluded if row["reason"] == "permission_denied"]
        sample = permission + [row for row in self.excluded
                               if row["reason"] != "permission_denied"]
        return {"source": self.source, "roots": self.roots, "candidates": self.candidates,
                "excluded": sample[:EXCLUDED_SAMPLE_LIMIT], "excluded_counts": counts,
                "excluded_total": len(self.excluded),
                "visited_directories": self.visited_directories,
                "visited_files": self.visited_files, "visited_bytes": self.visited_bytes,
                "candidate_bytes": self.candidate_bytes,
                "stopped": self.stopped, "stop_reason": self.stop_reason}


def scan_for_executables(roots: Sequence[str | Path], *, names: Sequence[str],
                         budget: DiscoveryBudget, source: str = "manual",
                         walk: _Walk | None = None) -> _Walk:
    """Breadth-first ``os.scandir`` walk for exact file names, under the declared budgets.

    Only the entries of one directory are held at a time, so a tree is never materialised as a
    whole and the budgets are honoured before any listing grows.
    """
    wanted = {name.casefold() for name in names}
    report = walk if walk is not None else _Walk(source=source)
    report.roots.extend(str(Path(root)) for root in roots)
    queue: deque[tuple[Path, int]] = deque((Path(root), 0) for root in roots)
    seen: set[str] = set()
    while queue:
        directory, depth = queue.popleft()
        key = os.path.normcase(os.path.abspath(directory))
        if key in seen:
            continue
        seen.add(key)
        if not directory.is_dir():
            report.excluded.append({"path": str(directory), "reason": "not_a_directory"})
            continue
        if report.visited_directories >= budget.max_directories:
            report.stopped, report.stop_reason = True, "directory_budget"
            break
        try:
            with _scandir(directory) as listing:
                entries = sorted(listing, key=lambda entry: entry.name.casefold())
        except PermissionError:
            report.excluded.append({"path": str(directory), "reason": "permission_denied"})
            continue
        except OSError as error:
            report.excluded.append({"path": str(directory), "reason": type(error).__name__})
            continue
        report.visited_directories += 1
        children: list[tuple[Path, int]] = []
        for entry in entries:
            try:
                is_directory = entry.is_dir(follow_symlinks=False)
                size = 0 if is_directory else entry.stat(follow_symlinks=False).st_size
            except OSError:
                report.excluded.append({"path": entry.path, "reason": "unreadable_entry"})
                continue
            if is_directory:
                if depth >= budget.max_depth:
                    report.excluded.append({"path": entry.path, "reason": "depth_budget"})
                    continue
                children.append((Path(entry.path), depth + 1))
                continue
            report.visited_files += 1
            report.visited_bytes += size
            if report.visited_files > budget.max_files:
                report.stopped, report.stop_reason = True, "file_budget"
                break
            if entry.name.casefold() in wanted:
                report.candidate_bytes += size
                if report.candidate_bytes > budget.max_bytes:
                    report.stopped, report.stop_reason = True, "byte_budget"
                    break
                report.candidates.append(entry.path)
        if report.stopped:
            break
        queue.extend(children)
    return report


def _no_window() -> dict[str, Any]:
    """Keep a probe from opening a console window on Windows."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    return {"creationflags": flags} if flags else {}


def _run_probe(argv: list[str], timeout: float) -> dict[str, Any]:
    try:
        completed = subprocess.run(argv, capture_output=True, timeout=timeout, check=False,
                                   stdin=subprocess.DEVNULL, **_no_window())
    except (OSError, subprocess.SubprocessError) as error:
        return {"exit_code": None, "stdout": "", "error": str(error)}
    return {"exit_code": completed.returncode,
            "stdout": completed.stdout.decode("utf-8", "replace"),
            "stderr": completed.stderr.decode("utf-8", "replace")[-2000:]}


def probe_blender(executable: str | Path, *, discovery_source: str,
                  timeout: float = 30.0) -> dict[str, Any]:
    """Run the named Blender with --version and record what it really printed."""
    path = Path(executable)
    receipt: dict[str, Any] = {"name": "blender", "executable": str(path), "version": None,
                               "invoked_command": [str(path), "--version"], "exit_code": None,
                               "discovery_source": discovery_source, "state": "failed",
                               "reason_code": None, "output_head": None}
    if not path.is_file():
        return {**receipt, "reason_code": "CONSUMER_EXECUTABLE_MISSING"}
    outcome = _run_probe(receipt["invoked_command"], timeout)
    head = next((line.strip() for line in outcome["stdout"].splitlines() if line.strip()), None)
    receipt.update(exit_code=outcome["exit_code"], output_head=head)
    match = BLENDER_VERSION.search(outcome["stdout"])
    if outcome["exit_code"] != 0 or match is None:
        return {**receipt, "reason_code": "CONSUMER_VERSION_UNVERIFIED",
                "error": outcome.get("error")}
    return {**receipt, "version": match.group(1), "state": "found", "reason_code": None}


def probe_openusd(executable: str | Path, *, discovery_source: str,
                  timeout: float = 30.0) -> dict[str, Any]:
    """Ask the named interpreter to import pxr and report the OpenUSD library version."""
    path = Path(executable)
    receipt: dict[str, Any] = {"name": "openusd", "executable": str(path), "version": None,
                               "invoked_command": [str(path), "-c", OPENUSD_PROBE],
                               "exit_code": None, "discovery_source": discovery_source,
                               "state": "failed", "reason_code": None, "module_path": None}
    if not path.is_file():
        return {**receipt, "reason_code": "CONSUMER_EXECUTABLE_MISSING"}
    outcome = _run_probe(receipt["invoked_command"], timeout)
    receipt["exit_code"] = outcome["exit_code"]
    if outcome["exit_code"] != 0:
        return {**receipt, "reason_code": "OPENUSD_IMPORT_FAILED",
                "error": outcome.get("error") or outcome["stderr"][-400:]}
    try:
        payload = json.loads(outcome["stdout"].strip().splitlines()[-1])
    except (IndexError, ValueError) as error:
        return {**receipt, "reason_code": "OPENUSD_PROBE_UNPARSED", "error": str(error)}
    version = payload.get("version") if isinstance(payload, dict) else None
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        return {**receipt, "reason_code": "OPENUSD_VERSION_UNVERIFIED"}
    return {**receipt, "version": version, "module_path": payload.get("module"),
            "state": "found", "reason_code": None}


def missing_receipt(name: str, reason_code: str = CONSUMER_MISSING) -> dict[str, Any]:
    """A consumer that discovery did not verify; the walk that failed to find it is reported."""
    return {"name": name, "executable": None, "version": None, "invoked_command": None,
            "exit_code": None, "discovery_source": "not_found", "state": "missing",
            "reason_code": reason_code}


def default_blender_roots(environment: Mapping[str, str] | None = None) -> list[Path]:
    """Official vendor directories derived from the host, never a private hardcoded path."""
    env = dict(os.environ if environment is None else environment)
    bases = [env.get("ProgramFiles"), env.get("ProgramW6432"), env.get("ProgramFiles(x86)"),
             *(str(base) for base in program_files_directories(env))]
    roots = [Path(base) / "Blender Foundation" for base in bases if base]
    local = env.get("LOCALAPPDATA")
    if local:
        roots.append(Path(local) / "Programs" / "Blender Foundation")
    unique: list[Path] = []
    for root in roots:
        if root not in unique:
            unique.append(root)
    return unique


def program_files_directories(environment: Mapping[str, str] | None = None) -> list[Path]:
    """Program Files locations even when the shell strips the ProgramFiles variables."""
    env = dict(os.environ if environment is None else environment)
    bases: list[Path] = []
    drive = env.get("SystemDrive")
    if drive:
        bases.extend([Path(drive) / "Program Files", Path(drive) / "Program Files (x86)"])
    windows = env.get("SystemRoot") or _windows_directory()
    if windows:
        bases.extend([Path(windows).parent / "Program Files",
                      Path(windows).parent / "Program Files (x86)"])
    unique: list[Path] = []
    for base in bases:
        if base not in unique:
            unique.append(base)
    return unique


def _windows_directory() -> str | None:
    """Ask the OS for the Windows directory; an environment variable is not always there."""
    if os.name != "nt":
        return None
    try:
        import ctypes

        buffer = ctypes.create_unicode_buffer(260)
        if ctypes.windll.kernel32.GetWindowsDirectoryW(buffer, 260):
            return buffer.value
    except (AttributeError, OSError):
        return None
    return None


def _path_roots(path_entries: Sequence[str | Path] | None, environment: Mapping[str, str],
                ) -> list[Path]:
    entries = (path_entries if path_entries is not None
               else str(environment.get("PATH", "")).split(os.pathsep))
    return [Path(str(entry)) for entry in entries if str(entry).strip()]


def _probe_candidates(candidates: Sequence[Path], probe: Callable[..., dict[str, Any]],
                      *, source: str, budget: DiscoveryBudget) -> tuple[dict[str, Any] | None,
                                                                        list[dict[str, Any]]]:
    """Probe at most ``max_probes`` candidates; the first verified receipt wins."""
    attempts: list[dict[str, Any]] = []
    for candidate in list(candidates)[:budget.max_probes]:
        receipt = probe(candidate, discovery_source=source, timeout=budget.probe_timeout_seconds)
        attempts.append(receipt)
        if receipt["state"] == "found":
            return receipt, attempts
    return None, attempts


def _discover_tool(*, name: str, executable_names: Sequence[str],
                   probe: Callable[..., dict[str, Any]], prior: Sequence[Mapping[str, Any]],
                   budget: DiscoveryBudget, install_roots: Sequence[str | Path],
                   path_roots: Sequence[str | Path], walks: list[_Walk],
                   in_process_module: str | None = None,
                   receipt_aliases: Sequence[str] = ()) -> dict[str, Any]:
    """Verified receipt, known install directory, then PATH; the attempts stay in the report."""
    aliases = {alias.casefold() for alias in (name, *receipt_aliases)}
    attempts: list[dict[str, Any]] = []
    own_walks: list[_Walk] = []
    for receipt in prior:
        if str(receipt.get("name", "")).casefold() not in aliases:
            continue
        executable = receipt.get("executable")
        if not executable:
            continue
        found, tried = _probe_candidates([Path(str(executable))], probe,
                                         source="verified_receipt", budget=budget)
        attempts.extend(tried)
        if found is not None:
            return {**found, "attempts": attempts}
    if in_process_module is not None:
        try:
            installed = importlib.util.find_spec(in_process_module) is not None
        except (ImportError, ValueError):
            installed = False
        if installed:
            found, tried = _probe_candidates([Path(sys.executable)], probe,
                                             source="supported_python_environment", budget=budget)
            attempts.extend(tried)
            if found is not None:
                return {**found, "attempts": attempts}
    for roots, source in ((install_roots, "known_install_directory"), (path_roots, "path")):
        if not roots:
            continue
        walk = scan_for_executables(roots, names=executable_names, budget=budget, source=source)
        walks.append(walk)
        own_walks.append(walk)
        found, tried = _probe_candidates([Path(path) for path in walk.candidates], probe,
                                         source=source, budget=budget)
        attempts.extend(tried)
        if found is not None:
            return {**found, "attempts": attempts}
    reason = ("DISCOVERY_BUDGET_REACHED" if any(walk.stopped for walk in own_walks)
              else CONSUMER_MISSING)
    return {**missing_receipt(name, reason), "attempts": attempts}


def discover_consumers(*, receipts: Iterable[Mapping[str, Any]] = (),
                       environment: Mapping[str, str] | None = None,
                       budgets: DiscoveryBudget | None = None,
                       path_entries: Sequence[str | Path] | None = None,
                       install_roots: Mapping[str, Sequence[str | Path]] | None = None,
                       ) -> dict[str, Any]:
    """Discover Blender and OpenUSD with bounded walks and record every probe receipt."""
    env = dict(os.environ if environment is None else environment)
    budget = budgets or DiscoveryBudget()
    prior = [dict(receipt) for receipt in receipts if isinstance(receipt, Mapping)]
    roots = {key: list(value) for key, value in (install_roots or {}).items()}
    paths = _path_roots(path_entries, env)
    walks: list[_Walk] = []
    consumers = {
        "blender": _discover_tool(name="blender", executable_names=BLENDER_NAMES,
                                   probe=probe_blender, prior=prior, budget=budget,
                                   install_roots=roots.get("blender")
                                   or default_blender_roots(env),
                                   path_roots=paths, walks=walks),
        "openusd": _discover_tool(name="openusd", executable_names=PYTHON_NAMES,
                                   probe=probe_openusd, prior=prior, budget=budget,
                                   install_roots=roots.get("openusd") or [],
                                   path_roots=paths, walks=walks,
                                   in_process_module=OPENUSD_MODULE,
                                   receipt_aliases=("pxr", "openusd")),
    }
    reports = [walk.as_dict() for walk in walks]
    return {
        "schema_version": 1,
        "budget": asdict(budget),
        "discovery_order": list(DISCOVERY_ORDER),
        "walk": {
            "visited_directories": sum(report["visited_directories"] for report in reports),
            "visited_files": sum(report["visited_files"] for report in reports),
            "visited_bytes": sum(report["visited_bytes"] for report in reports),
            "candidate_bytes": sum(report["candidate_bytes"] for report in reports),
            "excluded": [dict(row, source=report["source"])
                         for report in reports for row in report["excluded"]],
            "excluded_counts": _sum_counts(reports, "excluded_counts"),
            "excluded_total": sum(report["excluded_total"] for report in reports),
            "stopped": any(report["stopped"] for report in reports),
            "stop_reason": next((report["stop_reason"] for report in reports
                                 if report["stopped"]), None),
            "walks": reports,
        },
        "consumers": consumers,
        "missing": sorted(key for key, receipt in consumers.items()
                           if receipt["state"] != "found"),
        "scope": ("executable discovery and version probes only: presence and version are not "
                  "a qualification of any fixture or of Marvelous Designer"),
    }


def _sum_counts(reports: Sequence[Mapping[str, Any]], key: str) -> dict[str, int]:
    totals: dict[str, int] = {}
    for report in reports:
        for reason, count in (report.get(key) or {}).items():
            totals[reason] = totals.get(reason, 0) + int(count)
    return dict(sorted(totals.items()))


def consumer_receipts(*, receipts: Iterable[Mapping[str, Any]] = (),
                      environment: Mapping[str, str] | None = None,
                      budgets: DiscoveryBudget | None = None) -> dict[str, Any]:
    """The subset a manifest stores: the two probe receipts plus the walk summary."""
    report = discover_consumers(receipts=receipts, environment=environment, budgets=budgets)
    return {"blender": report["consumers"]["blender"],
            "openusd": report["consumers"]["openusd"],
            "walk": {key: value for key, value in report["walk"].items() if key != "walks"},
            "discovery_order": report["discovery_order"]}

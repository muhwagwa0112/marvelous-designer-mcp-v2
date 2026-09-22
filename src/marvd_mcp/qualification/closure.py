"""Static import closure of a test, so applicability sees real source changes (R4 gap fix).

Legacy evidence records hash the test file and its log, so a change under ``src/marvd_mcp/`` never
invalidated anything. This walks the test's repository-local imports (bounded, depth-first) and
returns the current digests of every file it touches. Used as an *intersection* test against a
candidate change set: if a changed path is inside the closure, the stored evidence has to be
retested. It deliberately does not claim to know what tree the record was produced on - it only
refuses to reuse evidence whose executed code just changed.
"""
from __future__ import annotations

import ast
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

MAX_FILES = 400
MAX_DEPTH = 24
SOURCE_ROOTS = ("src", "scripts", "tests")


@dataclass(frozen=True)
class ImportClosure:
    files: dict[str, str] = field(default_factory=dict)
    modules: tuple[str, ...] = ()
    truncated: bool = False


def _relative(path: Path, root: Path) -> str:
    return str(path.resolve().relative_to(root.resolve())).replace("\\", "/")


def module_file(module: str, root: Path) -> Path | None:
    """Map a dotted module name to a repository file, or None when it is not ours."""
    if not module:
        return None
    parts = module.split(".")
    # Packages live under src/ (``marvd_mcp.broker`` -> src/marvd_mcp/broker); helper packages are
    # importable from the repository root (``scripts.report_applicability``, ``tests.conftest``).
    roots = [root / "src"]
    if parts[0] in ("scripts", "tests"):
        roots.append(root)
    for base_root in roots:
        base = base_root.joinpath(*parts)
        for path in (base.with_suffix(".py"), base / "__init__.py"):
            if path.is_file():
                return path
    return None


def module_name(path: Path, root: Path) -> str:
    relative = _relative(path, root)
    if relative.startswith("src/"):
        relative = relative[4:]
    if relative.endswith("/__init__.py"):
        relative = relative[: -len("/__init__.py")]
    elif relative.endswith(".py"):
        relative = relative[: -len(".py")]
    return relative.replace("/", ".")


def _imports(path: Path, module: str) -> set[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return set()
    package = module.rsplit(".", 1)[0] if path.name != "__init__.py" else module
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = package.split(".")
                prefix = parts[:max(0, len(parts) - node.level + 1)]
                base = ".".join(prefix + ([base] if base else []))
            if base:
                found.add(base)
                found.update(f"{base}.{alias.name}" for alias in node.names if alias.name != "*")
    return found


def static_closure(entry: Path, *, root: Path, max_files: int = MAX_FILES,
                   max_depth: int = MAX_DEPTH) -> ImportClosure:
    """Bounded import closure of one file, with current digests for every repository file."""
    import hashlib

    resolved_entry = Path(entry).resolve()
    files: dict[str, str] = {}
    modules: set[str] = set()
    truncated = False

    def digest(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def walk(path: Path, module: str, depth: int) -> None:
        nonlocal truncated
        relative = _relative(path, root)
        if relative in files:
            return
        if len(files) >= max_files or depth > max_depth:
            truncated = True
            return
        files[relative] = digest(path)
        if module:
            modules.add(module)
        for imported in sorted(_imports(path, module)):
            target = module_file(imported, root)
            if target is not None:
                walk(target, imported, depth + 1)

    walk(resolved_entry, module_name(resolved_entry, root), 0)
    return ImportClosure(files=files, modules=tuple(sorted(modules)), truncated=truncated)


def merge_closures(recorded: dict[str, str], observed: ImportClosure) -> dict[str, str]:
    """Recorded digests win; the observed closure adds the source files the record never hashed."""
    merged = dict(observed.files)
    merged.update(recorded)
    return merged


def closure_for_tests(paths: Iterable[str], *, root: Path) -> ImportClosure:
    combined: dict[str, str] = {}
    modules: set[str] = set()
    truncated = False
    for name in paths:
        candidate = root / name
        if not candidate.is_file():
            continue
        closure = static_closure(candidate, root=root)
        combined.update(closure.files)
        modules.update(closure.modules)
        truncated = truncated or closure.truncated
    return ImportClosure(files=combined, modules=tuple(sorted(modules)), truncated=truncated)

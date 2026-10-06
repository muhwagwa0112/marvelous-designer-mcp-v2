"""Static import closure with the work order's bounds, flags and cache key (N01 / 07.C, D058).

The closure is used to decide which evidence a candidate change invalidates. Three properties are
required by the frozen decisions: the walk is bounded (``depth 8``, ``2000`` files), anything it
cannot resolve is *reported* rather than dropped (``truncated`` / ``unresolved_dynamic`` /
``import_error``), and a cached closure is only reused while the file bytes, the dependency manifest
and the parser version are unchanged. A flagged closure never proves independence - the caller must
select the related group instead.
"""

from __future__ import annotations

import ast
import hashlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

MAX_FILES = 2000
MAX_DEPTH = 8
PARSER_VERSION = 2
SOURCE_ROOTS = ("src", "scripts", "tests")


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


def _literal(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _imports(path: Path, module: str) -> tuple[set[str], list[str], str | None]:
    """Return imported modules, unresolved dynamic-import markers and a parse-error marker."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError) as error:
        return set(), [], f"{_relative(path, path.parents[0])}:{type(error).__name__}"
    package = module.rsplit(".", 1)[0] if path.name != "__init__.py" else module
    found: set[str] = set()
    dynamic: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = package.split(".")
                prefix = parts[: max(0, len(parts) - node.level + 1)]
                base = ".".join(prefix + ([base] if base else []))
            if base:
                found.add(base)
                found.update(f"{base}.{alias.name}" for alias in node.names if alias.name != "*")
        elif isinstance(node, ast.Call):
            name = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
            if name in ("import_module", "__import__") and node.args:
                target = _literal(node.args[0])
                if target:
                    found.add(target)
                else:
                    dynamic.append(f"{module}:{node.lineno}:{name}")
    return found, dynamic, None


@dataclass(frozen=True)
class ImportClosure:
    files: Mapping[str, str] = field(default_factory=dict)
    modules: tuple[str, ...] = ()
    truncated: bool = False
    unresolved_dynamic: tuple[str, ...] = ()
    import_error: tuple[str, ...] = ()
    parser_version: int = PARSER_VERSION

    @property
    def incomplete(self) -> bool:
        """A flagged closure cannot prove that a change is independent."""
        return bool(self.truncated or self.unresolved_dynamic or self.import_error)

    def as_dict(self) -> dict:
        return {
            "files": dict(self.files),
            "modules": list(self.modules),
            "truncated": self.truncated,
            "unresolved_dynamic": list(self.unresolved_dynamic),
            "import_error": list(self.import_error),
            "parser_version": self.parser_version,
            "incomplete": self.incomplete,
        }


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def static_closure(
    entry: Path,
    *,
    root: Path,
    max_files: int = MAX_FILES,
    max_depth: int = MAX_DEPTH,
    memo: dict | None = None,
) -> ImportClosure:
    """Bounded import closure of one file, with current digests for every repository file.

    ``memo`` lets many closures over the same tree share per-file work (path resolution, digest,
    import parse). Entries are keyed by path + mtime + size, so a file rewritten between closures
    is read again; ClosureCache keeps one memo for its own lifetime. Without it, selecting tests
    for a change re-hashed every source file once per test file (minutes on Windows).
    """
    resolved_entry = Path(entry).resolve()
    resolved_root = Path(root).resolve()
    memo = {} if memo is None else memo
    files: dict[str, str] = {}
    modules: set[str] = set()
    dynamic: list[str] = []
    errors: list[str] = []
    truncated = False

    def facts(path: Path, module: str) -> tuple[str, str, tuple]:
        stat = path.stat()
        key = (str(path), module, stat.st_mtime_ns, stat.st_size)
        cached = memo.get(key)
        if cached is None:
            relative = str(path.resolve().relative_to(resolved_root)).replace("\\", "/")
            cached = memo[key] = (relative, _digest(path), _imports(path, module))
        return cached

    def walk(path: Path, module: str, depth: int) -> None:
        nonlocal truncated
        relative, digest, parsed = facts(path, module)
        if relative in files:
            return
        if len(files) >= max_files or depth > max_depth:
            truncated = True
            return
        files[relative] = digest
        if module:
            modules.add(module)
        imported, unresolved, error = parsed
        dynamic.extend(unresolved)
        if error:
            errors.append(f"{relative}:{error.split(':', 1)[-1]}")
        for name in sorted(imported):
            lookup = ("module_file", name)
            if lookup not in memo:
                memo[lookup] = module_file(name, root)
            target = memo[lookup]
            if target is not None:
                walk(target, name, depth + 1)

    walk(resolved_entry, module_name(resolved_entry, root), 0)
    return ImportClosure(
        files=files,
        modules=tuple(sorted(modules)),
        truncated=truncated,
        unresolved_dynamic=tuple(sorted(set(dynamic))),
        import_error=tuple(sorted(set(errors))),
    )


def closure_cache_key(
    path: Path, *, dependency_manifest_hash: str = "", parser_version: int = PARSER_VERSION
) -> tuple[str, str, str, int]:
    """Cache key: path + source blob hash + dependency manifest hash + parser version."""
    resolved = Path(path).resolve()
    blob = _digest(resolved) if resolved.is_file() else "missing"
    return str(resolved), blob, dependency_manifest_hash, parser_version


class ClosureCache:
    """Reuse a closure only while its source bytes, manifest and parser version are unchanged.

    ``manifest_provider`` is the recommended form: the caller recomputes the dependency manifest on
    every lookup, so a dependency edit inside the same run invalidates the cached entry instead of
    silently returning a stale closure.
    """

    def __init__(self, *, dependency_manifest_hash: str = "", manifest_provider=None) -> None:
        self.dependency_manifest_hash = dependency_manifest_hash
        self.manifest_provider = manifest_provider
        self._entries: dict[tuple[str, str, str, int], ImportClosure] = {}
        self._memo: dict = {}  # per-file facts shared by every closure this cache computes
        self.hits = 0
        self.misses = 0

    def _manifest(self) -> str:
        if self.manifest_provider is not None:
            return str(self.manifest_provider())
        return self.dependency_manifest_hash

    def get(self, path: Path, root: Path) -> ImportClosure:
        key = closure_cache_key(path, dependency_manifest_hash=self._manifest())
        cached = self._entries.get(key)
        if cached is not None:
            self.hits += 1
            return cached
        self.misses += 1
        closure = static_closure(path, root=root, memo=self._memo)
        self._entries[key] = closure
        return closure


def closure_for_tests(
    paths: Iterable[str], *, root: Path, cache: ClosureCache | None = None
) -> ImportClosure:
    combined: dict[str, str] = {}
    modules: set[str] = set()
    dynamic: list[str] = []
    errors: list[str] = []
    truncated = False
    for name in paths:
        candidate = root / name
        if not candidate.is_file():
            continue
        closure = (
            cache.get(candidate, root)
            if cache is not None
            else static_closure(candidate, root=root)
        )
        combined.update(closure.files)
        modules.update(closure.modules)
        dynamic.extend(closure.unresolved_dynamic)
        errors.extend(closure.import_error)
        truncated = truncated or closure.truncated
    return ImportClosure(
        files=combined,
        modules=tuple(sorted(modules)),
        truncated=truncated,
        unresolved_dynamic=tuple(sorted(set(dynamic))),
        import_error=tuple(sorted(set(errors))),
    )


def dependency_manifest_hash(*, files: Sequence[str], root: Path) -> str:
    digest = hashlib.sha256()
    for name in sorted(files):
        digest.update(name.encode("utf-8"))
        candidate = root / name
        digest.update(_digest(candidate).encode("utf-8") if candidate.is_file() else b"missing")
    return digest.hexdigest()

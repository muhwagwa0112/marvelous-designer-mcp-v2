"""Stdlib-only source embedded in the generated wrapper, never imported from an unverified bundle.

SIDECAR_PATH and BUNDLE_ID are builder-compiled constants. This latest-invocation
snapshot is unsigned troubleshooting data, deliberately outside bootstrap receipts.
"""

import contextlib

_diagnostic_events = []
_diagnostic_process = None


def _entry_diagnostic(stage, error=None):
    global _diagnostic_process
    temporary = None
    try:
        import os
        import stat
        import tempfile
        import time

        allowed = {
            "wrapper_entry",
            "bundle_verified",
            "entry_imported",
            "main_start",
            "main_return",
            "bundle_verify",
            "entry_import",
        }
        if stage not in allowed or len(_diagnostic_events) >= 8:
            return
        event = {"stage": stage, "time_ns": time.time_ns()}
        if error is not None:
            # Never call str/repr on an exception, or copy its args/attributes.
            event["exception_type"] = type(error).__name__[:80]
            if type(error) is ModuleNotFoundError:
                import re

                missing = error.name
                if type(missing) is str and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]{0,127}", missing):
                    event["missing_module"] = missing
        _diagnostic_events.append(event)
        if _diagnostic_process is None and stage in {"entry_imported", "main_start", "main_return"}:
            # Only reuse the identity primitive after verified entry import loaded it.
            module = _s.modules.get("_marvd_v3_" + BUNDLE_ID + ".shared.bootstrap")
            if module is not None:
                try:
                    actual = module.observe_process_identity(os.getpid())
                    _diagnostic_process = {
                        key: actual[key]
                        for key in ("pid", "process_created_at", "executable_identity")
                    }
                except BaseException:
                    pass
        record = {
            "schema_version": 1,
            "kind": "unsigned_bootstrap_diagnostic",
            "authoritative": False,
            "bundle_id": BUNDLE_ID,
            "pid": os.getpid(),
            "process": _diagnostic_process,
            "events": list(_diagnostic_events),
        }
        raw = _j.dumps(record, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
        if len(raw) > 4096:
            return
        # No caller/config/environment-controlled output path, and no receipt filenames.
        anchor = _p.Path(SIDECAR_PATH).parent
        directory = anchor / "bootstrap-diagnostics"
        for parent in (directory, *directory.parents):
            if parent.exists() or parent.is_symlink():
                info = parent.lstat()
                if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                    return  # refuse symlinks and Windows junction/reparse redirects
        directory.mkdir(exist_ok=True)  # deployment anchor must already exist
        path = directory / (BUNDLE_ID + ".json")
        if path.is_symlink() or (
            path.exists() and getattr(path.lstat(), "st_file_attributes", 0) & 0x400
        ):
            return
        fd, name = tempfile.mkstemp(prefix=".bootstrap-", suffix=".tmp", dir=directory)
        temporary = _p.Path(name)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        # Even logging/identity/serialization/cleanup failures cannot change dispatch.
        pass
    finally:
        if temporary is not None:
            with contextlib.suppress(BaseException):
                temporary.unlink(missing_ok=True)

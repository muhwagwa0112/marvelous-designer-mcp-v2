"""Resolve and invoke a fixed packaged Blender program, never caller-supplied code."""

from __future__ import annotations

import os
import shutil
import subprocess
from importlib.resources import as_file, files
from pathlib import Path

from .atomic import sha256_file

PROGRAMS = frozenset({"qa_mesh", "measure_avatar", "review_render"})


def resolve_blender(executable=None):
    chosen = executable or os.environ.get("BLENDER")
    if chosen:
        path = Path(chosen).expanduser()
        return path.resolve() if path.is_file() else None
    found = shutil.which("blender")
    if found:
        return Path(found).resolve()
    foundation = Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Blender Foundation"
    if foundation.is_dir():
        for directory in sorted(foundation.glob("Blender *"), reverse=True):
            path = directory / "blender.exe"
            if path.is_file():
                return path.resolve()
    return None


def run_blender_program(program, arguments, *, executable=None, timeout=300):
    if program not in PROGRAMS:
        raise ValueError("TRUSTED_BLENDER_PROGRAM_UNKNOWN")
    binary = resolve_blender(executable)
    if binary is None:
        return {"status": "unavailable", "reason_code": "BLENDER_EXECUTABLE_UNAVAILABLE"}
    if not isinstance(arguments, (list, tuple)) or any(type(item) is not str for item in arguments):
        raise ValueError("BLENDER_PROGRAM_ARGUMENTS_INVALID")
    with as_file(files("marvd_mcp.blender").joinpath(program + ".py")) as script:
        receipt = {
            "executable": str(binary),
            "program": program,
            "program_sha256": sha256_file(script),
        }
        completed = subprocess.run(
            [
                str(binary),
                "--background",
                "--factory-startup",
                "--python-exit-code",
                "1",
                "--python",
                str(script),
                "--",
                *arguments,
            ],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
        )
    return {
        **receipt,
        "status": "ok" if completed.returncode == 0 else "failed",
        "returncode": completed.returncode,
        "stdout": completed.stdout[-6000:],
        "stderr": completed.stderr[-3000:],
    }

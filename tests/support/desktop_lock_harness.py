"""Real OS locks, synthetic click markers; never native MD/UI evidence.

Python >=3.11 perf_counter_ns uses a common system clock across processes on this
host (Windows QPC). Sequence numbers order each journal; wall time is not used.
Signals are published only after their journal event has been flushed.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BOUND_SECONDS = 15


def child(root: Path, label: str, mode: str, timeout: float) -> int:
    from marvd_mcp import ui_worker
    from marvd_mcp.lock import InterProcessLock

    sequence = 0
    with (root / f"{label}.jsonl").open("x", encoding="utf-8") as journal:

        def note(event: str, **extra):
            nonlocal sequence
            sequence += 1
            row = dict(
                event=event,
                label=label,
                pid=os.getpid(),
                sequence=sequence,
                perf_counter_ns=time.perf_counter_ns(),
                **extra,
            )
            line = json.dumps(row)
            print(line, file=journal, flush=True)
            print(line, flush=True)

        def signal(event: str):
            note(event)
            (root / f"{label}.{event}").touch(exist_ok=False)

        def command(expected: str):
            if sys.stdin.readline().strip() != expected:
                raise RuntimeError(f"Expected {expected}")

        lock = (
            InterProcessLock("desktop-input", timeout=timeout, directory=root / f"private-{label}")
            if mode == "private"
            else ui_worker.desktop_input_lock(timeout)
        )
        signal("ready")
        command("acquire")
        signal("attempting")
        try:
            with lock:
                signal("enter")
                command("release")
                note("click", synthetic=True)
                note("before_release")
        except TimeoutError as error:
            note("timeout", error=str(error))
            return 3
        note("exit")
    return 0


class Harness:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=False)
        self.children = {}
        self.streams = []

    def spawn(self, label: str, mode="production", timeout=2.0):
        stdout = (self.root / f"{label}.stdout").open("xb")
        stderr = (self.root / f"{label}.stderr").open("xb")
        self.streams.extend((stdout, stderr))
        env = dict(os.environ, PYTHONPATH=str(REPO / "src"), MARVD_BROKER_AUTOSTART="0")
        args = [
            sys.executable,
            str(Path(__file__).resolve()),
            str(self.root),
            label,
            mode,
            str(timeout),
        ]
        process = subprocess.Popen(
            args, stdin=subprocess.PIPE, stdout=stdout, stderr=stderr, text=True, env=env, cwd=REPO
        )
        self.children[label] = process
        self.wait_signal(label, "ready")

    def send(self, label: str, command: str):
        pipe = self.children[label].stdin
        pipe.write(command + "\n")
        pipe.flush()

    def wait_signal(self, label: str, event: str):
        deadline = time.monotonic() + BOUND_SECONDS
        while not (self.root / f"{label}.{event}").exists():
            if self.children[label].poll() is not None:
                raise AssertionError(f"{label} exited before {event}; see child logs")
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Handshake {label}.{event}")
            time.sleep(0.005)  # Poll a condition; never assume acquisition from elapsed time.

    def finish(self, label: str, expected: int):
        actual = self.children[label].wait(timeout=BOUND_SECONDS)
        assert actual == expected, (label, actual, expected)

    def close(self):
        for process in self.children.values():
            if process.poll() is None:
                process.kill()
            process.wait(timeout=BOUND_SECONDS)
            process.stdin.close()
        for stream in self.streams:
            stream.close()


def observations(root: Path, label: str):
    rows = [json.loads(line) for line in (root / f"{label}.jsonl").read_text().splitlines()]
    assert [r["sequence"] for r in rows] == list(range(1, len(rows) + 1))
    assert all(r["label"] == label for r in rows)
    assert len({r["pid"] for r in rows}) == 1
    assert [r["perf_counter_ns"] for r in rows] == sorted(r["perf_counter_ns"] for r in rows)
    return rows


def interval(rows):
    assert [r["event"] for r in rows] == [
        "ready",
        "attempting",
        "enter",
        "click",
        "before_release",
        "exit",
    ]
    times = {r["event"]: r["perf_counter_ns"] for r in rows}
    assert times["enter"] <= times["click"] <= times["before_release"] <= times["exit"]
    return times["enter"], times["before_release"]


def overlaps(first, second):
    return max(first[0], second[0]) < min(first[1], second[1])


def run_scenario(root: Path, *, private=False):
    harness = Harness(root)
    result = dict(
        passed=False,
        native_executed_now=False,
        synthetic_clicks=True,
        mode="private" if private else "production",
    )
    try:
        mode = result["mode"]
        harness.spawn("holder", mode)
        harness.send("holder", "acquire")
        harness.wait_signal("holder", "enter")
        # Children are started only after the holder's acquired acknowledgement.
        harness.spawn("waiter", mode)
        if not private:
            harness.spawn("short", timeout=0.05)
            harness.send("short", "acquire")
            harness.finish("short", 3)
            rows = observations(root, "short")
            assert [r["event"] for r in rows] == ["ready", "attempting", "timeout"]
            assert "desktop-input" in rows[-1]["error"]
            result["timeout_no_acquire_or_click"] = True
        harness.send("waiter", "acquire")
        harness.wait_signal("waiter", "enter" if private else "attempting")
        # Private control: both acquired before either is allowed to release.
        harness.send("holder", "release")
        harness.wait_signal("waiter", "enter")
        harness.send("waiter", "release")
        harness.finish("holder", 0)
        harness.finish("waiter", 0)
        holder_rows = observations(root, "holder")
        waiter_rows = observations(root, "waiter")
        first, second = interval(holder_rows), interval(waiter_rows)
        assert first[0] <= waiter_rows[0]["perf_counter_ns"]
        overlap = overlaps(first, second)
        assert overlap is private, (first, second)
        if not private:
            assert first[1] <= second[0]
        result.update(
            passed=True,
            overlap_detected=overlap,
            holder_interval_ns=first,
            waiter_interval_ns=second,
        )
        return result
    except BaseException as error:
        result["error"] = f"{type(error).__name__}: {error}"
        raise
    finally:
        harness.close()
        result["exit_codes"] = {key: proc.returncode for key, proc in harness.children.items()}
        (root / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(child(Path(sys.argv[1]), sys.argv[2], sys.argv[3], float(sys.argv[4])))

# F06 dimension edit handoff

Implementation: IMPLEMENTED for the bounded two-panel straight-outline dimension journey.
Assurance: focused offline regressions passed; **native dimension editing is UNVERIFIED**.

Base: `4bd6789f0d4cdea61e2f09102b8dc6f6e8912040`.
Branch: `codex/md-dimension-edit`.
Workspace: `C:\Users\lufth\.codex\worktrees\md-dimension-edit\MarvD`.

## Implementation

- `pattern_dimension_bindings(official, runtime, profile_id="final")` checks the documented scalar ABI and exact observed `MovePatternPoint(arg0: int, arg1: int, arg2: float, arg3: float) -> None`, pins runtime fingerprint, and declares `VoidReadback`. `prepare_final_policy.build_policy` invokes the builder through its existing bounded attempt mechanism.
- `final.integrated` constructs its two owned recipe panels at 90x140mm, retaining logical edge/seam IDs, then makes six actual absolute point-coordinate calls to achieve the originally requested 100x150mm. It records native before/after observations and compares fabric assignments and seam relationships across the edit.
- The existing `NativeSession.call_recipe_operation` route checks checkpoint bytes, instance and document; it supplies the current pattern and geometry digest. The plugin retains the document/target guard and rechecks the geometry digest before native entry.
- The shared same-call readback correlates root PointList indices with GetPatternLineInfo. The local `Pattern index` ordinal is never used as the target index. It verifies the requested point, every other point, point/line metadata, other patterns, names, fabric assignments and seam membership/count. None alone is not success.
- Bools, nonfinite/out-of-range coordinates, invalid indices, degenerate/crossing geometry and moves above the bounded delta are rejected. This adapter supports four-point convex straight outer outlines, including exactly correlated mirrored base records; non-base internal shapes remain unsupported.
- Authenticated host derivation requires the signed MovePatternPoint receipts and rederives before/after sizes and relationship preservation from original native getters/artifacts. The previous unavailable marker is removed from the now-wired integrated journey.
- No new broker, protocol, approval shortcut, native retry or automatic restore after unknown mutation was added.

## Native evidence / bundle

Official coordinate semantics: https://developer.marvelousdesigner.com/list.html — MovePatternPoint takes **new absolute 2D coordinates in pattern space**, not a displacement.

Recorded ABI input: `docs/remaining_work_20260923/native/stages/read.json` (read-only).

The existing bundle builder enumerates every `.py` in `src/marvd_mcp/shared`; therefore the new `shared/pattern_dimension.py` is included with the changed plugin during normal candidate rebuild. No bundle/install/native command was run here. Integrate the commit, regenerate policy and rebuild/seal normally before native use.

## Exact focused results

All commands used only `D:\MarvD-work-order-20260921\.venv\Scripts\python.exe`, with explicit isolated-worktree `PYTHONPATH=...\src`, `PYTHONDONTWRITEBYTECODE=1`, isolated state/temp directories and broker autostart disabled.

1. `-m pytest tests/test_pattern_dimension.py -q --basetemp=artifacts/dimension-edit/pytest-temp`: **18 passed**, exit 0.
2. `-m pytest tests/test_pattern_dimension.py -q -k 'plugin_checks or native_session or partial_point' --basetemp=artifacts/dimension-edit/guard-temp`: **2 passed, 1 failed, 18 deselected**, exit 1. The scripted getter fixture omitted existing settlement axes; production guard correctly rejected it.
3. After adding those axes to that test fixture only: `-m pytest tests/test_pattern_dimension.py -q -k native_session --basetemp=artifacts/dimension-edit/repair-temp`: **1 passed, 20 deselected**, exit 0.

**21 distinct focused regression cases passed across these bounded runs.** This is not a claim of one clean 21-test invocation, full-suite execution or native MD success. The unchanged passing selections were not repeated.

Original logs, including the fixture failure, remain under this isolated workspace's `artifacts/dimension-edit/{tests,guard,repair}.{stdout,stderr,exit-code}.txt`.

No MD/UI/install/native actions, remote push, main/default changes, or writes to either `D:\MarvD` or `D:\MarvD-work-order-20260921` were performed. The pre-existing full-work-order result remains separate from this slice.

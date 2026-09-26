"""Bounded delivery of distinct historical runs; never synthesize a passing suite.

Only public receipts/logs and manifest-owned installation inputs are imported.
Private state, authority keys, config backups and native replay are not inputs.
"""
from __future__ import annotations

import json
import shutil
from collections import Counter
from pathlib import Path

from marvd_mcp.qualification.source_identity import (
    execution_inputs, file_reference, source_manifest,
)
from scripts.closeout_common import REPO, read, write


def prepare_history(root: Path, handoff_path: Path):
    handoff_path = handoff_path.resolve(strict=True)
    handoff = read(handoff_path)
    current = handoff_path.parent
    prior = Path(handoff["full_suite_path"]).parent
    native = Path(handoff["native_run_root"])
    runtime = read(current / "RUNTIME_MANIFEST.json")
    source = source_manifest(REPO)
    if source["working_tree_dirty"]:
        raise ValueError("COMMIT_OWNED_DELIVERY_HELPERS_FIRST")
    if runtime["source_commit"] != handoff["source_sha"]:
        raise ValueError("HANDOFF_RUNTIME_SOURCE_MISMATCH")
    if (root / "SOURCE_MANIFEST.json").exists():
        raise ValueError("FRESH_HISTORY_DELIVERY_ROOT_REQUIRED")
    sources, origins, metadata, dependencies = {}, {}, {}, {}

    def add(path, name, source_sha=None, run_id=None, candidate_id=None):
        path = Path(path).resolve(strict=True)
        if name in sources and sources[name] != path:
            raise ValueError("HISTORY_PATH_COLLISION:" + name)
        sources[name] = path
        origins[str(path)] = name
        metadata[name] = dict(source_commit=source_sha, run_id=run_id,
                              candidate_id=candidate_id, case_id=None,
                              role="historical_raw_evidence", execution_origin="recorded_replay",
                              native_executed_now=False)
        metadata[name]["original_sha256"] = file_reference(path, path.parent)["sha256"]

    def copy(path, name):
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as out:
            out.write(Path(path).read_bytes())
        return target

    for run, sha in ((prior, handoff["full_suite_source_sha"]),
                     (native, handoff["native_source_sha"]),
                     (current, handoff["source_sha"])):
        manifest = next((p for p in (run / "NATIVE_RUNTIME_MANIFEST.json",
                                     run / "RUNTIME_MANIFEST.json") if p.is_file()), None)
        candidate = read(manifest).get("candidate_id") if manifest else None
        selected = list(run.glob("*.json")) + list(run.glob("*.xml")) + list(run.glob("*.log"))
        selected += [p for p in (run / "commands").rglob("*")
                     if p.is_file() and p.suffix in {".json", ".log"}]
        selected += [p for p in (run / "native/runs").rglob("*")
                     if p.is_file() and p.suffix in {".json", ".log", ".jsonl"}]
        for path in sorted(set(selected)):
            actual_sha = sha
            if path.name.startswith("delta-suite"):
                actual_sha = handoff["native_source_sha"]
            if path.name.startswith("rollback-delta"):
                actual_sha = handoff["source_sha"]
            add(path, "history/" + run.name + "/" + path.relative_to(run).as_posix(),
                actual_sha, run.name, candidate)
        for name in ("SOURCE_MANIFEST.json", "EXECUTION_INPUT_MANIFEST.json"):
            if not (run / name).is_file():
                raise ValueError("HISTORICAL_IDENTITY_MISSING:" + str(run / name))
    # Keep all original stress samples, including the negative-control observations.
    stress = current / "lock-stress"
    invocation = read(stress / "invocation.json")
    stress_source = invocation["source_commit"]
    before = read(stress / "source-before.json")
    if before != read(stress / "source-after.json"):
        raise ValueError("STRESS_SOURCE_CHANGED_DURING_RUN")
    for name, ref in before.items():
        if {k: file_reference(REPO / name, REPO)[k] for k in ("sha256", "size")} != ref:
            raise ValueError("STRESS_RELEVANT_BYTES_CHANGED:" + name)
    for path in stress.rglob("*"):
        if path.is_file():
            add(path, "lock-stress/" + path.relative_to(stress).as_posix(), stress_source,
                Path(invocation["argv"][-1]).parent.name, None)
            copy(path, "lock-stress/" + path.relative_to(stress).as_posix())
            original = prior / "lock-stress" / path.relative_to(stress)
            if original.is_file():
                if original.read_bytes() != path.read_bytes():
                    raise ValueError("STRESS_ORIGINAL_COPY_MISMATCH")
                origins[str(original.resolve())] = "lock-stress/" + path.relative_to(stress).as_posix()
    for name in ("RUNTIME_MANIFEST.json", "CANDIDATE_BUILD.json", "SURFACE_MATRIX.json",
                 "lock-stress-projection.json", "EXECUTION_HANDOFF.json",
                 "PROTECTED_CONTENT_COMPARISON.json", "PROTECTED_CONTENT_AFTER.json",
                 "EXACT_SETTINGS_RESTORE.json"):
        copy(current / name, name)
        add(current / name, name, handoff["source_sha"], current.name, runtime["candidate_id"])
    for folder in ("execution-inputs", "surface-inventory"):
        for path in (current / folder).rglob("*"):
            if path.is_file() and path.suffix == ".json":
                name = path.relative_to(current).as_posix()
                copy(path, name)
                add(path, name, handoff["source_sha"], current.name, runtime["candidate_id"])
    for component in ("wheel", "bundle", "deployment"):
        ref = runtime[component]
        path = current / ref["path"]
        if file_reference(path, current) != ref:
            raise ValueError("MEASURED_RUNTIME_COMPONENT_CHANGED:" + component)
        copy(path, ref["path"])
        add(path, ref["path"], handoff["source_sha"], current.name, runtime["candidate_id"])
    # An explicit file allowlist prevents venv/state/config backups from entering.
    for run in (prior, native, current):
        sha = read(run / "SOURCE_MANIFEST.json")["source_commit"]
        candidates = [run / "installation/relocated-reinstall.json"]
        for label in ("clean", "relocated path"):
            candidates += [run / "installation" / label / name for name in (
                "clean-install.json", "installed-stdio-smoke.json", "rollback.json",
                "venv.log", "pip.log", "worker.log", "venv.log.process.json",
                "pip.log.process.json", "worker.log.process.json")]
        for path in candidates:
            if path.is_file():
                name = (path.relative_to(current).as_posix() if run == current else
                        "history/" + run.name + "/" + path.relative_to(run).as_posix())
                add(path, name, sha, run.name, None)
                if run == current:
                    copy(path, name)
    intake = current.parent / "intake"
    for name in ("preflight.json", "baseline-finding-reproductions.json",
                 "protected-content-before.json", "package-identity.json"):
        add(intake / name, "history/intake/" + name, None, "intake", None)
    # Build snapshot logs and constraints retain their original runtime identity.
    build = read(current / "CANDIDATE_BUILD.json")
    snapshot = Path(build["snapshot"])
    for name in ("constraints.txt", "input-inventory.json", "build-result.json",
                 "build.log", "constraints.log", "environment.log", "install.log"):
        add(snapshot / name, "history/runtime-build/" + name,
            handoff["source_sha"], current.name, runtime["candidate_id"])

    # Follow explicit immutable stage dependencies; private paths remain context only.
    for name, path in list(sources.items()):
        if path.suffix != ".json":
            continue
        value = read(path)
        if not isinstance(value, dict) or not value.get("stage"):
            continue
        for ref in value.get("dependencies", []):
            if not isinstance(ref, dict) or not ref.get("path"):
                continue
            stage_root = native / "native/runs" / value["run_id"]
            dependency = (stage_root / ref["path"]).resolve(strict=True)
            exported = origins.get(str(dependency))
            if not exported or file_reference(dependency, stage_root) != {
                    k: ref[k] for k in ("path", "size", "sha256")}:
                raise ValueError("HISTORICAL_STAGE_DEPENDENCY_MISSING_OR_CHANGED:" + str(dependency))
            dependencies.setdefault(name, []).append(exported)

    write(root / "SOURCE_MANIFEST.json", source)
    original_source = read(current / "SOURCE_MANIFEST.json")
    original_by_name = {r["path"]: r for r in original_source["files"]}
    actual_by_name = {r["path"]: r for r in source["files"]}
    changed = sorted(n for n in original_by_name.keys() | actual_by_name.keys()
                     if original_by_name.get(n) != actual_by_name.get(n))
    external = [file_reference(root / "surface-inventory/SURFACE_MATRIX.json", root)]
    external += [file_reference(p, root) for p in sorted((root / "execution-inputs").glob("*.json"))]
    write(root / "EXECUTION_INPUT_MANIFEST.json", execution_inputs(source, external))
    identity = dict(delivery_source_commit=source["source_commit"],
                    installed_runtime_source_commit=runtime["source_commit"],
                    runtime_candidate_id=runtime["candidate_id"],
                    changed_paths_since_installed_source=changed,
                    packaging_only_equivalence=False,
                    execution_input_equivalence=False,
                    installed_wheel_rebuilt=False, final_source_native_executed=False,
                    reason="Delivery helpers are executable changes, not generated-report-only changes. "
                           "Installed wheel and its old source/input identities are preserved, not relabelled.")
    identity["installed_source_manifest"] = dict(file_reference(current / "SOURCE_MANIFEST.json", current),
        path="history/" + current.name + "/SOURCE_MANIFEST.json")
    identity["installed_execution_inputs_manifest"] = dict(file_reference(current / "EXECUTION_INPUT_MANIFEST.json", current),
        path="history/" + current.name + "/EXECUTION_INPUT_MANIFEST.json")
    write(root / "DELIVERY_IDENTITY.json", identity)
    # These full task assessments describe the original obligations, not just F09.
    assessments = [
        ("F00", "IMPLEMENTED", "PASS", "Baseline, scope union and protected-state preservation recorded."),
        ("F01", "IMPLEMENTED", "NOT_RUN", "Strict evidence/host wiring exists; authenticated current native integration remains unrun."),
        ("F02", "IMPLEMENTED", "NOT_RUN", "Driver/lifecycle/orphan code and offline history retained; required native ownership journey unverified."),
        ("F03", "PARTIAL", "NOT_RUN", "Installed runtime sealed at prior source; delivery source differs in executable helpers, so same-candidate equivalence is not claimed."),
        ("F04", "IMPLEMENTED", "NOT_RUN", "Raw/fidelity reopen and geometry code exists; required native garment/readback packets absent."),
        ("F05", "PARTIAL", "NOT_RUN", "Offline fault/reconciliation wiring exists; installed mutation restart/disconnect journey lacks native proof."),
        ("F06", "PARTIAL", "NOT_RUN", "Mandatory dimension edit lacks reviewed binding/readback (PATTERN_DIMENSION_EDIT_REVIEWED_BINDING_AND_READBACK); full animation and retopology observers unresolved; simulation settling unqualified. All mandatory surface journeys remain required."),
        ("F07", "IMPLEMENTED", "PASS", "100 measured stress runs, raw negative controls and relevant-byte projection preserved; not reexecuted."),
        ("F08", "PARTIAL", "NOT_RUN", "Actual clean/relocated wheel+stdio and sandbox rollback passed at runtime source; native read/plan/job missing."),
        ("F09", "PARTIAL", "NOT_RUN", "Bounded local delivery produced; full product closure remains open with exact original denominators."),
    ]
    tasks = []
    for task, implementation, verification, reason in assessments:
        refs = [file_reference(root / "EXECUTION_HANDOFF.json", root),
                file_reference(root / "DELIVERY_IDENTITY.json", root)]
        if task == "F07":
            refs += [file_reference(root / "lock-stress/summary.json", root),
                     file_reference(root / "lock-stress-projection.json", root)]
        if task == "F00":
            refs += [file_reference(root / "PROTECTED_CONTENT_COMPARISON.json", root)]
        tasks.append(dict(id=task, implementation=implementation, verification=verification,
                          evidence=refs, reason=reason, native_executed_now=False))
    write(root / "task_results.json", tasks)
    historical_suite = read(prior / "suite.json")
    suite_ref = dict(file_reference(prior / "suite.json", prior),
                     path="history/" + prior.name + "/suite.json")
    history_summary = dict(full_suite_source_commit=handoff["full_suite_source_sha"],
        full_suite=suite_ref, full_suite_counts=dict(Counter(historical_suite["outcomes"].values())),
        failure_delta_source_commit=handoff["native_source_sha"],
        rollback_delta_source_commit=handoff["source_sha"], full_suite_rerun=False,
        native_source_commit=handoff["native_source_sha"], native_status=handoff["native_status"],
        native_case_packets=0, native_executed_now=False,
        stress_source_commit=stress_source, stress_reexecuted=False,
        history_is_final_source_verification=False, ruff_status=handoff["ruff_status"],
        ruff_errors_at_full_suite_source=handoff["ruff_errors_at_full_suite_source"])
    write(root / "HISTORY_SUMMARY.json", history_summary)
    session = current.parent / "f09-local-session"
    if session.is_dir():
        for path in session.iterdir():
            if path.is_file() and path.suffix in {".json", ".log"}:
                add(path, "history/f09-local-session/" + path.name, None, "f09-local-session", None)
    write(root / "EXPORT_POLICY.json", dict(
        raw_bytes_rewritten=False,
        excluded_categories=["native/private", "installation venv/state/authority",
                             "config backups", "private keys", "live tokens", "auth databases"],
        private_paths_in_raw_receipts="historical context only, never dereferenced for verification",
        signed_native_case_packets_exported=0,
        authenticity_reverified_on_original_host=False))
    excluded = []
    for run in (prior, native, current):
        private_roots = [run / "native/private"]
        for label in ("clean", "relocated path"):
            private_roots += [run / "installation" / label / name
                             for name in ("authority", "candidate/states", "rollback-sandbox")]
            private_roots += list((run / "installation" / label / "candidate/deployments").glob("*/backup"))
        for private_root in private_roots:
            if private_root.is_dir():
                for path in private_root.rglob("*"):
                    if path.is_file() and (path.suffix.lower() in {".bin", ".db", ".sqlite", ".key", ".pem"}
                                          or "backup" in path.parts or "rollback-sandbox" in path.parts):
                        excluded.append(dict(original_path=str(path),
                            **{k: v for k, v in file_reference(path, private_root).items() if k != "path"},
                            reason="private state or configuration backup; never exported"))
    write(root / "EXCLUDED_PRIVATE_FILES.json", dict(files=excluded, raw_bytes_exported=False))
    install = root / "portable-install"
    install.mkdir()
    for path, name in ((snapshot / "constraints.txt", "constraints.txt"),
                       (REPO / "uv.lock", "uv.lock"),
                       (current / runtime["bundle"]["path"], "candidate-bundle.zip"),
                       (current / "execution-inputs/bindings.json", "bindings.json"),
                       (current / "execution-inputs/domain-profiles.json", "domain-profiles.json"),
                       (REPO / "scripts/install_delivered_candidate.py", "install_candidate.py")):
        shutil.copyfile(path, install / name)
    write(install / "INSTALL_IDENTITY.json", dict(runtime_source_commit=runtime["source_commit"],
        candidate_id=runtime["candidate_id"], wheel=runtime["wheel"],
        files=[file_reference(p, install) for p in sorted(install.iterdir())],
        relocation_requires_new_deployment=True, register=False, native_verified=False))
    instructions = """# Local installation recipe (not an MD/native execution result)

From the extracted delivery folder, with Python 3.12 and uv available:

```powershell
python install/install_candidate.py --destination D:/MarvD-new-local-candidate
```

The destination must be new. The recipe installs the delivered 70c52d0 wheel with
the exported pinned constraints and regenerates local deployment/authority/secret
paths through installed `marvd_mcp.install_v3.shadow_install(register=False)`.
Dependencies require network/cache access; this ZIP is not an offline wheelhouse.
No MD launch, plugin registration, default change or native call occurs in the recipe.
The bundled plugin ZIP is the measured original, for integrity and code inspection;
do not use its historical authority paths as a live deployment. The new deployment
is a distinct unqualified tuple. Local secrets remain solely in the new destination.

Existing successful clean/relocated install, stdio and sandbox rollback evidence is
under evidence/installation. This delivery did not repeat those unchanged checks.
Native read, F05 plan/job/disconnect and full native qualification remain NOT_RUN.

Rollback: the recipe registers nothing. After stopping any explicitly started child,
remove only the chosen new destination. Never remove canonical D:/MarvD or reuse a
live registration receipt. Historical native rollback and exact settings restoration
receipts are in evidence/history and evidence/EXACT_SETTINGS_RESTORE.json; private
state is retained on the original host and deliberately excluded from this ZIP.
"""
    (root / "INSTALL.md").write_text(instructions, encoding="utf-8")
    markdown = ("\n## Bounded F09 local delivery\n\n" +
        f"Delivery source: `{source['source_commit']}`. Installed wheel source: `{runtime['source_commit']}`.\n\n" +
        "Executable helper differences are recorded in DELIVERY_IDENTITY.json; packaging-only equivalence is false. "
        "No final-source full suite or native execution is claimed. Original suite: 1274 pass, 4 fail, 1 skip; "
        "four failure deltas passed at 0f257c3, rollback five-case delta passed at 70c52d0. Ruff: 3354 errors at prior source.\n\n"
        "Mandatory pattern dimension edit lacks reviewed native binding and fresh readback "
        "(PATTERN_DIMENSION_EDIT_REVIEWED_BINDING_AND_READBACK). "
        "Full retopology observer is unavailable (FINAL_REVIEWED_RETOPOLOGY_OBSERVER_UNAVAILABLE); "
        "full animation delegates to an unconfigured domain factory "
        "(FINAL_ANIMATION_DELEGATES_TO_UNCONFIGURED_DOMAIN_FACTORY). "
        "Simulation start/settle/stop lacks a qualified physical-settling observer "
        "(PHYSICAL_SETTLING_OBSERVER_UNQUALIFIED / SIMULATION_SETTLING_NOT_OBSERVED). "
        "Prior-source bootstrap stopped with UI_WORKER_TIMEOUT/BOOTSTRAP_NOT_VERIFIED; authenticated native case packets: 0. "
        "FC64, RW60 and all dynamic surface requirements remain in scope. Product_ready=false.\n\n"
        "Fresh ZIP extraction, byte closure and patch application certify the local delivery artifact only. "
        "See INSTALL.md for installation and rollback. No push, merge or default configuration change was performed by F09. "
        "F09 packaging performed no additional MD/UI/native runs; the prior native bootstrap attempt and cleanup history are preserved above.\n")
    (root / "UPDATED_README.md").write_text("# Honest F09 local delivery\n" + markdown, encoding="utf-8")
    return dict(sources=sources, metadata=metadata, origins=origins, dependencies=dependencies,
                markdown=markdown, report_fields=dict(
                    suite={**historical_suite, "source_commit": handoff["full_suite_source_sha"],
                           "execution_origin": "recorded_replay", "final_source_verification": False,
                           "evidence": [suite_ref]},
                    history=history_summary, identity=identity, native_executed_now=False,
                    open_defects=[dict(id="DIMENSION-EDIT", severity="P1", status="open",
                        reason="PATTERN_DIMENSION_EDIT_REVIEWED_BINDING_AND_READBACK: mandatory pattern dimension mutation and native readback have no reviewed binding.",
                        source_path="src/marvd_mcp/workflows/final_scenarios.py", required=True),
                        dict(id="RETOPO-OBSERVER", severity="P1", status="open",
                        reason="FINAL_REVIEWED_RETOPOLOGY_OBSERVER_UNAVAILABLE: full retopology observer remains unavailable; no authenticated domain result."),
                        dict(id="NATIVE-BOOTSTRAP", severity="P1", status="open",
                        reason="Prior source bootstrap failed UI_WORKER_TIMEOUT; zero authenticated native case packets."),
                        dict(id="FINAL-SOURCE-QUALIFICATION", severity="P1", status="open",
                        reason="Final delivery source has executable helper changes; full suite/native not rerun and old wheel not relabelled.")],
                    execution_origin="recorded_replay",
                    local_delivery_scope="F09 artifacts only; full F00-F09 obligations retained"))


def bind_history_index(root, index, history):
    """Use actual original paths/identities, not the packaging run as execution origin."""
    for entry in index["files"]:
        entry.setdefault("role", "delivery_evidence")
        entry.setdefault("case_id", None)
        entry.update(history["metadata"].get(entry["path"], {}))
        if entry.get("original_sha256", entry["sha256"]) != entry["sha256"]:
            raise ValueError("HISTORICAL_EVIDENCE_CHANGED_DURING_EXPORT:" + entry["path"])
    index["original_path_map"].update(history["origins"])
    index["native_authenticity_claimed"] = False
    # This newly generated export index has not yet been sealed into any report.
    (root / "portable-evidence/EVIDENCE_INDEX.json").write_text(
        json.dumps(index, indent=2, ensure_ascii=False), encoding="utf-8")

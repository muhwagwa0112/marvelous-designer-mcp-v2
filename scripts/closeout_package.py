"""Checkpoint packaging; legacy aggregation is diagnostic, never release authority."""

from __future__ import annotations

import copy
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from marvd_mcp.qualification.closeout_report import evaluate_closeout, render_report
from marvd_mcp.qualification.evidence_export import (
    contained_file,
    context_input_closure,
    export_evidence,
    verify_index,
)
from marvd_mcp.qualification.source_identity import (
    file_reference,
    require_same_content,
    source_manifest,
)
from scripts.closeout_common import (
    BASELINE,
    PACKAGE_ID,
    REPO,
    SPEC,
    cases_from_suite,
    command,
    read,
    write,
)
from scripts.closeout_sealed_inputs import require_public_fixture_sources, sealed_input_sources


def checkpoint_gate(report):
    """Aggregate real evidence for readiness; the artifact kind never decides it.

    product_ready is the locally computed raw-evidence aggregation, not a fixed
    NOT_READY and not an external-signer requirement. The artifact stays a
    checkpoint: it never claims remote publication or a production cutover.
    """
    diagnostic = evaluate_closeout(report)
    report["legacy_closeout_diagnostic"] = diagnostic
    ready = bool(diagnostic["product_ready"])
    report.update(
        artifact_kind="checkpoint",
        goal_status="ACTIVE",
        product_ready=ready,
        completion_authority="local_evidence_aggregation",
    )
    report["axes"]["product_ready"] = ready
    report["gate"] = {
        "product_ready": ready,
        "reasons": [*diagnostic["reasons"], "CHECKPOINT_NOT_RELEASE"],
        "counts": diagnostic["counts"],
    }


def checkpoint_markdown(report):
    state = "READY" if report.get("product_ready") else "NOT_READY"
    return (
        "# 체크포인트 — 제품 릴리스 아님\n\n"
        f"artifact_kind=checkpoint; 준비 상태: {state}. "
        "준비 판정은 이 run의 로컬 원시 증거 집계 결과이며, "
        "legacy helper 결과는 진단 전용입니다.\n\n" + render_report(report)
    )


def suite_report_fields(root, history, fc, rw):
    """Choose the real suite/proof before mapping rows or computing completeness."""
    if history:
        suite = history["report_fields"]["suite"]
        proof = suite["evidence"][0]
        name = proof["path"]
        if (
            "\\" in name
            or ":" in name
            or name.startswith("/")
            or any(part in {"", ".", ".."} for part in name.split("/"))
        ):
            raise ValueError("SUITE_EVIDENCE_PATH_INVALID")
        source = history["sources"][name]
        actual = file_reference(source, source.parent)
        if any(actual[key] != proof[key] for key in ("sha256", "size")):
            raise ValueError("SUITE_EVIDENCE_CHANGED")
        # Report validators resolve refs under the output root before ZIP creation.
        target = root / name
        if not target.resolve().is_relative_to(root.resolve()):
            raise ValueError("SUITE_EVIDENCE_PATH_ESCAPE")
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            with target.open("xb") as stream:
                stream.write(source.read_bytes())
        if file_reference(contained_file(root, name), root) != proof:
            raise ValueError("SUITE_EVIDENCE_COPY_CHANGED")
    else:
        suite = read(root / "suite.json") if (root / "suite.json").exists() else {}
        proof = file_reference(root / "suite.json", root) if suite else None
    rows = {
        "suite": suite,
        "cases": cases_from_suite(fc, suite, proof),
        "existing_rw_cases": cases_from_suite(rw, suite, proof),
    }
    if history:
        for row in rows["cases"] + rows["existing_rw_cases"]:
            row.update(
                source_commit=suite["source_commit"],
                final_source_verification=suite["final_source_verification"],
            )
    return rows, proof


def package(args):
    """Legacy package action is an alias for checkpoint, including its non-ready exit."""
    root = args.output_root
    history = None
    if getattr(args, "history_handoff", None):
        from scripts.closeout_history import prepare_history

        history = prepare_history(
            root,
            args.history_handoff,
            candidate_root=args.candidate_root,
            extra_public_history=args.extra_public_history,
        )
        args.task_results = root / "task_results.json"
        if not args.work_order_root:
            raise ValueError("WORK_ORDER_ROOT_REQUIRED_FOR_HISTORY_DELIVERY")
        helper = args.work_order_root.resolve(strict=True)
        checked = command(
            root,
            "work-order-integrity",
            [
                sys.executable,
                "-B",
                str(helper / "scripts/verify_package.py"),
                "--root",
                str(helper),
            ],
        )
        if checked["returncode"] != 0:
            raise ValueError("WORK_ORDER_HELPER_PACKAGE_INVALID")
        for path in helper.rglob("*"):
            if path.is_file():
                name = "work-order/" + path.relative_to(helper).as_posix()
                history["sources"][name] = path
                history["origins"][str(path)] = name
    require_same_content(read(root / "SOURCE_MANIFEST.json"), source_manifest(REPO))
    tasks = (
        read(args.task_results)
        if args.task_results
        else [
            {
                "id": f"F{i:02}",
                "implementation": "PARTIAL",
                "verification": "NOT_RUN",
                "evidence": [],
            }
            for i in range(10)
        ]
    )
    fc = read(SPEC / "ACCEPTANCE_CASES.json")["cases"]
    rw = read(REPO / "docs/remaining_work_20260923/ACCEPTANCE_CASES.json")["cases"]
    suite_fields, proof = suite_report_fields(root, history, fc, rw)
    suite = suite_fields["suite"]
    report = {
        "schema_version": 1,
        "package_id": PACKAGE_ID,
        "baseline_sha": BASELINE,
        "source_commit": read(root / "SOURCE_MANIFEST.json")["source_commit"],
        "task_results": tasks,
        **suite_fields,
        "required_surface": [],
        "open_defects": [],
        "production": "not_touched",
        "remote_push_performed": False,
        "main_changed": False,
        "default_changed": False,
        "axes": {
            "implementation_complete": all(t["implementation"] == "IMPLEMENTED" for t in tasks),
            "offline_verified": False,
            "native_verified": False,
            "evidence_verified": False,
            "surface_verified": False,
            "delivery_verified": False,
            "product_ready": False,
        },
    }
    if history:
        report.update(history["report_fields"])
        report.update(suite_fields)
    for row in report["cases"]:
        if row["id"] == "FC-064":
            row.update(status="NOT_RUN", reason="Actual final payload readback is pending")
    build_path = root / "CANDIDATE_BUILD.json"
    if build_path.is_file():
        for row in read(build_path).get("policy_unresolved", []):
            report["open_defects"].append(
                {
                    "id": "POLICY-" + str(row.get("id", row.get("domain", "unknown"))),
                    "severity": "P1" if row.get("required", True) else "P2",
                    "status": "open",
                    "category": "unresolved_runtime_contract",
                    "reason": row.get(
                        "reason_code", "Required runtime contract remains unqualified"
                    ),
                    "detail": row,
                }
            )
    for key, name in (
        ("source_manifest", "SOURCE_MANIFEST.json"),
        ("execution_inputs_manifest", "EXECUTION_INPUT_MANIFEST.json"),
        ("runtime_manifest", "RUNTIME_MANIFEST.json"),
        ("evidence_index", "EVIDENCE_INDEX.json"),
        ("surface_matrix", "SURFACE_MATRIX.json"),
    ):
        report[key] = file_reference(root / name, root) if (root / name).is_file() else None
    runtime_path = (
        root / "NATIVE_RUNTIME_MANIFEST.json"
        if (root / "NATIVE_RUNTIME_MANIFEST.json").is_file()
        else root / "RUNTIME_MANIFEST.json"
    )
    if runtime_path.is_file():
        report["runtime_manifest"] = file_reference(runtime_path, root)
    if report["surface_matrix"]:
        from marvd_mcp.qualification.surface_scope import validate_matrix

        reference = root / "surface-inventory/SURFACE_MATRIX.json"
        pinned = next(
            (
                item
                for item in read(root / "EXECUTION_INPUT_MANIFEST.json")["files"]
                if item["path"] == "surface-inventory/SURFACE_MATRIX.json"
            ),
            None,
        )
        if pinned != file_reference(reference, root):
            raise ValueError("SURFACE_DENOMINATOR_CHANGED_AFTER_SEAL")
        current_matrix = read(root / "SURFACE_MATRIX.json")
        problems = validate_matrix(current_matrix, read(reference))
        if not problems["accepted"]:
            raise ValueError("SURFACE_SCOPE_CHANGED:" + str(problems))
        report["required_surface"] = current_matrix["rows"]
    overrides = {}
    protected_before_path = (
        REPO / "artifacts/md-mcp-final-20260926/intake/protected-content-before.json"
    )
    if protected_before_path.is_file():
        from marvd_mcp.qualification.protected_state import (
            compare_protected_state,
            observe_protected_state,
        )

        before = read(protected_before_path)
        common = subprocess.check_output(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=REPO, text=True
        ).strip()
        after = observe_protected_state(
            REPO, Path(common).parent, [Path(p) for p in before["configuration_hashes"]]
        )
        preservation = compare_protected_state(before, after)
        write(
            root / "protected-state-result.json",
            {"before": before, "after": after, "comparison": preservation},
        )
        report["main_changed"] = preservation["main_changed"]
        report["default_changed"] = preservation["configuration_changed"]
        compatible = (
            subprocess.run(
                ["git", "merge-base", "--is-ancestor", BASELINE, "HEAD"],
                cwd=REPO,
                capture_output=True,
            ).returncode
            == 0
        )
        for case_id in ("FC-001", "FC-004"):
            overrides[case_id] = {
                "id": case_id,
                "status": "PASS" if preservation["unchanged"] and compatible else "FAIL",
                "evidence": [file_reference(root / "protected-state-result.json", root)],
                "reason": "Canonical bytes, main, remote refs and settings observed before/after",
            }
    if (root / "lock-stress-projection.json").is_file():
        projected = read(root / "lock-stress-projection.json")
        if (
            projected.get("relevant_source_projection_verified") is True
            and projected.get("samples") == 100
        ):
            for case_id in projected["cases"]:
                overrides[case_id] = {
                    "id": case_id,
                    "status": "PASS",
                    "evidence": [
                        file_reference(root / "lock-stress/summary.json", root),
                        file_reference(root / "lock-stress-projection.json", root),
                    ],
                    "reason": "100 measured independent samples; relevant source bytes unchanged",
                }
    if (root / "native-stop.json").is_file():
        stopped = read(root / "native-stop.json")
        if stopped.get("status") in {
            "NOT_RUN_PROTECTED_STATE",
            "NOT_RUN_AUTH",
            "NOT_RUN_ENVIRONMENT",
        }:
            for case in fc:
                if case["level"] == "native":
                    overrides[case["id"]] = {
                        "id": case["id"],
                        "status": stopped["status"],
                        "evidence": [file_reference(root / "native-stop.json", root)],
                        "reason": stopped["reason"],
                    }
    install_result = root / "installation/relocated-reinstall.json"
    if install_result.is_file():
        from marvd_mcp.qualification.runtime_tuple import validate_runtime_tuple

        actual_install_root = (
            args.candidate_root.resolve()
            if getattr(args, "candidate_root", None)
            else args.history_handoff.resolve().parent
            if history
            else root
        )
        observed_tuple = validate_runtime_tuple(
            actual_install_root, expected_source=source_manifest(REPO)
        )
        # Retained venv/sidecar bytes are inspected on the original host, not
        # copied into the public package. Their hashes are observations, not
        # a declaration that private files are portable evidence dependencies.
        tuple_readback = {k: v for k, v in observed_tuple.items() if k != "evidence"}
        tuple_readback.update(
            observed_run_root=str(actual_install_root),
            observed_input_hashes=observed_tuple["evidence"],
            portable_scope=(
                "Public record integrity only; original installed-tree inspection is not rerun by "
                "portable validation"
            ),
        )
        write(root / "RUNTIME_TUPLE_READBACK.json", tuple_readback)
        overrides["FC-029"] = {
            "id": "FC-029",
            "status": {"PASS": "PASS", "FAIL": "FAIL", "UNQUALIFIED": "NOT_RUN"}[
                observed_tuple["status"]
            ],
            "evidence": [file_reference(root / "RUNTIME_TUPLE_READBACK.json", root)],
            "reason": observed_tuple.get("reason")
            or (
                "Current sealed components and actual retained installed-import receipts "
                "cross-checked; no live MD claim"
            ),
        }
        installed = read(install_result)
        if (
            installed.get("status") == "passed"
            and len(installed.get("installs", [])) == 2
            and all(item.get("production_unchanged") is True for item in installed["installs"])
        ):
            for case_id in ("FC-057", "FC-060"):
                overrides[case_id] = {
                    "id": case_id,
                    "status": "PASS",
                    "evidence": [file_reference(install_result, root)],
                    "reason": "Actual clean/relocated installation and stdio; native read separate",
                }
    if (root / "SURFACE_MATRIX.json").is_file():
        matrix = read(root / "SURFACE_MATRIX.json")
        if matrix.get("rows"):
            for case_id in ("FC-002", "FC-047", "FC-048"):
                overrides[case_id] = {
                    "id": case_id,
                    "status": "PASS" if matrix["scope_delta"]["accepted"] else "FAIL",
                    "evidence": [file_reference(root / "SURFACE_MATRIX.json", root)],
                    "reason": "Actual registered tool/profile/original requirement union inventory",
                }
    baseline_repro = (
        REPO / "artifacts/md-mcp-final-20260926/intake/baseline-finding-reproductions.json"
    )
    native_regressions = [
        node
        for node in suite.get("selected_nodeids", [])
        if node.startswith("tests/test_final_native_evidence.py::")
    ]
    if baseline_repro.is_file() and native_regressions:
        copied = root / "baseline-finding-reproductions.json"
        shutil.copyfile(baseline_repro, copied)
        original = read(copied)
        valid = (
            original["source_git_blob_sha1"] == "0e9b09074da3118d62db3f2b2cfbe39f5d2ea159"
            and original["invalid_records_accepted"] == 5
            and all(suite["outcomes"].get(n) == "passed" for n in native_regressions)
        )
        overrides["FC-003"] = {
            "id": "FC-003",
            "status": "PASS" if valid else "FAIL",
            "evidence": [file_reference(copied, root), proof],
            "reason": "Pinned baseline defects reproduced and integrated regressions executed",
        }
    report["cases"] = [overrides.get(row["id"], row) for row in report["cases"]]
    native_admitted = False
    native_errors = []
    native_sources, native_dependencies, native_runs = {}, {}, []
    from marvd_mcp.qualification.closeout_native import (
        admit_native_result,
        merge_case_results,
        native_record_locations,
        project_shared_requirements,
    )

    for location in native_record_locations(root):
        try:
            native, measured = admit_native_result(
                root, location, read(root / "SOURCE_MANIFEST.json"), read(runtime_path)
            )
        except (ValueError, OSError, KeyError, TypeError) as error:
            failure = {
                "id": "NATIVE-ADMISSION-" + str(len(native_errors) + 1),
                "severity": "P0",
                "status": "open",
                "reason": str(error),
                "phase": location.get("phase"),
                "packet": location["native_run_path"],
            }
            native_errors.append(failure)
            report["open_defects"].append(failure)
            continue
        report["existing_rw_cases"] = merge_case_results(report["existing_rw_cases"], measured)
        shared = project_shared_requirements(native, measured[0]["evidence"][0])
        report["cases"] = merge_case_results(report["cases"], shared)
        native_admitted = native.authenticity_reverified_on_original_host
        packet = Path(location["native_run_path"]).resolve(strict=True)
        native_root = Path(location["export_root"]).resolve(strict=True)
        prefix = native_root.relative_to(root).as_posix()
        prefix = "" if prefix == "." else prefix
        packet_name = packet.relative_to(root).as_posix()
        native_sources[packet_name] = packet
        native_dependencies[packet_name] = []
        context_ref = native["validation_context_ref"]
        context_path = native_root / context_ref["path"]
        context_name = context_path.relative_to(root).as_posix()
        native_sources[context_name] = context_path
        native_dependencies[packet_name].append(context_name)
        input_sources, input_dependencies, input_roots = context_input_closure(
            read(context_path), allowed_root=root
        )
        native_sources.update(input_sources)
        native_dependencies.update(input_dependencies)
        native_dependencies[context_name] = input_roots
        for case in native["cases"]:
            for ref in case["evidence"]:
                source = native_root / ref["path"]
                name = source.relative_to(root).as_posix()
                native_sources[name] = source
                native_dependencies[name] = [
                    (native_root / child).relative_to(root).as_posix()
                    for child in ref["dependencies"]
                ]
                native_dependencies[packet_name].append(name)
        native_runs.append(
            {
                "path": packet_name,
                "export_root": prefix,
                **{
                    key: native[key]
                    for key in (
                        "run_id",
                        "candidate_id",
                        "source_commit",
                        "source_content_manifest_sha256",
                        "execution_inputs_sha256",
                    )
                },
            }
        )
    # Verify exported bytes independently of the original locations. Authentication
    # is recorded by the native validator, never inferred from these hashes.
    surface_sources, surface_dependencies = {}, {}
    if report["surface_matrix"]:
        from scripts.closeout_surface_report import collect_surface_report

        try:
            surface_cases, projected, surface_sources, surface_dependencies, gap = (
                collect_surface_report(root, read(root / "SURFACE_MATRIX.json"))
            )
            report["cases"] = merge_case_results(report["cases"], surface_cases)
            write(root / "SURFACE_MATRIX.verified.json", projected)
            report["surface_matrix"] = file_reference(root / "SURFACE_MATRIX.verified.json", root)
            report["required_surface"] = projected["rows"]
            if gap:
                report["open_defects"].append(
                    {"id": "SURFACE-PROOF", "severity": "P1", "status": "open", "reason": gap}
                )
        except (ValueError, OSError, KeyError, TypeError) as error:
            report["open_defects"].append(
                {
                    "id": "SURFACE-ADMISSION",
                    "severity": "P1",
                    "status": "open",
                    "reason": str(error),
                }
            )
    evidence_sources = {
        p.relative_to(root).as_posix(): p
        for p in root.glob("*.json")
        if p.name not in {"EVIDENCE_INDEX.json", "FINAL_REPORT.json"}
    }
    evidence_sources.update(
        {
            p.relative_to(root).as_posix(): p
            for p in (root / "commands").rglob("*")
            if p.is_file() and p.suffix in {".json", ".log"}
        }
    )
    if (root / "suite.xml").is_file():
        evidence_sources["suite.xml"] = root / "suite.xml"
    evidence_sources.update(native_sources)
    evidence_sources.update(surface_sources)
    native_dependencies.update(surface_dependencies)
    if history:
        evidence_sources.update(history["sources"])
        native_dependencies.update(history["dependencies"])
    if runtime_path.is_file():
        for name in ("wheel", "bundle", "deployment"):
            ref = read(runtime_path)[name]
            source = root / ref["path"]
            if file_reference(source, root) != ref:
                raise ValueError("RUNTIME_COMPONENT_CHANGED:" + name)
            evidence_sources[ref["path"]] = source
    evidence_sources.update(sealed_input_sources(root))
    for base in (root / "lock-stress",):
        if base.exists():
            evidence_sources.update(
                {p.relative_to(root).as_posix(): p for p in base.rglob("*") if p.is_file()}
            )
    if install_result.is_file():
        evidence_sources[install_result.relative_to(root).as_posix()] = install_result
        for label in ("clean", "relocated path"):
            for name in (
                "clean-install.json",
                "installed-stdio-smoke.json",
                "rollback.json",
                "venv.log",
                "pip.log",
                "worker.log",
            ):
                path = root / "installation" / label / name
                if path.is_file():
                    evidence_sources[path.relative_to(root).as_posix()] = path
    require_public_fixture_sources(evidence_sources)
    index = export_evidence(
        sources=evidence_sources,
        dependencies=native_dependencies,
        native_runs=native_runs,
        destination=root / "portable-evidence",
        run_id=root.name,
        candidate_id=(
            read(runtime_path).get("candidate_id", "unsealed")
            if runtime_path.is_file()
            else "unsealed"
        ),
    )
    if history:
        from scripts.closeout_history import bind_history_index

        bind_history_index(root, index, history)
    write(root / "PAYLOAD_EVIDENCE_INDEX.json", index)
    report["evidence_index"] = file_reference(root / "PAYLOAD_EVIDENCE_INDEX.json", root)
    shutil.copytree(root / "portable-evidence", root / "relocated-evidence")
    isolated = command(
        root,
        "portable-evidence-readback",
        [
            sys.executable,
            "-I",
            str(REPO / "scripts/verify_portable_evidence.py"),
            "--root",
            str(root / "relocated-evidence"),
            "--blocked-root",
            str(root),
        ],
    )
    if isolated["returncode"] != 0:
        raise ValueError("PORTABLE_EVIDENCE_REQUIRES_ORIGINAL_PATH_OR_IS_INVALID")
    portable_result = read(root / isolated["stdout"]["path"])
    write(root / "relocated-evidence-result.json", portable_result)
    report["portable_integrity"] = portable_result
    fc_by_id = {r["id"]: r for r in report["cases"]}
    rw_by_id = {r["id"]: r for r in report["existing_rw_cases"]}

    def all_pass(ids, rows):
        return bool(ids) and all(rows[i]["status"] == "PASS" for i in ids)

    offline_fc = [r["id"] for r in fc if r["level"] == "offline"]
    offline_rw = [r["id"] for r in rw if r["level"] == "targeted_offline"]
    native_fc = [r["id"] for r in fc if r["level"] == "native"]
    suite_complete = (
        bool(suite.get("selected_nodeids"))
        and not suite.get("collection_errors")
        and set(suite.get("selected_nodeids", [])) == set(suite.get("outcomes", {}))
        and suite.get("returncode") == 0
        and (not history or suite.get("final_source_verification") is True)
    )
    report["axes"].update(
        offline_verified=suite_complete
        and all_pass(offline_fc, fc_by_id)
        and all_pass(offline_rw, rw_by_id),
        native_verified=native_admitted and not native_errors and all_pass(native_fc, fc_by_id),
        evidence_verified=native_admitted
        and not native_errors
        and portable_result["integrity_verified"]
        and portable_result["native_dependency_graphs_checked"] == len(native_runs) > 0
        and report["runtime_manifest"] is not None,
        surface_verified=bool(report["required_surface"])
        and all(
            r["verification"] == "PASS" and bool(r["evidence"])
            for r in report["required_surface"]
            if r["required"]
        ),
        delivery_verified=all_pass(["FC-057", "FC-058", "FC-059", "FC-060", "FC-064"], fc_by_id),
    )
    checkpoint_gate(report)
    write(root / "PRE_PACKAGE_REPORT.json", report)
    (root / "PRE_PACKAGE_REPORT.md").write_text(checkpoint_markdown(report), encoding="utf-8")
    patch = subprocess.check_output(["git", "diff", "--binary", BASELINE, "HEAD"], cwd=REPO)
    from scripts.closeout_export_policy import export_source_manifest, inspect_archive, private_name

    changed_paths = subprocess.check_output(
        ["git", "diff", "--name-only", BASELINE, "HEAD"], cwd=REPO, text=True
    ).splitlines()
    if any(private_name(name) for name in changed_paths):
        raise ValueError("PRIVATE_FILE_IN_SOURCE_PATCH")
    (root / "changes.patch").write_bytes(patch)
    distributable_source = export_source_manifest(read(root / "SOURCE_MANIFEST.json"))
    write(root / "SOURCE_EXPORT_MANIFEST.json", distributable_source)
    delivery = root / "delivery"
    delivery.mkdir(exist_ok=False)
    archive_path = delivery / "Marvelous_Designer_MCP_Checkpoint.payload.checkpoint.zip"
    install_archive = None
    if history:
        install_archive = delivery / "Marvelous_Designer_MCP_Local_Install.checkpoint.zip"
        with zipfile.ZipFile(install_archive, "x", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted((root / "portable-install").rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(root / "portable-install").as_posix())
            wheel = root / read(root / "RUNTIME_MANIFEST.json")["wheel"]["path"]
            archive.write(wheel, wheel.name)
            archive.write(root / "INSTALL.md", "INSTALL.md")
    # Explicit exports only: never sweep state roots, private keys, config backups or DBs.
    exports = [
        root / name
        for name in (
            "PRE_PACKAGE_REPORT.json",
            "PRE_PACKAGE_REPORT.md",
            "changes.patch",
            "SOURCE_MANIFEST.json",
            "SOURCE_EXPORT_MANIFEST.json",
            "EXECUTION_INPUT_MANIFEST.json",
            "RUNTIME_MANIFEST.json",
            "PAYLOAD_EVIDENCE_INDEX.json",
            "SURFACE_MATRIX.json",
            "suite.json",
            "suite.xml",
        )
        if (root / name).is_file()
    ]
    if history:
        exports += [root / "UPDATED_README.md", root / "INSTALL.md"]
    with zipfile.ZipFile(archive_path, "x", zipfile.ZIP_DEFLATED) as archive:
        for entry in distributable_source["files"]:
            archive.write(REPO / entry["path"], "source/" + entry["path"])
        for path in exports:
            archive.write(path, "evidence/" + path.name)
        for path in sorted((root / "portable-evidence").rglob("*")):
            if path.is_file() and path.name != "EVIDENCE_INDEX.json" and path not in exports:
                name = "evidence/" + path.relative_to(root / "portable-evidence").as_posix()
                if name not in archive.namelist():
                    archive.write(path, name)
        if (root / "CANDIDATE_BUILD.json").is_file():
            build = read(root / "CANDIDATE_BUILD.json")
            archive.write(build["wheel"], "install/" + Path(build["wheel"]).name)
        if history:
            for path in sorted((root / "portable-install").rglob("*")):
                if path.is_file():
                    archive.write(
                        path, "install/" + path.relative_to(root / "portable-install").as_posix()
                    )
            archive.write(root / "UPDATED_README.md", "UPDATED_README.md")
            archive.write(root / "INSTALL.md", "INSTALL.md")
            archive.write(install_archive, "install/" + install_archive.name)
    from marvd_mcp.qualification.delivery_payload import verify_payload

    payload_check = verify_payload(
        repo=REPO,
        archive_path=archive_path,
        destination=delivery / "payload-readback",
        baseline=BASELINE,
        source=distributable_source,
        evidence_index=index,
    )
    write(root / "delivery-readback.json", payload_check)
    delivery_proof = file_reference(root / "delivery-readback.json", root)
    for row in report["cases"]:
        if row["id"] == "FC-064":
            row.update(
                status="PASS",
                evidence=[delivery_proof],
                reason="ZIP payload extracted, closure verified, patch applied to baseline",
            )
    final_index = {
        **index,
        "files": [
            *index["files"],
            {
                **delivery_proof,
                "dependencies": [],
                "run_id": root.name,
                "candidate_id": index["candidate_id"],
            },
        ],
    }
    write(root / "EVIDENCE_INDEX.json", final_index)
    report["evidence_index"] = file_reference(root / "EVIDENCE_INDEX.json", root)
    fc_by_id = {r["id"]: r for r in report["cases"]}
    report["axes"]["offline_verified"] = (
        suite_complete and all_pass(offline_fc, fc_by_id) and all_pass(offline_rw, rw_by_id)
    )
    report["axes"]["delivery_verified"] = all_pass(
        ["FC-057", "FC-058", "FC-059", "FC-060", "FC-064"], fc_by_id
    )
    checkpoint_gate(report)
    write(root / "FINAL_REPORT.json", report)
    (root / "FINAL_REPORT.md").write_text(checkpoint_markdown(report), encoding="utf-8")
    if history:
        with (root / "FINAL_REPORT.md").open("a", encoding="utf-8") as stream:
            stream.write(history["markdown"])
        report["bounded_local_delivery"] = {
            "implementation": "IMPLEMENTED",
            "assurance": "VERIFIED",
            "evidence": [delivery_proof],
            "scope": (
                "ZIP payload extraction, distributable source bytes, evidence closure, baseline "
                "patch application"
            ),
            "full_product_delivery_axis": False,
        }
        # The report is generated here and has not yet been sealed into the final ZIP.
        import json

        (root / "FINAL_REPORT.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    documentation_exports = []
    if history:
        from scripts.closeout_documentation import prepare_documentation

        documentation_exports = prepare_documentation(REPO, root, report)
        doc_proof = file_reference(root / "DOCUMENTATION_READBACK.json", root)
        doc_paths = [*documentation_exports, root / "INSTALL.md"]
        doc_paths += [
            p for p in (root / "commands/documentation-installer-help").rglob("*") if p.is_file()
        ]
        existing = {entry["path"] for entry in final_index["files"]}
        for path in doc_paths:
            ref = file_reference(path, root)
            if ref["path"] not in existing:
                final_index["files"].append(
                    {
                        **ref,
                        "dependencies": [],
                        "run_id": root.name,
                        "candidate_id": index["candidate_id"],
                        "source_commit": report["source_commit"],
                        "role": "documentation_readback",
                        "native_executed_now": False,
                    }
                )
                existing.add(ref["path"])
        next(entry for entry in final_index["files"] if entry["path"] == doc_proof["path"])[
            "dependencies"
        ] = [
            "LATEST_DELIVERY.md",
            "INSTALL.md",
            "SOURCE_MANIFEST.json",
            "RUNTIME_MANIFEST.json",
            *[
                file_reference(p, root)["path"]
                for p in doc_paths
                if "/documentation-installer-help/" in p.as_posix()
            ],
        ]
        for row in report["cases"]:
            if row["id"] == "FC-061":
                row.update(
                    status="PASS",
                    evidence=[doc_proof],
                    reason=(
                        "Pinned current document references and execution facts read back; actual "
                        "installer --help returned"
                    ),
                )
        # Generated outputs are still unsealed: add documentation evidence before
        # constructing the final archive, then recompute the existing gate.
        import json

        (root / "EVIDENCE_INDEX.json").write_text(
            json.dumps(final_index, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        report["evidence_index"] = file_reference(root / "EVIDENCE_INDEX.json", root)
        fc_by_id = {r["id"]: r for r in report["cases"]}
        report["axes"]["offline_verified"] = (
            suite_complete and all_pass(offline_fc, fc_by_id) and all_pass(offline_rw, rw_by_id)
        )
        checkpoint_gate(report)
        (root / "FINAL_REPORT.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        (root / "FINAL_REPORT.md").write_text(
            checkpoint_markdown(report) + history["markdown"], encoding="utf-8"
        )
        documentation_exports = doc_paths
    validation_exports = []
    if history:
        # Feed the historical validator its unchanged legacy schema. Its output is
        # retained separately and cannot decide checkpoint or root readiness.
        legacy = copy.deepcopy(report)
        legacy["gate"] = legacy["legacy_closeout_diagnostic"]
        legacy["axes"]["product_ready"] = legacy["gate"]["product_ready"]
        write(root / "LEGACY_DIAGNOSTIC_REPORT.json", legacy)
        validation = command(
            root,
            "work-order-final-report",
            [
                sys.executable,
                "-B",
                str(helper / "scripts/validate_final_report.py"),
                str(root / "LEGACY_DIAGNOSTIC_REPORT.json"),
                "--evidence-root",
                str(root),
                "--require-ready",
            ],
        )
        expected_exit = 0 if legacy["axes"]["product_ready"] else 2
        if validation["returncode"] != expected_exit:
            raise ValueError(
                "FINAL_REPORT_VALIDATOR_VERDICT_MISMATCH:" + str(validation["returncode"])
            )
        validation_exports = [root / "LEGACY_DIAGNOSTIC_REPORT.json"] + [
            p for p in (root / "commands/work-order-final-report").rglob("*") if p.is_file()
        ]
    final_archive = delivery / "Marvelous_Designer_MCP.checkpoint.zip"
    with (
        zipfile.ZipFile(archive_path) as previous,
        zipfile.ZipFile(final_archive, "x", zipfile.ZIP_DEFLATED) as final,
    ):
        for member in previous.infolist():
            final.writestr(member, previous.read(member.filename))
        for name in (
            "FINAL_REPORT.json",
            "FINAL_REPORT.md",
            "EVIDENCE_INDEX.json",
            "delivery-readback.json",
        ):
            final.write(root / name, "evidence/" + name)
        for path in validation_exports:
            final.write(path, "evidence/" + path.relative_to(root).as_posix())
        for path in documentation_exports:
            name = "evidence/" + path.relative_to(root).as_posix()
            if name not in final.namelist():
                final.write(path, name)
    archive_path = final_archive
    archive_check = inspect_archive(archive_path)
    write(root / "ARCHIVE_EXPORT_CHECK.json", archive_check)
    if not archive_check["accepted"]:
        raise ValueError("PRIVATE_CONTENT_IN_FINAL_ZIP")
    with zipfile.ZipFile(archive_path) as archive:
        bad = archive.testzip()
        if bad:
            raise ValueError("FINAL_ZIP_READBACK_FAILED:" + bad)
        archive.extractall(delivery / "readback")
    verify_index(delivery / "readback/evidence", final_index)
    members = [
        file_reference(p, delivery / "readback")
        for p in sorted((delivery / "readback").rglob("*"))
        if p.is_file()
    ]
    write(
        delivery / "MANIFEST.json",
        {
            "artifact_kind": "checkpoint",
            "goal_status": "ACTIVE",
            "product_ready": bool(report.get("product_ready")),
            "files": members,
            "zip": file_reference(archive_path, delivery),
            "source_content_sha256": read(root / "SOURCE_MANIFEST.json")["content_sha256"],
        },
    )
    shutil.copyfile(root / "changes.patch", delivery / "changes.patch")
    checksum_files = [archive_path, delivery / "MANIFEST.json", delivery / "changes.patch"]
    if install_archive:
        checksum_files.append(install_archive)
    (delivery / "SHA256SUMS").write_text(
        "\n".join(file_reference(p, delivery)["sha256"] + "  " + p.name for p in checksum_files)
        + "\n",
        encoding="utf-8",
    )
    if history:
        from scripts.closeout_documentation import publish_documentation

        published = publish_documentation(REPO, root, report)
        write(
            root / "DOCUMENTATION_PUBLICATION.json",
            {
                "published": published,
                "source_commit": report["source_commit"],
                "native_executed_now": False,
                "after_archive_readback": True,
            },
        )
    # The exit code reports the computed local readiness of this checkpoint.
    return 0 if report.get("product_ready") else 2

"""Original-host replay admission and portable closure for final surface evidence."""

from pathlib import Path

from marvd_mcp.qualification.source_identity import file_reference
from marvd_mcp.qualification.surface_scope import update_surface_evidence
from scripts.closeout_common import REPO, read
from scripts.run_native_surface_cases import qualify_recorded_surface


def collect_surface_report(root, matrix):
    root = Path(root).resolve()
    manifest_path = root / "NATIVE_RECORD_LOCATIONS.json"
    if not manifest_path.is_file():
        return [], matrix, {}, {}, None
    listing = read(manifest_path)
    report_path = listing.get("surface_report")
    if not report_path:
        return [], matrix, {}, {}, None
    surface_root = (Path(report_path).parent / "native-proof").resolve(strict=True)
    if not surface_root.is_relative_to(root):
        raise ValueError("SURFACE_REPORT_OUTSIDE_RUN")
    replay = surface_root / "replay-inputs.json"
    if not replay.is_file():
        return [], matrix, {}, {}, "SURFACE_SIGNED_REPLAY_INPUTS_MISSING"
    cases = qualify_recorded_surface(replay, REPO, expected_run_id=listing["run_id"])
    capture = read(surface_root / "surface-capture.json")
    sources, dependencies = {}, {}
    capture_name = (surface_root / "surface-capture.json").relative_to(root).as_posix()
    sources[capture_name] = surface_root / "surface-capture.json"
    dependencies[capture_name] = []
    for ref in capture["evidence_refs"]:
        path = surface_root / ref["path"]
        if file_reference(path, surface_root) != ref:
            raise ValueError("SURFACE_CAPTURE_FILE_CHANGED")
        name = path.relative_to(root).as_posix()
        sources[name] = path
        dependencies[capture_name].append(name)
    rows = []
    for case, value in cases.items():
        evidence = []
        for ref in value.get("evidence", []):
            path = surface_root / ref["path"]
            if not path.resolve().is_relative_to(surface_root):
                raise ValueError("SURFACE_REFERENCE_ESCAPE")
            evidence.append(file_reference(path, root))
        evidence.append(file_reference(surface_root / "surface-capture.json", root))
        status = {
            "PASS": "PASS",
            "FAIL": "FAIL",
            "FAILED": "FAIL",
            "UNQUALIFIED": "INCONCLUSIVE",
            "NOT_RUN": "NOT_RUN",
        }.get(value["status"], "INCONCLUSIVE")
        rows.append(
            {
                "id": case,
                "status": status,
                "evidence": evidence,
                "reason": value.get("reason", "Original-host authenticated surface observations"),
                "execution_origin": "recorded_replay",
                "native_executed_now": False,
            }
        )
    projected = update_surface_evidence(matrix, cases)
    for row in projected["rows"]:
        row["evidence"] = [
            file_reference(surface_root / ref["path"], root) for ref in row.get("evidence", [])
        ]
    return rows, projected, sources, dependencies, None

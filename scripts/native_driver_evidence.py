"""Portable v2 case producer; raw native bytes remain unchanged and authenticated.

Integration contract (caller owns seal/authority resolution):
measured_cases(..., expectation_inputs={case_id: inputs}) returns (cases, unqualified,
updated_context). Persist BOTH updated_context.command_sha256_by_case and
updated_context.case_expectations alongside the packet for later validation.

Each inputs object has run_id/candidate_id matching the trusted context. Every
reference below is {path, sha256, pointer?}; hashes must come from the caller's
sealed authority input, not freshly inferred from the observed result.
RW049: fixture_profile (installed qualification declaration), approved_edit_request
(approved plan request with edits), original_source (initial cdwo-owned bytes),
reopen_artifact (journey edit-copy bytes), journey_artifact (journey#/artifact), fabric_checkpoint
(entries including individually hashed asset paths), unit_binding (measured mm unit).
RW050: checkpoint (authenticated plan record with plan_id/snapshot), restore_map
(verified original-to-restored fabric index map), source (protected project bytes).
RW050 also needs stage.restore_observed_after with the FULL observation and the
current-run signed workflow.scene_info/list_patterns/list_fabrics receipts.
Its generated reads.scene_after uses a snapshot selector node; the shared F01
validator must reconstruct that node from these native arrays/identity/runtime,
never sign a new aggregate or treat an unsigned observed snapshot as expectation.

RW051/052: observations.reads may be raw JobStore rows/lookup responses or previously
normalized objects containing raw_job. normalize_job_read preserves the originals
and verifies their nested native results before deriving correlation/hash fields.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import replace
from pathlib import Path


def produce_case(
    *,
    case_id,
    context,
    export_root: Path,
    command_paths,
    receipt_paths,
    observations,
    artifact_roots=(),
    asset_paths=(),
):
    from marvd_mcp.qualification.native_evaluators import (
        NATIVE_CASES,
        derive_native_actual,
        evaluate_native_case,
    )
    from marvd_mcp.shared.command_v4 import parse_command, parse_strict_json, validate_receipt_v4

    if case_id not in NATIVE_CASES:
        raise ValueError("NATIVE_CASE_UNKNOWN")
    if len(command_paths) != len(receipt_paths) or not command_paths:
        raise ValueError("COMMAND_RECEIPT_PAIRS_REQUIRED")
    directory = export_root / "case-evidence" / case_id / str(uuid.uuid4())
    directory.mkdir(parents=True, exist_ok=False)
    refs, commands, receipts = [], [], []
    originals = {}

    def export(role, data, *, dependencies=(), original_path=None, suffix=".json"):
        destination = directory / (str(uuid.uuid4()) + suffix)
        with destination.open("xb") as stream:
            stream.write(data)
        ref = {
            "path": destination.relative_to(export_root).as_posix(),
            "role": role,
            "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data),
            "run_id": context.run_id,
            "case_id": case_id,
            "candidate_id": context.candidate_id,
            "dependencies": list(dependencies),
        }
        if original_path is not None:
            ref["original_path"] = original_path
        refs.append(ref)
        return ref

    for command_path, receipt_path in zip(command_paths, receipt_paths, strict=True):
        raw_command, raw_receipt = Path(command_path).read_bytes(), Path(receipt_path).read_bytes()
        command = parse_command(
            parse_strict_json(raw_command),
            context.secret,
            instance=context.instance,
            authority_root=context.authority_root,
            authorize_entry=False,
        )
        if command.command_sha256 not in context.command_sha256_by_case.get(case_id, ()):
            raise ValueError("SEALED_COMMAND_BINDING_MISMATCH")
        receipt = validate_receipt_v4(
            parse_strict_json(raw_receipt),
            command,
            secret=context.secret,
            physical_instance_key=context.instance.key,
            plugin_nonce=context.instance.plugin_session_nonce,
        )
        command_ref = export("command", raw_command)
        dependencies = [command_ref["path"]]
        for artifact in receipt["artifacts"]:
            source = Path(artifact["path"])
            if not any(
                source.resolve().is_relative_to(Path(root).resolve()) for root in artifact_roots
            ):
                raise ValueError("ARTIFACT_OUTSIDE_APPROVED_ROOTS")
            raw = source.read_bytes()
            if hashlib.sha256(raw).hexdigest() != artifact["sha256"]:
                raise ValueError("NATIVE_ARTIFACT_CHANGED")
            if str(source) not in originals:
                originals[str(source)] = export(
                    "asset", raw, original_path=artifact["path"], suffix=source.suffix or ".asset"
                )
            dependencies.append(originals[str(source)]["path"])
        ref = export("native_receipt", raw_receipt, dependencies=dependencies)
        ref["command_path"] = command_ref["path"]
        commands.append(command)
        receipts.append(receipt)
    by_role = {}
    for path in asset_paths:
        source = Path(path)
        if not any(
            source.resolve().is_relative_to(Path(root).resolve()) for root in artifact_roots
        ):
            raise ValueError("ARTIFACT_OUTSIDE_APPROVED_ROOTS")
        if str(source) not in originals:
            originals[str(source)] = export(
                "asset",
                source.read_bytes(),
                original_path=str(source),
                suffix=source.suffix or ".asset",
            )
    for role, observation in observations.items():
        if role in {"command", "native_receipt", "asset"}:
            raise ValueError("OBSERVATION_ROLE_INVALID")
        # A path preserves the original observation bytes; a mapping is the caller's raw capture.
        data = (
            json.dumps(observation, ensure_ascii=False, allow_nan=False).encode("utf-8")
            if isinstance(observation, dict)
            else Path(observation).read_bytes()
        )
        by_role[role] = [dict(parse_strict_json(data))]
        export(role, data)
    actual = derive_native_actual(
        case_id, receipts, commands, by_role, expectations=context.case_expectations.get(case_id)
    )
    return {
        "case_id": case_id,
        "expected": "case evaluator contract",
        "actual": actual,
        "passed": evaluate_native_case(case_id, actual, receipts, commands),
        "evidence": refs,
    }


def fixture_observations(stage, command_rows, *, journey_artifact=None):
    """Project raw F04 facts with real entry ordering and post-import fabric indices."""
    fixture = stage["settled"]["row"]["result"]["fixture"]
    raw = fixture["raw_reopen_observation"]
    raw = {**raw, "patterns": [{**p, **p["dimensions"]} for p in raw["patterns"]]}
    by_name = {row["name"]: row["index"] for row in raw["fabrics"]}
    if len(by_name) != len(raw["fabrics"]):
        raise ValueError("RAW_FABRIC_NAMES_AMBIGUOUS")
    expected = [
        {"name": p["name"], "fabric_index": by_name[p["fabric_name"]]}
        for p in stage["request"]["payload"]["expect"]["patterns"]
    ]
    entries = {row["name"]: row for row in fixture["fabric_checkpoint"]["entries"]}
    if len(entries) != len(fixture["fabric_checkpoint"]["entries"]):
        raise ValueError("CHECKPOINT_FABRIC_NAMES_AMBIGUOUS")
    restored = fixture["restored_reopen_observation"]
    fabrics, assets = [], [fixture["path"]]
    for fabric in restored["fabrics"]:
        entry = entries[fabric["name"]]
        path = Path(entry["path"])
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            raise ValueError("FABRIC_CHECKPOINT_ASSET_CHANGED")
        fabrics.append({**fabric, "sha256": entry["sha256"]})
        assets.append(path)
    sequences = {row["request_id"]: row["native_entry_sequence"] for row in command_rows}
    raw_sequences = [sequences[rid] for rid in fixture["raw_receipt_ids"]]
    supplement_sequences = [sequences[rid] for rid in fixture["supplement_receipt_ids"]]
    if (
        not raw_sequences
        or not supplement_sequences
        or any(
            type(value) is not int or value < 1 for value in raw_sequences + supplement_sequences
        )
    ):
        raise ValueError("NATIVE_OBSERVATION_ORDER_UNRECORDED")
    return {
        "raw_reopen_observation": raw,
        "restored_reopen_observation": {**restored, "fabrics": fabrics},
        "expected_patterns": expected,
        "source_sha256_before": (journey_artifact or {}).get("source_sha256_before"),
        "source_sha256_after": (journey_artifact or {}).get("source_sha256_after"),
        "reopen_artifact_sha256_before": fixture["sha256"],
        "reopen_artifact_sha256_after": fixture["sha256_after_reopen"],
        "raw_observation_sequence": max(raw_sequences),
        "first_supplement_sequence": min(supplement_sequences),
        "observation_order": fixture["observation_order"],
        "raw_receipt_ids": fixture["raw_receipt_ids"],
        "supplement_receipt_ids": fixture["supplement_receipt_ids"],
    }, assets


def measured_cases(
    *, context, export_root, stages, queue_paths, job_rows, artifact_roots, expectation_inputs=None
):
    """Project current-run stage captures; missing proof stays explicitly unqualified."""
    from marvd_mcp.shared.command_v4 import parse_command, parse_strict_json

    stage_names = {
        "RW-044": "read",
        "RW-049": "rw-049-readback",
        "RW-050": "rw-050-restore",
        "RW-051": "rw-051-disconnect",
        "RW-052": "rw-052-late-receipt",
    }
    results, unqualified = [], []
    bindings = dict(context.command_sha256_by_case)
    expectations = dict(context.case_expectations)
    expectation_inputs = expectation_inputs or {}
    for case_id, stage_name in stage_names.items():
        stage = stages.get(stage_name) or {}
        try:
            if not stage:
                raise ValueError("STAGE_NOT_MEASURED:" + stage_name)
            if stage.get("run_id") != context.run_id:
                raise ValueError("STAGE_RUN_MISMATCH")
            launch = stages["launch"]
            process = stages["bootstrap"]["process"]
            launch_axes = {
                "pid": launch["pid"],
                "creation_time": launch["creation_time"],
                "exe_sha256": launch["md_exe_sha256"],
                "candidate_id": launch["candidate_id"],
            }
            host = {
                "pid": process["pid"],
                "creation_time": process["process_created_at"],
                "exe_sha256": process["executable_identity"],
                "candidate_id": launch["candidate_id"],
            }
            # Preserve OS inventories. Owned launch is excluded by its exact recorded PID.
            host["user_instances_before"] = stages["preflight"]["instances"]
            host["user_instances_after"] = [
                r for r in launch["observed_instances"] if r.get("pid") != launch["pid"]
            ]
            observations = {"launch": launch_axes, "host_observation": host}
            assets = []
            job_id = stage.get("job_id") or stage.get("job", {}).get("job_id")
            rows = job_rows(job_id)
            request_ids = rows["receipt_request_ids"]
            if case_id == "RW-052":
                request_ids = [stage["before_restart"]["request_id"]]
                observations.update(
                    restart_observation=stage["restart_observation"],
                    readback=stage["readback_observation"],
                )
            elif case_id == "RW-051":
                observations.update(
                    client_observation=stage["client_observation"],
                    readback={"artifact": stage["artifact"]},
                )
            elif case_id == "RW-044":
                observations["readback"] = stage["settled"]["result"]
            elif case_id == "RW-049":
                observations["readback"], assets = fixture_observations(
                    stage,
                    rows["commands"],
                    journey_artifact=stages.get("rw-049-journey", {}).get("artifact"),
                )
            else:
                # New restore producers can supply this raw comparison without aggregate booleans.
                observations["readback"] = stage["readback_observation"]
                assets = [stage["source_path"]]
            command_paths = [queue_paths.file("commands", rid) for rid in request_ids]
            receipt_paths = [queue_paths.file("receipts", rid) for rid in request_ids]
            observed_hashes = tuple(
                parse_command(
                    parse_strict_json(path.read_bytes()),
                    context.secret,
                    instance=context.instance,
                    authority_root=context.authority_root,
                    authorize_entry=False,
                ).command_sha256
                for path in command_paths
            )
            if case_id in bindings and set(bindings[case_id]) != set(observed_hashes):
                raise ValueError("SEALED_COMMAND_BINDING_MISMATCH")
            bindings[case_id] = observed_hashes
            evidence = verified_reads(
                context, command_paths, receipt_paths, rows.get("commands", ())
            )
            if case_id == "RW-049":
                inputs = expectation_inputs.get(case_id) or expectations.get(case_id, {}).get(
                    "producer_inputs"
                )
                expectations[case_id] = fixture_expectations(context, stage, inputs, evidence)
                assets.append(inputs['original_source']['path'])
            elif case_id == "RW-050":
                inputs = expectation_inputs.get(case_id) or expectations.get(case_id, {}).get(
                    "producer_inputs"
                )
                expectations[case_id], observations["readback"] = restore_expectations(
                    context, stage, inputs, evidence
                )
            elif case_id in {"RW-051", "RW-052"}:
                from marvd_mcp.qualification.native_evaluators import (
                    normalize_job_read,
                    normalize_reconciliation_read,
                )

                role = "client_observation" if case_id == "RW-051" else "restart_observation"
                observation = dict(observations[role])
                raw_reads = observation.get("reads") or stage.get("lookups")
                if not isinstance(raw_reads, list) or len(raw_reads) != 2:
                    raise ValueError("RAW_JOB_READS_REQUIRED")
                verified = [item["receipt"] for item in evidence]
                if case_id == "RW-052":
                    # Restart may mark the interrupted publisher's job unknown. It
                    # must remain exactly that verdict across receipt settlement.
                    observation["job_before_restart"] = stage["before_restart"]["job_record"]
                    observation["job_before_settlement"] = {
                        "job_id": stage["job_id"],
                        "state": stage["job_state_after_restart"],
                        "result": stage["job_result_after_restart"],
                    }
                    observation["reads"] = [
                        normalize_reconciliation_read(
                            row.get("raw_job", row),
                            verified,
                            request_id=observation["request_id"],
                            before_job=observation["job_before_settlement"],
                            observed_by=observation["broker_after"],
                        )
                        for row in raw_reads
                    ]
                else:
                    observation["reads"] = [
                        normalize_job_read(
                            row.get("raw_job", row), verified, request_id=observation["request_id"]
                        )
                        for row in raw_reads
                    ]
                observations[role] = observation
            bound = replace(
                context, command_sha256_by_case=dict(bindings), case_expectations=dict(expectations)
            )
            results.append(
                produce_case(
                    case_id=case_id,
                    context=bound,
                    export_root=export_root,
                    command_paths=command_paths,
                    receipt_paths=receipt_paths,
                    observations=observations,
                    artifact_roots=artifact_roots,
                    asset_paths=assets,
                )
            )
        except (KeyError, ValueError, TypeError, OSError) as error:
            unqualified.append(
                {
                    "case_id": case_id,
                    "stage": stage_name,
                    "status": "unqualified",
                    "reason": str(error),
                    "stage_attempt_id": stage.get("attempt_id"),
                }
            )
    return (
        results,
        unqualified,
        finalize_case_context(
            replace(context, command_sha256_by_case=bindings, case_expectations=expectations),
            results,
        ),
    )


def _anchor(ref, *, json_value=True):
    """Read a caller-sealed authority input, never derive its expected digest here."""
    from marvd_mcp.shared.command_v4 import parse_strict_json

    if not isinstance(ref, dict) or not isinstance(ref.get("sha256"), str) or not ref.get("path"):
        raise ValueError("SEALED_EXPECTATION_REFERENCE_REQUIRED")
    data = Path(ref["path"]).read_bytes()
    if hashlib.sha256(data).hexdigest() != ref["sha256"]:
        raise ValueError("SEALED_EXPECTATION_INPUT_CHANGED")
    if not json_value:
        return data
    value = parse_strict_json(data)
    pointer = ref.get("pointer", "")
    if pointer and not pointer.startswith('/'):
        raise ValueError("SEALED_EXPECTATION_POINTER_INVALID")
    for key in pointer.split('/')[1:]:
        key = key.replace('~1', '/').replace('~0', '~')
        value = value[int(key)] if isinstance(value, list) else value[key]
    return value


def _trusted_inputs(context, inputs):
    if (
        not isinstance(inputs, dict)
        or inputs.get('run_id') != context.run_id
        or inputs.get('candidate_id') != context.candidate_id
    ):
        raise ValueError('SEALED_CASE_INPUTS_REQUIRED')
    return inputs


def verified_reads(context, command_paths, receipt_paths, command_rows):
    from marvd_mcp.shared.codec import NativeCodec
    from marvd_mcp.shared.command_v4 import parse_command, parse_strict_json, validate_receipt_v4

    sequences = {}
    for row in command_rows:
        if row['request_id'] in sequences:
            raise ValueError('DUPLICATE_ENTRY_ROW')
        sequences[row['request_id']] = row.get('native_entry_sequence')
    result = []
    for command_path, receipt_path in zip(command_paths, receipt_paths, strict=True):
        command = parse_command(
            parse_strict_json(Path(command_path).read_bytes()),
            context.secret,
            instance=context.instance,
            authority_root=context.authority_root,
            authorize_entry=False,
        )
        receipt = validate_receipt_v4(
            parse_strict_json(Path(receipt_path).read_bytes()),
            command,
            secret=context.secret,
            physical_instance_key=context.instance.key,
            plugin_nonce=context.instance.plugin_session_nonce,
        )
        if receipt['operation_result']['evidence_origin'] != 'md_native':
            raise ValueError('NOT_NATIVE_RECEIPT')
        value = NativeCodec().decode(receipt['operation_result']['result'])
        if isinstance(value, dict) and 'native_return' in value:
            value = value['native_return']
        result.append(
            dict(
                command=command,
                receipt=receipt,
                value=value,
                sequence=sequences.get(command.request_id),
                operation=command.request_view['operation'],
            )
        )
    if len({r['command'].request_id for r in result}) != len(result):
        raise ValueError('DUPLICATE_READ_REQUEST')
    return result


def _selector(item, pointer='', source='native_return'):
    return dict(request_id=item['command'].request_id, source=source, pointer=pointer)


def _latest(reads, capability, *, lower=0, upper=None):
    rows = [
        r
        for r in reads
        if r['operation']['capability_id'] == capability
        and type(r['sequence']) is int
        and r['sequence'] > lower
        and (upper is None or r['sequence'] < upper)
    ]
    if not rows:
        raise ValueError('SIGNED_PHASE_READ_MISSING:' + capability)
    maximum = max(r['sequence'] for r in rows)
    selected = [r for r in rows if r['sequence'] == maximum]
    if len(selected) != 1:
        raise ValueError('SIGNED_PHASE_READ_AMBIGUOUS')
    return selected[0]


def fixture_expectations(context, stage, inputs, reads):
    """Compile expected edits from sealed declaration/request, selectors from entry order."""
    from copy import deepcopy

    from marvd_mcp.shared.codec import digest

    inputs = _trusted_inputs(context, inputs)
    profile = _anchor(inputs['fixture_profile'])
    approved = _anchor(inputs['approved_edit_request'])
    checkpoint = _anchor(inputs['fabric_checkpoint'])
    _anchor(inputs['original_source'], json_value=False)
    _anchor(inputs['reopen_artifact'], json_value=False)
    journey = _anchor(inputs['journey_artifact'])
    if (
        Path(journey['source']).resolve() != Path(inputs['original_source']['path']).resolve()
        or journey['source_sha256_before'] != inputs['original_source']['sha256']
        or journey['source_sha256_after'] != inputs['original_source']['sha256']
    ):
        raise ValueError('ORIGINAL_SOURCE_CHANGED_OR_UNBOUND')
    if (
        Path(journey['path']).resolve() != Path(inputs['reopen_artifact']['path']).resolve()
        or journey['sha256'] != inputs['reopen_artifact']['sha256']
    ):
        raise ValueError('REOPEN_ARTIFACT_UNBOUND')
    if (
        Path(inputs['original_source']['path']).resolve()
        == Path(inputs['reopen_artifact']['path']).resolve()
    ):
        raise ValueError('ORIGINAL_AND_REOPEN_ARTIFACT_MUST_DIFFER')
    fixture = stage['settled']['row']['result']['fixture']
    if (
        Path(fixture['path']).resolve() != Path(inputs['reopen_artifact']['path']).resolve()
        or fixture['sha256'] != inputs['reopen_artifact']['sha256']
        or fixture['sha256_after_reopen'] != inputs['reopen_artifact']['sha256']
    ):
        raise ValueError('REOPEN_ARTIFACT_CHANGED')
    if profile.get('native_unit') != 'mm':
        raise ValueError('SEALED_FIXTURE_UNIT_UNQUALIFIED')
    unit = _anchor(inputs['unit_binding'])
    if unit.get('unit') != 'mm' or unit.get('meters_per_native_unit') != 0.001:
        raise ValueError('SEALED_GEOMETRY_UNIT_UNQUALIFIED')
    ids = set(fixture['raw_receipt_ids'])
    supplements = set(fixture['supplement_receipt_ids'])
    raw = [r for r in reads if r['command'].request_id in ids]
    supp = [r for r in reads if r['command'].request_id in supplements]
    if (
        not raw
        or not supp
        or len(raw) != len(ids)
        or len(supp) != len(supplements)
        or any(type(r['sequence']) is not int for r in raw + supp)
    ):
        raise ValueError('PHASE_ENTRY_PROOF_MISSING')
    if max(r['sequence'] for r in raw) >= min(r['sequence'] for r in supp):
        raise ValueError('SUPPLEMENT_BEFORE_RAW_READ')
    begin = min(r['sequence'] for r in raw)
    patterns = _latest(reads, 'workflow.list_patterns', upper=begin)
    fabrics = _latest(reads, 'workflow.list_fabrics', upper=begin)
    restored = _latest(reads, 'workflow.list_fabrics', lower=max(r['sequence'] for r in supp))
    if (
        not isinstance(patterns['value'], list)
        or not isinstance(fabrics['value'], list)
        or not isinstance(restored['value'], list)
    ):
        raise ValueError('SIGNED_CATALOG_SHAPE')
    # Requested labels/assignments originate solely in the sealed declaration and approved edits.
    declared = deepcopy(profile['patterns'])
    fabric_names = {f['index']: f['name'] for f in profile['fabrics']}
    for pattern in declared:
        pattern['fabric_name'] = fabric_names[pattern['fabric_index']]
    for edit in approved['edits']:
        target = [
            p
            for p in declared
            if p['name'] == edit['pattern_name'] or p.get('original_name') == edit['pattern_name']
        ]
        if len(target) != 1:
            raise ValueError('APPROVED_EDIT_TARGET_AMBIGUOUS')
        p = target[0]
        p.setdefault('original_name', p['name'])
        if edit['kind'] == 'rename':
            p['name'] = edit['name']
        elif edit['kind'] == 'assign_fabric':
            p['fabric_name'] = edit['fabric_name']
        else:
            raise ValueError('UNSUPPORTED_FIXTURE_EXPECTATION_EDIT')
    catalog = {f['name']: f['index'] for f in fabrics['value']}
    if len(catalog) != len(fabrics['value']):
        raise ValueError('SIGNED_FABRIC_NAMES_AMBIGUOUS')
    if len(patterns['value']) != len(declared):
        raise ValueError('SIGNED_PATTERN_COUNT_MISMATCH')
    expected = []
    templates = []
    for offset, row in enumerate(patterns['value']):
        targets = [p for p in declared if p['name'] == row['name']]
        if len(targets) != 1:
            raise ValueError('SIGNED_PATTERN_DIFFERS_FROM_APPROVED_EXPECTATION')
        expected.append(
            dict(name=targets[0]['name'], fabric_index=catalog[targets[0]['fabric_name']])
        )
        group = [r for r in raw if r['operation']['args'] == [row['index']]]
        input_reads = sorted(
            [
                r
                for r in group
                if r['operation']['capability_id'] == 'api.pattern_api.GetPatternInputInformation'
            ],
            key=lambda r: r['sequence'],
        )
        line_reads = [
            r
            for r in group
            if r['operation']['capability_id'] == 'api.pattern_api.GetPatternLineInfo'
        ]
        if (
            len(input_reads) != 2
            or len(line_reads) != 1
            or digest(input_reads[0]['value']) != digest(input_reads[1]['value'])
        ):
            raise ValueError('RAW_GEOMETRY_CORRELATION_INCOMPLETE')
        if not input_reads[0]['sequence'] < line_reads[0]['sequence'] < input_reads[1]['sequence']:
            raise ValueError('RAW_GEOMETRY_ORDER_INVALID')
        templates.append(
            dict(
                name=_selector(patterns, f'/{offset}/name'),
                fabric_index=_selector(patterns, f'/{offset}/fabric_index'),
                dimensions={
                    'geometry': {
                        'input': _selector(input_reads[0]),
                        'lines': _selector(line_reads[0]),
                        'index': _selector(patterns, f'/{offset}/index'),
                        'name': _selector(patterns, f'/{offset}/name'),
                    }
                },
            )
        )
    assets = []
    entries = {e['name']: e for e in checkpoint['entries']}
    if len(entries) != len(checkpoint['entries']):
        raise ValueError('CHECKPOINT_NAMES_AMBIGUOUS')
    for declared_fabric in profile['fabrics']:
        entry = entries[declared_fabric['name']]
        _anchor(entry, json_value=False)
        assets.append({'name': declared_fabric['name'], 'sha256': entry['sha256']})
    return dict(
        source_sha256=inputs['original_source']['sha256'],
        reopen_artifact_sha256=inputs['reopen_artifact']['sha256'],
        expected_patterns=expected,
        fabric_assets=assets,
        unit_binding=unit,
        producer_inputs=inputs,
        reads={
            'raw_reopen_observation': {'patterns': templates},
            'restored_reopen_observation': {
                'fabrics': [
                    {'name': _selector(restored, f'/{i}/name')}
                    for i in range(len(restored['value']))
                ]
            },
        },
    )


def restore_expectations(context, stage, inputs, reads):
    """Build an authenticated snapshot recipe; never use observed_after as expectation.

    The shared snapshot selector reconstructs native rows with collect_snapshot and
    verifies checkpoint identity. Cached runtime identity comes from that sealed anchor.
    """
    from copy import deepcopy

    inputs = _trusted_inputs(context, inputs)
    checkpoint = _anchor(inputs['checkpoint'])
    fabric_map = _anchor(inputs['restore_map'])
    _anchor(inputs['source'], json_value=False)
    if not checkpoint.get('snapshot') or checkpoint.get('plan_id') != stage.get('plan_id'):
        raise ValueError('TRUSTED_CHECKPOINT_PLAN_MISMATCH')
    before = deepcopy(checkpoint['snapshot'])
    patterns = _latest(reads, 'workflow.list_patterns')
    fabrics = _latest(reads, 'workflow.list_fabrics')
    scene = _latest(
        reads, 'workflow.scene_info', upper=min(patterns['sequence'], fabrics['sequence'])
    )
    if (
        before['instance'] != context.instance.to_dict()
        or before['runtime_fingerprint'] != context.runtime_fingerprint
    ):
        raise ValueError('CHECKPOINT_CONTEXT_IDENTITY_MISMATCH')
    selector = {
        'snapshot': {
            'patterns': _selector(patterns),
            'fabrics': _selector(fabrics),
            'scene_info': _selector(scene),
        }
    }
    after = stage.get('restore_observed_after') or stage.get('settled', {}).get('row', {}).get(
        'result', {}
    ).get('restore_observed_after')
    if not isinstance(after, dict):
        raise ValueError('FULL_RESTORE_SNAPSHOT_REQUIRED')
    if after.get('document_id') != before['document_id']:
        raise ValueError('RESTORE_DOCUMENT_IDENTITY_MISMATCH')
    rb = {**stage['readback_observation'], 'scene_before': before, 'scene_after': after}
    expected = dict(
        before_snapshot=before,
        source_sha256=inputs['source']['sha256'],
        fabric_index_map=fabric_map,
        restore_phase='verified',
        producer_inputs=inputs,
        reads={'scene_after': selector},
    )
    return expected, rb


def build_expectation_inputs(
    *, context, stage_refs, domain_profiles_ref, runtime_manifest_ref, export_root
):
    """Build RW049 anchors from caller-authenticated immutable stage references.

    stage_refs must contain fixture and rw-049-journey {path,sha256}; their root
    run_id must equal context.run_id. domain_profiles_ref/runtime_manifest_ref
    hashes come from the source/runtime seal. This function never seals arbitrary
    observed results as expectations. Return is ready for measured_cases(...,
    expectation_inputs=...). RW050 checkpoint/map anchors remain caller-supplied.
    """
    from marvd_mcp.contracts import runtime_fingerprint
    from marvd_mcp.geometry_probe import observed_pattern_unit

    profiles = _anchor(domain_profiles_ref)
    runtime = _anchor(runtime_manifest_ref)
    if runtime_fingerprint(runtime) != context.runtime_fingerprint:
        raise ValueError('SEALED_RUNTIME_CONTEXT_MISMATCH')
    unit = observed_pattern_unit(runtime, context.instance)
    fixture_stage = _anchor(stage_refs['fixture'])
    journey = _anchor(stage_refs['rw-049-journey'])
    if any(stage.get('run_id') != context.run_id for stage in (fixture_stage, journey)):
        raise ValueError('EXPECTATION_STAGE_RUN_MISMATCH')
    profiles['qualification']['candidate']  # required profile shape (KeyError if absent)
    fixture = fixture_stage['fixture']
    original = fixture.get('artifact') or {'path': fixture['path'], 'sha256': fixture['sha256']}
    artifact = journey['artifact']
    source_ref = {key: original[key] for key in ('path', 'sha256')}
    reopen_ref = {key: artifact[key] for key in ('path', 'sha256')}
    _anchor(source_ref, json_value=False)
    _anchor(reopen_ref, json_value=False)
    if (
        artifact['source_sha256_before'] != source_ref['sha256']
        or artifact['source_sha256_after'] != source_ref['sha256']
    ):
        raise ValueError('ORIGINAL_SOURCE_CHANGED_OR_UNBOUND')
    if Path(artifact['source']).resolve() != Path(source_ref['path']).resolve():
        raise ValueError('ORIGINAL_SOURCE_PATH_MISMATCH')
    if Path(source_ref['path']).resolve() == Path(reopen_ref['path']).resolve():
        raise ValueError('ORIGINAL_AND_REOPEN_ARTIFACT_MUST_DIFFER')
    # Exclusive-create immutable unit observation, computed from sealed runtime.
    directory = Path(export_root) / 'producer-inputs'
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / ('unit-' + str(uuid.uuid4()) + '.json')
    data = json.dumps(unit, sort_keys=True, ensure_ascii=False, allow_nan=False).encode('utf-8')
    with target.open('xb') as stream:
        stream.write(data)

    def at(ref, pointer):
        return {**ref, 'pointer': ref.get('pointer', '') + pointer}

    return {
        'RW-049': dict(
            run_id=context.run_id,
            candidate_id=context.candidate_id,
            fixture_profile=at(domain_profiles_ref, '/qualification/candidate'),
            approved_edit_request=at(stage_refs['rw-049-journey'], '/request'),
            journey_artifact=at(stage_refs['rw-049-journey'], '/artifact'),
            fabric_checkpoint=at(stage_refs['fixture'], '/fixture/fabric_checkpoint'),
            original_source=source_ref,
            reopen_artifact=reopen_ref,
            runtime_manifest=runtime_manifest_ref,
            unit_binding={'path': str(target), 'sha256': hashlib.sha256(data).hexdigest()},
        )
    }


def finalize_case_context(context, cases):
    """Original-host capture boundary, NOT an admission or replay operation.

    Call once after all current case derivation/export is complete, BEFORE
    validate_native_run and before signing the public context with the existing
    original deployment key. Replay consumers must use that signed context's pin,
    never recompute it from the submitted evidence. No native protocol changes.
    """
    from marvd_mcp.shared.codec import digest

    return replace(context, case_records_sha256=digest(cases))

# 선택 ZPRJ의 최종 전달 경로 구현안

기준: `84923119dcfecac1ea2515849373c88a1650d5e8`. **적용 전 코드·통합 명세**다. [제안 모듈](proposals/generated_delivery_completion.py)은 기존 API를 이용한 output plan 생성, parent writer 사용, export 원본 인증, 최종 evidence 투영을 구체화한다. 이 파일을 복사하는 것만으로 finalizer 전체가 설치되지는 않는다. 아래 parent journal·policy·실측 source 연결이 함께 필요하다.

## 1. 현재 멈추는 지점

`run_generated_finalizer_job()`는 선택된 ZPRJ를 실제로 다시 열고 `source.collect()`가 같은 session의 `ObservedSnapshot`을 반환해도 `GENERATED_FINALIZER_REQUESTED_FORMAT_DELIVERY_UNAVAILABLE`을 반환한다. `GeneratedFinalizerSource`의 구체 구현과 export 권한도 기본 설치 경로에 없다. 현재 grant는 scene/pattern/fabric 읽기 세 종류와 정확한 `ImportZprjW`만 허용한다. 따라서 queued 처리 패치만으로 최종 전달이 완료되지는 않는다.

근거: [finalizer parent](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/broker/generated_finalizer.py), [finalizer policy](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/workorder/generated_finalizer_policy.py).

## 2. 파일·함수별 연결

| 파일/함수 | 구체 변경 |
|---|---|
| 신규 `generated_delivery_completion.py` | 첨부 제안 모듈 배치. output plan, 실제 writer·문서 확인, `ExportRunner`, 원본 export 기록 인증, `FinalEvidence` 생성에 사용 |
| `broker/generated_finalizer.py::submit_generated_finalizer()` | 기존 `selected_reopen_binding()` 이후 SDK 호출 없이 exact output plan 생성. 기존 child request에 canonical JSON 문자열과 digest를 보존 |
| `generated_store.py::submit_finalizer()`, `broker/generated_finalizer.py::FIELDS/_open()` | 새 내부 필드 `generated_output_plan`, `generated_output_plan_sha256` 두 개를 일관되게 검증. 기존 나머지 request field·동일 child 검사 유지 |
| `workorder/generated_finalizer_policy.py::issue_policy()` | canonical plan 문자열을 파싱하고 선택 project/output profile/runtime/worker와 결합한 뒤 decoded plan과 digest를 signed grant에 포함 |
| 같은 파일의 `authorize_generated_finalizer_operation()` | 기존 read/reopen 분기를 유지. 재개방 이후의 exact export operation과 binding digest만 추가 승인. 의미 readback getter는 설치 source의 구체 인수까지 고정한 별도 유한 목록으로 승인 |
| `broker/generated_finalizer.py::run_generated_finalizer_job()` | 같은 실제 writer·stages·budget 안에서 재개방 → semantic readback → 포맷별 export·quality·consumer → durable 결과 저장 |
| `authenticate_generated_finalizer()` | 기존 terminal 인증 후 원본 export·semantic·consumer 기록을 인증하고 최종 evidence를 투영. 결과를 기존 `store.seal_source_receipt()`에 연결 |
| `bootstrap.create_v3_runtime()`로 만들어지는 source 구성 경로 | 새 runtime마다 설치 source factory가 실행되도록 등록. 이전 session에 adapter를 한 번 추가한 것으로 끝내지 않음 |

이는 **새 내부 request/grant/payload 필드 제안**이다. 기준 커밋에 이미 존재하는 API라고 가정하지 않는다. 테이블 신설이나 새 dependency는 필요하지 않으며 기존 JSON record와 서명 경로를 사용한다. 공개 MCP 입력에 arbitrary source·grant·완료 evidence를 받는 진입점은 추가하지 않는다.

## 3. Export를 시작하기 전에 고정할 값

`prepare_outputs(selection, output_profile, ...)`는 다음을 계산한다.

- `output_profile.model_dump(mode="json")`의 digest가 원래 승인 batch/selection의 `output_profile_sha256`와 같아야 한다. 포맷·consumer·editable project 요구를 별도 기본값으로 바꾸지 않는다.
- 설치된 `ExportProfile`·`ReviewedExportBinding`으로 실제 `compile_export_options()`와 `export_operation()`을 호출한다. native binding의 digest도 고정한다.
- 포맷별 export UUID는 `finalize_action_id + format`에서 결정한다. 경로는 실제 staging 구현의 `output_root/export-<UUID>/<filename>`에 맞춘다.
- profile digest, 원래 quality profile, 정확한 export operation, output root, runtime fingerprint, worker scope, 선택 project hash를 보존한다.

child request의 두 필드는 다음 형태다. 기존 request의 모든 값이 문자열이어야 한다는 검증과 맞춘다.

```python
prepared = prepare_outputs(selection, output_profile,
    profiles=installed_profiles, bindings=installed_bindings,
    native_bindings=bridge.bindings,
    runtime_fingerprint=observed_runtime_fingerprint,
    output_root=verifier_output_root)
request["generated_output_plan"] = prepared.plan_json
request["generated_output_plan_sha256"] = digest(prepared.plan())
```

위 변수는 실제 설치 설정과 이미 인증한 runtime/selection에서 얻어야 한다. 제출 시 SDK가 필요한 새 관측을 몰래 실행하지 않는다. 실행·정책 재구성 시 같은 JSON과 digest를 읽고 설치 profile/binding의 digest가 그대로인지 확인한다. mutable config로 operation을 재생성해 새 권한으로 바꾸지 않는다. 원래 candidate process가 이미 종료되었다는 이유로 그 process를 다시 열어 profile을 얻지도 않는다.

근거: [ExportRunner](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/workflows/export.py), [staging 경로](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/artifacts/staging.py), [선택 project binding](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/generated_project_reopen.py).

## 4. Writer·문서·권한 연결

`validated_grant()`의 현재 worker 확인은 process/owner/launch identity를 검사하며 reopen 이후의 document generation은 검사하지 않는다. grant의 `initial_document`를 현재 값으로 덮어쓸 필요가 없다. export 직전 다음을 추가로 확인한다.

1. 실제 `NativeSession`, `NativeGarmentStages`이고 `stages.session is session`, `stages.job_id == grant["job_id"]`, `stages.budget is session.current_native_budget`이어야 한다.
2. `bridge._owner.get() == (session.instance, writer_lease)`이어야 한다. borrowed helper가 parent writer 종료 뒤 별도 writer를 취득할 수 없게 한다.
3. 기존 `generated_selected_reopens`의 action/job/grant/selection이 모두 일치하고 상태가 `reopened_pending_semantics`이어야 한다. `result_json.current_document`가 실제 session의 document ID와 generation에 맞아야 한다.
4. reopen 후 실제 collector가 만든 catalogue의 document/instance/runtime/active path가 이 문서와 선택된 verifier path에 맞아야 한다. 같은 session의 과거 catalogue를 최신 관측으로 포장하지 않는다.
5. 승인 operation은 frozen plan과 canonical bytes가 같고 binding digest도 같아야 한다. 기존 native path guard와 source/output root 검사를 그대로 통과시킨다.

`run_frozen_export()`는 이 parent의 writer lease를 빌리고 `NativeGarmentStages.call(("generated_finalizer", "export", format), ...)`을 통해 현재 budget에 연결한다. `StageExecutionContext`나 checkpoint를 가짜로 만들어 기존 `GarmentDelivery`를 재사용하지 않는다. 현재 v2 `GarmentDelivery`는 artifact final-quality 경로의 범위가 제한되어 있다.

## 5. 재시작 때 export·consumer를 중복 실행하지 않는 저장 방식

기존 `generated_finalizer_parents.payload_json`에 `delivery`를 추가한다. 각 변경은 기존 `database.transaction()` 안에서 현재 행을 읽고 서명을 검증한 후, 변경한 payload와 새 서명을 함께 저장한다. 시작 시 읽었던 `initial`을 나중에 덮어쓰면 중간의 실제 상태를 잃으므로 사용하지 않는다.

```python
# 신규 내부 helper의 핵심. job/grant/selection 검증은 호출 전에 완료한다.
with bridge.database.transaction() as db:
    row = db.execute(
        "SELECT * FROM generated_finalizer_parents WHERE job_id=?",
        (job_id,),
    ).fetchone()
    payload = loads(bytes(row["payload_json"]))
    if row["state"] != "running" or not verify_mapping(
        {**payload, "signature": row["signature"]}, bridge.secret
    ):
        raise EvidenceRejected("GENERATED_DELIVERY_PARENT_CHANGED")
    outputs = payload.setdefault("delivery", {}).setdefault("outputs", {})
    if format in outputs:
        raise EvidenceRejected("GENERATED_DELIVERY_OBSERVE_EXISTING_OUTPUT")
    outputs[format] = {
        "state": "entering", "export_id": frozen_entry["export_id"],
        "operation_sha256": digest(frozen_entry["operation"]),
        "profile_sha256": frozen_entry["profile_sha256"],
    }
    changed = db.execute(
        "UPDATE generated_finalizer_parents SET payload_json=?,signature=? "
        "WHERE job_id=? AND state='running' AND signature=?",
        (canonical_bytes(payload), sign_mapping(payload, bridge.secret),
         job_id, row["signature"]),
    )
    if changed.rowcount != 1:
        raise EvidenceRejected("GENERATED_DELIVERY_PARENT_CHANGED")
# transaction이 완료된 뒤에만 run_frozen_export(...)를 호출한다.
```

transaction 이후 crash로 실제 호출 여부가 불명확하면 기존 native stage/request·receipt를 관측한다. 이 record를 삭제하거나 `run_frozen_export()`를 다시 호출하지 않는다. 반환된 export 결과는 원본 request ID·completion manifest·파일 digest와 함께 같은 parent에 저장한다. 재시작 후 알려진 terminal export가 있지만 후속 검사가 끝나지 않은 경우에는 보존된 artifact의 순수 파일 검사를 이어갈 수 있다. SDK export를 반복하거나 consumer를 재호출하는 `verify_bundle()` 전체 실행으로 대체하지 않는다.

consumer callback도 그 호출 직전에 같은 parent에 `consumer.entering`, consumer ID, 입력 artifact hash, comparison expectation hash를 보존한다. 실제 consumer receipt를 받으면 해당 원본 receipt/measurements를 결합해 `settled`로 바꾼다. 진입 뒤 timeout·예외·무응답이면 `unknown`으로 유지한다. 단순히 `ExportRunner`가 exception을 반환했다는 이유로 외부 효과가 없었다고 단정하지 않는다. 기존 abandonment 허가 경로에도 이 unknown을 반영하여 다른 후보에서 같은 consumer를 다시 실행하지 않게 한다.

최종 parent 결과의 새 필드는 다음처럼 구성한다. `source["result"]["generated_delivery"]["exports"][format]`이 제안 reader의 읽기 위치다.

```python
result["generated_delivery"] = {
    "output_plan_sha256": digest(frozen_plan),
    "exports": authenticated_local_export_records,
    "semantics": retained_semantic_observation,
    "garment_quality": actual_final_garment_quality,
    "external_outcome": actual_external_settlement,
    "delivery_manifests": retained_manifests,
    "consumer_comparison_refs": retained_consumer_comparisons,
    "final_quality_manifest_ref": retained_final_quality_manifest,
}
```

위 값은 producer가 원본 기록으로 만든 결과이며 입력 JSON이 아니다. 마지막 `state='settled'` 저장도 **현재 payload를 다시 읽어 merge**하고 budget reconciliation 결과와 함께 서명한다. 부모 terminal ref는 그 뒤의 인증 단계에서만 얻으므로 parent 안에 가짜 terminal ref를 미리 넣지 않는다.

## 6. 편집 가능한 ZPRJ와 실제 semantic readback

최종 ZPRJ는 이미 봉인한 선택 candidate의 원본이다. reopen 과정의 verifier-local copy가 같은 hash인지 재확인하고, 원본 selected project hash·project manifest·실제 reopen receipt·semantic receipt를 결합한 delivery manifest를 만든다. 다른 파일을 다시 저장한 후 이전 selected hash를 붙이지 않는다. 최종 process 종료 뒤에도 원본과 전달 manifest가 worker 정리 경로 밖에 남아야 한다.

semantic collector의 입력은 원래 candidate spec/생성 receipt의 expected feature manifest, 현재 선택 project, 실제 native getter 결과다. 다음 항목을 실제 관측과 대응시킨다.

| 대상 | 구현에 사용할 현재 source와 판정 |
|---|---|
| 패턴 | 새 문서에서 pattern binding을 다시 얻고 actual native contour·경계·개수·이름과 expected panel 대응을 확인 |
| 봉제 | 실제 seam inventory의 양 끝 패턴/edge, 구간, 방향을 생성 receipt의 기대 봉제와 대조. seam 수만 같다는 이유로 통과시키지 않음 |
| 원단·layer·grain·배치 | `GetFabricIndexForPattern`, `GetPatternLayer`, `GetPatternPieceGrainDirection`, `GetArrangementOfPattern`의 실제 결과와 설치된 단위/각도 교정을 이용 |
| 원단 identity | `GetFabricCount(False)`, `GetFabricNameW`, `GetFabricInfo`와 원래 source asset hash를 연결. 숨겨진 texture/material 속성은 실제 읽기 source가 없으면 unavailable |
| 최종 의복 품질 | 동일 재개방 문서·동일 measurement profile의 실제 garment quality observer 결과. 필수 metric이 unobserved면 pass 금지 |
| export 품질·consumer | frozen export profile의 실제 `ExportRunner` 결과와 원본 파일 검사 및 consumer comparison. 요구한 retopo/skinning/UV 등의 항목을 제거하지 않음 |

`NativeOwnedProjectStateSource`의 getter 수집 일부는 재사용할 수 있지만 이 클래스는 현재 full qualification을 제공하지 않는다. 그 한계를 bool 값이나 artifact hash로 대체하지 않는다. `source.collect()`가 반환한 임의 dict에 `passed`가 있다는 것만으로 editable semantics를 인증하지 않는다. 실제 getter operation·receipt, before/after document identity, expected feature digest를 함께 보존해야 한다.

근거: [관측 가능한 native state와 남은 facet](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/native_owned_project_state.py), [현재 전달 route의 범위](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/garment_delivery.py).

## 7. Terminal 인증 뒤에만 완료 판정

인증 순서는 기존 `authenticate_finalizer_terminal()` → 실제 export reader → 실제 semantic/consumer reader → `project_verified_delivery()`다.

- 기존 terminal 인증은 signed parent/result와 원본 native budget counter chain을 검증한다.
- 제안 `_read_authenticated_export(store, action, format=...)`는 보관된 broker child와 signed parent에서 export 결과를 읽고 원본 `InstanceCoordinator` request/receipt 및 `validate_request()`/`validate_receipt()`로 연결한다. exact operation·request ID·native result, manifest 내용, 실제 파일 hash를 대조한다. child의 canonical plan 문자열·child plan hash·signed parent의 `generated_delivery.output_plan_sha256`도 함께 대조한다.
- semantic reader는 원래 native receipt의 실제 측정값으로 expected feature comparison을 복원한다. consumer reader는 원래 callback journal의 terminal receipt와 실제 comparison을 인증한다. 외부 효과가 unknown이면 이 단계에서 완료될 수 없다.
- 최종 quality manifest는 선택 ZPRJ·output plan·artifact별 hash·semantic evidence·consumer evidence를 결합한다. 단순 경로 문자열을 품질 증명으로 취급하지 않는다.
- `project_verified_delivery()`는 위 reader가 만든 값에서 모든 요구 형식과 `zprj`, garment/output quality pass, 요청 consumer pass, 실제 terminal ref를 확인하여 기존 `FinalEvidence`를 만든다. 이 함수 자체를 caller JSON의 인증기로 노출하지 않는다.

알려진 수치 미달은 `quality_failed`, source가 없거나 관측이 충분하지 않으면 `source_unavailable`, 실행 효과가 불명확하면 기존 `observe_only`/unknown 경로를 유지한다. 파일이 존재하거나 ZPRJ가 열렸다는 이유만으로 `outcome="verified"`를 반환하지 않는다.

## 8. 실제 설치에서 남은 작업과 직접 확인 범위

모듈·factory를 코드와 함께 설치하고 fresh runtime마다 `generated_finalizer_sources_v1`, 필요한 measurement/semantic source, 기존 native/generated route를 등록해야 한다. process acquisition은 실제 launcher·Windows owner·launch marker·scope·budget을 만족하는 기존 공급 경로에 연결한다. 이 제안 패키지는 존재하지 않는 Windows process 또는 설치 qualification을 만들어내지 않는다.

실제 통합 시 직접 대응하는 확인 사례는 exact operation 변경 거절, parent writer 종료 뒤 호출 거절, 이전 document catalogue 거절, 모든 요구 출력/quality/consumer가 실제로 완료된 성공 경로, 누락 형식·unobserved metric 거절, consumer unknown 재호출 금지다. 전체 테스트·CI·E2E를 자동 실행하는 단계는 추가하지 않는다.

이번 패키지의 실행·검증 범위는 [README](README.md)에 기록한다. Windows/MD 최종 품질 결과, semantic getter 가용성, 설치 교정값, consumer의 실제 동작은 현재 환경에서 확인하지 않았다.

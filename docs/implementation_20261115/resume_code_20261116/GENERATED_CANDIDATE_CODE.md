# 새 의상 후보 생성: 실행·폐기·최종 전달 코드 설계

기준: `3606e179cafb8f6fc0e52b031b7112ec878a76f8` / 2026-11-16 (Asia/Seoul).

## 1. 이번 파일의 상태와 목표

`proposals/candidates/coordinator.py`는 **적용 전 제안 코드**다. 저장된 작업을 한 번만 제출하고, 이미 제출한 작업은 관측하며, 확인된 결과만 다음 단계로 넘기는 coordinator를 구체화했다. 실제 MD 실행·종료, source 발행, ZPRJ 재개방, consumer 실행을 구현한 파일은 아니다. 그 부분의 신규 port에는 구현을 넣지 않았다. 현재 MCP server/worker에 등록되지 않았고 이 문서나 파일을 추가해도 기존 `blocked` 판정은 바뀌지 않는다.

목표는 새로 생성한 작업 후보의 전체 rollback을 시작 조건에서 분리하면서, **후보 내부의 rest·봉제·소재·시뮬레이션·최종 모델 품질과 editable ZPRJ·요청 포맷·consumer 완료를 유지**하는 것이다. `existing_document`와 현재 `owned_project`의 전체 보존 경로는 유지한다. `checkpoint.valid=True`를 가공하거나 restore callback을 빈 함수로 바꾸는 방식은 사용하지 않는다.

별도 ordinary protocol-2 calibration은 실제 source를 생산하는 선행 경로다. 여기서 재사용할 `RecipeRunner`/`StageExecutionContext`/`NativeSession` 기반 후보 실행은 실제 대응 native deployment·binding·policy가 필요하다. protocol-2 관측 JSON을 `NativeSession` 또는 v3 배포 증거로 변환하지 않는다.

## 2. 기준 코드의 구체 분리 지점

| 현재 지점 | 실제 현재 동작 | 새 생성 경로에서의 처리 |
|---|---|---|
| `garment_specs.py::GarmentExecutionScope`, L310–321 | mode는 existing/owned 두 개 | `generated_candidate`를 명시적으로 추가하는 공개 schema 변경 제안 |
| `GarmentOutputProfile.requested_output`, L270–288 | editable ZPRJ 필수 | 그대로 유지. mesh만 통과했다고 batch를 완료하지 않음 |
| `garment_execution_scope.py::compile_execution_scope`, L121–168 | owned는 전체 facet·roundtrip 요구 | 생성 전용 분기를 별도 함수에 위임. 기존 두 mode는 그대로 |
| `workflows/garment.py::compile_garment_spec`, L257–260 | preserve와 ZPRJ 기본 요구 | 생성 compiler는 실제 초기 save와 생성 scope admission을 사용. ZPRJ 요구 유지 |
| `native_garment.py::run_parent`, L247–272 | full source preflight 후 checkpoint/context | 기존 함수는 기존 경로에 유지. 생성 전용 parent factory를 신규 등록 |
| `workflows/recipes.py::RecipeRunner` | `create_patterns`, `bind_patterns`, `apply_seams`와 실제 checkpoint context 존재 | 같은 writer/stages에서 직접 재사용. 별도 writer나 가짜 context를 만들지 않음 |
| `garment_repair.py::run_adaptive`, L247/273/305 | best checkpoint와 restore 필수 | 이 함수를 약화하지 않음. 후보 간 비교에는 순수 `accept_candidate`만 재사용 |
| `garment_delivery.py`, L222–236/484–497 | artifact v2는 final_quality 한정 | 후보 측정/OBJ 증거만 재사용. 이를 project delivery v1으로 바꾸지 않음 |
| `garment_delivery.py`, L522–537 | ZPRJ·요청 포맷·consumer 전달 확인 | 새 최종 verifier도 동일한 요청 집합을 끝까지 유지 |

이 설계의 단계는 다음과 같다.

`관측된 폐기 가능 worker → 실제 초기 save → 기존 생성/바인딩/봉제 stages → 후보 내부 rest·시뮬레이션·품질 → 실제 프로젝트/후보 artifact 보관 → 확인된 worker 폐기 → 새 후보 또는 선택 프로젝트의 새 검증 worker → 재개방·최종 품질·요청 포맷·consumer 확인 → 완료`

## 3. 변경 파일·함수와 새 계약

다음은 **적용할 변경 목록**이며 현재 source에 적용하지 않았다. 공개 API·schema·정책 확장은 구현 착수 시 별도 변경 범위로 다뤄야 한다.

| 적용 위치 | 구체 추가/변경 | 계약 변경 |
|---|---|---|
| `garment_specs.py` | `GarmentExecutionScope.mode += "generated_candidate"`; output root 필수 | 공개 입력 enum 확장. ownership/receipt 필드는 입력에 추가하지 않음 |
| 신규 `generated_scope.py` | `compile_generated_scope`, `admit_generated_scope`, `validate_generated_transition` | 설치된 observer의 실제 worker/document/root 증거, candidate ID, 승인된 recipe/source/한도 결합 |
| `garment_execution_scope.py` | 위 mode만 신규 scope 함수로 위임 | 기존 owned roundtrip 상수·필수 facet·existing 보호는 변경하지 않음 |
| `workflows/garment.py` | geometry·feature 요구 계산을 순수 내부 helper로 공유; 신규 `compile_generated_candidate_spec` | 기존 compiler 결과에서 blocker를 지우거나 capability를 참으로 채워 재사용하지 않음 |
| 신규 `native_generated_candidates.py` | `InstalledGeneratedCandidateRoute`, `run_generated_candidate_parent` | 같은 승인 writer·native 예산·stages를 사용하고 실제 초기 checkpoint 후 context 구성 |
| `native_runtime.py::_checkpoint_owned`, L2223–2265 | signed generated scope가 있는 경우 실제 checkpoint 경로를 해당 candidate root로 제한 | 일반 internal-path 예외를 확대하지 않음. 실제 save/path readback/alias transition 유지 |
| `workorder/native_garment_policy.py` | generated scope를 grant에 포함; 생성/검증 목적별 exact operation admission 추가 | 현재 external/destructive 분기를 우회하지 않음. generated verifier의 일회성 exact open만 별도 승인 |
| 신규 `generated_candidates.py` | 제안 coordinator와 durable batch/action store 연결 | 상위 job `domain.garment.generated_batch` 추가 제안. child는 승인된 실제 native job 사용 |
| 신규 `generated_worker_lifecycle.py` | `acquire`, `retire`, `abandon`, `observe`의 실제 host 구현 | 실제 종료/격리 정책은 신규. 현재 launcher가 제공한다고 주장하지 않음 |
| 신규 `generated_delivery.py` | `seal_candidate`, `verify_selected_project_and_outputs` | 실측된 후보와 최종 전달을 분리한 내부 receipt 계약 |
| broker job schema/worker 등록 | batch/action kind와 receipt reference 저장 | 아래 additive table; 기존 authoring dispatch/서명 journal 대체 아님 |

`generated_candidate` mode를 입력하는 것만으로 실행 권한을 얻지 않는다. mode는 의도다. 실행 전에 installed source의 worker 소유권, 원본 보호 경계, 실제 runtime/deployment, exact 계획의 서명과 native budget을 대조해야 한다.

현재 `native_garment_policy.authorize_native_garment_operation()` L123–137은 external/destructive 작업을 owned restore admission으로 보낸다. 생성 경로의 검증용 프로젝트 open은 **새 generated scope·목적·정확한 파일 hash·일회성 operation**을 검증하는 분기를 그 앞에 연결해야 한다. 이 분기 없이 기존 helper가 동작한다고 가정하지 않는다. 기존 owned restore 쪽은 그대로 남긴다.

현재 최초 save는 document alias/generation을 갱신한다(`native_runtime.py` L2255–2265). 생성 scope도 이 실제 save receipt에 결합된 transition을 journal에서 검증해야 한다. 승인된 최초 scope를 덮어써서 현재 문서와 같게 만들지 않는다.

## 4. 실제 child 실행 연결

신규 `run_generated_candidate_parent()`는 아래 순서로 기존 primitive를 호출한다. 이 목록에서 source가 없는 필수 단계는 preflight blocker이며, 성공 receipt를 합성하지 않는다.

1. 실제 `NativeSession`과 승인된 child job의 cumulative `NativeJobBudget`을 연결한다. 최초 inspect부터 예산에 포함한다.
2. `session.writer(record)` 내부에서 실제 inspect 및 `admit_generated_scope()`를 수행한다. 원본 사용자 문서/출력 경로와 분리된 worker인지 확인한다.
3. `session.checkpoint(record)`를 실제 호출하고 native save·파일·현재 path·문서 alias transition을 확인한다. 결과의 `valid`와 effect가 확인된 후에만 `StageExecutionContext`를 만든다. 이 저장은 전체 왕복 복원 보장이 아니다.
4. 기존 `RecipeRunner.create_patterns(context)`, `bind_patterns(context)`, `apply_seams(context, recipe)` 및 설치된 grainline/material/fold/arrangement handler를 같은 `NativeGarmentStages`에 연결한다.
5. 필요한 `rest_capture`를 후보 내부에서 실제로 수행한다. atomic import/retopology 등으로 identity가 달라지면 그 후보 안에서도 실제 binding/rest 갱신이 필요하다. 이전 후보의 indices·references·vertex/rest 대응은 가져오지 않는다.
6. 기존 `OwnedSimulationSource.simulate_slice()`와 실제 관측 source를 사용한다. `Simulate=True`를 convergence/fit 합격으로 해석하지 않는다. 신규 생성 실행기의 convergence 단계는 실제 요구된 관측을 사용하며 `run_adaptive()`의 restore callback을 no-op으로 대체하지 않는다.
7. 모든 native 요청이 확인된 상태에서 candidate quality를 계산하고 실제 final save 및 후보 artifact를 보관한다. signed request/result, 실제 파일 hash·profile·target·source 연결을 manifest에 기록한다.
8. child의 terminal settlement를 확인한다. 알려진 품질 실패는 다음 사전 승인 후보의 입력이 될 수 있지만, source 부재를 반복 생성으로 해결하려고 같은 실패를 되풀이하지 않는다.

기존 `NativeOwnedProjectStateSource.rebind_patterns()`는 실제 패턴 binding을 설치하지만 full rest correspondence는 설치하지 않는다. 새 생성에서는 최초 `bind_patterns()`를 기본 경로로 사용하고, identity 변화가 실제 발생한 단계에만 적합한 fresh rebind source를 연결한다. full `rebind()`의 거절을 제거하지 않는다.

## 5. record와 transaction

제안 코드의 `BatchPlan`, `CandidatePlan`, `Action`, `WorkerEvidence`, `CandidateEvidence`, `RetirementEvidence`, `AbandonmentEvidence`, `FinalEvidence`가 내부 데이터 계약이다. `Evidence`는 실제 verifier가 승인/서명/journal/artifact를 확인한 결과만 coordinator에 전달한다. API가 caller JSON을 이 객체로 직접 생성하지 못하게 한다. 객체의 boolean이나 파일 hash 자체가 권한은 아니다.

배치에서 고정할 항목은 원본 요청 hash, 허용한 후보 recipe hash 목록과 순서, quality/output profile hash, editable ZPRJ 요구, 포맷·consumer 요구, source/build/runtime 범위, 전체 시간·native-call 한도다. 후보마다 기준을 낮추지 않는다. 후보 개수 및 조정값은 기존 repair bounds와 승인한 총 예산을 넘지 않는다.

**선택 정책은 `first_full_delivery_pass_v1`로 고정한다.** 승인된 순서에서 최초로 절대 garment/output 품질, selected ZPRJ 재개방 의미, 모든 요청 포맷과 consumer까지 확인된 후보에서 종료한다. 모든 후보를 실행해서 최댓값을 찾는 정책이 아니다. `accept_candidate()`의 `known`은 같은 profile의 필수 관측이 완전한지 확인하며, `accepted`는 상대 개선을 기록하는 measurement reference 갱신에만 사용한다. 그 reference를 최종 선택된 `best`라고 부르지 않는다. 이전 reference가 다른 출력/편집 가능성 조건을 실패했다면, 새 후보의 상대 개선이 0이어도 전체 절대 조건을 통과한 새 후보를 검증·선택할 수 있다. finalization은 언제나 해당 후보의 ID/project hash/manifest에 결합된다. 알려진 final 품질 실패 후에는 그 후보의 같은 final action을 재실행하지 않고 다음 승인된 후보로 진행한다.

```sql
-- 신규 schema 제안. 이번에 DB를 생성하거나 마이그레이션하지 않는다.
CREATE TABLE generated_candidate_batches(
  run_id TEXT PRIMARY KEY,
  intent_id TEXT NOT NULL UNIQUE,
  approved_manifest_sha256 TEXT NOT NULL,
  plan_json BLOB NOT NULL,
  state TEXT NOT NULL,
  native_reserved INTEGER NOT NULL,
  native_spent INTEGER NOT NULL,
  result_json BLOB
);
CREATE TABLE generated_candidate_actions(
  action_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  action_key TEXT NOT NULL,
  intent_id TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL,
  arguments_sha256 TEXT NOT NULL,
  state TEXT NOT NULL,
  native_reservation INTEGER NOT NULL,
  broker_job_id TEXT,
  verified_receipt_ref TEXT,
  result_json BLOB,
  UNIQUE(run_id, action_key)
);
CREATE TABLE generated_candidate_records(
  run_id TEXT NOT NULL,
  candidate_id TEXT NOT NULL,
  spec_sha256 TEXT NOT NULL,
  state TEXT NOT NULL,
  worker_scope_sha256 TEXT,
  measurement_manifest_ref TEXT,
  project_manifest_ref TEXT,
  artifact_manifest_ref TEXT,
  exclusion_receipt_ref TEXT,
  PRIMARY KEY(run_id, candidate_id)
);
```

`CandidateStore.reserve()`는 `BEGIN IMMEDIATE` 안에서 승인 manifest/argument hash를 확인하고 action+stable intent+예산을 기록한다. 동일 key는 같은 argument만 허용한다. 해당 작업의 broker queue 생성도 가능한 경우 같은 transaction에 연결한다. process OS action은 반드시 호출 전 durable intent를 기록한다. 제출 응답이 사라져도 새 action/intent를 발행하지 않는다. submit 이전에 crash했는데 실제 진입 여부를 관측할 수 없는 상태 역시 자동 재제출하지 않는다.

`record_verified()`는 기존 실제 native counter와 settlement를 근거로 예약/사용량을 갱신한다. 후보 생성뿐 아니라 worker의 native 초기 관측, initial save, rest, simulation, export, final verifier의 open/read/export를 모두 합산한다. unknown 예약은 반환하지 않는다. 폐기 후에도 실제 호출 수를 복구할 수 없다면 해당 예약 상한을 보수적으로 계속 사용한 예산으로 잡는다. 남은 final 검증 예산이 없으면 새 후보를 시작하지 않는다.

캐시 receipt 재검사는 historical evidence의 서명·hash·해당 action 연결을 확인하는 것이다. 이미 종료된 과거 worker가 지금도 fresh/live여야 한다고 요구하지 않는다. 반대로 새 side effect에 들어갈 때에는 그 action의 현재 실제 worker를 다시 확인한다. source·profile·입력의 변경을 숨기고 cached 결과를 재사용하지 않는다.

## 6. unknown worker를 별도 처리하는 실제 경계

정상 `retire()`는 terminal native settlement·writer 해제·실제 process 종료·runtime fence를 요구한다. 그러나 native outcome이 영구히 unknown인 경우 이 경로만 두면 다음 후보로 못 넘어간다. 그래서 제안 코드는 **다른 lifecycle action인 `abandon()`**을 분리했다.

`ReceiptVerifier.permit_unknown_disposal()`이 허용하려면 처음 승인된 batch의 installed lifecycle policy에 폐기 가능한 해당 worker의 종료 권한이 있어야 한다. 실제 process 소유권/시작 identity/Windows session·user·실행 파일과 original protected root를 대조한다. `generated_candidate=true` 같은 caller 값으로 허용하지 않는다. 정상 running job을 단지 아직 응답하지 않았다는 이유로 unknown으로 분류하지 않으며, 실제 journal의 unknown 또는 승인된 timeout/failure 조건을 확인한다.

신규 `generated_worker_lifecycle.abandon()`의 구현 순서는 다음으로 고정한다.

1. durable abandonment intent에 기존 unresolved action ID와 **원래 worker의 실제 process identity**를 기록한다. 기존 native request 상태는 unknown으로 유지한다.
2. 같은 broker transaction에서 worker가 새 native admission을 받지 못하도록 fence하고 grant/queue 소유권을 철회한다. 이미 native에 들어간 요청을 성공/실패로 판정하지 않는다.
3. kernel process handle을 실제로 열어 creation identity·실행 파일·session/user를 다시 대조한다. PID 숫자만으로 종료 대상을 선택하지 않는다. 원본 사용자 문서 process 또는 보호 경계를 확인할 수 없는 process는 거절한다.
4. **별도 승인된 host 종료 권한**으로 그 handle의 process에 일회성 종료를 요청한다. 기존 `launch_fixed_md()` guard를 제거하거나 launch marker를 지우는 동작이 아니다. 이 OS 종료/확인 helper는 현재 source에서 공급된 것으로 확인되지 않았으며 구현 대상이다.
5. 동일 handle의 실제 종료와 runtime fence를 관측한다. 종료 요청의 반환값만으로 종료됐다고 기록하지 않는다. 이 종료도 불확실하면 같은 abandonment action을 관측하고 추가 종료/새 MD 시작을 자동 반복하지 않는다.
6. 해당 candidate와 산출물은 `abandoned_unknown`으로 선택 제외한다. 증거 파일은 남기고 native unknown 결과를 settled로 수정하지 않는다. 파일이 뒤늦게 생겨도 선택 대상으로 복귀시키지 않는다.
7. 종료/격리가 확인된 뒤에만 **다음 사전 승인 recipe**에 별도 action/intent·새 worker/document/output namespace를 부여한다. old request, recipe 실행 상태, indices/rest, 미확정 artifact를 재사용하지 않는다.

`GeneratedPorts.abandon()`과 `acquire()`에 이 실제 구현 및 권한이 없으면 제안 coordinator도 `observe_only`에 머문다. 현재 환경에서 자동 복구가 이미 가능하다는 주장이 아니다.

unknown consumer 작업이나 worker 밖의 미확정 외부 효과는 이 abandonment로 해결할 수 없다. verifier는 그 경우 permit을 반환하지 않고 기존 consumer action의 관측을 요구한다. consumer가 이미 진입했는지 확인되지 않는 경우도 permit을 거절한다. 새 intent로 같은 consumer import/전달을 재실행하지 않는다.

## 7. 최종 ZPRJ·요청 포맷·consumer 연결

`GarmentOutputProfile`의 editable 요구를 유지하므로 후보가 OBJ 품질을 통과해도 아직 batch 완료가 아니다. 후보 worker 종료 전에 실제 ZPRJ save receipt·파일 hash와 후보 artifact manifest를 보관한다. 이 디렉터리는 worker의 폐기 대상 작업 root 밖에서 소유권과 쓰기 범위를 분리한다.

신규 `verify_selected_project_and_outputs()`는 다음을 실제 수행해야 한다.

1. 확인된 새 검증 worker에 selected ZPRJ의 읽기 원본 hash를 결합한다. sealed 원본은 변경하지 않고 검증용 복사본의 hash를 대조한 뒤 **그 정확한 파일만** 승인된 open operation으로 연다.
2. 재개방된 문서에서 새 indices/bindings/references/rest를 관측한다. 이전 후보의 native 참조를 들여오지 않는다. 생성한 panel contour·seam endpoint/interval/direction·internal/fold/grainline·사용 소재/texture·avatar/배치 등 요청된 의미 상태와 실제 초기 환경의 관련 상태를 확인한다. 입력 spec은 의도이며 readback이 아니다.
3. 필요한 facet은 compiler가 실제 사용한 기능과 요청한 editability/quality에서 정한다. 임의 복합 사용자 문서의 unused 상태 전체 복원은 요구하지 않지만, 실제 생성물에 존재하는 미지원 요소나 품질에 영향을 주는 미관측 값은 `unknown`으로 남겨 완료를 거절한다. count=0 하나로 trim/graphic 등의 부재를 합성하지 않는다.
4. 재개방된 프로젝트에서 **최종 전달할 모든 요청 포맷을 새 승인 action으로 export**하고 그 실제 파일을 기준으로 garment/final mesh 품질을 다시 확인한다. 후보 비교용 OBJ를 final project 일치 증거로 재라벨링하지 않는다. 이 final export는 batch에서 미리 승인한 별도 단계이며 old export retry가 아니다.
5. 선택한 ZPRJ 자체의 hash·종속 자산과 재개방 의미 관측, 최종 포맷의 dependency closure/품질/consumer를 묶어 최종 manifest를 만든다. requested formats를 줄이거나 `require_consumer`를 false로 바꾸지 않는다.

### 기존 consumer 코드의 정확한 연결

새 final delivery adapter의 borrowed session은 기존과 같이 parent writer와 stages를 사용해야 한다. native export를 새로 승인 없이 호출하는 callback을 consumer 설정에 넣지 않는다.

```python
# 기존 호출 형식. 실제 installed profile/binding/source를 전달하는 연결 코드다.
runner = ExportRunner(
    borrowed_session,
    output_root=final_bundle_root,
    binding=reviewed_binding,
    runtime_fingerprint=actual_runtime_fingerprint,
    approved_source_roots=approved_source_roots,
    protected_paths=original_protected_paths,
    inspectors=installed_format_inspectors,
    consumer=installed_consumer if output.require_consumer else None,
    quality_observer=qualified_output_quality_observer,
    garment_quality_observer=qualified_final_garment_observer,
    limits=limits,
)
# profile의 consumer_id / consumer_expectation / required_level을 요청과 대조한다.
exported = runner.run(profile, filename=profile.expected_files[0])
```

`ExportRunner.run()` → `run_bundle()` → `verify_bundle()`가 실제 adapter를 호출하고 결과를 비교한다. 현재 source의 `workflows/export.py` L315–341/L353–370이 이 연결이다. consumer의 실제 측정 비교는 `artifacts/consumer.py::compare_consumer_measurements(observation, expectation, *, require_materials)`가 담당한다. caller가 `consumer_state="passed"`를 넣거나 비교 없이 measurement dict를 복사하지 않는다.

현재 `garment_delivery.py` L423–439의 ZPRJ 저장 연결은 `workflow.save_project`와 `ExportRunner.run_bundle(required_level="dependency_closure")`다. 이것은 실제 저장/파일·dependency 확인에는 재사용할 수 있지만 **재개방 후 editable 의미 검증을 제공하지 않는다**. 위의 새 `GeneratedProjectVerifier` 공급자가 그 간극을 채워야 한다. 현재 full `OwnedProjectStateSource.rebind()`를 통과한 것처럼 표시하지 않는다.

최종 완료는 `FinalEvidence`에 선택 project hash, 실제 reopen/semantic 관측, 최종 garment·output 품질 통과, 정확히 `{"zprj", *requested_formats}`의 manifest, 필요한 모든 실제 consumer comparison이 함께 있을 때뿐이다. known final 품질 실패는 다음 승인된 후보로 진행할 수 있고, source 부재는 해당 source 작업으로 돌아가며, unknown consumer는 관측 전용으로 멈춘다.

## 8. 제안 코드의 현재 한계와 연결 작업

구현된 제안 파일의 범위는 stable action/intent 예약, known prefix 관측, 고정 profile의 `accept_candidate`, 후보의 sealed 결과 선택, 별도 worker 폐기 경계, 최종 조건 확인이다. `CandidateStore`, `GeneratedPorts`, `ReceiptVerifier`는 현재 존재하는 public API가 아닌 **추가할 내부 port**다. `Protocol` 선언은 구현이나 mock이 아니다.

실제 적용 시 남는 연결은 (1) broker CAS/queue 및 누적 예산, (2) 실제 전용 worker acquire/retire/abandon와 OS handle 기반 종료 권한, (3) generated scope/native policy, (4) 실제 초기 save와 stage parent, (5) 요구된 feature/rest/quality sources, (6) 선택 ZPRJ의 재개방 의미 verifier, (7) 기존 format/consumer adapter다. 공급이 없으면 해당 단계에서 정확한 blocker를 반환해야 한다.

이 작성에서는 production source·DB·설정·host를 변경하지 않았고 테스트나 MD 실행을 하지 않았다. 코드의 실행 가능성을 host 검증으로 주장하지 않는다. 전체 회귀·CI·E2E를 이 설계에 자동 추가하지 않는다.

## 소스 근거

- [현재 GarmentSpec/output/scope](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/garment_specs.py)
- [현재 compiler와 phase 완료](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/workflows/garment.py)
- [기존 recipe primitive/context](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/workflows/recipes.py)
- [현재 native parent](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/native_garment.py)
- [native policy/외부 효과 admission](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/workorder/native_garment_policy.py)
- [실제 checkpoint와 path transition](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/native_runtime.py#L2216-L2277)
- [candidate 비교와 기존 adaptive restore](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/garment_repair.py)
- [기존 simulation native 단계](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/garment_simulation.py)
- [기존 artifact/프로젝트/consumer delivery](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/garment_delivery.py)
- [ExportRunner와 verify_bundle 연결](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/workflows/export.py)
- [실제 consumer 측정 비교](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/artifacts/consumer.py)

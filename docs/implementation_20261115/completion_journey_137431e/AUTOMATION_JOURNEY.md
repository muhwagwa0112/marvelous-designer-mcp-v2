# 실제 생성·납품 여정의 자동화 코드 준비

기준: `muhwagwa0112/marvelous-designer-mcp-v2`의 `137431e7efb9a5ce55d50d0724560c28587603ce`.
이 문서의 Python 파일과 diff는 **적용 전 코드**다. 현재 production source를 바꾸거나 Windows/Marvelous Designer를 실행하지 않았다. 기존 함수, 이번에 추가하는 함수, 실제 호스트에서만 채울 수 있는 입력을 아래에서 구분한다.

## 1. 이번 파일과 적용 위치

| 패키지 파일 | 적용 대상 / 역할 |
|---|---|
| `patches/01_normal_settled_finalizer.patch` | 기존 `src/marvd_mcp/generated_finalizer_resume.py`; 정상 parent commit 뒤 child 결과 기록이 끊긴 경우의 회수 |
| `patches/02_acquisition_native_admission.patch` | 기존 `src/marvd_mcp/native_runtime.py`; 실제 acquisition 승인 경로와 journal에 기록하는 `inspect(stages=..., stage_key=...)` 내부 옵션 |
| `patches/03_owned_launch_intent.patch` | 기존 `src/marvd_mcp/windows_md_launch.py`; 실제 WMI launch marker에 미리 정한 동일 attempt ID 결합 |
| `proposals/generated_acquisition.py` | 신규 `src/marvd_mcp/generated_acquisition.py`; 전용 프로세스 획득, bootstrap, 실제 avatar import/readback, 정식 생성 plan 준비 |
| `proposals/generated_acquisition_policy.py` | 신규 `src/marvd_mcp/workorder/generated_acquisition_policy.py`; 정확한 batch 승인에서 제한된 acquisition 권한 발급 |
| `proposals/generated_preparation.py` | 신규 `src/marvd_mcp/generated_preparation.py`; 실제 disposable 준비 host를 확인하고, 승인된 동일 프로세스를 한 번 종료 |
| `proposals/generated_journey.py` | 신규 `src/marvd_mcp/generated_journey.py`; 실제 route 등록, 입력·승인 고정, broker 진행, 미제출 증명에 따른 재개 |

새 내부 테이블은 `generated_acquisitions`와 `generated_unpublished_recoveries` 두 개다. 전자는 승인된 worker 획득의 단계·원문·서명·CAS version을 보관하고, 후자는 미제출임을 확인한 원래 오류와 증명을 보존한다. 준비 host 종료 기록은 broker authority 아래 `generated-preparation/<run_id>.json`에 서명하여 남긴다. 이 패키지는 스키마 변경을 실행하지 않으며, 실제 적용 때 위 변경 범위를 함께 반영해야 한다. 새 외부 의존성은 없다.

Root가 준비한 production route/phase/import lineage/candidate patch와 다른 담당자의 measurement/finalizer/consumer 코드도 함께 설치한다. 이 파일들을 문서 디렉터리에 두는 것만으로 runtime registry가 채워지지는 않는다.

## 2. 빈 registry를 실제 producer까지 연결하는 한 진입점

신규 `install_generated_journey(bridge, *, installed_bundle)`은 다음을 수행한다.

1. `production_route.build_production_routes(bridge, installed_bundle=...)`로 **실제** `InstalledNativeGarmentRoute` 객체를 만든다.
2. 해당 객체를 `bridge.observation_adapters['native_garment_routes_v1']`에 등록한다.
3. 같은 profile ID마다 `InstalledGeneratedCandidateRoute`를 만든다. 기존 `RetainedGeneratedCandidateRequestFactory`, 신규 실제 Windows acquisition source, 기존 broker finalizer를 호출하는 delivery driver를 넣는다.
4. `native_generated_candidate_routes_v1`과 `generated_acquisition_source_v1`에 위 객체를 등록한다.

적용 hook은 기존 `create_v3_runtime()`에서 finalizer source registry를 구성한 **뒤**다. 고정 설치 모듈을 사용한다.

```python
from .installed_generated_bundle import GENERATED_BUNDLE
from .generated_journey import install_generated_journey

install_generated_journey(bridge, installed_bundle=GENERATED_BUNDLE)
```

`GENERATED_BUNDLE.PRODUCTION_ROUTES`의 key와 생성 route key가 정확히 같아야 한다. 같은 profile의 실제 `GeneratedFinalizerSource`도 `generated_finalizer_sources_v1`에 있어야 한다. JSON이 callback/class/module 경로를 지정하는 방식은 없다.

배포 후에는 수정판 broker를 정상 종료·재시작한 상태에서 사용해야 한다. 신규 runner의 `BrokerClient.ensure(autostart=True)`는 **없는 broker를 시작하고 실제 queue worker가 존재하게 하는 기능**이다. 이미 떠 있는 broker의 Python module을 reload하거나 source 버전을 증명하는 기능으로 설명하지 않는다. 진행 중·unknown 작업을 종료하여 이 조건을 맞추지 않는다.

기존 근거: [실제 route port와 advance](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/native_generated_candidates.py#L20-L190), [실제 native factory](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/native_garment.py#L123-L149), [resident broker 시작](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/broker/client.py#L109-L143).

## 3. 한 MD 인스턴스 제한을 지키는 실제 시작 순서

기존 `launch_fixed_md()`는 MD가 하나라도 살아 있으면 두 번째 실행을 거절한다. 기존 generated worker는 보호할 original과 PID/문서가 달라야 한다. 또한 `native_scope()`는 준비 bridge의 **전체 output roots**를 original scope에 넣으며, disposition은 worker outputs와 그 roots가 겹치면 거절한다.

따라서 첫 실행은 전용 Windows 환경에서 다음 순서로 구성한다.

1. 실제 `launch_fixed_md()`와 기존 bootstrap/ordinary dispatcher 설치 경로로 만든 **disposable 준비 host**를 사용한다. 기존 `install_disposable_calibration_host(...)`가 발행한 실제 signed host policy가 있어야 한다. 사용자 작업 중인 문서를 임의로 disposable이라 표시하지 않는다.
2. 준비용 native deployment와 worker deployment의 runtime/output roots를 분리한다. 준비 anchor의 original scope를 임의로 축소하지 않는다. worker roots는 worker deployment의 허용 roots 아래에 두되 준비 roots 밖이어야 한다.
3. 신규 `freeze_preparation_anchor(ordinary_engine, anchor_session, snapshot, worker_bridge, host_id=...)`가 실제 host policy, WMI marker, owner/session, 같은 물리 프로세스의 ordinary/native 관측을 확인한다. `snapshot`은 실제 `anchor_session`에서 얻은 `ObservedSnapshot`이어야 한다.
4. 아래의 정확한 batch manifest에 이 anchor와 종료 정책을 포함해 기존 destructive confirmation을 소비한다.
5. 신규 `retire_preparation_anchor(...)`가 physical authoring admission → 기존 ordinary writer → 실제 native writer를 잡는다. 설치 source가 일치하는 resident broker, ordinary owner/pending, 현재 문서 scope, 살아 있는 기존 approval, 실제 launch identity를 다시 확인한다. queued/running/unknown 작업이 있으면 종료하지 않는다.
6. 서명한 `termination_entering`을 먼저 남기고 `HeldWindowsProcess(..., terminate=True).terminate_and_wait(...)`를 한 번 호출한다. 실제 exit 관측을 보존한 뒤에만 worker acquisition이 시작된다.

종료 응답이 끊기면 동일 프로세스의 exit/확정된 PID 재사용만 관측한다. 종료를 다시 보내지 않는다. 이미 종료된 원문을 회수하는 것은 approval 만료 뒤에도 가능하며, 새로운 종료 시도에는 유효한 승인이 필요하다. 기존 사용자 원본·출력 파일·native unknown 기록을 삭제하지 않는다.

이 방식은 지원 여부가 확인되지 않은 MD multi-instance flag에 의존하지 않는다. 별도 host/session 사용도 가능하지만, 자동으로 다른 컴퓨터에 명령을 전달하는 transport를 이 패키지가 구현했다고 주장하지 않는다. 여기의 실행 코드는 한 전용 Windows host에서 승인된 준비 프로세스를 종료하고 worker를 순차 실행하는 경로다.

기존 근거: [실제 launcher와 이전 attempt 보호](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/windows_md_launch.py), [실제 disposable host 정책](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/calibration.py#L56-L164), [original scope의 roots](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/workorder/native_garment_policy.py#L22-L38), [worker의 original 보호](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/generated_worker_lifecycle.py#L208-L240).

## 4. 디자인·asset·승인은 실행 전에 고정한다

신규 `prepare_candidate_designs(specs, *, curve_assets, approved_source_roots)`는 root의 실제 `lower_sampled_design(...)`를 호출한다. `host_sampled` curve가 있으면 검증된 `declared_polyline_mm_v1` 원본으로 line pieces와 seam/partial interval/notch/opening/fold 참조를 함께 낮춘다. 원본 spec 전체, 변환된 spec, source asset SHA를 batch manifest에 함께 남긴다. 승인 후 다시 lowering하거나 다른 spec으로 바꾸지 않는다.

`CandidatePlan.spec_sha256`은 변환 완료된 `candidate_specs[candidate_id]`의 digest다. 기존 `BatchPlan`의 후보 순서, budget, deadline, quality/output profile, 요청 형식, consumer 요구를 유지한다. 신규 `freeze_generated_batch(...)`가 다음 실데이터를 manifest에 고정하고, 그 digest를 넣은 새 immutable `BatchPlan`을 반환한다.

| 필드 | 실제 입력/권한의 의미 |
|---|---|
| `candidate_specs`, `design_sources` | 승인 전 확정한 spec과 원본·변환·곡선 source |
| `worker_roots` | 후보별 `candidate/<id>/acquire`, `candidate/<id>/final/acquire`의 서로 독립적인 새 경로 |
| `avatar_assets` | 실제 OBJ path/hash, 설치 profile ID, source units, asset-bound landmark triangles, measurement paths |
| `acquisition_policy` | 설치된 producer/policy 파일의 실제 SHA, bundle ID, 제한된 preparation 허용, worker당 최초 runtime contract read 1회 |
| `worker_lifecycle_policy` | 실제 original scope hash, RETIRE 및 명시적으로 선택한 경우만 ABANDON, bounded wait |
| `preparation_anchor`, `preparation_policy` | 앞에서 관측한 owned 준비 host와 그 동일 프로세스의 정확한 종료 승인 |

신규 `approve_generated_batch(engine, plan, manifest, confirmation_token=...)`는 기존 `authorize_intent()`와 `GeneratedCandidateStore.register_approved()`를 그대로 사용한다. capability는 기존 store가 요구하는 `workflow.generated_candidates`, risk는 `destructive`, intent는 고정 `run_id`다. `input_required`이면 아직 등록·실행하지 않는다. `local_edits_allowed=False`이므로 이 batch 승인을 자체 발급으로 대체하지 않는다.

실행 시 새로운 worker의 구체 scope가 나오는 것은 이 승인 후다. acquisition issuer는 frozen batch의 actual source·asset·operation/budget 조건에서 **그 worker의 두 exact API와 read-only 관측만** 도출한다. 생성 child는 실제 `authorize_intent(... workflow.garment_authoring ...)`로 구체 plan 승인을 만들고 기존 broker admission을 통과한다. 허용 근거는 batch에 묶인 `allow_prepared_local_edits` 정책이며, fixture grant나 full-restore qualification을 만들어 넣지 않는다.

deadline은 실제 approval의 `expires_at` 이하여야 한다. 기존 batch store가 이를 검사한다. 만료 후 plan/intent를 새로 만들어 unknown 작업을 이어 실행하지 않는다.

기존 근거: [exact batch approval 검증](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/generated_store.py#L102-L165), [SDK 호출 없는 child admission](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/broker/garment.py#L13-L79).

## 5. acquisition의 실제 호출과 결과

신규 `InstalledGeneratedAcquisitionSource.acquire(action, store)`의 순서는 다음과 같다.

`prepared → launch_entering → launched → bootstrap_entering → bootstrapped → contract_entering → contract_ready → native_entering → sealed`

각 단계는 실제 source SHA·action arguments·approval을 묶은 signed SQLite row를 CAS로 전진시킨다.

- **프로세스:** `launch_fixed_md(attempt_id=<action에서 도출한 고정 UUID>)`, 실제 WMI marker의 process creation/executable hash/Windows SID+session 대조, `HeldWindowsProcess` 확인. 다른 살아 있는 MD를 우회하지 않는다.
- **bootstrap:** 최초에 실제 `bridge.session(pid)`. 불확실한 bootstrap은 기존 signed receipt를 `bootstrap_probe()`로 회수한다. menu trigger가 이미 존재하면 UI를 재전송하지 않는다. native bootstrap 별도 경로에서는 menu trigger 부재를 미전송 증거로 사용하지 않는다.
- **계약 발견:** 실제 `session.read('runtime_manifest')` 1회, 원래 request ID로 `authenticate_native_budget_contract()`. 이 최초 contract 발견은 기존 구조상 parent native budget 개시 전이다. 따라서 frozen policy에 1회를 별도로 명시하며 이후 SDK counter에 포함됐다고 계산하지 않는다.
- **관측·avatar:** 실제 `NativeGarmentStages`와 `session.native_job_budget(action.action_id, action.native_reservation, seconds=<최초 저장한 값>)` 아래에서 journaled fresh inspection → exact `ImportOBJW` → avatar-only `ExportOBJW` → journaled current inspection을 수행한다. instance/doc scope와 pattern 수를 실제로 확인한다.
- **물리 입력:** 원본 OBJ와 실제 readback OBJ를 읽어 qualified coordinates로 mm 변환한다. 각 승인된 landmark vertex의 위치 대응이 유일하게 맞을 때만 barycentric landmark와 measurement path 길이를 계산한다. asset index를 근거 없이 export index로 복사하지 않는다.
- **생성 plan:** 실제 root route의 `_environment()`와 기존 `compile_garment_spec()`, `GarmentPlanStore.save/load()`, 정식 `authorize_intent()`를 호출한다. 아직 native 생성 child를 실행하지 않는다. actual prepared request를 source receipt에 보존한다.
- **seal:** `NativeJobBudget.reconcile()`와 기존 `_native_terminal()`의 실제 signed receipt/counter chain이 ready인 경우만 `WorkerEvidence`와 source를 seal한다.

`current_avatar_observation()`은 실제 asset SHA, avatar_ref, 현재 document_id, original request/receipt, mm landmarks와 다음 measurement 형태를 반환한다.

```python
{"availability": "observed", "unit": "mm", "value": measured_value,
 "coverage": 1, "source_receipts": original_receipts, "avatar_ref": actual_avatar_ref}
```

설치 bundle의 `AVATAR_PROFILES[profile_id]`에는 실제 paired `import_operation`, `readback_operation`, `coordinates`, `position_tolerance_mm`, `source_receipts`가 필요하다. 이 코드의 첫 concrete asset 경로는 OBJ다. rig/skin 원본이 필요한 디자인을 OBJ만으로 충족했다고 처리하지 않는다. 읽기 프로파일·avatar landmark 대응·units·asset이 없으면 구체 `GENERATED_REQUIRED_INPUT:...`로 첫 native mutation 전에 또는 해당 실제 readback 직후 중단한다.

기존 근거: [실제 bootstrap 구현](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/native_runtime.py#L253-L396), [실제 native parent budget](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/native_job_budget.py), [실제 child request 재사용](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/native_generated_candidates.py#L20-L37).

## 6. 생성 이후에는 기존 durable coordinator를 이어 쓴다

신규 `advance_generated_journey(bridge, run_id, profile_id=...)`는 실제 준비 host exit 확인 → resident broker 확보 → 기존 `advance_native_generated_batch(...)`를 호출한다. 생성 child는 existing atomic `submit_child()`로 queue와 action을 같은 transaction에 묶는다. root의 phase 구현은 실제 생성·재봉·재료·배치·simulation·물리 품질·ZPRJ seal을 수행한다.

후보의 성공은 `generated_candidate_sealed`다. 원래 output profile/format/consumer는 삭제하지 않고 최종 verifier에서 실행한다. 기존 `GeneratedWorkerDisposition`이 실제 정산·runtime fence·grant 정리·동일 프로세스 exit를 확인한 후 새 verifier를 획득한다. verifier는 실제 저장된 selected ZPRJ를 다시 열어 설치된 finalizer provider/consumer를 실행한다. full final quality·모든 requested format·consumer 확인 후 verifier retirement까지 끝나야 기존 coordinator가 `completed`를 반환한다.

`run_generated_journey(..., max_wait_seconds=60)`은 새 daemon이 아니다. 이미 수락된 child가 queued/running인 동안에만 기존 `BrokerClient.status(wait_ms<=1000, after_version=...)`로 상태 변화를 기다리는 bounded runner다. 시간 한도에 도달하면 같은 run/action locator를 반환한다. 다시 호출해도 동일 run을 관측·전진하며 unknown native/consumer를 새 intent로 반복하지 않는다.

PatternJSON 전체 교환으로 문서가 바뀌는 고급 phase는 root의 별도 generated import lineage patch와 함께 적용한다. 기존 owned-fixture `_accept_owned_garment_document()`를 가짜 fixture 근거로 재사용하지 않는다. 실제 import receipt, 현재 scope, rebind/material restoration 확인 후에만 generated identity를 업데이트한다.

## 7. 중단 상태별로 가능한 재개를 구분한다

| 실제 보존 상태 | 이번 코드의 행동 |
|---|---|
| prepared action은 있지만 output 경로가 아직 없음 | 같은 승인된 경로와 action으로 순수 directory/claim 생성 완료 |
| output은 존재하지만 signed ownership이 없음 | `GENERATED_OUTPUT_OWNER_UNPROVED_OBSERVE_ONLY`; 남의 경로를 빈 디렉터리라는 이유로 소유하지 않음 |
| launch_entering, global marker가 저장한 이전 marker와 정확히 같음 | 기존 launcher가 WMI Create 전에 marker를 먼저 쓰는 불변식으로 미발행 증명; 같은 attempt의 최초 launch 가능 |
| 같은 launch attempt의 starting/unknown marker | 재launch 금지. 실제 원래 process/marker 관측 필요 |
| bootstrap_entering, 원래 receipt 있음 | 실제 receipt 회수. UI 재전송 없음 |
| menu bootstrap trigger/receipt 모두 없고 native-bootstrap 별도 경로도 아님 | 기존 trigger-before-delivery 불변식에 한해 최초 bootstrap 진입 가능 |
| contract_entering, 원래 native request 있음 | 동일 request를 authenticate. 결과 미확정이면 보류 |
| contract_entering, 원래 request 없음 | 실제 native writer를 잡고 다시 부재 확인 후 최초 read만 허용; action/intent/deadline 유지 |
| acquisition native stage known completed | 기존 단계 receipt를 재사용. parent counter/deadline 초기화 없음 |
| acquisition native stage pending/unknown | journal/budget이 거절. import/export 반복 금지 |
| GENERATE/FINALIZE의 reserved 또는 unknown, child 연결 없음 | 아래 transaction 증명이 모두 성립할 때만 동일 intent를 최초 publish |
| child가 이미 queued/running | 기존 broker 결과만 대기 |
| child unknown, native/consumer uncertain | SDK/consumer 재실행 금지. 기존 observation/disposition 규칙 유지 |
| signed settled finalizer parent는 있고 child만 unknown | §8의 원본 인증 후 그 동일 child terminal CAS |
| 만료 | 새 effect/새 publish 금지. 이미 저장된 원문·종료·finalizer last-write 인증 범위는 유지 |

신규 `_resume_unpublished_child()`는 `BEGIN IMMEDIATE` 안에서 **실제** `generated_actions.child_job_id IS NULL`, source/evidence 없음, 같은 intent의 `native_garment_intents` 없음, 같은 intent/finalize action을 가진 jobs 없음, 정확한 승인·arguments·deadline을 확인한다. existing `submit_child/submit_finalizer`는 queue insert와 child binding을 원자적으로 하며 native runner는 그 durable child를 요구한다. 따라서 이 경로에서 위 기록의 부재는 native 진입 전이라는 증거다. error 문자열이나 `args_invalid`만으로 상태를 바꾸지 않는다.

실제 orphan child/intent, missing schema, 기존 bound child가 있으면 거절한다. 기존 job/native 기록을 prune/delete한 환경에는 이 부재 증명을 적용하지 않는다. 이전 error_type와 서명한 proof를 별도 table에 남긴 뒤 unknown→reserved를 CAS하고, 기존 submit 함수에 **동일 action/intent**를 전달한다. `is_new=True`를 위조하거나 native budget을 reset하지 않는다.

기존 근거: [atomic generation child](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/generated_store.py#L418-L460), [atomic finalizer child](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/generated_store.py#L462-L540), [existing once/observe](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/generated_candidates.py#L241-L258), [native pending/writer 부재 증명](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/state/coordinator.py#L26-L70).

## 8. 정상 finalizer parent commit 뒤 crash를 실제로 닫는 diff

기존 normal finalizer는 signed parent에 `state='settled', result=<원래 결과>`를 commit한 다음 반환한다. 이 경로는 `last_write_recovery`를 만들지 않는다. 기존 recovery가 settled parent에서도 그 marker를 요구하면 broker child 결과 기록 직전 crash가 영구 보류된다.

`01_normal_settled_finalizer.patch`는 이 경우를 기존 interrupted-write recovery와 분리한다. 기존 parent 서명, 실제 reopen 기록, counter chain, semantic source, 원래 export/observer/consumer receipt와 모든 artifact를 인증한다. 정상 완료에는 `authenticate_delivery(..., read_only=True)`를 사용하여 이미 만들어진 delivery manifest와 결과를 확인한다. status/reason/semantic hash/reopen/generated_delivery/native budget이 원래 signed result와 정확히 같아야 한다.

그 뒤 `store.jobs.reconcile_generated_finalizer(job_id, expected_unknown_result, deepcopy(original_result))`로 **동일 unknown child만** terminal 상태로 CAS한다. 정상 parent를 recovery 명의로 덮어쓰거나, 없는 consumer 증거를 만들거나, MD/Blender를 다시 호출하지 않는다. 이미 recovery가 남긴 marker가 있는 경우의 기존 규칙은 유지한다.

기존 근거: [normal parent commit](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/broker/generated_finalizer.py#L240-L253), [기존 회수 경로](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/generated_finalizer_resume.py#L180-L247), [delivery 원문 인증](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/generated_delivery_completion.py#L874-L1013).

## 9. 적용 전 확인 범위와 직접 남는 조건

이번 작업은 코드·상태 전이·실제 함수 연결을 준비했다. 테스트, CI, MD, Blender, 실제 process termination을 실행하지 않았다. root의 패키지 L1/patch 적용 확인은 별도로 보고한다.

적용 판정은 다음으로 좁힌다: 세 diff가 정확한 base에 적용됨; 신규 모듈이 지정된 경로에 설치됨; bootstrap hook이 같은 bridge에 native/generated/finalizer 세 registry를 실제로 구성함; 동일 raw source와 approval으로 action→acquisition→prepared plan→child→candidate→retire→verifier→finalizer가 연결됨; unknown 및 expired 경계에서 새 native/consumer effect가 발생하지 않음. 요청하지 않은 전체 회귀·감사 절차는 추가하지 않는다.

실제 호스트에서만 확정할 조건은 설치된 .237 executable/SDK signature에 맞는 paired build/calibration records, 실제 avatar/디자인 입력, 실제 UI/bootstrap·dispatcher 설치, 현재 owner/pending, 원래 승인 deadline, consumer 설치/실제 실행 결과다. 값을 임의로 만들어 이 조건을 통과시키지 않는다. 입력이 준비되면 위 구현은 별도 추상 factory를 다시 요구하지 않고 명시된 entry와 기존 authority로 실행한다.

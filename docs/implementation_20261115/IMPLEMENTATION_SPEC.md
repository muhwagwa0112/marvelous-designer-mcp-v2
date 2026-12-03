> [!WARNING]
> **SUPERSEDED (2026-12-03):** 이 문서는 역사 기록이며 실행 기준이 아닙니다. 최신 단일 코드 수준 구현 계획은 [`docs/MASTER_IMPLEMENTATION_PLAN.md`](../MASTER_IMPLEMENTATION_PLAN.md) 및 [`docs/MASTER_TASKS.json`](../MASTER_TASKS.json)을 참조하십시오.

# Marvelous Designer MCP 코드 수정 명세

최종 모델링 품질, 사람의 개입 없는 작업 진행, 중단 복구의 안정성을 함께 높이기 위한 구현 명세다. 기존의 패턴·봉제 adapter, native return 계약, checkpoint, broker, export 검증을 재사용한다. 기능을 성공으로 호출하는 것과 의도한 의상이 올바르게 완성되는 것을 각각 판정한다.

- 대상: `muhwagwa0112/marvelous-designer-mcp-v2`, `main`의 `64bd4ae8d74c914970bea66d4c7e559177f43016`.
- 기준일: 2026-11-15. 이번 준비 단계에서 main이 같은 commit임을 다시 확인했다.
- 환경: 저장소는 Python `>=3.11,<3.13`, Windows MD 연결을 전제로 한다. 현재 분석 환경에서는 MD·Blender를 실행하지 않았다.
- 상태: 구현 전 변경 명세. 아래 새 함수·자료형·job kind는 제안이며 기존 구현이나 검증된 native API로 오인하면 안 된다.
- 작업 범위: 코드 수준 수정 준비와 독립 검수. 원본 소스 수정, 테스트 실행, commit, push는 포함하지 않는다.

# 합격 기준

이번 검수의 합격 대상은 이 변경 명세다. 실제 소프트웨어의 최종 합격에는 명세대로 구현한 코드와 대상 MD에서 얻은 직접 결과가 필요하다.

1. 기존에 확인한 오류마다 수정 파일·함수·호출 연결·실패 처리·직접 확인 사례가 있어야 한다.
2. 모델링 품질에는 패턴, 곡선, 부분 봉제, 내부선, 소재, 착의, 관통, 최종 표면·UV·재질 전달이 포함되어야 한다. 없는 관측값을 0이나 합격으로 바꾸지 않는다.
3. 자동화는 입력 명세에서 결과물까지 이어지고, MCP 연결 종료·native timeout·broker 재시작·사용자 편집을 서로 다른 사건으로 처리해야 한다.
4. 안정성은 모든 native 변경 진입점의 소유권, 결과 의미, 부분 완료, checkpoint, 재시작을 일관되게 다뤄야 한다. 결과가 불명확한 변경은 자동 재전송하지 않는다.
5. 공식 문서와 실제 빌드 차이는 capability 조건으로 처리한다. 존재가 확인되지 않은 API, mesh 대응, headless 실행을 전제하지 않는다.
6. 품질·자동화·안정성 검수자가 각각 수정 필요 사항을 제시하고, 해당 사항을 반영한 동일 버전의 명세에 모두 `ACCEPT`를 반환해야 한다. 판정은 명세의 구현 준비 상태에 한정한다.

제품의 성공 조건도 고정한다. `execution_state=completed`는 실행 완료, `quality_state=pass`는 해당 요구 품질 통과, `delivery_state=verified`는 요청 출력 검증을 뜻한다. 의상 작업의 `completed`는 세 조건과 필수 단계의 완료가 모두 충족될 때만 허용한다. 관측 불가, 지원 불가, 예산 소진, 사용자 취소는 서로 다른 결과이며 성공으로 합치지 않는다.

# 수정 순서와 범위

| 작업 | 수정 대상 | 해결할 문제 | 선행 작업 |
|---|---|---|---|
| P01 | dispatcher·결과 계약·job 집계 | 실패를 성공으로 감싸는 오류, partial·interrupted 오판 | 없음 |
| P02 | batch preflight·return 계약 | 잘못된 참조·expect, NaN carry, slice 누적 오류 | P01 |
| P03 | broker·lease·journal·일반 문서 작업 | 서버 종료, 재개, 중복 변경, 사용자 편집, checkpoint | P01 P02 |
| P04 | morph·curve·draft·interval | 순차 이동의 잘못된 중간 도형, 곡선·절단·부분 봉제 | P01 P02 |
| P05 | build capability·native adapters | JSON·CPX 차이, 부분 봉제 반환값, material·export 차이 | P01 |
| P06 | 재수입·semantic rebind·소재 보존 | internal/fabric 식별자, fold 누락, 물리값 손실·동시 쓰기 | P03 P04 P05 |
| P07 | avatar·mesh 관측·품질 계산 | 하드코딩 치수, 측정 누락의 합격, 관통·응력·봉제 오판 | P04 P05 P06 |
| P08 | GarmentSpec·compiler·runner | 사용자 Python 모듈 없이 의상 전체 생성·수정 | P03 P04 P05 P06 |
| P09 | adaptive simulation·repair | 고정 step 의존, 이유 없는 반복, 품질 회귀 | P07 P08 |
| P10 | retopology·export·consumer | all-quads만으로 완료, UV·재질·변형 품질 누락 | P07 P09 |
| P11 | package·legacy wrappers·MCP 표면 | 설치 후 script 부재, 상태 조회 경로 단절 | P03 P08 P10 |
| P12 | 직접 확인 사례·호환성 전환 | 변경 범위의 재현·확인, 저장 형식 전환 | 각 해당 작업 |

전체를 한 번에 바꾸지 않는다. P01·P02의 국소 오류 수정부터 시작하고, P03·P05의 실행 계약을 세운 다음 품질과 자동화 기능을 연결한다. 아래 공개 API·저장 형식·패키지 구조 확장은 구현 승인 시 변경 범위를 명시해야 하며, 이번 명세 작성은 그 변경을 실행하지 않는다. 새 외부 의존성은 기본안에 없다.

# 공통 계약

## 결과와 효과

기존 `models.ResultStatus`를 유지한다. `partial`, `failed`, `interrupted` 같은 하위 workflow 값은 그대로 외부 enum에 넣지 않는다. `shared/workflow_results.py`를 새 dependency-free 모듈로 두고, **등록된 workflow 이름별 adapter**만 내부 결과를 해석한다. 일반 dict의 임의 `status` 필드는 정상 payload일 수 있으므로 자동 승격하지 않는다.

제안 함수:

```python
normalize_workflow_result(workflow: str, payload: object,
                          *, native_started: bool) -> dict
aggregate_stage_result(receipts: list[dict], *, cancelled: bool) -> dict
```

정규화된 결과는 `status`, `reason_code`, `error`, `native_started`, `effect_state`, `postcondition_state`, `success_scope`, 원본 `result`를 갖는다. `changed`는 기존 boolean 호환 필드로 남기되, 미확정 효과는 `effect_state=unknown`을 권위값으로 사용한다. `changed=False`만으로 미실행이나 무변경을 추론하지 않는다.

| 내부 관측 | 외부 status | 효과·상위 작업 처리 |
|---|---|---|
| native 진입 전 검증 거절 | precondition_failed | native_started=false, effect_state=none |
| 실패 반환과 미적용이 확인됨 | error | effect_state=none, 다음 변경 중단 |
| 앞 단계는 적용됐고 다음 단계가 실패 | error | effect_state=partial, 적용된 prefix 보존 |
| timeout·응답 상실·readback 충돌 | unknown_outcome | effect_state=unknown, 원본 request 정산만 수행 |
| 읽기 workflow의 정상 payload 반환 | ok | success_scope=call_returned; 의상 품질 완료로는 집계 불가 |
| 변경 API가 VoidReadback이고 관측 미확정 | unknown_outcome | effect_state=unknown, postcondition_state=not_checked 또는 unavailable; 관측 뒤에만 단계 확정 |
| 검증된 단계 완료 | ok | effect_state=applied 또는 none, postcondition_state=passed |
| api_batch의 slice partial | ok + result.phase=partial | 다음 slice 가능, 상위 작업 완료 불가 |
| simulate_for의 ok=true, 0<steps_done≤slice 요청량 | ok + result.phase=partial_progress 또는 completed_steps | 시간 예산 종료는 정상 진척. 확정한 step만 credit하고 잔여량 continuation |
| simulate_for의 ok=false, 잘못된 step count 또는 응답 상실 | error 또는 unknown_outcome | 알려진 실패와 미확정 효과를 구분, 원본 호출 자동 반복 금지 |
| 취소 요청 접수, native 미정산 | cancel_requested | cancel flag 보존, parent는 observing/unknown; 원본 request만 관측 |
| 취소된 parent의 native 정산 완료 | 조회 envelope는 ok, 내부 job_state는 cancelled | 실제 native receipt는 그대로 보존, 다음 단계 시작 금지 |

`VoidReadback`은 기존 `contracts/return_rules.py` 의미를 유지한다. `None` 반환은 효과의 증거가 아니다. 읽기 workflow 성공도 물리 품질의 증거로 승격하지 않는다.

wire-level `postcondition_state`는 기존 shared protocol의 `passed/failed/not_checked/not_applicable/unavailable`만 사용한다. 사용자용 quality의 `unknown`과 wire enum을 섞지 않는다.

## 문서와 객체 식별

제안 `DocumentIdentity`는 `pid`, OS process creation time, native plugin session ID, broker의 `document_id`, `document_epoch`, 현재 파일 식별자를 포함한다. PID나 파일명만으로 동일 문서라 판단하지 않는다. 문서 열기·새 프로젝트·복원·패턴 재수입은 epoch를 증가시킨다.

제안 `SemanticRef`는 `garment_id/panel_id/shape_id/edge_id` 또는 `fabric_id/seam_id`, 현재 epoch, native locator, source geometry·material·seam digest, 관측 receipt를 보유한다. native index는 현재 epoch 안에서만 사용할 수 있다. `mesh_epoch`는 remesh·PD 변경·retopo 등 vertex/face 대응이 바뀌는 사건에 별도로 증가한다.

서버가 소유하는 단계마다 관련 패턴·내부선·봉제·소재·avatar pose의 관측 hash를 갱신한다. pattern count가 같아도 변경을 잡아야 한다. 실제 UI 편집을 서버 lock으로 막을 수는 없다. native 진입 직전 guard와 단계 완료 후 readback이 예상과 다르면 남은 변경을 멈추고 재계획한다.

## 품질 데이터

```text
QualityMetric = {
  name, value: number | null, unit,
  availability: observed | unavailable | invalid | not_applicable,
  sample_count, coverage, method, source_receipts,
  document_epoch, mesh_epoch, region, threshold,
  verdict: pass | fail | unknown | not_applicable,
  reason_code
}
```

필수 metric의 누락·샘플 0·stale epoch·불명확한 대상은 `unknown`이다. `not_applicable`은 GarmentSpec과 output profile에서 사전에 정한 경우에만 허용한다. 예를 들어 static 출력에 skin weights가 불필요할 수 있지만, 측정에 실패한 응력을 not_applicable로 바꾸면 안 된다. optional metric 누락도 관측 범위를 결과에 남긴다.

# P01 결과 정규화와 정확한 완료 판정

**원인과 위치.** `plugin/marvd_mcp_dispatcher.py::_execute_one`은 workflow 반환 dict를 기본 `status=ok`로 감싼다. 일부 workflow만 상태 필드를 복사하고 `morph_patterns`, `delete_patterns`, `pattern_bounds_3d`는 빠져 있다. `engine.py::workflow`, `server.py::_run_job/_run_api_job`, `jobs.py::complete`, `simulation_jobs.py::_run`이 이 결과를 받는다. [소스](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/64bd4ae8d74c914970bea66d4c7e559177f43016/plugin/marvd_mcp_dispatcher.py)

**수정.** `_execute_one`의 workflow 분기 직후 공통 normalizer를 호출한다. 현재 별도 처리 5개와 위 3개, `api_batch`, `simulate_for`를 명시적인 adapter registry에 넣는다. 나머지는 기존 payload를 보존하되 성공 범위를 call_returned로 한정한다. envelope와 내부 상태가 충돌하면 더 보수적인 결과를 선택하고 원본 둘을 보존한다. engine은 정규화 결과를 덮어쓰지 않는다. 상위 job은 필요한 단계 receipt가 모두 확인된 경우에만 complete한다.

`api_batch`는 partial 여부와 실패 여부를 각각 누적한다. `stop_on_error=False`에서 이전 slice 실패가 있었으면 마지막 slice가 성공해도 전체 실패다. `simulate_for`는 실제 `steps_done`을 request ID별로 한 번만 누적하고, 시간 예산에 따른 정상 slice 종료와 오류/취소를 구별한다. 인증 응답의 `ok=True`와 `0<steps_done≤requested_steps`이면 그만큼 진척을 확정하고 잔여 step만 다음 request로 계획한다. `ok=True, steps_done=0`은 `SIMULATION_NO_PROGRESS`로 멈추며 무한 continuation을 만들지 않는다. 범위 밖/타입이 잘못된 count는 증거 오류로 unknown, 응답 상실도 unknown, `ok=False`는 확인된 prefix를 보존하고 마지막 호출 효과에 따라 failed/unknown으로 분류한다. 정상 return만으로 수렴이나 품질 합격을 기록하지 않는다.

**직접 확인 사례.** native 호출 전 거절된 morph의 외부 결과가 precondition_failed인지, 한 번 변경 후 실패가 partial effect인지, batch 이전 slice 실패가 최종에 남는지, interrupted drape가 stage/refine를 진행시키지 않는지, 정상 시간 제한 slice는 진척을 한 번만 credit하고 남은 step만 한 번 수행하는지 확인한다.

# P02 batch preflight와 slice 계약

**위치.** `shared/authoring_batch.py::{validate,_check,_plain,_resolve,execute,_carry}`, `engine.py::{api_batch,_run_batch_slices}`, `contracts/return_rules.py`. 현재 validate는 전체 참조 그래프와 expect 조합을 검증하지 않고 `_check`의 type 분기가 min 조건을 무시한다. [소스](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/64bd4ae8d74c914970bea66d4c7e559177f43016/src/marvd_mcp/shared/authoring_batch.py)

**제안 함수.** `compile_batch(calls, return_contracts) -> CompiledBatch`를 두고 native 진입 전에 한 번 실행한다. call ID는 비어 있지 않은 유일한 문자열이며 생략 시 기존 순번 문자열을 유지한다. `$ref`는 앞선 call만 가리키며 args/kwargs 깊이 전체를 검사한다. 존재하지 않거나 forward/self/cyclic 참조, 잘못된 key 타입, `$ref`와 일반 dict 필드 혼합을 거절한다. return shape가 알려지면 key/index 가능 여부도 사전 검사하고, 실행 후 값에 의존하는 조건은 그 call 직전 검사한다. 사전에 알 수 없는 반환값을 안다고 가정하지 않는다.

`expect`는 literal equality 또는 `{type?, min?, not?}`의 알려진 비어 있지 않은 조합이며 조건은 모두 AND로 평가한다. `min`은 유한 수, numeric type과만 조합한다. bool은 int/float 취급하지 않는다. 빈 dict, 알 수 없는 키·type, 무한값을 거절한다. 기존 literal dict 비교가 필요하다면 명시 `{equals: ...}` 계약을 추가하고 모호한 dict를 자동 해석하지 않는다. native 함수별 `BooleanSuccess`, `NonNegativeIndex`, `VoidReadback`, JSON status 등은 `expect`와 별도로 확인한다. partial seam의 0은 별도 성공 code이지 object index가 아니다.

args·kwargs·carry는 유한 JSON 값과 기존 depth/size 제한을 통과해야 한다. `_plain`은 NaN·Inf를 거절한다. JSON으로 보존할 수 없는 opaque native 결과가 다음 slice에 필요하면 이를 spec/compiler 단계에서 하나의 제한된 원자 operation으로 묶을 수 있을 때만 허용한다. 무기한 UI 점유를 하며 계속 실행하지 않는다.

legacy client의 `md_draft.py::_expect_ok`도 같은 검증 함수를 재사용한다. server만 수정하고 fallback client가 type/min의 이전 해석을 유지하지 않도록 한다.

`start/seed`는 외부 클라이언트가 임의로 지정하는 재개 인터페이스가 아니다. broker의 compiled payload hash, 완료된 prefix, 문서·instance·capability epoch, 이전 receipt와 결박된 continuation만 전달한다. current call은 그 prefix의 다음 항목이어야 한다. refs는 가능한 경우 SemanticRef로 보존하고 dispatch 직전 현재 locator로 해석한다. 기존 raw API index 인자는 자동 의미 추측을 하지 않으며 관련 카탈로그 변경 시 재개를 거절한다.

**직접 확인.** missing/forward ref 배치가 native 0회, `{type:int,min:0}`에 -1 거절, bool int 거절, unknown expectation 키 거절, NaN carry 거절, 변조된 seed·epoch 거절, valid partial continuation 1회만 진행을 확인한다.

# P03 durable 작업과 문서 소유권

## 일반 문서 경로를 실제로 연결

`server.py::md_simulation_run`은 현재 server_owned 작업이며 연결 종료 때 취소된다. 기존 `md_domain_run` broker 경로는 설치 deployment와 fixture grant를 요구하므로 그대로 호출을 바꿔서는 일반 문서가 실행되지 않는다. 다음 접점을 함께 바꾼다. [서버](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/64bd4ae8d74c914970bea66d4c7e559177f43016/src/marvd_mcp/server.py) [worker](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/64bd4ae8d74c914970bea66d4c7e559177f43016/src/marvd_mcp/broker/worker.py)

| 접점 | 구체 변경 |
|---|---|
| `broker/authoring.py` 신규 | 일반 문서 등록, authoring scope·intent 검증, 기존 native runtime을 만드는 trusted factory, 단계 실행 진입점 |
| `workorder/policy.py` | `authoring.batch`, `authoring.simulation`, `authoring.garment` job kind와 별도 resolver 추가. 기존 fixture policy를 느슨하게 바꾸지 않음 |
| `broker/documents.py`, `ownership.py` | ordinary document identity·현재 사용자 권한·output roots·artifact scope 기록 및 instance 소유권 연결 |
| `broker/worker.py::default_runner` | fixture 전용 `require_project_document` 전에 authoring job 분기. 등록된 runtime factory만 선택 |
| `broker/worker.py::mutation_allowed` 및 결과 분류 | authoring grant를 별도 검증. native_started/effect/postcondition 및 필수 단계·품질·출력 집계 |
| `broker/client.py`, `domain_services.py` | 동일 canonical state root의 submit/status/cancel/result를 사용, stable intent dedupe |
| `server.py` | simulation·garment·durable batch를 broker 제출로 연결, job backend 식별 및 기존 polling/resource route 연결 |

ordinary grant는 document identity, 허용 garment/pattern 범위, 허용 동작·input/output roots, 유효 기간·취소 정책을 갖는다. 같은 사용자가 다른 문서를 승인한 grant로 현재 문서를 덮어쓰지 못한다. source path나 client가 보낸 dict만으로 권한을 인정하지 않는다. 일반 문서 등록은 관측된 실제 instance와 현재 grant 발급 주체를 묶는다. 기존 policy 서명·권한 경계를 재사용하고 raw Python·임의 executable은 입력으로 받지 않는다.

구체 호출 경로는 다음으로 고정한다. 아래 신규 함수는 일반 문서용 기능이며 fixture 우회 예외가 아니다.

1. `server.md_garment_run/md_api_batch/md_simulation_run` → `Engine.authoring_submission(plan, intent_id, ...)` 신규 내부 함수. 이 함수는 immutable payload와 최대 위험, exact target/output scope를 계산한다. `security.py::authorize_intent` 신규 내부 함수를 기존 `Engine._guard`와 공유하여 이미 허용된 local edit policy 또는 exact operation의 one-time confirmation을 적용한다. 기존 `_guard`의 dict/None 공개 동작은 wrapper로 보존한다.
2. `authorize_intent`는 단순 client의 approved boolean을 받지 않는다. 기존 `ConfirmationStore`의 유효한 소비 기록 또는 installation의 허용 policy를 근거로, installed server의 신뢰된 로컬 채널에 바인딩된 제한된 approval receipt를 발급한다. receipt는 policy ID, plan/payload hash, 위험·동작·roots·target, expiry, nonce를 포함한다. 같은 의도에 대해 승인 소비와 receipt 재조회는 기존 결과를 재사용하며 중복 승인을 요구하지 않는다.
3. `broker.authoring.register_authoring_session(intent, approval_receipt, observed_instance)`가 유일한 durable grant issuer다. broker가 receipt 신뢰성·현재 설치 policy·실제 process creation time/plugin session·document registry를 직접 확인하고 nonce/intent와 session row를 원자 기록한다. 결과는 `authoring_session_id/grant_id`이며 request에 grant 본문을 임의로 넣어 확장할 수 없다. 확대된 동작/roots/다른 문서는 새로운 승인 범위가 필요하다.
4. `JobWorker._resolve_policy`는 kind가 authoring.*인 경우 `broker.authoring.resolve_authoring_policy(job, registry, installation)`를 호출한다. 그 외는 기존 `workorder.policy.resolve_execution_policy`를 유지한다. request allowlist·JOB_KINDS·mutation kinds·broker 제출 validator도 이 분기를 인식한다.
5. `JobWorker.default_runner`의 authoring 분기는 `broker.authoring.create_authoring_runtime`을 호출한다. registry가 선택한 검증된 runtime profile로만 기존 legacy/installed runtime을 만든다. 사용자 입력 factory, fixture_ref 위조, fixture guard skip을 허용하지 않는다.
6. 일반 grant는 `policy_type=authoring_v1`인 별도 exact-field schema로 검증한다. `native_runtime.NativeSession._call_v4`가 호출하는 `broker/ownership.py::validate_policy_grant`는 이 타입에서 `validate_authoring_grant`로 분기하고, 기존 fixture schema/검증은 그대로 유지한다. `workorder.policy.revalidate_policy_grant`를 쓰는 경로도 같은 discriminator router를 거친다. ordinary validator는 full admission context, plan hash, document/epoch, roots, expiry/revocation, allowed operation을 요구한다.
7. native claim chain인 `plugin/marvd_mcp_v3.py::dispatch_one_v4 → ipc_v4.DispatcherPortV4.claim → shared/fence.FenceAuthority.check_v4 → state/execution.ExecutionStore.enter_native`에서 ordinary grant의 현재 유효성·scope를 read-only authority로 재검증하고 같은 grant hash를 permit/CAS에 사용한다. client가 보내는 hash 자체는 권한이 아니다. legacy `_execute_one`도 동일 authoring scope 검사를 한다.

새 일반 작업은 기존 broker runtime 모드와 legacy MD adapter 모두에서 사용할 수 있도록 연결하되, 지원되지 않는 설치 조합은 실행 전 unavailable로 반환한다. MD 설치·라이선스 사용 가능·plugin 초기화·실행 세션은 작업 시작의 선행조건이다. 기존 bootstrap이 해결할 수 있는 상태만 자동 복구하고, `PYTHON_NOT_INITIALIZED`에서 검증되지 않은 headless/자동 로그인/무인 plugin 실행을 약속하지 않는다.

## lease와 fencing

`engine._native_lock`은 유지하되 문서 전체 logical edit의 소유권으로 사용하지 않는다. instance별 OS interprocess lock과 broker store의 owner/lease generation을 결합한다. 하나의 garment job은 material capture부터 필요한 checkpoint·생성·simulation·export까지 동일 소유권을 유지한다. 짧은 native slice 사이에는 UI thread를 내주지만 다른 자동 변경 job에 소유권을 내주지 않는다.

**모든 변경 진입점**인 단일 `api_invoke`, workflow, api_batch, batch_edit, simulation, legacy script adapter, UI/native bridge에서 같은 ownership token을 전달한다. plugin/native 실행 직전에 현재 instance·document epoch·generation·활성 request를 검증한다. 기존 단발 작업은 implicit short lease를 얻어 호환한다. stale worker의 queued request는 새 generation에서 실행하지 않는다. 서버 쪽 lock만 추가하고 native 경계를 빠뜨리면 이 작업은 완료가 아니다.

read/status/cancel 요청은 논리 lease 때문에 막지 않는다. 단, scene export/checkpoint/일부 native read처럼 UI thread가 필요한 동작은 native queue 규칙을 그대로 따른다. cancel은 실행 중 native를 강제 종료하지 않고 다음 안전 경계에서 멈춘다. heartbeat 만료는 고장 신호이지 탈취 허가가 아니다. 진행 중 native 요청이 정산되고 대상이 idle임을 확인하기 전에는 새 owner가 변경을 시작하지 않는다.

## journal과 재개

`broker/store.py`의 기존 SQLite 저장소에 versioned parent/stage/attempt/dispatch 기록을 추가한다. 새 데이터베이스나 별도 queue 제품을 만들지 않는다. intent key의 unique insert와 payload hash 비교를 하나의 transaction으로 수행한다. 같은 key·같은 hash는 기존 job 조회, 같은 key·다른 hash는 충돌이다.

필수 기록은 `parent_job_id`, `attempt_id`, `stage_id`, compiled spec/payload hash, capability key, document identity·epoch, owner generation, checkpoint ID, slice range, carry, request ID, prepared/sent/entered 시각, 인증 receipt, 완료된 prefix, quality evidence, cancel flag다. hash에만 의존하지 말고 재개에 필요한 immutable payload 자체를 저장한다. native dispatch 전에 request ID와 intent를 영속화한다. transport의 send 여부 기록도 연동하며 PREPARED row만 보고 미발송이라 가정하지 않는다.

### transport에 연결하는 변경 계약

legacy `ipc.py::DispatcherClient.submit` 내부의 UUID 생성·request 작성·queue publication을 분리한다. 신규 내부 함수의 계약은 다음과 같다.

```python
prepare_request(operation, risk, *, ownership_context, timeout,
                confirmation_token=None,
                expected_scene_fingerprint=None) -> PreparedDispatch
submit_prepared(prepared: PreparedDispatch, *, journal_dispatch_id: str) -> dict
```

prepare는 실제 pump/instance와 deadline을 확인하고 하나의 request ID를 만든 뒤 최종 signed envelope를 반환한다. 모델 변경은 하지 않는다. target_instance·deadline·payload는 이후 변경하지 않는다. 부모 stage가 그 exact envelope와 request ID를 broker journal에 commit한 뒤에만 submit_prepared를 호출한다. submit_prepared는 journal과 request hash·owner를 확인하고 기존 `history → unpublished file → signed publishing marker → os.replace(queue) → published marker/wake`를 사용한다. signed history를 기록하기 전에 queue에 내보내지 않는다. 기존 submit은 단발 작업에 implicit lease와 journal record를 붙여 이 두 함수를 호출하는 호환 wrapper가 된다. 이미 published/entered인 request ID를 다시 publish하는 기능은 없다.

v4 경로는 기존 immutable command/permit/claim 구현을 재사용한다. `NativeSession._call_v4`의 request 생성과 `DispatcherClientV4.publish` 사이에 부모의 `StageExecutionContext.record_prepared` hook을 둔다. journal commit 실패 시 publish하지 않는다. publish 내부의 `ExecutionStore.record_command`, permit, queue publication, `DispatcherPortV4.claim`의 CAS, signed receipt는 그대로 단일 authority다. 이미 있는 v4 실행 기록을 별도 방식으로 중복 발행하지 않는다. broker DB와 execution DB 사이의 crash는 request ID/immutable hash로 reconciliation하며 원자 transaction이라고 허위 가정하지 않는다.

| schema/검사 위치 | 명시할 필드와 의미 |
|---|---|
| 신규 `AuthoringContextV1` 내부 계약 | parent_job_id, attempt_id, stage_id, intent_id, compiled_plan_sha256, document_id/epoch, owner_generation, grant_id/hash, slice_start, confirmed_prefix_sha256 |
| legacy `models.DispatchRequest` | negotiated `authoring_context_version=1`과 authoring_context를 strict typed field로 선언. 모든 field와 operation/carry는 기존 서명 입력에 포함 |
| `shared/protocol.py::{validate_request,correlation,validate_receipt,validate_marker}` | 확장 사용 시 같은 strict schema·correlation을 검증. 기본 v3 읽기 envelope와 확장 envelope를 명시 구분하고 알 수 없는 field를 허용하지 않음 |
| v4 request/command/fence | 기존 job_id·step_id·document_generation·policy_grant_sha256를 parent/attempt journal과 결박. compiled plan/slice prefix는 ordinary grant 또는 signed authoring context의 hash에 포함. 기존 plan_sha256의 operation digest 의미는 바꾸지 않음 |
| legacy plugin `_claim_request/_execute_one`, v3/v4 native claim | signature·target·document·grant·fencing 확인 이후에만 native_started를 기록. forged/missing/stale context는 no-entry receipt |
| legacy `_read_response`와 shared receipt validation | request ID·instance뿐 아니라 context/compiled plan/owner generation을 상관검증하고 원본 envelope와 일치한 receipt만 수용 |

새 plugin은 `mutation_ownership_contract=authoring_v1` capability를 광고한다. 이 계약을 켠 plugin은 모든 mutation에서 유효한 context를 요구하며 token 없는 구형 writer의 우회 실행을 거절한다. 구형 plugin은 새 durable mutation 경로에서 지원 불가이고 unguarded fallback을 하지 않는다. 기존 읽기·과거 receipt 해석은 version별로 유지한다. v3/v4 strict field set·command hash·bundle contract를 함께 갱신해야 하며, 일부만 배포하여 필드를 무시하는 조합은 허용하지 않는다.

전체 순서는 `broker intent/request commit → transport signed history/command+permit → publishing/queue publication → native claim/entry → signed receipt → broker settlement`다. queue의 부재, PREPARED row, broker sent flag만으로 no-send를 확정하지 않는다. 인증된 not_submitted/미진입 settlement를 근거로만 미실행을 판정한다. continuation의 start/seed와 prefix는 이 request와 같은 compiled plan·epoch·grant에 결박된다.

| 재시작 시 증거 | 행동 |
|---|---|
| transport가 확실히 미발송임을 입증 | 같은 단계의 아직 실행하지 않은 call 전송 가능 |
| native entered 또는 발송 여부 불명확 | unknown으로 보존, 기존 request receipt 조회·정산만 |
| 인증 성공 receipt와 대상 사후조건 일치 | 완료 prefix 확정, 취소되지 않았으면 다음 단계 continuation 생성 |
| 실패와 no-effect 확인 | 실패 기록, 원인이 수정된 새 attempt에서 미실행 단계만 계획 |
| native 실패 후 부분 효과 | 현재 상태 관측, 소유권·복구 권한에 따라 checkpoint 복원 또는 범위별 재계획 |
| MD restart·문서 교체·외부 편집 | 이전 locator 폐기, 기존 실행은 재개하지 않음. 승인 범위의 checkpoint를 복원한 새 attempt만 가능 |

기존 `jobs.py`의 unknown_outcome terminal 정책을 일반 put로 우회하지 않는다. `broker/store.py`에 version/CAS 조건의 `settle_attempt`와 `create_continuation`을 두어 이전 attempt는 영수증 정산 기록을 보존하고 parent가 새 attempt를 가리키게 한다. 새 continuation은 확정된 prefix 이후만 수행한다. 취소된 parent는 late success를 받아도 자동 재개하지 않는다. `request_status` 정산과 의상 전체 재개는 별개다.

실행 주체는 broker의 `JobWorker.reconcile_pending(max_requests, deadline)` 신규 메서드다. `broker/service.py`가 소유하는 worker loop에서 startup의 `store.reconcile_running` 다음과 queue drain 사이에 pending native request만 제한적으로 관측한다. 새로운 background 검수 서비스나 전수 polling을 만들지 않는다. 이 메서드는 기존 transport의 read-only observe/receipt validation→`settle_attempt` CAS→현재 grant·소유권·문서·prefix 재검증→`create_continuation`과 queued row의 원자 insert 순서로 동작한다. cancelled parent, 아직 불명확한 native request, expired/revoked grant, 외부 편집에는 enqueue하지 않는다. `md_job_get/status`는 저장된 상태와 관측 결과를 반환할 뿐 실행 재개를 발동하지 않는다. broker가 유일한 scheduler다.

취소는 `cancel_requested` flag와 terminal job state `cancelled`를 구분한다. 실행 전 취소는 즉시 cancelled, 실행 중 미확정 native는 flag를 유지하고 observing/unknown, 정산 뒤에는 적용된 prefix/receipt를 보존하여 cancelled다. 원래 native 성공 receipt를 취소 receipt로 변조하지 않는다. `JobWorker.classify_job_result`, store의 parent 집계, legacy `jobs.JobStore.complete`에 이 대응을 명시적으로 추가한다. CommonResult를 사용하는 cancel/status 도구는 접수 단계 `cancel_requested`, 최종 조회 성공 `ok`와 nested `job_state=cancelled`로 projection한다. job resource의 상태 필드는 cancelled를 그대로 쓴다. 이후 late success는 evidence만 갱신하고 parent를 completed/queued로 바꾸지 않는다.

`md_job_get`, `md_job_cancel`, job resource/result resource는 job ack의 `backend` 또는 저장된 locator로 broker/local job을 정확히 찾는다. `md_broker_*`와 같은 상태를 보여야 한다. broker 작업은 server의 `owned_jobs`에 넣지 않고 `server.close()`가 취소하지 않는다. 결과에 `survives_disconnect=true`는 실제로 이 경로를 쓸 때만 표시한다.

## checkpoint

`api_batch`의 `checkpoint`를 `bool | None`으로 바꾸고 None은 단일 invoke와 같이 파괴적·scene replace 작업 앞에서 자동 저장한다. 기존 명시 False는 유지한다. garment runner는 허가된 stage boundary에서 한 번 capture하고 개별 setter는 중복 저장하지 않는다. checkpoint 실패 시 destructive stage 미실행. checkpoint 자체 timeout도 원본 request를 정산하며 재저장을 자동 반복하지 않는다.

복원은 현재 문서 소유권, source checkpoint hash, 소재 sidecar, 이후 사용자 편집 여부를 확인해야 한다. 사용자 편집이 있으면 자동 복원하지 않는다. prune은 active job·unknown attempt·best checkpoint·recovery가 참조한 checkpoint와 소재 sidecar를 보호한다. 최종 성공/명시 종료 이후 기존 retention 규칙에 맡긴다.

# P04 패턴과 봉제 기하

## 순차 morph의 안전성

`shared/authoring_edits.py`의 현재 frame 선검사 후 point별 MovePatternPoint 실행을 바꾼다. 목표 frame 전체가 단순 polygon이어도 첫 point만 옮긴 중간 도형은 교차할 수 있다. 예: 10 mm 사각형의 +20 mm 평행 이동. [소스](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/64bd4ae8d74c914970bea66d4c7e559177f43016/src/marvd_mcp/shared/authoring_edits.py)

제안 `plan_safe_point_moves(before, target, constraints, budget)`는 **실제 API 호출 순서대로** 각 부분 polygon을 검사한다. orientation·선분 교차·collinear overlap·zero edge·중복 anchor·최소 면적을 포함한다. 큰 이동의 `ceil(distance/max_step)`을 상한으로 잘라 step을 키우지 않는다. 허용 call 수 안에서 순서 변경·adaptive step 축소로 안전한 경로가 없으면 native 진입 전 거절한다. 이동 중 native readback이 예상 형상에서 벗어나면 나머지 계획은 폐기한다.

curved outline, 내부선·다트·봉제·notch는 outline 점만 바꾸어서는 보존되지 않는다. `plan_pattern_edit`가 anchor/control points/internal shape에 같은 설계 변환을 적용하고 shape·edge ID와 seam interval·길이/ease 제약을 함께 다시 검증한다. 지원하지 않는 curve 배치는 in-place morph를 거절한다. 재생성 adapter는 P06의 보존 조건을 만족할 때만 fallback으로 선택한다.

## 곡선 표현과 절단

`geometry/curve_codec.py`를 의미 해석의 출발점으로 재사용한다. 현재 codec은 line과 한 쌍 control point의 cubic을 해석하지만 polyline_through·긴 bezier run은 host sampling이 필요하며 `sampler_available()`는 False다. 이를 일반 curve evaluator로 간주하지 않는다. `geometry/model.py`의 `Contour/Segment/GeometryTolerance`와 `geometry/outline.py::{flatten,signed_area,validate_path,validate_outline}`의 bounded subdivision·면적·교차 검사를 확장한다. 별도 geometry library를 중복 작성하지 않는다. [codec](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/64bd4ae8d74c914970bea66d4c7e559177f43016/src/marvd_mcp/geometry/curve_codec.py)

공통 segment 연산은 검증된 line/cubic 경로와 native dense sampling 경로를 구분한다. closed contour는 마지막 anchor→첫 anchor 및 closure 주변 control run까지 검증한다. 확인되지 않은 layout은 곧은 선으로 근사해 commit하지 않는다. native sampling이 필요한 draft는 preview에 미해결 부분을 표시하고 mutation 전 해당 build adapter를 요구한다.

`md_geom.py::Seg.crossings`는 line의 해석적 근, cubic의 coordinate polynomial에서 derivative 분할과 bracket root를 사용한다. 접점 근, 내부 sample의 정확한 0, 끝점 중복, 구간 전체 일치(절단선과 겹침)를 각각 처리한다. 결과에 `crossing/touch/overlap`을 구분하여 `_cut`은 sign-changing crossing만 분할 경계로 쓴다. 접선 touch를 단순 교차 개수에 더하지 않으며 overlap은 명시 정책이 없으면 거절한다. 허용오차는 좌표 단위 mm와 곡선 길이에 연결하고 roots를 정렬·병합한다. 곡선은 de Casteljau로 분할하며 cut 전후 면적·winding·부분 호길이를 검사한다. 임의 고정 sample 200개로 교차 부재를 확정하지 않는다.

`models.py::DraftPoint`는 유한 좌표와 허용 point_type만 받는다. `pattern_drafts.py::{validate,_bounds,_measurement_width,scale_draft,preview}`가 같은 logical segment 표현을 공유하도록 바꾼다. bounds는 control point의 bounding box가 아니라 line/cubic의 실제 극값으로 계산한다. control point를 polygon vertex로 이어 미리보기하거나 chord를 seam 길이로 쓰지 않는다. default 3% 오차는 의복별 ease/gather 계약으로 대체한다. shoulder를 bust로 매핑하거나 전체 panel을 같은 비율로 늘리지 말고 P08의 측정 constraint에 연결한다.

## 부분 봉제와 개구부

`md_geom.py::mirror_assembly`, `open_edges`, `check_openings`, `adapters/sewing.py`, `workflows/recipes.py`를 연결한다. seam endpoint는 `panel_id, shape_id, edge_id, normalized_arc_interval=[s,e], reverse`로 표현한다. `0≤s<e≤1`, finite가 필수다. 범위는 Bézier parameter t가 아니라 **호길이 비율**이다.

관측 경로도 함께 수정한다. `geometry/seam_json.py`는 start_ratio/end_ratio를 읽지만 `geometry/seam_inventory.py::observe_seams`에서 이 범위가 `adapters/sewing.py::NativeSeamEnd`로 전달되지 않는다. `NativeSeamEnd`에는 explicit edge-local interval과 관측 availability를 추가하고 `seam_json → seam_inventory → NativeSeamEnd → _same_pair/compile_sewing → 품질 관측`까지 보존한다. native 관측 ratio가 없으면 unknown이며 `[0,1]`로 채우지 않는다. `[0,1]` 기본값은 legacy compiler 입력이 명시적인 full-edge intent인 경우에만 허용한다.

native `LengthParam`은 shape의 누적 호길이 비율이다. 해당 line의 shape 누적 span이 `[a,b]`, raw native endpoint가 `[u,v]`일 때 `r0=(u-a)/(b-a)`, `r1=(v-a)/(b-a)`를 구하고 raw 순서를 보존한다. `b>a`, 양 endpoint의 구간 포함, finite, length provenance를 먼저 확인한다. semantic 범위는 `[s,e]=[min(r0,r1),max(r0,r1)]`로 정규화하고 native `Direction`과 실제 traversal은 별도로 보존한다. 정상 reverse seam의 `u>v`를 잘못된 범위로 거절하지 않는다. logical edge 방향이 반대이면 interval을 `[1-e,1-s]`로 바꾸고 forward 방향도 함께 반전한다. build adapter의 규칙에서 Direction과 raw traversal이 모순되면 unknown이며 두 방향 표현을 중복 반전하지 않는다. shape wrap·multi-edge interval은 검증된 split 규칙이 없는 경우 unsupported이며 clamp로 맞추지 않는다. 단일 edge 밖 범위·누락·해소되지 않은 방향도 unknown이다. duplicate 비교는 endpoint뿐 아니라 normalized interval·방향을 포함한다. `_addressing`과 `geometry/outline_observer.py`의 straight-only 경로는 검증된 cubic/native-sampled logical edge binding을 처리하도록 확장하며, 미확인 curved layout은 지원 불가로 남긴다.

mirror 시 endpoint의 실제 방향 반전 여부를 계산하여 반전된 쪽에만 `[1-e,1-s]`를 적용한다. 상대 봉제 방향은 기존 reverse XOR 두 endpoint 반전으로 계산한다. shared edge 이름만으로 방향을 추정하지 않는다. native와 semantic endpoint가 다르면 호길이 누적표로 변환한다.

edge별 sewn interval의 union, overlap, complement를 구한다. 의도한 opening이 봉제됐는지와 의도하지 않은 opening이 남았는지를 양방향 확인한다. duplicate coverage·self-sew·비허용 seam ratio·끊긴 piece group은 생성 전 거절한다. gathers/ease는 허용 길이비와 배분을 spec에 명시한다. 실행 뒤 실제 seam inventory에서 정확한 partner·range·방향을 비교한다. 단순 이웃 경계의 근접은 봉제 증거가 아니다.

# P05 MD 빌드별 기능과 반환 의미

`engine.py::_ensure_runtime_manifest`, `manifest.py`, runtime catalog, `shared/native_pattern_json.py`, `adapters/sewing.py`, material/export binding builder를 변경한다. cache key는 MD build·OS process creation time·plugin session/build·wrapper schema·catalog digest다. instance나 plugin generation이 바뀌면 무효화하고, 동일 상태에서 무한 재탐색하지 않는다. `_runtime_probe_attempted=True`가 새 instance까지 탐색을 막으면 안 된다.

공식 changelog는 JSON API의 deprecated/미구현 및 CPX 경로를 설명하지만 저장소 commit에는 다른 2026.1 빌드에서 JSON 성공 기록이 있다. 문서 또는 `hasattr`만으로 실행 가능을 단정하지 않는다. `documented`, `present`, `contract_checked`, `effect_verified`를 별도 필드로 유지한다. [공식 변경 내역](https://developer.marvelousdesigner.com/changelog.html) [저장소 commit](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/commit/64bd4ae8d74c914970bea66d4c7e559177f43016)

| 기능 | 선택·확인 계약 |
|---|---|
| pattern create/import | 해당 build에서 검증된 native create·JSON·CPX adapter 중 spec의 모든 기능을 보존하는 경로 선택 |
| JSON→CPX 변환 | 변환이 scene을 바꿀 수 있으므로 live 사용자 문서의 probe로 실행 금지. 격리 문서에서만 검증 |
| partial seam | 공식 반환 0은 성공 code, 음수는 실패. 새 seam ID는 before/after inventory의 유일한 차이로 바인딩 |
| material properties | JSON status와 실제 readback을 검증. property context·newValues를 확인하고 map transform의 전용 경로를 분리 |
| 상세 물리값 | 문서에 없는 bending/shear setter를 만들지 않음. 검증된 asset·파일 adapter만 사용 |
| GUI/API UI fallback | 현재 build에 없는 gui_api를 사용하지 않음. 기존 locale-independent Qt/UI adapter와 실제 selector 가용성 사용 |
| export | build가 지원하는 weldType, cloth/avatar UV 분리, 선택 component를 profile별로 허용 |

새 adapter를 선택할 때 required capabilities가 불완전하면 **변경 시작 전** `unsupported_feature` 목록과 영향받는 spec 부분을 반환한다. fallback에서 fold·internal sewing·재질을 몰래 생략하지 않는다. `AddSeamlinePairGroupPartial`, material 및 export field 의미의 근거는 [공식 API 목록](https://developer.marvelousdesigner.com/list.html)과 [ApiTypes](https://developer.marvelousdesigner.com/optiontype.html)이다.

# P06 재수입과 소재 및 fold 보존

**위치.** `md_draft.py::{_import_json,sew_json,restore_fabrics,_apply_folds,set_folds}`, `stage.py`, `fabric_checkpoint.py::FabricCatalogCheckpoint`, `fabric_physics.py::{plan_edit,write_physics}`. [authoring script](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/64bd4ae8d74c914970bea66d4c7e559177f43016/skills/md-garment-authoring/scripts/md_draft.py) [소재 checkpoint](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/64bd4ae8d74c914970bea66d4c7e559177f43016/src/marvd_mcp/fabric_checkpoint.py)

재수입 단계는 다음 계약을 하나의 job stage로 실행한다.

1. 대상 garment·다른 garment·avatar·trim·graphic·소재 카탈로그의 보존 범위를 정한다. 전체 scene을 바꾸는 route이면 무관 객체도 보존 대상이다.
2. 원본 ZPRJ와 `FabricCatalogCheckpoint.capture`를 저장한다. 사용하지 않은 fabric도 포함하고 asset hash·material appearance·physics·texture paths·front/back/side·panel assignment·internal/fold/seam·arrangement/layer, 현재 3D drape geometry/mesh epoch 및 보존 대상 상태를 sidecar에 기록한다. 이미 검증된 checkpoint/receipt를 재사용한다.
3. 필요한 restore 경로가 부족하거나 style chip·texture·물리값을 보존할 수 없는 경우 import 전에 거절한다. 현재 capture의 완전성을 넘어서는 항목을 자동 complete 처리하지 않는다.
4. import의 인증 결과를 정산하고 document/mesh epoch를 증가시킨다. `panel.index`뿐 아니라 internal child·logical edge·seam·fabric index를 모두 폐기한다.
5. semantic ID와 unique source signature로 native mapping을 다시 만든다. fabric은 이전 index가 아니라 asset hash와 source identity/readback으로 대응시키고 새 index에 panel별 재할당한다. 동일 이름·shape 중복은 유일성을 입증하기 전까지 거절한다.
6. 원래 arrangement·layer·물리값·appearance·fold와 보존 대상의 현재 3D 상태를 필요한 범위에서 복원하고 readback을 비교한다. material source 누락은 WARNING 후 계속 진행이 아니라 해당 stage 실패다.

JSON import의 현재 3D reset을 별도 제약으로 다룬다. 기본 선택은 아직 drape하지 않은 pristine 생성 대상에만 해당 import를 허용하는 것이다. 기존 draped garment가 있으면 현재 3D 상태까지 선택적으로 복원하고 관측할 수 있는 검증된 adapter가 있을 때만 사용한다. 변경이 승인된 대상 garment는 명시적인 재생성·재드레이프 phase로 처리할 수 있지만, 무관 garment를 다시 drape하는 것을 원상 보존으로 간주하지 않는다. arrangement 복원이나 전체 ZPRJ rollback은 선택적 3D 보존의 증거가 아니다. 이 조건이 없으면 in-place adapter로 선택하거나 mutation 전에 거절한다.

`stage.py`의 fold plan은 empty scene/existing scene 양쪽에서 실행된다. internal fold는 internal binding 이후, outline/seam fold는 해당 seam group 생성·binding 이후에만 적용한다. seam+fold를 같은 native import에 넣는 검증된 경로는 하나의 atomic authoring stage로 compile한다. 기존 장면의 다른 의상을 보존할 수 없는 JSON 전체 import는 사용하지 않는다. native fold setter가 확인되면 직접 적용하고, 그렇지 않으면 보존 가능한 격리 garment 경로를 사용한다. 둘 다 없으면 fold가 필요한 작업을 mutation 전에 지원 불가로 반환한다.

fold 대상은 semantic internal/edge mapping이 우선이다. geometric fallback은 방향·길이·형상 tolerance·차선 후보와의 분리 조건을 통과한 유일 대응에만 사용한다. `_apply_folds`가 무조건 최소 거리 edge를 고르는 동작을 제거한다. fold 각도/강성의 실제 setter/readback이 없다면 적용됐다고 주장하지 않는다.

`fabric_physics.plan_edit`에서 입력 factor·원래 값·최종 값 전부 finite, 물리 범위, float32 표현 가능성을 검사한다. 비율은 허용 구간, density/thickness/stiffness 등은 field별 검증된 범위를 사용하며 모든 scalar에 임의 동일 범위를 적용하지 않는다. 음수 factor·NaN·Inf·overflow는 파일 생성 전에 거절한다. binary patch는 확인된 file/build schema에만 적용하고 unknown schema는 unavailable로 처리한다.

`write_physics`는 target별 기존 interprocess lock을 사용하고 같은 디렉터리의 job별 유일 temp에 쓴다. source hash와 예상 destination version을 replace 직전 다시 확인하고 atomic replace한다. 고정 `.name.tmp` 공유를 없앤다. 원본 asset은 보존하고 생성 variant와 hash를 material provenance에 기록한다.

# P07 avatar와 품질 관측

## avatar 측정

`measure_avatar.py`의 최대 vertex count body 선택·절대 좌표·fixed cut height를 제거한다. `GarmentSpec.avatar_ref`로 지정한 실제 대상만 측정하고, import/export 단위와 axis transform을 기록한 뒤 canonical mm 좌표로 바꾼다. 높이는 max-min, torso/limb 절단면은 확인된 landmark·rig·pose 또는 명시한 template 비율에서 계산한다. 단면은 연결 contour별로 분리하여 팔·몸통을 convex hull 하나로 묶지 않는다.

신뢰할 native `GetAvatarMeasurements`가 있으면 실제 unit을 mm로 변환해 사용하고, 수치가 없거나 custom avatar에 맞지 않으면 mesh 측정으로 간다. shoulder, armscye, sleeve, neck, chest, waist, hip 각각 measurement ID·method·coverage·confidence를 남긴다. 단위·pose·랜드마크가 불명확하면 실행에 필요한 치수만 확인 대상으로 반환한다. 임의 Mia 치수로 성공을 만드는 fallback은 없다.

## mesh 관측 입력

기존 `artifacts/mesh_observation.py::read_obj_geometry`와 `ExportRunner`의 coordinate provenance를 재사용하고 `garment_quality.py`에 observation adapter를 둔다. garment/avatar/layer/trim 역할은 관측된 native 대상과 export 선택 목록으로 매핑한다. object 이름 prefix만으로 분류하거나 나머지를 전부 avatar로 간주하지 않는다. 측정용 mesh는 thin·unwelded·대상별 export profile을 명시하고, 사용자 납품용 packed/thick mesh와 분리한다.

rest2D와 deformed3D의 대응을 제공하는 일반 API가 현재 확인되어 있지 않다. 제안 `acquire_rest_correspondence`는 아래 중 **실제로 검증된 route만** 선택한다.

- 해당 build의 native/structured export가 동일 vertex 또는 face-corner의 rest 좌표를 제공하고 source semantics가 입증된 route.
- compiler가 생성한 패널의 최초 무변형 planar mesh를 arrangement 전 또는 동일 mesh 계보가 보존된 작업용 사본에서 export하고, spec2D와 rigid placement를 일치시킨 route. panel별 plane fit·방향·unit·scale·2D contour·logical seam endpoint 대응을 확인하여 face-corner별 rest2D를 저장한다. 해당 build/export option의 vertex-order retention 증거가 먼저 있어야 하며, 이후 rest와 current export의 대상·vertex/face 순서·connectivity digest·mesh epoch가 동일할 때만 대응을 유지한다. digest 일치 자체로 대응 증거를 새로 만들지 않는다. 최초 planar 상태나 순서 보존 자체가 확인되지 않으면 사용할 수 없다.
- build별로 검증한 **unpacked** pattern UV에서 rest2D로의 변환. transform·scale·grainline·panel correspondence가 비공선 기준점과 독립 길이로 확인되어야 한다. UI UV packing/texture transform 이후의 UV는 이 route로 자동 전환하지 않는다.

단순 nearest vertex, `UV_MM=25.4/4.5`, component 순서 추측은 사용하지 않는다. route가 없으면 `REST_CORRESPONDENCE_UNAVAILABLE`, remesh/PD 변경 후 대응이 사라지면 stale mapping을 폐기한다. 필수 strain을 unknown으로 남기고 전체 품질 pass를 막는다. 가능한 관통·silhouette·경계 관측은 계속하여 원인 정보를 제공한다. 필요한 adapter 구현은 build 식별·입력·검증·실패 경로가 이 계약에 포함되며, 실제 host 가용성은 첫 구현 시 직접 확인할 항목이다.

## metric 계산과 판정

| 항목 | 계산·관측 방법 | 불명확할 때 |
|---|---|---|
| warp/weft strain | 삼각형 rest2D의 Dm, current3D의 Ds로 F=Ds·inverse(Dm), C=transpose(F)·F. grain 방향 d의 stretch=sqrt(transpose(d)·C·d)-1 | singular Dm·grain/대응 누락이면 unknown |
| shear | F로 변형된 warp/weft 축의 각도와 90도의 차이 | fabric 방향 없으면 unknown |
| 통계 | rest 삼각형 면적으로 가중한 분위수·허용 범위 초과 면적, material/region별 threshold | vertex 수만으로 비율을 만들지 않음 |
| garment-avatar | 기존 `surface_clearance`의 BVH/triangle 관측과 닫힌 avatar의 내부 판별 재사용, 깊이·연결된 교차 영역 추가 | 열린/비다양체 body로 내부 판별 불가면 해당 항목 unknown |
| self/layer collision | 같은 cloth의 비인접 triangle 및 서로 다른 layer pair, 봉제 인접과 의도한 접촉은 별도 mask | existing clearance의 clear를 self/두께/fit 합격으로 확대하지 않음 |
| seam gap | 지정 partner와 normalized arc interval에 대응하는 경계 sample 간 거리·연결 여부 | 임의 근처 다른 경계를 partner로 대체하지 않음 |
| silhouette/fit | 목표 치수·ease·landmark와 실제 표면/단면의 차이 | spec에 없는 미적 정답을 임의 생성하지 않음 |
| wrinkle/fold | 의도한 crease mask, 면적 가중 curvature·공간 scale·방향, collar/hem/sleeve 영역 기준 | 평균 dihedral 하나로 고급/저급 판정하지 않음 |

수치 threshold는 `QualityProfile`의 metric별 단위·허용 범위·required flag에 고정한다. fabric preset/target spec의 근거가 없으면 임의 ±8%로 통과시키지 않는다. profile을 run 중 완화하여 합격을 만들지 않는다. numerical epsilon은 degenerate 판별 목적이고 미적 품질 threshold와 분리한다.

깊이·교차·boundary gap 계산은 표면 offset과 solver/render thickness 의미를 구분한다. body가 열린 경우 unsigned distance와 교차 증거만 보고하며 penetration depth인 것처럼 표시하지 않는다. self collision은 동일 triangle/공유 edge·vertex의 자연스러운 인접을 제외하되, layer 사이 의미 있는 관통까지 일괄 제외하지 않는다. 계산 예산 초과는 unknown이며 0으로 변환하지 않는다.

`qa_mesh.py`는 결과 schema를 출력하는 thin wrapper가 되고 `pct or 0`, `max(1,denominator)`로 누락을 합격 처리하는 코드를 없앤다. `md_draft.py::print_qa`, heatmap, `stage.py` 종료 판정도 같은 nullable metric 계약으로 전환한다. 미확인 값은 unavailable 표시와 별도 색으로 나타내며 formatting 예외나 녹색 pass를 만들지 않는다. garment 0개·필수 avatar 0개·예상 panel 누락은 명확한 오류다. `review_render.py`는 landmark 또는 defect bounds에서 ROI/camera를 만들고 필요한 view만 생성한다. 이미지 판정은 수치/semantic 관측을 보조하며 단독으로 봉제·소재 보존을 증명하지 않는다.

# P08 데이터 명세에서 의상 생성까지

## GarmentSpec

`garment_specs.py`를 새 Pydantic 모델 모듈로 두고 기존 `PatternSpec`, `Recipe`, `SewingContract`, `PatternDraftV1`을 조합한다. legacy 입력을 임의로 바꾸지 않고 `GarmentSpecV1` adapter를 추가한다. 좌표·치수·면적·단위는 explicit finite 값, 알 수 없는 field는 오류다.

필수 구성은 다음과 같다.

- `spec_version`, `garment_id`, `avatar_ref`, `coordinate_system`, `measurement_bindings`.
- panels의 semantic ID, line/cubic/host-sampled contour, internal shapes, notches, grainline, source constraints.
- seams의 양쪽 semantic endpoint·arc interval·방향·ease/gather·의도한 openings.
- materials의 asset hash, 적용 panel/face, 관측 가능한 physics/appearance 요구, texture references.
- arrangement의 avatar landmark-relative transform, layer ordering, fold/strengthen 목표와 최종 해제 조건.
- quality profile, output profile, 허용 repair parameter bounds, 작업의 time/native-call/repair budget.

사용자 natural language/image는 이 data spec의 draft를 만드는 입력이다. back/lining처럼 보이지 않는 정보는 명시한 template assumption으로 기록한다. compiler가 지원하지 않는 detail은 사전에 반환한다. arbitrary `garments.<name>.build()/finish()` 실행을 자동화의 필수 경로로 두지 않는다. 기존 module input은 사용자 소유 코드의 명시적 legacy 경로에서만 유지한다.

## compiler와 runner

제안 `workflows/garment.py`의 `compile_garment_spec(spec, capabilities, avatar_observation) -> GarmentPlan`과 `run_garment_plan(job_context, plan)`을 둔다. `workflows/recipes.py::RecipeRunner`, pattern/sewing adapters, 기존 plan runner·export runner를 호출하는 상위 조정자이며 새 native 실행기를 만들지 않는다.

컴파일은 먼저 필수 측정·기능·보존·품질 관측·export 경로를 검사한 뒤 deterministic plan hash와 semantic dependency graph를 만든다. 측정 constraint는 예를 들어 chest→front/back 폭+ease, shoulder→어깨 anchor/경사, armscye→소매산·둘레, sleeve→길이·팔꿈치 위치, waist/hip→해당 영역 곡선으로 연결한다. 두 치수가 충돌하면 fitting solver가 무시하지 않고 잔차를 반환한다. 기존 template의 parameter와 constraint에 제한된 bounded solve를 사용하고 원인 불명 전체 scaling을 하지 않는다.

기존 `RecipeRunner.run` 전체를 각 phase에서 호출하지 않는다. 현재 run은 writer·checkpoint·create·bind·sew를 한 번에 소유하므로 중첩 checkpoint와 재실행이 생긴다. `workflows/recipes.py`의 기존 body에서 `create_patterns`, `bind_patterns`, `apply_seams`라는 내부 primitive를 분리한다. 이들은 부모의 `StageExecutionContext`(writer lease, checkpoint, journal, immutable compiled recipe, cancel)를 받고 자체 writer/checkpoint/job을 만들지 않는다. 각 native call은 부모의 `stages.call`을 사용한다. 기존 공개 run은 이 primitive들을 기존 순서대로 호출하는 호환 wrapper로 남긴다. 성공한 create 결과를 재개하면서 다시 create하지 않는다.

| phase | input → output | entrypoint와 선행조건 |
|---|---|---|
| observe/compile | spec·avatar·capability → immutable plan | `compile_garment_spec`, 필요한 측정·관측 route 확인 |
| preserve | plan·현재 문서 → checkpoint/sidecars | 부모 runner의 checkpoint 단계, P06 보존 조건 |
| create/edit | compiled patterns·checkpoint → created refs | `RecipeRunner.create_patterns` 또는 P04 edit planner, 각 call receipt |
| bind | created refs·native geometry → SemanticRef map | `RecipeRunner.bind_patterns`, epoch 확정 |
| materials/internal_folds | map·materials/folds → readback | material adapter, internal 대상만 fold 적용 |
| rest_capture/arrange | map·avatar·placement → rest mapping/3D placement | P07 rest 관측은 무변형 상태에서 먼저, arrangement adapter |
| sew | map·seam graph → observed seam bindings | `RecipeRunner.apply_seams`, interval 관측 포함 |
| seam_folds | observed seam bindings·fold spec → fold readback | seam group 존재가 선행조건; atomic seam+fold import route는 앞 단계와 합침 |
| coarse_drape/fit/detail | 배치된 garment·품질 목표 → 수렴·repair 결과 | simulation runner + `garment_repair`, 내부 loop도 journal 사용 |
| simulation_quality | 현재 sim mesh → 필수 품질 evidence | `garment_quality.evaluate` 신규, 필수 metric 판정 |
| retopo/UV/material_transfer | 품질 통과 sim surface·output profile → final mesh | 기존 retopo와 export 준비 adapter, 요청할 때만 수행 |
| final_quality | sim evidence·final mesh → output별 품질 판정 | 표면 보존·UV·material·필요 변형 검증, 서로 다른 mesh epoch 증거 구분 |
| export/consumer_verify | 확정된 final state → verified bundle | `ExportRunner`, 선택한 target consumer 확인 |

phase마다 inputs/outputs/required capability/target guard/receipt를 저장하고 P03 journal에 연결한다. 기존 recipe wrapper와 garment runner가 같은 mutation을 각각 수행하지 않는다. 생성·봉제는 readback을 통해 다음 phase 대상이 확정될 때만 진행한다. 비어 있는 scene과 기존 의상 위에 추가하는 scene에서 같은 fold/material/quality 단계를 수행한다.

phase graph는 adapter route의 epoch 효과를 반영한다. **atomic seam+fold import**가 선택되면 `import → rebind/material restore → rest_capture → arrange → coarse_drape`로 의존관계를 바꾸고 import 전 mesh mapping은 폐기한다. 이전 rest_capture/arrangement가 있었다면 import 후 필요한 관측·복원만 다시 수행한다. 이미 성공한 create나 seam import를 반복하지 않는다. direct sewing처럼 mesh 계보가 유지된다고 검증된 route는 위 표의 순서를 유지한다. import 이후 유효 rest mapping을 얻지 못하면 필수 strain은 unknown이고 품질 통과를 선언하지 않는다.

기본 지원 범위는 compiler가 나타낼 수 있는 panel·internal shape·seam·fold·material 조합이다. 임의 이미지 한 장에서 모든 보이지 않는 구조를 유일하게 복원할 수 있다고 주장하지 않는다. 기능 범위를 늘릴 때는 spec primitive와 adapter를 추가한다. 단순 template 한 종류만 성공하고 일반 자동화를 완료 처리하지 않는다.

# P09 시뮬레이션과 원인별 자동 수정

`simulation_jobs.py`, `workflows/simulation.py`, `settling_observation.py`, `md_draft.py::{drape,refine}`, `stage.py`의 결과 계약을 통일한다. coarse→fit→detail의 PD·simulation mode는 spec·fabric·가용 GPU/CPU 기능에 따라 선택한다. CPU 최종 계산을 일률적으로 강제하지 않는다. 지원되지 않는 trim/softbody 조합은 adapter의 실제 capability를 따른다. [공식 Simulation](https://support.marvelousdesigner.com/hc/en-us/articles/47358232630937-Simulation)

step count는 native 실행량이고 convergence/fit 성공이 아니다. slice마다 completed steps·native receipt·필요한 mesh observation을 갱신한다. 충분한 시간 간격의 실제 위치 변화, strain 변화, 접촉/관통 변화를 보아 수렴을 판단하되, static/settled만으로 착의 합격으로 올리지 않는다. observation을 얻지 못했을 때 고정 step만 채우고 완료 처리하지 않는다.

제안 `garment_repair.py`:

```python
diagnose(spec, observation, history) -> list[Defect]
plan_repair(defect, allowed_parameters, budget) -> RepairPlan | NoRepair
accept_candidate(before_quality, after_quality, locked_profile) -> Decision
```

| 결함 | 허용 수정 | 유지해야 할 제약 |
|---|---|---|
| missing/wrong seam | 해당 partner·range·방향 재계획 | intended opening·gather·piece identity |
| 국부 과장력·압박 | 관련 panel의 ease/curve/다트 분배 | 봉제 호길이 제약·silhouette·avatar 치수 |
| sleeve twist | seam 방향·notch 대응·초기 배치 수정 | 좌우 구조와 디자인 비대칭 구분 |
| layer penetration | layer order·초기 offset·collision 관련 확인 | 다른 layer 형상·소재 보존 |
| lapel/collar collapse | fold/strengthen·grain·material 조합 점검 | 최종 temporary strengthen 해제 및 의도한 roll |
| 비의도 주름 | 압축/ease 원인부터 조정, 필요한 부위만 PD refinement | pleat/gather/의도한 crease 보존 |

각 repair는 원인, 변경 parameter, 예상 영향 region, 선행 observation, 예상 개선 metric, rollback checkpoint를 가진다. material stiffness를 무조건 키우거나 simulation을 더 돌리는 단일 fallback은 없다. numerical solve는 parameter bounds 안에서 작은 후보를 만들고 deterministic constraint를 통과한 뒤 native에 보낸다. 개선 여부는 같은 quality profile로 비교한다.

iteration은 spec의 native-call/time/repair budget와 개선량 기준으로 제한한다. 같은 원인 수정이 3회 연속 개선되지 않으면 해당 repair를 중단하고 원인·시도·남은 선택지를 반환한다. transport retry와 품질 repair 횟수를 혼동하지 않는다. 후보가 필수 metric을 악화시키면 소유권이 유효한 best checkpoint로 복원하고, 복원도 journal/receipt를 거친다. unknown 결과나 사용자 편집이 있으면 자동 복원을 하지 않는다.

최종 관측은 모든 필수 대상과 영향을 받은 경계를 포함한다. 중간 iteration에서는 변경 부위와 인접 seam/body/layer만 갱신하고, 영향이 없는 관측은 동일 provenance와 epoch 조건에서 재사용한다. 필수 관측을 줄이거나 threshold를 바꾸어 합격시키지 않는다.

# P10 최종 topology와 전달 품질

`native_retopology.py`, `retopology_observation.py`, `workflows/export.py`, `presets/export_profiles.py`, `artifacts/verification.py`를 확장한다. 기존 retopo 구현과 geometry evidence를 재사용한다. `all_quads`·components·Euler·boundary/UV chart 비교는 보존하고, 그것만으로 production-ready를 선언하지 않는다. [retopo](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/64bd4ae8d74c914970bea66d4c7e559177f43016/src/marvd_mcp/native_retopology.py) [export](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/64bd4ae8d74c914970bea66d4c7e559177f43016/src/marvd_mcp/workflows/export.py)

output profile별로 face budget, degenerate/nonmanifold face, aspect/skew, surface/silhouette deviation, normals, UV density/padding/overlap, material/texture 연결을 판정한다. 수치 기준은 사용 목적에 맞는 profile의 explicit 값이다. UV overlap은 의도한 stacking을 허용 목록으로 분리한다. render용 두께와 simulation collision 두께를 구분한다.

skinned 출력이 요청됐을 때만 skin weight/target skeleton·변형 pose·관절 부위 edge flow를 요구한다. 기존 MD retopo가 skinning까지 제공한다고 가정하지 않는다. 해당 consumer가 없으면 unverified를 반환한다. static 결과에 불필요한 rig를 강제하지 않는다. MD UI adapter가 전체 문서만 대상으로 할 수 있으면 selected-only를 지원하는 것처럼 표시하지 않고 격리 문서의 garment export를 사용한다.

retopo 후 rest mapping은 기존 simulation mesh와 새 final mesh의 구분을 유지한다. 검증된 barycentric face-corner transfer가 가능하면 동일 panel·seam boundary·법선 방향·거리 한계·유일성 조건으로 전달하고 오차를 기록한다. 대응을 회복할 수 없으면 retopo mesh의 strain을 계산했다고 주장하지 않는다. simulation 단계의 strain 증거와 retopo 표면 보존/UV/material 증거를 별개 scope로 최종 집계하며, output profile이 새 mesh strain을 필수로 요구하면 unknown이다.

texture 전달은 albedo의 color space, roughness/normal 등 data map, tangent convention, front/back/side·trim material slot을 구분한다. 파일 경로·hash·필수 texture 존재와 consumer에서의 assignment를 검사한다. 단순 .obj/.fbx 파일 생성 성공은 완성된 모델의 증거가 아니다.

`ExportRunner`의 staging·hash·freshness·consumer 확인을 사용하고 새 최종 출력 폴더로 완전한 bundle을 확정한다. 기존 결과를 중간에 덮어쓰지 않는다. editable ZPRJ와 사용자가 선택한 target 형식만 기본 deliverable로 만든다. 모든 형식을 불필요하게 export하지 않는다. 요청된 consumer가 가용하지 않으면 산출물 생성과 consumer 검증 상태를 별도로 보고한다.

# P11 설치된 MCP와 legacy 스크립트 연결

현재 wheel은 `src/marvd_mcp`와 plugin 파일을 포함하며 skill scripts는 일반 package에 들어가지 않는다. `md_geom`의 재사용할 순수 계산은 기존 geometry package에 두고 script는 thin wrapper로 전환한다. `md_draft`의 native calls는 engine/broker client를 통해 같은 result·lease·journal을 사용한다. 새 shared module의 bundle 포함 목록과 generated manifest/hash는 기존 `bundle.py` 및 install builder 경로에 함께 반영한다. 하드코딩 `D:/MarvD-mcp`는 runtime context/state root 및 명시 asset root로 대체한다. 사용자 asset path를 임의로 옮기지 않는다. [패키지 설정](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/64bd4ae8d74c914970bea66d4c7e559177f43016/pyproject.toml)

Blender 전용 qa/measure/render 코드는 trusted package resource로 배포하고 설치된 Blender executable에 argument로 전달한다. Python package에 `bpy`를 새 의존성으로 추가하지 않는다. core에서 실행 가능한 geometry 관측은 core를 사용하고, Blender가 필요한 metric/consumer는 미설치 시 명시 unavailable이다. 사용자/LLM 입력의 임의 script 실행은 GarmentSpec 경로에 포함하지 않는다.

새 MCP 표면은 기존 tool registration과 `tool_surface.py`에 같이 반영한다. 제안은 `md_garment_prepare(spec)`, `md_garment_run(plan_id, intent_id, ...)`, `md_garment_status(job_id)`이며 status/cancel/result는 공통 broker 경로를 사용한다. prepare는 검증·계획만 수행하고 native mutation을 하지 않는다. run은 immutable plan과 현재 scope를 다시 확인한다. 재개는 기존 intent 조회/continuation 조건으로 처리하며 임의 raw seed API를 공개하지 않는다.

기존 `md_simulation_run`, `md_api_batch`, skill wrappers의 입력을 유지할 수 있는 부분은 유지한다. 새 async ack는 `status=submitted`, `backend=broker`, `job_id`, 호환용 `job.id`, `intent_id`, `survives_disconnect=true`, `result_state=pending`으로 고정한다. 이것은 CommonResult의 native 결과 enum이 아니라 제출 응답 schema다. 완료 응답은 별도이며 batch 결과의 기존 `result.results`를 보존한다. 새 `md_api_batch(..., as_job=False, intent_id=None)`의 기본값은 broker 제출 후 기존 timeout 범위에서 최종 결과를 기다리는 호환 경로이고, 시간이 끝나면 job locator가 포함된 제출 상태를 반환한다. 새 wrapper는 지원 schema를 읽고 `as_job=True`와 사전에 저장한 intent_id를 사용한다. simulation은 새 ack로 통일한다.

`md_draft.MD._tool`은 submitted를 정상 ack로 파싱하고 pending을 완료 payload처럼 반환하지 않는다. 신규 `MD.await_job(locator)`가 `md_job_get`을 `wait_ms≤10000`, version cursor로 조회한다. `MD.batch`는 terminal completed를 받은 뒤에만 result.results를 읽고, failed/cancelled/unknown은 구조화 결과와 locator를 보존한 채 해당 호출을 멈춘다. `MD.drape`도 같은 함수를 사용하여 completed_steps·잔여량·중단 사유를 반환한다. interrupted를 completed와 같이 반환하거나 print만 하고 다음 stage로 진행하지 않는다.

wrapper는 submit 전 intent_id와 payload hash·canonical state root ID를 task-local recovery record에 저장하고 ack 수신 후 backend/job_id를 같은 record에 추가한다. 연결이 끊기면 신규 `md_job_find(intent_id, payload_sha256)`의 read-only lookup으로 기존 job을 찾아 이어서 조회한다. polling·조회 실패·응답 상실을 이유로 submit이나 단일-call fallback을 다시 하지 않는다. legacy batch fallback은 최초 mutation 전 tool/capability preflight에서 지원 부재가 확정됐을 때만 허용한다. 기존 server_owned local job은 그 backend로 계속 조회하며 새 durable job으로 몰래 재전송하지 않는다. job locator 저장과 `md_job_get/cancel`·resource routing은 동일 canonical state root를 사용한다.

# P12 최소 직접 검증과 전환

검증은 해당 수정의 정확성에 필요한 가장 낮은 범위에서 멈춘다. 이 준비 단계에서는 아래 명령을 실행하지 않았다. 기존 테스트 파일이 있으면 해당 case를 추가·선택하고, 신규 파일은 해당 버그를 재현하는 것이 가장 저렴할 때만 만든다. 아래 신규 test name은 구현 시 붙일 목표 이름이다.

| 작업 | 직접 확인 사례 | 기본 범위 |
|---|---|---|
| P01 | rejected morph envelope, interrupted drape, 정상 budget slice와 잔여 step 단일 continuation, previous slice failure | 해당 결과 함수·job case |
| P02 | bad ref native 0회, expect AND, NaN seed, tampered continuation | authoring_batch 관련 case |
| P03 | duplicate intent, crash after send, late success after cancel, two writers, unrelated UI edit, server disconnect | store/worker/dispatcher의 해당 fault case |
| P04 | translated square intermediate, exact/tangent root, closed cubic, mirror partial interval, 두 번째 edge의 shape→local ratio·반전·ratio 누락, sewn intended opening | 해당 geometry·draft case |
| P05 | stale build cache, presence-only false positive, partial seam return0, JSON error payload | binding/manifest case |
| P06 | shifted child/fabric indices, missing material source before import, 신규 seam 후 fold, draped 타 의상 존재 시 미지원 import 사전 거절, concurrent target temp | rebind/fabric stage case |
| P07 | zero garment, missing UV/rest/avatar, shifted/nondefault avatar, anisotropic strain, self/layer intersection | quality 계산의 synthetic 입력 case |
| P08 | spec invalid ref, unsupported detail before mutation, custom avatar constraints, compile determinism | compiler case |
| P09 | no-progress stop, regression rejection, unknown receipt blocks repair, quality threshold immutable | repair/state case |
| P10 | surface deviation, intentional UV overlap, missing material/texture, wrong consumer units | 해당 export/retopo observer case |
| P11 | package import/resource resolution, correct broker/local job routing | 해당 package·tool unit case |

예시 명령 형식은 `python -m compileall -q <변경 파일>`과 `pytest -q <해당 테스트 파일>::<해당 case> --tb=short`다. 공개 interface나 공유 module 변경 때만 해당 module의 인접 테스트로 확대한다. 전체 suite·workspace build·E2E·benchmark·coverage·CI trigger는 이번 계획의 자동 단계가 아니다. 실제 필요가 생기면 구체 위험과 예상 소요를 제시해 별도로 승인받는다. 실패 수정/재실행이 같은 원인에 대해 3회 해결되지 않으면 원인·시도·다음 선택지를 보고한다.

대상 Windows MD에서 필요한 직접 확인은 **각 adapter의 실제 의미가 구현 결과를 좌우하는 경우**로 한정한다. 예: 해당 build의 pattern import/fold/partial seam, 재수입 material 보존, rest mesh acquisition, ordinary broker ownership, unknown receipt 정산, 선택한 output consumer. 이들은 현재 실행된 검증이 아니다. 저장소 unit 결과를 실제 드레이프·외관 품질 증거로 쓰지 않는다.

저장 형식 변경은 기존 row를 읽을 수 있는 additive version migration으로 한다. migration transaction 실패 시 이전 데이터는 남겨야 한다. 기존 unknown job은 migration으로 queued로 바꾸지 않는다. 새 writer/version을 읽을 수 없는 구버전 프로그램은 해당 state root의 변경 실행을 거절하고 조회 가능한 projection만 제공한다. plugin과 server 계약 버전이 다르면 mutation을 시작하지 않는다. migration/정책 변경의 직접 확인은 데이터 손실 위험을 겨냥한 case만 수행한다.

# 기존 지적과 수정의 대응

| 지적 | 수정 |
|---|---|
| R1 workflow 실패 은폐 | P01 |
| R2 sequential morph 중간 교차 | P04 |
| R3 batch ref/expect 사전검증 | P02 |
| R4 slice 사이 writer·index 변동 | P03 |
| R5 batch durable 상태 부재 | P03 |
| R6 simulation server_owned | P03 P11 |
| R7 정산 후 parent 재개 | P03 |
| R8 checkpoint 기본값 불일치 | P03 |
| R9 control/internal/seam 미동기화 | P04 P06 |
| R10 stale runtime catalog | P05 |
| G1 crossing sample 0 누락 | P04 |
| G2 mirror 부분 범위 유실 | P04 |
| G3 opening/partial coverage 오판 | P04 |
| G4 existing scene fold 누락 | P06 |
| G5 interrupted drape 후 진행 | P01 P09 |
| G6 없는 QA 수치의 0 처리 | P07 |
| G7 draft 곡선·호길이·preview 불일치 | P04 |
| G8 reimport internal IDs | P06 |
| G9 material source memory-only | P06 |
| G10 nearest fold 무조건 연결 | P06 |
| Q1 roles·좌표·rest 대응 | P07 |
| Q2 body/self/layer collision | P07 |
| Q3 실제 partner 없는 seam proximity | P04 P07 |
| Q4 주름 평균값의 미적 품질 오판 | P07 P09 |
| Q5 고정 avatar 치수·pose | P07 P08 |
| Q6 고정 camera/ROI | P07 |
| 소재 NaN·음수·binary schema·동시 temp | P06 |
| ordinary policy·worker·status 분기 누락 | P03 P11 |
| arbitrary Python module 의존 | P08 P11 |
| retopo 품질·rest transfer·최종 전달 | P10 |
| export 옵션·UV·material bundle | P05 P10 |

# 구현 전에 확정된 선택과 남은 환경 조건

확정 설계는 기존 broker·SQLite·native 실행 경로 재사용, dependency-free plugin shared 모듈, 동일 semantic geometry와 품질 계약, 일반 문서용 별도 권한 분기, 불명확한 mutation 재전송 금지다. 새 dependency와 전체 검증 pipeline은 기본안에 없다.

환경 조건은 실제 MD build와 plugin 초기화 상태, JSON/CPX/fold/material adapter 의미, rest mesh 대응 route, 외부 consumer 가용성이다. 코드가 이 조건을 관측해 지원 범위와 unavailable 이유를 내도록 구현한다. 조건이 충족되지 않아도 데이터를 잃거나 가짜 품질 합격을 내지 않는 것이 안정성 요구다. 지원되지 않는 기능을 usable로 표시해서 완전자동화 범위를 넓힌 것으로 계산하지 않는다.

실제 구현이 완료되면 결과는 변경 파일·수정 요지, 수행한 직접 검증의 명령/결과, 실제 MD에서 확인한 항목, 미확인 조건으로 보고한다. 이 준비 단계의 검수 합격을 실제 모델링 결과의 무결점 보증으로 사용하지 않는다.

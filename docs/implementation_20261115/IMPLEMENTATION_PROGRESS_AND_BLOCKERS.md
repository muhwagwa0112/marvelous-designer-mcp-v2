> [!WARNING]
> **SUPERSEDED (2026-12-03):** 이 문서의 `.237` 기준 상태 및 차단 기록은 구버전입니다.
> 현재 MD `2026.1.263.59265` (`bb27370`) 기준 실측 상태, 639개 SDK 감사 결과, 그리고 전체 코드 수준 구현 계획(`WP-0`~`WP-10`)은 [`docs/MASTER_IMPLEMENTATION_PLAN.md`](../MASTER_IMPLEMENTATION_PLAN.md) 및 [`docs/MASTER_TASKS.json`](../MASTER_TASKS.json)을 참조하십시오.

# 구현 진행 및 현재 차단 사항

갱신일: 2026-11-16 (Asia/Seoul)

## 2026-11-16 추가 구현과 현재 상태

원격 `d38d910`의 [추가 구현 계획](ADDITIONAL_IMPLEMENTATION_PLAN.md) 전체를 읽고
새 목표를 설정해 아래 변경을 연결했다. 목표는 실제 host source 부재가 세 연속
목표 턴에서 유지되어 **blocked**로 기록했다. 전체 완료나 실제 의상 합격이 아니다.

| 범위 | 추가 구현 |
|---|---|
| F01 build 계약 | 실행 파일 hash·build·ABI·API 서명·dispatcher/source 버전을 묶는 설치 코드 registry를 추가했다. recipe 단위 조회도 이를 재사용한다. 서버/dispatcher helper 짝을 설치 전에 확인한다. 기존 .149 증거는 역사 계약이며 .237을 인증하지 않는다. |
| F02 관측 범위 | managed document lifetime, correspondence invalidation, acquisition별 sample identity를 분리했다. 원자적 취득이 검증되지 않은 결과는 `serialized_artifact_geometry`로 한정하며 live repair 권한을 주지 않는다. 별도 garment/avatar export는 공동 충돌 관측으로 인정하지 않는다. |
| F03 rest·수렴 | OBJ의 독립 v/vt/vn face-corner를 유지하고, native contour·scale·mirror·overlap·coverage 검사를 거치는 UV rest 계산을 연결했다. 고정 재료 좌표를 새 mesh에 barycentric mapping해 비교한다. UV를 grainline이나 persistent vertex UID로 추정하지 않는다. 실제 UV/native 교정 source는 별도로 필요하다. |
| F04 봉제·예산 | seam inventory backend 선택을 생성 문법과 분리했다. 기존 내부선 생성·점 이동의 같은 호출 geometry readback 비용을 예약한다. 점 이동은 관측된 pattern 수에 따른 상한을 쓰며, 선택 DTO property 읽기도 실제 계수한다. 봉제 count/name만으로 endpoint·interval·방향을 인증하지 않는다. |
| F05 실행·보존 범위 | `owned_project`와 기본 `existing_document`를 분리했다. 전용 process/document/output root와 원본 보호를 고정하고, ZPRJ+fabric checkpoint·복원 전 journal·일회성 reopen 승인·전체 semantic/3D 비교·실제 rebind를 연결했다. 전체 scene source가 없으면 초기 저장 전에 거절한다. |
| F06 최종 파일 | v2 OBJ 경로에서 실제 최종 파일의 output quality와 garment quality를 함께 검사한 뒤 완료 manifest를 기록한다. 파일 교체 시 이전 판정을 재사용하지 않는다. editable ZPRJ roundtrip source가 없는 v2 export/consumer 완료는 계속 거절한다. |
| F07 입력·조치 | 저장된 physical-mm draft, 명시적 치수 template, 자산 hash resolver와 근거 있는 profile을 prepare에 연결했다. 기준·출력·예산을 고정하고 source 오류의 구체 reason, 해결 주체, 다음 조치, 차단 phase를 유지한다. 기술 receipt나 추가 SDK 자료를 사용자에게 요구하지 않는다. |

### 직접 확인한 범위

변경 지점의 직접 사례를 해당 수정 시점에 실행했다. 최근 확인에는 다음이 포함된다.

- `test_build_qualification.py::test_exact_build_source_registry_drives_native_unit_and_independent_angle_contract`: 새 build의 실제 recipe 단위 진입점, source/서명 불일치 거부.
- `test_fixture_stage_geometry_positive.py::test_signed_rectangle_geometry_verifies_with_original_runtime`: 역사 v1 geometry projection 및 서명 원본 비교 유지. 위 두 사례는 함께 2 passed / 3.51s였다.
- `test_garment_tools.py::test_prepare_retains_source_failure_and_action_without_asking_for_sdk_material`: 구체 source 오류와 조치 유지, 1 passed / 1.63s.
- `test_native_job_budget.py::test_geometry_mutation_reserves_actual_mandatory_tail_and_counts_optional_dto`: 실제 서명 queue와 합성 SDK 경계에서 충분/부족 예산, 실제 호출수, 선택 metadata quota, 필수 readback 실패의 unknown/no-replay, 1 passed / 3.20s.
- 같은 export의 UV rest, 잘못된 scale/mirror/coverage/overlap, 재료 좌표 remapping, acquisition 구분, 최종 파일 품질 연결, 소유권/일회성 복원 journal의 직접 사례도 각 변경 시점에 확인했다. 합성 source 경계의 통과를 실제 host 교정이나 native 전체 복원 성공으로 해석하지 않는다.

전체 suite/CI·전체 설치 조합·최종 스냅샷 전체 회귀는 실행하지 않았다.
실제 의상 종단 L4, MD 시뮬레이션 품질, 실제 전체 복원, 최종 consumer 전달도 미검증이다.

### 현재 차단과 다음 선행작업

마지막 인증된 read-only host 관측은 MD `2026.1.237`, protocol 2, PID `31724`,
pattern 0개·fabric 1개인 `Untitled_MD`다. scene_info request는
`68f45e4d-91e5-4d21-aa59-3dcf7eb72a6c`이며 문서 변경은 수행하지 않았다.

현재 코드에는 .237용 교정 기록, full-scene collector/rebind 구현, 전용 process
공급원 및 검증된 설치용 garment route가 없다. mesh count·particle distance getter,
함수 존재나 파일 hash는 이 의미를 대신하지 않는다. 별도 SDK/adapter 자료가 없다는
사용자 답변을 다시 질문할 조건도 아니다.

다음 작업은 전용 MD 환경에서 현재 build의 단위·축·대상 선택·UV/native 대응·grainline과
저장/재개방 후 전체 semantic/3D readback을 실제로 확보해 source를 구현·등록하는 것이다.
그 뒤 구체 대상·위험·예상 소요를 정하고 승인된 범위에서 실제 의상 L4를 수행해야 한다.
기존 문서의 선택 복원, 미지원 봉제 유형, 다른 출력·retopo/skinning, v4/UI mutation은
미완료 범위로 유지한다. 이번 푸시는 구현과 차단 상태의 보존이다.

## 2026-11-15 이전 구현 기록

아래는 `7fdaf57`에 보존된 당시 상태이며, 당시 paused는 현재 목표 상태가 아니다.

사용자가 원격에 올린 P01–P12 개선 명세를 읽고 구현한 현재까지의 작업을
보존하는 중간 결과다. 전체 명세 완료, 실제 의상 품질 합격 또는 출력 전달
검증을 의미하지 않는다. 지속 목표는 사용자 요청으로 **일시정지(paused)** 됐다.
사용자는 현재 차단 사항을 이 문서에 기록하고 구현 내용과 함께 푸시하도록 요청했다.

- 기준 커밋: `70d65eb3648560a997f44bd7307689e6cb642492`
- 작업 브랜치: `codex/md-quality-automation-20261115`
- 원본 명세: [IMPLEMENTATION_SPEC.md](IMPLEMENTATION_SPEC.md)
- 명세 SHA-256: `70373fe9c307f698ea22a0e7f8d0fd8f90358059ca6f7bcf1280b3e696ee04be`
- 원본 `IMPLEMENTATION_TASKS.json`과 `REVIEW_VERDICTS.json`은 준비·검수 당시의
  기록으로 보존했다. 그 안의 상태를 현재 구현 완료 또는 실행 증거로 해석하면 안 된다.

## 현재까지 구현한 내용

아래는 추가·수정한 코드 범위다. 각 작업 전체의 합격 판정표가 아니다.

| 범위 | 구현 내용과 주요 진입점 |
|---|---|
| P01 결과 계약 | `shared/workflow_results.py`, dispatcher, engine, jobs에서 호출 반환·적용 효과·후조건·상위 작업 완료를 분리했다. workflow별 정규화, partial prefix 보존, 이전 slice 실패 누적, simulation step의 요청별 단일 credit와 no-progress 중단을 연결했다. |
| P02 batch | `shared/authoring_batch.py`에서 전체 참조 그래프, expectation의 AND 의미, 유한 JSON 값, 반환 계약과 continuation을 검사한다. legacy `md_draft.py`도 공통 해석을 사용한다. |
| P03 일반 문서·복구 | `broker/authoring.py`, `authoring_recovery.py`, IPC, broker store/worker/service와 engine/server를 연결했다. 문서 범위 승인, intent 중복 방지, journal, OS 소유권 및 native 경계 fencing을 추가했다. unknown mutation은 자동 재전송하지 않는다. |
| P04 기하·봉제 | 최종 도형을 기준으로 한 morph 계획, cubic 처리, 교차·절단 및 seam interval 검사를 보강했다. raw seam과 semantic binding의 의미를 분리했다. |
| P05 build별 capability | runtime catalog/cache를 실제 build·instance·plugin identity에 묶고 documented/present/contract/effect를 분리했다. JSON/CPX 장면 교체 경로의 위험·출력 경로·native 방어를 추가했다. |
| P06 소재·보존 | `fabric_physics.py`, `garment_materials.py`, `native_preservation.py`, `reimport_preservation.py`에 자산 hash, CLOFAB 변경, catalogue/assignment/layer 관측과 보존 계약을 추가했다. 완전 보존이 관측되지 않은 import 경로는 거절한다. |
| P07 측정·품질 | `garment_observation.py`, `garment_rest.py`, `garment_fit.py`, `garment_quality.py`, seam 관측/품질 모듈에 단위·좌표·대상·rest 대응·epoch·샘플·provenance 검사를 연결했다. 필수 관측이 없으면 unknown이다. |
| P08 spec·실행 | `garment_specs.py`, `garment_tools.py`, `workflows/garment.py`에 strict spec, compiler, immutable plan과 phase 실행을 추가했다. `RecipeRunner`의 create/bind/sew를 부모 writer/checkpoint/journal을 빌리는 primitive로 분리했다. |
| P09 simulation·repair | `garment_simulation.py`, `garment_adaptive_observation.py`, `garment_repair.py`에 실제 step receipt, 관측 기반 수렴, 제한된 repair, 후보 품질 비교와 예산 중단을 구현했다. step 완료만으로 품질 pass를 만들지 않는다. |
| P10 출력·consumer | `output_quality.py`, `garment_delivery.py`, `ordinary_garment_phases.py`에서 수치 품질 profile, 요청 출력 hash, mesh/UV/material 요건, editable-content 및 별도 consumer 확인을 연결했다. consumer 진입은 durable하게 기록하며 중복 실행하지 않는다. |
| P11 패키지·표면 | Blender 관련 스크립트를 `src/marvd_mcp/blender/`와 resource loader에 포함하고 legacy wrapper와 MCP job/status 경로를 연결했다. |
| P12 직접 사례 | 변경에 필요한 개별 사례를 추가·실행했다. 전체 suite/CI, 모든 설치 조합, 실제 MD·Blender 최종 결과를 검증한 것은 아니다. |

### 네이티브 garment 부모 실행과 예산

- `native_garment.py`, `broker/garment.py`, `workorder/native_garment_policy.py`에
  일반 문서의 별도 서명 grant와 설치된 source route를 사용하는 부모 실행을 연결했다.
  fixture 권한을 일반 문서 허가로 느슨하게 만들지 않았다.
- 승인된 부모의 첫 inspection 전에 실제 native-call/time budget을 적용한다.
  `native_job_budget.py` 및 shared instrumentation은 숨은 helper·readback 호출도
  실제 SDK 진입 경계에서 계수한다. 재연결·재진입으로 예산과 기한을 초기화할 수 없다.
- native 요청을 아직 publish하지 않았다는 사실이 인증된 경우에만 취소/거절을
  효과 없음으로 정산한다. 응답 부재 자체는 효과 없음의 증거가 아니다.
- native ordinary garment의 v4 실행은 아직 지원되지 않는다. 설치 조합이 지원되지
  않으면 변경 전에 unavailable로 반환한다.

### 마지막으로 수정한 JSON/CPX 경로

- 정확히 `ImportPatternJSON`, `ImportPatternCPX`, `ConvertPatternJSONToCPX`를
  장면 교체 API로 취급한다. 오래된 `mutating` 분류나 `checkpoint=False`로
  파괴적 승인 경계를 우회할 수 없다.
- converter의 첫 인자는 JSON 입력, 두 번째 인자는 CPX 출력으로 검사한다.
  동적인 batch 참조를 출력 경로 검사 우회에 사용할 수 없다.
- native session과 v3/v4 실행 커널도 SDK 진입 전에 최소 destructive effect 계약을
  독립적으로 확인한다. 실제 호출에 들어가면 True/False 반환을 보존하면서 effect를
  unknown으로 남기고 이전 문서/mesh 바인딩을 무효화한다. 후속 계획은 진행하지 않는다.
- 공식 카탈로그는 이와 관련된 다섯 API만 부분 갱신했다. 전체 SDK 목록의 최신화가 아니다.
  CPX 바이너리를 기존 JSON geometry/seam/material parser에 넣는 대체 구현은 하지 않았다.
- [공식 API 목록](https://developer.marvelousdesigner.com/list.html)과
  [변경 기록](https://developer.marvelousdesigner.com/changelog.html)은 현재 MD 2026.1의
  JSON import/export를 deprecated로 설명하고, JSON→CPX 변환의 장면 교체를 명시한다.
  과거 JSON 효과 관측은 해당 build에만 유효하며 다른 build의 보존 보장이 아니다.

## 현재 차단 사항

### 1. 물리적 문서·mesh revision과 vertex 대응 공급원

현재 조사한 SDK·연결된 capability·설치 자료에는 프로그램 및 비동기 변경까지
포괄하는 검증된 revision/vertex identity 공급원이 없다. 이것은 모든 버전의 API에
그 기능이 절대 없다는 단정이 아니라, 현재 설치에서 사용할 수 있는 근거가 없다는 뜻이다.

`NativeSession.inspect()`의 document generation, pattern count, topology hash만으로는
물리적인 문서·mesh epoch나 remesh 전후 vertex 대응을 증명할 수 없다. legacy Qt 입력
감지는 프로그램·비동기 변경 전체를 포괄하지 않는다. 따라서 이를 물리 epoch로 바꾸지 않았다.

영향: `GarmentMeasurementObserver._snapshot()`의 실제 epoch 검사, rest/strain 대응,
adaptive 관측의 신선도와 이후 출력 품질 판정이 완료되지 못한다.

해제 조건: 현재 MD build에서 관측된 native revision/변경 이벤트 및 mesh/vertex 대응 API,
또는 같은 의미를 실제 호스트에서 검증한 source adapter가 필요하다.

### 2. 선택적 현재 3D 복원과 전체 소재·주변 객체 보존

catalogue·소재 배정·layer 관측과 layer의 선택적 복원은 구현했지만, 숨은 소재 물성,
texture/style/colorway identity, 현재 3D 상태, avatar/trim/graphic/internal fold/seam/
arrangement 전체를 보존·복원했다고 확인할 경로는 없다. 전체 프로젝트 저장이나
loaded arrangement reset을 선택적 best-candidate 복원과 동일하게 취급하지 않는다.

영향: 기존 의상이 있는 문서의 파괴적 재수입, import 후 재결합 및 repair 회귀 복원을
완전 자동화했다고 할 수 없다. 보존이 불명확한 경로는 변경 전에 거절하거나,
이미 호출한 raw 교체는 unknown으로 격리한다.

해제 조건: 해당 상태의 capture/선택적 restore/readback을 제공하는 현재 build의
검증된 native 경로가 필요하다.

### 3. 실제 호스트에서 검증한 측정·export·consumer route

현재 기본 설치의 `native_garment_routes_v1` 및 ordinary physical export route registry는
비어 있다. source callback을 등록할 수 있는 구조와 실행 연결은 구현했지만, 실제
물리 단위·축·garment/avatar 선택·unwelded vertex 순서·native grainline·rest 대응·
editable-content를 검증한 adapter가 등록된 상태는 아니다.

영향: `GarmentSpec`부터 실제 품질 pass 및 verified bundle까지의 양성 end-to-end
경로가 아직 없다. 임의 JSON의 approved/verified 값이나 SDK 함수 존재만으로
이 qualification을 채울 수 없다. Blender/target consumer의 실제 import·UV·material·
deformation 검증도 남아 있다.

해제 조건: 1·2의 native 선행조건 및 현재 build의 좌표·선택·export 의미를 직접
검증한 source adapter, 필요한 실제 consumer 관측이 필요하다.

### 확인한 외부 상태와 사용자 답변

- 마지막 실제 scene 관측은 MD `2026.1.237`, 빈 문서(패턴 0, 소재 1)였다.
  이전 native qualification에는 다른 build(`2026.1.149`)의 기록이 있어 그대로 재사용하지 않았다.
- 마지막 연결 확인은 `windows_legacy`, connected, native idle, pending 0이었다.
  대기 중인 작업이 완료되기만을 기다리는 상태가 아니다.
- SDK/API capability와 로컬 설치 자료 및 공식 문서를 조사했지만 위 qualification을
  충족하는 경로를 확보하지 못했다. 사용자는 추가 SDK 문서·별도 adapter 자료에 대해
  **“별도 자료 없음”**이라고 답했다.
- 작업 소스는 현재 worktree에 구현돼 있다. 실행 중인 MD에 이 변경 전체를 설치·배포하거나
  실제 의상 생성/시뮬레이션/최종 export를 성공시켰다는 기록은 없다.

## 실행한 확인과 증거의 한계

이 절은 앞선 작업 중 실제 실행한 개별 사례 중 최근 결과를 기록한다. 푸시를 위해
전체 테스트를 새로 실행하지 않았으며, 서로 다른 시점의 개별 통과를 최종 전체 suite 통과로
합산하지 않는다. signed transport 사례도 가짜 SDK/UI를 사용하는 사례이며 실제 MD 물리
효과의 증거가 아니다.

| 직접 사례 | 기록된 결과 |
|---|---|
| `test_authoring_native_contracts.py::test_raw_pattern_json_import_invalidates_bindings_and_cannot_continue` | 세 교체 API × 직접/배치 경로, 6 passed / 0.88s |
| `test_pattern_exchange_kernel.py`의 signed v3/v4 교체 방어 사례 | 1 passed / 1.74s; stale effect는 SDK 0회, 진입 후 True/False 모두 unknown |
| `test_manifest.py::test_official_manifest_has_bundled_surface_and_scoped_exchange_refresh` 및 `::test_registry_classifies_every_static_capability` | 2 passed / 0.34s; 마지막 카탈로그 변경 후 실행 |
| `test_native_garment_stages.py::test_native_stages_bind_hidden_requests_before_publication_and_never_replay_unknown` | 1 passed / 2.63s; prepublication 취소와 unknown 재전송 금지 |
| `test_garment_compiler.py::test_budgeted_phase_refusal_preserves_parent_effect_without_entering_next_stage` | 1 passed / 1.60s |
| `test_garment_compiler.py::test_recipe_cancel_before_primary_publication_preserves_prior_effect_and_topology` | 1 passed / 1.62s |
| `test_native_garment_broker.py::test_ordinary_signed_garment_parent_counts_inspection_and_refuses_missing_recipe_before_checkpoint` | 1 passed / 4.35s; 별도 승인·부모 예산·checkpoint 전 거절. 완전한 의상 실행 사례는 아님 |
| `test_native_job_deadline.py::test_signed_native_parent_deadline_cannot_reset_or_hide_unknown` | 1 passed / 2.19s |

위 결과는 해당 실행 당시의 코드 범위에 대한 기록이다. 이후 통합된 모든 변경에 대한
재실행, 전체 회귀·lint/typecheck·wheel 설치·CI는 수행하지 않았다. 실제 MD 소재/3D
보존, 실제 MD 시뮬레이션 품질, Blender consumer 및 최종 전달 품질은 미검증이다.

## 재개 시 필요한 작업

1. 현재 build에서 1·2의 의미를 증명할 실제 native 공급원을 확보한다. 추가 자료가
   없다는 사용자 답변을 반복해서 묻거나, generation/hash를 물리 식별자로 대체하지 않는다.
2. 좌표·선택·rest·grainline·export·editable-content를 현재 build에서 관측해 설치용
   source route를 구현하고 등록한다. 관측이 없는 qualification은 계속 unavailable이다.
3. 사용자 문서를 보존하는 격리된 실제 문서에서 명세의 기존 의상/새 의상 경로와
   품질·복구·요청 출력·필요 consumer를 단계별로 확인한다. unknown 호출은 반복하지 않는다.
4. 위 실제 증거가 생긴 뒤에만 P01–P12 전체 완료를 판단한다. 이번 푸시는 미완료 구현과
   차단 상태를 보존하는 것이며 목표를 완료 처리하지 않는다.

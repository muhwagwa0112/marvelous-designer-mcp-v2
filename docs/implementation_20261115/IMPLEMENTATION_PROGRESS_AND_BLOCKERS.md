# 구현 진행 및 현재 차단 사항

기록일: 2026-11-15 (Asia/Seoul)

## 현재 상태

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

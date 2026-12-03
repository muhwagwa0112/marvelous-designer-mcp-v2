> [!WARNING]
> **SUPERSEDED (2026-12-03):** 이 2026-09-15 초기 계획 문서는 대체되었습니다. MD `2026.1.263.59265` 639개 SDK 기준 단일 코드 수준 구현 계획은 [`docs/MASTER_IMPLEMENTATION_PLAN.md`](MASTER_IMPLEMENTATION_PLAN.md) 및 [`docs/MASTER_TASKS.json`](MASTER_TASKS.json)을 참조하십시오.

# Official API integration: implementation authority

기준일: 2026-09-15  
저장소: `muhwagwa0112/marvelous-designer-mcp-v2`  
기준 커밋: `a99bb4b25028f2cdcc9ad5c51a5c883c769efb0e`  
작업 브랜치: `codex/official-api-hardening-20260915`

이 문서는 공식 API 연계 보완의 단일 구현 명세다. 기존 `docs/architecture.md`는
현재 v2 전달 구조를 설명하는 자료로 유지한다. 미래 설계와 이번에 작성한 코드를
구분한다. 문서에서 정의한 이름이 모두 현재 MCP 도구로 등록되어 있다는 뜻은 아니다.
검증 결과와 이번 반영 범위는 `IMPLEMENTATION_RECEIPT_20260915.md`를 참조한다.

## 1. 목표와 범위

최종 목표는 범용 함수 호출에 더해 의상 구조 조회, 패턴 생성·편집, 재봉, 원단,
아바타 배치, 시뮬레이션, 애니메이션 기록, 출력 패키지를 작업 단위로 제공하는 것이다.
트림·그래픽·스티치·리토폴로지·외부 연계도 명세 범위에 포함한다. 다만 호출 가능성,
실앱 실행 확인, 결과 품질 확인을 별도 상태로 둔다. 검증이 없는 기능을 성공으로
표시하거나 테스트용 구현으로 자동 대체하지 않는다.

유지: stdio MCP, MD 내부 일회성 dispatcher, 서명된 파일 전달, 런타임 탐색,
공식 API 우선·UIA 보조. 외부 MCP의 job thread는 MD API를 임의의 worker thread에서
호출할 권한을 의미하지 않는다. dispatcher의 one-shot도 네이티브 호출의 순간 반환을
보장하지 않는다.

이번 패치는 의도적으로 v2 프로토콜과 기존 설치 구조를 유지하는 첫 구현 묶음이다.
전체 API 계약 엔진, MD 인스턴스별 소유권, 고수준 apply 엔진이 완료된 릴리스는 아니다.

## 2. 이번 코드와 후속 작업의 경계

| 항목 | 이번 브랜치 | 남은 작업 |
|---|---|---|
| 패턴 목록 | 공식 getter 경로·필드 오류 반환 | 정점·선·재봉 전체 관측 |
| 저장 | 빈 반환·상대/다른 경로·누락/0바이트 검사; 새 체크포인트 강제 | ZPRJ 재개방, 활성 경로/dirty 영향 |
| 반환 판정 | ZPRJ export와 AssignFabricToPattern의 명시적 검사 | 전체 API 결과 계약·타입 codec |
| 승인 | REST callback ID 고정, 토큰 재시도 복원, SQLite 제출 claim | 일반 PreparedAction·실제 인간 승인 출처 |
| IPC | 서명+요청/기능/경로 상관 검증, 단일 대기 예산, 격리 | 프로세스 생성 시각·문서 binding·재조정 |
| job | 잠금, start 원자화, unknown 보존, 취소/완료 경합 보완 | 모든 job의 SQLite 이관·재시작 monitor 재개 |
| 로컬 기반 | 잠금 실패 핸들 정리, 키 생성 직렬화 | 전체 ACL·경로 policy 재작성 |
| 계획기 | rename/fabric/save 컴파일, MCP read-only 도구와 CLI | 실제 apply, 리비전·객체 참조 재바인딩 |
| 설정 | dispatcher도 MARVD_MCP_STATE 사용; probe에 root 반환 | 공유 sidecar 설정·설치 시 handshake |
| 플랫폼 분리 | 신규 계획기·callback 저장소는 stdlib 기반 | Engine 의존성 주입과 server factory |

현재 `status=ok`가 모든 네이티브 함수의 의미상 성공을 보장하지 않는다. dispatcher의
`success_scope=call_returned`는 호출 반환 수준이다. 체크포인트/저장 workflow는
`artifact_presence`로 구분한다. `reopen_verified=false`는 의도적인 검증 한계 표시다.
`changed`는 레거시 호환을 위한 보수적 표시이며 `effect_state=unknown`을 무시하지 않는다.

## 3. API 근거와 해석 규칙

공식 자료는 2026-09-15에 다시 열어 확인했다.

- 함수/오버로드/반환: https://developer.marvelousdesigner.com/list.html
- 옵션 타입: https://developer.marvelousdesigner.com/optiontype.html
- 사용 예제: https://developer.marvelousdesigner.com/scenario.html

프로젝트 파일의 빈 반환은 실패이며, 단순 Python truthiness를 공통 성공 규칙으로
사용하지 않는다. getter의 False, 개수/인덱스 0은 유효할 수 있다.

현재 사용한 바인딩:

| 의미 | 바인딩/정책 |
|---|---|
| 패턴 이름 | pattern_api.GetPatternPieceName(index) |
| 이름 변경 | pattern_api.SetPatternPieceName(index, name); void이므로 readback 필요 |
| 패턴 원단 | pattern_api.GetPatternPieceFabricIndex 또는 fabric_api.GetFabricIndexForPattern |
| 원단 적용 | fabric_api.AssignFabricToPattern(fabric_index, pattern_index, assign_option) |
| 범위 | current_colorway=1, all_unlinked=2, all_linked=3 |
| 프로젝트 export | export_api.ExportZPrjW(path, thumbnail), 필요 시 존재 확인 후 ExportZPrj |
| 점 기반 패턴 | 공식 scenario의 CreatePatternWithPoints 사용 근거 |
| 재봉 | AddSeamlinePairGroup; 반환 시그니처 bool과 설명의 그룹명 문자열이 충돌 |

재봉의 반환 충돌은 bool 또는 문자열 중 하나를 임의로 확정하지 않는다. 설치 빌드에서
반환값과 실제 연결 관계를 확인해 어댑터를 확정한다. 런타임에 함수가 존재한다는
사실만으로 그 함수의 인수 의미와 반환 의미까지 확인된 것으로 취급하지 않는다.

## 4. 목표 계층과 의존성

```text
MCP tools / offline CLI
  -> input schema / edit compiler
  -> API contract binding / preconditions / path and approval policy
  -> document + instance ownership / checkpoint / step journal
  -> dispatcher port or UI worker port
  -> signed v3 envelope (후속 단계에서 명시적 협상)
  -> MD UI-thread one-shot dispatcher
  -> native API
  -> typed result / operation postcondition / effect reconciliation
```

`Engine`을 common logic과 Windows composition root로 분리한다. 공통 모듈 import 시
Windows 연결, 키 생성, 운영 디렉터리 생성, MD 탐색을 수행하지 않게 한다.

추가할 port:

| Port | 메서드 | 구현 규칙 |
|---|---|---|
| DispatcherPort | submit(operation, context, deadline) | 전달·실행 여부 구분 |
| InstanceProvider | resolve(pid), identify() | PID+생성시각+exe 식별 |
| ArtifactInspector | inspect(path), compare_identity() | 실행 호스트에서 검사 |
| Clock | wall_now(), monotonic() | wall deadline과 local elapsed 분리 |
| StateRepository | claim_step(), finish_step(), recover() | 상태전이 원자성 |
| UIWorkerPort | invoke(selector, budget) | UIA subprocess만 격리; MD 강제 종료 금지 |

운영은 Windows backend만 사용하며 연결 실패 시 ScriptedRuntime으로 전환하지 않는다.
테스트 백엔드는 명시적인 입력·예정된 호출·예정된 응답이 없으면 실패해야 한다.

## 5. 현재 구현된 계획기 계약

`compile_edit_plan(snapshot, edits, output_path=None)`와 `md_edit_plan`은 같은 함수를 쓴다.
CLI는 `python -m marvd_mcp.planning examples/offline_edit_request.json`이다.
환경에 따라 설치 또는 `PYTHONPATH=src` 설정이 필요하다. 이 CLI는 MD를 실행하지 않는다.

### 입력

- snapshot.document_id: 비어 있지 않은 문서 참조. 진위와 최신성을 여기서 증명하지 않는다.
- patterns: `{ref, index, name, fabric_index?}` 목록. ref 및 index 중복 거부.
- fabrics: `{ref, index, name?}` 목록. ref 및 index 중복 거부.
- runtime_functions: 선택적 `api.module.function` 목록. 없으면 runtime_unprobed.
- edits: 최대 256개. rename 또는 assign_fabric. 동일 대상의 동일 필드 중복 편집 거부.
- output_path: 선택적 절대 Windows 드라이브 경로 .zprj. UNC/device/ADS/상위이동/예약이름 거부.

rename: 정확히 `{kind, pattern_ref, name}`.
assign_fabric: 정확히 `{kind, pattern_ref, fabric_ref, scope}`.
부울은 인덱스가 아니다. 유효한 0 인덱스는 유지한다. NUL/NaN/무한대는 거부한다.

### 출력

`schema_version`, `kind`, `document_id`, `snapshot_sha256`, `steps`,
`required_capabilities`, `blockers`, `required_host_checks`, `plan_sha256`.
모든 출력은 `executable=false`, `evidence_origin=supplied_snapshot`이다.
컴파일은 API 승인 또는 실행 증거가 아니다. plan hash는 보안 서명도 아니다.

각 step에는 native call과 대상 snapshot, 반환 규칙 또는 readback postcondition을 넣는다.
모든 컬러웨이를 수정하는 요청은 현재 컬러웨이 readback만으로 완료 판정하지 않는다.
`additional_check=each_affected_colorway`를 해소해야 한다.

Linux에서 Windows 경로를 `Path.exists()`로 검사하지 않는다. 현재 계획기는 문법만
검사한다. 호스트에서의 파일 존재, 허용 root, ACL, reparse point, 덮어쓰기 확인은 남아 있다.
예제는 합성 입력이며 실제 사용자 의상·실제 ZPRJ 파일이 아니다.

## 6. API 계약 계층 상세

후속 `contracts/` 모델은 다음 필드를 갖는다.

```text
capability_id; module; symbol; overload_id
argument_schema; option_schema_id; binding_version
minimum_build_if_known; runtime_signature_hash
effects[]; required_selection; required_observation_level
return_rule; failure_values; postconditions[]
retry_policy; cancellation_boundary; modal_behavior
source_url; source_anchor; source_hash; extraction_conflicts[]
verification_scope; adapter_source_hash
```

효과는 단일 순위가 아니라 집합이다: scene_mutation, file_write, overwrite,
external_request, credential_entry, process_launch. 외부+파일쓰기 효과가 동시에 있으면
둘 다 검사한다. 함수 이름에 단어가 들어 있다는 이유만으로 권한을 낮추지 않는다.

반환 규칙: BooleanSuccess, NonNegativeIndex(확인된 함수에만), NonEmptyPath,
ArtifactSet, GetterValue, VoidWithReadback, Unresolved. 마지막 규칙은 성공이 아니다.
실행 전 binding을 확정하며 변경 API를 호출한 후 TypeError로 다른 오버로드를 시험하지 않는다.

codec은 stdlib 기반 wire 부분과 외부 검증 부분을 나눈다. 객체의 repr을 재실행 가능한
객체로 취급하지 않는다. 허용되지 않은 `$type`, 알 수 없는 필드, 타입/범위 불일치를 거부한다.
문서에 없는 기본값·열거형 숫자는 생성하지 않는다. 불확실하면 unresolved를 보존한다.

문서 수집은 DOM의 섹션/코드 블록/옵션 제목 단위를 유지한다. 예제는 AST/텍스트로만
분석하고 실행하지 않는다. 함수 signature와 prose를 별도로 저장해 충돌을 드러낸다.
문서 스냅샷은 명시적인 refresh 작업에서 갱신한다. MD 작업마다 웹 수집하지 않는다.

지원 상태는 다음 네 축을 분리한다.

```text
documented: boolean
runtime_presence: unprobed | present | missing
adapter_state: missing | implemented | conditional
verification_level: none | offline | host | live_workflow
```

과거 verification.json의 green 결과를 새 코드/새 빌드에 자동 승계하지 않는다. 증거 키는
MD build + runtime signature hash + adapter hash + fixture/scenario ID를 포함해야 한다.

## 7. 문서·패턴·선 식별

GarmentScene은 Document, Pattern, Edge/InternalShape, Sewing, Fabric, Avatar,
Simulation/Animation state, Export configuration을 포함한다. 관측 수준을
counts / attributes / topology / geometry_3d로 구분한다.

MCP UUID는 관리 참조이지 MD의 영구 ID라고 주장하지 않는다. 처음 생성한 객체는 생성 기록과
readback으로 추적한다. 기존 의상은 확인 가능한 구조/이름/연결의 조합으로 대응시킨다.
같은 이름·동일 도형이 여러 개면 ambiguous를 반환하고 임의의 첫 번째를 선택하지 않는다.

삭제·분할·복제·대칭·불러오기는 관련 인덱스 mapping을 무효화한다. 외곽선 순서와
MD line index가 같다고 가정하지 않는다. 토폴로지 JSON은 실제 예제와 schema 버전이
확인되기 전까지 invented parser로 구현하지 않는다.

상태 확인은 문서 정체성, MCP 관리 revision, 이번 대상의 signature를 구분한다.
MCP revision은 사용자의 수동 편집을 완전히 감지하지 못한다. 실행 직전 target readback을
병행하고 충돌하면 다음 변경을 중단한다. 전체 geometry hash를 모든 setter마다 만들지 않는다.

## 8. 제작 워크플로별 구현 계약

### Pattern

`validate_outline`, `normalize_units`, `build_point_payload`, `compile_pattern_creation`,
`bind_created_pattern`, `edit_pattern_topology`를 분리한다.
유한 좌표, 최소 점 수, 중복점, 길이 0, 자기교차, 닫힘, 면적을 검사한다.
곡선은 native codec 또는 사용자가 허용한 오차 제한 근사만 사용한다. 조용히 직선화하지 않는다.
생성/명명/속성/내부선/최소 readback을 짧은 batch로 묶고 결과 객체 참조를 반환한다.

### Sewing

두 PatternRef+EdgeRef, 외곽/내부선 종류, 각 방향, sewing_intent, 기존 연결 정책을 받는다.
직선 길이 차이를 참고 지표로 계산하되 일반 연결과 의도적인 easing/gathering을 구분한다.
단순 재봉 그룹 개수 증가는 성공 증거가 아니다. 대상/방향/중복 연결을 확인한다.
관측이 부족하면 해당 작업만 conditional로 남기며 나머지 제작 기능을 막지 않는다.

### Fabric/material

물성과 시각 재질을 분리한다. 이름만으로 실크/면의 임의 물성 숫자를 생성하지 않는다.
검토된 자산 또는 명시된 프리셋을 쓴다. 적용 scope와 패턴별 결과를 기록한다.
여러 대상 중 일부 실패는 partial effect다. 색/텍스처와 시뮬레이션 물성의 변경을 구분한다.

### Avatar/arrangement

아바타 import, 단위/배율, pose/motion, 배치점, 의상의 초기 3D 방향을 별도 단계로 둔다.
2D 생성이 곧 시뮬레이션 가능한 배치라는 가정을 금지한다. 필요한 배치점이나 초기 포즈가
없으면 원점에 겹쳐 놓고 실행하는 대신 missing prerequisite를 반환한다.

### Simulation

fixed_steps, preview, refine, settling_estimate를 구분한다. 네이티브 호출 사이에서만
협력적 취소를 보장한다. 스텝 chunk 크기는 호스트 측정으로 확정하고 임의의 최적값을 쓰지 않는다.
정점/에너지 관측을 확보하지 못하면 고정 계산량 완료만 반환하며 converged=true는 금지한다.
스텝 분할 전후의 solver 연속성도 MD 빌드별로 확인해야 한다.

### Animation

모션 입력, 프레임 범위, 기록 상태, 출력 cache를 작업에 포함한다. 구간별 기록 호출의
연속성이 확인되기 전에는 프레임 chunk를 이어 붙인다고 가정하지 않는다.
단일 native 기록이면 중간 취소 제약을 그대로 노출한다.

### Export

대상, 단위/축, 메시 분리/두께, UV, 재질/텍스처, 정적/애니메이션 옵션을 명시한다.
특정 DCC용 preset은 기준 크기/축 fixture로 확인한다. 출력은 작업별 staging directory에
생성하고 종속 파일 확인 후 완료 manifest를 쓴다. 여러 파일이 OS 수준에서 하나의 원자적
쓰기라고 주장하지 않는다. presence 검증과 포맷 내부 유효성 검증을 분리한다.

### UI and advanced features

공식 API -> 검토된 workflow -> 명확한 UI selector -> 조건 미충족 순으로 routing한다.
UIA subprocess의 timeout은 UI worker 종료에만 적용한다. MD 프로세스를 강제 종료하지 않는다.
클릭 전달 뒤 worker가 죽었으면 unknown_outcome이다. selector 발견이나 픽셀 변화만으로
트림/리토폴로지/재봉 적용 성공을 주장하지 않는다.

## 9. 승인·작업·복구 상세

### 현재 REST prepared action

`CallbackSubmissionStore`는 SQLite에 prepared payload, callback ID, 만료, 토큰 해시,
제출 상태와 receipt를 저장한다. 외부 요청을 보내는 동안 DB transaction을 유지하지 않는다.
상태: prepared -> submitting -> submitted/rejected/unknown; 승인 필요 시 prepared로 돌아간다.
승인 토큰 없이 prepared ID만 재전달해도 기존 Engine guard를 통과해야 한다.
첫 응답의 prepared_action_id 또는 원래 confirmation_token으로 동일 payload를 복원한다.
arguments/PID/timeout이 달라지면 거부한다. 동일 prepared action은 한 번만 claim 가능하다.

토큰 재제출 자체는 사람이 승인했다는 증거가 아니다. 사용자의 명시적 승인 또는 신뢰 가능한
클라이언트 승인 정책을 유지해야 한다. DB payload에는 요청 데이터가 있으므로 상태 디렉터리를
공유/커밋하지 않는다. 일반 자격증명 암호화/레드랙션 완성은 별도 과제다.

submitting 기록 후 process crash는 unknown이다. TTL이 지났다고 재실행하지 않는다.
새 요청을 별도로 준비하면 다른 logical action이므로 전역적인 중복 방지를 보장하지 않는다.
MD 요청이 수락된 뒤 monitor가 스케줄되지 못하면 native request 취소가 아니라 observation
실패다. 늦은 callback 파일을 보존하고 수동/후속 reconcile을 기다린다.

### 후속 일반 PreparedAction

plan hash, instance identity, document identity, target signature, normalized arguments,
output roots, external destinations, approval expiry를 결합한다. 일반 apply는 임의 Python이나
표현식을 받지 않고 허용된 step schema만 받는다. 준비/승인/실행을 분리한다.

### Instance ownership

PID 단독 대신 PID+생성시각+실행 파일 정체성을 쓴다. 하나의 MD 인스턴스에서 변경 작업은
하나만 소유한다. raw API, UI 경로, workflow가 같은 소유권 검사를 통과해야 한다.
소유권 TTL 만료와 미확정 native request가 동시에 있으면 새 소유자에게 즉시 실행권을 주지 않는다.
먼저 late receipt/프로세스 상태/대상 상태를 대조한다.

### Job state

후속 전체 상태는 planned, ready, running, cancel_requested, completed, cancelled,
failed, unknown_outcome, recovery_required다. effect_state는 none/partial/applied/unknown이다.
취소 요청은 이미 발생한 효과를 되돌렸다는 뜻이 아니다. 완료와 취소가 경합하면 실제 결과를
보존한다. 서버 재시작 시 running을 자동 재실행하지 않는다.

### Checkpoint and rollback

새 UUID 경로 -> export -> 반환 경로 대조 -> 실제 파일 검사 -> checkpoint 확정 -> 변경 순서.
일상 변경마다 재개방하지 않는다. 호스트 gate에서 대표 복원을 확인한다.
저장 API가 현재 프로젝트 path/dirty state를 바꾸는지는 별도 관측한다.
트랜잭션 commit은 상태 채택, 파일 save는 영속 저장, rollback은 checkpoint 복원이다.
외부 업로드·프로그램 실행까지 checkpoint가 취소할 수 있다고 표시하지 않는다.

## 10. IPC v3 전환과 공유 설정

v2 첫 패치의 범위: 응답 서명, request_id, capability_id, route를 확인한다.
응답에 session/protocol이 있으면 추가로 대조한다. 필수 응답 필드 확대는 v3에서 협상한다.
미확정 요청 뒤 후속 mutation을 전역 차단하는 기능은 이번 패치에 아직 없다.

v3 request 필드:

```text
protocol_version; request_id; session_id; instance_id; process_created_at
document_id; transaction_id; prepared_action_id; plan_hash
operation_contract_hash; expected_target_state; wall_deadline
operation; signature
```

응답은 같은 identity와 native_started, API outcome, postcondition, effect_state를 포함한다.
전달 안 됨, 전달 가능성 있음, native 시작됨, 응답 확인됨을 journal에서 구분한다.
서명·스키마·버전 불일치가 있으면 자동으로 다른 프로토콜로 mutation을 재시도하지 않는다.
키/권한 설정은 설치 단계에서 하고 probe는 읽기만 수행한다.

현재 dispatcher도 MARVD_MCP_STATE를 읽지만 이미 실행 중인 MD의 환경변수는 바뀌지 않는다.
따라서 서로 다른 root가 설정되면 통신이 안 될 수 있다. 후속 installer는 공통 sidecar
설정 경로를 서버와 plugin에 명시하고 root/config digest를 handshake로 확인한다.
서버 환경변수가 MD에 자동 전파된다고 설명하지 않는다.

서명 JSON 형식을 변경할 때 v2의 default=str/기존 바이트를 몰래 교체하지 않는다.
v3 canonical codec은 JSON 타입 제한, 유한수, 문자열 키, 중복키 거부, 깊이/크기 제한을
공유 stdlib 코드로 구현한다. 양쪽에서 동일한 fixture hash를 확인한다.

## 11. 경로·권한·성능

함수 이름 prefix와 첫 문자열 인수로 경로를 추정하는 현재 policy를 PathArgumentSpec으로
대체한다. input/output, file/directory, argument selector, extension, overwrite, root role을
분리한다. 상태 root 전체를 일반 출력 허용 root로 사용하지 않는다. secret/DB/큐/설정/코드를
export 대상에서 제외한다. Windows reparse point/ADS/device/UNC policy는 호스트에서 검증한다.

UI selector는 창/컨트롤 범위를 좁혀 캐시하고, 실패 시 필요한 부분만 갱신한다. 무조건 전체
descendant enumeration이나 모든 함수 probe를 반복하지 않는다. geometry/이미지/체크포인트는
의미 있는 경계에서만 수집한다. 짧은 batch는 플러그인 진입 횟수를 줄이지만 거대한 simulation
전체를 하나의 batch로 넣지 않는다. 성능 목표 수치는 호스트 측정 전 확정하지 않는다.

## 12. 구현 작업 순서와 소유 파일

기계가 읽을 작업 목록은 `implementation_tasks.json`이다. 상태는 done_offline,
planned, host_required로 한정하며 실제 검증 범위를 표시한다.

| 순서 | 작업 | 주요 파일 | 완료 조건 |
|---|---|---|---|
| H01 | 이번 기반 패치 | plugin, callbacks, ipc, jobs, lock, security, planning, server | targeted offline checks와 명세 |
| H02 | 플랫폼 분리 | ports.py, runtime_context.py, bootstrap.py, engine.py, server.py | import 부작용 없음, 실 backend 명시 |
| H03 | 공유 설정/설치 | install.py, bridge_config schema, plugin config | 두 프로세스 동일 digest·호환성 handshake |
| H04 | 공식 문서 계약 | docs_api/*, contracts/*, generator | provenance·오버로드·충돌·옵션 필드 보존 |
| H05 | 의미상 결과/codec | contracts/*, results.py, dispatcher | bool/index/void/artifact/opaque 구분 |
| H06 | v3 전달/소유권 | ipc.py, state/*, models.py, dispatcher | 미확정 작업 격리, cross-instance 차단 |
| H07 | 장면 참조 모델 | scene/*, adapters/inspection.py | ambiguity·토폴로지 변경 처리 |
| H08 | 첫 apply | workflows/planner.py, runner.py, adapters/* | 이름/원단/save 전체 작업과 복구 |
| H09 | 패턴/재봉 | geometry/*, adapters/pattern.py, sewing.py | 도형/선 대응/연결 readback |
| H10 | 배치/시뮬레이션 | avatar.py, simulation.py, jobs | 조건·스텝·취소·물리 관측 수준 표시 |
| H11 | 애니메이션/출력 | animation.py, export.py, presets/* | 연속 기록 확인·산출물 패키지 |
| H12 | 고급 기능/UI | ui_worker.py, ui.py, advanced adapters | 실제 결과 확인·외부 승인 |
| H13 | 전환/복구 | install.py, doctor.py, scoped verification | shadow gate 통과 후 별도 cutover |

H02와 H04의 순수 코드 작성은 병렬 가능하다. H06의 envelope/schema를 먼저 합의해야
H07/H08을 동시에 구현할 수 있다. 실앱 변경 검증은 인스턴스별 직렬화한다.
기능 축소를 하지 않되, 선결조건이 충족되지 않은 기능을 임시 stub 성공으로 연결하지 않는다.

## 13. 검증과 배포 gate

이번 offline test는 native 동작을 가짜로 인증하지 않는다. 플러그인 함수는 마지막 menu
entrypoint만 제외하고 실제 소스를 실행하며, 테스트 MD 모듈은 명시적인 stub이다.
서버 wrapper 일부는 decorator를 제거한 AST 함수로 wiring을 검사한다. FastMCP handshake나
실제 Engine/Windows import 검증이 아니다. 최종 receipt에서 이 차이를 유지한다.

후속 호스트 gate는 변경 범위에 맞춰 다음만 실행한다.

1. 기존 사용자 문서를 보존하고 전용 fixture 프로젝트와 새 출력 폴더를 준비한다.
2. Python 3.11/3.12와 pyproject의 dependency 범위에서 새 targeted tests를 실행한다.
3. shadow 서버/플러그인 조합의 버전, root, ping, getter 결과를 확인한다.
4. 새 checkpoint 저장·대표 재개방·원래 active path/dirty 상태 영향을 확인한다.
5. 패턴 이름·원단 변경의 readback과 별도 파일 저장을 확인한다.
6. 승인된 테스트 목적지에 한해 REST callback의 ID 유지·완료·취소 의미를 확인한다.
7. native 모듈 반환 타입, API 오버로드, UI 응답성을 기록한다.
8. 필요한 범위의 회귀만 완료한 후 사용자 승인을 받은 cutover를 수행한다.

모든 596개 함수를 호출하거나, 위험한 NewProject/삭제를 사용자의 작업 문서에서 시험하지 않는다.
전체 audit hook을 무한 반복하지 않는다. 실패하면 원인과 다음 작업을 기록하고 종료한다.
서버/플러그인 업데이트는 한 쌍으로 배포한다. 이 브랜치 push 자체가 사용자 PC 설치는 아니다.

## 14. 인수인계 지침

다음 구현자는 이번 receipt의 implemented/planned 경계부터 읽는다. 기존 패치를 다시 만드는
대신 H02/H03부터 연결한다. test 통과 숫자를 늘리기 위해 판정을 완화하거나 기존 live_verified
기록을 복사하지 않는다. offline planner의 executable=false를 단순히 true로 바꾸지 않는다.
필수 host checks를 실행하는 runner를 구현하고 통과한 실제 영수증을 연결해야 한다.

아직 미확인: 설치 MD의 내장 Python 버전, 네이티브 반환 객체의 세부 필드, 전체 토폴로지 JSON,
콜백 함수 수명, 시뮬레이션 chunk 연속성, 애니메이션 기록 연속성, ZPRJ save-copy 의미,
현재 사용 중인 UI selector 안정성. 이 사항은 막연한 미완이 아니라 각 작업의 명시적 gate다.

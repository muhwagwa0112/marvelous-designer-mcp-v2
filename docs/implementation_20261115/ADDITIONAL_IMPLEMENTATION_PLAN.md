> [!WARNING]
> **SUPERSEDED (2026-12-03):** 이 문서는 역사 기록이며 실행 기준이 아닙니다. 최신 단일 코드 수준 구현 계획은 [`docs/MASTER_IMPLEMENTATION_PLAN.md`](../MASTER_IMPLEMENTATION_PLAN.md) 및 [`docs/MASTER_TASKS.json`](../MASTER_TASKS.json)을 참조하십시오.

# Marvelous Designer MCP 추가 구현 계획

## 최신 구현 푸시 7fdaf57 기준

- 작성·확인일: 2026-11-15
- 저장소: `muhwagwa0112/marvelous-designer-mcp-v2`
- 검토 브랜치: `codex/md-quality-automation-20261115`
- 고정 기준: `7fdaf57bee97f1314dc58e386681f345016bc0b5`
- `main`: `70d65eb3648560a997f44bd7307689e6cb642492`. 검토 브랜치가 1개 커밋 앞서며, 이번 확인 시 열린 PR은 없었다.
- 범위: 새 blocker 문서, README의 새 실행 경로, 해당 blocker에 직접 연결된 소스. 애플리케이션 수정·테스트·MD/Blender 실행·원격 쓰기는 이번 계획 작성에서 수행하지 않았다.
- 기존 v3 명세·검수 JSON은 역사 기록으로 보존한다. 그 ACCEPT는 현재 구현의 실환경 합격이 아니다.

## 1. 결론과 실제 요구사항

새 푸시에는 실행 계약, broker 복구, strict GarmentSpec, 품질 계산, 출력 검증 코드가 실제로 추가됐다. 그러나 기본 설치에는 이 계산부와 실행기에 실제 MD 값을 공급하는 어댑터가 등록되지 않았다. 추가 목표는 **현재 MD 빌드에서 관측값을 만들고, 설치된 실행 경로 한 개를 의상 생성부터 요청 출력까지 연결하는 것**이다.

현재 blocker 문서는 세 가지를 요구한다.

1. 문서·mesh 상태와 rest 대응을 실제로 관측하는 공급원.
2. 현재 3D·소재·보호 객체를 의도한 범위로 보존·복원하는 기능.
3. 물리 단위·대상 선택·출력 의미·consumer 결과를 실제 MD에서 확인한 설치용 어댑터.

이는 사용자가 기술 문서나 `verified=true` JSON을 제출해야 한다는 의미가 아니다. 문서에는 이미 사용자가 별도 SDK/adapter 자료가 없다고 답한 사실이 기록돼 있다. 추가 자료를 반복 요구하지 않는다. 실제 실행 환경의 가용성, 의미가 모호한 제작 목표·대상·출력 용도, 찾을 수 없는 원본 자산만 사용자 결정 또는 제공 대상이다.

문서의 마지막 host 기록은 MD `2026.1.237`, 빈 문서, `windows_legacy` connected/idle이다. 이는 당시 기록이며 현재 live 상태를 이번에 재확인한 것은 아니다. 실행 코드를 그 MD에 설치·배포하고 의상·최종 export를 성공시킨 증거도 아직 없다. [S1]

## 2. 이번 소스 확인으로 구체화한 막힘

| 확인한 상태 | 근거 | 필요한 추가 작업 |
|---|---|---|
| 기본 native garment registry와 ordinary physical export registry가 비어 있음 | `NativeGarmentAuthoringFactory._routes/_route`; `ordinary_garment_phases.installed_routes` | 등록할 실제 environment/phase/measurement/delivery source 구현 |
| 일부 단위·pattern binding·부분 보존 계약이 `2026.1.149.58486` 및 특정 executable/ABI에 고정 | `native_pattern_binding._unit/qualify`, `ordinary_garment._observe`, `native_preservation._qualified` | 현재 build의 실측 계약과 코드 공급. 기존 guard 삭제로 해결하지 않음 |
| grainline 각도 기준 및 avatar landmark frame 공급원이 비어 있음 | `native_grainline.installed_angle_bases`, `native_semantic_arrangement.installed_landmark_frames` | 실제 각도 기준·landmark 좌표 변환 및 실현된 3D 배치 관측 |
| 봉제 관측이 `ExportPatternJSON`의 True 반환과 기존 JSON 구조를 요구 | `native_semantic_sewing._inventory` | 현재 build용 봉제 관측 backend. CPX 바이너리를 JSON parser에 넘길 수 없음 |
| 측정기가 document_epoch/mesh_epoch를 요구하지만 기본 session inspect가 그 물리 의미를 공급하지 않음 | `garment_observation._snapshot`, `NativeSession.inspect` | 관측 의미와 source 연결을 명시적으로 설계 |
| 계산부는 qualified UV/native rest 경로를 허용하지만 실행기는 planar rest source에 고정 | `garment_quality.acquire_rest_correspondence`, `garment_observation.set_rest_source`, adaptive constructor | 동일 artifact의 face-corner 대응 경로와 source 선택 연결 |
| scene replacement 보존은 14개 상태 범위를 항상 요구하고 모든 garment 계획은 preserve로 시작 | `reimport_preservation.PRESERVATION_SCOPES`; compiler | 새 소유 프로젝트의 전체 복원과 기존 복합 문서의 선택 복원을 별도 계약으로 연결 |
| native 예산 경로는 직선 생성·이름·기본 봉제에는 readback bound가 있으나 일부 내부선·point edit·소재·retopo mutation에는 없음 | v3 `_NATIVE_READBACK_BOUNDS/_native_mutation_reservation` | 실제 후조건 관측과 입력 크기별 native 호출 상한을 함께 구현 |

MD 2026.1 공식 문서는 Pattern JSON import/export가 deprecated이고 False를 반환하며, JSON→CPX 변환은 현재 장면을 교체한다고 설명한다. 따라서 현재 JSON 의존 경로는 단순 등록으로 해소되지 않는다. 공식 문서는 MD에 colorway가 없고 호환 인자는 0을 사용한다고도 설명한다. 현재 제품에 없는 상태의 증명을 영구 선행조건으로 요구하지 않도록 적용 여부를 구분해야 한다. 숨은 물성·texture identity를 관측하지 못한 문제는 이와 별개다. [S2, S3, S4, S5, W1, W2]

## 3. 고정할 설계 원칙

- 기존 broker·서명·writer·fence·journal·예산·unknown 처리와 품질 계산을 재사용한다.
- source code와 현재 host 관측을 구현한다. caller JSON, 함수 존재, 정상 반환만으로 물리 효과를 인증하지 않는다.
- 정상 drape의 상태 변화와 remesh/import로 인한 대응 무효화를 다른 의미로 관리한다.
- 측정 결과가 특정 export 순간의 artifact에 대한 것인지, live 문서 현재성까지 증명하는지 명시한다.
- 품질 기준을 실행 중 낮추거나 필수 metric을 optional로 바꾸어 성공을 만들지 않는다.
- 기존 복합 문서 보존을 유지하면서, 새 프로젝트에 적합한 별도 실행 경로를 구현한다.
- 새 의존성, 범용 실행 엔진, 전역 감사 체계, CI gate는 기본안에 없다.

## 4. 추가 구현 묶음

아래 이름 중 “신규 제안”은 아직 존재하지 않는 설계다. 공개 schema·wire·저장 계약 변경은 실제 구현 범위에 명시하며, 이번 문서는 해당 변경을 실행한 것이 아니다.

### F01. 현재 build용 source 계약과 설치 연결 — 우선순위 P0

**수정 위치**

- `shared/native_pattern_binding.py::_unit/qualify`
- `native_preservation.py::_qualified`
- `shared/native_grainline.py::installed_angle_bases`
- `shared/native_semantic_arrangement.py::installed_landmark_frames`
- `ordinary_garment.py::_observe`, `domain_runtime.py`의 adapter 조립
- build별 관측 계약 loader/factory: 소규모 내부 모듈 신규 제안

**구현**

1. 단일 build 상수를 임의 범용 허용으로 바꾸지 않고, 설치된 코드가 해석·검증하는 build 계약 목록으로 대체한다. key는 실제 실행 파일 hash, build, Python ABI, dispatcher/source 버전 및 사용 API 서명을 포함한다.
2. 단위·축·export option 의미·native grainline zero axis/회전 방향/주기는 build 교정 항목으로, avatar landmark와 target mapping은 현재 문서 관측 항목으로 분리한다.
3. 이미 검증된 동일 계약은 재사용한다. source/build/options가 바뀐 계약만 직접 관련된 관측으로 갱신한다.
4. grainline의 setter/getter 값이 같다는 사실만으로 2D 재료 좌표의 방향까지 증명하지 않는다. 알려진 비대칭 panel의 실제 방향과 연결한다.
5. landmark frame은 현재 avatar/pose/선택과 실제 3D 배치를 관측해 생성한다. arrangement metadata readback과 실제 placement를 별도 결과로 둔다.
6. 서버와 MD dispatcher의 호환 계약을 함께 설치하는 경로를 기존 installer에 연결한다. v3 ordinary parent는 사용 가능 경로로 설계하고, 현재 미지원인 v4 ordinary grant 및 UI mutation은 독립 후속 범위로 표시한다. 기존 authoring 설치만으로 v3 배포가 구성된다고 가정하지 않는다.

**끝나는 조건**

현재 host에 맞는 source가 선택되거나, 필요한 기능별 구체 reason이 반환된다. 과거 .149 증거를 .237에 재사용하지 않는다. source 계약이 없다는 이유를 “사용자가 SDK 자료를 제출하지 않음”으로 돌리지 않는다.

### F02. 관측 식별자와 품질 주장 범위 연결 — 우선순위 P0

**수정 위치**

`NativeSession.inspect`, `GarmentMeasurementObserver._snapshot/_preflight`, `GarmentPlanarRestObserver._qualify/current`, `GarmentAdaptiveObservationSource.acquire`, `GarmentDelivery._snapshot/preflight` 및 해당 내부 관측 모델.

**구현**

다음 개념을 분리하는 내부 관측 계약을 추가한다.

| 개념 | 의미와 갱신 |
|---|---|
| document instance | process/plugin/document lifetime. reopen/import에 따른 전환을 명시 |
| correspondence generation | 2D 재료 좌표와 현재 mesh의 대응을 무효화하는 변경. remesh/도형·UV 의미 변화에 맞춰 갱신 |
| sample identity | 특정 solver receipt와 특정 export artifact에서 얻은 관측. 정상 drape에도 새 sample 생성 |
| claim scope | `native_revision` 또는 `artifact_at_capture` 등 실제 증거가 지지하는 범위 |

`native_revision`은 실제 host 변경 공급원이 검증된 경우만 사용한다. `artifact_at_capture`는 단일 atomic export 또는 원자적 획득이 실제로 검증된 묶음의 품질만 말한다. artifact hash나 애플리케이션 generation을 물리 revision으로 이름만 바꾸지 않는다.

현재의 고정 qualification 객체는 build 교정 증거와 각 획득의 target/profile/snapshot binding으로 분리한다. 갱신할 때 이전 객체의 scope 값만 덮어쓰지 않고 새로운 관측 receipt를 연결한다.

garment와 avatar를 서로 다른 시간에 export한 후 hash가 비슷하다는 이유로 같은 물리 상태로 취급하지 않는다. 하나의 export에 role을 분리해 담거나, solver 정지와 획득 경계의 일관성이 host에서 입증된 경로를 쓴다.

`artifact_at_capture`는 live 문서의 외부 변경 감지·선택 복원·작업 재개 권한을 대신하지 않는다. 후속 mutation은 부모 writer와 현재 source의 admission을 별도로 통과해야 한다. 외부·비동기 변경 통제를 증명할 수 없는 환경에서는 artifact 품질 평가만 가능하고 자동 repair 계속 실행을 보장하지 않는다.

**끝나는 조건**

정상 simulation은 새 sample을 만들고 유효한 rest 대응은 유지한다. remesh/import/target 교체는 관련 대응을 무효화한다. 관측 중 상태가 바뀐 sample은 사용하지 않는다. 기존 v1 증거는 새 의미로 자동 승격하지 않는다.

### F03. 동일 export의 rest 대응과 수렴 관측 구현 — 우선순위 P0

**수정 위치**

- `garment_observation.py::_partition/set_rest_source/rest_observer`
- `garment_quality.py::acquire_rest_correspondence`
- `garment_rest.py`, `garment_adaptive_observation.py`
- qualified UV source: 내부 구현 신규 제안
- 기존 `artifacts/mesh_observation.py::read_obj_geometry` 재사용

**구현**

1. 현재 host에서 실제 native face-corner rest 공급원이 확인되면 해당 source를 사용한다.
2. 없으면 같은 OBJ의 `v/vt/face_corners`와 현재 build에서 교정한 `UV → 실제 2D pattern mm` 변환을 사용하는 source를 구현한다. 현재 parser가 보존하는 정보를 target partition에서 버리지 않도록 수정한다.
3. 실제 panel mapping, native contour/치수, scale·회전·mirror·UV overlap·face coverage를 검증한 변환만 허용한다. packed UV를 임의 scale로 환산하지 않는다.
4. 기존 `qualified_unpacked_uv` 계산 경로에 face별 rest 좌표를 공급한다. source 타입 검사는 설치 코드로 제공된 명시적 구현에 한해 넓힌다.
5. adaptive 수렴은 고정된 재료 좌표 sample을 각 현재 mesh triangle에 barycentric mapping해 비교하는 경로를 추가한다. 이 sample은 “같은 재료 위치”이며 persistent native vertex UID가 아니다.
6. rest·grainline·region·seam boundary 공급은 각각 실제 증거를 사용한다. UV 방향을 grainline이라고 추정하지 않는다.

**끝나는 조건**

동일 export에서 실제 물리 의미가 있는 strain/region 값이 계산되며, 정점 순서나 remesh 상태가 달라진 경우에도 검증된 재료 좌표 계약에 따라서만 수렴을 비교한다. remesh 후에는 이전 correspondence를 재사용하지 않고, 새 source 관측으로 같은 재료 좌표 의미를 다시 증명한 경우에만 시간 비교를 이어간다. source가 성립하지 않으면 필수 strain은 unknown으로 남고 품질 pass를 만들지 않는다.

### F04. 현재 MD용 생성·봉제·소재·배치 경로 완성 — 우선순위 P0

**수정 위치**

`shared/native_semantic_sewing.py::_inventory/qualify`, `geometry/seam_inventory.py`, `adapters/sewing.py`, `shared/native_semantic_arrangement.py`, `garment_materials.py`, `workflows/garment_operations.py`, recipe primitive 및 현재 source phase handlers.

**구현**

1. 봉제 관측을 backend 인터페이스로 분리한다. native의 실제 endpoint/interval getter가 확인되면 우선 사용한다. 다음 후보는 현재 build에서 실제 구조를 읽고 native 결과와 대조한 교환/프로젝트 artifact parser다. CPX/ZPRJ 내부에 필요한 정보가 있다는 가정으로 구현하지 않는다.
2. 공식 seam count/list getter는 ID의 생성·소속 확인에 사용할 수 있다. 이 정보만으로 edge pair, partial interval, 방향을 관측했다고 주장하지 않는다.
3. readback 공급원이 확보된 범위부터 기존 full/partial/internal/curved semantic seam에 연결한다. 없는 범위는 plan의 해당 기능만 unavailable로 반환한다. 이 단계에서 데이터 공급이 실제로 불가능하면 그 기능의 host 한계로 남기며, 완전자동화 달성을 선언하지 않는다.
4. 곡선·내부선·fold·소재·grainline·arrangement의 기존 primitive를 parent phase에 연결한다. 소재 source hash와 native 실제 물성·appearance·assignment 증거를 구별한다.
5. JSON/CPX 전환이 필요한 자산 변환은 소유한 폐기 가능 문서에서 수행한다. 사용자 문서의 scene replacement를 일반 import처럼 취급하지 않는다. 변환 후 실제 semantic/material/3D readback 없이 계속하지 않는다.
6. native 예산에 이미 등록된 직선 생성·이름·기본 봉제 경로는 재사용한다. 내부선·point edit·소재 수정·retopo 등 신규 mutation은 실제 같은 호출의 후조건 readback, 입력 크기별 readback tail 상한, manifest 광고를 함께 구현한다. whitelist만 추가하지 않는다.
7. `_NATIVE_READBACK_BOUNDS`, `_native_mutation_reservation`, `_runtime_manifest`, `NativeJobBudget._advertisement_key`의 계약을 같은 변경 묶음으로 맞춘다. 필요한 tail 예산이 부족하면 mutation 전에 거절한다.

**끝나는 조건**

필요한 native 작업과 관측이 같은 parent writer/journal/budget 안에서 실행된다. raw boolean·count·오래된 JSON 증거만으로 봉제/소재 품질을 통과시키지 않는다.

### F05. 새 소유 프로젝트와 기존 문서 보존 분리 — 우선순위 P0

**수정 위치**

immutable garment plan의 실행 scope, `compile_garment_spec`의 preserve phase, `native_garment.py`, grant resolver, `native_preservation.py`, `reimport_preservation.py`, `AdaptiveRuntime.capture_checkpoint/restore_checkpoint` 및 기존 native checkpoint/open/transition.

**구현**

- **`owned_project` 신규 제안:** 작업이 소유한 별도 document/process/output root를 고정한다. 원본은 변경하지 않는 방식으로 보호한다. 전용 instance 확보 가능 여부는 실제 설치·라이선스·실행 환경에서 관측하며, 불가능하면 소유권이 없는 현재 문서를 자동 대체하지 않는다.
- **`existing_document` 신규 제안:** 현재 사용자 문서의 대상 의상과 보호 객체를 고정한다. 기존 선택적 3D·소재·주변 객체 보존 계약을 유지한다.

두 모드의 preserve capability는 Boolean 하나로 대신하지 않고 적용 범위와 증거를 가진다. 시작 후 실패 때문에 보호 범위를 자동 축소하지 않는다.

소유 프로젝트의 회귀 복원은 기존 ZPRJ+fabric sidecar를 재사용하되, project 저장 성공과 재개방 성공을 실제 복원 완료로 취급하지 않는다. 부모 journal에 복원을 먼저 기록하고 실제 3D, panel membership, 봉제/fold, grainline, material 및 요청 물성/appearance를 다시 읽는다. 허용 오차는 고정 profile에서 가져온다.

reopen 후 native index, target guard, rest correspondence를 재결합한다. 내부 권한 scope의 새 document generation 전환은 같은 소유 project lifecycle 안에서 처리한다. 다른 사용자 문서로 권한을 넓히지 않는다.

보존 항목은 `present`, `verified_absent/not_applicable`, `unobserved`를 구별한다. product에 없는 colorway와 관측하지 못한 texture·hidden physics를 같은 상태로 처리하지 않는다. “없음”도 실제 inventory/product 계약의 근거가 필요하다.

기존 복합 문서에서는 가능한 in-place 수정부터 연결하고, 선택적 보존이 검증되지 않은 scene replacement는 계속 제한한다. 신규 의상의 초기 import는 가능하면 첫 drape 전에 끝낸다.

unknown mutation, 소유권 상실, 복원 응답 소실 후 자동 재시도나 catch-all restore를 하지 않는다. 기존 observe-only 복구를 유지한다.

**끝나는 조건**

소유 프로젝트의 전체 복원은 실제 roundtrip readback으로 확인된다. 기존 문서의 선택적 보존은 별도 상태로 보고된다. 한 모드의 성공을 다른 모드 지원으로 확대하지 않는다.

### F06. 설치된 v3 parent와 최종 산출물의 실제 연결 — 우선순위 P1

**수정 위치**

`NativeGarmentAuthoringFactory`, `InstalledNativeGarmentRoute`, `domain_runtime.py`, `native_garment_stages.py`, `GarmentMeasurementObserver`, `GarmentDelivery`, `ordinary_garment_phases.py`, `blender/`의 기존 resource scripts.

**구현**

1. 기존 signed v3 parent에 `environment_observer`, `phase_factory`, `measurement_factory`, `delivery_factory`를 실제로 공급한다. 기존 legacy lowerer는 보존·simulation·quality 등 미지원 phase가 남으므로 registry만 채워 전체 실행이 된다고 가정하지 않는다.
2. F01–F05의 검증된 capability만 해당 installed route에 광고한다. create/bind/sew primitive와 나머지 phase handlers를 하나의 부모 실행으로 연결한다. 별도 nested mutation job을 만들지 않는다.
3. 실제 export의 단위·축·대상 selection, profile별 metric acquisition, editable content를 제공한다. 품질을 측정한 sample과 전달하는 artifact의 관계를 유지한다.
4. 우선 소유 프로젝트에서 static garment의 editable ZPRJ와 요청된 mesh 형식 한 가지를 연결한다. 일반 legacy frozen route의 현재 OBJ 제약을 존중한다. 다른 형식·retopology·skin/deformation은 동일 계약의 별도 capability로 이어 구현하며 전체 목표에서 삭제하지 않는다.
5. editable ZPRJ는 실제 재개방과 편집 가능한 panel/seam/material readback으로 판단한다. ZIP 구조가 유효하다는 사실만으로 editable-content를 인증하지 않는다.
6. consumer를 요청한 경우 기존 패키지에 포함된 Blender/target adapter를 통해 최종 artifact를 실제 import하고 단위·UV·material·요청된 deformation을 확인한다. 사용하지 않는 consumer의 설치를 전역 선행조건으로 만들지 않는다.
7. consumer 진입·결과·artifact hash는 기존 durable 기록에 연결한다. 응답 소실 시 원래 실행을 관측하며 중복 실행하지 않는다.
8. 최종 파일들을 재확인한 뒤 완료 manifest를 기록한다. artifact의 과거 품질 pass를 이후 변경된 live 문서의 pass로 바꾸지 않는다.

**끝나는 조건**

`GarmentSpec → 실제 native phase → 실제 측정 → 고정 품질 기준 → 요청된 artifact → 필요한 consumer`의 한 지원 경로가 실제로 연결된다. 구현 완료와 host에서 실행해 확인한 완료는 별도 기록한다.

### F07. 입력 초안·profile·조치 반환 연결 — 우선순위 P1

**수정 위치**

`garment_tools.py::prepare_garment`, `GarmentSpecV1`의 기존 구조, 기존 `md_pattern_from_image` draft handoff, `workflows/garment.py`의 compile 입력, source-owned profile 선택기 신규 제안.

**구현**

1. 자연어/참고 이미지 분석은 기존 multimodal client handoff를 이용한다. 서버는 template/치수/소재/봉제 참조를 deterministic하게 정규화하고 기존 spec compiler에 넘긴다. 새 외부 AI 서비스나 의존성을 기본으로 추가하지 않는다.
2. 사용자에게 기술 hash·native ID·관측 receipt·수십 개 품질 threshold 작성을 요구하지 않는다. 자동 관측·자산 resolver·사전에 정의한 용도/소재 profile로 생성한다.
3. profile의 숫자는 제작 목표, 실제 치수, 소재 데이터 또는 교정 근거를 갖는다. 근거 없는 값으로 임의 합격을 만들지 않는다. 기준이 없는 필수 metric은 `needs_profile`로 반환한다.
4. 품질/출력/시간/native-call/repair 예산을 prepare 시 선택·고정한다. immutable plan hash에 반영하고 실행 중 완화하지 않는다.
5. prepare 결과의 각 blocker에 `target`, `reason_code`, `resolution_owner`, `next_action`, `blocking_phase`를 연결하는 응답 확장을 설계한다. 이는 신규 제안이며 기존 API 호환을 유지하는 명시적 확장으로 구현한다.
6. 자동 관측/지원 bootstrap/adapter 설치로 해결할 항목, 구현자가 해결할 source 부재, 현재 host의 미지원 기능, 사용자가 결정할 의미·누락 자산을 구별한다. 동일 미해결 조건을 반복 질문하지 않는다.

**끝나는 조건**

일반 사용 입력에서 실행 가능한 spec 또는 실제 필요한 최소 질문으로 이어진다. 시스템의 미구현 adapter를 사용자 자료 부족으로 보고하지 않는다.

## 5. 실행 순서와 작업 경계

| 순서 | 구현 결과 | 선행 |
|---|---|---|
| 1 | F01 현재 host 계약, F02 관측 의미와 source binding | 독립 병행 가능 |
| 2 | F03 rest/수렴 source, F04 봉제·소재·배치 및 native bound | F01, F02 |
| 3 | F05 소유 프로젝트 복원/기존 문서 보존 분기 | F01–F04의 필요한 readback |
| 4 | F06 installed v3 route와 요청 출력 연결 | F01–F05 |
| 병행 | F07 draft/profile 및 prepare 조치 연결 | 기존 spec 재사용, F01/F02의 결과 계약 반영 |

첫 실행 경로는 **현재 build에서 필요한 source가 실제로 성립한 소유 프로젝트 모드**로 잡는다. 기존 복합 문서의 선택 복원, curved/internal/partial의 미지원 부분, 다른 출력 형식·retopo·skinning, v4/UI mutation은 각 기능의 실제 source를 갖추는 후속 항목으로 유지한다. 첫 경로가 통과했다고 이 항목들을 완료 처리하지 않는다.

외부 변경 감지나 seam/rest readback 공급원이 host에서 확보되지 않는 경우, 성공 경로를 억지로 만들지 않는다. 구체적으로 어느 source 계약이 성립하지 않는지 기록하고 가능한 artifact 관측·지원 모드까지만 제공한다. API에 필요한 기능이 있다는 보장은 이 계획에 포함하지 않는다.

## 6. 구현 시 직접 확인 범위

이번 요청은 추가 계획이므로 아래 확인을 실행하지 않았다.

- F01: 현재/다른 build 계약 선택, 단위·축·grainline 교정 적용, stale evidence 거절.
- F02: 정상 simulation sample 증가와 대응 유지, remesh/import 무효화, 관측 중 변경 거절.
- F03: same-file face-corner mapping, UV scale/mirror/overlap/coverage 실패, 재료 좌표 convergence.
- F04: seam 상대·interval·방향, missing readback, tail 부족 시 native mutation 0회.
- F05: 소유권 불일치, restore 후 semantic rebind, unknown 복원 재실행 금지, 관련 상태 roundtrip.
- F06: 요청 artifact와 품질 sample의 연결, 파일 교체 감지, consumer 중복 방지, 실제 editable-content.
- F07: 자동 해결 가능한 blocker와 실제 사용자 질문 구분, profile 고정, 같은 질문 반복 방지.

코드 변경 후 L1 및 해당 변경 지점의 L2를 우선하며, 공유 계약 변경에 필요한 경우만 관련 모듈 L3를 사용한다. 전체 suite·CI·벤치마크·전체 설치 조합은 이 계획의 자동 필수 단계가 아니다. 실제 의상 한 건의 종단 실행은 L4에 해당하는 별도 실환경 확인으로 취급하고, 실행 전에 대상·위험·예상 소요를 구체화해 승인을 받는다. 이번 상태는 **L4 미실행**이다.

품질·자동화·안정성 검수는 위 고정 범위의 연결과 실패 처리를 확인한다. 확인한 결함의 수정 부분만 재검토하며, 통과 후 새 기준을 추가하거나 전체 감사를 반복하지 않는다. 계획 수용과 실제 소프트웨어/모델링 결과의 합격을 분리한다.

## 7. 구현에 필요한 사용자 조건

현재 **추가 SDK 문서나 adapter 자료를 요청할 필요는 없다.** 구현은 현재 소스와 공개 공식 문서로 설계할 수 있다. 실제 물리 의미의 확인에는 MD가 설치된 Windows 환경과 필요한 출력 consumer에 접근할 수 있어야 한다.

실제 구현 변경 범위에는 source 등록, 관측/실행 scope 내부 schema 및 필요한 공개 응답 확장이 포함된다. 이번 계획에서는 코드·설정·schema·버전을 변경하지 않았다. 구체 실행 시 기존에 승인된 범위를 재사용하고 실제 확대되는 범위만 분명히 한다.

완전자동화의 사용자 입력은 제작 목표, 대상이 모호할 때의 avatar 선택, 출력 용도 및 실제 누락 자산에 한정하도록 구현한다. 임의 이미지에서 보이지 않는 구조·물성을 항상 정확히 복원하거나, vendor가 노출하지 않는 native 상태를 소스 수정만으로 확보할 수 있다고 보장하지 않는다.

## 8. 근거

- [S1: 최신 구현 commit](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/commit/7fdaf57bee97f1314dc58e386681f345016bc0b5), [진행 및 차단 문서](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/7fdaf57bee97f1314dc58e386681f345016bc0b5/docs/implementation_20261115/IMPLEMENTATION_PROGRESS_AND_BLOCKERS.md), [README](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/7fdaf57bee97f1314dc58e386681f345016bc0b5/README.md)
- [S2: native garment source registry](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/7fdaf57bee97f1314dc58e386681f345016bc0b5/src/marvd_mcp/native_garment.py), [ordinary phase registry](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/7fdaf57bee97f1314dc58e386681f345016bc0b5/src/marvd_mcp/ordinary_garment_phases.py)
- [S3: build와 pattern binding](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/7fdaf57bee97f1314dc58e386681f345016bc0b5/src/marvd_mcp/shared/native_pattern_binding.py), [grainline](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/7fdaf57bee97f1314dc58e386681f345016bc0b5/src/marvd_mcp/shared/native_grainline.py), [arrangement](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/7fdaf57bee97f1314dc58e386681f345016bc0b5/src/marvd_mcp/shared/native_semantic_arrangement.py)
- [S4: 봉제 inventory](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/7fdaf57bee97f1314dc58e386681f345016bc0b5/src/marvd_mcp/shared/native_semantic_sewing.py)
- [S5: native 보존](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/7fdaf57bee97f1314dc58e386681f345016bc0b5/src/marvd_mcp/native_preservation.py), [reimport 보존](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/7fdaf57bee97f1314dc58e386681f345016bc0b5/src/marvd_mcp/reimport_preservation.py)
- [S6: 관측](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/7fdaf57bee97f1314dc58e386681f345016bc0b5/src/marvd_mcp/garment_observation.py), [rest](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/7fdaf57bee97f1314dc58e386681f345016bc0b5/src/marvd_mcp/garment_rest.py), [품질](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/7fdaf57bee97f1314dc58e386681f345016bc0b5/src/marvd_mcp/garment_quality.py), [adaptive](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/7fdaf57bee97f1314dc58e386681f345016bc0b5/src/marvd_mcp/garment_adaptive_observation.py)
- [S7: native runtime](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/7fdaf57bee97f1314dc58e386681f345016bc0b5/src/marvd_mcp/native_runtime.py), [native budget/dispatcher](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/7fdaf57bee97f1314dc58e386681f345016bc0b5/plugin/marvd_mcp_v3.py)
- [S8: compiler](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/7fdaf57bee97f1314dc58e386681f345016bc0b5/src/marvd_mcp/workflows/garment.py), [lowerer](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/7fdaf57bee97f1314dc58e386681f345016bc0b5/src/marvd_mcp/workflows/garment_operations.py), [delivery](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/7fdaf57bee97f1314dc58e386681f345016bc0b5/src/marvd_mcp/garment_delivery.py), [tools](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/7fdaf57bee97f1314dc58e386681f345016bc0b5/src/marvd_mcp/garment_tools.py)
- [W1: MD 공식 API 목록](https://developer.marvelousdesigner.com/list.html)
- [W2: MD 공식 변경 기록](https://developer.marvelousdesigner.com/changelog.html)
- [W3: MD 공식 export option/type](https://developer.marvelousdesigner.com/optiontype.html)

## 계획 검수 상태

| 검수 담당 | 대상 | 판정 | 열린 계획 blocker |
|---|---|---|---:|
| 품질 | F02/F03, F06의 관측과 최종 artifact 연결 | ACCEPT | 0 |
| 자동화 | F01/F04/F06/F07의 source·factory·예산·입력 연결 | ACCEPT | 0 |
| 안정성 | F05의 보존·복원·권한·unknown, F01/F06의 설치·실행 범위 | ACCEPT | 0 |

검수 대상 초안의 SHA-256은 `9f8775176bace059e9508415ca4d94a97b60a3aa0ac5a34f950df411cb17c50f`다. 검수 뒤 품질 담당자가 제안한 remesh 후 새 source 재관측 문장, 제목 간 공백과 이 판정 기록만 반영했다. 계획의 요구나 실행 범위는 추가하지 않았다.

이 판정은 추가 구현 계획의 연결과 실패 처리에 관한 것이다. source adapter 구현·실제 MD 기능 가용성·모델링 품질·완전자동화·최종 전달 결과의 합격을 뜻하지 않는다. 검수에서 애플리케이션 수정·테스트·호스트 실행·푸시를 수행하지 않았다.


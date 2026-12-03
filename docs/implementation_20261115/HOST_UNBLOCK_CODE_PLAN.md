> [!WARNING]
> **SUPERSEDED (2026-12-03):** 이 적용 전 초안 문서는 대체되었습니다. 최신 단일 코드 수준 구현 계획은 [`docs/MASTER_IMPLEMENTATION_PLAN.md`](../MASTER_IMPLEMENTATION_PLAN.md)를 참조하십시오.

# 실제 host 차단 해제: 적용 코드 계획

기준 커밋: `37d354e719c8e717f2bcb8500e513980bfa6bc4d`  
작성일: 2026-11-16 (Asia/Seoul)

이번 납품은 **실행 가능한 읽기 전용 수집기 1개와 런타임 개선 코드 초안 3개**다. 수집기는 저장소에 추가한다. 런타임의 교정 workflow·lease·관측 source·복원 source 변경은 아래 문서에 적용 위치와 코드로 준비했으며 아직 `src/`에 적용하지 않았다. 현재 `blocked` 상태나 MD 모델링 합격 판정을 이 문서로 변경하지 않는다.

## 1. 파일과 실제 적용 범위

| 파일 | 포함 내용 | 이번 상태 |
|---|---|---|
| [scripts/capture_garment_host.py](../../scripts/capture_garment_host.py) | 실제 현재 host의 기존 read-only MCP 응답을 한 번씩 수집·보존 | 실행 코드 추가, CLI·컴파일 확인 |
| [AUTOMATION_PATCH_DESIGN.md](host_unblock_code/AUTOMATION_PATCH_DESIGN.md) | 기존 ordinary authoring 경로의 고정 교정 workflow, native 호출 예산, 최초 교정 진입 코드 | 적용 전 코드 초안 |
| [QUALITY_PATCH_DESIGN.md](host_unblock_code/QUALITY_PATCH_DESIGN.md) | raw getter·OBJ 수집, joint garment/avatar OBJ, UV/native 대응 계산 및 source 연결 코드 | 적용 전 코드 초안 |
| [STABILITY_PATCH_DESIGN.md](host_unblock_code/STABILITY_PATCH_DESIGN.md) | 실제 host ownership, calibration lease의 broker bind/native claim, full-scene collector와 rebind | 적용 전 코드 초안 |

원본 v3 명세와 F01–F07 계획·구현 기록은 각 작성 시점의 기록으로 유지한다. 이 문서는 현재 남은 실제 source 생산 경로를 구체화한다.

## 2. 차단 원인에 대응하는 구현 순서

| 순서 | 변경 위치·진입점 | 생성할 실제 결과 | 다음 단계로 넘길 조건 |
|---|---|---|---|
| H01 현재 입력 수집 | 신규 `scripts/capture_garment_host.py` | 현재 process·runtime manifest·scene·pattern·fabric·arrangement 응답과 원문 파일 hash | 응답을 수집한 상태. 교정·소유권 판정은 하지 않음 |
| H02 최초 교정 producer | `Engine.authoring_submission`, `broker.authoring.register_authoring_session`, `shared.authoring_scope.admit_native`, 설치된 고정 native workflow | 승인된 전용 환경에서 생성한 제한된 도형과 raw readback·signed receipt | 실제 process/document/source 결합, 제한된 예산, 알려진 실행 결과 |
| H03 기하·대상 source | 신규 내부 raw measurement collector, `NativeObjGeometryObserver`, `GarmentMeasurementObserver` | 실제 export 옵션과 authenticated OBJ; 같은 joint OBJ의 garment/avatar role mapping | 실제 build·artifact·target·단위별 교정 자료가 있는 범위 |
| H04 UV/rest source | 신규 내부 UV qualification 코드, `GarmentUVRestObserver.qualification_observer` | 실제 native contour와 OBJ v/vt 경계의 대응, affine 후보·별도 점 검증·coverage 결과 | 단위·반사·coverage·역할 구분이 실제로 확인된 범위 |
| H05 전체 보존 source | 구체 `OwnedProjectStateSource.observe/rebind`와 `OwnedProjectCheckpointAdapter` 연결 | 저장/재개방 전후 전체 필요한 facet 및 실제 index/binding/rest 대응 갱신 | 현재 대상의 필수 상태와 재연결을 모두 관측 |
| H06 생산 route 연결 | `NativeGarmentAuthoringFactory`, `bridge.observation_adapters["native_garment_routes_v1"]` | 실제 source factory와 지원 profile이 연결된 설치 route | 해당 v3 deployment와 원본 보호·owned scope·품질·복원 source가 모두 성립 |

각 단계는 자신이 생산할 자료에 해당하는 제한된 source를 먼저 만든다. 생산 garment 실행기가 요구하는 full-scene qualification을 최초 교정의 선행조건으로 호출하지 않는다. 반대로 제한된 교정 성공을 일반 의상 생산 권한으로 승격하지 않는다.

### 최초 교정에 연결할 기존 경로

`Engine.authoring_submission(kind="authoring.operation")`은 기존 `windows_legacy` ordinary authoring 실행기의 승인·intent 중복 방지·journal·native 예산을 재사용할 수 있다. 교정 producer는 이 경로에 **설치된 고정 workflow**로 추가한다. caller가 임의 Python, SDK 함수 목록, source callback 또는 `verified=true`를 공급해 권한을 얻는 경로는 만들지 않는다.

- final plan은 Engine이 checkpoint·budget 단계를 정규화한 **뒤**의 것을 사용한다.
- broker의 기존 `BEGIN IMMEDIATE` 안에서 final plan·승인 grant·실제 관측 범위와 lease를 bind한다.
- native의 기존 admission transaction에서 exact operation·owner·dispatch를 검증한 뒤, native entry와 lease claim을 함께 commit한다.
- unknown 결과는 현재 journal에서 관측으로 해소한다. 새 lease나 intent를 자동 생성해 같은 mutation을 재실행하지 않는다.

이 경로는 생산 `run_parent()`의 full-scene source 요구를 낮추지 않는다. 상세 삽입 위치와 코드는 자동화·안정성 문서에 있다.

rectangle 다음의 raw OBJ는 `raw_obj_export_v1` 전용 lease와 별도 stable intent로 exact `ExportOBJW` 한 번을 승인한다. 이 lease는 rectangle의 인증된 완료 request와 새 현재 scope를 대조한 뒤 발행한다. rectangle lease를 재사용하지 않으며, export가 unknown이면 새 intent를 발행해 반복하지 않는다. 반환 artifact는 기존 `OrdinaryArtifactAuthority.authenticate()`와 `read_obj_geometry()`를 재사용해 읽는다. ordinary protocol 2 요청을 `NativeSession`이나 v3 acquisition으로 가장하지 않는다.

### 실제 환경의 선행조건

마지막 구현 기록의 MD `2026.1.237`, protocol 2, PID `31724`는 과거 관측이다. 현재 PID나 설치 상태로 사용하지 않는다. 이번 세션에서 새 MD host 관측은 수행하지 않았다.

첫 교정 구현 대상은 **폐기 가능한 전용 Windows host/분리 환경의 실제 MD process와 활성화된 ordinary protocol-2 dispatcher**다. 기존 `launch_fixed_md()`는 MD가 이미 실행 중이면 새 실행을 거절한다. 현재 launcher가 같은 host의 두 번째 독립 MD를 제공한다고 가정하지 않는다. 새 process 실행만으로 dispatcher가 활성화됐다고 처리하지 않는다.

`NativeBootstrap.start(owned_process=..., gui_hwnd=...)`는 v3 installer에 결합된 진입점이다. 이를 ordinary protocol-2 plugin 활성화 함수처럼 호출하지 않는다. 현재 환경에 전용 process·dispatcher가 없다면 그 환경 공급이 남은 실제 선행작업이다.

별도 host의 PID 숫자가 기존 host의 PID와 다르다는 사실만으로 생산 `owned_project` 격리가 증명되지 않는다. 실제 original instance/document·보호 경로 관측과 owned source를 함께 연결해야 한다.

## 3. 지금 실행할 수 있는 수집기

수집기는 현재 저장소가 설치된 MD Windows host에서 사용한다. 새 의존성이나 설정을 추가하지 않는다. `--pid`에는 해당 host에서 현재 관측한 process ID를 전달하고, `--output-dir`에는 checkout 밖의 **아직 존재하지 않는** 디렉터리를 전달한다.

PowerShell에서 host 실행 담당자가 실제 값으로 `$mdRepo`, `$mdPid`, `$captureRoot`를 정한 뒤 실행한다.

```powershell
python "$mdRepo\scripts\capture_garment_host.py" --repo "$mdRepo" --pid $mdPid --output-dir "$captureRoot"
```

기존 v3 deployment를 사용한 읽기가 목적이면 `--deployment <현재 deployment 파일>`을 함께 전달한다. 생략하면 기존 `--runtime authoring --tool-mode compat` 서버를 사용한다. 실행 중 다른 transport/runtime으로 전환하지 않는다.

고정된 **MCP tool 호출 6개**를 순차로 한 번씩 보낸다. session 초기화 등 protocol 메시지 전체나 내부 SDK 호출이 6회라는 뜻은 아니다.

1. `md_status`
2. `md_read(workflow="runtime_manifest")`
3. `md_read(workflow="scene_info")`
4. `md_read(workflow="list_patterns")`
5. `md_read(workflow="list_fabrics")`
6. `md_read(workflow="arrangement_context")`

수집 디렉터리에는 시작 정보, 요청·전체 MCP 응답 원문, 완료/중단 manifest를 새 파일로 저장한다. 각 응답의 request ID를 보존하고 파일 hash를 기록한다. 결과가 tool error이거나 `md_read.status != "ok"`이거나 읽기가 문서 변경을 보고하면 중단한다. transport·파일 저장 오류가 생긴 경우에도 이미 저장한 원문을 유지하고 가능한 범위에서 미확정 요청을 기록한다. 출력 디렉터리 전체를 덮어쓰거나 호출을 재시도하지 않는다.

exit 0은 6요청의 응답 수집 완료다. 물리 단위·소유권·현재 dispatcher와 checkout의 일치·최종 의상 품질이 확인됐다는 뜻이 아니다. exit 2는 수집 중단이다. 실행 전 입력 오류나 최종 manifest 자체를 저장할 수 없는 오류는 예외로 종료한다.

`ownership_verified`, `physical_calibration_verified`, `source_registration_performed`는 수집 결과에서 모두 false다. 실제 signed receipt 의미 검증은 기존 runtime 검증기를 재사용한다. JSON hash를 native 서명으로 사용하지 않는다. 수집 결과는 host에서 보관하며 이 script는 업로드하지 않는다.

## 4. 품질 코드의 완료 범위

### 같은 최종 artifact에서 의상과 아바타를 측정

현재 별도 garment/avatar export는 서로 다른 acquisition이므로 동일 순간의 body collision 증거가 되지 못한다. 코드 초안은 `NativeObjGeometryObserver`의 joint export 옵션, `GarmentMeasurementObserver`의 config/preflight와 단일 partition, quality의 collision 분기를 함께 변경한다. 같은 OBJ의 face를 실제 source로 확인된 role에 배정한다.

이 결과는 그 artifact에 직렬화된 기하의 판정이다. live repair 권한에는 별도 live source가 필요하다. `serialized_artifact_geometry` 결과를 원자적 live capture로 바꾸지 않는다.

### UV/native 대응의 실제 계산

코드 초안은 현재 build에서 얻은 raw native contour와 해당 OBJ의 UV 경계를 사용한다. affine 후보, 후보의 모호성, 독립 검증점, 영역 coverage를 계산한다. grainline의 zero axis·회전 방향·주기는 별도 native 교정 대상이다. UV 축을 grainline으로 복사하지 않는다.

현재 `EXPORT_FIELD_TYPES`에는 `weldType`이 없다. `bSingleObject=False`도 unwelded 증거가 아니다. 실제 .237 exporter descriptor와 값을 수집한 뒤 관측된 타입만 코드에 반영한다. 미확인 `bWeld`나 enum 값을 만들어 넣지 않는다.

### 전체 보존과 consumer 완료

source collector는 필드마다 실제 getter·artifact·자산 근거를 사용한다. 특히 소재 숨은 물성, texture의 native 연결·변환, seam endpoint/interval/direction, fold, trim/graphic, 3D correspondence는 현재 완전한 공급원이 확인되지 않았다. 없는 값은 unobserved로 유지한다.

빈 rectangle에서 읽은 contour는 일반 복합 의상의 전체 보존 증거가 아니다. `OwnedProjectStateSource.rebind()`는 reopen 이후 실제 indices/bindings/references를 갱신해야 한다. 최종 OBJ의 품질을 얻어도 editable ZPRJ roundtrip이나 consumer 전달 성공이 자동으로 성립하지 않는다.

## 5. 적용 후 필요한 직접 확인

아래 확인은 해당 코드가 실제 적용되는 단계의 직접 사례다. 전체 suite·CI·E2E를 새로 자동 실행하는 절차는 추가하지 않는다.

- lease: 다른 process/source/최종 plan, 중복 claim은 native mutation 전에 거절. lease 소비와 native entry가 같은 transaction으로 처리됨.
- 제한된 probe: 실제 SDK call 수와 필수 readback을 기존 counter로 기록. unknown 결과의 자동 재실행 없음.
- joint OBJ: 동일 artifact의 실제 role mapping 성공과 mapping 모호성 거절.
- UV: 실제 contour와 검증점의 오차·mirror·coverage 결과; 독립 단위·grainline 교정과 구분.
- restore: 해당 대상의 필요한 facet 비교와 실제 재연결; 실패한 상태를 recovered로 만들지 않음.

실제 의상 종단 실행은 L4다. 이번 수집기·코드 초안 작성이나 push가 이를 실행하는 승인을 뜻하지 않는다.

## 6. 이번 검증과 검수 기록

- Python `3.12.14`에서 수집기 CLI `--help` 실행과 변경 파일 `py_compile`을 통과했다.
- CLI 확인 환경의 `mcp`는 `1.29.0`이다. 저장소 pin은 `1.27.1`이며 버전을 변경하지 않았다. 사용하는 `ClientSession`의 timeout·`call_tool`과 `StdioServerParameters.cwd`는 [공식 v1.27.1 source](https://github.com/modelcontextprotocol/python-sdk/tree/v1.27.1/src/mcp/client)에서도 확인했다. pin 환경에서 transport를 실행한 것은 아니다.
- MD 연결·native mutation·실제 export·교정·복원은 미실행이다. L4 전체 suite·CI·E2E도 미실행이다.
- 품질·자동화·안정성 검수의 범위는 이 패키지의 **적용 코드 준비 상태와 관측 권한 경계**다. 실제 runtime 또는 모델링 결과의 완벽/합격 판정과 구분한다.

| 검수 영역 | 판정 | 확인한 구체 범위 |
|---|---|---|
| 품질 | ACCEPT | raw/qualification 분리, 같은 OBJ의 role partition·collision, UV와 grainline/seam의 구분, ZPRJ·consumer의 실제 source 선행 |
| 자동화 | ACCEPT | ordinary 최초 교정, 기존 승인·journal·실제 호출 예산, 별도 export intent, protocol 2와 v3 경계, 실제 수집기와 실행 순서 |
| 안정성 | ACCEPT | 소유 process와 document 범위, broker bind/native claim의 transaction, 일회성 lease, unknown 재실행 금지, exact API export authority 연결 |

연결 검수에서 확인한 export operation 불일치는 코드 초안에서 수정했다. rectangle은 고정 workflow로, raw OBJ는 exact API `ExportOBJW`로 실행한다. export lease는 SDK kwargs가 아닌 signed final plan의 `calibration` metadata에서 조회한다. 따라서 기존 `OrdinaryArtifactAuthority`를 그대로 재사용하는 경로와 맞는다. 검수자는 문서·코드 초안을 정적으로 확인했으며 실제 host 실행의 성공을 판정하지 않았다.

## 근거

- [현재 구현 및 차단 기록](IMPLEMENTATION_PROGRESS_AND_BLOCKERS.md)
- [기준 build source registry](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/37d354e719c8e717f2bcb8500e513980bfa6bc4d/src/marvd_mcp/shared/build_qualification.py)
- [기준 production garment 경로](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/37d354e719c8e717f2bcb8500e513980bfa6bc4d/src/marvd_mcp/native_garment.py)
- [기준 artifact 관측 경로](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/37d354e719c8e717f2bcb8500e513980bfa6bc4d/src/marvd_mcp/garment_observation.py)
- [기준 owned 복원 경로](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/37d354e719c8e717f2bcb8500e513980bfa6bc4d/src/marvd_mcp/owned_project_restore.py)


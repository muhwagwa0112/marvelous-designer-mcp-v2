# Marvelous Designer MCP 구현 준비 명세

## 2026-11-16 실행 소스 통합

[실제 적용 내용·실행 진입점·검증 범위](SOURCE_INTEGRATION_20261116.md)를 현재 상태의 시작점으로 사용합니다. 이전 패키지의 모듈 37개와 patch 9개를 실제 `src/`, `scripts/`, `plugin/`에 통합했고, 첫 부팅 승인 저장소 의존·출력 timeout·CPX artifact 연결·관측 provenance의 결함을 함께 수정했습니다.

이 브랜치에서는 통합 source를 직접 사용합니다. 아래 제안 패키지와 source assembly manifest는 적용 전 기록입니다. 실제 MD/Blender 실행과 current-build CPX 관계/feature 해석 및 물리·자산 자료의 설치는 별도 미검증 조건으로 남아 있습니다.


## 2026-11-16 남은 구현 상세 코드 — `026e31f` 기준

- [추가 코드·남은 구현·적용 순서](remaining_design_026e31f/README.md)
- [소스 조립 manifest](remaining_design_026e31f/integration_manifest.json), [설치 입력·동일 source 실행](remaining_design_026e31f/INSTALLATION_AND_RUN.md)
- [실제 avatar·rig/pose·material·좌표 입력 생산](remaining_design_026e31f/HOST_INPUTS.md)
- [current SDK 원본 수집·CPX/feature 이관](remaining_design_026e31f/SDK_SEMANTICS.md)
- [곡선·3D 배치·기존 프로젝트 보존](remaining_design_026e31f/ADVANCED_GEOMETRY_AND_PRESERVATION.md)

새 Python 코드 11개와 installer/bootstrap patch를 추가했습니다. 이전 패키지와 합친 module 37개·patch 9개의 경로/hash/적용 순서를 manifest로 고정했습니다. current SDK에서 `ExportPatternJSON`과 `ImportPatternJSON`이 동작하지 않는다는 공식 계약을 반영하여 raw 자료 수집과 실제 decoder·feature 이관을 구별합니다. **적용 전 설계·코드이며 production 적용이나 실제 모델 합격을 뜻하지 않습니다.**


## 2026-11-16 최종 완성 여정 — `137431e7` 기준 적용 전 코드

- [전체 연결·적용 순서·완료 조건](completion_journey_137431e/README.md)
- [입력·모든 생성 phase·실측 descriptor·설치 bundle의 세부 계약](completion_journey_137431e/PHASES_AND_CAPABILITIES.md)
- [실제 acquisition·진행·중단 회수](completion_journey_137431e/AUTOMATION_JOURNEY.md)
- [교정·측정·grain·배치·simulation source](completion_journey_137431e/CALIBRATION_AND_MEASUREMENT.md)
- [독립 재개방·파생 topology/skin·consumer·최종 전달](completion_journey_137431e/FINALIZER_AND_CONSUMER.md)

이 패키지는 빈 provider interface 이후의 concrete 공급자·factory·호출부 patch와 마지막 전달/재개 경로를 함께 준비합니다. 후보 ZPRJ 봉인과 최종 production delivery를 분리하고 원래 품질·모든 출력·consumer 요구는 보존합니다. **아래의 과거 v3 ACCEPT는 당시 설계 검수이며, 이번 제안의 production 적용 또는 실제 MD 모델 합격을 뜻하지 않습니다.** 실제 수행한 검증과 남은 host 조건은 새 README에 기재했습니다.

## 원본 v3 설계 기록

최종 모델링 품질, 완전자동화, 안정성을 위한 코드 수준 수정 계획과 검수 결과입니다.

- 검토 기준: `64bd4ae8d74c914970bea66d4c7e559177f43016`
- 기준일: 2026-11-15
- 최종 명세: v3
- 검수: 모델링 품질·자동화·안정성 모두 `ACCEPT`, 열린 명세 blocker 0개

## 2026-11-16 `8492311` 통합 이후 중단 수정 패키지

- [적용 전 패치·코드와 확인 결과](stall_fix_8492311/README.md): 재개 결함 5건의 unified patch 2개(대상 source 8개), 교정·최종 전달을 완성하기 위한 제안 모듈 2개.
- [자동화 재개](stall_fix_8492311/AUTOMATION_RESUME_FIX.md), [생성 후보 재개](stall_fix_8492311/GENERATED_RESUME_FIX.md), [교정 완료 경로](stall_fix_8492311/CALIBRATION_COMPLETION.md), [최종 전달 완료 경로](stall_fix_8492311/FINAL_DELIVERY_COMPLETION.md).

기준은 `84923119dcfecac1ea2515849373c88a1650d5e8`입니다. 이 패키지는 **적용 전 준비 코드**이며, production 적용·Windows/MD 실행·최종 품질 합격을 뜻하지 않습니다. 아래의 과거 검수·구현 상태와 구분합니다.

## 2026-11-16 반복 중단 개선안 — 적용 전 코드

- [통합 적용안과 검증 결과](resume_code_20261116/README.md): `3606e17` 기준 제안 모듈 7개, 상세 설계 문서 및 순수 계산 검증 사례.
- [자동화·재개](resume_code_20261116/AUTOMATION_RECOVERY_CODE.md), [교정·UV 품질](resume_code_20261116/QUALITY_CALIBRATION_CODE.md), [생성 전용 후보·최종 전달](resume_code_20261116/GENERATED_CANDIDATE_CODE.md).

이 패키지는 **적용 전 제안 코드**입니다. Production 구현·설치·MD 실행 완료를 뜻하지 않습니다. 기존 구현과 미적용 연결, 수행한 문법·직접 계산 확인, 남은 실제 host 조건을 각 문서에서 구분합니다.

## 현재 차단 해제용 코드 준비

- [HOST_UNBLOCK_CODE_PLAN.md](HOST_UNBLOCK_CODE_PLAN.md): `37d354e` 기준 최초 교정·실제 측정 source·전체 복원 source의 적용 위치, 선행 관계와 코드 준비 범위.
- [scripts/capture_garment_host.py](../../scripts/capture_garment_host.py): 기존 읽기 전용 MCP 6요청을 한 번씩 수집하는 실행 코드.
- [자동화 코드 초안](host_unblock_code/AUTOMATION_PATCH_DESIGN.md), [품질 코드 초안](host_unblock_code/QUALITY_PATCH_DESIGN.md), [안정성 코드 초안](host_unblock_code/STABILITY_PATCH_DESIGN.md).

세 설계 문서는 작성 당시의 코드 초안입니다. 아래 런타임 진입점을 추가했으며, 실제 MD 교정·소유 process·전체 복원 source 확보와 구분합니다.

### 교정 및 관측 런타임 진입점

새 public MCP tool이나 job kind 없이 기존 ordinary authoring 경로를 사용합니다. host 담당 코드는 [`calibration.py`](../../src/marvd_mcp/calibration.py)의 함수를 순서대로 호출합니다.

연결 상태 `idle`만으로 해당 dispatcher가 최신 ordinary authoring 계약을 지원한다고 판단하지 않습니다. 실제 signed `authoring_context`와 `calibration_case_contract`가 필요합니다. 이전 dispatcher가 `Unknown workflow: authoring_context`를 반환하면 클라이언트의 `AUTHORING_CONTEXT_UNAVAILABLE`에 원본 request ID와 native 원인을 보존합니다. 전용 환경에 현재 dispatcher와 shared 모듈을 함께 설치·활성화한 후 진행합니다.

1. 전용 Windows 환경에서 기존 launcher가 기록한 실제 `launch_attempt_id`와 활성 ordinary dispatcher를 확보합니다. `install_disposable_calibration_host()`는 현재 process·startup document·설치 source·새 출력 경로에 대한 정확한 기존 confirmation을 요구합니다. 기존 사용자 문서를 새 교정 문서로 바꾸거나 launcher guard를 해제하지 않습니다.
2. `acquire_calibration_lease()`로 stable intent에 묶인 rectangle lease를 발행하고 `submit_rectangle2d_calibration()`로 제출합니다. 한 launch attempt에는 rectangle specimen을 한 번만 발행합니다. 실제 raw 호출 10개와 admission/최종 관측을 포함하는 job 예산은 최대 64개입니다.
3. 확정된 rectangle request 이후 [`observe_ordinary_export_options()`](../../src/marvd_mcp/host_export_options.py)로 실제 `ImportExportOption` descriptor·타입·기본값을 읽습니다. descriptor 관측만으로 weld 의미나 물리 단위가 확인되지는 않습니다.
4. 모든 사용 가능 export 필드의 값을 명시해 `acquire_export_calibration_lease()`와 별도 stable intent를 발행하고 `submit_raw_obj_calibration()`로 exact `ExportOBJW`를 한 번 제출합니다. `observe_raw_obj_calibration()`는 기존 artifact authority로 원본 signed request·receipt·파일을 재인증하여 읽습니다.

`input_required` 응답은 기존 정확한 confirmation 절차를 사용합니다. 재호출 시 intent를 유지합니다. 제출·native entry 후 결과가 unknown이면 journal을 관측하며 새 intent/lease로 재실행하지 않습니다. lease의 `claimed`는 성공 표시가 아닙니다. 실제 kernel/process/document/source 관측, final plan·grant bind와 native entry/lease claim은 각 기존 transaction에서 결합됩니다.

측정·복원 source의 내부 API와 범위:

- [`host_measurement_capture.py`](../../src/marvd_mcp/host_measurement_capture.py)는 실제 raw getter·옵션·OBJ를 수집합니다. ordinary protocol 2 export를 v3 acquisition으로 바꾸지 않습니다.
- `GarmentMeasurementObserver(joint_config=...)`는 독립적으로 확인된 target scope를 사용해 한 OBJ의 전체 face를 garment/avatar로 분할합니다. 품질 판정 범위는 해당 직렬화 artifact이며 live atomic capture가 아닙니다.
- [`NativeContourUVQualificationSource(...).install()`](../../src/marvd_mcp/host_uv_qualification.py)은 실제 native contour·vt 경계의 유일 affine, 별도 검증점과 coverage를 계산해 UV rest observer에 연결합니다. 현재 straight single-contour만 지원하며, 정확한 build의 독립 단위·UV calibration이 먼저 필요합니다. grainline은 별도 설치된 angle calibration이 필요합니다.
- [`NativeOwnedProjectStateSource`](../../src/marvd_mcp/native_owned_project_state.py)는 관측 가능한 native 입력을 읽고 `rebind_patterns()`로 실제 패턴 binding을 갱신합니다. 숨은 소재/texture·seam/fold·trim/graphic·독립 3D vertex correspondence는 여전히 unobserved이며, 전체 qualification과 full restore는 거절합니다.

`.237` 교정 record와 production source factory/route는 추가하지 않았습니다. 전용 host의 실제 교정과 독립 reference, 필수 전체 보존 facet이 확보되어야 후속 생산 경로를 설치할 수 있습니다.

## 최신 구현과 후속 작업

- [IMPLEMENTATION_PROGRESS_AND_BLOCKERS.md](IMPLEMENTATION_PROGRESS_AND_BLOCKERS.md): `37d354e`까지의 구현 범위와 남은 실제 MD 조건.
- [ADDITIONAL_IMPLEMENTATION_PLAN.md](ADDITIONAL_IMPLEMENTATION_PLAN.md): 해당 구현을 기준으로 정리한 F01–F07 추가 작업, 수정 위치·선행 관계·완료 조건.

추가 계획은 품질·자동화·안정성 검수 모두 `ACCEPT`이며, 실제 MD 실행이나 모델링 결과의 합격을 뜻하지 않습니다. 아래 원본 v3 명세와 검수 JSON의 상태는 작성·검수 당시의 기록입니다.

## 파일

| 파일 | 내용 |
|---|---|
| [IMPLEMENTATION_SPEC.md](IMPLEMENTATION_SPEC.md) | 수정 파일·함수, 공통 계약, 실행 순서, 실패 처리와 직접 확인 사례 |
| [IMPLEMENTATION_TASKS.json](IMPLEMENTATION_TASKS.json) | 12개 구현 작업의 선행 관계, 수정 위치와 검증 범위 |
| [REVIEW_VERDICTS.json](REVIEW_VERDICTS.json) | 독립 검수자의 판정, 해결한 지적과 남은 호스트 조건 |

## 원본 v3 명세의 적용 범위

원본 v3 명세 커밋은 구현 준비 문서를 추가했습니다. 해당 명세 작성 시점에는 애플리케이션 코드 구현과 MD·Blender 실행 검증을 수행하지 않았습니다.
명세와 JSON 안의 실행·Git 변경 상태는 문서 작성 및 검수 시점의 기록입니다.

P01·P02부터 작업별 선행 관계에 따라 구현합니다. P12는 각 변경의 직접 확인 범위이며 전체 테스트·CI 실행을 자동 요구하는 별도 단계가 아닙니다.
공개 API, 저장 schema, wire 계약, 일반 문서 권한 policy 및 패키지 구조 변경은 실제 구현 승인 범위에 포함해야 합니다.

검수한 `IMPLEMENTATION_SPEC.md`의 SHA-256:

```text
70373fe9c307f698ea22a0e7f8d0fd8f90358059ca6f7bcf1280b3e696ee04be
```




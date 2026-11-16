# 남은 구현의 상세 코드와 적용 계획 — `026e31f` 기준

> **후속 source 통합 완료:** 모듈과 patch는 실제 source 경로에 반영됐습니다. 현재 실행 진입점과 추가 수정은 [SOURCE_INTEGRATION_20261116.md](../SOURCE_INTEGRATION_20261116.md)를 보세요. 아래 내용은 `ae949e7`에 보관한 적용 전 설계 기록입니다. 통합된 브랜치에서 source assembly를 다시 실행할 필요는 없습니다.

**남은 연결을 실제 Python 코드, 기존 호출부 patch, 파일별 적용 manifest로 구체화한 패키지다.** 이전 [최종 완성 여정](../completion_journey_137431e/README.md)에 이어 설치 입력, actual host asset 자료, current SDK 원본 수집, 곡선·3D 배치·기존 프로젝트 보존, 같은 승인 batch의 실행을 연결한다.

기준 source는 [`026e31f8820a857d6b0e48cdf31cbda2c1ef10bd`](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/commit/026e31f8820a857d6b0e48cdf31cbda2c1ef10bd), 확인일은 **2026-11-16**이다. **이번 commit은 적용 전 코드와 설계다. Production source 적용, MD/Blender 실행, 실제 모델의 최종 품질 합격을 뜻하지 않는다.** 실제 SDK schema·host 관측이 있어야 작성할 수 있는 decoder와 설치 자료는 아래에서 분리한다.

## 1. 납품 파일과 실제 역할

새 Python 파일은 **11개**(runtime/host 제안 10개와 source 조립 도구 1개), 추가 patch는 **1개**(기존 source 3개 변경)다. [통합 manifest](integration_manifest.json)는 이전 패키지까지 합친 **모듈 37개·patch 9개·기존 source 23개**의 정확한 경로와 hash를 고정한다. 문서 안의 변수 예제와 의사코드는 별도로 표시했으며, 실제 실행 코드와 혼동하지 않는다.

| 파일 | 제공한 코드·변경 | 실제 적용 위치 |
|---|---|---|
| [assemble_completion_source.py](assemble_completion_source.py), [integration_manifest.json](integration_manifest.json) | 원본 blob/package hash 확인, 새 detached worktree 생성, 정확한 module 배치와 patch 순서 적용 | 명시적으로 실행하는 host 조립 도구 |
| [generated_installation_inputs.py](proposals/generated_installation_inputs.py) | 실제 runtime·bundle·profile digest 확인, required format/consumer/observation 누락 수집, 기존 profile의 정확한 교체 | `src/marvd_mcp/` 및 기존 installer |
| [08_generated_installation_and_discovery.patch](patches/08_generated_installation_and_discovery.patch) | production profile이 없는 최초 준비 runtime의 순환 의존 제거, `--generated-inputs`를 실제 설치 profile에 연결 | `bootstrap.py`, `generated_finalizer_source.py`, `scripts/install_background_bridge.py` |
| [run_completion_server.py](proposals/run_completion_server.py) | 조립한 checkout의 source를 고정하고 실제 `server.main()` 호출 | `scripts/` |
| [run_completion_batch.py](proposals/run_completion_batch.py) | 준비 종료·승인이 끝난 같은 run의 원래 deadline과 journal로 진행·대기·결과 반환 | `scripts/` |
| [blender_host_input_capture.py](proposals/blender_host_input_capture.py), [host_input_candidates.py](proposals/host_input_candidates.py) | 실제 file/binary/operator·mesh·landmark·rig/pose·재질 수집, 독립 reference와 좌표 계산, 기존 profile field 조립 | `src/marvd_mcp/` 및 명시적 fresh Blender 실행 |
| [seam_source_capture.py](proposals/seam_source_capture.py), [seam_relation_fixtures.py](proposals/seam_relation_fixtures.py) | stable intent와 기존 승인으로 CPX/stitch raw 자료 수집, 원래 request/receipt/settlement 재인증, 관계 차이를 구분하는 입력 정의 | `src/marvd_mcp/`, ordinary authoring 진단 경로 |
| [exact_native_curve.py](proposals/exact_native_curve.py) | 실제 descriptor 기반 곡선 encode/readback와 control 다항식의 전구간 오차 증명 | `src/marvd_mcp/`, geometry compiler/observer 연결안 |
| [measured_arrangement.py](proposals/measured_arrangement.py) | 명시적 회전 순서·실측 축의 SO(3) 변환, scalar 표현 가능성, Curved surface/UV mesh의 실제 배치 비교 | `src/marvd_mcp/`, arrangement/measurement 연결안 |
| [opaque_project_fork.py](proposals/opaque_project_fork.py) | 실제 저장된 ZPRJ·지정 dependency를 분리 복사, 원본 digest 유지, 기존 open 승인 1회와 원래 receipt 회수 | `src/marvd_mcp/`, 기존 사용자 프로젝트의 복제 작업 경로 |

## 2. 이번에 확인한 중요한 공백

### 최초 준비와 production 설치의 순환 의존

이전 제안의 `build_installed_finalizer_sources()`가 production profile이 없는 최초 교정 runtime에서도 `installed_generated_bundle`을 import할 수 있었다. 해당 bundle을 생산하려는 준비 단계에서 이미 완성된 bundle을 요구하는 문제다. 추가 patch는 profile이 없는 경우 provider/route를 등록하지 않으며, **production profile이 구성된 경우에는 실제 bundle을 계속 요구한다.** source 누락을 available로 바꾸는 우회는 없다. 상세 호출 순서는 [INSTALLATION_AND_RUN.md](INSTALLATION_AND_RUN.md)에 있다.

### current SDK의 PatternJSON 경로

공식 current API 문서는 2026.1 이후 `ExportPatternJSON`과 `ImportPatternJSON`이 항상 `False`이고 파일 export/import를 하지 않는다고 명시한다. 따라서 이전 JSON collector/import 제안은 그 동작을 실제 지원하는 build의 source 없이 current production 경로로 채택할 수 없다. 실제 `ExportPatternCPX`와 `GetAllStitchProperty`를 수집하는 코드는 준비했지만, 수집 사실을 endpoint·구간·방향의 해석 완료로 바꾸지 않는다. [공식 API 목록](https://developer.marvelousdesigner.com/list.html)

`ConvertPatternJSONToCPX`는 현재 장면을 교체하면서 CPX 파일을 출력한다. [SDK_SEMANTICS.md §5.1](SDK_SEMANTICS.md#51-json-only-notchfoldmaterial-입력-경로의-별도-이관)에 `qualified_phase_program`·`generated_feature_import`의 정확한 수정 함수, generated-only destructive scope, 입력 원문·출력 artifact 연결, 실제 document transition, ref/measurement 재생성, 후속 feature 관측을 지정했다. current grammar와 원본 관측이 없으므로 converter executor와 production decoder를 구현 완료라고 표시하지 않는다. [공식 API 목록](https://developer.marvelousdesigner.com/list.html)

## 3. 남은 작업과 코드의 연결 순서

새로운 합격 기준을 추가하는 목록이 아니다. 이전 여정이 이미 요구한 실제 자료를 어디서 만들고 어느 코드에 넣을지 고정한다.

| 순서 | 상세 작업·호출 경로 | 남는 실제 입력 또는 구현 | 종료 상태 |
|---|---|---|---|
| 1 | manifest로 이전·이번 코드와 patch를 새 worktree에 조립 | 선택한 source commit과 새 destination | `source_assembled`; 설치·품질 판정 아님 |
| 2 | generated profile 없는 최초 배포 → 기존 calibration → `install_reviewed_calibration_bundle()` | 실제 executable/build/ABI, owned 준비 문서, 독립 단위·UV·grain·배치 reference | paired physical source bytes |
| 3 | `blender_host_input_capture` → `host_input_candidates` | 실제 avatar·landmark annotation·rig/pose·texture·operator/좌표 자료 | provenance를 가진 configuration candidate |
| 4 | 진단용 `prepare_capture → submit_capture → archive_capture → read_capture_archive` | 실제 current-build CPX/getter 원본, 실제 의미를 해석할 schema | raw archive. decoder qualification과 구별 |
| 5 | 같은 원본 source를 seam inventory·feature import·finalizer에 연결 | 확인한 schema로 production decoder, CPX native artifact collector, 정확한 converter admission/transition 구현 | 지원한 의미와 build에만 source 선택 |
| 6 | 실제 curve/arrangement descriptor가 요구된 설계에 대해 compiler·observer adapter 연결 | native control grammar, 필요한 3D 연산과 독립 readback | 요구한 곡선·방향·배치의 실제 표현 가능성 |
| 7 | 기존 프로젝트가 입력이면 `plan_opaque_fork → materialize_opaque_fork → open_fork_once` | 저장된 실제 프로젝트, 정확한 dependencies, 기존 open 승인 | 원본 bytes 보존 및 작업 복제본. full semantic restore 아님 |
| 8 | `stage_generated_bundle → build_generated_profile_inputs → installer --generated-inputs` | 같은 runtime/source/profile의 실제 evidence와 기존 설치 승인 | source pair와 상세 profile이 포함된 새 배포 |
| 9 | 같은 source server → batch 동결·기존 승인·준비 종료 → `run_completion_batch` | 원래 approved run/profile, 실제 source와 output roots | 원래 coordinator의 최종 결과 또는 정확한 unresolved 사유 |

필요한 native 의미가 없으면 4~6번에서 얻은 자료를 그대로 보존한다. 관계 schema를 추측하거나 요청 spec을 실제 관측값으로 복사해서 다음 단계로 넘기지 않는다. 지정한 support 범위 외의 curve/internal-line/partial seam/3D rotation을 요청했다면 미지원 사유가 최종 결과에 남는다.

## 4. 세부 계약 문서

- [INSTALLATION_AND_RUN.md](INSTALLATION_AND_RUN.md): 새 source worktree, source staging 위치, installer 입력, 동일 source server, 승인 batch 실행 명령과 상태별 동작.
- [HOST_INPUTS.md](HOST_INPUTS.md): 각 avatar/landmark/rig/pose/material/coordinate field의 원본 locator·단위·생산 함수·consumer·변경 시 처리.
- [SDK_SEMANTICS.md](SDK_SEMANTICS.md): current SDK 확인, raw capture의 authority 한계, 실제 decoder에 필요한 자료, JSON-only feature 경로의 구체 이관.
- [ADVANCED_GEOMETRY_AND_PRESERVATION.md](ADVANCED_GEOMETRY_AND_PRESERVATION.md): exact curve/control 관측, 3D 배치와 Curved 의미, 원본 파일 보존과 전체 상태 관측의 구별, 기존 함수별 adapter 위치.

## 5. 수행한 검증과 미실행 범위

| 수행 항목 | 명령·범위 | 결과 |
|---|---|---|
| 추가 patch 적용 | `git -C verification apply patches/08_generated_installation_and_discovery.patch`와 같은 호출을 patch의 절대 경로로 수행. 이전 patch가 반영된 bootstrap/finalizer 및 현재 installer의 별도 사본 3개에 적용 | exit 0, 적용 성공 |
| Python L1 | Python **3.12.14**, `py_compile.compile(path, cfile=..., doraise=True)`로 새 Python 11개와 이번 patch 적용 결과 3개만 컴파일 | **14/14 통과** |
| manifest 원본 연결 | 기존 package의 module 27개·patch 8개 bytes로 계산한 Git blob SHA를 실제 기준 tree와 비교. 신규 module target 중복/기존 충돌과 base target 존재 확인 | **35개 원본 일치**, 모듈 37개·patch 9개·base source 23개 고정 |

이전 통과한 patch/UV 직접 확인은 재실행하지 않았다. **source 조립 도구 실행, production 적용·설치, MD/Blender 실행, L2/L3 테스트, 전체 회귀·E2E·L4·CI는 미실행**이다. 문법 검사는 import 또는 실제 host 동작 검증이 아니다. manifest 원본 비교도 native 의미나 모델 품질을 인증하지 않는다.

## 6. 실제 완료에 대한 제한

이 패키지는 남은 구현 작업을 코드와 정확한 자료 생산·호출 계약으로 준비한 결과다. 현재 host의 실제 CPX 관계 schema, feature grammar, physical/coordinate/asset calibration, advanced geometry support가 확보되지 않은 부분은 여전히 실제 입력 또는 후속 adapter 구현이 필요하다. `opaque_project_fork`는 저장된 원본 bytes를 보호하며 미저장 live 문서나 관측되지 않는 전체 상태의 복원을 인증하지 않는다.

최종 모델 품질과 완전자동화 성공은 이전 [완료 조건](../completion_journey_137431e/README.md#2-완료-조건과-상태의-의미)을 그대로 따른다. 같은 native/consumer effect의 unknown을 새 intent로 재실행하지 않고, required output/consumer·품질 threshold·원래 deadline을 줄이거나 늘려 성공 처리하지 않는다.

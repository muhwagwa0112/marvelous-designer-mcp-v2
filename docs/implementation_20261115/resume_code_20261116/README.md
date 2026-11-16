# 반복 중단 개선안 — 코드 준비 패키지

기준: `muhwagwa0112/marvelous-designer-mcp-v2` / `3606e179cafb8f6fc0e52b031b7112ec878a76f8`  
브랜치: `codex/md-quality-automation-20261115`  
작성일: 2026-11-16 (Asia/Seoul)

이 패키지는 **적용 전 개선안과 Python 제안 코드**다. 이 커밋은 설계 문서와 제안 코드 패키지를 추가한다. Production 파일, 설치 설정, 실행 중인 MD에는 적용하지 않는다. Python 제안 파일의 문법·순수 계산 확인과 실제 MD 통합 성공을 구분한다.

현재 원격 README에는 구형 dispatcher의 `Unknown workflow: authoring_context` 처리 조건이 있지만, 이번 중단의 새 native request/receipt는 없다. 따라서 dispatcher 복구는 그 오류가 실제로 확인된 경우에만 선택한다. 현재 코드에서 직접 확인한 후속 장애는 최초 교정 producer 부재, dense/symmetric UV 경계의 계산 제한, 전체 owned restore qualification 부재다.

## 파일

| 파일 | 담당하는 실제 변경 |
|---|---|
| [AUTOMATION_RECOVERY_CODE.md](AUTOMATION_RECOVERY_CODE.md) | dispatcher 단발 활성화, 기존 제출/실행과의 경쟁 방지, rectangle·옵션·OBJ 교정 실행 및 재개 |
| [QUALITY_CALIBRATION_CODE.md](QUALITY_CALIBRATION_CODE.md) | 고밀도 UV 경계 대응, 대칭 후보 판별, raw 기반 독립 교정 생산과 설치 연결 |
| [GENERATED_CANDIDATE_CODE.md](GENERATED_CANDIDATE_CODE.md) | 생성 전용 후보 실행, 실제 worker 교체, artifact 선택, 최종 editable ZPRJ·consumer 완료 |
| `proposals/automation/` | `authoring_activation.py`, `calibration_resume.py`, `host_export_options_resume.py` |
| `proposals/quality/` | `uv_boundary_alignment.py`, `calibration_numeric_candidates.py`, `known_reference_fixture.py` |
| `proposals/candidates/coordinator.py` | 후보 실행·관측·폐기·최종 결과 선택 coordinator와 필요한 adapter 계약 |
| `verification/check_uv_cases.py` | 이번 변경에 직접 대응하는 순수 UV 계산 사례 2개 |

## 1. 이번에 준비할 변경 범위

| ID | 직접 문제 | 준비할 코드와 적용 위치 | 완료 의미 |
|---|---|---|---|
| R01 | 살아 있는 old resident가 새 workflow를 지원하지 않아도 연결을 재사용 | 기존 `ui_bootstrap.invoke_dispatcher`와 `observe_authoring`을 재사용하는 단발 복구; `broker.authoring.register_authoring_session`과 기존 instance writer의 짧은 동기화 | 정확한 오류의 요청을 보존하고, 다른 native 작업을 재전송하지 않은 채 현재 dispatcher 계약 확인 |
| R02 | 새 UV source가 이미 끝난 교정을 요구하므로 최초 교정을 생산하지 못함 | 기존 `calibration.py`/raw collector를 잇는 실행기, 비대칭 패널·joint export의 한정 사례, 독립 기준과 raw 값을 대조하는 producer | 실제 값이 계산된 feature만 해당 build/source에 설치. 최초 raw 수집에는 생산 route가 필요하지 않음 |
| R03 | OBJ 외곽 sample 수와 native corner 수가 다르면 거절; 대칭 후보는 모두 모호 | `host_uv_qualification.py`의 boundary 대응과 affine 후보 선택을 교체하는 순수 계산 코드 | 전체 원본 경계·triangle 검증을 유지하며, 실제 anchor/rule이 있는 대칭 패널도 판별 |
| R04 | 새 의상 생성도 전체 실패 상태의 lossless restore를 시작 조건으로 요구 | `garment_execution_scope`, compiler, parent runner, delivery에 생성 전용 후보 경로 추가 | 후보별 실제 결과를 보존·비교하고 요청된 ZPRJ/consumer까지 확인. 기존 사용자 문서의 복원 계약 유지 |

이 범위는 구현되어야 할 호출 연결까지 포함한다. `qualified=True`, 가짜 checkpoint, no-op restore, caller JSON의 증거 필드로 기존 검사를 통과시키는 방법은 포함하지 않는다.

## 2. 공통 실행 순서

1. 현재 host의 실제 오류와 process/document를 기존 관측으로 확인한다. 살아 있는 연결만으로 최신 source가 적용됐다고 판단하지 않는다.
2. 정확한 구형 workflow 오류일 때만 R01의 단발 활성화 경로를 실행한다. 진행 중이거나 미확정인 native 작업은 먼저 기존 journal의 관측 대상으로 유지한다.
3. R02의 기존 rectangle readback과 raw OBJ를 확보한다. 이 결과는 실제 입력 자료이며 물리 교정 완료가 아니다.
4. 독립 reference로 단위·축·UV 변환을 계산한다. 필요한 비대칭/joint 사례는 각각 승인된 고정 작업으로 추가한다.
5. R03의 원본 경계 검증을 사용해 현재 대상의 rest/strain 측정 source를 연결한다.
6. R04의 후보 실행은 필요한 실제 source가 설치된 후 진행한다. 후보마다 요청된 품질과 출력 조건을 그대로 적용한다.

문서의 단계 순서는 새로운 반복 점검 절차를 의미하지 않는다. 각 단계는 필요한 작업 또는 다음 작업의 실제 입력을 생산한다.

## 3. 공유할 계약

### 승인·identity·재개

- 기존 ordinary intent·grant·native journal·remaining budget을 사용한다.
- host/process는 PID뿐 아니라 process start time, executable identity, Windows 사용자/세션과 결합한다.
- native에 진입한 요청이 unknown이면 같은 작업을 새 intent나 lease로 재전송하지 않는다.
- dispatcher 활성화가 불확실한 경우에도 무한 재클릭하지 않는다. 실제 signed read로 해소할 수 있는 범위만 관측한다.
- 이전 승인·lease가 만료되면 expired 상태를 명시한다. 자동으로 새 host 권한을 만들거나 native deadline을 초기화하지 않는다.
- 재개용 파일은 실행 위치와 기존 ID를 찾는 자료다. 승인·소유권·교정의 근거로 사용하지 않는다.

### 물리 교정

`InstalledBuildContract`는 현재 executable hash, MD build, Python ABI, dispatcher/source version 및 실제 API signature와 결합해야 한다. raw 값의 왕복 일치만으로 mm·축·grainline의 물리 의미를 인증하지 않는다.

단위가 확인된 reference의 길이와 실제 native 길이를 비교할 때 사용하는 관계는 다음과 같다.

```text
mm_per_native_unit = reference_length_mm / observed_native_length
```

서로 다른 변/기준점을 사용해 fit에 쓰지 않은 관측도 확인한다. 알려지지 않은 입력 단위, scale 또는 exporter enum을 임의 상수로 채우지 않는다. 기존 pattern unit 소비자가 mm만 처리한다면 다른 scale을 등록하는 것에 앞서 소비자의 변환 처리가 필요하다.

### UV 계산

- 순서가 있는 원본 vt loop와 source index를 보존한다.
- 후보 계산을 위해 축약한 경계와 검증에 사용하는 원본 경계를 구분한다.
- 오목한 corner, seam의 인덱스 구분, 방향, 구간 진행 순서를 유지한다.
- 대칭 후보는 독립 anchor 또는 실제 교정된 rule로 좁힌 후 유일성을 확인한다.
- 계산 모듈은 변환 후보·잔차·대응 정보를 반환한다. native receipt나 qualification을 발행하지 않는다.
- 최종 전체 triangle의 coverage·면적·겹침 검사는 기존 `map_uv_panel`로 유지한다.

### 후보 결과와 완료

- 후보 선택에 사용하는 품질 profile과 필수 지표는 실행 전에 고정한다.
- 선택 정책은 승인된 후보 순서에서 원래의 절대 품질 기준·ZPRJ 재개방·요청 포맷·consumer 검증까지 통과한 첫 후보에서 종료하는 것으로 고정한다. 모든 후보를 반드시 실행하거나 전역 최적 결과를 찾았다고 주장하지 않는다.
- 상대적으로 나아진 후보도 모든 필수 최종 기준을 통과해야 최종 결과가 된다.
- 이전 후보의 검증된 출력은 다음 후보가 실패해도 유지한다.
- 후보 간 native index/binding/rest 대응을 재사용하지 않는다. 각 후보 내부의 rest·기하 대응은 계속 필요하다.
- 현재 `GarmentOutputProfile`의 editable project 요구를 유지한다. 선택된 ZPRJ의 실제 재개방·필요 상태·요청된 consumer 검증이 완료되기 전에는 전체 작업 성공을 반환하지 않는다.
- worker 폐기/종료·새 작업 문서 취득은 실제 관측된 lifecycle이어야 한다. callback 이름이 있다는 사실로 새 worker가 확보된 것으로 처리하지 않는다.

## 4. 구현자가 바꿀 위치

| 경로 | 변경 책임 |
|---|---|
| `src/marvd_mcp/broker/authoring.py` | 기존 grant 발행과 단발 recovery의 경쟁 방지 |
| `src/marvd_mcp/ui_bootstrap.py`, `ipc.py` | 기존 bounded activation/read 기능 재사용. 일반 호출에 자동 재시도 삽입 금지 |
| `src/marvd_mcp/calibration.py` 및 제한된 host runner | 실제 기존 함수 순서, stable intent, confirmation, 상태별 재개 연결 |
| `shared/calibration_cases.py`, `shared/calibration_scope.py` | 비대칭 및 joint 사례의 정확한 operation·대상·예산·일회성 범위 |
| `host_uv_qualification.py` | dense boundary 대응, affine 후보 분리와 anchor/rule 선택 |
| 신규 내부 교정 producer 및 `shared/build_qualification.py` | 독립 기준과 authenticated raw를 계산해 실제 feature record 생성·선택 |
| `install.py`와 기존 bundle/source pairing | 새 교정 source 파일도 서버/dispatcher의 동일 source로 설치 |
| `garment_execution_scope.py`, `workflows/garment.py` | 생성 전용 scope와 phase/출력 요구 조립 |
| `native_garment.py`, `workflows/recipes.py` | 실제 초기 save·stage·recipe를 사용하는 생성 후보 parent 연결 |
| 후보 실행기, worker lifecycle, `garment_delivery.py` | 후보 봉인·선택·실제 worker 전환·최종 프로젝트 및 consumer 검증 |

새 scope 값, 저장 record/schema, 내부 route/profile의 변경안은 각 상세 문서에서 기존 항목과 구분한다. 이번 준비 단계에서 설정·공개 API·schema를 변경하지 않는다.

## 5. 현재 확보되지 않은 실제 입력

다음은 코드 초안으로 생성하거나 대체하지 않는 host 자료다.

- 이번 중단을 일으킨 실제 request/receipt와 현재 등록된 dispatcher 경로.
- 현재 MD build의 독립적인 단위·3D 축·UV/target mapping reference.
- 알려진 대상에서 얻은 garment-only/avatar-only/joint raw export.
- 실제 worker의 종료·격리·새 문서 취득과 최종 ZPRJ/consumer 관측.

이 자료가 없는 동안에도 순수 경계 계산, 실제 API와 맞는 실행기 구조, 필요한 적용 위치를 준비할 수 있다. 이를 전체 모델링 실행 성공으로 보고하지 않는다.

기준 형상을 만드는 제안 코드와 host 수집 실행기를 함께 준비한다. 생성한 기준 파일의 수치가 MD 안에서도 같은 물리 단위로 해석됐는지는 실제 native/UI 관측으로 확인해야 하며, 사용자에게 별도 SDK 문서를 제공하라고 요구하는 절차로 넘기지 않는다.

## 6. 준비 코드 검증 및 검수

### 수행 결과

- **L1 통과:** 제안 모듈 7개와 직접 계산 확인 파일 1개, 총 8개 Python 파일을 `ast.parse(..., feature_version=(3, 11))`와 `compile()`로 확인했다. 실행 환경은 Python 3.12.14이며, 저장소의 Python 3.11 문법 호환을 검사했다. Production import나 host 실행 검사는 아니다.
- **L2 통과:** 패키지 루트에서 `python3 verification/check_uv_cases.py`를 실행했다. 결과는 `2 direct UV cases passed (pure calculation; no MD execution)`다.
- 첫 사례는 native 모서리 5개와 UV 경계 sample 25개의 대응 및 원본 구간 보존을 확인한다. 축약 과정에서 숨겨진 경계 돌출부는 거절했다.
- 두 번째 사례는 대칭 사각형을 기준점 없이 주었을 때 모호함을 유지하고, 독립적인 수치 대응점 3개를 주었을 때에만 유일한 변환을 선택했다.

문법 확인에 사용한 명령은 다음과 같다.

```bash
python3 - <<'PY'
import ast
import pathlib
import platform
root = pathlib.Path('.')
paths = sorted((root / 'proposals').rglob('*.py')) + sorted((root / 'verification').glob('*.py'))
for path in paths:
    tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path), feature_version=(3, 11))
    compile(tree, str(path), 'exec')
print(f'{len(paths)} Python files passed syntax/compile validation (Python 3.11 grammar; runtime {platform.python_version()}; imports and MD execution not performed)')
for path in paths:
    print(path)
PY
```

### 분야별 확인

| 범위 | 확인 결과 | 판정의 한계 |
|---|---|---|
| 자동화 | 기존 함수·인수·응답 및 intent/lease/job 재개 분기와 대조 완료. 수정 broker 재시작, optional UI keyword, 만료 후 새 승인 연결을 명시 | 실제 host 실행·broker 배포는 미실행 |
| 품질 | 준비 범위 ACCEPT. 원본 경계·대칭 판별·독립 교정 입출력·registry/source 연결을 정리 | 실제 MD 단위·축·UV 교정 record는 미생성·미설치 |
| 안정성 | 지정 연결 범위 ACCEPT. 문서와 coordinator의 선택·unknown·ZPRJ 완료 조건, activation과 grant issuer의 lock 순서 일치 | 실제 worker acquire/retire/abandon 및 ZPRJ 재개방 adapter는 구현·연결 필요 |

이는 **코드 준비 범위의 판정**이다. 최종 모델링 품질, 완전자동 실행, production 적용 성공의 판정이 아니다. MD/Windows 통합, 전체 테스트, E2E, CI는 미실행했으며 **L4 미실행**이다.

## 기준 소스

- [최신 구현 커밋](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/commit/3606e179cafb8f6fc0e52b031b7112ec878a76f8)
- [현재 교정 진입점](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/calibration.py)
- [현재 UV source](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/host_uv_qualification.py)
- [현재 전체 복원 source](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/native_owned_project_state.py)


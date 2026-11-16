# 실행 소스 통합 — 2026-11-16

`ae949e7bae8eb329e002709af2620d35504291b9`의 제안 패키지를 실제 실행 소스에 반영했다. 이전 패키지까지 합친 **신규 Python 모듈/host script 37개와 patch 9개**를 통합하고, 통합 과정에서 확인한 아래 결함을 수정했다. 기존 source 수정은 **24개**, 직접 회귀 확인 파일은 **2개**다. 의존성·버전·CI 설정은 바꾸지 않았다.

이 브랜치의 `src/`, `scripts/`, `plugin/`을 사용한다. 과거 [조립 manifest](remaining_design_026e31f/integration_manifest.json)는 적용 전 원본 기록이며, 현재 통합된 source에 다시 patch를 적용하는 입력이 아니다. 패키지의 source 원문과 module/patch hash는 보존했다. Patch 05의 `generated_scope.py` 끝 문맥에 원본에 없는 빈 줄 하나가 포함돼 있어, 실제 적용에서는 그 문맥 줄과 hunk count만 맞췄으며 의도한 코드 변경은 유지했다.

## 실제 연결된 기능

| 경로 | 통합 내용 |
|---|---|
| `generated_preparation`, `calibration_journey`, `semantic_calibration`, `installed_bundle_builder` | 생성 전 입력·기준 asset·교정 원문·paired source staging |
| `generated_journey`, `generated_acquisition`, `production_route`, `generated_phase_factory` | 기존 승인 batch·owned worker 획득·실제 native phase와 같은 run의 진행/재개 |
| `generated_finalizer_source`, `generated_observation_provider`, `generated_delivery_completion` | 독립 재개방·실제 측정·파생 출력·원래 parent/child 정산·최종 전달 연결 |
| `generated_mesh_worker`, `generated_output_sources`, `generated_derived_delivery`, `generated_consumer_sources` | 설치된 Blender를 사용하는 실제 출력·rig/pose·consumer 처리와 원본 파일 재인증 |
| `blender_host_input_capture`, `host_input_candidates`, `exact_native_curve`, `measured_arrangement` | 실제 관측과 독립 reference에서 입력 설정을 만드는 코드 및 확인된 descriptor 기반 기하 계산 |
| `seam_source_capture`, `opaque_project_fork` | 원래 native 기록과 CPX 자료 수집, 저장된 프로젝트 원본/작업 복사본 분리 |

## 통합하면서 수정한 원인

1. **준비 runtime의 bundle 순환 의존:** `generated_finalizer` profile이 없는 최초 준비 단계에서는 production source/route를 불러오지 않는다. Production profile이 있으면 실제 installed bundle 요구를 유지한다.
2. **첫 부팅의 승인 secret 의존:** acquisition source 등록 때 `GeneratedCandidateStore`를 열지 않는다. 실제 승인 batch 작업이 시작될 때 기존 승인 저장소를 열고 필요한 테이블을 초기화한다. 등록 과정에서 `secret.bin`을 만들거나 승인 요구를 대체하지 않는다.
3. **출력 실행의 시간 제한 계산:** `remaining_seconds=None`도 가능한 기존 budget에 대해 직접 `min()`을 계산하던 부분을 `NativeJobBudget.clamp_timeout()`에 연결했다. 유한 잔여 시간과 기한 소진도 기존 API가 처리한다.
4. **CPX native artifact 단절:** 정확한 `ExportPatternCPX` 호출의 승인된 새 출력 경로와 실제 bool 반환, bounded stable file bytes를 기존 signed response의 `artifacts`에 연결했다. 수집기는 기존 `path/bytes/sha256` 필드만 사용한다. 원문 reader는 exact operation·기존 인증된 receipt·현재 파일이 모두 맞을 때만 `native_signed_file_hash=True`를 기록한다. 과거 artifact가 없는 raw archive는 host 관측 수준으로 남는다.
5. **새 capture/누락 파일 경로 처리:** 새 intent 디렉터리와 누락 파일 진단에 존재하는 파일만 허용하던 `checked_path` 호출을 해당 용도에 맞췄다. 승인 root·link·실제 파일 검사는 유지한다.
6. **관측 provenance 혼동:** feature interpreter의 API trace와 실제 readback을 구분한다. Setter의 `True` 반환이나 `edit_json`으로 수정한 입력을 `assert/project`의 관측 근거로 사용할 수 없다. 실제 getter와 서명된 JSON 파일의 readback은 유지한다.
7. **export return 계약 누락:** 기존 host fixture에서 직접 확인한 `ExportPatternJSON(arg0: str) -> bool`·`ExportPatternCPX(arg0: str) -> bool`만 기존 `BooleanSuccess`에 연결했다. 다른 실제 signature는 계속 미확정이며 `False`를 성공으로 바꾸지 않는다. 근거는 [`policy-preparation-probe-runtime.json`](../../tests/fixtures/host-evidence/policy-preparation-probe-runtime.json)의 MD `2026.1.149.58486`·`cpython-311` 기록이다. 현재 host를 실행해 얻은 결과라고 주장하지 않는다.

CPX 원본 hash 연결은 봉제 관계 해석 완료가 아니다. `decoded_relations=None`, `production_qualified=False` 경계를 유지하며, CPX binary schema를 추측해 decoder를 추가하지 않았다.

## 실행 진입점

현재 source checkout의 서버를 선택한다. 실제 deployment receipt 경로를 전달한다.

```powershell
python scripts/run_completion_server.py --runtime qualified --deployment C:/MD/worker/deployment.json --tool-mode core
```

이미 준비 종료와 기존 승인이 완료된 batch는 같은 run/profile로 진행한다.

```powershell
python scripts/run_completion_batch.py --deployment C:/MD/worker/deployment.json --run-id APPROVED_RUN_UUID --profile-id APPROVED_PROFILE_ID --allow-local-edits
```

예시의 두 ID는 원래 승인된 값으로 대체한다. 실행기는 새 승인·기한·품질 기준을 만들지 않는다. Queue/running은 같은 child를 관측하고 native/consumer unknown은 원래 기록으로 반환한다. 이 문서를 작성하면서 두 명령으로 실제 runtime을 시작하지 않았다.

최초 교정과 production 설치의 실제 입력 순서는 [INSTALLATION_AND_RUN.md](remaining_design_026e31f/INSTALLATION_AND_RUN.md)의 교정·source staging·profile 입력 절차를 따른다. Source 조립 단계는 이미 반영됐다. `--generated-inputs`는 실제 runtime과 같은 source/bundle/profile digest를 요구한다. 설치 자료와 worker hash는 현재 통합한 파일 bytes로 생성한다.

## 수행한 검증

| 범위 | 명령 또는 확인 | 결과 |
|---|---|---|
| L1 | Python 3.12.14 `py_compile.compile(..., doraise=True)`, 신규/수정 source와 새 직접 회귀 확인 파일만 | **63/63 통과** |
| import 연결 | 변경된 host module 59개를 실제 import. Resident plugin `main()`은 실행하지 않음 | **59개 통과** |
| 실제 CLI 연결 | `python scripts/run_completion_server.py --help`, `python scripts/run_completion_batch.py --help` | 둘 다 exit 0 |
| 첫 부팅 결함 | `PYTHONPATH=src python -m unittest discover -s tests -p 'test_generated_acquisition_registration.py' -q` | **1개 통과** |
| CPX/provenance 결함 | `PYTHONPATH=src python -m unittest discover -s tests -p 'test_completion_stability_regressions.py' -q` | **7개 통과** |

CPX collector 직접 확인은 실제 함수 정의·임시 SQLite grant·실제 파일을 사용하며 resident MD를 시작하지 않는다. Feature 확인은 실제 interpreter에 한정한다. 이 결과는 native 실행·모델 품질·현재 host qualification을 증명하지 않는다. 통과한 검증은 확인 목적으로 재실행하지 않았다.

검증 환경의 설치 버전은 `mcp 1.29.0`, `pydantic 2.13.4`, `pydantic-settings 2.15.0`, `Pillow 13.0.0`, `psutil 7.2.2`다. 이 중 일부는 프로젝트의 선언된 version/range와 다르므로 배포 환경의 동일성은 미검증이다. 환경이나 repository dependency version은 변경하지 않았다.

## 남아 있는 실제 조건

- **MD/Blender 실행·설치·실제 최종 모델 품질 검증·L4/CI는 미실행**이다. 전체 테스트 suite와 E2E도 실행하지 않았다.
- Current SDK의 JSON import/export 제한은 그대로다. CPX/getter의 실제 관계 schema와 feature grammar를 확보해야 production decoder와 conversion 후의 문서 전이/전체 feature 관측을 마무리할 수 있다. [SDK 세부 설계](remaining_design_026e31f/SDK_SEMANTICS.md)의 이관 조건을 유지한다.
- Physical/UV/coordinate source, avatar·rig·pose·재질 자료와 advanced geometry descriptor는 실제 host에서 수집·설치해야 한다. 값의 존재나 hash만으로 물리 의미와 품질을 인증하지 않는다.
- 저장된 ZPRJ bytes의 보존은 미저장 live 문서나 모든 의미 상태의 full restore가 아니다. 기존 full-preservation source가 없으면 해당 경로를 계속 거절한다.

구현의 범위는 실제 source 통합과 위 원인 수정이다. 최종 delivery 판정은 원래 요구된 모델 품질·재개방·모든 출력/consumer·원문 증거가 충족됐을 때만 가능하다.

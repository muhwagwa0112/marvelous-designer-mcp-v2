# 최종 완성까지의 구현 패키지 — `137431e7` 기준

> **2026-11-16 후속 상세 코드:** [remaining_design_026e31f](../remaining_design_026e31f/README.md)를 먼저 읽으세요. 소스 조립·설치 profile·actual host asset·SDK 진단·고급 기하/보존 코드를 추가했습니다. current SDK의 `ExportPatternJSON`/`ImportPatternJSON`은 공식 계약상 동작하지 않으므로 아래 JSON 경로를 그대로 current production 기능으로 해석하지 않습니다. 후속 [SDK 이관 설계](../remaining_design_026e31f/SDK_SEMANTICS.md)가 필요한 실제 schema와 함수별 변경을 지정합니다.

**이 패키지는 생성 준비 → 실제 교정/설치 → 후보 모델 생성·품질 판정 → 별도 process 재개방 → 파생 메시/소비자 검증 → 최종 전달·중단 복구를 연결하는 적용 전 코드와 설계다.** 빈 provider interface와 “후속 구현 필요”라는 제목만으로 작업을 끝내지 않도록 source producer, concrete factory, 호출부 patch, 상태 저장과 원문 재인증까지 함께 준비했다.

현재 repository source에 적용하거나 MD/Blender를 실행한 결과는 아니다. 기준 source는 [`137431e7efb9a5ce55d50d0724560c28587603ce`](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/commit/137431e7efb9a5ce55d50d0724560c28587603ce)이며 날짜는 2026-11-16이다. 이 문서의 구현·검증 범위를 실제 모델의 최종 합격과 구분한다.

제공 범위는 **구체 Python 모듈 27개, 기존 source 22개를 연결·수정하는 unified patch 8개, 상세 문서와 UV 결함 직접 확인 script**다. 구현 폴더 밖의 기존 안내 index도 이 패키지를 먼저 가리키도록 갱신한다.

## 1. 이번 패키지가 닫는 중단 원인

| 현재 source의 끊긴 연결 | 준비한 변경 |
|---|---|
| `installed_observation_sources()`가 빈 dict를 반환 | concrete semantic/measurement/original-record reader와 실제 설치 registry 연결 |
| calibration candidate 생성 이후 source/config/route 설치가 분리됨 | reference import, 원본 관측, 수치 candidate, exact reviewed source 생성, aggregate bundle staging 및 fresh runtime hook |
| 실제 generated acquisition/production phase factory가 없음 | owned process launch부터 avatar import/measurement, native route 등록과 concrete phase factory |
| simulation이 과거 `.149` build에 고정됨 | executable/build/ABI/signatures/source를 모두 확인하는 새 exact-build control record 소비 |
| target 생성 이전에 measurement factory가 만들어짐 | factory 생성과 actual target→OBJ 대응/UV attach를 분리하고 bind 이후 연결 |
| 후보가 완성되기 전에 최종 모든 출력의 완료까지 요구 | `generated_candidate_sealed`와 production delivery의 내부 상태/증거를 분리, 최종 요구 profile은 그대로 보존 |
| `skinned`가 capability 검사에만 있고 실행 phase가 없음 | 일반 compiler의 skinning phase, 생성 전용 finalizer의 실제 derived mesh/rig/pose 검증 경로 |
| PatternJSON import 후 이전 refs/UV/문서 generation을 재사용할 위험 | exact generated-only destructive admission, 실제 import transition 기록, readback 후 재바인딩과 measurement 재생성 |
| parent 정산 직후 child 정산 전에 crash 발생 | 기존 normal parent 결과를 read-only 인증한 후 동일 child만 CAS 정산하는 patch |
| 최종 UV 검사에서 1,000 triangle 초과를 일률 거절 | 기존 AABB index로 실제 관련 pair만 검사하고 원래 overlap/padding predicate와 작업 한도를 유지 |
| PatternJSON export가 native artifact 수집 대상에서 빠짐 | exact fresh path·실제 bool True·bounded JSON 파일을 기존 signed response의 artifact에 연결 |

이들은 pinned source의 해당 함수에서 확인한 연결 문제다. 일반적인 코드 정리나 의존성 교체를 포함하지 않는다.

## 2. 완료 조건과 상태의 의미

### 최종 완료

원래 승인된 design/spec/quality/output profile에 대해 다음 결과가 모두 있어야 최종 delivery가 verified가 된다.

1. 실제 garment sample의 필수 fit/strain/collision/seam/설계 측정값과 수렴 판정이 통과한다.
2. 봉인한 editable ZPRJ가 별도 owned process에서 실제로 열리고, 요청한 패턴·내부선·seam·소재·grain·배치·notch·fold 의미가 생성 당시 기록과 일치한다.
3. requested retopology/skinning이 실제 파생 산출물에 수행되고, 원래 output mesh quality가 해당 최종 파일에서 통과한다.
4. 요청한 모든 format 파일 및 의존 texture/material 파일이 존재하고 원본 실행과 hash로 연결된다. 요구된 consumer의 실제 import/비교가 통과한다.
5. 선택된 원본 ZPRJ, 각 output/consumer/quality manifest와 원래 native/external requests가 서로 일치한다. unresolved native/consumer outcome이 없다.

`generated_candidate_sealed`는 2번 이후를 수행하기 위한 후보 상태다. `production_ready=False`, `editable_project_verified=False`, `delivery_state='pending'`를 유지한다. 설치 완료, SDK 호출 성공, 테스트 통과, export file 존재만으로 최종 완료를 표시하지 않는다.

### 진행·실패·대기

| 상태 | 처리 |
|---|---|
| 같은 source/input의 미제출 intent | 실제 child/request 부재를 확인한 뒤 동일 intent의 최초 제출만 수행 |
| 제출된 request가 running | 기존 broker event/journal을 기다리고 같은 작업을 새로 제출하지 않음 |
| known quality failure | 원래 metric 실패와 actual candidate를 남기고 승인된 다른 후보로 진행 |
| native/consumer unknown | 원래 request/receipt/process 상태를 관측. unknown 작업을 재실행하지 않음 |
| owned disposable worker의 회수 필요 | 기존 승인에 포함된 정확한 disposition만 사용; 사용자 process를 임의 종료하지 않음 |
| source/input 부족 | launch 전에 필요한 field·실측 함수·사용처·기존 intent를 모아서 반환 |
| 실행 budget/기한 소진 | 원래 결과와 원인을 보존. quality threshold·필수 format·consumer를 낮춰 성공 처리하지 않음 |
| 모든 최종 증거 충족 | 원래 source/manifest를 인증하고 최종 verified 결과를 반환 |

작업을 무제한 재시도하는 루프는 넣지 않았다. 품질을 높이는 후보 탐색은 승인된 설계 범위·시간/native budget 안에서 실제로 다른 입력을 사용해야 한다. 같은 실패를 코드·입력·환경 변화 없이 반복하지 않는다.

## 3. 실제 적용 순서

코드 이동·patch 적용은 이 패키지의 **후속 source 통합 작업**이다. 현재 commit은 docs/proposals/patches만 추가한다. 공개 status 및 내부 schema/policy/profile 변경은 아래에 명시하며, 실제 통합 시 요청된 승인 범위와 맞춘다.

1. 기준 commit 또는 그 이후 변경이 보존된 별도 작업 tree에서 unified patches를 적용한다. `patches/`의 번호 순서로 적용하고 `proposals/output_quality_uv_index.patch`를 적용한다. 이 순서는 같은 파일의 연결부를 보존하기 위한 순서다.
2. `proposals/*.py`를 같은 이름의 `src/marvd_mcp/` module로 배치한다. **예외:** `generated_acquisition_policy.py`는 `src/marvd_mcp/workorder/`에, Blender worker script는 derived source가 hash로 지정하는 고정 script 위치에 둔다. source/native shared를 배포하는 기존 설치 목록에 실제 새 shared calibration source를 함께 포함한다.
3. 기존 installer/activation 경로로 실제 source pair와 runtime/build manifest를 확보한다. 현재 프로세스에서 registry 객체만 바꿔 source 설치를 흉내 내지 않는다.
4. `calibration_journey`의 reference import·측정·완료·검토·static staging을 수행한다. 실제 기록에서 `shared/installed_physical_calibration.py`를 생성한다.
5. `feature_program_builder`로 필요한 material/detail/fold의 실제 readback program data를 만들고, `installed_bundle_builder.stage_generated_bundle()`로 concrete `installed_generated_bundle.GENERATED_BUNDLE` module을 생성한다. 실제 runtime profile의 digest와 original evidence를 함께 동결한다.
6. fresh `create_v3_runtime()`에서 concrete finalizer sources를 먼저, `install_generated_journey()`를 다음으로 등록한다. source가 설치되지 않은 기존 runtime은 가짜 available capability를 갖지 않는다.
7. 아래 실행 여정을 시작한다. 작업 중 새로운 공급자를 Python callback으로 추가하라는 단계는 없다. 입력 data/실측 descriptor가 필요한 부분은 정확한 field와 수집 절차를 [단계별 계약](PHASES_AND_CAPABILITIES.md)에 적었다.

### 고정 실행 여정

```text
prepare_candidate_designs
freeze_preparation_anchor
freeze_generated_batch
approve_generated_batch
retire_preparation_anchor
run_generated_journey
```

`run_generated_journey`가 내부적으로 실제 acquire/generate/retire/select/verifier-acquire/finalize 및 recovery를 진행한다. chat turn을 종료하는 것을 job 완료 조건으로 삼지 않는다. 아직 running이면 durable run/action/job ID와 다음 관측 대상을 반환하고, 같은 run을 이어 읽을 수 있다.

준비용 deployment와 작업용 deployment의 output roots를 분리한다. 기존 original scope는 준비 bridge의 roots 전체를 보호하므로, 같은 roots를 쓰고 original scope를 임의 축소하는 방식으로 worker를 실행하지 않는다. 준비 anchor의 종료도 실제로 소유한 disposable process에 대한 원래 승인에 묶는다.

## 4. 코드 파일별 책임

| 모듈/패치 | 책임 |
|---|---|
| `01_normal_settled_finalizer.patch` | 정상 settled parent의 마지막 child 정산 복구 |
| `02_acquisition_native_admission.patch` | actual acquisition policy와 같은 parent budget/staged inspection 연결 |
| `03_owned_launch_intent.patch` | stable launch intent·실제 process 관측 연결 |
| `04_candidate_phases_and_simulation.patch` | 후보/최종 납품 분리, skinning phase 누락, simulation build 선택, bind 후 measurement hook |
| `05_installed_routes_and_import_lineage.patch` | fresh runtime 설치, physical registry, generated-only JSON import와 문서 lineage |
| `06_concrete_finalizer_and_derived_delivery.patch` | concrete registry, exact observation 파일 쓰기, 파생 출력 우선 분기, 최종 geometry/consumer 원본 재인증 |
| `07_pattern_json_native_artifact.patch` | 실제 fresh JSON export의 native artifact 수집. 의미/build qualification은 별도 유지 |
| `generated_preparation.py`, `generated_acquisition.py`, `generated_acquisition_policy.py` | original 보호, actual worker/asset/계약/관측/예산 수집 및 원문 회수 |
| `generated_journey.py` | 같은 profile key의 concrete route 등록, batch 동결/승인/진행/재개 |
| `calibration_journey.py`, `semantic_calibration.py` | 실제 교정과 source record 생산, 독립 units/axes/grain/arrangement/control 계산 |
| `installed_bundle_builder.py`, `production_route.py` | aggregate 설치 module 생성 및 actual environment/recipe/measurement/phase factory 등록 |
| `installed_measurement_provider.py`, `semantic_phase_handlers.py` | actual selection/UV/readback, grain/배치/strengthen release, finalizer 측정 재구성 |
| `sampled_design_input.py` | source asset으로 host-sampled design을 승인 전에 완전 변환 |
| `feature_program_builder.py`, `qualified_phase_program.py` | original experimental native operations로 만든 typed finite program의 실제 실행·readback |
| `generated_feature_import.py` | exact import admission, 실제 generation 전환, 새 pattern mapping의 readback/rebind |
| `generated_phase_factory.py`, `simulation_completion.py` | concrete 생성 phases, 실제 trajectory/수렴/quality sample, actual baseline/ZPRJ seal |
| `generated_observation_provider.py`, `generated_readback_programs.py`, `generated_finalizer_seams.py` | concrete finalizer, 원본 생성 증거와 재개방 native graph·current measurement 비교 |
| `generated_consumer_sources.py` 및 derived mesh 모듈 | 실제 소비자 실행/원문 재인증, 파생 topology/rig/최종 출력과 그 provenance |
| `generated_derived_delivery.py`, `generated_mesh_worker.py` | native OBJ 원본을 보존한 파생 source, 실제 리토폴로지/skin/glTF export, 기존 품질/consumer 검사와 completion manifest |
| `output_quality_uv_index.patch` | 최종 모델의 UV 검사가 규모만으로 일률 거절되는 원인 수정 |

finalizer·derived-output의 추가 연결 patch 목록과 적용 위치는 [FINALIZER_AND_CONSUMER.md](FINALIZER_AND_CONSUMER.md)에 있다. aggregate bundle의 전체 필드는 [PHASES_AND_CAPABILITIES.md](PHASES_AND_CAPABILITIES.md)에 있다.

## 5. 실제 host에 필요한 정보

이 환경에는 사용자의 Windows/MD와 실제 garment/rig/consumer 실행 세션이 없다. 그래서 아래 정보는 코드가 수집하는 **입력**이며 이미 관측했다고 기록하지 않았다.

| 필요한 실제 정보 | 수집·소비 경로 |
|---|---|
| 현재 executable/build/ABI/source pair와 dispatcher contract | 기존 install/activate/read + actual acquisition; exact build record 선택에 사용 |
| independent 2D/3D units/axes, UV correspondence | reference import·UI/raw·OBJ → numerical candidate → 설치 record → measurement factory |
| grain zero/sign/period 및 arrangement pivot/axes/offset | 독립 UI/raw/actual reference mesh → semantic calibration → phase setter/readback |
| material physics·face·texture slot 및 JSON-only detail schema | actual source asset·UI 전후 JSON/getter → finite program descriptor → actual execution/read tail |
| avatar·landmark·source garment·skeleton/pose assets | 승인된 원본 파일의 path/hash와 실제 import 결과 → fitting/rig/deformation 및 final consumer |
| export/consumer/Blender의 설치된 정확한 option과 기능 | actual descriptor/RNA/profile 및 실행 원문 → frozen output plan/consumer comparison |
| 실제 seam endpoint/direction을 관측할 수 있는 exact build/backend | 생성 및 재개방 전 `SeamInventoryObserver._backend()` qualification. 현재 deprecated JSON을 성공으로 가정하지 않음 |

source가 없는 advanced 기능을 전부 available로 선언하지 않는다. 특히 exact native cubic, Curved/미지원 3축 배치, OBJ에 skin payload 저장, 기존 사용자 문서의 전체 hidden state 보존은 [표현 가능성과 입력 경계](PHASES_AND_CAPABILITIES.md#6-미관측-입력과-불가능한-요구의-처리)에서 따로 명시했다. 이 조건이 있는 작업을 생성 route의 성공 증거로 덮지 않는다.

**현재 host에서 seam 관계를 관측할 수 없는 경우는 코드 통합만으로 완료되지 않는다.** 기준 [공식 API manifest](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/data/official_api_manifest.json)와 [seam observer](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/geometry/seam_inventory.py)는 current MD 2026.1의 deprecated JSON exporter와 historical qualified build를 구분한다. 실제 지원 executable/source pair 또는 현재 SDK의 실제 관계 자료가 필요하다. [상세 경계와 실행 전 처리](FINALIZER_AND_CONSUMER.md#3-현재-sdk의-관측-한계와-exact-backend-선택)를 참조한다.

## 6. 검증 결과

이 절은 최종 파일에 대해 실제 수행한 확인으로만 갱신한다. 전체 테스트·E2E·benchmark·coverage·CI trigger와 MD/Blender 실행은 이 설계 작업의 완료 조건에 추가하지 않는다.

### Patch 적용 및 L1 — 통과

- pinned source 사본에 `git apply --unsafe-paths --directory=<verification> <patch>`로 **8개 patch를 실제 적용**, 대상 production file 22개에서 reject 없이 완료했다. repository production source를 바꾸는 작업은 아니다.
- **Python 3.12.14**에서 `py_compile.compile(path, cfile=..., doraise=True)`로 새 모듈 27개, patch 적용 source 22개, UV 확인 script 1개, **합계 50개 파일의 문법 확인을 통과**했다. 마지막 두 파일이 고정된 후 그 두 파일만 확인했으며 이미 통과한 변경 없는 파일은 다시 compile하지 않았다.
- 이 확인은 import/runtime 계약·Windows ABI·MD/Blender 동작을 실행한 결과가 아니다. **L4 미실행**이며 전체 회귀·E2E·coverage·benchmark·CI를 직접 실행하지 않았다.

### UV 직접 확인 — 통과

`python check_uv_metrics.py <원본 output_quality.py> <patch 적용본> <원본 garment_uv_rest.py> <원본 garment_rest.py>`

- 실제 원본 numeric 함수·`_TriangleIndex`·예외 class의 AST body를 그대로 사용했다. MD session/권한/consumer를 흉내 내는 fixture는 사용하지 않았다.
- 공유 edge, 떨어진 chart와 겹친 chart가 있는 소형 입력에서 기존·수정본의 UV metric 4개가 동일했다.
- 32×32 연결 grid의 **2,048 triangles**에서 기존 `OUTPUT_UV_WORK_LIMIT`을 재현했다. 수정본은 `uv_density_min=1.0`, `uv_density_max=1.0`, `uv_padding_min=0.25`, `uv_overlap_pairs=0`으로 계산을 완료했다.
- 이는 해당 순수 UV 계산 수정의 확인이다. 실제 MD/Blender 파일이나 모델의 최종 품질 합격은 아니다.

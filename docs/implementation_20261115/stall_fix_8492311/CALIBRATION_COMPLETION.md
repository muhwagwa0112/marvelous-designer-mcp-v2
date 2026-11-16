# 교정 수집 종료점에서 설치 가능한 후보까지 연결하는 코드 초안

기준 소스: `84923119dcfecac1ea2515849373c88a1650d5e8`.

이 문서와 `proposals/calibration_completion.py`는 **적용 전 제안**이다. production 소스 변경, Windows/MD 호출, 실제 교정 기록 발급, registry 등록, source factory 활성화를 수행하지 않았다. 코드의 계산 결과는 `computed_calibration_candidate`이며, 실제 호스트의 물리 단위·축·UV 대응이 확인되었다는 결과가 아니다.

이번 범위는 이미 확인된 세 단절을 연결하는 것이다.

- `calibration_resume.py`는 `raw_collected`에서 종료한다.
- `calibration_producer.py::produce_calibration_candidates()`는 원문을 인증하지만 unit/coordinate/UV 수치 함수를 호출하지 않고 `computed_records=[]`를 반환한다.
- `calibration_reference.py::resume_reference_calibration()`는 garment/avatar/joint export의 인증과 pairing까지 수행하고 `reference_raw_collected`에서 종료한다.

새 코드는 완료된 원문을 기존 인증 경로로 다시 읽고, 실제 독립 관측값을 수치 함수에 넣어, 현재 consumer가 사용하는 정확한 field와 profile hash까지 계산한다. 승인되지 않은 입력 JSON을 `InstalledBuildContract`나 `ObservedSnapshot`으로 승격시키는 함수는 제공하지 않는다.

## 1. 제공 함수와 기존 코드의 연결

| 준비한 함수 | 실제 호출하는 기존 코드 | 산출물 / 경계 |
|---|---|---|
| `reference_import_operation(runtime_manifest, reference_path)` | `known_reference_fixture.reference_payloads`, `static_avatar_import.build_static_avatar_profile`, `adapters.avatar.METERS_PER_UNIT` | 실재 `ImportOBJW` operation과 DTO. 제출·승인·import를 수행하지 않음 |
| `capture_ui_readings(ui, selectors, label=...)` | 기존 `UIAutomation`의 `_process_controls`, `_safe_text`, `_safe_auto_id`, `_safe_type`, `capture` | 실제 control 문자열·위치·screenshot hash. MD native 서명으로 표현하지 않음 |
| `numeric_ui_reading(...)` | 새 순수 parser | 실제 숫자 editor 문자열의 단위 변환용 입력. 혼합 문자열·쉼표·locale 추정은 거절 |
| `read_completed_inputs(engine, ...)` | `produce_calibration_candidates`, `observe_raw_obj_calibration`, `restore_reference_targets`, `_require_export_pairing` | 완료된 pattern/세 role의 원문 인증 및 정확한 predecessor pairing. 새 SDK 호출·재제출 없음 |
| `reference_landmarks_from_ui(...)` | 새 순수 거리 계산 | 실제 avatar 직선 거리에서 비대칭 기준점 8개 복원. 거리만으로 알 수 없는 축 부호/원점은 별도 실제 관측 필요 |
| `complete_calibration_candidate(...)` | 기존 `unit_scale_candidate`, `reference_landmark_correspondence`, `coordinate_mapping_candidate`, `uv_linear_rule_candidate`, UV boundary 함수, `role_scope_candidates`, 실제 export compiler | unit/coordinate/UV 후보, `InstalledBuildContract`와 같은 field의 후보 2개, joint config 후보, `measurement_profiles`, `linear_rule` |
| `attach_installed_uv_source(session, measurement, plan, context)` | `select_build_contract`, `validate_unit_binding`, `NativeContourUVQualificationSource(...).install()` | 설치된 exact-build 기록을 읽는 factory 연결 초안. candidate JSON을 받지 않으며 candidate marker가 있으면 거절 |

`read_completed_inputs()`가 사용하는 pattern 입력은 추정 필드가 아니다. baseline의 실제 `pattern_evidence`에는 `lease_id`, `intent_id`, `request_id`, `document_scope`, `source_case_sha256`, `host_policy`, `raw_result`, `request`, `receipt`, `settlement`, `source_receipts`가 있다. `raw_result.raw_segment_lengths`와 `raw_result.raw_pattern_input`을 사용하고, 현재 case 정의에서 새 좌표를 가져와 과거 실행 결과를 대체하지 않는다.

## 2. 독립 reference를 실제로 준비하고 import하는 순서

### 2.1 기준 OBJ 준비

이미 존재하는 아래 함수를 호스트의 새 입력 디렉터리에 호출한다. 생성 파일은 설계 입력이며, MD가 mm로 해석했다는 증거가 아니다.

```python
from marvd_mcp.known_reference_fixture import write_reference_inputs

reference_dir = write_reference_inputs(new_reference_input_directory)
# 기존 destination이 있으면 거절하는 기존 함수다.
```

`axis_reference.obj`는 원점과 세 축의 비공면 landmark, 비대칭 holdout landmark를 포함하는 8점의 닫힌 표면이다. `reference_specification.json`의 설계 단위와 원본 hash도 보존한다. 이 형상은 실제 import/export에서 꼭짓점 수가 유지되는 제한된 첫 실험용이다. exporter가 landmark를 추가/중복/제거하면 현재 `reference_landmark_correspondence()`가 거절한다. 무근거 반올림/welding/decimation으로 8점처럼 만들지 않는다.

### 2.2 실재 SDK operation

baseline의 `static_avatar_import.py`는 아래 signature와 실제 manifest의 `ImportExportOption` descriptor를 확인한다.

```text
ImportOBJW(arg0: str, arg1: Marvelous::ImportExportOption) -> bool
```

준비 함수는 `build_static_avatar_profile()`이 만든 실제 DTO를 재사용한다. 핵심 설정은 `ImportObjectType=0`, `bAdd=True`, `bAutoTranslate=False`, `bMoveGarment=False`, `axisX/Y/Z=0/1/2`, invert 세 값 False다. source unit mm의 scale은 기존 handler와 같은 식 `METERS_PER_UNIT['mm'] * 1000.0`으로 요청한다. 이 요청값은 물리 교정 결과가 아니다.

```python
draft = reference_import_operation(runtime_manifest, reference_dir / "axis_reference.obj")
operation = draft["operation"]
# operation == {
#   "kind": "api", "capability_id": "api.import_api.ImportOBJW",
#   "module": "import_api", "function": "ImportOBJW", "workflow": None,
#   "args": [actual_absolute_path, actual_typed_ImportExportOption], "kwargs": {}
# }
```

실제 execution에는 기존 `Engine.authoring_submission()`을 쓸 수 있다. `engine.py::_dispatch_operation()`도 ordinary mutating API를 동일한 `{"operations": [operation]}` plan으로 이 함수에 전달한다. **새 calibration-import lease를 만드는 것이 선행 조건은 아니다.** 기존 static-avatar handler는 owned fixture가 필요한 다른 경로이므로 최초 ordinary 교정에서 빌려 호출하지 않는다.

아래는 기존 method signature에 맞춘 **향후 호출 예제**다. `fresh_scope`, `owned_pid`, `import_intent_id`, confirmation은 실제 기존 launcher/authoring 관측과 승인 경로에서 얻는다. candidate의 임의 숫자나 `available=True`가 이 값을 대신하지 않는다.

```python
from marvd_mcp.shared.native_call_budget import CONTRACT

import_plan = {
    "operations": [draft["operation"]],
    "expected_document_scope": fresh_scope,
    "native_call_budget": {
        "contract": CONTRACT,
        "limit": approved_import_job_native_limit,
        "scope": "authoring_job_native_calls",
        "prepare_discovery_included": False,
    },
}
answer = engine.authoring_submission(
    import_plan,
    capability=engine.registry.get("api.import_api.ImportOBJW"),
    intent_id=import_intent_id,
    pid=owned_pid,
    confirmation_token=actual_confirmation_token,
    timeout=120.0,
    checkpoint=False,
    as_job=True,
)
```

`approved_import_job_native_limit`는 parent admission·정산 read를 포함해 기존 accounting 경로가 실제로 debit하는 호출 수에 따라 사전 산정한 유한 예산으로 plan 승인 전에 고정하며, 실행 중 늘리지 않는다.

이 예제의 대상은 기존 launcher가 확인한 **폐기 가능한 초기 문서**다. 실행 준비 시 `calibration._fresh_host_observation(engine, launch_attempt_id)`의 실제 process와 문서 scope를 사용하고, 원본 `GetPatternCount`와 `export_api.GetAvatarCount` 관측에서 시작 수가 모두 0인 것을 확인한다. 후자는 실제 `Engine.api_invoke('export_api', 'GetAvatarCount', pid=owned_pid)` 경로가 있으며 original signed receipt의 정수 반환값으로 확인한다. 초기 문서가 아니면 다른 문서에 import하지 않는다. 입력 파일 hash를 제출 직전에도 draft와 대조한다.

`checkpoint=False`는 승인된 폐기용 초기 문서의 단일 import 계획에 한정한 값이다. 사용자 작업 문서에 이 예제를 적용하지 않는다. plan/intent를 실제 제출 전에 기존 journal에 보존하고 동일 intent의 기존 job이 있으면 그 결과를 관측한다. `submitted`나 timeout을 import 완료로 판단하지 않는다. 기존 broker의 completed/settled 원문과 `ImportOBJW`의 실제 bool True 반환을 확인한 뒤 진행한다. 확인이 불명확하면 같은 import를 재시도하지 않는다.

### 2.3 import가 먼저여야 하는 이유

권장 호출 순서는 다음과 같다.

1. 폐기 가능한 새 문서의 process/scope 확인 → 별도 intent의 reference import.
2. import 원문 settlement 확인 → avatar UI의 실제 단위·길이·축/원점 관측.
3. 변경 후 scope를 새로 읽고 `install_disposable_calibration_host(..., specimen_probe='asymmetric_2d_v1', reference_role_exports=True)` 실행.
4. 그 host policy에 속하는 비대칭 pattern case를 한 번 실행하고 settled predecessor 확보.
5. pattern의 실제 UI line length 읽기 → 기존 `resume_reference_calibration()`의 garment/avatar/joint 세 export.
6. 완성된 원문과 UI 대응 자료로 이 제안의 순수 completion 실행.

baseline pattern case의 빈 문서 조건은 `GetPatternCount()==0`이며 avatar가 없어야 한다는 조건은 없다. 반면 reference target workflow는 정확히 panel 1개/avatar 1개를 요구한다. 따라서 reference import 후 새 policy/predecessor를 취득하면 이 두 조건을 함께 만족시킬 수 있다. import 전에 발급된 scope/host policy를 import 뒤에 억지로 재사용하지 않는다.

이미 `raw_collected`에 도달한 예전 실행의 원문은 보존한다. 이후 import로 scope가 바뀌었다면 그 예전 pattern predecessor와 새 reference exports를 같은 실험으로 붙이지 않는다. 아직 시작하지 않은 reference 실험을 위 순서로 만들거나, 기존에 정확히 이 순서로 완료된 실험의 journal을 읽는다. 원래 요청의 상태가 unknown인 채 pattern/import를 재실행하지 않는다.

## 3. 독립값은 어디에서 누가 읽는가

### 3.1 2D 단위와 edge 길이

호스트에서 작업하는 설치 담당자가 실제 UI 설정의 단위를 읽는다. 공식 위치는 `Settings → User Settings → User Interface`의 Unit이며 일부 버전은 `Settings/Preferences → Preferences → User Interface`다. 단위를 바꾸면 재시작이 필요한 설정이므로 이 교정 도중 변경하지 않고 **현재 설정값**을 기록한다. 현재 `.237`의 control ID·표시 언어·숫자 정밀도는 이 환경에서 관측하지 않았다.

그다음 2D 정보 표시의 `Show Line Length / Angle`을 켜고 비대칭 panel의 외곽 edge를 원본 native index 순서대로 읽는다. 공식 기능은 line length 표시를 제공한다. 실제 UI가 numeric editor를 노출하면 다음 기존 API 경로를 사용한다.

```python
from marvd_mcp.ui import UIAutomation

ui = UIAutomation(pid=owned_pid)
catalog = ui.catalog(include_menus=False)
# catalog에서 실제 확인한 selector만 사용한다. 존재하지 않는 ID를 채우지 않는다.
capture = capture_ui_readings(ui, observed_selectors, label="calibration-lengths")
reading = numeric_ui_reading(
    capture, actual_control_name,
    unit=observed_unit, unit_source=actual_unit_capture_locator,
    uncertainty_mm=actual_reading_uncertainty_mm,
)
```

캔버스에만 글자가 있고 UIA에 값이 없으면 `ui.capture()`의 실제 이미지에 edge index를 대응시켜 설치 담당자가 값을 전사한다. 전사 행은 `value`, `unit`, `uncertainty_mm`, `source_receipts`를 갖는다. 이때 screenshot 원문·hash·해당 edge 위치·표시 단위가 모두 남아야 한다. 전사 JSON만 제출해서 설치 증거로 통과시키지 않는다.

`pattern_lengths`는 다음 구조의 실제 측정 행을 edge 0부터 마지막 edge까지 정확한 순서로 담는다. 값 예시는 넣지 않는다.

```text
segment_index: 원본 raw segment index
value: 실제 표시값
unit: mm / cm / in 중 실제 설정을 정규화한 단위
uncertainty_mm: 표시 자릿수 및 점/선 선택 불확실성을 포함한 값
source_receipts: 실제 UI capture와 표시 단위 관측의 locator 목록
```

두 edge로 단위 scale을 맞추고 나머지는 holdout으로 검사한다. `requested_points_native`로 계산한 길이를 independent 값에 넣는 것은 금지한다. `unit_scale_candidate()`의 적합 scale과 별도로, 현재 구현이 실제 사용하는 **정확히 1 native unit = 1 mm** 가설을 모든 관측 edge에 다시 적용한다. 다른 scale이 관측되면 `CURRENT_NATIVE_MM_IMPLEMENTATION_UNSUPPORTED`로 끝낸다. 적합값을 1로 반올림하지 않는다.

### 3.2 실제 reference 길이·3D frame

공식 `Avatar → Measurement`의 **Linear Measure**는 두 점 사이 직선 길이를 표시한다. surface measure의 표면 경로 길이를 직선 거리로 대체하지 않는다. 실제 imported reference의 labelled vertex 0/1/2/3을 origin 및 세 축 endpoint로 구분하고, 4..7은 비대칭 holdout으로 둔다.

준비한 `reference_landmarks_from_ui()`에 필요한 관측은 22개의 제한된 거리다.

- frame 0/1/2/3의 모든 쌍: 6개.
- holdout 4..7 각각에서 frame의 0/1/2/3까지: 16개.

처음 6개로 세 축 길이와 직교성을 검증한다. 각 holdout은 네 frame landmark까지 실제 측정한 거리로 복원한다. 예를 들어 x 성분은 `(d01² + d0k² − d1k²) / (2 d01)`이며 y/z도 대응 축 거리로 계산한다. 모든 입력 거리의 재구성 오차를 확인한다. source OBJ의 좌표를 host 측정치로 복사하지 않는다.

거리만으로 원점의 절대 위치와 축의 방향/반사를 알 수 없다. `canonical_from_reference_axes`와 `origin_mm`에는 다음 자료가 필요하다.

- 실제 import 원문과 DTO: auto translate/garment move 비활성, 실제 axis/invert/scale 요청, 원본 OBJ hash, 성공 settlement.
- MD UI에서 보이는 orientation/axis 표시 및 labelled landmark의 실제 방향을 함께 담은 capture.
- 실제 import가 입력 원점을 유지했는지 확인할 수 있는 UI 원점/위치 자료. 확인 가능한 실제 control이 있으면 같은 `capture_ui_readings()` 경로로 보존하고, 이미지 관측이면 원문을 설치 담당자가 검토한다.

`origin_mm=0`이나 identity axes를 관측 없이 기본값으로 채우는 코드는 없다. 호스트 UI가 필요한 위치값 또는 충분한 정밀도의 vertex 선택을 제공하지 않으면 이 실험은 아직 설치 가능한 frame 증거가 아니다. 현재 API/manifest에서 확인하지 않은 위치 getter·snap 옵션은 제안하지 않는다. 이 경우 이미 얻은 unit 후보는 유지하되 coordinate/UV build qualification을 발급하지 않는다.

입력 형식은 실제 직선 측정 행의 `landmarks=[i,j]`에 `value/unit/uncertainty_mm/source_receipts`를 붙인 형태다. `frame_sources`에는 방향·원점·import 원문의 locator를 넣는다. `canonical_from_reference_axes`는 실제 관측된 signed axis permutation만 허용한다.

```python
reference = reference_landmarks_from_ui(
    actual_distance_rows,
    canonical_from_reference_axes=actual_axis_mapping,
    origin_mm=actual_origin_mm,
    frame_sources=actual_import_axis_origin_sources,
    tolerance_mm=actual_measured_tolerance_mm,
)
```

실제 UI의 자릿수·선택 오차가 `tolerance_mm <= 0.1` 요구를 충족하지 못하면 허용오차를 임의로 높여 설치하지 않는다. 제안 코드의 `uncertainty_mm <= tolerance_mm/2`는 후보 계산의 최소 입력 확인이며, 물리 오차 모델이나 독립 관측의 진실성을 증명하는 규칙이 아니다.

### 3.3 같은 joint OBJ의 UV label

이번 후보는 생산 measurement와 같은 `joint` config에만 묶는다. garment-only export를 joint와 별개로 교정하고 두 profile이 같다고 가정하지 않는다.

먼저 기존 `role_scope_candidates()`로 garment/avatar/joint의 실제 삼각형 좌표를 대조한다. raw OBJ label 이름 자체로 role을 결정하지 않는다. 추가 순수 검사는 garment-only와 joint의 해당 garment에 대해 **v/vt face-corner 결합과 winding**까지 같은지 비교한다. cyclic한 face 시작점 변화는 허용하지만 방향 반전, UV seam 변화, UV 숫자 변화는 거절한다. 이 검사는 같은 joint 파일에서 어떤 garment UV를 읽는지 계산하기 위한 제한된 reference 실험이지 native live/atomic 증거가 아니다.

호스트 설치 담당자는 실제 2D panel과 UV Editor를 함께 보고, 서로 다른 native corner 최소 4개를 같은 joint 파일의 실제 `vt_index`에 대응시킨다. 첫 3개는 비공선 fit, 나머지는 holdout이다. native point와 UV는 원본 raw에서 수치로 읽되, **그 두 점이 같은 corner라는 label은 실제 UI 관측**에서 얻는다. 후보 geometry fitter가 만든 대응을 다시 independent label로 사용하지 않는다.

UV Editor의 가로/세로 축이 U/V라는 공식 기능과 실제 UI의 방향·tile 표시를 사용한다. UI에 정확한 vt 번호가 나타난다는 가정은 하지 않는다. 원본 artifact의 indexed boundary/UV inventory와 실제 UV 화면의 비대칭 corner 위치를 대조하고, 화면으로 구분이 안 되는 점은 앵커로 쓰지 않는다. 새 UV 이동·자동 배치·fit 명령을 실행하지 않는다.

```text
uv_labels.artifact_sha256: 세 role 중 joint의 실제 OBJ hash
uv_labels.rows[n].native_index: 실제 native contour point index
uv_labels.rows[n].vt_index: 그 joint OBJ의 원본 texture coordinate index
uv_labels.rows[n].source_receipts: 해당 대응을 보여 주는 실제 UI capture locator
```

`_uv_candidate()`는 dense boundary의 모든 합법적인 후보를 계산하고 실제 label 전체에 맞는 후보가 정확히 하나일 때만 선택한다. 코드의 `[0]` 접근은 유일성 확인 뒤에만 있다. 지원되지 않는 topology/경계 seam은 기존 boundary 함수가 그대로 거절한다. 선택 후 실제 기존 `uv_linear_rule_candidate()`에 affine matrix와 labelled pair를 넣어 두 displacement와 holdout residual을 얻는다.

## 4. 실제 수치 producer 호출

이 단계는 호스트가 이미 완료한 journal/파일을 읽는 부분과 순수 계산으로 구성된다. reference runner를 다시 호출해 아직 없는 export를 제출하는 동작은 없다.

```python
completed = read_completed_inputs(
    engine,
    pattern_lease_id=actual_pattern_lease_id,
    pattern_intent_id=actual_pattern_intent_id,
    reference_run_path=existing_reference_run_path,
    reference_spec=original_frozen_reference_spec,
)
independent = {
    "pattern_lengths": actual_edge_readings,
    "reference": reference,
    "reference_import_sources": actual_import_source_locators,
    "uv_labels": actual_joint_uv_labels,
}
candidate = complete_calibration_candidate(
    completed,
    independent,
    runtime_manifest=actual_runtime_manifest,
    measurement_config_templates={"joint": actual_installer_joint_template},
    tolerance_mm=actual_measured_tolerance_mm,
)
```

`runtime_manifest`는 실제 원본 runtime 관측이다. 후보 함수는 manifest와 native receipt의 source hash를 보존하지만 manifest JSON의 출처 자체를 인증하는 새 권한 체계는 만들지 않는다. 설치 단계는 기존 runtime/bootstrap/receipt 경로로 이 원문과 exe/build/ABI 일치를 확인해야 한다.

`read_completed_inputs()`는 다음 순서로 실제 소스를 결합한다.

1. 기존 `produce_calibration_candidates()`로 signed pattern request/receipt/settlement를 인증한다.
2. run journal은 locator로만 사용한다. frozen spec hash와 deterministic role intent를 대조한다.
3. 기존 `restore_reference_targets()`로 original target request/receipt를 인증한다.
4. 각 role의 실제 broker job이 completed이고 calibration lease가 settled인지 확인한다.
5. 기존 `_require_export_pairing()`으로 predecessor request/intent/plan/result, host policy, target source, exact output path와 option을 대조한다.
6. 기존 `observe_raw_obj_calibration()`이 `OrdinaryArtifactAuthority.authenticate()`와 `collect_ordinary_obj_raw()`로 서명 원문과 현재 파일 bytes를 인증한다.

이 함수의 `raw_by_role`은 actor JSON을 신뢰해서 만드는 구조가 아니다. 다만 그 출력이 숫자와 mapping으로 직렬화되었다고 해서 signed authority 객체가 되는 것도 아니다. 추후 설치 시 원본 locator로 같은 인증 경로를 다시 밟는다.

### 4.1 실제 consumer에 맞는 좌표 후보

기존 수치 함수는 일반 affine scale/basis/translation을 찾는다. 현재 `canonical_vertices()`는 mm/cm/m, 직교축 및 offset 없는 변환을 소비한다. 그래서 다음 두 결과를 별도로 남긴다.

- `coordinate_candidate`: 기존 함수의 실제 scale/basis/translation/residual 전체.
- `supported_coordinate_candidate`: 실제 모든 점에 정확한 `mm/cm/m × signed axis permutation × offset 0` 가설을 재대입해서 유일하게 통과한 결과.

후자는 144개로 제한된 가설 검사다. 일반 affine 결과를 반올림하거나 translation을 버려 통과시키지 않는다. 기존 consumer로 표현할 수 없는 관측이면 `CURRENT_COORDINATE_CONSUMER_UNSUPPORTED_OR_AMBIGUOUS`가 된다. 이것이 실제 관측이라면 그때 별도 offset/scale 지원 변경을 검토해야 하며 이번 제안에서 조용히 schema를 바꾸지 않는다.

### 4.2 `measurement_profiles`와 `linear_rule`

`_measurement_configs()`는 실제 joint 원문 operation의 typed option을 읽는다. `profile.options`, `coordinates.scale/native_axes/invert`를 이 원문과 맞추고, 위에서 계산한 supported unit 및 candidate coordinate evidence ID를 채운다. 기존 `profile_from_mapping()`과 `compile_export_options()`를 실제로 호출해 결과가 원문 DTO와 정확히 같은지 비교한다.

이 config는 **후보**다. template의 `approval_id`를 복사했다고 수정된 config가 승인되는 것이 아니다. 실제 설치 review에서 새 config를 승인해야 한다. 현재 설치 output root·binding option schema·실제 unavailable-field 관측도 template에 있어야 하며 새 값이나 optional default를 발명하지 않는다.

최종 후보에는 정확히 다음 구조가 채워진다.

```text
measurement_profiles = {"joint": digest(exact_candidate_joint_config)}

uv_native_mapping.calibration_json:
  orientation
  tolerance_mm
  validation_receipts
  transform_validation_receipts
  linear_rule:
    measurement_profiles
    validation_receipts
    tolerance_mm
    uv_displacements
    native_displacements_mm
  candidate_only: true
```

이는 현재 `NativeContourUVQualificationSource._calibration()` 및 `_linear_rule()`이 실제 읽는 field명이다. 별도의 미구현 anchor callback을 production consumer에 요구하지 않는다. 현재 frame을 actual anchor로 교정하고, 설치 후에는 이 consumer가 이미 지원하는 `linear_rule`을 사용한다.

## 5. build record 후보에서 실제 설치까지

### 5.1 정확한 record field

`record_fields_candidates`의 각 항목은 다음 실제 constructor field를 가진다. 코드에서는 `InstalledBuildContract`를 생성하지 않는다.

| Field | 값의 실제 원천 |
|---|---|
| `feature` | 기존 feature `pattern_2d_linear`, `uv_native_mapping` |
| `executable_sha256` | 인증된 pattern `document_scope.instance.executable_identity` |
| `md_build`, `python_abi` | 실제 runtime manifest |
| `dispatcher_version`, `source_version` | 현재 `builds.source_contract()` |
| `signatures` | `runtime_signatures()`로 읽은 정확한 `PATTERN_SIGNATURES`의 module/name/overload set을 `signature_rows()`로 정규화 |
| `calibration_json` | 실제 수치 결과와 source locator를 포함한 canonical JSON |
| `evidence_id` | 후보 입력과 profile hash에 결합된 `candidate:` ID |
| `legacy` | False |

실행 파일 hash나 `.237` build 숫자, unit 검증 결과를 하드코딩하지 않는다. 현재 feature consumer가 쓰지 않는 새 coordinate feature를 발명하지 않는다. coordinate는 별도의 `coordinate_source_candidate`로 제공하고 현재 measurement qualification source의 실제 입력으로 설치한다.

### 5.2 설치 담당자가 실제로 수행할 일

이 단계는 아직 호스트 자료가 없어 수행하지 않았다. 작업은 다음과 같이 구체화한다.

1. 보존된 native locator로 원문 request/receipt/settlement와 artifact를 기존 인증 경로에서 다시 읽는다. pattern은 `observe_pattern_calibration()`, OBJ는 `OrdinaryArtifactAuthority`, import는 원본 broker `authenticated_settlement()` 경로를 사용한다. 직접 export만 받는 `OrdinaryArtifactAuthority`를 import/화면 관측 권한으로 쓰지 않는다.
2. 실제 UI capture와 원본 input hash, import option, measured frame, edge/UV label을 검토하여 source 독립성을 확인한다. numeric JSON의 bool이나 manifest의 함수 존재가 이 검토를 대신하지 않는다.
3. 승인된 실제 evidence ID를 정하고 coordinate source/config를 final 상태로 만든다. ID·binding·output root·option이 바뀌면 config hash를 다시 계산하고 `linear_rule.measurement_profiles`도 그 **최종 config**의 hash로 채운다. 후보에서 계산한 profile hash를 다른 설치 config에 붙이지 않는다.
4. 독립 관측이 승인된 feature에 대해서만 `candidate_only`와 candidate ID를 제거한 최종 field로 기존 `shared/build_qualification.py::installed_build_contracts()` static tuple에 `InstalledBuildContract`를 추가한다. 후보 JSON을 runtime에서 deserialize하는 loader를 신설하지 않는다.
5. 승인한 coordinate source는 실제 설치된 measurement qualification source의 설정으로 포함한다. `physical_units_verified`/`axis_basis_verified`는 이 단계의 실제 호스트 관측을 근거로만 채울 수 있다. 제안 함수는 두 값을 False로 반환한다.
6. 기존 server/native bundle 및 source-pair 검사를 적용하고 해당 exact build/source 조합을 배포한다. 별도 generated registry 모듈로 분리한다면 `build_qualification.py`만 일치시키는 것으로 끝내지 말고 그 모듈과 관측 producer도 기존 bundle/hash pairing 대상에 포함한다.

source version 또는 dispatcher version을 바꾸면 exact record 선택 결과가 달라진다. 예전 기록에 새 source version 문자열만 복사하지 않는다. 새 record 발급과 기존 record 재검토 범위는 실제 변경된 관측/해석 코드에 한정한다.

### 5.3 factory의 실제 연결 지점

현재 exact-build record만 추가해도 production route가 자동 생성되지는 않는다. 설치된 route가 `GarmentMeasurementObserver(session, joint_config=..., qualification_observer=...)`를 구성한 뒤, 같은 session/plan/context에서 제안 함수 `attach_installed_uv_source(...)`를 호출하도록 연결한다.

```python
# 실제 설치 route 내부. measurement의 coordinate/selection source는 별도로 필요하다.
uv_rest = attach_installed_uv_source(session, measurement, plan, context)
```

이 helper는 current `measurement.current_scope(context)`와 `session._runtime_snapshot`을 사용한다. `pattern_2d_linear` 및 `uv_native_mapping`을 `source=builds.source_contract()`와 exact signature로 선택하고, 실제 `unit_binding`을 구성해 `validate_unit_binding()`을 통과시킨다. 그다음 기존 source가 요구하는 `native_uv_build_calibration_v1` snapshot을 같은 session으로 만들고 `.install()`한다. `candidate_only=True` 또는 `candidate:` evidence ID가 있는 설치 기록은 이 helper가 거절한다.

실제 route의 등록 위치는 기존 `bridge.observation_adapters['native_garment_routes_v1']`이며 `NativeGarmentAuthoringFactory._routes()`가 읽는 위치다. baseline은 기본 registry가 비어 있고 runtime 생성자가 이 route를 제공하지 않으므로, 설치 package의 실제 builder를 이 위치에 넣는 caller 변경이 필요하다. 단순 key 존재나 빈 lambda를 supported route로 등록하지 않는다. 이 제안은 기존 context를 받는 UV source 연결을 준비한 것이며, 없는 live coordinate/selection/seam observer를 만들어 냈다고 주장하지 않는다.

## 6. 이번 코드가 해결하는 범위와 남은 실제 관측

바로 검토·적용 준비 가능한 부분은 독립값 parser, 22개 실제 거리의 수치 복원, 완료 원문 reauthentication 연결, 기존 네 수치 함수의 실제 호출, joint face-corner UV 일치 검사, 유일 후보 선택, 현재 지원 좌표 가설 검사, 정확한 record/config/profile/linear-rule 산출이다. 문법이나 합성 직접 사례가 통과하더라도 host qualification으로 표시하지 않는다.

호스트에서 아직 확인하지 않은 것은 `.237`의 실제 import 동작, UI control/정밀도/원점·축 관측, 실제 SDK raw/OBJ, independent UV corner label, 승인된 exact-build 기록과 production route 설치다. 이 항목의 값을 채워 넣는 가짜 fixture나 `qualified=True`는 없다.

또한 이번 reference 세 export는 서로 다른 ordinary export다. 한 joint 파일의 garment/avatar를 비교하는 artifact geometry 계산을 준비하지만 native simulation epoch의 atomic capture 또는 live repair authority를 증명하지 않는다. seam relation, grainline angle convention, 최종 ZPRJ reopen/readback은 이 unit/coordinate/UV 기록에서 파생되지 않는다. 이 후보가 설치되더라도 그 별도 source를 요구하는 final modeling 단계의 완료를 보장하지 않는다.

제안 모듈의 Python 3.11 문법/compile 확인은 통과했다. 정확한 실행 환경과 패키지 확인 결과는 [README](README.md)에 기록한다. 기능 테스트·MD 실행·실제 설치는 수행하지 않았다.

## 소스

코드 설명은 모두 위 고정 commit의 다음 실제 파일에 근거한다.

- [calibration_producer.py](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/calibration_producer.py)
- [calibration_reference.py](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/calibration_reference.py)
- [calibration_numeric_candidates.py](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/calibration_numeric_candidates.py)
- [static_avatar_import.py](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/static_avatar_import.py)
- [engine.py](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/engine.py)
- [ui.py](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/ui.py)
- [host_uv_qualification.py](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/host_uv_qualification.py)
- [garment_observation.py](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/garment_observation.py)
- [shared/build_qualification.py](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/shared/build_qualification.py)

독립 UI 관측의 기능 근거는 MD 공식 문서다. 공식 기능 존재와 실제 `.237` UI control 관측은 구분한다.

- [User Interface — Unit 설정과 재시작](https://www.marvelousdesigner.com/en-gb/manuals/articles/47358169509273)
- [2D Window Display Icons — Line Length / Angle](https://www.marvelousdesigner.com/en-ie/manuals/articles/47358205499033)
- [Avatar Measure — Linear Measure 및 Height Measure](https://www.marvelousdesigner.com/en-gb/manuals/articles/47358154578585)
- [UV Editor — U/V 축 및 tile 정의](https://www.marvelousdesigner.com/en-ca/manuals/articles/47358198817689)

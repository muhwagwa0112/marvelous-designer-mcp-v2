# 품질 교정 producer와 UV 대응 준비 코드

기준: `3606e179cafb8f6fc0e52b031b7112ec878a76f8`.

**적용 전 제안 파일이다. `src/` 변경, MD 실행, 교정 record 설치를 수행하지 않았다.** 아래 순수 계산의 통과는 실제 host 교정이나 최종 의상 합격을 뜻하지 않는다. 현재 `authoring_context`를 모르는 dispatcher 문제를 먼저 해결해야 실제 수집 경로가 시작된다.

## 1. 준비 파일과 기존 함수의 구분

| 준비 파일 | 구체 기능 | 연결할 기존 위치 |
|---|---|---|
| `proposals/quality/uv_boundary_alignment.py` | dense 외곽 축약, 원본점의 양방향 polyline 검증, 후보 열거, 실제 anchor/linear rule에 의한 유일 후보 선택 | `host_uv_qualification.py`의 `ordered_uv_boundary`, `affine_from_three`, `transform2`, `unique_boundary_transform`, `current_uv_geometry_candidate` |
| `proposals/quality/calibration_numeric_candidates.py` | 독립 길이에 대한 단위 후보, 비대칭 기준점 대응, 3D affine/scale/basis 후보, 독립 UV anchor의 rule 후보 계산 | 신규 내부 calibration producer의 계산 부분 |
| `proposals/quality/known_reference_fixture.py` | 외부 자료 요청 없이 재현 가능한 비대칭 3D 기준 OBJ와 기준 명세를 생성하는 함수; 별도 native 비대칭 패널의 고정 점 목록 | 전용 host의 제한된 교정 case 입력 준비 |

기존 SDK 함수는 `CreatePatternWithPoints`, `GetPatternCount`, `GetPatternInputInformation`, `GetLineLength`, `GetPatternPieceName`, `GetPatternPieceGrainDirection`, `ExportOBJW`만 언급한다. 이 중 실제 호출 여부·signature는 현재 dispatcher와 runtime manifest로 확인해야 한다. 새 import/getter SDK 이름을 추측하지 않는다.

## 2. Dense 경계와 대칭 패널의 실제 변경 코드

### 호출 호환성

기존 세 positional argument는 유지한다.

```python
unique_boundary_transform(uv_boundary, native_mm_boundary, tolerance_mm)
# 기존과 같은 반환: (matrix, maximum_boundary_residual_mm)

current_uv_geometry_candidate(mesh, native_mm_boundary, tolerance_mm,
                              source_paths_sha256=source_paths_sha256)
```

새 내부 선택 입력은 keyword로만 추가한다.

```python
current_uv_geometry_candidate(
    mesh, native_points_mm, tolerance_mm,
    source_paths_sha256=digest(paths),
    anchors=current_source_anchors,       # 새 source가 실제로 관측한 대응
    linear_rule=installed_profile_rule,   # 독립 교정의 적용 범위를 확인한 값
)
```

`current_source_anchors`와 `installed_profile_rule`는 public tool 인자가 아니다. 현재 `NativeContourUVQualificationSource._calibration()`이 설치 record와 profile 적용 범위를 확인한 결과 및 새 current-source 관측으로 조립해야 한다. source가 없는 경우 빈 anchor/None을 유지한다. 계산 모듈이 이 값의 서명을 대신 검증하지 않는다.

### Dense 외곽을 처리하는 방법

`ordered_uv_boundary`는 현재 mesh의 `face_corners`에서 `vt` index adjacency를 만든다. 같은 UV 좌표라도 서로 다른 `vt`를 합치지 않는다. edge incidence가 2를 넘거나 외곽 vertex degree가 2가 아니면 거절한다. 여러 loop, holes, 분리된 UV islands를 임의로 하나의 외곽으로 바꾸지 않는다.

`simplify_cyclic_boundary`는 원본 위치 인덱스를 유지한 채 연속 polyline 구간만 축약한다. convex hull·좌표 반올림·welding은 사용하지 않는다. 각 축약 edge는 원본 구간을 `_arc`로 복원할 수 있다. 직선 위를 역행하는 구간은 축약하지 않는다. 축약 전후의 순환 방향도 확인한다.

UV의 기본 축약 오차는 UV/native bounding diagonal 비율로 만든 **후보 생성용 수치**다. 이것은 물리 scale 교정이 아니다. native contour의 축약은 산술 roundoff 범위에 한정한다. UV 축약 오차가 부적절하면 후보 수 또는 원본 대응 검사에서 거절되며, 최종 `tolerance_mm`를 늘려 통과시키지 않는다.

affine을 구한 뒤에는 다음 검사를 축약 전 데이터에 수행한다.

1. 모든 원본 UV 경계점을 mm로 변환해 대응 native polyline과의 거리를 검사한다.
2. 대응 native polyline을 따라 투영 위치가 순서대로 진행하는지 확인한다.
3. 반대로 모든 native 경계점도 변환된 원본 UV polyline에 대응시키고 순서를 확인한다.
4. 선택한 후보에 기존 `map_uv_panel`을 적용해 전체 face 면적·overlap·concave contour coverage를 검사한다.

따라서 작은 축약 polyline만 맞고 원본에 돌출부가 있는 경우는 합격할 수 없다. 오목한 native corner는 원본 contour 및 원본점/전체 triangle 검사에 남는다. 원본 데이터의 허용오차 이하 차이까지 무손실이라고 주장하지 않는다.

### 대칭 후보 선택

`enumerate_boundary_transforms`는 cyclic shift와 양방향 후보를 모두 반환한다. `select_boundary_transform`은 실제 관측한 다음 값으로 후보를 거른다.

- `UVAnchor(source_vt_index, native_xy_mm)`: 현재 artifact의 실제 UV index와 native 점의 독립 대응.
- `CalibratedLinearRule(uv_displacements, native_displacements_mm, tolerance_mm)`: 독립 교정에서 얻은 두 비공선 UV 변위와 native mm 변위. translation은 포함하지 않으므로 필요하면 현재 anchor를 함께 쓴다.

최종 후보가 정확히 하나일 때만 반환한다. 첫 후보, 오차가 가장 작은 후보, 이전 실행의 vertex 번호를 임의로 고르는 fallback은 없다. rectangle은 anchor/rule 없이 여러 후보가 남으면 기존처럼 거절한다. orientation 하나만으로 180도 회전을 구분할 수 없다. grainline scalar도 native 점과 UV 점의 대응이 아니므로 anchor로 대신하지 않는다.

현재 shape 기반 최초 UV 교정은 최소 4개의 기하 corner를 유지한다. triangle의 독립 anchor route, holes, curved native outline, 여러 UV chart는 이번 변경에 포함하지 않는다. 이 제한은 성공으로 바꾸지 않는다.

### 계산 상한

기존 범위와 맞춰 face 250,000개, UV 외곽 4,096개, native point 256개, current anchor 64개로 제한한다. point/polyline 계산은 공유 counter로 최대 8,000,000회이며 초과 시 구체 reason을 반환한다. 후보는 최대 `2 × native corner 수`다. 전체 mesh를 각 후보마다 다시 검사하지 않고 유일 후보를 정한 뒤 기존 coverage 계산을 한 번 호출한다. benchmark·전체 suite·추가 gate를 신설하지 않는다.

## 3. 지금 존재하는 raw 진입점

ordinary protocol 2에서는 다음 기존 경로를 사용한다.

```text
observe_ordinary_export_options
  -> acquire_export_calibration_lease
  -> submit_raw_obj_calibration
  -> observe_raw_obj_calibration
  -> collect_ordinary_obj_raw
```

마지막 함수는 이미 반환된 `ExportOBJW`를 `OrdinaryArtifactAuthority.authenticate`로 인증하고 실제 OBJ를 파싱한다. 첫 교정 때문에 production measurement의 `_preflight`나 `.237` unit record를 먼저 요구하지 않는다. protocol 2를 NativeSession/v3 receipt처럼 취급하지 않는다.

rectangle workflow의 실제 성공 결과는 다음 key를 사용한다.

```python
{
    "pattern_index": ..., "requested_points_native": ...,
    "raw_pattern_input": ...,              # 실제 GetPatternInputInformation 문자열
    "raw_segment_lengths": ...,            # 실제 GetLineLength 결과 4개
    "raw_pattern_input_sha256": ...,
    "calls": ...,                          # function/args/returned 또는 raised/debit
    "signatures": ..., "source_case_sha256": ..., "lease_id": ...,
    "physical_unit_qualified": False,
    "coordinate_unit": "native_unqualified",
    "success_scope": "disposable_rectangle_raw_readback",
}
```

getter raw의 인증은 direct-export 전용 `OrdinaryArtifactAuthority.authenticate`에 맡기지 않는다. 현재 `calibration.acquire_export_calibration_lease`가 사용하는 원본 broker journal의 `authenticated_settlement(envelope, receipt, context, secret=..., plan=...)`와 `require_settled_calibration_predecessor` 경로를 재사용한다. 원본 request/response, lease, source case, scope, final plan, 실제 settlement의 일치를 유지한다. 입력 JSON을 계산 함수에 넣었다는 이유로 이 인증을 대신하지 않는다.

## 4. 독립 reference를 실제로 생산하는 제한된 방법

### 4.1 자료 준비를 사용자 파일 대기로 남기지 않기

`known_reference_fixture.reference_payloads()`는 다음 두 입력의 bytes를 결정적으로 생성한다. 이번 작성에서는 생성 함수를 실행하지 않았다.

- `axis_reference.obj`: 8개 기준점과 닫힌 삼각형 표면. 마지막 corner를 비대칭으로 만들어 거리 signature가 기준점 대응에 도움이 되게 했다.
- `reference_specification.json`: 설계 좌표의 단위 mm, 네 fit point와 네 holdout point, OBJ hash, 비대칭 native 패널의 고정 좌표, 별도 host 관측이 필요한 항목.

OBJ 자체에는 물리 단위 필드가 없다. 명세의 mm는 **설계 의도**이며, 실제 MD가 그 단위를 적용했다는 증거가 아니다. 생성기는 `physical_calibration_verified=False`를 유지한다. native vertex index가 입력 OBJ index와 같다고 가정하지 않는다.

### 4.2 실제 host의 독립 읽기와 결합

처음 unit 교정은 기존 rectangle의 실제 native 길이와 MD 화면의 실제 길이/표시 단위를 대조한다. 화면의 unit label과 측정값은 raw getter 숫자를 복사하지 않고 실제 UI 관측으로 얻는다. 현재 SDK에서 확인하지 않은 unit getter를 만들어 넣지 않는다. UI 관측은 대상 PID·process start·document scope·시점·화면 원문 hash와 함께 보존하되, 화면 hash를 native 서명이라고 부르지 않는다.

이 최초 읽기를 자동화할 경우 실제 `.237` UI에서 관측된 control/화면의 수치 위치를 사용하는 제한된 source를 설치한다. UI 값을 얻지 못하면 rectangle raw와 후보 계산은 보존하고 unit record 설치만 중단한다. 사용자가 임의로 적은 `unit=mm`를 대신 받는 경로는 없다.

3D 기준 OBJ는 전용 host에서 이미 확인된 import route로 연다. import의 실제 unit/scale/axis 선택을 기록하고, 화면 또는 별도의 관측된 수치 읽기로 기준 길이·방향을 확인한다. 이 문서는 미확인 SDK import 함수를 호출하는 코드를 추가하지 않는다. 해당 import 진입이 아직 확인되지 않았다면 그 한 번의 host 연동이 구현 작업이며, reference 파일 자체를 외부에서 구해 올 필요는 없다.

`reference_landmark_correspondence`는 동일한 작은 기준점 집합에서 모든 pair distance의 정규화 signature를 비교해 유일한 대응만 반환한다. 동일한 좌표의 중복 제거·추가 tessellation의 decimation·native ID 추정은 하지 않는다. 다른 vertex 구성이 나오면 별도 실제 landmark 추출이 필요하다고 반환한다. 대응의 수치 성공도 import 단위/방향 관측을 대체하지 않는다.

### 4.3 비대칭 native 패널 case

기존 `shared.calibration_cases.rectangle2d_v1`의 확인된 작성 함수는 다음이다.

```python
index = invoke("CreatePatternWithPoints", list(POINTS))
```

새로운 설치 전용 case는 별도 probe ID와 source hash로, 준비 파일의 고정 `ASYMMETRIC_PATTERN_POINTS_NATIVE` 다섯 점을 이 함수에 전달하는 방식으로 만든다. rectangle case나 이미 승인된 lease의 점 목록을 바꾸지 않는다.

기존 before count → create → after count → raw contour → 각 segment length → contour 재확인 → final count 순서를 유지하면 5변 case의 최소 호출은 11회다. `MIN_RAW_CALLS`와 mutation 뒤 mandatory tail 예약은 이 실제 횟수로 계산한다. 좌표는 계속 `native_unqualified`이며 이를 작성했다는 이유로 mm를 주장하지 않는다.

비대칭 shape는 UV 후보의 기하 모호성을 줄인다. 그러나 독립적인 native/UV anchor 또는 export 좌표 규칙을 얻는 일을 대신하지는 않는다. 최초의 독립 rule을 설치할 때는 실제로 관측된 비공선 대응 세 점과 fit에 사용하지 않은 점/변을 보존한다.

### 4.4 joint 역할 교정 case

기존 rectangle 후속 `_raw_obj_plan`은 garment-only 1회 export다. 이 정책을 일반적으로 해제하지 않는다. 별도 reference 장면에서 범위가 고정된 다음 세 export를 허용하는 새 교정 case를 만든다.

1. garment-only
2. avatar-only
3. 같은 정지 기준 장면의 joint garment+avatar

각 operation, 옵션, output path, native 예산, request를 승인 plan에 고정한다. 이미 사용된 rectangle export lease를 재사용하지 않는다. `role_scope_candidates`로 실제 face geometry를 대조하고, 현재 native catalog의 target/name/index/ref와 exporter의 actual scope를 연결한다. 세 export가 동시에 취득되었다고 주장하지 않는다. 실제 측정에서는 joint 한 파일의 하나의 acquisition만 사용한다.

같은 장면에서 reference asset을 native avatar로 넣는 방법은 확인된 기존 route만 사용한다. 파일의 object 이름만으로 native avatar 역할을 선언하지 않는다. 직접 확인할 수 없는 역할은 미관측으로 남긴다.

## 5. 수치 계산에서 build record까지의 실제 입출력

### 계산 엔진

```python
unit = unit_scale_candidate(
    authenticated_rectangle_result["raw_segment_lengths"],
    independently_observed_lengths_mm,
    fit_indices=(0, 1), holdout_indices=(2, 3),
    tolerance_mm=measured_tolerance_mm,
)

matches = reference_landmark_correspondence(
    actual_exported_reference_landmarks, reference_points_mm,
    tolerance_mm=measured_tolerance_mm,
)
coordinates = coordinate_mapping_candidate(
    matches["export_points_in_reference_order"], reference_points_mm,
    fit_indices=(0, 1, 2, 3), holdout_indices=(4, 5, 6, 7),
    tolerance_mm=measured_tolerance_mm,
    orthogonality_tolerance=measured_orthogonality_tolerance,
)

uv_rule = uv_linear_rule_candidate(
    selected_matrix, independently_observed_uv_native_pairs,
    fit_indices=(0, 1, 2), holdout_indices=(3,),
    tolerance_mm=measured_tolerance_mm,
)
```

세 함수는 원본 서명이나 reference의 독립성을 확인하지 않는다. 결과는 모두 numeric candidate이며 `registry_write_performed=False`다. 모듈에는 caller JSON을 `InstalledBuildContract`로 바꾸는 함수가 없다.

현재 소비자의 표현 범위도 지켜야 한다.

- `validate_unit_binding`은 native mm, `meters_per_native_unit=0.001`만 처리한다. 측정 결과가 다른 배율이면 숫자를 0.001로 바꾸지 않고 실제 단위 변환 구현을 별도 준비한다.
- `canonical_vertices`는 `mm/cm/m`와 정규직교 3×3 basis만 처리하며 translation이 없다. 계산된 arbitrary scale·shear·translation을 이 형식에 억지로 넣지 않는다. 측정 오차가 있는 basis를 정규직교화할 경우 원본 fit/holdout에 다시 적용해 동일한 측정 오차를 만족하는 계산이 필요하다.
- `uv_native_mapping` record의 orientation만으로 symmetric current panel의 선택을 완료하지 않는다. 위 actual anchor 또는 검증된 linear rule을 current 계산에 전달해야 한다.

### 인증된 producer가 만드는 ComputedRecord

`ComputedRecord`는 신규 producer의 **설치 검토용 산출물 이름**이며 runtime wire contract나 새로운 범용 신뢰 프레임워크가 아니다. 다음 내용을 한 묶음으로 만든다.

| 필드 | 실제 원천 |
|---|---|
| executable/build/ABI | 같은 host의 현재 executable identity 및 runtime manifest |
| exact signatures | 해당 feature가 실제 소비하는 SDK 함수의 runtime signature 집합 |
| source pairing | 실제 server/native producer·case·registry 소스가 포함된 기존 bundle/source pair |
| raw evidence | 인증된 rectangle/getter/export request·receipt·artifact 원문과 hash |
| independent reference | 생성 reference bytes와 실제 host import/unit/axis/anchor 관측, 대응 scope |
| measured calibration | 위 계산의 입력·fit/holdout 구분·잔차·허용오차·profile 적용 범위 |
| installation disposition | 아직 설치 전. 부족한 독립 관측이 있으면 record 생성 대신 candidate만 보존 |

installer는 raw와 독립 reference 원문을 기존 인증 경로로 다시 확인한 뒤 feature별 exact-build `InstalledBuildContract`를 소스에 편입한다. tool payload나 mutable JSON registry를 직접 로드하지 않는다. `physical_calibration_verified=False`인 numeric candidate를 그대로 설치 가능한 proof로 바꾸는 단축 경로는 없다.

## 6. Registry와 current source의 정확한 연결 위치

### 기존 registry 재사용

첫 구현은 `shared/build_qualification.py::installed_build_contracts()`의 기존 static tuple에 실제 계산이 끝난 record를 추가하는 방식이 가장 작다. `InstalledBuildContract`의 실제 constructor는 다음 필드를 사용한다.

```python
InstalledBuildContract(
    feature=measured_feature,
    executable_sha256=actual_executable_sha256,
    md_build=actual_md_build,
    python_abi=actual_python_abi,
    dispatcher_version=source_contract()["dispatcher_version"],
    source_version=source_contract()["source_version"],
    signatures=signature_rows(runtime_signatures(actual_runtime, feature_api_keys)),
    calibration_json=canonical_bytes(admitted_measured_calibration).decode("utf-8"),
    evidence_id=authenticated_evidence_bundle_sha256,
    legacy=False,
)
```

이 코드는 독립 reference까지 확인한 **설치 producer의 마지막 단계**다. 위 변수에 임의 JSON을 받아 실행하는 runtime endpoint를 만들지 않는다. 현재 `.237` 값은 생성하거나 채워 두지 않았다.

`pattern_2d_linear`와 `uv_native_mapping`은 실제 기존 소비자 feature 이름이다. export 3D 좌표/역할 교정은 현재 measurement qualification callback에 들어갈 별도 source가 필요하며, 기존 2D feature record를 3D 보증으로 재사용하지 않는다. 새 feature를 만들 경우 그 feature 선택 코드와 적용 범위를 함께 추가해야 한다.

현재 `NativeContourUVQualificationSource._calibration()`은 `uv_native_mapping`을 선택할 때 `PATTERN_SIGNATURES`의 정확한 집합을 전달한다. installer에서 이 record에 임의로 export signature까지 추가하면 현재 exact-match 선택이 실패한다. feature의 signature 집합을 확장하려면 producer와 selector를 함께 변경하고 source 계약 영향을 기록한다. 실제 export operation/옵션/profile hash는 어떤 경우에도 별도 evidence에 묶는다.

### 별도 생성 모듈을 택할 경우

autogenerated registry 모듈을 별도 파일로 분리하면 현재 `install_authoring`의 `build_qualification.py` 비교만으로는 그 파일의 일치를 보장하지 못한다. 새 registry·producer·reference-definition 파일을 기존 설치 bundle/source-pair hash 목록에 포함하고 native 배포에도 같은 bytes를 넣어야 한다. 검사 대상에 없는 외부 JSON/plugin path를 추가해 해결하지 않는다.

`source_contract`의 version을 바꾸면 exact-build record와 기존 설치 pairing의 호환성에 영향을 준다. 새 알고리즘의 결과를 과거 proof의 source version으로 자동 재표기하지 않는다. 기존 record가 새 source에서 계속 유효한지 판단하지 않은 상태에서 historical calibration을 새 계약으로 복사하지 않는다. 이번 준비 패키지는 version·schema·설정을 실제로 바꾸지 않는다.

### 생산 caller에 연결

독립 교정 record만 추가해도 current source가 자동으로 생기지는 않는다. 새 설치 factory는 다음 순서로 현재 객체를 구성해야 한다.

1. 실제 session의 runtime/profile과 설치된 coordinate/role 교정을 대조한다.
2. 새 current native catalog와 target binding을 읽어 `qualification_observer(context)`를 구성한다. 이 결과가 기존 `GarmentMeasurementObserver._preflight`의 scope/profiles/coordinates/roles를 채운다.
3. 해당 observer를 `GarmentMeasurementObserver(..., joint_config=..., qualification_observer=...)`에 전달한다.
4. 같은 session·measurement·plan의 `NativeContourUVQualificationSource(..., calibration=...)`를 만들고 `.install()`한다.
5. 새 UV 계산 모듈을 호출할 때 실제 anchor/적용 가능한 linear rule을 넘긴다. build proof와 현재 artifact/sample hash를 혼합하지 않는다.
6. 이 factory를 기존 `NativeGarmentAuthoringFactory._routes()`가 읽는 `bridge.observation_adapters["native_garment_routes_v1"]`에 설치한다. 실제 source가 없는 profile을 supported로 등록하지 않는다.

이 factory는 최초 교정 실행에 쓰지 않는다. raw calibration producer는 그 앞에 있어야 한다. 생산 route가 비어 있다는 이유로 raw 교정을 막는 순환을 만들지 않는다. seam·live repair·ZPRJ reopen source는 이 작업의 unit/UV/joint 결과로 대체하지 않는다.

## 7. 적용 준비 판정과 미실행 범위

준비 코드가 다루는 범위는 현재 막히는 dense boundary, symmetry 선택, 독립 교정의 수치 계산과 입출력·설치 연결이다. 실제 host readback, reference import/화면 읽기, `.237` record 편입, source factory 배포는 아직 실행하지 않았다.

작성 담당은 테스트·MD 실행을 하지 않았다. root가 준비 UV 모듈에 대해 수행한 한정된 직접 확인은 dense 5-corner/25-sample 원본점 검증 및 숨겨진 돌출부 거절, 대칭 rectangle의 무앵커 거절과 명시적인 세 대응점 입력에 의한 후보 선택이다. 이는 순수 계산 사례이며 실제 MD proof가 아니다. 추가 전체 회귀·benchmark·CI를 이 문서의 완료 조건으로 넣지 않는다.

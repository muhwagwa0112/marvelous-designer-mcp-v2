# Exact curve·3축/Curved 배치·사용자 원본 보존의 구체 설계

기준 커밋은 `026e31f8820a857d6b0e48cdf31cbda2c1ef10bd`다. 이 문서는 이전 `PHASES_AND_CAPABILITIES.md` §6의 세 경계를 구체화한다. **적용 전 설계와 Python 코드**이며, production 파일 변경·SDK/MD 실행·테스트는 수행하지 않았다. SDK/CPX 원본 수집과 실제 decoder의 경계는 [SDK_SEMANTICS.md](SDK_SEMANTICS.md)에 있다.

## 1. 결과물과 지원 범위

| 코드 | 지금 준비한 동작 | 실제 설치 전에 필요한 자료 |
|---|---|---|
| `proposals/exact_native_curve.py` | 실측 point codec, 실제 getter를 읽는 curve observer, 기존 typed geometry observation 생성, cubic 전구간 오차 판정 | 실제 native point tag/handle/closure 문법, getter의 control·index·closedness path, 별도 unit/방향/길이 교정, 동일 build 증거 |
| `proposals/measured_arrangement.py` | 명시된 회전순서의 SO(3), 기존 scalar setter 표현 가능성 판정, 실측 matrix/quaternion payload, Curved surface와 실제 UV-bound mesh 대조 | 실제 frame·회전 기준·pivot·native field 타입·surface domain/error source. 일반 3축 회전에는 실제 지원 property/API 또는 검증된 serialized transform 문법 |
| `proposals/opaque_project_fork.py` | 원본을 쓰지 않는 byte backup, sealed/work 별도 copy, 기존 Engine의 승인된 open 경로 1회, 원래 import receipt 회수 | 저장된 실제 ZPRJ hash, 알려진 외부 asset들, original과 분리된 작업 roots/worker 환경, 실제 설치·승인 |

이 코드는 촘촘한 polyline을 exact native cubic으로, Flat 성공을 Curved 성공으로, ZPRJ byte copy를 전체 semantic roundtrip으로 바꾸지 않는다. 필요한 native 표현 자체가 현재 설치에 없다면 `installation_required` 조건을 유지한다. 확인한 저장소 호출 경로의 한계와 vendor SDK 전체의 기능 부재는 구분한다.

## 2. 현재 exact curve가 끊기는 정확한 위치

기존 `geometry.model.Segment`는 line, quadratic, cubic을 표현한다. `adapters.pattern.compile_pattern(..., curve_codec=...)`도 trusted codec을 받을 수 있으며 `RecipeRunner(..., curve_codec=...)`가 이를 전달한다. codec이 없으면 사용자가 명시한 오차의 approximation만 가능하다. 이 위치에 기본 `VertexType=3` 해석을 만들어 넣는 구현은 없다.

생성 codec만 넣어도 여정은 끝나지 않는다. 현재 `OutlinePatternObserver._path()`는 non-`Straight type`을 거절한다. `parse_observed_geometry()`도 native control이 확인되지 않은 curve를 incomplete로 반환한다. 따라서 정확한 native curve를 만들었다고 해도 binding·sewing 주소·재개방 검증이 막힌다.

이번 코드는 다음 연결까지 준비한다.

```python
codec = MeasuredPointCurveCodec(installed_descriptor)
# 기존 함수. approximation_tolerance_mm에는 임의 근사값을 넣지 않는다.
runner = RecipeRunner(..., curve_codec=codec, approximation_tolerance_mm=None)

# 실제 parent StageExecutionContext와 고정 phase key에 결합한다.
observer = MeasuredCurveReadbackObserver(
    context, installed_descriptor,
    stage_key=(plan_id, phase_id, "exact_curve_readback"),
    mapping_tolerance_mm=locked_mapping_tolerance,
)
observed = observer.observe_pattern(session, actual_snapshot, native_pattern_index)
# 기존 bind_native_edges(...) 결과를 얻은 다음 exact native semantic 검사를 수행한다.
proofs = verify_bound_cubic_semantics(compiled_pattern, binding, observer.last_controls)
```

위 `...`는 기존 `RecipeRunner`의 변경하지 않는 생성자 인자를 뜻한다. native API를 대체하는 callback이나 실행 시점에 만들어야 하는 추상 factory를 뜻하지 않는다. 실제 통합은 recipe factory가 이미 전달하는 session/profile/observer 인자에 위 codec·observer를 설치하는 변경이다.

소스: [geometry model](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f8820a857d6b0e48cdf31cbda2c1ef10bd/src/marvd_mcp/geometry/model.py#L44-L87), [compile_pattern](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f8820a857d6b0e48cdf31cbda2c1ef10bd/src/marvd_mcp/adapters/pattern.py#L106-L192), [RecipeRunner의 codec 전달](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f8820a857d6b0e48cdf31cbda2c1ef10bd/src/marvd_mcp/workflows/recipes.py#L213-L243), [현재 straight observer](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f8820a857d6b0e48cdf31cbda2c1ef10bd/src/marvd_mcp/geometry/outline_observer.py#L91-L132).

### 2.1 설치 descriptor의 정확한 계약

신규 내부 계약 이름은 `measured_native_cubic_points_v1`이다. 이것은 SDK 함수명이 아니다. 실제 설치 descriptor를 다음 값으로 채운다.

| 필드 | 필요한 실제 의미 |
|---|---|
| `source_binding_sha256`, `independent_validation_refs` | 동일 executable/build/Python ABI/SDK signatures와 producer source에 묶인 원문·독립 관측 locator |
| `native_unit`, `mm_from_native.matrix/translation_mm` | 실제 native 2D 좌표에서 canonical mm로 가는 관측 affine 변환 |
| `coordinate_error_bound_mm`, `mm_per_native_line_length` | 독립 좌표 교정의 오차 상한과 별도 native 길이 단위 |
| `tokens.line/cubic` | 실제 관측된 순서의 start/control1/control2/end와 각 native type, absolute/relative handle 의미. 코드가 type 번호의 뜻을 결정하지 않음 |
| `join`, `closed_end` | 실제 shared endpoint 합치기·폐곡선 끝점 유지/생략 규칙 |
| `readback.kind_path/native_cubic_kind/control_fields/parameter_direction` | 실제 getter의 cubic 분류와 네 control 좌표 및 방향. dict key/list index로 구성된 typed path |
| `line_readback` | 실제 straight kind와 양 끝점 field path |
| `inventory` | 실제 pattern name, path/edge array 및 count/header, native shape/edge 주소, outer 종류, closedness의 typed path |

descriptor의 값은 wire JSON으로 설치하지 않는다. 기존 build source 선택부에서 같은 build의 실제 증거와 descriptor hash를 확인한 후 code-owned route가 생성자에 전달한다. `validate_descriptor()`는 구조·수학 검사이며 source 서명 인증을 대체하지 않는다.

첫 지원 grammar는 **직접 관측 가능한 endpoint와 cubic control point**다. 상대 handle은 명시된 start/end 기준에서만 복원한다. quadratic은 수학적으로 정확한 degree elevation으로 cubic control을 만든다. rational spline, 보간점 spline, tangent를 control로 해석해야 하는 미확인 grammar에는 이 codec을 적용하지 않는다.

`GetPatternInputInformation`에 네 control이나 explicit closedness가 실제로 없다면 해당 descriptor는 설치할 수 없다. point table의 동적 간접 참조가 필요한 문법도 현재 direct-control parser의 지원으로 위장하지 않는다. 그 경우 필요한 공급 자료는 **해당 실제 getter/serialization 결과와 index indirection grammar**이며, 변경 위치는 `decode_cubic_readback()`와 observer의 inventory parser로 고정한다. 없는 native field 이름이나 getter를 만들지 않는다.

### 2.2 원본 getter부터 geometry observation까지

`MeasuredCurveReadbackObserver.observe_pattern()`은 기존 실제 API 세 개를 사용한다.

- `GetPatternInputInformation(pattern_index)`의 raw 결과와 installed path grammar를 읽는다.
- `GetPatternPieceName(pattern_index)`를 실제 snapshot의 동일 대상 이름과 대조한다. indexed response 내부의 local Pattern ordinal을 native 주소로 쓰지 않는다.
- 각 실제 native shape/line 주소로 기존 internal overload의 `GetLineLength(pattern_index, shape_index, line_index)`를 읽는다.

모든 호출은 동일 `context.stages.call()`을 사용한다. 현재 snapshot/session/document/topology, 실제 `target_guard`, 응답의 native request ID와 settled read 상태를 확인한다. path/edge inventory의 count와 유일성, 실제 closedness, 방향·연결을 확인한 뒤 기존 `NativeEdgeObservation → NativePathObservation → NativePatternObservation`을 만든다.

기존 binding이 요구하는 sample polyline은 **입력 디자인을 샘플링해 관측으로 제출하는 것이 아니다**. 실제 getter에서 읽은 control polynomial을 제한된 오차로 샘플링한 보조 기하 표현이다. 이 오차와 coordinate source uncertainty를 `sample_error_mm`에 넣는다. native 길이는 별도 getter의 원문이다. 관측한 네 control은 `last_controls`에 별도로 유지하고 exact semantic 판정에 사용한다.

### 2.3 exact 판정의 수학과 결과

두 cubic의 동일 parameter 방향을 descriptor로 확정한 후 control 차이를 `D0…D3`라고 한다. 차이 곡선은 다음 Bernstein 조합이다.

`D(t) = (1−t)^3 D0 + 3(1−t)^2 t D1 + 3(1−t)t^2 D2 + t^3 D3`, `0 ≤ t ≤ 1`.

가중치는 음이 아니고 합이 1이므로 `||D(t)|| ≤ max_i ||Di||`다. 코드가 수행하는 de Casteljau subdivision은 이 **차이 다항식의 판정 상한**을 좁히는 과정이다. native geometry를 polyline으로 바꾸지 않는다. `Fraction`으로 decoded 수치의 차이·subdivision·제곱거리 비교를 수행하여 float 반올림으로 상한을 낮게 보고하지 않는다.

`verify_bound_cubic_semantics()`는 기존 edge binding의 방향에 맞춰 원래 design control과 실제 readback control을 비교한다. native kind가 실제 cubic이어야 하며, coordinate source uncertainty를 원래 validation tolerance에서 먼저 뺀다. 결과는 `matched`, `mismatch`, `inconclusive`다. node/depth 한도 도달을 성공으로 처리하지 않는다.

이 증거는 생성 후 binding과 독립 재개방 양쪽에 저장한다. finalizer baseline에 `native_kind`, 원래 semantic edge ID, control polynomial, source descriptor hash, getter receipts를 함께 넣는 통합 지점을 고정한다. 기존 straight-only observer를 조용히 우회하거나 sample deviation만으로 exact curve를 통과시키지 않는다.

소스: [기존 typed observation와 binding](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f8820a857d6b0e48cdf31cbda2c1ef10bd/src/marvd_mcp/geometry/binding.py#L12-L165), [기존 bounded flatten](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f8820a857d6b0e48cdf31cbda2c1ef10bd/src/marvd_mcp/geometry/outline.py#L26-L64).

## 3. 비표준 3축 회전과 Curved 배치

현재 `_placement_values()`는 X/Y rotation이 0이 아니면 거절한다. native offset과 scalar orientation은 실제 교정한 scale/zero/sign/period로 계산한 뒤 정수 표현 가능성까지 검사한다. 이전 phase 제안의 `_placement_projection()`도 `rigid_flat_material_frame`만 판정한다. 따라서 일반 3축 회전을 Z 값으로 축약하거나 Curved를 Flat mesh 검사로 통과시키면 안 된다.

소스: [현재 회전 제한과 정수 표현 검사](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f8820a857d6b0e48cdf31cbda2c1ef10bd/src/marvd_mcp/shared/native_semantic_arrangement.py#L215-L269), [기존 frame의 실제 필드](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f8820a857d6b0e48cdf31cbda2c1ef10bd/src/marvd_mcp/shared/native_semantic_arrangement.py#L42-L58).

### 3.1 표현 가능성부터 판정한다

`requested_rotation(angles_degrees, order=..., axes_are_intrinsic=...)`는 **승인 전에 명시한** 회전순서와 기준으로 matrix를 만든다. 기존 tuple에 X/Y 값이 있다는 이유만으로 회전순서를 추정하지 않는다. intrinsic은 현재 local 축의 곱, extrinsic은 고정 축의 곱을 사용하며 orthogonality와 determinant +1을 확인한다.

`project_to_measured_scalar_orientation()`은 요청 matrix가 실제 native scalar setter의 교정된 축 회전과 같은지 판정한다. 이 경우에는 세 각도로 입력됐더라도 기존 `SetArrangementOrientation`을 사용할 수 있다. 일반 SO(3) 회전이면 `not_representable`이다. period=180 또는 integer angle의 손실도 matrix를 다시 계산해 거절한다.

일반 3축 표현에는 실제 설치된 matrix/quaternion property grammar가 필요하다. `native_rotation_payload()`는 measured basis `C`, measured zero `R0`와 실제 합성 방향으로 `C R Cᵀ` 및 `R0`를 합성하여 matrix 또는 quaternion 숫자를 만든다. **이 함수는 SDK operation을 만들지 않는다.** 해당 값은 실제 SDK callable의 확인된 signature 또는 actual serialized transform field를 사용하는 기존 finite phase program에 연결한다. scalar setter밖에 관측되지 않았다면 input 준비 단계에서 `PLACEMENT_FULL_ROTATION_PROPERTY_SOURCE_REQUIRED`를 반환한다.

native offset에는 기존 교정된 `offset_to_native`, mm scale과 표현 가능성 검사를 유지한다. unit/frame·pivot을 새 rotation 코드가 추정하거나 나눗셈 결과를 임의 정수화하지 않는다.

### 3.2 Curved surface descriptor

지원하는 수학 모델은 다음 세 가지다.

| 모델 | 계산 | 설치 근거 |
|---|---|---|
| `flat` | material pivot에서 뺀 `(u,v,0)`에 실제 surface basis를 적용 | 실제 Flat projection 교정 |
| `cylinder` | `(R sin(u/R), v, R(1−cos(u/R)))`를 실제 basis/origin으로 변환 | native Curved가 이 모델에 해당함을 독립적으로 확인한 radius·domain·error source. `Curved`라는 문자열만으로 cylinder라 하지 않음 |
| `measured_triangle_grid` | 실제 material↔3D reference triangle의 barycentric 보간 | 독립 surface sample, 원래 material domain, triangle별 error bound의 원본 근거 |

finite holdout 점 몇 개만으로 모든 공간의 수학적 오차 상한을 만들어 넣지 않는다. triangle bound에는 독립 측정 또는 확인된 analytic/native mapping의 근거가 필요하다. 이를 얻지 못했다면 `model_fit_only` 상태의 후보 자료이며 runtime 설치 대상으로 승격하지 않는다. 실제 descriptor domain 밖에서는 외삽하지 않는다.

기대 world 좌표는 측정한 landmark origin `o`, world basis `B`, offset `d`, rotation pivot `p`, surface `S(u,v)`에 대해 `o + B[d + p + R(S(u,v)−p)]`로 계산한다. pivot과 surface basis는 실측값이며 입력 panel의 중심이라고 가정하지 않는다.

### 3.3 실제 3D 결과와 연결

기존 measurement source의 실제 calibrated mesh와 `map_uv_panel()`의 face-rest mapping을 `samples_from_uv_bound_mesh()`에 넣는다. 모든 triangle face-corner의 material 좌표와 실제 world-mm 좌표를 만든다. `verify_realized_placement()`는 `거리 오차 + source uncertainty ≤ 원래 tolerance`인지 검사한다. source calibration artifact와 현재 target artifact도 구분한다.

grid 크기×실제 sample 수는 고정 CPU 예산을 넘기 전에 검사한다. 한도 초과는 `inconclusive`이며 일부 sample만 골라 합격시키지 않는다. 원래 native call budget과 이 수학 계산 한도는 별개다.

통합 위치는 이전 `semantic_phase_handlers.arrange()`의 첫 mutation 전 descriptor 선택과 `_placement_projection()`의 물리 판정이다. 기존 Flat 경로를 유지하고, 정확한 source가 설치된 경우에만 새 회전/surface 분기로 보낸다. 실제 setter의 원문 metadata readback과 지금 준비한 3D mesh 판정을 모두 보존한다. setter 반환값 또는 metadata의 `ArrangementType='Curved'`만으로 물리 배치를 통과시키지 않는다.

## 4. 기존 사용자 문서: 세 가지 보존 요구를 구분한다

1. **저장된 ZPRJ bytes 보존:** SHA가 고정된 기존 저장 파일과 선언된 외부 asset을 손실 없이 별도 경로에 복사하는 것. 이번 코드로 처리한다.
2. **현재 live unsaved document 보존:** 저장 파일에 아직 없는 상태까지 포착하는 것. byte copy는 이를 포함하지 않는다. 현재 live state를 바꾸지 않는 exporter/dirty-state 근거 또는 명시적으로 승인된 실제 저장 절차가 필요하다.
3. **reopen 뒤 semantic full roundtrip:** material physics·texture·seam·trim·graphic·3D 상태 등이 실제로 보존됐음을 독립 readback으로 증명하는 것. opaque copy나 ImportZprjW success만으로 주장하지 않는다.

현재 `NativeOwnedProjectStateSource.qualification`은 `None`이다. 기존 getter는 실제 raw/일부 projection을 수집하지만 full source로 등록하지 않는다. `OwnedProjectCheckpointAdapter.preflight_parent()`는 실제 full source와 모든 required facet 증거를 요구한다. 이 거절을 해제하기 위해 qualification flag를 만들지 않는다.

기존 REQUIRED_OWNED_STATES는 global material catalog, material physics, appearance, textures, panel assignments, internals, folds, seams, arrangement, layers, avatar, trim, graphic, current 3D 및 grainline의 15개다. 현재 이 15개도 전부 qualified된 상태가 아니다. colorway 지원 여부, scene/props, render/custom view 같은 범위까지 관측했다고 확대하지 않는다. 이번 작업은 더 큰 제품 상태의 전수 inventory를 새 과제로 추가하지 않는다.

소스: [현재 실제 partial source와 qualification](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f8820a857d6b0e48cdf31cbda2c1ef10bd/src/marvd_mcp/native_owned_project_state.py#L71-L102), [실제 partial 결과와 full=false](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f8820a857d6b0e48cdf31cbda2c1ef10bd/src/marvd_mcp/native_owned_project_state.py#L240-L291), [15개 scope의 정의](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f8820a857d6b0e48cdf31cbda2c1ef10bd/src/marvd_mcp/reimport_preservation.py#L14-L18), [grainline 추가](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f8820a857d6b0e48cdf31cbda2c1ef10bd/src/marvd_mcp/garment_execution_scope.py#L14-L18).

### 4.1 원본 손상 없이 지금 진행할 수 있는 fork

`plan_opaque_fork(...)`는 실제 저장 파일의 승인된 SHA·byte size, 선언한 dependency 파일, original 보호 roots와 겹치지 않는 fork root, 총 byte 예산을 고정한다. 새 SDK/ownership 권한을 발급하지 않는다.

`materialize_opaque_fork(...)`는 다음을 수행한다.

- 동일 immutable plan을 보관한 app-owned root만 사용한다. 이미 있는 다른 디렉터리를 채택하지 않는다.
- 원본을 read-only로 열고 stream copy 중 실제 파일 identity/size/mtime와 content hash를 확인한다.
- `sealed/project.zprj`와 **별도 file bytes**인 `work/project.zprj`를 만든다. mutable hardlink를 사용하지 않는다.
- app-owned staging 파일만 재개하고 실제 출력 hash를 확인한다. original 파일을 truncate/replace하지 않는다.
- manifest의 범위는 `opaque_bytes_verified`, `saved_file_bytes`, `declared_assets_only`다. live unsaved/full semantic proof는 false로 유지한다.

외부 texture·avatar·asset 경로가 전부 관측되지 않았다면 dependency closure를 완료했다고 하지 않는다. ZPRJ를 임의로 풀어 추정한 hidden schema를 고치지도 않는다. actual supplied dependency를 그대로 보존하며, 필요한 path remap이 있다면 실제 importer/asset grammar가 확인된 별도 작업이다.

### 4.2 worker 환경과 실제 open 호출

원본이 실행 중인 같은 host에서 기존 launch guard를 우회하지 않는다. 지원하는 운용 조건은 **별도 전용 worker host에 원본 저장소의 writable access를 주지 않는 설치**, 또는 원본 MD가 독립적으로 정상 종료된 뒤 launcher가 허용하는 새 worker다. 이번 helper는 원본 프로세스를 종료하거나 remote host isolation을 스스로 인증하지 않는다. 파일 운반은 실제 접근 가능한 승인된 staging 경로로 연결하며, 존재하지 않는 원격 RPC를 만들지 않는다.

worker deployment의 allowed output roots는 `work/` 아래로 제한하고 `sealed/` 및 original 보호 roots를 포함하지 않는다. code-owned 설치자는 실제 original process 관측을 `protected_instance`로 넘긴다. wire JSON의 `owned=True` 같은 값은 권한 근거가 아니다.

`open_fork_once()`는 already installed bootstrap receipt를 확인한 뒤 기존 다음 호출을 사용한다.

```python
engine.workflow(
    "open_project", {"path": actual_fork_work_project},
    pid=actual_worker_pid, confirmation_token=actual_token, timeout=locked_timeout,
)
```

이 기존 경로는 `prepare_open()`으로 실제 file hash·snapshot·contract를 고정하고 Engine이 destructive confirmation을 소비한 뒤 `execute_open()`으로 실행한다. `compile_open_project()`의 실제 ImportZPRJOption을 그대로 사용한다. 빈 worker의 checkpoint가 유효해야 하고, native load 전 원래 hash를 다시 확인한다. `ProjectOpenAuthorization`을 직접 만들어 승인 절차를 우회하지 않는다.

성공 상태는 **`opened_semantics_unqualified`**다. 이후 fork에서 명시적으로 승인된 일반 작업을 진행할 수 있지만, 이 상태를 기존 `owned_project` full-preservation parent로 제출하지 않는다. 원래 요청이 전체 semantic 보존을 요구한다면 그 요구는 계속 미충족으로 표시한다. 새 의상 생성 scope로 원래 문서를 재분류하지 않는다.

소스: [Engine의 실제 open 경로와 승인](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f8820a857d6b0e48cdf31cbda2c1ef10bd/src/marvd_mcp/engine.py#L878-L915), [실제 prepare/execute](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f8820a857d6b0e48cdf31cbda2c1ef10bd/src/marvd_mcp/project_operations.py#L224-L314), [실제 ZPRJ option compiler](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f8820a857d6b0e48cdf31cbda2c1ef10bd/src/marvd_mcp/adapters/project.py#L17-L44).

### 4.3 중단과 복구

| 상태 | 허용 동작 |
|---|---|
| 파일 copy 중단 | 같은 retained plan·원본 hash에서 app-owned partial만 다시 copy. native 재실행과 구분 |
| `confirmation_required` | 기존 Engine이 요구한 정확한 scope/token으로 승인. 원본 file/worker scope가 바뀌면 새 실행으로 진행하지 않음 |
| `open_entering` 또는 native unknown | 동일 import를 재전송하지 않음 |
| signed original import receipt 존재 | `recover_fork_import_receipt()`로 같은 bridge session/instance/exact normalized operation을 인증. 원래 request ID·receipt를 반환 |
| import receipt 회수 후 | 새 편집 전에 현재 worker scope를 실제로 읽음. receipt만으로 현재 scene이나 full state를 선언하지 않음 |
| fork에 품질 문제 발생 | fork 결과를 실패/미확인으로 보존. original에 자동 restore/import하지 않음 |
| 원래 saved version이 필요 | 남겨둔 sealed bytes를 별도 새 경로로 복구·제공. 원본 파일 덮어쓰기는 별도 명시적 작업 |

기존 native open은 상위 semantic intent의 미제출 증명이 충분하지 않은 구간이 있다. 이 wrapper는 `open_entering` 뒤 원문이 없다는 이유만으로 새 token/import를 발급하지 않는다. 이는 자동 재실행 가능한 상태와 실제 불확실성을 구분하는 경계다.

## 5. full owned roundtrip source를 나중에 채울 위치

추가 자료가 실제로 확보되면 기존 `OwnedProjectStateSource.observe(context)`가 동일 parent의 `context.stages`로 15개 facet 원문을 수집해야 한다. `qualification`은 실제 session에서 관측한 `ObservedSnapshot`과 exact build feature evidence, capture/restore native bounds, 잠근 restoration profile을 반환해야 한다.

흐름은 기존 `preflight_parent → capture_checkpoint → restore_checkpoint → compare_roundtrip → source.rebind`다. semantic 값은 exact compare하고, current 3D는 독립된 persistent semantic vertex correspondence와 고정 mm tolerance로 비교한다. UV의 임의 vertex order를 그 근거로 쓰지 않는다. 재개방 후 old target guard·index·rest mapping을 폐기하고 실제 native bindings를 다시 설치한 뒤에만 다음 mutation을 허용한다.

현재 `NativeOwnedProjectStateSource.rebind_patterns()`는 compiled recipe가 정확히 덮는 패턴의 mapping만 재설정한다. 이것을 full restore로 반환하면 안 된다. 전체 material/texture·avatar/trim/graphic·current 3D supplier가 없는 현재 상태에서는 `qualification=None`과 full path 거절을 유지한다. opaque fork는 이 source를 대체하는 우회권한이 아니다.

소스: [full qualification admission](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f8820a857d6b0e48cdf31cbda2c1ef10bd/src/marvd_mcp/owned_project_restore.py#L330-L366), [실제 semantic/3D compare](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f8820a857d6b0e48cdf31cbda2c1ef10bd/src/marvd_mcp/owned_project_restore.py#L276-L327), [restore·rebind·승인 generation 전이](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f8820a857d6b0e48cdf31cbda2c1ef10bd/src/marvd_mcp/owned_project_restore.py#L441-L529), [pattern-only rebind](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f8820a857d6b0e48cdf31cbda2c1ef10bd/src/marvd_mcp/native_owned_project_state.py#L303-L389).

## 6. 적용 상태와 남은 실제 조건

이 패키지는 세 계산/adapter/파일-fork 모듈과 호출 위치를 준비했다. 실제 descriptor 값, qualification 원문, worker license/session, live unsaved snapshot, native full-state supplier를 관측했다고 주장하지 않는다. 새 external dependency는 없으며 module 설치·descriptor/config/schema 연결은 실제 적용 시의 변경 범위다.

새 파일의 L1 결과는 [패키지 README](README.md#5-수행한-검증과-미실행-범위)에 기록했다. test/MD/host 실행은 하지 않았으며 전체 회귀·재감사·반복 실험 gate를 추가하지 않는다. 실제 native source가 없는 기능은 현재 adapter가 정확히 요구하는 field/operation/source 위치를 제시하고 거절하며, 이미 수학과 기존 source로 닫을 수 있는 경로는 위 코드로 제공한다.

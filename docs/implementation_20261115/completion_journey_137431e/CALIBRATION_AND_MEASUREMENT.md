# 교정 원본 생산부터 생성 의상 측정까지

기준 코드는 `137431e7efb9a5ce55d50d0724560c28587603ce`다. 아래 Python 파일은 **아직 production에 적용하지 않은 제안 구현**이다. 현재 작업에서는 MD를 실행하거나 실제 관측값·설치 기록을 생성하지 않았다. 기존 함수는 고정 HEAD의 함수이고, 이 문서에서 제안 함수라고 표시한 항목은 이번 `proposals/`의 코드다.

이번 연결의 결과는 실제 원본으로 계산한 교정 후보, 검토된 동일 server/native source, 현재 문서에 묶인 measurement factory, 생성 대상의 실제 OBJ scope 대응, 현재 OBJ의 UV/rest 대응이다. 실제 측정을 수행하지 않은 빌드의 수치나 `qualified=True`를 만들어 이 경로를 건너뛰지 않는다.

## 1. 납품 파일과 호출 계약

| 제안 파일 | 실제 구현한 연결 |
|---|---|
| `proposals/calibration_journey.py` | 기존 ordinary import 제출, 원본 import settlement 재인증, UI capture 전후 문서 binding, 기존 `complete_calibration()` 호출, 원본 검토 대상 패키지 생성, 명시 승인 후 같은 static source를 양쪽 staging에 작성 |
| `proposals/installed_measurement_provider.py` | exact-build record/config 소비, 실제 `measurement_factory(context, plan)`, 별도 owned rename/export 단계에서 native→OBJ scope 대응 생산, UV source attach, artifact 기반 finalizer 측정 재구성, 실제 삼각형의 barycentric landmark 계산 |
| `proposals/semantic_calibration.py` | grain·arrangement·CPU simulation·particle distance·cloth-position의 독립 관측을 수치 후보로 변환, 현재 문서의 `InstalledLandmarkFrame` 구성, 실제 JSON property에서 strengthen boolean descriptor 추출 |
| `proposals/semantic_phase_handlers.py` | 실제 parent/context를 사용하는 grainline·arrangement·strengthen release 단계, SDK setter/getter와 배치 승인 budget 연결, arrangement 후 실제 OBJ 위치 점검 |

다른 제안 모듈과 맞춘 고정 계약은 다음과 같다.

```python
# production_route가 실제 StageExecutionContext를 전달한다.
measurement_factory = build_measurement_factory(bridge, installed_bundle)
measurement = measurement_factory(context, plan)

# target 생성과 context.indices/references/bindings 작성이 완료된 뒤,
# 별도로 승인·예산화한 단계에서만 실행한다.
bind_measurement_after_targets(measurement, context, plan)

# simulation sample / quality export 직전의 명시적 read 단계.
prepare_measurement_observation(measurement, context, plan)

# parent를 빌리며 새 가짜 session/context를 만들지 않는다.
grainline(parent, plan, context, installed_bundle)
arrange(parent, plan, context, installed_bundle)
release_strengthen(parent, plan, context, installed_bundle)
```

`measurement_factory`는 source 구성만 한다. target을 만들기 전에 target-scoped UV source를 설치하지 않는다. qualification callback은 이전의 명시 단계가 만든 같은-session `ObservedSnapshot`만 반환한다. callback 안에서 rename, export, getter, 승인 취득을 하지 않는다.

### native call의 실제 precondition 전달

`native_observed_options(context, operation, stage_key)`는 실제 `session.binding(operation)`과 `normalize_call()`로 필요한 조건과 인자를 읽은 뒤, 동반 runtime patch의 `session.inspect(stages=context.stages, stage_key=...)`로 현재 scene을 관측한다. 같은 session/instance/document에서 받은 `ObservedSnapshot`만 `scene_observed`의 근거로 사용한다. 지원하는 pattern-index-first operation의 실제 정수 index에 유일하고 resolved인 native row가 있을 때 `session.target_guard(row, snapshot)`을 만들어 `target_resolved`와 함께 넘긴다. 알려지지 않은 module/API의 첫 인자를 임의로 pattern index라고 해석하지 않는다.

`SetArrangement`의 실제 binding은 `target_resolved` 외에 `arrangement_point_observed`도 요구한다. 이 helper는 같은 stages에서 실제 `GetArrangementList` 및 대상 `GetArrangementOfPattern`을 읽고, 기존 `arrangement_profile.arrangement_guard()`와 동일한 `pattern + arrangement(index,name,catalog_sha256,pattern_before_sha256)` guard를 구성한다. 기존 helper 내부의 직접 `session.call()`을 빌려 stage 밖에서 실행하지 않는다.

반환값은 `observed_preconditions: tuple`과 필요할 때의 실제 `target_preconditions`다. binding에 적힌 모든 조건을 그대로 참으로 복사하지 않는다. `fresh_output_approved`, explicit export options, checkpoint, colorway 등 이 helper가 관측하지 않은 조건은 빠진 채 남으며 각 전용 caller가 원본 검증 후 따로 공급해야 한다. `_stage_value()`와 semantic `_source_scope()`는 조건이 남으면 호출 전에 `...PRECONDITION_REQUIRED_INPUT`으로 중단한다. batch approval은 이러한 관측을 대신하지 않는다. 새 inspect/getter 원본도 기존 parent stage/budget으로 정산하며 native-call 총예산은 제출 전에 그 실제 호출 경로를 포함해 산정한다. 현재 host의 binding이 다른 precondition 또는 관측되지 않은 target layout을 요구하면 그 operation은 가용하다고 표시하지 않는다.

## 2. 최초 독립 교정의 실제 실행 순서

순서는 reference import → import 이후 새 scope/policy → 비대칭 pattern 생성 및 native raw → reference target 관측 → 세 role export → 독립 UI 관측 → 수치 계산 → 검토된 static source staging → 기존 paired installer activation이다. import 전 raw/scope를 import 후 원문과 섞지 않는다.

### 2.1 고정 reference를 가져오는 실제 operation

기존 `known_reference_fixture.reference_payloads()`가 만드는 `axis_reference.obj`를 그대로 파일로 저장한다. 그 bytes와 실제 input hash는 원본 자료다. 파일에 쓰인 좌표·요청 단위가 MD가 실제 해석한 물리 단위의 증거는 아니다.

제안 `submit_reference_import_job(...)`은 기존 `reference_import_operation(runtime_manifest, reference_path)`가 확인한 실제 `ImportOBJW` DTO를 사용한다. 이 builder는 기존 `static_avatar_import.build_static_avatar_profile()`과 `METERS_PER_UNIT`를 재사용한다. 임의의 SDK option 이름이나 신규 import lease를 추가하지 않는다.

```python
submitted = submit_reference_import_job(
    engine,
    runtime_manifest=observed_runtime_manifest,
    reference_path=actual_axis_reference_path,
    intent_id=persisted_import_intent,
    pid=approved_pid,
    expected_scope=current_approved_disposable_scope,
    approved_import_job_native_limit=approved_finite_total,
    confirmation_token=stage_confirmation,
)
```

내부 호출은 기존 `Engine.authoring_submission(..., capability=engine.registry.get("api.import_api.ImportOBJW"), checkpoint=False, as_job=True)`다. `approved_finite_total`은 discovery 제외 범위와 실제 admission/정산의 호출 계산을 적용해 계획 전에 정한 총예산이며, 실행 도중 늘리지 않는다. 이 함수는 disposable document를 스스로 승인하지 않는다. 상위 journey가 실제 시작 문서와 승인 scope를 먼저 고정한다.

완료 판단은 제안 `observe_reference_import_job(engine, intent_id=..., expected_operation=...)`가 담당한다. `JobStore.find_intent()`와 원본 `authoring_dispatches`/`authoring_attempts`의 request·receipt·context·settlement를 읽고, 기존 `verify_mapping()` 및 `authenticated_settlement()`로 검증한다. 정확히 한 번의 일치하는 settled import와 실제 성공 반환을 요구한다. `not_submitted`/`observe_only`를 import 성공으로 바꾸거나 unknown import를 재실행하지 않는다.

### 2.2 pattern, 대상, role별 OBJ 원본

상위 `generated_journey`는 import 이후의 문서 scope에서 기존 calibration host/policy를 발급하고 기존 `resume_calibration()`의 비대칭 case를 실행한다. native raw에는 `requested_points_native`, `raw_pattern_input`, `raw_segment_lengths`, 원본 request/receipt, 실제 runtime signatures가 남는다. 요청점과 raw가 일치하는지는 native 수치 일관성 확인이며 물리 단위 확인과 다르다.

기존 `calibration_reference` 경로가 현재 native pattern/avatar target을 관측한 뒤 garment-only, avatar-only, joint의 frozen `ExportOBJW` operation을 각각 제출한다. 이 단계는 아직 coordinate qualification이 없는 최초 관측이므로 ordinary authenticated artifact authority가 원본 operation·승인·receipt·artifact hash를 검증하고 `read_obj_geometry`로 raw OBJ를 읽는다. 이미 교정된 `ReviewedExportBinding`을 먼저 요구하는 production observer를 이 bootstrap 단계에 역으로 사용하지 않는다.

이후 기존 `read_completed_inputs()`는 pattern predecessor, host policy, reference run spec, stable role intent, 원본 export plan pairing을 다시 확인한다. 완료된 원문을 읽는 함수이며 제출이나 lease 갱신을 하지 않는다. 저장된 run JSON은 원문 locator일 뿐이다.

### 2.3 독립 UI 값을 정확히 채우는 경로

호스트 담당자는 실제 MD PID에 연결된 기존 `UIAutomation`으로 `catalog(include_menus=False)`를 얻는다. 제안 `capture_bound_ui_readings(engine, ui, selectors, label=..., expected_instance=...)`는 실제 `authoring_context`를 앞뒤로 읽고 동일 instance/document를 요구한다. `selectors`에는 그 호스트에서 관측한 title/automation_id/control_type/rectangle만 넣는다. control 중복은 거절하며 첫 control을 선택하지 않는다.

| `complete_calibration` 입력 | 실제 수집 대상과 방법 | 계산에서의 사용 |
|---|---|---|
| `independent.pattern_lengths[i]` | 2D Window의 Line Length 표시 또는 선택 edge의 실제 숫자 control과 현재 UI 단위 표시. native edge 순서와 화면 edge를 실제 비대칭 corner로 식별 | edge별 `value`, `unit`, `uncertainty_mm`, `segment_index`, capture locator. 두 edge fit, 나머지 holdout |
| `independent.reference.distance_rows` | Avatar Measure의 **Linear Measure**로 reference landmark 0..3 사이 6개와 0..3에서 4..7까지 16개 직선 거리. 곡면을 따르는 circumference로 대체하지 않음 | 정확히 22개 실제 거리에서 8개 점을 복원 |
| `reference.canonical_from_reference_axes`, `origin_mm`, `frame_sources` | 실제 import 설정, 화면의 축/방향 표시와 원점/위치 control. 반사 방향과 원점은 거리만으로 정하지 않음 | 관측한 signed axis permutation과 실제 origin에 따라 reference frame 구성 |
| `independent.reference_import_sources` | 실제 reference 파일 hash, 원본 import request/settlement, import 옵션 및 UI capture | import 요청·실제 관측의 연결 |
| `independent.uv_labels` | 실제 joint OBJ hash에 묶인 native corner↔`vt` index label 4개 이상. UV Editor의 실제 비대칭 corner 및 U/V 방향을 native 2D contour와 대조 | 3개 fit, 나머지 holdout. 모든 cyclic/방향 후보를 평가한 뒤 유일 후보 선택 |

숫자 control이 실제 노출되는 경우 기존 `numeric_ui_reading(capture, control_name, unit=..., unit_source=..., uncertainty_mm=...)`가 순수 숫자 문자열만 parse한다. locale가 불명확한 쉼표나 혼합 label을 추측하지 않는다. 단위는 별도로 캡처한 실제 unit 표시다. 원본 screenshot은 path와 실제 SHA256을 보존한다.

canvas 문자만 보이는 경우 실제 화면에서 해당 기능을 표시하고 `ui.capture(label)`의 원본 화면에 edge/landmark/UV label과 읽은 숫자를 대응시킨다. 이 경우 사람이 확인한 transcription 및 픽셀 위치는 **독립 관측 후보**이고, 화면 hash·PID·전후 signed document scope와 함께 설치 검토 대상이 된다. UIA가 노출하지 않은 숫자를 native raw나 요청값으로 채우지 않는다. 화면에도 원점/축/정밀도가 충분히 보이지 않으면 해당 필드의 관측이 완료되지 않은 것이다. 정확한 부족 필드는 `origin_mm`, `canonical_from_reference_axes`, 해당 measurement의 `uncertainty_mm`로 남긴다.

현재 consumer는 `tolerance_mm <= 0.1`과 각 독립 길이의 `uncertainty_mm <= tolerance_mm / 2`를 요구한다. 화면의 실제 소수점/선택점 오차가 이를 충족하지 않으면 성공 후보를 만들지 않는다. 최초 설치 관측을 자동 수집할 수 있는지는 해당 host의 실제 control 노출에 달려 있다. 이미 검토·설치된 source를 사용하는 반복 생성은 아래 native 측정 경로로 자동화한다.

### 2.4 기존 계산을 호출하는 실제 입력과 출력

```python
completion_arguments = {
    "pattern_lease_id": actual_pattern_lease_id,
    "pattern_intent_id": original_pattern_intent,
    "reference_run_path": completed_reference_run_path,
    "reference_spec": exact_reference_spec,
    "independent": actual_independent_observations,
    "runtime_manifest": observed_runtime_manifest,
    "measurement_config_templates": {"joint": reviewed_joint_template},
    "tolerance_mm": measured_tolerance_mm,
    "orthogonality_tolerance": allowed_observed_axis_error,
}
candidate = complete_calibration(engine, **completion_arguments)
```

실제 기존 계산과 consumer 제약은 다음과 같다.

1. `unit_scale_candidate()`는 native edge getter와 독립 길이 사이 단위를 fit하고 holdout을 검사한다. 현재 straight pattern 구현에 필요한 **정확한 native mm 가설**을 모든 edge와 point-coordinate edge 길이에서 다시 검사한다. 다른 비율을 mm로 반올림하지 않는다.
2. `reference_landmarks_from_ui()`는 세 기준축 길이와 거리식을 사용해 8개 reference point를 복원한다. 예를 들어 기준축 길이 `a`에 대한 좌표는 `(a² + d0² - d1²)/(2a)`다. 22개 원본 거리를 모두 재계산한다. 입력과 출력 길이 단위는 mm다.
3. `reference_landmark_correspondence()`와 `coordinate_mapping_candidate()`는 실제 avatar OBJ의 point 대응과 3D scale/frame을 계산한다. 현재 consumer가 지원하는 후보는 mm/cm/m × 6 axis permutation × 8 sign의 144개이고, **관측점 전체에 유일하게 맞는 후보**만 남긴다. 비영 translation이나 임의 affine을 기존 consumer가 지원한다고 주장하지 않는다.
4. UV는 `ordered_uv_boundary()`로 원래 face-corner/`vt` 경계를 보존하고 `enumerate_boundary_transforms()`의 모든 cyclic/방향 후보를 평가한다. 고밀도 경계점 축약은 fit에만 쓰고 **원본 모든 경계점**을 다시 검사한다. boundary bump, concavity, UV seam/index equivalence, nonmanifold 문제를 단순 corner 수로 숨기지 않는다. 독립 label을 통과한 후보가 정확히 하나일 때만 `uv_linear_rule_candidate()`를 만든다.
5. garment-only와 joint garment를 연결할 때 triangle의 `v/vt` face-corner association 및 index equivalence를 bijection으로 검사한다. 좌표만 같다는 이유로 seam에서 다른 `vt`를 합치지 않는다.

결과의 `record_fields_candidates`는 기존 `InstalledBuildContract`의 실제 필드(`feature`, executable hash, build, ABI, dispatcher/source version, exact signatures, calibration_json, evidence_id, legacy)다. 기본 feature는 `pattern_2d_linear`, `uv_native_mapping`이며 ID는 여전히 `candidate:`다. 별도 `coordinate_source_candidate`에는 physical/axis flags가 False로 남는다.

`uv_native_mapping.calibration.linear_rule`은 `uv_displacements`, `native_displacements_mm`, `tolerance_mm`, `validation_receipts`, `measurement_profiles`를 갖는다. `measurement_profiles`는 실제 최종 config의 digest이며 operation/option/output root/binding이 바뀌면 다시 계산한다. calibration OBJ의 export 옵션을 다른 production profile에 그대로 승인된 것으로 붙이지 않는다.

## 3. 후보에서 설치된 source까지의 실제 경계

제안 `prepare_calibration_bundle(...)`은 import 원문을 재인증하고 기존 `complete_calibration()`을 호출한 뒤 `review.json`을 새 디렉터리에 작성한다. 실제 screenshot 파일과 구현 source 파일의 SHA256도 고정한다. `extra_record_candidates`는 다음 절의 실제 semantic 실험에서 만들어진 후보다. `source_tables`는 다음 이름만 허용한다.

| static export | 소비자와 값의 실제 원천 |
|---|---|
| `BUILD_RECORDS` | 실제 original-evidence 검토로 승인한 exact build unit/UV/semantic/control 기록 |
| `MEASUREMENT_CONFIGS` | 실제 joint export option과 최종 reviewed binding에 맞춘 config |
| `COORDINATES` | 한 개 provenance dict. independently observed scale/axes와 실제 receipts; ID별 map이 아님 |
| `LANDMARK_TEMPLATES` | 승인된 avatar 원본 hash, 실제 avatar properties/catalog hash, 측정된 landmark frame |
| `ARRANGEMENT_PROJECTION` | 실제 비대칭 probe로 측정한 pivot/rest axes/shape별 위치 관계 |
| `PHASE_DESCRIPTORS` | 실제 getter JSON에서 찾고 holdout으로 확인한 typed property path |
| `AVATAR_PROFILES` | 실제 frozen import/export profile, 원본 asset와 export 삼각형 correspondence |
| `SIMULATION` | 실제 허용 CPU quality/chunk bound와 mm metric 기준 |
| `CAPABILITY_RECORDS` | 설치 source에 대한 실제 `checked_capabilities`와 `validation_receipts`; 수치 기록의 존재로 채우지 않음 |

제안 `install_reviewed_calibration_bundle(...)`은 같은 원문을 다시 읽어 후보 재계산 결과와 정확히 비교하고 기존 `authorize_intent()`로 **그 원본 검토와 설치 대상 bytes에 대한 명시 승인**을 받는다. 입력 JSON의 `physical_review_complete` 같은 bool을 authority로 읽지 않는다. 승인 전에는 `installation_review_required`이고 registry 변경이 없다. 추가 semantic 기록의 원본 native request/UI/artifact도 그 exact review에 포함해야 하며 단순히 `record_candidate()`를 호출했다는 이유로 승인할 수 없다.

승인 후에만 `_installation_payload()`가 검토된 evidence ID를 부여하고 최종 coordinate/config ID 및 `linear_rule.measurement_profiles`를 일치시킨다. 최종 flags는 이 실제 원본 검토의 결과이며 수치 함수의 출력이 아니다. 원본 자료가 없거나 독립성이 확인되지 않았다면 이 설치 승인을 하지 않는다.

생성 파일 이름은 양쪽 모두 **`shared/installed_physical_calibration.py`**다. embedded MD에서 server namespace가 없으므로 파일은 `from .build_qualification import InstalledBuildContract`를 사용한다. 기존 `shared/build_qualification.py::installed_build_contracts()`가 이 module의 `BUILD_RECORDS`를 기존 tuple에 합산하도록 통합 patch가 연결한다. server/native는 이 module과 실제 producer/consumer 코드까지 기존 source-pair/hash 대상에 포함한다. `build_qualification.py` bytes만 맞고 generated module이 다른 상태를 허용하지 않는다.

제안 함수의 반환 `paired_source_staged`는 설치 파일을 staging에 썼다는 뜻이다. 기존 paired installer 활성화와 runtime 재시작/선택이 끝나야 record가 실제 registry에 들어간다. `runtime_registration_performed=False`를 이 단계에서 유지한다. source version이 달라졌다면 기존 기록에 버전 문자열만 덮어쓰지 않고 변경된 해석 코드에 맞는 원본 검토 범위를 정한다.

## 4. 생성 의상의 native target와 실제 joint OBJ 연결

설치 route는 `bridge.observation_adapters['native_garment_routes_v1']`로 등록한다. 기존 factory의 빈 기본값에 의존하지 않는다. 제안 `production_route.build_production_routes(bridge, installed_bundle=...)`는 위 `build_measurement_factory()`를 실제 `InstalledNativeGarmentRoute`에 넣는다.

`load_installed_calibration(session, configs, installed_bundle)`은 session의 실제 executable/build/ABI/runtime signatures와 `source_contract()`로 unit/UV record를 선택한다. candidate marker, 다른 profile digest, physical/axis 원본이 없는 coordinate source를 거절한다. `unit_binding`도 기존 `validate_unit_binding()`으로 검사한다.

`bind_measurement_after_targets()`의 native→scope 생산 방법은 다음과 같다.

1. 실제 current pattern/avatar catalog를 읽는다. 현재 구현은 1개 avatar, 1..256개의 고유 native pattern 이름, resolved catalog를 요구한다. 전체 native pattern과 이번에 만든 `context.indices`의 대상들을 구분한다.
2. 같은 approved joint profile로 baseline OBJ를 export한다. 실제 scope별 original vertex index가 겹치지 않는지 검사한다.
3. 각 native pattern에 대해 `GetPatternPieceName(index)` → `SetPatternPieceName(index, deterministic_nonce)` → 이름 getter → joint export를 별도 owned stage에서 실행한다.
4. before/after의 모든 triangle face-corner geometry/UV/normal과 cyclic winding을 비교한다. 정확히 한 old scope가 없어지고 한 new scope가 생기며 그 mesh만 같은 경우 native index와 old scope를 대응시킨다. OBJ가 prefix/suffix를 붙일 수 있으므로 label 문자열이 nonce와 문자 그대로 같다고 가정하지 않는다.
5. 원래 이름 setter/getter → restored joint export를 관측하고 원래 scope와 geometry가 복원됐는지 검사한다. 모든 native pattern을 대응시킨 후, 실제 catalog가 avatar 1개였고 남은 scope도 1개인 경우 그 scope를 avatar로 연결한다.

이 단계의 실제 SDK는 이미 존재하는 `GetPatternPieceName`, `SetPatternPieceName`, `ExportOBJW`다. 전체 operation과 호출 수는 batch approval/budget에 미리 포함한다. unknown setter/export 상태에서 `finally`가 blindly restore하거나 이어서 다음 mutation을 하지 않는다. 원본 stage journal을 관측하여 복구 여부를 결정한다.

production 콜백은 이 실험을 반복하지 않는다. 각 quality sample 전에 `prepare_measurement_observation()`이 실제 current catalog/document_instance와 기존 causal binding을 비교하고 `thin_unwelded_measurement_v2` source를 갱신한다. 같은 profile의 한 joint artifact에서 garment/avatar를 분리하므로 collision 평가는 같은 serialized geometry를 사용한다. 이것은 live simulation의 atomic native snapshot 또는 remesh lineage를 새로 증명하지 않는다.

그 뒤 기존 `attach_installed_uv_source(session, measurement, plan, context)`가 현재 exact-build UV record를 같은 session의 `NativeContourUVQualificationSource`에 설치한다. 이후 현재 OBJ마다 native contour, 원본 line-length readback, installed linear_rule과 실제 face corners를 다시 대조한다. 생성 target이 바뀌면 과거 target binding을 재사용하지 않는다.

## 5. grain, arrangement, strengthen의 실제 source 생산과 소비

### 5.1 grain convention

실제 호출은 `SetPatternPieceGrainDirection(int, float) -> None`, `GetPatternPieceGrainDirection(int) -> float`다. 비대칭 calibration panel에 서로 다른 비직각 각도와 관측한 정규화 구간을 넘는 각도를 넣고, getter scalar와 실제 화면의 grain 방향/화살표를 함께 보존한다. 방향이 양끝 없는 선으로만 보이면 `directed=False`이며 180도 ambiguity를 임의로 없애지 않는다.

`grain_vector_from_captured_pixels()`는 실제 screenshot의 native corner 대응 4개 이상에서 3개로 viewport affine을 구하고 나머지 corner를 검사한 뒤, grain line 두 점을 native 2D frame으로 변환한다. screen Y 방향이나 pixel/mm를 가정하지 않는다. `grain_basis_candidate()`는 period 180/360과 회전 부호를 모두 비교하고 유일한 convention만 산출한다.

기존 `NativeAngleBasis`가 요구하는 calibration은 `zero_axis`, `positive_rotation`, `period_degrees`, `tolerance_degrees <= 0.001`, 문자열 `validation_receipts`다. **일반 screenshot만으로 0.001도 정확도가 확보된다고 주장하지 않는다.** 실제 numeric angle control 또는 그 오차를 만족하는 독립 방향 관측이 있어야 한다. 픽셀 선택 오차가 그보다 크면 screenshot은 방향 식별 참고 자료까지만 쓰고 후보는 거절한다. 정확도가 부족할 때 정규축에 임의로 snap해서 통과시키지 않는다.

`record_candidate('native_grainline_angle', result['calibration'], ...)`에 unit·grain consumer가 쓰는 실제 runtime signature 집합을 넣고 설치 review로 보낸다. 제안 `grainline()`은 그 record로 `_angle()`을 계산하고 setter/getter 후 `_observed_vector()`와 요청 벡터의 실제 각도 잔차를 검사한다. getter raw와 `{native_return, postcondition}` 두 NativeSession 반환형은 `_native_return()`으로 정규화하되 원문 receipt는 보존한다.

### 5.2 arrangement frame과 실제 위치

현재 native 호출은 `GetAvatarCount`, `GetAvatarNameList`, `GetAvatarProperties`, `GetArrangementList`, `GetArrangementOfPattern`, `SetArrangement`, `SetArrangementOrientation`, `SetArrangementPosition`, `SetArrangementShapeStyle`, `SetPatternLayer`, `GetPatternLayer`다. 구현에 없는 XYZ transform API를 발명하지 않는다.

측정 방법은 선택한 avatar/arrangement에 비대칭 probe를 두고 실제 integer native offset 4개 이상의 noncoplanar fit와 별도 holdout을 관측하는 것이다. 각 관측 origin은 요청 target이 아니라 같은 OBJ의 UV/material correspondence에서 복원한 실제 배치 frame의 origin이다. `arrangement_basis_candidate()`가 scale·translation·orthonormal axes를 산출한다. orientation은 별도 실제 Set/Get/OBJ 방향 실험으로 grain과 같은 부호/주기 알고리즘을 적용한다. `arrangement_record_calibration()`은 이를 기존 `placement_values()`가 쓰는 inverse setter mapping으로 바꾼다.

최종 `arrangement_metadata_basis` calibration 필드는 `mm_per_native_offset`, `orientation_zero_degrees`, `orientation_sign`, `orientation_period_degrees`, 실제 receipts다. avatar별 `LANDMARK_TEMPLATES`는 원본 asset hash, 실제 properties/catalog hash, 다음 landmark 행을 보존한다.

```text
position_mm, world_axes[3][3], offset_to_native[3][3],
arrangement_index, arrangement_name, shape, validation_receipts
```

이 구현에서 landmark local frame을 실제 관측된 native offset axes로 정의한 경우 `offset_to_native=I`다. 별도 anatomical axes A를 사용한다면 실제 native axes N에 대해 `NᵀA`를 계산해야 한다. world transform을 이유 없이 transpose해서 넣지 않는다.

`current_landmark_frame()`은 실행 시 current signed source scope, 실제 avatar import binding, 현재 catalog/properties를 읽어 기존 `InstalledLandmarkFrame`을 만든다. 과거 calibration 문서 epoch를 static template에서 복사하지 않는다. `generated_acquisition.current_avatar_observation()`의 source_sha256/avatar_ref/document_id/source_receipts를 실제 template과 대조한다.

현재 제안의 concrete placement projection은 **Flat, local Z rotation**이다. `ARRANGEMENT_PROJECTION[avatar_ref]`에는 독립 probe로 관측한 `mode='rigid_flat_material_frame'`, `pivot_rule`, `rest_axes_in_landmark[3][2]`, `tolerance_mm`, 원본 receipts를 넣는다. pivot은 `bounding_box_center` 또는 `area_centroid` 중 실제 호스트 결과를 fit/holdout으로 구별한 값이다. 둘 다 가능한 대칭 panel만으로 정하지 않는다.

제안 `arrange()`는 mutation 전에 installed descriptor, Flat shape 및 기존 `placement_values()`의 representability/회전축 제약을 확인한다. 그다음 실제 setter/getter metadata를 확인하고 simulation 전 joint OBJ를 관측한다. UV rest로 native material 좌표를 얻고 **모든 face corner**의 예상 world 좌표와 실제 world 좌표를 비교한다. concave outline의 centroid에 실제 cloth sample이 있다고 가정하지 않는다. receipt에는 검사 corner 수·최대 mm 잔차·최대 12개 상세 예와 artifact/sample ID를 남겨 원본을 재계산할 수 있게 한다.

### 5.3 boolean strengthen/release

공식 manifest의 `SetPatternStrengthen(_patternIndex: int, _bStrengthen: bool) -> None`과 `GetPatternPieceSolidifyStrengthen(...) -> float`는 다른 property다. 후자를 boolean getter로 쓰지 않는다.

같은 실제 panel의 `GetPatternInputInformation(index)` JSON을 false 상태, 알려진 `SetPatternStrengthen(index, True)` 후, false로 복원한 후 각각 읽는다. `boolean_property_descriptor()`는 실제 존재하는 JSON leaf 중 False→True→False가 된 유일한 path를 찾는다. UI의 실제 Strengthen 상태와도 대조하고 다른 panel에서 같은 path/typed literal을 holdout으로 확인한다. 결과를 다음 형태로 source에 설치한다.

```text
PHASE_DESCRIPTORS['strengthen_boolean'] = {
  read_operation: {module:'pattern_api', function:'GetPatternInputInformation',
                   args:['$pattern_index']},
  path: 실제 존재하는 key/index 배열,
  false_value: 실제 typed literal,
  true_value: 실제 typed literal,
  validation_receipts: 원본 실험,
  holdout_validation_receipts: 별도 panel 원본
}
```

실제 JSON에 그 property가 없으면 이 native descriptor 경로는 아직 가용하지 않다. 확보 경로는 실제 UIA catalog에서 Strengthen의 ToggleState/표시 control을 확인하거나, 원본 UI screenshot의 상태 표시와 그 상태에서 실제 cloth 반응을 기록하는 것이다. UI-only 경로를 자동 production readback에 쓰려면 기존 UI parent-owned read stage가 control identity/PID/document scope를 함께 보존하고 finalizer에서 그 원문을 재인증하도록 구체 consumer를 추가해야 한다. 현재 제안은 이 consumer를 구현했다고 표시하지 않으며, descriptor 없는 `release_strengthen()`은 성공을 반환하지 않는다. 문자열로만 노출되는 property라면 관측한 exact literal 및 별도 holdout에 맞춰 descriptor parser를 확장한다.

## 6. simulation, particle distance, native cloth 좌표의 별도 실험

2D pattern mm record는 아래 세 feature의 단위·실행·lineage를 대신하지 않는다.

| feature / 제안 계산 함수 | 실제 수집 operation와 자료 | 설치 필드 / 제한 |
|---|---|---|
| `garment_simulation_control_v1` / `simulation_control_candidate()` | `GetSimulationQuality() -> Tuple[int,int]`, `SetSimulationQuality(int,int) -> None`, `Simulate(int) -> bool`. 실제 CPU pair의 set/get과 finite step 반환·기존 postcondition 원본 | `execution_model='synchronous_bounded_cpu_chunks'`, 양의 `max_call_steps`, 실제 `quality_pairs=[[quality,0],...]`, `validation_receipts` |
| `particle_distance_unit_v1` / `particle_distance_candidate()` | `SetParticleDistanceOfPattern(int,float)`, `GetParticleDistanceOfPattern(int)`. **particle-distance property 자체 UI 단위**의 actual 값과 실제 remesh OBJ hash/vertex count/receipt, 4~32개 sample | `mm_per_native_particle_unit`, 실제 값, fit/holdout, 잔차, receipts. 2D 단위를 복사하거나 평균 mesh edge 길이를 PD라고 보지 않음 |
| `cloth_position_mapping_v1` / `cloth_position_mapping_candidate()` | `GetClothPositions(List[float]) -> None`의 **변경된 output argument** flat xyz, 독립 labelled noncoplanar cloth landmarks와 같은 정지 조건의 actual exported mm positions | 실제 scale/axes/translation, layout/holdouts/receipts. `native_persistent_vertex_ids_verified=False`, `native_atomic_capture_verified=False` |

CPU control은 기존 binding의 `BooleanSuccess/fixed_steps_completed/max_call_steps`, `VoidReadback/cpu_simulation_quality_matches`까지 확인한다. 함수 존재나 `Simulate` True만으로 synchronous step 의미를 새로 주장하지 않는다. `SIMULATION` table의 quality_pair/chunk_steps/max_steps와 convergence(minimum_interval_seconds, displacement_mm, metric_deltas, consecutive)는 이 실제 bound 안에서 정한다. 부모의 `simulation_completion` consumer가 위 exact record를 선택하도록 연결한다.

particle-distance experiment는 서로 다른 실제 설정에서 getter/UI와 remesh 결과를 함께 남긴다. 이것은 **그 property가 의미하는 단위**를 확인하는 것이며 예상 edge 개수 공식을 qualification으로 쓰지 않는다. 실제 출력 mesh는 remesh가 관측됐다는 별도 자료다.

cloth-position API의 반환은 None이므로 flat list가 채워진 **원래 argument**를 host adapter가 보존해야 한다. 현재 raw buffer index에는 persistent native vertex ID가 없다. correspondence는 asymmetry가 있는 서로 다른 3D 위치의 label 최소 5개(4 fit+holdout)로 만든다. 단일 평면 panel로 full 3D axes를 fit하지 않는다. 제안 함수는 최대 600,000 floats/200,000 points와 64개 labelled points로 제한한다. getter와 export를 연속 호출했더라도 그 사실만으로 native atomic sample을 발급하지 않는다.

## 7. avatar·finalizer·seam과 품질 계산의 입력

acquisition의 첫 concrete 경로는 승인된 실제 OBJ avatar asset이다. 원본 hash/profile에 묶인 import와 실제 avatar-only export를 수행하고, 원본 landmark binding을 export triangle에 유일하게 대응시킨 뒤 `landmarks_from_bound_mesh(mesh, bindings, coordinates=installed_bundle.COORDINATES)`를 호출한다. helper는 실제 artifact hash, 존재하는 triangle의 vertex index, nonnegative barycentric weight 합 1, 원본 receipts를 검사하여 mm 위치를 반환한다. 원본 asset index가 export에서도 같다고 가정하지 않는다.

최종 reopening 후에는 `rebuild_finalizer_measurement(sample_evidence=..., selection_evidence=..., current_catalog=..., coordinates=..., indices=..., expected_panels=..., avatar_ref=..., source_receipts=...)`가 **이미 인증된** actual joint OBJ와 현재 catalog로 artifact-v2 observation을 재구성한다. 재구성 함수 자체가 receipt 서명을 대신하지 않으며 generated finalizer provider가 원문을 먼저 검증한다. finalizer 안에서는 selection rename 실험을 다시 하지 않는다.

`attach_finalizer_uv_rest()`의 각 panel 입력은 `native_name`, `raw_pattern_input`, `raw_line_lengths`, `raw_child_line_lengths`, `raw_grain_angle`, 원본 receipts다. 기대 path는 기존 `garment_rest._source_paths(recipe.pattern)`에서 얻는다. 기존 `parse_linear_native_contour`, `current_uv_geometry_candidate`, `CalibratedLinearRule`, `map_uv_panel`, `_observed_vector`를 사용해 같은 artifact의 rest/grain을 만든다.

actual `NativeObjGeometryObserver._scope`에는 document_instance와 correspondence_generation이 있지만 native `document_epoch`/`mesh_epoch`는 없다. 이 제안은 없는 epoch를 만들어 넣지 않는다. artifact sample ID를 보존하고 `serialized_artifact_geometry` 범위에서 평가한다. finalizer의 seam adapter는 별도 v2 branch에서 같은 artifact/source identity와 UV material arc parameter로 actual boundary chain을 구성해 seam gap을 계산한다. 기존 native-epoch v1 branch와 혼합하지 않는다.

grain/arrangement feature receipt는 `generated_observation_provider.feature_requirements(plan)`의 실제 digest를 사용한다. grain/notches는 `plan.spec.panels`, pattern/seam은 measurement-adjusted recipe에서 오므로 별도 사본으로 요구사항을 다시 만들지 않는다. context receipt에는 state, requirements_sha256, source_request_ids, observed_projection을 넣고 finalizer가 현재 getter/mesh와 대조한다.

## 8. 현재 제한과 요구를 유지한 확장 구현 위치

아래 요구를 버리거나 기본값으로 약화하지 않는다. 현재 prepared concrete 경로가 지원하지 않는 경우 시작 전에 정확한 자료/adapter 요구를 반환하고, 해당 확장은 다음 위치에서 구현한다.

| 요구 | 구체 확장과 입력·알고리즘·호출 시점 |
|---|---|
| Curved arrangement | 실제 해당 arrangement/shape에서 비대칭 native material grid를 배치하고 joint OBJ+UV rest로 `(u,v)→world` 표면 sample을 수집한다. offset/angle마다 실제 sample과 holdout을 보존한다. `ARRANGEMENT_PROJECTION`을 관측한 piecewise surface 및 유효 domain으로 확장하고 `_placement_projection()`이 삼각형 barycentric 보간과 모든 actual corners의 잔차를 검사하도록 구현한다. 임의 위치로 일반화하려면 실제 parameter화의 holdout이 필요하다. 현재는 mutation 전 `ARRANGEMENT_REQUIRED_INPUT: measured Curved surface grid and setter mapping`으로 중단한다. |
| arbitrary XYZ rotation | 현재 `placement_values()`에는 local Z native 의미만 있다. pinned manifest/actual runtime에서 추가로 확인되는 실제 transform operation 또는 실제 UI rotation control을 owned stage로 추가하고 3개 축의 독립 비직각 실험으로 회전 순서·부호·단위를 fit한다. 현재 실제 API 근거 없이 `SetRotationXYZ` 같은 함수를 만들지 않는다. 그 operation/descriptor가 확보되기 전 X/Y 요청은 기존 unsupported 오류로 보존한다. |
| curved outlines / holes / multiple UV islands | actual `GetPatternInputInformation`의 실제 segment type/control points/hole order를 보존하는 parser를 `parse_linear_native_contour` 옆에 추가한다. 실제 curve evaluator와 원본 arc parameter를 사용해 chord error가 tolerance 이하가 될 때까지 적응 분할한다. 각 loop winding/containment와 각 UV island topology를 보존하고 원본 curve까지 distance 검사를 한다. UV source는 loop별 bijection, seam edge pairing, interior coverage 및 ambiguity를 검사한 뒤 `map_uv_panel` consumer와 seam chain에 전달한다. 현재 straight single-loop parser로 곡선을 평탄화하지 않는다. |
| 한 native panel의 여러 OBJ scope / 여러 avatar | `_causal_scope`가 단일 scope 대신 **그 한 native mutation에 반응한 scope 집합**을 대응하도록 확장하고 face-corner soup 전체의 보존 및 다른 target 불변을 검사한다. 역할 partition은 scope 집합을 하나의 native ref에 묶는다. avatar별 대응은 frozen asset import/source hash와 실제 selective export 또는 실제로 관측한 고유 asset topology를 사용하고 각 scope를 유일하게 분리한다. 남은 모든 scope를 한 avatar로 몰지 않는다. |
| native live repair / remesh lineage | 실제 host가 제공하는 같은 simulation sample/vertex correspondence의 원본이 있어야 한다. `GetClothPositions` flat buffer나 한 OBJ hash로 persistent native lineage를 발급하지 않는다. 제공 가능한 실제 getter/host source를 명시한 adapter와 native atomic identity를 별도로 추가한다. 현재 fresh candidate 재생성은 root의 owned recipe 경로로 분리하고, 원래 사용자 scene을 live repair했다고 표시하지 않는다. |
| 현재 coordinate consumer의 비영 translation/일반 orthonormal frame | 실제 independent fit의 translation을 보존하고 `canonical_vertices` 및 downstream export/finalizer에 같은 transform 식을 적용하는 consumer 확장이 필요하다. source/schema 변경안으로 명시적으로 적용한다. 이번 후보가 지원하지 않는 수치를 0 또는 signed permutation으로 강제하지 않는다. |

## 9. 실행 여부와 근거

이 문서는 source와 직접 연결된 준비 코드의 설계다. 이 담당 작업에서는 테스트, MD/Windows 실행, 실제 UI 측정, source 설치, git push를 실행하지 않았다. 부모 통합 작업의 제한된 문법/patch 확인 결과는 package의 최종 안내에서 따로 기록한다. 실제 `.237` 값, UIA control 노출, numeric precision, grain/arrangement convention, boolean strengthen property는 현재 이 환경에서 관측하지 않았다.

코드 근거는 모두 고정 HEAD의 다음 파일이다.

- [calibration_completion.py](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/calibration_completion.py): original reauthentication, independent readings, 실제 numeric producer, 설치 후보와 UV attach.
- [calibration_reference.py](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/calibration_reference.py): target source와 role별 original export pairing.
- [shared/build_qualification.py](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/shared/build_qualification.py): exact registry/record/source binding.
- [host_uv_qualification.py](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/host_uv_qualification.py), [garment_observation.py](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/garment_observation.py): actual current UV/measurement consumers.
- [shared/native_grainline.py](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/shared/native_grainline.py), [shared/native_semantic_arrangement.py](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/shared/native_semantic_arrangement.py): 실제 semantic signature/calibration/frame/placement 계약.
- [simulation_geometry.py](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/simulation_geometry.py), [garment_uv_rest.py](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/137431e7efb9a5ce55d50d0724560c28587603ce/src/marvd_mcp/garment_uv_rest.py): actual artifact scope/UV material geometry.

독립 UI 기능을 사용할 위치의 공식 문서는 [Unit 설정](https://www.marvelousdesigner.com/en-gb/manuals/articles/47358169509273), [2D Line Length/Angle 표시](https://www.marvelousdesigner.com/en-ie/manuals/articles/47358205499033), [Avatar Linear/Height Measure](https://www.marvelousdesigner.com/en-gb/manuals/articles/47358154578585), [UV Editor](https://www.marvelousdesigner.com/en-ca/manuals/articles/47358198817689)다. 공식 기능 존재는 현재 설치 빌드의 실제 UIA selector나 정밀도를 증명하지 않는다. 실제 값은 위 capture 경로와 원본 설치 검토에서 확보한다.

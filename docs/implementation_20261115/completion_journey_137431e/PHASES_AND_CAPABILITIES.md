# 생성·교정·납품 단계별 구현 계약

기준 source: `137431e7efb9a5ce55d50d0724560c28587603ce`. 아래 코드는 이 디렉터리의 **적용 전 제안**이다. 실제 MD 관측값, 설치 record, 실행 결과를 예시 숫자로 채우지 않는다.

## 1. 입력부터 최종 출력까지

| 입력/요구 | 준비·실행 함수 | 실제 확인값과 다음 단계 |
|---|---|---|
| `execution_scope` | `generated_preparation.freeze_preparation_anchor`, 실제 worker acquisition, `generated_scope_for` | 원래 문서와 별도 process/출력 root, signed launch/process/초기 문서 관측. 기존 문서를 생성 전용 scope로 자동 변환하지 않는다. |
| avatar·measurement bindings | `current_avatar_observation`, 기존 `compile_garment_spec` | 해시가 고정된 avatar import/export, 실제 mm 측정과 landmark; `value × ratio + ease_mm`, scale bounds와 원래 tolerance 유지. |
| line·internal line | 기존 `RecipeRunner.create_patterns` / `bind_patterns` | 실제 count/index/name/점/길이 getter. 작업 전 index를 생성 후 index로 재사용하지 않는다. |
| cubic | 기존 `compile_pattern(... approximation_tolerance_mm=...)` | 사용자가 승인한 recipe의 명시적 근사 오차 안에서 분할. `semantic_edges`로 원래 edge 의미를 보존한다. 근사 허용치가 없는 exact cubic을 straight 경로로 바꾸지 않는다. |
| `host_sampled` | `sampled_design_input.lower_sampled_design` | 해시로 고정한 `declared_polyline_mm_v1` 파일을 batch 승인 **전에** 해석. 길이 비율로 seam 양쪽을 함께 분할하고 notch/opening/seam fold까지 변환한다. source asset 없이 endpoints만으로 곡선을 추측하지 않는다. |
| source dimensions·openings | 기존 `compile_garment_spec` | width/height, source constraints, 열린 구간과 seam overlap. 원래 목표 치수나 opening을 품질 통과 목적으로 변경하지 않는다. |
| grain | `semantic_phase_handlers.grainline` | exact-build `native_grainline_angle`, 실제 Set/Get, 독립적으로 교정한 zero/sign/period에서 역변환한 vector. |
| material·physics·appearance·texture | `execute_program`, 아래 material descriptor | actual fabric load/assignment/property/slot bytes. material asset 경로 또는 이름만 같다는 이유로 내부 physics/texture를 동일하다고 하지 않는다. |
| notch·dart·placement/internal kind | `execute_program`, native JSON descriptor | 실제 export JSON의 식별된 shape/line/field를 수정하고 실제 재가져오기 후 getter/JSON을 비교한다. unknown 필드는 보존한다. |
| internal/seam folds | `execute_program`, atomic import route | `FoldData`의 실제 형식, 해당 native ShapeID/LineID와 seam pair. 입력 float를 임의로 `int()` 변환해 통과시키지 않는다. |
| seam·partial interval·ease/gather | 기존 RecipeRunner/sewing contract 또는 qualified atomic JSON program | 실제 relation graph, 두 endpoint, interval, direction, mismatch policy 및 중복 정책을 비교. atomic importer는 target graph 전체를 한 번에 쓰고 이후 재바인딩한다. |
| arrangement·layer·strengthen | `semantic_phase_handlers.arrange/release_strengthen` | current avatar/catalog로 만든 frame, 실제 setter/getter, actual joint OBJ의 material point 위치. release는 bool property의 실제 readback이 있어야 한다. |
| rest/UV·current selection | `bind_measurement_after_targets`, `prepare_measurement_observation` | 실제 pattern rename 전후의 joint OBJ face-corner 변화로 target scope를 증명하고 원래 이름을 복구·확인. callback 안에서는 mutation/export를 하지 않는다. |
| simulation·convergence | `simulation_completion.simulate_generated` | 고정된 CPU quality pair, 실제 완료 step 수, 동일 material coordinate의 시간 순서 위치와 원래 quality metrics. 단순 `Simulate=True`는 수렴 판정이 아니다. |
| candidate physical quality | `candidate_quality` | 원래 quality profile과 마지막 실제 sample, 실제 convergence가 모두 통과. 이 단계는 최종 메시 품질 합격을 뜻하지 않는다. |
| editable candidate | `capture_generated_feature_baseline` → `candidate_seal` | actual feature graph/UV sample을 저장하고 `ExportZPrjW`의 signed artifact를 봉인한다. status는 `generated_candidate_sealed`, delivery는 `pending`. |
| independent reopen | concrete finalizer provider | 별도 owned worker에 봉인 ZPRJ를 복사·재가져오기. 실제 native semantics/관측 sample을 생성 당시 요구와 비교한다. |
| retopology·skinning | `generated_mesh_worker`와 derived delivery source | 원본 editable ZPRJ는 유지하고 파생 메시를 처리. surface deviation/UV/material 전달, rig/weights/pose sample, 요청 형식 reimport를 실제 파일로 검증한다. |
| all requested formats·consumer | finalizer delivery + `generated_consumer_sources` | OBJ/FBX/USD/glTF 각각의 실제 산출 파일, dependency hashes, consumer original response. required consumer를 optional로 바꾸지 않는다. |
| final result·resume | final evidence authentication / patch 01 | 모든 요청 출력의 manifest와 원래 request/consumer 기록을 다시 연결한다. 정상 parent settlement 직후 crash도 원래 결과만으로 child를 정산한다. |

세부 생성·측정 source는 [CALIBRATION_AND_MEASUREMENT.md](CALIBRATION_AND_MEASUREMENT.md), 런타임 운용은 [AUTOMATION_JOURNEY.md](AUTOMATION_JOURNEY.md), 재개방·파생 메시·최종 검증은 [FINALIZER_AND_CONSUMER.md](FINALIZER_AND_CONSUMER.md)를 따른다.

## 2. candidate 단계와 최종 완료의 분리

`04_candidate_phases_and_simulation.patch`는 생성 전용 plan의 마지막 두 단계를 `candidate_quality`, `candidate_seal`로 바꾼다. 생성 시점에 모든 소비자 출력까지 이미 완료돼야 finalizer를 호출할 수 있었던 순환 의존을 제거한다.

이때 다음 항목은 계속 원래 batch에 고정된다: `quality_profile_json`, `output_profile_sha256`, requested formats, mesh quality, retopology, skinned, editable project, consumer. 생성 후 이를 덜 엄격한 profile로 교체하지 않는다. candidate verifier는 ZPRJ의 실제 signed artifact와 생성 parent의 원본 record/result, 실제 수렴 기록을 요구한다. finalizer만 모든 최종 산출물의 통과를 보고할 수 있다.

`broker/worker.classify_job_result`의 신규 분기는 `success_scope`, `candidate_state`, pending delivery, `production_ready=False`, `editable_project_verified=False`, native mutation evidence, passed postcondition을 함께 검사한다. 새 status 문자열 하나로 production completion을 만들지 않는다.

기존 일반 garment compiler에는 빠져 있던 `skinning` phase도 추가한다. 생성 전용 route에서는 실제 skinning이 finalizer 파생 출력 단계에 있으며, candidate에 rig 검증을 했다고 쓰지 않는다.

## 3. 실제 설치 bundle의 필드

`installed_generated_bundle.GENERATED_BUNDLE`은 다음 필드를 가진 **설치된 Python 객체**다. tool payload나 사용자 JSON을 import하여 만들지 않는다. calibration source는 server/shared와 MD/shared에 동일 바이트로 설치한다.

| 필드 | 값과 생성 위치 |
|---|---|
| `BUNDLE_ID`, `SOURCE_EVIDENCE` | 설치 payload digest, 실제 원본 request/receipt/UI/asset/source hash. `calibration_journey`가 원본을 재인증하고 설치용 source를 생성한다. |
| `BUILD_RECORDS` | `InstalledBuildContract` tuples. executable hash/build/Python ABI/dispatcher/source version/signatures까지 일치해야 선택된다. |
| `MEASUREMENT_CONFIGS`, `COORDINATES` | 현재 joint OBJ profile, independently measured units/axes, UV rule의 동일 profile digest. |
| `SIMULATION` | 아래의 finite trajectory 설정. threshold는 승인된 profile/수렴 요구에서 가져온다. |
| `PRODUCTION_ROUTES` | `profile_id -> {recipe_profile_id, capability_ids, output_profile_ids, quality_profile_ids}`. `production_route.build_production_routes`가 실제 클래스를 생성한다. |
| `PROFILE_DIGESTS` | paired runtime에 실제 설치된 recipe/export/consumer profile bytes의 digest. |
| `GEOMETRY_OBSERVER_SETTINGS` | 실제 recipe의 `tolerance_mm`, `max_edges`, `max_seams`, 관측용 output subdirectory. |
| `CAPABILITY_RECORDS` | semantic capability → exact build feature/signature pairs/필요 program IDs. 각 record의 `checked_capabilities`와 actual effect receipts가 일치해야 available 상태를 만든다. |
| `AVATAR_PROFILES` | 실제 ImportOBJW/ExportOBJW option, avatar coordinates, 현재 asset hash와 대응하는 landmark/measurement source. |
| `LANDMARK_TEMPLATES`, `ARRANGEMENT_PROJECTION` | 실제 current source로 scope를 채울 frame template, measured pivot/axes/scale 및 actual material point projection rule. |
| `PHASE_DESCRIPTORS` | boolean strengthen 등 실제 native property의 typed path. 이름이 비슷한 다른 getter로 대신하지 않는다. |
| `PHASE_PROGRAMS`, `FEATURE_PROGRAM_IDS` | 아래 finite interpreter의 실제 measured operation/readback descriptor. Python callback을 나중에 작성해야 하는 빈 interface가 아니다. |

`CAPABILITY_RECORDS`에는 요청된 features만 넣는 것이 아니라 해당 route가 제공한다고 선언하는 기능의 근거를 넣는다. 예: `authoring.generated_candidate`, patterns/bind/grainline/materials/arrange/simulation/rest_capture, 사용한 internal kind/texture/fold/sewing 기능, 실제 required `quality.metric.*`/`quality.output.*`, export 및 consumer capability. 하나의 2D mm record를 3D·UV·PD·rig의 근거로 재사용하지 않는다.

새 feature record에 기존 source가 없으면 설치 단계의 `required_input`에 정확한 experiment와 artifact를 표시한다. 단순히 `available`, `qualified`, `verified`를 true로 적어 채우는 방식은 이 schema에 포함되지 않는다.

## 4. material·notch·fold 프로그램: 데이터 수집부터 실행까지

### 공통 코드

`feature_program_builder.build_feature_program_candidate`는 실제 parent job의 signed request/receipt를 읽고, 실제 호출 argument에서 관측된 자리만 typed `$value` parameter로 바꾼다. 실행 이름·module·capability·권한 필드는 parameter로 바꾸지 못한다. 프로그램 hash와 측정된 입력 domain은 build record에 묶는다. 새로운 수치 변환을 추정할 때만 그 식을 식별하고 확인하는 데 필요한 독립 관측점을 확보하며, 이미 충분한 source를 반복 수집하지 않는다.

`qualified_phase_program.execute_program`은 `api`, `native_json`, `edit_json`, `write_json`, `assert`, `project` 6개 opcode만 실행한다. 모든 native call은 현재 writer와 `NativeGarmentStages`, 같은 parent native budget을 사용한다. `assert.actual`과 최종 `project`는 실제 native 값에서 유래해야 한다. 입력 요구를 결과 projection으로 복사한 것은 native evidence로 인정하지 않는다.

`native_file` JSON은 ExportPatternJSON가 bool을 반환하더라도 해당 export **request의 artifact 경로·hash**로 읽는다. filename만 보고 다른 job의 JSON을 채택하지 않는다. `artifact_paths.before/after/source`는 코드가 현재 plan/phase/row에서 결정한 별도 경로다.

프로그램의 readback은 mutation result에 의존하지 않는 별도 read tail로 닫혀야 한다. 예를 들어 AddFabric이 반환한 예전 index만 기억하는 대신, 재개방 시에는 semantic panel→current fabric assignment→current fabric inventory를 읽어 property를 비교한다. `generated_readback_programs`가 이 경로를 frozen finalizer operations로 만든다.

### 소재 descriptor

1. 실제 `asset_path/sha256`의 ZFab를 별도 worker에 로드한다. actual AddFabricW return, GetFabricInfoW/GetFabricInformationW, native catalog와 field 타입을 함께 저장한다.
2. `required_physics`·`required_appearance` 각각을 실제 readback의 typed field path에 연결한다. asset 자체가 normative material 값의 원본이며, 이름이 같은 다른 material은 인정하지 않는다.
3. `face`는 실제 AssignFabricToPattern assignOption의 관측된 front/back/both/side 의미에 매핑한다. actual per-face readback을 포함한다. capability가 모든 면을 보장하지 못하면 그 입력을 실행 전에 표시한다.
4. albedo/roughness/normal/metallic/opacity/displacement의 getter 경로에서 실제 파일 byte hash를 읽고 입력 texture hash와 비교한다. color-space/tangent convention은 실제 material slot/source asset metadata와 consumer 결과로 확인한다.
5. setter가 없는 slot은 actual export JSON 또는 actual fabric archive의 관측된 schema에서 그 필드만 바꾸는 program으로 처리한다. 파일 포맷을 추측하지 않는다. source archive가 binary/불투명해 변경 규칙을 얻을 수 없다면 해당 asset은 필요한 texture를 포함한 원본 ZFab로 제공해야 한다. 이 조건을 launch 전에 수집한다.

### notch·internal kind·fold descriptor

1. 실제 단일 기준 panel에서 해당 UI 속성을 변경하고 전후 ExportPatternJSON 및 GetPatternInputInformation을 보관한다. 이미 같은 build/source의 충분한 기록이 있으면 재사용한다.
2. 차이가 나는 typed path를 native shape ID/line ID와 연결한다. 실제 명칭을 그대로 descriptor에 기록한다. `NotchList` 같은 존재가 확인되지 않은 field명을 만들어 넣지 않는다.
3. fold는 관측된 `FoldData.iAngle/iStrength` representation과 admissible 범위에서만 값을 쓴다. 요청 소수를 저장할 수 없는 integer field면 그 값을 반올림하지 않고 표현 불가능한 입력으로 구분한다.
4. `replace_fields`는 기존 값까지 일치하는 leaf만 바꾸고 unknown fields를 유지한다. 새 native entry는 실제 export가 만든 template 전체를 사용하며 ID 충돌과 대상 shape/line을 확인한다. 그 template을 만들어 내는 UI/native 작업은 설치 관측 단계에 지정한다.
5. atomic import 이후 actual target mapping·contour·seam·material·grain·notch·fold를 다시 읽는다. 이전 refs/rest/UV mapping은 폐기하고 `rebind_after_import`와 새 measurement factory를 사용한다.

### destructive import admission과 복구

`generated_feature_import.exact_import_scope`는 현재 approved generated parent, exact installed program hash, 실제 output file hash, 단일 ImportPatternJSON operation에만 적용한다. `05` patch는 기존 destructive label을 유지한 채 이 구체 경로를 추가한다. user document, CPX, JSON→CPX 변환, finalizer mutation으로 범위를 확장하지 않는다.

import 성공과 same-path 실제 관측이 확보된 뒤 기존 `record_document_transition('import_confirmed', ...)`로 generation을 진행한다. `generated_feature_imports`는 원래 native result와 before/after generation을 기록하고, 실제 재바인딩까지 끝나야 verified chain이 된다. timeout/unknown 시 restore나 import를 재실행하지 않는다. 해당 disposable candidate는 원래 batch disposition 정책으로 격리·종료한다.

## 5. 시뮬레이션 설정과 품질

새 exact-build feature `garment_simulation_control_v1`의 `calibration`은 다음을 요구한다.

```python
{
    "execution_model": "synchronous_bounded_cpu_chunks",
    "max_call_steps": measured_positive_integer,
    "quality_pairs": measured_cpu_pairs,  # actual [[quality, 0], ...]
    "validation_receipts": original_native_and_independent_sources,
}
```

`SIMULATION`은 `quality_pair`, `chunk_steps`, `max_steps`, `convergence`만 가진다. 각 chunk는 실제 binding의 max bound 이하이고 max_steps는 finite integer 배수다. convergence는 기존 `ConvergenceTracker`의 `minimum_interval_seconds`, `displacement_mm`, `metric_deltas`, `consecutive`이다. 값은 원래 요구에서 고정하며 “합격할 때까지” 바꾸지 않는다.

한 trajectory가 수렴하지 않거나 품질에 실패하면 원래 실제 실패를 남긴다. 다음 후보는 승인된 설계 범위의 다른 spec/설정이어야 하며, unknown 작업을 새 intent로 다시 수행하는 경로가 아니다. 기존 `budget.repairs`와 후보 수·native/time 예산을 존중한다. 같은 실패를 코드/입력/환경 변화 없이 재실행하지 않는다.

현 코드의 실제 source는 serialized artifact의 material displacement를 측정한다. native persistent vertex ID·atomic epoch·live repair authority가 없으면 해당 사실을 true로 만들지 않는다. particle distance 단위와 raw cloth coordinates는 별도 experiment/feature이며 이번 finite CPU trajectory는 이들을 필수 live-repair 근거로 사용하지 않는다.

## 6. 미관측 입력과 불가능한 요구의 처리

`required_input`은 **실행 전 한 묶음**으로 만들고 locator, 값의 의미/단위, 수집 함수, 소비 함수, 원래 intent를 함께 반환한다. API가 없거나 출력 format에 해당 정보를 담을 수 없는 요구는 input 부족과 구분한다.

| 조건 | 처리 |
|---|---|
| MD process·실제 license/session·avatar/소재/rig asset 없음 | 실제 설치/asset 입력을 요청한다. 실행·최종 품질 결과를 만들지 않는다. |
| current build가 JSON을 내보내지 않고 실제 seam endpoint/direction source도 없음 | exact supported backend를 launch/생성 전 확인한다. historical record의 build 이름을 바꾸지 않는다. 실제 지원 executable/source pair 또는 현재 SDK의 관계 자료가 필요하다. CPX binary grammar를 발명하지 않는다. |
| OBJ에 skin weights/armature까지 요구 | 표현 불가능한 조합을 알려 format 의미를 확정한다. `skinned=True`를 false로 바꾸거나 OBJ를 누락하지 않는다. |
| current placement descriptor가 Flat인데 Curved 또는 비표준 3축 회전이 필요 | 해당 actual surface/rotation descriptor 및 property operation을 먼저 지정한다. Flat/Z 회전 성공으로 대신하지 않는다. |
| endpoints와 sampling_adapter ID만 있고 curve 원본 없음 | source polyline 또는 원래 analytic curve asset을 받는다. `lower_sampled_design`의 declared polyline 경로는 이미 제공한다. |
| exact cubic/native curve semantics가 필수 | 명시적 근사 route를 선택하지 않는다. actual native curve codec·getter grammar가 포함된 build descriptor가 필요하다. 이 패키지는 그 source를 관측했다고 주장하지 않는다. |
| 기존 사용자 document 전체 보존 | generated route로 scope를 전환하지 않는다. `full_owned_document_roundtrip`의 추가 trim/graphic/colorway/hidden physical state 등을 모두 관측·재개방하는 별도 source가 필요하다. 새 의상 생성 route의 완료 증거를 여기에 재사용하지 않는다. |

위 항목은 “아무 source나 추가하면 됨”이라는 후속 과제가 아니다. 설치 전 입력의 정확한 형태와 실행 경계다. 실제 API/형식으로 표현할 수 없는 요구는 어떠한 코드 설계로도 완료했다고 보장하지 않는다.

## 7. 적용·확인 범위

설계 패키지를 적용할 때 `src`의 공개 status, 내부 policy/lineage, 신규 installed bundle/profile 변경이 포함된다. 현재 커밋은 해당 변경을 source에 실행하지 않는다. 파일별 적용 위치와 patch 순서는 [README.md](README.md)에 있다.

검증은 변경한 module의 L1 또는 해당 결함의 직접 L2/L3로 제한한다. 이 문서는 전체 테스트·E2E·벤치마크·CI 실행이나 반복 감사 단계를 추가하지 않는다. 실제 host 작업은 요청된 garment 결과에 필요한 관측·출력·소비자 검증이며, 기존 충분한 증거는 재사용한다.

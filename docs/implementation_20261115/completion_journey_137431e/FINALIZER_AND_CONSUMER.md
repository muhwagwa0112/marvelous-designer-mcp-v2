# 재개방·파생 메시·최종 파일 검증의 구현 계약

기준은 `137431e7efb9a5ce55d50d0724560c28587603ce`이다. 아래 구현은 적용 전 source이며 실제 MD/Blender 실행 결과가 아니다. 이 문서의 완료 조건은 [README](README.md)의 최종 delivery 조건과 같다. 여기서 확인하는 editable 보존 범위는 **이번 생성 작업이 요구한 기능과 해당 산출물의 geometry**다. 관측하지 못한 임의 사용자 프로젝트의 전체 hidden state를 보존했다고 주장하지 않는다.

## 1. 두 종류의 산출물과 종료 조건

| 산출물 | 생성 경로 | 최종 확인 |
|---|---|---|
| 편집 가능한 원본 ZPRJ | MD 생성 → 실제 수렴/필수 품질 → candidate seal | 다른 owned process의 실제 reopen, 원본 native 증거와 현재 패턴·seam·소재·grain·배치·요구 feature 비교 |
| 요청한 delivery mesh | reopen된 모델의 실제 관측 → 필요하면 derived retopology/skinning → 최종 format export | 최종 파일을 다시 import하여 geometry/UV/material/rig/pose 측정, 기존 profile 비교, 요청한 consumer의 실제 비교 |

후보에는 `generated_candidate_sealed`만 부여한다. `production_ready`, `editable_project_verified`와 최종 delivery verified는 뒤 단계의 원본 증거까지 충족할 때만 설정한다. 리토폴로지를 위해 선택된 ZPRJ를 `ConvertReplace`로 변형하지 않는다. 원본 editable 의미와 파생 delivery mesh의 적합성을 각각 실제 자료로 입증한다.

## 2. concrete finalizer source

[generated_observation_provider.py](proposals/generated_observation_provider.py)의 `ConcreteGeneratedObservationSource`를 실제 installed bundle에 등록한다. caller가 전달한 임의 callable이나 `verified` flag로 source를 대체하지 않는다.

| 함수 | 입력과 실제 작업 | 반환/보존 |
|---|---|---|
| `capture_generated_feature_baseline(context, plan, measurement=...)` | candidate 봉인 직전 실제 parent stage의 getter, graph, joint sample, rest/selection을 수집 | `context.record['generated_semantic_baseline']`, 원본 request ID·파일 hash·feature 요구 hash |
| `preflight(session, selection)` | selected candidate 원본, exact installed units/UV/grain/seam backend, finite read programs, frozen profile 확인 | prerequisite 관측만 반환; native reopen 완료로 표시하지 않음 |
| `semantic_operations(session, selection)` | 실제 getter만 finite target domain에 대해 미리 해석 | read-only exact operation 목록 |
| `observation_operations(session, selection)` | PatternJSON·joint OBJ 관측에 필요한 정확한 파일 경로와 export 옵션 생성 | 파일 쓰기로 명시한 별도 exact operation 목록 |
| `collect(session, stages, selection, reopened)` | 현재 native graph와 실제 joint sample, rest readbacks, feature read-tail 수집 | 같은 finalizer parent에 연결된 `ObservedSnapshot` |
| `delivery_adapters(...)` | 설치된 format별 inspector/consumer와 실제 output acquisition 함수 구성 | 기존 delivery 실행기가 소비하는 concrete adapters |
| `authenticate_collected(...)` | 원본 HMAC parent·native requests·파일·external responses를 다시 읽어 동일 projection 계산 | SDK 호출/새 export/새 consumer 실행 없이 기존 결과 재인증 |

`_ParentReads`는 실제 `NativeSession`, `NativeGarmentStages`, 활성 writer와 같은 budget을 빌린다. 별도 가짜 session/epoch/lease를 만들지 않는다. 원본 RecipeRunner의 호출이 stage journal 밖에 있었다는 이유로 이를 finalizer 권한으로 승격하지 않는다. baseline의 패턴·seam proof는 필요한 실제 getter를 현재 stage에 기록하여 구성한다.

### 패턴 주소가 reopen 후 바뀌는 경우

native index와 UUID가 동일하다고 가정하지 않는다. 실제 outline/input information, 이름, fabric, layer, grain, arrangement와 seam 관계로 가능한 대응을 계산한다. 대칭 패턴 때문에 대응이 여러 개이면 각 대응의 feature projection·패널 geometry·품질 결과가 모두 같아야 채택한다. 서로 다른 결과를 만드는 모호함은 `GENERATED_AMBIGUOUS_MAPPING_CHANGES_FEATURES_OR_QUALITY`로 보존한다. 첫 번째 대응을 임의로 고르는 경로는 없다.

feature program은 generation에서 설치·실행한 `program_id`, program hash, input hash와 실제 request ID를 유지한다. [generated_readback_programs.py](proposals/generated_readback_programs.py)는 `api/native_json/assert/project` 중 최종 projection의 실제 read 의존성만 추출한다. setter의 반환값이나 JSON 편집 결과 자체를 읽기 증거로 쓰지 않는다. getter 주소는 승인 전 finite operation으로 내려가며, reopen 뒤 새 mutation 권한을 만들지 않는다.

## 3. 현재 SDK의 관측 한계와 exact backend 선택

기준 저장소의 `src/marvd_mcp/data/official_api_manifest.json`과 `geometry/seam_inventory.py`는 현재 MD 2026.1의 `ExportPatternJSON`을 deprecated로 기록한다. 반환값은 `False`이고 파일을 쓰지 않는 build가 있다. 공개 seam getter는 count·membership·name을 제공하며, 이를 endpoints·intervals·direction 증거로 바꿀 수 없다. CPX는 별도 binary 형식이다. 알려지지 않은 CPX 구조를 JSON처럼 파싱하지 않는다.

따라서 `SeamInventoryObserver._backend()`의 **exact executable/build/ABI/signatures/source qualification**을 관측 전에 확인한다. 이미 실측된 historical JSON backend는 그 exact build에서만 사용한다. 현재 다른 build에 historical record를 복사하거나 build 이름만 바꾸지 않는다. 생성 route도 같은 seam contract를 preflight하므로 이 부족을 최종 export 뒤에 처음 발견하지 않는다.

실제 지원 backend가 없는 host에서 요구된 봉제 의미의 독립 검증까지 자동 완료하는 것은 이 패키지로 보장할 수 없다. 완료 가능한 선택은 실제 검증된 executable/source pair를 별도 승인된 worker로 사용하거나, 현재 build가 제공하는 실제 관계 관측 자료/공식 binary grammar를 확보하여 exact source record와 parser를 통합하는 것이다. **현재 입수되지 않은 getter 이름·CPX schema·실측값을 코드에 만들어 넣지 않는다.** 이는 남겨 둔 callback 구현 과제가 아니라 확인된 SDK 입력/관측 기능의 경계다.

### JSON 관측 파일을 native 증거에 연결하는 patch

[07_pattern_json_native_artifact.patch](patches/07_pattern_json_native_artifact.patch)는 기존 dispatcher의 `export_api` 전용 artifact 수집이 `pattern_api.ExportPatternJSON`에 적용되지 않던 연결을 보완한다.

1. actual admitted authoring grant의 output roots, absolute fresh path, reparse 없는 부모 경로를 native 호출 직전에 확인한다.
2. exact API가 실제로 진입하고 원래 native 값이 `True`일 때만 bounded JSON object를 읽는다.
3. 실제 file bytes/hash, 읽는 동안 변하지 않은 file identity를 기존 signed response의 `artifacts`에 보존한다.
4. 반환 `False`는 기존 실패로 유지한다. 기존 파일·변경된 파일·파싱 실패를 성공으로 바꾸지 않는다.

이 artifact proof는 파일 발생의 증거다. 단위·봉제 의미·build qualification을 자동 부여하지 않는다. `postcondition='passed'`를 모든 observation에 강제하거나 모든 getter를 일괄 완화하는 방식도 사용하지 않는다.

## 4. 실제 최종 mesh를 만드는 worker

[generated_mesh_worker.py](proposals/generated_mesh_worker.py)는 이미 설치된 Blender에서 실행할 고정 script다. 다운로드나 새 의존성 설치를 수행하지 않는다. `generated_output_sources.run_blender_once()`는 설치된 executable SHA, worker SHA, exact Blender version을 고정하고 아래 인자로 실행한다.

```text
<installed Blender> --background --factory-startup --disable-autoexec
    --python <fixed generated_mesh_worker.py> -- <request.json> <response.json>
```

`shell=False`와 bounded timeout을 사용한다. 각 operator의 옵션은 실행 중인 Blender의 `get_rna_type().properties`로 확인하며 실제 결과가 `{'FINISHED'}`인지 검사한다. 모르는 옵션을 무시하거나 이름만 비슷한 operator로 교체하지 않는다.

| 작업 | 구현과 보존 자료 |
|---|---|
| 실제 import | `import_file`: OBJ/FBX/USD/glTF importer, frozen source path/hash와 explicit 옵션 |
| 리토폴로지 | `retopologize`: semantic component별 실제 QuadriFlow, explicit face budget/seed, 실제 전후 face 수 |
| 표면/UV/material 전달 | `_transfer_surface`: 원본 triangle BVH의 실제 최근접 표면, barycentric face-corner UV, 거리 상한, 실제 대응 기록 |
| rig 로딩 | `_load_rig`: 승인된 `.blend` asset hash, 정확한 armature/body 이름·bone 목록 확인 |
| skinning | `skin`: 승인된 bind-pose body triangle의 실제 weights를 barycentric 전달, influence 제한 후 정규화, 실제 source triangle 기록 |
| 변형 관측 | `pose_samples`: 요청된 pose를 실제 armature에 적용하여 mesh 좌표 수집 |
| 실제 export/reimport | `export_file` 및 새 inspect request: 해당 format의 실제 output 파일을 다시 읽음 |
| 원시 데이터 수집 | `snapshot`, `material_evidence`: geometry, face-corner UV/normal, material node/image, weights, skeleton, pose 데이터 |

리토폴로지의 topology나 joint edge flow가 사용자 기준에 자동으로 합격한다고 가정하지 않는다. 최종 파일의 실제 결과를 검사하며 실패하면 다른 승인 candidate/설정에 대한 명시적 작업으로 남긴다. material 경계가 여러 개인 component는 실제 source 분리 mapping이 필요하다. 같은 component를 무조건 remesh하여 material 경계를 보존했다고 표시하지 않는다.

glTF는 존재하지 않는 MD `ExportGLTF`를 호출하지 않는다. 파생 경로를 legacy native export planning보다 먼저 선택하고 실제 Blender export로 만든다. OBJ는 skinning을 저장하지 못하므로 `skinned`가 필수이면 그 조합을 preflight에서 거절한다. USD의 armature/skin 지원은 설치된 binary의 실제 RNA와 요청된 옵션으로 확인한다.

glTF의 primary는 frozen `expected_files[0]`에 지정한 `.gltf` 또는 `.glb`다. container parser는 core glTF2를 지원한다. 확인하지 않은 확장/압축 형식을 조용히 건너뛰어 합격시키지 않는다.

Blender operator 참고: [QuadriFlow](https://docs.blender.org/api/current/bpy.ops.object.html), [import_scene](https://docs.blender.org/api/current/bpy.ops.import_scene.html), [export_scene](https://docs.blender.org/api/current/bpy.ops.export_scene.html), [OBJ/USD wm operators](https://docs.blender.org/api/current/bpy.ops.wm.html). 이 링크를 읽었다는 이유로 특정 host의 실행 가능성을 확정하지 않는다. worker의 installed RNA 확인이 실제 옵션 선택의 조건이다.

## 5. 최종 파일 품질 계산

`generated_output_sources._output_observation()`은 실제 reimport된 파일의 geometry를 canonical mm로 변환한다. `generated_surface_bounds.py`는 승인된 투영 방향에서 occupied surface의 silhouette 오차 상한을 계산한다. `generated_texture_readback.py`는 실제 shader/image 파일과 해시에서 material/texture 정보를 얻는다. 요청한 material 목록을 그대로 관측값으로 복사하지 않는다.

`generated_output_quality.evaluate_final_garment()`는 final file의 실제 face scope를 원본 패널과 대응시키고 rest/strain·seam·fit·collision을 다시 계산한다. derived remesh는 저장된 source slice와 UV barycentric transfer를 인증한다. 원본 UV와 이름이 같다는 이유만으로 이전 rest calibration을 재사용하지 않는다.

요청된 `final_mesh_strain`은 실제 전달된 rest triangle의 warp/weft strain 중 최대 절댓값으로 계산한다. serialized artifact용 rest 분기를 사용하며 persistent native epoch를 만들어 붙이지 않는다.

### avatar와 final mesh의 시간/출처

최종 mesh는 external importer가 읽은 새 파일이고 avatar는 실제 joint capture에서 분리한 frozen 원본이다. 이를 한 번의 native joint capture인 것처럼 표시하지 않는다.

`authenticated_derived_avatar_reference_v1`은 다음을 모두 묶는다.

- 실제 원본 joint sample ID, avatar geometry hash와 artifact;
- 실제 final file sample ID, artifact/hash와 external request/response;
- 같은 frozen coordinate frame과 선택된 생성 결과;
- `live_revision_verified=False`, `joint_role_capture.verified=False`.

이 branch의 권한은 **frozen avatar에 대한 serialized final file 검사**다. live simulation repair 권한이나 새 native topology epoch를 발급하지 않는다. generic garment quality의 나머지 provenance 분기는 유지한다.

skinned profile은 실제 bone set/parent/local matrix, normalized weight와 influence 수, 요청한 모든 pose의 edge-length 변화, 승인된 joint region에서의 edge flow를 검사한다. joint 이름·region·허용비율·tolerance는 승인된 rig/profile 데이터이며 임의 humanoid 추정을 넣지 않는다.

## 6. 외부 실행과 consumer의 중단 복구

external process 시작 전에 기존 signed finalizer parent에 `entering`, exact request/command hash, installed data hash와 directory를 먼저 쓴다. subprocess 정상 종료와 actual response/file 검증 후에만 `settled`로 전환한다.

`entering/unknown` 결과는 새로 재실행하지 않는다. `read_blender_original()`은 원래 request/response/파일과 HMAC parent를 읽는 함수이며 SDK나 Blender를 다시 시작하지 않는다. 소비자 원문도 `authenticate_consumer_journal()`에서 source file, nonce, 실제 response hash, consumer version/config, 원래 기대값과 비교한다. passed flag만 복사하지 않는다.

native consumer config는 기존 실제 constructor에 연결한다. OBJ는 `BlenderObjConsumer`, OBJ/FBX import는 `MeshImportConsumer`, USD는 `UsdMeshConsumer`의 실제 옵션을 그대로 쓴다. format별 요구 consumer의 coverage는 요청한 모든 format과 일치해야 한다. glTF/파생 format은 고정 worker의 별도 실제 import와 원본 응답 재구성 경로를 사용한다.

glTF consumer의 정확한 설정은 `kind='blender_generated_gltf'`, `format='gltf'`, 실제 `blender`, `import_options`, `decoded_coordinates`, `max_vertices`, `poses`다. 기대값 kind는 `gltf_mesh_extents`이며 actual imported geometry의 object별 vertex count·AABB·dimensions·material presence를 canonical mm로 다시 계산한다. `consumer:gltf`라는 같은 parent action의 원래 요청/응답만 재인증한다. output inspector의 passed flag를 consumer 결과로 복사하지 않는다.

정상 finalizer parent가 정산됐지만 child가 정산되기 전에 crash가 났을 때는 [01 patch](patches/01_normal_settled_finalizer.patch)로 원래 parent 결과를 읽고 같은 unknown child만 CAS 정산한다. 완료된 parent를 다시 실행하거나 기존 결과를 rewrite하지 않는다.

## 7. 파생 출력 planning과 원본 manifest

[generated_derived_delivery.py](proposals/generated_derived_delivery.py)는 native `ExportProfile`을 glTF profile인 것처럼 해석하지 않고 내부 `DerivedProfile`을 사용한다.

| 함수 | 정확한 역할 |
|---|---|
| `prepare_derived_outputs()` | original requested formats/consumer/mesh quality/retopology/skin 요구를 보존하고, 실제 native OBJ seed와 installed external options를 frozen plan으로 만듦 |
| `validate_derived_entry()` | 승인된 destination/source path, processor hash와 native seed hash의 일치 확인 |
| `authenticate_source_slice()` | 실제 joint sample에서 garment만 canonical metre OBJ로 분리, semantic panel/material→deterministic object 대응 및 MTL 의존 파일 hash 보존; 원문 읽기 모드에서는 다시 쓰지 않음 |
| `run_derived_export()` | 기존 parent에 source를 보존하고 실제 fixed worker 실행, 기존 `verify_bundle()`의 output/garment/consumer 검사를 거쳐 completion manifest 기록 |
| `authenticate_derived_export()` | source slice·원래 external request/response·실제 output/dependency 파일·completion manifest를 읽어 원래 결과와 일치하는지 확인 |
| `inspect_gltf()` | glTF2 container·accessor/index·buffer/image reference의 실제 구조 확인. 이 검사만으로 실제 consumer import를 통과시키지 않음 |

finalizer config의 `derived_profiles[format]`은 다음 필드를 가진다. 수치는 모두 해당 설치/asset의 실제 승인 입력이다.

```python
{
    "id": profile_id,
    "format": requested_format,  # obj / fbx / usd / gltf
    "expected_files": exact_relative_file_names,  # primary first
    "meters_per_unit": measured_scale,
    "coordinate_evidence_id": actual_evidence_id,
    "require_materials": original_requirement,
    "consumer_expectation": original_consumer_expectation,
    "validation_receipts": original_operator_option_evidence,
    "source_import_options": installed_import_options,
    "export_options": installed_export_options,  # no filepath override
    "poses": requested_pose_definitions,
    "retopology": actual_retopology_config_or_none,
    "skinning": approved_rig_config_or_none,
}
```

`retopology.target_faces_by_component`의 key는 `digest([semantic_panel_id, material])`이다. source slice가 실제 object label로 변환하며 caller가 MD/Blender의 불안정한 index를 추측하지 않는다. face 수·projection distance·seed는 explicit이다. skinning은 target skeleton ID, 원본 `.blend` path/hash, armature/body 이름, bones, influence와 distance 상한을 가진다.

`observation.processor_coordinates`는 `{'units':'m','axis_transform':[[1,0,0],[0,1,0],[0,0,1]]}`로 고정한다. 원본 canonical mm를 이 입력으로 실제 변환한 후 source bytes/hash를 보존한다. final format의 `decoded_coordinates`는 해당 importer의 별도 실측 좌표 계약이다.

## 8. 설치 data의 필수 내용

`generated_finalizer` profile의 `source_id`는 `generated_native_semantics_v1`이다. `output_profile`의 digest가 selected plan의 `output_profile_sha256`과 일치해야 한다. `output_root`와 existing export profiles도 selection/worker roots에 묶는다.

`observation`에는 다음 actual data가 필요하다.

| 필드 | 내용 |
|---|---|
| `blender` | `executable`, `executable_sha256`, `worker_sha256`, `blender_version`, `evidence_root`, `timeout_seconds`, `max_response_bytes` |
| `formats[format]` | 실제 `import_options`, `decoded_coordinates`, 요청한 `poses`와 format별 검사 data |
| `silhouette_views`, `max_geometry_work`, `max_vertices` | 승인된 투영과 명시적 계산/입력 상한 |
| `material_decoding`, `approved_source_roots` | 실제 shader graph 해석 규칙과 texture/rig/source roots |
| `skeletons[target_skeleton]` | 실제 bone/parent/local matrix, tolerances, max influences, pose rules, joint regions |
| `consumers[format]` | 실제 설치 consumer kind/constructor 설정; 새 Python callback 문자열 아님 |

FBX는 필요할 때 `fbx_inspector={kind:'blender_binary_fbx', ...실제 BlenderFbxInspector constructor 설정...}`을 profile에 둔다. 기본 registry에 FBX inspector가 있다고 가정하지 않는다. source config 전체 hash는 frozen output plan과 current grant에 함께 묶는다.

bundle·program·rig·consumer·source data가 바뀌면 이전 원문을 새 data의 검증 결과로 쓰지 않는다. missing field는 해당 field와 사용하는 함수로 진단하고, 필수 출력·consumer·품질 threshold를 제거하여 작업을 완료시키지 않는다.

## 9. 적용 및 실행 확인의 경계

[06_concrete_finalizer_and_derived_delivery.patch](patches/06_concrete_finalizer_and_derived_delivery.patch)의 적용 대상은 `generated_finalizer_source.py`, `generated_delivery_completion.py`, `broker/generated_finalizer.py`, `workorder/generated_finalizer_policy.py`, `artifacts/verification.py`, `artifacts/consumer.py`, `garment_quality.py`, `garment_seam_quality.py`, `output_quality.py`다. 모든 경로는 `src/marvd_mcp/` 아래다. `07`은 `plugin/marvd_mcp_dispatcher.py`에 적용하며 paired source의 실제 설치 hash도 바뀐다.

이 패키지에서 수행한 것은 README에 기록한 patch 적용 가능성, Python L1과 특정 UV defect의 직접 확인이다. 실제 재개방·Blender·consumer·MD native 작업, broad regression과 E2E는 수행하지 않았다. source가 통합됐다는 사실과 실제 모델이 최종 품질을 통과했다는 사실을 따로 보고해야 한다.

최종 운영 확인은 이미 승인된 **한 작업의 실제 실행 증거**에서 나온다. 그 결과가 완성 조건을 충족해야 delivery verified다. 별도 전체 감사·반복 품질 gate·무제한 재시도 pipeline을 추가하지 않는다.

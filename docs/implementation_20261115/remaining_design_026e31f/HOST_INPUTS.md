# 실제 host 입력의 생산·검사·연결

기준은 `026e31f8820a857d6b0e48cdf31cbda2c1ef10bd`다. 이전 package의 `generated_mesh_worker.py`, `generated_derived_delivery.py`, `generated_output_sources.py`, `generated_acquisition.py`, `installed_measurement_provider.py`가 실제 읽는 입력만 다룬다. 이번 파일은 **적용 전 설계와 코드**이며 Blender/MD 실행, 실제 asset 관측, 설치, push는 수행하지 않았다.

이번 추가 코드는 다음 두 파일이다.

- `proposals/blender_host_input_capture.py`: 설치된 Blender에서만 실행하는 고정 수집 script. 기존 `generated_mesh_worker.py`의 `import_file`, `snapshot`, `material_evidence`, `_triangles`, `export_file`을 재사용한다. 현재 파일·Blender binary·worker hash, 실제 operator RNA, mesh/UV/corner, landmark triangle, rig bone/pose/weight, material/texture 원문을 기록한다.
- `proposals/host_input_candidates.py`: 원본 capture와 독립 reference를 읽고 기존 config 구조에 맞는 **검토 후보**를 만든다. `configuration_fragments()`가 `avatar_assets`, `observation`, `derived_profiles`, `consumers`로 내보낸다. registry·서명·승인·verified flag는 생성하지 않는다.

## 1. 자료를 만드는 실제 순서

1. 서버에 이미 설치된 `generated_mesh_worker.py`와 새 collector를 같은 디렉터리에 둔다. collector는 그 고정 sibling 파일의 실제 SHA256을 요구한다. request JSON에서 임의 Python script/callable을 받아 실행하지 않는다.
2. `kind='operators'`로 사용할 import/export/QuadriFlow operator의 실제 RNA를 수집한다. Blender 버전 기억으로 enum 이름·축·scale 값을 채우지 않는다. 이 결과는 option이 존재한다는 관측이고 물리 단위 교정과 다르다.
3. 실제 OBJ avatar 또는 승인한 native source OBJ를 `kind='mesh'`로 import해 inventory/geometry/material을 수집한다. inventory에 나온 실제 object와 triangle에 semantic label을 붙인 다음 같은 file hash·import options로 landmark capture를 만든다. 이름을 해부학적 위치로 추측하지 않는다.
4. `.blend` rig는 `kind='rig'`에서 실제 armature/body 이름을 지정해 기존 worker와 같은 library-append 경로로 읽는다. named pose는 실제로 저장된 별도 `.blend`를 `kind='pose'`로 읽는다. source rig와 rest skeleton·object frame이 맞는지 순수 변환기가 대조한다.
5. export option trial은 collector의 `roundtrip`으로 **새 디렉터리의 새 파일**에만 export한다. 이어서 별도 fresh Blender process의 `kind='mesh'` capture로 그 파일을 import한다. 같은 프로세스에서 다시 import하면 기존 data-block 때문에 material/bone 이름이 달라질 수 있어, 그 결과를 production consumer의 원본으로 쓰지 않는다.
6. 실제 독립 mm reference와 capture의 점 대응을 `coordinate_candidate()`에 넣는다. 실제 파일에서 읽은 raw 값, reference의 mm 값, 원본 locator가 모두 있어야 한다. reference를 읽지 못하면 `source_missing`을 유지한다.
7. 후보 fragment를 기존 original-evidence 검토와 paired source 설치에 전달한다. `source_missing`이 있는 항목은 해당 기능의 설치값으로 채택하지 않는다. 후속 generated batch는 설치된 source/config hash를 승인 계획에 고정하고 실제 실행 시 다시 확인한다.

호스트에서 사용할 command 형태는 다음과 같다. 이 명령은 이번 작업에서 실행하지 않았다.

```powershell
& $BlenderExe --background --factory-startup --disable-autoexec --python-exit-code 23 `
  --python $InstalledCollector -- $ExactRequestJson $FreshCaptureDirectory
```

`$BlenderExe`는 실제 설치 파일이며 첫 capture가 `bpy.app.binary_path`, 실제 파일 hash, `bpy.app.version_string`을 기록한다. input·output 경로를 shell command text로 만들어 eval하지 않는다. 이후 실행도 수집한 binary/worker와 같은 hash를 사용한다.

## 2. collector request와 원본 파일

공통 request 필드는 `contract='md_host_input_capture_v1'`, `kind`, `expected_worker_sha256`, `limits`다. `limits.max_vertices`, `max_objects`, `max_report_bytes`는 실제 승인된 유한 실행 한도다. code 상한은 각각 2,000,000 vertices, 4,096 objects, 512 MiB report이고, 이는 정상 모델 목표치나 품질 수치가 아니다. `operators`는 사용할 고정 operator key와 실제 선택한 options의 map이다.

| kind / 필드 | 값의 실제 원천 | 출력 |
|---|---|---|
| `operators` | `wm.obj_import/export`, `import_scene/export_scene.fbx/gltf`, `wm.usd_import/export`, `object.quadriflow_remesh` 중 요청한 항목의 실제 RNA | property identifier/type/default/enum/range와 supplied options. 미노출 함수·enum은 missing |
| `mesh.source` | 실제 `{path, sha256, format}` 파일. format은 worker가 지원하는 obj/fbx/usd/gltf | 실제 imported objects 및 worker `snapshot()`의 world geometry/UV/corner/material/weight |
| `mesh.import_options` | 앞서 수집한 실제 RNA에 존재하는 명시 option dictionary | 요청값과 actual operator 성공을 보존. `filepath`는 파일 locator가 담당 |
| `landmarks[name]` | actual inventory에서 지정한 `{object, triangle_index, weights[3], semantic_annotation}` | 실제 triangle의 object vertex indices, world 좌표, weights, world 위치. semantic 이름 자체는 자산 담당자가 정의 |
| `rig`/`pose.source` | 실제 `.blend` 원본 hash | library에 존재하는 object 이름과 요청한 실제 armature/body |
| `rig_selection` | 실제 `armature_object`, `weighted_body_object` 이름. pose-only capture는 body 생략 가능 | actual bone parent/rest matrix, bone world matrix/origin, 모든 `pose.matrix_basis`, body vertex weights |
| `roundtrip` | 실제 `format`, 새 `filename`, export/import option dictionaries | 원본 import와 export의 pairing, 새 artifact hash, fresh-process readback 필요 표시 |

collector가 새 디렉터리에 `request.json`, `capture.json`을 작성한다. export trial이 있으면 그 실제 파일도 같은 디렉터리에 남는다. report는 원본 request hash, collector/worker/binary locator, 원본 asset locator를 포함한다. source가 수집 중 변하면 실패한다. 순수 reader인 `read_capture(path, expected_sha256=...)`는 request와 그 capture가 가리키는 asset/binary/worker/collector/texture/roundtrip 파일의 hash를 다시 검사한다.

예상값과 관측값의 역할을 구분한다. object 이름·pose ID·landmark 의미·quality tolerance·face budget은 사용자가 요구한 정의/정책이다. vertex 좌표·bone matrix·texture bytes·operator enum은 실제 관측이다. 전자의 문자열이 존재한다는 이유로 후자를 생성하지 않는다.

## 3. avatar와 landmark의 실제 필드

`generated_acquisition.InstalledGeneratedAcquisitionSource.avatar_asset()`는 승인 manifest의 `avatar_assets[spec.avatar_ref]`를 읽는다. 첫 concrete 경로는 OBJ다.

| 최종 필드 | locator·단위·생산 함수 | 다음 consumer / 변경 시 동작 |
|---|---|---|
| `path`, `sha256` | 실제 원본 OBJ bytes. collector `source`, `read_obj_geometry()`의 artifact hash | `avatar_asset()` 및 `_avatar_observation()`이 원본 hash를 다시 검사. 파일 변경 시 `GENERATED_AVATAR_ASSET_CHANGED` |
| `profile_id` | 실제 설치된 `AVATAR_PROFILES`의 key를 명시 입력 | 없는 key나 profile hash 변경은 launch 전에 required_input/거절 |
| `meters_per_asset_unit` | 원본 OBJ vertex 5개 이상과 독립 mm reference의 거리 fit/holdout. `avatar_asset_candidate()`가 `unit_scale_candidate()`를 호출 | native import/export 뒤 원본 vertex×scale×1000과 실제 readback mm 위치 비교 |
| `landmarks[name].artifact_sha256` | 위 실제 원본 OBJ hash | 다른 asset의 index를 재사용하지 않음 |
| `vertex_indices[3]` | Blender capture의 실제 triangle world vertices를 측정된 coordinate map으로 mm 변환한 뒤, 원본 OBJ의 mm vertex와 유일하게 대응 | 27-cell spatial lookup 후 exact distance 검사. 중복/모호성은 첫 후보 선택 없이 거절 |
| `weights[3]` | 실제 triangle 위에 정의한 barycentric annotation. 유한·0..1·합 1 검사 | `landmarks_from_bound_mesh()`가 존재하는 actual triangle과 artifact hash를 확인해 mm 위치 계산 |
| `source_receipts` | capture/reference file hashes와 exact annotated triangle | candidate 검토 자료. 이 JSON을 native 서명 receipt로 취급하지 않음 |
| `measurements[name]` | 실제 semantic landmark 이름의 순서 있는 path 및 `closed: bool` | `_avatar_observation()`이 native readback landmark 사이 mm 거리 합을 새로 계산 |

`asset_unit_reference` 원본 JSON은 `artifact_sha256`, `vertex_indices`, `positions_mm`, `tolerance_mm`, `reference_sources`를 가진다. `reference_sources`는 asset 제작자의 실제 단위/치수 원본이나 이미 독립적으로 관측한 물리 reference다. 숫자 JSON 자체가 독립성 증거는 아니므로 설치 검토에서 원본 파일/관측을 확인한다.

현재 avatar consumer는 원본 OBJ에 **scale만** 적용한다. 따라서 builder는 raw vertex×fit scale과 independent canonical mm 위치를 비교하여 원점/축까지 일치하는지 검사한다. 임의 axis/translation을 identity로 바꾸지 않는다. 다른 frame의 asset은 원본을 명시적으로 변환한 별도 version으로 내보내고 새 file hash·landmark 대응을 만들어야 한다. 현재 consumer가 읽지 않는 추가 transform 필드를 JSON에 넣어 지원하는 것처럼 처리하지 않는다.

landmark가 polygon vertex에 놓였다는 이유로 임의 triangle을 고르지 않는다. capture는 선택한 실제 triangle을 남기고, 원본 OBJ에도 그 세 vertex의 실제 triangle이 있는지 검사한다. OBJ가 quad 또는 다른 triangulation으로 저장되어 대응이 안 되면 명시적으로 triangle을 보존한 asset version이 필요하다. seam 때문에 동일 위치의 원본 vertex가 둘이면 geometry만으로 identity를 구별하지 않는다.

### 실제 native avatar profile의 확보 루트

`AVATAR_PROFILES[profile_id]`의 필수 필드는 `import_operation`, `readback_operation`, `coordinates`, `position_tolerance_mm`, `source_receipts`다. 이 부분은 Blender가 만들 수 있는 MD proof가 아니다.

1. 실제 runtime manifest로 기존 `static_avatar_import.build_static_avatar_profile()`의 ImportOBJW DTO를 구성하고, 정확한 asset path/hash/단위를 ordinary authoring plan에 넣는다.
2. 기존 `Engine.authoring_submission()`의 승인·유한 budget으로 import하고 원본 signed request/receipt/settlement를 보존한다. 정확한 같은 문서에서 실제 avatar-only `ExportOBJW` readback을 실행한다.
3. 기존 ordinary artifact authority로 그 정확한 operation·승인·artifact 원문을 읽고, 설치된 좌표 교정과 독립 asset 단위로 readback의 canonical mm를 계산한다.
4. 실제 원본 operation의 path 자리만 `$AVATAR_ASSET`, `$AVATAR_OBJ`로 고정한 설치 template을 만든다. 다른 옵션은 실제 실행한 DTO 그대로이며 profile 좌표와 같은 조합을 요구한다. 실제 observed tolerance와 원문 locator를 함께 넣는다.
5. `avatar_asset_candidate(..., native_profile=...)`에는 그 **설치 검토 대상 원문 profile**을 제공한다. 미확보 상태에서는 `AVATAR_PROFILES.<id>.actual_import_readback_coordinate_source`를 missing으로 보존한다. 이 후보 변환 함수가 MD 호출·서명·설치를 대행하지 않는다.

생산 중에는 `_avatar_observation()`이 실제 import/새 avatar-only export의 vertex 대응을 다시 구하고 `current_avatar_observation()`으로 전달한다. capture 시의 Blender index를 native export index로 복사하지 않는다.

## 4. Blender import/export 좌표와 option

`coordinate_candidate(capture, reference, scope=...)`의 reference 필드는 `capture_sha256`, `vertex_indices`, `positions_mm`, `tolerance_mm`, `reference_sources`다. 4개 noncoplanar 점을 fit하고 나머지를 holdout으로 사용한다. 기존 `coordinate_mapping_candidate()` 결과와 별개로 mm/cm/m × 6 axis permutation × 8 sign의 현재 consumer 가설을 모두 대조하여 유일한 후보만 남긴다. translation이 남거나 ambiguity가 있으면 supported coordinate를 발급하지 않는다.

`scope='processor'`는 측정 후 얻은 유일 후보가 **`units='m'` 및 identity axes**인지 확인한다. 이는 현재 `prepare_derived_outputs()`가 요구하는 실제 frame이며 수집 전에 넣는 default가 아니다. 기존 `_source_bytes()`는 인증된 garment의 canonical mm vertex를 1000으로 나누어 source OBJ에 쓴다. 따라서 이 source를 Blender에 가져오는 실제 option이 그 canonical metre frame을 유지하는지 관측하면 된다. `scene.unit_settings.scale_length=1`이라는 표시만으로 이 결과를 대신하지 않는다.

`scope='decoded'`는 format별 fresh import의 실제 mapping을 만든다. 결과는 executable/version/worker hash, source format, exact import options에 묶인다. 같은 format도 옵션·버전이 바뀌면 재사용하지 않는다.

| 실제 config 필드 | 생산/검사 | 실제 consumer |
|---|---|---|
| `observation.blender.executable`, `executable_sha256`, `blender_version`, `worker_sha256` | collector의 실제 installed binary/worker 파일 | `run_blender_once()`가 실행 직전에 byte hash와 version을 대조 |
| `timeout_seconds`, `max_response_bytes`, `evidence_root` | 사용자가 승인한 유한 실행 정책/허용 경로. 관측 수치로 위장하지 않음 | 실제 subprocess timeout·response byte limit·signed parent journal |
| `observation.processor_coordinates` | 실제 canonical source OBJ import의 `coordinate_candidate(scope='processor')` | `prepare_derived_outputs()`의 exact metre frame 검사 |
| `derived_profiles[fmt].source_import_options` | 실제 reference OBJ trial에 사용한 exact RNA options | `_derive_request()` → worker `import_file()` |
| `derived_profiles[fmt].export_options` | actual RNA + 실제 exporter trial. selected-only 옵션도 실제 field 그대로 | worker `export_file()`. 없는 option은 `invoke()`가 거절 |
| `observation.formats[fmt].import_options` | exported reference의 fresh-process import trial | `build_delivery_adapters()`의 inspect request |
| `observation.formats[fmt].decoded_coordinates` | fresh imported points의 실제 mm 교정 | `_canonical_mesh()`와 pose metric 계산 |
| `meters_per_unit`, `coordinate_evidence_id`, `validation_receipts` | 실제 exported-file unit reference와 source pairing. `export_profile_fields()`가 해당 필드를 구성 | `DerivedCoordinates` 및 frozen processor/profile hash |
| `consumers.gltf` | 같은 measured import options/coordinates, binary profile, actual poses | 기존 `GeneratedGltfConsumer`가 실제 glTF geometry extents/count/material을 재계산 |

export/import가 서로 반대의 잘못된 scale을 적용하면 roundtrip만 정상일 수 있다. 그래서 `meters_per_unit`는 roundtrip 성공만으로 채우지 않는다. OBJ는 실제 exported vertex와 independent mm reference를 직접 비교한다. USD는 이미 설치된 OpenUSD consumer의 실제 `UsdGeom.GetStageMetersPerUnit()` 원문과 point 관측을 보존한다. glTF는 검증한 실제 glTF2/GLB container 및 그 format 단위 계약과 encoded-position 기준점을 대조한다. FBX는 실제 파일의 단위 metadata와 기준점 원문을 확보해야 한다. 이 파일 수준 원본을 확보하지 못한 형식은 `independent_exported_file_unit_reference`를 유지한다. importer option의 이름이나 예상 enum 값으로 그 숫자를 채우지 않는다.

기존 OBJ/FBX/USD consumer 설정을 재사용하는 경우 `configuration_fragments(existing_consumer_candidates=...)`에 실제 설치 config와 그 원본 locator를 넘긴다. 새 glTF 분기처럼 다른 consumer의 constructor를 추측해 생성하지 않는다. 기존 `MeshImportConsumer`는 executable/hash, actual `import_axes={forward,up}`, timeout, normalize_uv/split_groups를 읽고, `UsdMeshConsumer`는 실제 설치 OpenUSD의 원문 stage 값을 읽는다. 확인되지 않은 import axes가 있으면 해당 기존 config의 missing을 유지한다.

## 5. rig, weight, pose와 joint region

### 실제 source와 field 대응

| 최종 필드 | 실제 locator / 단위 | 생산 함수와 다음 소비자 |
|---|---|---|
| `skinning.asset.path/sha256` | 실제 `.blend` rig 원본 | collector `rig` → `rig_pose_candidates()` → worker `_load_rig()`의 실제 hash 검사 |
| `armature_object`, `weighted_body_object` | `.blend` library에 실제 존재하는 명시 이름 | `_append_rig()`와 기존 `_load_rig()`가 동일한 append 경로 사용 |
| `bones` | 실제 `armature.data.bones` 이름 집합 | `_load_rig()`가 exact set 대조. 이름 alias/누락을 자동 추정하지 않음 |
| source body weights | 실제 `obj.vertex_groups` 및 vertex별 group/weight | 기존 worker `snapshot()` → builder가 빈 weight/unknown bone/nonfinite를 검사 → `skin()`의 실제 barycentric transfer |
| `target_skeleton` | 요청 quality profile의 정확한 ID와 위 asset의 대응 | `_derive_request()` 및 `_skin_metrics()`가 동일 target ID 사용 |
| `poses[pose_id][bone_name]` | 실제 저장한 pose `.blend`의 `PoseBone.matrix_basis` 4×4 | worker `pose_samples()`에 직접 전달. rest identity를 추측해 채우지 않음 |
| `skeletons[id].bones[name].parent/matrix_local` | **납품 실행 전 고정한 reference rig의 실제 export/import capture** | `_skin_metrics()`가 나중에 생성된 garment file의 decoded skeleton과 비교 |
| `joint_regions[].centre_mm` | 선택한 actual bone의 world rest origin을 측정된 좌표로 mm 변환 | region edge midpoint와 비교 |
| `joint_regions[].axis` | 실제 두 bone origin 사이 벡터를 정규화 | dimensionless 단위벡터와 edge 방향 cosine 비교 |
| `radius_mm`, `max_absolute_axis_cosine`, pose ratio bounds, weight/matrix tolerance | 요청 품질 정책의 명시 값 | 관측값과 구분하여 그대로 consumer의 threshold에 전달 |
| `max_transfer_distance_blender_units` | 승인된 mm 거리 / **측정된** mm-per-Blender-unit | worker nearest-surface transfer의 실제 distance bound |

현재 `_load_rig()`는 asset transform을 보정하지 않고 append한다. 그러므로 builder는 실제 rig frame도 canonical metres인지 확인한다. 그렇지 않은 asset에 identity를 덧붙이지 않고 `rig_asset_in_measured_canonical_metre_frame_for_existing_load_rig`를 남긴다. 실제 rig/weighted-body asset을 올바른 frame으로 저장한 새 version과 새 capture가 필요하다.

rig와 avatar의 정렬은 실제 같은 semantic landmark 4개 이상으로 비교한다. `policy.avatar_alignment_landmarks`는 어떤 위치를 비교할지 정의하고, 양쪽 위치는 actual triangle capture에서 계산한다. `avatar_alignment_tolerance_mm`는 명시된 허용치다. nearest skin transfer가 우연히 가까운 다른 신체 부위의 weight를 가져오지 않도록 이 비교를 먼저 한다.

pose는 `pose_id → 실제 저장된 .blend capture`로 입력한다. rest bone set/parent/matrix와 armature world frame이 base rig와 일치해야 한다. constraints/IK/driver가 남아 있다면 `matrix_basis`만으로 원래 평가기를 재현할 수 없으므로 `unreplayed_pose_dependencies`를 원문으로 남기고 후보 조립을 거절한다. 이 경우 자산 제작 단계에서 해당 pose의 결과를 constraints 없는 실제 bone transforms로 저장한 **별도 asset**을 제공하고 다시 capture한다. request JSON에 임의 identity matrix를 넣어 대신하지 않는다. 이번 script는 UI click이나 자동 rig bake를 실행하지 않는다.

format마다 decoded bone matrix 표현이 달라질 수 있다. `rig_pose_candidates(..., decoded_coordinates=...)`는 reference rig의 실제 source/decoded world rest origin과 정규화된 axes를 canonical 공간에서 비교한 뒤, consumer가 읽는 raw `matrix_local` 기대값은 **그 reference export의 decoded 원문**으로 보존한다. 이를 `observation.formats[fmt].skeletons`에 넣는다. 검사할 최종 garment의 skeleton을 그 파일 자신의 기대값으로 복사하지 않는다.

## 6. material·texture·UV 원본

collector는 기존 worker의 `material_evidence()`를 호출한다. 결과는 actual slot 이름, node type, node/socket link, TANGENT node의 실제 space, image의 실제 color-space label 및 파일/embedded bytes hash다. 외부 image는 실제 경로와 hash, packed image는 bytes hash와 container file hash를 남긴다.

`material_decoding_candidate()`가 기존 `generated_texture_readback.decode_material_evidence()`의 정확한 field를 만든다.

| 필드 | 실제 입력 생산 / 거절 조건 |
|---|---|
| `color_spaces` | capture에서 실제 읽은 Blender label과 texture 제작 원본의 color interpretation을 대응. sRGB/linear/data 중 실제 근거 있는 값만 기록 |
| `packed_channels[].node_type/output_socket/input_socket/channel` | 실제 shader graph에서 확인한 separator→Principled 및 image→separator 경로 |
| `packed_channels[].component` | texture 작성 원본의 R/G/B/A channel packing 정의. 출력 socket 이름만 보고 추측하지 않음 |
| `packed_channels[].validation_receipts` | actual capture와 해당 packing 작성 원본 locator |
| `normal_tangent_convention`, `normal_validation_receipts` | 실제 normal texture 작성/export convention 원본과 실제 importer shader 연결. `space='TANGENT'`만으로 +Y/−Y 또는 tangent basis를 단정하지 않음 |

material reference JSON에는 `capture_sha256`, actual `image_sha256s`, `authoring_sources`, `color_spaces`가 들어간다. packed/normal을 쓰면 그 원본 항목도 추가한다. 확보 루트는 texture 제작 도구가 실제 내보낸 channel-layout/normal-format metadata 또는 그 exporter 설정의 원본 capture와 해당 texture bytes다. source asset의 material graph와 export 후 fresh import graph를 각각 수집하여 같은 image/hash·channel 의미가 보존되는지 검토한다. 제작 convention 원본이 없으면 `actual_normal_tangent_convention_and_export_import_reference` 등 정확한 missing을 남긴다.

이미지 texture가 실제 없는 material capture에는 불필요한 normal/color qualification을 만들지 않는다. 빈 texture decoder table을 실제 무이미지 관측과 함께 후보로 만들 수 있으며, 이후 요청된 texture가 빠진지는 기존 output quality가 판단한다. 요청된 roughness/normal map을 optional로 바꾸지 않는다.

UV의 `texture_coordinates`, `face_corners`, 원본 polygon/triangles는 worker `snapshot()`에서 수집한다. 이는 실제 layer/index/corner 자료다. 이 자료만으로 MD의 `uv_native_mapping` 교정이나 semantic seam 방향을 발급하지 않는다. 해당 exact-build source가 없으면 기존 측정 pipeline의 source missing이 유지된다. retopology 입력에는 actual UV가 있어야 하며, 기존 `_transfer_surface()`가 geometry tie에서 서로 다른 UV를 발견하면 임의 nearest face 대신 ambiguity로 중단한다.

## 7. 후보 조립과 설치 연결 예시

다음은 실제 파일을 수집한 **후** 서버/호스트 환경에서 호출할 순서다. 변수의 수치나 file hash는 이 문서에서 만들어 넣지 않는다.

```python
capture = read_capture(actual_capture_path, expected_sha256=actual_capture_hash)
reference = read_source_json(actual_reference_path, expected_sha256=actual_reference_hash)

coordinates = coordinate_candidate(capture, reference, scope="decoded")
blender = blender_config_candidate(capture, execution_policy=approved_execution_policy)
avatar = avatar_asset_candidate(
    actual_avatar_capture, actual_asset_unit_reference, actual_avatar_coordinates,
    avatar_ref=requested_avatar_ref, profile_id=installed_native_profile_id,
    measurements=approved_landmark_paths,
    position_tolerance_mm=approved_position_tolerance,
    native_profile=actual_native_import_export_profile,
)
rig = rig_pose_candidates(
    actual_rig_capture, actual_pose_captures, actual_decoded_reference_rig,
    actual_rig_coordinates, decoded_coordinates=actual_decoded_rig_coordinates,
    policy=approved_rig_policy, avatar_candidate=avatar,
)
export = export_profile_fields(
    actual_native_obj_import_and_export_capture, actual_fresh_output_import_capture,
    actual_output_coordinates, processor_coordinate=actual_processor_coordinates,
    profile_policy=approved_file_unit_policy,
)
material = material_decoding_candidate(actual_material_capture, actual_material_reference)

prepared = configuration_fragments(
    blender=blender, avatar_assets={requested_avatar_ref: avatar},
    exports=actual_exports_by_format, material=material,
    rig_by_format=actual_rigs_by_format,
    output_policies=approved_output_policies,
    observation_policy=approved_observation_policy,
    existing_consumer_candidates=actual_existing_consumer_candidates,
)
```

`prepared.value`는 기존 필드에 맞는 fragment다. `state`는 계속 `configuration_candidate`이며 `source_missing`과 원본 locator가 같이 남는다. 완성된 fragment도 그 자체로 installed source가 아니다. 기존 exact original-evidence review에서 실제 관측·reference·코드 hash를 확인하고 paired source/config를 설치한 뒤에만 `generated_finalizer` source configuration 및 승인 manifest에 포함한다. profile ID, output root, options, rig/texture/pose bytes가 바뀌면 frozen configuration/hash를 새로 계산하고 해당 변경으로 영향을 받는 capture만 갱신한다.

새 자료가 없는 상태에서도 만들 수 있는 것은 **고정 collector/reader/수치 변환/field 조립 코드**다. 실제 실행 전까지 비워 두는 것은 실제 asset path/hash/annotation, independent reference 수치, actual native avatar profile, 실제 `.blend` bone/pose, texture convention, 설치 operator options·좌표 관측이다. 각 항목의 확보 함수와 다음 consumer는 위 표에 지정했다.

## 8. source 변경과 재사용 규칙

| 바뀐 원본 | 기존 기록의 처리 |
|---|---|
| OBJ/.blend/pose 파일 bytes | 기존 hash의 landmark/rig/pose candidate를 거절. 동일 이름·경로여도 새 geometry/index로 다시 capture |
| texture 또는 embedded container bytes | `read_capture()`와 기존 decoder가 원본 hash 불일치로 거절. 예전 channel/normal reference를 새 이미지에 붙이지 않음 |
| Blender binary/version 또는 worker/collector source | 원본 hash를 다시 검사하고 import binding을 새로 교정. 문자열 version만 바꾸지 않음 |
| import/export 옵션 | raw capture의 exact options와 달라지면 coordinate/profile pairing 거절 |
| semantic landmark 이름·path 또는 rig target ID | 원본 geometry는 그대로라도 승인 input 의미가 달라진다. 새 annotation/plan을 고정하고 native 측정에서 다시 계산 |
| processing 실패/unknown export | 같은 output directory에 덮어쓰거나 성공값을 보충하지 않음. 기존 original journal/파일을 관측하고 별도 승인된 새 trial로 진행 |

## 검증 범위와 출처

실제 Blender·MD·테스트는 실행하지 않았다. 적용 전 코드의 제한된 L1 결과는 [패키지 README](README.md#5-수행한-검증과-미실행-범위)에 기록했다. 실제 host source가 없으므로 지원 가능성을 관측 완료로 표시하지 않는다.

field 이름과 호출은 고정 package의 `generated_mesh_worker.py::{import_file,snapshot,material_evidence,_load_rig,skin,pose_samples,export_file}`, `generated_derived_delivery.py::{_source_bytes,_derive_request,prepare_derived_outputs}`, `generated_output_sources.py::{run_blender_once,_canonical_mesh,_skin_metrics,build_delivery_adapters}`, `generated_acquisition.py::{avatar_asset,_avatar_observation}`, `installed_measurement_provider.py::landmarks_from_bound_mesh`, `generated_texture_readback.py::decode_material_evidence`에 근거한다.

Blender API의 추가 관측은 실제 runtime RNA가 최종 판단 기준이다. 공식 [EnumProperty RNA metadata](https://docs.blender.org/api/5.3/bpy.types.EnumProperty.html)는 `enum_items`/default를, [BlendDataLibraries.load](https://docs.blender.org/api/5.2/bpy.types.BlendDataLibraries.html)는 실제 library data-block 목록과 append context를 설명한다. 문서의 버전이나 default를 사용자의 설치 값으로 복사하지 않는다. pose `matrix_basis`의 수집·재생은 기존 worker가 실제 사용하는 동일 property를 재사용한다.

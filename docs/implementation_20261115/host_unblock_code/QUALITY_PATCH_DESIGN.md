# 품질 차단 해제용 코드 초안 — 37d354e 기준

상태: **적용 설계·미실행 코드 초안**. 이 문서는 production 파일을 수정하지 않는다. 실제 MD `2026.1.237`의 raw 결과·좌표·UV·grainline 교정 자료가 이 세션에 없으므로 설치용 .237 qualification을 생성하거나 합격으로 표시하지 않았다.

## 1. 적용 위치와 먼저 얻어야 할 실제 결과

| 적용 위치 | 구체 수정 |
|---|---|
| 신규 내부 `host_measurement_capture.py` | 기존 signed `NativeSession`과 `ExportRunner.run_bundle`로 raw native getter와 OBJ를 수집. 결과는 물리 단위·대상·live 현재성을 아직 주장하지 않음 |
| `simulation_geometry.py::NativeObjGeometryObserver` | garment/avatar 동시 export인 `target_kind="joint"` 추가. 기존 request·receipt·artifact 인증 절차 재사용 |
| `garment_observation.py` | 단일 joint artifact의 검증된 scope→role mapping으로 garment/avatar를 partition. 두 독립 export를 한 sample로 합치지 않음 |
| 신규 내부 `host_uv_qualification.py` | 실제 native contour와 같은 OBJ의 UV 경계를 대응시키고 affine 후보·holdout·coverage를 계산 |
| `garment_quality.py` | v2를 일괄 거절하는 body-collision 분기를 단일 동일 artifact + 실제 role mapping 여부로 분기 |
| `shared/build_qualification.py` | .237 실제 raw 관측과 검증 계산이 통과한 feature만 `InstalledBuildContract`로 생성·배포. 과거 값 복사 금지 |
| `GarmentUVRestObserver.qualification_observer` | 빌드 교정과 매번 새 native target/contour/artifact 관측을 결합 |
| `GarmentDelivery` | 이 작업의 artifact 품질 결과를 기존 최종 OBJ 검증에 연결. ZPRJ roundtrip과 live repair는 별도 source 완성 전 제한 유지 |

첫 납품물은 `raw native getter 결과 + signed export receipt + 원본 OBJ + 실제 계산한 교정 보고`다. production garment의 full-scene qualification을 이 자료 수집의 선행조건으로 삼지 않는다. 아래 수집 함수는 전용 교정 session의 native 호출 승인·예산 연결이 별도로 구현되었다는 전제의 코드 초안이다. 그 연결은 현재 존재하는 것으로 간주하지 않으며 실행 담당 설계의 authoring intent/grant/budget 경로에 명시적으로 결합해야 한다. `NativeSession` 자체가 profile 3 전용이라는 뜻도 아니다. production Garment factory의 profile 3 제한과 raw 수집용 session 생성을 구분하고, protocol 2 연결을 v3로 가장하지 않는다.

## 2. 현재 실제 시그니처

이 초안은 다음 실제 함수 형태를 확인하고 작성했다.

```python
NativeSession.call(operation, *, timeout=120, internal_checkpoint=False,
                   internal_restore=False, observed_preconditions=(),
                   target_preconditions=None, job_context=None, step_id=None,
                   project_authorization=None)
NativeSession.read(workflow, kwargs=None)
ExportRunner(session, *, output_root, binding=None, runtime_fingerprint=None,
             approved_source_roots=(), protected_paths=(), inspectors=None,
             consumer=None, limits=InspectionLimits(), ...)
ExportRunner.run_bundle(*, filename, format, expected_files, required_level,
                       operation_factory, metadata, timeout=120,
                       require_uv=False, require_materials=False,
                       consumer_id=None, observed_preconditions=(),
                       quality_profile=None)
read_obj_geometry(path, *, limits=None, require_uv=False, ...)
```

`ExportRunner.run_bundle`의 `structure` 결과는 파일 구조와 native export를 확인한다. 이것을 실제 mm 좌표·선택·strain·원자적 capture의 증거로 사용하지 않는다.

## 3. Raw getter·OBJ 수집 코드

**신규 내부 모듈 후보 `host_measurement_capture.py`.** tool payload가 session/operation factory를 제공하지 못하게 설치 코드에서만 호출한다. 아래 옵션 입력은 현재 MD에서 읽은 typed descriptor와 실제로 승인한 export 값이다. 런타임 기본값을 조용히 상속하지 않고 정확한 필드 집합을 고정한다.

```python
from copy import deepcopy
from pathlib import Path

from .artifacts.mesh_observation import read_obj_geometry
from .artifacts.paths import InspectionLimits, checked_path, file_record
from .presets.export_profiles import ExportError, EXPORT_FIELD_TYPES
from .shared.codec import NativeCodec, canonical_bytes, digest, loads
from .workflows.export import ExportRunner

def api_operation(module, function, args):
    return {"kind": "api",
            "capability_id": f"api.{module}.{function}",
            "module": module, "function": function, "workflow": None,
            "args": list(args), "kwargs": {}}

def collect_read(session, module, function, args=(), *, timeout=30):
    # NativeSession.call already validates the installed binding and signed reply.
    operation = api_operation(module, function, args)
    result = session.call(operation, timeout=timeout)
    if result.get("api_outcome") != "success":
        raise ExportError(result.get("reason_code") or "RAW_NATIVE_READ_FAILED")
    if result.get("effect_state") == "unknown":
        raise ExportError("RAW_NATIVE_READ_UNKNOWN_OBSERVE_ONLY")
    return {
        "operation": operation,
        "request_id": result["request_id"],
        "native_result": deepcopy(result),
        "value": NativeCodec().decode(result["result"]),
    }

def collect_pattern_raw(session, pattern_index):
    # Do not invoke semantic binding's _unit guard before collecting calibration.
    # These are real current getters; each raw result is retained with its request.
    name = collect_read(session, "pattern_api", "GetPatternPieceName",
                        [pattern_index])
    shape = collect_read(session, "pattern_api", "GetPatternInputInformation",
                         [pattern_index])
    grain = collect_read(session, "pattern_api", "GetPatternPieceGrainDirection",
                         [pattern_index])
    return {"pattern_index": pattern_index, "name": name, "shape": shape,
            "grain_angle_raw": grain,
            "physical_unit": None, "grainline_vector_rest2d": None}

def collect_obj_raw(session, *, root, filename, option_values,
                    observed_option_types, unavailable_fields, limits=None):
    limits = limits or InspectionLimits()
    if session.evidence_origin != "md_native":
        raise ExportError("RAW_CAPTURE_NATIVE_SESSION_REQUIRED")
    # The existing static DTO schema is used, not invented field/type names.
    expected = set(EXPORT_FIELD_TYPES) - set(unavailable_fields)
    if set(option_values) != expected:
        raise ExportError("RAW_CAPTURE_EXPLICIT_OPTIONS_REQUIRED")
    for key in expected:
        if observed_option_types.get(key) != EXPORT_FIELD_TYPES[key]:
            raise ExportError("RAW_CAPTURE_OPTION_TYPE_UNOBSERVED:" + key)
    from .adapters.export import _typed_fields
    _typed_fields(option_values, {k: EXPORT_FIELD_TYPES[k] for k in expected})
    if not option_values["bExportGarment"] and not option_values["bExportAvatar"]:
        raise ExportError("RAW_CAPTURE_EMPTY_TARGET")
    if option_values.get("bExportAnimation", False):
        raise ExportError("RAW_CAPTURE_STATIC_ONLY")
    if any(option_values.get(k, False) for k in
           ("bSaveInZip", "bSaveColorWays", "bSaveColorWaysSingleFile")):
        raise ExportError("RAW_CAPTURE_SINGLE_STATIC_FILE_REQUIRED")
    roots = tuple(Path(p).resolve() for p in session.bridge.output_roots)
    root = checked_path(Path(root).resolve(), roots)
    options = {"$codec": "native", "type": "ImportExportOption",
               "fields": loads(canonical_bytes(option_values))}
    before = session.inspect()
    if before.source is not session:
        raise ExportError("RAW_CAPTURE_SNAPSHOT_SOURCE_MISMATCH")
    runtime = before.value["runtime_fingerprint"]
    operation_holder = {}
    def operation_factory(path):
        operation = api_operation("export_api", "ExportOBJW",
                                  [str(path), options])
        operation_holder["operation"] = operation
        return operation
    runner = ExportRunner(session, output_root=root, limits=limits)
    exported = runner.run_bundle(
        filename=filename, format="obj", expected_files=(filename,),
        required_level="structure", operation_factory=operation_factory,
        metadata={"kind": "raw_host_calibration_v1",
                  "runtime_fingerprint": runtime,
                  "option_values": deepcopy(option_values),
                  "physical_units_verified": False,
                  "native_selection_verified": False,
                  "live_repair_authority": False},
        require_uv=False, require_materials=False,
        observed_preconditions=("calibration_options_explicit",
                                "export_options_validated",
                                "fresh_output_approved"))
    # No retry after an unconfirmed request. A file appearing later is insufficient.
    if exported.get("complete") is not True:
        raise ExportError(exported.get("reason_code") or "RAW_EXPORT_UNCONFIRMED")
    after = session.inspect()
    if after.source is not session or after.value["runtime_fingerprint"] != runtime:
        raise ExportError("RAW_CAPTURE_RUNTIME_CHANGED")
    stage = checked_path(Path(exported["staging_path"]), roots)
    path = checked_path(stage / filename, (stage,))
    mesh = read_obj_geometry(path, limits=limits, require_uv=False)
    native = exported["native_result"]
    signed = [a for a in native.get("artifacts", [])
              if Path(a["path"]) == path]
    if len(signed) != 1 or signed[0].get("sha256") != mesh["artifact"]["sha256"]:
        raise ExportError("RAW_CAPTURE_SIGNED_PRIMARY_ARTIFACT_MISMATCH")
    record = {
        "kind": "raw_host_calibration_v1",
        "request_id": native["request_id"],
        "operation": operation_holder["operation"],
        "export": exported, "mesh": mesh,
        "before": deepcopy(before.value), "after": deepcopy(after.value),
        "physical_units_verified": False,
        "native_selection_verified": False,
        "atomic_capture_verified": False,
        "live_repair_authority": False,
    }
    record["content_sha256"] = digest({
        "operation": record["operation"],
        "request_id": record["request_id"],
        "artifact": mesh["artifact"], "runtime": runtime})
    return record
```

위 `unavailable_fields`는 caller가 임의 지정할 목록이 아니다. 기존 `ReviewedExportBinding.unavailable_field_evidence`와 같은 현재 runtime의 실제 실패 기록을 source 설치 코드가 확인한 경우만 허용한다. raw 수집 모듈의 진입점은 이 검증된 option observer 객체를 받게 구현한다.

**주의할 실제 공백:** 현재 `EXPORT_FIELD_TYPES`에는 `weldType`이 없다. `bSingleObject=False`를 unwelded 증거로 사용하지 않는다. .237에서 실제 exporter descriptor·값·반환 mesh를 수집한 뒤, 필드가 존재하는 경우 실제 타입과 값에 맞춘 typed option 지원을 별도 추가한다. `bWeld` 같은 미확인 필드나 enum 값을 추측해 넣지 않는다. raw collector는 이 상태에서도 raw 자료를 생산할 수 있지만 unwelded qualification은 생성하지 않는다.

Raw 자료를 다른 프로세스에서 다시 읽어 설치 record로 만들 때는 `simulation_geometry.NativeObjGeometryObserver._authenticated/_authenticated_v3`의 기존 command/receipt 인증 본문을 공통 helper로 추출해 재사용한다. 원문 수정을 허용하지 않는 exact runtime/config/document/request/contract/artifact 검사를 유지한다. 파일의 hash만 검사하는 새 인증기를 만들지 않는다.

### 3.1 ordinary protocol 2로 최초 교정을 시작하는 실제 연결

위 `NativeSession` 예시는 실제 native bridge session이 설치된 환경의 별도 경로다. `Engine.authoring_submission(kind="authoring.operation")`로 만든 rectangle 다음에 이 객체를 임의 생성하여 같은 권한이라고 가정해서는 안 된다. ordinary 경로에서는 기존 `OrdinaryArtifactAuthority`가 해당 export의 승인·grant·최종 plan·budget·scope·native 반환·원본 request/receipt·파일 hash를 검증한다. 다음 함수는 **그 ordinary 경로에서 실제로 반환된 ExportOBJW**를 파싱하는 내부 raw observer 초안이다. 새 export를 제출하지 않는다.

```python
from pathlib import Path
from .ordinary_artifacts import OrdinaryArtifactAuthority

def collect_ordinary_obj_raw(authority, request_id, *, approved_operation,
                             approved_scope):
    if type(authority) is not OrdinaryArtifactAuthority:
        raise ExportError("ORDINARY_ARTIFACT_AUTHORITY_REQUIRED")
    if (approved_operation.get("kind") != "api"
            or approved_operation.get("module") != "export_api"
            or approved_operation.get("function") != "ExportOBJW"):
        raise ExportError("RAW_ORDINARY_OBJ_REQUIRED")
    first = authority.authenticate(request_id,
        expected_operation=approved_operation, expected_scope=approved_scope)
    mesh = read_obj_geometry(Path(first["artifact"]["path"]),
                             limits=authority.limits, require_uv=False)
    if mesh["artifact"] != first["artifact"]:
        raise ExportError("RAW_ORDINARY_ARTIFACT_CHANGED")
    after = authority.authenticate(request_id,
        expected_operation=approved_operation, expected_scope=approved_scope)
    if first != after:
        raise ExportError("RAW_ORDINARY_AUTHORITY_CHANGED")
    return {"kind": "raw_host_calibration_v1", "mesh": mesh,
            "authority": first, "scope_kind": "historical_approved_export",
            "physical_units_verified": False,
            "native_selection_verified": False,
            "current_scene_verified": False,
            "atomic_capture_verified": False,
            "live_repair_authority": False}
```

`approved_operation`과 `approved_scope`는 설치된 parent/broker가 보관한 최종 승인 plan의 실제 stage 및 grant에서 얻는다. 공개 tool JSON으로 받아서는 안 된다. operation의 `_native_call_budget`가 있으면 승인된 최종 값 그대로 비교한다. rectangle의 authenticated settled request와 새로 서명된 현재 document scope를 trusted issuer가 대조한 뒤, **후속 export 전용 `probe_id="raw_obj_export_v1"` lease와 별도 stable intent**를 발행한다. 그 intent의 최종 plan은 exact `ExportOBJW(path, ImportExportOption)` 단일 operation이며 기존 Engine의 grant·native budget·journal 절차를 재사용한다. rectangle용 lease를 재사용하거나 rectangle을 다시 실행하지 않는다. output path는 export intent 승인 전에 고정하고 승인된 output roots에 포함한다. export 결과가 unknown이면 해당 journal에서 관측으로 해소하며 새 lease/intent를 발행해 export를 반복하지 않는다. 이 후속 lease/intent 연결도 적용 전 구현 과제다.

현재 존재하는 `ExportRunner.observe_ordinary_obj(authority, profile, binding, *, runtime_fingerprint, request_id, expected_scope)`도 같은 ordinary authority를 사용한다. 실제 option/profile binding이 준비된 후 재사용할 수 있다. 다만 현재 `OrdinaryObjExportObserver`는 garment XOR avatar를 강제하며 `sample_identity`를 발급하지 않는다. joint ordinary OBJ 관측은 이 단일-role 검사도 확장해야 하고, native bridge의 `new_artifact_sample`로 protocol 2 request를 가장하지 않는다. 최초 raw 관측은 위 raw observer로 확보하며, ordinary artifact가 production garment measurement에 입장하는 producer는 별도 구현 과제다.

## 4. 동일 OBJ의 garment/avatar 관측

### 4.1 기존 sampler의 최소 변경

`NativeObjGeometryObserver.__init__`의 target 검사만 아래처럼 확장하고, 기존 `_sample`의 서명·path·options·artifact 검사는 그대로 사용한다. `joint`는 raw artifact의 export 대상 의미이며 곧바로 native role mapping 합격을 뜻하지 않는다.

```python
targets = {
    "garment": (True, False),
    "avatar": (False, True),
    "joint": (True, True),
}
require(target_kind in targets, "SIMULATION_GEOMETRY_TARGET_KIND_INVALID")
garment, avatar = targets[target_kind]
require(self.profile.options.get("bExportGarment") is garment
        and self.profile.options.get("bExportAvatar") is avatar,
        "SIMULATION_GEOMETRY_EXPLICIT_TARGET_SCOPE_REQUIRED")
```

설치된 joint profile은 기존 `profile_from_mapping`, `ReviewedExportBinding`, `compile_export_options`를 사용한다. nominal 옵션의 raw 기록과 물리 교정이 완료된 production profile을 구분한다.

실제 호출 형태는 다음과 같다.

```python
profile = profile_from_mapping(joint_config["profile"])
binding_values = deepcopy(joint_config["binding"])
for key in ("inactive_fields", "unavailable_fields"):
    binding_values[key] = frozenset(binding_values.get(key, ()))
binding = ReviewedExportBinding(**binding_values)
runner = ExportRunner(
    session, output_root=Path(joint_config["output_root"]),
    binding=binding, runtime_fingerprint=binding.runtime_fingerprint)
observer = NativeObjGeometryObserver(
    session,
    lambda payload: runner.run(profile, filename=profile.expected_files[0]),
    profile_config=joint_config, target_kind="joint")
joint = observer(None)  # one signed export, one artifact, one acquisition identity
```

production garment parent 안에서는 기존 `garment_observation._BorrowedSession`과 `context.stages.call` 경유를 유지한다. 별도 writer/job을 새로 만들지 않는다.

**함께 바꿔야 하는 실제 호출 경로:** 현재 `GarmentMeasurementObserver.__init__`는 `garment_config, avatar_config`만 받고 역할별 export boolean을 강제한다. 따라서 위 sampler 수정만으로 joint export가 연결되지는 않는다. 설치 전용 `joint_config=None`을 추가하고, joint가 있으면 `self.configs/profiles/bindings`의 실제 export 항목을 `joint` 하나로 만든다. 역할별 native catalog/selection은 계속 `roles={garment, avatar}`로 유지한다. profile 검증의 대상 boolean은 `role in {"garment", "joint"}`와 `role in {"avatar", "joint"}`로 계산한다. `_preflight`의 role loop에서 export binding/profile/config를 찾을 때는 `export_role = "joint" if self.joint_config is not None else role`을 사용한다. qualification의 `profiles`와 UV source의 `profiles`는 실제 `self.configs`를 hash하므로 joint config가 바뀌면 기존 증거도 무효가 된다. 이는 내부 생성자·설치 source 변경 제안이며 public tool 인자 추가 제안이 아니다.

`observe`의 export loop는 joint 모드에서 한 번만 실행하고, 기존 `NativeObjGeometryObserver._sample`이 생성한 하나의 sample을 역할별 결과에 공유한다. `samples={"garment": joint, "avatar": joint}`라는 값만 복사해서는 안 되며 아래 전체 face partition과 실제 역할 source 검증을 먼저 완료해야 한다.

### 4.2 실제 역할 mapping을 얻는 제한된 교정 알고리즘

최초 교정 문서는 명확히 이름 붙인 비대칭 panel과 알려진 reference avatar를 사용한다. garment-only, avatar-only, joint raw export를 각각 수집한다. 이 세 파일이 같은 순간의 capture라고 주장하지 않는다. **고정된 교정 대상에서 exporter의 object/group label이 어느 역할을 나타내는지 확인하는 실험**이다.

아래 함수는 파일에 실제 있는 face geometry를 대조한다. 근접 좌표를 반올림해 합치거나 이름 prefix만으로 역할을 결정하지 않는다. 동일 위치의 avatar와 garment face가 모호하거나 exporter가 geometry를 다르게 쓰면 qualification을 생성하지 않는다.

```python
from collections import Counter, defaultdict

def face_key(mesh, face):
    # Exact serialized coordinates, orientation-independent; calibration only.
    return tuple(sorted(tuple(mesh["vertices"][i]) for i in face))

def role_scope_candidates(garment_only, avatar_only, joint):
    remaining = {
        "garment": Counter(face_key(garment_only, f)
                           for f in garment_only["faces"]),
        "avatar": Counter(face_key(avatar_only, f)
                          for f in avatar_only["faces"]),
    }
    scopes = defaultdict(set)
    for face, scope in zip(joint["faces"], joint["face_scopes"], strict=True):
        key = face_key(joint, face)
        choices = [role for role, counts in remaining.items() if counts[key] > 0]
        if len(choices) != 1:
            raise ValueError("JOINT_ROLE_FACE_AMBIGUOUS_OR_UNMATCHED")
        role = choices[0]
        remaining[role][key] -= 1
        token = (scope["object"], tuple(scope["groups"]))
        if not token[0] and not token[1]:
            raise ValueError("JOINT_ROLE_SCOPE_UNLABELLED")
        scopes[token].add(role)
    if any(count for counts in remaining.values() for count in counts.values()):
        raise ValueError("JOINT_ROLE_COVERAGE_INCOMPLETE")
    if any(len(roles) != 1 for roles in scopes.values()):
        raise ValueError("JOINT_ROLE_SCOPE_MIXED")
    return [{"object": obj, "groups": list(groups), "role": next(iter(roles))}
            for (obj, groups), roles in scopes.items()]
```

이 결과는 아직 `candidate`다. 다음이 있어야 설치용 mapping으로 바뀐다.

- 같은 runtime/옵션에서 실제 native 이름과 object/group 생성 규칙이 확인됨.
- 현재 native target별 이름/index/ref와 연결됨.
- 전체 face를 누락·중복 없이 한 역할·target에 배정.
- target 이름 중복·reorder·추가/제거 시 새 관측 또는 거절.
- 교정 범위를 넘는 여러 panel/object 조합을 자동 지원으로 승격하지 않음.

현재 `GarmentMeasurementObserver._partition`의 strict face scope matching을 재사용한다. 바깥 helper는 joint 전체 mesh를 role별 face subset으로 나누되 source face index를 유지하고, 그 뒤 target별 partition을 적용한다. 반환한 garment와 avatar는 같은 `artifact`·`sample_identity`를 공유한다. `new_artifact_sample`을 역할마다 두 번 호출하지 않는다.

원본 source face index를 유지하는 구체 구현은 다음처럼 전체 target을 한 번에 `_partition`에 넣는 방식이다. `roles`는 native catalog 및 설치된 scope mapping을 검증한 source 결과만 받는다. 위 candidate 함수를 이 인자로 바로 전달하지 않는다.

```python
def partition_joint(measurement, sample, coordinates, roles, avatar_ref):
    mesh = sample.evidence["mesh"]
    tagged = [(role, target) for role in ("garment", "avatar")
              for target in roles[role]["targets"]]
    if any(roles[role]["mapping_route"] != "qualified_native_obj_scopes"
           for role in ("garment", "avatar")):
        raise ValueError("JOINT_NATIVE_ROLE_SCOPE_MAPPING_REQUIRED")
    ids = [target["target_id"] for _, target in tagged]
    if len(set(ids)) != len(ids):
        raise ValueError("JOINT_TARGET_ID_COLLISION")
    scopes = [canonical_bytes(target["obj_scope"]) for _, target in tagged]
    if len(set(scopes)) != len(scopes):
        raise ValueError("JOINT_NATIVE_SCOPE_AMBIGUOUS")
    lookup = {key: (role, target) for key, (role, target) in zip(scopes, tagged)}
    face_roles = {"garment": [], "avatar": []}
    for index, scope in enumerate(mesh["face_scopes"]):
        key = canonical_bytes({"object": scope["object"], "groups": scope["groups"]})
        if key not in lookup:
            raise ValueError("JOINT_EXPORTED_FACE_TARGET_UNRESOLVED")
        face_roles[lookup[key][0]].append(index)
    if any(not face_roles[role] for role in face_roles):
        raise ValueError("JOINT_ROLE_MISSING")
    parts = measurement._partition(mesh, coordinates, {
        "mapping_route": "qualified_native_obj_scopes",
        "targets": [target for _, target in tagged],
    })
    selected_garments = {target["target_id"] for role, target in tagged
                         if role == "garment" and target["selected"]}
    selected_avatars = {target["target_id"] for role, target in tagged
                       if role == "avatar" and target["selected"]}
    if selected_avatars != {avatar_ref} or not selected_garments:
        raise ValueError("JOINT_SELECTED_TARGETS_INVALID")
    for part in parts.values():
        if part.get("source_artifact") != mesh["artifact"]:
            raise ValueError("JOINT_PARTITION_SOURCE_ARTIFACT_MISMATCH")
    return ({key: parts[key] for key in selected_garments}, parts[avatar_ref],
            face_roles)
```

위 `face_roles`는 전체 face를 중복 없이 역할에 배정한 계산 결과다. source가 검증한 selection digest·현재 native getter/export receipt와 함께 producer 내부 기록에 저장한다. 선택하지 않은 target도 전체 mapping 검증에는 포함하고, 최종 측정 범위는 기존처럼 선택된 target만 포함한다.

### 4.3 collision 평가 분기

현재 `garment_quality.evaluate`의 `garment_artifact_observation_v2` 일괄 거절을 아래와 같은 **파일·acquisition·role mapping 검사**로 교체한다. 이는 `native_atomic_capture_verified`나 `live_repair_authority`를 True로 바꾸는 작업이 아니다.

```python
from .garment_sample_identity import require_same_artifact_sample

def require_joint_serialized_geometry(observation):
    samples = observation["sample_identities"]
    require_same_artifact_sample(samples["garment"], samples["avatar"])
    artifact = samples["garment"]["artifact"]
    if (observation["artifacts"]["garment"] != artifact
            or observation["artifacts"]["avatar"] != artifact):
        raise ValueError("JOINT_ARTIFACT_BINDING_MISMATCH")
    proof = observation.get("joint_role_partition") or {}
    if (proof.get("route") != "installed_obj_role_scopes_v1"
            or proof.get("artifact_sha256") != artifact["sha256"]
            or not proof.get("source_receipts")
            or not proof.get("selection_binding_sha256")):
        raise ValueError("JOINT_ROLE_PARTITION_UNQUALIFIED")
    role_faces = proof.get("source_face_indices_by_role") or {}
    garment_faces, avatar_faces = role_faces.get("garment"), role_faces.get("avatar")
    count = proof.get("source_face_count")
    if (type(count) is not int or count <= 0
            or type(garment_faces) is not list or type(avatar_faces) is not list
            or not garment_faces or not avatar_faces
            or any(type(i) is not int or not 0 <= i < count
                   for i in garment_faces + avatar_faces)
            or len(garment_faces) + len(avatar_faces) != count
            or len(set(garment_faces + avatar_faces)) != count):
        raise ValueError("JOINT_ROLE_FACE_PARTITION_INCOMPLETE")
    for role, meshes in (("garment", observation["garments"].values()),
                         ("avatar", (observation["avatar"],))):
        for mesh in meshes:
            if (mesh.get("source_artifact") != artifact
                    or not set(mesh["source_face_indices"]) <= set(role_faces[role])):
                raise ValueError("JOINT_ROLE_MESH_BINDING_MISMATCH")
    # Producer admission must already have verified these source receipts and
    # exact role/target mapping; this consumer cannot accept caller JSON proofs.
    return artifact

# In the existing thin_surface_collision branch:
if observation.get("observation_contract") == "garment_artifact_observation_v2":
    require_joint_serialized_geometry(observation)
focused = _region_faces(observation, region) if region is not None else None
clearance = measure_surface_clearance(garments, avatar, focused_faces=focused)
```

`joint_role_partition`은 source 내부 추가 필드다. production admission에서 `measurement.admits(observation)`와 producer가 보관한 observation hash를 사용한다. 공개 payload의 같은 이름 dictionary를 증거로 받아서는 안 된다. 보고 결과는 `serialized_artifact_geometry`, `native_atomic_capture_verified=False`, `live_repair_authority=False`를 유지한다.

## 5. UV source를 실제 데이터 생산으로 연결

### 5.1 현재 native contour 수집·파싱

`GetPatternInputInformation`의 raw 응답을 먼저 수집한다. 현재 구현이 지원하는 parser는 아래 schema다. .237에서 형태가 다르면 raw 응답을 보존하고 `NATIVE_CONTOUR_SCHEMA_UNSUPPORTED`로 끝낸다. 과거 schema로 억지 변환하지 않는다.

```python
from .shared.codec import loads, canonical_bytes
from .shared.native_pattern_binding import _rows, _point, _index

def parse_linear_native_contour(raw, expected_name):
    payload = loads(raw) if type(raw) is str else loads(canonical_bytes(raw))
    rows = payload.get("Pattern InputInformation")
    if not isinstance(rows, list) or len(rows) != 1:
        raise ValueError("NATIVE_CONTOUR_SCHEMA_UNSUPPORTED")
    pattern = rows[0]
    if pattern.get("Pattern name") != expected_name:
        raise ValueError("NATIVE_CONTOUR_TARGET_CHANGED")
    children = pattern.get("Children Information")
    if (not isinstance(children, list) or len(children) != 2
            or children[1].get("Shape type") != "Base Line"):
        raise ValueError("NATIVE_CONTOUR_LINEAR_BASE_ONLY")
    base = children[1]
    points = _rows(base["PointList"], "Point count", "Point index")
    lines = _rows(base["LineList"], "Line count", "Line index")
    if len(points) < 3 or len(lines) != len(points):
        raise ValueError("NATIVE_CONTOUR_LAYOUT_INVALID")
    if any(line.get("Line type") != "Straight type" for line in lines):
        raise ValueError("NATIVE_CONTOUR_CURVE_SOURCE_REQUIRED")
    return {
        "shape_index": _index(base["Shape index"]),
        "points_native": [_point([p["Point positionX"], p["Point positionY"]])
                          for p in points],
        "line_lengths_native": [line["Line length"] for line in lines],
        "unit": None,  # filled only by current build's independently checked scale
    }
```

현재처럼 각 outline segment의 `GetLineLength(index, segment)` 및 `GetLineLength(index, child, segment)`를 실제로 읽어 getter끼리 일치하는지도 확인한다. 이것만으로 mm를 증명하지 않는다. mm 해석은 독립 치수 reference 또는 현재 build의 검증된 unit 계약에 연결한다.

### 5.2 같은 OBJ의 UV 경계와 affine 변환

UV 경계는 `face_corners`의 vt index adjacency에서 구한다. 내부 edge는 2회, 외곽은 1회 출현해야 하며 단일 closed loop·각 boundary vertex degree 2를 요구한다. 좌표가 가깝다고 정점을 weld하거나 convex hull로 concavity를 없애지 않는다. 첫 source는 holes·여러 boundary loop·curved native contour를 지원하지 않으며 이유를 반환한다.

```python
from collections import Counter, defaultdict
import math

def ordered_uv_boundary(mesh):
    texcoords = mesh["texture_coordinates"]
    edges = Counter()
    for face, corners in zip(mesh["faces"], mesh["face_corners"], strict=True):
        if len(face) != 3 or len(corners) != 3:
            raise ValueError("UV_BOUNDARY_TRIANGLES_REQUIRED")
        ids = []
        for vertex, corner in zip(face, corners, strict=True):
            if (len(corner) != 3 or corner[0] != vertex
                    or type(corner[1]) is not int
                    or not 0 <= corner[1] < len(texcoords)):
                raise ValueError("UV_BOUNDARY_FACE_CORNER_INVALID")
            ids.append(corner[1])
        if len(set(ids)) != 3:
            raise ValueError("UV_BOUNDARY_DEGENERATE_TRIANGLE")
        edges.update(tuple(sorted((a, b))) for a, b in zip(ids, ids[1:]+ids[:1]))
    if not edges or any(count > 2 for count in edges.values()):
        raise ValueError("UV_BOUNDARY_NONMANIFOLD")
    adjacency = defaultdict(set)
    for (a, b), count in edges.items():
        if count == 1:
            adjacency[a].add(b)
            adjacency[b].add(a)
    if not adjacency or any(len(neighbors) != 2 for neighbors in adjacency.values()):
        raise ValueError("UV_BOUNDARY_CLOSED_LOOP_REQUIRED")
    start = min(adjacency)
    ordered, visited, previous, current = [], set(), None, start
    while True:
        if current in visited:
            raise ValueError("UV_BOUNDARY_REVISITED_VERTEX")
        ordered.append(current)
        visited.add(current)
        candidates = sorted(adjacency[current] - ({previous} if previous is not None else set()))
        next_index = candidates[0]
        if next_index == start:
            break
        previous, current = current, next_index
    if len(ordered) != len(adjacency):
        raise ValueError("UV_BOUNDARY_MULTIPLE_LOOPS_UNSUPPORTED")
    points = [texcoords[index] for index in ordered]
    if any(len(point) != 2 or any(type(x) not in (int, float) or not math.isfinite(x)
                                 for x in point) for point in points):
        raise ValueError("UV_BOUNDARY_COORDINATES_INVALID")
    return ordered, points
```

이 함수는 parser가 정한 mesh 크기 제한 안에서 동작하며 방문 여부를 set으로 유지한다. 경계 정점 수가 affine 후보 함수의 허용 범위를 넘으면 unsupported를 반환한다.

순서가 있는 UV boundary와 실제 native contour가 확보되면 각 cyclic shift/방향 후보를 검사한다. 첫 세 비공선 대응으로 affine을 구하고 나머지 독립 점으로 잔차를 검사한다. 결과가 유일하지 않으면 임의로 하나를 고르지 않는다. 대칭 rectangle만으로 angle/mirror를 교정할 수 없으므로 초기 교정 shape는 비대칭 다각형을 사용한다.

```python
import math

def affine_from_three(uv, xy):
    (u0, v0), (u1, v1), (u2, v2) = uv
    det = (u1-u0)*(v2-v0) - (u2-u0)*(v1-v0)
    if not math.isfinite(det) or abs(det) <= 1e-12:
        raise ValueError("UV_ANCHORS_COLLINEAR")
    result = []
    for axis in (0, 1):
        d1, d2 = xy[1][axis]-xy[0][axis], xy[2][axis]-xy[0][axis]
        a = (d1*(v2-v0)-d2*(v1-v0))/det
        b = ((u1-u0)*d2-(u2-u0)*d1)/det
        result.append([a, b, xy[0][axis]-a*u0-b*v0])
    return result

def transform2(matrix, point):
    u, v = point
    return [a*u+b*v+c for a, b, c in matrix]

def unique_boundary_transform(uv_boundary, native_mm_boundary, tolerance_mm):
    n = len(uv_boundary)
    if n != len(native_mm_boundary) or not 4 <= n <= 256:
        raise ValueError("UV_BOUNDARY_NATIVE_LAYOUT_UNSUPPORTED")
    if not math.isfinite(tolerance_mm) or tolerance_mm <= 0:
        raise ValueError("UV_MEASURED_TOLERANCE_REQUIRED")
    anchors = next(([(i+j) % n for j in (0, 1, 2)] for i in range(n)
                    if abs((uv_boundary[(i+1) % n][0]-uv_boundary[i][0]) *
                           (uv_boundary[(i+2) % n][1]-uv_boundary[i][1]) -
                           (uv_boundary[(i+2) % n][0]-uv_boundary[i][0]) *
                           (uv_boundary[(i+1) % n][1]-uv_boundary[i][1])) > 1e-12), None)
    if anchors is None:
        raise ValueError("UV_BOUNDARY_DEGENERATE")
    candidates = []
    for direction in (1, -1):
        for shift in range(n):
            target = [native_mm_boundary[(shift+direction*i) % n] for i in range(n)]
            matrix = affine_from_three([uv_boundary[i] for i in anchors],
                                       [target[i] for i in anchors])
            errors = [math.dist(transform2(matrix, p), q)
                      for p, q in zip(uv_boundary, target, strict=True)]
            if max(errors) <= tolerance_mm:
                candidates.append((matrix, max(errors)))
    if len(candidates) != 1:
        raise ValueError("UV_NATIVE_TRANSFORM_AMBIGUOUS_OR_UNQUALIFIED")
    return candidates[0]
```

이 후보 matrix를 `garment_uv_rest.map_uv_panel`에 전달해 모든 triangle의 native contour coverage·면적·overlap을 계산한다. scale/mirror의 물리 의미는 별도 독립 교정에서 확인해야 한다. 독립 기준 없는 fit을 `transform_validation_receipts`로 사용하지 않는다. 초안의 `tolerance_mm`는 고정된 source profile의 실제 측정 정밀도로 정하며, 성공할 때까지 확대하지 않는다. 실제 OBJ 외곽에 native corner보다 많은 공선 mesh 정점이 있으면 현재 함수는 unsupported를 반환한다. 이를 지원할 때는 경계상의 원본 vertex 대응을 보존하며 실측 허용오차 이내인 공선점만 축약하는 별도 계산이 필요하다.

```python
from .garment_uv_rest import map_uv_panel

def current_uv_geometry_candidate(mesh, native_mm_boundary, tolerance_mm, *,
                                  source_paths_sha256):
    # native_mm_boundary must come from the qualified current unit conversion.
    # mesh is the current admitted panel partition, not an unrelated raw OBJ.
    if not mesh.get("source_artifact"):
        raise ValueError("UV_CURRENT_PARTITION_ARTIFACT_REQUIRED")
    source_vt_indices, uv = ordered_uv_boundary(mesh)
    matrix, maximum_error = unique_boundary_transform(
        uv, native_mm_boundary, tolerance_mm)
    determinant = matrix[0][0]*matrix[1][1] - matrix[0][1]*matrix[1][0]
    candidate = {
        "uv_to_pattern_mm": matrix,
        "orientation": "preserved" if determinant > 0 else "mirrored",
        "tolerance_mm": tolerance_mm,
        "native_contours_mm": [native_mm_boundary],
        "source_paths_sha256": source_paths_sha256,
        "grainline": None,
    }
    coverage = map_uv_panel(mesh, candidate)
    return {"candidate": candidate, "coverage": coverage,
            "source_boundary_vt_indices": source_vt_indices,
            "maximum_boundary_residual_mm": maximum_error}
```

`source_paths_sha256`는 실제 plan panel에 대한 기존 `digest(_source_paths(panel))`이며 caller가 고른 문자열이 아니다. 반환값은 계산 후보와 coverage일 뿐이다. 설치 source가 독립 교정의 orientation/scale, 현재 native target/path, 서명된 getter/export를 확인한 뒤에만 `validation_receipts` 및 `transform_validation_receipts`가 있는 `_qualify`용 결과에 포함한다. `map_uv_panel`을 통과했다는 이유만으로 위 함수가 proof를 발행하지 않는다.

### 5.3 source callback의 구체 조립

`GarmentUVRestObserver._qualify`가 요구하는 최종 object는 다음 실제 값으로 만든다.

- `scope`: 같은 session의 `measurement._snapshot(context, artifact_scope=True)`에서 얻는다. 초기 preflight 전에는 `current_scope()`의 기본 v1 경로에 의존하지 않는다.
- `profiles`: 실제 사용하는 measurement config의 digest.
- `panels`: 새 native getter에서 파싱한 contour, native target, source path의 대조 결과.
- `uv_to_pattern_mm`: 위 유일 후보와 모든 face coverage를 통과한 matrix.
- `sample_artifact_sha256/sample_id`: `measurement.admits(observation)`이 수용한 해당 OBJ의 acquisition.
- `grainline`: 현재 getter의 scalar와 독립 측정한 각도 기준을 결합한다. 기준이 없으면 None이다. UV 축을 그대로 warp 방향으로 사용하지 않는다.
- receipts: 실제 getter/export의 request·서명·artifact 참조를 기록한다. 빈 합격 증명을 생성하지 않는다.

현재 `GarmentUVRestObserver.capture`는 export 전에 호출되므로 초기 callback은 build calibration과 현재 native target/contour를 반환한다. 현재 sample을 받은 callback은 해당 sample 자체에서 UV boundary/matrix/coverage를 다시 계산한다. 이 두 단계를 별도 함수로 나누고 초기 관측에 미래 artifact hash를 요구하지 않는다.

## 6. .237 기록 생성 조건과 source 등록

문자열 `2026.1.237`을 등록하는 것만으로 구현이 끝나지 않는다. 다음 값은 현재 host에서 얻어야 한다.

```python
InstalledBuildContract(
    feature=measured_feature,
    executable_sha256=observed_identity.executable_sha256,
    md_build=observed_identity.md_build,
    python_abi=observed_identity.python_abi,
    dispatcher_version=source_contract()["dispatcher_version"],
    source_version=source_contract()["source_version"],
    signatures=signature_rows(runtime_signatures(runtime_manifest, used_api_keys)),
    calibration_json=canonical_bytes(computed_calibration).decode("utf-8"),
    evidence_id=validated_raw_bundle_sha256,
    legacy=False,
)
```

`observed_identity`는 executable/build/ABI를 실제 관측하는 실행 담당 collector의 결과이고, `computed_calibration`은 독립 reference와 raw mesh/getter를 대조해 계산한 값이다. `validated_raw_bundle_sha256`는 재인증한 request/response/artifact bundle의 digest다. 위 코드는 producer의 마지막 조립 단계이며 tool payload JSON을 설치 record로 바꾸는 API로 공개하지 않는다.

feature별 생성 조건:

| feature | record를 생성할 수 있는 조건 |
|---|---|
| pattern 2D unit | raw point/line getter와 독립적인 알려진 치수 기준이 일치. 현재 구현은 mm 외 unit mapping을 처리하지 않으므로 다른 scale을 변환 구현 없이 등록하지 않음 |
| export physical coordinates | 알려진 비대칭 3D reference의 export에서 scale/axes/mirror를 측정하고 별도 점·변으로 잔차 확인. export끼리의 비교만으로는 독립 물리 reference가 되지 않음 |
| export selection/role scope | native catalog와 실제 face scope 전체가 누락·중복 없이 대응. 해당 export 옵션에 한정 |
| UV native mapping | 새 native contour, 같은 artifact의 UV, 유일한 affine, 독립 holdout과 전체 area/overlap/coverage가 성립 |
| grainline | angle getter/setter의 일치에 더해 실제 관측한 zero axis·양의 회전·주기가 확보됨 |

`same_export_uv_rest_v2`와 `thin_unwelded_measurement_v2`의 현재 target proof는 정적 build registry에 저장하지 않는다. build proof를 재사용하되 현재 source가 대상·pose·profile·artifact에 맞춰 새 관측을 생성한다.

## 7. 이 초안으로 구현할 범위와 남는 범위

- 구체적으로 구현할 코드: raw 수집 진입점, native contour parser, joint artifact의 역할 대응 후보 생성, 같은 파일의 collision 판정, UV affine/coverage 계산, source callback 연결.
- 실제 host에서 확정할 값: .237의 실제 DTO/JSON schema, export target/UV/grainline의 의미, 좌표 reference와의 일치. raw가 확보되기 전에는 None/unsupported를 유지한다.
- seam endpoint/interval/direction: UV mapping으로 대신할 수 없다. 현재 `seam_observer()`는 planar 전용이므로 별도 source 연결이 필요하다.
- live repair: 같은 OBJ의 collision 통과는 후속 native mutation 권한이 아니다. parent owner와 실제 solver/capture 경계를 처리하는 source가 별도로 필요하다.
- editable ZPRJ: 현재 `GarmentDelivery`의 v2 허용 범위는 final_quality뿐이다. joint OBJ 개선으로 `GARMENT_DELIVERY_PROJECT_ROUNDTRIP_SOURCE_UNAVAILABLE`을 지우지 않는다. 실제 reopen·semantic/3D readback source가 필요하다.

## 근거 소스

모든 소스는 `37d354e719c8e717f2bcb8500e513980bfa6bc4d`에 고정했다.

- `native_runtime.py::NativeSession.call/read`
- `workflows/export.py::ExportRunner.run/run_bundle`
- `workflows/export.py::ExportRunner.observe_ordinary_obj`
- `ordinary_artifacts.py::OrdinaryArtifactAuthority.authenticate`
- `ordinary_export_observation.py::OrdinaryObjExportObserver.observe`
- `adapters/export.py::compile_export_options/export_operation`
- `presets/export_profiles.py::EXPORT_FIELD_TYPES/ReviewedExportBinding`
- `simulation_geometry.py::NativeObjGeometryObserver`
- `artifacts/mesh_observation.py::read_obj_geometry`
- `garment_observation.py::_preflight/_partition/observe`
- `garment_quality.py::evaluate`
- `garment_uv_rest.py::_qualify/map_uv_panel/current`
- `shared/native_pattern_binding.py::observe`
- `shared/native_grainline.py::qualify/_observed_vector`
- `shared/build_qualification.py::InstalledBuildContract/installed_build_contracts`

본 코드 초안은 현재 SDK 계약을 채우는 실행 구현의 출발점이며, 전체 파일을 그대로 production에 복사해 모든 기능이 작동한다고 주장하는 완성 패치가 아니다. 이번 작성 중 테스트·MD 실행·production 변경을 수행하지 않았다.


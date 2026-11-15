# 최초 교정 실행과 소유 프로젝트 복원: 적용할 코드 설계

기준: `37d354e719c8e717f2bcb8500e513980bfa6bc4d`  
상태: **적용 전 코드 설계**. 아래 신규 함수·테이블은 현재 저장소에 설치되어 있지 않다. 이 문서를 작성하면서 애플리케이션 코드, 테스트, MD, 설정 또는 원격 branch를 변경하지 않았다.

## 1. 해결할 직접 문제

현재 `garment_execution_scope._owned_observation()`은 원본과 다른 PID를 요구한다(L92–94). 기존 `windows_md_launch.launch_fixed_md()`는 MD process가 하나라도 존재하면 새 실행을 거절한다(L114–115). 따라서 원본이 켜진 같은 환경에서 기존 launcher를 그대로 사용해 owned-project 인스턴스를 공급할 수 없다.

또한 생산 경로는 다음을 이미 갖춘 source를 요구한다.

- `compile_execution_scope()` L161–166: roundtrip receipt 및 전체 필수 보존 상태.
- `NativeGarmentAuthoringFactory.run_parent()` L247–257: full-scene source와 qualification 이후 initial checkpoint.
- `OwnedProjectCheckpointAdapter.preflight_parent()` L332–366: runtime·scope·개별 상태의 근거와 native-call bound.
- `OwnedProjectStateSource.observe/rebind()` L30–50: 아직 구체 공급 구현이 없는 추상 메서드.

이 admission은 생산 작업에 필요하다. 최초 교정 증거를 생산하는 경로도 이 admission에 넣으면 시작할 수 없으므로, **폐기 가능한 전용 환경의 제한된 교정 producer를 별도로 구현**한다. 생산 보호 조건을 낮추는 변경은 포함하지 않는다.

## 2. 첫 지원 환경

첫 구현 대상은 **기존 작업용 MD가 실행 중이지 않은 별도 Windows host 또는 실제로 분리된 실행 환경**이다. 그 환경에서 기존 `launch_fixed_md()`의 단일 실행·unknown 재실행 금지·실행 파일/Windows 사용자/세션 확인을 재사용한다.

새 프로세스 외에 실제 ordinary protocol-2 dispatcher 활성화가 필요하다. launcher 성공을 dispatcher 활성화로 취급하지 않으며, v3 installer에 결합된 `NativeBootstrap.start()`를 ordinary plugin 시작 함수로 사용하지 않는다. 이 교정 경로가 생산 `NativeBridge`/`NativeSession`을 대체하지는 않는다.

기존 작업용 인스턴스의 launch guard는 변경하지 않는다. 같은 host의 두 번째 MD instance는 실제 제품 및 bridge 격리 지원을 확인한 뒤 별도 기능으로 구현한다. 현재 같은 PID의 새 문서를 독립 process라고 처리하지 않는다.

전용 환경의 새 MD 프로세스는 아직 물리 교정된 프로세스가 아니다. 최초 교정 권한은 고정된 calibration case 실행에만 유효하다. 이 권한으로 일반 `GarmentSpec`, 사용자 문서 변경, consumer 완료 또는 full-scene 보존을 승인하지 않는다.

별도 host의 교정 환경을 마련했다는 사실만으로 현재 생산 `owned_project`의 `original` 관측 계약이 충족되지는 않는다. 생산 경로에는 실제 원본 instance/document와 보호 경로의 관측을 별도로 연결해야 한다. 서로 다른 host의 PID 숫자만 비교해 격리를 증명하거나, 없는 원본 관측을 합성하지 않는다.

## 3. 재사용할 실제 실행 경로

새 public MCP tool/job kind를 만들 필요가 없다.

```text
고정된 설치 probe + 실제 전용 host 관측
  → Engine.authoring_submission(kind="authoring.operation")
  → security.authorize_intent()
  → broker.authoring.register_authoring_session()
  → run_authoring_job(): prepare_request → record_prepared → submit_prepared
  → shared.authoring_scope.admit_native()
  → 고정 calibration workflow
  → authenticated_settlement()
```

이 흐름의 `windows_legacy` 경로는 `NativeSession` 기반 생산 garment 부모의 full-scene restore 선행을 호출하지 않는다.

재사용되는 계약:

- `Engine.authoring_submission()` L169–290의 intent 중복 확인, final plan 정규화, `expected_document_scope`, 정확 승인, broker 제출.
- `register_authoring_session()` L90–149의 승인 서명·plan·실제 document 재관측, 단일 writer.
- `shared.authoring_scope.admit_native()` L147–253의 승인 operation·owner·원본 dispatch·confirmed prefix 검증 및 native entry CAS.
- `authenticated_settlement()`의 signed receipt correlation과 기존 no-replay 처리.

교정 workflow 이름 예시는 `calibration_rectangle_2d_v1`이다. 실제 probe는 설치 코드에 고정하며 caller가 Python 코드, SDK 함수명 목록, 신규 callback 또는 위험 분류를 공급하지 못하게 한다. capability는 해당 native 작업의 실제 위험을 유지한다.

## 4. CalibrationLease: 권한 근거와 상태

### 4.1 발행 주체

신규 내부 함수 `acquire_calibration_lease()`는 **설치된 host observer**만 호출할 수 있다.

발행에 사용하는 원천은 다음과 같다.

1. 기존 WMI launcher가 기록한 `state="created"`와 `attempt_id`, PID 및 `record.process_identity`.
2. `observe_process_identity()`로 다시 읽은 동일 프로세스의 생성 시각·실행 파일 identity.
3. 실제 dispatcher의 서명된 `observe_authoring()` 결과와 동일 instance.
4. 설치된 calibration case 설정에 고정된 output root와 source case의 코드 hash.
5. 해당 폐기 가능 환경에서 고정된 사례 실행을 허용한 실제 승인 범위.

read-only raw capture JSON, caller의 `owned=true`, host 이름 문자열, `verified=true`는 lease 발행 근거가 아니다. 프로세스 존재만으로 폐기 가능 문서 소유권을 만들지 않는다. 설치된 observer가 실제 새 프로세스·폐기 승인 범위·분리된 runtime/output root를 확인해야 한다. 원본 작업 문서가 없는 전용 교정 환경에 생산 `owned_project`의 original identity나 full-scene source를 선행 요구하지 않는다. 원본 문서가 존재하거나 접근 가능한 환경이라면 그 보호 범위가 확인되지 않은 상태로 lease를 발행하지 않는다.

### 4.2 데이터

아래는 새 내부 저장 계약 제안이다.

```python
@dataclass(frozen=True)
class CalibrationLease:
    lease_id: str
    launch_attempt_id: str
    instance: dict
    document_id: str
    document_epoch: int
    runtime_key: str
    probe_id: str
    source_case_sha256: str
    output_root: str
    native_call_limit: int
    expires_at: float
    # export-only 후속 사례에만 사용: issuer가 기존 signed journal에서 채운다.
    predecessor_request_id: str | None = None
    predecessor_intent_id: str | None = None
    predecessor_plan_sha256: str | None = None
    predecessor_result_sha256: str | None = None
    # 다음 세 값은 broker가 실제 승인된 final plan으로 채운다.
    intent_id: str | None = None
    plan_sha256: str | None = None
    grant_id: str | None = None
```

필드의 의미는 source·instance·승인 범위를 묶는 것이다. `document_epoch`는 기존 managed authoring identity이며 물리 revision으로 승격하지 않는다.

저장은 기존 broker `jobs.sqlite3`에 additive table을 두는 안이다. 이 schema 추가는 적용 단계의 변경 범위에 포함한다.

```sql
CREATE TABLE calibration_leases(
  lease_id TEXT PRIMARY KEY,
  state TEXT NOT NULL,
  payload_json BLOB NOT NULL,
  intent_id TEXT,
  plan_sha256 TEXT,
  grant_id TEXT,
  request_id TEXT,
  result_json BLOB
);
```

상태는 `acquired → bound → claimed → settled`로 진행한다. 중간 오류·응답 소실은 기존 authoring dispatch 상태와 함께 observe-only로 유지한다. lease를 새 요청에 재활용하거나 시간이 지났다는 이유로 `acquired`로 되돌리지 않는다.

rectangle 생성과 후속 raw OBJ export는 **서로 다른 고정 사례와 서로 다른 일회성 lease**다. `acquire_export_calibration_lease()`는 설치된 issuer가 기존 journal에서 rectangle의 authenticated 성공 receipt 및 완료된 prefix를 확인하고, 현재 실제 process/document/source 관측을 다시 대조한 뒤 export-only lease를 만든다. `predecessor_request_id`, `predecessor_intent_id`, `predecessor_plan_sha256`, `predecessor_result_sha256`에는 해당 rectangle의 실제 request·intent·final plan·검증된 result digest를 기록한다. caller가 전달한 성공 JSON이나 수집기 파일 hash로 이를 채우지 않는다. rectangle lease를 다시 `bound`로 돌리거나 export에 재사용하지 않는다.

export-only lease는 **exact `api.export_api.ExportOBJW` operation**·source hash·출력 root·예산·해당 predecessor에만 유효하다. workflow로 포장하지 않는다. lease 조회 키는 서명·승인된 final `plan.calibration`에서 얻고, SDK kwargs에는 `_native_call_budget`만 둔다. 실제 export 인자는 `args=[path, typed ImportExportOption DTO]`로 유지하므로 기존 `OrdinaryArtifactAuthority`와 품질 문서의 `collect_ordinary_obj_raw()`가 같은 direct export receipt를 검증할 수 있다.

동일 predecessor와 export case에 대한 발행은 durable journal에서 하나의 lease/intent로 결합하고, 응답 소실 시 기존 상태만 조회한다. unknown export를 해결하려고 새 lease·intent를 자동 발행하지 않는다. native export entry의 현재 사례 전제는 실제 getter로 확인한다. managed `document_epoch` 동일성만으로 rectangle geometry 불변이나 live atomic capture를 주장하지 않는다. 이 후속 단계는 raw artifact를 생산하며 물리 단위·UV/native 대응·보존 qualification을 부여하지 않는다.

### 4.3 정확한 hook: broker의 승인 transaction

`Engine.authoring_submission()`은 checkpoint 삽입, native budget admission 삽입 등으로 plan을 정규화한다. **초기 입력 plan hash를 lease의 승인 hash로 저장하면 안 된다.**

신규 `bind_calibration_intent()`의 저장 위치는 `broker.authoring.register_authoring_session()`의 기존 `BEGIN IMMEDIATE` 안이다. 이 함수가 이미 final plan hash와 승인 서명 및 실제 scope를 확인했으므로, 새 grant를 저장하는 L132–139 근처에서 함께 실행한다.

```python
# register_authoring_session()의 기존 transaction 안: 적용할 삽입 위치
grant = {...}  # 기존 authoring_v1 grant 작성 로직 유지
if has_installed_calibration_operation(intent["plan"]):  # 신규 엄격 판별 함수
    bind_calibration_intent(
        connection,
        intent=intent,
        approval_receipt=receipt,
        observed=actual,
        grant_id=grant["grant_id"],
    )
# 기존 authoring_sessions / authoring_owners INSERT와 같은 COMMIT
```

`bind_calibration_intent()`는 installed rectangle workflow 또는 exact raw OBJ API case, source case hash·lease instance·document·output root·예산을 대조하고 `acquired → bound`를 CAS로 바꾼다. export의 lease ID와 predecessor는 final `plan.calibration`에서 읽고 실제 DB lease와 대조한다. metadata 자체를 소유권 선언으로 사용하지 않는다. 동일 intent의 재조회는 기존 row를 반환하며 서로 다른 plan 또는 grant로 다시 bind하지 않는다.

### 4.4 정확한 hook: native entry와 lease 소비를 같은 transaction으로 묶기

새 lease claim을 `admit_native()` 호출이 끝난 뒤 별도 commit으로 실행하면 기존 dispatch entry와 lease 소비 사이에 틈이 생긴다. **기존 `admit_native()`에서 operation과 grant를 모두 검증한 후, L245의 owner/dispatch UPDATE 직전에 같은 SQLite connection으로 claim한다.**

```python
# shared.authoring_scope.admit_native()의 기존 BEGIN IMMEDIATE 안
# 기존 plan, exact operation, risk, owner, dispatch 검증 이후
calibration_claim = None
if (operation.get("kind") == "workflow"
        and operation.get("workflow") == "calibration_rectangle_2d_v1"):
    calibration_claim = claim_native_calibration_scope(
        connection,
        request=request,
        plan=plan,
        grant=grant,
        instance=instance,
        observation=observation,
        runtime_root=runtime_root,
    )
elif (plan.get("calibration", {}).get("probe_id") == "raw_obj_export_v1"
        and operation.get("kind") == "api"
        and operation.get("module") == "export_api"
        and operation.get("function") == "ExportOBJW"):
    calibration_claim = claim_native_export_scope(
        connection, request=request, plan=plan, grant=grant,
        instance=instance, observation=observation, runtime_root=runtime_root,
    )

# 기존 두 UPDATE와 COMMIT은 그대로 유지
# authoring_owners → executing, authoring_dispatches → entered
# 기존 rollback / connection.close() 처리를 유지한 뒤 COMMIT 성공 시에만 반환
return calibration_claim
```

신규 claim 함수의 핵심 적용 코드:

```python
from dataclasses import dataclass, field
from pathlib import Path

_NATIVE_CLAIM_ISSUER = object()


@dataclass(frozen=True)
class NativeCalibrationClaim:
    lease_id: str
    request_id: str
    plan_sha256: str
    probe_id: str
    source_case_sha256: str
    output_root: str
    document_scope_sha256: str
    native_call_limit: int
    predecessor_sha256: str | None
    _issuer: object = field(repr=False, compare=False)


def claim_native_calibration_scope(connection, *, request, plan, grant,
                                   instance, observation, runtime_root):
    # Rectangle workflow만 이 인자 해석을 사용한다.
    operation = request["operation"]
    case = installed_calibration_case(operation["workflow"])
    kwargs = case.validate_exact_arguments(operation["kwargs"])
    row, lease = _bound_calibration_lease(connection, kwargs["lease_id"])
    if kwargs["output_root"] != lease["output_root"]:
        raise ValueError("CALIBRATION_OUTPUT_SCOPE_CHANGED")
    case.require_remaining_budget(request, lease["native_call_limit"])
    return _claim_bound_calibration_lease(
        connection, request=request, plan=plan, grant=grant,
        instance=instance, observation=observation, runtime_root=runtime_root,
        row=row, lease=lease, lease_id=kwargs["lease_id"], case=case,
        expected_probe_id="rectangle_2d_v1",
    )


def claim_native_export_scope(connection, *, request, plan, grant,
                              instance, observation, runtime_root):
    # plan/grant/operation은 기존 native admission 검증을 이미 통과했다.
    operation = request["operation"]
    metadata = plan.get("calibration", {})
    if (metadata.get("contract") != "disposable_calibration_v1"
            or metadata.get("probe_id") != "raw_obj_export_v1"
            or operation.get("kind") != "api"
            or operation.get("module") != "export_api"
            or operation.get("function") != "ExportOBJW"):
        raise ValueError("CALIBRATION_EXACT_EXPORT_REQUIRED")
    row, lease = _bound_calibration_lease(connection, metadata["lease_id"])
    for key in ("probe_id", "source_case_sha256", "predecessor_request_id",
                "predecessor_intent_id", "predecessor_plan_sha256"):
        if metadata[key] != lease[key]:
            raise ValueError("CALIBRATION_EXPORT_BINDING_CHANGED")
    case = installed_calibration_case("raw_obj_export_v1")
    kwargs = operation.get("kwargs")
    if type(kwargs) is not dict or set(kwargs) != {"_native_call_budget"}:
        raise ValueError("CALIBRATION_EXPORT_ARGUMENTS_CHANGED")
    remaining = kwargs["_native_call_budget"]
    limit = lease["native_call_limit"]
    if (type(remaining) is not int or type(limit) is not int
            or not 1 <= remaining <= limit <= case.MAX_JOB_CALLS):
        raise ValueError("CALIBRATION_EXPORT_BUDGET_CHANGED")
    path = Path(lease["raw_obj_path"]).resolve()
    if (path.parent != Path(lease["output_root"]).resolve()
            or path.suffix.lower() != ".obj" or path.exists()):
        raise ValueError("CALIBRATION_FRESH_OBJ_PATH_REQUIRED")
    expected_args = [str(path), {
        "$codec": "native", "type": "ImportExportOption",
        "fields": lease["raw_obj_options"],
    }]
    if digest(operation.get("args")) != digest(expected_args):
        raise ValueError("CALIBRATION_EXPORT_OPTIONS_CHANGED")
    require_settled_calibration_predecessor(connection, lease, observation)
    return _claim_bound_calibration_lease(
        connection, request=request, plan=plan, grant=grant,
        instance=instance, observation=observation, runtime_root=runtime_root,
        row=row, lease=lease, lease_id=metadata["lease_id"], case=case,
        expected_probe_id="raw_obj_export_v1",
    )


def _bound_calibration_lease(connection, lease_id):
    row = connection.execute(
        "SELECT * FROM calibration_leases WHERE lease_id=?",
        (lease_id,),
    ).fetchone()
    if row is None or row["state"] != "bound":
        raise ValueError("CALIBRATION_LEASE_NOT_AVAILABLE")
    return row, loads(row["payload_json"])


def _claim_bound_calibration_lease(connection, *, request, plan, grant,
                                   instance, observation, runtime_root,
                                   row, lease, lease_id, case, expected_probe_id):
    if lease["probe_id"] != expected_probe_id:
        raise ValueError("CALIBRATION_CASE_CHANGED")
    case.require_paired_source(lease["source_case_sha256"])
    require_live_calibration_binding(  # 신규: 실제 host/source 대조
        lease, instance=instance, observation=observation,
        runtime_root=runtime_root,
    )
    if (row["intent_id"] != grant["intent_id"]
            or row["plan_sha256"] != digest(plan)
            or row["grant_id"] != grant["grant_id"]):
        raise ValueError("CALIBRATION_APPROVAL_CHANGED")
    changed = connection.execute(
        "UPDATE calibration_leases SET state='claimed',request_id=? "
        "WHERE lease_id=? AND state='bound'",
        (request["request_id"], lease_id),
    )
    if changed.rowcount != 1:
        raise ValueError("CALIBRATION_LEASE_ALREADY_CLAIMED")

    document_scope = {key: lease[key] for key in (
        "instance", "document_id", "document_epoch", "runtime_key",
    )}
    predecessor = ({key: lease[key] for key in (
        "predecessor_request_id", "predecessor_intent_id",
        "predecessor_plan_sha256", "predecessor_result_sha256",
    )} if lease.get("predecessor_request_id") else None)
    return NativeCalibrationClaim(
        lease_id=lease_id, request_id=request["request_id"],
        plan_sha256=row["plan_sha256"], probe_id=lease["probe_id"],
        source_case_sha256=lease["source_case_sha256"],
        output_root=lease["output_root"],
        document_scope_sha256=digest(document_scope),
        native_call_limit=lease["native_call_limit"],
        predecessor_sha256=digest(predecessor) if predecessor else None,
        _issuer=_NATIVE_CLAIM_ISSUER,
    )


def require_native_calibration_claim(claim, checked_args):
    if (type(claim) is not NativeCalibrationClaim
            or claim._issuer is not _NATIVE_CLAIM_ISSUER):
        raise ValueError("CALIBRATION_NATIVE_CLAIM_REQUIRED")
    if (claim.lease_id != checked_args["lease_id"]
            or claim.source_case_sha256 != checked_args["source_case_sha256"]
            or claim.output_root != checked_args["output_root"]):
        raise ValueError("CALIBRATION_NATIVE_CLAIM_SCOPE_CHANGED")
    allowance = checked_args["_native_call_budget"]
    if type(allowance) is not int or not 0 <= allowance <= claim.native_call_limit:
        raise ValueError("CALIBRATION_NATIVE_CLAIM_BUDGET_CHANGED")
    return claim
```

`NativeCalibrationClaim`은 native process 내부 객체다. caller JSON을 파싱하거나 serialization roundtrip으로 생성하지 않는다. 두 claim 분기는 동일 transaction 안에서 객체를 만들지만, `admit_native()`는 **lease claim과 기존 owner/dispatch UPDATE의 COMMIT이 성공한 후에만** 이를 dispatcher에 반환한다. rectangle은 해당 요청의 `active_calibration_claim`을 고정 helper에 전달하고 request 시작·종료 때 비운다. export는 이미 승인·claim된 기존 direct API 경로로 진행하며 SDK에 claim metadata를 전달하지 않는다. 자동 삽입된 `authoring_context` 읽기는 claim을 소비하지 않는다. rectangle workflow와 exact export API는 설치된 allowlist에서 각각 별도 case로 판별한다.

`installed_calibration_case`, `require_live_calibration_binding`, `require_settled_calibration_predecessor` 등은 **추가할 source 함수**다. 마지막 함수는 기존 authenticated settlement를 재사용해 predecessor의 실제 성공·완료 prefix·result digest와 현재 scope 연결을 대조하며 새 authority를 발행하지 않는다. export case의 실제 option type/미지원 필드 관측은 자동화 문서 §6.1의 trusted lease 발행·plan 검증을 사용하고, 위 claim에서 정확한 typed DTO 값과 source hash를 재확인한다. export budget에는 rectangle의 10-call 최소값을 적용하지 않는다. 위 코드는 적용 위치와 transaction 책임을 설명하는 초안이며 현재 production 코드라고 주장하지 않는다. lease 확인 실패나 COMMIT 실패는 전체 admission transaction을 rollback하므로 helper/API 실행으로 진행하지 않는다. native 내 임의 Python 실행을 허용하는 권한으로 이 객체의 issuer seal을 대체하지 않는다.

## 5. 초기 checkpoint와 빈 문서 조건

교정 producer는 `NativeGarmentAuthoringFactory.run_parent()`나 `OwnedProjectCheckpointAdapter.preflight_parent()`를 호출하지 않는다. 일반 ordinary authoring 권한으로 정확히 승인된 고정 probe를 실행한다.

`checkpoint=None`으로 기존 위험 기반 동작을 유지한다. 폐기 가능 문서의 고정 MUTATING rectangle 생성은 이를 통해 생산 full-restore 요구를 우회하는 권한을 얻지 않는다. 초기 저장이 실제 사례에 필요하다면 `Engine.authoring_submission(checkpoint=True)`의 일반 authoring checkpoint를 사용한다. 그 save 결과는 보존 보장이 아니라 교정 artifact다.

빈 문서 및 사례별 전제는 고정 probe가 첫 SDK read에서 확인한다. 예를 들어 rectangle case는 `GetPatternCount()`의 실제 0과 해당 native runtime identity를 확인한 후에만 생성한다. 이를 전체 scene에 avatar·trim·graphic 등이 모두 없다는 증거로 확대하지 않는다. 추가 상태가 사례 결과에 영향을 주면 그 상태를 직접 관측하는 probe 전제를 추가해야 한다.

native 호출 중 uncertainty가 발생하면 기존 signed result/journal에 남기고 종료한다. 이미 claimed된 lease를 재사용하거나 새 intent를 자동 생성해 동일 mutation을 반복하지 않는다. 정상 반환과 authenticated known prefix만 후속 독립 사례의 입력이 된다.

## 6. 실제 full-scene collector의 필드별 구현 범위

현재 `OwnedProjectStateSource`가 요구하는 전체 상태를 probe 한 개의 성공으로 채우지 않는다. 다음 원천을 실제 수집하고 의미를 확인해야 한다. 표의 “미확인”은 caller data로 보완할 수 없는 구현·host 관측 작업이다.

| facet | 재사용할 실제 원천/구현 위치 | 생산 qualification의 경계 |
|---|---|---|
| panel membership·2D contour | `GetPatternCount`, `GetPatternPieceName`, `GetPatternInputInformation`, `GetLineLength`; 기존 pattern binding/outline observer | 현재 build의 child/line/point 구조와 단위가 확인된 범위. 이름·index만으로 의미 동일성 판단 금지 |
| global material catalog | `GetFabricCount`, `GetFabricNameW`, `GetFabricInfo`; `NativePreservationStateAdapter`, `FabricCatalogCheckpoint` | 사용하지 않는 소재·중복 이름 포함. catalogue 완전성과 물성 완전성은 별도 |
| material physics | `GetFabricInfo`의 실제 projection, 기존 fabric checkpoint의 asset bytes 및 지원되는 물성 parser | 숨은 물성은 현재 getter projection만으로 인증되지 않음. source asset와 native state 동등성은 미확인 |
| material appearance | 현재 manifest에서 확인한 실제 material property getter + 기존 material readback | 관측된 front/back/side 및 속성 범위만. 전체 appearance 지원으로 확대 금지 |
| textures | native map/face assignment 관측과 실제 파일 hash·색공간 의미 | source 파일 hash만으로 현재 native 연결·변환·UV가 증명되지 않음 |
| panel assignments | `GetFabricIndexForPattern`와 실제 fabric catalogue | index 재사용·중복 이름을 semantic binding으로 해소 |
| internal shapes | `GetPatternInputInformation`의 실제 children 구조와 기존 internal observer | 현재 build에 필요한 내부선·다트 정보가 없으면 해당 facet unobserved |
| folds | 실제 internal/seam fold readback 공급원 | 현재 full facet source 미확인. 명령 인자를 readback으로 사용하지 않음 |
| seams | 실제 endpoint·interval·direction source; 기존 `inventory_backend()` 선택 구조 | count/name/list는 membership만 증명. .149 JSON source를 .237에 적용하지 않음. 현재 .237 관계 source 미확인 |
| arrangement | `GetArrangementList`, `GetArrangementOfPattern`, source-qualified landmark frame | metadata와 실제 3D 배치는 별도 |
| layers | `GetPatternLayer` + 현재 semantic panel binding | 기존 selective layer readback 재사용 |
| grainline | `GetPatternPieceGrainDirection` 및 독립 교정된 zero axis·회전 방향·주기 | UV 방향 또는 setter 입력을 독립 native evidence로 사용하지 않음 |
| avatar | `GetAvatarCount`, `GetAvatarNameList`, `GetAvatarProperties`와 대상별 실제 export | list/이름은 전체 avatar mesh·pose·물성 보존의 증거가 아님 |
| trim·graphic | 현재 manifest의 실제 getter 또는 host에서 구조를 확인한 artifact parser | 완전한 공급원 미확인. pattern 0이라는 사실로 verified_absent 생성 금지 |
| current 3D | 실제 대상별 authenticated OBJ/mesh export, 교정된 단위·축·target mapping | 현재 owned restore의 `owned_project_vertex_order_v1` 대응을 독립적으로 공급해야 함. 같은 vertex count/topology hash로 대체 금지 |

`PRESERVATION_SCOPES`의 14개와 grainline이 실제 필수 목록이다. product에 없는 colorway에 대한 `not_applicable` 판정은 제품 근거와 적용 scope를 연결하되, 다른 물성·texture 상태의 미관측을 대신하지 않는다.

### 구체 source 조립 순서

1. 고정 probe가 실제 native raw value와 signed request/result를 생성한다.
2. 실제 API·artifact parser가 관측 가능한 facet 값을 생성한다. 없는 값은 `unobserved`로 남긴다.
3. 명시된 specimen/feature 범위에서 교정 의미를 확인한다.
4. 재개방 전후 현재 대상의 full semantic/3D projection을 비교할 수 있을 때 구체 `OwnedProjectStateSource.observe()`를 설치한다.
5. `rebind()`가 새 native index·`PatternBinding`·target guard·rest correspondence를 실제 `context.indices/bindings/references`에 설치한다.
6. 전체 필요한 facet이 성립한 route에만 `owned_project_source_factory`를 등록한다.

빈 rectangle 교정 결과는 `rectangle2d_v1`의 관측 근거다. curved panel, partial/internal seam, 실제 소재, avatar, trim/graphic, 복합 의상 또는 전신 cloth restore를 인증하지 않는다. class 이름이나 등록된 profile 이름도 지원 범위를 확대하지 않는다.

## 7. 기존 복원 코드는 유지할 부분

`OwnedProjectCheckpointAdapter`의 다음 연결은 현재 설계대로 재사용한다.

- `capture_checkpoint()`: source.observe → fabric sidecar → 저장 → 현재 path 확인 → 다시 source.observe.
- `restore_checkpoint()`: prepared intent 저장 → 일회성 reopen admission → old refs 무효화 → source.observe → compare_roundtrip → source.rebind.
- 검증된 readback과 rebind 이후에만 같은 lifecycle의 새 generation을 허용.
- unknown save/restore는 관측 전용으로 유지.
- 현재 restore의 vertex-order 요구를 source 없이 참이라고 채우지 않음.

교정 producer의 낮은 선행조건은 위 생산 복원 경로의 권한·검사에 영향을 주지 않는다.

## 8. 적용 순서 및 직접 확인

적용 순서는 다음으로 고정한다.

1. 실제 전용 host/프로세스 관측 → lease 발행.
2. broker bind와 native admission의 동일 transaction lease claim.
3. raw rectangle2D처럼 하나의 제한된 실제 probe 실행 경로 연결.
4. 실제 관측을 바탕으로 해당 build의 제한된 교정 항목을 선택·등록.
5. 필요한 facet collector와 rebind를 구현한 뒤 생산 owned-project route 등록.

적용 후 직접 확인은 서로 다른 PID/source·바뀐 final plan·중복 claim의 native mutation 0회, lease/native entry의 원자성, unknown 재실행 금지, 실제 raw receipt의 scope 유지에 한정한다. 전체 suite/CI 또는 모든 기능 재검사를 자동 추가하지 않는다. 실제 MD probe 실행은 해당 환경과 작업 범위의 승인을 사용하며, 생산 의상 종단 검증과 구분한다.

## 출처

- [실행 scope](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/37d354e719c8e717f2bcb8500e513980bfa6bc4d/src/marvd_mcp/garment_execution_scope.py)
- [Windows launcher](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/37d354e719c8e717f2bcb8500e513980bfa6bc4d/src/marvd_mcp/windows_md_launch.py)
- [소유 프로젝트 복원](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/37d354e719c8e717f2bcb8500e513980bfa6bc4d/src/marvd_mcp/owned_project_restore.py)
- [ordinary authoring Engine](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/37d354e719c8e717f2bcb8500e513980bfa6bc4d/src/marvd_mcp/engine.py)
- [broker authoring](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/37d354e719c8e717f2bcb8500e513980bfa6bc4d/src/marvd_mcp/broker/authoring.py)
- [native admission](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/37d354e719c8e717f2bcb8500e513980bfa6bc4d/src/marvd_mcp/shared/authoring_scope.py)


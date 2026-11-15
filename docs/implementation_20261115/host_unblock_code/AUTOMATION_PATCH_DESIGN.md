# 최초 calibration 실행 경로: 함수별 적용 코드

기준 소스: `37d354e719c8e717f2bcb8500e513980bfa6bc4d`.

이 문서는 **아직 적용하지 않은 runtime 패치 코드 초안**이다. 별도로 추가하는 `scripts/capture_garment_host.py`만 실행 가능한 read-only 수집기다. 아래 신규 workflow, lease table, 함수는 현재 production에 존재한다고 주장하지 않는다. 이 설계 작성 과정에서 MD 실행, native mutation, 테스트 실행은 하지 않았다.

## 1. 먼저 구현할 경로

최초 측정 자료를 만드는 작업에 생산 `GarmentSpec` 부모의 full-scene restore qualification을 요구하지 않는다. 기존 ordinary authoring의 승인·writer·journal·실제 native-call budget을 사용하여 **폐기 가능한 전용 문서에서 고정된 rectangle 사례 한 번**을 실행한다. 생산 garment admission은 그대로 둔다.

첫 실행 순서는 다음과 같다.

1. 현재 `.237` host에서 `capture_garment_host.py`로 기존 MCP 요청 6개를 한 번씩 수집한다. `runtime_manifest`의 실제 API 서명과 signed response 연결을 입력으로 보존한다. 이 결과는 ownership이나 물리 단위 인증이 아니다.
2. 별도 Windows host 또는 실제로 분리된 실행 환경에서 소유가 입증된 새 MD 프로세스를 확보한다. ordinary protocol 2 dispatcher가 실제로 상주하고 서명된 `authoring_context`를 반환해야 한다.
3. 설치된 trusted host source가 launch record, 실제 process identity, 서명된 document context를 대조하여 고정 사례용 lease를 발행한다. caller가 전달한 PID나 `owned=true`로 발행하지 않는다.
4. 이 문서의 고정 plan을 `Engine.authoring_submission(..., kind="authoring.operation")`에 제출한다. 기존 설치 정책 또는 정확한 confirmation receipt로 승인한다.
5. broker는 승인된 **최종 plan**에 lease를 bind한다. native admission은 기존 owner/dispatch entry와 **같은 SQLite transaction**에서 lease를 한 번 claim한다.
6. 고정 native workflow가 실제 getter와 rectangle 생성/readback을 수행한다. raw 값·호출 이력·native-call budget·signed receipt를 보존한다. 결과가 불확실하면 다음 mutation이나 자동 재시도를 하지 않는다.
7. 이 자료와 독립적인 물리 단위 기준을 결합하여 해당 사례의 의미를 확인한다. `.237` registry 등록과 생산 source 조립은 그 다음이다. rectangle raw readback을 full-scene restore·3D quality·의상 품질 승인으로 사용하지 않는다.

현재 source에서 이 경로를 선택할 근거:

| 기존 함수 | 실제 역할과 경계 |
|---|---|
| `Engine.authoring_submission()` (`engine.py` L169–290) | `windows_legacy` 전용이며 stable intent 조회가 fresh discovery보다 먼저다. 정확한 document scope, approval, native budget, broker submit을 제공한다. 생산 garment full-restore preflight를 호출하지 않는다. |
| `security.authorize_intent()` L62–126 | 설치된 local-edit 정책 또는 exact confirmation을 signed plan/scope와 결합한다. 새 `approved=true` 입력이 필요하지 않다. |
| `broker.authoring.register_authoring_session()` L90–149 | 승인·최종 plan·실제 instance/document를 재대조하고 단일 writer를 발행한다. |
| `run_authoring_job()` L631–716 | `prepare_request → record_prepared → submit_prepared`를 수행한다. 서명된 receipt가 없으면 기존 unknown/no-replay 처리로 멈춘다. |
| `shared.authoring_scope.admit_native()` L147–253 | native entry 직전에 grant, exact operation, owner generation, committed dispatch, confirmed prefix를 검증한다. L245–247의 entry CAS와 lease claim을 묶는다. |
| `shared.native_call_budget.validate_plan_budget()` L127–177 | finite aggregate budget에서 sliced `api_batch`와 `simulate_for`를 거절한다. 따라서 아래 사례는 새 **고정 원자 workflow**로 작성한다. |

## 2. 실제로 적용할 파일

다음 세 작업 묶음으로 구현한다. 새 public MCP tool이나 job kind는 만들지 않는다.

1. **고정 사례 및 제출 코드:** 신규 `src/marvd_mcp/calibration.py`, 신규 `src/marvd_mcp/shared/calibration_cases.py`; 기존 `plugin/marvd_mcp_dispatcher.py`, `shared/workflow_results.py`의 고정 route 연결.
2. **기존 권한 transaction 연결:** 신규 `shared/calibration_scope.py`; 기존 `broker/store.py`에 additive lease table, `broker/authoring.py`의 grant transaction에 bind, `shared/authoring_scope.py`의 native entry transaction에 claim. 데이터와 CAS는 `STABILITY_PATCH_DESIGN.md`의 계약을 사용한다.
3. **관측 결과의 실제 source 조립:** 사례 결과로 확인된 build/API/단위 범위만 `shared/build_qualification.py`에 등록하고, 실제 관측 가능한 source를 native garment route에 연결한다. 필요한 독립 측정과 미관측 facet은 `QUALITY_PATCH_DESIGN.md`와 `STABILITY_PATCH_DESIGN.md`에 적힌 범위대로 남긴다. raw 수집 성공만으로 이 작업을 완료 처리하지 않는다.

`Engine.authoring_submission()` 자체의 API 변경은 필요하지 않다. `bundle._source_files()` L63–85는 `shared/*.py`를 포함하므로 신규 shared 파일을 읽는 기존 bundle 수집 경로를 사용한다. ordinary dispatcher와 server의 `calibration_cases.py` bytes가 다른 설치는 case hash 비교로 native mutation 전에 거절한다.

## 3. 신규 `calibration.py`: 실제 제출 함수 초안

아래 함수는 기존 broker store에서 lease를 읽는다. 외부 JSON을 소유권 증거로 받지 않는다. `calibration_leases` table과 발행 주체는 안정성 설계의 신규 구현 대상이다. DB read는 권한 발행이 아니며 bind/claim은 각각 broker/native transaction이 담당한다.

동일 intent가 이미 제출되었으면 기존 결과 관측으로 돌아간다. source code가 바뀌었거나 lease가 만료된 뒤에도 이미 제출된 intent를 새 native 작업으로 바꾸지 않는다.

```python
# src/marvd_mcp/calibration.py — 신규 코드 초안
from .broker.client import BrokerClient
from .broker.store import JobStore
from .models import Capability, Risk, Route
from .shared.codec import loads
from .shared import calibration_cases as case


def _rectangle_plan(lease):
    # lease is read only from the broker's trusted database.
    case.require_paired_source(lease["source_case_sha256"])
    limit = lease["native_call_limit"]
    if (type(limit) is not int
            or not case.MIN_RAW_CALLS <= limit <= case.MAX_JOB_CALLS):
        raise ValueError("CALIBRATION_JOB_BUDGET_INVALID")
    if lease["probe_id"] != case.PROBE_ID:
        raise ValueError("CALIBRATION_CASE_MISMATCH")
    return {
        "calibration": {
            "contract": "disposable_calibration_v1",
            "lease_id": lease["lease_id"],
            "probe_id": case.PROBE_ID,
            "source_case_sha256": lease["source_case_sha256"],
        },
        "expected_document_scope": {
            key: lease[key]
            for key in ("instance", "document_id", "document_epoch", "runtime_key")
        },
        "stage_ids": [case.PROBE_ID],
        "stage_phases": ["disposable_raw_calibration"],
        "native_call_budget": {
            "contract": "actual_native_calls_v1",
            "limit": limit,
            "scope": "authoring_job_native_calls",
            "prepare_discovery_included": False,
        },
        "operations": [{
            "kind": "workflow",
            "capability_id": "workflow." + case.WORKFLOW,
            "workflow": case.WORKFLOW,
            "module": None,
            "function": None,
            "args": [],
            "kwargs": {
                "lease_id": lease["lease_id"],
                "output_root": lease["output_root"],
                "source_case_sha256": lease["source_case_sha256"],
                "_native_call_budget": limit,
            },
        }],
    }


def submit_rectangle2d_calibration(
    engine, *, lease_id, intent_id, timeout=120.0, confirmation_token=None
):
    if not isinstance(lease_id, str) or not lease_id:
        raise ValueError("CALIBRATION_LEASE_ID_REQUIRED")
    if not isinstance(intent_id, str) or not intent_id:
        raise ValueError("CALIBRATION_STABLE_INTENT_REQUIRED")
    client = BrokerClient()
    store = JobStore(client.root)
    existing = store.find_intent(intent_id)
    if existing:
        old = existing["request"]["plan"].get("calibration", {})
        if old.get("lease_id") != lease_id or old.get("probe_id") != case.PROBE_ID:
            raise ValueError("CALIBRATION_INTENT_PAYLOAD_CONFLICT")
        # Existing internal observation path; no resubmit or fresh native probe.
        return engine._authoring_wait(existing, client.root, timeout, True)

    with store.connect() as connection:
        row = connection.execute(
            "SELECT * FROM calibration_leases WHERE lease_id=?", (lease_id,)
        ).fetchone()
    if row is None:
        raise ValueError("CALIBRATION_TRUSTED_LEASE_REQUIRED")
    lease = loads(row["payload_json"])
    if lease["lease_id"] != lease_id:
        raise ValueError("CALIBRATION_LEASE_RECORD_INVALID")
    if row["intent_id"] not in (None, intent_id):
        raise ValueError("CALIBRATION_LEASE_INTENT_CONFLICT")
    if row["state"] not in {"acquired", "bound"}:
        raise ValueError("CALIBRATION_LEASE_OBSERVE_ONLY")
    capability = Capability(
        id="workflow." + case.WORKFLOW,
        title="Collect disposable rectangle raw observations",
        domain="settings", route=Route.WORKFLOW, risk=Risk.MUTATING,
    )
    return engine.authoring_submission(
        _rectangle_plan(lease), capability=capability,
        intent_id=intent_id, pid=lease["instance"]["pid"],
        confirmation_token=confirmation_token,
        timeout=timeout, checkpoint=None, as_job=True,
        kind="authoring.operation",
    )
```

`checkpoint=None`은 기존 위험 기반 동작을 유지한다. 고정 MUTATING case에서는 자동 checkpoint를 삽입하지 않는다(`engine.py` L227). 이는 lease 없는 사용자 문서에서 checkpoint를 생략할 권한을 만드는 설정이 아니다. 새 lease를 발행한 전용 폐기 범위만 native admission을 통과한다. 초기 저장을 요구하는 별도 사례는 `checkpoint=True`로 정확히 승인된 일반 authoring save를 넣되 그 성공을 full-restore 보장이라고 부르지 않는다.

`Engine`은 input plan에 admission stage를 추가한다(L252–257). 따라서 lease의 `plan_sha256`은 `_rectangle_plan()`의 hash가 아니라, broker가 검증하는 **정규화된 final plan의 hash**다. 기존 budget 계약상 preparation discovery는 이 예산 밖이며, 승인 이후 discovery는 기존 admission stage와 같은 remaining chain으로 계산된다. `64`는 사례가 허용하는 최대 native-call 정책 상한이며 예상 호출 횟수나 품질 수치가 아니다.

## 4. 신규 `shared/calibration_cases.py`: 첫 raw producer 코드 초안

확인된 호출 형식은 현재 source의 `native_pattern_binding.py` L24–40/L385 및 `build_qualification.py` L17–24에 있다. 아래 코드는 해당 **함수 서명 집합이 실제 host에 일치할 때만** 호출한다. `.237`에서 같다는 가정으로 실행하지 않는다. 다르면 기존 수집기의 실제 manifest를 바탕으로 별도 사례를 수정한다.

좌표는 의도적으로 `native_unqualified`이다. 200×100 **native coordinate** rectangle을 만들었다고 200×100 mm로 인증하지 않는다. getter 간 일관성만으로 공통 단위 오류를 제거할 수 없기 때문이다.

```python
# src/marvd_mcp/shared/calibration_cases.py — 신규 코드 초안
from __future__ import annotations

import hashlib
import math
from pathlib import Path

from . import native_call_budget as call_budget
from .build_qualification import PATTERN_SIGNATURES, documented_signatures
from .codec import digest
from .native_dto import serialize
from .native_pattern_binding import CREATION_SIGNATURES

WORKFLOW = "calibration_rectangle_2d_v1"
PROBE_ID = "rectangle_2d_v1"
RAW_OBJ_PROBE_ID = "raw_obj_export_v1"
MIN_RAW_CALLS = 10
MAX_JOB_CALLS = 64
POINTS = ((13.0, 17.0, 0), (213.0, 17.0, 0),
          (213.0, 117.0, 0), (13.0, 117.0, 0))
SIGNATURES = {
    name: PATTERN_SIGNATURES[name]
    for name in ("GetPatternCount", "GetPatternInputInformation", "GetLineLength")
}
SIGNATURES["CreatePatternWithPoints"] = CREATION_SIGNATURES["CreatePatternWithPoints"]


def source_case_sha256():
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def require_paired_source(expected):
    if type(expected) is not str or expected != source_case_sha256():
        raise ValueError("CALIBRATION_SOURCE_CASE_CHANGED")


def validate_exact_arguments(kwargs):
    if type(kwargs) is not dict or set(kwargs) != {
        "lease_id", "output_root", "source_case_sha256", call_budget.ARGUMENT
    }:
        raise ValueError("CALIBRATION_ARGUMENTS_INVALID")
    if any(type(kwargs[key]) is not str or not kwargs[key]
           for key in ("lease_id", "output_root", "source_case_sha256")):
        raise ValueError("CALIBRATION_ARGUMENTS_INVALID")
    allowance = kwargs[call_budget.ARGUMENT]
    if type(allowance) is not int or not 0 <= allowance <= MAX_JOB_CALLS:
        raise ValueError("CALIBRATION_ALLOWANCE_INVALID")
    require_paired_source(kwargs["source_case_sha256"])
    return dict(kwargs)


def require_remaining_budget(request, limit):
    kwargs = validate_exact_arguments(request["operation"]["kwargs"])
    if (type(limit) is not int or not MIN_RAW_CALLS <= limit <= MAX_JOB_CALLS
            or not MIN_RAW_CALLS <= kwargs[call_budget.ARGUMENT] <= limit):
        raise ValueError("CALIBRATION_ALLOWANCE_OUTSIDE_LEASE")


def _require_signatures(api):
    rows = {}
    for name, expected in SIGNATURES.items():
        native = getattr(api, name, None)
        actual = documented_signatures(name, getattr(native, "__doc__", None))
        if not callable(native) or actual != expected:
            raise ValueError("CALIBRATION_SIGNATURE_UNSUPPORTED:" + name)
        rows[name] = sorted(actual)
    return rows


def descriptor(api):
    result = {
        "contract": "disposable_raw_calibration_v1",
        "probe_id": PROBE_ID, "source_case_sha256": source_case_sha256(),
        "available": False, "physical_unit_qualified": False,
    }
    try:
        result["signatures"] = _require_signatures(api)
        result["available"] = True
    except (ValueError, TypeError, AttributeError) as error:
        result["reason_code"] = str(error)
    return result


def rectangle2d_v1(kwargs, api, *, claim):
    # New claim validator is issued only by calibration_scope inside admit_native.
    # This is a local object from the committed DB admission, never request JSON.
    from .calibration_scope import require_native_calibration_claim

    result = {
        "status": "precondition_failed", "changed": False,
        "effect_state": "none", "postcondition_state": "unavailable",
        "success_scope": "not_executed", "native_started": False,
        "probe_id": PROBE_ID, "physical_unit_qualified": False,
        "coordinate_unit": "native_unqualified", "calls": [],
    }
    counter, started_at, mutation_entered = None, 0, False
    try:
        checked = validate_exact_arguments(kwargs)
        require_native_calibration_claim(claim, checked)
        clean, api, counter = call_budget.prepare(checked, api)
        started_at = counter.used
        if counter.limit is None:
            raise ValueError("CALIBRATION_FINITE_BUDGET_REQUIRED")
        result["signatures"] = _require_signatures(api)
        result["source_case_sha256"] = clean["source_case_sha256"]
        result["lease_id"] = clean["lease_id"]

        def invoke(name, *args):
            entry = {"function": name, "args": serialize(args)}
            result["calls"].append(entry)
            before = counter.used
            try:
                value = getattr(api, name)(*args)
                entry["returned"] = serialize(value)
                return value
            except Exception as error:
                entry["raised"] = {"type": type(error).__name__, "detail": str(error)[:240]}
                raise
            finally:
                # The dispatcher wrapper owns debit immediately before SDK entry.
                entry["native_call_debit"] = counter.used - before

        counter.ensure(MIN_RAW_CALLS)
        before = invoke("GetPatternCount")
        if type(before) is not int or before != 0:
            raise ValueError("CALIBRATION_EMPTY_PATTERN_DOCUMENT_REQUIRED")

        # Reserve the complete mandatory readback tail before entering mutation.
        counter.ensure(MIN_RAW_CALLS - 1)
        mutation_entered = True
        index = invoke("CreatePatternWithPoints", list(POINTS))
        if type(index) is not int or index != 0:
            raise ValueError("CALIBRATION_CREATE_INDEX_UNCONFIRMED")
        count = invoke("GetPatternCount")
        if type(count) is not int or count != 1:
            raise ValueError("CALIBRATION_APPEND_COUNT_UNCONFIRMED")
        raw = invoke("GetPatternInputInformation", index)
        if type(raw) is not str or not raw:
            raise ValueError("CALIBRATION_RAW_OUTLINE_UNAVAILABLE")
        lengths = [invoke("GetLineLength", index, segment) for segment in range(4)]
        if any(type(value) not in (float, int) or not math.isfinite(value) or value <= 0
               for value in lengths):
            raise ValueError("CALIBRATION_RAW_LENGTH_UNAVAILABLE")
        confirmed = invoke("GetPatternInputInformation", index)
        final_count = invoke("GetPatternCount")
        if digest(raw) != digest(confirmed) or type(final_count) is not int or final_count != 1:
            raise ValueError("CALIBRATION_READBACK_CHANGED")
        result.update(
            status="ok", changed=True, effect_state="applied",
            postcondition_state="passed", success_scope="disposable_rectangle_raw_readback",
            pattern_index=index, requested_points_native=serialize(POINTS),
            raw_pattern_input=raw, raw_segment_lengths=lengths,
            raw_pattern_input_sha256=digest(raw),
        )
    except Exception as error:
        result.update(
            status="unknown_outcome" if mutation_entered else "precondition_failed",
            effect_state="unknown" if mutation_entered else "none",
            changed=mutation_entered,
            reason_code=str(error) if isinstance(error, ValueError)
                        else "CALIBRATION_NATIVE_FAILED",
            error=str(error)[:240],
        )
    finally:
        if counter is not None:
            result["native_started"] = counter.used > started_at
            result[call_budget.RESULT] = counter.to_dict()
    return result
```

이 코드는 현재 source가 사용한 `CreatePatternWithPoints([(x, y, 0), ...])`, `GetPatternInputInformation(index)`, `GetLineLength(index, segment)` 호출 형식을 따른다. segment 0–3의 raw 값만 수집하며, semantic edge 대응·curve·internal shape·sewing 방향·3D mesh 대응을 인증하지 않는다. 함수 서명이 일치해도 native 생성 또는 readback이 실패할 수 있으므로, mutation 진입 뒤 실패는 `unknown_outcome`이다. helper는 자동 `DeletePattern`, `NewProject`, restore를 호출하지 않는다.

`source_case_sha256`는 installed case 코드 bytes의 hash다. 이는 raw 결과의 진실성 자체를 인증하지 않는다. 실제 response authority는 기존 signed dispatch와 journal이 제공하며, 물리 교정은 독립 관측으로 얻어야 한다.

## 5. 기존 owner/session/journal에 연결하는 정확한 삽입 지점

### 5.1 broker bind

`broker.authoring.register_authoring_session()`의 기존 transaction 안에서 `grant` 작성(L132–138) 이후, `authoring_sessions` INSERT(L139) 전에 다음을 삽입한다. `bind_calibration_intent()`는 안정성 설계의 신규 함수다.

```python
from ..shared.calibration_scope import (
    has_installed_calibration_operation, bind_calibration_intent,
)

if has_installed_calibration_operation(intent["plan"]):
    bind_calibration_intent(
        connection, intent=intent, approval_receipt=receipt,
        observed=actual, grant_id=grant["grant_id"],
    )
```

`has_installed_calibration_operation`은 이름 prefix나 caller `calibration` flag를 신뢰하지 않는다. final plan에서 정확한 고정 workflow를 찾고, 허용된 `authoring_context` admission과 고정 사례 하나 외의 operation이 없음을 검사한다. 일반 mutation을 calibration lease로 실행할 수 없게 한다. 초기 checkpoint를 지원하려면 그 exact checkpoint operation까지 별도로 인정해야 하며, 위 첫 사례 초안은 checkpoint 없는 모양만 허용한다.

### 5.2 native claim은 entry와 같은 commit

`shared.authoring_scope.admit_native()`에서 기존 exact operation/risk 검증 이후 L245의 UPDATE 직전에 lease를 claim한다. 현재 함수가 반환값 없이 끝나므로, 신규 claim 객체를 **기존 COMMIT 이후** 반환하도록 내부 반환 계약만 확장한다.

```python
# admit_native() 시작 부분
calibration_claim = None

# L245 직전: 이미 plan / grant / approved operation / risk 검증 완료
if operation.get("kind") == "workflow" and operation.get("workflow") == "calibration_rectangle_2d_v1":
    from .calibration_scope import claim_native_calibration_scope
    calibration_claim = claim_native_calibration_scope(
        connection, request=request, plan=plan, grant=grant,
        instance=instance, observation=observation, runtime_root=runtime_root,
    )
# 기존 owner executing / dispatch entered UPDATE 및 COMMIT
# 기존 except rollback / finally connection.close() 유지
return calibration_claim
```

`claim_native_calibration_scope()`는 `bound → claimed` CAS에 성공하면 안정성 문서에 정의한 내부 seal이 있는 신규 `NativeCalibrationClaim` 객체를 반환한다. 객체에는 lease ID, request ID, final plan hash, source case hash, document scope를 담는다. `require_native_calibration_claim(claim, checked_args)`는 이 객체 유형과 case/lease/output root를 대조한다. 이 객체를 request payload로 받거나 serialization roundtrip으로 발행하지 않는다. 상세 반환 및 validator 코드 초안은 `STABILITY_PATCH_DESIGN.md`에 있다.

자동 삽입된 `authoring_context` 단계가 lease를 소비하지 않도록 exact workflow에만 claim을 건다. 그 read-only admission 자체는 기존 journal/budget 규칙을 유지한다.

### 5.3 dispatcher 전달과 고정 route

`plugin/marvd_mcp_dispatcher.py` L1292의 기존 호출 결과를 보관한다.

```python
_dispatch_state()["active_calibration_claim"] = (
    _shared_module("authoring_scope").admit_native(
        request, instance=_dispatch_state()["instance"],
        observation=observation, runtime_root=STATE_ROOT,
    )
)
_dispatch_state()["active_authoring_context"] = request["authoring_context"]
```

각 `_execute_one()` 진입 및 기존 request `finally` cleanup에서 `active_calibration_claim = None`으로 초기화·해제한다. 이전 요청의 claim이 다음 요청으로 남지 않도록 한다.

`_workflow()` L760의 고정 분기에 다음을 추가한다.

```python
if name == "calibration_rectangle_2d_v1":
    return _shared_module("calibration_cases").rectangle2d_v1(
        kwargs, _guarded_import("pattern_api"),
        claim=_dispatch_state().get("active_calibration_claim"),
    )
```

`_authoring_observation()`의 반환에는 다음 **실제 설치 사례/서명 가용성**만 광고한다. `available=True`는 실행 경로가 존재한다는 의미이며 물리 품질 판정이 아니다.

```python
"calibration_case_contract": _shared_module("calibration_cases").descriptor(
    _guarded_import("pattern_api")
),
```

기존 `_guarded_import()` L351–376의 SDK 직전 epoch 확인과 counter debit을 그대로 사용한다. helper가 독자 counter를 새로 만들어 전체 예산을 초기화하지 않는다. `call_budget.prepare()`는 dispatcher에 설치된 동일 counter를 보존한다.

### 5.4 결과 projection

`shared/workflow_results.py`의 `AUTHORING_RESULTS`에 `calibration_rectangle_2d_v1`을 추가한다. `elif workflow in AUTHORING_RESULTS`의 일반 필드 복사 이후 다음 case 확인을 넣는다. 추가하지 않으면 helper의 `unknown_outcome`이 단순 payload로 취급될 수 있다.

```python
if workflow == "calibration_rectangle_2d_v1" and out["status"] == "ok":
    valid = (
        payload.get("native_started") is True
        and payload.get("effect_state") == "applied"
        and payload.get("changed") is True
        and payload.get("postcondition_state") == "passed"
        and payload.get("success_scope") == "disposable_rectangle_raw_readback"
        and payload.get("physical_unit_qualified") is False
        and payload.get("coordinate_unit") == "native_unqualified"
        and type(payload.get("pattern_index")) is int
        and payload["pattern_index"] == 0
        and type(payload.get("raw_pattern_input")) is str
        and bool(payload["raw_pattern_input"])
        and type(payload.get("raw_segment_lengths")) is list
        and len(payload["raw_segment_lengths"]) == 4
    )
    if not valid:
        out.update(status="unknown_outcome", effect_state="unknown",
                   postcondition_state="unavailable",
                   reason_code="CALIBRATION_READBACK_UNCONFIRMED")
```

기존 budget settlement는 서명 응답의 counter를 검증한다. raw 결과의 `postcondition_state="passed"`는 이 고정 rectangle의 append와 안정된 readback에 한정된다. `physical_unit_qualified` 또는 production qualification으로 복사하지 않는다.

## 6. raw OBJ까지 잇는 실제 ordinary 경로

첫 rectangle 이후 OBJ 수집은 **export-only 별도 lease와 별도 stable intent**로 연결한다. rectangle lease의 `claimed` 상태를 되돌리지 않으며 rectangle을 다시 생성하지 않는다. 이 방식은 기존 `acquired → bound → claimed → settled` 단일 요청 소비 구조를 유지한다.

신규 `raw_obj_export_v1` lease 발행자는 rectangle의 authenticated settled request, 성공한 confirmed prefix, 현재의 새 signed `authoring_context`를 대조한다. predecessor의 request ID·intent ID·plan hash와 동일 document/instance, export 대상·실제 옵션·fresh output path를 새 lease에 묶는다. 첫 lease가 unknown이면 새 lease를 발행하지 않는다. export-only 작업도 unknown이면 다른 intent를 만들어 다시 export하지 않는다.

새 source는 production `NativeSession`을 요구하지 않는다. 다음 기존 코드가 이미 ordinary protocol 2의 서명·승인·artifact를 검증한다.

```python
OrdinaryArtifactAuthority(store, runtime_root, *, limits=InspectionLimits())
OrdinaryArtifactAuthority.authenticate(
    request_id, *, expected_operation, expected_scope
)
```

`ordinary_artifacts.py` L45–150은 실제 broker plan/grant, exact operation, 원문 request/response 서명, admitted dispatch, settlement, native direct-export receipt와 현재 파일 hash를 함께 확인한다. 따라서 최초 raw OBJ를 읽기 위해 `ReviewedExportBinding`의 물리 좌표 교정을 먼저 완료할 필요가 없다. `ExportRunner.observe_ordinary_obj()`는 coordinate evidence가 있는 profile/binding을 이미 갖춘 **이후**의 단일 역할 historical export 관측에 재사용한다.

### 6.1 적용할 export-only plan 코드

신규 함수는 `calibration.py`에 둔다. 입력 `lease`는 앞 절과 같이 broker의 trusted table에서만 읽는다. `raw_obj_options`, option field 관측, output path, predecessor 연결은 installed issuer가 정한 고정 사례 입력이며 public payload로 승인된 것으로 선언할 수 없다.

```python
# calibration.py에 추가할 순수 plan builder 초안
from pathlib import Path
from .adapters.export import _typed_fields
from .presets.export_profiles import EXPORT_FIELD_TYPES
from .shared.codec import canonical_bytes


def _raw_obj_plan(lease):
    case.require_paired_source(lease["source_case_sha256"])
    if lease["probe_id"] != "raw_obj_export_v1":
        raise ValueError("CALIBRATION_EXPORT_CASE_REQUIRED")
    limit = lease["native_call_limit"]
    if type(limit) is not int or not 1 <= limit <= case.MAX_JOB_CALLS:
        raise ValueError("CALIBRATION_JOB_BUDGET_INVALID")
    # Both the exact absent fields and their observation belong to this host source.
    fields = set(EXPORT_FIELD_TYPES) - set(lease["unavailable_option_fields"])
    values = loads(canonical_bytes(lease["raw_obj_options"]))
    if set(values) != fields:
        raise ValueError("CALIBRATION_EXPLICIT_EXPORT_OPTIONS_REQUIRED")
    if any(lease["observed_option_types"].get(name) != EXPORT_FIELD_TYPES[name]
           for name in fields):
        raise ValueError("CALIBRATION_EXPORT_OPTION_TYPE_UNOBSERVED")
    _typed_fields(values, {name: EXPORT_FIELD_TYPES[name] for name in fields})
    # First case is the rectangle garment only; no joint/selection semantics inferred.
    if values["bExportGarment"] is not True or values["bExportAvatar"] is not False:
        raise ValueError("CALIBRATION_RECTANGLE_EXPORT_TARGET_REQUIRED")
    if any(values.get(name, False) for name in (
        "bExportAnimation", "bSaveInZip", "bSaveColorWays", "bSaveColorWaysSingleFile"
    )):
        raise ValueError("CALIBRATION_STATIC_SINGLE_EXPORT_REQUIRED")
    root = Path(lease["output_root"]).resolve()
    path = Path(lease["raw_obj_path"]).resolve()
    if path.parent != root or path.suffix.lower() != ".obj" or path.exists():
        raise ValueError("CALIBRATION_FRESH_OBJ_PATH_REQUIRED")
    operation = {
        "kind": "api", "capability_id": "api.export_api.ExportOBJW",
        "module": "export_api", "function": "ExportOBJW", "workflow": None,
        "args": [str(path), {"$codec": "native", "type": "ImportExportOption", "fields": values}],
        "kwargs": {"_native_call_budget": limit},
    }
    return {
        "calibration": {
            "contract": "disposable_calibration_v1",
            "lease_id": lease["lease_id"], "probe_id": "raw_obj_export_v1",
            "source_case_sha256": lease["source_case_sha256"],
            "predecessor_request_id": lease["predecessor_request_id"],
            "predecessor_intent_id": lease["predecessor_intent_id"],
            "predecessor_plan_sha256": lease["predecessor_plan_sha256"],
        },
        "expected_document_scope": {
            key: lease[key]
            for key in ("instance", "document_id", "document_epoch", "runtime_key")
        },
        "stage_ids": ["raw_obj_export_v1"],
        "stage_phases": ["disposable_raw_export"],
        "native_call_budget": {
            "contract": "actual_native_calls_v1", "limit": limit,
            "scope": "authoring_job_native_calls", "prepare_discovery_included": False,
        },
        "operations": [operation],
    }
```

`submit_raw_obj_calibration(engine, *, lease_id, intent_id, ...)`는 §3의 조회/observe-only 함수와 같은 구조로 구현하되 기존 intent의 `probe_id`를 `raw_obj_export_v1`으로 확인하고 `_raw_obj_plan()`을 제출한다. 다음 호출이 실제 제출 지점이다.

```python
return engine.authoring_submission(
    _raw_obj_plan(lease),
    capability=Capability(
        id="api.export_api.ExportOBJW", title="Export disposable calibration OBJ",
        domain="settings", route=Route.PYTHON_API, risk=Risk.EXTERNAL,
    ),
    intent_id=intent_id, pid=lease["instance"]["pid"],
    confirmation_token=confirmation_token,
    timeout=timeout, checkpoint=None, as_job=True, kind="authoring.operation",
)
```

이 첫 export case는 exact confirmation을 사용하는 `EXTERNAL` 위험으로 계획한다. 실제 적용 시 native exporter의 기존 위험 계약과 충돌하지 않는 동일하거나 더 보수적인 scope를 유지한다. `allow_local_edits=True` 같은 boolean으로 정확한 승인 receipt를 대신하지 않는다.

`_raw_obj_plan()`은 live native API를 부르지 않는다. `observed_option_types`의 실제 host 관측이 아직 없으면 자료가 있는 것처럼 생성하지 않고 중단한다. read-only collector의 `runtime_manifest`는 option constructor/value를 호출하지 않는다고 기록하므로, 필드 이름 목록만으로 type/value observation을 채우지 않는다. 이 부분은 전용 host에서 bounded 옵션 descriptor 관측을 추가할 실제 구현 지점이다. 명시적 옵션이 완성되면 기존 `NativeCodec` decoder가 SDK DTO를 구성하고 기존 direct `ExportOBJW` 경로가 호출한다.

### 6.2 단일 요청 lease claim 유지

export-only case에서는 SDK에 전달할 `kwargs`에 lease ID를 추가하지 않는다. SDK의 실제 인자는 `args`의 path와 typed DTO이며 `_native_call_budget`만 기존 dispatcher가 제거한다(`marvd_mcp_dispatcher.py` L477–481).

신규 `has_installed_calibration_operation(plan)`과 native claim은 다음 두 모양만 허용한다.

- `rectangle_2d_v1`: 기존 admission 단계와 exact fixed rectangle workflow 하나.
- `raw_obj_export_v1`: 기존 admission 단계와 exact `api.export_api.ExportOBJW` 하나. case metadata의 lease ID는 signed final plan으로부터 조회하고 trusted DB record와 대조한다.

`admit_native()` L245 직전 hook에 다음 export 분기를 추가한다. 새로운 continuation이나 second claim은 없다.

```python
if (plan.get("calibration", {}).get("probe_id") == "raw_obj_export_v1"
        and operation.get("kind") == "api"
        and operation.get("module") == "export_api"
        and operation.get("function") == "ExportOBJW"):
    from .calibration_scope import claim_native_export_scope
    claim_native_export_scope(
        connection, request=request, plan=plan, grant=grant,
        instance=instance, observation=observation, runtime_root=runtime_root,
    )
```

신규 `claim_native_export_scope()`는 rectangle claim과 같은 transaction/CAS 코드를 사용한다. 차이는 case metadata에서 lease를 찾고, DB lease의 고정 `raw_obj_path`/typed options로 exact operation을 재구성해 대조하며, predecessor의 실제 signed settlement와 현재 scope 연결을 검증한다는 점이다. probe ID는 `case.RAW_OBJ_PROBE_ID`를 사용하며 rectangle의 `PROBE_ID` 또는 `MIN_RAW_CALLS=10`을 재사용하지 않는다. export에 필요한 SDK 1회와 실제 admission이 공통 counter 안에 있고, 실제 export 진입 시 remaining이 1 이상이어야 한다. 승인 후 file path가 생겼거나 원본/scope가 달라지면 export 진입 전 거절한다. 잘못된 predecessor, unknown rectangle, 외부에서 가져온 승인 JSON은 발행·claim 모두 거절한다.

### 6.3 signed raw artifact를 품질 계산에 넘기기

`QUALITY_PATCH_DESIGN.md` §3.1의 신규 `collect_ordinary_obj_raw(authority, request_id, *, approved_operation, approved_scope)`를 호출한다. 다음 객체는 모두 실제 broker store와 current ordinary root에서 얻는다.

```python
from .ordinary_artifacts import OrdinaryArtifactAuthority

authority = OrdinaryArtifactAuthority(store, engine.context.state_root)
raw_obj = collect_ordinary_obj_raw(
    authority, export_request_id,
    approved_operation=exact_resolved_operation_from_broker_journal,
    approved_scope=scope_from_approved_final_plan_and_grant,
)
```

`export_request_id`는 실제 settled export dispatch의 request ID다. `approved_operation`의 remaining allowance는 초기 limit로 덮어쓰지 않고 실제 journal에 해소된 값을 쓴다. expected scope는 `instance`, `document_id`, `document_epoch`, final plan의 `capability_key`에서 얻은 `runtime_key` 네 필드다(`ordinary_artifacts.py` L82–89). 파일명이나 사용자 JSON만으로 이 입력을 구성하지 않는다.

이 최초 raw OBJ 경로는 `NativeSession` acquisition이나 v3 deployment가 선행되지 않는다. rectangle과 export가 서로 다른 요청이므로 atomic live capture, 현재성, temporal vertex identity를 주장하지 않는다. raw OBJ/UV 계산의 입력을 실제로 확보하는 데 목적을 한정한다.

## 7. 전용 process 취득과 v3 설치의 실제 경계

| 경로 | 현재 source에서 확인한 동작 | 이번 구현이 주장하는 범위 |
|---|---|---|
| 별도 Windows host/실제 격리 실행 환경 + ordinary protocol 2 dispatcher | `launch_fixed_md()`는 WMI 1회 create, 실제 process identity 및 durable marker를 남긴다. `observe_authoring()`은 실제 상주 dispatcher의 signed context를 받는다. | 최초 calibration의 우선 대상. launcher가 MD를 띄웠다는 사실만으로 dispatcher 상주나 폐기 문서 권한을 추정하지 않는다. dedicated deployment의 실제 ordinary dispatcher 활성화가 필요하다. |
| installer-bound v3 native bootstrap | `NativeBootstrap(binding_path).start(owned_process=..., gui_hwnd=..., timeout_seconds=15)`가 실제 process identity, wrapper·sidecar·DLL·registration hash, GUI thread를 대조한다. | v3 설치 및 시작을 위한 재사용 경로. protocol 2 `Engine.authoring_submission()`과 바로 호환되는 승인/transport가 아니다. |
| 작업용 MD가 켜진 동일 환경의 두 번째 MD | `launch_fixed_md()` L114–115는 MD instance가 하나라도 있으면 거절한다. | 동시 multi-instance 지원 미확인. guard 제거, PID 재라벨링, 가공 command-line flag로 지원을 선언하지 않는다. |

`install_authoring()` L251 이후는 ordinary runtime 등록이며 `v3_deployment_configured=False`를 기록한다. 이것을 v3 배포 완료로 표시하지 않는다. `launch_fixed_md()`도 ordinary dispatcher를 자동 활성화하는 함수는 아니다. 따라서 **전용 host를 취득하는 코드가 존재함**과 **새 host에서 calibration까지 완전 무인 시작이 확인됨**은 구분한다. 현재 host에 read-only dispatcher가 있다는 사실을 새로운 dedicated host의 bootstrap 증거로 재사용할 수 없다.

v3를 별도 배포하는 시점에는 다음 실제 함수 인자를 사용할 수 있다.

```python
from marvd_mcp.install_v3 import shadow_install

deployment = shadow_install(
    destination=destination, artifact_root=artifact_root,
    source_root=checkout, profile_id="core_readonly",
    profile_version=3, register=True,
    shadow_name="marvelous-designer-v3",
    allow_local_edits=False,
)
```

이는 설치/등록 예시다. `shadow_install()`은 calibration source, ordinary grant, full-scene collector 또는 garment route를 대신 구현하지 않는다. 이후 native bootstrap은 installer가 생성한 실제 binding 파일과 이미 소유가 확인된 process identity 및 실제 HWND를 인자로 받는다.

```python
from marvd_mcp.native_bootstrap import NativeBootstrap

bootstrap = NativeBootstrap(binding_path)
receipt = bootstrap.start(
    owned_process=owned_process_identity,
    gui_hwnd=observed_owned_gui_hwnd,
    timeout_seconds=15,
)
# 미확정이면 같은 start를 반복하지 않는다. 기존 observe()로 결과만 관측한다.
```

`binding_path`, `owned_process_identity`, `observed_owned_gui_hwnd`는 trusted installer/Windows observer가 실제로 획득한 값이다. 임의 JSON placeholder를 실행용 값으로 받는 새 API를 뜻하지 않는다. native bootstrap 이후 v3 생산 authoring에 필요한 session/grant/route는 별도 구현·등록 대상이다.

`NativeSession`의 별도 경로를 사용할 때에는 `NativeBridge(deployment_path, *, allow_local_edits=False, allow_local_restore=False, restore_grant=None)`가 실제 sidecar, bundle, profile, native bindings를 읽고, `bridge.session(pid)`가 그 deployment의 bootstrap receipt를 검증한 뒤 session을 만든다(`native_runtime.py` L78–145/L253–320). profile 3 또는 candidate profile 4가 있을 수 있으며, ordinary protocol 2 context를 이 객체로 변환하는 기존 진입점은 없다. `core_readonly` 배포가 됐다는 것만으로 `ExportOBJW` binding이나 file-write 권한을 얻지 않는다. 품질 문서의 `NativeSession`/`ExportRunner.run_bundle` 코드는 해당 deployment와 exact native binding·승인·예산이 갖춰진 뒤의 별도 경로다. 최초 rectangle와 raw OBJ에는 앞 절의 ordinary authority를 사용한다.

## 8. 이번 코드 초안의 종료 범위

이 초안은 최초 bounded raw producer를 만들 구체 함수와 기존 승인/dispatch 연결 위치를 정한다. 재감사 반복이나 새 대규모 검증 게이트는 추가하지 않는다. 실제 runtime 적용 시 확인할 직접 위험은 lease 없는 실행 차단, source/intent mismatch 차단, native 진입 후 unknown의 no-replay, 전체 native budget 보존이다. 기존 해당 경로의 직접 케이스 범위로 확인하며 L4/실기 실행을 자동 작업으로 넣지 않는다.

이 문서의 함수는 미적용·미실행이다. 현재 가능한 첫 실행 산출물은 별도의 read-only MCP 수집기이며, 이후 전용 host에서 이 producer를 적용해야 `.237`의 실제 raw calibration 자료가 생성된다. 그 자료 없이 build registry를 인증 상태로 채우지 않는다.

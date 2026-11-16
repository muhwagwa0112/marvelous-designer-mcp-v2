# 교정 재개 중단 수정 패치

기준 원문: `84923119dcfecac1ea2515849373c88a1650d5e8`.

이 문서는 **적용 전 unified diff**를 설명한다. production 소스에 적용하거나 Windows/Marvelous Designer에서 실행한 결과가 아니다. 패치는 `patches/01_calibration_resume.patch`이며 저장소 루트에서 `a/src/...`와 `b/src/...`를 대상으로 한다. `base/automation/`은 해당 SHA 원문, `edited/automation/`은 변경 복사본이다. 신규 의존성, DB 스키마, MCP 도구, broker RPC는 추가하지 않는다.

## 1. 변경 범위

| 적용 파일 | 변경 내용 |
|---|---|
| `src/marvd_mcp/authoring_activation.py` | 미확인 activation marker를 정상 authoring 응답 이후에도 읽기로 조정한다. 기존 recovery에 `observe_only`를 추가하여 marker가 사라져도 메뉴를 다시 전달하지 않는다. marker 거절에 전용 예외를 사용한다. |
| `src/marvd_mcp/broker/authoring.py` | 기존 physical admission mutex와 DB transaction 안에서 같은 교정 intent가 아직 제출되지 않았음을 검사하는 내부 context manager를 추가한다. |
| `src/marvd_mcp/broker/service.py` | 전용 marker 거절을 기존 `authoring_submit` 응답에 구체적인 미제출 결과로 보존한다. 일반 `ValueError` 처리 경로는 유지한다. |
| `src/marvd_mcp/calibration_resume.py` | marker 조정과 미제출 증명을 기존 제출 호출 앞에 연결한다. 849의 상세 원인이 유실된 journal도 권위 기록으로 미제출 여부를 판정한다. 옵션 준비 실패와 이미 publish된 요청을 구분한다. |
| `src/marvd_mcp/host_export_options_resume.py` | 옵션 준비 재시도에서 UI bootstrap을 반복하지 않도록 기존 resident pump만 사용한다. |

## 2. 기존 연결에서 끊긴 부분

기준 코드의 recovery는 메뉴 전달 뒤 확인 읽기가 실패하면 `observation_required`를 저장한다. 다음 host 설치가 정상 `authoring_context` 응답을 받으면 runner는 unknown-workflow 예외 분기를 지나지 않는다. 그 결과 marker는 미확인 상태로 남고 ordinary grant 발급 시 `AUTHORING_ACTIVATION_UNCONFIRMED`가 발생한다.

그 거절은 broker에서 `rejected / args_invalid / detail`로 변환된다. Engine은 이를 그대로 반환하지만 runner는 `detail`을 저장하지 않는다. 다음 호출은 `returned` 상태를 재개할 수 없다고 판단한다. 실제 job이나 native 작업이 없더라도 같은 run이 계속 `observe_only`로 남는다.

관련 원문:

- [recovery의 marker 처리](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/authoring_activation.py#L209-L242)
- [runner의 예외 안에만 있는 recovery 호출](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/calibration_resume.py#L266-L290)
- [broker의 발급·제출 순서](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/broker/service.py#L240-L263) 및 [일반 예외 응답](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/broker/service.py#L294-L305)
- [runner가 저장하던 응답 필드](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/calibration_resume.py#L188-L209)

## 3. activation 조정과 신규 제출의 순서

새 내부 함수 `reconcile_authoring_activation(engine, *, store, instance, refresh_registry=False)`를 `resume_calibration()`의 host policy 확인·만료 검사 뒤, 새 lease/native 제출 전에 호출한다.

1. 현재 host policy에 묶인 physical instance의 marker를 기존 admission mutex 아래 읽는다.
2. marker가 없으면 끝낸다. 이미 verified이면 추가 SDK 읽기를 하지 않는다.
3. 미확인 marker가 있으면 원래 `failure_request_id`를 가져온다. 이 locator만으로 원래 실패나 host 소유권을 주장하지 않는다.
4. 기존 `recover_authoring_context_once(..., observe_only=True)`가 원래 signed request/response, 실행 중인 broker 계약, 현재 physical identity, owner와 pending 상태를 다시 확인한다.
5. 기존 읽기 전용 `_ready_observation()`이 성공할 때만 marker를 verified로 바꾼다. marker가 중간에 없어지면 `AUTHORING_ACTIVATION_MARKER_MISSING`로 중단한다.

신규 helper는 첫 mutex를 놓은 뒤 기존 recovery를 호출한다. recovery가 같은 mutex를 재귀적으로 잡지 않으며, 기존 physical admission → full-instance writer 순서를 유지한다. 실제 메뉴 전달은 여전히 기존의 authenticated exact unknown-workflow 최초 복구 경로에만 있다. `observe_only=True` 경로는 메뉴를 전달할 수 없다.

native job이 이미 존재하면 기존 job 관측 분기가 먼저 실행된다. `entering`이나 `unknown_outcome`은 이 조정으로 새 작업을 제출하는 대상으로 전환하지 않는다.

## 4. 미제출 판정과 기존 849 journal 복구

### 기존 API와 신규 내부 요소

기존 호출은 `Engine.authoring_submission()`, `register_authoring_session()`, `JobStore.find_intent()`, 기존 lease 발급 및 submit 함수다. 변경되는 것은 이 호출 사이의 좁은 진단·조정 연결이다.

신규 `AuthoringActivationUnconfirmed`는 **physical admission guard에서만** 발생한다. broker는 이 예외만 다음 응답으로 변환한다.

```python
{
    "status": "rejected",
    "reason_code": "AUTHORING_ACTIVATION_UNCONFIRMED",
    "detail": "AUTHORING_ACTIVATION_UNCONFIRMED",
    "intent_id": existing_intent_id,
    "lease_id": existing_lease_id,
    "submission_state": "not_submitted",
    "admission_stage": "before_grant",
    "native_started": False,
    "effect_state": "none",
}
```

`submission_state`, `admission_stage`, 이 응답의 `lease_id`는 새 내부 응답 필드다. runner는 `detail`, `intent_id`와 함께 이를 보존한다. 기존 broker RPC나 외부 MCP 입력에 새 권한 옵션을 만들지 않는다.

신규 `calibration_not_submitted(store, *, intent_id, lease_id)`는 context manager다. 실행 중인 broker가 현재 admission 구현을 사용함을 기존 contract RPC로 확인한 다음, 기존 physical admission mutex를 잡고 `BEGIN IMMEDIATE` 안에서 다음을 대조한다.

- 해당 `lease_id`와 `intent_id`의 lease가 `acquired`이고, 처음 읽은 payload와 동일하다.
- `plan_sha256`, `grant_id`, `request_id`, `result_json`이 모두 NULL이다.
- 같은 intent의 `authoring_sessions`, `authoring_intents`, `authoring_parents`가 없다. revoked session도 부재 조건을 통과하지 않는다.
- 같은 intent 또는 lease를 사용하는 ordinary job이나 `authoring_dispatches` envelope가 없다.
- 해당 physical instance에 현재 owner가 없다. marker도 기존 admission guard를 통과해야 한다.

DB row를 삭제하거나 lease 상태를 뒤로 돌리지 않는다. 이 검사가 통과한 동안에만 caller가 coordinator journal에 미제출 판정과 이전 응답을 기록한다. DB 검사와 journal 전환 동안 physical admission mutex를 유지한다. DB transaction에는 권한을 갱신하는 쓰기가 없다.

### 이 검사가 성립하는 기존 불변식

`bind_calibration_intent()`는 `acquired → bound`와 grant/plan hash를 grant 등록 transaction 안에서 저장한다. native claim은 `bound` 상태와 일치하는 grant만 받아 `claimed/request_id`로 바꾸며, native entry와 같은 transaction에서 commit한다. grant 제출 실패 정리는 session을 revoked로 남기며 lease를 acquired로 되돌리지 않는다. 이 정상 issuer/JobStore 경로에는 해당 기록을 pruning하여 미제출처럼 만드는 단계가 없다.

- [acquired → bound](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/shared/calibration_scope.py#L293-L317)
- [bound → claimed](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/shared/calibration_scope.py#L334-L369)
- [native authority 검사와 동일 transaction의 진입 commit](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/shared/authoring_scope.py#L149-L273)
- [실패한 grant의 보존형 정리](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/broker/authoring.py#L175-L209)
- [intent/job/parent의 원자적 등록](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/broker/store.py#L575-L620)

### 기존 journal도 복구하는 범위

849에서 이미 `returned / rejected / args_invalid`로 저장되어 detail이 유실된 journal도 검사 후보에 포함한다. 먼저 해당 host의 activation marker를 조정해야 하며, 위 DB 검사가 모두 통과해야 `submissions[stage]="not_submitted"`로 전환한다. `args_invalid`만으로 전환하지 않는다. 원래 거절 원인은 복원되었다고 주장하지 않는다. 복구하는 것은 **그 intent가 아직 제출되지 않았다는 사실**이다.

이전 응답과 DB 판정은 새 journal 필드 `submission_reconciliations`에 보존한다. 새 응답은 기존 `submission_results`에 계속 기록한다. 같은 `run_id`, host/rectangle/export intent, lease, 옵션, 경로를 유지한다. 이후 기존 submit 함수를 한 번 호출하며, 그 사이 다른 caller가 같은 intent를 등록했다면 기존 `_submit()`의 durable lookup과 immutable intent 등록이 우선한다.

| 시작 상태 | 판정 | 결과 |
|---|---|---|
| pending activation marker, 새 authoring 응답은 정상 | 기존 실패 원문과 현재 scope의 읽기 조정 성공 | verified로 기록; 메뉴 재전달 없음 |
| 새 typed marker rejection | 같은 intent/lease, verified marker, 권위 DB의 미제출 증명 | 같은 intent를 아직 제출하지 않은 상태로 조정 |
| 849의 returned/rejected/args_invalid | 같은 증명 전부 성립 | 미제출 사실만 복구; 유실된 원인은 미확인으로 유지 |
| rejected이지만 bound/grant/job/dispatch 중 하나라도 존재 | 미제출 증명 실패 | observe_only; authority 기록 유지 |
| entering, unknown_outcome, 응답 유실 | 재조정 후보 아님 | 기존 관측 경로만 유지 |
| accepted/completed job 존재 | 기존 durable job 분기 | 원본 job/결과 회수; 새 제출 없음 |
| 승인 만료 | 기존 expiry 분기 | approval_expired; 만료 연장이나 새 intent 생성 없음 |

## 5. 옵션 준비 실패의 정확한 경계

기준 `DispatcherClient.prepare_request()`는 요청 envelope를 메모리에서 준비하고 서명하여 반환한다. native queue에 쓰지 않는다. 실제 signed history 기록과 queue publication은 `submit_prepared()` 안에 있다.

- [준비 함수의 무발행 계약과 반환](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/ipc.py#L573-L638)
- [signed history와 native queue publication](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/ipc.py#L736-L809)
- [옵션 helper의 준비 → locator 영속화 → 발행 순서](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/host_export_options_resume.py#L23-L46)

따라서 `options_entering=True`이면서 `options_request_id=None`인 기존 journal은 발행 전에 멈춘 상태다. 이 경우만 준비를 다시 진행한다. `DispatchPreparationError`는 원본 `result`를 새 `options_preparation_failure` 필드에 보존하고, 해당 호출은 `blocked_not_submitted`로 끝낸다. 자동 반복 루프를 만들지 않는다. 환경 원인이 해소된 뒤 다음 coordinator 호출이 준비를 다시 할 수 있다.

request ID가 한 번이라도 영속화되었으면 기존 `restore_ordinary_export_options()`만 사용한다. prepare 이후 응답 실패나 unknown 상태를 새 옵션 요청으로 대체하지 않는다. 준비 함수 자체는 pump bootstrap을 호출할 수 있으므로 이 helper의 client에 `bootstrap=None`을 설정한다. 준비를 재개할 때 추가 UI 메뉴 전달이 발생하지 않는다.

## 6. 적용과 직접 확인 범위

이 패치는 849 원문을 기준으로 한다. 적용 시 실행 중인 coordinator와 broker에 실제 수정본이 로드되어야 한다. 기존 contract 확인이 다른 resident source를 감지하면 broker 재시작 요구로 종료한다. 이 패키지는 임의 broker 종료·재시작이나 MD 작업 종료를 수행하지 않는다.

기준 원문 복사본에 통합 patch를 적용하여 제안 수정본과 byte 일치 및 Python 3.11 문법을 확인했다. 명령과 결과는 [README](README.md)에 기록한다. 별도 기능 테스트, 실제 Windows IPC, UI 메뉴 전달, native calibration, OBJ 수집 성공은 검증하지 않았다.

이번 패치로 보장하려는 코드 연결은 marker의 읽기 조정, 권위 기록에 따른 실제 미제출 재개, 원래 요청 ID를 보존하는 옵션 준비 재개다. 별도의 현재 host 실행 기록이 없으므로 이 세 조건이 최근 실제 중단 원인이었다고 단정하지 않는다. 기존 exact confirmation 요구와 승인 만료는 유지하며, 이미 bound/claimed인 요청이나 수동으로 권위 DB 기록을 제거한 상태를 복구 가능한 미제출로 취급하지 않는다.

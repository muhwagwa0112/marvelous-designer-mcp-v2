# 단발 dispatcher 활성화와 교정 runner: 적용 전 코드

기준 SHA: `3606e179cafb8f6fc0e52b031b7112ec878a76f8`.

이번 산출물은 **코드 준비**다. 아래 Python 파일은 production에 적용하지 않았으며 host 실행·native 호출·테스트·push를 수행하지 않았다. 기존 파일을 대체하는 완제품으로 import하면 안 된다. 특히 기존 `src/marvd_mcp/authoring_recovery.py`는 보존하고, 이번 신규 모듈은 **`authoring_activation.py`**로 분리한다.

최신 README는 `Unknown workflow: authoring_context`를 조건부로 설명하며 새 host request/receipt를 제시하지 않는다. 이 코드도 현재 실패를 구형 dispatcher라고 가정하지 않는다. **실제 원본 서명 응답이 정확히 그 오류인 경우에만** 활성화 경로를 연다.

## 1. 제공한 코드와 최소 적용 위치

| 준비 파일 | 적용 대상 | 구현 범위 |
|---|---|---|
| `proposals/automation/authoring_activation.py` | 신규 `src/marvd_mcp/authoring_activation.py` | 정확한 실패 원문 인증, ordinary grant 발행과 activation 사이 mutex, 기존 writer lock, 단발 UI 활성화, signed read 1회, 불확정 활성화 재전달 금지 |
| `proposals/automation/host_export_options_resume.py` | 신규 `src/marvd_mcp/host_export_options_resume.py` | 기존 고정 옵션 operation의 prepare → request ID 저장 → publish; 이후 원본 signed request/receipt로 sealed observation 복원 |
| `proposals/automation/calibration_resume.py` | 신규 `src/marvd_mcp/calibration_resume.py` | stable host/rectangle/export intent, 기존 job 상태 관측, confirmation 전달, 옵션 관측 복구, exact export, 만료 및 unknown 분리 |
| 아래 §3의 삽입 코드 | 기존 `broker/authoring.py` | 기존 grant issuer를 process admission mutex로 감싸고 원래 body는 유지; typed context 오류 추가 |
| 아래 §4의 삽입 코드 | 기존 `ui_bootstrap.py` | 기존 bounded worker 안에서 필요할 때 plugin registry refresh 후 메뉴 한 번 실행 |

새 의존성, MCP tool, 일반 gate framework, native grant 종류, calibration lease 종류는 추가하지 않는다. 기존 grant·lease schema도 이번 코드에서는 바꾸지 않는다. JSON run 파일과 activation marker는 진행 상태일 뿐 ownership이나 교정 증거가 아니다.

적용 후에는 **resident broker도 같은 수정판의 grant issuer를 실행**해야 한다. client 파일만 갱신하고 구형 broker가 남으면 새로운 admission mutex를 따르지 않으므로 race 보호가 성립하지 않는다. 따라서 이 entry는 기존 작업이 없는 상태에서 broker를 정상 종료하고 수정판으로 새로 시작한 설치 경로에서만 활성화해야 한다. **그 배포 연결 자체는 이번 Python 제안 파일에 미적용**이며, 현재 host에서 충족됐다고 확인한 사항도 아니다. broker를 강제 종료하거나 미확정 작업의 owner를 지워 충족시키지 않는다. 이 한계를 `authoring_activation.py` docstring에도 명시했다.

## 2. 활성화 조건과 기존 코드의 직접 원인

현재 `ipc.py::_ensure_pump()` L487–490은 살아 있는 pump를 즉시 재사용한다. 연결이 idle이라는 사실로 workflow 지원까지 보장하지 않는다. 반대로 dispatcher `_load_resident()` L1642–1662와 `ui_pump.ensure_pump()` L97–102는 같은 process에서 메뉴 실행을 통해 callback을 교체하는 경로가 있다.

새 `recover_authoring_context_once()`는 다음 원문을 `DispatcherClient.observer()`의 기존 인증 함수로 다시 읽는다.

- 요청: `risk="read_only"`, exact `workflow.authoring_context`, 빈 args/kwargs.
- 응답: 실제 HMAC 검증·request/PID correlation을 통과한 `error` 또는 `precondition_failed`, `changed=False`, `effect_state="none"`.
- 정확한 오류 문자열: `Unknown workflow: authoring_context` 또는 기존 exception prefix를 포함한 `ValueError: Unknown workflow: authoring_context`.

문자열 일부 일치, caller가 만든 실패 JSON, 단순 timeout, 임의 `AUTHORING_CONTEXT_UNAVAILABLE`, source hash mismatch만으로 활성화하지 않는다. `ipc.py::_read_response()` L263–320이 제공하는 실제 필드는 `authenticated_response=True`, `transport_state="responded"`다. dispatcher의 오류 envelope 기본값과 `ValueError:` prefix는 L1258–1278/L1475–1479에서 확인했다.

disk registration은 `PLUGIN_TITLE="MarvD MCP Dispatcher"`의 정확한 `m_SourcePath`가 현재 `DISPATCHER_PATH`를 가리키는지 확인한다. 자동으로 다른 plugin 등록을 덮어쓰지 않는다. 등록이 다르면 기존 installer를 사용하는 단계로 돌아간다.

```powershell
python -m marvd_mcp.install --authoring --name marvd
```

기존 entry/path를 실제로 바꾸는 경우에만 기존 `--replace-existing`을 사용한다. 이 명령 자체가 resident callback을 갱신하는 명령은 아니다.

## 3. 새 제출과 activation 사이 race를 닫는 작은 변경

### 3.1 기존 broker issuer를 감싸기

현재 `broker.authoring.register_authoring_session()` L97–160의 본문을 그대로 `_register_authoring_session_locked()`로 이름만 옮기고, 같은 위치에 다음 wrapper를 둔다. 원래 승인·scope·계획·DB transaction 검사는 삭제하거나 완화하지 않는다.

```python
# broker/authoring.py — 신규 wrapper, 기존 public 함수 signature 유지
def register_authoring_session(intent, approval_receipt, observed_instance, *, store):
    from ..authoring_activation import authoring_admission
    with authoring_admission(store, observed_instance):
        return _register_authoring_session_locked(
            intent, approval_receipt, observed_instance, store=store,
        )


def _register_authoring_session_locked(intent, approval_receipt, observed_instance, *, store):
    # 현재 L99–160의 본문을 변경 없이 이 함수로 이동.
    # 실제 승인 재검증 → observe_authoring → BEGIN IMMEDIATE → owner/grant 발행.
    ...
```

위 `...`는 기존 함수 전체를 복사한다는 **적용 위치 표기**다. 신규 authority body를 생략한 구현 또는 실행용 stub으로 넣지 않는다. 실제 제공한 신규 `.py` 파일에는 이 stub이 들어 있지 않다.

신규 mutex key는 `{pid, process_start_time}` digest다. dispatcher reload로 plugin nonce가 바뀌어도 같은 physical process의 새 grant 발행을 막는다. 기존 `run_authoring_job()` L657의 `authoring-<전체 instance digest>` writer lock은 변경하지 않는다.

recovery의 lock 순서는 다음으로 고정한다.

1. 신규 physical admission mutex.
2. 기존 full-instance writer lock.
3. 짧은 DB read로 같은 physical process의 non-released owner가 없는지 확인; DB connection 닫기.
4. active transaction, unsettled transport, busy/modal/disabled pump가 없는지 확인.
5. durable `activation_entering` 기록 → UI 한 번 → signed `authoring_context` 한 번.

새 grant 발행이 먼저 끝났으면 recovery가 owner를 보고 거절한다. recovery가 먼저 mutex를 잡았으면 새 grant 발행은 native 진입 전에 거절된다. 이미 실행 중인 writer는 기존 lock 때문에 recovery가 들어가지 못한다. `released`가 아닌 unknown owner도 남겨 두고 거절한다.

**UI 대기 중 SQLite transaction을 열어 두지 않는다.** `observe_authoring()`의 read-only 요청은 broker grant issuer 또는 authoring writer lock을 다시 취득하지 않으므로 recovery의 signed read에서 같은 lock을 재귀 취득하지 않는다. 이는 ordinary authoring 경로의 동시 제출 보호이며, 외부 프로그램이나 사용자의 임의 MD 조작까지 직렬화한다고 주장하지 않는다.

activation marker가 `verified`가 아니면 wrapper가 `AUTHORING_ACTIVATION_UNCONFIRMED`로 새 grant 발행을 막는다. 이후 재개는 읽기로 준비 상태를 확인할 수 있지만 메뉴 전달을 반복하지 않는다. marker·owner·queue·startup marker·native deadline을 지우거나 임의로 released로 바꾸지 않는다.

### 3.2 오류의 request ID를 runner까지 보존

현재 `observe_authoring()` L78–86의 실패 branch를 다음으로 바꾼다. 성공 검증 L87–92는 그대로 유지한다.

```python
if observed.get("status") != "ok" or observed.get("authenticated_response") is not True:
    from ..authoring_activation import AuthoringContextUnavailable
    raise AuthoringContextUnavailable(observed)
```

신규 exception은 `ValueError` 하위형이며 기존 `AUTHORING_CONTEXT_UNAVAILABLE` 문자열 및 원인/request ID를 유지한다. runner가 예외 문자열을 정규식으로 추측하지 않고 request ID를 얻을 수 있게 하는 변경이다. 실제 활성화 허용 여부는 원본 request/receipt 재인증에서 다시 정한다.

## 4. 기존 bounded UI worker의 한 번 실행

`ui_bootstrap.invoke_dispatcher()`의 기존 signature는 `(pid, request_id, *, timeout)`다. 아래 `refresh_registry`는 **이번에 추가할 내부 optional keyword**이며 현재 배포에 있다고 주장하지 않는다.

```python
# ui_bootstrap.py — signature 및 기존 payload 생성 부분 변경
def invoke_dispatcher(pid: int, request_id: str, *, timeout: float,
                      refresh_registry: bool = False) -> None:
    if type(refresh_registry) is not bool:
        raise BootstrapError("Invalid registry refresh option", delivery_uncertain=False)
    # 기존 timeout 검증·Popen·bounded communicate·결과 판정 본문 유지
    payload = json.dumps({
        "pid": pid, "request_id": request_id, "timeout": timeout,
        "refresh_registry": refresh_registry,
    }).encode()
```

`_main()` L137–144의 기존 `desktop_input_lock` 안에서 `UIAutomation`을 만든 뒤 다음 분기만 추가한다.

```python
automation = UIAutomation(payload["pid"])
if payload.get("refresh_registry") is True:
    emit("plugin_registry_refresh")
    automation._refresh_plugin_registry()  # 현재 ui.py L226–295의 실제 메서드
automation.invoke_dispatcher(
    request_id,
    before_dispatch=lambda: emit("dispatch_attempted"),
    progress=emit,
)
```

같은 제목의 메뉴가 이미 보이면 기존 `UIAutomation.invoke_dispatcher()`는 registry refresh를 생략한다. 따라서 installer가 source path를 바꾼 경우에만 이 내부 옵션으로 먼저 refresh하도록 연결한다. same-path source 갱신에는 기본 `False`를 사용한다.

parent wrapper는 30초 timeout을 유지하고 필요시 **UIA worker만** 정리한다. MD를 종료하지 않는다. `invoke_dispatcher()`의 성공 반환은 `None`이며, worker가 메뉴 click을 마쳤다는 의미다. 준비 성공은 그 다음 `observe_authoring()`가 검증하는 signed 계약과 실제 `calibration_case_contract`/case source hash가 판정한다.

메뉴 호출 직전 marker를 저장하므로 delivery 또는 호출 후 관측이 불확정이면 같은 process에 자동으로 두 번째 클릭을 보내지 않는다. `delivery_uncertain=False`도 자동 재시도 권한으로 사용하지 않는다. 실패 결과는 원인을 보존하며 별도 관측으로 해소한다.

## 5. raw rectangle → options → OBJ runner

`resume_calibration(engine, *, run_path, spec, confirmation_tokens=None, option_values=None, refresh_registry=False)`는 **신규 내부 함수**다. 한 번 호출할 때 하나의 bounded advance를 수행한다. poll loop, background schedule, 새 public MCP tool은 만들지 않는다.

`spec`의 고정 필드는 다음 네 개다.

```python
spec = {
    "run_id": persisted_uuid,               # 작업 생성 시 한 번 정해 저장
    "launch_attempt_id": actual_launch_id, # 기존 실제 launcher 기록
    "output_root": fresh_artifact_root,
    "filename": "rectangle-raw.obj",
}
```

run journal은 예를 들어 broker root의 `calibration-runs/<run_id>.json`에 둔다. **fresh artifact root 안에 두지 않는다.** journal을 먼저 만들면 `install_disposable_calibration_host()`의 `CALIBRATION_FRESH_OUTPUT_ROOT_REQUIRED`와 충돌하기 때문이다. 제공 코드에 이 검사를 넣었다.

run ID로 host/rectangle/export intent를 각각 UUID5로 고정한다. input hash가 바뀌면 거절하며 실패·unknown·만료 때문에 새 ID를 만들지 않는다. confirmation token은 해당 stage의 기존 함수로만 전달하고 journal에 저장하지 않는다.

| 단계 | 현재 실제 함수와 signature | runner 동작 |
|---|---|---|
| host | `install_disposable_calibration_host(engine, *, output_root, launch_attempt_id, intent_id, confirmation_token=None)` | `input_required`면 동일 host intent로 반환. 정확한 old-workflow 오류일 때만 단발 활성화 후 다음 advance로 host 승인 재개 |
| rectangle lease | `acquire_calibration_lease(engine, *, host_id, intent_id, native_call_limit=case.MAX_JOB_CALLS)` | 기존 lease면 같은 ID를 사용. launch당 specimen 1회 규칙 유지 |
| rectangle submit | `submit_rectangle2d_calibration(engine, *, lease_id, intent_id, timeout=120.0, confirmation_token=None)` | submit 진입 전에 journal 기록. 확인 못 한 제출은 같은 intent 조회만 수행 |
| options | 기존 `observe_ordinary_export_options(engine, *, pid, timeout=30)`의 고정 operation | 지속 가능한 request ID를 얻기 위해 아래 신규 prepare/persist/publish variant 사용 |
| export lease | `acquire_export_calibration_lease(engine, *, host_id, intent_id, predecessor_request_id, option_observation, option_values, filename="rectangle-raw.obj", native_call_limit=case.MAX_JOB_CALLS)` | 실제 settled rectangle와 sealed options로만 발행. 명시적 option values를 고정 |
| export submit | `submit_raw_obj_calibration(engine, *, lease_id, intent_id, timeout=120.0, confirmation_token=None)` | 별도 stable export intent. 기존 exact external confirmation 유지 |
| raw 회수 | `observe_raw_obj_calibration(engine, *, lease_id, intent_id)` | 실제 completed job/settled lease의 기존 signed artifact authority를 사용. 물리 교정으로 승격하지 않음 |

`Engine._authoring_wait(..., as_job=True)` L309–312는 이미 완료된 job에도 `submitted`를 반환할 수 있다. 그래서 runner는 이 문자열로 다음 단계를 결정하지 않고 **`JobStore.find_intent()`의 실제 job state와 settled lease/request**를 읽는다.

`unknown`, `failed`, `cancelled`, `blocked` job은 원본 상태를 반환하고 재제출하지 않는다. submit 진입 기록이 있는데 아직 job을 찾지 못했으면 ack 소실 가능성을 보존한다. 실제 `native_started=False`, `effect_state="none"`인 precondition 실패는 `blocked_not_submitted`로 구분하되 자동 재실행하지 않는다. `bound/claimed` lease인데 parent job을 찾지 못하는 경우도 observe-only다.

## 6. 옵션 관측 복구의 구체 변경

현재 `OrdinaryExportOptionObservation`은 내부 issuer seal이 있는 객체다. 단순 JSON으로 저장했다가 caller가 같은 모양의 객체를 만들어 복구하면 기존 권한 경계를 잃는다. 또한 현재 observer는 request ID를 publish 전에 runner에 넘기는 hook이 없다.

신규 `host_export_options_resume.py`의 두 함수는 이 공백만 처리한다.

```python
observe_ordinary_export_options_once(
    engine, *, pid, expected_scope, record_prepared, timeout=30.0
)
restore_ordinary_export_options(
    request_id, *, runtime_root, expected_scope
)
```

첫 함수는 기존 operation과 같은 `WORKFLOW`, `CALL_LIMIT`, `Risk.READ_ONLY`를 사용한다. 기존 `DispatcherClient.prepare_request()`로 고정 envelope를 만들고, coordinator에 request ID를 durable하게 저장한 뒤에만 `submit_prepared()`를 호출한다. `record_prepared`는 설치된 coordinator의 로컬 저장 함수이며 public tool payload로 callback을 받지 않는다.

두 번째 함수는 **기존 `host_export_options._authenticate()`를 그대로 호출**하여 원문 서명·scope·budget·descriptor·native execution을 검증한 후 같은 seal 형식의 객체를 발행한다. 재개 과정에서 SDK call을 보내지 않는다.

publish 후 응답을 못 받았으면 저장한 request ID를 관측한다. 새 options request를 자동 발행하지 않는다. `options_entering=True`인데 ID 저장까지 못 갔다면 publish 전 중단이므로 `blocked_not_submitted`로 구분한다. 원문이 없거나 서명이 맞지 않는 경우에는 데이터를 만들어 채우지 않는다.

## 7. 만료는 재설치나 새 intent로 회피하지 않는다

현재 host policy와 lease는 승인 receipt의 `expires_at`를 상속한다. 기존 host ID가 있으면 `install_disposable_calibration_host()` L108–114는 이전 policy를 반환하며 만료를 갱신하지 않는다. `require_live_calibration_binding()`은 실제 `CALIBRATION_HOST_POLICY_CHANGED_OR_EXPIRED`로 차단한다.

runner의 순서는 **기존 제출/unknown 상태 관측 → 이미 완료된 raw 회수 → 미제출 다음 작업의 policy 만료 판정**이다. 따라서 expiry를 이유로 이미 전달되었을 수 있는 작업을 미제출로 표시하지 않는다.

| 상태 | 현재 코드 준비안의 처리 |
|---|---|
| export completed/settled 후 policy 만료 | expiry 검사보다 먼저 `observe_raw_obj_calibration()`로 기존 raw artifact 회수. 새 export 없음 |
| rectangle completed/settled 후 export 미제출 상태로 만료 | 서명된 historical rectangle readback과 request ID를 반환하고 `approval_expired`로 중단. 새 export lease 발행 없음 |
| 기존 options 관측 완료 후 만료 | 원문 request/receipt를 신규 restorer로 읽을 수 있음. 이를 새 export 권한으로 사용하지 않음 |
| native 제출/entry 후 결과 unknown | 기존 intent/lease/journal 관측만 허용. 만료가 unknown을 해소하거나 deadline을 연장하지 않음 |
| acquired lease 또는 host만 있고 미제출 상태로 만료 | 명확한 만료 이유 반환. 같은 installer 반복, 새 run/intent/lease로 우회하지 않음 |

**승인 만료 뒤 남은 export까지 실행을 재개하려면 별도 신규 적용 지점이 필요하다.** 예시 내부 API는 `renew_disposable_calibration_authorization(engine, *, host_id, renewal_intent_id, confirmation_token=None)`다. 이것은 현재 구현되었다고 주장하지 않는다. 이 함수가 필요해지는 이유와 허용 범위는 다음으로 제한한다.

- 기존 signed host policy와 실제 created launch/process/source/current document를 재확인.
- 새 정확한 confirmation으로 남은 미제출 case만 승인. 확정 rectangle을 다시 생성하지 않음.
- 이미 native entry된 lease/unknown job/grant/deadline을 수정하지 않음.
- 새 승인 적용이 가능한 미제출 lease인지 기존 broker/owner transaction에서 판정.
- 확인된 raw evidence와 기존 specimen/predecessor 단일성은 보존.

이번 runner는 이 갱신 함수를 가짜 stub으로 호출하지 않는다. 미구현 상태에서는 명확하게 `approval_expired`를 반환한다. 따라서 이 산출물의 “재개”는 **기존 승인 유효 범위에서의 durable 진행과 이미 생성된 결과 회수**를 뜻하며, 만료 뒤 자동 승인 갱신이나 무조건 완주를 뜻하지 않는다.

## 8. 적용 시 직접 확인할 pass/fail 지점

새 테스트 체계·전수 회귀·CI는 설계하지 않는다. 아래는 이번 변경의 구체적인 판정점이다.

| 지점 | Pass | Fail 시 행동 |
|---|---|---|
| 실패 원문 | exact signed authoring-context unknown-workflow | UI 활성화 0회, 실제 오류 반환 |
| 동시 제출 | physical admission lock과 기존 writer/owner가 충돌 없이 배타 실행 | 승인/활성화 중 하나가 native 진입 전 거절; 원본 owner 유지 |
| UI 전달 | durable marker 후 메뉴 최대 1회, signed context와 case hash 일치 | marker observe-only, 메뉴/native 요청 재전송 없음 |
| options 재개 | publish 전에 ID 저장, 같은 signed 원문으로 seal 복원 | 해당 ID 관측만 수행, 새 publish 없음 |
| job 결과 | 실제 completed job와 authenticated settled request | `submitted` 문자열만으로 후속 단계 진행 금지 |
| 만료 | 이미 확정된 raw는 회수, 미제출과 unknown은 구분 | authority/deadline 수정 없이 정확한 상태 반환 |

이 문서 작성 중 위 runtime 판정을 실행하지 않았다. 부모 작업에서 수행하는 제안 파일의 문법 확인도 MD 동작·lock 경합·교정 실행 검증과 구분한다.

## 근거 소스

- [ordinary grant 및 실행 lock](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/broker/authoring.py): L71–160, L642–708.
- [기존 IPC 인증·pending·prepare](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/ipc.py): L234–320, L423–478, L487–490, L573–638.
- [bounded UI bootstrap](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/ui_bootstrap.py): L21–45, L65–148.
- [plugin registry refresh](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/ui.py): L137–166, L226–295.
- [resident 모듈 교체](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/plugin/marvd_mcp_dispatcher.py): L1642–1734.
- [실제 calibration 함수·만료 상속](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/calibration.py): L92–175, L178–321, L379–436.
- [옵션 observer 및 원문 인증](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/host_export_options.py): L14–88.
- [기존 native host/lease 만료 검사](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/shared/calibration_scope.py): L71–110.
- [기존 inter-process lock 구현](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/3606e179cafb8f6fc0e52b031b7112ec878a76f8/src/marvd_mcp/lock.py).

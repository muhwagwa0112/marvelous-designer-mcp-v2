# Generated 후보 재개 수정안

기준 커밋: `84923119dcfecac1ea2515849373c88a1650d5e8`. 이 문서와 `patches/02_generated_resume.patch`는 **적용 전 제안 코드**다. 생산 소스·Windows host·Marvelous Designer에 적용하거나 실행하지 않았다.

## 변경 범위

| 대상 파일 | 변경 |
|---|---|
| `src/marvd_mcp/generated_candidates.py` | 기존 관측 로직을 `_observe_action()`으로 분리하고, 후보 시작 시 원래 ABANDON을 먼저 관측·재인증한다. 정상 경로와 재개 경로가 같은 품질 comparison 전이를 사용한다. |
| `src/marvd_mcp/generated_store.py` | 읽기 전용 내부 조회 `retained_abandonment()`를 추가한다. 기존 action/intent·인수·예약량을 재사용한다. |
| `src/marvd_mcp/broker/generated_finalizer.py` | `authenticate_generated_finalizer()`에서 pending/unknown 및 같은 child의 관측 시점 차이를 처리한다. terminal 인증과 delivery 판정은 유지한다. |

새 dependency, DB 테이블·컬럼, 공개 MCP 명령, 권한 발급기는 추가하지 않는다. `base/generated/src/`는 기준 커밋 원문, `edited/generated/src/`는 이 패치만 반영한 복사본이다. patch 경로는 저장소 루트 기준 `a/src/...`, `b/src/...`이다.

## 확인된 원인

기존 `submit_finalizer()`는 child를 `queued`로 저장한다. 그러나 `authenticate_generated_finalizer()`가 곧바로 terminal 인증을 호출하여 정상 대기도 `GENERATED_FINALIZER_TERMINAL_CHILD_REQUIRED`로 거절했다. 알려지지 않은 결과도 settlement가 있어야 하는 경로에 진입했다. 원문: [generated_store.py L394–459](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/generated_store.py#L394-L459), [generated_finalizer.py L191–250](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/broker/generated_finalizer.py#L191-L250).

또한 ABANDON의 broker fence는 실제 종료보다 먼저 artifact exclusion을 저장한다. 다음 coordinator 호출은 다시 generation부터 인증하여 exclusion에서 막혔고, 원래 ABANDON의 종료 관측에 도달하지 못했다. finalizer ABANDON의 경우도 원래 disposal permit을 조회하기 전에 살아 있는 프로세스를 다시 열도록 요구하는 경로로 되돌아갔다. 원문: [generated_worker_lifecycle.py L362–393](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/generated_worker_lifecycle.py#L362-L393), [L470–482](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/generated_worker_lifecycle.py#L470-L482), [native_generated_candidates.py L291–310](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/native_generated_candidates.py#L291-L310), [generated_candidates.py L327–409](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/generated_candidates.py#L327-L409).

## Finalizer의 상태 전이

| 실제 저장된 child 상태 | 패치 동작 | coordinator 결과 |
|---|---|---|
| 아직 child 없음 | `None` 반환 | 같은 action의 `observe_only`; 새 submit 없음 |
| `queued`, `running` | `None` 반환 | 정상 대기. 실행 중이라는 이유만으로 ABANDON하지 않음 |
| `unknown` 또는 결과의 `effect_state == unknown` | `None` 반환 | 기존 `unknown_action_observed()`와 disposal 권한 판정으로 연결. permit이 없으면 관측 유지하고, 기존 verifier의 명시적 거절은 유지 |
| 알려진 terminal, 같은 child의 상태 스냅숏만 변경됨 | job ID·kind·request가 같으면 `None` 반환 | 다음 호출에서 같은 child 재관측 |
| 알려진 terminal, job ID·kind·request가 다름 | 기존 identity 거절 | `blocked` |
| 알려진 terminal이며 raw/current 일치 | 기존 `authenticate_finalizer_terminal()` 호출 | 실제 journal·counter·선택 project·source 검증을 통과한 결과만 반환 |

이 분기는 전달 성공이나 `FinalEvidence`를 만들지 않는다. `_native_terminal`, source receipt, reopen 검증, 요청 형식·consumer 판정은 기존 경로가 담당한다. 아직 공급자가 없거나 delivery가 검증되지 않은 상태를 성공으로 바꾸지 않는다.

## 새 내부 조회 API와 기존 인증의 연결

추가하는 내부 API:

```python
GeneratedCandidateStore.retained_abandonment(
    plan, candidate_id
) -> tuple[Action, CandidateEvidence | None] | None
```

이 API는 `candidate/<id>/abandon`과 `candidate/<id>/final/abandon` 중 이미 저장된 action만 읽는다. 둘이 동시에 존재하면 충돌로 거절한다. 승인된 batch, 고정 action/intent ID, ABANDON 종류와 0인 native reservation, 원래 unresolved action의 종류·worker·scope·예약량을 대조한다. 조회 중 `reserve()`, permit 발급, OS 종료, native dispatch는 호출하지 않는다.

반환된 action은 권한이나 완료 증명이 아니다. coordinator는 `_observe_action()`을 통해 다음 **기존** 함수를 사용한다.

- cached verified 결과가 있으면 `NativeGeneratedReceiptVerifier.recheck_cached()`를 호출한다.
- cached 결과가 없으면 `GeneratedPorts.observe()`와 `ReceiptVerifier.authenticate()`로 같은 action을 관측한다.
- 둘 다 기존 `GeneratedWorkerDisposition.authenticate()`와 `_authenticate_fences()`에 연결된다. 원래 broker/runtime fence, grant 철회 기록, 원래 permit, actual process exit receipt, signed artifact exclusion을 재인증한다.
- 인증이 완료된 경우만 `record_verified()` 및 `exclude_abandoned_candidate()`로 동일한 evidence를 보존하고 다음 후보로 진행한다.

실제 인증 구현: [native_generated_candidates.py L112–150](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/native_generated_candidates.py#L112-L150), [generated_worker_lifecycle.py L582–700](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/84923119dcfecac1ea2515849373c88a1650d5e8/src/marvd_mcp/generated_worker_lifecycle.py#L582-L700).

| 저장된 ABANDON 상태 | 재개 |
|---|---|
| 기존 action만 있고 disposition 관측 없음 | 같은 action 관측을 기다린다. 새 action·permit·종료 요청을 만들지 않는다. |
| `broker_fenced` 또는 `entering`, 아직 인증 가능한 exit 없음 | 원래 action ID로 `observe_only` |
| 실제 `exited`, 아직 coordinator result 미저장 | 기존 lifecycle 인증 → 원래 action에 verified result 저장 → exclusion 보존 → 다음 후보 |
| cached verified | fence·철회·종료·exclusion 재인증 → exclusion 보존 → 다음 후보 |
| 기록·서명·scope가 다름 | 거절. unsigned JSON이나 state 문자열만으로 skip하지 않음 |

기존 lifecycle의 `observe()`는 `entering` 상태에서 실제 동일 프로세스 종료 또는 확인 가능한 원래 프로세스 소멸을 기록한다. 이 패치는 `reserved/broker_fenced`에서 중단되어 종료 관측 경로에 도달하지 못하는 lifecycle의 crash gap까지 복구하지 않는다. 그 상태에서 종료 요청을 재발송하지 않으며, 인증 가능한 원래 종료 증거가 없으면 관측 대기를 유지한다.

## Final ABANDON과 품질 비교 이력

final ABANDON은 generation의 품질 보고서를 비교한 뒤 발생한다. 재개 시 이 후보를 단순히 건너뛰면 다음 후보의 comparison 기준이 달라져 이미 저장한 immutable candidate record와 충돌할 수 있다.

따라서 final ABANDON 조회에 한해 기존 `source_evidence()`로 **원래 verified generation의 서명된 CandidateEvidence**를 함께 읽는다. 기존 `verified_result()`와 정확히 일치하고 candidate·spec·worker·selected project가 같은지 확인한다. lifecycle disposition 인증을 완료한 뒤, 정상 경로와 동일한 `remember_measurement()`를 사용하여 그때의 reference 갱신 및 final-abandon 초기화를 복원한다.

이 역사적 보고서는 상대 비교 이력에만 쓰인다. 현재 scene을 재인증했다는 증거, 최종 선정 결과, 미확인 출력의 delivery 증거로 사용하지 않는다. abandoned candidate는 재개 경로에서 `FINALIZE`나 `complete()`로 이동할 수 없다. 현재 selection policy `first_full_delivery_pass_v1`와 모든 절대 품질·출력·consumer 조건을 유지한다.

## 보존하는 실행 경계

원래 native child의 unknown 상태, action/intent ID, journal 및 cumulative reservation은 변경하지 않는다. ABANDON 재개는 기존 permit만 인증하며 재발급하지 않는다. artifact exclusion은 유지한다. 다음 후보는 이미 승인된 유한 목록의 별도 action/intent와 fresh worker 경로로만 시작하며, 기존 `reserve()`의 budget/deadline 검사를 그대로 거친다.

unknown consumer 또는 외부 효과를 반복하는 경로를 추가하지 않는다. 새 finalizer delivery 성공 경로, generated source factory 설치, host activation과 worker acquisition 공급은 이 패치 범위가 아니다.

## 작성 및 검증 상태

기준 원문 복사본에 통합 patch를 적용하여 제안 수정본과 byte 일치 및 Python 3.11 문법을 확인했다. 명령과 결과는 [README](README.md)에 기록한다. Production 적용, typecheck, 기능 테스트와 host/MD 실행은 수행하지 않았다. 실제 host에서의 실행 성공과 최종 모델링 품질을 보장한 결과가 아니다.

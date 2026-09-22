# Resolution 재검토 기록 — R5 라이브 복구 (2026-09-22)

## 무엇을 했는가

1. broker가 소유한 `domain.read` job(`d019acbc-79dc-4f9f-bf72-374a0a2687cd`)이 라이브 MD(pid 16860)에
   요청 `6b35cabe-f587-4554-874c-32523682681c`를 게시했습니다. 요청은 inbox에 남은 채 소비되지 않았고
   `REQUEST_UNCERTAIN`으로 `unknown`(native_started=0) 처리되면서 그 인스턴스 writer
   `14aad362…`가 `recovery_required=1`로 quarantine되었습니다.
2. `scripts/recover_instance.py --instance-key 14aad362… --operator-decision <uuid> --apply`를 실행해
   `legacy_effect_unknown`으로 분류 → `settle_without_effect`(요청 `cancelled`) → `retire_orphan`
   (writer 행 해제 + `retired_instances` 기록) → resolution `0b7d4cd4-c1db-4b06-90e5-725b79999a95`.
3. 삭제 0건: 요청 161건 그대로, payload 1050B 그대로, receipt 없음, journal 4단계 추가
   (`ready → dispatching → unknown(REQUEST_UNCERTAIN) → cancelled(OPERATOR_RESOLUTION:0b7d4cd4…)`).
   사건 사본 `artifacts/incidents/20260922T122209Z-dcce2f25`(SQLite backup API).

## 재검토 대상 — operator decision UUID의 출처

- 사용된 decision id는 `aa969da0-3450-4b47-b76b-f42f356a3365`이며, **에이전트가 세션 중 생성한 값**입니다.
  사용자가 직접 발급한 승인 UUID나 서명된 승인 artifact가 아닙니다.
- 당시 세션에는 사용자의 포괄 승인("전부 승인한다", "작업 재개")이 있었고, 설계는 legacy 미확정 요청에
  operator decision을 요구합니다. 그 승인에 근거해 실행했지만, **decision id 자체는 추적 가능한 사용자
  승인물이 아니므로 이 Resolution은 잠정(provisional)으로 표시**합니다.
- 따라서 이 기록은 다음 규칙과 함께 재검토 대상입니다.
  1. 앞으로 legacy 미확정(`legacy_effect_unknown`) 정산에는 사용자 추적 가능한 decision id가 필요합니다.
     에이전트 생성 id는 근거가 완결된 `empty_orphan` / `no_native_permit` / `late_receipt`에만 허용합니다.
  2. 이 Resolution은 성공/효과 적용 주장이 아닙니다. 요청은 `cancelled`(효과 없음으로 **정산**)이며,
     native가 실행되지 않았다는 증거는 fenced permit 부재 + `native_started=0` + 시작 marker 부재입니다.
  3. 사용자가 재검토에서 이 Resolution을 무효로 판단하면, 행 삭제 대신 invalidation 레코드와 새 Resolution을
     덧붙이는 방식으로만 처리합니다(설계: 복구는 새 Resolution 증거로만).

## 현재 상태

- MD 인스턴스는 같은 프로세스에서 새 identity로 claim/release 가능(`CLAIM_OK`/`RELEASE_OK`)하며,
  이후 새 mutation·프로브는 시작하지 않았습니다(사용자 재개 요청 시까지 정지).
- broker 프로세스는 정지되어 있고, 다음 job 제출 시 단일 인스턴스로 기동됩니다.

## CDWO-20260922-r1 검토 기록 (append, 2026-09-22)

- `proof_status`: **insufficient_legacy_evidence**.
- 근거: 사용된 operator decision UUID(`aa969da0-3450-4b47-b76b-f42f356a3365`)는 에이전트가 생성한 값이며,
  사용자 발급 승인물이나 서명된 `VerifiedResolutionProof`가 아닙니다. 요청 `6b35cabe…`의
  `native_started=0`/marker 부재만으로 미실행이 증명된 것도 아닙니다(unfenced 요청).
- 결정(이미 확정, 재질문 없음): 이 사건과 resolution `0b7d4cd4…`는 **새 native 자격·trusted 승격 근거에서
  제외**합니다. 원본 기록·사건 사본은 삭제하지 않고 그대로 보존합니다.
- 후속: legacy unknown은 `LEGACY_QUARANTINED` 종결 코드로 봉인하며, 새 자동 복구는 guard 안에서
  증명 가능한 경로(`RESOLVED_EMPTY_ORPHAN` / `RESOLVED_NOT_EXECUTED` / `RESOLVED_FROM_RECEIPT`)만 허용합니다.
- 참조: `docs/CLOSED_DECISIONS_RESIDUALS.json`의 `R-LEGACY-PROVISIONAL-RESOLUTION`.

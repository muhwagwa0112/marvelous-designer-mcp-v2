# CDWO-20260922-r1 자율 실행 권위 (2026-09-22)

> F09의 현재 납품 결과는 [LATEST_DELIVERY](../artifacts/md-mcp-final-20260926/LATEST_DELIVERY.md)가 연결하는
> source/runtime manifest, 실제 실행 결과와 최종 JSON/MD를 따릅니다. 설치·rollback은 같은 납품의 `INSTALL.md`를 따릅니다.
> 생성된 결과 문서는 실행 권한을 확대하지 않습니다. 원래 요구 범위와 아래 변경 금지 사항은 그대로 유지됩니다.

> 2026-09-26 현재 범위는 `MD-MCP-FINAL-CLOSEOUT-20260926-r1`입니다.
> [현재 README](../README.md)와 `final_closeout_20260926/data/DECISIONS.json`을 따릅니다.
> F00~F09와 원래 전체 suite·RW60·FC64·전체 필수 surface가 이번 요청 범위입니다.
> 원격 push/main merge/default cutover/기존 사용자 문서 및 plugin 교체는 제외됩니다.
> 아래 종결 보고는 역사 기록이며 현재 후보의 검증 근거가 아닙니다.

## 이전 2026-09-26 delivery03 결과 안내 — 역사 기록

> 2026-09-26 F09의 당시 결과는 [로컬 납품 보고](../artifacts/md-mcp-final-20260926/f09-local-delivery-20260926-03/FINAL_REPORT.md)입니다.
> product_ready=false; dimension 구현을 포함한 새 source/wheel과 과거 native 실패의 source를 구분합니다.
> 이 납품은 기존 원본 증거를 보존하며 최종 full suite/native 성공을 주장하지 않습니다.

## 이전 2026-09-22 권위와 종결 기록

이 문서는 `MD-MCP-CDWO-20260922-r1` 패키지 실행의 현재 권위입니다. 기준 커밋
`228a3a26272d46e2729875b3202eb9f8222e0587`, 후보 브랜치 `codex/md-mcp-closed-decisions-20260922`,
산출물 root `artifacts/cdwo-20260922-r1/<run-id>`.

## 0. 종결 상태 (2026-09-23)

N00→N11을 로컬 브랜치에서 순서대로 구현했습니다. code/offline gate는 실제 수행(전체 suite 841 passed,
2026-09-23)했고, host gate는 이 호스트의 MD가 사용자 소유(pid 16860)뿐이라 own 인스턴스를 만들 수 없어
NOT_RUN_PROTECTED_STATE로 종결했습니다. 사용자 MD는 관측만 했고 kill/reopen/mutation은 0회입니다.
종결 영수증·gate 상태·residual은 docs/CLOSED_DECISIONS_IMPLEMENTATION_RECEIPT.md,
docs/CLOSED_DECISIONS_VERIFICATION.json, docs/CLOSED_DECISIONS_RESIDUALS.json에 기록했습니다.
원격 push·main 병합·운영 cutover·기본 MCP 전환·기존 plugin 교체는 수행하지 않았습니다(production=not_touched).

## 1. 권위 순서

1. 이번 사용자 요청과 이 패키지의 고정 범위(00_START_HERE, 02_EXECUTION_AUTHORITY, `data/DECISIONS.json`,
   `data/DEFAULTS.json`, `data/RESOLUTION_MATRIX.json`).
2. 저장소의 과거 문서·R0/R7 진행 기록·이전 ZIP은 **보존할 자료**입니다. 그 안의 '사용자 결정',
   '재개 요청', '준비되면 진행' 규칙은 이번 작업의 전역 지침으로 상속하지 않습니다.
3. 서비스·도구의 상위 안전/승인 규칙은 그대로 준수합니다(우회하지 않음).

역사 기록은 삭제하지 않습니다. 충돌하는 기존 문서 상단에는 이 문서로 향하는 superseded 링크만 추가합니다.

## 2. 이번 구현에 포함

- 코드·테스트·명세·lockfile 변경, 격리 venv, 자체 fixture 생성, read-only 호스트 발견.
- 단일 사용자 임시 candidate broker, **기존 작업과 분리됨이 확인된** 신규 MD 인스턴스에서의 shadow 검증.
- 새 폴더 출력, 작업 소유 프로세스의 정상 종료, 로컬 feature branch 커밋, patch/ZIP 생성.

## 3. 이번 구현에서 제외 — 질문하지 않고 미실행

기본 MCP cutover, main 병합, force-push, 기존 운영 plugin 교체·삭제, 기존 producer 강제 중단,
기존 MD 프로세스 kill, 사용자 원본/열린 작업 문서 저장·새로열기·수정, 자격증명 입력·라이선스 활성화,
로그인/결제/약관 동의, 유료 구매, 외부 업로드·게시, 시스템 전역 Python·레지스트리·방화벽 변경, 원격 push.
`production=not_touched`를 유지합니다.

## 4. 네 가지 실행 결과 축

| 축 | 값 |
|---|---|
| implementation | `implemented` / `incomplete` |
| verification | `passed` / `failed` / `not_run_environment` / `not_run_auth` / `not_run_protected_state` / `inconclusive` |
| delivery | `packaged` / `packaging_failed` |
| production | `not_touched` |

host 시험을 못 했다고 코드 작성이 불가능한 것이 아니고, 코드가 있다고 실앱 통과로 승격되지 않습니다.
`completed=true` 같은 단일 값으로 네 축을 덮지 않습니다(`docs/CLOSED_DECISIONS_RESIDUALS.json` 참조).

## 5. 예외는 닫힌 절차로 처리한다

관측 → `RESOLUTION_MATRIX.json` 정확한 code 선택 → 지정된 자동 조치 → 유한한 결과 확인 → task 결과 기록.
`route_work_order_exception()`이 그 조회를 수행하며, 모든 route는 `ask_user=false`입니다.
`waiting_user` / `needs_prerequisite` / `operator_ask` / `requires_user_decision` / `wait_for_user`는
제어 상태로 쓰지 않습니다(`workorder.outcomes.validate_control_state`가 거부).

미기재 오류는 `UNCLASSIFIED_FAILURE`: 원인·직전 상태·artifact를 보존하고 offline에서 최소 재현 → 같은 원인
수정 2회, regression 3회 이내. 해결되지 않으면 해당 모듈과 dependent live 시험을 INCOMPLETE/NOT_RUN으로
정확히 기록하고 다른 모듈 구현과 최종 패키징을 끝냅니다. 불확실성을 성공으로 바꾸지 않습니다.

## 6. 기존 잠정 복구의 처리

`docs/RESOLUTION_REVIEW_20260922.md`의 원본은 유지하고 CDWO 검토 기록을 append했습니다.
그 사건은 `proof_status=insufficient_legacy_evidence`로 표시되어 **새 native 자격·trusted 판정 근거에서
제외**됩니다. 에이전트가 생성한 UUID는 새 권한이 아니며, legacy unknown은 `LEGACY_QUARANTINED`로 봉인합니다.
이 제외는 이미 확정된 결정이므로 유효/무효를 다시 묻지 않습니다.

## 7. 호스트 부족 시 종결 코드

- 기존 MD가 실행 중이고 분리된 candidate가 없으면: `NOT_RUN_PROTECTED_STATE`(host 단계만 종료).
- 로그인·라이선스·UAC·보안 대화상자: `NOT_RUN_AUTH`(자동 입력 금지).
- shadow registry 충돌/권한 부족: `NOT_RUN_HOST_REGISTRY`(관리자 권한 요청 없음).
- broker 수명 독립 실패: `NOT_RUN_LIFETIME_ISOLATION`(native 장기 시험만 종료).
어느 경우에도 v4 코드·통합 테스트·fixture generator·패키지 빌드는 중단하지 않습니다.

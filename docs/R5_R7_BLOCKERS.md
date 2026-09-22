# R5–R7 남은 항목과 다음 단일 작업 (2026-09-22)

> **대체 범위 안내 (CDWO-20260922-r1)**: 아래 '사용자 결정 불필요/재개 시' 표현은 후속 패키지 실행
> 범위에서 대체되었습니다. 현재 권위는 [AUTONOMOUS_EXECUTION_AUTHORITY.md](AUTONOMOUS_EXECUTION_AUTHORITY.md)와
> `data/RESOLUTION_MATRIX.json`의 종결 코드입니다. 본문은 역사 기록으로 보존됩니다.

범위 규칙(사용자 확정): cutover/kernel 전환/legacy producer 중단/기본 MCP cutover는 out-of-scope로 영구
보류합니다. fixture는 워크오더가 허용한 **자체 생성/허가된 복제 fixture**를 쓰고, 사용자 원본 문서는 절대
mutation하지 않습니다. 아래는 사용자에게 결정을 요구하지 않으며, 준비되면 수행할 단일 작업만 적습니다.

## 열린 observation 조건 (워크오더 기준)

| 조건 | 출처 | owner | resolve_with | block_scope | 전제 |
|---|---|---|---|---|---|
| animation recording 분할/재개 연속성 | U07 | WP13 | short approved motion | record resume | `short approved motion fixture` |
| world-position/collision getter 부재 | PROBLEM-AC073 | runtime | reviewed collision observation primitive | collision observation | 관찰 프리미티브 |
| license/login modal 관측 | RECOVERY-USER-INPUT | user | 사용자 자격증명/로그인 입력(자동 정상화 금지) | license/login modal observation | interactive MD login |

- 위 조건들은 케이스 판정이 아니라 **범위 조건**입니다. 해당 케이스들의 `execution_state`는 `not_run`이며,
  registry는 `blocked/failed/verified`를 만들지 않습니다(`blocked`는 실행 경로 자체가 불확실할 때만).
- 해소는 `scripts/resolve_condition.py`로 resolution 레코드를 append하는 방식만 사용합니다.
- `U10`(consumer_verified label)은 설치된 OpenUSD/Blender 실측으로 **해소됨**:
  `docs/verification/consumer-observation-20260922T123008Z.json`.

## 남은 blocker (사용자 결정 불필요)

1. **MD 쪽 dispatch loop** — broker가 게시한 요청이 inbox에 남은 채 소비되지 않아 `REQUEST_UNCERTAIN`이
   됩니다(`docs/R5_WORKFLOW_PROGRESS.md`). 트리거 경로가 bootstrap ticket만 전달해 plugin이 bootstrap-only로
   종료하는 것이 원인이며, ticket 없는 재호출 경로가 필요합니다.
   → 다음 단일 작업: ticket 없는 plugin 실행 경로를 코드/리뷰 범위에서 준비(live 실행은 재개 요청 시 1회).
2. **`GetClothPositions` 빈 리스트** — 네이티브 캐시 관찰 프리미티브 없음. 조건 변경 전 재실행 금지.
3. **격리 fixture 기반 live 편집 단면** — `domain.plan`(rename→fabric→save)은 오프라인 통합까지 검증했고,
   live 실행은 자체 fixture로 격리 문서를 만들어 진행합니다(원본 문서 mutation 금지).

## fixture 정책 (질문 금지)

- 격리 fixture는 `artifacts/host-fixtures/`의 자체 자산(예: `stock-mannequin-avatar.avt`, avatar/pattern/
  internal-shape 레시피 fixture)에서 직접 만듭니다.
- 사용자 원본 문서·의상·설정은 mutation 대상이 아니며, 실패 시에도 신규 파일만 정리합니다.

## 다음 단일 작업 후보 (사용자 결정 불필요)

1. ticket 없는 plugin 실행 경로 준비(코드/리뷰 범위) — live 실행은 재개 요청 후 1회.
2. 자체 fixture로 격리 문서를 만드는 경로 정리(워크오더가 허용한 범위) 후, 재개 시 `domain.plan` 1건 실행.
3. U07 모션 fixture가 준비되면 resolution 후 AC-081/082/083을 1회 재측정.

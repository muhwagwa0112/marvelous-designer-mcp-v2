# R5–R7 남은 항목과 다음 단일 작업 (2026-09-22)

범위 규칙(사용자 확정): cutover/kernel 전환/legacy producer 중단/기본 MCP cutover는 out-of-scope로 영구
보류합니다. fixture는 워크오더가 허용한 **자체 생성/허가된 복제 fixture**를 쓰고, 사용자 원본 문서는 절대
mutation하지 않습니다. 아래 항목은 사용자에게 질문하지 않고, 준비되면 바로 수행할 단일 작업만 적습니다.

## 남은 blocker (사용자 결정 불필요)

1. **MD 쪽 dispatch loop** — broker가 게시한 요청이 inbox에 남은 채 소비되지 않아 `REQUEST_UNCERTAIN`이
   됩니다(`docs/R5_WORKFLOW_PROGRESS.md`의 라이브 기록). 원인은 트리거 경로가 bootstrap ticket만 전달해
   plugin이 bootstrap-only로 종료하기 때문이며, 큐를 소비하려면 ticket 없는 재호출이 필요합니다.
   → 다음 단일 작업: ticket 없는 plugin 실행 경로(등록된 plugin 메뉴 실행 또는 루프 호출)를 코드/리뷰
   범위에서 준비하고, 사용자 재개 요청 시 1회 검증합니다. (현재는 정지 유지)
2. **모션 fixture U07 부재** — AC-081/082/083. registry에 조건부 blocker로 기록됨
   (`artifacts/host-fixtures/blocker-registry-20260922.json`).
3. **consumer 세션** — AC-079는 **해소됨**: 로컬 Blender 4.5.8 + `usd-core` 0.25.11로 기존 export를
   측정하고(`docs/verification/consumer-observation-20260922T123008Z.json`, `quality_claim: none`)
   registry에 resolution을 append했습니다. AC-083은 모션 fixture(U07)에 묶여 남아 있습니다.
4. **collision/world-position getter 부재** — AC-073. export 기반 mesh snapshot은 좌표/범위만 관찰하며
   물리 내부 품질을 대체하지 않습니다.
5. **`GetClothPositions` 빈 리스트** — 네이티브 캐시 관찰 프리미티브 없음. 조건 변경 전 재실행 금지.

## fixture 정책 (질문 금지)

- 격리 fixture는 `artifacts/host-fixtures/`의 자체 자산(예: `stock-mannequin-avatar.avt`, avatar/pattern/
  internal-shape 레시피 fixture)에서 직접 만듭니다.
- 사용자 원본 문서·의상·설정은 mutation 대상이 아니며, 실패 시에도 신규 파일만 정리합니다.

## 다음 단일 작업 후보 (사용자 결정 불필요)

1. ticket 없는 plugin 실행 경로 준비(코드/리뷰 범위) — live 실행은 사용자 재개 요청 후 1회.
2. 모션 fixture U07이 준비되면 registry resolution 후 AC-081/082/083을 1회 재측정.
3. deployment에 anchor된 AC-079 기록(라이브 export 요청 필요)은 정지 해제 후로 남깁니다.

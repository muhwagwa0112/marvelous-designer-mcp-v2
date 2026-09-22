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
3. **consumer 세션** — AC-079/083. 로컬에 Blender 4.5.8과 `usd-core`가 있으므로 **추가 준비물 없이**
   consumer 검증 경로를 만들 수 있습니다(사용자 요청 불필요).
4. **collision/world-position getter 부재** — AC-073. export 기반 mesh snapshot은 좌표/범위만 관찰하며
   물리 내부 품질을 대체하지 않습니다.
5. **`GetClothPositions` 빈 리스트** — 네이티브 캐시 관찰 프리미티브 없음. 조건 변경 전 재실행 금지.

## fixture 정책 (질문 금지)

- 격리 fixture는 `artifacts/host-fixtures/`의 자체 자산(예: `stock-mannequin-avatar.avt`, avatar/pattern/
  internal-shape 레시피 fixture)에서 직접 만듭니다.
- 사용자 원본 문서·의상·설정은 mutation 대상이 아니며, 실패 시에도 신규 파일만 정리합니다.

## 다음 단일 작업 후보 (사용자 결정 불필요)

1. consumer 검증 경로 작성: 로컬 Blender 4.5.8 + `usd-core`로 export 산출물을 읽어 AC-079용 관측을 만들고
   `record_export_consumer_evidence.py` 형식으로 기록.
2. ticket 없는 plugin 실행 경로 준비(코드/리뷰 범위) — live 실행은 사용자 재개 요청 후 1회.
3. mesh snapshot을 격리 fixture export에 적용해 좌표/범위 관측을 남기고, collision 품질은 미주장으로 유지.

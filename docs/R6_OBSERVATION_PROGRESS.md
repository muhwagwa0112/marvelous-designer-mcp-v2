# R6 관측 한계·조건부 blocker·mesh snapshot 진행 기록 (2026-09-22)

`05_IMPLEMENTATION_TASKS.json` R6의 진행 상황입니다. 이번 단계는 "없는 기능을 무한 probe로 바꾸지
않는다"는 규칙을 코드와 기록으로 고정했습니다.

## 완료

1. **조건부 blocker registry** (`src/marvd_mcp/observation/blocker_registry.py`): 부정 능력을
   `(case, build, contract, fixture)` 지문으로 append-only 기록합니다. `should_probe()`는 같은 조건이면
   `BLOCKED_CONDITION_UNCHANGED`로 즉시 거부하고 전제·담당자를 함께 돌려주며, 조건이 바뀌면
   `CONDITION_CHANGED`로 새 실행을 허용합니다. 해소는 기존 기록을 수정하지 않고 `supersedes`를 가진
   새 레코드를 덧붙입니다.
2. **실제 blocker seed** (`scripts/seed_conditional_blockers.py`): 이미 문서화된 미충족 전제를
   registry로 옮겼습니다 — 모션 fixture U07 부재(AC-081/082/083), consumer 세션 부재(AC-079),
   라이선스/로그인 모달 관측 필요(AC-086), world-position/collision getter 부재(AC-073).
3. **LR15 실측** (`scripts/plan_probes.py` → `docs/verification/lr15-probe-plan-20260922.json`):
   6개 케이스 전부 기록된 조건에서 실행 거부(`run=false`, 전제·owner 포함), 빌드 조건을 바꾼 경우에만
   새 실행 허용. 이 경로의 native 호출은 0입니다.
4. **mesh snapshot** (`src/marvd_mcp/observation/mesh_snapshot.py`): 3D getter가 없을 때 리뷰된 fallback은
   *호스트가 실제로 만든 export 파일*을 읽어 정점/면 수·바운딩 박스·digest를 보고하는 것입니다.
   `quality_claim: "none"`을 항상 포함하고, 지원하지 않는 포맷(예: USD)은 값을 지어내지 않고
   `UNSUPPORTED_FORMAT` + 필요한 전제를 반환합니다. 충돌/수렴/핏 품질은 이 경로로 관찰되지 않습니다.
5. **모션 manifest** (`tests/fixtures/motion_manifest.json`): 제공되지 않은 fixture도 `provided: false`와
   `requires`, 담당자와 함께 기록합니다(빠진 전제를 숨기지 않음).
6. **적용성 엔진 연결**: `scripts/report_applicability.py --blockers <registry>`가 registry를
   `evaluate_applicability`에 넘겨, 조건이 그대로인 케이스를 재시험 대상에서 `blocked`로 분리합니다.

## 테스트

- `tests/test_observation_blockers.py`(7): 조건 동일 시 거부, 조건 변경 시 재개, append-only 해소,
  registry→적용성 엔진 연결, OBJ/JSON snapshot, unsupported/oversize/empty 처리.
- 전체 스위트는 이 커밋 기준 690 passed 수준(기존 실패 3건 유지).

## 추가: consumer 실측과 blocker 해소 (2026-09-22, MD 미사용)

- 로컬에 OpenUSD(`usd-core` 0.25.11)와 Blender 4.5.8이 있으므로 **추가 준비물 없이** 기존 export를
  실제 소비툴로 측정했습니다(`scripts/verify_existing_exports.py`):
  `docs/verification/consumer-observation-20260922T123008Z.json`.
  - `unit_calibration.usd` → OpenUSD 0.25.11, `metersPerUnit=1`, mesh 2개 측정(state `passed`).
  - `calibration.obj` / `cloth.obj` / `before.obj` / `cycle_invert.obj` → 설치된 Blender 4.5.8 백그라운드
    import로 4건 측정(state `passed`), OBJ는 export 기반 mesh snapshot도 함께 기록.
  - 모든 항목에 `quality_claim: none`을 유지하며, solver 품질·world-space transform 합성·재질 의미는
    `unverified`로 남깁니다. MD 인스턴스·native 호출은 0입니다.
- **AC-079 blocker 해소**: prerequisite(consumer 도구)가 실제로 충족되었으므로
  `scripts/resolve_blocker.py`로 resolution 레코드를 append했습니다(원 레코드 수정 없음, evidence sha256 포함).
  남은 blocker는 AC-073/081/082/083/086이며 `docs/verification/lr15-probe-plan-20260922.json`이
  5건 전부 `run=false`(조건 변경 전)로 기록합니다.
- 테스트 추가: `tests/test_consumer_observation.py`(3) — OpenUSD 측정(단위 환산 포함), 포맷/입력 거부,
  export 탐색 상한.

## 남은 것(host-required)

1. **모션 fixture 실제 제공**: U07이 준비되면 registry에 `resolution` 레코드를 추가하고 AC-081/082/083을
   다시 측정합니다(기록은 조건 변경 후에만 허용됩니다).
2. **consumer 도구 세션**: AC-079는 위 실측으로 해소했고, AC-083은 모션 fixture(U07)에 계속 묶여 있습니다.
3. **collision/world-position 관찰**: getter 부재는 그대로이며, 필요하면 export 기반 mesh snapshot을
   좌표계 검증과 함께 확장합니다(물리 내부 품질 대체 주장 금지).

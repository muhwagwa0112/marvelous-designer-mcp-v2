# R6 관측 한계·조건 registry·mesh snapshot 진행 기록 (2026-09-22)

`05_IMPLEMENTATION_TASKS.json` R6의 진행 상황입니다. "없는 기능을 무한 probe로 바꾸지 않는다"는 규칙을
**워크오더 어휘 그대로** 기록합니다.

## 오표기 정정 (2026-09-22)

초기 구현에서 observation 조건을 `blocker`라 부르고 케이스 상태를 `blocked`로 확정했으며, 소유자를
사용자로 넘기는 항목을 4건 만들었습니다. 이는 워크오더에 없는 개념이므로 정정했습니다.

| 잘못된 기록 | 정정 |
|---|---|
| `AC-079` consumer blocker, owner=user | **삭제**. Blender 4.5.8과 OpenUSD 0.25.11이 로컬에 있으므로 설치된 consumer로 직접 측정했고, 워크오더 U10(`owner: WP12`, `resolve_with: selected consumer import`, `block_scope: consumer_verified label`)에 맞춰 resolved 기록만 남김 |
| `AC-081/082/083` blanket blocked, owner=user | 워크오더 U07(`owner: WP13`, `resolve_with: short approved motion`, `block_scope: record resume`)로 재기록. 케이스 상태는 `not_run`, 조건은 `record resume` 범위에만, prerequisite는 `short approved motion fixture` |
| `AC-086`을 일반 blocker로 기재 | 설계가 못박은 **유일한 사용자 입력 경계**로 기록: `owner: user`, `requires_user_input: true`, 사유는 라이선스/로그인 모달 관측 필요 |
| `AC-073`을 "사용자 결정 대기"로 기재 | 사실 기록 유지, `owner: runtime`, 상태 `not_run`, 범위는 `collision observation` |
| registry가 케이스를 `blocked`로 확정 | registry는 **조건만** 기록합니다. `execution_state`는 `not_run/blocked/failed/verified` 중 `not_run`만 쓰고, `blocked`는 실행 경로 자체가 불확실할 때만(`blocks_execution=true`) 적용 문서 엔진에서 사용 |

모듈/스크립트도 어휘를 맞춰 이름을 바꿨습니다: `observation/conditions.py`(`ConditionRegistry`),
`scripts/seed_conditions.py`, `scripts/plan_conditions.py`, `scripts/resolve_condition.py`.
잘못된 artifact는 삭제하지 않고 `artifacts/host-fixtures/_superseded-wrong-blocker-registry-20260922.json`로
보존했습니다.

## 완료

1. **조건 registry** (`src/marvd_mcp/observation/conditions.py`): 워크오더 필드(`source_id`, `question`,
   `owner`, `resolve_with`, `block_scope`)와 조건 지문(`build + contract + fixture`)을 append-only로 기록합니다.
   `should_probe()`는 같은 조건이면 `CONDITION_OPEN_UNCHANGED`로 즉시 거부하고(owner·resolve_with·범위·전제 포함),
   조건이 바뀌면 `CONDITION_CHANGED`로 새 실행을 허용합니다. 해소는 `supersedes`를 가진 새 레코드로만 합니다.
2. **소유자 규칙 강제**: `owner=user`는 `requires_user_input=true`와 함께일 때만 허용되고, 그 반대도 강제됩니다
   (설계가 지정한 자격증명/라이선스 경계 외에 사람에게 작업을 넘기는 기록이 만들어지지 않음).
3. **seed** (`scripts/seed_conditions.py`): `artifacts/work-order-20260921/MD_MCP_Work_Order_20260921/data/uncertainties.json`
   에서 U07/U10 필드를 그대로 읽어 채웁니다. AC-073/AC-086은 기록 문서를 evidence로 인용합니다.
   현재 open 조건: `U07`(WP13, record resume, short approved motion fixture), `PROBLEM-AC073`(runtime),
   `RECOVERY-USER-INPUT`(user, 라이선스/로그인 모달). `U10`은 resolved, `AC-079`은 조건 목록에 없습니다.
4. **LR15 실측** (`docs/verification/lr15-condition-plan-20260922T123343Z.json`): open 조건 3건 모두
   기록된 조건에서 `run=false`(owner/범위/전제 포함), 조건 변경 시에만 `run=true`. native 호출 0,
   케이스 verdict 변경 0.
5. **consumer 실측** (`scripts/verify_existing_exports.py` →
   `docs/verification/consumer-observation-20260922T123008Z.json`): 기존 export를 설치된 consumer로 측정.
   `unit_calibration.usd` → OpenUSD 0.25.11, `metersPerUnit=1`, mesh 2개; `calibration.obj`/`cloth.obj`/
   `before.obj`/`cycle_invert.obj` → Blender 4.5.8 백그라운드 import 4건 passed. 전부 `quality_claim: none`,
   MD 인스턴스·native 호출 0.
6. **mesh snapshot** (`src/marvd_mcp/observation/mesh_snapshot.py`): export 파일에서 정점/면 수·바운딩 박스·digest를
   보고하고 `quality_claim: none`을 항상 포함합니다. 미지원 포맷은 `UNSUPPORTED_FORMAT` + 필요한 전제 반환.
7. **적용성 엔진 연결**: open 조건은 케이스를 `not_run`(+`CONDITION_OPEN`, owner/범위 첨부)으로 두고,
   `blocks_execution=true`일 때만 `blocked`로 표시합니다(`qualification.evaluate_applicability`의 `conditions=`).

## 테스트

- `tests/test_observation_conditions.py`: 소유자 규칙, 조건 동일 시 거부/변경 시 재개, append-only 해소,
  케이스 verdict 미설정, 적용성 엔진에서 `not_run`(blocked 아님), seed가 워크오더 필드를 그대로 쓰는지,
  consumer precondition이 해소되었는지, mesh snapshot.
- `tests/test_consumer_observation.py`: OpenUSD 측정(단위 환산), 포맷/입력 거부, export 탐색 상한.

## 능력 분리 확인 (기존 구현, R6 step 3)

시뮬레이션 관측은 이미 서로 다른 능력으로 분리되어 있어 새로 만들지 않고 그대로 기록합니다.

- `src/marvd_mcp/adapters/simulation.py`의 `postcondition_adapter="fixed_steps_completed"`는 *스텝 수*만
  회계하며 수렴을 주장하지 않습니다(`workflows/simulation.py`의 "accounts for steps, not convergence").
- `observe_settling`은 `quality_scope: displacement_per_chunk_and_observed_collisions`와
  `state: observed | collision_unobserved`를 돌려주므로, settling 추정과 충돌 품질 주장이 분리됩니다.
- 따라서 R6의 "fixed_steps 완료 / settling estimate / fit·collision quality claim을 별도 능력으로 표시"는
  코드 수준에서 유지되고 있고, 충돌 품질은 여전히 **관측되지 않음**으로 남습니다(대체 주장 없음).

## 남은 것(정확한 blocker)

1. **U07(AC-081/082/083)**: `short approved motion fixture` 필요. 준비되면 `scripts/resolve_condition.py`로
   resolution을 남기고 그때만 재측정합니다. 담당은 WP13 범위입니다.
2. **AC-073**: `reviewed collision observation primitive` 필요(owner=runtime). export 기반 mesh snapshot은
   좌표/범위만 관측하며 물리 내부 품질을 대체하지 않습니다.
3. **AC-086**: 라이선스/로그인 모달 관측(owner=user, 설계상 자동 정상화 금지).
4. **`GetClothPositions` 빈 리스트**: 네이티브 캐시 관찰 프리미티브 없음 — 조건 변경 전 재실행 금지.

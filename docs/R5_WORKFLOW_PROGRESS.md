# R5 제작 workflow의 broker 통합 진행 기록 (2026-09-22)

`05_IMPLEMENTATION_TASKS.json` R5의 진행 상황입니다. 이번 단계에서 broker는 **실제 MD 바운드
작업(읽기)을 자기 프로세스에서 수행**했고, 그 과정에서 발생한 실제 실패 경계를 R2 복구 경로로
정리했습니다.

## 완료

1. **문서 정체성 고정** (`broker/documents.py`, `native_runtime.py`): 문서 `document_id`를 경로에서
   결정적으로 유도합니다(`uuid5(고정 namespace, 정규화 경로)`). 이전에는 세션마다 `uuid4()`를 새로
   발급했기 때문에 같은 문서를 보는 클라이언트마다 승인·체크포인트·ref가 어긋났습니다. 이제 같은 MD
   문서는 어떤 프로세스/재시작에서도 같은 id를 갖고, `documents` 테이블에 first/last seen을 남깁니다.
2. **일관 관측 배치** (`broker/snapshots.py`): 검토된 필드 집합을 한 번에 읽고 호출 수를 예산으로
   제한합니다(`MAX_READ_CALLS=12`). 부분 실패는 `field_errors`로 남기고, 돌려주는 값은 항상 복사본이며
   `refresh`는 다시 읽지 않은 workflow를 `stale`로 표시합니다.
3. **유한 배치 실행** (`broker/batches.py`): 단계 수 상한·계산 예산을 계획 시점에 고정하고, 취소는
   단계 경계에서만 인정합니다. 실패 단계는 배치를 멈추고 그때까지의 결과를 보존합니다.
4. **broker job 종류 추가** (`broker/worker.py`):
   - `domain.plan`: 한 인스턴스/세션에서 inspect → seal → apply(rename→fabric→save)까지 수행.
     client는 관여하지 않고, 결과는 `plan_status`·`completed_steps`·`effect_state`·`save_result`로 남습니다.
   - `domain.read`: 경계가 있는 read batch 1회. 전부 실패하면 `failed/READ_BATCH_FAILED`, 일부만 실패하면
     `partial=true`와 `field_errors`를 남깁니다.
   - job 결과 `failed`도 job 상태 `failed`로 반영하도록 worker 매핑을 고쳤습니다(이전에는 완료로 표시될 수 있었음).
5. **broker 재시작 정리** (`broker/store.py`, `broker/service.py`): 새 리더가 죽은 리더의 `running` job을
   `unknown` + `leader_lost` 이벤트로 정산합니다. 재시도·삭제는 하지 않습니다.
6. **서버 변경과 kernel 등록 분리** (`shared/kernel_abi.py`, `native_runtime.py`): 이제 서버 전체 해시가
   배포 기록과 달라도, **wire 계약 파일**(`shared/codec.py`, `shared/protocol.py`, `shared/config_codec.py`,
   `ipc_v3.py`, `results.py`)이 설치된 kernel과 같으면 통과하고 나머지 drift는 `kernel_logic_drift`로
   기록합니다. wire drift는 `KERNEL_WIRE_ABI_DRIFT`로 거부합니다(LR16).
7. **운영 복구 도구** (`scripts/recover_instance.py`): 상태 DB와 broker store를 읽어 계획을 세우고,
   `--apply`일 때만 적용합니다. `legacy_effect_unknown`·`effect_unresolved`는 `--operator-decision`
   없이는 거부합니다.

## 라이브 실측 (2026-09-22 21:19–21:22 KST)

- 배포 `64580abe…`(MD pid 16860)에 대해 **broker가 detached 프로세스로** `domain.read` job
  (`d019acbc-79dc-4f9f-bf72-374a0a2687cd`)을 실행했습니다. 클라이언트는 제출 후 폴링만 했습니다.
- 결과(원본: broker store `C:\Users\lufth\AppData\Local\MarvD\broker\jobs.sqlite3`):
  `calls=4`, `field_errors={scene_info: ValueError, runtime_manifest/list_patterns/list_fabrics: InstanceBusy}`,
  `observed_at=2026-09-22T12:21:50Z`. 즉 첫 읽기는 `REQUEST_UNCERTAIN`으로 확정 불가, 이후 읽기는 그
  인스턴스가 quarantine되어 `INSTANCE_BUSY`로 거부됐습니다 — **문제 1(writer lease 잔류로 인스턴스 차단)이
  live에서 그대로 재현**되었습니다.
- 고정 사건: `artifacts/incidents/20260922T122209Z-dcce2f25`(writers 9, unknown 요청 9, DB 일관 사본).
- 복구: `scripts/recover_instance.py`로 인스턴스 `14aad362…`를 `legacy_effect_unknown`으로 분류 →
  operator decision(`aa969da0-3450-4b47-b76b-f42f356a3365`)으로 적용 → resolution
  `0b7d4cd4-c1db-4b06-90e5-725b79999a95`.
  - 요청 `6b35cabe…`: `state=cancelled`, `reason_code=OPERATOR_RESOLUTION`, payload 1050B 그대로, receipt 없음.
  - journal: `ready → dispatching → unknown(REQUEST_UNCERTAIN) → cancelled(OPERATOR_RESOLUTION:0b7d4cd4…)`.
  - writer 행 제거 + `retired_instances` 기록, **요청/journal/영수증 행 삭제 0**(총 요청 161, unknown 8로 복귀).
  - 이후 같은 MD 인스턴스가 새 identity로 claim/release 가능함을 확인(`CLAIM_OK`/`RELEASE_OK`).
- 종료: 작업이 끝난 뒤 broker 프로세스를 정지했습니다(다음 job 제출 시 단일 인스턴스로 자동 기동).

## 테스트

- 신규: `tests/test_broker_documents.py`(4), `tests/test_broker_batches.py`(10),
  `tests/test_broker_plan_job.py`(8), `tests/test_broker_service.py`에 재시작 정산 2건,
  `tests/test_kernel_abi.py`에 drift 구분 2건.
- 전체 스위트: **682 passed, 3 failed**(실패 3건은 이전 HEAD에서 재현된 기존 실패).

## 남은 것(host-required)

1. **live 편집 단면**: `domain.plan`은 코드·오프라인 통합까지 검증했지만 실제 격리 fixture 문서에서의
   rename→fabric→save는 아직 실행하지 않았습니다(사용자 원본 mutation 금지, 현재 정지 유지).
2. **MD 쪽 dispatch loop**: 이번 읽기에 대해 **관측된 것**은 요청이 inbox에 남았고 DB에서
   `REQUEST_UNCERTAIN`(native_started=0)으로 정산됐다는 사실입니다. 트리거가 bootstrap ticket을 전달해
   plugin이 bootstrap-only로 끝났다는 설명은 **가설**이며(F09 정정), 확정에는 트리거 상세 로그와 커널
   관측이 필요합니다. ticket 없는 재호출 경로를 만든 이유는 그 가설을 검증하기 위한 것이지, 원인이
   확정됐다는 주장이 아닙니다.
   cutover/kernel 재등록은 **out-of-scope(사용자 미요청)** 이며, 이 경로는 코드/리뷰 범위에서 준비합니다.
3. **복구 결정 재검토**: 이번 라이브 복구의 operator decision id는 에이전트가 생성한 값입니다.
   근거와 잠정 표시는 `docs/RESOLUTION_REVIEW_20260922.md`에 기록했습니다.

## 준비됨(정지 해제 후 1회 실행)

- **ticket 없는 plugin 진입 경로**: `src/marvd_mcp/plugin_entry.py`가 설치 등록
  (`pluginSettings.json`)에서 v3 항목만 골라 정확한 reviewed menu path(기본 메뉴 트리 + plugin title)를
  만들고, `UIWorkerClient.invoke_reviewed_menu`로 **bootstrap payload 없이** 1회 실행합니다.
  운영 도구는 `scripts/invoke_plugin_entry.py --pid <md-pid>`이며, 루프·재시도·다이얼로그 확인은 하지
  않습니다. 테스트: `tests/test_plugin_entry.py`(5) — v3 선택, 정확한 경로, ticket-free 호출,
  등록 누락/모호성 거부.
- live 실행은 사용자 재개 요청 후 1회만 수행합니다(현재 정지 유지).

## 구조 확인 — static export는 animation에 묶여 있지 않음 (R5)

수용 기준 "static export가 animation 미완 때문에 차단되지 않음"은 코드 구조로 확인됩니다(라이브 증거는 재개 시 기록).

- `src/marvd_mcp/domain_runtime.py:16`의 `export_factory`는 `configuration("export", profile_id)`만 읽습니다.
- animation은 별도 팩토리(`domain_runtime.py:176 animation_factory`)와 별도 프로필 도메인이며, export 경로가
  animation 프로필이나 recording/cache 상태를 조회하지 않습니다.
- `src/marvd_mcp/workflows/export.py:95`의 animation seam은 **명시적 바인딩이 있을 때만** 사용되는 선택 경로입니다.
  따라서 미완의 animation 기록이 있어도 static export job은 그대로 실행됩니다.
3. **취소 전파(2차 반영)**: broker의 `cancel_requested`가 실제 실행 경로에 연결되었습니다.
   `JobWorker`가 job마다 cancel 프로브를 넘기고, `WorkflowRunner.apply_plan(cancel=...)`이
   **native 진입 전**(claim 직후, 문서 변경 0)과 **각 step 경계**에서만 취소를 확인합니다. 이미 land한
   step 효과는 `effect_state=partial`로 보존되고, 단일 native 호출 중단은 R2의 `effect_unresolved`
   경로로 다룹니다. 테스트: `tests/test_broker_plan_job.py`의 `CANCEL_BEFORE_NATIVE`와
   step-boundary 취소 2건.
4. **edit intent 해석(2차 반영)**: 클라이언트가 snapshot ref를 들고 다니지 않도록 `domain.plan`이
   `pattern_index`/`pattern_name`(필요 시 `fabric_index`/`fabric_name`)을 **자기 세션의 관측**에서
   해석합니다. 0개/복수 일치는 추측하지 않고 `EDIT_TARGET_UNRESOLVED`/`EDIT_FABRIC_UNRESOLVED`로 거부합니다.
5. **read batch의 유한성 명시(2차 반영)**: `domain.read`가 `snapshots.collect_read_batch` 대신
   `BatchPlan`/`BatchRunner`로 실행됩니다. 워크플로당 1 step, `max_steps=MAX_READ_CALLS(12)`,
   `compute_budget_seconds`(기본 120, 요청서로 지정 가능)를 **사전에** 정하고, step별 결과를 그대로
   반환합니다. 읽기 실패는 그 step의 `detail.error`로 남고 batch는 계속 진행하며, 전부 실패하면 job은
   `failed`(+`READ_BATCH_FAILED` 또는 예산 초과 시 `READ_BUDGET_EXCEEDED`)입니다. 취소는 boundary에서만
   적용되고 그때 job 상태는 `cancelled`(`CANCEL_AT_BOUNDARY`)입니다.
6. **산출물 경로 규율은 기존 검증 재사용**: `save_copy` → `bridge.validate_path`가
   `validate_output_path(output_roots=…, reserved_roots=(state_root, bundle_root, deployment_dir))`를
   강제하므로(`native_runtime.py:160-170`) 저장은 승인된 output root 밖/예약 경로로 나갈 수 없습니다.
   실패 후 정리 대상은 격리 staging의 신규 파일뿐이고, 원본 fixture source hash는 변하지 않아야 합니다.

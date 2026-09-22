# R5 live 편집 단면 재개 runbook (2026-09-22 준비)

현재 **정지 유지** 상태입니다. 이 문서는 사용자 재개 요청이 있을 때 그대로 실행할 순서만 적습니다.
cutover/kernel 재등록은 out-of-scope이므로 이 runbook에 포함하지 않습니다.

## 준비물(이미 완료)

- 격리 fixture: `artifacts/fixture-isolated-2026-09-22/` (`fixture.zprj`, `avatar.avt`, `manifest.json`).
  `scripts/stage_isolated_fixture.py`가 자체 보유 fixture의 **복사본**만 만들고 source hash를 함께 기록하며,
  사용자 원본 문서·의상·설정은 건드리지 않습니다.
- 요청서: `artifacts/fixture-isolated-2026-09-22/plan-request.json`(index 기반 intent, `pid`는 실행 시 채움).
- ticket 없는 plugin 진입: `scripts/invoke_plugin_entry.py`(1회 호출, 루프·재시도·다이얼로그 확인 없음).
- 실행 경로: broker job `domain.plan` → 같은 session에서 inspect → seal → rename→(fabric)→save,
  결과는 `plan_status`/`completed_steps`/`effect_state`/`save_result`로 남음.

## 실행 순서(재개 요청 시)

1. **읽기 전용 사전 확인**
   - MD pid 확인, broker 정지 확인(`marvd-mcp broker-status` → `not_running`).
   - 현재 MD 세션에 **사용자 문서가 열려 있지 않은지** 확인합니다: `scene_info` 읽기에서 `project_path`가
     비어 있거나, 열려 있다면 그 문서가 우리 격리 복사본인지 확인합니다. 사용자 원본이 열려 있으면
     **진행하지 않습니다**(원본 mutation 금지). 새 빈 MD 세션이 조건입니다.
2. **격리 문서 준비**: 기존 reviewed restore 경로(`create_v3_runtime(..., allow_local_restore=True)` +
   `compile_open_project(<isolated fixture>)`)로 격리 복사본을 MD 세션에 엽니다. 열린 경로가
   `artifacts/fixture-isolated-2026-09-22/fixture.zprj`인지 `scene_info`로 확인합니다.
3. **queue 소비 경로 1회 호출**: `scripts/invoke_plugin_entry.py --pid <md-pid> --out
   artifacts/fixture-isolated-2026-09-22/entry-invocation.json`. bootstrap ticket을 쓰지 않으므로 plugin이
   bootstrap-only로 끝나지 않습니다(이전 `REQUEST_UNCERTAIN` 원인).
   - 자동화로 처리하려면 watcher를 `--drain-pending`으로 시작합니다(대기 요청이 있을 때만 인스턴스당 60초
     창에 1회 호출). 명시적 1회 호출이 기본이고, 자동 경로는 opt-in입니다.
4. **편집 job 1건 제출**: `plan-request.json`의 `pid`를 채워 broker에 제출합니다. 결과에서
   `plan_status == completed`, `completed_steps`에 rename(+fabric) 포함, `save_result.valid == true`를 확인합니다.
5. **증거 기록**: plan record 경로, fixture/산출물 sha256, 원본 source hash 동일 여부를
   `docs/verification/`에 남깁니다(기존 `record_work_order_evidence.py` 형식 사용 가능).

## 실패 시 처리

- `REQUEST_UNCERTAIN` 또는 `InstanceBusy`: 새 job을 만들지 말고 `scripts/recover_instance.py`로 계획을
  확인합니다(`legacy_effect_unknown`/`effect_unresolved`는 operator decision 필요, 행 삭제 금지).
- `EDIT_TARGET_UNRESOLVED`/`EDIT_FABRIC_UNRESOLVED`: intent를 추측하지 않고 snapshot에서 대상을 다시 확인합니다.
- 실패 후에도 원본 fixture source hash는 변하지 않아야 하며, 정리 대상은 격리 staging 디렉터리의 신규 파일뿐입니다.

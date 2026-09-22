# 작업지시 진행 중 문제사항 정리 (2026-09-22)

이 문서는 MD-MCP-WO-20260921-r1 구현을 진행하면서 실제로 부딪힌 문제와 그 원인·해결책을 사실 기준으로 기록합니다.
측정 값은 모두 이 저장소의 산출물/저널/프로세스 상태에서 확인한 것입니다.

## A. 현재 상태 요약

- 작업지시 WP00~WP15의 **구현은 사실상 완료**되었고, 남은 것은 라이브 증거 14건과 조건부 기능(설치 프로필·host 관찰자 부재)입니다.
- 새 배포 `sewing-live-resume-2` (deployment `64580abe-6013-486a-88c6-adf27a2e8739`, server bundle `5d33c6c0…`,
  plugin bundle `cbc02478…`)에 증거 재구축을 완료했습니다: evidence **73건**(offline 64 · windows_host 6 · package 3).
  게이트는 이전 배포와 동일 수준입니다(core_readonly 24/24 `ready=true`, first_edit 62/66 등).
- 이전 배포들 `66aeaa01-85b1-4596-bbde-9064dc284a31`, `c369000d-c369-4f5d-a789-a9e7b57ce834`의 증거·게이트는 그대로 보존했습니다.
- 자동 부트스트랩 자동화는 완료·검증했습니다: `scripts/md_v3_autostart.py` + 시작프로그램 `MarvD-v3-autostart.cmd`.
  MD 재시작 시 무인으로 서명 receipt가 생성된 것을 PID 10564 · 23188 · 6736 · 42388 · 44192에서 확인했습니다
  (44840·16860은 마지막 확인 시점에 `INTENT_STILL_LIVE` 반복으로 receipt 미생성이었습니다).

## B. 문제 1 — writer lease 잔류 (반복 루프의 주 원인, 운영/실행 방식 문제)

- **증상**: 프로브가 즉시 실패합니다.
  `marvd_mcp.state.db.InstanceBusy: INSTANCE_BUSY: existing writer requires explicit release/reconciliation`
  위치: `src/marvd_mcp/native_runtime.py:202` `writer` → `state/coordinator.py:30` `claim_instance`.
- **원인**: 프로브를 `Start-Process`로 기동했는데 그 자식이 도구 호출의 job object에 묶여, 호출이 중단되면 프로세스가 함께 종료되며 writer lease가 남습니다.
  이 lease는 설계상 owner 토큰 없이 해제할 수 없습니다(토큰은 `inventory()`에 노출되지 않고 tokenless force-clear API도 없음).
- **결과**: 해당 MD 인스턴스는 이후 모든 mutation이 영구 차단되고, 복구 수단은 MD 재시작뿐입니다.
  즉 "재시작 → 자동 부트스트랩 → 프로브 실행 → 중단 → lease 잔류" 루프가 반복됐습니다.
- **해결책**: (a) 프로브를 job object 밖에서 기동(WMI `Win32_Process.Create` 또는 예약 작업),
  또는 (b) 완료까지 단일 호출에서 대기하고 중간 종료를 피하며, (c) 실패/예외 경로에서 lease 반환을 보장합니다.

## C. 문제 2 — MCP 인-프로세스 세션 경로 정지

- **증상**: `scripts/live_outline_recipe_v3.py`가 `phase=checkpoint`까지 진행한 뒤 멈춥니다.
  배포 journal에 레시피 요청이 0건이고 `journey.json`도 부분 기록 상태로 남습니다.
- **특징**: 인터프리터를 venv → 시스템 Python + `PYTHONPATH=src;.venv\Lib\site-packages`로 바꿔도 동일합니다.
  `create_connected_server_and_client_session`의 read timeout이 10분이라 hang이 늦게 드러납니다.
- **해결책**: read timeout 단축 + 단계별 로그, 또는 직접 세션 프로브(`scripts/live_sewing_probe_v3.py`)로 우회합니다.

## D. 문제 3 — 재봉 프로필/등록 (해결 완료, 기록용)

- `src/marvd_mcp/sewing_bindings.py`는 `profile_id`가 `sewing`으로 시작할 때만 `AddSeamlinePairGroup` 3개 오버로드 바인딩을 설치합니다.
  그래서 프로필 `live-resume-1`에서는 `SEAM_RETURN_BOOL_VS_NAME_UNRESOLVED`로 레시피가 fail-closed 했습니다.
- 재등록은 `CONFIG_CHANGED_SINCE_INSTALL`로 차단됐고(설계상 정상 동작: 사용자 설정 변경 시 rollback 중단),
  서명된 폐기 증거 `artifacts/host-fixtures/retirement-live-resume-1.json`을 `--prior-registration-evidence`로 넘겨
  `sewing-live-resume-2` 등록에 성공했습니다.

## E. 문제 4 — 관측 창/턴 길이

- 부트스트랩 대기 60~90초, 레시피 실행 1~3분이 단일 도구 호출 관측 창(약 30초)보다 길어,
  여러 턴에 걸쳐 상태 확인만 반복되는 것처럼 보였습니다.
- 대응: 백그라운드 + 로그 리다이렉트로 실행하고 결과는 파일로만 확인, 프로세스는 되도록 종료하지 않습니다.

## F. 남은 미검증·차단 (변동 없음)

- 미검증 14건: AC-051 / 057 / 061 / 063 / 064 / 068 / 073 / 078 / 079 / 081 / 082 / 083 / 086 / 088.
- 차단 원인:
  - 모션 fixture(U07) 없음 → WP13 기록·캐시 케이스(AC-081/082/083)
  - world-position/collision getter 없음 → WP11 실제 피팅(AC-073 계열)
  - `GetClothPositions` 빈 리스트 반환 → 네이티브 캐시 관찰 프리미티브 없음
  - consumer 2건(AC-079/083)은 실제 소비툴 세션이 필요
  - windows_host AC-086은 라이선스/로그인 모달 관측이 필요
- WP14 canvas gesture·reviewed dialog는 코드 구현 완료이며, 설치 프로필·host 관찰자가 없어 host 검증만 남았습니다.

## G. 다음 작업자 지침

1. 라이브 프로브는 job object 밖(WMI `Win32_Process.Create` 또는 예약 작업)에서 기동하고, 결과는 파일로만 확인합니다.
2. AC-068은 `scripts/live_sewing_probe_v3.py`(직접 세션)로 측정한 뒤
   `record_work_order_evidence.py --journey … --seam-observation …`로 기록합니다.
3. MD 시작 알림/환영 팝업 옵션 파일(`…\MarvelousDesigner\Configuration`, `%APPDATA%\MarvelousDesigner*`)을 조사해 가능하면 비활성화합니다.

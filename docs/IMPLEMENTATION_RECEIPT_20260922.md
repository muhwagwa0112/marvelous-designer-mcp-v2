# 구현 영수증 — 2026-09-22

## 식별

- 작업 WP: MD-MCP-WO-20260921-r1, WP00–WP15 (부분 완료, 아래 미달 항목 참조)
- Repo: `D:\MarvD-work-order-20260921` (기준 `5cf02d43223b329ac96f801c33a4a1551efcbb93`)
- Base SHA / 결과 SHA: `5cf02d43223b329ac96f801c33a4a1551efcbb93` / 커밋 없음
  (작업 트리에 155개 변경·추가 파일이 있으며 커밋은 생성하지 않았습니다)
- Branch: `codex/md-mcp-work-order-20260921`
- 담당자: Codex (사용자 지시 기반)

## 실제 변경

- 공통 경로: `src/marvd_mcp/bootstrap.py`, `bundle.py`, `ipc_v3.py`, `native_runtime.py`,
  `state/`, `policy/`, `scene/`, `evidence.py`, `domain_runtime.py`, `server.py`,
  `plugin/marvd_mcp_v3.py` — v3 부트스트랩·번들·IPC·인스턴스 writer/journal·승인/복구·
  scene refs·sealed sequential apply를 실제 Engine/server/plugin 경로에 연결.
- 기하/레시피: `geometry/`(model, outline, binding, observation),
  `geometry/outline_observer.py`(`straight_paths_v1`), `adapters/pattern.py`,
  `adapters/internal_geometry.py`, `adapters/md2026_geometry.py`,
  `workflows/recipes.py` — 윤곽선·내부 직선 경로 관찰, 네이티브 길이 재확인,
  RecipeRunner 연결.
- 내보내기: `workflows/export.py`, `workflows/project_export.py`,
  `presets/export_profiles.py`(`unavailable_fields`), `adapters/export.py`,
  `artifacts/`(zprj, mtl_normalization, mtl_postprocess, blender_fbx,
  mesh_import_consumer, mesh_import_measure, usd_cache, formats),
  `scripts/register_candidate.py` — 검토된 옵션/좌표 매핑, 미지원 필드 근거 기록,
  presence/structure/dependency/consumer 4단계 분리, FBX 구조 검사기, OBJ·FBX 소비 측정.
- 배치/시뮬레이션: `arrangement_profile.py`, `simulation_inspection.py`,
  `simulation_probe.py`, `domain_runtime.make_simulation`(continuity evidence) —
  배치점 가드·실제 배치, 제한 스텝 완료 계약, 연속성 증거 연결.
- 고급 UI: `ui_worker.py`(reviewed menu), `advanced_runtime.py`,
  `adapters/advanced.py` — 준비·저널·의미 관찰 계약 유지.
- 애니메이션/WP13: `src/marvd_mcp/animation_bindings.py`(프레임 getter·setter·기록 진입점 바인딩),
  `plugin/marvd_mcp_v3.py`의 바인딩 선언 `value_normalizer`(`animation_frame_getter_value` — 문서화된
  `-FLT_MAX`/`-inf` 센티넬을 태그해 읽기 실패로 세션을 격리하지 않게 함),
  `scripts/live_animation_probe_v3.py`, 그리고 결함으로 드러난 두 경우를 위한 복구 어댑터
  `state.compensation.retire_settled_read_request` / `record_inverse_action_compensation`와
  `marvd_mcp.operator_read_only_recovery`, `operator_restore_after_uncertain_mutation.py --inverse-mode-toggle`.
- 곡선 codec/WP10(이번 턴): `src/marvd_mcp/geometry/curve_codec.py`(실측 레이아웃: type-3은 `Bezier Curve` 2점 쌍, 첫 제어점은 이전 정점 반복, type-2는 `Polyline` 통과점), `geometry/seam_json.py`가 곡선 라인을 파싱·분류하도록 연결, `tests/test_v3_curve_codec.py` + `tests/test_v3_seam_json.py` 7 passed(기록된 라이브 export 및 MD 자체 봉제 export 파싱 포함). 증거 `artifacts/host-fixtures/curve-layout-20260922.json`.
- 고급 UI/WP14(이번 턴): 첫 리뷰된 UI 프로필 `ui.animation_editor_open`을 라이브로 통과시켰습니다(2회 연속 `api_outcome=success`, `postcondition_state=passed`, `effect_state=applied`, 패널 70개 컨트롤 관측 후 닫기). 신규 `src/marvd_mcp/advanced_observers.py`(호스트 의미 관찰자 + 녹화 토글 상태 readback), `scripts/register_candidate.py:_advanced_profiles`, `scripts/live_advanced_profile_v3.py`. 첫 시도의 결함(바인딩에 `kind/module/function` 누락 → executor 예외 → unknown·writer 격리)을 수정하고, `state.compensation.READ_ONLY_WORKFLOW_RETIREMENT_CAPABILITIES` + `operator_read_only_recovery` 확장으로 해당 요청을 종결했습니다. 증거 `artifacts/host-fixtures/advanced-ui-profile-20260922.json`.
- UI 컨트롤 클릭(이번 턴): 격리 워커에 리뷰된 `control_click` 액션을 추가하고 (정확한 automation_id + control_type, 모달 거부·데스크톱 입력 락 동일 적용, 깊이 14/2048 노드 탐색), 설치 프로필 `animation_record_on`/`animation_record_off`가 애니메이션 에디터 녹화 토글을 클릭합니다. 라이브: `animation_editor_open` → `animation_record_on`(0→1) → `animation_record_off`(1→0) 세 건 모두 `success/passed/applied`, 패널 닫힘·문서 불변. 사고 3건(바인딩 키 누락, 워커 allowlist 누락, 깊이 한계)은 모두 read-only workflow retirement로 종결했습니다. 증거 `artifacts/host-fixtures/advanced-ui-record-toggle-20260922.json`.
- 기록 라이프사이클 실측(이번 턴): `scripts/live_recording_lifecycle_v3.py`로 무장 → `Simulate(3)` → 해제를 라이브 수행했고 모든 단계가 `success/passed/applied`였지만 **애니메이션 레이어는 생성되지 않았습니다**(layer range는 `-FLT_MAX` 센티넬, `GetTotalEndAnimationFrame`은 `-inf`). 문서·타임라인은 복구·검증했습니다. 또한 애니메이션 에디터 ControlPanel의 IconButton들은 automation id/타입이 동일해 재생·정지 컨트롤을 현재 셀렉터로 지정할 수 없음을 확인했습니다. 증거 `artifacts/host-fixtures/recording-lifecycle-20260922.json`.
- 연속 곡선 정점(이번 턴): `scripts/live_curve_multipoint_probe_v3.py`로 인접 typed 정점(type-3 2개·type-2 2개·type-3 3개)을 실측했습니다 — type-3은 정점당 Bezier 점 1개(홀수면 이웃 복제), 인접 2개는 한 큐빅의 두 제어점, 3개는 4점(2 큐빅), type-2는 통과점 1개씩입니다. 이에 맞춰 `geometry/curve_codec.py`가 Bezier 런 전체를 다루고(1큐빅은 `cubic`, 그 이상은 `bezier_run`+ `cubic_count`로 앵커를 지어내지 않음) 홀수 런은 fail-closed합니다. 증거 `artifacts/host-fixtures/curve-multipoint-20260922.json`, 테스트 9 passed.
- WP15 오프라인 증거(이번 턴): `scripts/record_offline_case_evidence.py`가 오프라인 레이어 케이스 23건(AC-014~026, AC-040/041, AC-070/071/072/074, AC-075/076/077, AC-080)의 전용 테스트를 각각 실행하고 pytest 원문 로그·테스트 파일 해시와 함께 서명 기록했습니다(offline_unit=scripted, offline_integration=host_observation). 게이트: core_readonly 9/24, first_edit 15/66, static_export 3/11, pattern_sewing 0/8, simulation 4/8, animation 8/14, advanced_external 0/12 — md_fixture/consumer/windows_host 케이스가 남아 전부 `ready=false`입니다. 첫 23건은 명령 문자열 결함으로 무효화(1f2b552c-…) 후 정정 기록으로 대체했습니다. 요약 `artifacts/host-fixtures/wp15-offline-cases-20260922.json`.
- WP15 2차 오프라인 증거(이번 턴): 정책·writer·워크플로·기하 케이스 26건(AC-011, 028, 029, 035~039, 042, 043, 045, 047~050, 052~054, 056, 059, 060, 062, 065~067, 069)을 기존 전용 테스트에 매핑해 서명 기록했습니다. 게이트: core_readonly 10/24, first_edit 37/66, static_export 7/11, pattern_sewing 6/8, simulation 6/8, animation 8/14, advanced_external 5/12 — 전부 `ready=false`(남은 케이스는 md_fixture/consumer/windows_host). 두 가지를 발견·수정했습니다: 증거 키에 `source_scope`가 포함되므로 배치마다 동일 scope를 써야 하며(위반분은 재기록 후 중복 무효화), `test_common_prepared_claim_has_one_winner`는 SQLite 락 경합을 패배로 계산해 간헐 실패했으므로 경합을 유한 재시도하고 동일한 1-winner 단언을 유지하도록 고쳤습니다(단독 5/5 통과). 또한 `test_offline_hardening.py`의 harness 결함 3건(모듈 본문만 탐색, `context`/`STATE_ROOT` 스텁 누락)을 고쳐 해당 파일 55/55, 영향 8개 파일 175/175를 통과했습니다. 게이트 요약 `artifacts/host-fixtures/wp15-offline-cases-20260922-c.json`.
- WP15 3차 오프라인 증거(이번 턴): 한 케이스에 여러 테스트가 필요하면 그룹으로 묶어 모든 단언이 통과해야 기록하도록 recorder를 확장하고, AC-006/009/010/030(3테스트)/031(2테스트)/032(3테스트)/087(2테스트)를 기록했습니다. 게이트: core_readonly 14/24, first_edit 44/66, static_export 8/11, pattern_sewing 6/8, simulation 6/8, animation 8/14, advanced_external 6/12 — 전부 `ready=false`(남은 케이스는 md_fixture/consumer/windows_host). 증거 `artifacts/host-fixtures/wp15-offline-cases-20260922-d.json`, 스토어 유효 기록 56건(단일 key).
- WP15 windows_host 증거(이번 턴): `scripts/record_windows_host_evidence.py`가 실제 호스트 검사 5건을 기록했습니다 — 설치 번들 자급 검증(AC-008), sidecar anchor의 환경변수 우선(무 opt-in 거부·상충 거부·일치 수용, AC-012), 공유 codec 해시 일치(AC-013), junction reparse 탈출 거부(PATH_REPARSE_ESCAPE, AC-033), UI 워커 0.05초 타임아웃 시 delivery_uncertain(AC-044). 증거 키의 `source_scope`가 달라 두 키로 나뉘어 있던 것을 하나의 통합 scope로 재측정하고 이전 기록을 무효화했습니다. 통합 게이트: core_readonly 19/24, first_edit 52/66, static_export 9/11, pattern_sewing 6/8, simulation 6/8, animation 8/14, advanced_external 7/12 — 전부 `ready=false`, 미검증 27건은 라이브 MD 여정 또는 실제 UI 세션 관측이 필요합니다. 요약 `artifacts/host-fixtures/wp15-gate-20260922-unified.json`.
- 완료 감사(이번 턴): `docs/COMPLETION_AUDIT_20260922.md`를 현재 산출물에서 다시 도출해 작성했습니다. WP00–WP15 각각에 대해 설계 요구·구현 symbol·검증 증거·남은 차단을 표로 정리하고, 증거 스토어 3개 key(유효 기록 68건), 통합 게이트(core_readonly 17/24, first_edit 49/66, static_export 9/11, pattern_sewing 6/8, simulation 6/8, animation 8/14, advanced_external 6/12, 전부 `ready=false`), 설계 symbol과 현재 구현의 이름 대응 7건, 주장하지 않는 항목, 정확한 차단 목록 5건을 담았습니다. 이번 감사에서 오프라인 수용 케이스 15개 파일 `261 passed`를 확인했습니다.
- 계약 수준 케이스(이번 턴): `tests/test_work_order_contract_cases.py`로 AC-004(다른 home에서 import 부작용 0), AC-007(live bridge 없으면 명시 unavailable·scripted fallback 없음), AC-046(pid=None → 단일 실행 인스턴스 해석)을 구현·기록해 게이트가 core_readonly 19/24, first_edit 52/66, advanced_external 7/12로 올랐습니다(전부 `ready=false`, 남은 24건은 라이브/UI 세션 한정). 완료 감사도 갱신했습니다: 3 key·71 기록, 16파일 `264 passed`.
- 프로필 승격(이번 턴): package 기록기 `scripts/record_package_case_evidence.py`(AC-001–003), 계약 테스트의 스레드 단언(AC-005), 토폴로지 테스트(AC-055), windows_host 범위 제한 셀렉터 검사(AC-085)를 추가해 **core_readonly가 24/24 `ready=true`로 승격**됐습니다(이 작업지시 첫 승격). 나머지: first_edit 58/66, static_export 9/11, pattern_sewing 6/8, simulation 6/8, animation 8/14, advanced_external 8/12 — 전부 `ready=false`, 잔여 18건은 라이브/UI 세션 한정. AC-085 기록에는 "범위 제한 재탐색·클릭 없음만 관측, DPI 원인 미재현"이 명시돼 있습니다.
- 오프라인 2건·도구 보강(이번 턴): AC-034(문서 교체 → 공통 가드)와 AC-058(체크포인트 실패 → 변경 0, 네이티브 호출 0)을 기존 테스트 매핑으로 기록해 first_edit가 60/66이 됐습니다(core_readonly는 24/24 `ready=true` 유지). 또한 세 기록기가 서로 다른 scope 기본값을 써서 같은 배포가 두 key로 갈라지던 문제를 `marvd_mcp.evidence.DEFAULT_SOURCE_SCOPE` 단일 기본값으로 통합했습니다. 감사 갱신: 3 key/79 기록, 16파일 `264 passed`, 미검증 16건.
- 그 밖: `docs/`, `scripts/`의 실측 스크립트와 `execution-notes.md` 기록.
- 운영자 복구·등록 회수(이번 턴): `state/compensation.py:retire_unstarted_request`(비전달
  증거로 미시작 요청 종결 + writer lease 회수, append-only 서명 결정),
  `operator_unstarted_recovery.py`(관리자 CLI),
  `shared/bootstrap.py:retire_expired_bootstrap_intent`(만료 의도 보관),
  `install_v3.py:retire_shadow_registration`/`verify_shadow_registration_retirement`
  (앱이 소유한 `config.toml`을 훼손하지 않는 등록 회수 + 현재 바이트 재검증),
  `register_candidate.py --prior-registration-evidence`.

## 실행 확인

- 환경: 외부 Python 후보 `D:/MarvD-v3-*-*` (3.11), 개발 `.venv` 3.12.10,
  MD 내장 Python 3.11.8, MD build `2026.1.149.58486`, Blender 4.5.8, `usd-core` 25.11,
  `uv.lock` SHA-256 `b96a432ef9b06a2987920afe0fc1c11336059c316df20da38bdd2b8882c108e3`.
  - 현재 설치 후보: `artifacts/straight-paths3-build-5652272e50` (wheel
    `4704b94dff75e9d2e3b13fb8373c1944335a4256e8edb788448eb3fc16a698eb`, venv
    `D:/MarvD-v3-straight-paths3-5652272e50`, `--extra usd`), 배포
    `3bea80fe-0daa-4ac4-90b0-10fb7c6745ea` (profile `straight-paths3`). 이전 후보
    `straight-paths-47fef9fd0d`/배포 `87f94107-…`는 회수·보존됐습니다.
  - 봉제 프로브 후보: `artifacts/sewing-probe-build-2faf0c450d` (wheel
    `eaa6b23fe24822d75addbac03b0b55cf9f0772e603b107f165182e8b6a9213c6`, venv
    `D:/MarvD-v3-sewing-probe-2faf0c450d`), 배포
    `843fa01a-7070-4919-81a2-1880309f3e35` (profile `sewing-probe-2`). 이전 프로브 후보
    `sewing-probe-build-a524f7179c`/배포 `f529db0f-…`도 증거와 함께 보존됐습니다.
  - 봉제 레시피 후보: `artifacts/sewing-recipe-build-49ece183b6` (wheel
    `59b494a7cfdd21ddabcad35c9790c6f3344593fbd83bdf74a803b294ae9b54a2`, venv
    `D:/MarvD-v3-sewing-recipe-49ece183b6`), 배포
    `82aa95b9-faef-4097-a663-64508d5d792a` (profile `sewing-recipe-4`)에서 2패턴 봉제
    레시피가 라이브 `completed`로 통과했습니다. 이전 레시피 후보
    `sewing-recipe-build-{0aede3c865,eed946cbe9,9fb9eb4564}`도 증거와 함께 보존됐습니다.
  - USD consumer 후보: `artifacts/usd-consumer-build-0221cb192e` (wheel
    `b49a3f89d843bc1389b4234e29b4d5f56a7a0ba171ed580302db7e6a15e88fc5`, venv
    `D:/MarvD-v3-usd-consumer-0221cb192e`, `--extra usd`), 배포
    `ff7f3fca-9289-4794-874b-ce099162f052` (profile `usd-consumer-1`)에서 USD 소비자 레벨이
    라이브 통과했습니다.
- 실제 실행한 대표 명령:
  - `scripts/live_first_edit_v3.py` (조회→rename/fabric/save/reopen/restore)
  - `scripts/live_arrangement_v3.py` (앞·뒤 배치 + 전후 OBJ 비교)
  - `scripts/live_geometry_inspection_v3.py --inspect-internal`
  - `scripts/live_unit_calibration_profile_v3.py --profile-id obj_export --profile-id fbx_export`
  - `scripts/live_unit_calibration_profile_v3.py --profile-id obj_unit_calibration|fbx_unit_calibration`
  - `scripts/live_unit_calibration_profile_v3.py --profile-id usd_export --required-level consumer`
  - `scripts/record_export_consumer_evidence.py --execute` (WP15 AC-079 consumer 기록)
  - `scripts/live_fbx_export_v3.py`, `scripts/live_project_bundle_v3.py`, `scripts/live_project_reopen_v3.py`
  - `scripts/live_outline_recipe_v3.py`, `scripts/probe_outline_observer_v3.py`
  - `scripts/compare_material_values_v3.py --normalize-uv` (오프라인)
  - 변경 계약 회귀: `tests/test_v3_export.py`(19), `tests/test_v3_simulation.py`(18),
    그 밖에 이번 작업에서 추가한 경계 케이스(정리·배치·MTL·clearance·USD·검사기).
- 실제 assert 결과(요약): 조회/편집/복구 여정 통과, 배치 2건 네이티브 확인 + 메시 분리,
  내부선 2패턴 네이티브 길이 일치, OBJ·FBX 소비 검증 통과(각 시험 프로필),
  ZPRJ 내보내기 구조 통과 + 재열기 동일성 일치, 윤곽선 레시피 `completed`.
  내부선 레시피 `completed`(`observation_id 33fcc2c6-4f9b-473c-b696-6c2ebc0f6a39`,
  `ref 6080f0d5-3b2a-4e14-b5bb-2b47376f48cf`, `topology_epoch 2`, 네이티브 호출 91건 전부
  `api_outcome=success`), 관찰기 `straight_paths_v1`이 Base Line을 `child_index=None`
  닫힘·`ccw`로, 내부선을 자체 네이티브 child index `2`·열림으로 결합했고 `GetLineLength`
  12회(외곽 100/150/100/150, 내부 60/61.84658432006836)로 재확인했습니다.
- artifact/증거 경로: `artifacts/host-fixtures/*`(여정별 `journey.json`,
  `mesh-consumer-comparison.json`, `material-value-comparison.json`,
  `uv-normalised/…`, `fbx-bringup/…`, `avatar-shell-diagnosis.json`),
  `artifacts/host-fixtures/outline-recipe-ceb461d7-a642-4ee4-8034-50b88d9c6100/`
  (`journey.json`, `native-calls.json`),
  `artifacts/host-fixtures/straight-paths2-recovery-20260922/`(운영자 종결 결정,
  등록 회수 기록, 대체된 초안 행 증거),
  `artifacts/host-fixtures/sewing-probe-7e042c5e-4c0e-40c2-a10a-f16be7128b49/`
  (`journey.json`, `patterns-before.json`, `patterns-after.json`)와
  `tests/test_v3_seam_json.py`(2 passed),
  `artifacts/host-fixtures/outline-recipe-68841526-f33b-4af7-9729-ba7a58313f73/`
  (`journey.json`, `seam-observation-with-seam.json`)와
  `artifacts/host-fixtures/sewing-recipe-2-recovery-20260922/`(운영자 종결 결정),
  `artifacts/host-fixtures/restore-95f2525c-2baa-4758-8a7b-54406414e925/journey.json`(원본 복구 검증),
  `artifacts/*-build-*/`(불변 후보), `docs/WORK_ORDER_GAPS_20260922.md`,
  `docs/WORK_ORDER_STATUS_20260921.md`, `execution-notes.md`.

## 하지 않은 것

- `not_run`: 전체 테스트 스위트, 대부분의 수용 케이스(프로필 gate는 측정된 케이스만 verified),
  월드 트랜스폼.
- USD 내보내기: 해소·라이브 검증. `ExportUSDOption` 스키마를 런타임 프로브로 관측(10필드,
  `artifacts/host-fixtures/usd-option-probe-20260922.json`)하고 `Marvelous::ExportUSDOption` 별칭·
  `build_usd_calibration_binding`·`usd_export` 프로파일을 연결했습니다. 실행
  `unit-calibration-60f52c23-d793-44e4-a3ef-1a20c2633794`(배포 `e41639f2-…`, 후보
  `usd-export-build-0c1610241e`, wheel `119e7176314847915892152ddba5f23f1a28e3a771d18560923a711bbdb6e3f7`)는
  `complete=true` + presence/structure/dependency_closure 통과, `unit_calibration.usd`를
  `OpenUSD.Sdf.Layer.OpenAsAnonymous`로 파싱, 원본 복구(패턴 0·아바타 0·해시 보존)입니다.
  이어서 프로파일을 `consumer` 레벨로 승격했습니다: `src/marvd_mcp/artifacts/usd_mesh_consumer.py`가
  설치된 usd-core로 레이어를 열어 선언된 `metersPerUnit`을 적용한 정점 AABB·정점 수·직접 머티리얼
  바인딩 존재를 측정하고, 기존 FBX 경로와 동일한 축-무관 extent 비교 계약(`kind: usd_mesh_extents`)으로
  판정합니다. 라이브 실행 `unit-calibration-7f0bf32d-5f83-414f-a08d-9dfd6c261b8c`(후보
  `usd-consumer-build-0221cb192e`, 배포 `ff7f3fca-9289-4794-874b-ce099162f052`, 프로파일
  `usd-consumer-1`)는 `complete=true` + presence/structure/dependency_closure/consumer 전부 `passed`
  (최대 extent 오차 2.98e-8 m, 중심 간격 0.2 m가 정확히 한 축), 원본 복구(패턴 0·아바타 0·해시 불변)입니다.
- ZPRJ 내장 참조 열거: 해소. `clofiles.json` 매니페스트 + ` ZPAC   ` 컨테이너 내부 ZIP 멤버 열거/CRC,
  실측 4개 아카이브 증거 `artifacts/host-fixtures/zprj-embedded-reference-enumeration-20260922.json`,
  `tests/test_zprj_structure.py` 포함 29 passed.
- WP15 증거·gate: `scripts/record_work_order_evidence.py`로 서명 증거 5건(AC-001/002/003 package,
  AC-068 md_fixture, AC-079 consumer — Blender 4.5.8 소비자 보정)을 배포 state root의 `evidence/`에
  기록하고 7개 지원 프로필 gate를 판정했습니다(core_readonly 3/24, first_edit 3/66, static_export 1/11,
  pattern_sewing 1/8, animation 1/14, 나머지 0 — 전부 `ready=false`). 요약:
  `artifacts/host-fixtures/wp15-profile-gate-20260922.json`.
- WP15 USD consumer 기록: 새 `scripts/record_export_consumer_evidence.py`가 라이브 `ExportUSDW` 요청
  `ca645e4f-0df3-48c9-a344-b66b628e37eb`에 결박된 두 건의 기록을 추가했습니다 — AC-078 md_fixture
  `4304b96a-3446-4c90-a7bb-e87080e080b7`(presence/format/dependency closure, 기록된 산출물 해시가 실제
  파일과 일치, 파일 크기를 mesh validity로 간주하지 않음)과 AC-079 consumer
  `f3811c53-e7f1-4caf-9207-f18ae39a8b6c`(요청 id·영수증 해시 포함; 잠정 기록 `608296e0-…`은 삭제 대신
  `3354e584-…`로 무효화). 증거 키가 배포/인스턴스 범위이므로 별도 요약
  `artifacts/host-fixtures/wp15-profile-gate-20260922-usd-consumer.json`(static_export 2/11,
  animation 2/14, 나머지 0, 전부 `ready=false`)을 사용합니다.
- `blocked`: 곡선 codec(VertexType 0/2/3은 문서화됐지만 제어점 배치 규칙 미문서 — `geometry/seam_json.py`도
  곡선 라인을 거부), MD 기록 상태·네이티브 캐시 관찰기(레코딩 상태 getter 없음),
  아바타 충돌/피팅(재고 아바타 메시가 열린 표면), MD→소비자 일반 프로필의 단위 확정.
- 해소·구현·라이브 검증: 봉제 endpoint·방향은 `ExportPatternJSON` → `SeamLinePairGroupList`로 관측하고,
  `geometry/seam_inventory.py` + `adapters/sewing.py:observed_sewing_contract` + 레시피 가드 경로로
  2패턴 봉제 레시피가 실제 `completed`/`seams[0].postcondition=passed`로 통과했습니다.
  WP10 항목은 모두 해소됐습니다: 곡선 제어점 배치는 실측·codec 구현(`curve_codec.py`), 전체 child inventory는 실측으로 규명했습니다 — 네이티브 children shape count가 반환 엔트리 수보다 1 크고(기본 2/1, 내부선 포함 3/2), 반환 순서가 고정이 아니며(InnerShape가 Base Line보다 먼저), MD export는 같은 자식을 internal group 2개로 나열하므로 자식 식별은 기하/좌표로 해야 합니다(기존 internal_shape_geometry_delta·seam_inventory_v1가 그렇게 동작). 증거 `artifacts/host-fixtures/child-inventory-20260922.json`.
- WP13 애니메이션(이번 턴 실측): 프레임 getter 4종·layer 범위·프레임 setter 4종(동일 호출 readback)·
  기록 진입점 2종을 바인딩하고 프로브 배포 `a89a0dd4-ae0e-44b6-b3f5-8cf5d128b4a1`(후보
  `artifacts/animation-probe-2-build-d7c7278541`)에서 라이브 측정했습니다 — 빈 원본과 소유 아바타
  fixture 모두 start/end/current = 0/100/0, 프레임 setter 4건 전부 `success/passed/applied`(readback 일치),
  layer index 0·1·2·3·15는 문서화된 `-FLT_MAX` 쌍, `GetTotalEndAnimationFrame`은 `-inf`(문서와 다름, 인코딩
  실패의 원인)를 반환했습니다. `SetAnimationRecording(True)`는 `responded/success/native_started`지만
  동일 호출 readback도 기록 상태 getter도 없어 evaluator가 unknown effect로 분류하고 writer를 격리합니다 —
  따라서 프로덕션 애니메이션/기록 프로파일은 **네이티브 getter 또는 리뷰된 UI 관찰자 없이는 활성화할 수
  없고**, 기록 연속성·재개 의미는 미확립입니다. 증거:
  `artifacts/host-fixtures/animation-timeline-observation-20260922.json`.
- 신규 복구 어댑터 2종(이번 턴): `retire_settled_read_request`(순수 getter 요청의 값 유실 —
  `python -m marvd_mcp.operator_read_only_recovery`)와 `record_inverse_action_compensation`(관측 불가능한
  모드 토글의 문서화된 역호출 + 체크포인트 복원). 두 건 모두 실제 라이브 사고를 서명 결정으로 종결했고,
  `register_candidate.py`의 사전 상태 가드는 은퇴(서명 결정)된 인스턴스의 보존된 unknown 요청을
  더 이상 네임스페이스 차단으로 계산하지 않습니다.
- `native 확인 필요`: 고급 UI 기능별 의미 관찰 프로필, MD 기록 토글 관찰자.
- 라이브 통과(이번 턴): 내부선 포함 레시피(`completed`, `created[0].resolution=resolved`),
  원본 복구(패턴 0·아바타 0·원본 해시 불변).
- 해제된 차단(2026-09-22): `straight-paths2`의 네이티브 미시작 읽기 요청은 운영자 비전달
  증거로 종결(`cancelled`)됐고, 만료된 부트스트랩 의도는 서명·만료 검증 후 보관됐으며,
  해당 배포 등록은 검증된 폐기 기록으로 회수됐습니다. 이후 `straight-paths3` 배포에서
  내부선 레시피가 라이브로 `completed` 통과했습니다.

+## 이번 턴 추가 (2026-09-22, 증거 identity 교정과 라이브 ZPRJ open)

- **원인 규명**: 한 배포가 capability마다 별도의 `contract_sha256`을 발급합니다(실측: 100건 journal에서 서로 다른
  contract digest 12종). evidence key가 이 digest와 세션 nonce까지 identity로 비교하던 동안에는 md_fixture 기록이
  capability마다 다른 key로 갈라져 앵커 배포 게이트에 반영될 수 없었습니다(앵커 key의 md_fixture 기록 0건).
- **수정**: `marvd_mcp.evidence`에 `IDENTITY_FIELDS`/`identity_digest`를 추가해 배포 identity(repo·서버/플러그인 번들·
  config·dependency·build·Python·fixture·scope)만 게이트 비교에 쓰고, `contract_sha256`/`instance_generation`은 기록
  단위 바인딩으로 남겼습니다. 기록 시 요구되는 request/receipt·`md_native`·native 호출 수 검사는 그대로입니다.
- **회귀 확인**: 같은 스토어·같은 key로 게이트를 재계산해 기존 값이 변하지 않음을 확인했습니다(차이는 방금 기록한
  AC-084 한 건뿐). identity 규칙은 `tests/test_evidence_scope.py`(12 passed)가 고정합니다.
- **AC-084 기록**: `ui_worker.desktop_input_lock`을 프로덕션 잠금 seam으로 노출하고, 자식 프로세스 2개 + 타임아웃
  자식 1개가 실제로 같은 per-user 잠금을 다투는 측정을 `tests/test_v3_desktop_input_lock.py`로 구현했습니다.
  간격은 겹치지 않고(직렬화), 잠금 밖 클릭은 0건이며, 타임아웃 자식은 클릭 없이 실패합니다. 음성 대조(사설 잠금)는
  같은 저널로 겹침을 검출해 검사가 무의미하지 않음을 보입니다. → offline_integration 기록, first_edit 61/66,
  advanced_external 9/12.
- **AC-027 라이브 기록**: `scripts/live_project_open_v3.py`로 소유 fixture(`avatar-pattern-fixture.zprj`,
  sha256 `9d9a8595…`)를 체크포인트 후 네이티브로 개방했습니다. 요청은 `api.import_api.ImportZprjW` + typed
  `ImportZPRJOption`(UI ImportFile fallback 아님)이고, receipt는 responded/success/passed/applied/native_started,
  postcondition adapter `project_path_matches`, active_path가 요청 경로와 일치했습니다. 개방 후 네이티브 readback은
  패턴 2행(UUID·면적·fabric)·fabric 2종·아바타 1을 보고했고, 복원 후 패턴 0·아바타 0·원본 해시 보존을 확인했습니다.
  → md_fixture 기록(여정 `artifacts/host-fixtures/project-open-856c67a8-7f90-4ed8-b296-6b636e808765/`),
  first_edit 62/66.
- 기록기 정리: `scripts/record_work_order_evidence.py`가 `--anchor-request`로 임의 capability 요청을 앵커로 받고,
  `--open-journey`로 AC-027을 기록하며, 기본 `source_scope`도 `DEFAULT_SOURCE_SCOPE` 하나를 씁니다. dedupe는 key 전체가
  아니라 배포 identity로 비교해 다른 capability 측정이 package 케이스를 중복 추가하지 않습니다.
- 감사 재생성: `docs/COMPLETION_AUDIT_20260922.md`(6 key/186 기록, 앵커 identity 74건, 미검증 14건),
  `artifacts/host-fixtures/wp15-gate-20260922-unified.json`(identity·현재 게이트), `evidence-inventory-20260922.json`.
- 테스트(감사 범위): 20개 파일 `385 passed in 9.53s`(`artifacts/host-fixtures/audit-test-run-20260922.json`).
- 라이브 재개 조건: 이번 소스 변경으로 작업 트리 서버 번들 digest가 설치 배포(`b529da47…`)와 달라졌으므로 라이브
  프로브는 설치 번들과 digest가 같은 후보 빌드(`artifacts/curve-multipoint-build-75c4768013/src`)로 실행했고, 작업
  트리 코드로 새 라이브 작업을 하려면 설계 §7의 shadow 설치가 필요합니다.

## 남은 위험과 다음 작업

- target scope: 시험용 소유 fixture 한정. 실제 사용자 프로젝트·일반 의상은 미검증.
- unknown effects: 없음. 종결 전 `unknown`이던 읽기 요청 1건은 네이티브 미시작·영수증 없음이
  증명돼 `cancelled`로 종결됐고(원본 `unknown` 저널 이벤트·payload·receipt 칸은 불변,
  `replay_allowed=false`), 두 배포 모두 미결 요청 0·writer 0입니다.
- recovery 결정: 사용자 승인(전부 승인, MD 수동 수정 없음 보고)에 따라 적용·기록됐습니다.
- 다음 작업: 남은 blocker(봉제 곡선 codec 제어점 배치, MD 기록 상태·네이티브 캐시 관찰기, 아바타
  충돌/피팅, 고급 UI 의미 프로필, USD 월드 트랜스폼) 정리와 WP15 케이스 커버리지 확대.
- main merge / push / remote SHA / host cutover: 모두 미수행(요청 범위 밖).

빈 칸을 pass로 취급하지 않습니다. 이전 55 테스트는 이 결과에 합산하지 않았습니다.

### 이번 턴 추가 기록 (2026-09-22, WP14B canvas gesture)

- WP14 항목 6을 구현했습니다: `ui_worker`의 `reviewed_pointer` 액션(공유 타입 검증 `validate_reviewed_pointer_gesture`, 순수 매핑 `map_pointer_point`, 클라이언트 seam `invoke_reviewed_pointer`, 데스크톱 입력 잠금·focus/프로세스/윈도우 세대 재확인·모달 거부·클라이언트 사각형 매핑·`pointer_observation` 반환). 전달된 제스처도 `action_verified=false`로 남습니다.
- 설치 프로필 검증: `advanced_runtime`이 `pointer_click`/`pointer_drag` 프로필의 selector를 선언 조건으로, float 인자를 x/y/end_x/end_y로, 상수를 button/duration으로 제한하고 `pointer_gesture`가 같은 검증기를 재사용합니다.
- 저널 규칙 분리: `semantic_measurement_covers_target`이 "pixel_changed/selector_present/screenshot만으로는 action 완료 아님"을 소유하고 테스트로 고정했습니다.
- 테스트: `tests/test_v3_reviewed_pointer.py` 43건 추가, 감사 범위 21개 파일 429 passed in 9.81s.
- 미검증: 설치 프로필·host 의미 관찰자가 없어 라이브 활성화는 여전히 fail-closed(`BOUNDED_UI_SEMANTIC_ADAPTER_REQUIRED`)이고, 실 다이얼로그 분류 확장은 미구현입니다.
- 기록기 멱등화(이번 턴): `record_offline_case_evidence.py`가 동일 identity·동일 테스트 집합의 검증 기록을 재사용합니다(재실행 시 `reused AC-087 9991cae3…`, 스토어 187건 유지). AC-087은 이미 검증 상태였고 게이트 수치는 변하지 않았습니다.
- reviewed dialog 경로(이번 턴): `validate_reviewed_dialog`·`UIWorkerClient.invoke_reviewed_dialog`·자식 실행(단일 소유 모달 확인, 미검토/모호/비활성 거부, 확인 컨트롤 1개 해석, 입력 잠금 유지, `dialog_observation`+`action_verified=false`)와 `advanced_runtime`의 `dialog_confirm` 프로필 수용 조건을 구현했습니다. 테스트는 `tests/test_v3_reviewed_pointer.py` 60건, 감사 범위 21개 파일 444 passed in 10.39s. 인증/라이선스 대화상자는 계속 사용자 입력이며, 설치 프로필·관찰자가 없어 host 검증은 미수행입니다.

# 완료 감사 보고서 — MD-MCP-WO-20260921-r1 (2026-09-22)

이 문서는 이전 턴의 주장을 옮기지 않고, 현재 작업 트리·증거 스토어·여정 산출물·테스트 결과에서 다시
도출했습니다. 각 행은 "무엇을 요구했는가 / 무엇이 구현됐는가 / 무엇으로 검증했는가 / 무엇이 남았는가"만
말합니다.

## 1. 감사 입력

- 작업지시 패키지: `C:/Users/lufth/Downloads/Marvelous_Designer_MCP_Work_Order_20260921.zip` (WP00–WP15 문서 16개,
  `data/acceptance_cases.json`, `schemas/`, `tools/`)
- 소스: HEAD `5cf02d43223b329ac96f801c33a4a1551efcbb93` + 미커밋 작업 트리, 브랜치 `codex/md-mcp-work-order-20260921`
- 여정 산출물: `artifacts/host-fixtures/*/journey.json` **77건**(종료 76건·실행 중 1건). 종료분 상태는
  `observed_and_restored` 31, `restored` 5, `reopened/opened_verified_and_restored` 2, `completed` 5,
  `incomplete` 30, `mutated_left_for_operator` 1, `samples_collected` 2 이며, 원본 보존 플래그가 true인 여정은 40건입니다.
- 증거 스토어: 6개 key, evidence 기록 187건, invalidation 기록 5건(무효화된 id 112건).
  이 가운데 앵커 배포 identity(sewing-multipoint-1, `server b529da47…`/`plugin 0f23aa59…`/`config fca2f695…`)에
  해당하는 기록이 **75건**이고, 이 75건이 아래 게이트의 분자입니다.
- 테스트(이 감사에서 실행): 수용·회귀 21개 파일 **444 passed in 10.39s** (`artifacts/host-fixtures/audit-test-run-20260922.json`)
- 감사 중 추가 기록: AC-001/002/003(package), AC-004/005(import 부작용 0·key/DB/thread 없음), AC-007(명시 unavailable),
  AC-034(문서 교체 시 공통 가드), AC-046(pid=None 인스턴스 해석), AC-055(토폴로지 epoch invalidation),
  AC-058(체크포인트 실패 → 변경 0), AC-084(두 인스턴스 데스크톱 입력 직렬화·타임아웃 시 클릭 0),
  AC-085(범위 제한 셀렉터 재탐색), AC-027(ZPRJ 네이티브 open 여정).
- 증거 identity 규칙: key는 배포 identity(repo/서버·플러그인 번들/config/dependency/build/Python/fixture/scope)로
  비교하고, capability별로 발급되는 `contract_sha256`과 세션 `instance_generation`은 기록 단위 바인딩으로만
  씁니다. 이 규칙 덕분에 AC-027처럼 앵커와 다른 capability에서 측정한 md_fixture 기록도 같은 배포 게이트에 들어옵니다.
- 도구 보강: 증거 키가 `source_scope`를 포함해 두 번 키가 갈라졌으므로, 네 기록기가 모두
  `marvd_mcp.evidence.DEFAULT_SOURCE_SCOPE` 하나를 기본값으로 씁니다. 데스크톱 입력 잠금은
  `ui_worker.desktop_input_lock` 하나로 노출되어 프로브·테스트가 같은 잠금을 측정합니다.

## 2. WP별 상태

| WP | 설계 요구 | 구현 | 검증 | 상태 |
|---|---|---|---|---|
| WP00 | 기준선·변경 범위·증거 정리 | `docs/` 계획·영수증·gap 지도·이 감사 | AC-001–003 package | 구현·검증 |
| WP01 | 플랫폼 의존성·서버 초기화 분리 | `Engine`·`create_server`·`create_windows_runtime`·`create_offline_runtime` | AC-004/005/006/007/009/010 offline, windows_host AC-008/012/013 | 구현·검증 |
| WP02 | 공유 설정·설치 번들·bootstrap handshake | `load_bridge_config`·`compute_config_digest`·bundle/install/`bootstrap_probe` | AC-011 offline, windows_host AC-008/012/013 | 구현·검증 |
| WP03 | 공식 문서·런타임 계약 레지스트리 | `parse_signature`·`parse_option_fields`·`CapabilityRegistry.reload` | AC-014–019 offline_unit | 구현·검증 |
| WP04 | 결과 의미·typed codec·프로젝트 어댑터 | `evaluate_api_return`·`bind_overload`·`encode_native`·`decode_options`·`compile_open_project`(설계명 open_project) | AC-020–026 offline_unit + AC-027 라이브 ZPRJ open | 구현·검증 |
| WP05 | 정책·경로·UI 대상 우회 차단 | `evaluate_effects`·`validate_path_arguments`·`validate_ui_binding` | AC-028–032 offline, AC-033 windows_host, AC-034 공통 가드 | 구현·검증 |
| WP06 | v3 IPC·인스턴스 소유권·journal | `submit_v3`·`claim_instance`·`mark_native_started`·`reconcile_request`·`release_instance` | AC-035–039/042/043 offline, 라이브 journal 정산·writer 0 | 구현·검증 |
| WP07 | PreparedAction·callback 복구·비밀정보 | `prepare_action`·`authorize_action`·`claim_action`·`redact_result`·`resolve_secret_handle` | AC-045–050 offline + AC-046 인스턴스 해석 | 구현·검증 |
| WP08 | 장면 참조·순차 상태·계획기 v2 | `collect_snapshot`·`resolve_ref`·`compile_edit_plan`·`advance_expected_state`·`invalidate_topology` | AC-052–056 offline(AC-055 포함) + 라이브 조회/rename/fabric/save/restore | 구현·검증 |
| WP09 | 첫 안전 live apply·복구 | `apply_plan`·계획 seal·transactions_v3.`commit` | AC-058–062 offline(AC-058 포함) + 라이브 레시피/봉제/복구 | 구현·검증 |
| WP10 | 패턴 기하·의미 선 참조·재봉 | `validate_outline`·`compile_pattern`·`compile_sewing`·`curve_codec`·`seam_json` | AC-040/041/065–069 offline, 라이브 2패턴 봉제·곡선 layout·child inventory | 구현·검증 (잔여: MD 내부 보간 재현 불가 명시) |
| WP11 | 아바타 배치·제한된 시뮬레이션 | `validate_arrangement`·`run_step_chunks`·배치 가드 | AC-070–072/074 offline + 라이브 배치/제한 Simulate 여정 | 부분: 배치·제한 스텝 검증, 실제 피팅/충돌은 네이티브 근거 없음 |
| WP12 | 정적 출력·메시/텍스처 패키지 | `compile_export_options`·`create_staging_dir`·`verify_bundle`·`publish_completion_manifest`·USD consumer | AC-075–077 offline, AC-078 md_fixture(별 key), AC-079 consumer(USD key), AC-013 windows_host | 부분: 앵커 배포에서 단일 export profile 라이브 출력은 미기록 |
| WP13 | 애니메이션 기록·캐시 연속성 | `compile_animation_range`·`record_animation`·`verify_time_samples`·`export_animation_bundle` | AC-080 offline, 타임라인·layer·녹화 토글 상태 실측 | 부분: 시간축 계약·UI 토글 검증, 실제 기록/캐시는 미확립 |
| WP14 | UI worker·고급 기능·외부 연계 | `UIWorkerClient`·`invoke_bounded_action`·`invoke_reviewed_pointer`·`invoke_reviewed_dialog`·`collect_action_evidence`·reviewed menu/control·`desktop_input_lock`·`semantic_measurement_covers_target` | AC-084 offline_integration(두 인스턴스 직렬화), AC-085 windows_host, 라이브 리뷰 메뉴·컨트롤 클릭 3프로필, canvas gesture·비자격증명 dialog 경로 코드+구조 검증(60 테스트) | 부분: canvas gesture와 reviewed dialog는 설치 프로필·관찰자 부재로 host 미검증, 인증/라이선스 dialog는 여전히 사용자 입력 |
| WP15 | 지원 환경 회귀·증거 gate·전환/롤백 | `evaluate_profile_gate`·`identity_digest`·`record_evidence`·`invalidate_evidence`·`shadow_install`·`cutover` | 아래 key 인벤토리와 게이트 표 | 부분: core_readonly 승격, 나머지 미달 |

## 3. 증거 인벤토리 (key별)

`artifacts/host-fixtures/evidence-inventory-20260922.json` 기준입니다. `identity`가 앵커 배포와 같으면 게이트가
계산되고, 다르면 해당 기록은 stale로 남습니다.

| key | identity | 기록 | layer | 앵커 게이트 반영 |
|---|---|---|---|---|
| 236c233dde86 (앵커 scope) | 819cce6cd282 계열과 동일 | 73 | offline_unit 32, offline_integration 32, windows_host 6, package 3 | 예 |
| 819cce6cd282 (AC-027 open, contract f90894babb) | 위와 동일 identity | 1 | md_fixture 1 | 예 |
| ab3b6019d56d (이전 scope) | 다름 | 79 | offline_unit 48, offline_integration 31 | 아니오 (stale) |
| c4cf565e42e2 (별 scope) | 다름 | 7 | windows_host 7 | 아니오 (stale) |
| d01f5c3bc2dc (별 scope) | 다름 | 14 | offline_integration 8, offline_unit 6 | 아니오 (stale) |
| 7353bd5086e7 (별 scope) | 다름 | 12 | offline_integration 10, offline_unit 2 | 아니오 (stale) |
| (별 배포) sewing-recipe-4 store | 다름 (`bb1ef0a6…`/`03cc2adf…`) | 5 | md_fixture 1, consumer 1, package 1, offline 2 | 아니오 (별 배포 게이트) |
| (별 배포) usd-consumer-1 store | 다름 (`9dfdea4e…`/`1e42105d…`) | 2 | md_fixture 1, consumer 1 | 아니오 (별 배포 게이트) |

앵커 identity에 묶인 기록은 **75건**이며, 그 안에 서로 다른 capability contract digest 2종(f90894babb,
be0d316f…)이 함께 들어 있습니다. 즉 이번 수정 전에는 md_fixture 기록이 자기 capability의 key로 갈라져 게이트에
반영될 수 없었습니다.

## 4. 통합 게이트 (앵커 배포 identity)

| 프로필 | verified/required | ready |
|---|---|---|
| core_readonly | 24/24 | yes |
| first_edit | 62/66 | no |
| static_export | 9/11 | no |
| pattern_sewing | 6/8 | no |
| simulation | 6/8 | no |
| animation | 8/14 | no |
| advanced_external | 9/12 | no |

core_readonly 프로필이 ready=true 입니다(24/24). 나머지 프로필은 md_fixture·consumer·UI 세션 한정 케이스가 남아
ready=false입니다. 미검증 케이스는 14건입니다: AC-051, AC-057, AC-061, AC-063, AC-064, AC-068, AC-073, AC-078,
AC-079, AC-081, AC-082, AC-083, AC-086, AC-088.

## 5. 설계 symbol 대응 (이름이 다른 동일 기능)

| 설계 symbol | 현재 구현 |
|---|---|
| `open_project` | `adapters/project.py:compile_open_project` |
| `build_operation_context` | `policy.OperationContext` (native_runtime.call에서 인라인 구성) |
| `enforce_special_adapter` | signature adapter 검증 + `validate_path_arguments`/`validate_ui_binding` |
| `run_step` | `workflows/simulation.py:run_step_chunks` + runner 스텝 루프 |
| `confirm_readback` | `workflows/runner.py` 인라인 readback + `planner.advance_expected_state` |
| `commit_workflow` | `transactions_v3.NativeTransactions.commit` / `engine.transaction_commit` / `md_transaction_commit` |
| `rollback_install` | `install_v3.rollback_shadow` + `retire_shadow_registration` |

## 6. 주장하지 않는 것

- core_readonly만 ready=true이고, 나머지 프로필은 케이스 커버리지 미완으로 ready=false입니다.
- `cutover`/`rollback_install`은 행사하지 않았습니다(요청 범위 밖). push·main 병합·PR·외부 전송 없음.
- 전체 테스트 스위트는 실행하지 않았습니다(감사 범위는 아래 21개 파일 444 passed in 10.39s).
- 합성 자료·함수 개수·이전 55 pass는 이 보고서의 근거가 아닙니다.
- USD 월드 트랜스폼, 아바타 피팅/충돌, MD 내부 보간은 측정하지 않았습니다.
- AC-085는 범위 제한 재탐색과 클릭 없음만 관측했으며 stale cache/DPI 원인 자체는 재현하지 않았습니다.
- AC-027 기록은 객체 단위 검증 플래그가 아니라 뒤따른 네이티브 장면 readback으로 대상 객체를 확인했고, 로컬 복원
  승인 플래그를 통해 개방을 구동했습니다. 월드 트랜스폼·재질은 측정 범위 밖입니다.
- canvas gesture는 정규화 좌표와 선언된 viewport·zoom·tool mode·target 조건으로만 수행하며, 관찰 사각형과 매핑된
  화면 좌표를 receipt에 남깁니다. 어떤 경로도 좌표 제스처를 기하학적으로 정확한 편집이라고 주장하지 않고,
  `pixel_changed`/`selector_present`/`screenshot`만으로는 UI action 완료를 인정하지 않습니다.
- AC-087(worker timeout → unknown 유지)은 이번 확인 시점에 이미 검증 상태였습니다. 추가한 기록은 같은 케이스의
  테스트 범위를 넓힌 재측정이며 게이트 수치는 변하지 않았고, `record_offline_case_evidence.py`는 이제 동일
  identity·동일 테스트 집합의 검증 기록을 재사용해 같은 케이스를 중복 추가하지 않습니다.
- 이번 턴의 소스 변경(evidence identity, `desktop_input_lock`) 때문에 작업 트리의 서버 번들 digest가 설치된 배포
  (`b529da47…`)와 달라졌습니다. 라이브 프로브는 설치 번들과 digest가 같은 후보 빌드
  (`artifacts/curve-multipoint-build-75c4768013/src`)로 실행했고, 작업 트리 클라이언트로 새 라이브 작업을 하려면
  설계 §7의 shadow 설치가 필요합니다.

## 7. 정확한 차단 목록

1. **WP11 실제 배치/피팅**: 네이티브에 world position/collision getter가 없고 재고 아바타 표면이 열린 메시입니다.
   `validate_arrangement`가 요구하는 placed_3d/overlaps_clear/all_at_origin을 증명할 수 없어 simulation/animation 도메인
   프로필은 설치하지 않았습니다(설계상 fail-closed).
2. **WP13 실제 기록**: 녹화 토글 무장(0→1)·해제(1→0)는 리뷰 UI 경로로 검증했지만, 무장 후 `Simulate(3)`는 애니메이션
   레이어를 만들지 않았습니다(모든 layer range가 `-FLT_MAX` 센티넬, `GetTotalEndAnimationFrame`=-inf). 애니메이션 에디터의
   재생/정지 컨트롤은 automation id·type·제목이 동일해 현재 정확 신원 셀렉터로 지정할 수 없고, 승인된 모션 fixture(U07)도
   없습니다.
3. **WP13/WP12 캐시 샘플**: `GetClothPositions`는 빈 원본·의상 로드·`Simulate(5)` 이후·프레임 이동·pre-sized 리스트 모두에서
   빈 리스트를 반환했습니다 → 네이티브 캐시 관찰 프리미티브 없음.
4. **WP14 조건부 기능**: 정규화 canvas gesture 경로(`invoke_reviewed_pointer`·설치 프로필 shape·공유 타입 검증·
   좌표 매핑·조건 필드)는 구현했지만, 이를 선언하는 설치 프로필과 host 의미 관찰자가 없어 host 검증은 미수행입니다.
   실제 인증/비인증 다이얼로그 분류와 인자형 확장은 여전히 미구현이고, 검증된 host 경로는 고정 메뉴 경로와 단일
   컨트롤 클릭뿐입니다.
5. **WP15 잔여 케이스 14건**: AC-051/057/061/063/064/068/073/078/081/082/088은 md_fixture(라이브 여정 필요, 일부는
   fixture·모션 승인 필요), AC-079/083은 consumer(실제 소비툴 측정 세션), AC-086은 windows_host(라이선스/로그인 모달
   관측 필요)입니다. AC-068은 별 번들에서 측정되어 이 배포 identity에는 들어오지 않습니다.
6. **라이브 재개 조건**: 현재 설치된 배포는 이번 턴 이전 번들이므로, 작업 트리 코드로 라이브 작업을 계속하려면
   `shadow_install`로 새 번들을 설치하고 그 배포의 journal에서 새 앵커 요청을 얻어야 합니다(기존 key는 stale).

## 8. 재현 방법

- 게이트 재계산: `artifacts/host-fixtures/wp15-gate-20260922-unified.json`(현재값) 또는 증거 스토어에서
  `evaluate_profile_gate` 재실행. identity 비교는 `marvd_mcp.evidence.identity_digest`를 씁니다.
- 오프라인 증거 재기록: `scripts/record_offline_case_evidence.py --case-test ... --execute`
- package 케이스: `scripts/record_package_case_evidence.py --case AC-001 ... --execute`
- windows_host 검사: `scripts/record_windows_host_evidence.py --case AC-085 ... --execute`
- md_fixture(봉제): `scripts/record_work_order_evidence.py --journey ... --seam-observation ... --anchor-request ... --execute`
- md_fixture(ZPRJ open): `scripts/live_project_open_v3.py` 실행 후
  `scripts/record_work_order_evidence.py --open-journey artifacts/host-fixtures/project-open-*/journey.json --anchor-request <ImportZprjW id> --execute`
- 데스크톱 입력 직렬화: `.venv/Scripts/python.exe -m pytest tests/test_v3_desktop_input_lock.py -q` (실제 자식 프로세스 2개 + 타임아웃 자식)
- 테스트: 아래 21개 파일 -q → 444 passed in 10.39s
  - tests/test_v3_contracts.py
  - tests/test_v3_reviewed_pointer.py
  - tests/test_v3_seam_json.py
  - tests/test_v3_simulation.py
  - tests/test_v3_export.py
  - tests/test_v3_bundle.py
  - tests/test_v3_state.py
  - tests/test_v3_external.py
  - tests/test_v3_external_wiring.py
  - tests/test_v3_workflows.py
  - tests/test_v3_geometry.py
  - tests/test_ipc.py
  - tests/test_offline_hardening.py
  - tests/test_atomic_security.py
  - tests/test_server_surface.py
  - tests/test_v3_curve_codec.py
  - tests/test_work_order_contract_cases.py
  - tests/test_evidence_scope.py
  - tests/test_v3_desktop_input_lock.py
  - tests/test_v3_reviewed_menu.py
  - tests/test_v3_advanced_ui.py

## 9. 새 배포로 재측정한 라이브 identity (2026-09-22 저녁)

설계 §7 shadow 설치를 실제로 수행하고, 운영자 클릭으로 부트스트랩한 뒤 **동일한 증거 집합을 새 identity로 다시 측정**했습니다.

| 항목 | 값 |
|---|---|
| deployment | `c369000d-c369-4f5d-a789-a9e7b57ce834` (profile `live-resume-1`) |
| server bundle | `5d33c6c087e80975…` (= 현재 작업 트리) |
| plugin bundle | `d1850073e69c8cba342bb554034d2794022ce30958428cbd830d0f5bc2fd3a53` |
| MD 세션 | PID 36044, nonce `1702c528-…`, 문서 `cc34117e-…` (빈 원본 보존) |
| fixture fingerprint | `9d9a8595…` (소유 avatar/pattern ZPRJ) |
| 현재 기록 | 74건 / 4 key (evidence 150건, 무효화 74건) |

| 프로필 | verified/required | ready |
|---|---|---|
| core_readonly | 24/24 | yes |
| first_edit | 62/66 | no |
| static_export | 9/11 | no |
| pattern_sewing | 6/8 | no |
| simulation | 6/8 | no |
| animation | 8/14 | no |
| advanced_external | 9/12 | no |

미검증 14건(AC-051/057/061/063/064/068/073/078/079/081/082/083/086/088)과 WP11·WP13·고급 UI 프로필 잔여는 이전 identity와 동일합니다. 산출물은 `artifacts/host-fixtures/live-resume-1/` 아래에 있습니다.

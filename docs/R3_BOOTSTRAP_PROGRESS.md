# R3 bootstrap 유한화·프로필/ABI 의미 분리 진행 기록 (2026-09-22)

`05_IMPLEMENTATION_TASKS.json` R3의 진행 상황입니다. 이번 단계는 사용자가 지적한 두 가지 실제
불편(시작할 때마다 뜨는 알림, 켜도 자동으로 붙지 않던 부트스트랩)을 함께 처리했습니다.

## 완료

1. **단일 bootstrap authority** (`src/marvd_mcp/broker/bootstrap_state.py`):
   상태를 `pending` / `delivery_uncertain` / `user_input` / `signature_invalid` / `ready` /
   `retry_exhausted`로 분리하고 broker store에 기록합니다. `plan()`은 `trigger` / `wait_user` /
   `stop`만 돌려주므로 watcher·스크립트·사람이 각자 재시도 정책을 만들 수 없습니다.
   실패 fingerprint는 `error_code + md_build + broker/kernel/contract digest + phase (+fixture)`이며
   job UUID·프로필 표시명·배포 디렉터리명은 포함하지 않습니다(= 조건 변화 아님).
2. **재시도 상한**: 동일 fingerprint `--max-attempts`(기본 2)회, 그리고 한 MD 인스턴스 전체
   `--max-attempts-per-instance`(기본 4)회. 이유 코드가 번갈아 바뀌어도 무한 루프가 되지 않습니다.
3. **READY는 파일 존재가 아님** (`scripts/md_v3_autostart.py`): receipt가 있으면
   `bootstrap_probe`로 서명·bundle/config ABI·인스턴스 동일성·프로세스 identity를 검증한 뒤에만
   `ready`로 기록합니다. 검증 실패는 별도 reason code로 남습니다.
4. **BootstrapMismatch 분리**: `BOOTSTRAP_INTENT_STILL_PENDING` → `INTENT_STILL_LIVE`,
   서명 오류 → `SIGNATURE_INVALID`, 모달/자격증명 → `user_input`(자동 재시도 없음). 예전에는 모든
   mismatch가 `INTENT_STILL_LIVE`로 뭉개져 같은 트리거를 영원히 반복했습니다.
5. **프로필 표시 이름 독립성** (`src/marvd_mcp/profiles/manifest.py`): explicit capabilities,
   `trust_level`, `build_predicates`, `observer_mapping`으로 정책을 정하고 `selection_key`에서
   `display_name`을 제외합니다. probe 바인딩은 `trust_level='probe'` + build predicate 충족일 때만
   켜지므로 `sewing` 접두어가 기능을 바꾸지 않습니다(LR12).
6. **kernel ABI vs server 무결성** (`src/marvd_mcp/shared/kernel_abi.py`): ABI 버전·고정 entry·
   파일별 digest를 따로 기록하고, server 내용 변경은 `server_change_requires_registration=False`로
   취급합니다. 활성 kernel 포인터는 idle 경계에서만 이동하며 entry/ABI 변경은 거부합니다(LR16).
7. **시작 알림 영구 비활성** (`scripts/md_suppress_startup_notices.py`):
   `HKCU\Software\CLO Virtual Fashion\Marvelous Designer Personal\WelcomeNotice_<year>.<major>`의
   `don't show again = true`를 유지합니다(설치 버전 키가 없으면 생성). 적용 전 백업(JSON + `reg export`)과
   적용 후 재확인 receipt를 남기며, 알림 외 라이선스/로그인/경로 설정은 읽지도 쓰지도 않습니다.
8. **시작프로그램 결함 수정**: `%APPDATA%\...\Startup\MarvD-v3-autostart.cmd`에 실제 배포 대신
   리터럴 `${dep}`가 들어 있어 **로그온 자동 시작이 한 번도 동작하지 않았습니다**. 실제 deployment.json
   경로로 교체하고 원본을 백업했습니다(`artifacts/host-fixtures/MarvD-v3-autostart.cmd.bak-20260922`).

## 라이브 확인(2026-09-22 21:10~21:11)

- MD pid 16860은 이전 세션에서 `INTENT_STILL_LIVE`만 반복하던 인스턴스입니다. 새 watcher가 트리거를 한 번
  전달한 뒤 23초 안에 서명 receipt가 생성되었고, `bootstrap_probe` 검증을 통과해 `RECEIPT_VERIFIED`로
  기록되었습니다(이후 재트리거 없음). receipt: `bridge-v3.json.bootstrap\16860.json`,
  `md_build=2026.1.149.58486`, `bundle_id=cbc02478…`.
- 시작 알림 비활성 적용: `WelcomeNotice_2026.1\don't show again=true` (백업·receipt:
  `artifacts/host-fixtures/md-startup-notices-*20260922T120916Z*`, `all_notices_suppressed=true`).
- watcher를 현재 세션에서 백그라운드로 기동했습니다(로그 `artifacts/host-fixtures/md-v3-autostart.log`).
- 현재 MD 인스턴스가 writer를 정상적으로 claim/release 할 수 있음을 확인했습니다
  (`CLAIM_OK` → `RELEASE_OK`). 이전 세션의 `recovery_required=1` writer 8행은 죽은 세션의 잔재로 남아 있고
  현재 인스턴스를 막지 않습니다.

## 테스트

- 신규: `tests/test_bootstrap_authority.py`(6), `tests/test_profile_manifest.py`(5),
  `tests/test_kernel_abi.py`(4).
- 전체 스위트: **647 passed, 3 failed** — 실패 3건은 이전 HEAD에서 재현된 기존 실패입니다(변동 없음).

## 남음(host-required)

1. **LR16 실제 검증**: MD 플러그인 재등록 없이 broker만 갱신되는지 확인하려면 승인된 kernel 전환 1회가
   필요합니다(R7 범위).
2. **LR12 실제 바인딩 전환**: 프로필 표시명만 바꾼 배포에서 동일 동작인지 라이브 확인은 아직 하지 않았습니다.
3. **legacy bootstrap 경로**: fence 없는 명령은 계속 허용됩니다(R2 기록과 동일).

## 추가 — 큐 소비 자동화(opt-in, 2026-09-22 2차)

bootstrap 전달은 plugin을 bootstrap-only로 종료시키므로, 서명 receipt가 이미 검증된 인스턴스에 큐 대기
요청이 남아 있으면 큐가 소비되지 않습니다(라이브에서 관측한 `REQUEST_UNCERTAIN` 원인).

- `scripts/md_v3_autostart.py`에 **`--drain-pending`**(기본 꺼짐)을 추가했습니다: receipt가 검증된
  인스턴스에 대해 `queue/*/inbox/*.json`을 읽기 전용으로 훑어 이 pid의 대기 요청이 있을 때만, 그리고
  인스턴스당 60초 창에 1회만 ticket-free `invoke_plugin_entry`를 호출합니다(루프·재시도·다이얼로그 확인 없음).
- 판정 로직은 순수 함수로 분리해 테스트했습니다: `pending_requests_for_pid`(pid 일치·손상 파일 무시·스캔 상한),
  `should_drain`(대기 0이면 호출 안 함, 창 내 중복 호출 금지) — `tests/test_watcher_drain.py`(3).
- **현재 실행 중인 watcher에는 이 플래그가 꺼져 있습니다**(정지 유지). 활성화는 재개 시
  시작프로그램 명령에 `--drain-pending`을 추가하는 한 줄 변경입니다.

# 현재 진행 — MD-MCP-IMPLEMENTATION-FIRST-20260927-r3

활성 계약: 사용자 지시 패키지 `MD-MCP-IMPLEMENTATION-FIRST-20260927-r3`(2026-09-27)와 그 `02_SUPERSESSION.md`.
저장소 `muhwagwa0112/marvelous-designer-mcp-v2`, 브랜치 `codex/md-mcp-full-completion-20260927`,
기준 커밋 `34e8024faf653e9ac34c7796016aec0849e11b83` = 이 브랜치의 tip(2026-09-27 시점에 더 최신 커밋 없음).
작업 체크아웃: `C:\Users\lufth\.codex\worktrees\md-incident-recovery\MarvD`.
제품 준비 상태: **NOT_READY** — P01~P05의 실제 기능 여정이 남아 있다.

이전 단계별 진행 기록은 `PROGRESS_HISTORY_20260926.md`(이 폴더)에 바이트 그대로 보존했다.
`work-order/`는 사용자 제공 과거 패키지의 역사 사본이며 현재 실행 권한이 아니다.

## 현재 후보와 실제 실행본

- source 후보: `34e8024` + 이번 P00 변경(아래). 아직 설치본이 아니다.
- 마지막 실제 설치 실행본: `9190694` 후보 설치. 같은 MD process/nonce에서 scene_info 1+1+5 원 서명 응답을
  인증한 기록이 있으나, 이는 그 후보의 역사 결과이며 현재 후보의 검증이 아니다.
- `artifacts/`에는 build root만 있고 현재 후보에 대응하는 install/launch 단계 기록은 없다. 따라서 P01은
  "기존 실행을 새 후보로 재명명"하지 않고, 현재 소유 인스턴스·설치본 일치를 실제로 확인하는 것부터 시작한다.
- 과거 preflight가 없던 실행은 역사 상태로 남긴다. 사후 영수증을 만들지 않는다.

## P00 — 활성 지시와 진입 경로 (완료)

- `docs/AUTONOMOUS_EXECUTION_AUTHORITY.md` 상단에 r3 활성 규칙(폐기/유지 목록)을 반영했고, README의
  "현재" 안내가 과거 로컬 납품을 가리키지 않게 고쳤다.
- `scripts/incident_recovery.py`: `ledger()`가 패키지 파일 존재로 실행 모드를 고르지 않는다(기본 = 저장소
  ActionLedger, 과거 예산 원장은 `--legacy-package-budget` 명시 시에만). `probe`의 campaign>3 추가 승인
  요구를 제거했고, 명시적으로 전달한 기록된 extension은 계속 검증한다. 남은 제약은 `--campaign >= 1`이다.
- `scripts/incident_execution.py`: 수정/실험 상한 초과는 `DEFECT_EPOCH_EXHAUSTED` 거부 대신
  `budget_limit_signals`로 보고한다. 원장 이력·카운터·중복 submit 방지는 그대로다.
- `scripts/closeout_release.py`: 주입된 controller가 없으면 로컬 납품을 기록한다
  (`artifact_kind=local_delivery`, `remote_publish_authorized=false`). 준비 상태는 같은 run의
  `FINAL_REPORT.json` 로컬 집계에서만 오고, 제출 JSON의 자기 승인 필드는 계속 거부한다.
  외부 dispatch 경로는 controller 주입 또는 `--external-dispatch`로 유지한다.
- `scripts/closeout_package.py`: checkpoint의 `product_ready`를 고정 false가 아니라 로컬 원시 증거
  집계 결과로 계산한다. `EXTERNAL_INDEPENDENT_APPROVAL_REQUIRED` 사유는 제거했고, exit 0/2가 그 결과를 보고한다.
- 정책 전용 시험 갱신(의미 유지): `tests/test_incident_flow.py`, `tests/test_incident_settle_cli.py`,
  `tests/test_incident_continuation_chain.py`(준비 monkeypatch), `tests/test_full_completion_orchestration.py`,
  `tests/test_final_closeout.py`. 중복 submit·원시 파일 변조·소유권 검사는 유지했다.
- 집중 시험 결과: 관련 노드 67 passed(1 deselected: 실제 설치 build 결과가 필요한
  `test_incident_flow.py::test_built_wheel_imports_exact_candidate_modules`) + 직접 호출자 묶음.

## P01 — 소유 후보와 최소 호출 (완료)

- 시작 시 MD 프로세스 없음(exit observed; cause unknown). 마지막 후보 `mdfc-r2-pathfixed`의 등록만 남아 있었고,
  그 run은 source registry에 없어 기존 retire 경로로 인증할 수 없었다. 등록 자체의 install/rollback 영수증으로
  exact inverse를 검증하는 `retire-registered-candidate`를 추가해 제거했고, pluginSettings는 사용자 항목 2개
  (`MarvD MCP Dispatcher`, `MarvD MCP Candidate CDWO`)만 남은 hash `f9e59d61…`로 복원됐다.
- 새 후보 `mdfc-r3d-290c6cb`(source `290c6cb`): install → preflight → launch(pid 5444, creation time·exe identity
  기록) → bootstrap(plugin session nonce `d6d9197d…`, probe verified) → broker service(pid 28260,
  authority root `D:\mdfc-r3d-290c6cb\execution-inputs\fixture-authority`)까지 실제 기록이 있다.
- **최소 호출 성공**: campaign 1 = `domain.read` `scene_info`, `max_calls=1` → job
  `0529f39a-f87d-406b-a23d-c61007ec6111` `completed`, 원 응답
  `{pattern_count: 0, fabric_count: 0, project_name: Untitled_MD}`, `effect_state=observed`, 4109ms,
  `passed=true`, `candidate_id=230d986f…`. 같은 후보에서 부작용 없는 조회가 가능하고 원 request ID를 잃지 않는다.
- 남은 owned 자원: MD pid 5444 실행 중, broker pid 28260, plugin entry `MarvD MCP Final Candidate` 등록.
  P02 여정에서 사용하고, 끝나면 `run_native_host_cases.py teardown --close-md` 후
  `incident_recovery.py retire-registered-candidate`로 정리한다.
- P01에서 실제로 고친 결함: (1) campaign>3 추가 승인 요구 제거, (2) 원장의 과거 uncertain 이력이 새 run의
  campaign을 막던 전역 게이트 → 같은 run 기준으로 한정, (3) 새로 launch한 인스턴스에 job이 없을 때
  teardown이 `NATIVE_OWNERSHIP_UNKNOWN`/OperationalError로 닫히지 못하던 문제(무 job 한정 허용, job이
  기록되면 다시 거부), (4) 패키지 파일 존재로 실행 모드를 고르던 `ledger()` 분리.

## P02 — 실제 fixture create 실행 결과와 현재 막힌 지점 (진행 중)

여정 A를 소유 후보 `mdfc-r3g-3dff1aa`에서 실제로 실행했다.

- 준비: driver `prepare` 단계가 owned fixture(`cdwo-source`)를 authority root에 등록했고, campaign 1·2·3
  (1+1+5 signed scene_info reads)이 모두 `completed`로 통과했다.
- `fixture-create-saved` 실제 실행: job `d2a4a8db-fe6d-49f1-bad6-82532357a3e0`이 **30개 native request**를
  발행했고 그중 **29개가 원 서명 receipt**(`api_outcome=success`, 다수 `effect_state=applied` — 패턴 생성·이름
  지정·원단 단계)를 받았다. 마지막 1개(`f47235c0…`, `workflow.list_patterns` 읽기)는 plugin queue에 소비되지
  않은 채 남아 job은 `unknown`으로 끝났다(클라이언트 관측자 예산 초과, broker는 계속 실행).
- 정산: 미진입 읽기 1건을 기존 정산 façade로 회수(`ISSUED_REVOKED`, native_calls=0, future_entry_blocked=true)했고,
  같은 job의 30개 request 전부를 `settle-original --original-action mdfc-r3g-3dff1aa:fixture-create-saved`로
  연결했다 → 원장 action `requests=30 settled=30 resolved=True`.
- 이번에 실제로 고친 결함:
  1. `fixture-create-saved`가 mutation 정책이 요구하는 `owned_fixture_ref`/`execution_policy_id`를 보내지 않아
     policy 단계에서 거부되던 문제.
  2. native admission이 문서·tooling까지 byte 비교해 문서 한 줄만 바뀌어도 reseal을 요구하던 문제 → 실행 입력을
     `src/`·`plugin/`·lock으로 한정하고, 봉인된 non-runtime 입력은 build snapshot에서 읽는다.
  3. 발행됐지만 진입하지 않은 요청을 exact `scene_info`만 회수할 수 있던 제한 → 봉인 binding이
     `effects=['scene_read']`인 workflow면 회수 가능(mutation은 계속 거부).
- 현재 남은 실제 상태: fixture create가 stage boundary(SAVED)를 만들지 못해 저장 파일이 없고, 인스턴스의
  document trust가 `unknown`이라 정상 종료(teardown)가 거부된다. 또한 정산 수정은 runtime 변경이므로 r3g
  후보에는 더 이상 native read를 붙일 수 없다(새 후보 필요).

## 남은 실제 기능 (필수 16개 도메인, `data/SCOPE.csv`)

| 단계 | 남은 실제 결과 | 관련 도메인 |
|---|---|---|
| P01 | 현재 소유 인스턴스·설치본 일치 확인, 기본 stdio와 MD read 실제 응답 | inspection, recovery |
| P02 | 생성·편집·저장·분리·재개·기본 export 한 실제 여정 | planning, pattern, sewing, fabric, arrangement, export, image_pattern |
| P03 | FBX 모션 로딩과 로드된 결과를 구별하는 실제 관측기(`motion_observer=None` 제거) | animation |
| P04 | solver 실행·중간 관측·정지·cache, recording 시간축 | simulation, animation, arrangement |
| P05 | trim·graphic·stitch·retopology, 형식별 export/consumer 도구 표면 | trim, graphic, stitch, retopology, export, external_integrations |
| P06 | 같은 최종 후보 전체 회귀·설치·복원·이동 재설치·납품과 READY/NOT_READY 사실 보고 | installation, 전 범위 |

## 바로 다음 동작

1. r3g 인스턴스의 중단된 fixture create를 기존 raw checkpoint 복구 경로(`owned_fixture_preparation`
   checkpoint → `raw_checkpoint_only` 복원, 신규 job)로 정리해 문서 trust를 확립한 뒤 정상 종료·등록 해제한다.
## 현재 남은 blocker: 이 호스트의 MD UIA provider가 사라진다 (실측 진단)

bootstrap 실패 3건(r3h/r3i/r3j)의 공통 원인을 최소 실험으로 확인했다. 평범하게 launch한 MD 창은 처음
`ElementFromHandle`이 1.69초에 성공했지만, 곧 같은 hwnd에 대해 계속
`COMError -2147220991`(= `UIA_E_ELEMENTNOTAVAILABLE`, 0x80040201)만 돌아왔다: 90초 동안 5초 간격 18회 모두 실패.
UIA element가 아예 없으니 클릭 경로의 `wait_until_passes`는 예산을 다 쓰고 `UI_WORKER_TIMEOUT`이 되고,
예산을 8초→25초로 늘려도(커밋 `40f47d3`) 결과가 같다(worker trace가 owner_wrapper/포커스 단계에서 멈춤).

이번 턴에 제품 쪽에서 실제로 고친 것(모두 커밋):
- bootstrap 전에 소유 창이 UIA-resolvable 해질 때까지 bounded/read-only로 기다린다(`_await_owned_window_ready`).
- bootstrap receipt가 없는(플러그인 세션이 시작될 수 없어 우리 문서 변경이 존재할 수 없는) launch-only
  인스턴스: 정상 close를 먼저 시도·관측하고, 그래도 종료하지 않으면 그 launch process만 종료하며 영수증에 기록한다.
- 저장 prompt는 관측만(bounded daemon thread), dialog 응답은 계속 하지 않는다.
- close 판정: 모든 request가 receipted(알려진 효과)/revoked면 문서 trust가 unknown이어도 닫을 수 있고,
  정산되지 않은 non-read job이 있으면 계속 거부한다.

### 후속 실측 (접근성 클라이언트를 계속 붙여 둬도 살아나지 않는다)

MD를 새로 띄우면서 **하나의 UIA 클라이언트를 프로세스 수명 동안 계속 참조**해 두고 5초 간격으로 관측했다:
창이 뜬 1.5초에는 element가 있었고(그 시점에도 `MenuBar`는 0개), 9.3초부터 79.3초까지 15회 연속
`UIA_E_ELEMENTNOTAVAILABLE`이었다. 즉 이 세션의 MD는 시작 직후 몇 초 동안만 접근성을 노출하고 이후에는
완전히 사라진다. 클릭 경로가 메뉴를 걸어야 하므로 UIA 기반 plugin entry 클릭 자체가 이 상태에서는 불가능하다.

**필요한 호스트 새로 고침:** Windows 세션 로그오프/재부팅(또는 MD 복구 설치)으로 접근성 상태를 초기화해야 한다.
그 전까지 native 작업(새 후보 launch→bootstrap→여정)은 진행할 수 없다. 제품은 이제 이 상태를 즉시
`UI_PROVIDER_UNAVAILABLE`로 보고하고 예산을 태우지 않는다(커밋 `17f6784`). 현재 이 호스트의 MD 프로세스는
모두 정리되어 있고 plugin 등록도 사용자 원래 2개만 남아 있다.

### 세 번째 배제 실험 (2026-09-27 22:1x)

`QT_ACCESSIBILITY=1`을 설정해 MD를 launch해도 결과는 동일했다: 창이 뜬 1.5초에는 element가 있었고
(MenuBar 0개), 9.3초부터 79.3초까지 16회 연속 `UIA_E_ELEMENTNOTAVAILABLE`. 즉 클라이언트 유지, 예산 증가,
Qt 접근성 강제 — 셋 다 이 세션에는 효과가 없다. 남은 조치는 Windows 세션 새로 고침뿐이며, 그 뒤 위 재개 순서를
그대로 실행하면 된다. (호스트는 다시 정리됨: MD 프로세스 0개.)

### 재부팅 후 재측정 (2026-09-27 22:34 재부팅, 22:35~22:50)

호스트를 재부팅한 뒤 같은 흐름을 다시 실행했다. 결과: **재부팅으로도 해소되지 않는다.**
```
- r3k 시도: launch 직후 소유 창에 UIA element가 없어 새 fail-fast 가드가 `UI_PROVIDER_UNAVAILABLE`
  (detail `OWNED_WINDOW_NOT_READY:COMError`)로 즉시 종료.
- r3l 시도(클릭을 창 준비 즉시로 앞당긴 수정 `5b1c3cf`): worker가 identity→owner→wrapper→input_lock→focus까지
  도달(2.4초)한 뒤 메뉴 walk 단계에서 25초 예산을 다 쓰고 `UI_WORKER_TIMEOUT`, 영수증 45초 대기 후에도
  bootstrap receipt 없음 → `BOOTSTRAP_NOT_VERIFIED`.
- 독립 실측: MD 창이 뜨고 **아무 UIA 접촉 없이** 12초 뒤 이 프로세스에서 처음 attach → `UIA_E_ELEMENTNOTAVAILABLE`.
  또 다른 인스턴스는 창이 뜬 지 8분 뒤에도 UIA 호출이 응답하지 않아 조회가 hang.
```
따라서 실패 원인은 우리 코드(접촉/예산/순서)가 아니라 **이 호스트 MD의 접근성(UIA provider) 자체**이며,
재부팅으로도 복구되지 않는다. 남은 사용자 조치: Marvelous Designer 복구 설치/재설치, Windows 접근성 스택 점검,
또는 실제 화면 읽기 프로그램(Narrator 등)을 켠 상태에서 접근성이 살아나는지 확인. 회복되면 위 재개 순서를
그대로 실행하면 된다(현재 호스트는 정리됨: MD 0개, plugin 등록은 사용자 원래 2개).

### 정정 — 원인은 "조기 UIA 접촉"이었다 (2026-09-27 22:4x)

사용자가 직접 띄운 MD 인스턴스(pid 9928, 22:46:51)를 **읽기만** 관측한 결과, UIA가 25초 이상 안정적으로
유지됐고 `.MVTitleBar` group도 1개 있었다(클릭 경로가 쓰는 fallback root). 반면 우리가 launch한 인스턴스들은
창이 뜬 1.5초에 우리가(내가 추가한 `_await_owned_window_ready` 준비 대기가) 먼저 UIA를 건드렸고, 그 뒤
provider가 죽어 9초 이후 전부 실패했다. 성공한 4회(r3b/r3d/r3e/r3g)는 이 준비 대기가 **없던** 코드였다.

즉 원인은 호스트가 아니라 **내가 넣은 조기 UIA 접촉**이다. 수정(커밋 `c09c97c`): 드라이버는 클릭 전에
UIA를 전혀 읽지 않고(대기 helper 삭제), 원래 성공 경로처럼 6초 settle → Win32 focus → 2초 → 첫 UIA 접촉은
worker의 클릭 자체가 하도록 되돌렸다. worker 예산 25초는 유지.

**다음 동작(확인 실행):** 사용자의 MD 창이 닫혀 있는 상태에서 새 후보(r3m)를 seal→install→launch→bootstrap으로
실행해 bootstrap이 `ready`가 되는지 확인한다(preflight는 실행 중인 MD가 있으면 launch를 거부한다).

**재개 시 실행 순서(호스트 새로 고침 후):**
1. `incident_recovery.py prepare-candidate --repo <fc> --candidate-root D:\mdfc-r3k-<head> --run-root <같은>/native/runs/<같은> --runtime-manifest D:\MarvD\artifacts\full-completion-20260927-r2\CURRENT_RUNTIME_fd5a4a8.json --md-exe "C:\Program Files\Marvelous Designer Personal\MarvelousDesigner_Personal.exe" --environment-root D:\MarvD-full-environments --source-registry D:\MarvD\artifacts\full-completion-20260927-r3\SOURCE_RUN_REGISTRY.json --run-id <같은>`
2. driver `prepare` 단계(owned fixture 등록) → `probe --campaign 1..3` → `fixture-create-saved` → `fixture-resume`.

## 이번 턴에 진행한 독립 작업

P03의 관측기 선행조건을 코드로 고정했다: motion profile이 `motion_loaded_v1`을 이름으로 갖고,
`load_motion`이 writer/checkpoint/import **이전에** registry에서 관측기와 그 `required_bindings`를 확인하며,
없으면 `MOTION_OBSERVER_UNAVAILABLE`/`MOTION_OBSERVER_BINDINGS_MISSING` 구성 오류로 거부한다(테스트 있음).
남은 P03 본작업은 그 이름으로 등록될 실제 관측기 구현이다(설치 runtime의 getter/export로 clip·skeleton·timebase를
관측하고 `LoadedMotionObservation` 의미 비교를 채운다) — 실 인스턴스가 필요하다.

## 그 다음 동작

1. (MD가 닫히면) HEAD에서 새 후보를 seal해 여정 A를 처음부터 끝까지 실행한다:
   2-pattern 생성·이름/치수 확인 → 서로 다른 원단 지정 → 계획 compile/seal/apply → 자체 파일 save copy →
   제출자 프로세스 종료 → raw reopen 관측 → 원단 sidecar 보충 → MD OBJ export를 consumer에서 재개방 대조.
2. 그 인스턴스에서 P03 관측기 구현·등록과 P04 기록/캐시 관측을 이어간다.

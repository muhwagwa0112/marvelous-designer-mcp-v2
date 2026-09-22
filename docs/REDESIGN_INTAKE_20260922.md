# Loop-Recovery 재설계 인테이크 (2026-09-22)

출처: `C:/Users/lufth/Downloads/Marvelous_Designer_MCP_Loop_Recovery_Redesign_20260922.zip`
(MD_MCP_Loop_Recovery_Redesign_20260922, 13개 파일 — 로컬 전개 `artifacts/redesign-20260922/`)
기준: `codex/md-mcp-work-order-20260921` @ `1b5368647106daefa167736482e165a2f5eb7090`, 패키지 성격은 **개선 설계·작업 지시**(제품 패치 아님).

## 1. 패키지가 요구하는 방향

- 제작 기능은 버리지 않고 **실행 구조만 교체**한다: 짧게 사는 프로브/MCP 호출에 작업 소유권을 맡기고, 소유자가 사라지면 복구 토큰도 잃는 현 구조를 없앤다.
- 핵심 요소: **상주 broker**, **native fence + orphan adoption/recovery**, **순수 control plane**, **유한(finite) bootstrap**, **의존성 기반 증거 적용성**(전체 배포 해시를 적용성의 유일 기준으로 쓰지 않음).
- 이전 WP06/WP15와 충돌하면 새 결정으로 이행하되, 이전 문서·테스트·증거는 삭제하지 않고 `05_IMPLEMENTATION_TASKS.json`의 매핑으로 승계한다.

## 2. 금지/주의 (패키지 00·07)

- DB `writers`/`requests` 행 임의 삭제, TTL만으로 미확정 요청 해제 금지.
- 새 profile 이름·state root·배포 생성으로 이전 고착을 은폐 금지(운용 방식도 함께 바꿔야 함).
- 92개 사례 전수 재실행·증거 숫자 늘리기를 기능 진전으로 취급 금지. 이 패키지의 구조 검사 결과를 제품 테스트 통과로 기록 금지.
- 원본 의상/사용자 설정을 바꾸는 실앱 테스트, 자동 MD 종료, 운영 cutover 금지. hard reset/clean/임의 checkout 금지.
- 반복 방지: 동일 error code + MD build + broker/kernel/contract hash + fixture hash + phase가 두 번 실패하고 새 정보가 없으면 자동 반복 정지. 다음 동작은 “새 증거 수집 / 구현 변경 / 전제 준비 / 사용자 결정” 중 하나여야 한다. 새 job UUID·profile 표시명·배포 디렉터리명은 조건 변화가 아니다.
- push는 사용자가 해당 구현 세션에서 요청할 때만 수행.

## 3. 작업 분해 (05_IMPLEMENTATION_TASKS.json)

| ID | 범위(요약) | 선행 |
|---|---|---|
| R0 | 사건 재현·기록과 기준선 수집 | — |
| R1 | 상주 broker + 기존 MCP/CLI 연결 | R0 |
| R2 | native fence·orphan adoption·복구 | R1 |
| R3 | bootstrap 유한화·커널/도메인 분리 | R2 |
| R4 | 증거 provenance·의존성 기반 적용성 재구성 | R0 |
| R5 | 기존 편집 workflow와 broker·복구·fencing 연결 | R2, R3 |
| R6 | 장기 작업 한계·fixture·재시작 후 작업 승계 | R5 |
| R7 | 기존 환경 부분집합으로 단계 전환 | R4, R5 |

## 4. 현재 저장소와의 대응(출발점)

- **이미 있는 것**: v3 IPC/queue·instance writer/journal(`src/marvd_mcp/state/`, `ipc_v3.py`, `native_runtime.py`), 승인/prepared action, evidence store와 게이트(`evidence.py`의 identity 규칙), 오프라인/윈도우/패키지 기록기, 자동 부트스트랩 스크립트(`scripts/md_v3_autostart.py`), WP14 reviewed UI 경로(reviewed menu/control/pointer/dialog).
- **없는 것(이번 설계의 핵심)**: 상주 broker 프로세스, fence 토큰을 통한 orphan adoption, bootstrap의 유한화(현재는 수동 트리거+재시도 루프), 배포 해시와 무관한 의존성 기반 증거 적용성.
- **이번 세션에서 실제로 관측한 고착 사례**(R0 입력): ① 프로브 강제 종료 → writer lease 잔류 → `INSTANCE_BUSY`로 해당 인스턴스 영구 차단, ② 감시기 `INTENT_STILL_LIVE` 반복(트리거가 소비되지 않아 같은 intent로 재시도), ③ `live_outline_recipe_v3.py`가 `phase=checkpoint`에서 정지(MCP 인-프로세스 세션 단계, journal 요청 0건).

## 5. 진행 상태 (2026-09-22)

| ID | 상태 | 기록 |
|---|---|---|
| R0 | 완료 | `docs/LOOP_RECOVERY_AUTHORITY.md`, `docs/incidents/20260922T114447Z-e2592177/` |
| R1 | 완료(로컬 실측) | `docs/R1_BROKER_PROGRESS.md`, `docs/verification/R1_BROKER_LIFETIME_20260922.md` |
| R2 | 코드+오프라인 실측 완료, MD fixture 판정 남음 | `docs/R2_RECOVERY_PROGRESS.md`, `docs/verification/recovery-qualification-20260922T120514Z.json` |
| R3 | 완료(라이브 bootstrap/알림/시작프로그램 확인) | `docs/R3_BOOTSTRAP_PROGRESS.md` |
| R4 | 완료(오프라인) | `docs/R4_APPLICABILITY_PROGRESS.md`, `docs/verification/applicability-now-20260922.json` |
| R5 | 코드+오프라인 완료, live 편집 단면은 정지 유지 | `docs/R5_WORKFLOW_PROGRESS.md`, `docs/R5_LIVE_EDIT_RUNBOOK.md` |
| R6 | 완료(조건 registry·consumer 실측), U07/U08 전제만 남음 | `docs/R6_OBSERVATION_PROGRESS.md` |
| R7 | 자격 스크립트·사다리 완료, cutover류는 out-of-scope | `docs/R7_QUALIFICATION_PROGRESS.md`, `docs/verification/qualify-release-20260922T123436Z.json` |

주의: R6의 조건 기록은 케이스 판정이 아닙니다. `execution_state`는 `not_run/blocked/failed/verified`
그대로이고, registry는 조건과 범위(`block_scope`)만 기록합니다. 소유자가 `user`인 항목은 설계가 지정한
라이선스/로그인 경계 하나뿐입니다.

## 6. 즉시 다음 단계

1. **R0**: 위 3개 고착 사례를 error code·build·hash·phase 조합으로 정식 기록하고, 재현/비재현 조건을 분리한다(새 증거 수집이 목적).
2. **R1**: 상주 broker 최소 수직 단면을 만들고 기존 MCP/CLI 경로에 연결한다(편집 1건이 broker→도메인→kernel→receipt→status로 끝까지 흐르는지).
3. 이후 R2(orphan adoption) → R3 → R4 → R5 → R6 → R7 순서. 각 단계는 종료 보고에 commit/tree, 수행 명령과 exit code, 확인된 테스트, 미실행 host 항목, 남은 blocker, 다음 단일 작업을 남긴다.

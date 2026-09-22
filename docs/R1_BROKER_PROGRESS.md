# R1 broker 진행 기록 (2026-09-22)

`05_IMPLEMENTATION_TASKS.json` R1(사용자 세션 broker와 얇은 MCP·CLI)의 진행 상황입니다.
실측 근거는 `docs/verification/R1_BROKER_LIFETIME_20260922.md`와
`artifacts/broker-qualification/<utc>/report.json`에 있습니다.

## 완료

1. **durable job store** (`broker/store.py`): SQLite(WAL, busy_timeout) `jobs`/`events`/`meta`,
   submit/status/events/cancel/transition, `claim_next`(BEGIN IMMEDIATE로 원자적 queued→running),
   `claim_epoch`(broker 기동마다 리더십 epoch 증가), 동일 job id 재사용은 `DuplicateJob`으로 거부.
2. **순수 control plane** (`broker/control.py`): store+pathlib만 import(AST로 고정). MD 없이 답한다.
3. **상주 broker** (`broker/service.py`): state root당 1개(파일 lock), `broker.json` 디스크립터(pid/sid/
   session/instance_id/nonce/epoch/pipe), pipe 스레드 + 순차 worker 스레드, `broker.log`.
4. **세션 한정 IPC** (`broker/named_pipe.py`): 길이 prefix 프레임(256 KiB 상한), 현재 SID DACL,
   `PIPE_REJECT_REMOTE_CLIENTS`, peer SID/session 검증, 원격·과대·malformed·nonce mismatch 거부.
5. **얇은 클라이언트·CLI** (`broker/client.py`, `cli.py`): `broker-serve`/`broker-status`/`broker-stop`,
   없으면 detached(`breakaway`) 기동, control op는 살아있는 broker가 있으면 pipe, 없으면 store 직접.
6. **MCP 도구** (`server.py`): `md_broker_submit/status/events/cancel`. submit은 broker에 접수하고
   (없으면 기동), status/events/cancel은 MD·bootstrap·writer claim 없이 답한다. MCP close는 broker를
   종료하거나 join하지 않는다.
7. **실측(LR01/LR10/LR19)**: 클라이언트를 작업 실행 중 kill해도 같은 broker 프로세스가 1회 실행 후
   completed로 남았고, control 20회 p50 21.9 ms/max 24.8 ms, 과대 프레임·stale nonce·재사용 id 거부 확인.
   교차 사용자/세션 peer 거부만 `host_required`로 남겼다.

## 남음(R2에서 이어짐)

1. **native fence·orphan adoption**: `writers.recovery_required=1` 8행과 `unknown` 요청 8건을 지우지 않고,
   broker epoch + OS 프로세스 identity + job/step identity로 근거 기반 복구를 만든다(삭제·TTL 해제 금지).
2. **kernel 측 command fence**: plugin(`plugin/marvd_mcp_v3.py`)이 최소 fence+append-only receipt 계약으로
   축소되고, native 진입 직전 epoch 검증을 같은 OS guard에서 수행한다.
3. **MCP 편집 경로 이관**: 현재 `md_domain_run`은 호출자 프로세스에서 실행된다(R1 경계). R2/R5에서
   broker job으로 옮기고, broker가 workflow DB 단일 writer가 된다.
4. **Windows host 잔여**: 다른 사용자/세션 peer 거부, MD fixture와 함께 하는 LR01 전체 판정,
   abandoned mutex 경로(LR18).

## 경계(현재 주장하지 않는 것)

- broker-crash orphan 복구는 R2 범위다. 지금은 “클라이언트가 죽어도 job 행·이벤트가 남고 같은 broker가
  계속 실행한다”까지만 주장한다.
- broker가 실제로 수행하는 도메인 실행 단면은 `broker.selftest`(비 MD)까지다. MD 편집 작업의 broker 이관은
  R2/R5의 몫이며, 그 전까지 MD 편집은 기존 경로 그대로다.

## 추가 실측 — broker crash 후 재조정 (2026-09-22, 격리 root)

`scripts/verify_broker_crash_recovery.py`가 격리 root(`artifacts/broker-qualification/<utc>/crash`)에서
실제 broker 프로세스 2개로 무결성을 확인했습니다(원본: `docs/verification/broker-crash-recovery-20260922T124523Z.json`).

- epoch 1 broker(pid 33772)가 `broker.selftest`(sleep 8s) job을 `running`으로 만든 뒤 **강제 종료**되었습니다.
- epoch 2 broker(pid 43996)가 기동하면서 그 job을 `unknown` + `LEADER_LOST`로 정산했습니다
  (`reconciled_running` 로그, 이벤트 `submitted → started → leader_lost`).
- `started` 이벤트는 1회뿐이고 3초 대기 후에도 상태가 `unknown` 그대로여서 **재실행되지 않음**을 확인했습니다.
- MD는 사용하지 않았고, 정지 유지 상태의 라이브 배포/문서에는 아무 변화가 없습니다.

## 추가 실측 — 순수 control plane 라이브 읽기 전용 (2026-09-22, LR10)

`scripts/verify_control_plane_readonly.py`가 **라이브 broker root**(`%LOCALAPPDATA%\MarvD\broker`)의
기존 job 2건을 MCP 도구와 같은 경로(`BrokerClient.control`)와 control 모듈 직접 호출로 읽었습니다
(`docs/verification/lr10-control-plane-live-20260922T124640Z.json`).

- 응답 지연: 최대 4.76 ms / 3.97 ms (각 job, status·events 반복 측정).
- `started_broker=false`, 신규 프로세스 0건, `jobs.sqlite3` digest 동일, broker descriptor 동일.
- `cancel`은 쓰기 연산이라 호출하지 않았고, MD/native 호출은 0입니다.

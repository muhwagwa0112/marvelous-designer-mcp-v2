# R1 broker 진행 기록 (2026-09-22)

`05_IMPLEMENTATION_TASKS.json` R1(사용자 세션 broker와 얇은 MCP·CLI)의 진행 상황입니다.

## 완료(이번 단면)

- `src/marvd_mcp/broker/store.py`: **durable job store**. SQLite(WAL, busy_timeout)에 `jobs`/`events` 테이블을 두고
  submit/status/events/cancel/transition을 트랜잭션으로 처리합니다. 작업 수명이 호출자 프로세스가 아니라 저장소에 있습니다.
- `src/marvd_mcp/broker/control.py`: **순수 control plane**. store만 의존하며 `bridge`/`bootstrap`/`session`/`ui_worker`를 import하지 않습니다.
  (테스트가 AST로 import 집합을 고정: `__future__`, `store`, `pathlib`만 허용)
- `src/marvd_mcp/cli.py`: 얇은 CLI(`submit`/`status`/`events`/`cancel`, `--root`로 broker state root 지정).
- `src/marvd_mcp/broker/__init__.py`: 패키지 진입점.
- `tests/test_broker_control_plane.py` (7 passed): 저장소 재개봉 후에도 queued 유지(내구성), cancel 멱등/terminal 무시,
  MD 없이 status/events/cancel 동작 + native 시도 0(LR10 형태), job id 검증, CLI 왕복.

## 남음(R1 계속)

1. **상주 broker 프로세스**: 사용자 interactive 세션당 1개, 단일 startup(named pipe + 현재 SID/logon session ACL). remote pipe·과대 프레임 거부(LR19).
2. **instance별 순차 worker**: 기존 도메인 실행 함수(`domain_services.run_domain`)를 broker worker에서 호출하는 수직 단면.
   클라이언트 executor에 작업을 남기지 않습니다(현재 `md_domain_run`은 호출자 프로세스에서 실행).
3. **얇은 MCP 도구**: `job_submit/status/events/cancel`을 broker 제어 평면에 연결하고, MCP close가 broker 작업을 종료/join하지 않게 합니다.
4. **Windows Job Object 독립 수명 확인**(LR01/LR09/LR19): 클라이언트 종료 후 작업 유지, cancel이 이미 완료된 native를 취소로 보고하지 않음.

## 경계(현재 주장하지 않는 것)

- broker-crash orphan 복구는 R2 범위입니다. 지금은 "클라이언트가 죽어도 job 행과 이벤트가 남는다"까지만 주장합니다.
- status/cancel은 MD가 없어도 응답하지만, 실제 실행(MD 작업)은 아직 기존 `md_domain_run` 경로 그대로입니다.

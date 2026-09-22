# R1 상주 broker 실측 (LR01 / LR10 / LR19, 2026-09-22)

하네스: `scripts/verify_broker_lifetime.py` (격리 state root, MD 미사용, 종료 시 broker 정지)
원본 관측: `artifacts/broker-qualification/20260922T115712Z/report.json`
관측 환경: Windows interactive session 3, Python 3.12.10 (`D:\MarvD-work-order-20260921\.venv`)

## 구현된 경로

| 파일 | 책임 |
|---|---|
| `src/marvd_mcp/broker/store.py` | durable `jobs`/`events`/`meta`, `claim_next`(원자적 queued→running), `claim_epoch` |
| `src/marvd_mcp/broker/control.py` | MD가 없는 순수 control plane (store+pathlib만 import) |
| `src/marvd_mcp/broker/worker.py` | instance별 순차 worker, `default_runner`가 `domain_services.run_domain` 호출, `broker.selftest` 실행기 |
| `src/marvd_mcp/broker/named_pipe.py` | 길이 prefix 프레임, peer SID/session 검증, remote pipe 거부, 과대 프레임 거부 |
| `src/marvd_mcp/broker/service.py` | 상주 프로세스: 단일 인스턴스 lock, `broker.json` 디스크립터(+nonce, epoch), pipe 스레드 + worker 스레드 |
| `src/marvd_mcp/broker/client.py` | 얇은 클라이언트: 탐색 → (없으면) detached 기동 → pipe 요청, `control()` 직접 조회 fallback |
| `src/marvd_mcp/cli.py` | `broker-serve` / `broker-status` / `broker-stop` / `submit` / `status` / `events` / `cancel` / `worker` |
| `src/marvd_mcp/server.py` | MCP `md_broker_submit/status/events/cancel` — broker에 접수, close는 broker를 종료/join하지 않음 |

## 실측 결과

**LR01 (접수 후 클라이언트 프로세스 종료)** — status `measured_local_scope`

- broker pid 46636, epoch 1, pipe `\\.\pipe\marvd-mcp-broker-9b33a6abfbfa6f09`, 기동 flags `breakaway`.
- 자식 클라이언트 pid 39480이 `broker.selftest`(sleep 6초)를 접수 → `running` 확인 후 **강제 kill**.
- 종료 후: job `state=completed`, `started` 이벤트 1회, 결과의 `broker_pid` = 46636 = broker 자신.
- 클라이언트와 broker는 각각 job object에 속한 상태(`client_in_job_object=true`, `broker_in_job_object=true`)였고,
  그 조건에서 클라이언트 사망이 작업 수명을 끊지 않았다.
- 커널이 알려준 broker pid는 디스크립터(46636)이며, launcher가 기록한 pid(36236)는 venv 실행 shim이다.
- 종료: `broker-stop` → `stopped=true`, `broker.json` 제거, 잔류 프로세스 0.

**LR10 (MD 없는 control plane)** — status `measured_local_scope`

- pipe로 `status` 20회: p50 **21.9 ms**, max **24.8 ms**, 모두 응답.
- 경로상 MD/bridge/bootstrap/writer claim 호출 0 (control plane import 집합은 AST 테스트로 고정, MD 진입점 monkeypatch 차단 테스트 존재).

**LR19 (동일 사용자·세션 IPC 제한)** — status `partial`

- `PIPE_REJECT_REMOTE_CLIENTS` 적용(원격 파이프 클라이언트 거부).
- peer SID·session 검증: 불일치 시 `peer_user_mismatch` / `peer_session_mismatch`, identity 조회 실패 시 `peer_identity_unavailable` (단위 테스트).
- 과대 프레임(선언 1 MiB) → `frame_too_large` 즉시 거부, 본문 미독취, handler 미호출.
- stale `nonce` → `instance_nonce_invalid`; 동일 `request_id` 재사용 → `request_identity_reused` (native 0).
- **미측정**: 다른 사용자/다른 logon session의 실제 peer 거부. 두 번째 세션/사용자 준비가 필요해 `host_required`로 남긴다.
  같은 사용자 악성 코드 격리는 주장하지 않는다.

## 테스트

`\.venv\Scripts\python.exe -m pytest tests/test_broker_named_pipe.py tests/test_broker_service.py tests/test_broker_control_plane.py tests/test_broker_worker.py tests/test_server_broker_tools.py -q` → **32 passed**.

전체 스위트(`-q --ignore=tests/test_advanced_runtime.py`) → **612 passed, 3 failed**. 실패 3건은 이번 변경 이전 HEAD
(`ca51ceb`)를 별도 worktree로 꺼내 같은 명령으로 재현한 **기존 실패**다:
`test_engine_guard::test_external_ui_action_requires_confirmation_before_any_ui_call`,
`test_engine_guard::test_goz_runtime_license_precondition_blocks_ui`,
`test_pattern_drafts::test_commit_requires_one_time_confirmation_and_records_checkpoint`.
`tests/test_advanced_runtime.py`는 HEAD에서 수집 실패(`ReviewedMenuExecutor` 이름 불일치, `advanced_runtime.py`에는 `ReviewedUIExecutor`) — 이번 범위 밖 기존 결함.

## 이번 단계에서 주장하지 않는 것

- broker crash orphan 복구, native fence/epoch 강제, kernel 측 command fence → **R2**.
- MCP `md_domain_run`의 실제 MD 작업을 broker 뒤로 옮기는 일 → **R2/R5**. 지금 broker가 실제로 수행하는 편집은 `broker.selftest`(비 MD)까지다.
- MD fixture와 함께 하는 LR01 전체 판정(실제 native 연산 중 클라이언트 종료) → R2 이후.

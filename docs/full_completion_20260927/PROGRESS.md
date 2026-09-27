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

P01: 현재 OS의 소유 MD 프로세스·설치본과 후보 코드의 일치를 확인하고(과거 PID·경로·영수증은 현재 소유권
증거가 아니다), 일치하는 후보에서 `domain.read(workflows=['scene_info'], max_calls=1)` 한 요청을 실행해
원 서명 응답과 job/request/instance를 관측한다. 그 뒤 P02의 저장·분리·재개 여정으로 이동한다.


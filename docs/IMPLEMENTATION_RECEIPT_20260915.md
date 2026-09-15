# Implementation receipt — 2026-09-15

## 대상

- Repository: `muhwagwa0112/marvelous-designer-mcp-v2`
- Base: `a99bb4b25028f2cdcc9ad5c51a5c883c769efb0e`
- Branch: `codex/official-api-hardening-20260915`
- Authority: [OFFICIAL_API_INTEGRATION_PLAN.md](OFFICIAL_API_INTEGRATION_PLAN.md)
- Scope: 기존 v2에 연결되는 첫 보완 코드 + 전체 후속 구현 상세화. 프로덕션 완성 선언 아님.

## 실제 작성·연결한 코드

| 파일 | 실제 변경 |
|---|---|
| plugin/marvd_mcp_dispatcher.py | 문서상 패턴 getter와 필드 오류, ZPRJ 반환/파일 검사, 체크포인트 기존 경로 거부, TypeError 변경 재시도 제거, 요청 파일명/ID 검증, 상태 root env 정렬 |
| src/marvd_mcp/callbacks.py | 고정 callback identity, 원래 토큰/준비 ID 복원, immutable payload 비교, SQLite claim, 중복 제출 차단, 제출/monitor 결과 불명 보존 |
| src/marvd_mcp/server.py | 실제 REST MCP 도구에 prepared 제출 연결, job start/예외 처리, callback 서명/ID·취소 의미 처리, md_edit_plan 등록 |
| src/marvd_mcp/planning.py | rename/fabric/save의 결정적 계획 컴파일, snapshot 참조·인덱스·범위 검사, readback 명세, Windows 경로 문법, 오프라인 CLI |
| src/marvd_mcp/ipc.py | 서명과 요청/기능/route 상관 검사, 선택적 session/protocol 검사, invalid response 격리, 대기 예산, trigger 전달 불명 보존 |
| src/marvd_mcp/jobs.py | 파일별 잠금, 원자적 start, stale terminal overwrite 방지, unknown_outcome 보존, 외부 대기 취소를 관측 취소로 구분 |
| src/marvd_mcp/lock.py | 잠금 획득 실패 시 handle 정리, 유효한 이름/timeout 검사, 테스트용 lock directory 주입 |
| src/marvd_mcp/security.py | 키 최초 생성 직렬화, 확인 저장소별 lock, malformed base64 방어 |
| tests/test_offline_hardening.py | 위 변경의 targeted regression tests |
| examples/offline_edit_request.json | 합성 snapshot 예제. 실제 사용자 파일/의상 데이터가 아님 |

위 실행 경로의 수정과 달리, full Engine 의존성 주입, 전체 API 문서 파서/codec,
v3 protocol, 인스턴스 소유권, 일반 workflow apply, 실제 패턴/재봉 생성·시뮬레이션 통합은
[작업 목록](implementation_tasks.json)에 planned로 남아 있다. 새 파일만 만들어 놓고
해당 전체 설계를 완료했다고 보고하지 않는다.

## 수행한 확인

실행 환경:

- Linux x86_64
- Python 3.13.5
- Pydantic 2.13.4
- pytest 9.0.2
- MD native API, Windows UIA, 실제 FastMCP 서버 실행 환경 없음

명령:

```bash
PYTHONPATH=src python -m pytest tests/test_offline_hardening.py -q
PYTHONPATH=src python -m marvd_mcp.planning examples/offline_edit_request.json
```

최종 targeted test 결과: **55 passed in 0.37s**.
예제 CLI: 정상 종료, 세 단계(rename/fabric/save) 생성, `executable=false`,
`runtime_unprobed` blocker 포함. 현지 파일 저장 또는 native API 실행은 하지 않는다.
수정/참조한 로컬 Python 소스를 Python 3.11 grammar로 AST parse했다. 이것은
Python 3.11 런타임 테스트가 아니며 의존성 호환 검증을 대신하지 않는다.

저장소의 지원 선언은 Python >=3.11,<3.13 및 Pydantic >=2.12,<2.13이다.
이번 도구 환경은 두 범위 밖이므로 위 테스트는 **보조 오프라인 검증**이다.
pyproject 제한을 임의로 넓히지 않았다. 지원 환경의 full suite, Ruff, wheel/sdist,
Windows 설치, 실제 stdio MCP handshake는 이번에 실행하지 않았다.

테스트의 MD 모듈은 명시적인 stub이다. plugin 소스의 최상위 main 호출만 제외하고
실제 함수를 테스트했다. 일부 MCP wrapper는 decorator를 제거한 AST 함수로 wiring을
검사했다. 따라서 전체 server/Engine import·MCP SDK 동작 확인이 아니다.
SQLite 제출 claim과 POSIX 파일 잠금은 실제 로컬 파일/DB로 시험했다.
Windows msvcrt/ACL의 실제 동작은 시험하지 않았다.

## 확인한 중요한 실패 경로

빈/잘못된 프로젝트 반환, 누락·0바이트·다른 출력 파일, 오래된 체크포인트 재사용,
TypeError 후 mutation 재시도, 원단 적용 False/잘못된 반환, getter False,
잘못된 요청 ID의 응답 경로 사용, malformed 요청, 승인 인수 변경,
중복/동시 prepared claim, 제출 이후 예외, 잘못된 timeout, monitor 시작 실패,
unknown job의 상태 보존, 취소/완료 경합, lock timeout handle 정리,
동시 키 생성, 서명은 맞지만 identity가 틀린 응답, trigger 전달 불명,
Windows 상대/장치/예약/ADS/상위이동 경로, 부울 인덱스, 없는 대상, 중복 편집.

## 남은 검증과 알려진 제한

1. 새 서버와 새 dispatcher를 함께 설치해야 한다. 기존 default MCP를 자동 cutover하지 않았다.
2. MARVD_MCP_STATE를 양쪽에서 읽도록 했지만 실행 중인 MD에 서버 환경변수가 전파되지는 않는다.
   공유 sidecar/handshake는 후속 작업이다.
3. ZPRJ의 presence 검증은 재개방 또는 dirty/path 보존 검증이 아니다.
4. 명시적 결과 규칙은 이번에 수정한 함수에 한정된다. 다른 범용 API의 ok는 call-return 수준이다.
5. prepared claim은 같은 logical action의 중복 제출을 방지한다. 새로운 별도 action까지
   전역 중복 제거하거나 remote exactly-once를 보장하지 않는다.
6. submitting 상태의 crash 및 재시작 후 callback monitor 재개는 자동 복구하지 않는다.
   native 요청을 다시 보내는 대신 receipt를 확인해야 한다.
7. IPC 타임아웃 예산을 통합했지만 block된 UI trigger를 강제로 interrupt하는 기능은 없다.
   미확정 작업 뒤 모든 새 mutation을 인스턴스 단위로 차단하는 기능도 아직 없다.
8. 기존 전체 path policy/coverage classification/verification evidence 키는 후속 작업이다.
9. CLI 계획은 대상 인덱스의 최신성, 파일 존재/권한, host runtime 기능을 증명하지 않는다.
10. 의상 품질, 배치, 물리 수렴, 애니메이션, 실제 출력 포맷은 전혀 실앱 평가하지 않았다.

다음 작업은 H02/H03(플랫폼 분리와 공유 설정) 및 H13(지원 환경·격리 fixture의 호스트 gate)다.
이 문서의 55개 테스트 결과를 과거 execution-notes의 실앱 성공 주장에 합산하지 않는다.

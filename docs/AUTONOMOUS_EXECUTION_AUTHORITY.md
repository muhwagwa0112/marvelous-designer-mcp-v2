# 활성 규칙 — MD-MCP-IMPLEMENTATION-FIRST-20260927-r3 (구현 우선)

이 문서의 현재 활성 계약은 사용자 지시 패키지 `MD-MCP-IMPLEMENTATION-FIRST-20260927-r3`(2026-09-27)와
그 `02_SUPERSESSION.md`다. 기준 커밋 `34e8024faf653e9ac34c7796016aec0849e11b83`, 작업 브랜치는
`codex/md-mcp-full-completion-20260927`. 아래 "MD-MCP-FULL-COMPLETION-20260927-r2" 계약과 그 이전의
권위·종결 기록은 역사 자료로 보존하며 현재 실행 권한을 확대하지 않는다.

이번 지시로 **제품 완성의 선행조건에서 제거**된 것:

- 외부 감독 서비스, 구현자 분리 계정, 최종 승인 HMAC, 일회용 nonce, goal/stop hook.
- 수정 횟수·실험 예산 소진 시 사용자 추가 승인을 요구하는 절차. 숫자 상한은 실패 진단의 전환 신호이며
  제품 개발 권한의 소진이 아니다.
- 테스트 준비 데이터·import·환경 전달 보수에 대한 외부 승인 또는 AST 동일성 증명.
- 기존 실행에 새 preflight가 없다는 이유로 신규 개발 전체를 중지하는 절차.
- 실측·보정 없이 지정한 물리·quad 수치(5/20mm/s, 3/10mm, quad≥0.9 등)를 불변 게이트로 쓰는 규칙.
- 외부 controller가 연결되지 않았다는 이유로 로컬 납품과 READY 계산을 막는 규칙.

그대로 **유지**되는 것(폐기 대상 아님):

- MD command/permit/receipt 서명, 원본 요청 ID, 원시 응답·실패 bytes 보존.
- entry CAS, fencing, 소유권 확인, 경로 제한, 중복 submit 방지.
- 중복 전송·파일 변조·native 권한·소유권 검사 테스트.

제품 준비 상태는 `READY`/`NOT_READY`로 사실만 보고한다. package/checkpoint 성공, 관리 도구 집계,
외부 attestation은 제품 READY의 근거가 아니다. `--force-pass`나 수동 trusted/approved flag로 READY를
만들지 않는다. 원격 push·main 병합·기본 MCP 전환·사용자 원본 변경은 별도 명시 승인이 필요하다.

남은 실제 기능과 바로 다음 동작은 `docs/full_completion_20260927/PROGRESS.md` 한 곳에 기록한다.
`docs/full_completion_20260927/work-order/`는 사용자 제공 과거 패키지의 변경 없는 역사 사본이다.

---

# MD-MCP-FULL-COMPLETION-20260927-r2 완료 권위

현재 계약은 `MD-MCP-FULL-COMPLETION-20260927-r2`의 ROOT_CONTRACT,
REQUIREMENTS_LOCK 및 spec03/04/05/11/12, C00/C11입니다. 기준 커밋은
`709cc41f427513a9944178ffa561b624eb8299c3`, 구현 브랜치는
`codex/md-mcp-full-completion-20260927`입니다. 현재 사용자 지시가 실행 범위를 결정합니다.
아래 2026-09-22~26 기록의 권한·중단·종결 규칙은 현재 실행 권한을 확대하지 않습니다.
F00~F09, RW60, FC64, 전체 필수 surface의 이력은 보존하며 최신 고정 분모를 대체하지 않습니다.
원격 push/main merge/default cutover는 이 문서로 승인되지 않습니다.

과거 [LATEST_DELIVERY](../artifacts/md-mcp-final-20260926/LATEST_DELIVERY.md)는
역사적 로컬 납품 포인터이며 현재 후보의 승인 증거가 아닙니다.

## 현재 완료 경로

- `final_closeout.py checkpoint`는 중간 보존입니다. 기존 `package` action도 같은 경로입니다.
  `FINAL_REPORT.json`이라는 호환 파일명은 유지하지만 `artifact_kind=checkpoint`,
  `goal_status=ACTIVE`, 최상위 및 axes의 `product_ready=false`로 기록합니다.
  ZIP은 `.checkpoint.zip`으로 끝나고 정상 패키징 후에도 NOT_READY exit 2입니다.
- `evaluate_closeout()`는 수정하지 않습니다. 원래 결과를 `legacy_closeout_diagnostic`에
  보존하며 보고서 gate는 완료 권한이 없습니다. 과거 helper는 별도의
  `LEGACY_DIAGNOSTIC_REPORT.json`을 검사합니다. 그 안의 legacy axes/gate 및 helper exit 0도
  진단 결과일 뿐입니다. helper 오류는 그대로 실패로 남깁니다.
- `release`는 체크포인트를 만들거나 qualify를 자동 실행하지 않습니다. 완성된 제출과
  원시 증거 경로를 외부 감독자에게 전달하는 별도 경로입니다. package/helper/전달 성공으로
  상위 완료를 설정하지 않습니다. 실제 COMPLETE는 보호된 외부 guard와 nonce 소비 이후
  외부 감독자만 발행합니다.

## 외부 release 연결 계약 v1

명령 입력은 다음과 같습니다. 아래 명령의 실행을 기록한 것은 아닙니다.

```text
python -B scripts/final_closeout.py release --output-root <dispatch-receipts> --submission <FINAL_SUBMISSION.json> --evidence-root <raw-evidence-root>
```

기본 CLI에는 외부 연결이 설치돼 있지 않습니다. 이 경우 ACTIVE/false,
WAIT_EXTERNAL, `EXTERNAL_CONTROLLER_NOT_CONNECTED`, exit 3을 기록합니다.
컨트롤러 경로·키·승인 JSON·force-pass를 받는 CLI option은 없습니다.

실제 외부 감독자의 보호된 bootstrap이 Python 진입점
`scripts.final_closeout.main(argv, release_controller=controller, authorize_controller=authorizer)`를
호출해야 합니다. 연결 타입은 `scripts/closeout_release.py`에 한정합니다.

1. `ReleaseRequest`는 immutable 값이며 protocol, request_id, contract_id,
   submission 절대 경로, **파일 bytes SHA-256**, evidence_root 절대 경로를 전달합니다.
   파일 SHA는 guard의 canonical JSON digest와 다릅니다. request_id는 추적 ID이며 승인 nonce가 아닙니다.
2. 외부 `authorizer(controller, request)`는 보호된 감독 설정으로 실제 컨트롤러의 신원·신뢰·
   해당 요청의 사용자 승인 범위를 확인해야 합니다. 리터럴 `True`만 전달을 허용합니다.
   누락·거부·PermissionError는 UNTRUSTED_OR_UNAPPROVED/exit 3입니다. 제출 JSON의
   trusted/approved 주장이나 컨트롤러 자신의 주장만 확인하는 authorizer는 이 계약을 충족하지 않습니다.
3. 승인된 `controller.dispatch_release(request)`를 한 번 호출합니다. 외부 구현은 경로에 접근 가능한
   호스트에서 요청 bytes hash를 다시 확인하고 고정된 immutable 증거 snapshot에 결합해야 합니다.
   네트워크 전달이 필요하면 별도 승인된 외부 구현이 담당합니다. 자동 업로드는 없습니다.
4. 반환값은 비어 있지 않은 tracking ID 문자열뿐입니다. dict/approval JSON은 거부합니다.
   정상 전달도 `DISPATCHED_AWAIT_EXTERNAL_GUARD_AND_NONCE_CONSUMPTION`, ACTIVE/false, exit 3입니다.
   요청 시작 후 예외는 HOLD_UNCERTAIN/exit 4로 기록합니다. 동일 request_id의 외부 상태를 먼저
   정산해야 하며 자동 재시도는 없습니다. 입력·authorizer 내부 오류도 exit 4이며 오류를 보존합니다.
5. 외부 감독자는 고정 계약·전체 요구·scope·검증기 code pin·원시 서명 및 의미 검증·독립 결함 registry,
   짧은 attestation 수명·nonce의 원자적 단회 소비를 책임집니다. 보호된 key로 패키지의 변경하지 않은
   completion_guard를 실행하고 그 실제 결과로 상위 목표를 갱신합니다. 구조 통과 exit 3이나 거부 exit 2는
   완료가 아닙니다. 이 클라이언트는 key를 읽거나 attestation을 만들거나 외부 결과를 자체 승인하지 않습니다.

이 주입 API는 통합 경계이지 같은 계정 안의 변조 방지 장치가 아닙니다. Python 호출자가 임의의
authorizer를 주입할 수 있는 환경을 보호된 감독 환경이라고 주장하지 않습니다. 실제 외부 identity·
승인·권한 분리가 없는 연결은 사용하면 안 됩니다. 임의 JSON만으로 승인하는 내장 fallback은 없습니다.

## 현재 독립 검토와 남은 통합

사용자가 선택한 reviewer는 **push 후 인앱 ChatGPT Pro 소스 검토**입니다. 검토 선택은
검토 실행·통과·원시 native 검증·보호된 HMAC 서명자 또는 goal hook 설치를 뜻하지 않습니다.
현재 외부 보호 signer/hook 연결은 확립되지 않았습니다. 따라서 실제 release 승인은 대기 상태입니다.

lead가 소유한 고정 source registry, authority pins, additive CONTROLLER_SCOPE,
GOAL_PROGRESS 및 실제 hook 증거는 이 패처가 생성·승인하지 않습니다. 외부 bootstrap/controller/
authorizer의 실제 연결, 독립 의미 검증, key 분리, nonce registry, guard 실행과 상위 완료 갱신이
남은 통합 사항입니다. `verify-candidate`와 runtime/검증 배선 역시 lead 소유 범위입니다.
체크포인트의 기존 로컬 readback 및 historical helper 동작은 유지되지만 이번 구현 작업에서
패키징·검사·실앱·설치·DB 작업·커밋·push는 실행하지 않습니다.

## 아래는 과거 권위와 결과 기록

현재 요구 및 실행 권한과 충돌하면 위 계약과 현재 사용자 지시를 따릅니다.

# CDWO-20260922-r1 자율 실행 권위 (2026-09-22, 역사 기록)

> F09의 현재 납품 결과는 [LATEST_DELIVERY](../artifacts/md-mcp-final-20260926/LATEST_DELIVERY.md)가 연결하는
> source/runtime manifest, 실제 실행 결과와 최종 JSON/MD를 따릅니다. 설치·rollback은 같은 납품의 `INSTALL.md`를 따릅니다.
> 생성된 결과 문서는 실행 권한을 확대하지 않습니다. 원래 요구 범위와 아래 변경 금지 사항은 그대로 유지됩니다.

> 2026-09-26 현재 범위는 `MD-MCP-FINAL-CLOSEOUT-20260926-r1`입니다.
> [현재 README](../README.md)와 `final_closeout_20260926/data/DECISIONS.json`을 따릅니다.
> F00~F09와 원래 전체 suite·RW60·FC64·전체 필수 surface가 이번 요청 범위입니다.
> 원격 push/main merge/default cutover/기존 사용자 문서 및 plugin 교체는 제외됩니다.
> 아래 종결 보고는 역사 기록이며 현재 후보의 검증 근거가 아닙니다.

## 이전 2026-09-26 delivery03 결과 안내 — 역사 기록

> 2026-09-26 F09의 당시 결과는 [로컬 납품 보고](../artifacts/md-mcp-final-20260926/f09-local-delivery-20260926-03/FINAL_REPORT.md)입니다.
> product_ready=false; dimension 구현을 포함한 새 source/wheel과 과거 native 실패의 source를 구분합니다.
> 이 납품은 기존 원본 증거를 보존하며 최종 full suite/native 성공을 주장하지 않습니다.

## 이전 2026-09-22 권위와 종결 기록

이 문서는 `MD-MCP-CDWO-20260922-r1` 패키지 실행의 현재 권위입니다. 기준 커밋
`228a3a26272d46e2729875b3202eb9f8222e0587`, 후보 브랜치 `codex/md-mcp-closed-decisions-20260922`,
산출물 root `artifacts/cdwo-20260922-r1/<run-id>`.

## 0. 종결 상태 (2026-09-23)

N00→N11을 로컬 브랜치에서 순서대로 구현했습니다. code/offline gate는 실제 수행(전체 suite 841 passed,
2026-09-23)했고, host gate는 이 호스트의 MD가 사용자 소유(pid 16860)뿐이라 own 인스턴스를 만들 수 없어
NOT_RUN_PROTECTED_STATE로 종결했습니다. 사용자 MD는 관측만 했고 kill/reopen/mutation은 0회입니다.
종결 영수증·gate 상태·residual은 docs/CLOSED_DECISIONS_IMPLEMENTATION_RECEIPT.md,
docs/CLOSED_DECISIONS_VERIFICATION.json, docs/CLOSED_DECISIONS_RESIDUALS.json에 기록했습니다.
원격 push·main 병합·운영 cutover·기본 MCP 전환·기존 plugin 교체는 수행하지 않았습니다(production=not_touched).

## 1. 권위 순서

1. 이번 사용자 요청과 이 패키지의 고정 범위(00_START_HERE, 02_EXECUTION_AUTHORITY, `data/DECISIONS.json`,
   `data/DEFAULTS.json`, `data/RESOLUTION_MATRIX.json`).
2. 저장소의 과거 문서·R0/R7 진행 기록·이전 ZIP은 **보존할 자료**입니다. 그 안의 '사용자 결정',
   '재개 요청', '준비되면 진행' 규칙은 이번 작업의 전역 지침으로 상속하지 않습니다.
3. 서비스·도구의 상위 안전/승인 규칙은 그대로 준수합니다(우회하지 않음).

역사 기록은 삭제하지 않습니다. 충돌하는 기존 문서 상단에는 이 문서로 향하는 superseded 링크만 추가합니다.

## 2. 이번 구현에 포함

- 코드·테스트·명세·lockfile 변경, 격리 venv, 자체 fixture 생성, read-only 호스트 발견.
- 단일 사용자 임시 candidate broker, **기존 작업과 분리됨이 확인된** 신규 MD 인스턴스에서의 shadow 검증.
- 새 폴더 출력, 작업 소유 프로세스의 정상 종료, 로컬 feature branch 커밋, patch/ZIP 생성.

## 3. 이번 구현에서 제외 — 질문하지 않고 미실행

기본 MCP cutover, main 병합, force-push, 기존 운영 plugin 교체·삭제, 기존 producer 강제 중단,
기존 MD 프로세스 kill, 사용자 원본/열린 작업 문서 저장·새로열기·수정, 자격증명 입력·라이선스 활성화,
로그인/결제/약관 동의, 유료 구매, 외부 업로드·게시, 시스템 전역 Python·레지스트리·방화벽 변경, 원격 push.
`production=not_touched`를 유지합니다.

## 4. 네 가지 실행 결과 축

| 축 | 값 |
|---|---|
| implementation | `implemented` / `incomplete` |
| verification | `passed` / `failed` / `not_run_environment` / `not_run_auth` / `not_run_protected_state` / `inconclusive` |
| delivery | `packaged` / `packaging_failed` |
| production | `not_touched` |

host 시험을 못 했다고 코드 작성이 불가능한 것이 아니고, 코드가 있다고 실앱 통과로 승격되지 않습니다.
`completed=true` 같은 단일 값으로 네 축을 덮지 않습니다(`docs/CLOSED_DECISIONS_RESIDUALS.json` 참조).

## 5. 예외는 닫힌 절차로 처리한다

관측 → `RESOLUTION_MATRIX.json` 정확한 code 선택 → 지정된 자동 조치 → 유한한 결과 확인 → task 결과 기록.
`route_work_order_exception()`이 그 조회를 수행하며, 모든 route는 `ask_user=false`입니다.
`waiting_user` / `needs_prerequisite` / `operator_ask` / `requires_user_decision` / `wait_for_user`는
제어 상태로 쓰지 않습니다(`workorder.outcomes.validate_control_state`가 거부).

미기재 오류는 `UNCLASSIFIED_FAILURE`: 원인·직전 상태·artifact를 보존하고 offline에서 최소 재현 → 같은 원인
수정 2회, regression 3회 이내. 해결되지 않으면 해당 모듈과 dependent live 시험을 INCOMPLETE/NOT_RUN으로
정확히 기록하고 다른 모듈 구현과 최종 패키징을 끝냅니다. 불확실성을 성공으로 바꾸지 않습니다.

## 6. 기존 잠정 복구의 처리

`docs/RESOLUTION_REVIEW_20260922.md`의 원본은 유지하고 CDWO 검토 기록을 append했습니다.
그 사건은 `proof_status=insufficient_legacy_evidence`로 표시되어 **새 native 자격·trusted 판정 근거에서
제외**됩니다. 에이전트가 생성한 UUID는 새 권한이 아니며, legacy unknown은 `LEGACY_QUARANTINED`로 봉인합니다.
이 제외는 이미 확정된 결정이므로 유효/무효를 다시 묻지 않습니다.

## 7. 호스트 부족 시 종결 코드

- 기존 MD가 실행 중이고 분리된 candidate가 없으면: `NOT_RUN_PROTECTED_STATE`(host 단계만 종료).
- 로그인·라이선스·UAC·보안 대화상자: `NOT_RUN_AUTH`(자동 입력 금지).
- shadow registry 충돌/권한 부족: `NOT_RUN_HOST_REGISTRY`(관리자 권한 요청 없음).
- broker 수명 독립 실패: `NOT_RUN_LIFETIME_ISOLATION`(native 장기 시험만 종료).
어느 경우에도 v4 코드·통합 테스트·fixture generator·패키지 빌드는 중단하지 않습니다.

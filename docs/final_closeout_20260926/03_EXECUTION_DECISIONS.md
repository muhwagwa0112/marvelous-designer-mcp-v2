# 닫힌 실행 결정

## 범위·권한

최종 작업은 기존 v4 경로와 기존 전체 제품 목표를 보존한다. 새 broker, 새 wire version, 대체 planner, native 미실행시 합성 성공 fallback은 금지한다. 기존 signer/verifier, ownership, state store, recovery helper를 사용한다. 마감용 schema/index는 증거 포장 형식이며 새 native 프로토콜이 아니다.

로컬 feature branch 및 자체 fixture/임시 환경/작업 소유 프로세스/후보 add-only shadow 검증은 포함한다. 원격 push, main merge, default 교체, 운영 plugin 제거, 사용자 원본 및 열린 문서 저장/재개방/수정, 기존 MD kill, UAC 승인·로그인·라이선스 입력·구매·외부 업로드는 제외한다.

## 경로와 환경 발견

1. 저장소: 현재 cwd에서 `git rev-parse --show-toplevel`; 없으면 실행 환경이 제공한 작업 디렉터리의 명시된 repo 경로만 사용한다. 개인 디스크 전체 검색 금지.
2. Python: 잠긴 프로젝트의 기존 격리 Python 3.12, 그 다음 3.11. 둘 다 없으면 작업 소유 캐시에 uv-managed 3.12를 만든다. 시스템 Python/registry 변경 없음. `uv sync --frozen --extra dev --extra usd`가 우선이며 lockfile 자동 업그레이드 금지.
3. MD: 기존 검증된 deployment가 가리키는 exe, 이어서 Program Files의 Personal/Enterprise 등 설치 메타데이터를 제한된 읽기로 확인한다. 이름만으로 사용자 프로세스를 소유한다고 판정하지 않는다. exe hash·pid·생성시각을 모두 확인한다.
4. `--repo`, `--output-root`, `--deployment`, `--md-exe`, `--run-id`를 driver 옵션으로 제공한다. 미입력은 위 관측과 `artifacts/md-mcp-final-20260926/<UUID>`에서 결정한다. 기존 D: 경로는 역사 데이터일 뿐 fallback 실행 경로가 아니다.
5. preset/fixture: 자체 생성 100×150mm 패턴 2개, 명시적 서로 다른 원단 3종, 기존 설치 preset 또는 기존 승인 asset을 해시로 고정한다. asset이 없다면 candidate fixture 생성 경로에서 생성한다. 임의 다운로드/사용자 의상 사용/같은 bytes를 이름만 바꿔 서로 다른 원단이라고 주장 금지.
6. consumers: 실제 실행 가능한 기존 Blender와 OpenUSD를 우선 사용한다. 기존 lock의 usd-core25.11 유지. 발견한 exe/hash/version을 기록한다. consumer 버전 자동업그레이드로 시험을 우회하지 않는다.

## 재시도와 병렬화

표의 task 의존 관계는 계약·검증의 의존 관계이다. 실제 실행은 2단계로 한다. 먼저 F00 이후 F01~F09의 코드·테스트·CLI 구현을 모두 완료한다(F03의 최초 manifest는 임시이며 자격 증거가 아니다). F04~F08이 필요한 추가 수정과 F09 orchestration 구현까지 끝난 다음 최종 runtime을 봉인한다. 그 이후 최종 F03 → F04/F05/F06 → F08 → F09 보고·포장 순으로 실측한다. 마지막 F09는 runtime을 바꾸지 않는 보고 렌더링만 한다. 최종 실측 중 코드 결함 수정 시 새 후보로 다시 봉인하고 영향받은 검증을 다시 수행한다. 이전 후보 시험으로 새 후보를 승인하지 않는다.

코드 작업은 파일 소유권이 분리된 경우만 병렬이다. host_runner.py는 F01 단독 소유이고 F02는 통합 변경 요청으로 전달한다. 실제 MD/데스크톱 입력/설치·rollback/증거 집계는 직렬이다.

새 mutation 재시도는 기본 0회. 먼저 기존 요청의 marker/receipt/state를 정산하고 원인이 확정된 새 job으로만 재시험한다. 동일 defect 수정 시도 2회, regression 3회까지이며 모든 실패 로그를 보존한다. 한 회차 native stage는 기존 300초 job/120초 call 예산을 기본 유지한다. 타임아웃 증대로 성공률만 높이지 않는다. suite/stress는 task의 별도 예산을 사용한다. 100회 stress는 미리 정한 독립 표본 100회를 모두 기록하는 시험이며, 실패를 버리고 초록색 100개를 모으는 재시도가 아니다.

## 예외 종결 — 질문 없음

| 상황 | 조치 | 전체 결과 영향 |
|---|---|---|
| 보호해야 할 기존 MD만 실행 중 | read-only 확인 뒤 해당 native 계층 미실행; 다른 코드·시험·포장 계속 | product_ready=false |
| 로그인·라이선스·UAC 필요 | 자동 입력 없이 NOT_RUN_AUTH | product_ready=false |
| 설치/consumer 실제 부재 | 합성 성공 금지, 탐색 증거와 NOT_RUN_ENVIRONMENT 기록 | 필요한 case면 product_ready=false |
| 코드 import/배선 누락/fixture 생성 실패 | 실제 결함으로 수정 | 환경 미실행으로 닫지 않음 |
| 미확인 mutation | replay 금지, 영수증 보존·관측 정산 | unknown 유지, 통과 아님 |
| 새 미분류 오류 | 최소 재현·유한 수정·해당 task incomplete | 다른 task/납품 계속 |
| dirty tree/더 최신 commit | 변경 보존, 감사 finding별 regression 및 delta 적용 | 이전 버전 checkout/reset 금지 |
| 후보의 hash-guarded rollback 충돌 | 제3자 변경 보존, 변경한 자신 entry만 역변환할 수 있는지 검증 | 불가시 residual, 사용자에게 결정 요구 안 함 |

미실행은 작업 무한대기의 상태가 아니다. 해당 실행의 정직한 종결 결과이며 전체 제품 완료와는 다르다. 에이전트의 자작 승인 토큰은 실제 권한을 만들어내지 않는다.


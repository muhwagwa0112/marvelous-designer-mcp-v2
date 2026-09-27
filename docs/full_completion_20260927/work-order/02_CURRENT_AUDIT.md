# 최신 소스 감사와 작업 설계 변경

2026-09-27 GitHub 연결에서 `codex/md-mcp-incident-recovery-20260927`의 HEAD `709cc41f427513a9944178ffa561b624eb8299c3`를 확인했다. 직전 기준은 `00e42ed8fce724558a38e286aff109b66e97c63e`다. 확인 근거는 `data/SOURCES.json`의 commit 고정 URL과 Git blob ID다.

## 확인한 사실

최신 커밋에는 incident CLI, request_settlement, fixture_stages, transport 진단, 테스트가 추가돼 있다. 코드를 추가했다는 사실과 실제 Windows/MD 종단 실행 성공은 다르다. 이 패키지 작성 과정에서는 사용자의 실행 DB·원본 로그·실앱에 접근하지 않았고, 원격 코드를 읽어 정적 분석했다.

### 중요한 구체적 미완성

- `scripts/incident_recovery.py::owned_context()`는 `latest_attempt(run_root, INCIDENT, 'install'/'launch')`와 기존 broker 생존을 요구한다. 새 incident ID를 과거 설치 기록의 run ID로 쓰면 원본 기록의 scope에 맞지 않는다. 신규 candidate setup 경로도 이 CLI 안에는 없다. 기존 환경이 없으면 멈추는 음성 테스트만으로 이 실사용 경로가 완성된 것은 아니다. [GH02, GH05]
- `run()`의 `settle` 분기는 `inspect_request()`를 반환한다. 실제 `settle_request()`가 존재하더라도 CLI 경로는 연결되지 않았다. [GH02, GH04]
- `fixture-create-saved`는 `intentional_boundary_detaches:1`을 예약한 뒤 같은 프로세스에서 `observe_job()`을 호출한다. 예산 차감은 실제 관측자 분리 증거가 아니다. [GH02]
- 예외의 종류가 ValueError/OSError/LookupError이면 모두 보호 상태로 출력하는 최상위 handler는 내부 코드/입력 결함을 외부 권한 문제로 오인할 경로다. [GH02]
- campaign은 원장 action에 `uncertain`이 남아 있으면 다음 실행을 차단하지만 원래 action의 정산을 연결하는 경로가 분리돼 있다. 무조건 금지와 무조건 재시도 사이의 정상 재개를 완성해야 한다. [GH02]
- `closeout_report.evaluate_closeout()`는 axes와 required_surface의 required 필드를 받아 집계한다. 이 함수는 스스로 진위검증기가 아님을 명시한다. 이를 상위 완료 권한으로 직접 쓰거나 외부 고정 분모 검증을 생략하면 일부 기능을 required=false로 낮춘 제출을 막지 못한다. 이는 함수 단독 경계의 문제이며 실제 전체 제출 경로의 우회가 재현됐다는 주장은 아니다. [GH08]

## 이전 작업 지시 자체의 교정

이전 incident 패키지는 비용 폭주를 막기 위해 전체 제품 검증을 보류하고, 사건 조사 단위로 종료하도록 작성됐다. 당시의 조사 범위를 현재 "최종 완성" 요청에도 적용하면 과제 축소가 된다. 현 패키지는 그 종료 규칙을 폐기한다. 기존 사고 기록과 안전한 정산·소유권 규칙은 보존한다.

"보상해킹"이라는 의도를 소스만으로 판정하지 않는다. 이번 계약이 통제하는 것은 관찰 가능한 행위다: 목표 축소, 일부 납품의 최종 승격, required 제거, 자기승인, helper 결과를 제품 증거로 대체, 내부 결함을 외부 장애로 분류, budget을 성공 종료로 사용.

## 고정 범위

기존 기준 51 tools, 7 profiles, 16 필수 domain과 1 조건부 external domain을 보존한다. AC92/RW60/FC64와 사건 하위 계약 IR28을 포함한다. 기준 이후 추가된 실사용 도구·route는 C00에서 baseline `709cc41`의 실제 표면과 합쳐 supervisor scope로 추가 고정한다. API 카탈로그 509개라는 숫자를 509개 모두 실행해야 한다는 새 요구로 바꾸지 않는다. 원래 required/conditional 의미를 유지한다. [GH06, GH07]

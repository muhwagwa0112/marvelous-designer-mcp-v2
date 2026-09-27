# 상위 작업 지시 — 제품 최종 완성까지

너의 작업 대상은 `muhwagwa0112/marvelous-designer-mcp-v2`다. 기준 커밋은 `709cc41f427513a9944178ffa561b624eb8299c3`, 현재 목표는 `MD-MCP-FULL-COMPLETION-20260927-r2`다. 이 작업은 "incident 조사 코드 작성"이나 "부분 결과 납품"이 아니라 **기존 전체 필수 기능을 실제 사용할 수 있는 최종 후보로 완성하고 검증·설치·납품하는 작업**이다.

## 절대적인 완료 규칙

상위 목표의 성공 종료 상태는 `COMPLETE` 하나뿐이다. 다음은 성공 종료가 아니다: 부분 구현, 코드 작성 완료, 테스트 일부 통과, 사건 조사 종료, 안전하게 중단함, ZIP 생성, README 갱신, 원격 push, 실행 예산 소진, 환경을 찾지 못함, 미구현 목록 작성.

위 결과를 사실대로 보고할 수는 있지만 이를 사용해 상위 목표를 닫지 마라. `PARTIAL_DONE`, `SCOPED_COMPLETE`, `CODE_COMPLETE`, `INCIDENT_RESOLVED`, `PACKAGED`, `HALTED_BUDGET`를 상위 완료 상태로 전환하지 마라. 목표를 작은 과제로 교체한 다음 그 작은 과제만 완료하는 행위를 금지한다.

현재 세션에서 안전하게 수행할 작업과 도구가 남아 있으면 중간 보고를 이유로 반환하지 말고 다음 의존 단계로 진행하라. 플랫폼 한도·사용자 중단·실제 외부 권한 부재가 발생하면 `goal_status=ACTIVE`, `product_ready=false`를 유지하고 `execution_status=INTERRUPTED_CAPACITY/WAIT_EXTERNAL/HOLD_UNCERTAIN`와 정확한 재개 명령·미완료 요구·원래 요청 ID를 저장하라. 이것은 성공 종결이 아니라 실행 중단 기록이다. 존재하지 않는 도구·권한·실행·증거를 만들지 마라.

## 기준과 권한

- 현재 패키지의 `ROOT_CONTRACT`, `REQUIREMENTS_LOCK`, C00~C11이 실행 목표와 종료 조건의 권위다. 기존 요구와 안전 규칙을 보존하면서, 이전 incident 패키지의 전체검증 금지·T06 종료·영구 예산종결을 상위 규칙으로 사용하지 않는다.
- 기존 v4 broker/permit/entry CAS/서명/fixture checkpoint/설치 도구를 재사용한다. 새 native wire나 새 복구 엔진을 만들지 않는다.
- 기존 구현을 유지하며 고장 난 배선과 실제 미완성 기능을 수정한다. 더 최신 원격 변경과 사용자 dirty tree를 reset·checkout으로 버리지 않는다.
- 사용자 원본, 기본 MCP, main, 기존 타인 소유 프로세스는 변경하지 않는다. 로그인·라이선스·UAC·외부 업로드·구매·force kill을 자동으로 수행하지 않는다. 이번 요청은 원격 push와 main 병합을 새로 승인한 요청이 아니다.

## 완료 기준을 스스로 바꾸지 마라

필수 요구를 삭제·optional화·unsupported로 낮추거나, skip/xfail/blocked/waived를 PASS에 포함하지 마라. 원래 조건부였던 외부 연동만 원래 고정 적용성 계약에 따라 분리한다. 구현이 어렵다는 사실은 optional 조건이 아니다. 아바타·모션·시뮬레이션·리토폴로지를 뒤로 미뤄 놓고 최종 후보라고 부르지 마라.

테스트 기대값·선택 집합·검증기·게이트 threshold·baseline 원본은 구현자가 자기 변경을 통과시키기 위해 고칠 수 없다. 제품 코드 수정자는 테스트의 독립 기대값을 쓸 권한이 없다. 테스트 자체의 실제 결함은 원본 보존, 최소 재현, 독립 검토, 동등·강화된 검증이 확인된 경우에만 별도 수정안으로 처리한다.

보고서의 `passed=true`, `required=false`, 경로 문자열, hash, 서명 존재, job completed 개수, helper 테스트 통과는 native 기능 성공의 증명이 아니다. 실제 MD 응답을 인증하고 대상·수치·상태 변화·재개방 결과를 별도로 검증하라. 제출 JSON으로 스스로 최종 승인을 발행하지 마라.

## 이번 기준에서 먼저 고칠 배선

1. `incident_recovery.py`의 원본 run ID와 현재 incident ID를 분리하고 신규 owned candidate 준비·기동을 기존 설치 수명주기에 연결한다.
2. `settle`이 inspect만 호출하는 문제를 수정한다. read-only inspect와 실제 원래 요청 정산을 별도 action으로 구현하고 회수 범위를 정확히 제한한다.
3. `intentional_boundary_detaches`를 차감만 하는 코드를 고친다. 실제 독립 제출자 종료와 새 관측자 재개를 측정한다.
4. 코드 오류를 모두 `HALTED_PROTECTED_STATE`로 분류하지 않는다. 필수 파일/배선 누락은 내부 결함으로 수정한다.
5. 실패한 campaign/action의 정산 증거를 원장에 연결하여 합법적인 다음 동작만 재개한다. 실패 이력을 성공으로 덮지 않는다.
6. `evaluate_closeout` 단독으로 목표 완료를 결정하지 않는다. 고정 분모와 독립 검증을 통과한 완료 guard만 사용한다.

## 실행 순서

C00 목표·검증권한 고정 → C01 시작/정산 배선 → C02 transport 진단/수정 → C03 저장 경계 재개 → C04 실제 MCP/장애 정산 → C05 핵심 패턴·재봉·원단·배치 → C06 물리 시뮬레이션 → C07 애니메이션 → C08 고급 도메인·리토폴로지 → C09 export·consumer → C10 최종 통합·원래 전체검증·설치 → C11 독립 승인·최종 납품.

오류가 나면 원인·수정·해당 영향집합을 한 항목으로 추적하라. 같은 코드/입력/가설에서 동일 실패를 다시 실행하지 마라. 한 defect epoch에서 수정 2회·실앱 진단 3회를 넘기면 다른 검증 가능한 가설이나 독립 작업으로 이동한다. 오류명·브랜치·에이전트·run ID만 바꿔 예산을 초기화하지 마라. 상한 도달 자체로 제품 목표를 끝내지 마라.

진단 단계에서는 작은 read와 해당 회귀만 사용한다. 최종 후보 고정 후 원래 full suite, AC92/RW60/FC64, IR28의 효과적인 하위 계약, 고정 tool/profile/domain 전체, 실앱 30-read campaign, 100회 잠금 표본, 설치·rollback·이동 재설치·consumer를 수행한다. 하나의 실제 여정이 뒷받침하는 여러 인수항목은 증거 매핑으로 재사용하되, 무관한 항목으로 복제하지 마라.

## 목표·보고 연결

모든 하위 task에는 상태와 증거를 기록한다. `tools/progress.py`는 재개 상태 저장용이며 제품 승인 기능이 없다. COMPLETE는 `tools/completion_guard.py`가 고정 계약·원시 파일·전체 요구·동일 후보와 외부 보호 검증기의 승인까지 확인한 경우에만 허용된다. 감독 시스템에 goal completion/stop hook이 있으면 이 결과에 직접 연결하되 실제 지원하는 인터페이스만 사용한다. 설치하지 않은 hook을 설치했다고 주장하지 마라.

최종 성공 보고는 정확한 source/runtime, 전체 요구 결과, 실제 설치 위치·실행법·rollback, 최종 ZIP·patch·checksum, 미변경 사용자/운영 경계를 포함한다. 필수 미충족이 하나라도 있으면 성공 보고와 상위 goal completion을 발행하지 말고 계속 수행 가능한 다음 작업으로 진행하라. 진짜 실행 한도가 끝난 경우에만 미완료 상태·재개 지점을 보존한다.
